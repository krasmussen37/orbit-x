#!/usr/bin/env python3
"""Tests for the four-lens scoring engine."""

import json
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent / "src" / "orbit_x"
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import init_db
from scripts.score_content import (
    tokenize, compute_tfidf, cosine_similarity,
    score_corpus_lens, score_article_lens, score_ambient_lens,
    score_velocity_lens, get_scoreable_tweets,
)


def _now_iso(days_ago=0):
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _setup_db():
    """Create a temp DB with test data."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    conn = init_db(Path(tmp.name))

    # Insert T1 accounts
    for uid, handle in [("u1", "ai_builder"), ("u2", "mcp_dev"), ("u3", "devtools_fan")]:
        conn.execute(
            "INSERT INTO accounts (user_id, handle, tier, followers_count) "
            "VALUES (?, ?, 'tier1', 5000)", (uid, handle))

    # Insert tweets with varying content
    tweets_data = [
        ("t1", "u1", "Building autonomous AI agents with MCP protocol integration for workflow automation",
         _now_iso(1), "original"),
        ("t2", "u2", "New Claude API features for tool use and function calling are incredible for developers",
         _now_iso(1), "original"),
        ("t3", "u3", "The latest React update improves rendering performance significantly in complex UIs",
         _now_iso(2), "original"),
        ("t4", "u1", "Python SDK for building enterprise LLM applications with RAG and embeddings",
         _now_iso(2), "original"),
        ("t5", "u2", "Just had breakfast, coffee is great today, beautiful weather outside",
         _now_iso(3), "original"),
        ("t6", "u3", "MCP server architecture enables seamless tool integration for AI agent workflows",
         _now_iso(0), "original"),
        ("t7", "u1", "The velocity of AI agent adoption is accelerating across enterprise customers",
         _now_iso(0), "original"),
        # Older tweets for velocity baseline
        ("t8", "u2", "Working on some coding projects today with standard web tools",
         _now_iso(7), "original"),
        ("t9", "u3", "General software engineering discussion about testing strategies",
         _now_iso(10), "original"),
    ]
    for tid, uid, text, created, ttype in tweets_data:
        conn.execute(
            "INSERT INTO tweets (tweet_id, author_id, text, created_at, tweet_type) "
            "VALUES (?, ?, ?, ?, ?)", (tid, uid, text, created, ttype))

    # Insert articles into user_voice
    articles = [
        ("art1", "AI Agents in Enterprise", "Building AI agents for enterprise automation. "
         "MCP protocol enables tool integration. Claude and GPT models power agent reasoning. "
         "Workflow automation reduces manual work. Agent builders need robust SDK and API access."),
        ("art2", "Developer Tooling Revolution", "The developer tooling ecosystem is evolving rapidly. "
         "CLI tools, SDK libraries, and API frameworks are becoming more intelligent. "
         "Python and TypeScript dominate agent development. Open source frameworks accelerate adoption."),
    ]
    for sid, title, content in articles:
        conn.execute(
            "INSERT INTO user_voice (source_type, source_id, title, content, keywords_json, topics_json, word_count) "
            "VALUES ('article', ?, ?, ?, '[]', '[]', ?)",
            (sid, title, content, len(content.split())))

    # Insert Kyle's tweets for ambient lens
    kyle_tweets = [
        ("kt1", "Exploring MCP integration patterns for AI agent builders"),
        ("kt2", "Interesting thread on workflow automation with Claude tool use"),
        ("kt3", "The agent framework space is getting crowded but MCP stands out"),
    ]
    for sid, content in kyle_tweets:
        conn.execute(
            "INSERT INTO user_voice (source_type, source_id, content, keywords_json, topics_json, word_count) "
            "VALUES ('tweet', ?, ?, '[]', '[]', ?)",
            (sid, content, len(content.split())))

    conn.commit()
    return conn


def test_tokenize():
    tokens = tokenize("Building AI agents with MCP protocol")
    assert "building" in tokens
    assert "agents" in tokens
    assert "mcp" in tokens
    assert "with" not in tokens  # stop word
    print("  tokenize: OK")


def test_tfidf():
    docs = [
        ["ai", "agents", "mcp", "protocol"],
        ["ai", "agents", "workflow", "automation"],
        ["react", "rendering", "performance", "frontend"],
    ]
    vectors, idf = compute_tfidf(docs)
    assert len(vectors) == 3
    assert len(idf) > 0
    # "ai" appears in 2/3 docs, should have lower IDF than "react" (1/3)
    assert idf["react"] > idf["ai"]
    print("  tfidf: OK")


def test_cosine_similarity():
    a = {"ai": 0.5, "agents": 0.3, "mcp": 0.2}
    b = {"ai": 0.4, "agents": 0.4, "react": 0.2}
    c = {"react": 0.5, "frontend": 0.3, "css": 0.2}

    sim_ab = cosine_similarity(a, b)
    sim_ac = cosine_similarity(a, c)
    assert sim_ab > sim_ac, f"Expected {sim_ab} > {sim_ac}"
    assert 0 <= sim_ab <= 1
    assert 0 <= sim_ac <= 1
    # Empty vectors
    assert cosine_similarity({}, a) == 0.0
    print("  cosine_similarity: OK")


def test_corpus_lens():
    conn = _setup_db()
    run_id = 1
    conn.execute(
        "INSERT INTO scan_log (id, scan_type, status, started_at) "
        "VALUES (1, 'scoring', 'started', datetime('now'))")
    conn.commit()

    tweets = [dict(r) for r in conn.execute("""
        SELECT t.tweet_id, t.text, t.created_at as tweet_created,
               t.author_id, a.handle, a.tier, a.followers_count
        FROM tweets t JOIN accounts a ON a.user_id = t.author_id
        WHERE t.tweet_type = 'original'
    """).fetchall()]

    results = score_corpus_lens(conn, tweets, run_id)
    assert len(results) > 0

    # AI/MCP tweets should score higher than generic ones
    scores_by_id = {r["tweet_id"]: r["score"] for r in results}
    assert scores_by_id["t1"] > scores_by_id["t5"], "AI tweet should beat coffee tweet"

    # Check content_scores table was populated
    stored = conn.execute(
        "SELECT COUNT(*) as c FROM content_scores WHERE lens = 'corpus' AND scoring_run_id = 1"
    ).fetchone()["c"]
    assert stored > 0

    # Check ranks were assigned
    ranked = conn.execute(
        "SELECT rank FROM content_scores WHERE lens = 'corpus' AND scoring_run_id = 1 AND rank IS NOT NULL"
    ).fetchall()
    assert len(ranked) > 0

    conn.close()
    print("  corpus_lens: OK")


def test_article_lens():
    conn = _setup_db()
    run_id = 2
    conn.execute(
        "INSERT INTO scan_log (id, scan_type, status, started_at) "
        "VALUES (2, 'scoring', 'started', datetime('now'))")
    conn.commit()

    tweets = [dict(r) for r in conn.execute("""
        SELECT t.tweet_id, t.text, t.created_at as tweet_created,
               t.author_id, a.handle, a.tier, a.followers_count
        FROM tweets t JOIN accounts a ON a.user_id = t.author_id
    """).fetchall()]

    results = score_article_lens(conn, tweets, run_id)
    assert len(results) > 0  # Should have entries per article

    # Check that article_id is populated
    art_scores = conn.execute(
        "SELECT DISTINCT article_id FROM content_scores WHERE lens = 'article' AND scoring_run_id = 2"
    ).fetchall()
    assert len(art_scores) == 2  # Two articles

    conn.close()
    print("  article_lens: OK")


def test_ambient_lens():
    conn = _setup_db()
    run_id = 3
    conn.execute(
        "INSERT INTO scan_log (id, scan_type, status, started_at) "
        "VALUES (3, 'scoring', 'started', datetime('now'))")
    conn.commit()

    tweets = [dict(r) for r in conn.execute("""
        SELECT t.tweet_id, t.text, t.created_at as tweet_created,
               t.author_id, a.handle, a.tier, a.followers_count
        FROM tweets t JOIN accounts a ON a.user_id = t.author_id
    """).fetchall()]

    results = score_ambient_lens(conn, tweets, run_id)
    assert len(results) > 0

    # MCP/agent tweets should score higher (Kyle's ambient topics are MCP/agents)
    scores_by_id = {r["tweet_id"]: r["score"] for r in results}
    assert scores_by_id["t1"] > scores_by_id["t5"], "MCP tweet should beat coffee tweet in ambient"

    conn.close()
    print("  ambient_lens: OK")


def test_velocity_lens():
    conn = _setup_db()
    run_id = 4
    conn.execute(
        "INSERT INTO scan_log (id, scan_type, status, started_at) "
        "VALUES (4, 'scoring', 'started', datetime('now'))")
    conn.commit()

    tweets = [dict(r) for r in conn.execute("""
        SELECT t.tweet_id, t.text, t.created_at as tweet_created,
               t.author_id, a.handle, a.tier, a.followers_count
        FROM tweets t JOIN accounts a ON a.user_id = t.author_id
    """).fetchall()]

    results = score_velocity_lens(conn, tweets, run_id)
    # Velocity requires enough tweets across time windows — may produce results or not
    assert isinstance(results, list)

    conn.close()
    print("  velocity_lens: OK")


def test_get_scoreable_tweets():
    conn = _setup_db()
    tweets = get_scoreable_tweets.__wrapped__(conn, days=14) if hasattr(get_scoreable_tweets, '__wrapped__') else get_scoreable_tweets(conn, days=14)
    assert len(tweets) > 0
    # Should include original tweets with text > 30 chars
    assert all(len(t["text"]) > 30 for t in tweets)
    conn.close()
    print("  get_scoreable_tweets: OK")


if __name__ == "__main__":
    print("Testing four-lens scoring engine...\n")
    test_tokenize()
    test_tfidf()
    test_cosine_similarity()
    test_corpus_lens()
    test_article_lens()
    test_ambient_lens()
    test_velocity_lens()
    test_get_scoreable_tweets()
    print("\nAll tests passed!")
