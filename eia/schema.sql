-- SQLite schema for the Election Integrity Audit app.
-- Safe to run repeatedly (IF NOT EXISTS everywhere).

-- ===== Chain of custody (append-only, hash-chained) =====
CREATE TABLE IF NOT EXISTS custody_events (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    container_id        TEXT NOT NULL,
    from_party          TEXT NOT NULL,
    to_party            TEXT NOT NULL,
    event_time          TEXT NOT NULL,            -- local ISO time of the transfer
    location            TEXT NOT NULL,
    seal_number         TEXT NOT NULL DEFAULT '', -- seal number as read by the releasing party
    received_seal_number TEXT NOT NULL DEFAULT '',-- seal number as read by the receiving party
    seal_replaced       INTEGER NOT NULL DEFAULT 0,
    releaser_signature  TEXT NOT NULL DEFAULT '',
    receiver_signature  TEXT NOT NULL DEFAULT '',
    witness_names       TEXT NOT NULL DEFAULT '',
    container_count     INTEGER,                  -- optional ballot count recorded at transfer
    notes               TEXT NOT NULL DEFAULT '',
    recorded_at         TEXT NOT NULL,            -- when the row was entered in this tool
    prev_hash           TEXT NOT NULL,            -- entry_hash of the previous row (zeros for the first)
    entry_hash          TEXT NOT NULL UNIQUE      -- SHA-256 over prev_hash + this row's content
);
CREATE INDEX IF NOT EXISTS idx_custody_container ON custody_events(container_id, seq);

-- Database-level append-only guard: rows can be added but never edited or removed.
CREATE TRIGGER IF NOT EXISTS custody_no_update BEFORE UPDATE ON custody_events
BEGIN SELECT RAISE(ABORT, 'custody_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS custody_no_delete BEFORE DELETE ON custody_events
BEGIN SELECT RAISE(ABORT, 'custody_events is append-only'); END;

-- ===== Manifest + tabulated ballots =====
CREATE TABLE IF NOT EXISTS manifest (
    batch_id       TEXT PRIMARY KEY,
    container_id   TEXT NOT NULL DEFAULT '',
    precinct_id    TEXT NOT NULL DEFAULT '',
    expected_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ballots (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_row   INTEGER NOT NULL,
    ballot_id    TEXT NOT NULL,
    batch_id     TEXT NOT NULL,
    scan_time    TEXT NOT NULL DEFAULT '',
    image_hash   TEXT NOT NULL DEFAULT '',
    scanner_id   TEXT NOT NULL DEFAULT '',
    scan_session TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ballots_ballot ON ballots(ballot_id);
CREATE INDEX IF NOT EXISTS idx_ballots_batch ON ballots(batch_id);

-- ===== Voter roll + check-ins (all values stored as imported text) =====
CREATE TABLE IF NOT EXISTS voters (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    source_row        INTEGER NOT NULL,
    voter_id          TEXT NOT NULL DEFAULT '',
    first_name        TEXT NOT NULL DEFAULT '',
    middle_name       TEXT NOT NULL DEFAULT '',
    last_name         TEXT NOT NULL DEFAULT '',
    dob               TEXT NOT NULL DEFAULT '',
    address           TEXT NOT NULL DEFAULT '',
    city              TEXT NOT NULL DEFAULT '',
    zip               TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT '',
    registration_date TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_voters_voter_id ON voters(voter_id);

CREATE TABLE IF NOT EXISTS checkins (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_row   INTEGER NOT NULL,
    voter_id     TEXT NOT NULL DEFAULT '',
    first_name   TEXT NOT NULL DEFAULT '',
    last_name    TEXT NOT NULL DEFAULT '',
    dob          TEXT NOT NULL DEFAULT '',
    checkin_time TEXT NOT NULL DEFAULT '',
    precinct_id  TEXT NOT NULL DEFAULT '',
    method       TEXT NOT NULL DEFAULT ''
);

-- ===== Poll-worker checklists =====
CREATE TABLE IF NOT EXISTS precincts (
    precinct_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS checklist_completions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    precinct_id  TEXT NOT NULL REFERENCES precincts(precinct_id),
    checklist_id TEXT NOT NULL,
    item_id      TEXT NOT NULL,
    worker_name  TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    notes        TEXT NOT NULL DEFAULT '',
    recorded_at  TEXT NOT NULL,
    UNIQUE (precinct_id, item_id)
);

-- ===== Observer access log (append-only) =====
CREATE TABLE IF NOT EXISTS count_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    location    TEXT NOT NULL,
    start_time  TEXT NOT NULL,
    end_time    TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS observer_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_time    TEXT NOT NULL,
    observer_name TEXT NOT NULL,
    affiliation   TEXT NOT NULL DEFAULT '',
    location      TEXT NOT NULL,
    event_type    TEXT NOT NULL CHECK (event_type IN
                  ('arrival','departure','access_denied','restricted_distance')),
    stated_reason TEXT NOT NULL DEFAULT '',
    official_name TEXT NOT NULL DEFAULT '',
    witness_name  TEXT NOT NULL DEFAULT '',
    notes         TEXT NOT NULL DEFAULT '',
    recorded_at   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS observer_no_update BEFORE UPDATE ON observer_events
BEGIN SELECT RAISE(ABORT, 'observer_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS observer_no_delete BEFORE DELETE ON observer_events
BEGIN SELECT RAISE(ABORT, 'observer_events is append-only'); END;

-- ===== Flags produced by the audits (rebuilt every time audits run) =====
CREATE TABLE IF NOT EXISTS flags (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    module      TEXT NOT NULL,
    severity    TEXT NOT NULL CHECK (severity IN ('critical','high','medium','low','info')),
    code        TEXT NOT NULL,
    title       TEXT NOT NULL,
    detail      TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT '',
    entity_id   TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_flags_module ON flags(module, severity);

-- ===== Accounts, runtime settings and the monitoring-switch audit trail =====
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,                       -- werkzeug hash, never the password
    role          TEXT NOT NULL CHECK (role IN ('owner','viewer')),
    created_at    TEXT NOT NULL
);

-- Key/value runtime settings. Currently only 'monitoring_enabled' ('1' or '0').
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Every flip of the monitoring switch (who, when, from, to). Append-only.
CREATE TABLE IF NOT EXISTS monitoring_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    changed_at TEXT NOT NULL,
    username   TEXT NOT NULL,
    old_value  INTEGER NOT NULL,
    new_value  INTEGER NOT NULL,
    remote_addr TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS monitoring_log_no_update BEFORE UPDATE ON monitoring_log
BEGIN SELECT RAISE(ABORT, 'monitoring_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS monitoring_log_no_delete BEFORE DELETE ON monitoring_log
BEGIN SELECT RAISE(ABORT, 'monitoring_log is append-only'); END;


-- ===== Jarvis: status-tracking assistant event log (append-only) =====
CREATE TABLE IF NOT EXISTS jarvis_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('activity','flag','alert')),
    module      TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL DEFAULT 'info',
    message     TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT ''     -- identifies a flag so it is only announced once
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_jarvis_fp ON jarvis_events(fingerprint) WHERE fingerprint <> '';
CREATE INDEX IF NOT EXISTS idx_jarvis_time ON jarvis_events(occurred_at);
CREATE TRIGGER IF NOT EXISTS jarvis_no_update BEFORE UPDATE ON jarvis_events
BEGIN SELECT RAISE(ABORT, 'jarvis_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS jarvis_no_delete BEFORE DELETE ON jarvis_events
BEGIN SELECT RAISE(ABORT, 'jarvis_events is append-only'); END;
