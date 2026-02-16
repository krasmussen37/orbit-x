#!/usr/bin/env python3
"""E8: Connective value scoring — rank T1 by downstream network quality.

T1 accounts are scored not just by their own engagement, but by the
quality of the network they bring. A T1 account with high connective
value attracts engaged, niche-relevant T2/T3 accounts.

Factors:
1. Number of unique T2/T3 engagers they attract
2. Average quality of those engagers (engagement ratio, niche relevance)
3. Diversity of interaction types (replies > retweets)
4. Network exclusivity (engagers that ONLY appear in this T1's orbit)

Usage:
    python scripts/connective_value.py           # score all T1 accounts
    python scripts/connective_value.py --handle bcherny
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db


def score_connective_value(conn, user_id: str) -> dict:
    """Score a T1 account's connective value."""
    # 1. Unique engagers (non-T1 accounts interacting with this T1)
    engagers = conn.execute("""
        SELECT DISTINCT e.from_account as uid, a.handle, a.tier,
               a.followers_count, a.engagement_ratio, a.niche_relevance
        FROM edges e
        JOIN accounts a ON a.user_id = e.from_account
        WHERE e.to_account = ?
          AND a.tier != 'tier1'
          AND a.handle NOT LIKE 'id:%'
    """, (user_id,)).fetchall()

    if not engagers:
        return {"user_id": user_id, "connective_score": 0, "engager_count": 0,
                "avg_quality": 0, "exclusive_count": 0}

    # 2. Average quality of engagers
    quality_scores = []
    for eng in engagers:
        er = eng["engagement_ratio"] or 0
        nr = eng["niche_relevance"] or 0
        quality_scores.append(er * 0.5 + nr * 0.5)
    avg_quality = sum(quality_scores) / len(quality_scores) if quality_scores else 0

    # 3. Interaction type diversity
    types = conn.execute("""
        SELECT DISTINCT interaction_type FROM edges
        WHERE to_account = ? AND from_account != ?
    """, (user_id, user_id)).fetchall()
    type_diversity = len(types)

    # 4. Network exclusivity (engagers unique to this T1)
    exclusive = 0
    for eng in engagers:
        other_t1 = conn.execute("""
            SELECT COUNT(DISTINCT e.to_account) as cnt
            FROM edges e
            JOIN accounts a ON a.user_id = e.to_account AND a.tier = 'tier1'
            WHERE e.from_account = ? AND e.to_account != ?
        """, (eng["uid"], user_id)).fetchone()
        if other_t1["cnt"] == 0:
            exclusive += 1

    exclusivity_ratio = exclusive / len(engagers) if engagers else 0

    # Composite connective value (0-100)
    engager_score = min(100, len(engagers) * 2)  # 50 engagers = 100
    diversity_score = min(100, type_diversity * 20)  # 5 types = 100
    exclusivity_score = exclusivity_ratio * 100

    connective = (
        engager_score * 0.30 +
        avg_quality * 0.30 +
        diversity_score * 0.15 +
        exclusivity_score * 0.25
    )

    return {
        "user_id": user_id,
        "connective_score": round(connective, 2),
        "engager_count": len(engagers),
        "avg_quality": round(avg_quality, 2),
        "type_diversity": type_diversity,
        "exclusive_count": exclusive,
        "exclusivity_ratio": round(exclusivity_ratio, 2),
    }


def main():
    parser = argparse.ArgumentParser(description="Score T1 connective value")
    parser.add_argument("--handle", help="Score single T1 account")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        if args.handle:
            acct = conn.execute(
                "SELECT user_id, handle FROM accounts WHERE handle = ?",
                (args.handle,)).fetchone()
            if not acct:
                raise SystemExit(f"Account not found: {args.handle}")
            accounts = [(acct["user_id"], acct["handle"])]
        else:
            rows = conn.execute(
                "SELECT user_id, handle FROM accounts WHERE tier = 'tier1' ORDER BY handle"
            ).fetchall()
            accounts = [(r["user_id"], r["handle"]) for r in rows]

        if not accounts:
            print("No T1 accounts found.")
            return

        print(f"Scoring connective value for {len(accounts)} T1 account(s)...\n")
        results = []

        for user_id, handle in accounts:
            result = score_connective_value(conn, user_id)
            result["handle"] = handle
            results.append(result)

            # Store as metadata in tier_scores
            conn.execute("""
                UPDATE tier_scores SET factors_json = json_set(
                    factors_json,
                    '$.connective_value', ?,
                    '$.engager_count', ?,
                    '$.exclusivity_ratio', ?
                )
                WHERE account_id = ? AND id = (
                    SELECT MAX(id) FROM tier_scores WHERE account_id = ?
                )
            """, (result["connective_score"], result["engager_count"],
                  result["exclusivity_ratio"], user_id, user_id))

        conn.commit()
        results.sort(key=lambda x: x["connective_score"], reverse=True)

        print(f"{'Handle':<20} {'Score':>6} {'Engagers':>9} {'Avg Qual':>9} "
              f"{'Exclusive':>10} {'Types':>6}")
        print("-" * 70)
        for r in results:
            print(f"@{r['handle']:<19} {r['connective_score']:>6.1f} "
                  f"{r['engager_count']:>9} {r['avg_quality']:>9.1f} "
                  f"{r['exclusive_count']:>10} {r['type_diversity']:>6}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
