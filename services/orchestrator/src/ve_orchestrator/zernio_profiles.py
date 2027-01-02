"""Owner-facing Zernio profile discovery, explicit creation, and destination binding.

All provider calls are read-only unless the owner explicitly asks to create a profile. The API
key is read only from the server vault through Z2 credentials; no environment variable is used.
Each function accepts an injected HTTPX transport so tests never reach Zernio.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from ve_orchestrator import credentials, publication
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.vault import Vault
from ve_orchestrator.zernio import (
    Account,
    ConnectionCheck,
    Profile,
    PublishingLimits,
    ZernioAdapter,
    ZernioAdapterError,
)
from ve_persistence import audit
from ve_shared.errors import VideoEnginesError

PROFILE_CREATE_KEY = "zernio.profile_create"
DEFAULT_PROFILE_NAME = "Video Engines"
RETRY_DELAY = timedelta(minutes=5)


def _global_required() -> None:
    if not publication.publishing_enabled():
        raise ZernioProfilesError(
            "Publishing is disabled here; Zernio provider calls are blocked",
            code="publication.disabled",
            http_status=409,
            details={"retry": False, "action": "Use an environment with publishing enabled"},
        )


class ZernioProfilesError(VideoEnginesError):
    """Structured, sanitized error from profile/check/binding operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        http_status: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details, http_status=http_status)


def _raise_adapter(exc: ZernioAdapterError, *, action: str) -> None:
    if exc.code == "zernio.payment_required":
        raise ZernioProfilesError(
            "Zernio requires a plan or billing change before this action can continue",
            code=exc.code,
            http_status=402,
            details={
                "action": "Verify plan, active connection count, and billing in the Zernio dashboard",  # noqa: E501
                "retry": False,
            },
        ) from None
    if exc.code in ("zernio.unauthorized", "zernio.forbidden"):
        raise ZernioProfilesError(
            "The stored Zernio API key cannot read the requested workspace",
            code=exc.code,
            http_status=403,
            details={
                "action": "Replace the Zernio API key in Settings with one allowed to read profiles and accounts",  # noqa: E501
                "action_name": action,
            },
        ) from None
    if exc.code in (
        "zernio.rate_limited",
        "zernio.timeout",
        "zernio.unavailable",
        "zernio.network_error",
    ):
        status = 429 if exc.code == "zernio.rate_limited" else 503
        raise ZernioProfilesError(
            "Zernio is temporarily unavailable; try again later",
            code=exc.code,
            http_status=status,
            details={
                "retryable": True,
                "retry_after_seconds": exc.retry_after,
                "action_name": action,
            },
        ) from None
    raise ZernioProfilesError(
        "Zernio rejected the request",
        code=exc.code,
        http_status=422,
        details={"action_name": action},
    ) from None


def _key(conn: Connection, vault: Vault | None) -> str | None:
    try:
        value = credentials.read_zernio_api_key(conn, vault)
    except Exception as exc:
        if isinstance(exc, VideoEnginesError):
            raise
        raise ZernioProfilesError(
            "The stored Zernio API key cannot be opened",
            code="credential.cannot_open",
            http_status=500,
        ) from None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _binding_row(conn: Connection, destination_id: str) -> Any:
    return conn.execute(
        text(
            "SELECT destination_id, brand_id, profile_id, account_id, connection_id "
            "FROM zernio_binding WHERE destination_id = :d"
        ),
        {"d": destination_id},
    ).one_or_none()


def _limit_state(
    account: Account, limits: PublishingLimits | None, limit_error: str | None
) -> ConnectionCheck:
    connection_problems: list[str] = []
    if account.platform != "tiktok":
        connection_problems.append("zernio.platform_mismatch")
    if account.status != "connected" or account.needs_reconnection or not account.is_enabled:
        connection_problems.append("zernio.account_disconnected")
    connection_valid = not connection_problems
    if not connection_valid:
        return ConnectionCheck(
            False,
            False,
            account.profile_id,
            account.id,
            problems=tuple(connection_problems),
            checked_at=datetime.now(UTC),
            next_check_at=datetime.now(UTC) + RETRY_DELAY,
        )
    send_problems: list[str] = []
    if account.platform_status == "restricted":
        send_problems.append("zernio.account_restricted")
    if not account.is_active:
        send_problems.append("zernio.account_inactive")
    if limit_error is not None:
        send_problems.append(limit_error)
    elif limits is not None:
        if not limits.can_post_more:
            send_problems.append("zernio.posting_limit_reached")
        if not limits.supports_public:
            send_problems.append("zernio.public_mode_unavailable")
    send_ready = not send_problems and limits is not None
    return ConnectionCheck(
        True,
        send_ready,
        account.profile_id,
        account.id,
        privacy_levels=tuple(
            option.value for option in (limits.privacy_levels if limits is not None else ())
        ),
        problems=tuple(send_problems),
        checked_at=datetime.now(UTC),
        next_check_at=None if send_ready else datetime.now(UTC) + RETRY_DELAY,
    )


def _account_payload(
    account: Account,
    limits: PublishingLimits | None,
    check: ConnectionCheck,
    limit_error: str | None,
) -> dict[str, Any]:
    return {
        "id": account.id,
        "profile_id": account.profile_id,
        "platform": account.platform,
        "username": account.username,
        "display_name": account.display_name,
        "status": account.status,
        "platform_status": account.platform_status,
        "is_enabled": account.is_enabled,
        "is_active": account.is_active,
        "needs_reconnection": account.needs_reconnection,
        "connection_valid": check.connection_valid,
        "send_ready": check.send_ready,
        "problems": list(check.problems),
        "privacy_levels": [
            {"value": option.value, "label": option.label}
            for option in (limits.privacy_levels if limits is not None else ())
        ],
        "supports_public": bool(limits.supports_public) if limits is not None else False,
        "can_post_more": bool(limits.can_post_more) if limits is not None else False,
        "max_video_duration_sec": limits.max_video_duration_sec if limits is not None else None,
        "limit_error": limit_error,
        "next_check_at": check.next_check_at.isoformat() if check.next_check_at else None,
    }


def _list_with_key(
    secret: str, transport: httpx.BaseTransport | None
) -> tuple[list[Profile], list[Account]]:
    adapter = ZernioAdapter(secret, transport=transport)
    try:
        profiles = adapter.list_profiles()
        accounts = adapter.list_accounts()
    except ZernioAdapterError as exc:
        _raise_adapter(exc, action="check")
        raise AssertionError("unreachable") from None
    finally:
        adapter.close()
    return profiles, accounts


def check_profiles(
    engine: Engine,
    vault: Vault | None,
    *,
    transport: httpx.BaseTransport | None = None,
    destination_id: str | None = None,
) -> dict[str, Any]:
    """Read-only profile/account check. Never creates a profile or connection."""
    _global_required()
    with engine.connect() as conn:
        secret = _key(conn, vault)
        binding = _binding_row(conn, destination_id) if destination_id else None
        bound_destination = None
        if destination_id:
            bound_destination = conn.execute(
                text("SELECT id, platform, brand_id FROM publishing_destination WHERE id = :d"),
                {"d": destination_id},
            ).one_or_none()
    if secret is None:
        return {
            "key_configured": False,
            "connection_valid": False,
            "send_ready": False,
            "problems": ["zernio.credential_missing"],
            "profiles": [],
            "accounts": [],
            "selection_required": False,
            "selection": {"profiles": [], "accounts": [], "action": None},
            "binding": None,
            "binding_valid": False,
            "binding_problems": [],
            "connection_cost": _connection_cost(False),
            "prepared_at": datetime.now(UTC).isoformat(),
        }
    adapter = ZernioAdapter(secret, transport=transport)
    try:
        try:
            profiles = adapter.list_profiles()
            accounts = adapter.list_accounts()
        except ZernioAdapterError as exc:
            _raise_adapter(exc, action="check")
            raise AssertionError("unreachable") from None
        account_payloads: list[dict[str, Any]] = []
        for account in accounts:
            if account.platform != "tiktok":
                continue
            limits: PublishingLimits | None = None
            limit_error: str | None = None
            try:
                limits = adapter.get_publishing_limits(account.id)
            except ZernioAdapterError as exc:
                if exc.code == "zernio.payment_required":
                    limit_error = exc.code
                elif exc.code in ("zernio.unauthorized", "zernio.forbidden"):
                    _raise_adapter(exc, action="check")
                else:
                    limit_error = exc.code
            base = _limit_state(account, limits, limit_error)
            problems = list(base.problems)
            valid = base.connection_valid and any(
                profile.id == account.profile_id for profile in profiles
            )
            if not valid and base.connection_valid:
                problems.append("zernio.profile_not_found")
            check = ConnectionCheck(
                valid,
                base.send_ready and valid,
                account.profile_id,
                account.id,
                privacy_levels=base.privacy_levels,
                problems=tuple(problems),
                checked_at=base.checked_at,
                next_check_at=base.next_check_at,
            )
            account_payloads.append(_account_payload(account, limits, check, limit_error))
    finally:
        adapter.close()
    profile_by_id = {profile.id: profile for profile in profiles}
    relevant_profile_ids = {account.profile_id for account in accounts}
    profile_payloads = [
        {
            "id": profile.id,
            "name": profile.name,
            "timezone": profile.timezone,
            "accounts": [
                item["id"] for item in account_payloads if item["profile_id"] == profile.id
            ],
        }
        for profile in profiles
    ]
    tiktok_profiles = [p for p in profile_payloads if p["id"] in relevant_profile_ids]
    ambiguous = len(profile_payloads) > 1 or len(account_payloads) > 1
    if not tiktok_profiles and len(profile_payloads) > 0:
        # No account yet: still let the owner choose one of the workspace profiles.
        ambiguous = len(profile_payloads) > 1
    binding_payload: dict[str, Any] | None = None
    binding_valid = False
    binding_problems: list[str] = []
    if binding is not None:
        binding_payload = {
            "destination_id": binding.destination_id,
            "brand_id": binding.brand_id,
            "profile_id": binding.profile_id,
            "account_id": binding.account_id,
            "connection_id": binding.connection_id,
        }
        if bound_destination is None:
            binding_problems.append("destination.not_found")
        elif bound_destination.platform != "tiktok":
            binding_problems.append("zernio.destination_not_tiktok")
        elif bound_destination.brand_id != binding.brand_id:
            binding_problems.append("zernio.binding_brand_mismatch")
        if binding.profile_id not in profile_by_id:
            binding_problems.append("zernio.profile_not_found")
        matching = [
            account
            for account in account_payloads
            if account["id"] == binding.account_id and account["profile_id"] == binding.profile_id
        ]
        if len(matching) != 1:
            binding_problems.append("zernio.account_not_found")
        else:
            matched_account = matching[0]
            if not matched_account["connection_valid"]:
                binding_problems.extend(
                    p for p in matched_account["problems"] if p not in binding_problems
                )
            binding_valid = not binding_problems
    selected = None
    if binding_payload is not None and binding_valid:
        matches = [
            a
            for a in account_payloads
            if a["id"] == binding_payload["account_id"]
            and a["profile_id"] == binding_payload["profile_id"]
        ]
        selected = matches[0] if matches else None
    else:
        ready = [a for a in account_payloads if a["connection_valid"]]
        if not ambiguous and len(ready) == 1:
            selected = ready[0]
    selection_required = bool(ambiguous and not (binding_payload is not None and binding_valid))
    payment_required = any(
        a.get("limit_error") == "zernio.payment_required" for a in account_payloads
    )
    return {
        "key_configured": True,
        "connection_valid": bool(selected and selected["connection_valid"]),
        "send_ready": bool(selected and selected["send_ready"]),
        "problems": list(selected["problems"])
        if selected
        else (
            ["zernio.selection_required"] if selection_required else ["zernio.account_not_found"]
        ),
        "profiles": profile_payloads,
        "accounts": account_payloads,
        "selection_required": selection_required,
        "selection": {
            "profiles": [
                {"id": p["id"], "name": p["name"], "timezone": p["timezone"]}
                for p in (tiktok_profiles or profile_payloads)
            ],
            "accounts": [
                {
                    "id": a["id"],
                    "profile_id": a["profile_id"],
                    "username": a["username"],
                    "display_name": a["display_name"],
                    "connection_valid": a["connection_valid"],
                    "send_ready": a["send_ready"],
                }
                for a in account_payloads
            ],
            "action": "Choose a profile and account explicitly; none was selected automatically"
            if selection_required
            else None,
        },
        "binding": binding_payload,
        "binding_valid": binding_valid,
        "binding_problems": binding_problems,
        "connection_cost": _connection_cost(payment_required),
        "prepared_at": datetime.now(UTC).isoformat(),
    }


def _connection_cost(payment_required: bool) -> dict[str, Any]:
    return {
        "verified": False,
        "requires_owner_verification": True,
        "payment_required": payment_required,
        "action": (
            "Verify active connection count, plan, and billing in the Zernio dashboard before "
            "connecting another TikTok account; this API does not expose team billing totals."
        ),
    }


def _state(conn: Connection) -> dict[str, Any] | None:
    row = conn.execute(
        text("SELECT value FROM app_setting WHERE key = :k"), {"k": PROFILE_CREATE_KEY}
    ).one_or_none()
    if row is None:
        return None
    value = row.value
    return value if isinstance(value, dict) else None


def _write_state(conn: Connection, value: dict[str, Any], actor_id: str) -> None:
    conn.execute(
        text(
            "INSERT INTO app_setting (key, value, updated_by) VALUES (:k, CAST(:v AS jsonb), :a) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
            "updated_at = now(), updated_by = EXCLUDED.updated_by"
        ),
        {"k": PROFILE_CREATE_KEY, "v": _json(value), "a": actor_id},
    )


def _json(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, sort_keys=True)


def _lock(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_lock(hashtext('zernio.profile_create'))"))


def _unlock(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_unlock(hashtext('zernio.profile_create'))"))


def create_profile(
    engine: Engine,
    vault: Vault | None,
    *,
    name: str = DEFAULT_PROFILE_NAME,
    transport: httpx.BaseTransport | None = None,
    actor: audit.Actor | None = None,
) -> dict[str, Any]:
    """Explicit owner action: reuse a completed request or create at most one profile."""
    _global_required()
    clean = name.strip() or DEFAULT_PROFILE_NAME
    with engine.connect() as lock_conn:
        _lock(lock_conn)
        try:
            with engine.connect() as conn:
                secret = _key(conn, vault)
            if secret is None:
                raise ZernioProfilesError(
                    "Save a Zernio API key before creating a profile",
                    code="zernio.credential_missing",
                    http_status=409,
                    details={"action": "Save the API key in Settings"},
                )
            with engine.connect() as conn:
                state = _state(conn)
            adapter = ZernioAdapter(secret, transport=transport)
            try:
                if (
                    state is not None
                    and state.get("status") == "completed"
                    and state.get("profile_id")
                ):
                    if state.get("name") != clean:
                        raise ConflictError(
                            "A Zernio profile was already created for another name; select it instead",  # noqa: E501
                            code="zernio.profile_already_created",
                            details={
                                "profile_id": state["profile_id"],
                                "created_name": state.get("name"),
                                "requested_name": clean,
                            },
                        )
                    try:
                        profiles = adapter.list_profiles()
                    except ZernioAdapterError as exc:
                        _raise_adapter(exc, action="profiles.create")
                        raise AssertionError("unreachable") from None
                    found = next(
                        (profile for profile in profiles if profile.id == state["profile_id"]), None
                    )
                    if found is None:
                        raise ConflictError(
                            "The previously created Zernio profile is not visible in this workspace; "  # noqa: E501
                            "check the API key and workspace before creating another profile",
                            code="zernio.profile_not_in_workspace",
                            details={
                                "profile_id": state["profile_id"],
                                "idempotency_key": state.get("key"),
                            },
                        )
                    return {
                        "created": False,
                        "reused": True,
                        "profile": _profile_payload(found),
                        "idempotency_key": state.get("key"),
                        "request_state": "completed",
                    }
                if state is not None and state.get("status") == "pending":
                    if state.get("name") != clean:
                        raise ConflictError(
                            "A profile creation request is already pending for another name",
                            code="zernio.profile_create_pending",
                            details={
                                "pending_name": state.get("name"),
                                "idempotency_key": state.get("key"),
                            },
                        )
                    key = str(state.get("key"))
                    pending_profile_id = state.get("profile_id")
                    if pending_profile_id:
                        # A previous call got an ID but could not verify it by listing. Reconcile
                        # that ID now without sending another create request.
                        try:
                            profiles = adapter.list_profiles()
                        except ZernioAdapterError as exc:
                            _raise_adapter(exc, action="profiles.create")
                            raise AssertionError("unreachable") from None
                        reconciled = next((p for p in profiles if p.id == pending_profile_id), None)
                        if reconciled is not None:
                            with engine.begin() as conn:
                                _write_state(
                                    conn,
                                    {
                                        "key": key,
                                        "name": clean,
                                        "status": "completed",
                                        "profile_id": reconciled.id,
                                        "updated_at": datetime.now(UTC).isoformat(),
                                    },
                                    actor.id if actor else "system",
                                )
                                if actor is not None:
                                    audit.record(
                                        conn,
                                        actor=actor,
                                        action="zernio.profile.reconciled",
                                        entity_type="zernio_profile",
                                        entity_id=reconciled.id,
                                        after={"name": clean, "idempotency_key": key},
                                    )
                            return {
                                "created": False,
                                "reused": True,
                                "profile": _profile_payload(reconciled),
                                "idempotency_key": key,
                                "request_state": "completed",
                            }
                else:
                    # Recheck the workspace before writing the pending request.
                    try:
                        adapter.list_profiles()
                    except ZernioAdapterError as exc:
                        _raise_adapter(exc, action="profiles.create")
                        raise AssertionError("unreachable") from None
                    key = str(uuid.uuid4())
                    pending = {
                        "key": key,
                        "name": clean,
                        "status": "pending",
                        "profile_id": None,
                        "created_at": datetime.now(UTC).isoformat(),
                    }
                    with engine.begin() as conn:
                        _write_state(conn, pending, actor.id if actor else "system")
                        if actor is not None:
                            audit.record(
                                conn,
                                actor=actor,
                                action="zernio.profile.creating",
                                entity_type="zernio_profile",
                                entity_id=clean,
                                after={"idempotency_key": key},
                            )
                try:
                    created = adapter.create_profile(clean, idempotency_key=key)
                except ZernioAdapterError as exc:
                    if exc.status == 409 or exc.code == "zernio.conflict":
                        # The same idempotency key already created it: reconcile by stored ID.
                        try:
                            profiles = adapter.list_profiles()
                        except ZernioAdapterError as listing:
                            _raise_adapter(listing, action="profiles.create")
                            raise AssertionError("unreachable") from None
                        found = None
                        if state and state.get("profile_id"):
                            found = next((p for p in profiles if p.id == state["profile_id"]), None)
                        if found is not None:
                            created = found
                        else:
                            _raise_adapter(exc, action="profiles.create")
                    else:
                        _raise_adapter(exc, action="profiles.create")
                # Verify the returned identity is reachable from a full paginated listing.
                try:
                    profiles = adapter.list_profiles()
                except ZernioAdapterError as exc:
                    _raise_adapter(exc, action="profiles.create")
                    raise AssertionError("unreachable") from None
                verified = next((p for p in profiles if p.id == created.id), None)
                if verified is None:
                    # Keep the key pending so another explicit click retries/reconciles the same ID.
                    with engine.begin() as conn:
                        still_pending = {
                            "key": key,
                            "name": clean,
                            "status": "pending",
                            "profile_id": created.id,
                            "updated_at": datetime.now(UTC).isoformat(),
                        }
                        _write_state(conn, still_pending, actor.id if actor else "system")
                    raise ConflictError(
                        "Zernio returned a profile that is not yet in the workspace listing; retry "
                        "with the stored idempotency key to reconcile",
                        code="zernio.profile_unverified",
                        details={"idempotency_key": key, "profile_id": created.id},
                    )
                with engine.begin() as conn:
                    completed = {
                        "key": key,
                        "name": clean,
                        "status": "completed",
                        "profile_id": created.id,
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                    _write_state(conn, completed, actor.id if actor else "system")
                    if actor is not None:
                        audit.record(
                            conn,
                            actor=actor,
                            action="zernio.profile.created",
                            entity_type="zernio_profile",
                            entity_id=created.id,
                            after={"name": created.name, "idempotency_key": key, "verified": True},
                        )
                return {
                    "created": True,
                    "reused": False,
                    "profile": _profile_payload(verified),
                    "idempotency_key": key,
                    "request_state": "completed",
                }
            finally:
                adapter.close()
        finally:
            _unlock(lock_conn)


def _profile_payload(profile: Profile) -> dict[str, Any]:
    return {"id": profile.id, "name": profile.name, "timezone": profile.timezone}


def save_binding(
    engine: Engine,
    vault: Vault | None,
    destination_id: str,
    *,
    profile_id: str,
    account_id: str,
    transport: httpx.BaseTransport | None = None,
    actor: audit.Actor | None = None,
) -> dict[str, Any]:
    """Verify the selected profile/account and only then upsert the destination binding."""
    _global_required()
    with engine.connect() as conn:
        destination = conn.execute(
            text("SELECT id, platform, brand_id FROM publishing_destination WHERE id = :d"),
            {"d": destination_id},
        ).one_or_none()
        old = _binding_row(conn, destination_id)
        secret = _key(conn, vault)
    if destination is None:
        raise NotFoundError("No publishing destination with this ID", code="destination.not_found")
    if destination.platform != "tiktok":
        raise UnprocessableError(
            "Zernio binding is only available for TikTok destinations",
            code="zernio.destination_not_tiktok",
            details={"destination": destination_id, "platform": destination.platform},
        )
    if secret is None:
        raise ZernioProfilesError(
            "Save a Zernio API key before binding an account",
            code="zernio.credential_missing",
            http_status=409,
            details={"action": "Save the API key in Settings"},
        )
    profiles, accounts = _list_with_key(secret, transport)
    profile_matches = [profile for profile in profiles if profile.id == profile_id]
    account_matches = [account for account in accounts if account.id == account_id]
    if len(profile_matches) != 1:
        raise ZernioProfilesError(
            "The selected Zernio profile is not available in this workspace",
            code="zernio.profile_not_found",
            http_status=422,
            details={"profile_id": profile_id},
        )
    if len(account_matches) != 1:
        raise ZernioProfilesError(
            "The selected TikTok account is ambiguous or not available in this workspace",
            code="zernio.account_not_found",
            http_status=422,
            details={"account_id": account_id},
        )
    account = account_matches[0]
    if account.platform != "tiktok" or account.profile_id != profile_id:
        raise ZernioProfilesError(
            "The selected TikTok account does not belong to the selected profile",
            code="zernio.account_profile_mismatch",
            http_status=422,
            details={"profile_id": profile_id, "account_id": account_id},
        )
    if account.status != "connected" or account.needs_reconnection or not account.is_enabled:
        raise ZernioProfilesError(
            "The selected TikTok account is not connected",
            code="zernio.account_disconnected",
            http_status=422,
            details={"account_id": account_id, "status": account.status},
        )
    try:
        with engine.begin() as conn:
            # A disabled destination (for example the old name of a renamed account) never
            # blocks the account: its binding moves to the destination being saved.
            released = conn.execute(
                text(
                    "DELETE FROM zernio_binding b USING publishing_destination d "
                    "WHERE d.id = b.destination_id AND NOT d.enabled "
                    "AND b.destination_id <> :d AND b.profile_id = :p AND b.account_id = :a "
                    "RETURNING b.destination_id"
                ),
                {"d": destination_id, "p": profile_id, "a": account_id},
            ).all()
            if actor is not None:
                for row in released:
                    audit.record(
                        conn,
                        actor=actor,
                        action="zernio.binding.released",
                        entity_type="zernio_binding",
                        entity_id=row.destination_id,
                        before={"profile_id": profile_id, "account_id": account_id},
                        after=None,
                    )
            conn.execute(
                text(
                    "INSERT INTO zernio_binding "
                    "(destination_id, brand_id, profile_id, account_id, connection_id) "
                    "VALUES (:d, :b, :p, :a, NULL) "
                    "ON CONFLICT (destination_id) DO UPDATE SET "
                    "brand_id = EXCLUDED.brand_id, profile_id = EXCLUDED.profile_id, "
                    "account_id = EXCLUDED.account_id, connection_id = EXCLUDED.connection_id, "
                    "updated_at = now()"
                ),
                {
                    "d": destination_id,
                    "b": destination.brand_id,
                    "p": profile_id,
                    "a": account_id,
                },
            )
            if actor is not None:
                audit.record(
                    conn,
                    actor=actor,
                    action="zernio.binding.saved",
                    entity_type="zernio_binding",
                    entity_id=destination_id,
                    before=_binding_payload(old),
                    after={
                        "brand_id": destination.brand_id,
                        "profile_id": profile_id,
                        "account_id": account_id,
                    },
                )
    except IntegrityError:
        raise ConflictError(
            "This Zernio profile/account is already bound to another destination",
            code="zernio.binding_already_used",
        ) from None
    return {
        "destination_id": destination_id,
        "brand_id": destination.brand_id,
        "profile_id": profile_id,
        "account_id": account_id,
        "profile": _profile_payload(profile_matches[0]),
        "account": {
            "id": account.id,
            "username": account.username,
            "display_name": account.display_name,
            "status": account.status,
        },
        "binding_changed": old is None
        or (old.profile_id, old.account_id) != (profile_id, account_id),
    }


def _binding_payload(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "brand_id": row.brand_id,
        "profile_id": row.profile_id,
        "account_id": row.account_id,
        "connection_id": row.connection_id,
    }


def status(
    engine: Engine, vault: Vault | None, *, destination_id: str | None = None
) -> dict[str, Any]:
    """Local status only: no provider call, never exposes the API key, never enables sending."""
    with engine.connect() as conn:
        key_state = credentials.zernio_key_status(conn)
        if destination_id:
            rows = conn.execute(
                text(
                    "SELECT destination_id, brand_id, profile_id, account_id, connection_id "
                    "FROM zernio_binding WHERE destination_id = :d"
                ),
                {"d": destination_id},
            ).all()
        else:
            rows = conn.execute(
                text(
                    "SELECT destination_id, brand_id, profile_id, account_id, connection_id "
                    "FROM zernio_binding ORDER BY destination_id"
                )
            ).all()
    return {
        "key": {
            "configured": bool(key_state["configured"]),
            "updated_at": key_state["updated_at"],
        },
        "bindings": [
            {
                "destination_id": row.destination_id,
                "brand_id": row.brand_id,
                "profile_id": row.profile_id,
                "account_id": row.account_id,
                "connection_id": row.connection_id,
            }
            for row in rows
        ],
        "native_enabled": False,
        "connection_cost": _connection_cost(False),
        "delivery_controls": {
            "read_only_check": True,
            "profile_creation": "explicit_owner_action_only",
            "send_activation": "follows_global_publishing_setting",
        },
    }
