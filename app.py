"""Application entrypoint for Flask + Flask-SocketIO (Gunicorn & Render compatible)."""

from __future__ import annotations

import atexit
import hmac
import signal
import sys
from typing import Any, Optional

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from flask_socketio import SocketIO, emit

from config import Config
from core.instagram_client import InstagramService
from core.logger import LiveLogger
from core.storage import Storage
from core.task_manager import TaskManager
from routes.api import api_bp
from routes.pages import pages_bp

socketio = SocketIO(async_mode="threading")


def create_app(config_class: type[Config] = Config, test_overrides: Optional[dict] = None) -> Flask:
    """Create and configure the Flask application and its services."""
    flask_app = Flask(__name__)
    flask_app.config.from_object(config_class)
    if test_overrides:
        flask_app.config.update(test_overrides)

    data_dir = flask_app.config["DATA_DIR"]
    db_path = flask_app.config["DATABASE_PATH"]
    key_path = flask_app.config["KEY_FILE_PATH"]
    data_dir.mkdir(parents=True, exist_ok=True)

    storage = Storage(
        db_path=db_path,
        key_file_path=key_path,
        encryption_key=flask_app.config.get("ENCRYPTION_KEY", ""),
    )
    logger = LiveLogger(
        storage=storage, max_buffer=flask_app.config.get("MAX_LOG_BUFFER", 500)
    )
    instagram = InstagramService(
        storage=storage,
        logger=logger,
        request_timeout=flask_app.config.get("REQUEST_TIMEOUT_SECONDS", 30),
    )
    task_manager = TaskManager(
        instagram=instagram,
        storage=storage,
        logger=logger,
    )

    flask_app.extensions["storage"] = storage
    flask_app.extensions["logger"] = logger
    flask_app.extensions["instagram"] = instagram
    flask_app.extensions["tasks"] = task_manager

    socketio.init_app(
        flask_app,
        cors_allowed_origins=flask_app.config.get("SOCKETIO_CORS_ALLOWED_ORIGINS", "*"),
        async_mode="threading",
        ping_interval=25,
        ping_timeout=60,
    )
    logger.attach_socketio(socketio)

    # Optional panel password gate when PANEL_PASSWORD env var is set
    @flask_app.before_request
    def _check_panel_auth():
        panel_password = flask_app.config.get("PANEL_PASSWORD", "")
        if not panel_password:
            return None
        exempt_paths = ("/login", "/logout", "/api/health")
        if request.path in exempt_paths or request.path.startswith("/static/"):
            return None
        if session.get("panel_authenticated"):
            return None
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Authentication required.", "code": "unauthorized"}), 401
        return redirect(url_for("login_page"))

    @flask_app.route("/login", methods=["GET", "POST"])
    def login_page():
        panel_password = flask_app.config.get("PANEL_PASSWORD", "")
        if not panel_password:
            return redirect(url_for("pages.dashboard"))
        error = ""
        if request.method == "POST":
            submitted = request.form.get("password", "")
            if hmac.compare_digest(submitted, panel_password):
                session["panel_authenticated"] = True
                logger.info("security", "Panel user signed in.")
                return redirect(url_for("pages.dashboard"))
            error = "Invalid panel password."
            logger.warning("security", "Failed panel login attempt.")
        return render_template(
            "login.html", app_name=flask_app.config["APP_NAME"], error=error
        )

    @flask_app.get("/logout")
    def logout_page():
        session.clear()
        return redirect(url_for("login_page"))

    flask_app.register_blueprint(pages_bp)
    flask_app.register_blueprint(api_bp)

    @flask_app.errorhandler(404)
    def handle_404(err):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Endpoint not found.", "code": "not_found"}), 404
        return render_template(
            "dashboard.html",
            app_name=flask_app.config["APP_NAME"],
            active_page="dashboard",
            page_title="Page Not Found",
            active_account=storage.get_active_account(),
            panel_auth_enabled=bool(flask_app.config.get("PANEL_PASSWORD")),
        ), 404

    @flask_app.errorhandler(500)
    def handle_500(err):
        logger.error("server", f"Internal server error: {err}")
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Internal server error.", "code": "server_error"}), 500
        return "Internal Server Error", 500

    # Register Socket.IO events
    @socketio.on("connect")
    def _on_connect():
        if flask_app.config.get("PANEL_PASSWORD") and not session.get("panel_authenticated"):
            return False
        emit(
            "connected",
            {
                "status": "connected",
                "active_account": storage.get_active_account(),
                "accounts": storage.list_accounts(),
                "tasks": task_manager.list_tasks(),
                "stats": task_manager.get_stats(),
                "recent_logs": logger.recent(limit=60),
            },
        )

    @socketio.on("request_sync")
    def _on_request_sync():
        emit(
            "state_sync",
            {
                "active_account": storage.get_active_account(),
                "accounts": storage.list_accounts(),
                "tasks": task_manager.list_tasks(),
                "stats": task_manager.get_stats(),
            },
        )

    @socketio.on("disconnect")
    def _on_disconnect():
        pass

    # Graceful shutdown hook for background tasks
    def _graceful_shutdown() -> None:
        stopped = task_manager.stop_all(timeout=4.0)
        if stopped:
            logger.info("system", f"Graceful shutdown stopped {stopped} running task(s).")

    atexit.register(_graceful_shutdown)

    # Chain SIGTERM handler cleanly on POSIX / Render without breaking Gunicorn
    if not flask_app.config.get("TESTING"):
        prev_sigterm = signal.getsignal(signal.SIGTERM)

        def _sigterm_handler(signum: int, frame: Any) -> None:
            _graceful_shutdown()
            if callable(prev_sigterm):
                prev_sigterm(signum, frame)
            else:
                sys.exit(0)

        try:
            signal.signal(signal.SIGTERM, _sigterm_handler)
        except (ValueError, OSError):
            # Ignore if called from a non-main thread
            pass

    logger.info("system", f"{flask_app.config['APP_NAME']} initialized.")
    return flask_app


# WSGI object used by Gunicorn: gunicorn "app:app" ...
app = create_app()


if __name__ == "__main__":
    socketio.run(
        app,
        host=Config.HOST,
        port=Config.PORT,
        debug=Config.DEBUG,
        allow_unsafe_werkzeug=True,
    )
