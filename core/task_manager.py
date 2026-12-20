"""Thread-safe background task manager for Single and Multi Group messaging."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.instagram_client import InstagramService, InstagramServiceError
from core.logger import LiveLogger
from core.storage import Storage, utc_now_iso


@dataclass
class GroupTask:
    """State snapshot for a single running or completed group task."""

    task_id: str
    mode: str  # "single" or "multi"
    account_id: int
    account_username: str
    thread_id: str
    thread_title: str
    message_text: str
    interval_seconds: int
    max_messages: int
    task_type: str = "message"  # "message" or "rename"
    titles: List[str] = field(default_factory=list)
    status: str = "starting"  # starting | running | stopping | stopped | completed | failed
    sent_count: int = 0
    error_count: int = 0
    last_message_id: str = ""
    last_sent_at: str = ""
    last_error: str = ""
    started_at: str = field(default_factory=utc_now_iso)
    stopped_at: str = ""
    stop_event: threading.Event = field(default_factory=threading.Event, repr=False)
    thread: Optional[threading.Thread] = field(default=None, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "task_type": self.task_type,
            "mode": self.mode,
            "account_id": self.account_id,
            "account_username": self.account_username,
            "thread_id": self.thread_id,
            "thread_title": self.thread_title,
            "message_preview": (
                self.message_text[:80] + "…"
                if len(self.message_text) > 80
                else self.message_text
            ),
            "message_text": self.message_text,
            "titles": list(self.titles),
            "interval_seconds": self.interval_seconds,
            "max_messages": self.max_messages,
            "unlimited": self.max_messages == 0,
            "status": self.status,
            "sent_count": self.sent_count,
            "error_count": self.error_count,
            "last_message_id": self.last_message_id,
            "last_sent_at": self.last_sent_at,
            "last_error": self.last_error,
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "is_active": self.status in ("starting", "running", "stopping"),
        }


class DuplicateTaskError(Exception):
    """Raised when attempting to start a duplicate worker for the same group."""


class TaskManager:
    """Coordinates group messaging workers with duplicate prevention and clean shutdown."""

    def __init__(
        self,
        instagram: InstagramService,
        storage: Storage,
        logger: LiveLogger,
    ) -> None:
        self.instagram = instagram
        self.storage = storage
        self.logger = logger
        self._tasks: Dict[str, GroupTask] = {}
        self._lock = threading.RLock()
        self._max_consecutive_errors = 3

    @staticmethod
    def make_task_id(account_id: int, thread_id: str, task_type: str = "message") -> str:
        if task_type == "rename":
            return f"{account_id}:{thread_id}:rename"
        return f"{account_id}:{thread_id}"

    def _emit_task(self, task: GroupTask) -> None:
        payload = task.to_dict()
        self.logger.emit_event("task_update", payload)
        self.logger.emit_event("stats_update", self.get_stats())

    def start_task(
        self,
        *,
        account_id: int,
        thread_id: str,
        thread_title: str,
        message_text: str,
        interval_seconds: int,
        max_messages: int,
        mode: str = "single",
    ) -> Dict[str, Any]:
        """Start a background messaging worker for a single (account, group) pair."""
        account = self.storage.get_account(account_id)
        if not account:
            raise ValueError("Selected Instagram account does not exist.")
        if account["status"] in ("expired", "challenge_required", "suspended", "restricted"):
            raise ValueError(
                f"Account @{account['username']} has status '{account['status']}'. "
                "Resolve or reconnect it before starting tasks."
            )

        task_id = self.make_task_id(account_id, str(thread_id))
        with self._lock:
            existing = self._tasks.get(task_id)
            if existing and existing.status in ("starting", "running", "stopping"):
                raise DuplicateTaskError(
                    f"A task is already running for '{existing.thread_title}' ({thread_id})."
                )

            task = GroupTask(
                task_id=task_id,
                mode=mode,
                account_id=account_id,
                account_username=account["username"],
                thread_id=str(thread_id),
                thread_title=thread_title or f"Group {str(thread_id)[-6:]}",
                message_text=message_text,
                interval_seconds=interval_seconds,
                max_messages=max_messages,
                status="running",
            )
            worker = threading.Thread(
                target=self._run_worker,
                args=(task,),
                name=f"ig-task-{task_id}",
                daemon=True,
            )
            task.thread = worker
            self._tasks[task_id] = task

        # Persist group configuration so user settings survive reloads
        self.storage.save_group_config(
            account_id=account_id,
            thread_id=str(thread_id),
            thread_title=task.thread_title,
            message_text=message_text,
            interval_seconds=interval_seconds,
            max_messages=max_messages,
            mode=mode,
        )

        limit_label = "unlimited" if max_messages == 0 else f"max {max_messages}"
        self.logger.info(
            "task",
            f"Started {mode} task for '{task.thread_title}' (ID: {task.thread_id}) every {interval_seconds}s ({limit_label}).",
            account_username=task.account_username,
            thread_id=task.thread_id,
            thread_title=task.thread_title,
            task_id=task.task_id,
        )
        self._emit_task(task)
        worker.start()
        return task.to_dict()

    def start_rename_task(
        self,
        *,
        account_id: int,
        thread_id: str,
        thread_title: str,
        titles: List[str],
        rename_delay_seconds: int,
        max_renames: int = 0,
    ) -> Dict[str, Any]:
        """Start a background group name changer worker (cycles through titles)."""
        account = self.storage.get_account(account_id)
        if not account:
            raise ValueError("Selected Instagram account does not exist.")
        if account["status"] in ("expired", "challenge_required", "suspended", "restricted"):
            raise ValueError(
                f"Account @{account['username']} has status '{account['status']}'. "
                "Resolve or reconnect it before starting tasks."
            )
        if not titles:
            raise ValueError("Provide at least one group name.")

        task_id = self.make_task_id(account_id, str(thread_id), task_type="rename")
        with self._lock:
            existing = self._tasks.get(task_id)
            if existing and existing.status in ("starting", "running", "stopping"):
                raise DuplicateTaskError(
                    f"A rename task is already running for '{existing.thread_title}' ({thread_id})."
                )

            task = GroupTask(
                task_id=task_id,
                task_type="rename",
                mode="rename",
                account_id=account_id,
                account_username=account["username"],
                thread_id=str(thread_id),
                thread_title=thread_title or f"Group {str(thread_id)[-6:]}",
                message_text=" → ".join(titles[:3]) + ("…" if len(titles) > 3 else ""),
                titles=list(titles),
                interval_seconds=rename_delay_seconds,
                max_messages=max_renames,
                status="running",
            )
            worker = threading.Thread(
                target=self._run_rename_worker,
                args=(task,),
                name=f"ig-rename-{task_id}",
                daemon=True,
            )
            task.thread = worker
            self._tasks[task_id] = task

        limit_label = "unlimited" if max_renames == 0 else f"max {max_renames}"
        self.logger.info(
            "rename",
            f"Started group name changer for '{task.thread_title}' (ID: {task.thread_id}) with {len(titles)} name(s) every {rename_delay_seconds}s ({limit_label}).",
            account_username=task.account_username,
            thread_id=task.thread_id,
            thread_title=task.thread_title,
            task_id=task.task_id,
        )
        self._emit_task(task)
        worker.start()
        return task.to_dict()

    def _run_rename_worker(self, task: GroupTask) -> None:
        consecutive_errors = 0
        title_index = 0
        try:
            while not task.stop_event.is_set():
                if task.max_messages > 0 and task.sent_count >= task.max_messages:
                    task.status = "completed"
                    task.stopped_at = utc_now_iso()
                    self.logger.success(
                        "rename",
                        f"Rename task completed ({task.sent_count}/{task.max_messages} verified updates).",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    self._emit_task(task)
                    return

                next_title = task.titles[title_index % len(task.titles)]
                title_index += 1
                try:
                    self.instagram.update_group_title(
                        account_id=task.account_id,
                        thread_id=task.thread_id,
                        new_title=next_title,
                    )
                    consecutive_errors = 0
                    with self._lock:
                        task.sent_count += 1
                        task.thread_title = next_title
                        task.last_message_id = next_title[:40]
                        task.last_sent_at = utc_now_iso()
                        task.last_error = ""
                    limit_text = "∞" if task.max_messages == 0 else str(task.max_messages)
                    self.logger.success(
                        "rename",
                        f"Renamed group {task.thread_id} to '{next_title}' (#{task.sent_count}/{limit_text}).",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=next_title,
                        task_id=task.task_id,
                    )
                    self._emit_task(task)

                    if task.max_messages > 0 and task.sent_count >= task.max_messages:
                        task.status = "completed"
                        task.stopped_at = utc_now_iso()
                        self.logger.success(
                            "rename",
                            f"Reached configured rename limit ({task.max_messages}) for '{next_title}'. Task completed.",
                            account_username=task.account_username,
                            thread_id=task.thread_id,
                            thread_title=next_title,
                            task_id=task.task_id,
                        )
                        self._emit_task(task)
                        return

                except InstagramServiceError as exc:
                    consecutive_errors += 1
                    with self._lock:
                        task.error_count += 1
                        task.last_error = exc.message
                    self.logger.error(
                        "rename",
                        f"Rename failed for group {task.thread_id}: {exc.message}",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    if exc.stop_task or consecutive_errors >= self._max_consecutive_errors:
                        reason = (
                            "stopped immediately due to API restriction/session error"
                            if exc.stop_task
                            else f"stopped after {consecutive_errors} consecutive errors"
                        )
                        with self._lock:
                            task.status = "failed"
                            task.stopped_at = utc_now_iso()
                        self.logger.warning(
                            "rename",
                            f"Rename task for group {task.thread_id} {reason}.",
                            account_username=task.account_username,
                            thread_id=task.thread_id,
                            thread_title=task.thread_title,
                            task_id=task.task_id,
                        )
                        self._emit_task(task)
                        return
                    self._emit_task(task)

                except Exception as exc:
                    consecutive_errors += 1
                    err_text = f"Unexpected rename error ({exc.__class__.__name__}): {exc}"
                    with self._lock:
                        task.error_count += 1
                        task.last_error = err_text
                    self.logger.error(
                        "rename",
                        f"Rename error for group {task.thread_id}: {err_text}",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    if consecutive_errors >= self._max_consecutive_errors:
                        with self._lock:
                            task.status = "failed"
                            task.stopped_at = utc_now_iso()
                        self._emit_task(task)
                        return
                    self._emit_task(task)

                if task.stop_event.wait(timeout=task.interval_seconds):
                    break

            with self._lock:
                if task.status not in ("completed", "failed"):
                    task.status = "stopped"
                    task.stopped_at = utc_now_iso()
            self.logger.info(
                "rename",
                f"Stopped rename task for '{task.thread_title}' ({task.sent_count} verified update(s)).",
                account_username=task.account_username,
                thread_id=task.thread_id,
                thread_title=task.thread_title,
                task_id=task.task_id,
            )
            self._emit_task(task)
        finally:
            with self._lock:
                if task.status in ("starting", "running", "stopping"):
                    task.status = "stopped"
                    task.stopped_at = utc_now_iso()

    def _run_worker(self, task: GroupTask) -> None:
        consecutive_errors = 0
        try:
            while not task.stop_event.is_set():
                if task.max_messages > 0 and task.sent_count >= task.max_messages:
                    task.status = "completed"
                    task.stopped_at = utc_now_iso()
                    self.logger.success(
                        "task",
                        f"Task completed for '{task.thread_title}' ({task.sent_count}/{task.max_messages} verified messages sent).",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    self._emit_task(task)
                    return

                try:
                    result = self.instagram.send_group_message(
                        account_id=task.account_id,
                        thread_id=task.thread_id,
                        text=task.message_text,
                    )
                    consecutive_errors = 0
                    with self._lock:
                        task.sent_count += 1
                        task.last_message_id = result.message_id
                        task.last_sent_at = utc_now_iso()
                        task.last_error = ""
                    limit_text = "∞" if task.max_messages == 0 else str(task.max_messages)
                    self.logger.success(
                        "delivery",
                        f"Message delivered to '{task.thread_title}' (#{task.sent_count}/{limit_text}, msg ID: {result.message_id}).",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    self._emit_task(task)

                    if task.max_messages > 0 and task.sent_count >= task.max_messages:
                        task.status = "completed"
                        task.stopped_at = utc_now_iso()
                        self.logger.success(
                            "task",
                            f"Reached configured limit ({task.max_messages}) for '{task.thread_title}'. Task completed.",
                            account_username=task.account_username,
                            thread_id=task.thread_id,
                            thread_title=task.thread_title,
                            task_id=task.task_id,
                        )
                        self._emit_task(task)
                        return

                except InstagramServiceError as exc:
                    consecutive_errors += 1
                    with self._lock:
                        task.error_count += 1
                        task.last_error = exc.message
                    self.logger.error(
                        "delivery",
                        f"Send failed for '{task.thread_title}': {exc.message}",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    if exc.stop_task or consecutive_errors >= self._max_consecutive_errors:
                        reason = (
                            "stopped immediately due to API restriction/session error"
                            if exc.stop_task
                            else f"stopped after {consecutive_errors} consecutive errors"
                        )
                        with self._lock:
                            task.status = "failed"
                            task.stopped_at = utc_now_iso()
                        self.logger.warning(
                            "task",
                            f"Task for '{task.thread_title}' {reason}.",
                            account_username=task.account_username,
                            thread_id=task.thread_id,
                            thread_title=task.thread_title,
                            task_id=task.task_id,
                        )
                        self._emit_task(task)
                        return
                    self._emit_task(task)

                except Exception as exc:
                    consecutive_errors += 1
                    err_text = f"Unexpected worker error ({exc.__class__.__name__}): {exc}"
                    with self._lock:
                        task.error_count += 1
                        task.last_error = err_text
                    self.logger.error(
                        "task",
                        f"Task error for '{task.thread_title}': {err_text}",
                        account_username=task.account_username,
                        thread_id=task.thread_id,
                        thread_title=task.thread_title,
                        task_id=task.task_id,
                    )
                    if consecutive_errors >= self._max_consecutive_errors:
                        with self._lock:
                            task.status = "failed"
                            task.stopped_at = utc_now_iso()
                        self._emit_task(task)
                        return
                    self._emit_task(task)

                # Wait cleanly for interval or stop signal
                if task.stop_event.wait(timeout=task.interval_seconds):
                    break

            with self._lock:
                if task.status not in ("completed", "failed"):
                    task.status = "stopped"
                    task.stopped_at = utc_now_iso()
            self.logger.info(
                "task",
                f"Stopped task for '{task.thread_title}' ({task.sent_count} verified messages sent).",
                account_username=task.account_username,
                thread_id=task.thread_id,
                thread_title=task.thread_title,
                task_id=task.task_id,
            )
            self._emit_task(task)
        finally:
            with self._lock:
                if task.status in ("starting", "running", "stopping"):
                    task.status = "stopped"
                    task.stopped_at = utc_now_iso()

    def stop_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            if task.status in ("starting", "running"):
                task.status = "stopping"
                task.stop_event.set()
                self._emit_task(task)
            return task.to_dict()

    def stop_account_tasks(self, account_id: int) -> int:
        count = 0
        with self._lock:
            targets = [
                t
                for t in self._tasks.values()
                if t.account_id == account_id and t.status in ("starting", "running")
            ]
            for task in targets:
                task.status = "stopping"
                task.stop_event.set()
                count += 1
        for task in targets:
            self._emit_task(task)
        return count

    def stop_all(self, timeout: float = 5.0) -> int:
        with self._lock:
            active = [
                t
                for t in self._tasks.values()
                if t.status in ("starting", "running", "stopping")
            ]
            for task in active:
                task.status = "stopping"
                task.stop_event.set()
        for task in active:
            if task.thread and task.thread.is_alive():
                task.thread.join(timeout=timeout)
            with self._lock:
                if task.status == "stopping":
                    task.status = "stopped"
                    task.stopped_at = utc_now_iso()
            self._emit_task(task)
        return len(active)

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            return task.to_dict() if task else None

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            ordered = sorted(
                self._tasks.values(),
                key=lambda t: (
                    0 if t.status in ("starting", "running", "stopping") else 1,
                    t.started_at,
                ),
                reverse=False,
            )
            return [t.to_dict() for t in ordered]

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            tasks = list(self._tasks.values())
            running = sum(1 for t in tasks if t.status in ("starting", "running", "stopping"))
            completed = sum(1 for t in tasks if t.status == "completed")
            failed = sum(1 for t in tasks if t.status == "failed")
            stopped = sum(1 for t in tasks if t.status == "stopped")
            total_sent = sum(t.sent_count for t in tasks)
            total_errors = sum(t.error_count for t in tasks)
        return {
            "running_tasks": running,
            "completed_tasks": completed,
            "failed_tasks": failed,
            "stopped_tasks": stopped,
            "total_tasks": len(tasks),
            "total_sent": total_sent,
            "total_errors": total_errors,
        }
