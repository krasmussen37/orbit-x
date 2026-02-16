#!/usr/bin/env python3
"""B1: Tier scoring algorithm — engagement ratio + niche relevance.

Scores accounts based on:
1. Engagement ratio: avg(likes+retweets+replies+quotes) / followers_count
2. Niche relevance: bio keyword matching against target topics
3. Interaction frequency: how often they interact with T1 accounts
4. Recency: time since last activity

Usage:
    python scripts/score_tiers.py               # score all known accounts
    python scripts/score_tiers.py --tier tier2   # score only T2 accounts
    python scripts/score_tiers.py --handle karpathy  # score single account
"""

import argparse
import json
import math
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import (
    get_connection,
    get_db_path,
    init_db,
    insert_tier_score,
    get_account_by_handle,
)

# Niche keywords and their weights — tuned for Kyle's AI/dev tooling niche
NICHE_KEYWORDS = {
    # Core topics (high weight)
    "agent": 3.0, "agents": 3.0, "ai agent": 4.0,
    "mcp": 4.0, "model context protocol": 4.0,
    "claude": 3.0, "anthropic": 3.0,
    "workflow": 2.5, "automation": 2.5,
    "cli": 2.5, "developer tool": 3.0, "devtool": 3.0,
    "llm": 3.0, "large language model": 3.0,
    # Secondary topics
    "api": 1.5, "sdk": 2.0, "framework": 1.5,
    "open source": 2.0, "oss": 2.0, "github": 1.5,
    "startup": 1.5, "saas": 1.5, "indie": 1.5,
    "python": 1.5, "typescript": 1.5, "rust": 1.5,
    "prompt": 2.0, "rag": 2.5, "embeddings": 2.0,
    "gpt": 2.0, "openai": 2.0, "gemini": 1.5,
    "tool use": 3.0, "function calling": 2.5,
    # Tertiary
    "machine learning": 1.0, "ml": 1.0, "deep learning": 1.0,
    "neural": 1.0, "transformer": 1.5,
    "coding": 1.0, "engineering": 1.0, "software": 1.0,
}

# Interaction type weights for frequency scoring
INTERACTION_WEIGHTS = {
    "reply": 3.0,
    "quote": 2.5,
    "retweet": 1.0,
    "mention": 2.0,
    "like": 0.5,
    "follow": 0.5,
    "bookmark": 0.3,
}

# Scoring parameters
ENGAGEMENT_RATIO_WEIGHT = 0.30
NICHE_RELEVANCE_WEIGHT = 0.25
INTERACTION_FREQ_WEIGHT = 0.30
RECENCY_WEIGHT = 0.15

# Tier thresholds (scores are 0-100)
TIER_THRESHOLDS = {
    "tier1": 75,
    "tier2": 45,
    "tier3": 20,
    "watchlist": 10,
}


def calc_engagement_ratio(conn, user_id: str) -> float:
    """Calculate engagement ratio: avg engagement per tweet / followers.

    Returns a 0-100 score where higher = better engagement relative to audience.
    """
    row = conn.execute("""
        SELECT
            a.followers_count,
            COUNT(t.tweet_id) as tweet_count,
            AVG(t.likes_count + t.retweets_count + t.replies_count + t.quotes_count) as avg_engagement,
            AVG(COALESCE(t.impressions_count, 0)) as avg_impressions
        FROM accounts a
        LEFT JOIN tweets t ON t.author_id = a.user_id
            AND t.tweet_type IN ('original', 'reply', 'quote')
            AND t.created_at >= datetime('now', '-30 days')
        WHERE a.user_id = ?
        GROUP BY a.user_id
    """, (user_id,)).fetchone()

    if not row or not row["followers_count"] or row["followers_count"] == 0:
        return 0.0

    followers = row["followers_count"]
    avg_eng = row["avg_engagement"] or 0.0
    tweet_count = row["tweet_count"] or 0

    if tweet_count == 0:
        return 0.0

    # Engagement rate: avg engagement / followers
    # Typical good rate is 1-5%, exceptional is 5%+
    raw_ratio = (avg_eng / followers) * 100

    # Logarithmic scaling to handle wide range (0.01% to 20%+)
    if raw_ratio <= 0:
        return 0.0
    score = min(100, 20 * math.log10(1 + raw_ratio * 10))
    return round(score, 2)


def calc_niche_relevance(conn, user_id: str) -> float:
    """Calculate niche relevance from bio keywords and tweet content.

    Returns a 0-100 score where higher = more relevant to Kyle's niche.
    """
    acct = conn.execute(
        "SELECT bio, name FROM accounts WHERE user_id = ?", (user_id,)
    ).fetchone()

    if not acct:
        return 0.0

    bio = (acct["bio"] or "").lower()
    name = (acct["name"] or "").lower()
    combined = f"{bio} {name}"

    # Keyword matching with weights
    total_weight = 0.0
    matched = []
    for keyword, weight in NICHE_KEYWORDS.items():
        if keyword.lower() in combined:
            total_weight += weight
            matched.append(keyword)

    # Also check recent tweet content for topic signals
    tweets = conn.execute("""
        SELECT text FROM tweets
        WHERE author_id = ? AND tweet_type IN ('original', 'quote')
        ORDER BY created_at DESC LIMIT 20
    """, (user_id,)).fetchall()

    tweet_text = " ".join(t["text"].lower() for t in tweets)
    for keyword, weight in NICHE_KEYWORDS.items():
        if keyword.lower() in tweet_text and keyword not in matched:
            total_weight += weight * 0.5  # tweet content weighted less than bio

    # Normalize: max realistic score ~30 weight points → 100
    score = min(100, (total_weight / 30) * 100)
    return round(score, 2)


def calc_interaction_frequency(conn, user_id: str) -> float:
    """Calculate weighted interaction frequency with T1 accounts.

    Returns a 0-100 score where higher = more interaction with the T1 network.
    """
    rows = conn.execute("""
        SELECT e.interaction_type, COUNT(*) as cnt
        FROM edges e
        JOIN accounts a ON a.user_id = e.to_account AND a.tier = 'tier1'
        WHERE e.from_account = ?
          AND e.timestamp >= datetime('now', '-30 days')
        GROUP BY e.interaction_type
    """, (user_id,)).fetchall()

    if not rows:
        # Also check reverse direction (T1 accounts interacting with this user)
        rows = conn.execute("""
            SELECT e.interaction_type, COUNT(*) as cnt
            FROM edges e
            JOIN accounts a ON a.user_id = e.from_account AND a.tier = 'tier1'
            WHERE e.to_account = ?
              AND e.timestamp >= datetime('now', '-30 days')
            GROUP BY e.interaction_type
        """, (user_id,)).fetchall()
        if not rows:
            return 0.0

    weighted_sum = 0.0
    for row in rows:
        weight = INTERACTION_WEIGHTS.get(row["interaction_type"], 1.0)
        weighted_sum += row["cnt"] * weight

    # Normalize: 50 weighted interactions in 30 days → score of 100
    score = min(100, (weighted_sum / 50) * 100)
    return round(score, 2)


def calc_recency(conn, user_id: str) -> float:
    """Calculate recency score based on last activity.

    Returns a 0-100 score where higher = more recent activity.
    """
    row = conn.execute("""
        SELECT MAX(created_at) as last_tweet
        FROM tweets
        WHERE author_id = ?
    """, (user_id,)).fetchone()

    if not row or not row["last_tweet"]:
        return 0.0

    try:
        # Parse ISO format or Twitter format
        last_str = row["last_tweet"]
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                     "%a %b %d %H:%M:%S %z %Y"):
            try:
                last = datetime.strptime(last_str, fmt)
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        else:
            return 0.0

        now = datetime.now(timezone.utc)
        days_ago = (now - last).total_seconds() / 86400

        # Exponential decay: full score at 0 days, ~50 at 7 days, ~0 at 30+
        if days_ago <= 0:
            return 100.0
        score = 100 * math.exp(-0.1 * days_ago)
        return round(max(0, score), 2)

    except Exception:
        return 0.0


def classify_tier(score: float) -> str:
    """Classify an account into a tier based on composite score."""
    if score >= TIER_THRESHOLDS["tier1"]:
        return "tier1"
    elif score >= TIER_THRESHOLDS["tier2"]:
        return "tier2"
    elif score >= TIER_THRESHOLDS["tier3"]:
        return "tier3"
    elif score >= TIER_THRESHOLDS["watchlist"]:
        return "watchlist"
    else:
        return "ignore"


def score_account(conn, user_id: str) -> dict:
    """Compute full tier score for one account."""
    er = calc_engagement_ratio(conn, user_id)
    nr = calc_niche_relevance(conn, user_id)
    ifreq = calc_interaction_frequency(conn, user_id)
    rec = calc_recency(conn, user_id)

    composite = (
        er * ENGAGEMENT_RATIO_WEIGHT +
        nr * NICHE_RELEVANCE_WEIGHT +
        ifreq * INTERACTION_FREQ_WEIGHT +
        rec * RECENCY_WEIGHT
    )
    composite = round(composite, 2)

    tier = classify_tier(composite)

    factors = {
        "engagement_ratio": er,
        "niche_relevance": nr,
        "interaction_frequency": ifreq,
        "recency": rec,
        "weights": {
            "engagement_ratio": ENGAGEMENT_RATIO_WEIGHT,
            "niche_relevance": NICHE_RELEVANCE_WEIGHT,
            "interaction_frequency": INTERACTION_FREQ_WEIGHT,
            "recency": RECENCY_WEIGHT,
        },
    }

    return {
        "user_id": user_id,
        "score": composite,
        "tier": tier,
        "engagement_ratio": er,
        "niche_relevance": nr,
        "factors": factors,
    }


def run_scoring(conn, accounts: list[tuple], verbose: bool = False):
    """Score a list of (user_id, handle) pairs and store results."""
    results = []
    for user_id, handle in accounts:
        result = score_account(conn, user_id)
        result["handle"] = handle

        # Store in tier_scores table
        insert_tier_score(
            conn,
            account_id=user_id,
            calculated_tier=result["tier"],
            score=result["score"],
            engagement_ratio=result["engagement_ratio"],
            niche_relevance=result["niche_relevance"],
            factors=result["factors"],
        )

        # Update account tier if it changed (don't demote T1 curated accounts)
        current = conn.execute(
            "SELECT tier FROM accounts WHERE user_id = ?", (user_id,)
        ).fetchone()
        if current and current["tier"] != "tier1":
            conn.execute(
                "UPDATE accounts SET tier = ?, engagement_ratio = ?, "
                "niche_relevance = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE user_id = ?",
                (result["tier"], result["engagement_ratio"],
                 result["niche_relevance"], user_id))

        results.append(result)

        if verbose:
            print(f"  @{handle}: score={result['score']:.1f} tier={result['tier']} "
                  f"(er={result['engagement_ratio']:.1f} nr={result['niche_relevance']:.1f} "
                  f"if={result['factors']['interaction_frequency']:.1f} "
                  f"rec={result['factors']['recency']:.1f})")

    conn.commit()
    return results


def main():
    parser = argparse.ArgumentParser(description="Score accounts for tier classification")
    parser.add_argument("--handle", help="Score a single account by handle")
    parser.add_argument("--tier", help="Score only accounts in this tier")
    parser.add_argument("--all", action="store_true", help="Score all accounts")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        if args.handle:
            acct = get_account_by_handle(conn, args.handle)
            if not acct:
                raise SystemExit(f"Account not found: {args.handle}")
            accounts = [(acct["user_id"], acct["handle"])]
        elif args.tier:
            rows = conn.execute(
                "SELECT user_id, handle FROM accounts WHERE tier = ? ORDER BY handle",
                (args.tier,)).fetchall()
            accounts = [(r["user_id"], r["handle"]) for r in rows]
        elif args.all:
            rows = conn.execute(
                "SELECT user_id, handle FROM accounts ORDER BY handle"
            ).fetchall()
            accounts = [(r["user_id"], r["handle"]) for r in rows]
        else:
            # Default: score non-T1 accounts that have tweets
            rows = conn.execute("""
                SELECT DISTINCT a.user_id, a.handle
                FROM accounts a
                JOIN tweets t ON t.author_id = a.user_id
                WHERE a.tier != 'tier1'
                ORDER BY a.handle
            """).fetchall()
            accounts = [(r["user_id"], r["handle"]) for r in rows]

        print(f"Scoring {len(accounts)} account(s)...")
        results = run_scoring(conn, accounts, verbose=args.verbose or len(accounts) <= 30)

        # Summary
        tier_counts = {}
        for r in results:
            tier_counts[r["tier"]] = tier_counts.get(r["tier"], 0) + 1

        print(f"\nResults: {len(results)} accounts scored")
        for tier in ["tier1", "tier2", "tier3", "watchlist", "ignore"]:
            if tier in tier_counts:
                print(f"  {tier}: {tier_counts[tier]}")

        # Show top 10
        top = sorted(results, key=lambda x: x["score"], reverse=True)[:10]
        if top:
            print("\nTop 10:")
            for i, r in enumerate(top, 1):
                print(f"  {i}. @{r['handle']} — {r['score']:.1f} ({r['tier']})")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
