#!/usr/bin/env python3
"""E11: User voice ingestion — parse Kyle's articles and tweets as scoring input.

Two inputs:
1. Articles: read .md files from x-articles directory, extract keywords/topics
2. Tweets: pull @selectstarkyle's recent tweets/replies via SocialData

Usage:
    python scripts/ingest_voice.py                # articles + tweets
    python scripts/ingest_voice.py --articles-only
    python scripts/ingest_voice.py --tweets-only
"""

import argparse
import collections
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db

DEFAULT_ARTICLES_DIR = PROJECT_ROOT / "data" / "articles"
ARTICLES_DIR = Path(
    os.environ.get("ORBIT_X_ARTICLES_DIR", str(DEFAULT_ARTICLES_DIR))
).expanduser()
KYLE_HANDLE = "selectstarkyle"
BWS_SECRET_ID = "8ab24ac6-4fea-42a2-afa8-b3e100efa8e2"
API_BASE = "https://api.socialdata.tools"

# Stop words for keyword extraction
STOP_WORDS = frozenset(
    "a an and are as at be but by for from had has have he her his how i if in "
    "into is it its just me my no not of on or our own re s she so some than "
    "that the their them then there these they this to too up us very was we "
    "were what when which who will with would you your also can do did get got "
    "has been being been could should would may might shall must need don t ve "
    "ll d m about after all already am another any back because before between "
    "both come each even first give going good great here high however if "
    "important into just keep know last let life like little long look made "
    "make many may most much new next now number off old only other out over "
    "own part people place point right same say see seem she show side since "
    "small still such take tell than thing think through time under up use "
    "want way well work world year".split()
)


def extract_keywords(text: str, top_n: int = 30) -> list[tuple[str, float]]:
    """Extract keywords using simple TF-IDF-like scoring.

    Returns list of (keyword, score) tuples sorted by score descending.
    """
    # Tokenize
    words = re.findall(r'\b[a-zA-Z][a-zA-Z0-9_-]{2,}\b', text.lower())

    # Filter stop words
    words = [w for w in words if w not in STOP_WORDS and len(w) > 2]

    # Count frequencies
    freq = collections.Counter(words)
    total = len(words) if words else 1

    # Also extract bigrams for compound terms
    bigrams = []
    for i in range(len(words) - 1):
        bg = f"{words[i]} {words[i+1]}"
        bigrams.append(bg)
    bigram_freq = collections.Counter(bigrams)

    # Score: TF * log boost for less common terms
    scored = {}
    for word, count in freq.items():
        tf = count / total
        # Boost terms that appear multiple times but aren't ubiquitous
        rarity = math.log(1 + total / (count + 1))
        scored[word] = round(tf * rarity * 1000, 4)

    # Add high-frequency bigrams
    for bg, count in bigram_freq.most_common(20):
        if count >= 2:
            scored[bg] = round((count / total) * 500, 4)

    # Sort by score
    ranked = sorted(scored.items(), key=lambda x: x[1], reverse=True)
    return ranked[:top_n]


def extract_topics(keywords: list[tuple[str, float]]) -> list[str]:
    """Cluster keywords into topic labels.

    Simple approach: group by semantic proximity using keyword overlap.
    """
    # Topic seeds — map keywords to higher-level topics
    topic_map = {
        "ai": "artificial-intelligence", "agent": "ai-agents",
        "agents": "ai-agents", "llm": "large-language-models",
        "mcp": "model-context-protocol", "claude": "anthropic",
        "gpt": "openai", "openai": "openai",
        "api": "developer-tools", "sdk": "developer-tools",
        "cli": "developer-tools", "tool": "developer-tools",
        "python": "programming", "typescript": "programming",
        "rust": "programming", "code": "programming",
        "startup": "business", "growth": "business",
        "saas": "business", "revenue": "business",
        "workflow": "automation", "automation": "automation",
        "prompt": "prompt-engineering", "rag": "retrieval-augmented-generation",
        "embedding": "embeddings", "vector": "embeddings",
        "twitter": "social-media", "tweet": "social-media",
        "engagement": "social-media", "content": "content-strategy",
    }

    topics = set()
    for kw, score in keywords:
        for term, topic in topic_map.items():
            if term in kw:
                topics.add(topic)
                break

    return sorted(topics)


def ingest_articles(conn) -> int:
    """Ingest Kyle's articles from the configured articles directory."""
    if not ARTICLES_DIR.exists():
        print(f"Articles directory not found: {ARTICLES_DIR}")
        return 0

    count = 0
    # Scan both root .md files and subdirectory article.md files
    md_files = list(ARTICLES_DIR.glob("*.md")) + list(ARTICLES_DIR.glob("*/article.md"))
    for md_file in sorted(set(md_files)):
        # Skip non-article files
        if md_file.name.startswith(("ENGAGEMENT", "README", "STRATEGY")):
            continue

        content = md_file.read_text(encoding="utf-8", errors="replace")
        if len(content.strip()) < 100:
            continue

        # Extract title from first heading or filename
        title_match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
        title = title_match.group(1) if title_match else md_file.stem.replace("-", " ").title()

        word_count = len(content.split())
        keywords = extract_keywords(content)
        topics = extract_topics(keywords)

        conn.execute("""
            INSERT INTO user_voice (source_type, source_id, title, content,
                keywords_json, topics_json, word_count)
            VALUES ('article', ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_type, source_id) DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                keywords_json = excluded.keywords_json,
                topics_json = excluded.topics_json,
                word_count = excluded.word_count,
                ingested_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """, (
            str(md_file),
            title,
            content,
            json.dumps([{"keyword": k, "score": s} for k, s in keywords]),
            json.dumps(topics),
            word_count,
        ))
        count += 1
        print(f"  Article: {title} ({word_count} words, {len(keywords)} keywords, {len(topics)} topics)")

    conn.commit()
    return count


def get_api_key() -> str:
    """Get SocialData API key."""
    key = os.environ.get("SOCIALDATA_KEY")
    if key:
        return key
    try:
        result = subprocess.run(
            ["bws", "secret", "get", BWS_SECRET_ID],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return json.loads(result.stdout)["value"]
    except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError):
        pass
    raise SystemExit("ERROR: Set SOCIALDATA_KEY env var or ensure bws is configured")


def ingest_kyle_tweets(conn) -> int:
    """Ingest Kyle's recent tweets and replies via SocialData."""
    api_key = get_api_key()
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    })

    # Resolve Kyle's user_id
    resp = session.get(f"{API_BASE}/twitter/user/{KYLE_HANDLE}", timeout=15)
    if resp.status_code != 200:
        print(f"  Failed to resolve @{KYLE_HANDLE}: HTTP {resp.status_code}")
        return 0
    kyle_data = resp.json()
    kyle_id = str(kyle_data.get("id"))
    print(f"  Resolved @{KYLE_HANDLE} → uid={kyle_id}")

    count = 0
    cursor = None
    for page in range(3):  # 3 pages of tweets
        params = {}
        if cursor:
            params["cursor"] = cursor

        resp = session.get(f"{API_BASE}/twitter/user/{kyle_id}/tweets",
                           params=params, timeout=15)
        if resp.status_code != 200:
            print(f"  API error: HTTP {resp.status_code}")
            break

        data = resp.json()
        tweets = data.get("tweets", [])
        if not tweets:
            break

        for tw in tweets:
            tw_id = str(tw.get("id_str", tw.get("id", "")))
            text = tw.get("full_text") or tw.get("text") or ""
            if not tw_id or not text:
                continue

            # Determine source type
            if tw.get("in_reply_to_status_id"):
                source_type = "reply"
            else:
                source_type = "tweet"

            keywords = extract_keywords(text, top_n=10)
            topics = extract_topics(keywords)

            conn.execute("""
                INSERT INTO user_voice (source_type, source_id, title, content,
                    keywords_json, topics_json, word_count)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_type, source_id) DO UPDATE SET
                    content = excluded.content,
                    keywords_json = excluded.keywords_json,
                    topics_json = excluded.topics_json,
                    word_count = excluded.word_count,
                    ingested_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """, (
                source_type,
                tw_id,
                None,
                text,
                json.dumps([{"keyword": k, "score": s} for k, s in keywords]),
                json.dumps(topics),
                len(text.split()),
            ))
            count += 1

        conn.commit()
        cursor = data.get("next_cursor")
        if not cursor:
            break
        time.sleep(0.2)

    return count


def main():
    parser = argparse.ArgumentParser(description="Ingest user voice for scoring")
    parser.add_argument("--articles-only", action="store_true")
    parser.add_argument("--tweets-only", action="store_true")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        total = 0

        if not args.tweets_only:
            print("Ingesting articles...")
            n = ingest_articles(conn)
            print(f"  {n} articles ingested\n")
            total += n

        if not args.articles_only:
            print("Ingesting Kyle's tweets...")
            n = ingest_kyle_tweets(conn)
            print(f"  {n} tweets ingested\n")
            total += n

        print(f"Total user voice entries: {total}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
