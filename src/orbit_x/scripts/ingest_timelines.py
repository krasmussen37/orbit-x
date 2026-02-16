#!/usr/bin/env python3
"""A2: SocialData timeline ingestion for T1 accounts.

Fetches recent tweets from all Tier 1 accounts via SocialData API.
Handles incremental sync (since_id), pagination, and edge extraction.

Usage:
    python scripts/ingest_timelines.py                  # all T1 accounts
    python scripts/ingest_timelines.py --handle karpathy  # single account
    python scripts/ingest_timelines.py --seed             # seed T1 accounts from handoff
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import (
    get_connection,
    get_t1_accounts,
    get_account_by_handle,
    get_latest_tweet_id,
    insert_edge,
    start_scan,
    finish_scan,
    update_last_scanned,
    upsert_account,
    upsert_tweet,
)

# --- Config ---
API_BASE = "https://api.socialdata.tools"
BWS_SECRET_ID = "8ab24ac6-4fea-42a2-afa8-b3e100efa8e2"
REQUEST_TIMEOUT = 15
SLEEP_BETWEEN_REQUESTS = 0.2  # rate limiting
MAX_PAGES = 5  # max pagination depth per account

# T1 handles from handoff.json
# Unified T1 handles — merged from ENGAGEMENT_TARGETS.md, Feb 1 swarm,
# network scan, and prior ingest list. See D2 research for full cross-reference.
T1_HANDLES = [
    # High-confidence (3-4 sources)
    "bcherny", "Steve_Yegge", "karpathy", "EXM7777", "nummanali",
    "_catwu", "Hesamation", "steipete", "ryancarson",
    # Multi-source (2-3 sources)
    "adocomplete", "zippoxer", "JackCulpan", "llm_san", "thedawgyg",
    "parcadei", "johncodes", "en_Clement", "hvent90", "businessbarista",
    "simonw", "doodlestein",
    # Swarm-discovered
    "joaomdmoura", "JeromySonne", "jamie_maguire1", "tengyanAI",
    # Single-source (need validation)
    "rauchg", "dhh", "blackroomsec", "brankopetric00",
    "demishassabis",
]


def get_api_key() -> str:
    """Get SocialData API key from env or BWS."""
    key = os.environ.get("SOCIALDATA_KEY")
    if key:
        return key
    try:
        result = subprocess.run(
            ["bws", "secret", "get", BWS_SECRET_ID],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            data = json.loads(result.stdout)
            return data["value"]
    except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError):
        pass
    raise SystemExit("ERROR: Set SOCIALDATA_KEY env var or ensure bws is configured")


def api_get(session: requests.Session, path: str, params: dict = None) -> tuple[dict | None, str | None]:
    """Make a GET request to SocialData API."""
    url = f"{API_BASE}{path}"
    try:
        resp = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        return None, str(exc)
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}: {resp.text[:300]}"
    return resp.json(), None


def resolve_user_id(session: requests.Session, handle: str) -> tuple[str | None, dict | None, str | None]:
    """Resolve a handle to a user_id via SocialData profile lookup."""
    data, err = api_get(session, f"/twitter/user/{handle}")
    if err:
        return None, None, err
    return str(data.get("id")), data, None


def classify_tweet(tweet: dict) -> str:
    """Determine tweet type from SocialData response."""
    if tweet.get("retweeted_status"):
        return "retweet"
    if tweet.get("is_quote_status") and tweet.get("quoted_status"):
        return "quote"
    if tweet.get("in_reply_to_status_id"):
        return "reply"
    return "original"


def extract_edges_from_tweet(tweet: dict, author_id: str) -> list[tuple]:
    """Extract interaction edges from a tweet.

    Returns list of (from_account, to_account, interaction_type, tweet_id, timestamp).
    """
    edges = []
    tweet_id = str(tweet.get("id_str", tweet.get("id", "")))
    created_at = tweet.get("tweet_created_at") or tweet.get("created_at", "")

    # Reply edge: author → replied-to user
    reply_to_user = tweet.get("in_reply_to_user_id_str") or tweet.get("in_reply_to_user_id")
    if reply_to_user:
        edges.append((author_id, str(reply_to_user), "reply", tweet_id, created_at))

    # Quote edge: author → quoted tweet's author
    quoted = tweet.get("quoted_status")
    if quoted:
        quoted_user = quoted.get("user", {})
        quoted_user_id = str(quoted_user.get("id_str", quoted_user.get("id", "")))
        if quoted_user_id and quoted_user_id != author_id:
            edges.append((author_id, quoted_user_id, "quote", tweet_id, created_at))

    # Mention edges
    entities = tweet.get("entities", {})
    for mention in entities.get("user_mentions", []):
        mentioned_id = str(mention.get("id_str", mention.get("id", "")))
        if mentioned_id and mentioned_id != author_id:
            # Skip if already captured as reply target
            if mentioned_id != str(reply_to_user or ""):
                edges.append((author_id, mentioned_id, "mention", tweet_id, created_at))

    return edges


def ensure_account_exists(conn, user_id: str, user_data: dict = None, handle: str = None):
    """Ensure an account record exists for edge targets."""
    if user_data:
        upsert_account(
            conn,
            user_id=str(user_data.get("id_str", user_data.get("id", user_id))),
            handle=user_data.get("screen_name", handle or "unknown"),
            name=user_data.get("name"),
            bio=user_data.get("description"),
            followers_count=user_data.get("followers_count", 0),
            following_count=user_data.get("friends_count", 0),
        )
    elif handle:
        upsert_account(conn, user_id=user_id, handle=handle)
    else:
        # Minimal stub — will be enriched later by A4 profile fetcher
        upsert_account(conn, user_id=user_id, handle=f"id:{user_id}")


def ingest_account(session: requests.Session, conn, user_id: str,
                   handle: str, max_pages: int = MAX_PAGES) -> dict:
    """Fetch and ingest timeline tweets for one account.

    Returns stats dict: {tweets_fetched, edges_created, requests_made, errors}.
    """
    stats = {"tweets_fetched": 0, "edges_created": 0, "requests_made": 0, "errors": []}
    since_id = get_latest_tweet_id(conn, user_id)

    cursor = None
    for page in range(max_pages):
        params = {}
        if cursor:
            params["cursor"] = cursor
        # SocialData doesn't support since_id natively; we'll filter client-side
        data, err = api_get(session, f"/twitter/user/{user_id}/tweets", params)
        stats["requests_made"] += 1

        if err:
            stats["errors"].append(f"page {page}: {err}")
            break

        tweets = data.get("tweets", [])
        if not tweets:
            break

        hit_old = False
        for tw in tweets:
            tw_id = str(tw.get("id_str", tw.get("id", "")))
            if not tw_id:
                continue

            # Incremental: stop if we've seen this tweet
            if since_id and tw_id <= since_id:
                hit_old = True
                break

            tw_type = classify_tweet(tw)
            author_id = str(tw.get("user", {}).get("id_str",
                            tw.get("user", {}).get("id", user_id)))

            # For retweets, store the original author's tweet too
            if tw_type == "retweet" and tw.get("retweeted_status"):
                rt = tw["retweeted_status"]
                rt_user = rt.get("user", {})
                rt_user_id = str(rt_user.get("id_str", rt_user.get("id", "")))
                if rt_user_id:
                    ensure_account_exists(conn, rt_user_id, rt_user)

            upsert_tweet(
                conn,
                tweet_id=tw_id,
                author_id=author_id,
                text=tw.get("full_text") or tw.get("text") or "",
                created_at=tw.get("tweet_created_at") or tw.get("created_at", ""),
                tweet_type=tw_type,
                likes_count=tw.get("favorite_count", 0),
                retweets_count=tw.get("retweet_count", 0),
                replies_count=tw.get("reply_count", 0),
                quotes_count=tw.get("quote_count", 0),
                bookmarks_count=tw.get("bookmark_count", 0),
                impressions_count=tw.get("views_count") or tw.get("views", {}).get("count") if isinstance(tw.get("views"), dict) else tw.get("views_count"),
                conversation_id=str(tw.get("conversation_id", "")) or None,
                lang=tw.get("lang"),
            )
            stats["tweets_fetched"] += 1

            # Extract edges
            for from_id, to_id, itype, edge_tw_id, edge_ts in extract_edges_from_tweet(tw, author_id):
                ensure_account_exists(conn, to_id)
                insert_edge(conn, from_id, to_id, itype, edge_tw_id, edge_ts)
                stats["edges_created"] += 1

        conn.commit()

        if hit_old:
            break

        # Pagination
        cursor = data.get("next_cursor")
        if not cursor:
            break
        time.sleep(SLEEP_BETWEEN_REQUESTS)

    update_last_scanned(conn, user_id)
    conn.commit()
    return stats


def seed_t1_accounts(session: requests.Session, conn):
    """Seed T1 accounts by resolving handles to user_ids via SocialData."""
    print(f"Seeding {len(T1_HANDLES)} T1 accounts...")
    for handle in T1_HANDLES:
        existing = get_account_by_handle(conn, handle)
        if existing:
            print(f"  {handle}: already exists (uid={existing['user_id']})")
            continue

        user_id, profile, err = resolve_user_id(session, handle)
        if err:
            print(f"  {handle}: FAILED — {err}")
            continue

        upsert_account(
            conn,
            user_id=user_id,
            handle=profile.get("screen_name", handle),
            name=profile.get("name"),
            bio=profile.get("description"),
            followers_count=profile.get("followers_count", 0),
            following_count=profile.get("friends_count", 0),
            tier="tier1",
        )
        conn.commit()
        print(f"  {handle}: seeded (uid={user_id}, followers={profile.get('followers_count', 0)})")
        time.sleep(SLEEP_BETWEEN_REQUESTS)

    print("Seed complete.")


def main():
    parser = argparse.ArgumentParser(description="Ingest T1 timelines via SocialData")
    parser.add_argument("--handle", help="Ingest a single account by handle")
    parser.add_argument("--seed", action="store_true", help="Seed T1 accounts from handoff list")
    parser.add_argument("--max-pages", type=int, default=MAX_PAGES, help="Max pagination depth")
    args = parser.parse_args()

    max_pages = args.max_pages

    api_key = get_api_key()
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    })

    with get_connection() as conn:
        if args.seed:
            seed_t1_accounts(session, conn)
            return

        # Determine which accounts to ingest
        if args.handle:
            acct = get_account_by_handle(conn, args.handle)
            if not acct:
                # Try to resolve and seed
                user_id, profile, err = resolve_user_id(session, args.handle)
                if err:
                    raise SystemExit(f"Cannot resolve handle '{args.handle}': {err}")
                upsert_account(conn, user_id=user_id, handle=args.handle,
                               name=profile.get("name"),
                               bio=profile.get("description"),
                               followers_count=profile.get("followers_count", 0),
                               following_count=profile.get("friends_count", 0))
                conn.commit()
                accounts = [(user_id, args.handle)]
            else:
                accounts = [(acct["user_id"], acct["handle"])]
        else:
            t1 = get_t1_accounts(conn)
            if not t1:
                print("No T1 accounts found. Run with --seed first.")
                return
            accounts = [(a["user_id"], a["handle"]) for a in t1]

        print(f"Ingesting timelines for {len(accounts)} account(s)...")
        total_stats = {"tweets_fetched": 0, "edges_created": 0, "requests_made": 0}

        for user_id, handle in accounts:
            scan_id = start_scan(conn, "tier1_timeline", target_id=user_id)
            print(f"\n  @{handle} (uid={user_id})...", end=" ", flush=True)

            try:
                stats = ingest_account(session, conn, user_id, handle, max_pages=max_pages)
                print(f"tweets={stats['tweets_fetched']}, edges={stats['edges_created']}, "
                      f"reqs={stats['requests_made']}")
                if stats["errors"]:
                    for e in stats["errors"]:
                        print(f"    WARN: {e}")

                finish_scan(conn, scan_id,
                            status="success" if not stats["errors"] else "partial",
                            records_processed=stats["tweets_fetched"],
                            request_count=stats["requests_made"],
                            error_message="; ".join(stats["errors"]) if stats["errors"] else None)

                total_stats["tweets_fetched"] += stats["tweets_fetched"]
                total_stats["edges_created"] += stats["edges_created"]
                total_stats["requests_made"] += stats["requests_made"]

            except Exception as exc:
                print(f"ERROR: {exc}")
                finish_scan(conn, scan_id, status="failed", error_message=str(exc))

            conn.commit()
            time.sleep(SLEEP_BETWEEN_REQUESTS)

        print(f"\nDone. Total: {total_stats['tweets_fetched']} tweets, "
              f"{total_stats['edges_created']} edges, "
              f"{total_stats['requests_made']} API requests.")


if __name__ == "__main__":
    main()
