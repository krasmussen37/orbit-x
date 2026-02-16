---
name: x-social-graph
description: Operate the X Social Graph Engine v2 — score tweets, manage tiers, surface engagement opportunities
triggers:
  - x-social-graph
  - xsg
  - social graph
  - engagement scoring
keywords:
  - x
  - twitter
  - social-graph
  - engagement
  - scoring
---

# /x-social-graph — Social Graph Operator

You are the operator for the X Social Graph Engine v2. This skill helps you run common social graph operations.

## Setup

- **Project root**: `~/dev/orbit-x/`
- **Database**: `db/social_graph.db` (or `$XSG_DB_PATH`)
- **Python**: Use `python3` (not `python`)

## Quick Operations

### Check Status
```bash
cd ~/dev/orbit-x && python3 main.py status
```

### Daily Scoring Run
Run this sequence for a daily refresh:
```bash
cd ~/dev/orbit-x
python3 main.py ingest --max-pages 3
python3 main.py lenses
python3 main.py grok-enrich --top 5
python3 main.py report
```

### Show Top Engagement Opportunities
```bash
cd ~/dev/orbit-x && python3 main.py opportunities --limit 10
```

### Send Report to Telegram
```bash
cd ~/dev/orbit-x && python3 main.py notify --full-report
# Use --dry-run to preview first
```

### Score a Specific Account
```bash
cd ~/dev/orbit-x && python3 main.py score --handle karpathy -v
```

### Add a New T1 Account
1. Edit `scripts/ingest_timelines.py` and add the handle to `T1_HANDLES`
2. Run:
```bash
cd ~/dev/orbit-x
python3 main.py seed
python3 main.py ingest --handle newhandle --max-pages 5
python3 main.py recompute --added newhandle
```

### Remove a T1 Account
1. Remove the handle from `T1_HANDLES` in `scripts/ingest_timelines.py`
2. Run:
```bash
cd ~/dev/orbit-x && python3 main.py recompute --removed oldhandle
```

### Weekly Tier Recalculation
```bash
cd ~/dev/orbit-x
python3 main.py ingest --max-pages 5
python3 main.py profiles --limit 200
python3 main.py score --all
python3 main.py tiers --include-t3
python3 main.py targets
```

### Full Pipeline
```bash
cd ~/dev/orbit-x && python3 main.py full
```

## MCP Integration

If the MCP server is running, you can call these tools directly:

- `score_tweets(lens="all", days=14, top=20)` — Run four-lens scoring
- `get_tiers(tier=None, limit=100)` — Get tier state
- `recommend_engagement(limit=20, min_score=0.0)` — Top engagement opps
- `refresh_tiers(include_t3=False, min_edges=2)` — Recompute tiers
- `graph_status()` — Database health
- `enrich_with_grok(limit=5, min_score=20.0, dry_run=True)` — Grok enrichment

## REST API

If the API server is running at `localhost:8042`:

```bash
# Health check
curl http://localhost:8042/api/v1/health

# Get tier2 accounts
curl "http://localhost:8042/api/v1/tiers?tier=tier2&limit=20"

# Run scoring
curl -X POST http://localhost:8042/api/v1/scoring/run -H "Content-Type: application/json" -d '{}'

# Get opportunities
curl http://localhost:8042/api/v1/opportunities
```

## Available CLI Commands

| Command | Description |
|---------|-------------|
| `seed` | Initialize T1 accounts from master list |
| `ingest` | Fetch T1 timelines (SocialData API) |
| `profiles` | Fetch profiles for stub accounts |
| `enrich` | Enrich tweets with X API metrics |
| `voice` | Ingest Kyle's articles and tweets |
| `score` | Run tier scoring algorithm |
| `tiers` | Extract T2/T3 from engagement graph |
| `lenses` | Run four-lens content scoring |
| `recompute` | Recompute tiers after T1 changes |
| `opportunities` | Show engagement opportunities |
| `report` | Generate scored report |
| `grok-enrich` | Enrich opportunities with Grok |
| `notify` | Send to Telegram |
| `targets` | Generate ENGAGEMENT_TARGETS.md |
| `full` | Run full pipeline |
| `status` | Show database stats |

## Scoring Lenses

- **Corpus**: TF-IDF similarity to Kyle's articles
- **Article**: Per-article alignment score
- **Ambient**: Topic overlap with Kyle's recent tweets
- **Velocity**: Topic acceleration in the niche

## Output Formats

- CLI table (default): Human-readable tables
- Telegram (`--telegram`): MarkdownV2 with profile links instead of @mentions
- JSON (API endpoints): Machine-readable
