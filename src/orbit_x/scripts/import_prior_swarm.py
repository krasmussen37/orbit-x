#!/usr/bin/env python3
"""Import prior swarm data from graph-a4-structured-dataset.json.

Seeds the v2 database with accounts and edges from the Feb 1 swarm.
This provides a bootstrap dataset while fresh SocialData ingestion runs.

Usage:
    python scripts/import_prior_swarm.py
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, upsert_account, insert_edge

import os
_ORBIT_X_HOME = Path(os.environ.get("ORBIT_X_HOME", str(Path.home() / ".orbit-x")))
A4_PATH = _ORBIT_X_HOME / "data" / "graph-a4-structured-dataset.json"


def main():
    if not A4_PATH.exists():
        print(f"Prior swarm data not found: {A4_PATH}")
        return

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        with open(A4_PATH) as f:
            data = json.load(f)

        nodes = data.get("nodes", [])
        edges = data.get("edges", [])

        print(f"Importing from prior swarm: {len(nodes)} nodes, {len(edges)} edges")

        # Import nodes as accounts
        imported_accounts = 0
        for node in nodes:
            # Extract user_id from "user:12345" format
            uid_str = node.get("id", "")
            user_id = uid_str.replace("user:", "") if uid_str.startswith("user:") else uid_str

            tier_type = node.get("type", "unknown")
            tier = f"tier{tier_type[-1]}" if tier_type in ("tier1", "tier2") else "unknown"

            upsert_account(
                conn,
                user_id=user_id,
                handle=node.get("handle", f"id:{user_id}"),
                name=node.get("name"),
                bio=node.get("bio"),
                followers_count=node.get("followers_count", 0),
                tier=tier,
            )
            imported_accounts += 1

        conn.commit()
        print(f"  {imported_accounts} accounts imported")

        # Import edges
        imported_edges = 0
        edge_type_map = {"comment": "reply", "retweet": "retweet", "quote": "quote"}

        for edge in edges:
            source = edge.get("source", "").replace("user:", "")
            target = edge.get("target", "").replace("user:", "")
            edge_type = edge_type_map.get(edge.get("edge_type", ""), "unknown")

            insert_edge(
                conn,
                from_account=source,
                to_account=target,
                interaction_type=edge_type,
                tweet_id=None,  # skip tweet FK — tweets not imported yet
                weight=edge.get("weight", 1.0),
            )
            imported_edges += 1

        conn.commit()
        print(f"  {imported_edges} edges imported")

        # Summary
        tier_counts = {}
        for row in conn.execute("SELECT tier, COUNT(*) as cnt FROM accounts GROUP BY tier").fetchall():
            tier_counts[row["tier"]] = row["cnt"]
        print(f"\nAccount breakdown: {tier_counts}")
        print(f"Total edges: {conn.execute('SELECT COUNT(*) as c FROM edges').fetchone()['c']}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
