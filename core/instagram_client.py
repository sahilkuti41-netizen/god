"""Instagrapi Mobile API wrapper with strict error classification and no bypass logic."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from instagrapi import Client
from instagrapi import exceptions as ig_exceptions

from core.logger import LiveLogger
from core.storage import Storage
from core.validators import (
    extract_user_id_from_session,
    normalize_session_id,
    redact_secrets,
    validate_session_id_format,
)


class InstagramServiceError(Exception):
    """Structured error emitted by InstagramService."""

    def __init__(
        self,
        message: str,
        code: str = "instagram_error",
        *,
        stop_task: bool = False,
        account_status: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.stop_task = stop_task
        self.account_status = account_status


@dataclass
class SendResult:
    """Verified message delivery confirmation from Instagram."""

    message_id: str
    thread_id: str
    timestamp: str


def classify_instagram_error(
    exc: Exception, session_id: str = ""
) -> InstagramServiceError:
    """Translate Instagrapi exceptions into clear, actionable user-facing errors."""
    raw = redact_secrets(str(exc), (session_id,) if session_id else ())

    if isinstance(
        exc,
        (
            ig_exceptions.LoginRequired,
            ig_exceptions.ClientLoginRequired,
            ig_exceptions.ClientUnauthorizedError,
            ig_exceptions.BadCredentials,
            ig_exceptions.BadPassword,
        ),
    ):
        return InstagramServiceError(
            "Session expired or invalid. Please obtain a fresh session ID from Instagram and reconnect the account.",
            code="session_expired",
            stop_task=True,
            account_status="expired",
        )

    if isinstance(
        exc,
        (
            ig_exceptions.ChallengeRequired,
            ig_exceptions.ChallengeError,
            ig_exceptions.ChallengeRedirection,
            ig_exceptions.ChallengeSelfieCaptcha,
            ig_exceptions.CaptchaChallengeRequired,
            ig_exceptions.RecaptchaChallengeForm,
            ig_exceptions.AccountContactPointRequired,
            ig_exceptions.SelectContactPointRecoveryForm,
            ig_exceptions.LegacyForceSetNewPasswordForm,
            ig_exceptions.TwoFactorRequired,
        ),
    ):
        return InstagramServiceError(
            "Instagram requires security verification (e.g., email, phone, or 2FA check). "
            "Open the official Instagram app, secure and verify your email/account, then reconnect with a fresh session ID.",
            code="challenge_required",
            stop_task=True,
            account_status="challenge_required",
        )

    if isinstance(exc, ig_exceptions.AccountSuspended):
        return InstagramServiceError(
            "This Instagram account is suspended or disabled. Task stopped.",
            code="account_suspended",
            stop_task=True,
            account_status="suspended",
        )

    if isinstance(
        exc,
        (
            ig_exceptions.FeedbackRequired,
            ig_exceptions.RateLimitError,
            ig_exceptions.PleaseWaitFewMinutes,
            ig_exceptions.ClientThrottledError,
            ig_exceptions.SentryBlock,
            ig_exceptions.DirectMessageRequestsDisabled,
            ig_exceptions.ProxyAddressIsBlocked,
        ),
    ):
        return InstagramServiceError(
            f"Instagram returned a restriction or rate limit ({exc.__class__.__name__}). "
            "Task stopped immediately to respect Instagram limits.",
            code="restricted",
            stop_task=True,
            account_status="restricted",
        )

    if isinstance(
        exc, (ig_exceptions.DirectThreadNotFound, ig_exceptions.NotFoundError)
    ):
        return InstagramServiceError(
            "Selected Instagram group thread was not found or is no longer accessible.",
            code="thread_not_found",
            stop_task=True,
        )

    if isinstance(
        exc,
        (
            ig_exceptions.ClientConnectionError,
            ig_exceptions.ClientRequestTimeout,
            ig_exceptions.ClientIncompleteReadError,
            ConnectionError,
            TimeoutError,
        ),
    ):
        detail = f": {raw}" if raw else ""
        return InstagramServiceError(
            f"Network error while communicating with Instagram{detail}",
            code="network_error",
            stop_task=False,
        )

    if isinstance(exc, AssertionError):
        return InstagramServiceError(
            f"Invalid session or request parameters: {raw}",
            code="invalid_input",
            stop_task=True,
        )

    if isinstance(exc, ig_exceptions.ClientError):
        lower = raw.lower()
        if "login_required" in lower or "unauthorized" in lower:
            return InstagramServiceError(
                "Session expired or invalid. Please reconnect with a fresh session ID.",
                code="session_expired",
                stop_task=True,
                account_status="expired",
            )
        if "challenge" in lower or "checkpoint" in lower or "email" in lower:
            return InstagramServiceError(
                "Instagram requested account/email verification. Resolve it in the official Instagram app before reconnecting.",
                code="challenge_required",
                stop_task=True,
                account_status="challenge_required",
            )
        if "spam" in lower or "feedback_required" in lower or "rate" in lower or "wait a few minutes" in lower:
            return InstagramServiceError(
                "Instagram returned a rate limit or action restriction. Task stopped immediately.",
                code="restricted",
                stop_task=True,
                account_status="restricted",
            )
        return InstagramServiceError(
            f"Instagram API error ({exc.__class__.__name__}): {raw or 'Unknown client error.'}",
            code="client_error",
            stop_task=False,
        )

    return InstagramServiceError(
        f"Unexpected error ({exc.__class__.__name__}): {raw or 'No details provided.'}",
        code="unexpected_error",
        stop_task=False,
    )


class InstagramService:
    """Manages authenticated Instagrapi Mobile API clients per stored account."""

    def __init__(
        self,
        storage: Storage,
        logger: LiveLogger,
        request_timeout: int = 30,
    ) -> None:
        self.storage = storage
        self.logger = logger
        self.request_timeout = request_timeout
        self._clients: Dict[int, Client] = {}
        self._account_locks: Dict[int, threading.RLock] = {}
        self._registry_lock = threading.Lock()

    def _get_lock(self, account_id: int) -> threading.RLock:
        with self._registry_lock:
            if account_id not in self._account_locks:
                self._account_locks[account_id] = threading.RLock()
            return self._account_locks[account_id]

    def _build_client(self, saved_settings: Optional[Dict[str, Any]] = None) -> Client:
        client = Client()
        client.request_timeout = self.request_timeout
        if saved_settings and isinstance(saved_settings, dict):
            try:
                client.set_settings(saved_settings)
            except Exception:
                # Start from a clean default client settings object if old settings are incompatible.
                pass
        return client

    def _extract_profile(self, client: Client, fallback_user_id: str) -> Tuple[str, str, str]:
        """Return (ig_user_id, username, full_name) from the authenticated mobile client."""
        try:
            acct = client.account_info()
            ig_user_id = str(getattr(acct, "pk", "") or fallback_user_id)
            username = str(getattr(acct, "username", "") or getattr(client, "username", "")).strip()
            full_name = str(getattr(acct, "full_name", "") or "").strip()
            if username:
                return ig_user_id, username, full_name
        except ig_exceptions.ClientError:
            raise
        except Exception:
            pass

        user_id = str(getattr(client, "user_id", "") or fallback_user_id)
        if getattr(client, "username", None):
            return user_id, str(client.username), ""

        info = client.user_info_v1(user_id)
        return str(info.pk), str(info.username), str(getattr(info, "full_name", "") or "")

    def validate_and_add_session(
        self, raw_session_id: str, make_active: bool = True
    ) -> Dict[str, Any]:
        """Validate a Session ID against Instagram Mobile API before storing it."""
        session_id = normalize_session_id(raw_session_id)
        is_valid, err_msg = validate_session_id_format(session_id)
        if not is_valid:
            self.logger.warning("auth", f"Session validation failed: {err_msg}")
            raise InstagramServiceError(err_msg, code="invalid_format")

        fallback_uid = extract_user_id_from_session(session_id)
        client = self._build_client()
        try:
            logged_in = client.login_by_sessionid(session_id)
            if not logged_in:
                raise InstagramServiceError(
                    "Instagram did not confirm login for this session ID.",
                    code="session_invalid",
                )
            ig_user_id, username, full_name = self._extract_profile(client, fallback_uid)
            if not username:
                raise InstagramServiceError(
                    "Session login succeeded, but account username could not be verified.",
                    code="profile_unavailable",
                )
            settings_snapshot = client.get_settings()
        except InstagramServiceError:
            raise
        except Exception as exc:
            classified = classify_instagram_error(exc, session_id=session_id)
            self.logger.error(
                "auth",
                f"Account validation failed: {classified.message}",
                extra_secrets=[session_id],
            )
            raise classified from exc

        account = self.storage.upsert_account(
            ig_user_id=ig_user_id,
            username=username,
            full_name=full_name,
            session_id=session_id,
            client_settings=settings_snapshot,
            status="connected",
            make_active=make_active,
        )
        with self._get_lock(account["id"]):
            self._clients[account["id"]] = client

        self.logger.success(
            "auth",
            f"Connected Instagram account @{username} (verified via Instagrapi Mobile API).",
            account_username=username,
        )
        return account

    def _get_authenticated_client(self, account_id: int) -> Tuple[Client, Dict[str, Any]]:
        creds = self.storage.get_account_credentials(account_id)
        if not creds:
            raise InstagramServiceError(
                "Account not found.", code="account_not_found", stop_task=True
            )

        session_id = creds["session_id"]
        with self._get_lock(account_id):
            client = self._clients.get(account_id)
            if client is not None and getattr(client, "user_id", None):
                return client, creds

            client = self._build_client(creds.get("client_settings"))
            try:
                logged_in = client.login_by_sessionid(session_id)
                if not logged_in:
                    raise InstagramServiceError(
                        "Stored session is no longer valid. Please reconnect this account.",
                        code="session_expired",
                        stop_task=True,
                        account_status="expired",
                    )
                self._clients[account_id] = client
                self.storage.update_account_status(
                    account_id, "connected", "", client.get_settings()
                )
                return client, creds
            except InstagramServiceError as exc:
                if exc.account_status:
                    self.storage.update_account_status(
                        account_id, exc.account_status, exc.message
                    )
                raise
            except Exception as exc:
                classified = classify_instagram_error(exc, session_id=session_id)
                if classified.account_status:
                    self.storage.update_account_status(
                        account_id, classified.account_status, classified.message
                    )
                raise classified from exc

    def verify_account(self, account_id: int) -> Dict[str, Any]:
        """Re-verify an existing stored account's session against Instagram."""
        account = self.storage.get_account(account_id)
        if not account:
            raise InstagramServiceError("Account not found.", code="account_not_found")

        creds = self.storage.get_account_credentials(account_id)
        if not creds:
            raise InstagramServiceError("Account credentials unavailable.", code="account_not_found")

        session_id = creds["session_id"]
        with self._get_lock(account_id):
            # Force a fresh check
            self._clients.pop(account_id, None)
            client = self._build_client(creds.get("client_settings"))
            try:
                logged_in = client.login_by_sessionid(session_id)
                if not logged_in:
                    raise InstagramServiceError(
                        "Session expired or invalid.",
                        code="session_expired",
                        stop_task=True,
                        account_status="expired",
                    )
                ig_user_id, username, full_name = self._extract_profile(
                    client, creds["ig_user_id"]
                )
                self._clients[account_id] = client
                updated = self.storage.upsert_account(
                    ig_user_id=ig_user_id,
                    username=username,
                    full_name=full_name,
                    session_id=session_id,
                    client_settings=client.get_settings(),
                    status="connected",
                    make_active=bool(account["is_active"]),
                )
                self.logger.success(
                    "auth",
                    f"Session verified for @{username}.",
                    account_username=username,
                )
                return updated
            except InstagramServiceError as exc:
                self.storage.update_account_status(
                    account_id, exc.account_status or "error", exc.message
                )
                self.logger.error(
                    "auth",
                    f"Session check failed for @{account['username']}: {exc.message}",
                    account_username=account["username"],
                    extra_secrets=[session_id],
                )
                raise
            except Exception as exc:
                classified = classify_instagram_error(exc, session_id=session_id)
                self.storage.update_account_status(
                    account_id, classified.account_status or "error", classified.message
                )
                self.logger.error(
                    "auth",
                    f"Session check failed for @{account['username']}: {classified.message}",
                    account_username=account["username"],
                    extra_secrets=[session_id],
                )
                raise classified from exc

    def drop_cached_client(self, account_id: int) -> None:
        with self._registry_lock:
            self._clients.pop(account_id, None)
            self._account_locks.pop(account_id, None)

    def fetch_groups(
        self,
        account_id: int,
        amount: int = 50,
        include_all_threads: bool = False,
    ) -> List[Dict[str, Any]]:
        """Fetch Instagram Direct group conversations for the given account."""
        client, creds = self._get_authenticated_client(account_id)
        session_id = creds["session_id"]
        username = creds["username"]
        groups: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        with self._get_lock(account_id):
            try:
                # Query primary threads (and general if available) without failing if one box is empty.
                threads = list(client.direct_threads(amount=amount))
                try:
                    general_threads = client.direct_threads(amount=amount, box="general")
                    threads.extend(general_threads)
                except Exception:
                    pass
            except Exception as exc:
                classified = classify_instagram_error(exc, session_id=session_id)
                if classified.account_status:
                    self.storage.update_account_status(
                        account_id, classified.account_status, classified.message
                    )
                    self.drop_cached_client(account_id)
                self.logger.error(
                    "groups",
                    f"Failed to fetch groups for @{username}: {classified.message}",
                    account_username=username,
                    extra_secrets=[session_id],
                )
                raise classified from exc

        for thread in threads:
            thread_id = str(getattr(thread, "id", "") or getattr(thread, "pk", "")).strip()
            if not thread_id or thread_id in seen_ids:
                continue
            users = getattr(thread, "users", None) or []
            is_group = bool(
                getattr(thread, "is_group", False)
                or getattr(thread, "thread_type", "") == "group"
                or len(users) > 1
            )
            if not include_all_threads and not is_group:
                continue
            seen_ids.add(thread_id)

            raw_title = (getattr(thread, "thread_title", None) or "").strip()
            if not raw_title:
                member_names = [
                    getattr(u, "username", "") for u in users[:4] if getattr(u, "username", "")
                ]
                raw_title = (
                    ", ".join(member_names)
                    if member_names
                    else f"Group {thread_id[-6:]}"
                )

            last_activity = getattr(thread, "last_activity_at", None)
            groups.append(
                {
                    "id": thread_id,
                    "pk": str(getattr(thread, "pk", thread_id)),
                    "name": raw_title,
                    "is_group": is_group,
                    "member_count": len(users) + 1,  # include authenticated account
                    "thread_type": getattr(thread, "thread_type", "group" if is_group else "private"),
                    "last_activity_at": last_activity.isoformat() if last_activity else "",
                }
            )

        self.logger.info(
            "groups",
            f"Fetched {len(groups)} {'conversation(s)' if include_all_threads else 'group conversation(s)'} for @{username}.",
            account_username=username,
        )
        return groups

    def send_group_message(
        self, account_id: int, thread_id: str, text: str
    ) -> SendResult:
        """Send a text message to a group thread and confirm API delivery."""
        client, creds = self._get_authenticated_client(account_id)
        session_id = creds["session_id"]

        with self._get_lock(account_id):
            try:
                sent_msg = client.direct_send(
                    text=text,
                    thread_ids=[int(thread_id)],
                    send_attribute="inbox",
                )
            except Exception as exc:
                classified = classify_instagram_error(exc, session_id=session_id)
                if classified.account_status:
                    self.storage.update_account_status(
                        account_id, classified.account_status, classified.message
                    )
                    self.drop_cached_client(account_id)
                raise classified from exc

        msg_id = str(getattr(sent_msg, "id", "") or "").strip() if sent_msg else ""
        if not msg_id:
            raise InstagramServiceError(
                "Instagram did not return a confirmed message ID; delivery could not be verified.",
                code="unconfirmed_delivery",
                stop_task=False,
            )

        timestamp = getattr(sent_msg, "timestamp", None)
        return SendResult(
            message_id=msg_id,
            thread_id=str(thread_id),
            timestamp=timestamp.isoformat() if timestamp else "",
        )

    def update_group_title(
        self, account_id: int, thread_id: str, new_title: str
    ) -> bool:
        """Rename an Instagram Direct group thread via the Mobile API."""
        client, creds = self._get_authenticated_client(account_id)
        session_id = creds["session_id"]

        with self._get_lock(account_id):
            try:
                ok = client.direct_thread_update_title(
                    thread_id=int(thread_id),
                    title=new_title,
                )
            except Exception as exc:
                classified = classify_instagram_error(exc, session_id=session_id)
                if classified.account_status:
                    self.storage.update_account_status(
                        account_id, classified.account_status, classified.message
                    )
                    self.drop_cached_client(account_id)
                raise classified from exc

        if not ok:
            raise InstagramServiceError(
                "Instagram did not confirm the group name change.",
                code="unconfirmed_rename",
                stop_task=False,
            )
        return True
