#!/usr/bin/env python3
"""A4: Account profile fetcher — pull follower counts and bios for discovered accounts.

Enriches account records that were created as stubs during edge extraction.
Uses SocialData API to fetch full profiles.

Usage:
    python scripts/fetch_profiles.py              # all stub accounts
    python scripts/fetch_profiles.py --tier tier2  # only T2 accounts
    python scripts/fetch_profiles.py --limit 100
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, upsert_account

API_BASE = "https://api.socialdata.tools"
BWS_SECRET_ID = "8ab24ac6-4fea-42a2-afa8-b3e100efa8e2"
SLEEP_BETWEEN = 0.2


def get_api_key() -> str:
    """Get SocialData API key."""
    key = os.environ.get("SOCIALDATA_KEY")
    if key:
        return key
    try:
        result = subprocess.run(
            ["bws", "secret", "get", BWS_SECRET_ID],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return json.loads(result.stdout)["value"]
    except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError):
        pass
    raise SystemExit("ERROR: Set SOCIALDATA_KEY env var or ensure bws is configured")


def main():
    parser = argparse.ArgumentParser(description="Fetch profiles for stub accounts")
    parser.add_argument("--tier", help="Only fetch for accounts in this tier")
    parser.add_argument("--limit", type=int, default=200, help="Max accounts to fetch")
    parser.add_argument("--stubs-only", action="store_true", default=True,
                        help="Only fetch accounts with stub handles (id:xxx)")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        api_key = get_api_key()
        session = requests.Session()
        session.headers.update({
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        })

        # Find accounts needing profile data
        conditions = []
        params = []

        if args.stubs_only:
            conditions.append("(handle LIKE 'id:%' OR bio IS NULL)")

        if args.tier:
            conditions.append("tier = ?")
            params.append(args.tier)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        params.append(args.limit)

        rows = conn.execute(f"""
            SELECT user_id, handle FROM accounts
            {where}
            ORDER BY
                CASE WHEN handle LIKE 'id:%' THEN 0 ELSE 1 END,
                updated_at ASC
            LIMIT ?
        """, params).fetchall()

        if not rows:
            print("No accounts need profile enrichment.")
            return

        print(f"Fetching profiles for {len(rows)} accounts...")
        enriched = 0
        failed = 0

        for row in rows:
            user_id = row["user_id"]
            handle = row["handle"]

            # Try by user_id first (more reliable)
            resp = session.get(f"{API_BASE}/twitter/user/{user_id}", timeout=15)
            if resp.status_code != 200:
                # Try by handle if it's not a stub
                if not handle.startswith("id:"):
                    resp = session.get(f"{API_BASE}/twitter/user/{handle}", timeout=15)

            if resp.status_code != 200:
                print(f"  {handle} (uid={user_id}): FAILED HTTP {resp.status_code}")
                failed += 1
                time.sleep(SLEEP_BETWEEN)
                continue

            profile = resp.json()
            upsert_account(
                conn,
                user_id=user_id,
                handle=profile.get("screen_name", handle),
                name=profile.get("name"),
                bio=profile.get("description"),
                followers_count=profile.get("followers_count", 0),
                following_count=profile.get("friends_count", 0),
            )
            enriched += 1

            new_handle = profile.get("screen_name", handle)
            followers = profile.get("followers_count", 0)
            print(f"  @{new_handle} (uid={user_id}): {followers:,} followers")

            conn.commit()
            time.sleep(SLEEP_BETWEEN)

        print(f"\nDone. {enriched} enriched, {failed} failed.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
