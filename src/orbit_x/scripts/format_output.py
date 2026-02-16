#!/usr/bin/env python3
"""C6: Output formatting — Telegram-ready ranked lists per lens.

Formats scoring output in two modes:
1. Telegram markdown (no @mentions, profile links instead)
2. CLI table output

Callable from CLI, cron, and API.

Usage:
    python scripts/format_output.py                    # all lenses, CLI table
    python scripts/format_output.py --telegram         # Telegram markdown
    python scripts/format_output.py --lens corpus      # single lens
    python scripts/format_output.py --top 5            # top 5 per lens
    python scripts/format_output.py --opportunities    # engagement opportunities
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, get_pending_opportunities

TWEET_URL = "https://x.com/{handle}/status/{tweet_id}"
PROFILE_URL = "https://x.com/{handle}"


def _truncate(text: str, max_len: int = 100) -> str:
    """Truncate text with ellipsis."""
    text = text.replace("\n", " ").strip()
    return text[:max_len] + "..." if len(text) > max_len else text


def format_lens_cli(conn, lens: str, limit: int = 5) -> str:
    """Format a single lens as CLI table output."""
    rows = conn.execute("""
        SELECT cs.tweet_id, cs.score, cs.rank, cs.article_id, cs.factors_json,
               t.text, t.created_at as tweet_created,
               t.likes_count, t.retweets_count, t.replies_count,
               a.handle, a.tier, a.followers_count
        FROM content_scores cs
        JOIN tweets t ON t.tweet_id = cs.tweet_id
        JOIN accounts a ON a.user_id = t.author_id
        WHERE cs.lens = ?
          AND cs.scoring_run_id = (
              SELECT MAX(scoring_run_id) FROM content_scores WHERE lens = ?
          )
        ORDER BY cs.score DESC
        LIMIT ?
    """, (lens, lens, limit)).fetchall()

    if not rows:
        return f"  {lens.upper()} LENS: (no scores yet)\n"

    lines = []
    lines.append(f"{'='*60}")
    lines.append(f"  {lens.upper()} LENS — Top {limit}")
    lines.append(f"{'='*60}")

    for i, r in enumerate(rows, 1):
        text = _truncate(r["text"], 90)
        engagement = (r["likes_count"] + r["retweets_count"] +
                      r["replies_count"])
        lines.append(
            f"  {i}. [{r['score']:.1f}] @{r['handle']} "
            f"({r['tier']}, {r['followers_count']:,} flw)")
        lines.append(f"     {text}")
        lines.append(
            f"     {r['likes_count']}♥ {r['retweets_count']}🔄 "
            f"{r['replies_count']}💬")
        if lens == "article" and r["article_id"]:
            art_name = Path(r["article_id"]).stem.replace("-", " ").title()
            lines.append(f"     📄 {art_name}")
        lines.append("")

    return "\n".join(lines)


def format_lens_telegram(conn, lens: str, limit: int = 5) -> str:
    """Format a single lens as Telegram-ready markdown.

    Rules:
    - No @mentions (use profile links instead)
    - Telegram MarkdownV2 compatible
    - Include direct tweet links
    """
    rows = conn.execute("""
        SELECT cs.tweet_id, cs.score, cs.rank, cs.article_id,
               t.text, t.created_at as tweet_created,
               t.likes_count, t.retweets_count, t.replies_count,
               a.handle, a.tier, a.followers_count
        FROM content_scores cs
        JOIN tweets t ON t.tweet_id = cs.tweet_id
        JOIN accounts a ON a.user_id = t.author_id
        WHERE cs.lens = ?
          AND cs.scoring_run_id = (
              SELECT MAX(scoring_run_id) FROM content_scores WHERE lens = ?
          )
        ORDER BY cs.score DESC
        LIMIT ?
    """, (lens, lens, limit)).fetchall()

    if not rows:
        return f"*{lens.upper()} LENS*: No scores yet\n"

    emoji = {"corpus": "📚", "article": "📄", "ambient": "🌐", "velocity": "🚀"}
    lines = []
    lines.append(f"{emoji.get(lens, '📊')} *{lens.upper()} LENS*\n")

    for i, r in enumerate(rows, 1):
        text = _truncate(r["text"], 80)
        # Escape Telegram special characters
        text = _escape_telegram(text)
        profile = PROFILE_URL.format(handle=r["handle"])
        tweet = TWEET_URL.format(handle=r["handle"], tweet_id=r["tweet_id"])

        tier_emoji = {"tier1": "🟢", "tier2": "🔵", "tier3": "⚪"}.get(
            r["tier"], "⚫")

        lines.append(
            f"{i}\\. \\[{r['score']:.1f}\\] "
            f"[{_escape_telegram(r['handle'])}]({profile}) "
            f"{tier_emoji}")
        lines.append(f"   {text}")
        lines.append(
            f"   {r['likes_count']}❤️ {r['retweets_count']}🔁 "
            f"{r['replies_count']}💬 "
            f"[link]({tweet})")

        if lens == "article" and r["article_id"]:
            art_name = Path(r["article_id"]).stem.replace("-", " ").title()
            lines.append(f"   📄 {_escape_telegram(art_name)}")
        lines.append("")

    return "\n".join(lines)


def format_opportunities_cli(conn, limit: int = 10) -> str:
    """Format engagement opportunities as CLI table."""
    opps = get_pending_opportunities(conn, limit=limit)
    if not opps:
        return "No pending engagement opportunities.\n"

    lines = []
    lines.append(f"{'='*60}")
    lines.append(f"  ENGAGEMENT OPPORTUNITIES — Top {limit}")
    lines.append(f"{'='*60}")

    for i, o in enumerate(opps, 1):
        text = _truncate(o["tweet_text"], 90)
        lines.append(
            f"  {i}. [{o['score']:.1f}] @{o['handle']} "
            f"({o['tier']}, {o['followers_count']:,} flw)")
        lines.append(f"     {text}")
        if o["reason"]:
            lines.append(f"     Why: {o['reason']}")
        lines.append("")

    return "\n".join(lines)


def format_opportunities_telegram(conn, limit: int = 10) -> str:
    """Format engagement opportunities as Telegram markdown."""
    opps = get_pending_opportunities(conn, limit=limit)
    if not opps:
        return "No pending engagement opportunities\\.\n"

    lines = []
    lines.append("🎯 *ENGAGEMENT OPPORTUNITIES*\n")

    for i, o in enumerate(opps, 1):
        text = _truncate(o["tweet_text"], 80)
        text = _escape_telegram(text)
        profile = PROFILE_URL.format(handle=o["handle"])
        tweet = TWEET_URL.format(handle=o["handle"], tweet_id=o["tweet_id"])

        tier_emoji = {"tier1": "🟢", "tier2": "🔵", "tier3": "⚪"}.get(
            o["tier"], "⚫")

        lines.append(
            f"{i}\\. \\[{o['score']:.1f}\\] "
            f"[{_escape_telegram(o['handle'])}]({profile}) "
            f"{tier_emoji}")
        lines.append(f"   {text}")
        if o["reason"]:
            lines.append(f"   💡 {_escape_telegram(o['reason'])}")
        lines.append(f"   [Open tweet]({tweet})")
        lines.append("")

    return "\n".join(lines)


def format_full_report(conn, limit: int = 5, telegram: bool = False) -> str:
    """Format a full report across all lenses + opportunities."""
    format_fn = format_lens_telegram if telegram else format_lens_cli
    opp_fn = format_opportunities_telegram if telegram else format_opportunities_cli

    parts = []

    # Header
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if telegram:
        parts.append(f"📊 *X Social Graph Report*\n_{_escape_telegram(now)}_\n")
    else:
        parts.append(f"X Social Graph Engine v2 — Report ({now})\n")

    # Each lens
    for lens in ["corpus", "article", "ambient", "velocity"]:
        parts.append(format_fn(conn, lens, limit=limit))

    # Opportunities
    parts.append(opp_fn(conn, limit=limit))

    return "\n".join(parts)


def _escape_telegram(text: str) -> str:
    """Escape special characters for Telegram MarkdownV2."""
    special = r"_*[]()~`>#+-=|{}.!"
    result = []
    for ch in text:
        if ch in special:
            result.append(f"\\{ch}")
        else:
            result.append(ch)
    return "".join(result)


def main():
    parser = argparse.ArgumentParser(description="Format scoring output")
    parser.add_argument("--telegram", action="store_true",
                        help="Output Telegram-ready markdown")
    parser.add_argument("--lens", choices=["corpus", "article", "ambient", "velocity"],
                        help="Single lens (default: all)")
    parser.add_argument("--top", type=int, default=5,
                        help="Top N results per lens")
    parser.add_argument("--opportunities", action="store_true",
                        help="Show engagement opportunities only")
    parser.add_argument("--full", action="store_true",
                        help="Full report (all lenses + opportunities)")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        if args.full or (not args.lens and not args.opportunities):
            print(format_full_report(conn, limit=args.top, telegram=args.telegram))
        elif args.opportunities:
            if args.telegram:
                print(format_opportunities_telegram(conn, limit=args.top))
            else:
                print(format_opportunities_cli(conn, limit=args.top))
        elif args.lens:
            if args.telegram:
                print(format_lens_telegram(conn, args.lens, limit=args.top))
            else:
                print(format_lens_cli(conn, args.lens, limit=args.top))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
