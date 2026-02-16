#!/usr/bin/env python3
"""X Social Graph Engine MCP Server

FastMCP server wrapping the X Social Graph Engine for AI agent consumption.

Tools:
- score_tweets: Run four-lens scoring engine and return ranked results
- get_tiers: Get current T1/T2/T3 tier state with summary counts
- recommend_engagement: Get top N engagement opportunities
- refresh_tiers: Trigger tier recomputation (re-score accounts, extract T2/T3)
- graph_status: Get database health and stats

Usage:
    python src/mcp_server.py
"""

import sys
from pathlib import Path

# Add package root to path for imports
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastmcp import FastMCP
from db.models import (
    get_db_path,
    init_db,
    get_t1_accounts,
    get_pending_opportunities,
    get_latest_scores,
)
from scripts.score_content import (
    get_scoreable_tweets,
    score_corpus_lens,
    score_article_lens,
    score_ambient_lens,
    score_velocity_lens,
)
from scripts.score_tiers import run_scoring, score_account
from scripts.extract_tiers import extract_t2, extract_t3

mcp = FastMCP("X Social Graph Engine")


def _row_to_dict(row) -> dict:
    """Convert sqlite3.Row to dict."""
    if row is None:
        return None
    return dict(row)


def _rows_to_dicts(rows: list) -> list[dict]:
    """Convert list of sqlite3.Row objects to list of dicts."""
    return [dict(row) for row in rows]


@mcp.tool()
def score_tweets(lens: str = "all", days: int = 14, top: int = 20) -> dict:
    """Run the four-lens scoring engine and return ranked results.

    Args:
        lens: Which lens to use - "corpus", "article", "ambient", "velocity", or "all" (default)
        days: Score tweets from last N days (default: 14)
        top: Return top N results per lens (default: 20)

    Returns:
        dict with keys: "corpus", "article", "ambient", "velocity" (depending on lens param)
        Each value is a list of scored tweets sorted by score descending
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        # Get tweets to score
        tweets = get_scoreable_tweets(conn, days=days)
        if not tweets:
            return {"error": "No tweets found to score. Run ingestion first."}

        # Create scoring run
        cur = conn.execute(
            "INSERT INTO scan_log (scan_type, status, started_at) "
            "VALUES ('scoring', 'started', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))"
        )
        conn.commit()
        run_id = cur.lastrowid

        results = {}
        lenses = ["corpus", "article", "ambient", "velocity"] if lens == "all" else [lens]

        for lens_name in lenses:
            if lens_name == "corpus":
                scored = score_corpus_lens(conn, tweets, run_id)
                results["corpus"] = scored[:top]
            elif lens_name == "article":
                article_results = score_article_lens(conn, tweets, run_id)
                # Flatten article results: return top N per article
                flattened = {}
                for article_title, scores in article_results.items():
                    flattened[article_title] = scores[:top]
                results["article"] = flattened
            elif lens_name == "ambient":
                scored = score_ambient_lens(conn, tweets, run_id)
                results["ambient"] = scored[:top]
            elif lens_name == "velocity":
                scored = score_velocity_lens(conn, tweets, run_id)
                results["velocity"] = scored[:top]

        # Finalize scan log
        total_scored = conn.execute(
            "SELECT COUNT(*) as c FROM content_scores WHERE scoring_run_id = ?",
            (run_id,)
        ).fetchone()["c"]

        conn.execute("""
            UPDATE scan_log SET status = 'success', records_processed = ?,
                   completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
        """, (total_scored, run_id))
        conn.commit()

        return {
            "run_id": run_id,
            "tweets_scored": len(tweets),
            "lenses": lenses,
            "results": results,
        }

    except Exception as e:
        return {"error": f"Scoring failed: {str(e)}"}
    finally:
        if conn:
            conn.close()


@mcp.tool()
def get_tiers(tier: str = None, limit: int = 100) -> dict:
    """Get current T1/T2/T3 tier state with account lists and summary counts.

    Args:
        tier: Filter by specific tier ("tier1", "tier2", "tier3") or None for all tiers
        limit: Maximum accounts to return per tier (default: 100)

    Returns:
        dict with tier names as keys, each containing:
        - count: total accounts in tier
        - accounts: list of account dicts with handle, name, followers, etc.
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        result = {}
        tiers_to_fetch = [tier] if tier else ["tier1", "tier2", "tier3"]

        for tier_name in tiers_to_fetch:
            rows = conn.execute("""
                SELECT user_id, handle, name, bio, followers_count, following_count,
                       engagement_ratio, niche_relevance, tier, last_scanned_at
                FROM accounts
                WHERE tier = ?
                ORDER BY followers_count DESC
                LIMIT ?
            """, (tier_name, limit)).fetchall()

            accounts = _rows_to_dicts(rows)

            # Get total count (might exceed limit)
            total = conn.execute(
                "SELECT COUNT(*) as c FROM accounts WHERE tier = ?",
                (tier_name,)
            ).fetchone()["c"]

            result[tier_name] = {
                "count": total,
                "accounts": accounts,
                "showing": len(accounts),
            }

        # Add overall summary
        summary = conn.execute("""
            SELECT tier, COUNT(*) as count
            FROM accounts
            WHERE tier IN ('tier1', 'tier2', 'tier3')
            GROUP BY tier
        """).fetchall()

        result["summary"] = {row["tier"]: row["count"] for row in summary}

        return result

    except Exception as e:
        return {"error": f"Failed to get tiers: {str(e)}"}
    finally:
        if conn:
            conn.close()


@mcp.tool()
def recommend_engagement(limit: int = 20, min_score: float = 0.0) -> dict:
    """Get top N engagement opportunities ranked by score.

    Args:
        limit: Number of opportunities to return (default: 20)
        min_score: Minimum score threshold (default: 0.0)

    Returns:
        dict with:
        - count: total opportunities found
        - opportunities: list of opportunity dicts with tweet text, author, score, etc.
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        # Get pending opportunities
        rows = get_pending_opportunities(conn, limit=limit)
        opportunities = _rows_to_dicts(rows)

        # Filter by min_score if specified
        if min_score > 0:
            opportunities = [opp for opp in opportunities if opp.get("score", 0) >= min_score]

        return {
            "count": len(opportunities),
            "opportunities": opportunities,
        }

    except Exception as e:
        return {"error": f"Failed to get engagement opportunities: {str(e)}"}
    finally:
        if conn:
            conn.close()


@mcp.tool()
def refresh_tiers(include_t3: bool = False, min_edges: int = 2) -> dict:
    """Trigger tier recomputation: re-score accounts and extract T2/T3.

    Args:
        include_t3: Also extract T3 accounts from T2 edges (default: False)
        min_edges: Minimum edge count for tier extraction (default: 2)

    Returns:
        dict with:
        - scored_count: number of accounts scored
        - t2_extracted: number of T2 accounts identified
        - t3_extracted: number of T3 accounts identified (if include_t3=True)
        - top_accounts: top 10 scored accounts
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        # Score all non-T1 accounts that have tweets
        rows = conn.execute("""
            SELECT DISTINCT a.user_id, a.handle
            FROM accounts a
            JOIN tweets t ON t.author_id = a.user_id
            WHERE a.tier != 'tier1'
            ORDER BY a.handle
        """).fetchall()

        accounts = [(r["user_id"], r["handle"]) for r in rows]

        # Run scoring
        scored = run_scoring(conn, accounts, verbose=False)

        # Extract T2
        t2_accounts = extract_t2(conn, min_edges=min_edges, verbose=False)

        # Extract T3 if requested
        t3_accounts = []
        if include_t3:
            t3_accounts = extract_t3(conn, min_edges=min_edges, verbose=False)

        # Get top 10 by score
        top_accounts = sorted(scored, key=lambda x: x["score"], reverse=True)[:10]

        return {
            "scored_count": len(scored),
            "t2_extracted": len(t2_accounts),
            "t3_extracted": len(t3_accounts) if include_t3 else None,
            "top_accounts": [
                {
                    "handle": a["handle"],
                    "score": a["score"],
                    "tier": a["tier"],
                    "engagement_ratio": a["engagement_ratio"],
                    "niche_relevance": a["niche_relevance"],
                }
                for a in top_accounts
            ],
        }

    except Exception as e:
        return {"error": f"Failed to refresh tiers: {str(e)}"}
    finally:
        if conn:
            conn.close()


@mcp.tool()
def graph_status() -> dict:
    """Get database health and statistics.

    Returns:
        dict with database stats including:
        - db_path: path to database file
        - total_accounts: total accounts in database
        - total_tweets: total tweets in database
        - total_edges: total edges (interactions) in database
        - tier_distribution: account counts by tier
        - recent_scans: last 10 scan log entries
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        # Get counts
        total_accounts = conn.execute("SELECT COUNT(*) as c FROM accounts").fetchone()["c"]
        total_tweets = conn.execute("SELECT COUNT(*) as c FROM tweets").fetchone()["c"]
        total_edges = conn.execute("SELECT COUNT(*) as c FROM edges").fetchone()["c"]

        # Tier distribution
        tier_rows = conn.execute("""
            SELECT tier, COUNT(*) as count
            FROM accounts
            GROUP BY tier
            ORDER BY count DESC
        """).fetchall()
        tier_distribution = {row["tier"]: row["count"] for row in tier_rows}

        # Recent scans
        scan_rows = conn.execute("""
            SELECT id, scan_type, target_id, status, started_at, completed_at,
                   records_processed, request_count, error_message
            FROM scan_log
            ORDER BY started_at DESC
            LIMIT 10
        """).fetchall()
        recent_scans = _rows_to_dicts(scan_rows)

        # Engagement opportunities
        pending_opps = conn.execute(
            "SELECT COUNT(*) as c FROM engagement_opportunities WHERE status = 'pending'"
        ).fetchone()["c"]

        return {
            "db_path": str(db_path),
            "total_accounts": total_accounts,
            "total_tweets": total_tweets,
            "total_edges": total_edges,
            "tier_distribution": tier_distribution,
            "pending_opportunities": pending_opps,
            "recent_scans": recent_scans,
        }

    except Exception as e:
        return {"error": f"Failed to get graph status: {str(e)}"}
    finally:
        if conn:
            conn.close()


@mcp.tool()
def enrich_with_grok(limit: int = 5, min_score: float = 20.0, dry_run: bool = True) -> dict:
    """Enrich top engagement opportunities with Grok semantic context.

    Calls xAI Grok API to generate reply angles, broader context, and risk
    assessment for the highest-scored pending opportunities.

    Args:
        limit: Number of opportunities to enrich (default: 5)
        min_score: Minimum opportunity score to consider (default: 20.0)
        dry_run: If True, preview without calling API (default: True)

    Returns:
        dict with enrichment results or preview of opportunities to enrich
    """
    conn = None
    try:
        db_path = get_db_path()
        conn = init_db(db_path)

        from scripts.grok_enrich import (
            get_top_opportunities, get_user_voice_summary,
            enrich_opportunity, update_opportunity, get_xai_api_key,
        )

        opps = get_top_opportunities(conn, limit=limit, min_score=min_score)
        if not opps:
            return {"message": "No unenriched opportunities found."}

        voice_summary = get_user_voice_summary(conn)

        if dry_run:
            preview = []
            for opp in opps:
                text = opp["tweet_text"][:120] + "..." if len(opp["tweet_text"]) > 120 else opp["tweet_text"]
                preview.append({
                    "handle": opp["handle"],
                    "tier": opp["tier"],
                    "score": opp["score"],
                    "text": text,
                })
            return {
                "mode": "dry_run",
                "count": len(preview),
                "estimated_cost": f"${len(preview) * 0.03:.2f}",
                "voice_context": voice_summary,
                "opportunities": preview,
            }

        api_key = get_xai_api_key()
        results = []
        for opp in opps:
            result = enrich_opportunity(api_key, opp, voice_summary)
            if "error" not in result:
                update_opportunity(conn, opp["id"], result)
                results.append({
                    "handle": opp["handle"],
                    "reply_angle": result.get("reply_angle", ""),
                    "risk": result.get("risk", "unknown"),
                })
        conn.commit()

        return {
            "enriched": len(results),
            "estimated_cost": f"${len(results) * 0.03:.2f}",
            "results": results,
        }

    except Exception as e:
        return {"error": f"Grok enrichment failed: {str(e)}"}
    finally:
        if conn:
            conn.close()


if __name__ == "__main__":
    # Run the MCP server
    mcp.run()
