#!/usr/bin/env python3
"""B2: Tier 2 extraction — identify top engagers across T1 accounts.

Scans the edges table to find accounts that frequently interact with T1.
Ranks by weighted interaction count and filters by niche relevance.

Usage:
    python scripts/extract_tiers.py                # extract T2 from T1 edges
    python scripts/extract_tiers.py --include-t3   # also extract T3 from T2 edges
    python scripts/extract_tiers.py --min-edges 3  # require at least 3 interactions
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, upsert_account
from scripts.score_tiers import (
    INTERACTION_WEIGHTS,
    calc_niche_relevance,
    score_account,
    insert_tier_score,
)

# Thresholds
MIN_EDGES_T2 = 2      # minimum interactions with T1 to qualify as T2 candidate
MIN_EDGES_T3 = 2      # minimum interactions with T2 to qualify as T3 candidate
MAX_FOLLOWERS = 500000 # exclude mega-accounts (likely not practitioners)
MIN_FOLLOWERS = 50     # exclude very small / likely bot accounts

# Exclude known bots and utility accounts
EXCLUDE_HANDLES = frozenset([
    "threadreaderapp", "readwise", "readwisebot", "tweetdeck",
    "twitterapi", "x", "xdevelopers",
])


def extract_t2(conn, min_edges: int = MIN_EDGES_T2, verbose: bool = False) -> list[dict]:
    """Extract Tier 2 accounts from edges pointing to/from T1 accounts.

    T2 = accounts that frequently engage with T1 accounts, filtered by:
    - Minimum edge count
    - Follower range (practitioners, not mega-accounts)
    - Not already T1
    - Niche relevance check
    """
    # Find all accounts interacting with T1 (both directions)
    exclude_placeholders = ','.join('?' for _ in EXCLUDE_HANDLES)
    rows = conn.execute(f"""
        WITH t1_ids AS (
            SELECT user_id FROM accounts WHERE tier = 'tier1'
        ),
        engagers AS (
            -- People who interact WITH T1 accounts
            SELECT e.from_account as user_id,
                   e.interaction_type,
                   COUNT(*) as cnt
            FROM edges e
            JOIN t1_ids t1 ON e.to_account = t1.user_id
            WHERE e.from_account NOT IN (SELECT user_id FROM t1_ids)
            GROUP BY e.from_account, e.interaction_type

            UNION ALL

            -- T1 accounts that interact WITH this person (reverse signal)
            SELECT e.to_account as user_id,
                   e.interaction_type,
                   COUNT(*) as cnt
            FROM edges e
            JOIN t1_ids t1 ON e.from_account = t1.user_id
            WHERE e.to_account NOT IN (SELECT user_id FROM t1_ids)
            GROUP BY e.to_account, e.interaction_type
        )
        SELECT
            eng.user_id,
            a.handle,
            a.name,
            a.followers_count,
            a.bio,
            a.tier,
            SUM(eng.cnt * CASE eng.interaction_type
                WHEN 'reply' THEN 3.0
                WHEN 'quote' THEN 2.5
                WHEN 'mention' THEN 2.0
                WHEN 'retweet' THEN 1.0
                ELSE 0.5
            END) as weighted_score,
            SUM(eng.cnt) as total_edges,
            GROUP_CONCAT(DISTINCT eng.interaction_type) as interaction_types
        FROM engagers eng
        JOIN accounts a ON a.user_id = eng.user_id
        WHERE a.tier != 'tier1'
          AND a.followers_count BETWEEN ? AND ?
          AND LOWER(a.handle) NOT IN ({exclude_placeholders})
        GROUP BY eng.user_id
        HAVING total_edges >= ?
        ORDER BY weighted_score DESC
    """, (MIN_FOLLOWERS, MAX_FOLLOWERS, *EXCLUDE_HANDLES, min_edges)).fetchall()

    t2_accounts = []
    for row in rows:
        user_id = row["user_id"]
        handle = row["handle"]

        # Skip stubs we couldn't resolve
        if handle.startswith("id:"):
            continue

        # Score the account
        result = score_account(conn, user_id)

        # Only promote to T2 if score meets threshold (>= 20)
        if result["score"] < 20:
            continue

        # Update account tier
        conn.execute(
            "UPDATE accounts SET tier = 'tier2', "
            "engagement_ratio = ?, niche_relevance = ?, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE user_id = ? AND tier NOT IN ('tier1', 'tier2')",
            (result["engagement_ratio"], result["niche_relevance"], user_id))

        # Store tier score
        insert_tier_score(
            conn,
            account_id=user_id,
            calculated_tier="tier2",
            score=result["score"],
            engagement_ratio=result["engagement_ratio"],
            niche_relevance=result["niche_relevance"],
            factors=result["factors"],
        )

        t2_accounts.append({
            "user_id": user_id,
            "handle": handle,
            "name": row["name"],
            "followers": row["followers_count"],
            "weighted_score": row["weighted_score"],
            "total_edges": row["total_edges"],
            "interactions": row["interaction_types"],
            "tier_score": result["score"],
        })

        if verbose:
            print(f"  T2: @{handle} — edges={row['total_edges']} "
                  f"weighted={row['weighted_score']:.1f} "
                  f"tier_score={result['score']:.1f} "
                  f"followers={row['followers_count']:,}")

    conn.commit()
    return t2_accounts


def extract_t3(conn, min_edges: int = MIN_EDGES_T3, verbose: bool = False) -> list[dict]:
    """Extract Tier 3 accounts from edges pointing to/from T2 accounts."""
    exclude_placeholders = ','.join('?' for _ in EXCLUDE_HANDLES)
    rows = conn.execute(f"""
        WITH t2_ids AS (
            SELECT user_id FROM accounts WHERE tier = 'tier2'
        ),
        engagers AS (
            SELECT e.from_account as user_id,
                   COUNT(*) as cnt
            FROM edges e
            JOIN t2_ids t2 ON e.to_account = t2.user_id
            WHERE e.from_account NOT IN (
                SELECT user_id FROM accounts WHERE tier IN ('tier1', 'tier2')
            )
            GROUP BY e.from_account
        )
        SELECT
            eng.user_id,
            a.handle,
            a.name,
            a.followers_count,
            eng.cnt as total_edges
        FROM engagers eng
        JOIN accounts a ON a.user_id = eng.user_id
        WHERE a.tier NOT IN ('tier1', 'tier2')
          AND a.followers_count BETWEEN ? AND ?
          AND LOWER(a.handle) NOT IN ({exclude_placeholders})
          AND eng.cnt >= ?
        ORDER BY eng.cnt DESC
        LIMIT 200
    """, (MIN_FOLLOWERS, MAX_FOLLOWERS, *EXCLUDE_HANDLES, min_edges)).fetchall()

    t3_accounts = []
    for row in rows:
        if row["handle"].startswith("id:"):
            continue

        conn.execute(
            "UPDATE accounts SET tier = 'tier3', "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE user_id = ? AND tier NOT IN ('tier1', 'tier2', 'tier3')",
            (row["user_id"],))

        t3_accounts.append({
            "user_id": row["user_id"],
            "handle": row["handle"],
            "followers": row["followers_count"],
            "edges": row["total_edges"],
        })

        if verbose:
            print(f"  T3: @{row['handle']} — edges={row['total_edges']} "
                  f"followers={row['followers_count']:,}")

    conn.commit()
    return t3_accounts


def main():
    parser = argparse.ArgumentParser(description="Extract T2/T3 accounts from engagement graph")
    parser.add_argument("--include-t3", action="store_true", help="Also extract T3")
    parser.add_argument("--min-edges", type=int, default=MIN_EDGES_T2, help="Min edges for T2")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        print("Extracting Tier 2 accounts from T1 engagement graph...")
        t2 = extract_t2(conn, min_edges=args.min_edges, verbose=args.verbose)
        print(f"\nT2 extraction: {len(t2)} accounts identified")

        if t2:
            top5 = sorted(t2, key=lambda x: x["tier_score"], reverse=True)[:5]
            print("\nTop 5 T2 accounts:")
            for i, a in enumerate(top5, 1):
                print(f"  {i}. @{a['handle']} — score={a['tier_score']:.1f} "
                      f"edges={a['total_edges']} followers={a['followers']:,}")

        if args.include_t3:
            print("\n\nExtracting Tier 3 accounts from T2 engagement graph...")
            t3 = extract_t3(conn, verbose=args.verbose)
            print(f"\nT3 extraction: {len(t3)} accounts identified")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
