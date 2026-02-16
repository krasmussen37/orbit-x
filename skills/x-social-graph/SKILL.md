---
name: x-social-graph
description: Operate the X Social Graph Engine v2 — ingest timelines, score accounts, rank engagement opportunities, and push notifications.
version: 2.0.0
metadata:
  triggers:
    - social graph
    - engagement
    - tier scoring
    - x scoring
    - tweet scoring
    - engagement opportunities
    - telegram notify
  keywords:
    - x
    - twitter
    - social-graph
    - engagement
    - tier-scoring
    - four-lens
    - opportunities
    - telegram
---

# X Social Graph Engine v2

Persistent social graph engine for X/Twitter engagement optimization. Tracks ~30 T1 aggregator accounts, discovers T2/T3 from engagement patterns, scores tweets across four lenses, and surfaces engagement opportunities.

## Architecture

- **Database**: SQLite at `db/social_graph.db` (override with `XSG_DB_PATH` env var)
- **CLI**: `python3 main.py <command>` from project root `~/dev/orbit-x/`
- **REST API**: FastAPI at `http://localhost:8042/api/v1/`
- **MCP Server**: FastMCP via `python3 src/mcp_server.py`

## CLI Commands

All commands run from the project root.

### Data Ingestion

```bash
# Seed T1 accounts from master handle list (first run)
python3 main.py seed

# Ingest T1 timelines from SocialData API
python3 main.py ingest
python3 main.py ingest --handle karpathy --max-pages 3

# Fetch profiles for stub accounts discovered via edges
python3 main.py profiles --tier tier2 --limit 200

# Enrich tweets with X API metrics (impressions, bookmarks)
python3 main.py enrich --handle karpathy --limit 1000

# Ingest Kyle's articles and tweets for voice matching
python3 main.py voice
python3 main.py voice --articles-only
```

### Scoring

```bash
# Run tier scoring on all accounts
python3 main.py score --all

# Score a single account
python3 main.py score --handle karpathy -v

# Run four-lens content scoring engine
python3 main.py lenses                           # all lenses, 14 days
python3 main.py lenses --lens corpus --days 7    # single lens
python3 main.py lenses --top 20 -v               # top 20, verbose
```

### Tier Management

```bash
# Extract T2/T3 from engagement graph
python3 main.py tiers --include-t3 --min-edges 2

# Recompute tiers after T1 changes
python3 main.py recompute --added karpathy
python3 main.py recompute --removed someone
python3 main.py recompute --force
```

### Output and Notifications

```bash
# Show engagement opportunities
python3 main.py opportunities --limit 20

# Generate scored report (CLI or Telegram format)
python3 main.py report --lens corpus --limit 10
python3 main.py report --telegram

# Enrich top opportunities with Grok context
python3 main.py grok-enrich --top 5
python3 main.py grok-enrich --dry-run

# Send to Telegram
python3 main.py notify --top 10
python3 main.py notify --full-report --dry-run

# Generate ENGAGEMENT_TARGETS.md
python3 main.py targets --dry-run
```

### Pipeline and Status

```bash
# Run full pipeline end-to-end
python3 main.py full

# Show database stats
python3 main.py status
```

## REST API Endpoints

Start server: `uvicorn src.api:app --host 0.0.0.0 --port 8042 --reload`

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/health` | Health check |
| GET | `/api/v1/tiers` | Current tier state (query: `?tier=tier2&limit=50`) |
| GET | `/api/v1/tiers/{handle}` | Single account detail with edge summary |
| POST | `/api/v1/tiers/recalc` | Weekly tier recomputation |
| POST | `/api/v1/scoring/run` | Daily four-lens scoring run |
| GET | `/api/v1/scoring/latest` | Most recent scoring results (query: `?lens=corpus&limit=20`) |
| GET | `/api/v1/opportunities` | Pending engagement opportunities |

### Example: Trigger daily scoring

```bash
curl -X POST http://localhost:8042/api/v1/scoring/run \
  -H "Content-Type: application/json" \
  -d '{"days": 14, "lenses": ["corpus", "article", "ambient", "velocity"], "top_n": 10}'
```

### Example: Get tier2 accounts

```bash
curl "http://localhost:8042/api/v1/tiers?tier=tier2&limit=20"
```

## MCP Tools

Start MCP server: `python3 src/mcp_server.py`

| Tool | Description |
|------|-------------|
| `score_tweets(lens, days, top)` | Run four-lens scoring engine |
| `get_tiers(tier, limit)` | Get T1/T2/T3 tier state |
| `recommend_engagement(limit, min_score)` | Get top engagement opportunities |
| `refresh_tiers(include_t3, min_edges)` | Trigger tier recomputation |
| `graph_status()` | Database health and statistics |
| `enrich_with_grok(limit, min_score, dry_run)` | Grok semantic enrichment |

## Common Workflows

### Daily Scoring Run

1. Ingest latest T1 timelines
2. Run four-lens scoring
3. Score engagement opportunities
4. Optionally enrich top opportunities with Grok
5. Send results to Telegram

```bash
python3 main.py ingest --max-pages 3
python3 main.py lenses
python3 main.py grok-enrich --top 5
python3 main.py notify --full-report
```

### Weekly Tier Recalculation

1. Ingest fresh data
2. Fetch profiles for new stub accounts
3. Re-score all accounts
4. Re-extract T2/T3
5. Regenerate targets doc

```bash
python3 main.py ingest --max-pages 5
python3 main.py profiles --limit 200
python3 main.py score --all
python3 main.py tiers --include-t3
python3 main.py targets
```

### Adding a New T1 Account

1. Add handle to `T1_HANDLES` list in `scripts/ingest_timelines.py`
2. Seed and ingest
3. Recompute tiers (cascades T2/T3 changes)

```bash
# After editing T1_HANDLES:
python3 main.py seed
python3 main.py ingest --handle newhandle --max-pages 5
python3 main.py recompute --added newhandle
```

### Reviewing Recommendations

```bash
# Quick look at what to engage with today
python3 main.py opportunities --limit 10

# Full report across all lenses
python3 main.py report

# Preview Telegram message
python3 main.py notify --dry-run --full-report
```

## Four Scoring Lenses

| Lens | What it measures | Signal |
|------|-----------------|--------|
| **Corpus** | TF-IDF similarity to Kyle's full article corpus | "Talks about our topics" |
| **Article** | Per-article alignment score | "Matches specific article" |
| **Ambient** | Topic overlap with Kyle's recent tweets | "In our current conversation" |
| **Velocity** | Topic acceleration over time | "Trending in our niche" |

## Tier System

| Tier | Description | Source |
|------|-------------|--------|
| **T1** | Curated aggregator accounts (~30) | Manual list in `ingest_timelines.py` |
| **T2** | Active engagers across T1 accounts | Algorithmically extracted from edges |
| **T3** | Broader network from T2 engagement | Algorithmically extracted from T2 edges |
| **Watchlist** | Accounts flagged for monitoring | Manual or algorithmic |

## Environment Variables

| Variable | Description | Source |
|----------|-------------|--------|
| `XSG_DB_PATH` | Override database path | Optional |
| `SOCIALDATA_API_KEY` | SocialData.tools API key | BWS |
| `X_BEARER_TOKEN` | X API bearer token | BWS |
| `XAI_API_KEY` | xAI Grok API key | BWS |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token | BWS |
| `TELEGRAM_CHAT_ID` | Telegram chat ID | BWS |

## Troubleshooting

- **No tweets to score**: Run `python3 main.py ingest` first
- **Empty database**: Run `python3 main.py seed` then `python3 main.py ingest`
- **Stale tiers**: Run `python3 main.py recompute --force`
- **Check health**: Run `python3 main.py status` or `curl localhost:8042/api/v1/health`
