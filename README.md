# orbit-x

Social graph engine for X/Twitter that builds a local engagement graph, scores content, and surfaces ranked engagement opportunities.

## Quickstart

This project uses a `pyproject.toml` + `src/` layout. Create a virtualenv (PEP 668 environments block system installs):

```bash
git clone <repo>
cd orbit-x
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Initialize runtime state (config + dirs + DB schema):

```bash
orbit-x init
```

Seed Tier-1 accounts, ingest timelines, and run scoring:

```bash
orbit-x seed
orbit-x ingest
orbit-x score --all
orbit-x lenses
orbit-x opportunities --limit 20
```

## Runtime layout (outside the repo)

All runtime data lives under `~/.orbit-x/` by default (override with `ORBIT_X_HOME`):

```
~/.orbit-x/
  config.yaml
  data/
    social_graph.db
  logs/
  cache/
```

To test in an isolated runtime:

```bash
ORBIT_X_HOME="$(mktemp -d)" orbit-x init
ORBIT_X_HOME="..." orbit-x status
```

## Configuration

Config path:

- Default: `~/.orbit-x/config.yaml`
- Override home: `ORBIT_X_HOME=/path/to/runtime`

Keys in `config.yaml`:

- `db_path`: SQLite DB path (default `~/.orbit-x/data/social_graph.db`)
- `log_dir`: log directory (default `~/.orbit-x/logs`)
- `cache_dir`: cache directory (default `~/.orbit-x/cache`)
- `api_keys_env_vars`: mapping of logical names → env var names

Overrides:

- `ORBIT_X_DB_PATH`: forces DB path regardless of config

## Architecture

orbit-x follows a three-tier model:

1. **Graph Builder** — Ingest timelines from X via SocialData API, extract interaction edges (replies, retweets, quotes, mentions), build an account graph with T1/T2/T3 tiering.
2. **Scoring Engine** — Four-lens scoring (corpus, article, ambient, velocity) ranks tweets by relevance to user voice. Tier scoring classifies accounts by engagement value.
3. **Opportunity Surface** — Ranked engagement opportunities with optional Grok enrichment, exposed via CLI, REST API, MCP server, and Telegram notifications.

**Data model**: 8 SQLite tables — `accounts`, `tweets`, `edges`, `tier_scores`, `scan_log`, `engagement_opportunities`, `user_voice`, `content_scores`.

**Tier system**: T1 (manually curated seed accounts) → T2 (extracted from T1 engagement graph) → T3 (extracted from T2 edges).

## CLI Commands

| Command | Description |
|---------|-------------|
| `orbit-x init` | Initialize runtime (config, DB, dirs) |
| `orbit-x seed` | Seed T1 accounts from master list |
| `orbit-x ingest` | Fetch T1 timelines via SocialData |
| `orbit-x score` | Run tier scoring on accounts |
| `orbit-x tiers` | Extract T2/T3 from engagement graph |
| `orbit-x profiles` | Fetch profiles for stub accounts |
| `orbit-x voice` | Ingest user voice (articles + tweets) |
| `orbit-x lenses` | Run four-lens content scoring |
| `orbit-x enrich` | Enrich tweets with X API metrics |
| `orbit-x grok-enrich` | Semantic enrichment via Grok API |
| `orbit-x opportunities` | Show ranked engagement opportunities |
| `orbit-x report` | Generate scored report per lens |
| `orbit-x notify` | Send opportunities to Telegram |
| `orbit-x targets` | Generate ENGAGEMENT_TARGETS.md |
| `orbit-x recompute` | Recompute tiers after T1 changes |
| `orbit-x full` | Run full pipeline end-to-end |
| `orbit-x status` | Show database stats and health |

## API / MCP

Run the REST API:

```bash
uvicorn orbit_x.api:app --host 0.0.0.0 --port 8042 --reload
```

Run the MCP server:

```bash
python -m orbit_x.mcp_server
```

## Repository structure

```
src/orbit_x/
  cli.py                 `orbit-x` entrypoint
  config.py              runtime config loader/writer
  config.default.yaml    default config template
  db/
    schema.sql           SQLite schema (tracked in repo)
    models.py            DB helpers/queries
  scripts/               pipeline steps (ingest/score/format/etc.)
  api.py                 FastAPI app
  mcp_server.py          FastMCP server
tests/
  test_score_content.py
```

## Development

Run tests:

```bash
pytest
```

Sanity checks:

```bash
rg -n "/home/" .
find . -name "*.db" -o -name "__pycache__" -o -name "logs" -o -name "cache"
```
