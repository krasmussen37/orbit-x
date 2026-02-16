-- X Social Graph Engine v2 — SQLite Schema
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL UNIQUE,
    handle TEXT NOT NULL UNIQUE,
    name TEXT,
    followers_count INTEGER NOT NULL DEFAULT 0,
    following_count INTEGER NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT 'unknown' CHECK (
        tier IN ('tier1', 'tier2', 'tier3', 'watchlist', 'ignore', 'unknown')
    ),
    engagement_ratio REAL,
    niche_relevance REAL,
    bio TEXT,
    last_scanned_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS tweets (
    tweet_id TEXT PRIMARY KEY,
    author_id TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    likes_count INTEGER NOT NULL DEFAULT 0,
    retweets_count INTEGER NOT NULL DEFAULT 0,
    replies_count INTEGER NOT NULL DEFAULT 0,
    quotes_count INTEGER NOT NULL DEFAULT 0,
    bookmarks_count INTEGER NOT NULL DEFAULT 0,
    impressions_count INTEGER,
    tweet_type TEXT NOT NULL DEFAULT 'unknown' CHECK (
        tweet_type IN ('original', 'reply', 'retweet', 'quote', 'unknown')
    ),
    conversation_id TEXT,
    lang TEXT,
    ingested_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (author_id) REFERENCES accounts(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_account TEXT NOT NULL,
    to_account TEXT NOT NULL,
    interaction_type TEXT NOT NULL CHECK (
        interaction_type IN (
            'reply',
            'retweet',
            'quote',
            'mention',
            'like',
            'follow',
            'bookmark',
            'view',
            'unknown'
        )
    ),
    tweet_id TEXT,
    timestamp TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (from_account) REFERENCES accounts(user_id) ON DELETE CASCADE,
    FOREIGN KEY (to_account) REFERENCES accounts(user_id) ON DELETE CASCADE,
    FOREIGN KEY (tweet_id) REFERENCES tweets(tweet_id) ON DELETE SET NULL,
    UNIQUE (from_account, to_account, interaction_type, tweet_id, timestamp)
);

CREATE TABLE IF NOT EXISTS tier_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    calculated_tier TEXT NOT NULL CHECK (
        calculated_tier IN ('tier1', 'tier2', 'tier3', 'watchlist', 'ignore')
    ),
    score REAL NOT NULL,
    engagement_ratio REAL,
    niche_relevance REAL,
    factors_json TEXT NOT NULL DEFAULT '{}',
    scoring_version TEXT NOT NULL DEFAULT 'v1',
    last_calculated TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (account_id) REFERENCES accounts(user_id) ON DELETE CASCADE,
    UNIQUE (account_id, scoring_version, last_calculated)
);

CREATE TABLE IF NOT EXISTS scan_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_type TEXT NOT NULL CHECK (
        scan_type IN (
            'tier1_timeline',
            'tier2_extraction',
            'tier3_extraction',
            'profile_enrichment',
            'scoring',
            'opportunity_scan',
            'full_scan',
            'unknown'
        )
    ),
    target_id TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('started', 'success', 'partial', 'failed', 'skipped')
    ),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    records_processed INTEGER NOT NULL DEFAULT 0,
    request_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Engagement opportunities: tweets worth responding to (for B5 scorer)
CREATE TABLE IF NOT EXISTS engagement_opportunities (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tweet_id        TEXT NOT NULL,
    author_id       TEXT NOT NULL,
    score           REAL NOT NULL,
    reason          TEXT,
    suggested_reply TEXT,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'notified', 'acted', 'skipped', 'expired')
    ),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    notified_at     TEXT,
    acted_at        TEXT,
    FOREIGN KEY (tweet_id) REFERENCES tweets(tweet_id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES accounts(user_id) ON DELETE CASCADE
);

-- User voice: Kyle's articles and tweet topics for scoring lenses
CREATE TABLE IF NOT EXISTS user_voice (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type     TEXT NOT NULL CHECK (
        source_type IN ('article', 'tweet', 'reply', 'like')
    ),
    source_id       TEXT NOT NULL,              -- file path or tweet_id
    title           TEXT,
    content         TEXT NOT NULL,
    keywords_json   TEXT NOT NULL DEFAULT '[]',  -- extracted keywords
    topics_json     TEXT NOT NULL DEFAULT '[]',  -- extracted topic clusters
    word_count      INTEGER NOT NULL DEFAULT 0,
    ingested_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (source_type, source_id)
);

-- Content scores: four-lens scoring results per tweet
CREATE TABLE IF NOT EXISTS content_scores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tweet_id        TEXT NOT NULL,
    lens            TEXT NOT NULL CHECK (
        lens IN ('corpus', 'article', 'ambient', 'velocity')
    ),
    score           REAL NOT NULL,
    rank            INTEGER,
    article_id      TEXT,                       -- for article lens: which article
    factors_json    TEXT NOT NULL DEFAULT '{}',
    scoring_run_id  INTEGER,
    scored_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (tweet_id) REFERENCES tweets(tweet_id) ON DELETE CASCADE,
    UNIQUE (tweet_id, lens, article_id, scoring_run_id)
);

CREATE INDEX IF NOT EXISTS idx_user_voice_type ON user_voice(source_type);
CREATE INDEX IF NOT EXISTS idx_content_scores_lens ON content_scores(lens, score DESC);
CREATE INDEX IF NOT EXISTS idx_content_scores_tweet ON content_scores(tweet_id);
CREATE INDEX IF NOT EXISTS idx_content_scores_run ON content_scores(scoring_run_id);

CREATE INDEX IF NOT EXISTS idx_accounts_tier ON accounts(tier);
CREATE INDEX IF NOT EXISTS idx_accounts_engagement_ratio ON accounts(engagement_ratio DESC);
CREATE INDEX IF NOT EXISTS idx_tweets_author_created ON tweets(author_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tweets_impressions ON tweets(impressions_count DESC);
CREATE INDEX IF NOT EXISTS idx_edges_from_timestamp ON edges(from_account, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_edges_to_timestamp ON edges(to_account, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_edges_interaction_type ON edges(interaction_type);
CREATE INDEX IF NOT EXISTS idx_tier_scores_account_latest ON tier_scores(account_id, last_calculated DESC);
CREATE INDEX IF NOT EXISTS idx_tier_scores_tier_score ON tier_scores(calculated_tier, score DESC);
CREATE INDEX IF NOT EXISTS idx_scan_log_type_started ON scan_log(scan_type, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_scan_log_status ON scan_log(status);
CREATE INDEX IF NOT EXISTS idx_opportunities_status ON engagement_opportunities(status);
CREATE INDEX IF NOT EXISTS idx_opportunities_score ON engagement_opportunities(score DESC);
