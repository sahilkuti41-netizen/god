"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Runtime configuration for Flask, Socket.IO, storage, and safety limits."""

    APP_NAME: str = os.getenv("APP_NAME", "InstaGroup Panel")
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "5000"))
    DEBUG: bool = os.getenv("FLASK_DEBUG", "0").lower() in ("1", "true", "yes")
    ENV: str = os.getenv("APP_ENV", "production")

    # Security keys. Always set SECRET_KEY and ENCRYPTION_KEY in Render env vars.
    SECRET_KEY: str = os.getenv("SECRET_KEY") or secrets.token_hex(32)
    ENCRYPTION_KEY: str = os.getenv("ENCRYPTION_KEY", "")

    # Optional access token / password to protect the web panel in production.
    PANEL_PASSWORD: str = os.getenv("PANEL_PASSWORD", "")

    # Storage path. On Render, point DATA_DIR to a Persistent Disk (e.g. /var/data).
    DATA_DIR: Path = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
    DATABASE_PATH: Path = DATA_DIR / "panel.db"
    KEY_FILE_PATH: Path = DATA_DIR / ".fernet.key"

    # Session & cookie hardening
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = os.getenv("SESSION_COOKIE_SECURE", "0").lower() in (
        "1",
        "true",
        "yes",
    )

    # CORS origins for Socket.IO ("*" by default for easy local/Render preview).
    SOCKETIO_CORS_ALLOWED_ORIGINS: str = os.getenv(
        "SOCKETIO_CORS_ALLOWED_ORIGINS", "*"
    )

    # Operational safety defaults (respecting Instagram limits)
    MIN_INTERVAL_SECONDS: int = max(
        10, int(os.getenv("MIN_INTERVAL_SECONDS", "30"))
    )
    DEFAULT_INTERVAL_SECONDS: int = max(
        MIN_INTERVAL_SECONDS, int(os.getenv("DEFAULT_INTERVAL_SECONDS", "60"))
    )
    MIN_RENAME_DELAY_SECONDS: int = max(
        10, int(os.getenv("MIN_RENAME_DELAY_SECONDS", "30"))
    )
    DEFAULT_RENAME_DELAY_SECONDS: int = max(
        MIN_RENAME_DELAY_SECONDS, int(os.getenv("DEFAULT_RENAME_DELAY_SECONDS", "60"))
    )
    # 0 means unlimited (runs until manually stopped or Instagram returns a restriction).
    MAX_MESSAGES_PER_TASK: int = max(
        0, int(os.getenv("MAX_MESSAGES_PER_TASK", "0"))
    )
    MAX_MESSAGE_LENGTH: int = 1000
    MAX_GROUPS_FETCH: int = min(100, max(10, int(os.getenv("MAX_GROUPS_FETCH", "50"))))
    MAX_LOG_BUFFER: int = max(100, int(os.getenv("MAX_LOG_BUFFER", "500")))

    # Optional HTTP/SOCKS proxy URL applied to Instagrapi client if set
    REQUEST_TIMEOUT_SECONDS: int = max(
        10, int(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
    )

    @classmethod
    def ensure_dirs(cls) -> None:
        """Ensure the local data directory exists."""
        cls.DATA_DIR.mkdir(parents=True, exist_ok=True)
