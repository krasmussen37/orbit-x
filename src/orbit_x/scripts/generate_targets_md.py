#!/usr/bin/env python3
"""C4: ENGAGEMENT_TARGETS.md auto-generation from live DB.

Regenerates the engagement targets file with current tier data,
engagement ratios, and top accounts from the database.

Preserves: article mapping, posting times, thread templates.

Usage:
    python scripts/generate_targets_md.py              # regenerate
    python scripts/generate_targets_md.py --output /path/to/file.md
    python scripts/generate_targets_md.py --dry-run     # preview
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


ORBIT_X_HOME = Path(os.environ.get("ORBIT_X_HOME", str(Path.home() / ".orbit-x")))

from orbit_x.db.models import get_db_path, init_db

DEFAULT_OUTPUT = Path(
    os.environ.get(
        "ORBIT_X_TARGETS_MD",
        str(ORBIT_X_HOME / "data" / "ENGAGEMENT_TARGETS.md"),
    )
).expanduser()


def generate_targets_md(conn, top_t2: int = 20, top_t3: int = 20) -> str:
    """Generate ENGAGEMENT_TARGETS.md content from database."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Fetch T1 accounts
    t1 = conn.execute("""
        SELECT handle, name, followers_count, engagement_ratio,
               niche_relevance, bio
        FROM accounts WHERE tier = 'tier1'
        ORDER BY followers_count DESC
    """).fetchall()

    # Fetch top T2
    t2 = conn.execute("""
        SELECT a.handle, a.name, a.followers_count, a.engagement_ratio,
               a.niche_relevance, a.bio,
               ts.score as tier_score
        FROM accounts a
        LEFT JOIN tier_scores ts ON ts.account_id = a.user_id
            AND ts.id = (SELECT MAX(id) FROM tier_scores WHERE account_id = a.user_id)
        WHERE a.tier = 'tier2'
        ORDER BY COALESCE(ts.score, 0) DESC
        LIMIT ?
    """, (top_t2,)).fetchall()

    # Fetch top T3
    t3 = conn.execute("""
        SELECT a.handle, a.name, a.followers_count, a.engagement_ratio,
               a.bio
        FROM accounts a
        WHERE a.tier = 'tier3'
        ORDER BY a.followers_count DESC
        LIMIT ?
    """, (top_t3,)).fetchall()

    # Stats
    total_accounts = conn.execute(
        "SELECT COUNT(*) as c FROM accounts WHERE tier IN ('tier1','tier2','tier3')"
    ).fetchone()["c"]
    total_tweets = conn.execute("SELECT COUNT(*) as c FROM tweets").fetchone()["c"]

    lines = []
    lines.append("# X Engagement Targets")
    lines.append("")
    lines.append(f"Auto-generated from X Social Graph Engine v2 on {now}.")
    lines.append(f"Database: {total_accounts} tracked accounts, {total_tweets:,} tweets.")
    lines.append("")

    # T1
    lines.append("## Tier 1 — High Priority")
    lines.append("")
    lines.append("| Handle | Name | Followers | Eng. Ratio | Niche Rel. | Notes |")
    lines.append("|--------|------|-----------|-----------|-----------|-------|")
    for a in t1:
        handle = a["handle"]
        name = a["name"] or ""
        followers = f"{a['followers_count']:,}"
        er = f"{a['engagement_ratio']:.1f}" if a["engagement_ratio"] else "—"
        nr = f"{a['niche_relevance']:.1f}" if a["niche_relevance"] else "—"
        bio_short = (a["bio"] or "")[:60].replace("|", "\\|")
        lines.append(f"| [@{handle}](https://x.com/{handle}) | {name} | {followers} | {er} | {nr} | {bio_short} |")
    lines.append("")

    # T2
    lines.append("## Tier 2 — Active Engagers")
    lines.append("")
    lines.append("Top engagers across T1 accounts, ranked by tier score.")
    lines.append("")
    lines.append("| Handle | Name | Followers | Score | Eng. Ratio |")
    lines.append("|--------|------|-----------|-------|-----------|")
    for a in t2:
        handle = a["handle"]
        name = a["name"] or ""
        followers = f"{a['followers_count']:,}"
        score = f"{a['tier_score']:.1f}" if a["tier_score"] else "—"
        er = f"{a['engagement_ratio']:.1f}" if a["engagement_ratio"] else "—"
        lines.append(f"| [@{handle}](https://x.com/{handle}) | {name} | {followers} | {score} | {er} |")
    lines.append("")

    # T3
    if t3:
        lines.append("## Tier 3 — Broader Network")
        lines.append("")
        lines.append("| Handle | Name | Followers |")
        lines.append("|--------|------|-----------|")
        for a in t3:
            handle = a["handle"]
            name = a["name"] or ""
            followers = f"{a['followers_count']:,}"
            lines.append(f"| [@{handle}](https://x.com/{handle}) | {name} | {followers} |")
        lines.append("")

    # Preserved sections
    lines.append("## Engagement Strategy")
    lines.append("")
    lines.append("### Reply Targeting")
    lines.append("1. Monitor Tier 1 accounts for relevant posts")
    lines.append("2. Add thoughtful replies that reference our articles when relevant")
    lines.append("3. Quote tweet with added value, not just promotion")
    lines.append("")
    lines.append("### Content Calendar Hooks")
    lines.append("When Tier 1 posts about:")
    lines.append("- CLI tools → Reference Article 1 (CLI is All You Need)")
    lines.append("- Trust/delegation → Reference Article 2 (User-Agent Swarm)")
    lines.append("- Auth/identity for agents → Reference Article 3 (Where is the Agent Hub?)")
    lines.append("- Missing infrastructure → Reference Article 4 (The Missing Protocols)")
    lines.append("")
    lines.append("## Optimal Posting Times (US Central)")
    lines.append("")
    lines.append("| Day | Best Times (CT) | Why |")
    lines.append("|-----|-----------------|-----|")
    lines.append('| **Tuesday** | 8-10am, 12-1pm | Peak weekday engagement |')
    lines.append('| **Wednesday** | 8-10am, 12-1pm | Mid-week sweet spot |')
    lines.append('| **Thursday** | 8-10am, 12-1pm | Good before Friday dropoff |')
    lines.append('| Monday | 9-10am | People catching up |')
    lines.append('| Friday | 9-11am | Before weekend dropoff |')
    lines.append("")
    lines.append("**Avoid:** Weekends, late nights, holidays")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*Auto-generated: {now} — X Social Graph Engine v2*")
    lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Generate ENGAGEMENT_TARGETS.md from database")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help="Output file path")
    parser.add_argument("--top-t2", type=int, default=20,
                        help="Number of T2 accounts to include")
    parser.add_argument("--top-t3", type=int, default=20,
                        help="Number of T3 accounts to include")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print to stdout instead of writing file")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        content = generate_targets_md(conn, top_t2=args.top_t2, top_t3=args.top_t3)

        if args.dry_run:
            print(content)
        else:
            args.output.write_text(content, encoding="utf-8")
            print(f"Generated {args.output} ({len(content)} chars)")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
