from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import sqlite3


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(slots=True)
class Account:
    user_id: str
    handle: str
    name: str | None = None
    followers_count: int = 0
    following_count: int = 0
    tier: str = "unknown"
    engagement_ratio: float | None = None
    niche_relevance: float | None = None
    bio: str | None = None
    last_scanned_at: str | None = None

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Tweet:
    tweet_id: str
    author_id: str
    text: str
    created_at: str
    likes_count: int = 0
    retweets_count: int = 0
    replies_count: int = 0
    quotes_count: int = 0
    bookmarks_count: int = 0
    impressions_count: int | None = None
    tweet_type: str = "unknown"
    conversation_id: str | None = None
    lang: str | None = None

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Edge:
    from_account: str
    to_account: str
    interaction_type: str
    timestamp: str
    tweet_id: str | None = None
    weight: float = 1.0
    metadata_json: str = "{}"

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TierScore:
    account_id: str
    calculated_tier: str
    score: float
    last_calculated: str
    engagement_ratio: float | None = None
    niche_relevance: float | None = None
    factors_json: str = "{}"
    scoring_version: str = "v1"

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ScanLog:
    scan_type: str
    status: str
    started_at: str
    target_id: str | None = None
    completed_at: str | None = None
    records_processed: int = 0
    request_count: int = 0
    error_message: str | None = None
    metadata_json: str = "{}"

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path, schema_path: str | Path | None = None) -> None:
    db_path = Path(db_path)
    schema_path = Path(schema_path) if schema_path else Path(__file__).parent / "db" / "schema.sql"

    if not schema_path.exists():
        raise FileNotFoundError(f"Schema file not found: {schema_path}")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema_sql = schema_path.read_text(encoding="utf-8")

    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        conn.commit()
