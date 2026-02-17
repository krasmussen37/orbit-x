# AGENTS.md — orbit-x Agent Context

Progressive context disclosure for AI agents working on this codebase.

## Level 1: What is this?

orbit-x is a social graph engine for X/Twitter. It ingests timelines, builds an engagement graph, scores content across multiple lenses, and surfaces ranked engagement opportunities.

## Level 2: Non-negotiables

- **NEVER `git push`** — All commits stay local. Only the human pushes to remote.
- **NEVER force-push, rebase remote, or delete branches** — Local commits only.
- **No hardcoded paths** — `grep -rn '/home/' src/` must return zero hits
- **Runtime outside repo** — All state lives in `~/.orbit-x/` (override: `ORBIT_X_HOME`)
- **Schema in repo, data in runtime** — `db/schema.sql` tracked; `.db` files are runtime-only
- **No secrets in code** — API keys via env vars referenced in `~/.orbit-x/config.yaml`

## Level 3: Quick orientation

| File | Role |
|------|------|
| `src/orbit_x/cli.py` | CLI entry point (`orbit-x` command) |
| `src/orbit_x/config.py` | Config loader (YAML + env var resolution) |
| `src/orbit_x/db/schema.sql` | SQLite schema (8 tables) |
| `src/orbit_x/db/models.py` | DB operations (upsert, query, scan log) |
| `src/orbit_x/models.py` | Dataclasses: Account, Tweet, Edge, TierScore |
| `src/orbit_x/scripts/` | Pipeline steps (ingest, score, format, notify) |
| `src/orbit_x/api.py` | FastAPI REST API (port 8042) |
| `src/orbit_x/mcp_server.py` | FastMCP server for AI agent consumption |
| `src/orbit_x/logging_config.py` | Structured JSON logging + metrics + retry |

## Level 4: Key patterns

**Config resolution**: `ORBIT_X_HOME` env var or `~/.orbit-x/`. Config at `$ORBIT_X_HOME/config.yaml`. `load_config()` merges file config over built-in defaults.

**DB access**: `get_db_path()` checks `ORBIT_X_DB_PATH` env var, then config. `init_db()` creates tables from `schema.sql` idempotently.

**CLI delegation**: `cli.py` rewrites `sys.argv` and calls each script's `main()`. This preserves standalone argparse while unifying under one CLI.

**Four-lens scoring**: corpus (TF-IDF vs user voice), article (per-article relevance), ambient (topic clustering), velocity (engagement momentum).

**Tier system**: T1 (manual seed ~30) → T2 (from T1 engagement edges, min 2 interactions) → T3 (from T2 edges).

## Level 5: External dependencies

- `SOCIALDATA_KEY` — SocialData API for timeline/profile data
- `X_BEARER_TOKEN` — X API for tweet metric enrichment
- `XAI_API_KEY` — xAI Grok for semantic opportunity enrichment
- `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` — Telegram notifications

## Common commands

```bash
pip install -e ".[dev]"
orbit-x init          # Create ~/.orbit-x/ runtime
orbit-x seed          # Seed T1 accounts
orbit-x ingest        # Fetch timelines
orbit-x score --all   # Score all accounts
orbit-x status        # DB health check
pytest                # Run tests
```

## Sanity checks before committing

```bash
grep -rn '/home/' src/               # Must return nothing
find . -name "*.db" -o -name "*.log" # Must not be tracked
```
