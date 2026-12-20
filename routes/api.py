"""REST API endpoints for accounts, groups, tasks, templates, logs, and settings."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from flask import Blueprint, Response, current_app, jsonify, request

from core.instagram_client import InstagramServiceError
from core.task_manager import DuplicateTaskError
from core.validators import (
    validate_group_title,
    validate_group_titles_list,
    validate_interval,
    validate_max_messages,
    validate_message_text,
    validate_thread_id,
)

api_bp = Blueprint("api", __name__, url_prefix="/api")


def _services():
    ext = current_app.extensions
    return ext["storage"], ext["logger"], ext["instagram"], ext["tasks"]


def _default_settings() -> Dict[str, Any]:
    cfg = current_app.config
    return {
        "default_interval_seconds": cfg["DEFAULT_INTERVAL_SECONDS"],
        "min_interval_seconds": cfg["MIN_INTERVAL_SECONDS"],
        "default_rename_delay_seconds": cfg["DEFAULT_RENAME_DELAY_SECONDS"],
        "min_rename_delay_seconds": cfg["MIN_RENAME_DELAY_SECONDS"],
        "max_messages_per_task": cfg["MAX_MESSAGES_PER_TASK"],
        "groups_fetch_limit": cfg["MAX_GROUPS_FETCH"],
        "default_message": "",
        "include_all_threads_default": False,
    }


def _resolve_hard_cap(settings: Dict[str, Any]) -> int:
    """Return effective max message cap (0 means unlimited)."""
    env_cap = int(current_app.config["MAX_MESSAGES_PER_TASK"])
    user_cap = int(settings.get("max_messages_per_task", env_cap) or 0)
    if env_cap == 0 and user_cap == 0:
        return 0
    if env_cap == 0:
        return user_cap
    if user_cap == 0:
        return env_cap
    return min(env_cap, user_cap)


def _emit_accounts(storage, logger) -> None:
    logger.emit_event(
        "accounts_update",
        {
            "accounts": storage.list_accounts(),
            "active_account": storage.get_active_account(),
        },
    )


def _json_error(message: str, status: int = 400, code: str = "bad_request"):
    return jsonify({"ok": False, "error": message, "code": code}), status


# --- Health & Overview ----------------------------------------------------


@api_bp.get("/health")
def health():
    storage, _, _, tasks = _services()
    return jsonify(
        {
            "ok": True,
            "status": "healthy",
            "accounts_count": len(storage.list_accounts()),
            "running_tasks": tasks.get_stats()["running_tasks"],
        }
    )


@api_bp.get("/overview")
def overview():
    storage, logger, _, tasks = _services()
    settings = storage.get_all_settings(_default_settings())
    return jsonify(
        {
            "ok": True,
            "active_account": storage.get_active_account(),
            "accounts": storage.list_accounts(),
            "stats": tasks.get_stats(),
            "tasks": tasks.list_tasks(),
            "recent_logs": logger.recent(limit=60),
            "settings": settings,
            "limits": {
                "min_interval_seconds": max(
                    10, int(current_app.config["MIN_INTERVAL_SECONDS"])
                ),
                "min_rename_delay_seconds": max(
                    10, int(current_app.config["MIN_RENAME_DELAY_SECONDS"])
                ),
                "max_messages_per_task": int(
                    current_app.config["MAX_MESSAGES_PER_TASK"]
                ),
                "max_message_length": int(current_app.config["MAX_MESSAGE_LENGTH"]),
            },
        }
    )


# --- Accounts -------------------------------------------------------------


@api_bp.get("/accounts")
def list_accounts():
    storage, _, _, _ = _services()
    return jsonify(
        {
            "ok": True,
            "accounts": storage.list_accounts(),
            "active_account": storage.get_active_account(),
        }
    )


@api_bp.post("/accounts")
def add_account():
    storage, logger, instagram, _ = _services()
    data = request.get_json(silent=True) or {}
    session_id = str(data.get("session_id", ""))
    make_active = bool(data.get("make_active", True))
    if not session_id.strip():
        return _json_error("Session ID is required.", 400, "missing_session")

    try:
        account = instagram.validate_and_add_session(
            session_id, make_active=make_active
        )
    except InstagramServiceError as exc:
        status_code = 400 if exc.code in ("invalid_format", "invalid_input") else 401
        if exc.code == "network_error":
            status_code = 502
        elif exc.code == "restricted":
            status_code = 429
        return _json_error(exc.message, status_code, exc.code)
    except Exception as exc:
        logger.error("auth", f"Unexpected error while adding account: {exc}")
        return _json_error(
            "Unable to validate account session due to an unexpected error.",
            500,
            "server_error",
        )

    _emit_accounts(storage, logger)
    return jsonify({"ok": True, "account": account}), 201


@api_bp.post("/accounts/<int:account_id>/activate")
def activate_account(account_id: int):
    storage, logger, _, _ = _services()
    account = storage.set_active_account(account_id)
    if not account:
        return _json_error("Account not found.", 404, "not_found")
    logger.info(
        "auth",
        f"Switched active account to @{account['username']}.",
        account_username=account["username"],
    )
    _emit_accounts(storage, logger)
    return jsonify({"ok": True, "account": account})


@api_bp.post("/accounts/<int:account_id>/verify")
def verify_account(account_id: int):
    storage, logger, instagram, _ = _services()
    try:
        account = instagram.verify_account(account_id)
    except InstagramServiceError as exc:
        _emit_accounts(storage, logger)
        status_code = 404 if exc.code == "account_not_found" else 401
        if exc.code == "network_error":
            status_code = 502
        elif exc.code == "restricted":
            status_code = 429
        return _json_error(exc.message, status_code, exc.code)

    _emit_accounts(storage, logger)
    return jsonify({"ok": True, "account": account})


@api_bp.delete("/accounts/<int:account_id>")
def delete_account(account_id: int):
    storage, logger, instagram, tasks = _services()
    account = storage.get_account(account_id)
    if not account:
        return _json_error("Account not found.", 404, "not_found")

    stopped = tasks.stop_account_tasks(account_id)
    instagram.drop_cached_client(account_id)
    storage.delete_account(account_id)
    logger.info(
        "auth",
        f"Removed account @{account['username']} (stopped {stopped} active task(s)).",
        account_username=account["username"],
    )
    _emit_accounts(storage, logger)
    return jsonify({"ok": True, "removed_id": account_id, "stopped_tasks": stopped})


# --- Groups & Saved Configs -----------------------------------------------


@api_bp.get("/groups")
def fetch_groups():
    storage, logger, instagram, tasks = _services()
    account_id_param = request.args.get("account_id", "").strip()
    include_all = request.args.get("include_all", "0").lower() in ("1", "true", "yes")
    settings = storage.get_all_settings(_default_settings())
    amount = min(100, max(10, int(settings.get("groups_fetch_limit", 50))))

    if account_id_param:
        try:
            account_id = int(account_id_param)
        except ValueError:
            return _json_error("Invalid account_id parameter.", 400)
        account = storage.get_account(account_id)
    else:
        account = storage.get_active_account()

    if not account:
        return _json_error(
            "No Instagram account connected. Add an account on the Accounts page first.",
            400,
            "no_account",
        )

    try:
        groups = instagram.fetch_groups(
            account_id=account["id"],
            amount=amount,
            include_all_threads=include_all,
        )
    except InstagramServiceError as exc:
        _emit_accounts(storage, logger)
        status_code = 401 if exc.code in ("session_expired", "challenge_required") else 502
        if exc.code == "restricted":
            status_code = 429
        return _json_error(exc.message, status_code, exc.code)

    saved_configs = {
        c["thread_id"]: c for c in storage.list_group_configs(account["id"])
    }
    active_tasks = {
        t["thread_id"]: t
        for t in tasks.list_tasks()
        if t["account_id"] == account["id"] and t.get("task_type", "message") == "message"
    }
    rename_tasks = {
        t["thread_id"]: t
        for t in tasks.list_tasks()
        if t["account_id"] == account["id"] and t.get("task_type") == "rename"
    }
    for group in groups:
        group["saved_config"] = saved_configs.get(group["id"])
        group["task"] = active_tasks.get(group["id"])
        group["rename_task"] = rename_tasks.get(group["id"])

    return jsonify({"ok": True, "account": account, "groups": groups})


@api_bp.get("/group-configs")
def list_group_configs():
    storage, _, _, _ = _services()
    account_id_param = request.args.get("account_id", "").strip()
    account_id = None
    if account_id_param:
        try:
            account_id = int(account_id_param)
        except ValueError:
            return _json_error("Invalid account_id parameter.", 400)
    return jsonify({"ok": True, "configs": storage.list_group_configs(account_id)})


@api_bp.post("/group-configs")
def save_group_config():
    storage, logger, _, _ = _services()
    data = request.get_json(silent=True) or {}
    settings = storage.get_all_settings(_default_settings())
    min_interval = max(
        10,
        int(current_app.config["MIN_INTERVAL_SECONDS"]),
        int(settings.get("min_interval_seconds", 30)),
    )
    hard_cap = _resolve_hard_cap(settings)

    try:
        account_id = int(data.get("account_id") or 0)
    except (TypeError, ValueError):
        return _json_error("Valid account_id is required.", 400)
    if not storage.get_account(account_id):
        return _json_error("Selected account not found.", 404)

    ok_tid, tid_or_err = validate_thread_id(data.get("thread_id", ""))
    if not ok_tid:
        return _json_error(tid_or_err, 400)

    ok_msg, msg_or_err = validate_message_text(
        data.get("message_text", ""),
        max_length=current_app.config["MAX_MESSAGE_LENGTH"],
    )
    if not ok_msg:
        return _json_error(msg_or_err, 400)

    ok_int, int_or_err = validate_interval(
        data.get("interval_seconds", settings["default_interval_seconds"]),
        min_seconds=min_interval,
    )
    if not ok_int:
        return _json_error(str(int_or_err), 400)

    ok_max, max_or_err = validate_max_messages(
        data.get("max_messages", settings["max_messages_per_task"]),
        hard_cap=hard_cap,
    )
    if not ok_max:
        return _json_error(str(max_or_err), 400)

    mode = "single" if data.get("mode") == "single" else "multi"
    config = storage.save_group_config(
        account_id=account_id,
        thread_id=tid_or_err,
        thread_title=str(data.get("thread_title") or f"Group {tid_or_err[-6:]}").strip()[:120],
        message_text=msg_or_err,
        interval_seconds=int(int_or_err),
        max_messages=int(max_or_err),
        mode=mode,
    )
    logger.info("config", f"Saved configuration for group '{config['thread_title']}'.")
    return jsonify({"ok": True, "config": config})


# --- Tasks ----------------------------------------------------------------


@api_bp.get("/tasks")
def list_tasks():
    _, _, _, tasks = _services()
    return jsonify({"ok": True, "tasks": tasks.list_tasks(), "stats": tasks.get_stats()})


@api_bp.post("/tasks/single/start")
def start_single_task():
    storage, _, _, tasks = _services()
    data = request.get_json(silent=True) or {}
    settings = storage.get_all_settings(_default_settings())
    min_interval = max(
        10,
        int(current_app.config["MIN_INTERVAL_SECONDS"]),
        int(settings.get("min_interval_seconds", 30)),
    )
    hard_cap = _resolve_hard_cap(settings)

    account_id_val = data.get("account_id")
    if account_id_val:
        try:
            account_id = int(account_id_val)
        except (TypeError, ValueError):
            return _json_error("Invalid account_id.", 400)
    else:
        active = storage.get_active_account()
        if not active:
            return _json_error("No Instagram account connected.", 400, "no_account")
        account_id = active["id"]

    ok_tid, tid_or_err = validate_thread_id(data.get("thread_id", ""))
    if not ok_tid:
        return _json_error(tid_or_err, 400)

    ok_msg, msg_or_err = validate_message_text(
        data.get("message_text", ""),
        max_length=current_app.config["MAX_MESSAGE_LENGTH"],
    )
    if not ok_msg:
        return _json_error(msg_or_err, 400)

    ok_int, int_or_err = validate_interval(
        data.get("interval_seconds"), min_seconds=min_interval
    )
    if not ok_int:
        return _json_error(str(int_or_err), 400)

    ok_max, max_or_err = validate_max_messages(
        data.get("max_messages"), hard_cap=hard_cap
    )
    if not ok_max:
        return _json_error(str(max_or_err), 400)

    thread_title = str(data.get("thread_title") or f"Group {tid_or_err[-6:]}").strip()[:120]

    try:
        task = tasks.start_task(
            account_id=account_id,
            thread_id=tid_or_err,
            thread_title=thread_title,
            message_text=msg_or_err,
            interval_seconds=int(int_or_err),
            max_messages=int(max_or_err),
            mode="single",
        )
    except DuplicateTaskError as exc:
        return _json_error(str(exc), 409, "duplicate_task")
    except ValueError as exc:
        return _json_error(str(exc), 400, "invalid_task")

    return jsonify({"ok": True, "task": task}), 201


@api_bp.post("/tasks/multi/start")
def start_multi_tasks():
    storage, _, _, tasks = _services()
    data = request.get_json(silent=True) or {}
    items = data.get("tasks")
    if not isinstance(items, list) or not items:
        return _json_error("Select at least one group to start.", 400)

    settings = storage.get_all_settings(_default_settings())
    min_interval = max(
        10,
        int(current_app.config["MIN_INTERVAL_SECONDS"]),
        int(settings.get("min_interval_seconds", 30)),
    )
    hard_cap = _resolve_hard_cap(settings)

    default_account_id = data.get("account_id")
    if not default_account_id:
        active = storage.get_active_account()
        default_account_id = active["id"] if active else None

    started: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for item in items:
        if not isinstance(item, dict):
            errors.append({"thread_id": "", "error": "Invalid group entry."})
            continue
        raw_acc = item.get("account_id") or default_account_id
        try:
            account_id = int(raw_acc)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            errors.append({"thread_id": str(item.get("thread_id", "")), "error": "No valid account selected."})
            continue

        ok_tid, tid_or_err = validate_thread_id(item.get("thread_id", ""))
        if not ok_tid:
            errors.append({"thread_id": str(item.get("thread_id", "")), "error": tid_or_err})
            continue

        ok_msg, msg_or_err = validate_message_text(
            item.get("message_text", ""),
            max_length=current_app.config["MAX_MESSAGE_LENGTH"],
        )
        if not ok_msg:
            errors.append({"thread_id": tid_or_err, "error": msg_or_err})
            continue

        ok_int, int_or_err = validate_interval(
            item.get("interval_seconds"), min_seconds=min_interval
        )
        if not ok_int:
            errors.append({"thread_id": tid_or_err, "error": str(int_or_err)})
            continue

        ok_max, max_or_err = validate_max_messages(
            item.get("max_messages"), hard_cap=hard_cap
        )
        if not ok_max:
            errors.append({"thread_id": tid_or_err, "error": str(max_or_err)})
            continue

        title = str(item.get("thread_title") or f"Group {tid_or_err[-6:]}").strip()[:120]
        try:
            task = tasks.start_task(
                account_id=account_id,
                thread_id=tid_or_err,
                thread_title=title,
                message_text=msg_or_err,
                interval_seconds=int(int_or_err),
                max_messages=int(max_or_err),
                mode="multi",
            )
            started.append(task)
        except (DuplicateTaskError, ValueError) as exc:
            errors.append({"thread_id": tid_or_err, "error": str(exc)})

    status_code = 200 if started else 400
    return jsonify({"ok": bool(started), "started": started, "errors": errors}), status_code


@api_bp.post("/tasks/<path:task_id>/stop")
def stop_task(task_id: str):
    _, _, _, tasks = _services()
    task = tasks.stop_task(task_id)
    if not task:
        return _json_error("Task not found.", 404, "not_found")
    return jsonify({"ok": True, "task": task})


@api_bp.post("/tasks/stop-all")
def stop_all_tasks():
    _, logger, _, tasks = _services()
    stopped_count = tasks.stop_all(timeout=3.0)
    logger.info("task", f"Stop-all triggered ({stopped_count} task(s) signaled).")
    return jsonify({"ok": True, "stopped_count": stopped_count})


# --- Group Name Changer ---------------------------------------------------


@api_bp.post("/groups/rename-now")
def rename_group_now():
    storage, logger, instagram, _ = _services()
    data = request.get_json(silent=True) or {}

    account_id_val = data.get("account_id")
    if account_id_val:
        try:
            account_id = int(account_id_val)
        except (TypeError, ValueError):
            return _json_error("Invalid account_id.", 400)
        account = storage.get_account(account_id)
    else:
        account = storage.get_active_account()
    if not account:
        return _json_error("No Instagram account connected.", 400, "no_account")

    ok_tid, tid_or_err = validate_thread_id(data.get("thread_id", ""))
    if not ok_tid:
        return _json_error(tid_or_err, 400)

    ok_title, title_or_err = validate_group_title(data.get("new_title", ""))
    if not ok_title:
        return _json_error(title_or_err, 400)

    try:
        instagram.update_group_title(
            account_id=account["id"],
            thread_id=tid_or_err,
            new_title=title_or_err,
        )
    except InstagramServiceError as exc:
        _emit_accounts(storage, logger)
        status_code = 401 if exc.code in ("session_expired", "challenge_required") else 502
        if exc.code == "restricted":
            status_code = 429
        return _json_error(exc.message, status_code, exc.code)

    logger.success(
        "rename",
        f"Renamed group {tid_or_err} to '{title_or_err}'.",
        account_username=account["username"],
        thread_id=tid_or_err,
        thread_title=title_or_err,
    )
    return jsonify({"ok": True, "thread_id": tid_or_err, "new_title": title_or_err})


@api_bp.post("/tasks/rename/start")
def start_rename_task():
    storage, _, _, tasks = _services()
    data = request.get_json(silent=True) or {}
    settings = storage.get_all_settings(_default_settings())
    min_rename_delay = max(
        10,
        int(current_app.config["MIN_RENAME_DELAY_SECONDS"]),
        int(settings.get("min_rename_delay_seconds", 30)),
    )

    account_id_val = data.get("account_id")
    if account_id_val:
        try:
            account_id = int(account_id_val)
        except (TypeError, ValueError):
            return _json_error("Invalid account_id.", 400)
    else:
        active = storage.get_active_account()
        if not active:
            return _json_error("No Instagram account connected.", 400, "no_account")
        account_id = active["id"]

    ok_tid, tid_or_err = validate_thread_id(data.get("thread_id", ""))
    if not ok_tid:
        return _json_error(tid_or_err, 400)

    ok_titles, titles_or_err = validate_group_titles_list(data.get("titles", ""))
    if not ok_titles:
        return _json_error(str(titles_or_err), 400)

    ok_delay, delay_or_err = validate_interval(
        data.get("rename_delay_seconds", settings.get("default_rename_delay_seconds", 60)),
        min_seconds=min_rename_delay,
    )
    if not ok_delay:
        return _json_error(str(delay_or_err), 400)

    ok_max, max_or_err = validate_max_messages(
        data.get("max_renames", 0), hard_cap=0
    )
    if not ok_max:
        return _json_error(str(max_or_err), 400)

    thread_title = str(data.get("thread_title") or f"Group {tid_or_err[-6:]}").strip()[:120]
    try:
        task = tasks.start_rename_task(
            account_id=account_id,
            thread_id=tid_or_err,
            thread_title=thread_title,
            titles=list(titles_or_err),  # type: ignore[arg-type]
            rename_delay_seconds=int(delay_or_err),
            max_renames=int(max_or_err),
        )
    except DuplicateTaskError as exc:
        return _json_error(str(exc), 409, "duplicate_task")
    except ValueError as exc:
        return _json_error(str(exc), 400, "invalid_task")

    return jsonify({"ok": True, "task": task}), 201


# --- Message Templates ----------------------------------------------------


@api_bp.get("/templates")
def list_templates():
    storage, _, _, _ = _services()
    return jsonify({"ok": True, "templates": storage.list_templates()})


@api_bp.post("/templates")
def create_template():
    storage, logger, _, _ = _services()
    data = request.get_json(silent=True) or {}
    settings = storage.get_all_settings(_default_settings())
    min_interval = max(
        10,
        int(current_app.config["MIN_INTERVAL_SECONDS"]),
        int(settings.get("min_interval_seconds", 30)),
    )

    name = str(data.get("name", "")).strip()[:80]
    if not name:
        return _json_error("Template name is required.", 400)

    ok_msg, msg_or_err = validate_message_text(
        data.get("content", ""),
        max_length=current_app.config["MAX_MESSAGE_LENGTH"],
    )
    if not ok_msg:
        return _json_error(msg_or_err, 400)

    ok_int, int_or_err = validate_interval(
        data.get("default_interval", current_app.config["DEFAULT_INTERVAL_SECONDS"]),
        min_seconds=min_interval,
    )
    if not ok_int:
        return _json_error(str(int_or_err), 400)

    tpl = storage.create_template(name, msg_or_err, int(int_or_err))
    logger.info("messages", f"Created message template '{tpl['name']}'.")
    return jsonify({"ok": True, "template": tpl}), 201


@api_bp.put("/templates/<int:template_id>")
def update_template(template_id: int):
    storage, logger, _, _ = _services()
    data = request.get_json(silent=True) or {}
    settings = storage.get_all_settings(_default_settings())
    min_interval = max(
        10,
        int(current_app.config["MIN_INTERVAL_SECONDS"]),
        int(settings.get("min_interval_seconds", 30)),
    )

    name = str(data.get("name", "")).strip()[:80]
    if not name:
        return _json_error("Template name is required.", 400)

    ok_msg, msg_or_err = validate_message_text(
        data.get("content", ""),
        max_length=current_app.config["MAX_MESSAGE_LENGTH"],
    )
    if not ok_msg:
        return _json_error(msg_or_err, 400)

    ok_int, int_or_err = validate_interval(
        data.get("default_interval", current_app.config["DEFAULT_INTERVAL_SECONDS"]),
        min_seconds=min_interval,
    )
    if not ok_int:
        return _json_error(str(int_or_err), 400)

    tpl = storage.update_template(template_id, name, msg_or_err, int(int_or_err))
    if not tpl:
        return _json_error("Template not found.", 404, "not_found")
    logger.info("messages", f"Updated message template '{tpl['name']}'.")
    return jsonify({"ok": True, "template": tpl})


@api_bp.delete("/templates/<int:template_id>")
def delete_template(template_id: int):
    storage, logger, _, _ = _services()
    deleted = storage.delete_template(template_id)
    if not deleted:
        return _json_error("Template not found.", 404, "not_found")
    logger.info("messages", f"Deleted message template #{template_id}.")
    return jsonify({"ok": True, "deleted_id": template_id})


# --- Logs -----------------------------------------------------------------


@api_bp.get("/logs")
def get_logs():
    _, logger, _, _ = _services()
    try:
        limit = min(500, max(10, int(request.args.get("limit", 200))))
    except ValueError:
        limit = 200
    level = request.args.get("level", "").strip().upper()
    return jsonify({"ok": True, "logs": logger.recent(limit=limit, level=level)})


@api_bp.delete("/logs")
def clear_logs():
    _, logger, _, _ = _services()
    logger.clear()
    return jsonify({"ok": True})


@api_bp.get("/logs/export")
def export_logs():
    storage, _, _, _ = _services()
    items = storage.list_logs(limit=1000)
    payload = json.dumps(items, indent=2)
    return Response(
        payload,
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=instagroup-logs.json"},
    )


# --- Settings -------------------------------------------------------------


@api_bp.get("/settings")
def get_settings():
    storage, _, _, _ = _services()
    defaults = _default_settings()
    settings = storage.get_all_settings(defaults)
    return jsonify(
        {
            "ok": True,
            "settings": settings,
            "env_info": {
                "env": current_app.config["ENV"],
                "panel_password_set": bool(current_app.config.get("PANEL_PASSWORD")),
                "encryption_key_env": bool(current_app.config.get("ENCRYPTION_KEY")),
                "data_dir": str(current_app.config["DATA_DIR"]),
                "hard_min_interval": current_app.config["MIN_INTERVAL_SECONDS"],
                "hard_min_rename_delay": current_app.config["MIN_RENAME_DELAY_SECONDS"],
                "hard_max_messages": current_app.config["MAX_MESSAGES_PER_TASK"],
            },
        }
    )


@api_bp.post("/settings")
def update_settings():
    storage, logger, _, _ = _services()
    data = request.get_json(silent=True) or {}
    hard_min = int(current_app.config["MIN_INTERVAL_SECONDS"])
    hard_min_rename = int(current_app.config["MIN_RENAME_DELAY_SECONDS"])
    hard_max_msgs = int(current_app.config["MAX_MESSAGES_PER_TASK"])

    ok_min, min_val = validate_interval(
        data.get("min_interval_seconds", hard_min), min_seconds=hard_min
    )
    if not ok_min:
        return _json_error(str(min_val), 400)

    ok_def, def_val = validate_interval(
        data.get("default_interval_seconds", max(int(min_val), 60)),
        min_seconds=int(min_val),
    )
    if not ok_def:
        return _json_error(str(def_val), 400)

    ok_rmin, rmin_val = validate_interval(
        data.get("min_rename_delay_seconds", hard_min_rename), min_seconds=hard_min_rename
    )
    if not ok_rmin:
        return _json_error(str(rmin_val), 400)

    ok_rdef, rdef_val = validate_interval(
        data.get("default_rename_delay_seconds", max(int(rmin_val), 60)),
        min_seconds=int(rmin_val),
    )
    if not ok_rdef:
        return _json_error(str(rdef_val), 400)

    ok_max, max_val = validate_max_messages(
        data.get("max_messages_per_task", hard_max_msgs), hard_cap=hard_max_msgs
    )
    if not ok_max:
        return _json_error(str(max_val), 400)

    try:
        fetch_limit = min(100, max(10, int(data.get("groups_fetch_limit", 50))))
    except (TypeError, ValueError):
        return _json_error("Groups fetch limit must be a number between 10 and 100.", 400)

    default_message = str(data.get("default_message", "")).strip()
    if len(default_message) > current_app.config["MAX_MESSAGE_LENGTH"]:
        return _json_error(
            f"Default message exceeds {current_app.config['MAX_MESSAGE_LENGTH']} characters.",
            400,
        )

    new_settings = {
        "min_interval_seconds": int(min_val),
        "default_interval_seconds": int(def_val),
        "min_rename_delay_seconds": int(rmin_val),
        "default_rename_delay_seconds": int(rdef_val),
        "max_messages_per_task": int(max_val),
        "groups_fetch_limit": fetch_limit,
        "default_message": default_message,
        "include_all_threads_default": bool(
            data.get("include_all_threads_default", False)
        ),
    }
    storage.set_settings(new_settings)
    logger.success("settings", "Updated application settings.")
    return jsonify({"ok": True, "settings": new_settings})
