#!/usr/bin/env python3
"""C7: REST API — FastAPI service for X Social Graph Engine v2.

Endpoints:
    POST /api/v1/tiers/recalc    — Weekly tier recomputation (T2/T3 cascade)
    POST /api/v1/scoring/run     — Daily four-lens scoring + opportunities
    GET  /api/v1/tiers           — Current tier state
    GET  /api/v1/tiers/{handle}  — Single account tier info
    GET  /api/v1/scoring/latest  — Most recent scoring results
    GET  /api/v1/opportunities   — Pending engagement opportunities
    GET  /api/v1/health          — Health check

Usage:
    uvicorn src.api:app --host 0.0.0.0 --port 8042 --reload
    # or
    python src/api.py
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import (
    get_db_path, init_db, get_t1_accounts, get_account_by_handle,
    get_pending_opportunities, get_latest_scores,
)

app = FastAPI(
    title="X Social Graph Engine v2",
    version="2.0.0",
    description="Persistent social graph engine for X/Twitter engagement optimization",
)


# --- Request/Response Models ---

class RecalcRequest(BaseModel):
    min_edges: int = 2
    include_t3: bool = True


class RecalcResponse(BaseModel):
    status: str
    t2_count: int
    t3_count: int
    duration_seconds: float
    timestamp: str


class ScoringRequest(BaseModel):
    days: int = 14
    lenses: list[str] = ["corpus", "article", "ambient", "velocity"]
    top_n: int = 10


class ScoringResponse(BaseModel):
    status: str
    tweets_scored: int
    run_id: int
    lenses_run: list[str]
    duration_seconds: float
    timestamp: str


class TierInfo(BaseModel):
    handle: str
    user_id: str
    tier: str
    score: Optional[float] = None
    engagement_ratio: Optional[float] = None
    niche_relevance: Optional[float] = None
    followers_count: int = 0
    connective_value: Optional[float] = None


class OpportunityInfo(BaseModel):
    tweet_id: str
    handle: str
    tier: str
    score: float
    reason: Optional[str] = None
    tweet_text: str
    followers_count: int = 0


class HealthResponse(BaseModel):
    status: str
    database: str
    accounts: int
    tweets: int
    last_scan: Optional[str] = None


# --- Endpoints ---

@app.get("/api/v1/health", response_model=HealthResponse)
async def health():
    """Health check endpoint."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        acct_count = conn.execute("SELECT COUNT(*) as c FROM accounts").fetchone()["c"]
        tweet_count = conn.execute("SELECT COUNT(*) as c FROM tweets").fetchone()["c"]
        last_scan = conn.execute(
            "SELECT started_at FROM scan_log ORDER BY started_at DESC LIMIT 1"
        ).fetchone()

        return HealthResponse(
            status="ok",
            database=str(db_path),
            accounts=acct_count,
            tweets=tweet_count,
            last_scan=last_scan["started_at"] if last_scan else None,
        )
    finally:
        conn.close()


@app.get("/api/v1/tiers")
async def get_tiers(tier: Optional[str] = None, limit: int = Query(default=100, le=500)):
    """Get current tier state."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        if tier:
            rows = conn.execute("""
                SELECT a.handle, a.user_id, a.tier, a.followers_count,
                       a.engagement_ratio, a.niche_relevance
                FROM accounts a
                WHERE a.tier = ?
                ORDER BY a.engagement_ratio DESC NULLS LAST
                LIMIT ?
            """, (tier, limit)).fetchall()
        else:
            rows = conn.execute("""
                SELECT a.handle, a.user_id, a.tier, a.followers_count,
                       a.engagement_ratio, a.niche_relevance
                FROM accounts a
                WHERE a.tier IN ('tier1', 'tier2', 'tier3', 'watchlist')
                ORDER BY
                    CASE a.tier
                        WHEN 'tier1' THEN 1 WHEN 'tier2' THEN 2
                        WHEN 'tier3' THEN 3 ELSE 4
                    END,
                    a.engagement_ratio DESC NULLS LAST
                LIMIT ?
            """, (limit,)).fetchall()

        # Summary counts
        counts = conn.execute("""
            SELECT tier, COUNT(*) as cnt FROM accounts
            WHERE tier IN ('tier1', 'tier2', 'tier3', 'watchlist')
            GROUP BY tier
        """).fetchall()

        return {
            "summary": {r["tier"]: r["cnt"] for r in counts},
            "accounts": [dict(r) for r in rows],
        }
    finally:
        conn.close()


@app.get("/api/v1/tiers/{handle}")
async def get_tier_detail(handle: str):
    """Get detailed tier info for a single account."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        acct = get_account_by_handle(conn, handle)
        if not acct:
            raise HTTPException(status_code=404, detail=f"Account not found: {handle}")

        # Get latest score
        score_row = conn.execute("""
            SELECT * FROM tier_scores
            WHERE account_id = ?
            ORDER BY last_calculated DESC LIMIT 1
        """, (acct["user_id"],)).fetchone()

        result = dict(acct)
        if score_row:
            result["latest_score"] = dict(score_row)
            result["latest_score"]["factors"] = json.loads(score_row["factors_json"])

        # Get edge summary
        edges = conn.execute("""
            SELECT interaction_type, COUNT(*) as cnt
            FROM edges
            WHERE from_account = ? OR to_account = ?
            GROUP BY interaction_type
        """, (acct["user_id"], acct["user_id"])).fetchall()
        result["edge_summary"] = {r["interaction_type"]: r["cnt"] for r in edges}

        return result
    finally:
        conn.close()


@app.post("/api/v1/tiers/recalc", response_model=RecalcResponse)
async def recalc_tiers(req: RecalcRequest = RecalcRequest()):
    """Weekly tier recomputation — re-score accounts, extract T2/T3."""
    import time
    start = time.time()

    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        # Run tier scoring on all accounts
        from scripts.score_tiers import run_scoring
        rows = conn.execute(
            "SELECT user_id, handle FROM accounts ORDER BY handle"
        ).fetchall()
        accounts = [(r["user_id"], r["handle"]) for r in rows]
        run_scoring(conn, accounts)

        # Extract T2
        from scripts.extract_tiers import extract_t2, extract_t3
        t2 = extract_t2(conn, min_edges=req.min_edges)
        t3_count = 0
        if req.include_t3:
            t3 = extract_t3(conn)
            t3_count = len(t3)

        duration = time.time() - start
        return RecalcResponse(
            status="success",
            t2_count=len(t2),
            t3_count=t3_count,
            duration_seconds=round(duration, 2),
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/api/v1/scoring/run", response_model=ScoringResponse)
async def run_scoring(req: ScoringRequest = ScoringRequest()):
    """Daily scoring — run four-lens engine and score opportunities."""
    import time
    start = time.time()

    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        from scripts.score_content import (
            get_scoreable_tweets, score_corpus_lens, score_article_lens,
            score_ambient_lens, score_velocity_lens,
        )

        tweets = get_scoreable_tweets(conn, days=req.days)
        if not tweets:
            return ScoringResponse(
                status="no_data", tweets_scored=0, run_id=0,
                lenses_run=[], duration_seconds=0,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )

        run_id_row = conn.execute(
            "SELECT COALESCE(MAX(scoring_run_id), 0) + 1 as next_id FROM content_scores"
        ).fetchone()
        run_id = run_id_row["next_id"]

        lens_map = {
            "corpus": score_corpus_lens,
            "article": score_article_lens,
            "ambient": score_ambient_lens,
            "velocity": score_velocity_lens,
        }

        lenses_run = []
        for lens in req.lenses:
            if lens in lens_map:
                lens_map[lens](conn, tweets, run_id)
                lenses_run.append(lens)

        # Score opportunities
        from scripts.score_opportunities import score_opportunity
        from db.models import insert_opportunity
        for tw in tweets[:200]:
            result = score_opportunity(conn, tw)
            if result["score"] >= 20:
                insert_opportunity(conn, result["tweet_id"], result["author_id"],
                                   result["score"], result["reason"])
        conn.commit()

        duration = time.time() - start
        return ScoringResponse(
            status="success",
            tweets_scored=len(tweets),
            run_id=run_id,
            lenses_run=lenses_run,
            duration_seconds=round(duration, 2),
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/api/v1/scoring/latest")
async def get_latest_scoring(
    lens: Optional[str] = None,
    limit: int = Query(default=20, le=100),
):
    """Get most recent scoring results."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        lenses = [lens] if lens else ["corpus", "article", "ambient", "velocity"]
        results = {}

        for l in lenses:
            rows = conn.execute("""
                SELECT cs.tweet_id, cs.lens, cs.score, cs.article_id,
                       t.text, t.created_at as tweet_created,
                       a.handle, a.tier, a.followers_count
                FROM content_scores cs
                JOIN tweets t ON t.tweet_id = cs.tweet_id
                JOIN accounts a ON a.user_id = t.author_id
                WHERE cs.lens = ?
                  AND cs.scoring_run_id = (
                      SELECT MAX(scoring_run_id) FROM content_scores WHERE lens = ?
                  )
                ORDER BY cs.score DESC
                LIMIT ?
            """, (l, l, limit)).fetchall()
            results[l] = [dict(r) for r in rows]

        return {"lenses": results}
    finally:
        conn.close()


@app.get("/api/v1/opportunities")
async def get_opportunities(
    limit: int = Query(default=20, le=100),
    status: str = "pending",
):
    """Get engagement opportunities."""
    db_path = get_db_path()
    conn = init_db(db_path)
    try:
        opps = get_pending_opportunities(conn, limit=limit)
        return {
            "count": len(opps),
            "opportunities": [dict(o) for o in opps],
        }
    finally:
        conn.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.api:app", host="127.0.0.1", port=8042, reload=True)
