# app/socket_manager.py

import asyncio
import json
import math
import os
import threading
import time
import uuid
from types import MappingProxyType
from typing import NamedTuple, Optional

import redis as _redis_sync  # sync client for the heartbeat watchdog thread
import socketio
import structlog
from fastapi import HTTPException
from sqlalchemy import select

from . import models, security
from .core.constants import UNIT_STAFF_ROLES, UserRole
from .config import settings
from .core.client_ip import SOCKET_UNTRUSTED_BUCKET, ProxyProof, get_socket_client_ip
from .database import (
    REDIS_UNAVAILABLE_EXCEPTIONS,
    AsyncSessionLocal,
    RedisUnavailableError,
    is_redis_operational_refusal,
    redis_client,
    redis_exists_or_raise,
    redis_get_or_raise,
    safe_redis_get,
)
from .utils.token_logging import token_fingerprint
from .core.password_change import (
    password_change_required,
    password_change_required_sql,
)
# NOTE: user_service import moved inside function to avoid circular import
from .socket_metrics import track_event_latency  # ✅ Thêm latency tracker
from .socket_metrics import (
    socket_auth_failures_total,
    socket_connections_active,
    socket_events_received_total,
    socket_events_emitted_total,
    socket_emit_failures_total,
)

log = structlog.get_logger(__name__)
is_prod = settings.APP_ENV == "production"


# ✅ CRITICAL FIX: AsyncRedisManager for Pub/Sub across processes
# Without this, Celery tasks cannot broadcast Socket.IO events to clients
# connected to the FastAPI server (they run in separate processes)
client_manager = None
if settings.REDIS_URL:
    try:
        client_manager = socketio.AsyncRedisManager(settings.REDIS_URL)
        log.info("✅ Socket.IO Redis Manager initialized for cross-process Pub/Sub")
    except Exception as e:
        log.error("Failed to initialize Socket.IO Redis Manager", error=str(e))
        log.warning("⚠️ Celery tasks will NOT be able to broadcast Socket.IO events")

# ✅ FIX: Parse CORS origins with whitespace stripping (same as main.py CORS middleware)
# This prevents issues with spaces in .env like: "http://localhost:3000, http://127.0.0.1:3000"
cors_origins_list = [
    origin.strip() for origin in settings.CORS_ORIGINS.split(",")
] if settings.CORS_ORIGINS else []
log.info("Socket.IO CORS origins configured", origins=cors_origins_list)

sio = socketio.AsyncServer(
    async_mode="asgi",
    # ✅ FIX: Use properly parsed CORS origins (with whitespace stripped)
    cors_allowed_origins=cors_origins_list,
    # ✅ FIX: Enable credentials to allow httpOnly cookies in WebSocket handshake
    engineio_cors_credentials=True,
    # ✅ FIX: Disable internal loggers to reduce noise (we have our own structured logs)
    logger=False,
    engineio_logger=False,
    # ✅ CRITICAL: Add Redis manager for cross-process communication (Celery → API server)
    client_manager=client_manager,
)

# === ✅ CẢI TIẾN: Vấn đề #1 - Rate Limiting bằng Redis LUA Script ===
# Configuration now comes from settings (see config.py)
# Can be overridden via SOCKET_MAX_CONN_PER_MINUTE environment variable
RATE_LIMIT_SCRIPT_SHA = None  # Sẽ được load khi khởi động

# LUA script (atomic)
RATE_LIMIT_SCRIPT = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])

local current = redis.call('incr', key)
if current == 1 then
    redis.call('expire', key, ttl)
end

if current > limit then
    return 0
else
    return 1
end
"""


async def load_rate_limit_script():
    """Load LUA script vào Redis và lưu SHA."""
    global RATE_LIMIT_SCRIPT_SHA
    if not redis_client:
        log.error("Redis client not available, cannot load LUA script.")
        return
    try:
        RATE_LIMIT_SCRIPT_SHA = await redis_client.script_load(RATE_LIMIT_SCRIPT)
        log.info("Redis LUA script for rate limiting loaded", sha=RATE_LIMIT_SCRIPT_SHA)
    except Exception as e:
        log.critical("Failed to load Redis LUA script", error=str(e))


async def check_rate_limit(bucket_id: str) -> bool:
    """
    Kiểm tra rate limit bằng Redis LUA Script (atomic và hiệu quả).

    S-IP: ``bucket_id`` = địa chỉ do nginx đo (khoá nginx–máy chủ khớp) hoặc hằng ``SOCKET_UNTRUSTED_BUCKET``
    (``app/core/client_ip.py``). Khoá Redis giữ tiền tố ``socket_rate_limit:``. Log KHÔNG mang bộ đếm (IP-8): chỉ
    ``bucket_kind`` = ``"shared"`` / ``"per_ip"``.

    ✅ FIX: Fail-open strategy + Development bypass
    - Development: Always allow (React HMR + Strict Mode cause rapid reconnections)
    - Production: If Redis is unavailable, ALLOW connection with warning (fail-open)
    - Trade-off: Availability > Security for internal systems

    Rationale for fail-open:
    - Authentication still enforced (Redis failure doesn't bypass auth)
    - Rate limiting is defense-in-depth, not primary security
    - Internal system (not public-facing), acceptable risk
    - Monitoring should alert on Redis failures
    - Avoids service disruption from Redis hiccups
    """
    bucket_kind = "shared" if bucket_id == SOCKET_UNTRUSTED_BUCKET else "per_ip"
    # ✅ FIX: Bypass rate limiting in development (React HMR + Strict Mode)
    if settings.APP_ENV == "development":
        log.debug("Rate limiting bypassed in development", bucket_kind=bucket_kind)
        return True

    # ✅ FIX: Fail-open strategy - allow connection if Redis unavailable
    if not redis_client or not RATE_LIMIT_SCRIPT_SHA:
        log.warning(
            "⚠️ Rate limiter skipped (Redis/Script unavailable) - allowing connection (fail-open)",
            bucket_kind=bucket_kind
        )
        return True

    key = f"socket_rate_limit:{bucket_id}"
    try:
        # Chạy script bằng SHA (nhanh hơn)
        result = await redis_client.evalsha(
            RATE_LIMIT_SCRIPT_SHA, 1, key, settings.SOCKET_MAX_CONN_PER_MINUTE, 60  # TTL 60 giây
        )
        return bool(result)
    except Exception as e:
        log.error(
            "Redis LUA script (evalsha) failed, falling back to eval",
            error=str(e),
            bucket_kind=bucket_kind
        )
        # Fallback: Thử load và chạy lại script (chỉ 1 lần)
        try:
            await load_rate_limit_script()  # Tải lại script
            result = await redis_client.evalsha(
                RATE_LIMIT_SCRIPT_SHA, 1, key, settings.SOCKET_MAX_CONN_PER_MINUTE, 60
            )
            return bool(result)
        except Exception as e2:
            # ✅ FIX: Fail-open - allow connection if rate limit check fails
            log.warning(
                "⚠️ Rate limit check failed completely - allowing connection (fail-open)",
                error=str(e2),
                bucket_kind=bucket_kind
            )
            return True


#: S-IP IP-7: reasons already warned about in THIS process (at most ONE line per reason per process, production only).
_untrusted_proxy_warned: set = set()


def _warn_untrusted_proxy_once(proof: ProxyProof) -> None:
    """IP-7 / IP-8: one warning per reason per process, production only; the line carries the REASON only — never the
    address, the key, its length or any header value."""
    if not is_prod:
        return
    reason = proof.value
    if reason in _untrusted_proxy_warned:
        return
    _untrusted_proxy_warned.add(reason)
    log.warning(
        "Socket handshake without a valid proxy proof; shared rate-limit bucket used",
        reason=reason,
        action="socket.proxy_proof_untrusted",
    )


# === ✅ CẢI TIẾN: Vấn đề #3 - Sanitize Token Log ===
# PR-5 (2026-05-28): token[:8] leaked partial entropy into logs. Now use
# SHA-256 fingerprint (one-way, stable for log correlation).
# token_fingerprint is imported at the module top (relative import) —
# token_logging only depends on hashlib so there is no circular-import risk.
def sanitize_token(token: str) -> str:
    return token_fingerprint(token) if token else "None"


# === ✅ SECURITY FIX: Parse cookies from Socket.io environ ===
def parse_cookies(cookie_string: str) -> dict[str, str]:
    """
    Parse HTTP Cookie header string into a dictionary.

    Example: "access_token=abc123; refresh_token=xyz789"
    Returns: {"access_token": "abc123", "refresh_token": "xyz789"}
    """
    cookies = {}
    if not cookie_string:
        return cookies

    for cookie in cookie_string.split(";"):
        cookie = cookie.strip()
        if "=" in cookie:
            key, value = cookie.split("=", 1)
            cookies[key.strip()] = value.strip()

    return cookies


# === F103: a socket belongs to a login SESSION, named by its stable id ===
# ``UserSession.id`` is set once at login and never changes; ``refresh_jti`` of
# the same row is ROTATED by every ``/auth/refresh``. A socket used to keep the
# refresh JTI it saw at handshake, both for ``revalidate_auth`` and for its
# revocation room — so after the client's first proactive refresh (~12 min)
# the next revalidation (15 min) found ``session:{old jti}`` gone and logged
# the user out (measured on prod 26-10), and a targeted revoke emitted to the
# room of the CURRENT jti, which the socket had never joined.
def session_room(session_id: int) -> str:
    """ONE name for the room of login session ``session_id`` (``UserSession.id``).

    Joined at ``connect``, left at ``disconnect``, targeted by
    ``emit_force_logout``. Keyed by the stable row id, never by a refresh JTI.
    """
    return f"user_session_{session_id}"


# === F3: only STAFF sit in a unit room ===
# ``unit_{id}`` receives the full payload of sensitive events (``rooms_for_lead`` /
# ``rooms_for_admission`` / ``rooms_for_finance_review``, CTV_CLAIM_SUBMITTED, …),
# applicant names included. Before F3 every account with a ``unit_id`` joined it —
# collaborator accounts too (approval gives them the collaborator's unit).
def unit_room_for(role, unit_id) -> Optional[str]:
    """ONE answer to "which unit room does a socket of (``role``, ``unit_id``) sit in".

    ``connect`` joins it and ``disconnect`` leaves it — both call THIS function
    (``disconnect`` with the role/unit saved at connect), never a copy of it.
    Allow-list, fail-closed: only roles in ``UNIT_STAFF_ROLES`` get a room; a
    collaborator, a basic user, a custom/unknown role or an empty role gets
    ``None`` even with a ``unit_id``. No ``unit_id`` ⇒ ``None``.
    """
    if not unit_id or role not in UNIT_STAFF_ROLES:
        return None
    return f"unit_{unit_id}"


# === F128: a user who must change the password keeps NO socket ===
# Four layers, one predicate (``core.password_change``):
#   S1 connect refuses (``_get_user_from_token``);
#   S2 secure-account cuts the user's sockets on every worker, ACK-confirmed
#      (``enforce_password_change_cut``);
#   S3 ``revalidate_auth`` refuses (client-driven, every 15 min);
#   F134 the per-worker watchdog (``password_change_watchdog``) cuts what the
#      others missed — an unconfirmed S2, a client that never revalidates, a
#      flag set by hand — about one interval later while flags are readable,
#      and within ``_PWD_WATCHDOG_BOUND`` whatever happens (F135; scope in the
#      watchdog's docstring).
# Every cut tells the socket why FIRST (``PASSWORD_CHANGE_REQUIRED_EVENT``,
# same websocket), so the client opens the change-password form instead of
# treating the disconnect as a logout. The notice is advisory; the cut is not.
PASSWORD_CHANGE_REQUIRED_EVENT = "password_change_required"
PASSWORD_CHANGE_REFUSAL = "Password change required"
_PWD_WATCHDOG_INTERVAL = 30.0    # s between two passes over this worker's sockets
_PWD_WATCHDOG_MAX_STALE = 110.0  # s with no completed pass ⇒ cut every local socket
_PWD_WATCHDOG_CUT_BUDGET = 10.0  # s that cut may take; overrun ⇒ the loop ends (worker exit)
_PWD_WATCHDOG_BOUND = _PWD_WATCHDOG_MAX_STALE + _PWD_WATCHDOG_CUT_BUDGET  # 120 s


class SocketAuth(NamedTuple):
    """What a socket handshake authenticated: the user and the session row."""

    user: models.User
    session_id: int


async def _get_user_from_token(token: str) -> SocketAuth:
    """
    Hàm helper xác thực token cho WebSocket (V6 - with user blacklist check).

    ✅ FIX-3: Added user blacklist check for security parity with HTTP auth.
    Now checks 3 layers: JWT validity, session validity, user blacklist.

    F103: returns the user AND the id of the live DB session row the token's
    ``r_jti`` names — the stable identity the socket is bound to.
    """
    try:
        payload = security.decode_token(token)
        username: str | None = payload.get("sub")
        refresh_jti: str | None = payload.get("r_jti")

        if not username or not refresh_jti:
            raise HTTPException(status_code=400, detail="Invalid token claims")

        # Check session validity. Lenient on purpose, unlike deps STEP 4 and
        # ``revalidate_auth``: a read Redis did not answer refuses the
        # connection here (None ⇒ 401 below; an OPEN breaker's error ⇒ the
        # ``except`` at the end), which is fail-closed and costs no logout —
        # socket.io never retries a refused connect by itself; the frontend
        # (``frontend/src/lib/socket/client.ts``) retries the SAME socket once
        # 1-4 s later, then at most once per completed token refresh, and never
        # logs out over a refused connect.
        # Letting the DB decide would widen what connects: connect never reads
        # ``blacklist:{access_jti}``.
        stored_user_id = await safe_redis_get(f"session:{refresh_jti}")
        if not stored_user_id:
            raise HTTPException(status_code=401, detail="Session revoked or expired")

        async with AsyncSessionLocal() as db:
            # Import here to avoid circular import
            from .services import user_service
            user = await user_service.get_user_by_username(
                db, username=username
            )
            if not user:
                raise HTTPException(status_code=404, detail="User not found")
            if user.id != int(stored_user_id):
                raise HTTPException(status_code=401, detail="Token/User mismatch")

            # DB-authoritative session cross-check (parity with HTTP deps STEP 4).
            # The Redis session:{jti} hit above can be stale (cleanup miss) or a
            # phantom (Redis-only, no DB row). Require a non-revoked, non-expired
            # DB session row for THIS jti, else reject — closes token resurrection
            # after reactivate + login clears user_blacklist.
            from app.repositories import SessionRepository
            db_session = await SessionRepository(db).get_by_refresh_jti_and_user(
                refresh_jti, user.id
            )
            if db_session is None:
                log.warning(
                    "Socket auth rejected: no non-revoked DB session (stale/phantom)",
                    user_id=user.id,
                    jti=refresh_jti,
                )
                raise HTTPException(
                    status_code=401, detail="Session revoked or expired"
                )

            # ✅ FIX-3: Check user blacklist (CRITICAL SECURITY FIX)
            # Strict read, same contract as HTTP deps STEP 3: a read Redis did
            # not answer refuses the connection. The lenient GET read "no
            # answer" as "not blacklisted", and the DB fallback that ran once
            # the breaker was OPEN ("the user has SOME active session") was
            # already true after the exact-jti check above, so a revoked user
            # connected either way. Logs carry user_id and the exception
            # CLASS; never the Redis key or the exception message.
            try:
                is_user_blacklisted = await redis_exists_or_raise(
                    f"user_blacklist:{user.id}", "auth.user_blacklist"
                )
            except RedisUnavailableError:
                log.error(
                    "Socket auth deferred: user blacklist unreadable",
                    user_id=user.id,
                    action="socket.auth_state_unavailable",
                )
                raise ConnectionRefusedError("Auth state unavailable") from None
            except Exception as exc:
                log.error(
                    "Socket auth refused: user blacklist check failed",
                    user_id=user.id,
                    error_type=type(exc).__name__,
                    action="socket.user_blacklist_error",
                )
                raise ConnectionRefusedError("Auth failed") from None
            if is_user_blacklisted:
                log.warning(
                    "Socket auth rejected: User in global blacklist (password changed?)",
                    user_id=user.id
                )
                raise HTTPException(
                    status_code=401,
                    detail="User session invalidated"
                )

            # F128 S1: a user who must change the password gets no socket —
            # rooms carry business events. Last, like the HTTP gate.
            if password_change_required(user):
                log.warning(
                    "Socket auth refused: password change required",
                    user_id=user.id,
                    action="socket.password_change_required",
                )
                raise HTTPException(
                    status_code=403, detail=PASSWORD_CHANGE_REFUSAL
                )

            return SocketAuth(user=user, session_id=db_session.id)

    except Exception as e:
        # Log lỗi mà không log token
        log.warning("Socket auth failed", error=str(e))
        raise ConnectionRefusedError("Auth failed")


@sio.event
async def connect(sid, environ, auth):
    """
    Sự kiện connect (V6) - Cookie-based Authentication.

    ✅ SECURITY FIX: Now reads access_token from httpOnly cookies instead of auth dict.
    This ensures consistent authentication with HTTP requests and prevents XSS attacks.

    Priority:
    1. Read from httpOnly cookie (access_token) - RECOMMENDED
    2. Fallback to auth dict (backwards compatibility during migration)
    """
    async with track_event_latency("connect"):  # ✅ Theo dõi latency
        # S-IP (owner W3): the rate-limit bucket comes ONLY from X-Real-IP proven by the nginx–backend key; anything
        # else ⇒ ONE fixed shared bucket. Never the WSGI remote address / X-Forwarded-For (client-chosen under
        # ``forwarded_allow_ips="*"``). No log line of this handler carries an address (IP-8): ``bucket_kind`` only.
        client_ip, proxy_proof = get_socket_client_ip(environ, settings.SOCKET_PROXY_KEY)
        bucket_kind = "per_ip" if proxy_proof is ProxyProof.OK else "shared"
        if proxy_proof is not ProxyProof.OK:
            _warn_untrusted_proxy_once(proxy_proof)

        # E2: this worker accepts a socket ONLY while it can enforce a revocation on it (force-disconnect
        # subscriber listening + registered). Checked FIRST (no Redis needed) and again at the end: a handshake that
        # was in flight when the gate closed is refused too (the degradation's cut may have run before it joined its
        # rooms).
        gate_generation = _socket_gate.ready_generation()
        if gate_generation is None:
            log.warning(
                "Socket connect refused: realtime enforcement degraded on this worker", bucket_kind=bucket_kind
            )
            socket_auth_failures_total.inc()
            raise socketio.exceptions.ConnectionRefusedError(SOCKET_DEGRADED_REFUSAL)

        # === ✅ SECURITY FIX: Read token from httpOnly cookie ===
        cookie_string = environ.get("HTTP_COOKIE", "")
        cookies = parse_cookies(cookie_string)
        token = cookies.get("access_token")
        token_source = "cookie"

        # Fallback to auth dict for backwards compatibility
        if not token and auth:
            token = auth.get("token")
            token_source = "auth_dict"

        # === ✅ CẢI TIẾN: Rate Limiting bằng Redis LUA ===
        rate_limit_ok = await check_rate_limit(client_ip)

        if not rate_limit_ok:
            log.warning("Socket rate limit exceeded", bucket_kind=bucket_kind)
            socket_auth_failures_total.inc()
            raise ConnectionRefusedError("Rate limit exceeded")

        try:
            if not token:
                raise ConnectionRefusedError("Authentication failed: No token in cookie or auth")

            auth_result = await _get_user_from_token(token)
            user = auth_result.user

            # Save session with extended info. F103: the socket is bound to the
            # STABLE id of its DB session row (``session_id``), NOT to the
            # refresh JTI of the handshake token — /auth/refresh rotates that
            # JTI on the same row. No ``jti`` is stored: nothing may read a
            # value that goes stale on the first refresh.
            await sio.save_session(sid, {
                "user_id": user.id,
                "username": user.username,
                "role": user.role,
                "unit_id": user.unit_id,
                "session_id": auth_result.session_id,
            })

            # === Join rooms based on user attributes ===
            rooms_joined = []

            # 1. Personal room (always)
            room_name = f"user_room_{user.id}"
            await sio.enter_room(sid, room_name)
            rooms_joined.append(room_name)

            # 2. Session-specific room (Targeted Revocation), keyed by the
            # stable session id so a revoke after any number of refreshes
            # still reaches every socket (tab) of this session.
            own_session_room = session_room(auth_result.session_id)
            await sio.enter_room(sid, own_session_room)
            rooms_joined.append(own_session_room)

            # 2. Role-based room (for role-specific broadcasts)
            if user.role:
                role_room = f"role_{user.role}"
                await sio.enter_room(sid, role_room)
                rooms_joined.append(role_room)

            # 3. Unit-based room (for unit-specific broadcasts) — F3: staff
            # roles only (``unit_room_for``, allow-list, fail-closed).
            unit_room = unit_room_for(user.role, user.unit_id)
            if unit_room:
                await sio.enter_room(sid, unit_room)
                rooms_joined.append(unit_room)

            # 4. Admin room (for all admin users)
            if user.role == UserRole.ADMIN:
                await sio.enter_room(sid, "role_admin")
                if "role_admin" not in rooms_joined:
                    rooms_joined.append("role_admin")

            # E2: no ``await`` between this check and the return — the gate cannot close in between.
            if not _socket_gate.still_ready(gate_generation):
                raise _SocketGateClosedDuringConnect()

            socket_connections_active.inc()

            log.info(
                "Socket client connected",
                sid=sid,
                user_id=user.id,
                username=user.username,
                rooms=rooms_joined,
                token_source=token_source,  # ✅ Log source for monitoring
                token=sanitize_token(token),  # ✅ Log an toàn
            )
            
            # R1+R2: Pending login notifications are now handled via Client-Pull model
            # Client emits "get_pending_login_notifications" after registering listeners
            # See: @sio.event get_pending_login_notifications() handler below

        except _SocketGateClosedDuringConnect:
            log.warning(
                "Socket connect refused: enforcement degraded during the handshake", sid=sid, bucket_kind=bucket_kind
            )
            socket_auth_failures_total.inc()
            # Refusal ⇒ python-socketio removes the sid from every room it joined above.
            raise socketio.exceptions.ConnectionRefusedError(SOCKET_DEGRADED_REFUSAL)
        except Exception as e:
            log.error(
                "Socket connection failed", error=str(e), sid=sid, bucket_kind=bucket_kind
            )
            socket_auth_failures_total.inc()
            raise ConnectionRefusedError("Authentication failed")


class _SocketGateClosedDuringConnect(Exception):
    """Internal: the enforcement gate closed while ``connect`` was running (E2)."""


@sio.event
async def disconnect(sid):
    """Sự kiện disconnect (V5) - Tích hợp Metrics và rời phòng."""
    async with track_event_latency("disconnect"):
        session = await sio.get_session(sid)
        if session:
            user_id = session.get("user_id")
            role = session.get("role")
            unit_id = session.get("unit_id")
            session_id = session.get("session_id")
            socket_connections_active.dec()  # Giảm bộ đếm

            # === Leave all rooms ===
            rooms_left = []

            # 1. Personal room
            room_name = f"user_room_{user_id}"
            await sio.leave_room(sid, room_name)
            rooms_left.append(room_name)

            # 2. Session room (stable session id, F103)
            if session_id:
                own_session_room = session_room(session_id)
                await sio.leave_room(sid, own_session_room)
                rooms_left.append(own_session_room)

            # 2. Role room
            if role:
                role_room = f"role_{role}"
                await sio.leave_room(sid, role_room)
                rooms_left.append(role_room)

            # 3. Unit room — the SAME function as connect (F3), fed the
            # role/unit saved at connect, so what is left is what was joined.
            unit_room = unit_room_for(role, unit_id)
            if unit_room:
                await sio.leave_room(sid, unit_room)
                rooms_left.append(unit_room)

            # 4. Admin room
            if role == UserRole.ADMIN:
                await sio.leave_room(sid, "role_admin")
                if "role_admin" not in rooms_left:
                    rooms_left.append("role_admin")

            log.info(
                "Socket client disconnected",
                sid=sid,
                user_id=user_id,
                username=session.get("username"),
                rooms=rooms_left,
            )


@sio.event
async def ping(sid):
    """Xử lý ping (V5) - Tích hợp Metrics và Latency."""
    async with track_event_latency("ping"):
        socket_events_received_total.labels(event_type="ping").inc()
        await sio.emit("pong", to=sid)  # Pong vẫn không cần metric emit


# R1+R2: get_pending_login_notifications handler REMOVED
# Login notification is now included directly in the login API response
# See: auth.py login_for_access_token() - login_notification_data field


# ✅ CẢI TIẾN: Vấn đề #6 - Thêm event handler cho acknowledgment
@sio.event
async def logout_confirmed(sid, data):
    """Client xác nhận đã nhận được lệnh logout."""
    async with track_event_latency("logout_confirmed"):
        session = await sio.get_session(sid)
        log.info(
            "Client confirmed force_logout",
            sid=sid,
            user_id=session.get("user_id"),
            jti=data.get("jti"),
        )
        socket_events_received_total.labels(event_type="logout_confirmed").inc()


async def _session_refusal_reason(sid, user_id: int, session_id: int) -> str | None:
    """The periodic checks of socket ``sid``, bound to DB session ``session_id``.

    Returns None when the session is still valid, else the refusal reason
    (already logged); ``revalidate_auth`` then disconnects SERVER-side. A DB
    error raises: the caller answers ``Validation error`` and disconnects
    (fail-closed), as before.

    F103: the socket names its session by the stable row id, so the refresh
    JTI is RESOLVED here on every run — the row's current one, not the one of
    the handshake token. Every check after that is the per-JTI check this
    handler always ran (Redis ``session:{jti}`` cache, strict
    ``user_blacklist``, the shared live predicate), in the same order — plus,
    since gói D D3, a strict ``blacklist:{jti}`` read when Redis ANSWERED that
    ``session:{jti}`` is absent (that miss alone no longer refuses).

    Everything runs in ONE DB transaction that holds the row ``FOR SHARE``
    (``get_refresh_jti_for_share``): an in-flight /auth/refresh (row locked,
    Redis already rotated, DB not yet committed) is waited for instead of
    half-seen, and no new rotation can start between the reads below.
    """
    from app.repositories import SessionRepository

    async with AsyncSessionLocal() as db:
        repo = SessionRepository(db)

        refresh_jti = await repo.get_refresh_jti_for_share(session_id, user_id)
        if refresh_jti is None:
            log.warning(
                "Revalidation failed: no session row of this user (session id)",
                sid=sid,
                user_id=user_id,
                session_id=session_id,
            )
            return "Session revoked"

        # Check if this specific session is still valid in Redis.
        # Three answers: ``session:{jti}`` is a CACHE of the DB row checked
        # below.
        # - Redis ANSWERED "no such key" (gói D D3, R114): NOT proof of a
        #   revoke — an eviction drops it too, and the frontend force-logs-out
        #   (30-day refresh token wiped) on ``"Session revoked"``. The record a
        #   revoke leaves in Redis is ``blacklist:{jti}`` (logout writes it
        #   before its COMMIT, B-D3f), read STRICTLY here: present ⇒ revoked;
        #   not answered ⇒ ``"Auth state unavailable"`` (same contract as the
        #   ``user_blacklist`` read below); absent ⇒ the ``user_blacklist`` read
        #   and the exact-jti DB row decide, as when the key is present.
        # - Redis did not answer (ConnectionError/TimeoutError, OPEN
        #   breaker) ⇒ NOT "revoked". The lenient read said "revoked" for
        #   a connection/timeout error ("Validation error" for an OPEN
        #   breaker), and the frontend logs the user out on any
        #   ``valid: False`` (``frontend/src/lib/socket/client.ts``). Not a
        #   pass either: the strict ``user_blacklist`` read and the
        #   exact-jti DB check below still run, and only they reach
        #   ``valid: True``.
        try:
            cached = await redis_get_or_raise(
                f"session:{refresh_jti}", "auth.session"
            )
            session_valid = bool(cached)
        except RedisUnavailableError:
            log.warning(
                "Revalidation: session cache unreadable; the DB row decides",
                sid=sid,
                user_id=user_id,
                action="socket.session_cache_unavailable",
            )
            session_valid = None
        if session_valid is False:
            try:
                jti_blacklisted = await redis_exists_or_raise(
                    f"blacklist:{refresh_jti}", "auth.refresh_jti_blacklist"
                )
            except RedisUnavailableError:
                log.error(
                    "Revalidation deferred: refresh jti blacklist unreadable",
                    sid=sid,
                    user_id=user_id,
                    action="socket.auth_state_unavailable",
                )
                return "Auth state unavailable"
            except Exception as exc:
                log.error(
                    "Revalidation refused: refresh jti blacklist check failed",
                    sid=sid,
                    user_id=user_id,
                    error_type=type(exc).__name__,
                    action="socket.refresh_jti_blacklist_error",
                )
                return "Validation error"
            if jti_blacklisted:
                log.warning(
                    "Revalidation failed: Session revoked",
                    sid=sid,
                    user_id=user_id,
                    jti=refresh_jti
                )
                return "Session revoked"
            log.warning(
                "Revalidation: session cache miss; the DB row decides",
                sid=sid,
                user_id=user_id,
                action="socket.session_cache_miss",
            )

        # Check user blacklist (Password changed or admin ban)
        # Strict read, same contract as connect: a read Redis did not
        # answer disconnects. The lenient GET read "no answer" as "not
        # blacklisted" and kept the socket serving events. Logs carry
        # user_id and the exception CLASS; never the key or the message.
        try:
            is_blacklisted = await redis_exists_or_raise(
                f"user_blacklist:{user_id}", "auth.user_blacklist"
            )
        except RedisUnavailableError:
            log.error(
                "Revalidation deferred: user blacklist unreadable",
                sid=sid,
                user_id=user_id,
                action="socket.auth_state_unavailable",
            )
            return "Auth state unavailable"
        except Exception as exc:
            log.error(
                "Revalidation refused: user blacklist check failed",
                sid=sid,
                user_id=user_id,
                error_type=type(exc).__name__,
                action="socket.user_blacklist_error",
            )
            return "Validation error"
        if is_blacklisted:
            log.warning(
                "Revalidation failed: User blacklisted",
                sid=sid,
                user_id=user_id
            )
            return "User session invalidated"

        # DB-authoritative cross-check for THIS jti (NOT "any active session"
        # of the user). The old code passed an old/revoked socket as long as
        # the user had *some* active session — so a fresh login after
        # deactivate→reactivate kept a stale socket alive. Require a
        # non-revoked, non-expired DB row matching exactly refresh_jti — the
        # jti resolved above from THIS session's row, so another live session
        # of the same user can never stand in for it.
        db_session = await repo.get_by_refresh_jti_and_user(refresh_jti, user_id)
        if db_session is None:
            log.warning(
                "Revalidation failed: session revoked/expired in DB (exact jti)",
                sid=sid,
                user_id=user_id,
                jti=refresh_jti,
            )
            return "Session revoked"

        # F128 S3: the session is valid, but its user must change the password.
        if user_id in await _users_pending_password_change([user_id], db=db):
            log.warning(
                "Revalidation failed: password change required",
                sid=sid,
                user_id=user_id,
                action="socket.password_change_required",
            )
            return PASSWORD_CHANGE_REFUSAL

    return None


# ✅ FIX-3: Periodic revalidation event handler
@sio.event
async def revalidate_auth(sid):
    """
    Periodic re-validation của user session.
    Client gọi mỗi 15 phút (``frontend/src/lib/socket/client.ts``) để verify
    session vẫn hợp lệ.

    This catches cases where:
    - User changed password but socket didn't receive force_logout event
    - User was blacklisted by admin
    - Session was revoked by another device

    F103: the socket is bound to its DB session's stable id, so a session the
    client refreshed (refresh JTI rotated) stays valid, while a session that
    was really revoked/expired is refused and disconnected HERE, server-side,
    whatever the client does with the answer.
    """
    async with track_event_latency("revalidate_auth"):
        try:
            session = await sio.get_session(sid)
            if not session:
                log.warning("Revalidation failed: No session", sid=sid)
                await sio.disconnect(sid)
                return {"valid": False, "reason": "No session"}

            user_id = session.get("user_id")
            session_id = session.get("session_id")

            # Fail-closed: a socket session without user_id/session_id cannot
            # be tied to a DB session row, leaving it permanently trusted.
            # That includes a socket session shaped before F103 (``jti`` only):
            # refused, never validated through a JTI that may have rotated.
            if not user_id or not session_id:
                log.warning(
                    "Revalidation failed: missing user_id/session_id in socket session",
                    sid=sid,
                    user_id=user_id,
                )
                await sio.disconnect(sid)
                return {"valid": False, "reason": "Invalid session"}

            reason = await _session_refusal_reason(sid, user_id, session_id)
            if reason == PASSWORD_CHANGE_REFUSAL:
                await _notify_and_cut_password_change(sid)
                return {"valid": False, "reason": reason}
            if reason is not None:
                await sio.disconnect(sid)
                return {"valid": False, "reason": reason}

            log.debug("Revalidation successful", sid=sid, user_id=user_id)
            socket_events_received_total.labels(event_type="revalidate_auth").inc()
            return {"valid": True}

        except Exception as e:
            log.error("Socket revalidation error", sid=sid, error=str(e))
            await sio.disconnect(sid)
            return {"valid": False, "reason": "Validation error"}


# =====================================================================
# UTILITY FUNCTIONS FOR ORGANIZATION MODULE
# =====================================================================

async def emit_to_all(event: str, data: dict, namespace: str = "/"):
    """
    Phát sóng một sự kiện đến TẤT CẢ clients đã kết nối.

    Args:
        event: Tên sự kiện (ví dụ: "data_updated")
        data: Dữ liệu cần gửi
        namespace: Socket.IO namespace (mặc định "/")
    """
    try:
        await sio.emit(event, data, namespace=namespace)
        # Track metrics
        socket_events_emitted_total.labels(event_type=event).inc()

        log.info(
            "Emitted event to all clients",
            socket_event=event,
            namespace=namespace,
            data_keys=list(data.keys())
        )
    except Exception as e:
        # Track failure metrics
        socket_emit_failures_total.labels(event_type=event).inc()

        log.error(
            "Failed to emit event to all clients",
            socket_event=event,
            error=str(e),
            exc_info=True
        )



# =====================================================================
# EVENT DISPATCHER HANDLERS (Architecture Refactoring)
# =====================================================================
# Services dispatch domain events → dispatcher routes to transport handlers
# This decouples service layer from Socket.IO (framework-agnostic)

from .core.events import dispatcher, TransportEvents


async def emit_force_logout(
    user_id: int,
    revoked_jtis: list,
    revoked_session_ids: list | None = None,
    **kwargs,
):
    """
    Socket.IO handler for user.force_logout event.

    Args:
        user_id: User to logout
        revoked_jtis: List of revoked session JTIs (the event payload). If
            empty AND ``revoked_session_ids`` is empty, logout all sessions
            for user.
        revoked_session_ids: ``UserSession.id`` of each revoked session, in
            the SAME order as ``revoked_jtis`` (F103). The rooms are keyed by
            this stable id: a socket joined its session's room at connect and
            stays in it across every /auth/refresh, while the JTI rotates.
        **kwargs: Additional event data (ignored)

    F108: a targeted revoke is ENFORCED server-side, not only announced: a
    client that ignores ``force_logout_batch`` and never calls
    ``revalidate_auth`` used to keep its socket. Runs post-commit (the
    callers' callbacks), so a socket cut here cannot reconnect: connect
    re-checks the DB row, which is already revoked.
    """
    try:
        if revoked_jtis or revoked_session_ids:
            # Targeted logout: one event per revoked session, to the room of
            # its STABLE id. The payload keeps naming the JTI (unchanged
            # client contract). A caller that cannot pair every JTI with its
            # session id is a bug: refuse loudly (caught below, logged) and
            # never widen a targeted revoke to the user room — that would log
            # out the user's OTHER, live sessions.
            jtis = list(revoked_jtis or [])
            session_ids = list(revoked_session_ids or [])
            if len(jtis) != len(session_ids):
                raise ValueError(
                    "targeted force_logout needs one session id per revoked jti "
                    f"(jtis={len(jtis)}, session_ids={len(session_ids)})"
                )
            # F108: ONE ACK-confirmed command on the force-disconnect channel;
            # every live worker tells the session's LOCAL sockets why
            # (force_logout_batch) and then disconnects them — same websocket,
            # so the reason lands before the DISCONNECT. (Sent through the
            # Socket.IO queue instead, the notice and the cut would travel on
            # two Redis channels and the cut could overtake the notice.)
            pairs = list(zip(session_ids, jtis))
            confirmed = await _enforce_session_revocation(user_id, pairs)
            if not confirmed:
                # Enforcement NOT confirmed (already logged as such): still tell
                # the sockets through the normal Socket.IO queue — advisory
                # only. The DB revoke stands and revalidate_auth refuses these
                # sessions. A worker that ACKed already cut its sockets, so they
                # miss this notice; a worker that runs the command late may
                # notify twice (harmless: the client logs out either way).
                for fallback_session_id, jti in pairs:
                    await sio.emit(
                        "force_logout_batch",
                        {"revoked_jtis": [jti]},
                        room=session_room(fallback_session_id),
                    )
            log.info(
                "Targeted force_logout_batch",
                user_id=user_id,
                count=len(pairs),
                enforced=confirmed,
            )
        else:
            # Revoke-ALL (``invalidate_all_sessions``, post-commit): the ONLY
            # path that cuts the whole user. Same contract as the targeted
            # branch: one ACK-confirmed command (each worker notifies the
            # user's local sockets, then disconnects them), and a cut nobody
            # confirmed is logged as such and only announced via the queue.
            confirmed = await _enforce_user_revocation(user_id)
            if not confirmed:
                room_name = f"user_room_{user_id}"
                await sio.emit(
                    "force_logout_batch",
                    {"revoked_jtis": []}, # Empty list means all
                    room=room_name
                )
            log.warning(
                "Emitted broadcast force_logout_batch (ALL)",
                user_id=user_id,
                enforced=confirmed,
            )
    except Exception as e:
        log.error("Failed to emit force_logout event", user_id=user_id, error=str(e))


async def _enforce_session_revocation(user_id: int, pairs: list) -> bool:
    """F108: cut every socket of the revoked sessions on every live worker.

    ``pairs`` = ``[(session_id, jti), ...]``. True ONLY when every required
    worker ACKed the session command (``force_disconnect_sessions_strict``).
    Anything else — no live worker, a worker that did not ACK, Redis error — is
    logged as NOT confirmed and returns False: never reported as done. Never
    raises: the revoke is already committed and stays the source of truth;
    ``revalidate_auth`` and connect refuse these sessions from the DB row.
    """
    session_ids = [session_id for session_id, _ in pairs]
    try:
        await force_disconnect_sessions_strict(pairs)
    except Exception as exc:
        socket_emit_failures_total.labels(event_type="force_disconnect_session").inc()
        log.error(
            "Targeted revoke: socket disconnect NOT confirmed; the DB revoke stands"
            " and revalidate_auth refuses these sessions",
            user_id=user_id,
            session_ids=session_ids,
            error_type=type(exc).__name__,
            action="socket.session_disconnect_unconfirmed",
        )
        return False
    log.info(
        "Targeted revoke: sockets disconnected on every live worker (ACK-confirmed)",
        user_id=user_id,
        session_ids=session_ids,
        action="socket.session_disconnect_confirmed",
    )
    return True


async def _enforce_user_revocation(user_id: int) -> bool:
    """Revoke-ALL (sibling of F108): cut every socket of the user on every live
    worker, each worker notifying first (``notify=True``). Same reporting
    contract as ``_enforce_session_revocation``: True only when every required
    worker ACKed; anything else is logged as NOT confirmed and returns False;
    never raises (the revoke is committed; connect and ``revalidate_auth``
    refuse via ``user_blacklist`` and the DB rows).

    Offboarding does NOT come through here: it keeps its own strict cut BEFORE
    commit, with rollback on failure (``app/routers/admin/users.py``)."""
    try:
        await force_disconnect_user_strict(user_id, notify=True)
    except Exception as exc:
        socket_emit_failures_total.labels(event_type="force_disconnect_user").inc()
        log.error(
            "Revoke-all: socket disconnect NOT confirmed; the DB revoke stands"
            " and revalidate_auth refuses this user",
            user_id=user_id,
            error_type=type(exc).__name__,
            action="socket.user_disconnect_unconfirmed",
        )
        return False
    log.info(
        "Revoke-all: every socket of the user disconnected (ACK-confirmed)",
        user_id=user_id,
        action="socket.user_disconnect_confirmed",
    )
    return True


# =====================================================================
# SERVER-SIDE FORCE-DISCONNECT (enforcement, NOT client-dependent)
# =====================================================================
# Events alone (force_logout_batch) need the client to honour them — a
# custom/malicious client can ignore them and keep receiving realtime. So
# offboarding (by user) and, since F108, targeted session revokes (by session)
# disconnect sockets server-side, across ALL Gunicorn workers,
# with confirmation. Mechanism: the request publishes a command on a Redis
# channel; every worker runs a subscriber that disconnects its LOCAL
# participants (AsyncRedisManager.get_participants is local-only) and ACKs. The
# publisher BLOCKS until every REQUIRED worker ACKs, else raises. Offboarding:
# the admin request rolls back the status change (fail-closed). Session revoke
# (F108) and revoke-all (its sibling), both post-commit: the revoke stands and
# the missing confirmation is logged as such (``_enforce_session_revocation``,
# ``_enforce_user_revocation``) — never reported as done.
#
# A command names EITHER ``user_ids`` (offboarding: the user's room) OR
# ``sessions`` (targeted revoke: ``session_room(id)`` only) — a session command
# never touches a user room.
#
# A "required" worker is any registered worker whose heartbeat key still exists.
# The heartbeat is refreshed by a DEDICATED THREAD (not a coroutine) so it keeps
# proving "process alive" even when the event loop stalls — a stalled worker then
# stays in the required set but cannot ACK → fail-closed. A worker that cannot
# refresh its heartbeat (Redis unreachable) DEGRADES (E2, below) — or, when it
# cannot prove the degradation in time, exits — so a missing heartbeat key (past
# the TTL grace) provably means this worker holds NO socket: every local socket
# was cut and new connects are refused, or the process is gone. A worker with a
# live heartbeat that fails to ACK makes offboarding fail-closed (NOT pruned).
#
# E2 (owner 26-11, after the Redis-outage rehearsal): a Redis outage no longer
# exits the worker. Before, the subscriber's death or the heartbeat's third
# failure called ``os._exit(1)``; Gunicorn's replacement could not SUBSCRIBE in
# its lifespan ("Application startup failed"), the master halted, and every page
# was a 502 until Redis returned. Now the HTTP process stays up (requests that
# need Redis are refused with the 503 family) and only Socket.IO goes down on
# that worker, fail-closed, until the supervisor re-subscribes:
#
# * ``SocketEnforcementGate`` — ``ready`` ⇔ subscribed + registered + heartbeat
#   running. ``connect`` refuses while not ready and re-checks the generation at
#   its end (a socket mid-``connect`` when the gate closed is refused too).
# * ``enter_degraded_mode`` — closes the gate FIRST (sync), pauses the
#   heartbeat, cuts every local socket within ``_DEGRADE_CUT_BUDGET`` (not done
#   ⇒ ``os._exit`` as before: sockets that cannot be proven cut are not kept),
#   then confirms. The worker does NOT remove itself from the set: a late SREM
#   could land after a re-registration and leave a socket-holding worker out of
#   the ACK set. Its paused heartbeat simply expires (publishers fail closed on
#   it until then, then prune it — correct, it holds no socket).
# * heartbeat thread — after ``_HB_MAX_FAILS`` failures or ``_HB_DEGRADE_AFTER``
#   s without a refresh it asks the loop to degrade and waits for the
#   confirmation until ``last_ok + _WORKER_HB_TTL - _HB_DEGRADE_MARGIN``; no
#   confirmation (loop stalled / no loop) ⇒ ``os._exit`` exactly as before.
# * ``run_force_disconnect_supervisor`` — replaces the exit-on-death callback:
#   consume until the subscriber ends or a degrade is signalled, degrade, then
#   re-subscribe with backoff following the startup handshake (SUBSCRIBE →
#   register → resume heartbeat → open the gate).
FORCE_DISCONNECT_CHANNEL = "socket:force_disconnect"
_WORKERS_SET = "socket:workers"
_WORKER_HB_PREFIX = "socket:worker_hb:"
_ACK_PREFIX = "socket:dc_ack:"
# TTL must exceed the max tolerated event-loop stall; a worker that stops
# refreshing self-terminates, so key-gone (past this grace) == process gone.
_WORKER_HB_TTL = 30        # heartbeat key lifetime / death grace (s)
_WORKER_HB_REFRESH = 5     # heartbeat refresh interval (s)
_ACK_TTL = 30             # ack-set cleanup backstop (s)
_ACK_TIMEOUT = 3.0        # publisher waits for all required workers (s)
_ACK_POLL = 0.1          # ack poll interval (s)

# Unique id for THIS worker process (set by register_socket_worker at startup).
_worker_id = None

_HB_MAX_FAILS = 3        # consecutive heartbeat-thread refresh failures → degrade (or os._exit)
_HB_DEGRADE_AFTER = 12.0  # s without a successful refresh → degrade (or os._exit), whatever the attempt count
_HB_DEGRADE_MARGIN = 3.0  # degradation must be confirmed this long BEFORE the heartbeat key may expire
_hb_thread = None        # heartbeat watchdog thread (independent of event loop)
_hb_stop = None          # threading.Event used to stop the heartbeat thread

# E2 — degraded Socket.IO instead of a worker exit (see the block above).
_DEGRADE_CUT_BUDGET = 5.0     # s the cut of every local socket may take; overrun ⇒ os._exit
_RESUBSCRIBE_TIMEOUT = 5.0    # s one SUBSCRIBE / register attempt may take (a blackholed Redis never answers)
_RESUBSCRIBE_MIN_S = 1.0      # first back-off between re-subscribe attempts
_RESUBSCRIBE_MAX_S = 15.0     # back-off ceiling
#: Reason the server gives a refused handshake while this worker cannot enforce revocations (same style as the
#: other refusal tokens: a machine-readable English phrase, not UI text).
SOCKET_DEGRADED_REFUSAL = "Realtime temporarily unavailable"


class SocketEnforcementGate:
    """Whether THIS worker may hold Socket.IO connections — shared by the event loop and the heartbeat thread.

    ``ready`` is True only between a completed handshake (SUBSCRIBE → register → heartbeat resumed) and the next
    degradation. Every transition to not-ready bumps ``generation`` so a handshake that started while ready can tell,
    at its end, that the gate closed meanwhile. ``confirmed`` (a ``threading.Event``) is set ⇔ not ready AND every
    local socket has been cut — what the heartbeat thread waits for before it may let its key expire.

    Module default (no lifespan attached): not ready, heartbeat NOT paused, no loop — so a bare heartbeat thread
    behaves as before E2 (no loop to confirm a degradation ⇒ it exits)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.confirmed = threading.Event()
        self.reset()

    def reset(self) -> None:
        """Back to the module default (lifespan shutdown, tests)."""
        with self._lock:
            self._ready = False
            self._generation = getattr(self, "_generation", 0) + 1
            self._hb_paused = False
            self._hb_epoch = getattr(self, "_hb_epoch", 0)
            self._hb_resume_at = None
            self.loop = None
            self.degrade_reason = None
        self.confirmed.clear()
        self._degrade_event = None
        self._transition_lock = None

    def attach(self, loop) -> None:
        """Lifespan startup: bind to the worker's loop. Not ready, heartbeat paused, no socket yet (confirmed)."""
        with self._lock:
            self.loop = loop
            self._ready = False
            self._generation += 1
            self._hb_paused = True
            self.degrade_reason = None
        self.confirmed.set()
        self._degrade_event = asyncio.Event()
        self._transition_lock = asyncio.Lock()

    # ── loop side ────────────────────────────────────────────────────────────────────────────────────────────────────
    def transition_lock(self) -> asyncio.Lock:
        if self._transition_lock is None:
            self._transition_lock = asyncio.Lock()
        return self._transition_lock

    def degrade_event(self) -> asyncio.Event:
        if self._degrade_event is None:
            self._degrade_event = asyncio.Event()
        return self._degrade_event

    def ready_generation(self):
        """The current generation when ready, else ``None``."""
        with self._lock:
            return self._generation if self._ready else None

    def still_ready(self, generation) -> bool:
        with self._lock:
            return self._ready and self._generation == generation

    def is_ready(self) -> bool:
        with self._lock:
            return self._ready

    def degraded_confirmed(self) -> bool:
        with self._lock:
            return (not self._ready) and self.confirmed.is_set()

    def close(self) -> None:
        """Refuse new connects NOW and pause the heartbeat; ``confirmed`` stays clear until the cut is done."""
        with self._lock:
            self._ready = False
            self._generation += 1
            self._hb_paused = True
            self.confirmed.clear()

    def confirm_degraded(self) -> None:
        with self._lock:
            if not self._ready:
                self.confirmed.set()

    def open(self, heartbeat_resume_at: float) -> None:
        """Handshake done: resume the heartbeat from ``heartbeat_resume_at`` (monotonic start of the register SET —
        a lower bound of when the key was written) and accept connects."""
        with self._lock:
            self._hb_epoch += 1
            self._hb_resume_at = heartbeat_resume_at
            self._hb_paused = False
            self.confirmed.clear()
            self.degrade_reason = None
            self._ready = True
        self.degrade_event().clear()

    def signal_degrade(self, reason: str) -> None:
        """Tell the supervisor to drop its (maybe silently dead) pubsub."""
        with self._lock:
            if self.degrade_reason is None:
                self.degrade_reason = reason
        self.degrade_event().set()

    # ── thread side ──────────────────────────────────────────────────────────────────────────────────────────────────
    def heartbeat_state(self):
        """``(paused, epoch, resume_at)`` for the heartbeat thread."""
        with self._lock:
            return self._hb_paused, self._hb_epoch, self._hb_resume_at


_socket_gate = SocketEnforcementGate()


def socket_enforcement_ready() -> bool:
    """True ⇔ this worker currently accepts Socket.IO connections (diagnostics, tests)."""
    return _socket_gate.is_ready()


async def register_socket_worker():
    """Register this worker: write heartbeat FIRST, then add to the set (so a
    worker is never in the set without a live heartbeat). Called once at startup
    AFTER the subscriber is listening; on failure the caller (E2: ``_handshake``)
    keeps Socket.IO refused and retries — a recovery re-registers the SAME id
    (``_register_current_worker``)."""
    global _worker_id
    _worker_id = uuid.uuid4().hex
    await redis_client.set(_WORKER_HB_PREFIX + _worker_id, "1", ex=_WORKER_HB_TTL)
    await redis_client.sadd(_WORKERS_SET, _worker_id)
    log.info("Socket worker registered", worker_id=_worker_id)
    return _worker_id


async def deregister_socket_worker():
    """Remove this worker from the set + drop its heartbeat (graceful exit)."""
    if not _worker_id:
        return
    try:
        await redis_client.srem(_WORKERS_SET, _worker_id)
        await redis_client.delete(_WORKER_HB_PREFIX + _worker_id)
    except Exception as e:
        log.error("Socket worker deregister failed", worker_id=_worker_id, error=str(e))


def _heartbeat_thread_run(worker_id, stop_event):
    """Runs in a DEDICATED THREAD, independent of the asyncio event loop, so the
    heartbeat keeps proving 'process alive' even if the event loop STALLS. If the
    loop hangs, this worker stays in the required ACK set (heartbeat still alive)
    but cannot ACK → the offboarding request times out and rolls back
    (fail-closed). A coroutine heartbeat could NOT do this: a stalled loop never
    runs it, the key expires, and the worker would be wrongly pruned while its
    sockets are still alive. If Redis is unreachable for too long, the worker
    DEGRADES (E2): the loop cuts every local socket and refuses new ones, and
    this thread pauses — heartbeat-gone then provably == no socket held. When the
    loop cannot confirm that in time (stalled, or no loop at all), terminate the
    process exactly as before. Gunicorn's worker `timeout` (120s) > TTL (30s), so
    without this thread a 31–119s stall would silently drop a live worker."""
    # Finite socket timeouts are REQUIRED: with the default (infinite) timeout a
    # network blackhole makes client.set() hang past the TTL, the key expires and
    # the worker is pruned while its process/sockets are still alive. With a 2s
    # timeout, 3 consecutive failures (or ``_HB_DEGRADE_AFTER`` s without a
    # refresh, whichever first) trigger the degradation well before the 30s TTL,
    # and the thread waits for its confirmation only until
    # ``last_ok + TTL - _HB_DEGRADE_MARGIN``.
    client = _redis_sync.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry_on_timeout=False,
    )
    gate = _socket_gate
    fails = 0
    last_ok = time.monotonic()  # lower bound of the key's write: the START of the last successful SET
    seen_epoch = None
    try:
        while not stop_event.is_set():
            paused, epoch, resume_at = gate.heartbeat_state()
            if paused:
                # Degraded (or startup handshake not done): no socket on this worker, nothing to keep alive.
                fails = 0
                stop_event.wait(_WORKER_HB_REFRESH)
                continue
            if epoch != seen_epoch:
                seen_epoch = epoch
                fails = 0
                if resume_at is not None:
                    last_ok = resume_at
            if time.monotonic() - last_ok >= _HB_DEGRADE_AFTER:
                _heartbeat_degrade_or_exit(worker_id, last_ok, "heartbeat_stale")
                fails = 0
                continue
            started = time.monotonic()
            try:
                client.set(_WORKER_HB_PREFIX + worker_id, "1", ex=_WORKER_HB_TTL)
                # R32 / W1 (Codex 27-11): the gate may have closed (degradation) or re-opened (new epoch) WHILE the SET ran —
                # the ``paused`` read at the top of the loop is stale by now. Re-read it immediately before SADD: degraded ⇒ no
                # socket ⇒ do NOT re-add this worker to the ACK set (it would be "required" for one more TTL and every
                # force-disconnect would wait for an ACK it can never send); new epoch ⇒ the top of the loop re-syncs first.
                paused_now, epoch_now, _ = gate.heartbeat_state()
                if paused_now or epoch_now != seen_epoch:
                    continue
                # R19 (Codex T1, lớp b): heartbeat FIRST, then membership — every refresh re-adds this worker to the ACK set,
                # so a worker wrongly pruned (a prune that raced its re-registration) heals within one interval. Only while
                # NOT paused (degraded ⇒ no socket ⇒ it must not become "required" again until the handshake re-registers it).
                client.sadd(_WORKERS_SET, worker_id)
                fails = 0
                last_ok = started
            except Exception as e:
                if not _is_redis_loss(e):
                    raise  # not Redis loss: the outer ``except Exception`` below exits the worker (fail-closed)
                fails += 1
                log.error(
                    "Heartbeat thread refresh failed",
                    worker_id=worker_id,
                    attempt=fails,
                    error_type=type(e).__name__,
                )
                paused_now, epoch_now, _ = gate.heartbeat_state()
                if paused_now or epoch_now != seen_epoch:
                    # Degraded / re-registered DURING this attempt: ``last_ok`` belongs to the previous epoch — the top
                    # of the loop re-reads the state (pause, or the new epoch's resume time) before deciding anything.
                    continue
                if fails >= _HB_MAX_FAILS or time.monotonic() - last_ok >= _HB_DEGRADE_AFTER:
                    _heartbeat_degrade_or_exit(worker_id, last_ok, "heartbeat_unrecoverable")
                    fails = 0
            stop_event.wait(_WORKER_HB_REFRESH)
    except Exception as exc:
        # R32 / W2 (Codex 27-11): ONLY what ``_is_redis_loss`` says counts as a failed refresh (inner ``except``). Anything else is
        # a programming error: a thread that just died would stop refreshing while this worker still holds sockets ⇒ its key
        # expires ⇒ it is pruned from the ACK set with live sockets (fail-OPEN). Exit the process instead (fail-closed — the
        # pre-E2 design; Gunicorn restarts it). ``SystemExit`` (``os._exit`` patched in tests) is not an ``Exception``.
        log.critical(
            "Heartbeat thread crashed on a non-Redis error — exiting worker (Gunicorn restart)",
            worker_id=worker_id,
            error_type=type(exc).__name__,
        )
        os._exit(1)
        raise  # only reached when os._exit is patched (tests)
    finally:
        try:
            client.close()
        except Exception:
            pass


def _heartbeat_degrade_or_exit(worker_id, last_ok: float, reason: str) -> None:
    """Heartbeat thread: get this worker DEGRADED before its key may expire, or exit the process (as before E2)."""
    deadline = last_ok + _WORKER_HB_TTL - _HB_DEGRADE_MARGIN
    if _request_degrade_from_thread(reason, deadline - time.monotonic()):
        log.error(
            "Heartbeat lost — worker degraded: every local socket cut, connects refused; HTTP keeps serving",
            worker_id=worker_id,
            reason=reason,
            action="socket.worker_degraded_by_heartbeat",
        )
        return
    log.critical(
        "Heartbeat unrecoverable and degradation not confirmed in time — exiting worker (Gunicorn restart)",
        worker_id=worker_id,
        reason=reason,
    )
    os._exit(1)


def _request_degrade_from_thread(reason: str, timeout: float) -> bool:
    """Ask the worker's loop to degrade and wait (at most ``timeout`` s) for "every local socket cut".

    False when there is no loop (no lifespan), the loop is closed, or the confirmation does not arrive in time (a
    stalled loop) — the caller then exits the process."""
    gate = _socket_gate
    if gate.degraded_confirmed():
        return True
    loop = gate.loop
    if loop is None or timeout <= 0:
        return False
    try:
        loop.call_soon_threadsafe(_spawn_degrade, reason)
    except RuntimeError:  # loop closed
        return False
    if not gate.confirmed.wait(timeout):
        return False
    return gate.degraded_confirmed()


def _spawn_degrade(reason: str) -> None:
    """Runs ON the loop (``call_soon_threadsafe``): start the degradation as a task."""
    task = asyncio.ensure_future(enter_degraded_mode(reason))
    task.add_done_callback(_reap)


def start_heartbeat_thread():
    """Start the heartbeat watchdog thread (call AFTER register_socket_worker)."""
    global _hb_thread, _hb_stop
    _hb_stop = threading.Event()
    _hb_thread = threading.Thread(
        target=_heartbeat_thread_run,
        args=(_worker_id, _hb_stop),
        name="socket-heartbeat",
        daemon=True,
    )
    _hb_thread.start()
    log.info("Socket heartbeat thread started", worker_id=_worker_id)


def stop_heartbeat_thread():
    """Signal the heartbeat thread to stop and join it (graceful shutdown)."""
    if _hb_stop is not None:
        _hb_stop.set()
    if _hb_thread is not None:
        _hb_thread.join(timeout=5)


#: R19 (Codex T1, lớp a): prune ATOMICALLY — SREM a candidate ONLY if its heartbeat key is STILL absent when the script runs.
#: Before, the publisher read "heartbeat missing", the worker re-registered (SET heartbeat → SADD → open the gate), and the
#: publisher then SREM-ed it on the stale read: a live, socket-holding worker vanished from the ACK set and the other workers'
#: ACKs reported a cut as done. A script runs atomically on the Redis server, so a re-registration either lands BEFORE it
#: (heartbeat present ⇒ kept) or AFTER it (its SADD re-adds the worker). KEYS[1] = the worker set; ARGV[1] = heartbeat key
#: prefix; ARGV[2..] = candidates. Returns the ids actually removed.
_PRUNE_DEAD_WORKERS_LUA = """
local removed = {}
for i = 2, #ARGV do
    local wid = ARGV[i]
    if redis.call('EXISTS', ARGV[1] .. wid) == 0 then
        redis.call('SREM', KEYS[1], wid)
        removed[#removed + 1] = wid
    end
end
return removed
"""


async def _required_workers():
    """Workers that MUST ACK a force-disconnect: every registered worker whose
    heartbeat key still EXISTS. Entries whose key is gone (past the TTL grace)
    are pruned — a worker that stopped refreshing self-terminated (os._exit) or
    degraded (E2: every local socket cut), so it holds no socket. We do NOT prune
    a worker that merely fails to ACK while its heartbeat is live: that path stays
    fail-closed. R19: the prune re-checks the heartbeat atomically
    (:data:`_PRUNE_DEAD_WORKERS_LUA`) — a candidate that re-registered after our
    read is NOT removed. It is not required for THIS command either way (it was
    dead at our snapshot; a worker that registers after the snapshot holds no
    socket predating the command — the startup rule)."""
    members = await redis_client.smembers(_WORKERS_SET)  # decode_responses → str
    required, dead = set(), set()
    for wid in members:
        if await redis_client.exists(_WORKER_HB_PREFIX + wid):
            required.add(wid)
        else:
            dead.add(wid)  # heartbeat gone past grace → no socket on that worker
    if dead:
        await redis_client.eval(_PRUNE_DEAD_WORKERS_LUA, 1, _WORKERS_SET, _WORKER_HB_PREFIX, *sorted(dead))
    return required


async def force_disconnect_user(user_ids, *, notify: bool = False) -> int:
    """LOCAL: disconnect every SID of the given user(s) on THIS worker. Accepts a
    single id or an iterable. Snapshots participants first (disconnect mutates
    room membership). Raises on any disconnect failure → caller does NOT ACK →
    publisher times out (fail-closed).

    ``notify`` (revoke-all only, post-commit): tell the user's local sockets
    first (``force_logout_batch`` with ``revoked_jtis: []``, local emit — same
    websocket as the cut). Offboarding sends no ``notify``: it cuts BEFORE its
    commit and may still roll back, so it must not tell anyone they are out."""
    if isinstance(user_ids, int):
        user_ids = [user_ids]
    user_ids = list(user_ids)
    count = 0
    for uid in user_ids:
        room = f"user_room_{uid}"
        sids = [sid for sid, _ in sio.manager.get_participants("/", room)]
        if notify:
            try:
                await sio.emit(
                    "force_logout_batch",
                    {"revoked_jtis": []},
                    room=room,
                    ignore_queue=True,
                )
            except Exception as exc:
                log.warning(
                    "force_logout_batch (ALL) notice failed; disconnecting anyway",
                    user_id=uid,
                    error_type=type(exc).__name__,
                )
        for sid in sids:
            await sio.disconnect(sid)
            count += 1
    log.info("force_disconnect_user (local)", user_ids=user_ids, disconnected=count)
    return count


async def force_disconnect_sessions(sessions) -> int:
    """LOCAL (F108): for each revoked session ``(session_id, jti)``, tell the
    sockets of ``session_room(session_id)`` on THIS worker why
    (``force_logout_batch``, local emit) and then disconnect them. Same
    websocket, so the notice lands before the DISCONNECT. Only that session's
    room — never the user's room. The notice is advisory: its failure never
    blocks the cut. Snapshots participants first (disconnect mutates room
    membership). Raises on any disconnect failure → caller does NOT ACK →
    publisher reports the cut as unconfirmed."""
    count = 0
    for revoked_session_id, jti in sessions:
        room = session_room(revoked_session_id)
        sids = [sid for sid, _ in sio.manager.get_participants("/", room)]
        if jti:
            try:
                await sio.emit(
                    "force_logout_batch",
                    {"revoked_jtis": [jti]},
                    room=session_room(revoked_session_id),
                    ignore_queue=True,
                )
            except Exception as exc:
                log.warning(
                    "force_logout_batch notice failed; disconnecting anyway",
                    session_id=revoked_session_id,
                    error_type=type(exc).__name__,
                )
        for sid in sids:
            await sio.disconnect(sid)
            count += 1
    log.info(
        "force_disconnect_sessions (local)",
        session_ids=[session_id for session_id, _ in sessions],
        disconnected=count,
    )
    return count


async def _notify_and_cut_password_change(sid) -> None:
    """F128: tell socket ``sid`` it is cut for a pending password change (local
    emit, same websocket ⇒ lands before the DISCONNECT), then cut it. The
    notice is advisory: its failure never blocks the cut."""
    try:
        await sio.emit(
            PASSWORD_CHANGE_REQUIRED_EVENT, {}, room=sid, ignore_queue=True
        )
    except Exception as exc:
        log.warning(
            "password_change_required notice failed; disconnecting anyway",
            sid=sid,
            error_type=type(exc).__name__,
        )
    await sio.disconnect(sid)


async def cut_password_change_sockets(user_ids) -> int:
    """LOCAL (F128 S2): notify then cut every socket of ``user_ids`` on THIS
    worker. Snapshots participants first (disconnect mutates rooms). Raises on
    a disconnect failure → caller does NOT ACK (publisher: unconfirmed)."""
    count = 0
    for uid in list(user_ids):
        room = f"user_room_{uid}"
        for sid in [sid for sid, _ in sio.manager.get_participants("/", room)]:
            await _notify_and_cut_password_change(sid)
            count += 1
    log.info(
        "cut_password_change_sockets (local)",
        user_ids=list(user_ids),
        disconnected=count,
    )
    return count


async def _handle_force_disconnect(raw: str):
    """Subscriber handler: disconnect the whole batch locally, then ACK ONCE.
    No ACK if the disconnect raises (publisher fail-closes). A session command
    (``sessions``) disconnects only those sessions' rooms; a password-change
    command (``password_change_user_ids``) notifies then cuts those users'
    rooms; a user command (``user_ids``) only those users' rooms."""
    data = json.loads(raw)
    command_id = data["command_id"]
    if "sessions" in data:
        await force_disconnect_sessions(data["sessions"])  # raises → no ACK below
    elif "password_change_user_ids" in data:
        await cut_password_change_sockets(  # raises → no ACK below
            data["password_change_user_ids"]
        )
    else:
        await force_disconnect_user(  # raises → no ACK below
            data["user_ids"], notify=bool(data.get("notify"))
        )
    ack_key = _ACK_PREFIX + command_id
    await redis_client.sadd(ack_key, _worker_id)
    await redis_client.expire(ack_key, _ACK_TTL)


async def subscribe_force_disconnect():
    """Create the pubsub and AWAIT the SUBSCRIBE before returning, so the caller
    registers this worker as live only AFTER it is actually listening."""
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(FORCE_DISCONNECT_CHANNEL)
    return pubsub


async def consume_force_disconnect(pubsub):
    """Background consumer loop. Raises/returns on fatal pubsub error →
    ``run_force_disconnect_supervisor`` degrades the worker (E2: Socket.IO
    refused + every local socket cut) and re-subscribes; the process stays up."""
    log.info("Force-disconnect subscriber listening", worker_id=_worker_id)
    try:
        async for message in pubsub.listen():
            if not message or message.get("type") != "message":
                continue
            try:
                await _handle_force_disconnect(message["data"])
            except Exception as e:
                if not _is_redis_loss(e):
                    raise  # not Redis loss: ends the consumer with this very error (see the note below)
                # Redis lost mid-command (cut done or not, the ACK cannot be written) → deliberately do NOT ACK so the
                # publisher times out and fail-closes. Keep consuming other commands.
                # R32 / W2 (Codex 27-11): ONLY Redis loss. Any other exception (a cut that raised, a malformed command, a
                # bug) propagates: the consumer ends with it, ``_consume_until_lost`` re-raises it, the supervisor dies and
                # the lifespan exits the worker — every local socket dies with the process (the publisher still gets no ACK).
                log.error("Force-disconnect handler failed (no ACK)", error_type=type(e).__name__, error=str(e))
    finally:
        try:
            await pubsub.unsubscribe(FORCE_DISCONNECT_CHANNEL)
            await pubsub.aclose()
        except Exception:
            pass


# =====================================================================
# E2: degraded mode + supervisor (see the block above ``FORCE_DISCONNECT_CHANNEL``)
# =====================================================================


async def enter_degraded_mode(reason: str) -> None:
    """Stop serving Socket.IO on THIS worker, fail-closed, without exiting the process.

    Order: close the gate (sync — new connects refused from here on) and pause the heartbeat; tell the supervisor to
    drop its pubsub; cut every local socket within ``_DEGRADE_CUT_BUDGET``; confirm. A cut that cannot be proven
    done in time ⇒ ``os._exit(1)`` (the pre-E2 behaviour: a socket that cannot be proven cut is not kept). Idempotent:
    already degraded and confirmed ⇒ only re-signals the supervisor."""
    gate = _socket_gate
    async with gate.transition_lock():
        if gate.degraded_confirmed():
            gate.signal_degrade(reason)
            return
        gate.close()
        gate.signal_degrade(reason)
        log.error(
            "Socket enforcement lost — DEGRADED: refusing Socket.IO connects and cutting every local socket;"
            " HTTP keeps serving, Redis-backed requests answer 503; re-subscribing automatically",
            worker_id=_worker_id,
            reason=reason,
            action="socket.enforcement_degraded",
        )
        try:
            # R10: ONLY this cut announces the reason (browser reconnects); the 5 s budget + os._exit below still bound it.
            # Đ1 (§6): through ``_cut_within`` — its ``seal()`` cancels the leftover notices the instant the cut ends.
            cut = await _cut_within(
                _DEGRADE_CUT_BUDGET,
                event=REALTIME_SUSPENDED_EVENT,
                payload=REALTIME_SUSPENDED_REDIS_PAYLOAD,
            )
        except Exception as exc:
            log.critical(
                "Degradation could not cut every local socket in time — exiting worker (Gunicorn restart)",
                worker_id=_worker_id,
                error_type=type(exc).__name__,
            )
            os._exit(1)
            return  # only reached when os._exit is patched (tests)
        gate.confirm_degraded()
        log.error(
            "Socket enforcement degraded: every local socket cut",
            worker_id=_worker_id,
            disconnected=cut,
            action="socket.enforcement_degraded_cut_done",
        )


async def _register_current_worker() -> float:
    """Re-register THIS worker (same id) after a degradation: heartbeat FIRST, then the set — as
    ``register_socket_worker``. Returns the monotonic start of the heartbeat SET (lower bound of the key's write)."""
    global _worker_id
    if not _worker_id:
        _worker_id = uuid.uuid4().hex
    started = time.monotonic()
    await redis_client.set(_WORKER_HB_PREFIX + _worker_id, "1", ex=_WORKER_HB_TTL)
    await redis_client.sadd(_WORKERS_SET, _worker_id)
    return started


async def _close_pubsub_quietly(pubsub) -> None:
    try:
        await _within(pubsub.aclose(), 2.0)
    except Exception:
        pass


#: R22 (Codex T2): the ONLY failures the enforcement supervisor treats as "Redis lost" (⇒ stay degraded / reconnect) — see
#: the R32 / W2 note below for the exact set. ANYTHING else (``TypeError``, ``AttributeError``…) is a programming error: it
#: propagates, the supervisor task dies and its done-callback exits the worker (``os._exit`` — the pre-E2 fail-closed design),
#: instead of looping degrade / recover around a bug.
class RedisCallTimeout(TimeoutError):
    """A Redis call bounded by :func:`_within` (``timeout_exc=RedisCallTimeout``) did not answer in time. Raised ONLY by
    ``_within`` around a Redis call — never by the bounded code itself — so "Redis did not answer" is told apart from any
    builtin ``TimeoutError`` a bug might raise (R32 / W2)."""


#: R32 / W2 (Codex 27-11) — classified by ORIGIN, not by builtin type: redis-py's own ``ConnectionError`` / ``TimeoutError``
#: (``redis.exceptions`` — every socket failure of redis-py is wrapped into one of them) and an OPEN breaker
#: (``REDIS_UNAVAILABLE_EXCEPTIONS``), ``RedisUnavailableError``, and :class:`RedisCallTimeout` (the bound around a Redis call).
#: The builtin ``ConnectionError`` / ``TimeoutError`` are NO LONGER in the set: they do not prove the source is Redis (a socket
#: of anything else, an ``asyncio`` timeout inside the cut…). Used by the handshake, the consumer, the per-command handler and
#: the heartbeat thread. A Redis ``ResponseError`` (wrong command / script) is not "unreachable" either ⇒ it propagates.
#:
#: R40 / Y2 (owner 28-11, Codex rà lại lần 2): TWO ``ResponseError`` subclasses ARE Redis loss — the server answered but REFUSES
#: writes for an operational reason, not because the command is wrong: ``OutOfMemoryError`` (``-OOM``: ``maxmemory`` reached) and
#: ``ReadOnlyError`` (``-READONLY``: a replica / failover). Treated like a lost connection (heartbeat ⇒ degrade, cut every local
#: socket; per-command handler ⇒ no ACK, keep consuming; handshake ⇒ stay refused, retry) — NOT a worker exit, which on a full
#: Redis would loop Gunicorn restarts. Exactly these two CLASSES (redis-py 6.4.0 ``redis.exceptions``); ``ResponseError`` itself and its
#: other subclasses (``NoScriptError``, ``NoPermissionError``…) still propagate. (``AuthenticationError`` and ``BusyLoadingError`` are
#: NOT ``ResponseError`` subclasses in redis-py 6.4.0: they derive from ``redis.exceptions.ConnectionError``, which
#: ``REDIS_UNAVAILABLE_EXCEPTIONS`` already holds — they were "Redis lost" before R40 and stay so.)
#:
#: R51 (Codex lần 3, owner 29-11): ``-MISCONF`` is the THIRD operational refusal. Redis cannot persist (RDB snapshot / AOF write
#: failed, ``stop-writes-on-bgsave-error yes``) so it refuses writes exactly like OOM / READONLY — and a Gunicorn restart loop would
#: not heal the disk either. Unlike those two, redis-py 6.4.0 has NO class for it: ``BaseParser.parse_error`` maps only the codes
#: of ``EXCEPTION_CLASSES`` (and strips the code from the message: ``OutOfMemoryError("command not allowed…")``); every other code
#: becomes a plain ``ResponseError(<the whole line>)`` WITH the code still first (``"MISCONF Redis is configured to save…"``). So
#: MISCONF is told by the CODE the server put first on the line: the first space-separated token of ``args[0]`` compared WHOLE (the
#: very cut ``parse_error`` makes), on a ``ResponseError`` of EXACTLY that type (a mapped subclass has already lost its code, so
#: its first word is not one). Never "contains" and never ``startswith``: a command error that merely QUOTES the word
#: (``ERR … MISCONF …``) or another code that begins with the same letters (``MISCONFX``) is a bug and must still surface.
#: An ``except`` clause cannot take a predicate, so EVERY site asks :func:`_is_redis_loss` — ``except Exception`` + re-raise when it
#: says no (heartbeat thread, per-command handler, handshake) or a direct call (``_consume_until_lost``). Do not write
#: ``except _REDIS_LOSS_EXCEPTIONS`` / ``isinstance(…, _REDIS_LOSS_EXCEPTIONS)`` next to it. Known limit: a redis-py ``pipeline``
#: rewrites the message ("Command # N (…) of pipeline caused error: …"), so MISCONF raised out of one is NOT recognised — none of
#: the sites above uses a pipeline; whoever adds one must classify before the pipeline wraps the error.
#:
#: Gói D D5 (J2, R98 — owner 02-12): the code-based half of the question now lives in ONE place, shared with the HTTP path —
#: ``app.database.is_redis_operational_refusal`` (OOM / READONLY by class, MISCONF / BUSY by the WHOLE first word on a plain
#: ``ResponseError``). ``-BUSY`` (a Lua script running too long) is now Redis loss here too: degrade, no worker exit — the
#: R98 decision. ``BUSYKEY`` / ``BUSYGROUP`` are command errors and still propagate. The local MISCONF-only predicate is gone
#: (two copies of one rule would drift); ``_REDIS_LOSS_EXCEPTIONS`` keeps its classes (locked by the class tests) and
#: :class:`RedisCallTimeout` stays here (``app.database`` cannot import it).
_REDIS_REFUSED_WRITE_EXCEPTIONS = (_redis_sync.exceptions.OutOfMemoryError, _redis_sync.exceptions.ReadOnlyError)
_REDIS_LOSS_EXCEPTIONS = (
    *REDIS_UNAVAILABLE_EXCEPTIONS,
    RedisUnavailableError,
    RedisCallTimeout,
    *_REDIS_REFUSED_WRITE_EXCEPTIONS,
)


def _is_redis_loss(exc: BaseException) -> bool:
    """The ONE question "is this failure Redis lost / refusing writes (⇒ degrade, no ACK, retry) rather than a programming error
    (⇒ propagate, worker exits)?" — asked by the handshake, the consumer, the per-command handler and the heartbeat thread.
    :data:`_REDIS_LOSS_EXCEPTIONS` (by class) OR an operational refusal by code (MISCONF / BUSY —
    :func:`app.database.is_redis_operational_refusal`, the same predicate the HTTP path uses)."""
    return isinstance(exc, _REDIS_LOSS_EXCEPTIONS) or is_redis_operational_refusal(exc)


async def _handshake(*, first: bool):
    """SUBSCRIBE → register → open the gate, each step bounded. Returns the listening pubsub, or ``None`` when Redis
    did not answer (nothing opened). ``first``: the startup handshake uses ``register_socket_worker`` (fresh id, as
    before E2); a recovery re-registers the same id."""
    gate = _socket_gate
    async with gate.transition_lock():
        pubsub = None
        try:
            pubsub = await _within(subscribe_force_disconnect(), _RESUBSCRIBE_TIMEOUT, timeout_exc=RedisCallTimeout)
            if first:
                started = time.monotonic()
                await _within(register_socket_worker(), _RESUBSCRIBE_TIMEOUT, timeout_exc=RedisCallTimeout)
            else:
                started = await _within(
                    _register_current_worker(), _RESUBSCRIBE_TIMEOUT, timeout_exc=RedisCallTimeout
                )
        except Exception as exc:
            if not _is_redis_loss(exc):
                raise  # not Redis loss (a bug, a builtin error): propagates exactly as before
            log.warning(
                "Force-disconnect subscribe/register failed — Socket.IO stays refused on this worker",
                worker_id=_worker_id,
                error_type=type(exc).__name__,
                action="socket.enforcement_handshake_failed",
            )
            if pubsub is not None:
                await _close_pubsub_quietly(pubsub)
            return None
        gate.open(started)
    if RATE_LIMIT_SCRIPT_SHA is None:
        await load_rate_limit_script()  # never raises (logs)
    if not first:
        log.warning(
            "Socket enforcement restored: subscribed + registered, Socket.IO connects accepted again",
            worker_id=_worker_id,
            action="socket.enforcement_restored",
        )
    return pubsub


async def _consume_until_lost(pubsub) -> str:
    """Run the consumer until it ends or a degradation is signalled (heartbeat thread). Returns the reason."""
    gate = _socket_gate
    consume = asyncio.ensure_future(consume_force_disconnect(pubsub))
    signal = asyncio.ensure_future(gate.degrade_event().wait())
    try:
        done, _ = await asyncio.wait({consume, signal}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (consume, signal):
            if not task.done():
                task.cancel()
                task.add_done_callback(_reap)
    if consume in done:
        if consume.cancelled():
            return "subscriber_cancelled"
        exc = consume.exception()
        if exc is not None and not _is_redis_loss(exc):
            # R22 (Codex T2): a programming error in the consumer is NOT "Redis lost" — re-raise so the supervisor dies and
            # the worker exits (fail-closed), instead of degrading and re-subscribing around the bug forever.
            raise exc
        return "subscriber_ended:" + (type(exc).__name__ if exc else "returned")
    return "requested:" + str(gate.degrade_reason)


async def run_force_disconnect_supervisor(pubsub=None):
    """Per-worker supervisor (E2) — replaces "subscriber died ⇒ os._exit". Never returns; cancelled at shutdown.

    ``pubsub``: the listening pubsub of a successful startup handshake, or ``None`` (Redis down at startup ⇒ start
    degraded). Loop: consume until lost ⇒ ``enter_degraded_mode`` ⇒ re-handshake with exponential back-off
    (``_RESUBSCRIBE_MIN_S`` … ``_RESUBSCRIBE_MAX_S``) until Redis answers."""
    backoff = _RESUBSCRIBE_MIN_S
    while True:
        if pubsub is None:
            pubsub = await _handshake(first=False)
            if pubsub is None:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, _RESUBSCRIBE_MAX_S)
                continue
            backoff = _RESUBSCRIBE_MIN_S
        reason = await _consume_until_lost(pubsub)
        pubsub = None
        await enter_degraded_mode(reason)


async def start_socket_enforcement() -> asyncio.Task:
    """Lifespan startup (E2): NEVER raises because Redis is unreachable.

    Attach the gate to this loop, try the readiness handshake once (bounded), start the heartbeat thread, and start
    the supervisor — which consumes when the handshake succeeded, or keeps re-trying while Socket.IO stays refused.
    Returns the supervisor task (the lifespan cancels it at shutdown)."""
    global _worker_id
    _socket_gate.attach(asyncio.get_running_loop())
    pubsub = await _handshake(first=True)
    if not _worker_id:
        _worker_id = uuid.uuid4().hex  # the heartbeat thread needs an id even when the handshake failed
    if pubsub is None:
        log.error(
            "❌ Redis unreachable at startup — backend starts DEGRADED: Socket.IO refused on this worker,"
            " Redis-backed requests answer 503; reconnecting automatically",
            worker_id=_worker_id,
            action="socket.enforcement_started_degraded",
        )
    # Heartbeat runs in a DEDICATED THREAD so it survives event-loop stalls (a stalled worker stays in the ACK set
    # but can't ACK → fail-closed). Paused until the gate opens.
    start_heartbeat_thread()
    return asyncio.create_task(run_force_disconnect_supervisor(pubsub))


def stop_socket_enforcement_gate() -> None:
    """Lifespan shutdown: back to the module default (no loop, not ready)."""
    _socket_gate.reset()


# =====================================================================
# F128 / F134: password-change flag — DB read + per-worker watchdog
# =====================================================================


async def _users_pending_password_change(user_ids, db=None) -> set:
    """The subset of ``user_ids`` whose flag blocks (``password_change_required_sql``).
    Uses ``db`` when given (``_session_refusal_reason``'s transaction), else a
    session of its own. No ids ⇒ no query. A DB error RAISES: callers decide
    (revalidate: refuse; watchdog: bounded staleness)."""
    ids = sorted({int(uid) for uid in user_ids})
    if not ids:
        return set()
    stmt = select(models.User.id).where(
        models.User.id.in_(ids), password_change_required_sql()
    )
    if db is not None:
        return set((await db.execute(stmt)).scalars().all())
    async with AsyncSessionLocal() as own:
        return set((await own.execute(stmt)).scalars().all())


def _local_participants() -> list:
    """The ONE source of "the sockets of THIS worker" (S-SD B2.1, CLAUDE.md §7): a snapshot of
    ``(Socket.IO sid, Engine.IO sid)`` pairs of the default namespace held by THIS process.

    Socket.IO sid (first element) is the ONLY id ``sio.disconnect`` / ``sio.get_session`` / ``emit(to=...)`` accept;
    the Engine.IO sid (second) must never be passed to them (the Engine.IO socket table is keyed by Engine.IO sids —
    the pre-S-SD shutdown and the monitoring page used those by mistake). Local by construction: the Redis client manager
    keeps no list of the other workers' sockets."""
    return list(sio.manager.get_participants("/", None))


async def _local_socket_users() -> dict:
    """``{sid: user_id}`` of the sockets connected to THIS worker. A sid with no
    ``user_id`` yet is mid-``connect`` (S1 judges it) and is skipped; one that
    left meanwhile is skipped too."""
    out = {}
    for sid, _ in _local_participants():
        try:
            session = await sio.get_session(sid)
        except KeyError:
            continue
        user_id = (session or {}).get("user_id")
        if user_id:
            out[sid] = user_id
    return out


async def _password_change_sweep() -> int:
    """ONE watchdog pass: read the flags of this worker's socket users, then
    notify and cut every socket of a flagged user. Raises on any failure
    (unreadable flags, a cut that fails) — the loop decides; its deadline,
    not this function, bounds how long the loop waits for it. Returns the
    number of sockets cut."""
    socket_users = await _local_socket_users()
    pending = await _users_pending_password_change(socket_users.values())
    cut = 0
    for sid, user_id in socket_users.items():
        if user_id in pending:
            await _notify_and_cut_password_change(sid)
            cut += 1
    if cut:
        log.warning(
            "Password-change watchdog: cut sockets of flagged users",
            disconnected=cut,
            user_ids=sorted(pending),
            action="socket.password_change_watchdog_cut",
        )
    return cut


#: R10 (owner 26-11) — FIXED contract with the browser (package C; do not rename): sent ONLY by the Redis-degraded cut
#: (``enter_degraded_mode``), right before each socket is disconnected, so the browser just reconnects instead of treating
#: the cut as a revocation (``/session-refresh``, typed forms lost). Revocation cuts (session revoke, offboarding, password
#: change, the password-change watchdog) NEVER send it — a revoked browser must not read its cut as transient.
REALTIME_SUSPENDED_EVENT = "realtime_suspended"
REALTIME_SUSPENDED_REDIS_PAYLOAD = {"reason": "redis_unavailable"}
#: s the notices of one cut may take, ALL sockets together (they are sent concurrently). Past it, the pending notices are
#: cancelled and every socket is cut anyway — inside the caller's budget. Shared by the Redis-degraded cut
#: (``realtime_suspended``) and the shutdown cut (``server_shutdown``, S-SD).
_SUSPEND_NOTICE_BUDGET = 1.0

#: S-SD (owner 16-12, question 2): the shutdown notice keeps its CURRENT wording (English; rewording is debt 47) — only its
#: RECIPIENTS change: the sockets of the worker that is shutting down, never the other workers' (it used to be a
#: room-less emit through the Redis client manager, i.e. to EVERY worker's sockets).
SERVER_SHUTDOWN_EVENT = "server_shutdown"
SERVER_SHUTDOWN_PAYLOAD = MappingProxyType({"message": "Server is restarting. Please refresh in a moment."})


class _CutPass:
    """Ledger of the child tasks (one notice per socket) spawned by ONE cut pass — S-SD Đ1 / SD-4e.

    The owner of SD-4e is :meth:`seal`, called SYNCHRONOUSLY in the ``finally`` of :func:`_cut_within` — so at the
    instant ``_cut_within`` returns or raises (done, budget overrun, or its caller cancelled) every child task is
    already ``done()`` or has a pending cancel request (``cancelling() > 0``), and none can be spawned afterwards.
    ``_within`` deliberately does not wait for the task it cancels; a ``finally`` INSIDE that task would only run one
    loop turn later — after the promised instant.

    ``phase`` (SD-4d): ``"lock_wait"`` until the pass holds the transition lock (shutdown only), then ``"cut"``."""

    __slots__ = ("_tasks", "_sealed", "spawned_after_seal", "phase")

    def __init__(self, phase: str = "cut") -> None:
        self._tasks: list = []
        self._sealed = False
        self.spawned_after_seal = 0
        self.phase = phase

    @property
    def tasks(self) -> tuple:
        return tuple(self._tasks)

    def spawn(self, coro) -> Optional[asyncio.Task]:
        """Start ``coro`` as a child task of this pass. Sealed ⇒ the coroutine is closed unstarted and ``None`` is
        returned (SD-4e (b): nothing is spawned after the pass ended)."""
        if self._sealed:
            coro.close()
            self.spawned_after_seal += 1
            return None
        task = asyncio.ensure_future(coro)
        self._tasks.append(task)
        return task

    def seal(self) -> None:
        """Synchronous, idempotent: no more spawns; every child task not yet done gets a cancel request NOW."""
        if self._sealed:
            return
        self._sealed = True
        for task in self._tasks:
            if not task.done():
                task.cancel()
                task.add_done_callback(_reap)


async def _notify_local(sids, event: str, payload, cut_pass: _CutPass) -> None:
    """Best effort: emit ``event`` to each LOCAL socket in ``sids``, concurrently, waiting at most
    :data:`_SUSPEND_NOTICE_BUDGET` for all of them. Never raises for a failing / slow socket (logged); never waits past the
    budget (pending emits are cancelled, not awaited). Child tasks are spawned through ``cut_pass`` so the caller's
    :func:`_cut_within` cancels whatever is left the instant it ends (SD-4e).

    ``to=<Socket.IO sid>`` + ``ignore_queue=True``: a LOCAL emit straight onto that socket's engine.io queue — never
    through the Redis client manager (down during a degradation; and during a shutdown it would reach the OTHER
    workers' sockets — S-SD)."""
    if not sids:
        return

    async def _one(sid):
        await sio.emit(event, dict(payload), to=sid, ignore_queue=True)

    tasks = [task for task in (cut_pass.spawn(_one(sid)) for sid in sids) if task is not None]
    if not tasks:
        return
    done, pending = await asyncio.wait(tasks, timeout=max(0.0, _SUSPEND_NOTICE_BUDGET))
    for task in pending:
        task.cancel()
        task.add_done_callback(_reap)
    failed = sum(1 for t in done if not t.cancelled() and t.exception() is not None)
    if pending or failed:
        log.warning(
            "Local socket notice not sent to every socket; cutting anyway",
            notice=event,
            sockets=len(sids),
            timed_out=len(pending),
            failed=failed,
            action=f"socket.{event}_notice_partial",
        )


async def _cut_every_local_socket(
    event: Optional[str] = None, payload=None, cut_pass: Optional[_CutPass] = None
) -> int:
    """Fail-closed: cut EVERY socket of this worker. Unbounded by itself — ONLY :func:`_cut_within` runs it, under its
    budget and with the ``_CutPass`` it seals (static lock K-CUT).

    ``event`` (R10 / S-SD): ``None`` ⇒ no notice (the password-change watchdog: no reason is known, and a security cut must
    not look transient). The Redis-degraded cut passes :data:`REALTIME_SUSPENDED_EVENT`, the shutdown cut
    :data:`SERVER_SHUTDOWN_EVENT`: every socket first gets the notice (best effort, :func:`_notify_local`), THEN every
    socket is disconnected — whatever the notices did. Per socket the notice is enqueued before its DISCONNECT packet.

    ``sio.disconnect(<Socket.IO sid>, ignore_queue=True)``: local only — a socket that left between the snapshot and the
    cut produces no Redis command (``can_disconnect`` would publish one for a sid it does not hold)."""
    if cut_pass is None:
        cut_pass = _CutPass()  # direct call (tests only — K-CUT); nothing seals it
    sids = [sid for sid, _ in _local_participants()]
    if event is not None:
        try:
            await _notify_local(sids, event, payload if payload is not None else {}, cut_pass)
        except Exception as exc:  # cancellation (caller's budget) is not caught
            log.warning(
                "Local socket notice failed; cutting anyway",
                notice=event,
                error_type=type(exc).__name__,
                action=f"socket.{event}_notice_failed",
            )
    for sid in sids:
        await sio.disconnect(sid, ignore_queue=True)
    return len(sids)


async def _cut_within(
    budget: float,
    *,
    event: Optional[str] = None,
    payload=None,
    lock: Optional[asyncio.Lock] = None,
    cut_pass: Optional[_CutPass] = None,
) -> int:
    """THE one bounded cut of every local socket (Đ1): the Redis-degraded cut, the password-change watchdog's fail-closed
    cut and the shutdown cut all go through here.

    ``lock`` given (shutdown, V1): the pass takes it INSIDE the budget — one deadline covers waiting for the lock, the
    notices and the cut (SD-4a); a pass that times out while still waiting never cuts anything (SD-4c).

    Returns the number of sockets cut; raises ``TimeoutError`` past ``budget`` (the cut is cancelled, not awaited — see
    :func:`_within`) or the cut's own error. Whatever happens — done, overrun, or the CALLER cancelled — ``seal()`` runs
    in ``finally`` before this returns / raises: every child task of the pass has a cancel request at that instant."""
    if cut_pass is None:
        cut_pass = _CutPass()

    async def _run() -> int:
        if lock is None:
            cut_pass.phase = "cut"
            return await _cut_every_local_socket(event, payload, cut_pass)
        async with lock:
            cut_pass.phase = "cut"
            return await _cut_every_local_socket(event, payload, cut_pass)

    try:
        return await _within(_run(), budget)
    finally:
        cut_pass.seal()


async def shutdown_local_sockets() -> bool:
    """S-SD: the lifespan's shutdown cut of THIS worker's sockets — notified (:data:`SERVER_SHUTDOWN_EVENT`, local) then
    disconnected by Socket.IO sid, under the transition lock, ALL within ``_DEGRADE_CUT_BUDGET`` (SD-4a).

    Never touches the Redis client manager: nothing of a worker's shutdown reaches another worker's users (SD-1, SD-5).
    Does NOT close the gate (``close()`` pauses the heartbeat; uvicorn already stopped accepting connections).

    ``True`` ⇔ every local socket was cut. ``False`` ⇔ the budget ran out (while waiting for the lock: nothing was
    notified or cut — SD-4c) or the cut failed: the caller must then NOT deregister the worker (SD-4b; its heartbeat key
    expires instead, as after ``os._exit``). Cancellation is not caught."""
    cut_pass = _CutPass(phase="lock_wait")
    try:
        cut = await _cut_within(
            _DEGRADE_CUT_BUDGET,
            event=SERVER_SHUTDOWN_EVENT,
            payload=SERVER_SHUTDOWN_PAYLOAD,
            lock=_socket_gate.transition_lock(),
            cut_pass=cut_pass,
        )
    except Exception as exc:  # TimeoutError of the budget, or a failing cut; CancelledError is NOT caught
        log.warning(
            "Shutdown: local sockets not proven cut within the budget; worker stays registered until its heartbeat expires",
            worker_id=_worker_id,
            phase=cut_pass.phase,
            error_type=type(exc).__name__,
            action="socket.shutdown_cut_timeout",
        )
        return False
    log.info(
        "Shutdown: every local socket notified then cut",
        worker_id=_worker_id,
        disconnected=cut,
        action="socket.shutdown_cut_done",
    )
    return True


async def shutdown_socket_layer(*supervised_tasks) -> bool:
    """S-SD: the lifespan's whole Socket.IO shutdown, in the order SD-3 requires — cut the local sockets FIRST (the
    supervisor still consumes and ACKs revocations meanwhile), THEN cancel the supervisor / watchdog tasks, stop the
    heartbeat thread, and deregister — the last ONLY when the cut was proven done (SD-4b: a worker still holding sockets
    must stay in the ACK set until its heartbeat expires). Returns the cut result."""
    cut_ok = await shutdown_local_sockets()
    for task in supervised_tasks:
        if task is not None:
            task.cancel()
    stop_heartbeat_thread()
    if cut_ok:
        # Bounded: Redis may be the reason we are shutting down (E2).
        await asyncio.wait_for(deregister_socket_worker(), timeout=3.0)
    else:
        log.warning(
            "Shutdown: worker NOT deregistered (local sockets not proven cut); its heartbeat key expires instead",
            worker_id=_worker_id,
            action="socket.shutdown_deregister_skipped",
        )
    return cut_ok


def _reap(task: asyncio.Task) -> None:
    """Done-callback of a task the watchdog stopped waiting for: collect its
    outcome so it is never reported as 'exception was never retrieved'."""
    if not task.cancelled():
        task.exception()


async def _within(coro, timeout: float, *, timeout_exc: type = TimeoutError):
    """Run ``coro`` as its own task and wait AT MOST ``timeout`` seconds.

    On timeout the task is cancelled and NOT awaited: a coroutine that delays
    or swallows its cancellation (a slow ``finally``, a driver that ignores
    it) cannot hold the caller — unlike ``asyncio.timeout``, whose exit waits
    for the cancelled code to finish. Returns the result, re-raises the
    task's exception, or raises ``timeout_exc`` (default ``TimeoutError``; :class:`RedisCallTimeout` around a Redis call)."""
    task = asyncio.ensure_future(coro)
    try:
        done, _ = await asyncio.wait({task}, timeout=max(0.0, timeout))
    except asyncio.CancelledError:
        task.cancel()
        task.add_done_callback(_reap)
        raise
    if task in done:
        return task.result()
    task.cancel()
    task.add_done_callback(_reap)
    raise timeout_exc(f"not done within {timeout:.3f}s")


async def password_change_watchdog():
    """Per-worker loop (F134/F135), started by the lifespan next to the
    force-disconnect supervisor: if it ends, the lifespan exits the worker
    (``os._exit``) and Gunicorn restarts it. It reads the flags from the DB, not
    Redis, so a Redis outage does not end it (E2 left this exit unchanged: it
    fires only when cutting every local socket overran its budget).

    BOUND (``_PWD_WATCHDOG_BOUND`` = 120 s): a flag committed at ``t`` gets
    every local socket of that user cut by ``max(t, v) + MAX_STALE +
    CUT_BUDGET`` — ``v`` = when the socket became visible to a pass (its
    session saved, after S1) — or this loop ends (worker exit).

    How it holds whatever a pass or a cut does (slow, failing, never
    returning, delaying or swallowing its cancellation):
    - ``last_ok`` = the START of the last pass that completed (its read ran
      after that instant); ``deadline = last_ok + MAX_STALE``;
    - while fresh, no wait ends after the deadline and the loop waits for a
      pass only until the deadline (``_within`` — it never waits on the
      cancelled pass);
    - at the deadline every local socket is cut, waited for at most
      ``CUT_BUDGET``; not done ⇒ ``TimeoutError`` ends the loop;
    - once stale, a recovery pass runs every interval with an interval's
      budget; each failure cuts every socket again (a socket that connected
      meanwhile lives at most ``2 × INTERVAL + CUT_BUDGET``).

    SCOPE: the bound is in time the worker's event loop RUNS. A loop blocked
    by synchronous code runs nothing — this watchdog, the lifespan's exit,
    and every socket emit alike; once it runs again the overdue deadline is
    handled at the next step, but emits already queued may run first. A
    wall-clock bound regardless of the loop needs an independent thread
    (``os._exit``) — not built (owner decision).
    """
    loop = asyncio.get_running_loop()
    last_ok = loop.time()
    log.info(
        "Password-change watchdog running",
        worker_id=_worker_id,
        interval_s=_PWD_WATCHDOG_INTERVAL,
        max_stale_s=_PWD_WATCHDOG_MAX_STALE,
        cut_budget_s=_PWD_WATCHDOG_CUT_BUDGET,
    )
    while True:
        deadline = last_ok + _PWD_WATCHDOG_MAX_STALE
        now = loop.time()
        if now < deadline:
            await asyncio.sleep(min(_PWD_WATCHDOG_INTERVAL, deadline - now))
            pass_end = deadline
        else:
            # Stale: every local socket was cut at the end of the last turn.
            await asyncio.sleep(_PWD_WATCHDOG_INTERVAL)
            pass_end = loop.time() + _PWD_WATCHDOG_INTERVAL
        start = loop.time()
        if start < pass_end:
            try:
                await _within(_password_change_sweep(), pass_end - start)
                last_ok = start
                continue
            except Exception as exc:  # TimeoutError included; cancel is not
                log.warning(
                    "Password-change watchdog pass failed",
                    stale_s=round(loop.time() - last_ok, 1),
                    error_type=type(exc).__name__,
                    action="socket.password_change_watchdog_pass_failed",
                )
        if loop.time() >= deadline:
            log.error(
                "Password-change watchdog: no pass read the flags within the"
                " bound; cutting every local socket",
                stale_s=round(loop.time() - last_ok, 1),
                action="socket.password_change_watchdog_fail_closed",
            )
            n = await _cut_within(_PWD_WATCHDOG_CUT_BUDGET)
            log.error(
                "Password-change watchdog: every local socket cut",
                disconnected=n,
                action="socket.password_change_watchdog_cut_all_done",
            )

async def force_disconnect_user_strict(
    user_ids, *, timeout: float = _ACK_TIMEOUT, notify: bool = False
) -> str:
    """ENFORCEMENT: publish ONE force-disconnect command for the whole batch and
    BLOCK until every required worker ACKs, else raise (fail-closed). Redis
    PUBLISH only reports how many subscribers RECEIVED the message — not that
    they processed it — so we require explicit per-worker ACKs. A single batched
    command bounds the admin request to ONE timeout regardless of batch size.

    ``notify=True`` only for the post-commit revoke-all
    (``_enforce_user_revocation``); offboarding keeps the command unchanged."""
    if isinstance(user_ids, int):
        user_ids = [user_ids]
    user_ids = list(user_ids)
    if not user_ids:
        return ""
    targets = {"user_ids": user_ids}
    if notify:
        targets["notify"] = True
    return await _publish_force_disconnect_strict(
        targets,
        timeout=timeout,
        label="force_disconnect_user_strict",
        log_ctx={"user_ids": user_ids},
    )


async def force_disconnect_sessions_strict(
    sessions, *, timeout: float = _ACK_TIMEOUT
) -> str:
    """ENFORCEMENT (F108): ONE command naming the revoked sessions
    ``[(session_id, jti), ...]``; every live worker notifies and disconnects the
    sockets of ``session_room(session_id)`` and ACKs. Same ACK contract as
    ``force_disconnect_user_strict``: raises unless EVERY required worker ACKs."""
    sessions = [[session_id, jti] for session_id, jti in sessions]
    if not sessions:
        return ""
    return await _publish_force_disconnect_strict(
        {"sessions": sessions},
        timeout=timeout,
        label="force_disconnect_sessions_strict",
        log_ctx={"session_ids": [session_id for session_id, _ in sessions]},
    )


async def force_password_change_cut_strict(
    user_ids, *, timeout: float = _ACK_TIMEOUT
) -> str:
    """ENFORCEMENT (F128 S2): ONE command naming ``user_ids``; every live worker
    notifies then cuts those users' sockets and ACKs. Same ACK contract as
    ``force_disconnect_user_strict``: raises unless EVERY required worker ACKs."""
    user_ids = list(user_ids)
    if not user_ids:
        return ""
    return await _publish_force_disconnect_strict(
        {"password_change_user_ids": user_ids},
        timeout=timeout,
        label="force_password_change_cut_strict",
        log_ctx={"user_ids": user_ids},
    )


async def enforce_password_change_cut(user_id: int) -> bool:
    """F128 S2, post-commit: cut every socket of ``user_id`` on every live worker.

    True ONLY when every required worker ACKed. Anything else is logged as NOT
    confirmed and returns False — never reported as done. Never raises: the
    flag is committed and stays the source of truth; connect refuses the user,
    and the watchdog cuts a surviving socket about one interval later while
    flags are readable, within ``_PWD_WATCHDOG_BOUND`` at worst.
    """
    try:
        await force_password_change_cut_strict([user_id])
    except Exception as exc:
        socket_emit_failures_total.labels(event_type="password_change_cut").inc()
        log.error(
            "Password change: socket cut NOT confirmed; the flag stands and the"
            " watchdog cuts surviving sockets",
            user_id=user_id,
            error_type=type(exc).__name__,
            action="socket.password_change_cut_unconfirmed",
        )
        return False
    log.info(
        "Password change: sockets cut on every live worker (ACK-confirmed)",
        user_id=user_id,
        action="socket.password_change_cut_confirmed",
    )
    return True


async def _publish_force_disconnect_strict(
    targets: dict, *, timeout: float, label: str, log_ctx: dict
) -> str:
    """The ONE publish-and-await-every-ACK loop behind both strict commands."""
    command_id = uuid.uuid4().hex
    ack_key = _ACK_PREFIX + command_id
    # Snapshot required workers BEFORE publishing. Workers that start AFTER are
    # not required to ACK (they hold no sockets predating the command).
    required = await _required_workers()
    if not required:
        # No worker alive → cannot guarantee enforcement → fail-closed.
        raise RuntimeError("No live socket workers to enforce force-disconnect")
    payload = json.dumps({"command_id": command_id, **targets})
    await redis_client.publish(FORCE_DISCONNECT_CHANNEL, payload)
    try:
        max_polls = max(1, int(math.ceil(timeout / _ACK_POLL)))
        acked = set()
        for _ in range(max_polls):
            acked = set(await redis_client.smembers(ack_key))
            if required <= acked:
                break
            await asyncio.sleep(_ACK_POLL)
        missing = required - acked
        if missing:
            log.error(
                f"{label}: ACK timeout",
                command_id=command_id,
                missing=list(missing),
                **log_ctx,
            )
            raise TimeoutError(
                f"Force-disconnect not ACKed by workers: {sorted(missing)}"
            )
        log.info(
            f"{label} OK",
            workers=len(required),
            **log_ctx,
        )
        return command_id
    finally:
        try:
            await redis_client.delete(ack_key)
        except Exception:
            pass


# === F3 (gộp vá gấp 10-12-2026, owner câu 3): ``data_updated`` phát TOÀN CỤC không mang trường cá nhân ===
# Handler dưới đây là nơi DUY NHẤT sự kiện miền ``data.updated`` thành ``sio.emit("data_updated", …)``.
# Lời phát KHÔNG có ``room`` ⇒ MỌI socket nhận, kể cả Cộng tác viên, BẤT KỂ ``SOCKET_SCOPED_EMIT``. Trước bản
# vá, ``user_service`` gửi kèm ``username`` (CTV thường dùng SĐT), ``full_name``, ``role``, ``unit_id``,
# ``status`` của tài khoản vừa tạo / sửa / xoá.
# Tầng chủ sở hữu của "gói phát toàn cục mang gì": :func:`data_updated_broadcast_payload`. Handler gửi KẾT QUẢ
# của nó, không bao giờ gửi ``event_data`` thô. Danh sách CHO PHÉP, fail-closed:
#   - vỏ: đúng bốn khoá ``DATA_UPDATED_ENVELOPE_KEYS``; khoá lạ ở mức trên bị bỏ (kể cả khi người gọi
#     ``dispatcher.dispatch`` thẳng, không qua ``user_service.emit_data_updated``);
#   - ``data``: chỉ loại tài nguyên có trong ``DATA_UPDATED_PAYLOAD_KEYS``, và chỉ các khoá liệt kê cho loại ấy.
#     Loại khác — ``user`` và mọi loại mới — KHÔNG có khoá ``data``.
# Giao diện chỉ đọc ``resource_type`` / ``operation`` / ``resource_id`` (``frontend/src/components/layouts/
# SocketHandler.tsx`` ``handleDataUpdated``) ⇒ tín hiệu tải lại giữ nguyên.
# Khoá: ``tests/security/test_websocket_security.py`` mục "F3 — data_updated" (socket thật).
# ⚠️ Hai đường phát thẳng ``"data_updated"`` KHÔNG đi qua đây (không qua sự kiện miền): ``routers/admin/roles.
# emit_policy_update`` (dữ liệu chính sách) và ``organization_service.emit_organization_updated`` (qua
# :func:`emit_to_all`). Không mang trường tài khoản (rà 10-12-2026) — đường MỚI phát tài khoản phải đi qua
# ``user_service.emit_data_updated``, không gọi ``sio.emit("data_updated", …)`` thẳng.
DATA_UPDATED_ENVELOPE_KEYS = ("resource_type", "operation", "resource_id", "timestamp")
DATA_UPDATED_PAYLOAD_KEYS = MappingProxyType({
    # ADM-032: đồng bộ tab khi thao tác giấy tờ hồ sơ (``routers/admissions._emit_admission_doc_mutation``).
    # Không có trường cá nhân. Thêm khoá vào ``data`` của đường ấy thì phải thêm vào đây, nếu không khoá mới
    # bị bỏ (fail-closed).
    "admission_profile": frozenset({"document_action", "doc_code"}),
})


def data_updated_broadcast_payload(event_data: dict) -> dict:
    """Gói ``data_updated`` được phép phát tới MỌI socket, dựng lại từ ``event_data`` theo danh sách cho phép.

    Chỉ chép bốn khoá vỏ. ``data`` chỉ có mặt khi ``resource_type`` là chuỗi có trong
    ``DATA_UPDATED_PAYLOAD_KEYS``, ``data`` là ``dict`` và còn ít nhất một khoá được phép sau khi lọc.
    Mọi ca khác (loại ``user``, loại mới, kiểu lạ) ⇒ không có khoá ``data``.
    """
    payload = {key: event_data.get(key) for key in DATA_UPDATED_ENVELOPE_KEYS}
    resource_type = event_data.get("resource_type")
    allowed_keys = DATA_UPDATED_PAYLOAD_KEYS.get(resource_type) if isinstance(resource_type, str) else None
    data = event_data.get("data")
    if allowed_keys and isinstance(data, dict):
        kept = {key: value for key, value in data.items() if key in allowed_keys}
        if kept:
            payload["data"] = kept
    return payload


async def emit_data_updated(event_data: dict, **kwargs):
    """
    Socket.IO handler for data.updated event.

    Args:
        event_data: Event payload with resource info
        **kwargs: Additional event data (ignored)
    """
    try:
        # Broadcast to all connected clients — F3: chỉ gói đã lọc (danh sách cho phép), không bao giờ ``event_data`` thô.
        payload = data_updated_broadcast_payload(event_data)
        await sio.emit("data_updated", payload)
        log.debug("Emitted data_updated event", resource=event_data.get("resource_type"))
    except Exception as e:
        log.error("Failed to emit data_updated event", error=str(e))


# Register handlers on module import
dispatcher.register(TransportEvents.USER_FORCE_LOGOUT, emit_force_logout)
dispatcher.register("data.updated", emit_data_updated)

log.info("✅ Event Dispatcher handlers registered", handlers=[
    f"{TransportEvents.USER_FORCE_LOGOUT} → emit_force_logout",
    "data.updated → emit_data_updated"
])
# =====================================================================
