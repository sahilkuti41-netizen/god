"""SQLite storage with Fernet encryption for Instagram session data."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.fernet import Fernet, InvalidToken


def utc_now_iso() -> str:
    """Return current UTC time in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _derive_fernet_key(raw_key: str) -> bytes:
    """Accept a valid Fernet key or deterministically derive one from a secret string."""
    candidate = raw_key.strip().encode("utf-8")
    try:
        Fernet(candidate)
        return candidate
    except Exception:
        digest = hashlib.sha256(candidate).digest()
        return base64.urlsafe_b64encode(digest)


class Storage:
    """Thread-safe SQLite store with encrypted session credentials."""

    def __init__(
        self,
        db_path: Path,
        key_file_path: Path,
        encryption_key: str = "",
    ) -> None:
        self.db_path = Path(db_path)
        self.key_file_path = Path(key_file_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._fernet = self._init_cipher(encryption_key)
        self._init_schema()

    def _init_cipher(self, encryption_key: str) -> Fernet:
        if encryption_key and encryption_key.strip():
            return Fernet(_derive_fernet_key(encryption_key))
        if self.key_file_path.exists():
            stored = self.key_file_path.read_bytes().strip()
            return Fernet(stored)
        generated = Fernet.generate_key()
        self.key_file_path.write_bytes(generated)
        try:
            self.key_file_path.chmod(0o600)
        except OSError:
            pass
        return Fernet(generated)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ig_user_id TEXT UNIQUE NOT NULL,
                        username TEXT NOT NULL,
                        full_name TEXT DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'connected',
                        last_error TEXT DEFAULT '',
                        session_encrypted TEXT NOT NULL,
                        settings_encrypted TEXT DEFAULT '',
                        is_active INTEGER NOT NULL DEFAULT 0,
                        last_checked_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS message_templates (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        content TEXT NOT NULL,
                        default_interval INTEGER NOT NULL DEFAULT 60,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS group_configs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        account_id INTEGER NOT NULL,
                        thread_id TEXT NOT NULL,
                        thread_title TEXT NOT NULL,
                        message_text TEXT DEFAULT '',
                        interval_seconds INTEGER NOT NULL DEFAULT 60,
                        max_messages INTEGER NOT NULL DEFAULT 100,
                        mode TEXT NOT NULL DEFAULT 'multi',
                        updated_at TEXT NOT NULL,
                        UNIQUE(account_id, thread_id),
                        FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        level TEXT NOT NULL,
                        category TEXT NOT NULL,
                        message TEXT NOT NULL,
                        account_username TEXT DEFAULT '',
                        thread_id TEXT DEFAULT '',
                        thread_title TEXT DEFAULT '',
                        task_id TEXT DEFAULT '',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_logs_created_at ON logs(created_at DESC);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken:
            raise ValueError(
                "Stored session cannot be decrypted. Check ENCRYPTION_KEY consistency."
            )

    # --- Accounts ---------------------------------------------------------

    def _public_account(self, row: sqlite3.Row) -> Dict[str, Any]:
        """Return safe account metadata — never includes sessionid or raw settings."""
        return {
            "id": row["id"],
            "ig_user_id": row["ig_user_id"],
            "username": row["username"],
            "full_name": row["full_name"] or "",
            "status": row["status"],
            "last_error": row["last_error"] or "",
            "is_active": bool(row["is_active"]),
            "last_checked_at": row["last_checked_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_account(
        self,
        ig_user_id: str,
        username: str,
        session_id: str,
        client_settings: Optional[Dict[str, Any]] = None,
        full_name: str = "",
        status: str = "connected",
        make_active: bool = True,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        session_enc = self.encrypt(session_id)
        settings_enc = (
            self.encrypt(json.dumps(client_settings)) if client_settings else ""
        )
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id FROM accounts WHERE ig_user_id = ?", (ig_user_id,)
                ).fetchone()
                total_before = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM accounts"
                ).fetchone()["cnt"]
                active_flag = 1 if (make_active or total_before == 0) else 0

                if active_flag:
                    conn.execute("UPDATE accounts SET is_active = 0")

                if existing:
                    account_id = existing["id"]
                    conn.execute(
                        """
                        UPDATE accounts
                        SET username = ?, full_name = ?, status = ?, last_error = '',
                            session_encrypted = ?, settings_encrypted = ?,
                            is_active = CASE WHEN ? = 1 THEN 1 ELSE is_active END,
                            last_checked_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            username,
                            full_name,
                            status,
                            session_enc,
                            settings_enc,
                            active_flag,
                            now,
                            now,
                            account_id,
                        ),
                    )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO accounts (
                            ig_user_id, username, full_name, status, last_error,
                            session_encrypted, settings_encrypted, is_active,
                            last_checked_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ig_user_id,
                            username,
                            full_name,
                            status,
                            session_enc,
                            settings_enc,
                            active_flag,
                            now,
                            now,
                            now,
                        ),
                    )
                    account_id = cur.lastrowid
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                return self._public_account(row)
            finally:
                conn.close()

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM accounts ORDER BY is_active DESC, id ASC"
                ).fetchall()
                return [self._public_account(r) for r in rows]
            finally:
                conn.close()

    def get_account(self, account_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                return self._public_account(row) if row else None
            finally:
                conn.close()

    def get_active_account(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE is_active = 1 LIMIT 1"
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "SELECT * FROM accounts ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                return self._public_account(row) if row else None
            finally:
                conn.close()

    def get_account_credentials(self, account_id: int) -> Optional[Dict[str, Any]]:
        """Internal-only method returning decrypted session credentials."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                if not row:
                    return None
                session_id = self.decrypt(row["session_encrypted"])
                settings_raw = (
                    self.decrypt(row["settings_encrypted"])
                    if row["settings_encrypted"]
                    else ""
                )
                client_settings = json.loads(settings_raw) if settings_raw else None
                return {
                    "id": row["id"],
                    "ig_user_id": row["ig_user_id"],
                    "username": row["username"],
                    "session_id": session_id,
                    "client_settings": client_settings,
                }
            finally:
                conn.close()

    def set_active_account(self, account_id: int) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                if not row:
                    return None
                conn.execute("UPDATE accounts SET is_active = 0")
                conn.execute(
                    "UPDATE accounts SET is_active = 1, updated_at = ? WHERE id = ?",
                    (now, account_id),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                return self._public_account(updated)
            finally:
                conn.close()

    def update_account_status(
        self,
        account_id: int,
        status: str,
        last_error: str = "",
        client_settings: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                if client_settings is not None:
                    settings_enc = self.encrypt(json.dumps(client_settings))
                    conn.execute(
                        """
                        UPDATE accounts
                        SET status = ?, last_error = ?, settings_encrypted = ?,
                            last_checked_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (status, last_error, settings_enc, now, now, account_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE accounts
                        SET status = ?, last_error = ?, last_checked_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (status, last_error, now, now, account_id),
                    )
                conn.commit()
            finally:
                conn.close()

    def delete_account(self, account_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
                if cur.rowcount == 0:
                    return False
                # Ensure another account becomes active if any remain
                active = conn.execute(
                    "SELECT id FROM accounts WHERE is_active = 1 LIMIT 1"
                ).fetchone()
                if not active:
                    first = conn.execute(
                        "SELECT id FROM accounts ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                    if first:
                        conn.execute(
                            "UPDATE accounts SET is_active = 1 WHERE id = ?",
                            (first["id"],),
                        )
                conn.commit()
                return True
            finally:
                conn.close()

    # --- Message Templates ------------------------------------------------

    def list_templates(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM message_templates ORDER BY id DESC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_template(
        self, name: str, content: str, default_interval: int
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO message_templates (name, content, default_interval, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, content, default_interval, now, now),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM message_templates WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_template(
        self, template_id: int, name: str, content: str, default_interval: int
    ) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE message_templates
                    SET name = ?, content = ?, default_interval = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, content, default_interval, now, template_id),
                )
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM message_templates WHERE id = ?", (template_id,)
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def delete_template(self, template_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM message_templates WHERE id = ?", (template_id,)
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # --- Group Configs ----------------------------------------------------

    def save_group_config(
        self,
        account_id: int,
        thread_id: str,
        thread_title: str,
        message_text: str,
        interval_seconds: int,
        max_messages: int,
        mode: str = "multi",
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO group_configs (
                        account_id, thread_id, thread_title, message_text,
                        interval_seconds, max_messages, mode, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_id, thread_id) DO UPDATE SET
                        thread_title = excluded.thread_title,
                        message_text = excluded.message_text,
                        interval_seconds = excluded.interval_seconds,
                        max_messages = excluded.max_messages,
                        mode = excluded.mode,
                        updated_at = excluded.updated_at
                    """,
                    (
                        account_id,
                        str(thread_id),
                        thread_title,
                        message_text,
                        interval_seconds,
                        max_messages,
                        mode,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM group_configs WHERE account_id = ? AND thread_id = ?",
                    (account_id, str(thread_id)),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def list_group_configs(
        self, account_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if account_id is not None:
                    rows = conn.execute(
                        "SELECT * FROM group_configs WHERE account_id = ? ORDER BY updated_at DESC",
                        (account_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM group_configs ORDER BY updated_at DESC"
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # --- Logs -------------------------------------------------------------

    def append_log(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO logs (
                        level, category, message, account_username,
                        thread_id, thread_title, task_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry["level"],
                        entry["category"],
                        entry["message"],
                        entry.get("account_username", ""),
                        entry.get("thread_id", ""),
                        entry.get("thread_title", ""),
                        entry.get("task_id", ""),
                        entry["created_at"],
                    ),
                )
                # Keep table bounded to last 2000 logs
                conn.execute(
                    """
                    DELETE FROM logs WHERE id NOT IN (
                        SELECT id FROM logs ORDER BY id DESC LIMIT 2000
                    )
                    """
                )
                conn.commit()
                saved = dict(entry)
                saved["id"] = cur.lastrowid
                return saved
            finally:
                conn.close()

    def list_logs(self, limit: int = 200, level: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if level and level.upper() in ("INFO", "SUCCESS", "WARNING", "ERROR"):
                    rows = conn.execute(
                        "SELECT * FROM logs WHERE level = ? ORDER BY id DESC LIMIT ?",
                        (level.upper(), limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)
                    ).fetchall()
                return [dict(r) for r in reversed(rows)]
            finally:
                conn.close()

    def clear_logs(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM logs")
                conn.commit()
            finally:
                conn.close()

    # --- Settings ---------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", (key,)
                ).fetchone()
                if not row:
                    return default
                try:
                    return json.loads(row["value"])
                except json.JSONDecodeError:
                    return row["value"]
            finally:
                conn.close()

    def get_all_settings(self, defaults: Dict[str, Any]) -> Dict[str, Any]:
        result = dict(defaults)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
                for row in rows:
                    try:
                        result[row["key"]] = json.loads(row["value"])
                    except json.JSONDecodeError:
                        result[row["key"]] = row["value"]
                return result
            finally:
                conn.close()

    def set_settings(self, values: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                for key, val in values.items():
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_at = excluded.updated_at
                        """,
                        (key, json.dumps(val), now),
                    )
                conn.commit()
            finally:
                conn.close()
