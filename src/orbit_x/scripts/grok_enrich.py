#!/usr/bin/env python3
"""C5: Grok semantic enrichment — add context to top engagement opportunities.

For the highest-scored opportunities, uses xAI's Grok API to:
1. Generate a suggested reply angle based on Kyle's voice
2. Assess broader context around the tweet topic
3. Flag potential controversies or risks

Cost: ~$0.03/call. Only enriches top N opportunities to control spend.

Usage:
    python scripts/grok_enrich.py              # enrich top 10 pending
    python scripts/grok_enrich.py --top 5      # enrich top 5
    python scripts/grok_enrich.py --min-score 40  # only high-value opps
    python scripts/grok_enrich.py --dry-run    # preview without API calls
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db, start_scan, finish_scan

GROK_MODEL = "grok-3-mini"
GROK_API_URL = "https://api.x.ai/v1/chat/completions"


def get_xai_api_key() -> str:
    """Get xAI API key from env or BWS."""
    key = os.environ.get("XAI_API_KEY")
    if key:
        return key

    try:
        result = subprocess.run(
            ["bws", "secret", "get", "xai-api-key"],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            data = json.loads(result.stdout)
            return data["value"]
    except Exception:
        pass

    raise SystemExit("ERROR: Set XAI_API_KEY env var or configure BWS secret.")


def get_user_voice_summary(conn) -> str:
    """Get a brief summary of Kyle's voice for context."""
    rows = conn.execute("""
        SELECT source_type, content, keywords_json
        FROM user_voice
        ORDER BY ingested_at DESC
        LIMIT 20
    """).fetchall()

    if not rows:
        return "Kyle writes about AI agents, developer tools, CLI workflows, and infrastructure."

    topics = set()
    for r in rows:
        if r["keywords_json"]:
            kw = json.loads(r["keywords_json"])
            topics.update(kw[:5] if isinstance(kw, list) else [])

    if topics:
        return f"Kyle's topics: {', '.join(sorted(topics)[:15])}"
    return "Kyle writes about AI agents, developer tools, CLI workflows, and infrastructure."


def get_top_opportunities(conn, limit: int = 10, min_score: float = 0.0) -> list[dict]:
    """Get top pending engagement opportunities for enrichment."""
    rows = conn.execute("""
        SELECT eo.id, eo.tweet_id, eo.author_id, eo.score, eo.reason,
               eo.suggested_reply,
               t.text as tweet_text, t.created_at as tweet_created,
               t.likes_count, t.retweets_count, t.replies_count,
               a.handle, a.tier, a.followers_count, a.bio
        FROM engagement_opportunities eo
        JOIN tweets t ON t.tweet_id = eo.tweet_id
        JOIN accounts a ON a.user_id = eo.author_id
        WHERE eo.status = 'pending'
          AND eo.suggested_reply IS NULL
          AND eo.score >= ?
        ORDER BY eo.score DESC
        LIMIT ?
    """, (min_score, limit)).fetchall()

    return [dict(r) for r in rows]


def enrich_opportunity(api_key: str, opp: dict, voice_summary: str) -> dict:
    """Call Grok API to generate enrichment for one opportunity."""
    import requests

    prompt = f"""You are helping Kyle, a tech writer, decide how to engage with this tweet.

Kyle's focus: {voice_summary}

Tweet by @{opp['handle']} ({opp['tier']}, {opp['followers_count']:,} followers):
"{opp['tweet_text']}"

Current engagement: {opp['likes_count']} likes, {opp['replies_count']} replies, {opp['retweets_count']} retweets.

Provide:
1. REPLY ANGLE (1-2 sentences): A specific, non-generic angle Kyle could use to reply. Reference his expertise where relevant. Don't be sycophantic.
2. CONTEXT (1 sentence): What broader conversation or trend this tweet connects to.
3. RISK (one word: low/medium/high): Any controversy, brand risk, or reason to skip.

Format your response as JSON:
{{"reply_angle": "...", "context": "...", "risk": "low|medium|high"}}"""

    resp = requests.post(
        GROK_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROK_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7,
            "max_tokens": 300,
        },
        timeout=30,
    )

    if resp.status_code != 200:
        return {"error": f"API {resp.status_code}: {resp.text[:200]}"}

    data = resp.json()
    content = data["choices"][0]["message"]["content"]

    # Parse JSON from response
    try:
        # Handle markdown code blocks
        if "```" in content:
            content = content.split("```json")[-1].split("```")[0].strip()
            if not content:
                content = resp.json()["choices"][0]["message"]["content"]
                content = content.split("```")[-2].strip()

        result = json.loads(content)
        return result
    except (json.JSONDecodeError, IndexError, KeyError):
        # Fall back to raw text
        return {"reply_angle": content.strip(), "context": "", "risk": "low"}


def update_opportunity(conn, opp_id: int, enrichment: dict):
    """Store enrichment results in the engagement_opportunities table."""
    suggested_reply = enrichment.get("reply_angle", "")
    risk = enrichment.get("risk", "low")
    context = enrichment.get("context", "")

    # Combine into suggested_reply with metadata
    full_reply = suggested_reply
    if context:
        full_reply += f"\n\nContext: {context}"
    if risk and risk != "low":
        full_reply += f"\n\nRisk: {risk}"

    conn.execute("""
        UPDATE engagement_opportunities
        SET suggested_reply = ?,
            reason = COALESCE(reason, '') || ' | Grok: ' || ?
        WHERE id = ?
    """, (full_reply, f"risk={risk}", opp_id))


def main():
    parser = argparse.ArgumentParser(
        description="Grok semantic enrichment for engagement opportunities")
    parser.add_argument("--top", type=int, default=10,
                        help="Number of opportunities to enrich")
    parser.add_argument("--min-score", type=float, default=0.0,
                        help="Minimum score threshold")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview without calling API")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        scan_id = start_scan(conn, "grok_enrichment")

        # Get opportunities to enrich
        opps = get_top_opportunities(conn, limit=args.top,
                                      min_score=args.min_score)

        if not opps:
            print("No unenriched opportunities found.")
            finish_scan(conn, scan_id, status="skipped",
                        metadata={"reason": "no_opportunities"})
            return

        print(f"Found {len(opps)} opportunities to enrich.\n")

        voice_summary = get_user_voice_summary(conn)
        print(f"Voice context: {voice_summary}\n")

        if args.dry_run:
            print("=== DRY RUN — would enrich these: ===\n")
            for i, opp in enumerate(opps, 1):
                text = opp["tweet_text"][:100] + "..." if len(opp["tweet_text"]) > 100 else opp["tweet_text"]
                print(f"{i}. [{opp['score']:.1f}] @{opp['handle']} ({opp['tier']})")
                print(f"   {text}\n")
            print(f"Estimated cost: ~${len(opps) * 0.03:.2f}")
            finish_scan(conn, scan_id, status="skipped",
                        metadata={"reason": "dry_run", "count": len(opps)})
            return

        api_key = get_xai_api_key()
        enriched = 0
        errors = 0

        for i, opp in enumerate(opps, 1):
            text = opp["tweet_text"][:80] + "..." if len(opp["tweet_text"]) > 80 else opp["tweet_text"]
            print(f"[{i}/{len(opps)}] @{opp['handle']} [{opp['score']:.1f}]: {text}")

            result = enrich_opportunity(api_key, opp, voice_summary)

            if "error" in result:
                print(f"  ERROR: {result['error']}")
                errors += 1
                continue

            update_opportunity(conn, opp["id"], result)
            enriched += 1

            angle = result.get("reply_angle", "")[:80]
            risk = result.get("risk", "?")
            print(f"  Angle: {angle}")
            print(f"  Risk: {risk}\n")

        conn.commit()

        print(f"\nEnrichment complete: {enriched} enriched, {errors} errors.")
        print(f"Estimated cost: ~${enriched * 0.03:.2f}")

        finish_scan(conn, scan_id, status="success",
                    records_processed=enriched,
                    metadata={"enriched": enriched, "errors": errors,
                              "estimated_cost": round(enriched * 0.03, 2)})

    except Exception as e:
        print(f"ERROR: {e}")
        finish_scan(conn, scan_id, status="error",
                    metadata={"error": str(e)})
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
