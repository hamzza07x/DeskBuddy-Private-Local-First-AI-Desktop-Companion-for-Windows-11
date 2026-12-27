"""Versioned SQLite schema migrations.

Migrations are append-only. Never edit a released migration; add a new one and
increment ``LATEST_SCHEMA_VERSION``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS screenshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    file_path TEXT,
    file_size INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    image_format TEXT NOT NULL DEFAULT 'JPEG',
    phash TEXT,
    active_app TEXT NOT NULL DEFAULT '',
    process_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    monitor_index INTEGER NOT NULL DEFAULT 0,
    capture_duration_ms REAL NOT NULL DEFAULT 0,
    duplicate_of INTEGER REFERENCES screenshots(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','analyzing','analyzed','duplicate','skipped','failed','expired','sensitive')),
    status_reason TEXT NOT NULL DEFAULT '',
    analysis_attempts INTEGER NOT NULL DEFAULT 0,
    queued_at TEXT,
    analyzed_at TEXT,
    inference_ms REAL,
    model TEXT,
    error TEXT,
    file_deleted INTEGER NOT NULL DEFAULT 0,
    file_deleted_at TEXT,
    session_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_screenshots_captured_at ON screenshots(captured_at);
CREATE INDEX IF NOT EXISTS idx_screenshots_status ON screenshots(status);
CREATE INDEX IF NOT EXISTS idx_screenshots_phash_time ON screenshots(captured_at, phash);
CREATE INDEX IF NOT EXISTS idx_screenshots_session ON screenshots(session_id);
CREATE INDEX IF NOT EXISTS idx_screenshots_duplicate_of ON screenshots(duplicate_of);

CREATE TABLE IF NOT EXISTS screenshot_analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    screenshot_id INTEGER NOT NULL UNIQUE REFERENCES screenshots(id) ON DELETE CASCADE,
    timestamp TEXT NOT NULL DEFAULT '',
    application TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    activity_category TEXT NOT NULL DEFAULT 'Idle or Uncertain',
    task_description TEXT NOT NULL DEFAULT '',
    activity_classification TEXT NOT NULL DEFAULT 'uncertain'
        CHECK (activity_classification IN ('productive','neutral','distracting','uncertain')),
    confidence REAL NOT NULL DEFAULT 0,
    visible_evidence TEXT NOT NULL DEFAULT '[]',
    possible_task TEXT NOT NULL DEFAULT '',
    observations TEXT NOT NULL DEFAULT '[]',
    recommendations TEXT NOT NULL DEFAULT '[]',
    sensitive_content_detected INTEGER NOT NULL DEFAULT 0,
    raw_model TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    inference_ms REAL NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    eval_tokens INTEGER NOT NULL DEFAULT 0,
    low_confidence INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_analyses_category ON screenshot_analyses(activity_category);
CREATE INDEX IF NOT EXISTS idx_analyses_classification ON screenshot_analyses(activity_classification);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    capture_count INTEGER NOT NULL DEFAULT 0,
    analyzed_count INTEGER NOT NULL DEFAULT 0,
    last_category TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_applications_last_seen ON applications(last_seen);

CREATE TABLE IF NOT EXISTS activity_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    primary_application TEXT NOT NULL DEFAULT '',
    applications TEXT NOT NULL DEFAULT '[]',
    activity_category TEXT NOT NULL DEFAULT 'Idle or Uncertain',
    task_description TEXT NOT NULL DEFAULT '',
    classification TEXT NOT NULL DEFAULT 'uncertain'
        CHECK (classification IN ('productive','neutral','distracting','uncertain')),
    confidence REAL NOT NULL DEFAULT 0,
    screenshot_count INTEGER NOT NULL DEFAULT 0,
    observed_seconds REAL NOT NULL DEFAULT 0,
    segments TEXT NOT NULL DEFAULT '[]',
    evidence TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_sessions_date_start ON activity_sessions(session_date, start_time);

CREATE TABLE IF NOT EXISTS daily_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_date TEXT NOT NULL UNIQUE,
    generated_at TEXT NOT NULL,
    capture_count INTEGER NOT NULL DEFAULT 0,
    analyzed_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    coverage_minutes REAL NOT NULL DEFAULT 0,
    observed_minutes REAL NOT NULL DEFAULT 0,
    unknown_minutes REAL NOT NULL DEFAULT 0,
    category_distribution TEXT NOT NULL DEFAULT '{}',
    app_distribution TEXT NOT NULL DEFAULT '{}',
    classification_distribution TEXT NOT NULL DEFAULT '{}',
    analysis_json TEXT NOT NULL DEFAULT '{}',
    data_confidence REAL NOT NULL DEFAULT 0,
    model_used TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_date TEXT NOT NULL,
    category TEXT NOT NULL,
    text TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_recommendations_date ON recommendations(summary_date);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL UNIQUE,
    summary_id INTEGER REFERENCES daily_summaries(id) ON DELETE SET NULL,
    html_path TEXT NOT NULL,
    txt_path TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    coverage_minutes REAL NOT NULL DEFAULT 0,
    observed_minutes REAL NOT NULL DEFAULT 0,
    analyzed_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS email_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
    recipient TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    report_path TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending_approval'
        CHECK (status IN ('pending_approval','approved','sending','sent','failed','skipped_duplicate','cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    approval_token TEXT NOT NULL DEFAULT '',
    approved_at TEXT,
    sent_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_email_reports_date ON email_reports(report_date, recipient);
-- Database-level duplicate-send prevention: at most one successful send per report and recipient.
CREATE UNIQUE INDEX IF NOT EXISTS idx_email_sent_unique
    ON email_reports(report_date, recipient) WHERE status = 'sent';
CREATE UNIQUE INDEX IF NOT EXISTS idx_email_inflight_unique
    ON email_reports(report_date, recipient) WHERE status IN ('approved','sending');

CREATE TABLE IF NOT EXISTS error_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    component TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'error',
    error_type TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '{}',
    resolved INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_error_logs_timestamp ON error_logs(timestamp);

CREATE TABLE IF NOT EXISTS performance_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_metrics_time_metric ON performance_metrics(recorded_at, metric);
"""

MIGRATION_2 = """
-- v2: indexes supporting retention sweeps and report history.
CREATE INDEX IF NOT EXISTS idx_screenshots_retention ON screenshots(file_deleted, captured_at);
CREATE INDEX IF NOT EXISTS idx_reports_date ON reports(report_date);
"""

MIGRATIONS: list[Migration] = [
    Migration(1, "initial schema", MIGRATION_1),
    Migration(2, "retention and report indexes", MIGRATION_2),
]

LATEST_SCHEMA_VERSION = MIGRATIONS[-1].version


def apply_migrations(connection: sqlite3.Connection) -> int:
    """Bring a database up to the latest schema version inside transactions."""
    current = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema v{current} is newer than this DeskBuddy build supports "
            f"(v{LATEST_SCHEMA_VERSION}). Please update DeskBuddy."
        )
    for migration in MIGRATIONS:
        if migration.version <= current:
            continue
        try:
            connection.execute("BEGIN IMMEDIATE")
            # executescript commits implicitly, so run statements individually.
            for statement in _split_sql(migration.sql):
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {int(migration.version)}")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        current = migration.version
    return current


def _split_sql(script: str) -> list[str]:
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer += line + "\n"
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements
