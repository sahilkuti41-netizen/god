"""HTML page routes for the 7 dashboard views."""

from __future__ import annotations

from flask import Blueprint, current_app, render_template

pages_bp = Blueprint("pages", __name__)


def _common_context(active_page: str, page_title: str) -> dict:
    storage = current_app.extensions["storage"]
    active_account = storage.get_active_account()
    return {
        "app_name": current_app.config["APP_NAME"],
        "active_page": active_page,
        "page_title": page_title,
        "active_account": active_account,
        "panel_auth_enabled": bool(current_app.config.get("PANEL_PASSWORD")),
    }


@pages_bp.get("/")
def dashboard():
    return render_template(
        "dashboard.html", **_common_context("dashboard", "Dashboard")
    )


@pages_bp.get("/accounts")
def accounts():
    return render_template("accounts.html", **_common_context("accounts", "Accounts"))


@pages_bp.get("/single-group")
def single_group():
    return render_template(
        "single_group.html", **_common_context("single_group", "Single Group")
    )


@pages_bp.get("/multi-group")
def multi_group():
    return render_template(
        "multi_group.html", **_common_context("multi_group", "Multi Group")
    )


@pages_bp.get("/group-renamer")
def group_renamer():
    return render_template(
        "group_renamer.html", **_common_context("group_renamer", "Group Name Changer")
    )


@pages_bp.get("/messages")
def messages():
    return render_template(
        "messages.html", **_common_context("messages", "Message Configuration")
    )


@pages_bp.get("/logs")
def live_logs():
    return render_template(
        "live_logs.html", **_common_context("live_logs", "Live Logs")
    )


@pages_bp.get("/settings")
def settings():
    return render_template("settings.html", **_common_context("settings", "Settings"))
