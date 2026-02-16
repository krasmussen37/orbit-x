#!/usr/bin/env python3
"""E10: T1 change recommendation engine — promote/demote suggestions.

Analyzes the graph to recommend T1 list changes:
- DEMOTE: T1 accounts with declining niche relevance or engagement
- PROMOTE: T2/T3 accounts with rising scores and high connective value

Never auto-changes T1 — recommendations only, Kyle decides.

Usage:
    python scripts/recommend_changes.py           # generate recommendations
    python scripts/recommend_changes.py --json    # output as JSON
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db
from scripts.graph_evolution import analyze_evolution
from scripts.connective_value import score_connective_value


def generate_demotion_candidates(conn) -> list[dict]:
    """Find T1 accounts that may warrant demotion."""
    t1_rows = conn.execute(
        "SELECT user_id, handle FROM accounts WHERE tier = 'tier1' ORDER BY handle"
    ).fetchall()

    candidates = []
    for row in t1_rows:
        uid = row["user_id"]
        handle = row["handle"]

        # Check evolution trend
        evo = analyze_evolution(conn, uid)

        # Check niche relevance
        acct = conn.execute(
            "SELECT niche_relevance, engagement_ratio FROM accounts WHERE user_id = ?",
            (uid,)).fetchone()
        nr = acct["niche_relevance"] or 0
        er = acct["engagement_ratio"] or 0

        # Check connective value
        cv = score_connective_value(conn, uid)

        reasons = []
        severity = 0  # 0-100

        # Low niche relevance
        if nr < 10:
            reasons.append(f"Low niche relevance ({nr:.1f})")
            severity += 30

        # Falling trend
        if evo["trend"] == "falling":
            reasons.append(f"Declining score (momentum {evo['momentum']:+.1f})")
            severity += 25

        # Low connective value
        if cv["connective_score"] < 15:
            reasons.append(f"Low connective value ({cv['connective_score']:.1f})")
            severity += 20

        # Low engagement ratio
        if er < 5:
            reasons.append(f"Low engagement ratio ({er:.1f})")
            severity += 15

        # No recent tweets
        latest = conn.execute(
            "SELECT MAX(created_at) as last FROM tweets WHERE author_id = ?",
            (uid,)).fetchone()
        if not latest["last"]:
            reasons.append("No tweets in database")
            severity += 30

        if severity >= 30:
            candidates.append({
                "handle": handle,
                "user_id": uid,
                "action": "demote",
                "severity": min(severity, 100),
                "reasons": reasons,
                "current_score": evo.get("current_score", 0),
                "niche_relevance": nr,
                "engagement_ratio": er,
                "connective_value": cv["connective_score"],
                "trend": evo["trend"],
            })

    candidates.sort(key=lambda x: x["severity"], reverse=True)
    return candidates


def generate_promotion_candidates(conn) -> list[dict]:
    """Find non-T1 accounts that may warrant promotion to T1."""
    # Get T2/T3 accounts with good scores
    rows = conn.execute("""
        SELECT a.user_id, a.handle, a.tier, a.followers_count,
               a.engagement_ratio, a.niche_relevance,
               ts.score as latest_score
        FROM accounts a
        LEFT JOIN tier_scores ts ON ts.account_id = a.user_id
            AND ts.id = (SELECT MAX(id) FROM tier_scores WHERE account_id = a.user_id)
        WHERE a.tier IN ('tier2', 'tier3')
          AND a.handle NOT LIKE 'id:%'
        ORDER BY ts.score DESC NULLS LAST
        LIMIT 50
    """).fetchall()

    candidates = []
    for row in rows:
        uid = row["user_id"]
        handle = row["handle"]

        evo = analyze_evolution(conn, uid)
        cv = score_connective_value(conn, uid)

        reasons = []
        strength = 0  # 0-100

        # High tier score
        score = row["latest_score"] or 0
        if score >= 60:
            reasons.append(f"High tier score ({score:.1f})")
            strength += 30
        elif score >= 45:
            reasons.append(f"Good tier score ({score:.1f})")
            strength += 15

        # Rising trend
        if evo["trend"] == "rising":
            reasons.append(f"Rising trajectory (momentum {evo['momentum']:+.1f})")
            strength += 25

        # High niche relevance
        nr = row["niche_relevance"] or 0
        if nr >= 40:
            reasons.append(f"High niche relevance ({nr:.1f})")
            strength += 20

        # Good connective value
        if cv["connective_score"] >= 30:
            reasons.append(f"Strong connective value ({cv['connective_score']:.1f})")
            strength += 15

        # Consistent engagement
        er = row["engagement_ratio"] or 0
        if er >= 20:
            reasons.append(f"Strong engagement ({er:.1f})")
            strength += 10

        if strength >= 40:
            candidates.append({
                "handle": handle,
                "user_id": uid,
                "action": "promote",
                "strength": min(strength, 100),
                "reasons": reasons,
                "current_tier": row["tier"],
                "current_score": score,
                "followers": row["followers_count"],
                "niche_relevance": nr,
                "engagement_ratio": er,
                "connective_value": cv["connective_score"],
                "trend": evo["trend"],
            })

    candidates.sort(key=lambda x: x["strength"], reverse=True)
    return candidates[:10]  # Top 10 promotion candidates


def main():
    parser = argparse.ArgumentParser(description="T1 change recommendations")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        demotions = generate_demotion_candidates(conn)
        promotions = generate_promotion_candidates(conn)

        if args.json:
            print(json.dumps({
                "timestamp": __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc).isoformat(),
                "demotions": demotions,
                "promotions": promotions,
            }, indent=2))
            return

        print("T1 Change Recommendations")
        print("=" * 60)

        if demotions:
            print(f"\nDEMOTION CANDIDATES ({len(demotions)}):")
            print("-" * 50)
            for d in demotions:
                print(f"\n  @{d['handle']} — severity: {d['severity']}/100")
                print(f"  Score: {d['current_score']:.1f} | NR: {d['niche_relevance']:.1f} | "
                      f"ER: {d['engagement_ratio']:.1f} | CV: {d['connective_value']:.1f}")
                print(f"  Trend: {d['trend']}")
                for r in d["reasons"]:
                    print(f"    - {r}")
        else:
            print("\nNo demotion candidates.")

        if promotions:
            print(f"\nPROMOTION CANDIDATES ({len(promotions)}):")
            print("-" * 50)
            for p in promotions:
                print(f"\n  @{p['handle']} ({p['current_tier']}) — strength: {p['strength']}/100")
                print(f"  Score: {p['current_score']:.1f} | NR: {p['niche_relevance']:.1f} | "
                      f"ER: {p['engagement_ratio']:.1f} | CV: {p['connective_value']:.1f}")
                print(f"  Followers: {p['followers']:,} | Trend: {p['trend']}")
                for r in p["reasons"]:
                    print(f"    + {r}")
        else:
            print("\nNo promotion candidates.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
