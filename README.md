# X Social Graph Engine v2

Persistent social graph engine for X/Twitter engagement optimization. Built for [@selectstarkyle](https://x.com/selectstarkyle) to systematically discover, rank, and engage with the right accounts in the AI agents / MCP / developer tools niche.

**Two inputs drive everything:**

1. **T1 accounts** -- ~30 curated aggregator accounts in Kyle's niche
2. **User voice** -- Kyle's articles and tweets

Everything else is derived: T2/T3 tiers are extracted from engagement patterns, tweets are scored across four lenses against Kyle's voice, and engagement opportunities are surfaced and delivered via CLI, REST API, MCP, or Telegram.

---

## Table of Contents

- [Architecture](#architecture)
- [Data Flow](#data-flow)
- [Setup](#setup)
- [CLI Reference](#cli-reference)
- [Tier System](#tier-system)
- [Four-Lens Scoring](#four-lens-scoring)
- [Database Schema](#database-schema)
- [REST API](#rest-api)
- [MCP Server](#mcp-server)
- [Cron Setup](#cron-setup)
- [n8n Workflows](#n8n-workflows)
- [Typical Workflow](#typical-workflow)
- [Logging](#logging)

---

## Architecture

```
main.py                    CLI entry point (16 subcommands)
src/
  api.py                   FastAPI REST API (port 8042)
  mcp_server.py            FastMCP server (6 tools)
  logging_config.py        Structured JSON logging + metrics + retry
scripts/
  ingest_timelines.py      SocialData timeline ingestion
  fetch_profiles.py        Profile fetcher for stub accounts
  enrich_metrics.py        X API v2 metrics enrichment
  ingest_voice.py          Kyle's articles + tweets ingestion
  score_tiers.py           Tier scoring algorithm (4-factor weighted)
  extract_tiers.py         T2/T3 extraction from engagement edges
  recompute_tiers.py       Dynamic tier recomputation cascade
  score_content.py         Four-lens content scoring engine
  score_opportunities.py   Engagement opportunity scorer
  format_output.py         CLI + Telegram output formatting
  notify_telegram.py       Telegram notification push
  generate_targets_md.py   ENGAGEMENT_TARGETS.md generator
  grok_enrich.py           Grok semantic enrichment via xAI
  cron_runner.py           Scheduled ingestion and scoring runner
  connective_value.py      Network bridge/connector scoring
  graph_evolution.py       Graph change tracking over time
  recommend_changes.py     T1 list change recommendations
  discover_t1_candidates.py  Discover potential new T1 accounts
db/
  schema.sql               SQLite schema (8 tables, 14 indexes)
  models.py                Database helpers and queries
  social_graph.db          SQLite database (auto-created)
n8n/
  n8n-daily-scoring.json   Daily scoring + Telegram report workflow
  n8n-weekly-tiers.json    Weekly tier recomputation workflow
skills/
  x-social-graph/
    SKILL.md               AgentSkills.io universal skill
    x-social-graph.md      Claude Code slash command skill
```

---

## Data Flow

```
                    SocialData API
                         |
                    [ingest_timelines.py]
                         |
                    SQLite (WAL mode)
                   /      |      \
          tweets    accounts    edges
              \       |       /
         [score_tiers.py] ← engagement_ratio + niche_relevance
              |                  + interaction_frequency + recency
         [extract_tiers.py] ← T2/T3 from edge graph
              |
         [ingest_voice.py] ← Kyle's articles + tweets
              |
         [score_content.py] ← corpus / article / ambient / velocity
              |
         [score_opportunities.py]
              |
     ┌────────┼────────────┐
     CLI    REST API    Telegram
            MCP Server
```

The database is SQLite with WAL mode enabled for concurrent reads during writes. Override the default path with the `XSG_DB_PATH` environment variable.

---

## Setup

### Prerequisites

- Python 3.11+
- pip packages: `requests`, `fastapi`, `uvicorn`, `pydantic`, `python-json-logger`
- Optional: `fastmcp` (for MCP server)

```bash
pip install requests fastapi uvicorn pydantic python-json-logger fastmcp
```

### Environment Variables

Set via environment or BWS (Bitwarden Secrets Manager):

| Variable | Required | Description |
|----------|----------|-------------|
| `SOCIALDATA_API_KEY` | Yes | SocialData.tools API key for timeline ingestion |
| `X_BEARER_TOKEN` | For enrichment | X API v2 bearer token for metrics enrichment |
| `XAI_API_KEY` | For Grok | xAI Grok API key for semantic enrichment |
| `X_CLIENT_ID` | For OAuth | X OAuth 2.0 client ID |
| `X_CLIENT_SECRET` | For OAuth | X OAuth 2.0 client secret |
| `TELEGRAM_BOT_TOKEN` | For notifications | Telegram bot token |
| `TELEGRAM_CHAT_ID` | For notifications | Telegram chat ID for reports |
| `XSG_DB_PATH` | No | Override default database path (`db/social_graph.db`) |
| `XSG_LOG_LEVEL` | No | Log level: DEBUG, INFO (default), WARNING, ERROR |

API keys are resolved at runtime. The SocialData key can also be fetched from BWS automatically if the `bws` CLI is available.

---

## CLI Reference

All commands are run via `python3 main.py <command>`.

### seed

Initialize T1 accounts from the master handle list hardcoded in `ingest_timelines.py`.

```bash
python3 main.py seed
```

No arguments. Inserts ~30 T1 accounts into the database with `tier=tier1`.

### ingest

Fetch T1 timelines via SocialData API. Handles incremental sync (uses `since_id` per account), pagination, and automatic edge extraction from replies/quotes/retweets/mentions.

```bash
python3 main.py ingest                    # all T1 accounts, 5 pages each
python3 main.py ingest --handle karpathy  # single account
python3 main.py ingest --max-pages 3      # limit pagination depth
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--handle` | None | Ingest a single account instead of all T1 |
| `--max-pages` | 5 | Maximum pagination depth per account |

### profiles

Fetch full profile data (bio, follower counts) for accounts that were created as stubs during edge extraction.

```bash
python3 main.py profiles                  # all stub accounts, up to 200
python3 main.py profiles --tier tier2     # only T2 stubs
python3 main.py profiles --limit 50       # cap at 50 API calls
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--tier` | None | Only fetch profiles for this tier |
| `--limit` | 200 | Maximum profiles to fetch |

### enrich

Enrich tweets with X API v2 metrics (impressions, bookmarks). Requires `X_BEARER_TOKEN`.

```bash
python3 main.py enrich                    # up to 1000 unenriched tweets
python3 main.py enrich --handle simonw    # single account's tweets
python3 main.py enrich --limit 500        # cap enrichment batch
python3 main.py enrich --force            # re-enrich already-enriched tweets
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--handle` | None | Enrich only this account's tweets |
| `--limit` | 1000 | Maximum tweets to enrich |
| `--force` | false | Re-enrich tweets that already have metrics |

### voice

Ingest user voice data -- Kyle's articles (from filesystem) and tweets (from SocialData). This is the reference corpus that the four-lens scorer matches against.

```bash
python3 main.py voice                     # both articles and tweets
python3 main.py voice --articles-only     # only articles
python3 main.py voice --tweets-only       # only tweets
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--articles-only` | false | Only ingest articles |
| `--tweets-only` | false | Only ingest tweets |

### score

Run the tier scoring algorithm on accounts. Computes a 0-100 composite score from four weighted factors and assigns a tier.

```bash
python3 main.py score --all               # score all accounts
python3 main.py score --handle karpathy   # score single account
python3 main.py score --tier tier2        # score only T2 accounts
python3 main.py score -v                  # verbose factor breakdown
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--handle` | None | Score a single account |
| `--tier` | None | Score only accounts in this tier |
| `--all` | false | Score all accounts in the database |
| `-v, --verbose` | false | Print per-account factor breakdown |

### tiers

Extract T2/T3 accounts from the engagement graph. Scans edges to find accounts that frequently interact with T1 (for T2) or T2 (for T3), filtered by follower range and niche relevance.

```bash
python3 main.py tiers                     # extract T2 only
python3 main.py tiers --include-t3        # also extract T3
python3 main.py tiers --min-edges 3       # require 3+ interactions
python3 main.py tiers -v                  # verbose output
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--include-t3` | false | Also extract T3 from T2 edges |
| `--min-edges` | 2 | Minimum interaction count to qualify |
| `-v, --verbose` | false | Print extraction details |

### lenses

Run the four-lens content scoring engine against recent tweets.

```bash
python3 main.py lenses                    # all four lenses, last 14 days
python3 main.py lenses --lens corpus      # single lens
python3 main.py lenses --days 7           # tweets from last 7 days
python3 main.py lenses --top 20           # return top 20 per lens
python3 main.py lenses -v                 # verbose scoring output
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--lens` | None (all) | Single lens: `corpus`, `article`, `ambient`, `velocity` |
| `--days` | 14 | Score tweets from the last N days |
| `--top` | 10 | Number of top results per lens |
| `-v, --verbose` | false | Verbose scoring details |

### recompute

Recompute T2/T3 tiers after changes to the T1 list. Runs a full cascade: re-score affected accounts, re-extract tiers, update downstream scores.

```bash
python3 main.py recompute --added handle1 handle2    # handles added to T1
python3 main.py recompute --removed handle3           # handles removed from T1
python3 main.py recompute --force                     # full cascade regardless
python3 main.py recompute -v                          # verbose
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--added` | None | Space-separated handles added to T1 |
| `--removed` | None | Space-separated handles removed from T1 |
| `--force` | false | Force full cascade recomputation |
| `-v, --verbose` | false | Verbose output |

### opportunities

Display pending engagement opportunities ranked by score.

```bash
python3 main.py opportunities             # top 20
python3 main.py opportunities --limit 5   # top 5
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--limit` | 20 | Number of opportunities to display |

### report

Generate a scored report across all lenses or a single lens. Can output in CLI format or Telegram-ready markdown.

```bash
python3 main.py report                    # all lenses, top 10
python3 main.py report --lens corpus      # single lens
python3 main.py report --limit 20         # top 20 per lens
python3 main.py report --telegram         # Telegram-formatted output
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--lens` | None (all) | Single lens: `corpus`, `article`, `ambient`, `velocity` |
| `--limit` | 10 | Results per lens |
| `--telegram` | false | Output in Telegram markdown format |

### grok-enrich

Enrich top engagement opportunities with Grok semantic context via xAI API. Generates reply angles, broader context analysis, and risk assessment.

```bash
python3 main.py grok-enrich               # top 10, all scores
python3 main.py grok-enrich --top 5       # top 5 only
python3 main.py grok-enrich --min-score 30 # only score >= 30
python3 main.py grok-enrich --dry-run     # preview without API calls
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--top` | 10 | Number of opportunities to enrich |
| `--min-score` | 0.0 | Minimum opportunity score to consider |
| `--dry-run` | false | Preview without calling xAI API |

### notify

Send engagement opportunities to Telegram.

```bash
python3 main.py notify                    # top 10 opportunities
python3 main.py notify --top 5            # top 5
python3 main.py notify --full-report      # include full scoring report
python3 main.py notify --dry-run          # preview message without sending
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--top` | 10 | Number of opportunities to include |
| `--full-report` | false | Include full lens report in message |
| `--dry-run` | false | Print message without sending |

### targets

Generate `ENGAGEMENT_TARGETS.md` -- a human-readable document with prioritized engagement targets and suggested approaches.

```bash
python3 main.py targets                   # default output path
python3 main.py targets --output /tmp/targets.md
python3 main.py targets --dry-run         # preview without writing file
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--output` | None | Custom output file path |
| `--dry-run` | false | Preview without writing |

### full

Run the full pipeline end-to-end in sequence:

1. Ingest T1 timelines (max 3 pages)
2. Fetch stub profiles (up to 100)
3. Score all accounts
4. Extract T2/T3 (including T3, min 2 edges)
5. Ingest user voice
6. Run four-lens scoring (14 days, top 10)

```bash
python3 main.py full
```

No arguments.

### status

Show database statistics: account counts by tier, tweet/edge/score totals, and last scan info.

```bash
python3 main.py status
```

No arguments.

---

## Tier System

### Tier Definitions

| Tier | Size | Description | Source |
|------|------|-------------|--------|
| T1 | ~30 | Curated aggregator accounts in Kyle's niche (AI agents, MCP, developer tools) | Manual list in `scripts/ingest_timelines.py` |
| T2 | Variable | Accounts that frequently engage with T1 accounts | Auto-extracted from engagement edges |
| T3 | Variable | Broader network discovered from T2 engagement patterns | Auto-extracted from T2 edges |
| Watchlist | Variable | Low-scoring accounts worth monitoring | Scored below T3 threshold but above minimum |
| Ignore | Variable | Filtered out (bots, mega-accounts, off-niche) | Excluded by scoring or manual flag |

### Scoring Algorithm

Each account receives a composite score (0-100) computed from four weighted factors:

| Factor | Weight | Signal |
|--------|--------|--------|
| Engagement ratio | 0.30 | `avg(likes + retweets + replies + quotes) / followers` over last 30 days, log-scaled |
| Interaction frequency | 0.30 | Weighted count of interactions with T1 accounts (reply=3.0, quote=2.5, mention=2.0, retweet=1.0, like=0.5) |
| Niche relevance | 0.25 | Keyword matching against bio and tweet content for AI/agents/MCP/dev-tools topics |
| Recency | 0.15 | Time since last activity, with decay |

### Tier Thresholds

| Tier | Minimum Score |
|------|--------------|
| tier1 | 75 |
| tier2 | 45 |
| tier3 | 20 |
| watchlist | 10 |
| ignore | < 10 |

### T2/T3 Extraction Filters

- Minimum edges: 2 interactions with the parent tier
- Follower range: 50 to 500,000 (excludes bots and mega-accounts)
- Excluded: known bot/utility handles (threadreaderapp, readwise, twitterapi, etc.)
- Must pass niche relevance check

---

## Four-Lens Scoring

Tweets from T1/T2/T3 accounts are scored across four independent perspectives. Each lens produces a ranked list.

### Corpus Lens

**Signal:** "This tweet talks about our topics."

TF-IDF cosine similarity between the tweet text and Kyle's entire article corpus combined into a single reference document. Measures overall topical alignment.

### Article Lens

**Signal:** "This tweet matches a specific article."

Same TF-IDF approach but computed per-article, producing a ranked list for each of Kyle's articles. Surfaces tweets that align with a particular piece of content.

### Ambient Lens

**Signal:** "This tweet is in our current conversation."

Topic overlap between the tweet and Kyle's recent tweets and replies. Captures what Kyle is actively discussing right now, even if it is not in his article archive.

### Velocity Lens

**Signal:** "This topic is trending faster than baseline in our niche."

Detects topic acceleration -- terms and phrases appearing more frequently in the last few days compared to a longer baseline period. Surfaces emerging conversations regardless of Kyle's prior interest.

---

## Database Schema

SQLite database with 8 tables and 14 indexes. WAL mode is enabled for concurrent read access.

### accounts

Twitter/X accounts with tier classification and profile data.

| Column | Type | Description |
|--------|------|-------------|
| user_id | TEXT | X user ID (unique) |
| handle | TEXT | @handle (unique) |
| name | TEXT | Display name |
| tier | TEXT | `tier1`, `tier2`, `tier3`, `watchlist`, `ignore`, `unknown` |
| followers_count | INTEGER | Follower count |
| following_count | INTEGER | Following count |
| engagement_ratio | REAL | Calculated engagement ratio |
| niche_relevance | REAL | Calculated niche relevance score |
| bio | TEXT | Profile bio |
| last_scanned_at | TEXT | Last timeline ingestion timestamp |

### tweets

Tweet content with engagement metrics.

| Column | Type | Description |
|--------|------|-------------|
| tweet_id | TEXT | Tweet ID (primary key) |
| author_id | TEXT | FK to accounts.user_id |
| text | TEXT | Tweet text content |
| created_at | TEXT | Tweet creation timestamp |
| likes_count | INTEGER | Like count |
| retweets_count | INTEGER | Retweet count |
| replies_count | INTEGER | Reply count |
| quotes_count | INTEGER | Quote count |
| bookmarks_count | INTEGER | Bookmark count |
| impressions_count | INTEGER | Impression count (from enrichment) |
| tweet_type | TEXT | `original`, `reply`, `retweet`, `quote`, `unknown` |
| conversation_id | TEXT | Thread conversation ID |

### edges

Interaction graph between accounts. Each row is a directional interaction.

| Column | Type | Description |
|--------|------|-------------|
| from_account | TEXT | Account that performed the interaction |
| to_account | TEXT | Account that received the interaction |
| interaction_type | TEXT | `reply`, `retweet`, `quote`, `mention`, `like`, `follow`, `bookmark` |
| tweet_id | TEXT | Associated tweet (if applicable) |
| timestamp | TEXT | When the interaction occurred |
| weight | REAL | Interaction weight (default 1.0) |
| metadata_json | TEXT | Additional context as JSON |

Uniqueness: `(from_account, to_account, interaction_type, tweet_id, timestamp)`

### tier_scores

Historical tier score calculations with factor breakdown.

| Column | Type | Description |
|--------|------|-------------|
| account_id | TEXT | FK to accounts.user_id |
| calculated_tier | TEXT | Tier assigned by this calculation |
| score | REAL | Composite score (0-100) |
| engagement_ratio | REAL | Engagement ratio factor |
| niche_relevance | REAL | Niche relevance factor |
| factors_json | TEXT | Full factor breakdown as JSON |
| scoring_version | TEXT | Algorithm version (default `v1`) |
| last_calculated | TEXT | Calculation timestamp |

### user_voice

Kyle's articles and tweets used as the reference corpus for scoring lenses.

| Column | Type | Description |
|--------|------|-------------|
| source_type | TEXT | `article`, `tweet`, `reply`, `like` |
| source_id | TEXT | File path or tweet ID |
| title | TEXT | Article title or null |
| content | TEXT | Full text content |
| keywords_json | TEXT | Extracted keywords as JSON array |
| topics_json | TEXT | Extracted topic clusters as JSON array |
| word_count | INTEGER | Word count |

### content_scores

Four-lens scoring results per tweet per scoring run.

| Column | Type | Description |
|--------|------|-------------|
| tweet_id | TEXT | FK to tweets.tweet_id |
| lens | TEXT | `corpus`, `article`, `ambient`, `velocity` |
| score | REAL | Lens score |
| rank | INTEGER | Dense rank within this lens/run |
| article_id | TEXT | For article lens: which article matched |
| factors_json | TEXT | Scoring factor breakdown |
| scoring_run_id | INTEGER | Groups scores from the same run |

### engagement_opportunities

Ranked tweets worth responding to.

| Column | Type | Description |
|--------|------|-------------|
| tweet_id | TEXT | FK to tweets.tweet_id |
| author_id | TEXT | FK to accounts.user_id |
| score | REAL | Opportunity score |
| reason | TEXT | Why this is an opportunity |
| suggested_reply | TEXT | AI-suggested reply angle |
| status | TEXT | `pending`, `notified`, `acted`, `skipped`, `expired` |

### scan_log

Audit trail for all pipeline operations.

| Column | Type | Description |
|--------|------|-------------|
| scan_type | TEXT | `tier1_timeline`, `tier2_extraction`, `scoring`, `full_scan`, etc. |
| target_id | TEXT | Specific account or null for batch operations |
| status | TEXT | `started`, `success`, `partial`, `failed`, `skipped` |
| records_processed | INTEGER | Count of records processed |
| request_count | INTEGER | API requests made |
| error_message | TEXT | Error details if failed |

---

## REST API

FastAPI service on port 8042.

### Start the server

```bash
uvicorn src.api:app --host 0.0.0.0 --port 8042 --reload
# or
python3 src/api.py
```

### Endpoints

#### GET /api/v1/health

Health check. Returns database path, account/tweet counts, and last scan timestamp.

```bash
curl http://localhost:8042/api/v1/health
```

```json
{
  "status": "ok",
  "database": "~/dev/orbit-x/db/social_graph.db",
  "accounts": 847,
  "tweets": 12340,
  "last_scan": "2026-02-15T06:00:01.234Z"
}
```

#### GET /api/v1/tiers

Current tier state with summary counts. Optional query parameters:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `tier` | None | Filter by tier: `tier1`, `tier2`, `tier3`, `watchlist` |
| `limit` | 100 | Max accounts to return (max 500) |

```bash
curl "http://localhost:8042/api/v1/tiers?tier=tier1"
```

Returns `{ "summary": {...}, "accounts": [...] }`.

#### GET /api/v1/tiers/{handle}

Detailed info for a single account: profile data, latest tier score with factor breakdown, and edge summary by interaction type.

```bash
curl http://localhost:8042/api/v1/tiers/karpathy
```

Returns 404 if the handle is not in the database.

#### POST /api/v1/tiers/recalc

Trigger weekly tier recomputation. Re-scores all accounts, then extracts T2/T3.

**Request body:**

```json
{
  "min_edges": 2,
  "include_t3": true
}
```

**Response:**

```json
{
  "status": "success",
  "t2_count": 142,
  "t3_count": 310,
  "duration_seconds": 4.7,
  "timestamp": "2026-02-15T06:00:05.000Z"
}
```

#### POST /api/v1/scoring/run

Run the four-lens scoring engine on recent tweets and score engagement opportunities.

**Request body:**

```json
{
  "days": 14,
  "lenses": ["corpus", "article", "ambient", "velocity"],
  "top_n": 10
}
```

**Response:**

```json
{
  "status": "success",
  "tweets_scored": 1850,
  "run_id": 42,
  "lenses_run": ["corpus", "article", "ambient", "velocity"],
  "duration_seconds": 12.3,
  "timestamp": "2026-02-15T06:00:15.000Z"
}
```

#### GET /api/v1/scoring/latest

Most recent scoring results. Optional query parameters:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `lens` | None | Filter by lens: `corpus`, `article`, `ambient`, `velocity` |
| `limit` | 20 | Max results per lens (max 100) |

```bash
curl "http://localhost:8042/api/v1/scoring/latest?lens=corpus&limit=5"
```

Returns `{ "lenses": { "corpus": [...], ... } }`.

#### GET /api/v1/opportunities

Pending engagement opportunities ranked by score.

| Parameter | Default | Description |
|-----------|---------|-------------|
| `limit` | 20 | Max opportunities (max 100) |
| `status` | `pending` | Filter by status |

```bash
curl "http://localhost:8042/api/v1/opportunities?limit=5"
```

Returns `{ "count": 5, "opportunities": [...] }`.

---

## MCP Server

FastMCP server exposing 6 tools for AI agent consumption (Claude Code, Cursor, etc.).

### Start the server

```bash
python3 src/mcp_server.py
```

### Tools

| Tool | Description |
|------|-------------|
| `score_tweets(lens, days, top)` | Run four-lens scoring engine and return ranked results. `lens`: "corpus", "article", "ambient", "velocity", or "all". |
| `get_tiers(tier, limit)` | Get current T1/T2/T3 tier state with account lists and summary counts. |
| `recommend_engagement(limit, min_score)` | Get top N engagement opportunities ranked by score. |
| `refresh_tiers(include_t3, min_edges)` | Trigger tier recomputation: re-score accounts and extract T2/T3. |
| `graph_status()` | Get database health and statistics: counts, tier distribution, recent scans. |
| `enrich_with_grok(limit, min_score, dry_run)` | Enrich top opportunities with Grok semantic context (reply angles, risk assessment). |

### Claude Code integration

Add to your `.mcp.json`:

```json
{
  "mcpServers": {
    "x-social-graph": {
      "command": "python3",
      "args": ["~/dev/orbit-x/src/mcp_server.py"]
    }
  }
}
```

---

## Cron Setup

Two scheduled jobs handle automated ingestion and scoring. Times are in CT (UTC-6).

### Crontab entries

```crontab
# XSG: Ingest T1 timelines every 4h during 8am-10pm CT (14:00-04:00 UTC)
0 14,18,22,2 * * * /usr/bin/python3 ~/dev/orbit-x/scripts/cron_runner.py ingest >> ~/dev/orbit-x/data/cron.log 2>&1

# XSG: Full scoring daily at midnight CT (06:00 UTC)
0 6 * * * /usr/bin/python3 ~/dev/orbit-x/scripts/cron_runner.py score >> ~/dev/orbit-x/data/cron.log 2>&1
```

### Cron runner modes

| Mode | What it does |
|------|-------------|
| `ingest` | Fetch T1 timelines (max 3 pages), fetch stub profiles |
| `score` | Ingest voice, run four-lens scoring, score opportunities, send Telegram notification |
| `full` | Both ingest and score in sequence |

```bash
python3 scripts/cron_runner.py ingest
python3 scripts/cron_runner.py score
python3 scripts/cron_runner.py full
```

---

## n8n Workflows

Two n8n workflow definitions are provided in `n8n/` for orchestration via the n8n automation platform. Both call the REST API and send results to Telegram.

### n8n-daily-scoring.json

**Trigger:** Daily at 8am CT.

**Flow:** Schedule Trigger -> POST /api/v1/scoring/run (3 days, top 10) -> GET /api/v1/opportunities?limit=5 -> Format Telegram message -> Send via Telegram bot.

### n8n-weekly-tiers.json

**Trigger:** Sunday at 8pm CT.

**Flow:** Schedule Trigger -> POST /api/v1/tiers/recalc (include T3, min 2 edges) -> GET /api/v1/tiers -> Format tier summary -> Send via Telegram bot.

Import either workflow into your n8n instance and configure the Telegram bot credentials.

---

## Typical Workflow

### Initial setup (one-time)

```bash
cd ~/dev/orbit-x

# 1. Set environment variables (or configure BWS)
export SOCIALDATA_API_KEY="your-key"

# 2. Seed T1 accounts into the database
python3 main.py seed

# 3. Ingest T1 timelines (first run fetches up to 5 pages each)
python3 main.py ingest

# 4. Fetch profiles for accounts discovered in edges
python3 main.py profiles

# 5. Score all accounts and extract T2/T3
python3 main.py score --all
python3 main.py tiers --include-t3

# 6. Ingest Kyle's articles and tweets
python3 main.py voice

# 7. Run four-lens scoring
python3 main.py lenses

# 8. Check results
python3 main.py status
python3 main.py report
python3 main.py opportunities
```

Or run everything at once:

```bash
python3 main.py full
```

### Ongoing daily use

The cron jobs handle automated ingestion and scoring. To manually check results:

```bash
# View latest engagement opportunities
python3 main.py opportunities --limit 10

# View scoring report
python3 main.py report

# Send to Telegram
python3 main.py notify --top 5

# Enrich top opportunities with Grok context
python3 main.py grok-enrich --top 5 --dry-run   # preview first
python3 main.py grok-enrich --top 5              # then enrich
```

### When changing T1 accounts

```bash
# After adding/removing handles from the T1 list
python3 main.py recompute --added newhandle1 newhandle2 --force -v

# Regenerate targets document
python3 main.py targets
```

### Weekly review

```bash
# Recompute all tiers with full cascade
python3 main.py recompute --force -v

# Check graph health
python3 main.py status

# Generate updated engagement targets
python3 main.py targets
```

---

## Logging

JSON-structured logs at `logs/xsg.log` using rotating file handler (10MB max, 5 backups). Format is SLS-ingestible with fields: `timestamp`, `level`, `module`, `function`, `message`, plus arbitrary context fields.

Set `XSG_LOG_LEVEL=DEBUG` for verbose output including per-tweet scoring details and API request/response summaries.

The logging system also provides:

- **PipelineTimer** -- context manager that times pipeline stages and records metrics
- **MetricsCollector** -- in-process counters and timing aggregation
- **retry_api_call** -- exponential backoff with rate-limit (429) and server-error (5xx) handling
