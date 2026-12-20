"""Real-time event logger backed by a ring buffer, SQLite, and Flask-SocketIO."""

from __future__ import annotations

import threading
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from core.storage import Storage, utc_now_iso
from core.validators import redact_secrets


class LiveLogger:
    """Thread-safe application logger that broadcasts updates over WebSockets."""

    def __init__(self, storage: Storage, max_buffer: int = 500) -> None:
        self.storage = storage
        self._buffer: Deque[Dict[str, Any]] = deque(maxlen=max_buffer)
        self._lock = threading.Lock()
        self._socketio = None
        # Preload recent logs from SQLite on startup
        for row in self.storage.list_logs(limit=min(max_buffer, 150)):
            self._buffer.append(row)

    def attach_socketio(self, socketio: Any) -> None:
        self._socketio = socketio

    def emit_event(self, event: str, payload: Dict[str, Any]) -> None:
        if self._socketio is not None:
            try:
                self._socketio.emit(event, payload)
            except Exception:
                # Never crash worker threads because of a disconnected socket client.
                pass

    def log(
        self,
        level: str,
        category: str,
        message: str,
        *,
        account_username: str = "",
        thread_id: str = "",
        thread_title: str = "",
        task_id: str = "",
        extra_secrets: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        safe_message = redact_secrets(message, extra_secrets or ())
        entry = {
            "level": level.upper(),
            "category": category,
            "message": safe_message,
            "account_username": account_username,
            "thread_id": str(thread_id) if thread_id else "",
            "thread_title": thread_title,
            "task_id": task_id,
            "created_at": utc_now_iso(),
        }
        try:
            saved = self.storage.append_log(entry)
        except Exception:
            saved = entry
        with self._lock:
            self._buffer.append(saved)
        self.emit_event("log_entry", saved)
        return saved

    def info(self, category: str, message: str, **kwargs: Any) -> Dict[str, Any]:
        return self.log("INFO", category, message, **kwargs)

    def success(self, category: str, message: str, **kwargs: Any) -> Dict[str, Any]:
        return self.log("SUCCESS", category, message, **kwargs)

    def warning(self, category: str, message: str, **kwargs: Any) -> Dict[str, Any]:
        return self.log("WARNING", category, message, **kwargs)

    def error(self, category: str, message: str, **kwargs: Any) -> Dict[str, Any]:
        return self.log("ERROR", category, message, **kwargs)

    def recent(self, limit: int = 200, level: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._buffer)
        if level and level.upper() in ("INFO", "SUCCESS", "WARNING", "ERROR"):
            target = level.upper()
            items = [i for i in items if i.get("level") == target]
        return items[-limit:]

    def clear(self) -> None:
        self.storage.clear_logs()
        with self._lock:
            self._buffer.clear()
        self.emit_event("logs_cleared", {"created_at": utc_now_iso()})
