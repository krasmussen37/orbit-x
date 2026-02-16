#!/usr/bin/env python3
"""B4: Graph evolution tracker — detect rising/falling accounts.

Tracks account score changes over time to identify:
- Rising accounts: consistent score improvement, growing engagement
- Falling accounts: declining engagement, topic drift from niche

This feeds the T1 promotion/demotion recommendation engine (E10).

Usage:
    python scripts/graph_evolution.py              # analyze all tiers
    python scripts/graph_evolution.py --tier tier1  # T1 accounts only
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db


def analyze_evolution(conn, user_id: str) -> dict:
    """Analyze score evolution for an account over time."""
    # Get historical tier scores (last 10 calculations)
    scores = conn.execute("""
        SELECT score, engagement_ratio, niche_relevance, factors_json,
               last_calculated, calculated_tier
        FROM tier_scores
        WHERE account_id = ?
        ORDER BY last_calculated DESC
        LIMIT 10
    """, (user_id,)).fetchall()

    if len(scores) < 2:
        return {"user_id": user_id, "trend": "insufficient_data",
                "score_delta": 0, "momentum": 0}

    latest = scores[0]
    previous = scores[1]

    score_delta = latest["score"] - previous["score"]
    er_delta = (latest["engagement_ratio"] or 0) - (previous["engagement_ratio"] or 0)
    nr_delta = (latest["niche_relevance"] or 0) - (previous["niche_relevance"] or 0)

    # Calculate momentum (weighted avg of recent deltas)
    deltas = []
    for i in range(len(scores) - 1):
        d = scores[i]["score"] - scores[i + 1]["score"]
        weight = 1.0 / (i + 1)  # recent changes weighted more
        deltas.append(d * weight)
    momentum = sum(deltas) / len(deltas) if deltas else 0

    # Trend classification
    if momentum > 5:
        trend = "rising"
    elif momentum < -5:
        trend = "falling"
    elif abs(momentum) < 2:
        trend = "stable"
    else:
        trend = "fluctuating"

    # Check for tier drift
    tier_changed = latest["calculated_tier"] != previous["calculated_tier"]

    return {
        "user_id": user_id,
        "trend": trend,
        "score_delta": round(score_delta, 2),
        "er_delta": round(er_delta, 2),
        "nr_delta": round(nr_delta, 2),
        "momentum": round(momentum, 2),
        "tier_changed": tier_changed,
        "current_score": latest["score"],
        "current_tier": latest["calculated_tier"],
        "data_points": len(scores),
    }


def main():
    parser = argparse.ArgumentParser(description="Track graph evolution")
    parser.add_argument("--tier", help="Analyze only this tier")
    parser.add_argument("--rising-only", action="store_true", help="Show only rising accounts")
    parser.add_argument("--falling-only", action="store_true", help="Show only falling accounts")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        where = ""
        params = []
        if args.tier:
            where = "WHERE tier = ?"
            params.append(args.tier)

        rows = conn.execute(f"""
            SELECT user_id, handle, tier FROM accounts
            {where}
            ORDER BY handle
        """, params).fetchall()

        if not rows:
            print("No accounts found.")
            return

        results = []
        for row in rows:
            evo = analyze_evolution(conn, row["user_id"])
            evo["handle"] = row["handle"]

            if args.rising_only and evo["trend"] != "rising":
                continue
            if args.falling_only and evo["trend"] != "falling":
                continue

            results.append(evo)

        # Sort by momentum
        results.sort(key=lambda x: x["momentum"], reverse=True)

        trend_icons = {"rising": "+", "falling": "-", "stable": "=",
                       "fluctuating": "~", "insufficient_data": "?"}

        print(f"{'Handle':<20} {'Tier':<8} {'Trend':<8} {'Score':>6} "
              f"{'Delta':>7} {'Momentum':>9}")
        print("-" * 65)

        for r in results:
            icon = trend_icons.get(r["trend"], "?")
            print(f"@{r['handle']:<19} {r.get('current_tier', '?'):<8} "
                  f"{icon} {r['trend']:<6} {r.get('current_score', 0):>6.1f} "
                  f"{r['score_delta']:>+7.1f} {r['momentum']:>+9.1f}")

        # Summary
        trend_counts = {}
        for r in results:
            trend_counts[r["trend"]] = trend_counts.get(r["trend"], 0) + 1
        print(f"\nSummary: {len(results)} accounts analyzed")
        for trend, count in sorted(trend_counts.items()):
            print(f"  {trend}: {count}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
