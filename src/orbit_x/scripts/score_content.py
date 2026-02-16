#!/usr/bin/env python3
"""A6: Four-lens scoring engine — corpus, article, ambient, velocity.

Scores tweets from T1/T2/T3 accounts across four perspectives:

1. CORPUS LENS: Rank tweets against Kyle's full article archive
   - TF-IDF similarity between tweet text and combined article corpus
2. ARTICLE LENS: Rank tweets per individual article
   - Same as corpus but produces per-article ranked lists
3. AMBIENT LENS: Rank tweets against Kyle's recent engagement history
   - Match tweets to topics Kyle engages with (replies, likes, etc.)
4. VELOCITY LENS: Rank by topic acceleration across the graph
   - Surface spiking topics regardless of Kyle's prior interest

Usage:
    python scripts/score_lenses.py                    # score all lenses
    python scripts/score_lenses.py --lens corpus      # single lens
    python scripts/score_lenses.py --days 7           # tweets from last 7 days
    python scripts/score_lenses.py --top 20           # show top 20 per lens
"""

import argparse
import collections
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db

# Reuse keyword extraction from voice ingestion
from scripts.ingest_voice import extract_keywords, STOP_WORDS

LENSES = ["corpus", "article", "ambient", "velocity"]


def _assign_ranks(conn, lens: str, run_id: int, article_id: str = None):
    """Assign dense ranks within a scoring run for a lens."""
    if article_id:
        conn.execute("""
            UPDATE content_scores SET rank = (
                SELECT COUNT(*) + 1 FROM content_scores c2
                WHERE c2.lens = ? AND c2.scoring_run_id = ? AND c2.article_id = ?
                  AND c2.score > content_scores.score
            )
            WHERE lens = ? AND scoring_run_id = ? AND article_id = ?
        """, (lens, run_id, article_id, lens, run_id, article_id))
    else:
        conn.execute("""
            UPDATE content_scores SET rank = (
                SELECT COUNT(*) + 1 FROM content_scores c2
                WHERE c2.lens = ? AND c2.scoring_run_id = ?
                  AND c2.article_id IS NULL AND c2.score > content_scores.score
            )
            WHERE lens = ? AND scoring_run_id = ? AND article_id IS NULL
        """, (lens, run_id, lens, run_id))
    conn.commit()


def tokenize(text: str) -> list[str]:
    """Simple tokenizer: lowercase words, no stop words."""
    words = re.findall(r'\b[a-zA-Z][a-zA-Z0-9_-]{2,}\b', text.lower())
    return [w for w in words if w not in STOP_WORDS and len(w) > 2]


def compute_tfidf(documents: list[list[str]]) -> tuple[list[dict], dict]:
    """Compute TF-IDF vectors for a list of tokenized documents.

    Returns (tfidf_vectors, idf_dict).
    """
    n_docs = len(documents)
    if n_docs == 0:
        return [], {}

    # Document frequency
    df = collections.Counter()
    for doc in documents:
        unique = set(doc)
        for word in unique:
            df[word] += 1

    # IDF
    idf = {}
    for word, count in df.items():
        idf[word] = math.log((n_docs + 1) / (count + 1)) + 1

    # TF-IDF per document
    vectors = []
    for doc in documents:
        tf = collections.Counter(doc)
        total = len(doc) if doc else 1
        vec = {}
        for word, count in tf.items():
            vec[word] = (count / total) * idf.get(word, 1.0)
        vectors.append(vec)

    return vectors, idf


def cosine_similarity(vec_a: dict, vec_b: dict) -> float:
    """Cosine similarity between two sparse vectors."""
    common = set(vec_a.keys()) & set(vec_b.keys())
    if not common:
        return 0.0

    dot = sum(vec_a[k] * vec_b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))

    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def score_corpus_lens(conn, tweets: list, run_id: int) -> list[dict]:
    """CORPUS LENS: Score tweets against the combined article corpus."""
    articles = conn.execute(
        "SELECT content FROM user_voice WHERE source_type = 'article'"
    ).fetchall()

    if not articles:
        print("  No articles in user_voice. Run 'voice' command first.")
        return []

    # Build corpus document (all articles combined)
    corpus_text = " ".join(a["content"] for a in articles)
    corpus_tokens = tokenize(corpus_text)

    # Build TF-IDF for corpus + all tweets
    tweet_tokens = [tokenize(tw["text"]) for tw in tweets]
    all_docs = [corpus_tokens] + tweet_tokens
    vectors, idf = compute_tfidf(all_docs)

    corpus_vec = vectors[0]
    tweet_vecs = vectors[1:]

    results = []
    for i, tw in enumerate(tweets):
        sim = cosine_similarity(corpus_vec, tweet_vecs[i])
        score = round(sim * 100, 2)

        # Identify which corpus terms matched
        tw_toks = set(tweet_tokens[i])
        matching = sorted(
            [t for t in tw_toks if t in corpus_vec],
            key=lambda t: corpus_vec.get(t, 0), reverse=True
        )[:5]

        conn.execute("""
            INSERT INTO content_scores (tweet_id, lens, score, factors_json, scoring_run_id)
            VALUES (?, 'corpus', ?, ?, ?)
            ON CONFLICT(tweet_id, lens, article_id, scoring_run_id)
            DO UPDATE SET score = excluded.score, factors_json = excluded.factors_json,
                         scored_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """, (tw["tweet_id"], score,
              json.dumps({"similarity": round(sim, 4), "top_terms": matching}),
              run_id))

        results.append({"tweet_id": tw["tweet_id"], "score": score, "text": tw["text"],
                        "handle": tw["handle"], "tier": tw["tier"]})

    conn.commit()
    _assign_ranks(conn, "corpus", run_id)
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


def score_article_lens(conn, tweets: list, run_id: int) -> dict[str, list[dict]]:
    """ARTICLE LENS: Score tweets per individual article."""
    articles = conn.execute(
        "SELECT source_id, title, content FROM user_voice WHERE source_type = 'article'"
    ).fetchall()

    if not articles:
        print("  No articles in user_voice. Run 'voice' command first.")
        return {}

    tweet_tokens = [tokenize(tw["text"]) for tw in tweets]
    all_results = {}

    for article in articles:
        art_tokens = tokenize(article["content"])
        all_docs = [art_tokens] + tweet_tokens
        vectors, idf = compute_tfidf(all_docs)
        art_vec = vectors[0]
        tweet_vecs = vectors[1:]

        article_id = article["source_id"]
        title = article["title"] or Path(article_id).stem
        results = []

        for i, tw in enumerate(tweets):
            sim = cosine_similarity(art_vec, tweet_vecs[i])
            score = round(sim * 100, 2)

            conn.execute("""
                INSERT INTO content_scores (tweet_id, lens, score, article_id, factors_json, scoring_run_id)
                VALUES (?, 'article', ?, ?, ?, ?)
                ON CONFLICT(tweet_id, lens, article_id, scoring_run_id)
                DO UPDATE SET score = excluded.score, factors_json = excluded.factors_json,
                             scored_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """, (tw["tweet_id"], score, article_id,
                  json.dumps({"article_title": title, "similarity": round(sim, 4)}),
                  run_id))

            results.append({"tweet_id": tw["tweet_id"], "score": score, "text": tw["text"],
                            "handle": tw["handle"], "tier": tw["tier"]})

        conn.commit()
        _assign_ranks(conn, "article", run_id, article_id=article_id)
        results.sort(key=lambda x: x["score"], reverse=True)
        all_results[title] = results

    return all_results


def score_ambient_lens(conn, tweets: list, run_id: int) -> list[dict]:
    """AMBIENT LENS: Score tweets against Kyle's recent engagement topics."""
    # Load Kyle's tweets and replies from user_voice
    kyle_voice = conn.execute(
        "SELECT content FROM user_voice WHERE source_type IN ('tweet', 'reply') "
        "ORDER BY ingested_at DESC LIMIT 100"
    ).fetchall()

    if not kyle_voice:
        print("  No Kyle tweets in user_voice. Run 'voice --tweets-only' first.")
        return []

    # Build ambient context from Kyle's recent activity
    ambient_text = " ".join(v["content"] for v in kyle_voice)
    ambient_tokens = tokenize(ambient_text)

    tweet_tokens = [tokenize(tw["text"]) for tw in tweets]
    all_docs = [ambient_tokens] + tweet_tokens
    vectors, idf = compute_tfidf(all_docs)

    ambient_vec = vectors[0]
    tweet_vecs = vectors[1:]

    results = []
    for i, tw in enumerate(tweets):
        sim = cosine_similarity(ambient_vec, tweet_vecs[i])
        score = round(sim * 100, 2)

        tw_toks = set(tweet_tokens[i])
        matching = sorted(
            [t for t in tw_toks if t in ambient_vec],
            key=lambda t: ambient_vec.get(t, 0), reverse=True
        )[:5]

        conn.execute("""
            INSERT INTO content_scores (tweet_id, lens, score, factors_json, scoring_run_id)
            VALUES (?, 'ambient', ?, ?, ?)
            ON CONFLICT(tweet_id, lens, article_id, scoring_run_id)
            DO UPDATE SET score = excluded.score, factors_json = excluded.factors_json,
                         scored_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """, (tw["tweet_id"], score,
              json.dumps({"similarity": round(sim, 4), "ambient_matches": matching}),
              run_id))

        results.append({"tweet_id": tw["tweet_id"], "score": score, "text": tw["text"],
                        "handle": tw["handle"], "tier": tw["tier"]})

    conn.commit()
    _assign_ranks(conn, "ambient", run_id)
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


def score_velocity_lens(conn, tweets: list, run_id: int) -> list[dict]:
    """VELOCITY LENS: Rank by topic acceleration across the graph.

    Identifies topics that are spiking in the network regardless of
    Kyle's prior interest. Uses a sliding window to detect acceleration.
    """
    # Split tweets into two time windows: recent (3 days) and baseline (4-14 days)
    recent_tweets = []
    baseline_tweets = []
    now = datetime.now(timezone.utc)

    for tw in tweets:
        try:
            for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                         "%a %b %d %H:%M:%S %z %Y"):
                try:
                    created = datetime.strptime(tw["tweet_created"], fmt)
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    break
                except ValueError:
                    continue
            else:
                continue

            days_ago = (now - created).total_seconds() / 86400
            if days_ago <= 3:
                recent_tweets.append(tw)
            elif days_ago <= 14:
                baseline_tweets.append(tw)
        except Exception:
            continue

    if not recent_tweets:
        print("  No recent tweets (< 3 days) for velocity calculation.")
        return []

    # Extract topic frequencies for both windows
    def topic_freq(tweet_list):
        all_tokens = []
        for tw in tweet_list:
            all_tokens.extend(tokenize(tw["text"]))
        freq = collections.Counter(all_tokens)
        total = len(all_tokens) if all_tokens else 1
        return {k: v / total for k, v in freq.items()}

    recent_freq = topic_freq(recent_tweets)
    baseline_freq = topic_freq(baseline_tweets) if baseline_tweets else {}

    # Calculate velocity: recent_freq / baseline_freq (acceleration ratio)
    velocity = {}
    for term, recent_rate in recent_freq.items():
        baseline_rate = baseline_freq.get(term, 0.0001)  # small floor to avoid div/0
        vel = recent_rate / baseline_rate
        # Only care about terms that actually appear enough
        if recent_freq[term] * len(recent_tweets) >= 2:
            velocity[term] = vel

    # Score each tweet by how many high-velocity terms it contains
    results = []
    for tw in tweets:
        tw_tokens = set(tokenize(tw["text"]))
        score = 0.0
        matching_terms = []
        for token in tw_tokens:
            if token in velocity and velocity[token] > 1.5:
                score += velocity[token]
                matching_terms.append(token)

        # Normalize to 0-100 scale
        score = round(min(100, score * 5), 2)

        conn.execute("""
            INSERT INTO content_scores (tweet_id, lens, score, factors_json, scoring_run_id)
            VALUES (?, 'velocity', ?, ?, ?)
            ON CONFLICT(tweet_id, lens, article_id, scoring_run_id)
            DO UPDATE SET score = excluded.score,
                         factors_json = excluded.factors_json,
                         scored_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """, (tw["tweet_id"], score,
              json.dumps({"velocity_terms": matching_terms[:10]}), run_id))

        results.append({"tweet_id": tw["tweet_id"], "score": score, "text": tw["text"],
                        "handle": tw["handle"], "tier": tw["tier"],
                        "velocity_terms": matching_terms[:5]})

    conn.commit()
    _assign_ranks(conn, "velocity", run_id)
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


def get_scoreable_tweets(conn, days: int = 14) -> list[dict]:
    """Get tweets eligible for scoring."""
    rows = conn.execute("""
        SELECT t.tweet_id, t.text, t.created_at as tweet_created,
               t.author_id, a.handle, a.tier, a.followers_count
        FROM tweets t
        JOIN accounts a ON a.user_id = t.author_id
        WHERE t.tweet_type IN ('original', 'quote', 'reply')
          AND t.created_at >= datetime('now', ? || ' days')
          AND LENGTH(t.text) > 30
        ORDER BY t.created_at DESC
    """, (f"-{days}",)).fetchall()

    return [dict(r) for r in rows]


def main():
    parser = argparse.ArgumentParser(description="Four-lens scoring engine")
    parser.add_argument("--lens", choices=LENSES, help="Score single lens only")
    parser.add_argument("--days", type=int, default=14, help="Score tweets from last N days")
    parser.add_argument("--top", type=int, default=10, help="Show top N per lens")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        tweets = get_scoreable_tweets(conn, days=args.days)
        if not tweets:
            print("No tweets to score. Run ingestion first.")
            return

        print(f"Scoring {len(tweets)} tweets across {'all' if not args.lens else args.lens} lens(es)...\n")

        # Create a scoring run tracked in scan_log
        cur = conn.execute(
            "INSERT INTO scan_log (scan_type, status, started_at) "
            "VALUES ('scoring', 'started', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")
        conn.commit()
        run_id = cur.lastrowid

        lenses_to_run = [args.lens] if args.lens else LENSES

        for lens in lenses_to_run:
            print(f"{'='*50}")
            print(f"  {lens.upper()} LENS")
            print(f"{'='*50}")

            if lens == "corpus":
                results = score_corpus_lens(conn, tweets, run_id)
            elif lens == "article":
                article_results = score_article_lens(conn, tweets, run_id)
                # Show per-article results
                for title, results in article_results.items():
                    print(f"\n  Article: {title}")
                    for i, r in enumerate(results[:args.top], 1):
                        text = r["text"][:80] + "..." if len(r["text"]) > 80 else r["text"]
                        print(f"    {i}. [{r['score']:.1f}] @{r['handle']} ({r['tier']}): {text}")
                continue
            elif lens == "ambient":
                results = score_ambient_lens(conn, tweets, run_id)
            elif lens == "velocity":
                results = score_velocity_lens(conn, tweets, run_id)
            else:
                continue

            if results:
                for i, r in enumerate(results[:args.top], 1):
                    text = r["text"][:80] + "..." if len(r["text"]) > 80 else r["text"]
                    extra = ""
                    if lens == "velocity" and r.get("velocity_terms"):
                        extra = f" [{', '.join(r['velocity_terms'][:3])}]"
                    print(f"  {i}. [{r['score']:.1f}] @{r['handle']} ({r['tier']}): {text}{extra}")
            else:
                print("  (no results)")
            print()

        # Finalize scan_log
        total_scored = conn.execute(
            "SELECT COUNT(*) as c FROM content_scores WHERE scoring_run_id = ?",
            (run_id,)).fetchone()["c"]
        conn.execute("""
            UPDATE scan_log SET status = 'success', records_processed = ?,
                   completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                   metadata_json = ?
            WHERE id = ?
        """, (total_scored, json.dumps({"lenses": lenses_to_run}), run_id))
        conn.commit()

        print(f"Scoring run #{run_id} complete — {total_scored} scores stored.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
