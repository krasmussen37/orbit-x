#!/usr/bin/env python3
"""A3: X API enrichment — fetch public_metrics for tweets.

Uses X API v2 to backfill impression counts and other metrics that
SocialData may not provide. Operates on tweets already in the DB.

Usage:
    python scripts/enrich_metrics.py              # all tweets missing impressions
    python scripts/enrich_metrics.py --handle karpathy  # single account's tweets
    python scripts/enrich_metrics.py --limit 500  # cap number of tweets to enrich
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, get_account_by_handle

# X API v2 config
X_API_BASE = "https://api.twitter.com/2"
BWS_CONSUMER_SECRET_ID = "d62cdd29-cd23-4c94-ba82-b3e100f2dd6f"
CONSUMER_KEY = os.environ.get("X_CONSUMER_KEY", "")
BATCH_SIZE = 100  # X API allows up to 100 tweet IDs per request
SLEEP_BETWEEN = 0.5


def get_bearer_token() -> str:
    """Get X API bearer token via client credentials OAuth2."""
    token = os.environ.get("X_BEARER_TOKEN")
    if token:
        return token

    try:
        result = subprocess.run(
            ["bws", "secret", "get", BWS_CONSUMER_SECRET_ID],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            consumer_secret = json.loads(result.stdout)["value"]
        else:
            raise SystemExit("Failed to retrieve consumer secret from BWS")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError) as e:
        raise SystemExit(f"BWS error: {e}")

    # OAuth2 client credentials flow
    resp = requests.post(
        "https://api.twitter.com/oauth2/token",
        auth=(CONSUMER_KEY, consumer_secret),
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise SystemExit(f"OAuth2 token error: HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()["access_token"]


def fetch_tweet_metrics(session: requests.Session, tweet_ids: list[str]) -> dict:
    """Fetch public_metrics for a batch of tweet IDs via X API v2.

    Returns {tweet_id: {impressions, likes, retweets, replies, quotes, bookmarks}}.
    """
    params = {
        "ids": ",".join(tweet_ids),
        "tweet.fields": "public_metrics",
    }
    resp = session.get(f"{X_API_BASE}/tweets", params=params, timeout=15)
    if resp.status_code == 429:
        # Rate limited — wait and retry
        reset = int(resp.headers.get("x-rate-limit-reset", 0))
        wait = max(1, reset - int(time.time()))
        print(f"  Rate limited. Waiting {wait}s...")
        time.sleep(min(wait, 60))
        resp = session.get(f"{X_API_BASE}/tweets", params=params, timeout=15)

    if resp.status_code != 200:
        print(f"  X API error: HTTP {resp.status_code}: {resp.text[:200]}")
        return {}

    data = resp.json()
    results = {}
    for tw in data.get("data", []):
        metrics = tw.get("public_metrics", {})
        results[tw["id"]] = {
            "impressions": metrics.get("impression_count"),
            "likes": metrics.get("like_count", 0),
            "retweets": metrics.get("retweet_count", 0),
            "replies": metrics.get("reply_count", 0),
            "quotes": metrics.get("quote_count", 0),
            "bookmarks": metrics.get("bookmark_count", 0),
        }
    return results


def main():
    parser = argparse.ArgumentParser(description="Enrich tweets with X API metrics")
    parser.add_argument("--handle", help="Enrich tweets for single account")
    parser.add_argument("--limit", type=int, default=1000, help="Max tweets to enrich")
    parser.add_argument("--force", action="store_true", help="Re-enrich even if impressions exist")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        bearer = get_bearer_token()
        session = requests.Session()
        session.headers.update({
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json",
        })

        # Find tweets needing enrichment
        if args.handle:
            acct = get_account_by_handle(conn, args.handle)
            if not acct:
                raise SystemExit(f"Account not found: {args.handle}")
            where = "AND t.author_id = ?"
            params = [acct["user_id"], args.limit]
        else:
            where = ""
            params = [args.limit]

        if args.force:
            impressions_filter = ""
        else:
            impressions_filter = "AND (t.impressions_count IS NULL OR t.impressions_count = 0)"

        rows = conn.execute(f"""
            SELECT t.tweet_id FROM tweets t
            WHERE 1=1 {impressions_filter} {where}
            ORDER BY t.created_at DESC
            LIMIT ?
        """, params).fetchall()

        tweet_ids = [r["tweet_id"] for r in rows]
        if not tweet_ids:
            print("No tweets need enrichment.")
            return

        print(f"Enriching {len(tweet_ids)} tweets...")
        total_enriched = 0
        total_requests = 0

        for i in range(0, len(tweet_ids), BATCH_SIZE):
            batch = tweet_ids[i:i + BATCH_SIZE]
            metrics = fetch_tweet_metrics(session, batch)
            total_requests += 1

            for tw_id, m in metrics.items():
                conn.execute("""
                    UPDATE tweets SET
                        impressions_count = COALESCE(?, impressions_count),
                        likes_count = ?,
                        retweets_count = ?,
                        replies_count = ?,
                        quotes_count = ?,
                        bookmarks_count = ?
                    WHERE tweet_id = ?
                """, (
                    m["impressions"], m["likes"], m["retweets"],
                    m["replies"], m["quotes"], m["bookmarks"], tw_id
                ))
                total_enriched += 1

            conn.commit()
            print(f"  Batch {i // BATCH_SIZE + 1}: {len(metrics)}/{len(batch)} enriched")
            time.sleep(SLEEP_BETWEEN)

        print(f"\nDone. {total_enriched} tweets enriched in {total_requests} API requests.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
