"""SQLite 数据层：管理员、学生账号、会话、草稿、录音、提交记录、媒体缓存。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from . import crypto

SCHEMA = """
CREATE TABLE IF NOT EXISTS admins (
  username TEXT PRIMARY KEY,
  password_hash TEXT NOT NULL,
  must_change_password INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL DEFAULT '',
  login_name TEXT NOT NULL,
  password_enc TEXT NOT NULL,
  school_id TEXT NOT NULL,
  school_name TEXT NOT NULL DEFAULT '',
  area_code TEXT NOT NULL DEFAULT '',
  remark TEXT NOT NULL DEFAULT '',
  student_name TEXT NOT NULL DEFAULT '',
  student_sn TEXT NOT NULL DEFAULT '',
  grade TEXT NOT NULL DEFAULT '',
  klass TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_login_at TEXT,
  UNIQUE(login_name, school_id)
);

CREATE TABLE IF NOT EXISTS admin_sessions (
  token_hash TEXT PRIMARY KEY,
  username TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_sessions (
  token_hash TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL,
  upstream_token TEXT NOT NULL DEFAULT '',
  upstream_exp INTEGER NOT NULL DEFAULT 0,
  user_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drafts (
  account_id INTEGER NOT NULL,
  hw_id TEXT NOT NULL,
  data_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(account_id, hw_id)
);

CREATE TABLE IF NOT EXISTS recordings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  hw_id TEXT NOT NULL,
  q_id TEXT NOT NULL,
  rel_path TEXT NOT NULL,
  mime TEXT NOT NULL DEFAULT 'audio/wav',
  size_bytes INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  sample_rate INTEGER NOT NULL DEFAULT 16000,
  channels INTEGER NOT NULL DEFAULT 1,
  label TEXT NOT NULL DEFAULT '',
  song_name TEXT NOT NULL DEFAULT '',
  hw_title TEXT NOT NULL DEFAULT '',
  origin_label TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'local',
  remote_url TEXT NOT NULL DEFAULT '',
  remote_uploaded_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recording_uploads (
  recording_id INTEGER NOT NULL,
  q_id TEXT NOT NULL,
  remote_url TEXT NOT NULL,
  uploaded_at TEXT NOT NULL,
  PRIMARY KEY (recording_id, q_id)
);
CREATE INDEX IF NOT EXISTS idx_recordings_lookup
  ON recordings(account_id, hw_id, q_id, created_at);
CREATE INDEX IF NOT EXISTS idx_recordings_account
  ON recordings(account_id, created_at);

CREATE TABLE IF NOT EXISTS submissions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  hw_id TEXT NOT NULL,
  hw_title TEXT NOT NULL DEFAULT '',
  submitted_at TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  response_json TEXT NOT NULL DEFAULT '{}',
  score_json TEXT NOT NULL DEFAULT '{}',
  recording_map_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_submissions_account_hw
  ON submissions(account_id, hw_id, submitted_at);
CREATE INDEX IF NOT EXISTS idx_submissions_time
  ON submissions(submitted_at);

CREATE TABLE IF NOT EXISTS media_cache (
  key TEXT PRIMARY KEY,
  url TEXT NOT NULL,
  rel_path TEXT NOT NULL,
  content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  size_bytes INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_access_at TEXT NOT NULL,
  hits INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_media_last_access
  ON media_cache(last_access_at);

CREATE TABLE IF NOT EXISTS kv_cache (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS question_presets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  hw_id TEXT NOT NULL,
  hw_title TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '',
  subject_name TEXT NOT NULL DEFAULT '',
  q_id TEXT NOT NULL,
  q_order INTEGER NOT NULL DEFAULT 0,
  q_type TEXT NOT NULL DEFAULT '',
  q_type_name TEXT NOT NULL DEFAULT '',
  question_text TEXT NOT NULL DEFAULT '',
  question_json TEXT NOT NULL DEFAULT '{}',
  standard_answer_json TEXT NOT NULL DEFAULT 'null',
  answer_json TEXT NOT NULL DEFAULT 'null',
  source TEXT NOT NULL DEFAULT 'sync',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(hw_id, q_id)
);
CREATE INDEX IF NOT EXISTS idx_question_presets_hw
  ON question_presets(hw_id, q_order);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return utcnow().isoformat(timespec="seconds")


def iso_in_days(days: int) -> str:
    return (utcnow() + timedelta(days=days)).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path, key: bytes, default_admin_user: str, default_admin_password: str):
        self.path = Path(path)
        self.key = key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()
        self.seed_admin(default_admin_user, default_admin_password)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -8000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """兼容旧数据库：补齐共享录音库相关字段。"""
        cols = {row[1] for row in conn.execute("PRAGMA table_info(recordings)").fetchall()}
        for name, ddl in (
            ("song_name", "TEXT NOT NULL DEFAULT ''"),
            ("hw_title", "TEXT NOT NULL DEFAULT ''"),
            ("origin_label", "TEXT NOT NULL DEFAULT ''"),
            ("note", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in cols:
                conn.execute(f"ALTER TABLE recordings ADD COLUMN {name} {ddl}")

    def seed_admin(self, username: str, password: str) -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM admins").fetchone()
            if row and row["n"] > 0:
                return
            ts = now_iso()
            conn.execute(
                "INSERT INTO admins(username, password_hash, must_change_password, created_at, updated_at)"
                " VALUES(?,?,?,?,?)",
                (username, crypto.hash_password(password), 1, ts, ts),
            )
