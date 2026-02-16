#!/usr/bin/env python3
"""X Social Graph Engine v2 — CLI entry point.

Subcommands:
    init        Initialize ~/.orbit-x runtime, config, and database
    ingest      Fetch T1 timelines via SocialData
    seed        Seed T1 accounts from the master handle list
    score       Run tier scoring algorithm on accounts
    voice       Ingest user voice (Kyle's articles + tweets)
    opportunities  Score and rank engagement opportunities
    report      Generate ranked lists per scoring lens
    status      Show database stats and health
"""

import argparse
import sys
from pathlib import Path

from orbit_x.config import (
    build_default_config,
    get_config_path,
    load_config,
    resolve_orbit_x_home,
    write_config,
)
from orbit_x.db.models import get_db_path, init_db


def cmd_ingest(args):
    """Ingest T1 timelines via SocialData."""
    from orbit_x.scripts.ingest_timelines import main as ingest_main
    # Rewrite sys.argv for the sub-script's argparse
    sys_args = []
    if args.handle:
        sys_args.extend(["--handle", args.handle])
    if args.max_pages:
        sys_args.extend(["--max-pages", str(args.max_pages)])
    sys.argv = ["ingest_timelines.py"] + sys_args
    ingest_main()


def cmd_seed(args):
    """Seed T1 accounts from master handle list."""
    sys.argv = ["ingest_timelines.py", "--seed"]
    from orbit_x.scripts.ingest_timelines import main as ingest_main
    ingest_main()


def cmd_score(args):
    """Run tier scoring on accounts."""
    from orbit_x.scripts.score_tiers import main as score_main
    sys_args = []
    if args.handle:
        sys_args.extend(["--handle", args.handle])
    if args.tier:
        sys_args.extend(["--tier", args.tier])
    if args.all:
        sys_args.append("--all")
    if args.verbose:
        sys_args.append("--verbose")
    sys.argv = ["score_tiers.py"] + sys_args
    score_main()


def cmd_voice(args):
    """Ingest user voice — Kyle's articles and tweets."""
    from orbit_x.scripts.ingest_voice import main as voice_main
    sys_args = []
    if args.articles_only:
        sys_args.append("--articles-only")
    if args.tweets_only:
        sys_args.append("--tweets-only")
    sys.argv = ["ingest_voice.py"] + sys_args
    voice_main()


def cmd_opportunities(args):
    """Score and display engagement opportunities."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        from orbit_x.db.models import get_pending_opportunities
        opps = get_pending_opportunities(conn, limit=args.limit)
        if not opps:
            print("No pending engagement opportunities.")
            return
        print(f"Top {len(opps)} engagement opportunities:\n")
        for i, opp in enumerate(opps, 1):
            print(f"{i}. @{opp['handle']} ({opp['tier']}, {opp['followers_count']:,} followers)")
            print(f"   Score: {opp['score']:.1f}")
            text = opp['tweet_text'][:120] + "..." if len(opp['tweet_text']) > 120 else opp['tweet_text']
            print(f"   Tweet: {text}")
            if opp['reason']:
                print(f"   Why: {opp['reason']}")
            print()
    finally:
        conn.close()


def cmd_report(args):
    """Generate scored report across lenses."""
    from orbit_x.scripts.format_output import format_full_report, format_lens_cli, format_lens_telegram
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        telegram = getattr(args, 'telegram', False)
        if args.lens:
            if telegram:
                print(format_lens_telegram(conn, args.lens, limit=args.limit))
            else:
                print(format_lens_cli(conn, args.lens, limit=args.limit))
        else:
            print(format_full_report(conn, limit=args.limit, telegram=telegram))
    finally:
        conn.close()


def cmd_enrich(args):
    """Enrich tweets with X API metrics."""
    from orbit_x.scripts.enrich_metrics import main as enrich_main
    sys_args = []
    if args.handle:
        sys_args.extend(["--handle", args.handle])
    if args.limit:
        sys_args.extend(["--limit", str(args.limit)])
    if args.force:
        sys_args.append("--force")
    sys.argv = ["enrich_metrics.py"] + sys_args
    enrich_main()


def cmd_profiles(args):
    """Fetch profiles for stub accounts."""
    from orbit_x.scripts.fetch_profiles import main as profiles_main
    sys_args = []
    if args.tier:
        sys_args.extend(["--tier", args.tier])
    if args.limit:
        sys_args.extend(["--limit", str(args.limit)])
    sys.argv = ["fetch_profiles.py"] + sys_args
    profiles_main()


def cmd_tiers(args):
    """Extract T2/T3 accounts from engagement graph."""
    from orbit_x.scripts.extract_tiers import main as tiers_main
    sys_args = []
    if args.include_t3:
        sys_args.append("--include-t3")
    if args.min_edges:
        sys_args.extend(["--min-edges", str(args.min_edges)])
    if args.verbose:
        sys_args.append("--verbose")
    sys.argv = ["extract_tiers.py"] + sys_args
    tiers_main()


def cmd_lenses(args):
    """Run four-lens scoring engine."""
    from orbit_x.scripts.score_content import main as lenses_main
    sys_args = []
    if args.lens:
        sys_args.extend(["--lens", args.lens])
    if args.days:
        sys_args.extend(["--days", str(args.days)])
    if args.top:
        sys_args.extend(["--top", str(args.top)])
    if hasattr(args, 'verbose') and args.verbose:
        sys_args.append("--verbose")
    sys.argv = ["score_content.py"] + sys_args
    lenses_main()


def cmd_recompute(args):
    """Recompute T2/T3 tiers after T1 changes."""
    from orbit_x.scripts.recompute_tiers import main as recompute_main
    sys_args = []
    if args.added:
        sys_args.extend(["--added"] + args.added)
    if args.removed:
        sys_args.extend(["--removed"] + args.removed)
    if args.force:
        sys_args.append("--force")
    if args.verbose:
        sys_args.append("--verbose")
    sys.argv = ["recompute_tiers.py"] + sys_args
    recompute_main()


def cmd_grok_enrich(args):
    """Enrich top opportunities with Grok semantic context."""
    from orbit_x.scripts.grok_enrich import main as grok_main
    sys_args = []
    if args.top:
        sys_args.extend(["--top", str(args.top)])
    if args.min_score:
        sys_args.extend(["--min-score", str(args.min_score)])
    if args.dry_run:
        sys_args.append("--dry-run")
    sys.argv = ["grok_enrich.py"] + sys_args
    grok_main()


def cmd_notify(args):
    """Send engagement opportunities to Telegram."""
    from orbit_x.scripts.notify_telegram import main as notify_main
    sys_args = []
    if args.top:
        sys_args.extend(["--top", str(args.top)])
    if args.full_report:
        sys_args.append("--full-report")
    if args.dry_run:
        sys_args.append("--dry-run")
    sys.argv = ["notify_telegram.py"] + sys_args
    notify_main()


def cmd_targets(args):
    """Generate ENGAGEMENT_TARGETS.md from database."""
    from orbit_x.scripts.generate_targets_md import main as targets_main
    sys_args = []
    if args.output:
        sys_args.extend(["--output", str(args.output)])
    if args.dry_run:
        sys_args.append("--dry-run")
    sys.argv = ["generate_targets_md.py"] + sys_args
    targets_main()


def cmd_full(args):
    """Run full pipeline: ingest → profiles → tiers → voice → lenses → report."""
    print("=== Full Pipeline ===\n")

    print("1/6 Ingesting T1 timelines...")
    cmd_ingest(argparse.Namespace(handle=None, max_pages=3))

    print("\n2/6 Fetching stub profiles...")
    cmd_profiles(argparse.Namespace(tier=None, limit=100))

    print("\n3/6 Running tier scoring...")
    cmd_score(argparse.Namespace(handle=None, tier=None, all=True, verbose=False))

    print("\n4/6 Extracting T2/T3...")
    cmd_tiers(argparse.Namespace(include_t3=True, min_edges=2, verbose=False))

    print("\n5/6 Ingesting user voice...")
    cmd_voice(argparse.Namespace(articles_only=False, tweets_only=False))

    print("\n6/6 Running four-lens scoring...")
    cmd_lenses(argparse.Namespace(lens=None, days=14, top=10))

    print("\n=== Pipeline Complete ===")


def cmd_status(args):
    """Show database stats."""
    db_path = get_db_path()
    if not db_path.exists():
        print(f"Database not found at {db_path}")
        print("Run 'orbit-x init' then 'orbit-x seed' first.")
        return

    conn = init_db(db_path)
    try:
        stats = {}
        for table in ["accounts", "tweets", "edges", "tier_scores",
                       "engagement_opportunities", "user_voice", "content_scores", "scan_log"]:
            row = conn.execute(f"SELECT COUNT(*) as cnt FROM {table}").fetchone()
            stats[table] = row["cnt"]

        print("X Social Graph Engine v2 — Status")
        print(f"Database: {db_path} ({db_path.stat().st_size / 1024:.0f} KB)")
        print()

        # Account breakdown by tier
        tiers = conn.execute(
            "SELECT tier, COUNT(*) as cnt FROM accounts GROUP BY tier ORDER BY tier"
        ).fetchall()
        print("Accounts:")
        for t in tiers:
            print(f"  {t['tier']}: {t['cnt']}")
        print(f"  total: {stats['accounts']}")
        print()

        print(f"Tweets:              {stats['tweets']:,}")
        print(f"Edges:               {stats['edges']:,}")
        print(f"Tier scores:         {stats['tier_scores']:,}")
        print(f"User voice entries:  {stats['user_voice']:,}")
        print(f"Content scores:      {stats['content_scores']:,}")
        print(f"Opportunities:       {stats['engagement_opportunities']:,}")
        print(f"Scan logs:           {stats['scan_log']:,}")

        # Last scan
        last = conn.execute(
            "SELECT scan_type, started_at, status FROM scan_log ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        if last:
            print(f"\nLast scan: {last['scan_type']} at {last['started_at']} ({last['status']})")
    finally:
        conn.close()


def cmd_init(args):
    """Initialize the orbit-x runtime directories, config, and database."""
    runtime_home = resolve_orbit_x_home(args.home)
    config_path = get_config_path(runtime_home)
    default_config = build_default_config(runtime_home)

    config_created = False
    if args.force or not config_path.exists():
        write_config(default_config, config_path=config_path, overwrite=args.force)
        config_created = True

    cfg = load_config(config_path)
    db_path = Path(cfg["db_path"]).expanduser()
    log_dir = Path(cfg["log_dir"]).expanduser()
    cache_dir = Path(cfg["cache_dir"]).expanduser()
    data_dir = db_path.parent

    for directory in (runtime_home, data_dir, log_dir, cache_dir):
        directory.mkdir(parents=True, exist_ok=True)

    conn = init_db(db_path)
    conn.close()

    print(f"Initialized orbit-x runtime at {runtime_home}")
    print(f"Config: {config_path} ({'created' if config_created else 'kept'})")
    print(f"Database: {db_path}")
    print(f"Logs: {log_dir}")
    print(f"Cache: {cache_dir}")


def main():
    parser = argparse.ArgumentParser(
        prog="orbit-x",
        description="orbit-x social graph engine",
    )
    sub = parser.add_subparsers(dest="command", help="Available commands")

    # init
    p_init = sub.add_parser("init", help="Initialize runtime config and database")
    p_init.add_argument("--home", type=Path, help="Override runtime home directory")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.yaml")
    p_init.set_defaults(func=cmd_init)

    # ingest
    p_ingest = sub.add_parser("ingest", help="Fetch T1 timelines via SocialData")
    p_ingest.add_argument("--handle", help="Ingest single account")
    p_ingest.add_argument("--max-pages", type=int, default=5, help="Max pagination depth")
    p_ingest.set_defaults(func=cmd_ingest)

    # seed
    p_seed = sub.add_parser("seed", help="Seed T1 accounts from master list")
    p_seed.set_defaults(func=cmd_seed)

    # score
    p_score = sub.add_parser("score", help="Run tier scoring algorithm")
    p_score.add_argument("--handle", help="Score single account")
    p_score.add_argument("--tier", help="Score only accounts in this tier")
    p_score.add_argument("--all", action="store_true", help="Score all accounts")
    p_score.add_argument("-v", "--verbose", action="store_true")
    p_score.set_defaults(func=cmd_score)

    # voice
    p_voice = sub.add_parser("voice", help="Ingest user voice (articles + tweets)")
    p_voice.add_argument("--articles-only", action="store_true")
    p_voice.add_argument("--tweets-only", action="store_true")
    p_voice.set_defaults(func=cmd_voice)

    # opportunities
    p_opp = sub.add_parser("opportunities", help="Show engagement opportunities")
    p_opp.add_argument("--limit", type=int, default=20)
    p_opp.set_defaults(func=cmd_opportunities)

    # report
    p_report = sub.add_parser("report", help="Generate scored report per lens")
    p_report.add_argument("--lens", choices=["corpus", "article", "ambient", "velocity"])
    p_report.add_argument("--limit", type=int, default=10)
    p_report.add_argument("--telegram", action="store_true", help="Telegram-ready format")
    p_report.set_defaults(func=cmd_report)

    # enrich
    p_enrich = sub.add_parser("enrich", help="Enrich tweets with X API metrics")
    p_enrich.add_argument("--handle", help="Enrich single account's tweets")
    p_enrich.add_argument("--limit", type=int, default=1000)
    p_enrich.add_argument("--force", action="store_true", help="Re-enrich all")
    p_enrich.set_defaults(func=cmd_enrich)

    # profiles
    p_prof = sub.add_parser("profiles", help="Fetch profiles for stub accounts")
    p_prof.add_argument("--tier", help="Only fetch for this tier")
    p_prof.add_argument("--limit", type=int, default=200)
    p_prof.set_defaults(func=cmd_profiles)

    # tiers
    p_tiers = sub.add_parser("tiers", help="Extract T2/T3 from engagement graph")
    p_tiers.add_argument("--include-t3", action="store_true")
    p_tiers.add_argument("--min-edges", type=int, default=2)
    p_tiers.add_argument("-v", "--verbose", action="store_true")
    p_tiers.set_defaults(func=cmd_tiers)

    # lenses
    p_lenses = sub.add_parser("lenses", help="Run four-lens scoring engine")
    p_lenses.add_argument("--lens", choices=["corpus", "article", "ambient", "velocity"])
    p_lenses.add_argument("--days", type=int, default=14)
    p_lenses.add_argument("--top", type=int, default=10)
    p_lenses.add_argument("-v", "--verbose", action="store_true")
    p_lenses.set_defaults(func=cmd_lenses)

    # recompute
    p_recomp = sub.add_parser("recompute", help="Recompute T2/T3 after T1 changes")
    p_recomp.add_argument("--added", nargs="+", help="Handles added to T1")
    p_recomp.add_argument("--removed", nargs="+", help="Handles removed from T1")
    p_recomp.add_argument("--force", action="store_true", help="Force full cascade")
    p_recomp.add_argument("-v", "--verbose", action="store_true")
    p_recomp.set_defaults(func=cmd_recompute)

    # grok-enrich
    p_grok = sub.add_parser("grok-enrich", help="Enrich opportunities with Grok")
    p_grok.add_argument("--top", type=int, default=10)
    p_grok.add_argument("--min-score", type=float, default=0.0)
    p_grok.add_argument("--dry-run", action="store_true")
    p_grok.set_defaults(func=cmd_grok_enrich)

    # notify
    p_notify = sub.add_parser("notify", help="Send opportunities to Telegram")
    p_notify.add_argument("--top", type=int, default=10)
    p_notify.add_argument("--full-report", action="store_true")
    p_notify.add_argument("--dry-run", action="store_true")
    p_notify.set_defaults(func=cmd_notify)

    # targets
    p_targets = sub.add_parser("targets", help="Generate ENGAGEMENT_TARGETS.md")
    p_targets.add_argument("--output", help="Output file path")
    p_targets.add_argument("--dry-run", action="store_true")
    p_targets.set_defaults(func=cmd_targets)

    # full pipeline
    p_full = sub.add_parser("full", help="Run full pipeline end-to-end")
    p_full.set_defaults(func=cmd_full)

    # status
    p_status = sub.add_parser("status", help="Show database stats")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    # Auto-init DB for non-init commands.
    if args.command != "init":
        db_path = get_db_path()
        init_db(db_path)

    args.func(args)


if __name__ == "__main__":
    main()
