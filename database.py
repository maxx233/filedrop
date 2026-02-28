import sqlite3
import uuid
from datetime import datetime, timezone

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'editor' CHECK(role IN ('admin', 'editor')),
    is_bootstrap INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    discord_webhook_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS shares (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL CHECK(type IN ('download', 'upload')),
    recipient TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    access_code_hash TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    notified_visit INTEGER NOT NULL DEFAULT 0,
    last_notification_at TEXT,
    created_by TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    share_id TEXT NOT NULL REFERENCES shares(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    uploaded_at TEXT NOT NULL
);
"""


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


# --- Bootstrap ---

def seed_bootstrap(password_hash: str):
    """Create the bootstrap admin user if no real users exist."""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    real_count = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE is_bootstrap = 0").fetchone()["cnt"]
    if real_count == 0:
        existing = conn.execute("SELECT id FROM users WHERE is_bootstrap = 1").fetchone()
        if existing:
            conn.execute("UPDATE users SET password_hash = ? WHERE is_bootstrap = 1", (password_hash,))
        else:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, is_bootstrap, created_at) VALUES (?, ?, ?, ?, ?)",
                ("admin", password_hash, "admin", 1, now)
            )
    else:
        # Real users exist — remove bootstrap user
        conn.execute("DELETE FROM users WHERE is_bootstrap = 1")
    conn.commit()
    conn.close()


def count_real_users() -> int:
    conn = get_db()
    row = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE is_bootstrap = 0").fetchone()
    conn.close()
    return row["cnt"]


# --- Users ---

def get_user_by_username(username: str) -> dict | None:
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_user(user_id: int) -> dict | None:
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_users() -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM users WHERE is_bootstrap = 0 ORDER BY created_at").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_user(username: str, password_hash: str, role: str, discord_webhook_url: str = "") -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO users (username, password_hash, role, is_bootstrap, created_at, discord_webhook_url) VALUES (?, ?, ?, 0, ?, ?)",
        (username, password_hash, role, now, discord_webhook_url)
    )
    user_id = cursor.lastrowid
    # Remove bootstrap user now that a real user exists
    conn.execute("DELETE FROM users WHERE is_bootstrap = 1")
    conn.commit()
    conn.close()
    return user_id


def update_user(user_id: int, username: str | None = None, password_hash: str | None = None,
                role: str | None = None, discord_webhook_url: str | None = None):
    conn = get_db()
    if username is not None:
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (username, user_id))
    if password_hash is not None:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))
    if role is not None:
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
    if discord_webhook_url is not None:
        conn.execute("UPDATE users SET discord_webhook_url = ? WHERE id = ?", (discord_webhook_url, user_id))
    conn.commit()
    conn.close()


def delete_user(user_id: int) -> bool:
    """Delete a user. Returns False if this would remove the last admin."""
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        conn.close()
        return False
    if user["role"] == "admin":
        admin_count = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'admin' AND is_bootstrap = 0").fetchone()["cnt"]
        if admin_count <= 1:
            conn.close()
            return False
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return True


# --- Shares ---

def create_share(share_id: str | None, share_type: str, recipient: str, description: str,
                 access_code_hash: str | None, expires_at: str | None, created_by: str = "") -> str:
    if not share_id:
        share_id = uuid.uuid4().hex[:8]
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    conn.execute(
        "INSERT INTO shares (id, type, recipient, description, access_code_hash, expires_at, created_at, created_by) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (share_id, share_type, recipient, description, access_code_hash, expires_at, now, created_by)
    )
    conn.commit()
    conn.close()
    return share_id


def get_share(share_id: str) -> dict | None:
    conn = get_db()
    row = conn.execute("SELECT * FROM shares WHERE id = ?", (share_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_shares(username: str | None = None, role: str | None = None) -> list[dict]:
    conn = get_db()
    if role == "admin" or username is None:
        rows = conn.execute("SELECT * FROM shares ORDER BY created_at DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM shares WHERE created_by = ? ORDER BY created_at DESC", (username,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_share(share_id: str, recipient: str, description: str,
                 access_code_hash: str | None, expires_at: str | None):
    conn = get_db()
    if access_code_hash is not None:
        conn.execute(
            "UPDATE shares SET recipient=?, description=?, access_code_hash=?, expires_at=? WHERE id=?",
            (recipient, description, access_code_hash, expires_at, share_id)
        )
    else:
        conn.execute(
            "UPDATE shares SET recipient=?, description=?, expires_at=? WHERE id=?",
            (recipient, description, expires_at, share_id)
        )
    conn.commit()
    conn.close()


def delete_share(share_id: str):
    conn = get_db()
    conn.execute("DELETE FROM shares WHERE id = ?", (share_id,))
    conn.commit()
    conn.close()


def mark_share_visited(share_id: str):
    conn = get_db()
    conn.execute("UPDATE shares SET notified_visit = 1 WHERE id = ?", (share_id,))
    conn.commit()
    conn.close()


def update_share_notification_time(share_id: str):
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    conn.execute("UPDATE shares SET last_notification_at = ? WHERE id = ?", (now, share_id))
    conn.commit()
    conn.close()


# --- Files ---

def add_file(share_id: str, filename: str, stored_filename: str, size: int) -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO files (share_id, filename, stored_filename, size, uploaded_at) VALUES (?, ?, ?, ?, ?)",
        (share_id, filename, stored_filename, size, now)
    )
    file_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return file_id


def get_file(file_id: int) -> dict | None:
    conn = get_db()
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_files(share_id: str) -> list[dict]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM files WHERE share_id = ? ORDER BY uploaded_at", (share_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_file(file_id: int):
    conn = get_db()
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    conn.commit()
    conn.close()


def get_share_file_count(share_id: str) -> int:
    conn = get_db()
    row = conn.execute("SELECT COUNT(*) as cnt FROM files WHERE share_id = ?", (share_id,)).fetchone()
    conn.close()
    return row["cnt"]
