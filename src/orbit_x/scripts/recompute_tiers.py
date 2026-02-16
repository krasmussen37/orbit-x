#!/usr/bin/env python3
"""E9: Dynamic T2/T3 recomputation — cascade on T1 changes.

When T1 accounts are added or removed, the T2/T3 tiers must be
recomputed since they derive entirely from T1 engagement patterns.

Process:
1. Detect T1 changes (added/removed since last recompute)
2. Reset T2/T3 assignments for accounts that derived from changed T1s
3. Re-extract T2 from current T1 engagement graph
4. Re-extract T3 from current T2 engagement graph
5. Re-score all affected accounts
6. Log the cascade for audit trail

Usage:
    python scripts/recompute_tiers.py                # full recompute
    python scripts/recompute_tiers.py --added karpathy  # after adding a T1
    python scripts/recompute_tiers.py --removed someone  # after removing a T1
    python scripts/recompute_tiers.py --force           # force full cascade
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import (
    get_db_path, init_db, get_t1_accounts, get_account_by_handle,
    start_scan, finish_scan, upsert_account,
)
from scripts.extract_tiers import extract_t2, extract_t3
from scripts.score_tiers import run_scoring


def get_last_recompute_t1(conn) -> set[str]:
    """Get the T1 set from the last recompute (stored in scan_log metadata)."""
    row = conn.execute("""
        SELECT metadata_json FROM scan_log
        WHERE scan_type = 'tier2_extraction'
        ORDER BY started_at DESC LIMIT 1
    """).fetchone()
    if row and row["metadata_json"]:
        meta = json.loads(row["metadata_json"])
        return set(meta.get("t1_handles", []))
    return set()


def detect_t1_changes(conn) -> dict:
    """Detect T1 additions and removals since last recompute."""
    current_t1 = {a["handle"] for a in get_t1_accounts(conn)}
    previous_t1 = get_last_recompute_t1(conn)

    if not previous_t1:
        return {"added": list(current_t1), "removed": [], "unchanged": []}

    added = current_t1 - previous_t1
    removed = previous_t1 - current_t1
    unchanged = current_t1 & previous_t1

    return {
        "added": sorted(added),
        "removed": sorted(removed),
        "unchanged": sorted(unchanged),
    }


def reset_derived_tiers(conn, scope: str = "all"):
    """Reset T2/T3 accounts back to 'unknown' before recomputation.

    Only resets accounts that were algorithmically assigned (not manually curated T1).
    """
    if scope == "all":
        conn.execute("""
            UPDATE accounts SET tier = 'unknown',
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE tier IN ('tier2', 'tier3')
        """)
    conn.commit()


def recompute(conn, added: list[str] = None, removed: list[str] = None,
              force: bool = False, verbose: bool = False) -> dict:
    """Run full T2/T3 recomputation cascade.

    Returns stats dict with counts and timing.
    """
    start = time.time()
    stats = {
        "t1_added": added or [],
        "t1_removed": removed or [],
        "t2_before": 0,
        "t2_after": 0,
        "t3_before": 0,
        "t3_after": 0,
        "accounts_rescored": 0,
    }

    # Count current T2/T3
    t2_before = conn.execute(
        "SELECT COUNT(*) as c FROM accounts WHERE tier = 'tier2'"
    ).fetchone()["c"]
    t3_before = conn.execute(
        "SELECT COUNT(*) as c FROM accounts WHERE tier = 'tier3'"
    ).fetchone()["c"]
    stats["t2_before"] = t2_before
    stats["t3_before"] = t3_before

    # Handle T1 removal: demote to unknown
    if removed:
        for handle in removed:
            acct = get_account_by_handle(conn, handle)
            if acct:
                conn.execute(
                    "UPDATE accounts SET tier = 'unknown', "
                    "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                    "WHERE user_id = ?", (acct["user_id"],))
                if verbose:
                    print(f"  Demoted @{handle} from T1 → unknown")
        conn.commit()

    # Handle T1 addition: promote to tier1
    if added:
        for handle in added:
            acct = get_account_by_handle(conn, handle)
            if acct:
                conn.execute(
                    "UPDATE accounts SET tier = 'tier1', "
                    "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                    "WHERE user_id = ?", (acct["user_id"],))
                if verbose:
                    print(f"  Promoted @{handle} → T1")
        conn.commit()

    # Reset derived tiers
    if force or added or removed:
        print("  Resetting derived tiers (T2/T3)...")
        reset_derived_tiers(conn)

    # Re-extract T2 from current T1 graph
    print("  Extracting T2 from T1 engagement graph...")
    t2 = extract_t2(conn, verbose=verbose)
    stats["t2_after"] = len(t2)

    # Re-extract T3 from T2 graph
    print("  Extracting T3 from T2 engagement graph...")
    t3 = extract_t3(conn, verbose=verbose)
    stats["t3_after"] = len(t3)

    # Re-score all non-T1 accounts that have data
    print("  Re-scoring affected accounts...")
    rows = conn.execute("""
        SELECT DISTINCT a.user_id, a.handle
        FROM accounts a
        JOIN tweets t ON t.author_id = a.user_id
        WHERE a.tier != 'tier1'
        ORDER BY a.handle
    """).fetchall()
    accounts = [(r["user_id"], r["handle"]) for r in rows]
    if accounts:
        run_scoring(conn, accounts, verbose=verbose)
        stats["accounts_rescored"] = len(accounts)

    stats["duration_seconds"] = round(time.time() - start, 2)

    # Store T1 snapshot in scan metadata for next comparison
    current_t1 = [a["handle"] for a in get_t1_accounts(conn)]
    stats["t1_handles"] = current_t1

    return stats


def main():
    parser = argparse.ArgumentParser(
        description="Dynamic T2/T3 recomputation cascade")
    parser.add_argument("--added", nargs="+", help="Handles added to T1")
    parser.add_argument("--removed", nargs="+", help="Handles removed from T1")
    parser.add_argument("--force", action="store_true",
                        help="Force full cascade even without changes")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        scan_id = start_scan(conn, "tier2_extraction")

        # Detect changes if not explicitly specified
        if not args.added and not args.removed and not args.force:
            changes = detect_t1_changes(conn)
            if not changes["added"] and not changes["removed"]:
                print("No T1 changes detected since last recompute.")
                print("Use --force to run anyway.")
                finish_scan(conn, scan_id, status="skipped",
                            metadata={"reason": "no_changes"})
                return
            args.added = changes["added"] or None
            args.removed = changes["removed"] or None
            if changes["added"]:
                print(f"Detected T1 additions: {', '.join(changes['added'])}")
            if changes["removed"]:
                print(f"Detected T1 removals: {', '.join(changes['removed'])}")

        print("Starting T2/T3 recomputation cascade...\n")
        stats = recompute(conn, added=args.added, removed=args.removed,
                          force=args.force, verbose=args.verbose)

        finish_scan(conn, scan_id, status="success",
                    records_processed=stats["accounts_rescored"],
                    metadata=stats)

        print(f"\nRecomputation complete ({stats['duration_seconds']:.1f}s):")
        print(f"  T2: {stats['t2_before']} → {stats['t2_after']}")
        print(f"  T3: {stats['t3_before']} → {stats['t3_after']}")
        print(f"  Accounts re-scored: {stats['accounts_rescored']}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
