#!/usr/bin/env python3
"""C2: Cron runner — scheduled ingestion and scoring.

Two cron modes:
1. ingest: Fetch T1 timelines (every 4h during 8am-10pm CT / 14:00-04:00 UTC)
2. score:  Full scoring pipeline — voice + four-lens + opportunities (daily at midnight CT / 06:00 UTC)

Usage:
    python scripts/cron_runner.py ingest    # timeline ingestion for all T1
    python scripts/cron_runner.py score     # full scoring pipeline
    python scripts/cron_runner.py full      # ingest + score

Crontab (add via: crontab -e):
    # XSG: Ingest T1 timelines every 4h during 8am-10pm CT (14:00-04:00 UTC)
    0 14,18,22,2 * * * /usr/bin/python3 ~/dev/orbit-x/scripts/cron_runner.py ingest >> ~/.orbit-x/logs/cron.log 2>&1
    # XSG: Full scoring daily at midnight CT (06:00 UTC)
    0 6 * * * /usr/bin/python3 ~/dev/orbit-x/scripts/cron_runner.py score >> ~/.orbit-x/logs/cron.log 2>&1
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ORBIT_X_HOME = Path(os.environ.get("ORBIT_X_HOME", str(Path.home() / ".orbit-x")))
LOG_FILE = ORBIT_X_HOME / "data" / "cron.log"


def log(msg: str):
    """Print timestamped log message."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = f"[{ts}] {msg}"
    print(line)


def run_ingest():
    """Ingest T1 timelines via SocialData."""
    log("Starting T1 timeline ingestion...")
    start = time.time()

    from orbit_x.db.models import init_db, get_db_path
    conn = init_db(get_db_path())

    try:
        # Check how many T1 accounts exist
        t1_count = conn.execute(
            "SELECT COUNT(*) as c FROM accounts WHERE tier = 'tier1'"
        ).fetchone()["c"]

        if t1_count == 0:
            log("No T1 accounts found. Run 'python main.py seed' first.")
            return False

        log(f"Found {t1_count} T1 accounts")
    finally:
        conn.close()

    # Run ingestion via the main CLI
    try:
        from orbit_x.scripts.ingest_timelines import main as ingest_main
        sys.argv = ["ingest_timelines.py", "--max-pages", "3"]
        ingest_main()
    except SystemExit:
        pass
    except Exception as e:
        log(f"Ingestion error: {e}")
        return False

    elapsed = time.time() - start
    log(f"Ingestion complete in {elapsed:.1f}s")
    return True


def run_scoring():
    """Run full scoring pipeline: voice + four-lens + tier scoring."""
    log("Starting full scoring pipeline...")
    start = time.time()

    from orbit_x.db.models import init_db, get_db_path
    conn = init_db(get_db_path())

    try:
        tweet_count = conn.execute(
            "SELECT COUNT(*) as c FROM tweets"
        ).fetchone()["c"]

        if tweet_count == 0:
            log("No tweets in database. Run ingestion first.")
            return False

        log(f"Database has {tweet_count} tweets")
    finally:
        conn.close()

    # Step 1: Ingest user voice (articles + tweets)
    log("Step 1/3: Ingesting user voice...")
    try:
        from orbit_x.scripts.ingest_voice import main as voice_main
        sys.argv = ["ingest_voice.py"]
        voice_main()
    except SystemExit:
        pass
    except Exception as e:
        log(f"Voice ingestion error: {e}")

    # Step 2: Run tier scoring
    log("Step 2/3: Running tier scoring...")
    try:
        from orbit_x.scripts.score_tiers import main as score_main
        sys.argv = ["score_tiers.py", "--all"]
        score_main()
    except SystemExit:
        pass
    except Exception as e:
        log(f"Tier scoring error: {e}")

    # Step 3: Run four-lens content scoring
    log("Step 3/3: Running four-lens scoring...")
    try:
        from orbit_x.scripts.score_content import main as content_main
        sys.argv = ["score_content.py"]
        content_main()
    except SystemExit:
        pass
    except Exception as e:
        log(f"Content scoring error: {e}")

    elapsed = time.time() - start
    log(f"Scoring pipeline complete in {elapsed:.1f}s")
    return True


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("ingest", "score", "full"):
        print(__doc__)
        return

    # Ensure data directory exists for logs
    (ORBIT_X_HOME / "data").mkdir(exist_ok=True)

    mode = sys.argv[1]

    if mode == "ingest":
        run_ingest()
    elif mode == "score":
        run_scoring()
    elif mode == "full":
        if run_ingest():
            run_scoring()


if __name__ == "__main__":
    main()
