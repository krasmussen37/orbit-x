"""X Social Graph Engine v2 — Database models and helpers."""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

try:
    from config import load_config
except ImportError:
    from orbit_x.config import load_config

_PACKAGE_DIR = Path(__file__).parent
SCHEMA_PATH = _PACKAGE_DIR / "schema.sql"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def get_db_path() -> Path:
    """Return the database path, allowing explicit env var override."""
    override = os.environ.get("ORBIT_X_DB_PATH") or os.environ.get("XSG_DB_PATH")
    if override:
        return Path(override).expanduser()
    cfg = load_config()
    return Path(cfg["db_path"]).expanduser()


def init_db(db_path: Path | None = None) -> sqlite3.Connection:
    """Initialize the database: create tables if they don't exist."""
    db_path = db_path or get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    with open(SCHEMA_PATH) as f:
        conn.executescript(f.read())
    return conn


@contextmanager
def get_connection(db_path: Path | None = None):
    """Context manager for database connections."""
    conn = init_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --- Account helpers ---

def upsert_account(conn: sqlite3.Connection, user_id: str, handle: str,
                   name: str = None, bio: str = None,
                   followers_count: int = 0, following_count: int = 0,
                   tier: str = "unknown"):
    """Insert or update an account record."""
    conn.execute("""
        INSERT INTO accounts (user_id, handle, name, bio,
            followers_count, following_count, tier)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            handle = COALESCE(excluded.handle, handle),
            name = COALESCE(excluded.name, name),
            bio = COALESCE(excluded.bio, bio),
            followers_count = excluded.followers_count,
            following_count = excluded.following_count,
            tier = CASE WHEN excluded.tier = 'unknown' THEN tier ELSE excluded.tier END,
            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    """, (user_id, handle, name, bio, followers_count, following_count, tier))


def update_last_scanned(conn: sqlite3.Connection, user_id: str):
    """Update the last_scanned_at timestamp for an account."""
    conn.execute(
        "UPDATE accounts SET last_scanned_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE user_id = ?",
        (user_id,))


def get_t1_accounts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all Tier 1 accounts."""
    return conn.execute(
        "SELECT * FROM accounts WHERE tier = 'tier1' ORDER BY handle"
    ).fetchall()


def get_account_by_handle(conn: sqlite3.Connection, handle: str) -> sqlite3.Row | None:
    """Look up an account by handle."""
    return conn.execute(
        "SELECT * FROM accounts WHERE handle = ?", (handle,)
    ).fetchone()


# --- Tweet helpers ---

def upsert_tweet(conn: sqlite3.Connection, tweet_id: str, author_id: str,
                 text: str = "", created_at: str = "",
                 tweet_type: str = "unknown",
                 likes_count: int = 0, retweets_count: int = 0,
                 replies_count: int = 0, quotes_count: int = 0,
                 bookmarks_count: int = 0, impressions_count: int = None,
                 conversation_id: str = None, lang: str = None):
    """Insert or update a tweet record."""
    conn.execute("""
        INSERT INTO tweets (tweet_id, author_id, text, created_at, tweet_type,
            likes_count, retweets_count, replies_count, quotes_count,
            bookmarks_count, impressions_count, conversation_id, lang)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(tweet_id) DO UPDATE SET
            text = COALESCE(excluded.text, text),
            likes_count = excluded.likes_count,
            retweets_count = excluded.retweets_count,
            replies_count = excluded.replies_count,
            quotes_count = excluded.quotes_count,
            bookmarks_count = excluded.bookmarks_count,
            impressions_count = COALESCE(excluded.impressions_count, impressions_count)
    """, (tweet_id, author_id, text, created_at, tweet_type,
          likes_count, retweets_count, replies_count, quotes_count,
          bookmarks_count, impressions_count, conversation_id, lang))


def get_latest_tweet_id(conn: sqlite3.Connection, author_id: str) -> str | None:
    """Get the most recent tweet_id for an account (for incremental sync)."""
    row = conn.execute(
        "SELECT tweet_id FROM tweets WHERE author_id = ? ORDER BY created_at DESC LIMIT 1",
        (author_id,)
    ).fetchone()
    return row["tweet_id"] if row else None


# --- Edge helpers ---

def insert_edge(conn: sqlite3.Connection, from_account: str, to_account: str,
                interaction_type: str, tweet_id: str = None,
                timestamp: str = None, weight: float = 1.0,
                metadata: dict = None):
    """Insert an edge (interaction) between two accounts. Ignores duplicates."""
    ts = timestamp or _now()
    conn.execute("""
        INSERT OR IGNORE INTO edges (from_account, to_account, interaction_type,
            tweet_id, timestamp, weight, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (from_account, to_account, interaction_type, tweet_id, ts, weight,
          json.dumps(metadata) if metadata else "{}"))


def get_edges_for_account(conn: sqlite3.Connection, user_id: str,
                          direction: str = "to") -> list[sqlite3.Row]:
    """Get edges pointing to or from an account."""
    col = "to_account" if direction == "to" else "from_account"
    return conn.execute(
        f"SELECT * FROM edges WHERE {col} = ? ORDER BY timestamp DESC",
        (user_id,)
    ).fetchall()


# --- Tier score helpers ---

def insert_tier_score(conn: sqlite3.Connection, account_id: str,
                      calculated_tier: str, score: float,
                      engagement_ratio: float = None,
                      niche_relevance: float = None,
                      factors: dict = None,
                      scoring_version: str = "v1"):
    """Insert a new tier score calculation."""
    conn.execute("""
        INSERT INTO tier_scores (account_id, calculated_tier, score,
            engagement_ratio, niche_relevance, factors_json,
            scoring_version, last_calculated)
        VALUES (?, ?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    """, (account_id, calculated_tier, score, engagement_ratio,
          niche_relevance, json.dumps(factors) if factors else "{}",
          scoring_version))


# --- Engagement opportunity helpers ---

def insert_opportunity(conn: sqlite3.Connection, tweet_id: str,
                       author_id: str, score: float, reason: str = None,
                       suggested_reply: str = None):
    """Insert an engagement opportunity."""
    conn.execute("""
        INSERT INTO engagement_opportunities (tweet_id, author_id, score, reason,
            suggested_reply)
        VALUES (?, ?, ?, ?, ?)
    """, (tweet_id, author_id, score, reason, suggested_reply))


# --- Scan log helpers ---

def start_scan(conn: sqlite3.Connection, scan_type: str,
               target_id: str = None) -> int:
    """Start a scan log entry, return the log ID."""
    cur = conn.execute(
        "INSERT INTO scan_log (scan_type, target_id, status, started_at) "
        "VALUES (?, ?, 'started', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
        (scan_type, target_id))
    conn.commit()
    return cur.lastrowid


def get_pending_opportunities(conn: sqlite3.Connection,
                              limit: int = 20) -> list[sqlite3.Row]:
    """Fetch pending engagement opportunities ranked by score."""
    return conn.execute("""
        SELECT eo.*, t.text as tweet_text, t.created_at as tweet_created_at,
               a.handle, a.name as author_name, a.tier, a.followers_count
        FROM engagement_opportunities eo
        JOIN tweets t ON t.tweet_id = eo.tweet_id
        JOIN accounts a ON a.user_id = eo.author_id
        WHERE eo.status = 'pending'
        ORDER BY eo.score DESC
        LIMIT ?
    """, (limit,)).fetchall()


def mark_opportunity(conn: sqlite3.Connection, opp_id: int, status: str):
    """Update opportunity status (notified, acted, skipped, expired)."""
    ts_col = {"notified": "notified_at", "acted": "acted_at"}.get(status)
    if ts_col:
        conn.execute(f"""
            UPDATE engagement_opportunities
            SET status = ?, {ts_col} = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
        """, (status, opp_id))
    else:
        conn.execute(
            "UPDATE engagement_opportunities SET status = ? WHERE id = ?",
            (status, opp_id))


def get_top_engagers(conn: sqlite3.Connection, target_id: str,
                     limit: int = 50) -> list[sqlite3.Row]:
    """Get top engagers for a target account, ranked by interaction count."""
    return conn.execute("""
        SELECT e.from_account, a.handle, a.name, a.followers_count, a.tier,
               COUNT(*) as edge_count,
               GROUP_CONCAT(DISTINCT e.interaction_type) as interaction_types
        FROM edges e
        JOIN accounts a ON a.user_id = e.from_account
        WHERE e.to_account = ?
        GROUP BY e.from_account
        ORDER BY edge_count DESC
        LIMIT ?
    """, (target_id, limit)).fetchall()


def get_latest_scores(conn: sqlite3.Connection, tier: str = None,
                      limit: int = 50) -> list[sqlite3.Row]:
    """Get latest tier score per account, optionally filtered by tier."""
    sql = """
        SELECT ts.*, a.handle, a.name, a.followers_count
        FROM tier_scores ts
        JOIN accounts a ON a.user_id = ts.account_id
        WHERE ts.id IN (
            SELECT MAX(id) FROM tier_scores GROUP BY account_id
        )
    """
    params = []
    if tier:
        sql += " AND ts.calculated_tier = ?"
        params.append(tier)
    sql += " ORDER BY ts.score DESC LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def get_account_by_id(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row | None:
    """Look up an account by user_id."""
    return conn.execute(
        "SELECT * FROM accounts WHERE user_id = ?", (user_id,)
    ).fetchone()


def finish_scan(conn: sqlite3.Connection, scan_id: int,
                status: str = "success",
                records_processed: int = 0, request_count: int = 0,
                error_message: str = None, metadata: dict = None):
    """Complete a scan log entry."""
    conn.execute("""
        UPDATE scan_log SET
            status = ?, records_processed = ?, request_count = ?,
            error_message = ?,
            metadata_json = ?,
            completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
    """, (status, records_processed, request_count, error_message,
          json.dumps(metadata) if metadata else "{}", scan_id))
