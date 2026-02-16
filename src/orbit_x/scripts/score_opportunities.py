#!/usr/bin/env python3
"""B5: Engagement opportunity scorer — rank tweets worth responding to.

Combines lens scores with account-level signals to identify the best
tweets for Kyle to engage with right now.

Factors:
1. Content alignment (from four-lens scores)
2. Author tier and relationship strength
3. Tweet freshness and engagement velocity
4. Conversation depth (is it a thread worth jumping into?)
5. Strategic value (author follower count, engagement ratio)

Usage:
    python scripts/score_opportunities.py           # score new opportunities
    python scripts/score_opportunities.py --top 10  # show top 10
    python scripts/score_opportunities.py --days 3  # only last 3 days
"""

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, insert_opportunity

# Scoring weights for opportunity ranking
WEIGHTS = {
    "content_alignment": 0.30,   # avg of four lens scores
    "author_tier": 0.20,         # T1 > T2 > T3
    "freshness": 0.15,           # exponential decay
    "engagement_velocity": 0.15, # likes+replies per hour
    "strategic_value": 0.10,     # follower count, engagement ratio
    "conversation_depth": 0.10,  # reply chains are more valuable
}

TIER_SCORES = {"tier1": 100, "tier2": 70, "tier3": 40, "watchlist": 20, "unknown": 10, "ignore": 0}


def score_opportunity(conn, tweet: dict) -> dict:
    """Score a single tweet as an engagement opportunity."""
    tweet_id = tweet["tweet_id"]
    author_id = tweet["author_id"]

    # 1. Content alignment: average of lens scores
    lens_rows = conn.execute("""
        SELECT lens, score FROM content_scores
        WHERE tweet_id = ?
          AND scoring_run_id = (SELECT MAX(scoring_run_id) FROM content_scores)
    """, (tweet_id,)).fetchall()

    lens_scores = {r["lens"]: r["score"] for r in lens_rows}
    content_score = sum(lens_scores.values()) / max(len(lens_scores), 1)

    # 2. Author tier
    tier = tweet.get("tier", "unknown")
    tier_score = TIER_SCORES.get(tier, 10)

    # 3. Freshness (exponential decay, hours-based)
    freshness_score = 50.0  # default
    try:
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                     "%a %b %d %H:%M:%S %z %Y"):
            try:
                created = datetime.strptime(tweet["created_at"], fmt)
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        else:
            created = None

        if created:
            hours_ago = (datetime.now(timezone.utc) - created).total_seconds() / 3600
            freshness_score = 100 * math.exp(-0.05 * hours_ago)
    except Exception:
        pass

    # 4. Engagement velocity (engagement per hour since posting)
    total_eng = (tweet.get("likes_count", 0) + tweet.get("replies_count", 0) +
                 tweet.get("retweets_count", 0) + tweet.get("quotes_count", 0))
    hours = max(1, (datetime.now(timezone.utc) - created).total_seconds() / 3600) if created else 24
    eng_per_hour = total_eng / hours
    velocity_score = min(100, eng_per_hour * 10)

    # 5. Strategic value (follower-weighted)
    followers = tweet.get("followers_count", 0)
    strategic_score = min(100, 20 * math.log10(1 + followers / 100)) if followers > 0 else 0

    # 6. Conversation depth
    is_reply = tweet.get("tweet_type") == "reply"
    is_quote = tweet.get("tweet_type") == "quote"
    depth_score = 80 if is_reply else (60 if is_quote else 40)

    # Composite score
    composite = (
        content_score * WEIGHTS["content_alignment"] +
        tier_score * WEIGHTS["author_tier"] +
        freshness_score * WEIGHTS["freshness"] +
        velocity_score * WEIGHTS["engagement_velocity"] +
        strategic_score * WEIGHTS["strategic_value"] +
        depth_score * WEIGHTS["conversation_depth"]
    )

    # Build reason string
    reasons = []
    if content_score > 30:
        top_lens = max(lens_scores, key=lens_scores.get) if lens_scores else "none"
        reasons.append(f"High {top_lens} alignment ({content_score:.0f})")
    if tier in ("tier1", "tier2"):
        reasons.append(f"{tier} account")
    if velocity_score > 50:
        reasons.append(f"High velocity ({eng_per_hour:.0f}/hr)")
    if freshness_score > 80:
        reasons.append("Fresh (< 1h)")
    reason = "; ".join(reasons) if reasons else "General opportunity"

    return {
        "tweet_id": tweet_id,
        "author_id": author_id,
        "score": round(composite, 2),
        "reason": reason,
        "factors": {
            "content_alignment": round(content_score, 2),
            "author_tier": tier_score,
            "freshness": round(freshness_score, 2),
            "engagement_velocity": round(velocity_score, 2),
            "strategic_value": round(strategic_score, 2),
            "conversation_depth": depth_score,
            "lens_scores": lens_scores,
        },
        "handle": tweet.get("handle"),
        "text": tweet.get("text"),
        "tier": tier,
        "followers": followers,
    }


def main():
    parser = argparse.ArgumentParser(description="Score engagement opportunities")
    parser.add_argument("--days", type=int, default=3, help="Score tweets from last N days")
    parser.add_argument("--top", type=int, default=10, help="Show top N opportunities")
    parser.add_argument("--min-score", type=float, default=20, help="Min score to store")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        # Get recent tweets with account info
        tweets = conn.execute("""
            SELECT t.tweet_id, t.author_id, t.text, t.created_at, t.tweet_type,
                   t.likes_count, t.retweets_count, t.replies_count, t.quotes_count,
                   a.handle, a.tier, a.followers_count, a.engagement_ratio
            FROM tweets t
            JOIN accounts a ON a.user_id = t.author_id
            WHERE t.tweet_type IN ('original', 'quote', 'reply')
              AND t.created_at >= datetime('now', ? || ' days')
              AND LENGTH(t.text) > 30
            ORDER BY t.created_at DESC
        """, (f"-{args.days}",)).fetchall()

        if not tweets:
            print("No recent tweets to score.")
            return

        print(f"Scoring {len(tweets)} tweets for engagement opportunities...\n")

        results = []
        for tw in tweets:
            tw_dict = dict(tw)
            result = score_opportunity(conn, tw_dict)
            if result["score"] >= args.min_score:
                results.append(result)
                insert_opportunity(
                    conn,
                    tweet_id=result["tweet_id"],
                    author_id=result["author_id"],
                    score=result["score"],
                    reason=result["reason"],
                )

        conn.commit()
        results.sort(key=lambda x: x["score"], reverse=True)

        print(f"Found {len(results)} opportunities above {args.min_score} score threshold.\n")
        print(f"Top {min(args.top, len(results))} engagement opportunities:")
        print(f"{'='*70}")

        for i, r in enumerate(results[:args.top], 1):
            text = r["text"][:90] + "..." if len(r["text"]) > 90 else r["text"]
            print(f"\n{i}. [{r['score']:.1f}] @{r['handle']} ({r['tier']}, "
                  f"{r['followers']:,} followers)")
            print(f"   {text}")
            print(f"   Why: {r['reason']}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
