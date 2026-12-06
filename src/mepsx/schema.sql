-- meps-x research database (SQLite). Contains personal data of public figures and post content:
-- keep it private (see README, "Data terms").
CREATE TABLE IF NOT EXISTS meps (
  ep_id                 INTEGER PRIMARY KEY,   -- europarl.europa.eu MEP id
  full_name             TEXT NOT NULL,
  gender                TEXT,
  country               TEXT,                  -- ISO alpha-2 of the member state studied
  national_party        TEXT,                  -- current (or last) national party label
  national_party_history TEXT,                 -- JSON [[start, end, party], ...] within the term
  ep_group              TEXT,                  -- current (or last) EP political group code
  ep_group_history      TEXT,                  -- JSON [[start, end, group], ...]
  mandate_start         TEXT,
  mandate_end           TEXT,                  -- NULL = still serving
  is_current            INTEGER,
  x_handle              TEXT,                  -- supplied by you (handles CSV) and verified via the X API
  x_user_id             TEXT,
  x_handle_status       TEXT,                  -- unverified | verified | not_found | no_account
  x_followers           INTEGER,
  x_checked_at          TEXT,
  notes                 TEXT
);

CREATE TABLE IF NOT EXISTS mep_ep_groups (
  mep_id     INTEGER NOT NULL REFERENCES meps(ep_id),
  ep_group   TEXT NOT NULL,
  start_date TEXT NOT NULL,
  end_date   TEXT,
  PRIMARY KEY (mep_id, start_date)
);

CREATE TABLE IF NOT EXISTS posts (
  post_id            TEXT PRIMARY KEY,
  author_x_user_id   TEXT NOT NULL,
  created_at         TEXT NOT NULL,
  text               TEXT,
  lang               TEXT,
  conversation_id    TEXT,
  referenced_type    TEXT,                      -- replied_to | quoted | retweeted | NULL (original)
  referenced_id      TEXT,
  like_count INTEGER, retweet_count INTEGER, reply_count INTEGER, quote_count INTEGER,
  impression_count INTEGER, bookmark_count INTEGER,
  source             TEXT,                      -- which fetch produced it
  fetched_at         TEXT,
  referenced_text    TEXT,                      -- text of the original for reposts/quotes/replies
  referenced_author_id TEXT,
  referenced_author_username TEXT
);
CREATE INDEX IF NOT EXISTS ix_posts_author_time ON posts(author_x_user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_posts_conv ON posts(conversation_id);

CREATE TABLE IF NOT EXISTS fetch_state (
  x_user_id         TEXT PRIMARY KEY,
  handle            TEXT,
  window_start      TEXT,
  window_end        TEXT,
  oldest_id_fetched TEXT,
  newest_id_fetched TEXT,
  cursor_until_id   TEXT,                       -- next backfill page: until_id=<this> (exclusive)
  completed         INTEGER DEFAULT 0,          -- 1 = backfill reached the window start
  last_fetch_at     TEXT,
  posts_fetched     INTEGER DEFAULT 0,
  api_calls         INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fetch_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, x_user_id TEXT, handle TEXT,
  params TEXT, result_count INTEGER, oldest_id TEXT, newest_id TEXT, note TEXT
);

CREATE TABLE IF NOT EXISTS post_topics (
  post_id      TEXT NOT NULL,
  topic        TEXT NOT NULL,
  matched_term TEXT NOT NULL,
  source       TEXT NOT NULL CHECK (source IN ('text', 'referenced')),
  ambiguous    INTEGER NOT NULL DEFAULT 0,
  matched_text TEXT,
  PRIMARY KEY (post_id, topic, matched_term, source)
);
CREATE INDEX IF NOT EXISTS ix_pt_topic ON post_topics(topic, source);

-- Codings by humans or models; one row per (post, coder, dimension). Multi-label values joined by ';'.
CREATE TABLE IF NOT EXISTS codings (
  post_id TEXT NOT NULL, coder TEXT NOT NULL, dimension TEXT NOT NULL, value TEXT,
  codebook_version TEXT, coded_at TEXT,
  PRIMARY KEY (post_id, coder, dimension)
);

-- One row per (post, coder): model id, codebook hash, prompt version, confidence, justification.
-- Written by ``mepsx code`` (via coding import). Not a nominal agreement variable.
CREATE TABLE IF NOT EXISTS coding_meta (
  post_id TEXT NOT NULL,
  coder TEXT NOT NULL,
  model TEXT,
  codebook_sha256 TEXT,
  prompt_version TEXT,
  codebook_version TEXT,
  coded_at TEXT,
  temperature REAL,
  reasoning_effort TEXT,
  confidence INTEGER,
  justification TEXT,
  rt INTEGER,
  PRIMARY KEY (post_id, coder)
);

DROP VIEW IF EXISTS v_posts_ep_group;
CREATE VIEW v_posts_ep_group AS
  SELECT p.post_id, p.author_x_user_id, m.ep_id AS mep_id, m.full_name, m.national_party,
         substr(p.created_at, 1, 10) AS post_date, g.ep_group
  FROM posts p JOIN meps m ON m.x_user_id = p.author_x_user_id
  LEFT JOIN mep_ep_groups g ON g.mep_id = m.ep_id
       AND substr(p.created_at, 1, 10) >= g.start_date
       AND (g.end_date IS NULL OR substr(p.created_at, 1, 10) <= g.end_date);
