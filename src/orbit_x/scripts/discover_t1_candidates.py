#!/usr/bin/env python3
"""D1: Discover missing T1 candidates from X search queries.

This script performs query-driven account discovery for the social graph project.
It uses X recent-search as an `x_search` fallback when Grok/xAI credentials are
not available in the environment.

Output: markdown report at $ORBIT_X_HOME/outputs/t1-candidates.md
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests


CONSUMER_KEY = os.environ.get("X_CONSUMER_KEY", "")
CONSUMER_SECRET_BWS_ID = "d62cdd29-cd23-4c94-ba82-b3e100f2dd6f"

# Current T1 baseline (24 handles) used for D1 cross-reference.
CURRENT_T1_24 = {
    "bcherny",
    "Steve_Yegge",
    "karpathy",
    "EXM7777",
    "nummanali",
    "_catwu",
    "Hesamation",
    "steipete",
    "ryancarson",
    "adocomplete",
    "zippoxer",
    "JackCulpan",
    "llm_san",
    "thedawgyg",
    "parcadei",
    "johncodes",
    "en_Clement",
    "hvent90",
    "businessbarista",
    "simonw",
    "doodlestein",
    "joaomdmoura",
    "JeromySonne",
    "jamie_maguire1",
}

QUERIES = [
    '"Claude Code" (tips OR workflow OR hooks OR subagents OR memory) -is:retweet lang:en',
    '(MCP OR "Model Context Protocol") (server OR tools OR integration OR protocol) -is:retweet lang:en',
    '("agentic coding" OR "AI coding agent") (CLI OR terminal OR developer) -is:retweet lang:en',
    '(OpenClaw OR Codex OR "Gemini CLI") (workflow OR agents OR automation) -is:retweet lang:en',
    '("AI agents" AND developers) (workflow OR production) -is:retweet lang:en',
]

# Suppress obvious off-niche results.
NEGATIVE_TERMS = ("crypto", "nft", "airdrop", "trading", "memecoin", "defi", "solana")
# Require at least two of these terms in bio + highest-engagement matching tweet.
POSITIVE_TERMS = (
    "agent",
    "mcp",
    "claude",
    "codex",
    "openclaw",
    "cli",
    "workflow",
    "automation",
    "developer",
    "protocol",
    "tool",
)


def get_consumer_secret() -> str:
    """Resolve X API consumer secret from env or BWS."""
    env_key = "X_CONSUMER_SECRET"
    secret = subprocess.run(
        ["bash", "-lc", f'echo "${env_key}"'],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    ).stdout.strip()
    if secret:
        return secret

    result = subprocess.run(
        ["bws", "secret", "get", CONSUMER_SECRET_BWS_ID],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    data = json.loads(result.stdout)
    return data["value"]


def get_bearer_token(consumer_key: str, consumer_secret: str) -> str:
    """Exchange app credentials for bearer token."""
    response = requests.post(
        "https://api.x.com/oauth2/token",
        auth=(consumer_key, consumer_secret),
        data={"grant_type": "client_credentials"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("access_token")
    if not token:
        raise RuntimeError("Missing access_token in auth response")
    return token


@dataclass
class CandidateAggregate:
    handle: str
    name: str
    description: str
    followers: int
    verified: bool
    hits: int = 0
    eng_total: int = 0
    max_eng: int = 0
    query_matches: set[str] = field(default_factory=set)
    best_tweet: str = ""

    def add_tweet(self, query: str, text: str, engagement: int) -> None:
        self.hits += 1
        self.eng_total += engagement
        self.query_matches.add(query)
        if engagement >= self.max_eng:
            self.max_eng = engagement
            self.best_tweet = text

    @property
    def avg_engagement(self) -> float:
        return self.eng_total / max(self.hits, 1)

    @property
    def engagement_ratio_pct(self) -> float:
        return (self.avg_engagement / max(self.followers, 1)) * 100

    def keyword_hits(self) -> int:
        haystack = f"{self.description} {self.best_tweet}".lower()
        return sum(term in haystack for term in POSITIVE_TERMS)

    def has_negative_term(self) -> bool:
        haystack = f"{self.description} {self.best_tweet}".lower()
        return any(term in haystack for term in NEGATIVE_TERMS)

    def score(self) -> float:
        # Weighted for query coverage + engagement quality + follower-normalized signal.
        return (
            (len(self.query_matches) * 2.5)
            + math.log1p(self.avg_engagement)
            + (self.engagement_ratio_pct * 25.0)
            + (0.3 if self.verified else 0.0)
            + (self.keyword_hits() * 0.2)
        )


def search_x_recent(
    bearer_token: str, query: str, pages: int
) -> list[tuple[dict, dict]]:
    """Return list of (tweet, user) tuples for a query."""
    headers = {"Authorization": f"Bearer {bearer_token}"}
    endpoint = "https://api.x.com/2/tweets/search/recent"
    page_token: str | None = None
    out: list[tuple[dict, dict]] = []

    for _ in range(pages):
        params = {
            "query": query,
            "max_results": 100,
            "tweet.fields": "public_metrics,created_at,lang,text,author_id",
            "expansions": "author_id",
            "user.fields": "username,name,description,verified,public_metrics",
        }
        if page_token:
            params["next_token"] = page_token

        resp = requests.get(endpoint, headers=headers, params=params, timeout=30)
        if resp.status_code != 200:
            break

        payload = resp.json()
        users_by_id = {
            user["id"]: user for user in payload.get("includes", {}).get("users", [])
        }
        for tweet in payload.get("data", []) or []:
            author = users_by_id.get(tweet.get("author_id"))
            if author:
                out.append((tweet, author))

        page_token = payload.get("meta", {}).get("next_token")
        if not page_token:
            break

    return out


def build_candidates(bearer_token: str, pages_per_query: int) -> list[CandidateAggregate]:
    """Fetch queries and score candidate accounts."""
    aggregates: dict[str, CandidateAggregate] = {}

    for query in QUERIES:
        results = search_x_recent(bearer_token, query=query, pages=pages_per_query)
        for tweet, user in results:
            handle = (user.get("username") or "").strip()
            if not handle:
                continue

            key = handle.lower()
            agg = aggregates.get(key)
            if not agg:
                metrics = user.get("public_metrics") or {}
                agg = CandidateAggregate(
                    handle=handle,
                    name=user.get("name") or "",
                    description=user.get("description") or "",
                    followers=metrics.get("followers_count", 0) or 0,
                    verified=bool(user.get("verified")),
                )
                aggregates[key] = agg

            tm = tweet.get("public_metrics") or {}
            engagement = (
                tm.get("like_count", 0)
                + tm.get("retweet_count", 0)
                + tm.get("reply_count", 0)
                + tm.get("quote_count", 0)
            )
            agg.add_tweet(query=query, text=tweet.get("text", ""), engagement=engagement)

    filtered: list[CandidateAggregate] = []
    baseline_lower = {h.lower() for h in CURRENT_T1_24}

    for agg in aggregates.values():
        handle_lower = agg.handle.lower()
        if handle_lower in baseline_lower:
            continue
        if not 5_000 <= agg.followers <= 100_000:
            continue
        if agg.keyword_hits() < 2:
            continue
        if agg.has_negative_term():
            continue
        if agg.max_eng < 15 and agg.avg_engagement < 5:
            continue
        filtered.append(agg)

    filtered.sort(key=lambda item: item.score(), reverse=True)
    return filtered


def write_report(path: Path, candidates: list[CandidateAggregate], top_n: int) -> None:
    """Write markdown report for D1 output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# D1 — T1 Candidate Discovery (x_search pass)",
        "",
        f"Generated: {now}",
        "",
        "Method:",
        "- Queried X recent search across agent-builder / CLI-first / MCP terms.",
        "- Cross-referenced results against current 24 T1 handles.",
        "- Filtered to 5K-100K followers and ranked by query coverage + engagement quality.",
        "",
        "Current 24 T1 baseline:",
        f"- {', '.join(sorted(CURRENT_T1_24, key=str.lower))}",
        "",
        "## Recommended candidates",
        "",
        "| Handle | Followers | Query Hits | Matched Queries | Avg Engagement | Eng. Ratio | Why it looks promising |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]

    for agg in candidates[:top_n]:
        rationale = agg.best_tweet.replace("\n", " ")
        rationale = re.sub(r"\s+", " ", rationale).strip()
        if len(rationale) > 120:
            rationale = rationale[:117] + "..."
        lines.append(
            "| @{handle} | {followers} | {hits} | {queries} | {avg:.1f} | {ratio:.2f}% | {why} |".format(
                handle=agg.handle,
                followers=agg.followers,
                hits=agg.hits,
                queries=len(agg.query_matches),
                avg=agg.avg_engagement,
                ratio=agg.engagement_ratio_pct,
                why=rationale.replace("|", "\\|"),
            )
        )

    lines.extend(
        [
            "",
            "## Notes",
            "- This pass used X recent-search with structured queries as the `x_search` execution path.",
            "- Final T1 promotion should run in D3 with 20-tweet engagement ratio analysis per handle.",
        ]
    )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover missing T1 candidates from X search")
    parser.add_argument(
        "--output",
        default=str(Path(os.environ.get("ORBIT_X_HOME", Path.home() / ".orbit-x")) / "outputs" / "t1-candidates.md"),
        help="Output markdown path",
    )
    parser.add_argument(
        "--pages-per-query",
        type=int,
        default=3,
        help="Recent-search pages per query (100 tweets/page)",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=12,
        help="How many top candidates to include in the markdown report",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    consumer_secret = get_consumer_secret()
    bearer_token = get_bearer_token(CONSUMER_KEY, consumer_secret)
    candidates = build_candidates(
        bearer_token=bearer_token, pages_per_query=max(1, args.pages_per_query)
    )
    write_report(Path(args.output), candidates, top_n=max(1, args.top_n))
    print(f"Wrote {args.output} ({min(len(candidates), max(1, args.top_n))} candidates shown)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
