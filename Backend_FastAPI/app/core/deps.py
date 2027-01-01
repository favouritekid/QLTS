# app/core/deps.py
from typing import Annotated, Any, AsyncIterator, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

import re

import casbin
import structlog

from .constants import UserRole, role_outranks
from fastapi import Cookie, Depends, Header, Path, Query, Request, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import PyJWTError as JWTError
from sqlalchemy import ColumnElement, false
from sqlalchemy.ext.asyncio import AsyncSession

import hmac

from .. import database, models, security  # ✅ THÊM IMPORT security
from ..config import settings
from ..models.admission_review import REVIEW_SCOPE_KINDS, REVIEW_SCOPE_LIST
from ..database import (
    RedisUnavailableError,
    redis_exists_or_raise,
    redis_get_or_raise,
    safe_redis_delete,
)
from ..services import user_service
from .password_change import (
    PASSWORD_CHANGE_REQUIRED_CODE,
    is_allowed_while_forced,
    password_change_required,
    route_key,
)
from ..utils.exceptions import (
    AccessStateUnavailable,
    AuthenticationError,
    BusinessRuleViolation,
    ConflictError,
    InvalidToken,
    PermissionDeniedError,
    ResourceNotFoundError,
    ServiceUnavailableError,
)
# ✅ IMPORT REPOSITORY FOR DEPENDENCY
from ..repositories.admission_config_repository import AdmissionConfigRepository
from ..schemas.collaborator import CollaboratorCreate
from ..schemas.kpi_planning import BatchOverrideRequest, KpiPlanPreview, MonthResetRequest


log = structlog.get_logger(__name__)


async def verify_intake_api_key(
    x_api_key: str = Header(None, alias="X-API-Key"),
) -> None:
    """Xác thực ``X-API-Key`` cho endpoint website lead intake công khai.

    - Key chưa cấu hình (env rỗng) → 503 (fail-closed, không mở toang).
    - Key thiếu/sai → 401 (so sánh hằng-thời-gian trên BYTES — tránh ``TypeError``
      của ``hmac.compare_digest`` với chuỗi non-ASCII từ header latin-1).

    Là FastAPI dependency nên chạy TRƯỚC thân hàm bọc ``@limiter.limit`` → 401/503
    xảy ra trước khi limiter đếm.
    """
    configured = settings.PUBLIC_INTAKE_API_KEY or ""
    if not configured:
        # ⚠️ Thông điệp công khai KHÔNG nêu tên biến môi trường: nó nói cho người
        # lạ biết chính xác cần dò cái gì, và xác nhận endpoint có tồn tại. Chi
        # tiết đi vào log nội bộ, caller chỉ thấy 503 chung.
        log.warning("public intake: api key not configured")
        raise ServiceUnavailableError()
    provided = x_api_key or ""
    if not hmac.compare_digest(provided.encode("utf-8"), configured.encode("utf-8")):
        raise AuthenticationError(detail="X-API-Key không hợp lệ.")

# =============================================================================
# MODULE EXPORTS (AUTHORIZATION_GUIDELINES.md v1.0)
# =============================================================================
__all__ = [
    # Authentication (Layer 1)
    "get_current_user",
    "get_logout_target",  # POST /auth/logout — signature + own DB rows, no Redis
    "parse_access_claims",  # Codex R1 (16-12): ONE access-claims check (logout today; get_current_user / socket = nợ)
    "AccessClaims",
    "get_current_active_user",
    "get_current_user_self_read",  # GET /api/users/me only (F133)
    "require_password_not_forced",
    "verify_intake_api_key",  # Public website lead intake (X-API-Key gate)

    # Authorization (Layer 2)
    "check_permission",
    "require_admin",
    "require_admin_or_manager",
    "require_any_staff",
    "require_roles",

    # Resource Access / IDOR (Layer 3)
    "get_lead_for_user",
    "get_notification_template_for_admin",
    "get_notification_rule_for_admin",
    "get_kpi_plan_for_user",  # Phase A6: KPI Planning IDOR
    "get_kpi_plan_with_deleted_for_user",  # chỉ cho đường đọc lịch sử kế hoạch
    "get_kpi_plan_month_for_user",  # Phase A6: KPI Planning IDOR
    "get_officer_dashboard_scope",
    "get_officer_distribution_scope",
    "get_criteria_access",
    "get_config_filter",
    "get_lead_list_filter",  # Phase 2.1
    "verify_criteria_visibility",  # Phase 6.5
    "verify_user_management_permission",
    "require_assignable_role",  # F154: vai MỚI phải thấp hơn vai người thao tác
    "verify_users_management_permission",  # F154 (Codex A2): bulk / sync — từng người đích qua cùng cổng
    "verify_users_sync_permission",  # F154 (Codex A2): /sync — + vai SẮP CÓ qua require_assignable_role

    # Organizational Unit IDOR — cờ allow_read_only THUỘC VỀ SERVER
    "get_organizational_unit_readonly",   # cổng ĐỌC (hardcode True)
    "get_organizational_unit_for_write",  # cổng GHI (hardcode False)
    "get_organizational_unit_for_user",   # lối gọi tầng service, KHÔNG phải dependency

    # Admission State Machine IDOR (State Machine Implementation)
    "get_admission_for_manager",  # Manager approve/reject
    "get_admission_for_admin_locked",  # Admin rollback — SELECT FOR UPDATE
    "get_admission_for_user",  # Officer resubmit
    "get_admission_for_fee_collection",  # Finance collection — SELECT FOR UPDATE
    "get_admission_for_user_read",  # Read-only fee-status / detail (no lock)

    # Admission Configuration Console IDOR
    "get_admission_path_for_user",  # Phase 1: Config Console

    # Phase 3 Multi-NV IDOR (GAP-13 v0.6)
    "get_choice_for_user",  # Officer scope: assigned profile choices
    "get_choice_for_manager",  # Manager scope: unit-level choices
    "get_backfill_exception_for_admin",  # Admin only — Q-P3-09

    # Collaborator System (Phase 1)
    "require_collaborator_role",
    "get_own_collaborator",
    "get_collaborator_for_user",
    "get_collaborator_for_read",  # Gói B lượt 5 — R74: cổng ĐỌC chi tiết CTV (Kế toán toàn trường)
    "get_lead_claim_for_review",

    # Drill-down IDOR (widget endpoints)
    "resolve_drill_down_officer_id",
    "resolve_kpi_plan_officer_id",

    # Data Classes
    "LogoutTarget",
    "DashboardScopeContext",
    "OfficerDashboardScope",  # alias for migration, remove later
    "LeadListFilter",

    # Standard Aliases (Phase 2.2)
    "CasbinAuth",
    "RequireAdmin",
    "RequireManager",
    "RequireStaff",
]

# ✅ SECURITY FIX: Keep OAuth2 scheme for backwards compatibility, but make it optional
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def _pick_access_token(
    access_token_cookie: Optional[str],
    authorization: Optional[str],
    token_from_oauth: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """The access token a request carries, and where it came from.

    ONE precedence for every dependency that authenticates an access token
    (``get_current_user``, ``get_logout_target``): the httpOnly cookie first
    (browsers), then ``Authorization: Bearer``, then the OAuth2 scheme.
    """
    if access_token_cookie:
        return access_token_cookie, "cookie"
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ")[1], "header"
    if token_from_oauth:
        return token_from_oauth, "oauth_scheme"
    return None, None


async def get_current_user(
    request: Request,  # ← PHASE 2: Add request to access enforcer
    access_token_cookie: Optional[str] = Cookie(None, alias="access_token"),
    authorization: Optional[str] = Header(None),
    token_from_oauth: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(database.get_db)
) -> models.User:
    """
    ✅ SECURITY FIX: Dependency to get current user from JWT token.

    Priority for token source (most secure first):
    1. httpOnly cookie (access_token) - RECOMMENDED for browser requests
    2. Authorization header (fallback for API clients & backwards compatibility)

    Checks: JWT validity, access-JTI blacklist, user existence, user global
    blacklist, and session validity (Redis `session:{r_jti}` corroborated by a
    non-revoked, non-expired DB session row — DB is the source of truth).
    An access-JTI or user global blacklist Redis cannot answer is a 503
    (`AccessStateUnavailable`), never a pass. A `session:{r_jti}` Redis cannot
    answer is neither a miss nor a pass: the DB row decides (STEP 4b).

    Does NOT gate `User.status` — intentional. Recovery / self-service endpoints
    (change-password, secure-account, logout, sessions, trusted devices, MFA
    setup/disable, public config) must let an inactive user still authenticate
    here. `status` is enforced by `get_current_active_user` for business APIs
    and by the token-issuance gate in /login, /verify-mfa and /refresh.

    DOES gate `User.password_reset_required` (F128), as the LAST step, once the
    token is fully verified: a flagged user gets 403 `PASSWORD_CHANGE_REQUIRED`
    on every route except `password_change.ALLOWED_ROUTES`. Here and not in
    `get_current_active_user`: routes and IDOR dependencies that authenticate
    straight through this function, and every route written later, are covered
    without opting in.
    """
    credentials_exception = InvalidToken(detail="Could not validate credentials")

    # === ✅ SECURITY FIX: Read token from httpOnly cookie first ===
    token, token_source = _pick_access_token(
        access_token_cookie, authorization, token_from_oauth
    )

    if not token:
        log.warning("No authentication token provided (no cookie, header, or oauth)")
        raise credentials_exception

    log.debug(f"Token source: {token_source}")

    try:
        # ✅ BƯỚC 3: SỬA HÀM get_current_user

        # === STEP 1: DECODE TOKEN ===
        try:
            # Dùng hàm decode mới đã tạo trong security.py
            payload = security.decode_token(token)
        except InvalidToken as e:
            log.warning("JWT decoding error or token expired", error=str(e))
            raise credentials_exception

        username: str | None = payload.get("sub")
        access_jti: str | None = payload.get("jti")
        refresh_jti: str | None = payload.get("r_jti")  # <-- Lấy JTI của Refresh Token
        token_type: str = payload.get("type", "access")

        if (
            username is None
            or access_jti is None
            or refresh_jti is None  # <-- Kiểm tra cả refresh_jti
            or token_type != "access"
        ):
            log.warning(
                "Token missing critical claims (sub, jti, r_jti, or wrong type)",
                payload=payload,
            )
            raise credentials_exception

        # PR1 Commit 2: expose the live refresh jti (r_jti embedded in the
        # access token) on request.state so /api/sessions can resolve
        # is_current server-side without re-decoding the refresh cookie. Set
        # here, after r_jti is validated non-None, on every authed request.
        request.state.refresh_jti = refresh_jti

        # === STEP 2: CHECK ACCESS JTI BLACKLIST ===
        # (Kiểm tra xem chính Access Token này đã bị logout/xoay vòng chưa)
        # Strict read, same contract as STEP 3 below. ``blacklist:{access_jti}``
        # is what logout writes for the access token it authenticated
        # (``session_service.revoke_sessions_on_logout``), BEFORE its COMMIT:
        # when that COMMIT fails (the client got a 500) the DB row stays live
        # and only Redis says this token was logged out.
        #
        # - Redis did not answer (ConnectionError/TimeoutError, OPEN breaker)
        #   ⇒ ``AccessStateUnavailable`` (503). The lenient wrapper answered
        #   "not blacklisted" while the breaker was CLOSED, and the ``except``
        #   that followed swallowed the OPEN breaker's error: a logged-out
        #   token got through either way.
        # - Anything else (a Redis ``ResponseError``, a bug) ⇒ 500.
        # - Redis ANSWERED "blacklisted" ⇒ 401. Outside the try on purpose.
        #
        # The error logs carry the event/action and the exception CLASS; never
        # the JTI, the Redis key or the exception message (no user_id either:
        # the user is only read at STEP 3).
        try:
            is_jti_blacklisted = await redis_exists_or_raise(
                f"blacklist:{access_jti}", "auth.access_jti_blacklist"
            )
        except RedisUnavailableError:
            log.error(
                "Access deferred: access token blacklist unreadable",
                action="auth.access_state_unavailable",
            )
            raise AccessStateUnavailable() from None
        except Exception as exc:
            log.error(
                "Access refused: access token blacklist check failed",
                error_type=type(exc).__name__,
                action="auth.access_jti_blacklist_error",
            )
            raise HTTPException(
                status_code=500, detail="An unexpected error occurred"
            ) from None
        if is_jti_blacklisted:
            log.info(
                "Token validation failed: Access JTI found in blacklist",
                jti=access_jti,
            )
            raise credentials_exception

        # === STEP 3: GET USER & CHECK USER BLACKLIST ===
        user = await user_service.get_user_by_username(db, username=username)
        if user is None:
            log.warning("Token validation failed: User not found", username=username)
            raise credentials_exception

        # Strict read, same contract as ``/auth/refresh`` STEP 3.
        # ``user_blacklist:{id}`` is set by ``invalidate_all_sessions``; the DB
        # revoke that goes with it is only staged in the caller's transaction,
        # and a caller that rolls back or never commits leaves this key as the
        # ONLY record that every session of the user is dead.
        #
        # - Redis did not answer (ConnectionError/TimeoutError, OPEN breaker)
        #   ⇒ ``AccessStateUnavailable`` (503). The lenient wrapper answered
        #   "not blacklisted" while the breaker was CLOSED, and the DB fallback
        #   that ran once it was OPEN ("the user has SOME active session")
        #   passed the user too: a revoked user got through either way.
        # - Anything else (a Redis ``ResponseError`` such as NOPERM or
        #   WRONGTYPE, a bug) ⇒ 500: not an outage, so not the retryable 503.
        # - Redis ANSWERED "blacklisted" ⇒ 401. Outside the try on purpose.
        #
        # The error logs carry the event/action, user_id and the exception
        # CLASS; never the Redis key or the exception message.
        try:
            is_user_blacklisted = await redis_exists_or_raise(
                f"user_blacklist:{user.id}", "auth.user_blacklist"
            )
        except RedisUnavailableError:
            log.error(
                "Access deferred: user blacklist unreadable",
                user_id=user.id,
                action="auth.access_state_unavailable",
            )
            raise AccessStateUnavailable() from None
        except Exception as exc:
            log.error(
                "Access refused: user blacklist check failed",
                user_id=user.id,
                error_type=type(exc).__name__,
                action="auth.access_user_blacklist_error",
            )
            raise HTTPException(
                status_code=500, detail="An unexpected error occurred"
            ) from None
        if is_user_blacklisted:
            log.info(
                "Token rejected: User found in global blacklist (password changed?)",
                user_id=user.id,
            )
            raise credentials_exception

        # === STEP 4: CHECK SESSION VALIDITY (Redis cache + DB authoritative) ===
        # Redis is only a cache. A Redis `session:{jti}` hit can be STALE (an
        # invalidate_all_sessions cleanup miss) or a PHANTOM (Redis-only row with
        # no DB session, from the historical no-commit bug). Trusting it alone
        # lets a revoked/old access token resurrect once `user_blacklist` is
        # cleared by a later login. So: fast-reject on a clear Redis miss, then
        # ALWAYS corroborate against a non-revoked, non-expired DB session row
        # (the source of truth for revocation).
        #
        # Three answers, not two: "Redis could not answer" is not a miss. The
        # lenient read returned None for a connection/timeout error, i.e. a
        # clear miss ⇒ a 401 on every Redis blip (the client refreshes, and
        # logs the user out when that fails too), while an OPEN breaker's
        # error fell through to the DB. Now both mean "unreadable" ⇒ STEP 4b
        # decides. Not a pass either: STEP 4b runs on every path and admits
        # only a live, unexpired DB row of THIS user for THIS jti (a DB error
        # there is a 401), and the Redis-only records (``blacklist:{access_jti}``,
        # ``user_blacklist:{id}``) were ANSWERED at STEP 2/3 or the request
        # already stopped there (503/500).
        try:
            stored_user_id = await redis_get_or_raise(
                f"session:{refresh_jti}", "auth.session"
            )
            # True = hit, False = ANSWERED miss/mismatch (fast reject below)
            redis_session_ok = (
                bool(stored_user_id) and int(stored_user_id) == user.id
            )
        except RedisUnavailableError:
            log.warning(
                "Session cache unreadable; the DB row decides",
                user_id=user.id,
                action="auth.session_cache_unavailable",
            )
            redis_session_ok = None
        except InvalidToken:
            raise
        except Exception as e:
            log.error(
                "Redis Session check failed; relying on DB",
                refresh_jti=refresh_jti,
                error=str(e),
            )
            redis_session_ok = None

        if redis_session_ok is False:
            log.warning(
                "Token validation failed: Session not found in Redis (revoked?)",
                user_id=user.id,
                refresh_jti=refresh_jti,
            )
            raise credentials_exception

        # STEP 4b: authoritative DB cross-check (ALWAYS runs after a Redis hit
        # OR when Redis is unavailable). DB row must exist, be non-revoked and
        # non-expired (get_by_refresh_jti_and_user filters revoked_at IS NULL
        # AND expires_at > now).
        try:
            from app.repositories import SessionRepository

            db_session = await SessionRepository(db).get_by_refresh_jti_and_user(
                refresh_jti, user.id
            )
        except InvalidToken:
            raise
        except Exception as db_error:
            log.error(
                "DB session cross-check failed", jti=refresh_jti, error=str(db_error)
            )
            raise credentials_exception  # fail-closed
        if db_session is None:
            log.warning(
                "Session rejected: no non-revoked DB row (stale/phantom Redis)",
                user_id=user.id,
                refresh_jti=refresh_jti,
            )
            # Best-effort purge the stale/phantom Redis key so it can't resurrect.
            try:
                await safe_redis_delete(f"session:{refresh_jti}")
            except Exception:
                pass
            raise credentials_exception

        # === STEP 5: FORCED PASSWORD CHANGE (F128) ===
        # After every check above: an unverified token never learns the flag.
        if password_change_required(user) and not is_allowed_while_forced(request):
            raise _password_change_required_error(user, request)

        # ← PHASE 2: Auto-sync DB role to match Casbin (source of truth)
        # ⚠️ DISABLED (Phase 7): This was causing issues because:
        #    - get_highest_priority_role_from_casbin() checks g-rules for user:X
        #    - If no g-rules exist (which is our case), it returns "user"
        #    - This overwrites officer/manager roles set in DB!
        #
        # Current design: DB role IS the source of truth.
        # Casbin p-rules are defined for role:X (not user:X).
        # check_permission() uses role:{user.role} as subject.
        #
        # If you need per-user Casbin roles (g-rules), implement:
        #   1. Create g-rule when user is created/role changed
        #   2. OR keep DB as source of truth (current approach)

        # Expose the authenticated user on request.state so a PER-USER rate-limit
        # key (``get_user_id_key``) resolves to ``user_{id}`` instead of the client
        # IP. Prerequisite for flipping authenticated routes to per-user limiting:
        # the default per-IP key (get_client_ip = real client X-Real-IP) is correct
        # and non-spoofable, but it groups ALL staff behind one office NAT / VPN
        # egress IP into a single bucket — per-user keying avoids that collision.
        # The limiter decorator runs INSIDE the endpoint call (AFTER this
        # dependency), so the value is set in time.
        request.state.user = user

        return user

    except (JWTError, InvalidToken):
        # Đã log lỗi bên trong security.decode_token hoặc ở trên
        raise credentials_exception
    except (AccessStateUnavailable, HTTPException):
        # STEP 2/3's 503/500, already logged: turning them into the 401 below
        # would tell the client its token is bad, which nothing established.
        raise
    except Exception as e:
        # Bắt các lỗi chung khác
        log.error("Unhandled error in get_current_user", error=str(e), exc_info=True)
        raise credentials_exception


# =============================================================================
# LOGOUT: authenticate + resolve the caller's own sessions WITHOUT Redis
# =============================================================================


class LogoutTarget(NamedTuple):
    """What ``POST /auth/logout`` may revoke, resolved by ``get_logout_target``.

    ``sessions`` are LIVE ``user_session`` rows of ``user_id``. ``None`` means
    the DB could not be read: nothing is known to be revoked, and the router
    must not answer 204. ``access_jti`` / ``access_exp`` (Unix time) name the
    access token that PROVED its session, for its own blacklist entry; both are
    ``None`` when the logout rests on the refresh cookie alone (an access token
    that proves nothing belongs to no proven session and is never blacklisted)
    and when the DB could not be read.
    """

    user_id: Optional[int]
    access_jti: Optional[str]
    access_exp: Optional[int]
    sessions: Optional[List[models.UserSession]]


class _RefreshCookie(NamedTuple):
    """``sub`` and ``jti`` of a validly signed, unexpired refresh cookie."""

    sub: str
    jti: str


class AccessClaims(NamedTuple):
    """Identity claims of an ACCESS token, as ``parse_access_claims`` accepts them (the user lookup still follows)."""

    username: str
    access_jti: str
    refresh_jti: str
    access_exp: int


def parse_access_claims(payload: Mapping[str, Any]) -> Optional[AccessClaims]:
    """The identity claims of an already-decoded ACCESS token payload, else ``None`` (pure: no DB, no Redis).

    ONE answer to "do these claims name an access token's identity?" (Codex R1, owner chốt 16-12-2026). Today only
    the logout path (``_proving_access_claims``) asks it; ``get_current_user`` and socket auth still run their own
    checks (owner: a separate server-debt package moves them here — keep this name and signature).

    ``AccessClaims`` only when ALL hold, else ``None``:

    - ``type`` is EXACTLY ``"access"`` — a payload WITHOUT ``type`` is NOT an access token (no default);
    - ``sub``, ``jti`` and ``r_jti`` are each a NON-EMPTY ``str`` — a number, a list, ``""`` or a missing claim
      names nothing;
    - ``exp`` is an ``int`` and NOT a ``bool`` (``True`` is an ``int`` in Python).

    Signature and expiry are the caller's (``security.decode_token`` / ``decode_expired_token``): this function
    reads a payload, it proves nothing about where the payload came from.
    """
    if payload.get("type") != "access":
        return None
    username = payload.get("sub")
    access_jti = payload.get("jti")
    refresh_jti = payload.get("r_jti")
    access_exp = payload.get("exp")
    if not isinstance(username, str) or not username:
        return None
    if not isinstance(access_jti, str) or not access_jti:
        return None
    if not isinstance(refresh_jti, str) or not refresh_jti:
        return None
    if not isinstance(access_exp, int) or isinstance(access_exp, bool):
        return None
    return AccessClaims(username, access_jti, refresh_jti, access_exp)


def _signed_refresh_cookie(refresh_token: Optional[str]) -> Optional[_RefreshCookie]:
    """The refresh cookie, only if it is a validly SIGNED, unexpired ``refresh`` token carrying ``sub`` and ``jti``.

    ``create_refresh_token`` issues ``{sub, exp, jti, type}`` (``sub`` = username, as in the access token).
    """
    if not refresh_token:
        return None
    try:
        payload = security.decode_token(refresh_token)
    except InvalidToken:
        return None
    if payload.get("type") != "refresh":
        return None
    sub, jti = payload.get("sub"), payload.get("jti")
    if not isinstance(sub, str) or not sub or not isinstance(jti, str) or not jti:
        return None
    return _RefreshCookie(sub, jti)


def _proving_access_claims(
    token: Optional[str], cookie: Optional[_RefreshCookie]
) -> Optional[AccessClaims]:
    """Claims of an access token that can PROVE its session, else ``None`` (pure: no DB, no Redis).

    Signature and expiry (``security.decode_token``), then the claims through ``parse_access_claims`` — the SAME
    check on both decode paths: ``type`` written as ``"access"`` (missing ⇒ proves nothing), ``sub`` / ``jti`` /
    ``r_jti`` non-empty strings, an integer (non-bool) ``exp``. F62: a token whose ONLY defect is expiry
    (``security.decode_expired_token`` — signature still verified) and whose claims pass that same check proves its
    session only together with a validly signed, unexpired refresh cookie whose ``jti`` IS the token's ``r_jti`` —
    possession of that session's refresh credential, which can already mint new tokens.
    """
    if not token:
        return None
    expired = False
    try:
        payload = security.decode_token(token)
    except InvalidToken:
        # F62: the access cookie outlives its JWT (max_age = refresh_ttl), so a
        # browser left idle past 15 minutes logs out with an EXPIRED access token.
        payload = security.decode_expired_token(token)
        if payload is None:
            return None
        expired = True

    claims = parse_access_claims(payload)
    if claims is None:
        return None
    if expired and (cookie is None or cookie.jti != claims.refresh_jti):
        return None
    return claims


async def get_logout_target(
    access_token_cookie: Optional[str] = Cookie(None, alias="access_token"),
    authorization: Optional[str] = Header(None),
    token_from_oauth: Optional[str] = Depends(oauth2_scheme),
    refresh_token_cookie: Optional[str] = Cookie(None, alias="refresh_token"),
    db: AsyncSession = Depends(database.get_db),
) -> LogoutTarget:
    """Authenticate a logout and resolve the sessions it may end, reading no Redis.

    Not ``get_current_user``: that refuses with 503 whenever Redis cannot answer
    the user-blacklist read, which is right for every endpoint that GRANTS
    something. A logout only ENDS sessions — the most a credential holder can
    do here is end its own — so two checks are enough, and neither needs Redis.

    ONE rule (owner chốt 15-12-2026, extending F62 — UR1-1):

    1. An access token PROVES its session when it decodes by SIGNATURE and
       expiry (``security.decode_token``) and its claims pass
       ``parse_access_claims`` — ``type`` WRITTEN as ``"access"`` (a token
       without ``type`` proves nothing), ``sub`` / ``jti`` / ``r_jti`` each a
       NON-EMPTY string, an integer (non-bool) ``exp`` — and ``sub`` names an
       existing user (``User.status`` is not gated, as in ``get_current_user``)
       — or, F62, when its ONLY defect is expiry (``decode_expired_token``,
       signature still verified), its claims pass the SAME
       ``parse_access_claims``, AND the refresh cookie is validly signed,
       unexpired and its ``jti`` IS the token's ``r_jti``. Candidates: the
       token's ``r_jti`` (the session it rides on; Bearer-only clients have
       nothing else), plus the cookie's ``jti`` when it names another session.
       When the two name two different LIVE sessions of that user, the logout
       ends BOTH (this browser's access-token session and its cookie session);
       narrowing it to one must change
       ``test_logout_ends_both_sessions_when_access_token_and_refresh_cookie_differ``.
       Only on this path is the access token blacklisted (``access_jti``).
    2. EVERY other case — (a) no access token; (b) one that does not decode;
       (c) one whose claims fail ``parse_access_claims`` (no ``type`` or
       another type; a missing, empty or non-string ``sub`` / ``jti`` /
       ``r_jti``; a non-integer or bool ``exp``) or that names no user; (d) an
       expired one whose cookie names ANOTHER session — rests on the refresh
       cookie ALONE: validly signed, unexpired, ``type=refresh``, with ``sub``
       and ``jti``; the user is the one its ``sub`` names; the ONLY candidate is
       the cookie's own ``jti``. The ``r_jti`` of an access token that proved
       nothing is NEVER a candidate, and that token is never blacklisted: it
       belongs to no proven session. Without such a cookie ⇒ 401.

    Ownership (this endpoint's IDOR check; this layer owns it): a candidate is
    revoked only if it names a LIVE ``user_session`` row of THAT user —
    ``get_by_refresh_jti_and_user``, the predicate deps STEP 4b, socket auth and
    ``/refresh`` share. A candidate naming another user's session, a dead one or
    none is dropped: neither the DB nor Redis is ever written for it. The router
    and service act only on the rows returned here; no live row left ⇒ the
    router answers 204 and clears the cookies (the session is already dead).

    A DB error while resolving gives ``sessions=None`` (the router answers
    ``SessionRevocationError`` and clears the cookies) instead of an exception
    here, whose response could not clear them — with or without an access token.
    """
    credentials_exception = InvalidToken(detail="Could not validate credentials")

    token, _ = _pick_access_token(access_token_cookie, authorization, token_from_oauth)
    cookie = _signed_refresh_cookie(refresh_token_cookie)
    claims = _proving_access_claims(token, cookie)
    if claims is None and cookie is None:
        raise credentials_exception

    try:
        user = None
        if claims is not None:
            user = await user_service.get_user_by_username(db, username=claims.username)
        if claims is not None and user is not None:
            # 1. The access token proved its session.
            access_jti, access_exp = claims.access_jti, claims.access_exp
            candidates = [claims.refresh_jti]
            if cookie is not None and cookie.jti != claims.refresh_jti:
                candidates.append(cookie.jti)
        else:
            # 2. The access token proved nothing: the refresh cookie alone, its own session only.
            access_jti = access_exp = None
            candidates = []
            if cookie is not None:
                user = await user_service.get_user_by_username(db, username=cookie.sub)
                candidates = [cookie.jti]
        sessions = None
        if user is not None:
            from app.repositories import SessionRepository

            repo = SessionRepository(db)
            sessions = []
            for jti in candidates:
                row = await repo.get_by_refresh_jti_and_user(jti, user.id)
                if row is not None and all(row.id != s.id for s in sessions):
                    sessions.append(row)
    except Exception as exc:
        log.error(
            "Logout target unresolved: DB read failed",
            error_type=type(exc).__name__,
            action="auth.logout_target_unresolved",
        )
        return LogoutTarget(None, None, None, None)

    if user is None:
        log.warning("Logout rejected: neither the access token nor the refresh cookie names a user")
        raise credentials_exception
    if len(sessions) < len(candidates):
        log.info(
            "Logout: refresh JTIs without a live session of this user dropped",
            user_id=user.id,
            dropped=len(candidates) - len(sessions),
            action="auth.logout_candidates_dropped",
        )
    return LogoutTarget(user.id, access_jti, access_exp, sessions)


# =============================================================================
# C2 / F128: Forced password change
# =============================================================================


def _password_change_required_error(
    current_user: models.User, request: Optional[Request] = None
) -> HTTPException:
    """The ONE 403 a flagged user gets; the frontend reads ``detail.code``."""
    log.warning(
        "Access blocked: Password change required",
        user_id=current_user.id,
        route=route_key(request) if request is not None else None,
        action="auth.password_change_required",
    )
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": PASSWORD_CHANGE_REQUIRED_CODE,
            "message": "You must change your password before accessing the system. "
                       "Your account was flagged for security reasons.",
        },
    )


def _require_active_status(current_user: models.User) -> None:
    """Cổng HTTP "tài khoản còn hoạt động" của request ĐÃ đăng nhập. Vị từ là ``user_service.is_account_active`` — MỘT
    nguồn với cổng cấp token và trang đặt lại mật khẩu (no-65 b, gói P3a); không chép lại phép so ở đây. Phản hồi giữ
    nguyên hợp đồng: 400 "Inactive user"."""
    if not user_service.is_account_active(current_user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user"
        )


def _require_mfa_if_enforced(current_user: models.User) -> None:
    """OWASP ASVS 5.0: Enforce MFA for privileged accounts."""
    from ..config import settings

    if (
        current_user.role in settings.MFA_ENFORCE_ROLES
        and not getattr(current_user, "mfa_enabled", False)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MFA is required for privileged accounts. Please enable MFA in Settings.",
        )


async def get_current_active_user(
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    """
    Dependency to check if user is active.
    Also enforces MFA for privileged roles (admin, manager) per OWASP ASVS 5.0.
    """
    _require_active_status(current_user)
    _require_mfa_if_enforced(current_user)
    return current_user


async def require_expected_user(
    current_user: models.User = Depends(get_current_active_user),
    expected_user_id: Optional[int] = Header(None, alias="X-Expected-User-Id"),
) -> None:
    """
    Từ chối lệnh ghi mà người đã soạn không phải người đang giữ phiên.

    Dùng cho lệnh trình duyệt có thể TỰ gửi sau khi người dùng đã rời đi. Tab khác đăng
    nhập người khác thì cookie đổi ngay, còn tab này chỉ biết sau đó, nên phía trình
    duyệt không tự chặn hết được. Header là tuỳ chọn: thiếu thì không đối chiếu.
    """
    if expected_user_id is not None and expected_user_id != current_user.id:
        raise ConflictError(
            detail="Trình duyệt này đã đăng nhập tài khoản khác nên lệnh không được thực hiện."
        )


async def get_current_user_self_read(
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    """``GET /api/users/me`` ONLY — ``get_current_active_user`` with one
    deferral (F133).

    While a password change is forced, the MFA-enrolment gate is deferred so
    the frontend can still read the user (and its flag) and show the form: a
    flagged admin/manager without MFA must change the password first and
    enrol MFA after logging in again. Business APIs are untouched — the
    flagged user never gets past ``get_current_user`` on them — and the
    deferral ends with the flag (change-password clears it). ``status`` is
    still enforced.
    """
    _require_active_status(current_user)
    if not password_change_required(current_user):
        _require_mfa_if_enforced(current_user)
    return current_user


async def require_password_not_forced(
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    """
    C2 SECURITY FIX: Dependency to block users who must change their password.

    F128: redundant since ``get_current_user`` gates the flag on every route —
    no router uses this dependency. It raises the very same 403 as the root
    gate (``_password_change_required_error``), so it cannot drift from it.

    Raises:
        HTTPException 403: If password_reset_required is not False
    """
    if password_change_required(current_user):
        raise _password_change_required_error(current_user)
    return current_user


# Alias for use in router Depends
PasswordSafeDep = Depends(require_password_not_forced)


def casbin_subject(current_user: models.User) -> str:
    """Chủ thể Casbin của một người dùng (``role:<user.role>``) — MỘT nguồn cho
    ``check_permission`` và phép tính cờ quyền giao diện
    (``council_document_permissions``)."""
    return f"role:{current_user.role}"


def casbin_allows(
    enforcer: casbin.AsyncEnforcer,
    current_user: models.User,
    object_path: str,
    action: str,
) -> bool:
    """Câu hỏi Casbin "người này được ``action`` trên ``object_path`` không" — MỘT
    nguồn cho ``check_permission`` (chặn request) và ``council_document_permissions`` (cờ
    giao diện). Không log, không ném lỗi: người gọi quyết."""
    return bool(enforcer.enforce(casbin_subject(current_user), object_path, action))


#: Thân 403 của Casbin — MỘT nguồn, dùng lại ở cổng vai của luồng duyệt chéo (owner Q1, PR-B) để vai bị Casbin chặn (Kế
#: toán, Cộng tác viên) và vai Casbin cho qua nhưng ``deps`` chặn (Quản lý, Admin) nhận CÙNG thân.
CASBIN_PERMISSION_DENIED_DETAIL = "You do not have permission for this action."


async def check_permission(
    request: Request,
    current_user: models.User = Depends(get_current_active_user)  # ✅ PHASE 1 FIX: was get_current_user
) -> models.User:
    """
    Casbin RBAC permission check.
    
    ✅ SECURITY FIX (Phase 1): Now uses get_current_active_user to block inactive users.
    Previously allowed inactive users which was a security vulnerability affecting 18+ files.
    
    ✅ FIX (Phase 7): Changed subject from user:X to role:X to match policy definitions.
    Policies are defined for role:officer, role:manager, etc. not user:1, user:2.
    
    Checks: (role:X, url_path, http_method) against Casbin policy.
    """
    enforcer: casbin.AsyncEnforcer = request.app.state.enforcer
    if not enforcer:
        log.critical("Casbin enforcer not found in app state!")
        raise PermissionDeniedError("Permission system is misconfigured.")

    # ✅ FIX: Use role:X instead of user:X to match policy templates
    subject = casbin_subject(current_user)
    object_path = request.url.path
    action = request.method

    if not casbin_allows(enforcer, current_user, object_path, action):
        log.warning(
            "Permission Denied (Casbin)",
            subject=subject,
            object=object_path,
            action=action,
            user_id=current_user.id,
            username=current_user.username,
        )
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)

    return current_user


def require_roles(required_roles: List[str]):
    # (Giữ nguyên logic)
    async def role_checker(
        current_user: models.User = Depends(get_current_active_user),
    ) -> models.User:
        if current_user.role not in required_roles:
            from ..utils.exceptions import PermissionDeniedError

            raise PermissionDeniedError(
                detail=f"User does not have the required roles: {required_roles}"
            )
        return current_user

    return role_checker


# =============================================================================
# PHASE 6: ADMIN/MANAGER ROLE DEPENDENCIES (Security Gateway Compliance)
# =============================================================================


async def require_admin(
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """
    Dependency that requires the user to have 'admin' role.
    
    Use this on endpoints that should ONLY be accessible by admins.
    
    Example:
        @router.post("/config")
        async def create_config(
            current_admin: models.User = Depends(require_admin)
        ):
            # Guaranteed to be admin
            ...
    
    Raises:
        PermissionDeniedError: If user is not an admin
    """
    if current_user.role != UserRole.ADMIN:
        raise PermissionDeniedError(
            detail="Admin access required for this operation."
        )
    return current_user


async def require_admin_or_manager(
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """
    Dependency that requires the user to have 'admin' or 'manager' role.
    
    Use this on endpoints that should be accessible by admins and managers.
    
    Example:
        @router.get("/reports")
        async def get_reports(
            current_user: models.User = Depends(require_admin_or_manager)
        ):
            # Guaranteed to be admin or manager
            ...
    
    Raises:
        PermissionDeniedError: If user is not an admin or manager
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.MANAGER]:
        raise PermissionDeniedError(
            detail="Admin or Manager access required for this operation."
        )
    return current_user


async def require_finance_staff(
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """
    Dependency that requires the user to have finance-related role (admin, manager, or accountant).

    Use this on finance endpoints like recording payments, issuing invoices, etc.

    Example:
        @router.post("/payments")
        async def record_payment(
            current_user: models.User = Depends(require_finance_staff)
        ):
            # Guaranteed to be admin, manager, or accountant
            ...

    Raises:
        PermissionDeniedError: If user is not finance staff
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.MANAGER, UserRole.ACCOUNTANT]:
        raise PermissionDeniedError(
            detail="Finance staff access required for this operation."
        )
    return current_user


def finance_scope_unit_id(current_user: models.User) -> Optional[int]:
    """Resolve the unit-scope filter for finance list/detail endpoints.

    Admin and accountant → ``None`` (all units): both are central finance roles
    that read/verify across the whole organization (Casbin grants accountant the
    finance read + cash verbs — list/read, verify/reject payment, issue invoice,
    calculate fee — with no unit qualifier; the heavier waive/cancel/recalculate/
    apply-penalty mutations stay manager+ via RequireManager, not granted here).
    A non-admin/non-accountant is scoped to their own unit. A unit-scoped user
    WITHOUT a unit cannot be safely scoped — the repositories treat
    ``unit_id=None`` as "no filter / all units", so returning None for such a
    user would silently leak every unit's data (IDOR). Deny instead.

    Use this everywhere finance endpoints derive their unit scope, replacing the
    ad-hoc ``None if admin else current_user.unit_id`` idiom.
    """
    if current_user.role in (UserRole.ADMIN, UserRole.ACCOUNTANT):
        return None
    if current_user.unit_id is None:
        raise PermissionDeniedError(
            detail="Your account is not assigned to a unit; finance scope cannot "
            "be determined."
        )
    return current_user.unit_id


#: Câu 403 của :func:`manager_unit_scope_or_deny` — một hằng để test khoá "bị ĐÚNG cổng này chặn".
MANAGER_UNIT_SCOPE_MISSING_DETAIL = (
    "Tài khoản quản lý chưa được gán đơn vị; không xác định được phạm vi dữ liệu."
)


def manager_unit_scope_or_deny(current_user: models.User) -> int:
    """Đơn vị mà một MANAGER được phép thấy — fail-closed khi chưa gán đơn vị.

    TẦNG CHỦ SỞ HỮU của bất biến "manager chỉ thấy đơn vị của mình" cho danh
    sách lead, pipeline board, danh sách CTV và claim, và (gói B, owner 26-11
    Q-B4) danh sách hoa hồng, cấu hình KPI, chỉ tiêu KPI năm, kế hoạch KPI.
    Các repository coi ``unit_id=None`` là "không lọc / mọi đơn vị", nên một
    manager chưa gán đơn vị mà rơi thẳng xuống repository là lộ toàn bộ dữ liệu.
    Cùng mẫu với ``finance_scope_unit_id`` ở trên.
    """
    if current_user.unit_id is None:
        raise PermissionDeniedError(detail=MANAGER_UNIT_SCOPE_MISSING_DETAIL)
    return current_user.unit_id


async def require_any_staff(
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """
    Dependency that requires the user to be any staff role (admin, manager, accountant, or officer).

    Use this on endpoints accessible by all authenticated staff members.

    Example:
        @router.get("/team-data")
        async def get_team_data(
            current_user: models.User = Depends(require_any_staff)
        ):
            # Guaranteed to be admin, manager, accountant, or officer
            ...

    Raises:
        PermissionDeniedError: If user is not a staff member
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.MANAGER, UserRole.ACCOUNTANT, UserRole.OFFICER]:
        raise PermissionDeniedError(
            detail="Staff access required for this operation."
        )
    return current_user


class DashboardScopeContext:
    """
    Pre-resolved scope context for all dashboard-family endpoints.

    Created once by the dependency resolver; routers and services read
    from this object instead of resolving scope/descendants themselves.

    Replaces the old OfficerDashboardScope (V12 plan).

    Hợp đồng: ``effective_officer_ids`` RỖNG = phạm vi KHÔNG có
    officer nào ⇒ mọi consumer phải trả KẾT QUẢ RỖNG, không được hiểu là
    "không lọc" (xem drilldown_service._officer_scope_condition,
    officer_service._empty_aggregated_stats).
    """
    __slots__ = (
        "scope_kind",
        "requested_officer_id",
        "requested_unit_id",
        "effective_officer_ids",
        "effective_unit_root_id",
        "effective_unit_ids",
        "includes_descendants",
        "forced_by_role",
        "label",
        "requesting_user",
    )

    def __init__(
        self,
        *,
        scope_kind: str,
        requested_officer_id: int | None,
        requested_unit_id: int | None,
        effective_officer_ids: list[int],
        effective_unit_root_id: int | None,
        effective_unit_ids: list[int],
        includes_descendants: bool,
        forced_by_role: bool,
        label: str,
        requesting_user: models.User,
    ):
        self.scope_kind = scope_kind
        self.requested_officer_id = requested_officer_id
        self.requested_unit_id = requested_unit_id
        self.effective_officer_ids = effective_officer_ids
        self.effective_unit_root_id = effective_unit_root_id
        self.effective_unit_ids = effective_unit_ids
        self.includes_descendants = includes_descendants
        self.forced_by_role = forced_by_role
        self.label = label
        self.requesting_user = requesting_user


# Keep old name as alias during migration — remove after router migration done
OfficerDashboardScope = DashboardScopeContext


async def _validate_officer_target(
    db: AsyncSession,
    officer_id: int,
    current_user: models.User,
) -> models.User:
    """
    Shared helper: validate that officer_id points to an existing user with
    role=officer, and that current_user is allowed to view them.

    Used by both get_officer_dashboard_scope and resolve_drill_down_officer_id
    to enforce identical security semantics.

    Returns the validated target User on success.
    Raises ResourceNotFoundError (404) on any failure — never leaks existence.
    """
    target = await db.get(models.User, officer_id)
    if not target or target.role != UserRole.OFFICER:
        raise ResourceNotFoundError(detail="Officer not found")

    user_role = current_user.role

    if user_role == UserRole.MANAGER:
        if current_user.unit_id is None:
            raise ResourceNotFoundError(detail="Officer not found")
        from ..repositories.organization_repository import OrganizationRepository
        org_repo = OrganizationRepository(db)
        allowed_unit_ids = await org_repo.get_descendant_unit_ids(current_user.unit_id)
        if target.unit_id not in allowed_unit_ids:
            raise ResourceNotFoundError(detail="Officer not found")

    elif user_role == UserRole.ADMIN:
        pass  # Admin can view any officer

    else:
        # Should not reach here — callers gate on role first.
        raise ResourceNotFoundError(detail="Officer not found")

    return target


async def get_officer_dashboard_scope(
    scope: str = "personal",
    officer_id: int | None = None,
    unit_id: int | None = None,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> DashboardScopeContext:
    """
    Security Gateway + Scope Resolver for all dashboard-family endpoints.

    Creates a fully-resolved DashboardScopeContext so that routers and
    services never need to resolve descendants or derive unit from officer.

    Role-scope matrix (V12):
    - officer  → personal only
    - manager  → unit only
    - admin    → organization, or personal when officer_id is provided
    - manager personal  → 400
    - admin unit        → 400
    - admin personal without officer_id → 400

    Compatibility: inbound scope=team is normalized to unit.
    IDOR: unauthorized officer_id → 404 (never 403).
    """
    from ..repositories.organization_repository import OrganizationRepository
    from ..repositories.officer_repository import OfficerRepository

    # --- Compatibility alias: team → unit ---
    if scope == "team":
        scope = "unit"

    # --- Validate scope value ---
    if scope not in ("personal", "unit", "organization"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Scope không hợp lệ: {scope}. Phải là 'personal', 'unit', hoặc 'organization'"
        )

    user_role = current_user.role

    # =====================================================================
    # OFFICER: personal only, short-circuit (no CTE)
    # =====================================================================
    if user_role == UserRole.OFFICER:
        if scope != "personal":
            raise PermissionDeniedError(
                detail="Officers can only view personal dashboard"
            )
        if officer_id is not None and officer_id != current_user.id:
            raise ResourceNotFoundError(detail="Officer not found")
        if unit_id is not None:
            raise PermissionDeniedError(
                detail="Officers cannot filter by unit"
            )
        return DashboardScopeContext(
            scope_kind="personal",
            requested_officer_id=current_user.id,
            requested_unit_id=None,
            effective_officer_ids=[current_user.id],
            effective_unit_root_id=current_user.unit_id,
            effective_unit_ids=[current_user.unit_id] if current_user.unit_id else [],
            includes_descendants=False,
            forced_by_role=True,
            label="Cá nhân",
            requesting_user=current_user,
        )

    # =====================================================================
    # MANAGER: unit only
    # =====================================================================
    if user_role == UserRole.MANAGER:
        if scope != "unit":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Manager chỉ được dùng scope 'unit'"
            )
        if unit_id is not None and unit_id != current_user.unit_id:
            raise PermissionDeniedError(
                detail="Managers cannot view data from other units"
            )

        # Validate officer drill-down if requested
        target_officer = None
        if officer_id is not None:
            target_officer = await _validate_officer_target(db, officer_id, current_user)

        # Resolve descendant units
        root_unit_id = current_user.unit_id
        if root_unit_id is None:
            raise BusinessRuleViolation(
                detail="Manager chưa được gán đơn vị"
            )

        org_repo = OrganizationRepository(db)
        descendant_unit_ids = await org_repo.get_descendant_unit_ids(root_unit_id)

        # If drill-down to specific officer, short-circuit to single officer
        if target_officer is not None:
            return DashboardScopeContext(
                scope_kind="unit",
                requested_officer_id=officer_id,
                requested_unit_id=root_unit_id,
                effective_officer_ids=[officer_id],
                effective_unit_root_id=root_unit_id,
                effective_unit_ids=descendant_unit_ids,
                includes_descendants=True,
                forced_by_role=True,
                label=f"Cá nhân: {target_officer.full_name}",
                requesting_user=current_user,
            )

        # Aggregated: all officers in descendant units
        officer_repo = OfficerRepository(db)
        effective_ids: list[int] = []
        for uid in descendant_unit_ids:
            ids = await officer_repo.get_active_officer_ids(scope="unit", unit_id=uid)
            effective_ids.extend(ids)
        effective_ids = list(set(effective_ids))

        return DashboardScopeContext(
            scope_kind="unit",
            requested_officer_id=None,
            requested_unit_id=root_unit_id,
            effective_officer_ids=effective_ids,
            effective_unit_root_id=root_unit_id,
            effective_unit_ids=descendant_unit_ids,
            includes_descendants=True,
            forced_by_role=True,
            label="Đơn vị",
            requesting_user=current_user,
        )

    # =====================================================================
    # ADMIN: organization or personal (with officer_id)
    # =====================================================================
    if user_role == UserRole.ADMIN:
        if scope == "unit":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Admin không dùng scope 'unit'. Dùng 'organization' với scope_unit_id để xem một đơn vị."
            )

        # --- personal: must have officer_id ---
        if scope == "personal":
            if officer_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Admin cần chỉ định officer_id khi dùng scope 'personal'"
                )
            target_officer = await _validate_officer_target(db, officer_id, current_user)
            return DashboardScopeContext(
                scope_kind="personal",
                requested_officer_id=officer_id,
                requested_unit_id=None,
                effective_officer_ids=[officer_id],
                effective_unit_root_id=target_officer.unit_id,
                effective_unit_ids=[target_officer.unit_id] if target_officer.unit_id else [],
                includes_descendants=False,
                forced_by_role=False,
                label=f"Cá nhân: {target_officer.full_name}",
                requesting_user=current_user,
            )

        # --- organization ---
        org_repo = OrganizationRepository(db)
        officer_repo = OfficerRepository(db)

        # If drill-down to specific officer
        if officer_id is not None:
            target_officer = await _validate_officer_target(db, officer_id, current_user)

            # Still compute org-level units for context
            if unit_id is not None:
                eff_unit_ids = await org_repo.get_descendant_unit_ids(unit_id)
                root = unit_id
                includes_desc = True
            elif target_officer.unit_id:
                eff_unit_ids = [target_officer.unit_id]
                root = target_officer.unit_id
                includes_desc = False
            else:
                eff_unit_ids = []
                root = None
                includes_desc = False

            return DashboardScopeContext(
                scope_kind="organization",
                requested_officer_id=officer_id,
                requested_unit_id=unit_id,
                effective_officer_ids=[officer_id],
                effective_unit_root_id=root,
                effective_unit_ids=eff_unit_ids,
                includes_descendants=includes_desc,
                forced_by_role=False,
                label=f"Cá nhân: {target_officer.full_name}",
                requesting_user=current_user,
            )

        # Aggregated organization view
        if unit_id is not None:
            # Scoped to a unit subtree
            eff_unit_ids = await org_repo.get_descendant_unit_ids(unit_id)
            effective_ids: list[int] = []
            for uid in eff_unit_ids:
                ids = await officer_repo.get_active_officer_ids(scope="organization", unit_id=uid)
                effective_ids.extend(ids)
            effective_ids = list(set(effective_ids))
            return DashboardScopeContext(
                scope_kind="organization",
                requested_officer_id=None,
                requested_unit_id=unit_id,
                effective_officer_ids=effective_ids,
                effective_unit_root_id=unit_id,
                effective_unit_ids=eff_unit_ids,
                includes_descendants=True,
                forced_by_role=False,
                label="Tổ chức (đơn vị)",
                requesting_user=current_user,
            )

        # Full organization — all officers
        all_ids = await officer_repo.get_active_officer_ids(scope="organization", unit_id=None)
        return DashboardScopeContext(
            scope_kind="organization",
            requested_officer_id=None,
            requested_unit_id=None,
            effective_officer_ids=all_ids,
            effective_unit_root_id=None,
            effective_unit_ids=[],
            includes_descendants=False,
            forced_by_role=False,
            label="Tổ chức",
            requesting_user=current_user,
        )

    # =====================================================================
    # ALL OTHER ROLES: Deny by default (fail-closed)
    # =====================================================================
    raise PermissionDeniedError(
        detail="Your role is not allowed to access officer dashboard"
    )


async def get_officer_distribution_scope(
    scope: str | None = None,
    officer_id: int | None = None,
    unit_id: int | None = None,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> DashboardScopeContext:
    """Scope resolver cho bảng "điểm bận" (`GET /api/officer/distribution-panel`).

    KHÁC DUY NHẤT so với :func:`get_officer_dashboard_scope`: **officer được xem
    TOÀN BỘ đơn vị của chính mình** (không chỉ personal), vì bảng này có mục đích
    giải trình minh bạch cách engine chia lead cho cả phòng. Lời khuyên cá nhân
    (``boost``) vẫn chỉ hiện trên dòng của chính người xem — do service quyết định.

    Manager / admin / mọi role khác **ủy quyền nguyên vẹn** cho
    :func:`get_officer_dashboard_scope` (một nguồn sự thật cho IDOR + fail-close,
    tránh nhân bản logic descendants). Chỉ mặc định ``scope`` theo role để caller
    không phải truyền.

    Bảo mật nhánh officer:
    - ``unit_id`` / ``officer_id`` khác của mình ⇒ **404** (không lộ tồn tại).
    - Đơn vị LUÔN lấy từ ``current_user.unit_id`` (không nhận từ query).
    - KHÔNG mở rộng sang đơn vị con (khác manager).

    ⚠️ Manager/admin KẾ THỪA nguyên hành vi của ``get_officer_dashboard_scope``,
    KHÔNG đồng nhất với nhánh officer ở trên: manager truyền ``unit_id`` ngoài
    đơn vị mình nhận **403** (``PermissionDeniedError``), còn drill-down
    ``officer_id`` ngoài phạm vi mới là 404 (qua ``_validate_officer_target``).
    Đây là hành vi sẵn có của cả họ endpoint dashboard — cố ý giữ nguyên để một
    nguồn sự thật, KHÔNG bịa 404 riêng cho endpoint này.
    """
    from ..repositories.officer_repository import OfficerRepository

    user_role = current_user.role

    if user_role == UserRole.OFFICER:
        # IDOR: officer không được trỏ sang người/đơn vị khác.
        if officer_id is not None and officer_id != current_user.id:
            raise ResourceNotFoundError(detail="Officer not found")
        if unit_id is not None and unit_id != current_user.unit_id:
            raise ResourceNotFoundError(detail="Unit not found")
        if current_user.unit_id is None:
            raise BusinessRuleViolation(detail="Officer chưa được gán đơn vị")

        officer_repo = OfficerRepository(db)
        pool = await officer_repo.get_active_officer_ids(
            scope="unit", unit_id=current_user.unit_id
        )
        return DashboardScopeContext(
            scope_kind="unit",
            requested_officer_id=None,
            requested_unit_id=current_user.unit_id,
            effective_officer_ids=pool,
            effective_unit_root_id=current_user.unit_id,
            effective_unit_ids=[current_user.unit_id],
            includes_descendants=False,
            forced_by_role=True,
            label="Đơn vị của tôi",
            requesting_user=current_user,
        )

    # ⚠️ officer_id ở endpoint này nghĩa là "TIÊU ĐIỂM", KHÔNG phải "thu hẹp".
    # Nếu chuyển thẳng xuống resolver chung, nó thu `effective_officer_ids` còn
    # [officer_id] ⇒ panel chấm điểm trên pool MỘT NGƯỜI: ở chế độ
    # member_fairness thì actual_share == target_share ⇒ thành phần fairness ≡ 0,
    # và `scoring_mode` bị quyết bởi ngưỡng history ≥10 của riêng người đó. Kết
    # quả là API trả `score`/`scoring_mode` mà engine KHÔNG BAO GIỜ sinh ra, dưới
    # danh nghĩa "điểm sắp xếp thực tế của engine". Vì vậy: xác thực quyền xem
    # người đó (404 nếu ngoài phạm vi) rồi MỞ RỘNG ra đơn vị của họ.
    if officer_id is not None and user_role in (UserRole.MANAGER, UserRole.ADMIN):
        target = await _validate_officer_target(db, officer_id, current_user)
        if target.unit_id is None:
            raise BusinessRuleViolation(
                detail="Nhân viên này chưa được gán đơn vị nên không có bảng so sánh"
            )
        officer_repo = OfficerRepository(db)
        pool = await officer_repo.get_active_officer_ids(
            scope="unit", unit_id=target.unit_id
        )
        return DashboardScopeContext(
            scope_kind="unit",
            requested_officer_id=officer_id,
            requested_unit_id=target.unit_id,
            effective_officer_ids=pool,
            effective_unit_root_id=target.unit_id,
            effective_unit_ids=[target.unit_id],
            includes_descendants=False,
            forced_by_role=False,
            label=f"Đơn vị của {target.full_name or officer_id}",
            requesting_user=current_user,
        )

    # Manager → 'unit', admin → 'organization'; role khác rơi vào fail-close
    # của get_officer_dashboard_scope (accountant/user bị chặn).
    if scope is None:
        scope = "unit" if user_role == UserRole.MANAGER else "organization"

    return await get_officer_dashboard_scope(
        scope=scope,
        officer_id=None,
        unit_id=unit_id,
        db=db,
        current_user=current_user,
    )


async def resolve_drill_down_officer_id(
    officer_id: int | None = None,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> int:
    """
    IDOR gate for widget drill-down endpoints (leaderboard, upcoming-activities,
    recommendations, team-stats).

    Returns a validated officer_id that the current user is allowed to view.

    When officer_id is None (no drill-down), returns current_user.id as default
    context for highlight matching — no role validation needed.

    When officer_id IS provided (explicit drill-down):
    - Officer: self only. Any other → 404.
    - Manager/Admin: target must exist, have role=officer, and be in scope.
      Self-ID by a non-officer → 404 (manager/admin are not officers).
      Manager scope = own unit + descendant units.
    - Other roles: denied (fail-closed).

    Returns 404 (not 403) per AUTHORIZATION_GUIDELINES — never leak resource existence.
    """
    # No drill-down requested → return self as default (used for highlight matching)
    if officer_id is None:
        return current_user.id

    user_role = current_user.role

    # === OFFICER: Self only ===
    if user_role == UserRole.OFFICER:
        if officer_id == current_user.id:
            return current_user.id
        raise ResourceNotFoundError(detail="Officer not found")

    # === MANAGER / ADMIN: full validation (including self-ID) ===
    if user_role in (UserRole.MANAGER, UserRole.ADMIN):
        await _validate_officer_target(db, officer_id, current_user)
        return officer_id

    # === Fail-closed for unknown roles ===
    raise PermissionDeniedError(
        detail="Your role is not allowed to access officer data"
    )


async def resolve_kpi_plan_officer_id(
    officer_id: int | None = None,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> int:
    """
    IDOR gate for /my-kpi-plan endpoint.

    Differs from resolve_drill_down_officer_id because KPI plan retrieval
    requires an actual officer target — not a "highlight matching" context.

    - Officer: returns self (officer_id optional). Other officer → 404.
    - Manager/Admin: officer_id is REQUIRED. Must point to a valid officer
      in scope. Missing officer_id → 400 (BusinessRuleViolation).
    - Other roles: fail-closed.
    """
    user_role = current_user.role

    # === OFFICER: self only ===
    if user_role == UserRole.OFFICER:
        if officer_id is None or officer_id == current_user.id:
            return current_user.id
        raise ResourceNotFoundError(detail="Officer not found")

    # === MANAGER / ADMIN: officer_id required ===
    if user_role in (UserRole.MANAGER, UserRole.ADMIN):
        if officer_id is None:
            raise BusinessRuleViolation(
                detail="officer_id is required when viewing another officer's KPI plan"
            )
        await _validate_officer_target(db, officer_id, current_user)
        return officer_id

    # === Fail-closed ===
    raise PermissionDeniedError(
        detail="Your role is not allowed to access officer KPI plans"
    )


async def get_lead_for_user(
    lead_id: int = Path(..., description="ID của Lead"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.Lead:
    # (Giữ nguyên logic)
    from ..services import lead_service

    try:
        lead = await lead_service.get_lead_by_id_shallow(db, lead_id)
    except ResourceNotFoundError:
        raise

    if current_user.role == UserRole.ADMIN:
        return lead

    if current_user.role == UserRole.MANAGER:
        if current_user.unit_id is not None:
            from ..repositories.organization_repository import OrganizationRepository
            org_repo = OrganizationRepository(db)
            allowed_unit_ids = await org_repo.get_descendant_unit_ids(current_user.unit_id)
            if lead.unit_id in allowed_unit_ids:
                return lead
        raise ResourceNotFoundError(detail="Lead not found")

    if current_user.role == UserRole.OFFICER and lead.assigned_officer_id == current_user.id:
        return lead

    raise ResourceNotFoundError(detail="Lead not found")


async def get_lead_visibility(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> Optional[ColumnElement[bool]]:
    """
    Điều kiện SQL "lead người xem được mở", cho các danh sách của trang cán bộ.

    Phạm vi của trang tính theo CÁN BỘ đang được xem, còn quyền mở một lead tính theo
    ĐƠN VỊ của lead (:func:`get_lead_for_user`). Hai thứ lệch nhau khi cán bộ chuyển đơn
    vị mà lead cũ chưa giao lại: lead vẫn đứng tên người ấy nhưng thuộc đơn vị cũ.

    Đường nào trả tên, số điện thoại hay ghi chú của lead thì đưa điều kiện này vào chính
    câu lấy lead, TRƯỚC khi đếm, cắt ``limit`` và cắt trang; lọc sau thì tổng và số trang
    vẫn để lộ. ``None`` là không phải lọc thêm: quản trị mở được mọi lead, cán bộ chỉ
    vào được trang của chính mình.
    """
    if current_user.role in (UserRole.ADMIN, UserRole.OFFICER):
        return None

    if current_user.role == UserRole.MANAGER and current_user.unit_id is not None:
        from ..repositories.organization_repository import OrganizationRepository

        unit_ids = await OrganizationRepository(db).get_descendant_unit_ids(
            current_user.unit_id
        )
        return models.Lead.unit_id.in_(unit_ids)

    return false()


LeadVisibility = Annotated[Optional[ColumnElement[bool]], Depends(get_lead_visibility)]


async def get_reopen_request_for_user(
    request_id: int = Path(..., description="ID của reopen request"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.LeadReopenRequest:
    """IDOR cho approve/reject reopen-request (manager/admin).

    Manager CHỈ thao tác request của lead trong unit của mình — so theo ``lead.unit_id``
    HIỆN TẠI (KHÔNG dùng ``request.unit_id`` snapshot). Ngoài phạm vi → 404 (không 403,
    không lộ tồn tại). Admin: toàn hệ thống. Xem LEAD_REOPEN_WORKFLOW_PLAN §7.4.
    """
    req = await db.get(models.LeadReopenRequest, request_id)
    if req is None:
        raise ResourceNotFoundError(detail="Reopen request not found")

    if current_user.role == UserRole.ADMIN:
        return req

    if current_user.role == UserRole.MANAGER:
        if current_user.unit_id is not None:
            lead = await db.get(models.Lead, req.lead_id)
            if lead is not None:
                from ..repositories.organization_repository import (
                    OrganizationRepository,
                )

                org_repo = OrganizationRepository(db)
                allowed_unit_ids = await org_repo.get_descendant_unit_ids(
                    current_user.unit_id
                )
                if lead.unit_id in allowed_unit_ids:
                    return req
        raise ResourceNotFoundError(detail="Reopen request not found")

    raise ResourceNotFoundError(detail="Reopen request not found")


# ============================================================================
# OWNERSHIP VERIFICATION DEPENDENCIES (IDOR PREVENTION)
# ============================================================================


async def get_notification_for_user(
    notification_id: int = Path(..., description="ID of the Notification"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> models.Notification:
    """
    Verify ownership and retrieve a notification.

    **Security Levels:**
    - **Admin**: Can access all notifications (for debugging/support)
    - **Manager/Officer/User**: Can only access their own notifications

    **IDOR Prevention:**
    This dependency prevents Insecure Direct Object Reference attacks by verifying
    that the current user owns the notification before access.

    **Important Security Note:**
    Returns 404 (not 403) when user doesn't own the notification.
    This prevents inference attacks where attacker can enumerate existing IDs.

    Args:
        notification_id: ID of the notification to access
        db: Database session (injected)
        current_user: Current authenticated user (injected)

    Returns:
        Notification model if access is permitted

    Raises:
        ResourceNotFoundError: If notification doesn't exist OR user doesn't own it

    Example:
        ```python
        @router.delete("/notifications/{notification_id}")
        async def delete_notification(
            notification: models.Notification = Depends(get_notification_for_user)
        ):
            # notification is guaranteed to be owned by current user
            await db.delete(notification)
        ```

    Reference: AUTHORIZATION_DECISIONS.md Decision 2 & 5
    """
    from ..repositories.notification_repository import NotificationRepository

    repo = NotificationRepository(db)
    notification = await repo.get(notification_id)

    # Notification not found
    if not notification:
        log.debug(
            "Notification not found",
            notification_id=notification_id,
            user_id=current_user.id
        )
        raise ResourceNotFoundError(
            detail="Notification not found"
        )

    # ADMIN: Full access (for debugging/support purposes)
    if current_user.role == UserRole.ADMIN:
        log.debug(
            "Admin accessing notification",
            notification_id=notification_id,
            admin_id=current_user.id,
            notification_owner=notification.user_id
        )
        return notification

    # ALL OTHER ROLES: Must own the notification
    if notification.user_id == current_user.id:
        return notification

    # IDOR ATTEMPT: User trying to access someone else's notification
    # Return 404 (not 403) to prevent inference attack
    log.warning(
        "IDOR attempt detected: User trying to access another user's notification",
        notification_id=notification_id,
        notification_owner_id=notification.user_id,
        attacker_id=current_user.id,
        attacker_username=current_user.username,
        attacker_role=current_user.role
    )

    # Return 404 to hide existence of notification (security best practice)
    raise ResourceNotFoundError(
        detail="Notification not found"
    )


async def get_session_for_user(
    session_id: int = Path(..., description="ID of the Session"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.UserSession:
    """
    Verify ownership and retrieve a user session.

    **IDOR Prevention:**
    Returns 404 (not 403) when session doesn't belong to user,
    preventing attackers from enumerating valid session IDs.

    Args:
        session_id: ID of the session to access
        db: Database session (injected)
        current_user: Current authenticated user (injected)

    Returns:
        UserSession model if access is permitted

    Raises:
        ResourceNotFoundError: If session doesn't exist OR user doesn't own it
    """
    from ..repositories.session_repository import SessionRepository

    repo = SessionRepository(db)
    session = await repo.get_for_update(session_id, current_user.id)

    if not session:
        log.warning(
            "IDOR attempt or session not found",
            session_id=session_id,
            user_id=current_user.id,
        )
        raise ResourceNotFoundError(detail="Session not found")

    return session


async def get_current_session(
    request: Request,
    current_user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(database.get_db),
) -> Optional[models.UserSession]:
    """Phiên SỐNG mà request đã xác thực đang chạy trên — MỘT nguồn chuẩn cho "phiên hiện tại".

    Tầng này sở hữu câu hỏi "phiên nào là phiên của request này" cho mọi
    endpoint cần biết nó (``GET /sessions`` đánh dấu ``is_current``,
    ``POST /sessions/revoke-all`` chọn phiên GIỮ LẠI).

    Nguồn DUY NHẤT: ``request.state.refresh_jti`` — claim ``r_jti`` mà
    ``get_current_user`` rút từ access token SAU KHI đã kiểm chữ ký, hạn, loại
    token và hàng CSDL sống (STEP 4b). Không bao giờ lấy từ body, query hay
    cookie refresh: một ``current_session_id`` do client gửi chỉ là một con số,
    không chứng minh request đang chạy trên phiên ấy.

    Tra bằng ``get_by_refresh_jti_and_user`` — cùng vị từ "phiên sống" với
    STEP 4b, socket auth, logout và ``/refresh``: hàng của CHÍNH người dùng,
    chưa thu hồi, chưa hết hạn.

    ``None`` = không xác định được: hàng bị thu hồi / hết hạn trong khoảng giữa
    STEP 4b và lượt tra này (một request thu hồi khác COMMIT xen vào). Người
    gọi KHÔNG được thay ``None`` bằng giá trị client gửi.
    """
    refresh_jti = getattr(request.state, "refresh_jti", None)
    if not refresh_jti:
        return None

    from ..repositories.session_repository import SessionRepository

    return await SessionRepository(db).get_by_refresh_jti_and_user(
        refresh_jti, current_user.id
    )


async def get_user_managed_units(
    db: AsyncSession,
    user_id: int
) -> List[int]:
    """
    Get list of unit IDs that a user manages.
    
    Returns all organizational units where the user has an active manager assignment.
    This is used for ownership verification in IDOR prevention.
    
    ✅ REFACTORED: Uses UserRepository instead of direct SQL.
    
    Args:
        db: Database session
        user_id: ID of the user to check
        
    Returns:
        List of unit IDs where user is an active manager
    """
    from ..repositories import UserRepository
    
    repo = UserRepository(db)
    managed_unit_ids = await repo.get_managed_unit_ids(user_id)
    
    log.debug(
        "Fetched managed units",
        user_id=user_id,
        managed_units=managed_unit_ids
    )
    
    return managed_unit_ids


async def get_distribution_rule_for_user(
    rule_id: int = Path(..., description="ID của Distribution Rule"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.OfferingDistributionConfig:
    """
    Verify ownership and retrieve a distribution rule.

    **Security Levels:**
    - **Admin**: Full access to all distribution rules
    - **Manager**: Access only to rules in their managed units
    - **Officer**: Denied (raises 403)

    **IDOR Prevention:**
    This dependency prevents Insecure Direct Object Reference attacks by verifying
    that the current user has permission to access the specified distribution rule.

    Args:
        rule_id: ID of the distribution rule to access
        db: Database session (injected)
        current_user: Current authenticated user (injected)

    Returns:
        OfferingDistributionConfig model if access is permitted

    Raises:
        ResourceNotFoundError: If rule doesn't exist
        PermissionDeniedError: If user doesn't have permission to access this rule

    Example:
        ```python
        @router.delete("/distribution-rules/{rule_id}")
        async def delete_rule(
            rule: models.OfferingDistributionConfig = Depends(get_distribution_rule_for_user)
        ):
            # rule is guaranteed to be accessible by current user
            await config_service.delete_distribution_rule(db, rule.id)
        ```
    """
    from sqlalchemy import select
    from ..services import config_service

    # Fetch the distribution rule
    try:
        rule = await config_service.get_distribution_rule_by_id(db, rule_id)
    except ResourceNotFoundError:
        log.warning(
            "Distribution rule not found",
            rule_id=rule_id,
            user_id=current_user.id
        )
        raise

    # Admin has full access
    if current_user.role == UserRole.ADMIN:
        log.debug(
            "Admin accessing distribution rule",
            rule_id=rule_id,
            user_id=current_user.id
        )
        return rule

    # Manager: check if rule belongs to their managed units
    if current_user.role == UserRole.MANAGER:
        managed_units = await get_user_managed_units(db, current_user.id)

        if rule.unit_id in managed_units:
            log.debug(
                "Manager accessing distribution rule in managed unit",
                rule_id=rule_id,
                unit_id=rule.unit_id,
                user_id=current_user.id
            )
            return rule
        else:
            log.warning(
                "IDOR attempt detected: Manager trying to access distribution rule outside managed units",
                rule_id=rule_id,
                rule_unit_id=rule.unit_id,
                managed_units_count=len(managed_units),
                user_id=current_user.id,
                username=current_user.username
            )
            raise ResourceNotFoundError(
                detail="Distribution rule not found"
            )

    # Officer or other roles: deny access
    log.warning(
        "IDOR attempt detected: Non-admin/manager user trying to access distribution rule",
        rule_id=rule_id,
        user_id=current_user.id,
        user_role=current_user.role
    )
    raise ResourceNotFoundError(
        detail="Distribution rule not found"
    )


# =============================================================================
# ORGANIZATIONAL UNIT ACCESS (IDOR — A01 broken access control)
# =============================================================================
# `allow_read_only` là CÔNG TẮC ĐẶC QUYỀN THUỘC VỀ SERVER. Nó tuyệt đối không
# được xuất hiện trong chữ ký của bất kỳ callable nào FastAPI soi (`Depends`),
# vì một `bool` trần có default sẽ bị FastAPI nâng thành **query parameter** —
# lúc đó bất kỳ client nào cũng bật được cổng bằng `?allow_read_only=true`.
#
# Vì vậy:
#   * `_resolve_organizational_unit_access` — resolver NỘI BỘ, tham số Python
#     thuần (không `Path`/`Query`/`Depends`), cờ là KEYWORD-ONLY. KHÔNG BAO GIỜ
#     được nối vào FastAPI bằng `Depends(...)`.
#   * `get_organizational_unit_readonly`  — dependency ĐỌC, hardcode True.
#   * `get_organizational_unit_for_write` — dependency GHI, hardcode False.
#   * `get_organizational_unit_for_user`  — lối gọi cho TẦNG SERVICE (không
#     phải dependency), giữ nguyên tên cũ cho `organization_service`.
#
# Giấu cờ bằng `Query(include_in_schema=False)` KHÔNG phải bản vá: giấu khỏi
# tài liệu không bằng biến mất khỏi chữ ký — FastAPI vẫn nhận giá trị từ client.


async def _resolve_organizational_unit_access(
    unit_id: int,
    db: AsyncSession,
    current_user: models.User,
    *,
    allow_read_only: bool = False,
) -> models.OrganizationUnit:
    """
    INTERNAL resolver — plain async function, **NEVER** a FastAPI dependency.

    Không có `Path`/`Query`/`Depends` trong chữ ký và `allow_read_only` là
    keyword-only, nên FastAPI không thể phơi bất cứ thứ gì ở đây ra query.
    Nối hàm này bằng `Depends(...)` là tái tạo lại đúng lỗ hổng A01 đã vá.

    **Security Levels:**
    - **Admin**: Full access to all units
    - **Manager**: Access to their managed units (+ descendants if implemented)
    - **Officer**: Read-only access if allow_read_only=True, otherwise denied

    **IDOR Prevention:**
    Chặn truy cập chéo đơn vị bằng cách xác minh quyền sở hữu đơn vị tổ chức.

    Args:
        unit_id: ID of the organizational unit to access
        db: Database session
        current_user: Current authenticated user
        allow_read_only: SERVER-OWNED. Do người gọi phía server quyết định,
            không bao giờ do client truyền vào.

    Returns:
        OrganizationUnit model if access is permitted

    Raises:
        ResourceNotFoundError: If unit doesn't exist or access is denied
            (404 chứ không 403 — không rò rỉ sự tồn tại của tài nguyên)
    """
    from sqlalchemy import select
    from ..services import organization_service

    # Fetch the organizational unit
    try:
        unit = await organization_service.get_organization_unit_by_id(db, unit_id)
    except ResourceNotFoundError:
        log.warning(
            "Organizational unit not found",
            unit_id=unit_id,
            user_id=current_user.id
        )
        raise

    # Admin has full access
    if current_user.role == UserRole.ADMIN:
        log.debug(
            "Admin accessing organizational unit",
            unit_id=unit_id,
            user_id=current_user.id
        )
        return unit

    # Manager: check if unit is in their managed units
    if current_user.role == UserRole.MANAGER:
        managed_units = await get_user_managed_units(db, current_user.id)

        if unit_id in managed_units:
            log.debug(
                "Manager accessing managed organizational unit",
                unit_id=unit_id,
                user_id=current_user.id
            )
            return unit
        else:
            log.warning(
                "IDOR attempt detected: Manager trying to access organizational unit outside managed units",
                unit_id=unit_id,
                managed_units_count=len(managed_units),
                user_id=current_user.id,
                username=current_user.username
            )
            raise ResourceNotFoundError(
                detail="Organizational unit not found"
            )

    # Officer: allow read-only if enabled and user belongs to this unit
    if current_user.role == UserRole.OFFICER and allow_read_only:
        if current_user.unit_id == unit_id:
            log.debug(
                "Officer viewing own organizational unit (read-only)",
                unit_id=unit_id,
                user_id=current_user.id
            )
            return unit
        else:
            log.warning(
                "IDOR attempt detected: Officer trying to view organizational unit they don't belong to",
                unit_id=unit_id,
                user_unit_id=current_user.unit_id,
                user_id=current_user.id
            )
            raise ResourceNotFoundError(
                detail="Organizational unit not found"
            )

    # Officer without read permission or other roles: deny access
    log.warning(
        "IDOR attempt detected: Insufficient permissions to access organizational unit",
        unit_id=unit_id,
        user_id=current_user.id,
        user_role=current_user.role,
        allow_read_only=allow_read_only
    )
    raise ResourceNotFoundError(
        detail="Organizational unit not found"
    )


async def get_organizational_unit_for_user(
    unit_id: int,
    db: AsyncSession,
    current_user: models.User,
    *,
    allow_read_only: bool = False,
) -> models.OrganizationUnit:
    """
    Lối gọi cho TẦNG SERVICE — **KHÔNG phải FastAPI dependency**.

    `organization_service._check_unit_access` gọi hàm này bằng keyword. Chữ ký
    không có `Path`/`Depends` nên nối nó vào `Depends(...)` sẽ nổ ngay lúc khai
    báo route (FastAPI không dựng nổi response field cho `AsyncSession`) —
    fail-closed, thay vì âm thầm phơi `allow_read_only` ra query như bản cũ.

    Router PHẢI dùng `get_organizational_unit_readonly` hoặc
    `get_organizational_unit_for_write`.
    """
    return await _resolve_organizational_unit_access(
        unit_id, db, current_user, allow_read_only=allow_read_only
    )


async def get_organizational_unit_readonly(
    unit_id: int = Path(..., description="ID của Organization Unit"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.OrganizationUnit:
    """
    Cổng ĐỌC đơn vị tổ chức — `allow_read_only` HARDCODE `True` phía server.

    Admin: mọi đơn vị · Manager: đơn vị mình quản lý · Officer: đúng đơn vị
    mình thuộc về (chỉ đọc). Không có tham số nào cho client bật/tắt điều đó.
    """
    return await _resolve_organizational_unit_access(
        unit_id=unit_id, db=db, current_user=current_user, allow_read_only=True
    )


async def get_organizational_unit_for_write(
    unit_id: int = Path(..., description="ID của Organization Unit"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_user),
) -> models.OrganizationUnit:
    """
    Cổng GHI đơn vị tổ chức — `allow_read_only` HARDCODE `False` phía server.

    Admin: mọi đơn vị · Manager: đơn vị mình quản lý · Officer: TỪ CHỐI, kể cả
    officer thuộc đúng đơn vị đó, và không có đường nào từ ngoài nới ra được.
    """
    return await _resolve_organizational_unit_access(
        unit_id=unit_id, db=db, current_user=current_user, allow_read_only=False
    )


async def verify_user_management_permission(
    target_user_id: int,
    db: AsyncSession,
    current_user: models.User,
    *,
    require_outrank: bool = True,
    admin_may_target_self: bool = True,
) -> models.User:
    """
    Verify permission to manage a target user and return the user.

    **Security Levels:**
    - **Admin**: Can manage all users
    - **Manager**: Can only manage users in their managed units
    - **Officer**: Cannot manage users (denied)

    **Cấp vai (F154, owner 25-11 Q-A2/A6/A11/A12) — ``require_outrank`` (MẶC ĐỊNH ``True``):** ngoài phạm vi đơn vị ở
    trên, người đích phải có vai THẤP hơn người thao tác theo ``constants.role_outranks`` (MỘT nguồn). Vai ngang / cao hơn
    / không so được ⇒ 404 như mọi ca ngoài phạm vi. Nhắm vào CHÍNH MÌNH ⇒ 403: chỉ Quản trị được, và chỉ khi
    ``admin_may_target_self`` (route đặt mật khẩu truyền ``False`` — tự đổi qua trang cá nhân).
    Mặc định ``True`` (rà Codex 25-11 NỢ A2, CLAUDE.md §8 fail-closed): lối gọi mới quên tham số vẫn bị xét cấp. CHỈ route
    XEM ``GET /{id}`` truyền ``False`` (xem thông tin người cùng đơn vị không phải thao tác lên họ).

    **IDOR Prevention:**
    This dependency prevents unauthorized user management by verifying
    that managers can only manage users within their organizational scope.

    Args:
        target_user_id: ID of the user to manage
        db: Database session
        current_user: Current authenticated user
        require_outrank: also require the target's role to rank strictly below the caller's
        admin_may_target_self: with ``require_outrank``, whether an admin may target their own account

    Returns:
        Target User model if management is permitted

    Raises:
        ResourceNotFoundError: If target user doesn't exist, is out of scope, or (``require_outrank``) does not rank below
        PermissionDeniedError: ``require_outrank`` and the target is the caller (except an admin when allowed)

    Example:
        ```python
        @router.delete("/users/{user_id}")
        async def delete_user(
            user_id: int,
            db: AsyncSession = Depends(database.get_db),
            current_admin: models.User = PermissionDep,
        ):
            # Pre-verify ownership
            target_user = await verify_user_management_permission(
                target_user_id=user_id,
                db=db,
                current_user=current_admin
            )
            # Proceed with deletion
            await user_service.delete_user(db, target_user.id)
        ```
    """
    from sqlalchemy import select
    from ..services import user_service

    # Fetch target user
    target_user = await user_service.get_user_by_id(db, target_user_id)
    if not target_user:
        log.warning(
            "Target user not found for management verification",
            target_user_id=target_user_id,
            current_user_id=current_user.id
        )
        raise ResourceNotFoundError(detail=f"User {target_user_id} not found")

    # Admin has full access
    if current_user.role == UserRole.ADMIN:
        log.debug(
            "Admin managing user",
            target_user_id=target_user_id,
            current_user_id=current_user.id
        )
        return _check_management_rank(
            current_user, target_user, require_outrank=require_outrank, admin_may_target_self=admin_may_target_self
        )

    # Manager: check if target user is in their managed units
    if current_user.role == UserRole.MANAGER:
        managed_units = await get_user_managed_units(db, current_user.id)

        # Check if target user belongs to any managed unit
        if target_user.unit_id and target_user.unit_id in managed_units:
            log.debug(
                "Manager managing user in managed unit",
                target_user_id=target_user_id,
                target_unit_id=target_user.unit_id,
                current_user_id=current_user.id
            )
            return _check_management_rank(
                current_user, target_user, require_outrank=require_outrank, admin_may_target_self=admin_may_target_self
            )
        else:
            log.warning(
                "IDOR attempt detected: Manager trying to manage user outside managed units",
                target_user_id=target_user_id,
                target_unit_id=target_user.unit_id,
                managed_units_count=len(managed_units),
                current_user_id=current_user.id,
                current_username=current_user.username
            )
            raise ResourceNotFoundError(
                detail="User not found"
            )

    # Officer or other roles: deny access
    log.warning(
        "IDOR attempt detected: Non-admin/manager trying to manage user",
        target_user_id=target_user_id,
        current_user_id=current_user.id,
        current_user_role=current_user.role
    )
    raise ResourceNotFoundError(
        detail="User not found"
    )


# [ĐX] câu hiển thị — F154 (owner 25-11 Q-A2): tự đổi mật khẩu / thông tin qua trang cá nhân, không qua trang quản trị.
USER_MANAGEMENT_SELF_DETAIL = "Không thao tác trên chính tài khoản của mình ở trang quản trị — hãy dùng trang cá nhân."
# [ĐX] câu hiển thị — F154 (owner 25-11 Q-A11 + Q-A13): tạo tài khoản / gán vai chỉ được với vai THẤP hơn vai của mình;
# Quản lý quen tạo Kế toán sẽ gặp câu này (tách nhiệm vụ) nên nói thẳng ai làm được.
ROLE_NOT_ASSIGNABLE_DETAIL = (
    "Bạn không được tạo hoặc gán vai này: chỉ được chọn vai thấp hơn vai của mình. "
    "Tài khoản Kế toán chỉ Quản trị tạo hoặc gán được."
)


def _check_management_rank(
    current_user: models.User,
    target_user: models.User,
    *,
    require_outrank: bool,
    admin_may_target_self: bool,
) -> models.User:
    """Bước cấp vai của :func:`verify_user_management_permission` — chạy SAU phép phạm vi (đích đã nằm trong phạm vi).

    Tách khỏi thân hàm để nhánh Quản trị và nhánh Quản lý đi qua CÙNG một phép (không chép hai bản)."""
    if not require_outrank:
        return target_user

    if target_user.id == current_user.id:
        if current_user.role == UserRole.ADMIN and admin_may_target_self:
            return target_user
        log.warning(
            "User management on own account refused",
            current_user_id=current_user.id,
            current_user_role=current_user.role,
        )
        raise PermissionDeniedError(detail=USER_MANAGEMENT_SELF_DETAIL)
    if not role_outranks(current_user.role, target_user.role):
        log.warning(
            "IDOR attempt detected: target role does not rank below the caller",
            target_user_id=target_user.id,
            target_role=target_user.role,
            current_user_id=current_user.id,
            current_user_role=current_user.role,
        )
        raise ResourceNotFoundError(detail="User not found")
    return target_user


# [ĐX] câu hiển thị — F154 (rà Codex 25-11 CHẶN A2): đồng bộ / thao tác trên TOÀN BỘ người dùng chỉ Quản trị làm được.
ALL_USERS_ADMIN_ONLY_DETAIL = "Chỉ Quản trị được thao tác trên toàn bộ người dùng — hãy chọn đúng những người cần xử lý."


async def verify_users_management_permission(
    target_user_ids: Optional[List[int]],
    db: AsyncSession,
    current_user: models.User,
) -> None:
    """F154 (rà Codex 25-11 CHẶN A2) — cổng cho lệnh tác động NHIỀU người: ``POST /api/admin/users/bulk`` (mọi action) và
    ``POST /api/admin/users/sync``.

    MỘT luật, MỘT chỗ (CLAUDE.md §7): TỪNG người đích ĐANG TỒN TẠI đi qua CHÍNH :func:`verify_user_management_permission`
    (phạm vi đơn vị + cấp vai ``_check_management_rank``; Quản trị được nhắm cả chính mình như hành vi cũ của lệnh hàng
    loạt — service tự bỏ qua mình khi xoá / khoá). Một người không đạt ⇒ ném lỗi ⇒ TỪ CHỐI CẢ LỆNH, trước mọi ghi / thu
    hồi (router gọi cổng này trước service).

    - ``target_user_ids`` None (đồng bộ TOÀN BỘ) ⇒ chỉ Quản trị; vai khác ⇒ 403.
    - ID không tồn tại ⇒ bỏ qua như hợp đồng cũ của lệnh hàng loạt (``test_admin_bulk_change_status_success``: "chỉ
      người tồn tại bị ảnh hưởng"). Không lộ gì mới: danh sách người dùng đã đọc được qua ``GET /api/admin/users``.
    - Xét theo id TĂNG (thứ tự cố định, không phụ thuộc thứ tự client gửi)."""
    if target_user_ids is None:
        if current_user.role == UserRole.ADMIN:
            return
        log.warning(
            "All-users management refused for non-admin",
            current_user_id=current_user.id,
            current_user_role=current_user.role,
        )
        raise PermissionDeniedError(detail=ALL_USERS_ADMIN_ONLY_DETAIL)
    from ..repositories import UserRepository

    existing = sorted({u.id for u in await UserRepository(db).get_by_ids(sorted(set(target_user_ids)))})
    for target_user_id in existing:
        await verify_user_management_permission(target_user_id=target_user_id, db=db, current_user=current_user)


async def verify_users_sync_permission(
    target_user_ids: Optional[List[int]],
    db: AsyncSession,
    current_user: models.User,
) -> None:
    """F154 (rà Codex 25-11 CHẶN A2, vá anh em §6) — cổng ``POST /api/admin/users/sync``: (1) từng người đích qua
    :func:`verify_users_management_permission` (vai HIỆN TẠI: phạm vi + cấp vai); (2) vai SẮP CÓ — đồng bộ ghi vai CSDL
    bằng vai Casbin (``user_service.highest_priority_role`` trên ``casbin_rule``, đúng phép tính service dùng) — phải qua
    :func:`require_assignable_role` như vai mới ở PUT. Thiếu (2) thì Quản lý đồng bộ một Cán bộ có dòng Casbin
    ``role:admin`` (dòng sót / cũ) là biến Cán bộ ấy thành Quản trị. Một người không đạt ⇒ từ chối cả lệnh, trước mọi ghi.

    Đọc ``casbin_rule`` KHÔNG khoá: dòng ``g`` chỉ Quản trị ghi được (router vai), Quản trị đổi nó giữa cổng và service là
    chính Quản trị chọn vai ấy."""
    await verify_users_management_permission(target_user_ids, db, current_user)
    from ..repositories import UserRepository

    repo = UserRepository(db)
    users = await (repo.get_all() if target_user_ids is None else repo.get_by_ids(sorted(set(target_user_ids))))
    for user in sorted(users, key=lambda u: u.id):
        role_after_sync = user_service.highest_priority_role(await repo.grouping_roles(user.id))
        if role_after_sync != user.role:
            require_assignable_role(current_user, role_after_sync)


def require_assignable_role(current_user: models.User, new_role: Optional[str]) -> None:
    """F154 (owner 25-11 Q-A11 + Q-A13) — người thao tác chỉ được TẠO tài khoản mang / GÁN vai mà mình ``role_outranks``.

    Dùng ở route tạo user (vai của tài khoản mới) và PUT ``/{id}`` (vai mới). Cổng anh em của
    ``verify_user_management_permission(require_outrank=True)``: cổng ấy xét vai HIỆN TẠI của người đích, cổng này xét vai
    sắp có. Thiếu nó thì Quản lý đổi một Cán bộ trong đơn vị thành Quản trị (đặt mật khẩu Cán bộ ấy trước) là nắm một tài
    khoản Quản trị. ``new_role`` None (không đổi vai) ⇒ không xét. 403 (không có tài nguyên nào để giấu)."""
    if new_role is None:
        return

    if not role_outranks(current_user.role, new_role):
        log.warning(
            "Role assignment above the caller refused",
            current_user_id=current_user.id,
            current_user_role=current_user.role,
            new_role=new_role,
        )
        raise PermissionDeniedError(detail=ROLE_NOT_ASSIGNABLE_DETAIL)


async def get_notification_template_for_admin(
    template_id: int = Path(..., description="ID of the Notification Template"),
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = Depends(check_permission),
) -> models.NotificationTemplate:
    """
    Verify access and retrieve a notification template.

    **Security Levels:**
    - **Admin/Manager/Officer**: All authenticated users can access (Casbin enforces endpoint-level permission)

    **IDOR Prevention:**
    This dependency prevents Insecure Direct Object Reference attacks by verifying
    that the notification template exists before allowing access.

    Args:
        template_id: ID of the notification template to access
        db: Database session (injected)
        current_admin: Current authenticated user with admin permission (injected via Casbin)

    Returns:
        NotificationTemplate model if it exists

    Raises:
        ResourceNotFoundError: If template doesn't exist

    Example:
        ```python
        @router.get("/notification-templates/{template_id}")
        async def get_template(
            template: models.NotificationTemplate = Depends(get_notification_template_for_admin)
        ):
            # template is guaranteed to exist
            return template
        ```
    """
    from sqlalchemy import select

    result = await db.execute(
        select(models.NotificationTemplate).where(
            models.NotificationTemplate.id == template_id
        )
    )
    template = result.scalar_one_or_none()

    if not template:
        log.warning(
            "Notification template not found",
            template_id=template_id,
            user_id=current_admin.id
        )
        raise ResourceNotFoundError(
            detail=f"Notification template {template_id} not found"
        )

    log.debug(
        "User accessing notification template",
        template_id=template_id,
        user_id=current_admin.id
    )
    return template


async def get_notification_rule_for_admin(
    rule_id: int = Path(..., description="ID of the Notification Rule"),
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = Depends(check_permission),
) -> models.NotificationRule:
    """
    Verify access and retrieve a notification rule with eager-loaded actions.

    **Security Levels:**
    - **Admin/Manager/Officer**: All authenticated users can access (Casbin enforces endpoint-level permission)

    **IDOR Prevention:**
    This dependency prevents Insecure Direct Object Reference attacks by verifying
    that the notification rule exists before allowing access.

    Args:
        rule_id: ID of the notification rule to access
        db: Database session (injected)
        current_admin: Current authenticated user with admin permission (injected via Casbin)

    Returns:
        NotificationRule model with actions eager-loaded if it exists

    Raises:
        ResourceNotFoundError: If rule doesn't exist

    Example:
        ```python
        @router.get("/notification-rules/{rule_id}")
        async def get_rule(
            rule: models.NotificationRule = Depends(get_notification_rule_for_admin)
        ):
            # rule is guaranteed to exist with actions loaded
            return rule
        ```
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(models.NotificationRule)
        .options(selectinload(models.NotificationRule.actions))
        .where(models.NotificationRule.id == rule_id)
    )
    rule = result.scalar_one_or_none()

    if not rule:
        log.warning(
            "Notification rule not found",
            rule_id=rule_id,
            user_id=current_admin.id
        )
        raise ResourceNotFoundError(
            detail=f"Notification rule {rule_id} not found"
        )

    log.debug(
        "User accessing notification rule",
        rule_id=rule_id,
        user_id=current_admin.id
    )
    return rule



async def get_admission_config_repo(
    db: AsyncSession = Depends(database.get_db)
) -> AdmissionConfigRepository:
    """Dependency for AdmissionConfigRepository."""
    return AdmissionConfigRepository(db)


def verify_criteria_visibility(
    criteria: models.AdmissionCriteria,
    current_user: models.User,
    criteria_code: str,
) -> None:
    """
    Check if user can view criteria based on is_active status.
    
    Per AUTHORIZATION_GUIDELINES.md Section 4:
    - Active criteria: Accessible by all active users
    - Inactive (Draft): Accessible ONLY by Admin/Manager
    - Returns 404 for unauthorized (not 403) - IDOR protection
    
    Use this helper for inline checks when criteria_code comes from Body
    instead of Path parameter.
    
    Args:
        criteria: The criteria to check
        current_user: Current authenticated user
        criteria_code: For error message
        
    Raises:
        ResourceNotFoundError: If user cannot view inactive criteria
    """
    if not criteria.is_active:
        if current_user.role not in [UserRole.ADMIN, UserRole.MANAGER]:
            log.warning(
                "Unauthorized access attempt to inactive criteria",
                user_id=current_user.id,
                criteria_code=criteria_code
            )
            raise ResourceNotFoundError(detail=f"Criteria '{criteria_code}' not found")


async def get_criteria_access(
    criteria_code: str = Path(..., description="Criteria Code"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> models.AdmissionCriteria:
    """
    Get Admission Criteria with IDOR & RBAC protection.
    
    Rules:
    - Active criteria: Accessible by all active users.
    - Inactive (Draft): Accessible ONLY by Admin/Manager.
    
    Raises 404 if not found OR if user lacks permission to view inactive data.
    """
    repo = AdmissionConfigRepository(db)
    criteria = await repo.get_criteria_by_code(criteria_code, load_level="with_groups")
    
    if not criteria:
        raise ResourceNotFoundError(detail=f"Criteria '{criteria_code}' not found")

    # Use shared helper for visibility check
    verify_criteria_visibility(criteria, current_user, criteria_code)
            
    return criteria



# ============================================================================
# STANDARD ALIASES (AUTHORIZATION_GUIDELINES.md v1.0)
# ============================================================================
# These are the recommended pre-wrapped Depends for router use.
# Usage: current_user: models.User = CasbinAuth

# Casbin RBAC - checks (user, path, method) against policy
CasbinAuth = Depends(check_permission)

# Role-based shortcuts (for when Casbin is overkill)
RequireAdmin = Depends(require_admin)
RequireManager = Depends(require_admin_or_manager)
RequireStaff = Depends(require_any_staff)


# ============================================================================
# GÓI B — B1 + R59: PHẠM VI DANH SÁCH TÀI KHOẢN (MỘT NGUỒN)
# ============================================================================


class UserDirectoryScope(NamedTuple):
    """Phạm vi một người gọi được xem trong danh sách tài khoản.

    - ``full_shape``: ``True`` ⇒ dạng đầy đủ (``UserAdminResponse``: email, SĐT, MFA…); ``False`` ⇒ dạng picker
      (``UserPickerSchema``, không PII).
    - ``unit_ids``: ``None`` ⇒ toàn trường (KHÔNG lọc); danh sách ⇒ chỉ tài khoản có ``User.unit_id`` thuộc danh sách.
      Danh sách RỖNG ``[]`` ⇒ KHÔNG khớp ai — tuyệt đối không phải "không lọc" (repository tách ``None`` khỏi ``[]``).
    """

    full_shape: bool
    unit_ids: Optional[List[int]]


async def resolve_user_directory_scope(
    db: AsyncSession,
    current_user: models.User,
    *,
    picker_allowed: bool,
) -> UserDirectoryScope:
    """TẦNG CHỦ SỞ HỮU của câu hỏi "người gọi được thấy những tài khoản nào trong danh sách" (owner 26-11 Q-B1, 29-11 R59).

    - Quản trị ⇒ đầy đủ, toàn trường.
    - Quản lý ⇒ đầy đủ, CHỈ đơn vị được phân công quản lý (``get_user_managed_units`` — đọc ``UserUnitAssignment``, CÙNG
      nguồn với ``verify_user_management_permission`` của ``GET /{id}``). Không có đơn vị quản lý ⇒ ``[]`` ⇒ không thấy ai.
    - Vai khác:
        * ``picker_allowed=True`` (``GET /api/admin/users`` — ô chọn cán bộ của Cán bộ / Kế toán): dạng picker, toàn trường
          (KHÔNG đổi so với trước).
        * ``picker_allowed=False`` (``/list``, ``/export``, ``/export/csv`` — chỉ tới được nhờ tính năng "Quản lý Users" /
          mẫu ``user_manager``): dạng đầy đủ nhưng CÙNG luật phạm vi với Quản lý (R59).

    Router đọc từ đây, không tự rẽ nhánh theo vai; service / repository nhận ``unit_ids`` và lọc NGAY trong truy vấn (cả
    câu đếm ``total_count`` lẫn luồng CSV), không lọc sau phân trang.
    """
    if current_user.role == UserRole.ADMIN:
        return UserDirectoryScope(full_shape=True, unit_ids=None)
    if picker_allowed and current_user.role != UserRole.MANAGER:
        return UserDirectoryScope(full_shape=False, unit_ids=None)
    managed_unit_ids = await get_user_managed_units(db, current_user.id)
    return UserDirectoryScope(full_shape=True, unit_ids=list(managed_unit_ids))


async def get_user_directory_scope(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(check_permission),
) -> UserDirectoryScope:
    """Dependency cho ``GET /api/admin/users`` (có dạng picker cho vai không phải Quản trị / Quản lý)."""
    return await resolve_user_directory_scope(db, current_user, picker_allowed=True)


async def get_user_admin_directory_scope(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(check_permission),
) -> UserDirectoryScope:
    """Dependency cho ``/api/admin/users/list``, ``/export``, ``/export/csv``, ``/statistics`` (luôn dạng đầy đủ ⇒ luôn có
    phạm vi). Gói B lượt 2 — R61 (owner 29-11): ``/statistics`` đếm theo CÙNG phạm vi với danh sách."""
    return await resolve_user_directory_scope(db, current_user, picker_allowed=False)


async def user_admin_unit_choices(db: AsyncSession, current_user: models.User) -> Optional[List[int]]:
    """TẦNG CHỦ SỞ HỮU của câu hỏi "người gọi được GẮN tài khoản vào những đơn vị nào" (R60 tạo, R65 sửa, R67 ô chọn).

    CHÍNH phạm vi danh sách tài khoản (:func:`resolve_user_directory_scope`, ``picker_allowed=False``): ``None`` ⇒ mọi đơn vị
    (Quản trị); danh sách ⇒ ĐÚNG các đơn vị được phân công quản lý (``UserUnitAssignment``), KHÔNG kèm đơn vị con (owner 30-11
    R67), đã bỏ trùng + sắp xếp; rỗng ⇒ không đơn vị nào. Gọi từ :func:`resolve_new_user_unit`,
    :func:`resolve_user_unit_change` và ``GET /api/users/me/assignable-units`` — không nơi nào tự dựng lại tập này."""
    scope = await resolve_user_directory_scope(db, current_user, picker_allowed=False)
    if scope.unit_ids is None:
        return None
    return sorted(set(scope.unit_ids))  # hai bản ghi phân công cùng đơn vị vẫn là MỘT đơn vị


#: R60 — Quản lý (hoặc vai có tính năng "Quản lý Users") không có đơn vị quản lý nào ⇒ không có đơn vị để gắn tài khoản mới.
NEW_USER_NO_MANAGED_UNIT_DETAIL = "Bạn chưa được phân công quản lý đơn vị nào; không thể tạo tài khoản."
#: R60 — quản lý từ HAI đơn vị trở lên mà không chọn đơn vị cho tài khoản mới.
NEW_USER_UNIT_REQUIRED_DETAIL = "Vui lòng chọn đơn vị cho tài khoản mới trong số đơn vị bạn quản lý."
#: R60 / R65 — người không phải Quản trị gửi đơn vị NGOÀI tập :func:`user_admin_unit_choices` (đơn vị không tồn tại cũng là
#: ngoài tập). Gói B lượt 4 — R68 (owner 30-11 duyệt chữ): MỘT câu 404 cho cả hai ca ⇒ không lộ đơn vị có tồn tại hay không.
#: Lượt 5 — R73 (owner 30-11): Quản lý tạo CTV ở đơn vị ngoài phạm vi (:func:`validate_collaborator_create`) dùng CHUNG câu này.
#: Đường Quản trị KHÔNG dùng câu này mà dùng :data:`USER_UNIT_NOT_FOUND_DETAIL` — Quản trị thấy mọi đơn vị nên câu "không tồn
#: tại" không lộ gì.
USER_UNIT_OUT_OF_SCOPE_DETAIL = "Không tìm thấy đơn vị này trong phạm vi bạn quản lý."
#: Gói B lượt 5 — R73 (owner 30-11 duyệt chữ): Quản trị tạo / sửa tài khoản với đơn vị KHÔNG tồn tại (thay hai câu tiếng Anh
#: "Organization unit not found" / "Organization unit with id … not found."). Mã 404 giữ.
USER_UNIT_NOT_FOUND_DETAIL = "Không tìm thấy đơn vị này."


async def resolve_new_user_unit(
    db: AsyncSession,
    current_user: models.User,
    requested_unit_id: Optional[int],
) -> Optional[int]:
    """TẦNG CHỦ SỞ HỮU của câu hỏi "tài khoản MỚI do người gọi tạo thuộc đơn vị nào" (gói B lượt 2 — R60, owner 29-11).

    Dùng CHÍNH phạm vi danh sách tài khoản (:func:`resolve_user_directory_scope`, ``picker_allowed=False``) ⇒ tài khoản vừa tạo
    luôn hiện trong danh sách của người tạo (lý do của R60):
    - Quản trị (phạm vi ``None``): KHÔNG bắt chọn (như trước); gửi đơn vị thì đơn vị phải tồn tại (404
      :data:`USER_UNIT_NOT_FOUND_DETAIL` — R73), không thì ``None``.
    - Phạm vi RỖNG ⇒ 403 :data:`NEW_USER_NO_MANAGED_UNIT_DETAIL`.
    - Không gửi đơn vị: quản lý đúng MỘT đơn vị ⇒ tự điền đơn vị ấy; từ hai đơn vị ⇒ 400 :data:`NEW_USER_UNIT_REQUIRED_DETAIL`.
    - Gửi đơn vị NGOÀI phạm vi (kể cả đơn vị không tồn tại) ⇒ 404 :data:`USER_UNIT_OUT_OF_SCOPE_DETAIL` (R68 — MỘT câu, không
      lộ đơn vị có tồn tại hay không). ``validate_collaborator_create`` (tạo CTV) dùng CHUNG câu ấy (R73).
    """
    managed = await user_admin_unit_choices(db, current_user)
    if managed is None:
        if requested_unit_id is not None and await db.get(models.OrganizationUnit, requested_unit_id) is None:
            raise ResourceNotFoundError(detail=USER_UNIT_NOT_FOUND_DETAIL)
        return requested_unit_id
    if not managed:
        raise PermissionDeniedError(detail=NEW_USER_NO_MANAGED_UNIT_DETAIL)
    if requested_unit_id is None:
        if len(managed) == 1:
            return managed[0]
        raise BusinessRuleViolation(NEW_USER_UNIT_REQUIRED_DETAIL)
    if requested_unit_id not in managed:
        raise ResourceNotFoundError(detail=USER_UNIT_OUT_OF_SCOPE_DETAIL)
    return requested_unit_id


#: R65 — người không phải Quản trị gửi ``unit_id`` ≤ 0 (bỏ trống đơn vị) ở ``PUT /api/admin/users/{id}``. Owner duyệt chữ 30-11
#: (R68).
USER_UNIT_CLEAR_DENIED_DETAIL = "Chỉ Quản trị được bỏ trống đơn vị của tài khoản."


async def resolve_user_unit_change(
    db: AsyncSession,
    current_user: models.User,
    requested_unit_id: int,
) -> Optional[int]:
    """TẦNG CHỦ SỞ HỮU của câu hỏi "người gọi được ĐỔI đơn vị của một tài khoản sang đâu" (gói B lượt 3 — R65, owner 30-11;
    Codex rà lại K5 chặn 1). ``requested_unit_id`` là ô ``unit_id`` PUT đã gửi: ``> 0`` ⇒ chuyển sang đơn vị ấy; ``≤ 0`` ⇒ bỏ
    trống. Trả đơn vị mới (``None`` = bỏ trống).

    CÙNG tập với tạo tài khoản (:func:`user_admin_unit_choices` — R60):
    - Quản trị (tập ``None``): như trước — bỏ trống được; đơn vị gửi lên phải tồn tại (404 :data:`USER_UNIT_NOT_FOUND_DETAIL`,
      CÙNG câu với tạo tài khoản — R73).
    - Người khác: bỏ trống ⇒ 400 :data:`USER_UNIT_CLEAR_DENIED_DETAIL`; đơn vị NGOÀI tập (kể cả không tồn tại — KHÔNG tra tồn
      tại trước) ⇒ 404 :data:`USER_UNIT_OUT_OF_SCOPE_DETAIL` (CÙNG mã + câu với R60 — R68, không lộ đơn vị có tồn tại hay
      không). Gửi lại đúng đơn vị hiện tại (luôn thuộc tập, vì cổng
      phạm vi ``verify_user_management_permission`` đã đòi người đích ở đơn vị mình quản lý) ⇒ qua.
    Chuyển sang đơn vị ngoài phạm vi do Quản trị làm (owner R65).
    """
    managed = await user_admin_unit_choices(db, current_user)
    if requested_unit_id <= 0:
        if managed is not None:
            raise BusinessRuleViolation(USER_UNIT_CLEAR_DENIED_DETAIL)
        return None
    if managed is None:
        if await db.get(models.OrganizationUnit, requested_unit_id) is None:
            raise ResourceNotFoundError(detail=USER_UNIT_NOT_FOUND_DETAIL)
        return requested_unit_id
    if requested_unit_id not in managed:
        raise ResourceNotFoundError(detail=USER_UNIT_OUT_OF_SCOPE_DETAIL)
    return requested_unit_id


# ============================================================================
# D4: DELIVERY OPS IDOR SCOPING
# ============================================================================


class DeliveryScopeFilter:
    """Pre-resolved scope for notification delivery queries."""
    __slots__ = ("scope_kind", "allowed_user_ids", "allowed_unit_ids", "officer_id")

    def __init__(
        self,
        scope_kind: str,
        allowed_user_ids: Optional[List[int]] = None,
        allowed_unit_ids: Optional[List[int]] = None,
        officer_id: Optional[int] = None,
    ):
        self.scope_kind = scope_kind
        self.allowed_user_ids = allowed_user_ids
        self.allowed_unit_ids = allowed_unit_ids
        self.officer_id = officer_id


async def get_delivery_scope_filter(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> DeliveryScopeFilter:
    """
    Resolve delivery scope: Admin=all, Manager=unit hierarchy, Officer=self.

    Performance note (H4): For managers, executes 2 queries per request
    (hierarchy CTE + user IDs). Acceptable for current scale (<100 units).
    If this becomes a bottleneck, consider caching allowed_user_ids in Redis
    with TTL keyed by (user_id, unit_id) and invalidating on unit changes.
    """
    if current_user.role == UserRole.ADMIN:
        return DeliveryScopeFilter(scope_kind="all")

    if current_user.role == UserRole.MANAGER and current_user.unit_id:
        from ..repositories.organization_repository import OrganizationRepository
        org_repo = OrganizationRepository(db)
        descendant_unit_ids = await org_repo.get_descendant_unit_ids(current_user.unit_id)
        from sqlalchemy import select
        user_q = select(models.User.id).where(models.User.unit_id.in_(descendant_unit_ids))
        result = await db.execute(user_q)
        allowed_ids = [row[0] for row in result.all()]
        return DeliveryScopeFilter(
            scope_kind="unit",
            allowed_user_ids=allowed_ids,
            allowed_unit_ids=descendant_unit_ids,
        )

    return DeliveryScopeFilter(
        scope_kind="self",
        allowed_user_ids=[current_user.id],
        officer_id=current_user.id,
    )


async def _check_external_source_in_units(
    db: AsyncSession, record, unit_ids: List[int]
) -> bool:
    """Check if an external delivery's source resource belongs to given units.

    Supports source_type='lead', 'admission_profile', and 'collaborator'.
    Unknown source types return False (deny by default).
    """
    if not unit_ids:
        return False
    from sqlalchemy import select
    if record.source_type == "lead":
        from app.models.lead import Lead
        q = select(Lead.unit_id).where(Lead.id == record.source_id)
        result = await db.execute(q)
        row = result.first()
        return row is not None and row[0] in unit_ids
    if record.source_type == "admission_profile":
        from app.models.admission import AdmissionProfile
        from app.models.lead import Lead
        q = (
            select(Lead.unit_id)
            .join(AdmissionProfile, AdmissionProfile.lead_id == Lead.id)
            .where(AdmissionProfile.id == record.source_id)
        )
        result = await db.execute(q)
        row = result.first()
        return row is not None and row[0] in unit_ids
    if record.source_type == "collaborator":
        from app.models.collaborator import Collaborator
        q = select(Collaborator.unit_id).where(Collaborator.id == record.source_id)
        result = await db.execute(q)
        row = result.first()
        return row is not None and row[0] in unit_ids
    return False


async def _check_external_source_assigned_to(
    db: AsyncSession, record, officer_id: int
) -> bool:
    """Check if an external delivery's source is assigned to the given officer.

    Supports:
    - source_type='lead': Lead.assigned_officer_id
    - source_type='admission_profile': AdmissionProfile → Lead.assigned_officer_id
    - source_type='collaborator': Collaborator.managed_by_officer_id
    """
    from sqlalchemy import select
    from app.models.lead import Lead
    if record.source_type == "lead":
        q = select(Lead.assigned_officer_id).where(Lead.id == record.source_id)
    elif record.source_type == "admission_profile":
        from app.models.admission import AdmissionProfile
        q = (
            select(Lead.assigned_officer_id)
            .join(AdmissionProfile, AdmissionProfile.lead_id == Lead.id)
            .where(AdmissionProfile.id == record.source_id)
        )
    elif record.source_type == "collaborator":
        # Gói B lượt 4 — R70 (owner 30-11): người quản lý CTV chỉ thấy thông báo nguồn CTV khi còn qua vị từ B2 — CÙNG bản SQL
        # với danh sách (``notification_delivery_repository._build_scope_condition``).
        from app.models.collaborator import Collaborator
        from app.services.collaborator_service import collaborator_managed_by_sql

        q = select(Collaborator.id).where(Collaborator.id == record.source_id, collaborator_managed_by_sql(officer_id))
        return (await db.execute(q)).first() is not None
    else:
        return False
    result = await db.execute(q)
    row = result.first()
    return row is not None and row[0] == officer_id


async def get_delivery_for_user(
    delivery_id: int = Path(..., description="Delivery record ID"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
):
    """Get single delivery with IDOR check. Returns 404 on scope violation."""
    from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
    repo = NotificationDeliveryRepository(db)
    record = await repo.get_by_id(delivery_id)
    if not record:
        raise ResourceNotFoundError(detail="Delivery record not found")

    if current_user.role == UserRole.ADMIN:
        return record

    if current_user.role == UserRole.MANAGER and current_user.unit_id:
        from ..repositories.organization_repository import OrganizationRepository
        org_repo = OrganizationRepository(db)
        descendant_unit_ids = await org_repo.get_descendant_unit_ids(current_user.unit_id)
        from sqlalchemy import select
        if record.user_id:
            user_q = select(models.User.unit_id).where(models.User.id == record.user_id)
            result = await db.execute(user_q)
            row = result.first()
            if row and row[0] in descendant_unit_ids:
                return record
        elif record.recipient_kind == "external" and record.source_type and record.source_id:
            # External deliveries: check source ownership via unit hierarchy
            if await _check_external_source_in_units(db, record, descendant_unit_ids):
                return record
        raise ResourceNotFoundError(detail="Delivery record not found")

    # Officer scope
    if record.user_id == current_user.id:
        return record
    if record.user_id is None and record.recipient_kind == "external":
        if record.source_type in ("lead", "admission_profile", "collaborator") and record.source_id:
            if await _check_external_source_assigned_to(db, record, current_user.id):
                return record
    raise ResourceNotFoundError(detail="Delivery record not found")


async def get_config_filter(
    active_only: bool = True,
    current_user: models.User = Depends(get_current_active_user),
) -> bool:
    """
    Enforce active_only=True for non-admin users.

    Security:
    - Admin/Manager: Can set active_only=False to see draft/inactive items.
    - Others: Forced to view active_only=True.
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.MANAGER]:
        return True  # Force active only
    return active_only


# NEW: Ownership verification shortcuts for IDOR prevention
DistributionRuleAccessDep = Depends(get_distribution_rule_for_user)

# Đơn vị tổ chức: HAI cổng riêng, cờ đặc quyền do server giữ (xem khối
# "ORGANIZATIONAL UNIT ACCESS" ở trên). KHÔNG nối `Depends` vào
# `_resolve_organizational_unit_access` hay `get_organizational_unit_for_user`.
OrgUnitReadDep = Depends(get_organizational_unit_readonly)
OrgUnitWriteDep = Depends(get_organizational_unit_for_write)
# Tên cũ — giữ lại cho router chưa đổi tên, nay trỏ vào cổng GHI (mặc định
# CHẶT). Trước bản vá nó trỏ vào hàm có cờ client bật được qua query.
OrgUnitAccessDep = OrgUnitWriteDep


# =============================================================================
# PHASE 2: CONTEXT FILTERING DEPENDENCIES
# =============================================================================


class LeadListFilter:
    """
    Data class containing role-enforced filter parameters for lead listing.
    
    Returned by get_lead_list_filter dependency to provide pre-validated,
    role-enforced filtering parameters per AUTHORIZATION_GUIDELINES.md Section 5.
    """
    def __init__(
        self,
        assigned_officer_id: str | None,
        unit_id: int | None,
        unit_ids: list[int] | None,
        nav_source: str | None,
        scope: str | None,
        scope_officer_id: int | None,
        scope_unit_id: int | None,
        include_descendants: bool,
        loss_reason: str | None,
        effective_scope: dict | None,
        requesting_user: models.User,
        is_forced_officer_filter: bool = False
    ):
        self.assigned_officer_id = assigned_officer_id
        self.unit_id = unit_id
        self.unit_ids = unit_ids
        self.nav_source = nav_source
        self.scope = scope
        self.scope_officer_id = scope_officer_id
        self.scope_unit_id = scope_unit_id
        self.include_descendants = include_descendants
        self.loss_reason = loss_reason
        self.effective_scope = effective_scope
        self.requesting_user = requesting_user
        self.is_forced_officer_filter = is_forced_officer_filter

    def scope_kwargs(self) -> dict:
        """RBAC scope (officer/unit) as kwargs for lead queries — single source
        so list, export and count honour the SAME scope. Add any new scope
        field here so every consumer updates atomically (no silent drift)."""
        return {
            "assigned_officer_id": self.assigned_officer_id,
            "unit_id": self.unit_id,
            "unit_ids": self.unit_ids,
        }


async def get_lead_list_filter(
    assigned_officer_id: str | None = None,
    unit_id: int | None = None,
    nav_source: str | None = None,
    scope: str | None = None,
    scope_officer_id: int | None = None,
    scope_unit_id: int | None = None,
    include_descendants: bool | None = None,
    loss_reason: str | None = None,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> LeadListFilter:
    """
    Security Gateway for Lead listing with role-based filtering.
    
    Enforces role-based visibility rules:
    - Officers: Can ONLY see their assigned leads (forced filter)
    - Managers: Can filter by officers in their unit
    - Admins: Full access to all filters
    
    This dependency REPLACES inline role checks in router per
    AUTHORIZATION_GUIDELINES.md Section 5 (Context Filtering).
    
    Args:
        assigned_officer_id: Optional officer filter (ignored for non-admins)
        unit_id: Optional unit filter
        
    Returns:
        LeadListFilter with validated/sanitized parameters
    """
    user_role = current_user.role
    if user_role == UserRole.MANAGER:
        # Manager chưa gán đơn vị KHÔNG được rơi xuống nhánh dưới với
        # effective_unit_id = None (repository hiểu None là mọi đơn vị).
        manager_unit_scope_or_deny(current_user)
    normalized_scope = "unit" if scope == "team" else scope
    dashboard_ctx = None
    effective_scope = None
    unit_ids: list[int] | None = None
    includes_descendants = bool(include_descendants)

    should_resolve_dashboard_ctx = any(
        value is not None
        for value in (
            nav_source,
            normalized_scope,
            scope_officer_id,
            scope_unit_id,
            include_descendants,
        )
    )

    if should_resolve_dashboard_ctx:
        resolved_scope = normalized_scope
        if resolved_scope is None:
            if user_role == UserRole.OFFICER:
                resolved_scope = "personal"
            elif user_role == UserRole.MANAGER:
                resolved_scope = "unit"
            else:
                resolved_scope = "organization"

        dashboard_ctx = await get_officer_dashboard_scope(
            scope=resolved_scope,
            officer_id=scope_officer_id,
            unit_id=scope_unit_id,
            db=db,
            current_user=current_user,
        )
        includes_descendants = dashboard_ctx.includes_descendants
        if dashboard_ctx.effective_unit_ids:
            unit_ids = dashboard_ctx.effective_unit_ids
        # Personal scope: filter by assigned_officer_id only, not unit.
        # Matches dashboard active_leads counting (officer_repository L900).
        if dashboard_ctx.scope_kind == "personal":
            unit_ids = None
        effective_scope = {
            "scope_kind": dashboard_ctx.scope_kind,
            "label": dashboard_ctx.label,
            "forced_by_role": dashboard_ctx.forced_by_role,
            "includes_descendants": dashboard_ctx.includes_descendants,
        }
    
    # === OFFICER: Force their own ID, ignore any passed filter ===
    if user_role == UserRole.OFFICER:
        effective_officer_id = (
            str(dashboard_ctx.effective_officer_ids[0])
            if dashboard_ctx and dashboard_ctx.effective_officer_ids
            else str(current_user.id)
        )
        if effective_scope is None:
            effective_scope = {
                "scope_kind": "personal",
                "label": "Cá nhân (bắt buộc theo quyền)",
                "forced_by_role": True,
                "includes_descendants": False,
            }
        return LeadListFilter(
            assigned_officer_id=effective_officer_id,  # Force own ID
            unit_id=None,  # Officers cannot filter by unit
            unit_ids=unit_ids,
            nav_source=nav_source,
            scope=dashboard_ctx.scope_kind if dashboard_ctx else normalized_scope,
            scope_officer_id=dashboard_ctx.requested_officer_id if dashboard_ctx else scope_officer_id,
            scope_unit_id=dashboard_ctx.requested_unit_id if dashboard_ctx else scope_unit_id,
            include_descendants=includes_descendants,
            loss_reason=loss_reason,
            effective_scope=effective_scope,
            requesting_user=current_user,
            is_forced_officer_filter=True
        )
    
    # === MANAGER: Can filter by officers, force own unit ===
    if user_role == UserRole.MANAGER:
        effective_officer_id = assigned_officer_id
        effective_unit_id = current_user.unit_id

        if dashboard_ctx is not None:
            if len(dashboard_ctx.effective_officer_ids) == 1:
                effective_officer_id = str(dashboard_ctx.effective_officer_ids[0])
            if dashboard_ctx.effective_unit_ids:
                effective_unit_id = None
            elif dashboard_ctx.effective_unit_root_id is not None:
                effective_unit_id = dashboard_ctx.effective_unit_root_id
        elif effective_scope is None:
            effective_scope = {
                "scope_kind": "unit",
                "label": "Đơn vị",
                "forced_by_role": True,
                "includes_descendants": False,
            }

        return LeadListFilter(
            assigned_officer_id=effective_officer_id,
            unit_id=effective_unit_id,
            unit_ids=unit_ids,
            nav_source=nav_source,
            scope=dashboard_ctx.scope_kind if dashboard_ctx else normalized_scope,
            scope_officer_id=dashboard_ctx.requested_officer_id if dashboard_ctx else scope_officer_id,
            scope_unit_id=dashboard_ctx.requested_unit_id if dashboard_ctx else scope_unit_id,
            include_descendants=includes_descendants,
            loss_reason=loss_reason,
            effective_scope=effective_scope,
            requesting_user=current_user,
            is_forced_officer_filter=False
        )
    
    # === ADMIN: Full access ===
    effective_officer_id = assigned_officer_id
    effective_unit_id = unit_id

    if dashboard_ctx is not None:
        if len(dashboard_ctx.effective_officer_ids) == 1:
            effective_officer_id = str(dashboard_ctx.effective_officer_ids[0])
        if dashboard_ctx.effective_unit_ids:
            effective_unit_id = None
        elif dashboard_ctx.effective_unit_root_id is not None:
            effective_unit_id = dashboard_ctx.effective_unit_root_id

    return LeadListFilter(
        assigned_officer_id=effective_officer_id,
        unit_id=effective_unit_id,
        unit_ids=unit_ids,
        nav_source=nav_source,
        scope=dashboard_ctx.scope_kind if dashboard_ctx else normalized_scope,
        scope_officer_id=dashboard_ctx.requested_officer_id if dashboard_ctx else scope_officer_id,
        scope_unit_id=dashboard_ctx.requested_unit_id if dashboard_ctx else scope_unit_id,
        include_descendants=includes_descendants,
        loss_reason=loss_reason,
        effective_scope=effective_scope,
        requesting_user=current_user,
        is_forced_officer_filter=False
    )


# =============================================================================
# ADMISSION STATE MACHINE IDOR DEPENDENCIES
# Per ADMISSION_STATE_MACHINE_IMPLEMENTATION_PLAN.md Sections 2.2 and 3
# =============================================================================

async def get_admission_for_manager(
    profile_id: int = Path(..., description="Admission Profile ID"),
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> models.AdmissionProfile:
    """
    IDOR Protection for Manager actions (approve/reject).

    ✅ CRITICAL FIX #2: Added SELECT FOR UPDATE lock to prevent race conditions
    Scenario: 2 managers approve/reject same profile simultaneously
    Without lock: Both pass state check, last write wins (inconsistent state)
    With lock: Second request waits, then fails state validation

    Per ADMISSION_STATE_MACHINE_IMPLEMENTATION_PLAN.md Section 3.1.3:
    - Admin: Can access all profiles
    - Manager: Can access profiles where lead.unit_id == user.unit_id
    - Return 404 (not 403) for unauthorized access

    Used by:
    - POST /admissions/{id}/approve
    - POST /admissions/{id}/reject

    Args:
        profile_id: Admission profile ID
        current_user: Current authenticated user
        db: Database session

    Returns:
        AdmissionProfile with lead relationship loaded (LOCKED)

    Raises:
        ResourceNotFoundError: Profile not found OR unauthorized (fake 404)
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload  # Use selectinload to avoid LEFT JOIN

    # ✅ CRITICAL FIX #2: Acquire row lock for state-changing operations
    # Use selectinload (separate query) instead of joinedload (LEFT JOIN)
    # to avoid PostgreSQL "FOR UPDATE cannot be applied to nullable side of outer join"
    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(
            selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
            selectinload(models.AdmissionProfile.assigned_reviewer),
        )
        .with_for_update()  # ✅ CRITICAL: Prevent concurrent approve/reject
    )
    result = await db.execute(stmt)
    profile = result.scalar_one_or_none()

    if not profile:
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    # IDOR CHECK (after lock acquired) — 3-tier: Admin→all, Manager→unit, Officer→assigned+unit
    if current_user.role != UserRole.ADMIN:
        if not profile.lead or profile.lead.unit_id != current_user.unit_id:
            log.warning(
                "IDOR attempt: Manager tried to access profile from different unit",
                user_id=current_user.id,
                user_unit_id=current_user.unit_id,
                profile_id=profile_id,
                profile_unit_id=profile.lead.unit_id if profile.lead else None,
            )
            raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")
        # Officer: must also be the assigned officer
        if current_user.role == UserRole.OFFICER:
            if profile.lead.assigned_officer_id != current_user.id:
                log.warning(
                    "IDOR attempt: Officer tried to access profile not assigned to them",
                    user_id=current_user.id,
                    profile_id=profile_id,
                    assigned_officer_id=profile.lead.assigned_officer_id,
                )
                raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    return profile


async def get_admission_for_admin_locked(
    profile_id: int = Path(..., description="Admission Profile ID"),
    current_admin: models.User = Depends(require_admin),
    db: AsyncSession = Depends(database.get_db),
) -> models.AdmissionProfile:
    """SELECT FOR UPDATE admin-scope dependency cho admin-rollback (T17).

    Trước đây admissions_v2.py admin_rollback dùng ``db.get()`` không lock
    → race với confirm/finalize/publish có thể tạo last-write-wins +
    status_history sai thứ tự. Pattern mirror ``get_admission_for_manager``
    (line 2166) nhưng KHÔNG có IDOR check vì admin có global scope (đã
    enforce qua ``require_admin`` dep).

    Eager-load (cùng shape với manager dep): lead.assigned_officer +
    assigned_reviewer — _populate_response_fields() và post-commit
    notification helper expect các relation này có sẵn.

    Raises:
        ResourceNotFoundError: profile_id không tồn tại (anti-enumeration
        404 — KHÔNG 403 để khớp IDOR convention chung).
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(
            selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
            selectinload(models.AdmissionProfile.assigned_reviewer),
        )
        .with_for_update()
    )
    result = await db.execute(stmt)
    profile = result.scalar_one_or_none()

    if not profile:
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    return profile


async def get_admission_for_user(
    profile_id: int = Path(..., description="Admission Profile ID"),
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> models.AdmissionProfile:
    """
    IDOR Protection for Officer/Manager actions (resubmit, update).

    ✅ CRITICAL FIX #2: Added SELECT FOR UPDATE lock
    Prevents race conditions in resubmit operations

    Per ADMISSION_STATE_MACHINE_IMPLEMENTATION_PLAN.md Section 3.2:
    - Admin: Can access all profiles
    - Officer: Can access profiles where lead.unit_id == user.unit_id
    - Manager: Can access profiles where lead.unit_id == user.unit_id
    - Return 404 (not 403) for unauthorized access

    Used by:
    - POST /admissions/{id}/resubmit

    Args:
        profile_id: Admission profile ID
        current_user: Current authenticated user
        db: Database session

    Returns:
        AdmissionProfile with lead relationship loaded (LOCKED)

    Raises:
        ResourceNotFoundError: Profile not found OR unauthorized (fake 404)
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload  # Use selectinload to avoid LEFT JOIN

    # ✅ CRITICAL FIX #2: Acquire row lock for resubmit
    # Use selectinload (separate query) instead of joinedload (LEFT JOIN)
    # to avoid PostgreSQL "FOR UPDATE cannot be applied to nullable side of outer join"
    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(
            selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
            selectinload(models.AdmissionProfile.assigned_reviewer),
        )
        .with_for_update()
    )
    result = await db.execute(stmt)
    profile = result.scalar_one_or_none()

    if not profile:
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    # IDOR CHECK — 3-tier: Admin→all, Manager→unit, Officer→assigned+unit
    if current_user.role != UserRole.ADMIN:
        if not profile.lead or profile.lead.unit_id != current_user.unit_id:
            log.warning(
                "IDOR attempt: User tried to access profile from different unit",
                user_id=current_user.id,
                user_unit_id=current_user.unit_id,
                profile_id=profile_id,
                profile_unit_id=profile.lead.unit_id if profile.lead else None,
            )
            raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")
        # Officer: must also be the assigned officer
        if current_user.role == UserRole.OFFICER:
            if profile.lead.assigned_officer_id != current_user.id:
                log.warning(
                    "IDOR attempt: Officer tried to access profile not assigned to them",
                    user_id=current_user.id,
                    profile_id=profile_id,
                    assigned_officer_id=profile.lead.assigned_officer_id,
                )
                raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    return profile


async def get_admission_for_fee_collection(
    profile_id: int = Path(..., description="Admission Profile ID"),
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> models.AdmissionProfile:
    """
    IDOR protection for application-fee collection.

    This is a write dependency, so it locks the profile row. Scope mirrors the
    Finance fee authorization surface without its post-decision state gate:
    application fees are collected while profiles are still draft/submitted.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(
            selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
            selectinload(models.AdmissionProfile.assigned_reviewer),
        )
        .with_for_update()
    )
    result = await db.execute(stmt)
    profile = result.scalar_one_or_none()

    if not profile:
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    lead = profile.lead
    role = current_user.role
    authorized = False

    if role == UserRole.ADMIN:
        authorized = True
    elif lead is not None and lead.unit_id is not None:
        if role in (UserRole.MANAGER, UserRole.ACCOUNTANT):
            authorized = lead.unit_id == current_user.unit_id
        elif role == UserRole.OFFICER:
            authorized = (
                lead.unit_id == current_user.unit_id
                and lead.assigned_officer_id is not None
                and lead.assigned_officer_id == current_user.id
            )

    if not authorized:
        log.warning(
            "IDOR attempt: user tried to collect application fee outside scope",
            user_id=current_user.id,
            user_role=str(role),
            user_unit_id=current_user.unit_id,
            profile_id=profile_id,
            profile_unit_id=lead.unit_id if lead else None,
            assigned_officer_id=lead.assigned_officer_id if lead else None,
        )
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    return profile


# Roles allowed to hit admission read endpoints. Anything outside this
# allow-list (accountant, regular user, collaborator, etc.) is rejected
# at the dependency layer regardless of unit_id, so callers can't sneak
# in via routes that aren't behind CasbinAuth. ADM-001 review fix.
_ADMISSION_READ_ALLOWED_ROLES = frozenset({
    UserRole.ADMIN,
    UserRole.MANAGER,
    UserRole.OFFICER,
})


async def get_admission_for_user_read(
    profile_id: int = Path(..., description="Admission Profile ID"),
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> models.AdmissionProfile:
    """
    IDOR Protection for read-only admission endpoints (fee-status, detail).

    Same 3-tier scope as ``get_admission_for_user`` but WITHOUT
    ``SELECT FOR UPDATE``. State-changing endpoints (approve/reject/resubmit)
    must keep using the locking variants.

    Role allow-list (ADM-001 review fix): only ADMIN, MANAGER, OFFICER may
    reach this dependency. Accountant / regular user / collaborator are
    rejected up front so a route that forgets to add CasbinAuth doesn't
    silently leak fee fields to staff outside the admission scope.

    - Admin: Can access all profiles
    - Officer: Can access profiles where lead.unit_id == user.unit_id
              AND lead.assigned_officer_id == user.id
    - Manager: Can access profiles where lead.unit_id == user.unit_id
    - Anyone else: rejected (404 fake)
    - Return 404 (not 403) for unauthorized access

    Used by:
    - GET /admissions/{id}/fee-status

    Raises:
        ResourceNotFoundError: Profile not found OR unauthorized (fake 404)
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    # Defense-in-depth role gate (in addition to any RBAC at the route).
    # Outside the admission allow-list → fake 404, never 403, to avoid
    # leaking that the profile ID is real.
    if current_user.role not in _ADMISSION_READ_ALLOWED_ROLES:
        log.warning(
            "IDOR attempt: non-admission role tried to read profile",
            user_id=current_user.id,
            user_role=str(current_user.role),
            profile_id=profile_id,
        )
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(
            selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
            selectinload(models.AdmissionProfile.assigned_reviewer),
        )
    )
    result = await db.execute(stmt)
    profile = result.scalar_one_or_none()

    if not profile:
        raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    if current_user.role != UserRole.ADMIN:
        if not profile.lead or profile.lead.unit_id != current_user.unit_id:
            log.warning(
                "IDOR attempt: User tried to read profile from different unit",
                user_id=current_user.id,
                user_unit_id=current_user.unit_id,
                profile_id=profile_id,
                profile_unit_id=profile.lead.unit_id if profile.lead else None,
            )
            raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")
        if current_user.role == UserRole.OFFICER:
            if profile.lead.assigned_officer_id != current_user.id:
                log.warning(
                    "IDOR attempt: Officer tried to read profile not assigned to them",
                    user_id=current_user.id,
                    profile_id=profile_id,
                    assigned_officer_id=profile.lead.assigned_officer_id,
                )
                raise ResourceNotFoundError(detail=f"Admission profile {profile_id} not found")

    return profile


async def get_admission_for_document_history(
    profile: models.AdmissionProfile = Depends(get_admission_for_user_read),
    current_user: models.User = Depends(get_current_active_user),
) -> models.AdmissionProfile:
    """GĐ1b K2 (đặc tả bản 3.6 §4.7, §4.6b): lịch sử giấy + tệp bằng chứng — CHỈ Quản lý trong phạm vi / Admin.

    Phạm vi hồ sơ qua ``get_admission_for_user_read`` (3 tầng, 404 giả); thêm cổng vai: cán bộ (kể cả cán bộ được cấp
    duyệt chéo), kế toán ⇒ 404 cùng thân — không lộ hồ sơ tồn tại.
    """
    if current_user.role not in (UserRole.ADMIN, UserRole.MANAGER):
        raise ResourceNotFoundError(detail=f"Admission profile {profile.id} not found")
    return profile


async def get_optional_profile_cultural_for_audience(
    profile_id: Optional[int] = Query(
        None,
        ge=1,
        # INT4 max của AdmissionProfile.id — chặn 500 asyncpg out-of-range.
        le=2_147_483_647,
        description=(
            "Hồ sơ đang thêm nguyện vọng. Khi truyền, BE lọc phương thức theo "
            "trình độ văn hóa (cultural_education_level) của hồ sơ. Bỏ trống = "
            "không lọc (hiện tất cả)."
        ),
    ),
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> Optional[str]:
    """IDOR-scoped đọc ``cultural_education_level`` cho bộ lọc phương thức theo
    trình độ văn hóa (AddChoiceDialog / GET /paths/by-round).

    - ``profile_id`` không truyền → trả ``None`` → KHÔNG lọc.
    - Scope 3-tier MIRROR ``get_admission_for_user_read``: admin mọi hồ sơ;
      manager cùng unit; officer cùng unit + được phân công. Ngoài phạm vi /
      không tồn tại → **404 fake** (không leak existence) — chặn oracle suy
      trình độ văn hóa hồ sơ người khác qua chênh lệch danh sách path.

    Trả ``cultural_education_level`` (có thể ``None`` nếu hồ sơ chưa khai) — KHÔNG
    trả object hồ sơ, để router/service không vô tình lộ field khác.
    """
    if profile_id is None:
        return None

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    # Fake 404 dùng chung mọi nhánh — không leak existence/role (404 chứ 403).
    not_found = f"Admission profile {profile_id} not found"

    # Defense-in-depth role gate.
    if current_user.role not in _ADMISSION_READ_ALLOWED_ROLES:
        log.warning(
            "IDOR attempt: non-admission role read profile cultural for filter",
            user_id=current_user.id,
            user_role=str(current_user.role),
            profile_id=profile_id,
        )
        raise ResourceNotFoundError(detail=not_found)

    stmt = (
        select(models.AdmissionProfile)
        .where(models.AdmissionProfile.id == profile_id)
        .options(selectinload(models.AdmissionProfile.lead))
    )
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise ResourceNotFoundError(detail=not_found)

    if current_user.role != UserRole.ADMIN:
        if not profile.lead or profile.lead.unit_id != current_user.unit_id:
            log.warning(
                "IDOR attempt: user read profile cultural from different unit",
                user_id=current_user.id,
                user_unit_id=current_user.unit_id,
                profile_id=profile_id,
            )
            raise ResourceNotFoundError(detail=not_found)
        if current_user.role == UserRole.OFFICER:
            if profile.lead.assigned_officer_id != current_user.id:
                log.warning(
                    "IDOR attempt: officer read profile cultural not assigned",
                    user_id=current_user.id,
                    profile_id=profile_id,
                    assigned_officer_id=profile.lead.assigned_officer_id,
                )
                raise ResourceNotFoundError(detail=not_found)

    return profile.cultural_education_level


# ==============================================================================
# FSM VALIDATION DEPENDENCIES (Smart Dependencies Pattern)
# ==============================================================================

async def validate_status_transition(
    to_status_id: str,
    lead_id: int,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user)
) -> models.ConsultationStatus:
    """
    Smart Dependency: Validate FSM transition BEFORE updating lead status.
    
    This dependency enforces RULE #12: Backend must validate transitions.
    
    Args:
        to_status_id: Target status ID
        lead_id: Lead ID to update
        db: Database session
        current_user: Authenticated user
        
    Returns:
        Validated ConsultationStatus object
        
    Raises:
        ResourceNotFoundError: If lead or status not found (404)
        BusinessRuleViolation: If transition violates FSM rules (400)
        
    Architecture Compliance:
        - Smart Dependency: ALL validation logic here
        - Dumb Router: Just coordinates service + commit
        - Service: Pure Python, no HTTPException
    """
    from ..repositories.lead_repository import LeadRepository
    from ..services.phase_manager import derive_phase_from_admission
    from ..services.fsm_engine import is_transition_allowed
    from ..utils.exceptions import BusinessRuleViolation
    
    # 1. Get lead with relationships for phase derivation
    repo = LeadRepository(db)
    lead = await repo.get_by_id_full(lead_id)

    if not lead:
        raise ResourceNotFoundError(f"Lead {lead_id} not found")
    
    # 2. Get target status
    to_status = await db.get(models.ConsultationStatus, to_status_id)
    if not to_status:
        raise ResourceNotFoundError(f"Status {to_status_id} not found")
    
    # 3. Derive lead phase from current-year admission_profile.
    # Wave 4 #15b: replaces ``lead.admission_profile`` (singular relationship,
    # removed) with the per-year helper. ``current_intake_year`` from
    # ``system_config`` defaults to 2026 if the row is missing — matches
    # the storefront default seeded by phase1_13.
    from ..services.system_config_service import SystemConfigService
    current_year = await SystemConfigService(db).get_value(
        "current_intake_year", 2026
    )
    if isinstance(current_year, str):
        current_year = int(current_year)
    current_profile = lead.current_admission_profile(current_year)
    lead_phase = derive_phase_from_admission(current_profile).value
    
    # 4. ✅ RULE #12: Validate transition using FSM engine
    is_allowed = await is_transition_allowed(
        db=db,
        from_status_id=lead.consultation_status_id,
        to_status_id=to_status_id,
        lead_phase=lead_phase,
        user_role=current_user.role
    )
    
    if not is_allowed:
        log.warning(
            "FSM validation failed - invalid transition",
            user_id=current_user.id,
            lead_id=lead_id,
            from_status=lead.consultation_status_id,
            to_status=to_status_id,
            lead_phase=lead_phase,
            user_role=current_user.role
        )
        raise BusinessRuleViolation(
            f"Invalid status transition from {lead.consultation_status_id or 'NULL'} "
            f"to {to_status_id}. Not allowed in current phase '{lead_phase}' "
            f"for role '{current_user.role}'."
        )
    
    log.info(
        "FSM validation passed",
        user_id=current_user.id,
        lead_id=lead_id,
        from_status=lead.consultation_status_id,
        to_status=to_status_id,
        lead_phase=lead_phase
    )

    return to_status


# =============================================================================
# KPI PLANNING IDOR DEPENDENCIES (Phase A6 — spec §2.6)
# =============================================================================

async def get_kpi_plan_for_user(
    plan_id: int = Path(..., description="KPI Plan ID"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(require_admin_or_manager),
) -> "models.KpiPlan":
    """
    IDOR-safe: Admin sees all, Manager sees only own unit's plans.
    Returns 404 if not found OR not authorized (never 403).
    """
    from ..repositories.kpi_planning_repository import KpiPlanningRepository

    repo = KpiPlanningRepository(db)
    plan = await repo.get_plan_by_id(plan_id, with_months=True)

    if not plan or not plan.is_active:
        raise ResourceNotFoundError(detail="KPI Plan not found")

    if current_user.role == "admin":
        return plan

    if current_user.role == "manager" and plan.unit_id == current_user.unit_id:
        return plan

    raise ResourceNotFoundError(detail="KPI Plan not found")  # 404, not 403


async def get_kpi_plan_with_deleted_for_user(
    plan_id: int = Path(..., description="KPI Plan ID"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(require_admin_or_manager),
) -> "models.KpiPlan":
    """
    Cùng phạm vi với ``get_kpi_plan_for_user``, nhận cả kế hoạch đã xoá mềm.

    CHỈ cho đường ĐỌC lịch sử. Đường ghi dùng ``get_kpi_plan_for_user``.
    """
    from ..repositories.kpi_planning_repository import KpiPlanningRepository

    plan = await KpiPlanningRepository(db).get_plan_by_id(
        plan_id, include_inactive=True
    )
    if plan is not None and (
        current_user.role == "admin" or plan.unit_id == current_user.unit_id
    ):
        return plan
    raise ResourceNotFoundError(detail="KPI Plan not found")  # 404, not 403


async def get_kpi_plan_month_for_user(
    month_id: int = Path(..., description="KPI Plan Month ID"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(require_admin_or_manager),
) -> "models.KpiPlanMonth":
    """
    IDOR-safe for plan month. Joins plan to check unit scope.
    Returns 404 if not found OR not authorized (never 403).
    """
    from ..repositories.kpi_planning_repository import KpiPlanningRepository

    repo = KpiPlanningRepository(db)
    month = await repo.get_month_with_plan(month_id)

    if not month or not month.plan.is_active:
        raise ResourceNotFoundError(detail="KPI Plan Month not found")

    if current_user.role == "admin":
        return month

    if current_user.role == "manager" and month.plan.unit_id == current_user.unit_id:
        return month

    raise ResourceNotFoundError(detail="KPI Plan Month not found")  # 404, not 403


async def get_kpi_plan_months_for_user(
    data: BatchOverrideRequest,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(require_admin_or_manager),
) -> List["models.KpiPlanMonth"]:
    """
    Như ``get_kpi_plan_month_for_user``, cho cả loạt tháng ghi trong thân yêu cầu.

    Thiếu hoặc ngoài phạm vi dù chỉ MỘT tháng thì từ chối cả loạt.
    """
    from ..repositories.kpi_planning_repository import KpiPlanningRepository

    months = await KpiPlanningRepository(db).list_months_with_plan(data.month_ids)
    complete = len(months) == len(set(data.month_ids))
    if complete and (
        current_user.role == "admin"
        or all(m.plan.unit_id == current_user.unit_id for m in months)
    ):
        return months
    raise ResourceNotFoundError(  # 404, not 403
        detail="Có tháng không còn trong kế hoạch nào."
    )


async def get_kpi_month_fields_to_reset(
    data: MonthResetRequest,
    current_user: models.User = Depends(require_admin_or_manager),
) -> Optional[List[str]]:
    """
    Các ô người gọi được bỏ số đặt tay. ``None`` là mọi ô.

    Ngày công chỉ quản trị đặt được nên cũng chỉ quản trị bỏ được: quản lý bỏ hết là bỏ
    các mục tiêu, gọi đích danh ngày công thì 403.
    """
    from ..services.kpi_planning_service import OVERRIDABLE_FIELDS, WORKING_DAYS

    if current_user.role == "admin":
        return data.fields
    if data.fields is None:
        return sorted(OVERRIDABLE_FIELDS)
    if WORKING_DAYS in data.fields:
        raise PermissionDeniedError(detail="Chỉ quản trị bỏ được ngày công đã đặt.")
    return data.fields


async def get_kpi_plan_preview_for_user(
    data: KpiPlanPreview,
    current_user: models.User = Depends(require_admin_or_manager),
) -> KpiPlanPreview:
    """Quản lý chỉ xem trước được kế hoạch của đơn vị mình (404)."""
    if (
        current_user.role == "manager"
        and data.unit_id != manager_unit_scope_or_deny(current_user)
    ):
        raise ResourceNotFoundError(detail="Không tìm thấy đơn vị.")
    return data


# =============================================================================
# COLLABORATOR SYSTEM DEPENDENCIES (Phase 1)
# =============================================================================


async def require_collaborator_role(
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """Requires user to have collaborator role."""
    if current_user.role != UserRole.COLLABORATOR:
        raise PermissionDeniedError("Collaborator access required")
    return current_user


async def get_own_collaborator(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(require_collaborator_role),
) -> models.Collaborator:
    """Load Collaborator record linked to current user. Checks active status."""
    from ..repositories.collaborator_repository import CollaboratorRepository

    repo = CollaboratorRepository(db)
    collab = await repo.get_by_user_id(current_user.id)
    if not collab:
        raise ResourceNotFoundError("Collaborator profile not found")
    if collab.status not in ("active", "suspended"):
        raise BusinessRuleViolation("Collaborator account is not active")
    return collab


async def get_collaborator_for_user(
    collaborator_id: int = Path(...),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> models.Collaborator:
    """
    IDOR protection for collaborator access:
    - Admin: all collaborators
    - Manager: collaborators in their unit
    - Returns 404 for unauthorized (not 403)

    Dùng cho đường GHI (PUT / approve / reactivate / suspend). Đường XEM chi tiết đi :func:`get_collaborator_for_read` (gói B
    lượt 5 — R74: thêm Kế toán toàn trường, vai khác gọi lại hàm này).
    """
    from ..repositories.collaborator_repository import CollaboratorRepository

    repo = CollaboratorRepository(db)
    collab = await repo.get_by_id(collaborator_id)
    if not collab:
        raise ResourceNotFoundError("Collaborator not found")
    if current_user.role == UserRole.ADMIN:
        return collab
    if current_user.role == UserRole.MANAGER:
        if collab.unit_id == current_user.unit_id:
            return collab
    if current_user.role == UserRole.OFFICER:
        # Gói B lượt 4 — R70 (owner 30-11): quyền xem theo ``managed_by`` áp CÙNG vị từ B2 (chủ sở hữu
        # ``collaborator_service.collaborator_managed_by``) — cán bộ đã rời đơn vị CTV không còn xem được CTV ấy.
        from ..services.collaborator_service import collaborator_managed_by

        if collaborator_managed_by(collab, current_user):
            return collab
    raise ResourceNotFoundError("Collaborator not found")


#: Gói B lượt 5 — R74 (owner 30-11, khớp Q-B3 "Kế toán xem CTV toàn trường"): vai được XEM chi tiết MỌI CTV — CHỈ ở cổng đọc
#: :func:`get_collaborator_for_read`. Danh sách ``GET /api/collaborators`` cho Kế toán toàn trường vì router không lọc vai này
#: (khoá khớp nhau bằng test AZ18). Không cấp quyền sửa / duyệt / tạm ngưng / kích hoạt lại.
COLLABORATOR_READ_ALL_ROLES = frozenset({UserRole.ACCOUNTANT})


async def get_collaborator_for_read(
    collaborator_id: int = Path(...),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> models.Collaborator:
    """Cổng ĐỌC chi tiết CTV (``GET /api/collaborators/{id}``) — TẦNG CHỦ SỞ HỮU của câu hỏi "ai xem được chi tiết CTV".

    - Vai thuộc :data:`COLLABORATOR_READ_ALL_ROLES` (Kế toán — R74): mọi CTV toàn trường; không tồn tại ⇒ 404.
    - Vai khác: CHÍNH luật của :func:`get_collaborator_for_user` (không chép).
    Các đường GHI (PUT / approve / reactivate / suspend) vẫn dùng :func:`get_collaborator_for_user` ⇒ Kế toán vẫn 404 ở đó
    (thêm lớp ``require_admin_or_manager`` của router) — cổng đọc này không được nối vào đường ghi.
    """
    if current_user.role in COLLABORATOR_READ_ALL_ROLES:
        from ..repositories.collaborator_repository import CollaboratorRepository

        collab = await CollaboratorRepository(db).get_by_id(collaborator_id)
        if not collab:
            raise ResourceNotFoundError("Collaborator not found")
        return collab
    return await get_collaborator_for_user(collaborator_id=collaborator_id, db=db, current_user=current_user)


# Vai trò được phép GẮN vào một hồ sơ CTV qua ``user_id`` — MỘT nguồn ở ``app/core/constants.py`` (giữ tên ở đây cho nơi
# đã tham chiếu). Vị từ đầy đủ (vai + đơn vị): ``collaborator_service.collaborator_link_target_allowed``.
from .constants import COLLABORATOR_LINKABLE_ROLES  # noqa: E402,F401


def collaborator_unit_choices(current_user: models.User) -> Optional[List[int]]:
    """Đơn vị người gọi được chọn cho hồ sơ CTV MỚI — MỘT nguồn cho cổng :func:`validate_collaborator_create` và ô chọn đơn vị
    của giao diện (``GET /api/users/me/assignable-units``, gói B lượt 3 — R67). ``None`` ⇒ mọi đơn vị (Quản trị); vai được
    tạo CTV khác ⇒ ĐÚNG ``User.unit_id`` của người gọi (Cán bộ còn bị dịch vụ ép về đơn vị mình); chưa có đơn vị hoặc vai không
    được tạo ⇒ ``[]``. Không kèm đơn vị con."""
    from .constants import COLLABORATOR_CREATOR_ROLES

    if current_user.role == UserRole.ADMIN:
        return None
    if current_user.role not in COLLABORATOR_CREATOR_ROLES or current_user.unit_id is None:
        return []
    return [current_user.unit_id]


async def validate_collaborator_create(
    data,
    db: AsyncSession,
    current_user: models.User,
) -> None:
    """Cổng phân quyền cho POST /api/collaborators — TẦNG CHỦ SỞ HỮU.

    Ba bất biến, mỗi cái một nhánh (để mỗi nhánh có test và đột biến riêng):
      (0) vai người gọi thuộc ``COLLABORATOR_CREATOR_ROLES`` — xét ĐẦU TIÊN, trước MỌI tra cứu (gói B mục 12): vai không
          được tạo (Kế toán — thừa kế Casbin của Cán bộ) nhận CÙNG một 403 bất kể ``user_id`` ⇒ hết dò tài khoản bằng
          404 (không gắn được) / 403 (tài khoản thường cùng đơn vị);
      (a) ``user_id`` chỉ trỏ tới tài khoản KHÔNG phải nhân sự
          (COLLABORATOR_LINKABLE_ROLES) — áp cho MỌI vai, kể cả admin;
      (b) người không phải admin chỉ thao tác TRONG đơn vị của mình: đơn vị của
          CTV mới và đơn vị của user được gắn đều phải là đơn vị người gọi.
    Officer vẫn bị service ép unit_id/managed_by về chính mình (không đổi).
    404 thay 403 cho user không hợp lệ: không lộ sự tồn tại.
    """
    from .constants import COLLABORATOR_CREATE_DENIED_DETAIL, COLLABORATOR_CREATOR_ROLES

    if current_user.role not in COLLABORATOR_CREATOR_ROLES:
        raise PermissionDeniedError(detail=COLLABORATOR_CREATE_DENIED_DETAIL)
    caller_unit = None
    if current_user.role != UserRole.ADMIN:
        caller_unit = current_user.unit_id
        if caller_unit is None:
            raise PermissionDeniedError(
                detail="Tài khoản chưa được gán đơn vị; không thể tạo cộng tác viên."
            )
        # Gói B lượt 3: tập đơn vị lấy từ ``collaborator_unit_choices`` (cùng nguồn với ô chọn của giao diện) — với Quản lý đã
        # có đơn vị, tập ấy đúng bằng ``[caller_unit]`` như trước (không đổi luật).
        # Gói B lượt 5 — R73 (owner 30-11): câu 404 dùng CHUNG ``USER_UNIT_OUT_OF_SCOPE_DETAIL`` (như R60 / R65 — R68). Đơn vị
        # không tồn tại cũng ngoài tập ⇒ CÙNG (mã, câu), KHÔNG tra tồn tại trước — không lộ đơn vị có tồn tại hay không.
        if (
            current_user.role == UserRole.MANAGER
            and data.unit_id is not None
            and data.unit_id not in collaborator_unit_choices(current_user)
        ):
            raise ResourceNotFoundError(detail=USER_UNIT_OUT_OF_SCOPE_DETAIL)
    if data.user_id is not None:
        from ..services.collaborator_service import collaborator_link_target_allowed

        # Cổng sớm (không khoá). Dịch vụ KHOÁ + đọc lại bằng CÙNG vị từ ngay trước khi ghi vai (PR-B lượt 2, Codex điểm
        # chặn 4): giữa cổng này và lúc ghi, tài khoản có thể vừa thành Cán bộ và được cấp quyền duyệt chéo.
        target = await db.get(models.User, data.user_id)
        if not collaborator_link_target_allowed(target, current_user):
            raise ResourceNotFoundError(f"User {data.user_id} not found")


async def get_validated_collaborator_create(
    data: CollaboratorCreate,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(check_permission),
) -> CollaboratorCreate:
    """Dependency bọc ``validate_collaborator_create`` cho router (body parse một lần)."""
    await validate_collaborator_create(data, db, current_user)
    return data


#: F8 (vá gấp 10-12-2026): vai được thấy claim CTV — danh sách CHO PHÉP, fail-closed. MỘT nguồn cho cổng DANH SÁCH
#: :func:`get_lead_claim_list_unit_scope` và cổng chi tiết / duyệt :func:`get_lead_claim_for_review`. Kế toán thừa kế Casbin
#: của Cán bộ (dòng ``/api/collaborators/{id}`` GET khớp cả ``/api/collaborators/claims`` theo ``keyMatch4`` — F1b) nên
#: Casbin KHÔNG chặn được; trước bản vá Kế toán rơi vào nhánh "không lọc" của danh sách và đọc claim MỌI đơn vị kèm
#: ``claim_data`` (số điện thoại, email đầy đủ). Câu "Kế toán có được xem claim / hoa hồng không" CHỜ OWNER (kho nợ 64) —
#: KHÔNG mở ở đây; muốn mở thì sửa ở đây và ở cổng danh sách (chỉ Quản trị được phạm vi toàn trường).
LEAD_CLAIM_VIEWER_ROLES = frozenset({UserRole.ADMIN, UserRole.MANAGER})


async def get_lead_claim_list_unit_scope(
    current_user: models.User = Depends(check_permission),
) -> Optional[int]:
    """Cổng DANH SÁCH claim CTV (``GET /api/collaborators/claims``) — TẦNG CHỦ SỞ HỮU của "ai xem, trong phạm vi nào" (F8).

    - Vai ngoài :data:`LEAD_CLAIM_VIEWER_ROLES` ⇒ 404 (như Cán bộ ở thân route — không lộ route; Casbin vẫn chặn trước bằng
      403 cho vai không có dòng GET nào khớp, vd. Cộng tác viên, người dùng thường).
    - Quản trị ⇒ ``None`` = mọi đơn vị (repository coi ``unit_id=None`` là không lọc).
    - Vai còn lại trong tập (Quản lý) ⇒ đúng đơn vị của mình qua :func:`manager_unit_scope_or_deny` (chưa gán ⇒ 403).
    Nới tập vai sau này KHÔNG tự cho thấy toàn trường: chỉ nhánh Quản trị trả ``None``.
    """
    if current_user.role not in LEAD_CLAIM_VIEWER_ROLES:
        raise ResourceNotFoundError("Not found")
    if current_user.role == UserRole.ADMIN:
        return None
    return manager_unit_scope_or_deny(current_user)


async def get_lead_claim_for_review(
    claim_id: int = Path(...),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> models.LeadClaim:
    """Admin/Manager can review claims. IDOR via unit scope.

    F8: vai ngoài :data:`LEAD_CLAIM_VIEWER_ROLES` ⇒ 404 ngay, TRƯỚC khi tra claim (cùng câu, cùng mã với "không tồn tại").
    """
    from ..repositories.lead_claim_repository import LeadClaimRepository

    if current_user.role not in LEAD_CLAIM_VIEWER_ROLES:
        raise ResourceNotFoundError("Claim not found")
    repo = LeadClaimRepository(db)
    claim = await repo.get_by_id(claim_id)
    if not claim:
        raise ResourceNotFoundError("Claim not found")
    if current_user.role == UserRole.ADMIN:
        return claim
    if current_user.role == UserRole.MANAGER:
        if claim.collaborator and claim.collaborator.unit_id == current_user.unit_id:
            return claim
    raise ResourceNotFoundError("Claim not found")


# =============================================================================
# COMMISSION SYSTEM DEPENDENCIES (Phase 2)
# =============================================================================


async def get_commission_policy_for_admin(
    policy_id: int = Path(...),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> "models.CommissionPolicy":
    """Admin-only access to commission policies."""
    if current_user.role != UserRole.ADMIN:
        raise ResourceNotFoundError("Policy not found")

    from ..repositories.commission_repository import CommissionPolicyRepository
    repo = CommissionPolicyRepository(db)
    policy = await repo.get_by_id(policy_id)
    if not policy:
        raise ResourceNotFoundError("Policy not found")
    return policy


async def get_commission_record_for_user(
    record_id: int = Path(...),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(get_current_active_user),
) -> "models.CommissionRecord":
    """
    IDOR protection for commission records:
    - Admin: all records
    - Manager: records in their unit
    """
    from ..repositories.commission_repository import CommissionRecordRepository
    repo = CommissionRecordRepository(db)
    record = await repo.get_by_id(record_id)
    if not record:
        raise ResourceNotFoundError("Commission record not found")
    if current_user.role == UserRole.ADMIN:
        return record
    if current_user.role == UserRole.MANAGER:
        if record.collaborator and record.collaborator.unit_id == current_user.unit_id:
            return record
    raise ResourceNotFoundError("Commission record not found")


# ============================================================
# Phase 3 Multi-NV IDOR gates (GAP-13 v0.6)
# Memory: lead-active-user-casbin-pr4 precedent — raise 404 (not 403)
# ============================================================


async def get_choice_for_user(
    choice_id: int = Path(..., description="Admission Profile Choice ID"),
    current_user: "models.User" = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> "models.AdmissionProfileChoice":
    """IDOR gate for Officer/Manager mutations on a choice.

    3-tier scope (Phase 3 parity với get_admission_for_user):
    - Admin: all choices
    - Manager: choices whose profile.lead.unit_id == user.unit_id
    - Officer: choices whose profile.lead.assigned_officer_id == user.id

    Returns 404 (not 403) for unauthorized — anti-enumeration.

    Used by:
    - PATCH /api/v2/admissions/{profile_id}/choices/{choice_id}/scores
    - PATCH /api/v2/admissions/{profile_id}/choices/{choice_id}
    - DELETE /api/v2/admissions/{profile_id}/choices/{choice_id}
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from ..repositories.admission_profile_choice_repository import (
        AdmissionProfileChoiceRepository,
    )

    stmt = (
        select(models.AdmissionProfileChoice)
        .where(models.AdmissionProfileChoice.id == choice_id)
        .options(
            selectinload(models.AdmissionProfileChoice.profile)
            .selectinload(models.AdmissionProfile.lead)
            .selectinload(models.Lead.assigned_officer),
        )
    )
    result = await db.execute(stmt)
    choice = result.scalar_one_or_none()

    if choice is None:
        raise ResourceNotFoundError(
            detail=f"Choice {choice_id} not found"
        )

    if current_user.role != UserRole.ADMIN:
        profile = choice.profile
        if not profile or not profile.lead or profile.lead.unit_id != current_user.unit_id:
            log.warning(
                "IDOR attempt: User tried to access choice from different unit",
                user_id=current_user.id,
                user_unit_id=current_user.unit_id,
                choice_id=choice_id,
            )
            raise ResourceNotFoundError(
                detail=f"Choice {choice_id} not found"
            )
        if current_user.role == UserRole.OFFICER:
            if profile.lead.assigned_officer_id != current_user.id:
                log.warning(
                    "IDOR attempt: Officer tried to access choice not assigned",
                    user_id=current_user.id,
                    choice_id=choice_id,
                    assigned_officer_id=profile.lead.assigned_officer_id,
                )
                raise ResourceNotFoundError(
                    detail=f"Choice {choice_id} not found"
                )

    return choice


async def get_choice_for_manager(
    choice_id: int = Path(..., description="Admission Profile Choice ID"),
    current_user: "models.User" = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> "models.AdmissionProfileChoice":
    """IDOR gate for Manager-only operations (waitlist promote/reject).

    2-tier scope:
    - Admin: all choices
    - Manager: choices whose profile.lead.unit_id == user.unit_id
    - Officer + others: 404 (deny)

    Used by:
    - POST /api/v2/admissions/{profile_id}/choices/{choice_id}/promote (T10)
    - POST /api/v2/admissions/{profile_id}/choices/{choice_id}/reject (T11)
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    stmt = (
        select(models.AdmissionProfileChoice)
        .where(models.AdmissionProfileChoice.id == choice_id)
        .options(
            selectinload(models.AdmissionProfileChoice.profile)
            .selectinload(models.AdmissionProfile.lead),
        )
    )
    result = await db.execute(stmt)
    choice = result.scalar_one_or_none()

    if choice is None:
        raise ResourceNotFoundError(
            detail=f"Choice {choice_id} not found"
        )

    if current_user.role == UserRole.ADMIN:
        return choice

    if current_user.role != UserRole.MANAGER:
        log.warning(
            "IDOR attempt: Non-manager tried to access manager-only choice op",
            user_id=current_user.id,
            user_role=current_user.role,
            choice_id=choice_id,
        )
        raise ResourceNotFoundError(
            detail=f"Choice {choice_id} not found"
        )

    profile = choice.profile
    if not profile or not profile.lead or profile.lead.unit_id != current_user.unit_id:
        log.warning(
            "IDOR attempt: Manager cross-unit choice access",
            user_id=current_user.id,
            user_unit_id=current_user.unit_id,
            choice_id=choice_id,
        )
        raise ResourceNotFoundError(
            detail=f"Choice {choice_id} not found"
        )

    return choice


async def get_backfill_exception_for_admin(
    exception_id: int = Path(..., description="Backfill exception row ID"),
    current_user: "models.User" = Depends(require_admin),
    db: AsyncSession = Depends(database.get_db),
) -> "models.AdmissionBackfillException":
    """Admin-only gate for Q-P3-09 admin backfill queue UI.

    Note: ``require_admin`` dependency handles 403/permission denial cho
    non-admin BEFORE reaching this gate body. Gate body chỉ resolve
    exception row + raise 404 if missing — pattern parity với other
    admin-only IDOR gates.

    Returns the ORM ``AdmissionBackfillException`` instance (Phase 3 PR-3D-B
    BE-2 promoted the raw-SQL placeholder to model-backed lookup).

    Used by:
    - PATCH /api/v2/admin/admission-backfill-exceptions/{id}/resolve
    """
    row = await db.get(models.AdmissionBackfillException, exception_id)
    if row is None:
        raise ResourceNotFoundError(
            detail=f"Backfill exception {exception_id} not found"
        )
    return row


# =============================================================================
# VĂN BẢN HỘI ĐỒNG TUYỂN SINH (Lần xét tuyển GĐ1 — bộ văn bản + kho mẫu)
# =============================================================================
#
# Tầng chủ sở hữu của hai bất biến (CLAUDE.md §7):
#   1. VAI được gọi route nào ⇒ Casbin (``check_permission`` — template + migration
#      ``hdts20261103b``): admin qua wildcard ``/*``; manager CHỈ ba route ĐỌC bộ văn
#      bản; officer / accountant / user không có dòng nào ⇒ 403.
#   2. PHẠM VI bộ nào được thấy ⇒ hai dependency dưới đây: admin mọi bộ; manager CHỈ bộ
#      có ``unit_id`` = ``current_user.unit_id`` (đúng cột kiểm quyền hồ sơ của manager,
#      ``admission_service._check_idor_access``); bộ ``unit_id`` NULL (nhiều đơn vị / hồ
#      sơ chưa gán đơn vị) CHỈ admin. Ngoài phạm vi ⇒ 404 (không lộ bộ có tồn tại).
#      Vai khác lọt qua Casbin (cấu hình sai) ⇒ vẫn bị chặn ở đây (fail-closed) — lớp phụ
#      này có test riêng gọi thẳng dependency (F219, ``test_council_documents_api.py``).


class CouncilDocumentScope(NamedTuple):
    """Phạm vi xem bộ văn bản Hội đồng. ``all_units`` CHỈ đúng với admin; không thì
    ``unit_id`` là đơn vị (khác None) mà người dùng được thấy."""

    all_units: bool
    unit_id: Optional[int]


async def get_council_document_scope(
    current_user: models.User = Depends(check_permission),
) -> CouncilDocumentScope:
    if current_user.role == UserRole.ADMIN:
        return CouncilDocumentScope(all_units=True, unit_id=None)
    if current_user.role == UserRole.MANAGER:
        # Manager chưa gán đơn vị ⇒ 403 (không bao giờ hiểu thành "mọi đơn vị").
        return CouncilDocumentScope(
            all_units=False, unit_id=manager_unit_scope_or_deny(current_user)
        )
    raise PermissionDeniedError(
        detail="Chỉ admin hoặc quản lý đơn vị được xem bộ văn bản Hội đồng."
    )


async def get_council_document_set_for_user(
    set_id: int = Path(..., ge=1, description="ID bộ văn bản Hội đồng"),
    scope: CouncilDocumentScope = Depends(get_council_document_scope),
    db: AsyncSession = Depends(database.get_db),
) -> "models.CouncilDocumentSet":
    """Bộ văn bản ``set_id`` nếu người gọi được thấy nó; không có HOẶC ngoài phạm vi ⇒
    ``ResourceNotFoundError`` (404) — cùng một thông báo cho cả hai ca (IDOR)."""
    return await _council_document_set_in_scope(db, set_id, scope)


async def _council_document_set_in_scope(
    db: AsyncSession, set_id: int, scope: CouncilDocumentScope
) -> "models.CouncilDocumentSet":
    """MỘT nguồn so bộ ↔ phạm vi cho mọi route có ``set_id`` của văn bản Hội đồng."""
    from ..repositories.council_document_repository import CouncilDocumentRepository

    combo = await CouncilDocumentRepository(db).set_by_id(set_id)
    if combo is None or not (
        scope.all_units or (combo.unit_id is not None and combo.unit_id == scope.unit_id)
    ):
        raise ResourceNotFoundError(detail="Không có bộ văn bản này.")
    return combo


# Route CHỈ ADMIN của văn bản Hội đồng (owner 04-11, J1 dòng 29–31): xoá bộ, xem danh sách mã
# hồ sơ đầu vào (CCCD), xem nhật ký tải + vết xoá. Tầng chủ sở hữu VAI vẫn là Casbin (chỉ
# admin có dòng — wildcard; manager KHÔNG có dòng nào cho các route này); dependency dưới
# đây là LỚP PHỤ fail-closed: manager lọt Casbin (cấu hình sai) vẫn nhận 403 ở đây — kiểm
# TRƯỚC khi tìm bộ (không lộ bộ có tồn tại).
async def require_council_document_admin(
    scope: CouncilDocumentScope = Depends(get_council_document_scope),
) -> CouncilDocumentScope:
    if not scope.all_units:
        raise PermissionDeniedError(
            detail="Chỉ admin được làm thao tác này với bộ văn bản Hội đồng."
        )
    return scope


async def get_council_document_set_for_admin(
    set_id: int = Path(..., ge=1, description="ID bộ văn bản Hội đồng"),
    scope: CouncilDocumentScope = Depends(require_council_document_admin),
    db: AsyncSession = Depends(database.get_db),
) -> "models.CouncilDocumentSet":
    """Bộ ``set_id`` cho route CHỈ ADMIN; không có ⇒ 404."""
    return await _council_document_set_in_scope(db, set_id, scope)


# Lượt G (owner 05-11, F228): hồ sơ ở mức CẢNH BÁO chỉ vào bộ khi ADMIN xác nhận. Tầng chủ sở hữu
# câu "ai được xác nhận" = ở đây, cùng nguồn với lớp "chỉ Admin" (gọi ĐÚNG
# ``get_council_document_scope`` + ``require_council_document_admin``). KHÔNG phải cổng của
# route (không bao giờ từ chối) — trả ``bool`` cho service; service từ chối yêu cầu mang xác
# nhận của người không được xác nhận (``council_set_gate_service.check_confirm_permission``).
async def get_council_document_confirm_right(
    current_user: models.User = Depends(check_permission),
) -> bool:
    try:
        await require_council_document_admin(
            await get_council_document_scope(current_user)
        )
    except PermissionDeniedError:
        return False
    return True


# Vòng giao diện (đặc tả 3.9): ô "Quyết định trúng tuyển" trên trang hồ sơ — ai xem được hồ sơ thì xem số / ngày
# Quyết định; RIÊNG lý do huỷ ghi nhận chỉ ADMIN. Cùng nguồn "chỉ admin" của văn bản Hội đồng; trả ``bool`` cho service,
# không từ chối route nào (như ``get_council_document_confirm_right``).
async def get_council_decision_reason_right(
    current_user: models.User = Depends(check_permission),
) -> bool:
    try:
        await require_council_document_admin(
            await get_council_document_scope(current_user)
        )
    except PermissionDeniedError:
        return False
    return True


# Lượt I (F230): văn bản ĐÃ KÝ + nhóm "chờ Admin quyết" — CHỈ ADMIN (J1 dòng 9: Admin tạo + ghi nhận;
# owner C7: Admin cho phép TỪNG em). Tầng chủ sở hữu VAI = Casbin (admin wildcard; không vai nào khác có
# dòng); hai dependency dưới là LỚP PHỤ fail-closed, kiểm "chỉ admin" TRƯỚC khi tìm (không lộ tồn tại).
async def get_council_decision_for_admin(
    decision_id: int = Path(..., ge=1, description="ID văn bản đã ký"),
    scope: CouncilDocumentScope = Depends(require_council_document_admin),
    db: AsyncSession = Depends(database.get_db),
) -> "models.CouncilDecision":
    from ..repositories.council_decision_repository import CouncilDecisionRepository

    decision = await CouncilDecisionRepository(db).decision_by_id(decision_id)
    if decision is None:
        raise ResourceNotFoundError(detail="Không có văn bản này.")
    return decision


async def get_council_decision_hold_for_admin(
    hold_id: int = Path(..., ge=1, description="ID mục chờ Admin quyết"),
    scope: CouncilDocumentScope = Depends(require_council_document_admin),
    db: AsyncSession = Depends(database.get_db),
) -> "models.CouncilDecisionHold":
    from ..repositories.council_decision_repository import CouncilDecisionRepository

    hold = await CouncilDecisionRepository(db).hold_by_id(hold_id)
    if hold is None:
        raise ResourceNotFoundError(detail="Không có mục chờ này.")
    return hold


# ── Cờ quyền GIAO DIỆN của văn bản Hội đồng (lượt F) ─────────────────────────────────────────
# Giao diện ẩn / hiện nút theo cờ của API (FRONTEND_ARCHITECTURE_V3 §2.2), KHÔNG theo
# ``user.role``. Cờ = máy chủ ĐÁNH GIÁ CHÍNH CÁC CỔNG của từng route cho người gọi — không có
# bảng "vai nào được gì" thứ hai (CLAUDE.md §7):
#   * route nào có cổng nào: đọc từ CÂY DEPENDENCY THẬT của route (``route.dependant``) —
#     không khai lại ở đây;
#   * Casbin: ``casbin_allows`` (cùng chủ thể / enforcer với ``check_permission``) trên
#     đường của route, tham số đường thay bằng id mẫu 1 — đúng với MỌI id chỉ khi policy theo
#     ngữ pháp G (khối F237 bên dưới, canh mỗi lần tính cờ);
#   * phạm vi / chỉ-admin: gọi ĐÚNG ``get_council_document_scope`` /
#     ``require_council_document_admin``.
# Cây có dependency KHÔNG thuộc hai tập dưới ⇒ cờ False (fail-closed) + log TÊN hàm.
# Ngữ nghĩa: cờ bật ⇔ route không trả 403 / 404 vì QUYỀN với bộ nằm trong phạm vi người gọi
# thấy (bộ ngoài phạm vi vẫn 404 — lọc ở danh sách / chi tiết, không phải việc của cờ).
# Đóng băng (503), giới hạn tần suất (429), lỗi đầu vào (400 / 422) không thuộc cờ.
# Khoá: ``tests/api/test_council_documents_quyen_api.py`` (cờ = hành vi thật từng route, năm vai).
_HAS_GATE_CASBIN = check_permission
_HAS_GATE_SCOPE = get_council_document_scope
_HAS_GATE_ADMIN_ONLY = require_council_document_admin
# Tập cổng của module = Casbin (bộ đánh giá chung tự hỏi) + hai cổng trên (kết quả đưa qua ``gate_outcomes``
# trong ``council_document_permissions``).
# Không phải cổng của module: xác thực + người dùng hoạt động (chính route cờ đã qua, cùng người
# dùng), phiên CSDL, và tìm bộ theo id (404 ngoài phạm vi do cổng phạm vi ở cây con quyết).
_NON_COUNCIL_DOCUMENT_GATES = frozenset(
    {
        get_current_user,
        get_current_active_user,
        oauth2_scheme,
        database.get_db,
        get_council_document_set_for_user,
        get_council_document_set_for_admin,
        # lượt G: quyền XÁC NHẬN cảnh báo trạng thái — trả bool, không từ chối route nào
        get_council_document_confirm_right,
        # lượt I: tìm văn bản đã ký / mục chờ theo id (cổng "chỉ admin" ở cây con quyết)
        get_council_decision_for_admin,
        get_council_decision_hold_for_admin,
    }
)


def _functions_in_dependency_tree(dependant) -> set:
    """Mọi ``call`` trong cây dependency (đệ quy) của một ``Dependant`` FastAPI."""
    out, queue = set(), list(dependant.dependencies)
    while queue:
        d = queue.pop()
        if d.call is not None:
            out.add(d.call)
        queue.extend(d.dependencies)
    return out


# ── Bộ đánh giá CHUNG: "người này có qua được các cổng của route X không" ───────────────────
# Dời từ khối cờ văn bản Hội đồng (menu đồng bộ quyền, lượt L1 — kế hoạch R128 §3.2). MỘT cách
# đánh giá cho mọi nơi hỏi câu này (cờ ``GET …/council-documents/quyen`` và ``GET /api/me/navigation``):
#   * cổng nào: đọc từ CÂY DEPENDENCY THẬT của route — không khai lại ở người gọi;
#   * Casbin (``check_permission`` trong cây): ``casbin_allows`` — CHÍNH hàm chặn request thật — trên
#     ``route_pattern_path(route.path)`` và phương thức của route;
#   * cổng khác: người gọi đưa KẾT QUẢ đã tính (``gate_outcomes``: hàm cổng → qua / không), tính
#     bằng chính hàm cổng ấy;
#   * hàm trong cây không thuộc ``check_permission`` ∪ ``gate_outcomes`` ∪ ``non_gates`` ⇒ False
#     (fail-closed) + log TÊN hàm ở sự kiện ``log_event``.
# Không bắt lỗi của enforcer: người gọi quyết (cờ Hội đồng để lỗi đi lên như trước; menu ⇒ 503).
def find_single_route(app: Any, endpoint: Callable[..., Any]) -> Optional["APIRoute"]:
    """``APIRoute`` DUY NHẤT có hàm xử lý ``endpoint`` và đúng MỘT phương thức; khác ⇒ None."""
    from fastapi.routing import APIRoute

    found = [r for r in app.routes if isinstance(r, APIRoute) and r.endpoint is endpoint]
    if len(found) != 1 or len(found[0].methods) != 1:
        return None
    return found[0]


def callable_name(fn: Any) -> str:
    """Tên in ra log / thông báo test cho một hàm trong cây dependency."""
    return getattr(fn, "__qualname__", None) or getattr(fn, "__name__", None) or type(fn).__name__


def dependency_gates_met(
    route: "APIRoute",
    *,
    enforcer: Any,
    current_user: models.User,
    gate_outcomes: Mapping[Callable[..., Any], bool],
    non_gates: frozenset,
    log_event: str,
    **log_fields: Any,
) -> bool:
    """Người gọi có qua MỌI cổng trong cây dependency thật của ``route`` không (xem khối chú thích
    ngay trên). ``enforcer`` None mà cây có Casbin ⇒ False."""
    called = _functions_in_dependency_tree(route.dependant)
    unknown = called - {check_permission} - set(gate_outcomes) - non_gates
    if unknown:
        log.warning(
            log_event,
            check=sorted(getattr(h, "__name__", type(h).__name__) for h in unknown),
            **log_fields,
        )
        return False
    met = True
    if check_permission in called:
        met = (
            met
            and enforcer is not None
            and casbin_allows(
                enforcer,
                current_user,
                route_pattern_path(route.path),
                next(iter(route.methods)),
            )
        )
    for gate, outcome in gate_outcomes.items():
        if gate in called:
            met = met and outcome
    return met


# ── F237 (Codex lần 8 → lần 9, lượt H): NGỮ PHÁP policy của module, quyết theo matcher THẬT ──
# Cờ hỏi Casbin bằng đường MẪU (mọi tham số = 1). Cờ đúng với bộ id bất kỳ ⇔ MỖI dòng policy khớp
# đường của route như nhau với MỌI id. Lượt G canh bằng thao tác chuỗi (``startswith`` tiền tố
# module, bỏ qua mọi đuôi ``*``, so đúng chuỗi route) ⇒ lọt ``…/sets/57/files/*`` và tham số ở
# tiền tố, tắt nhầm mẫu chỉ đổi tên tham số. Lượt H: quyết theo NGỮ NGHĨA của chính hàm khớp.
#
# Matcher thật (``auth_model.conf``, đo trong image ở lượt H — casbin 1.43.0 và pycasbin 2.4.0
# cùng cài vào một thư mục ``casbin/``): ``keyMatch4(r_obj, p_obj)``. ``key_match4`` biến đối tượng
# policy thành regex: ``"/*"`` ⇒ ``"/.*"``; ``{tên}`` ⇒ ``([^/]+)``; neo ``^…$``; rồi nếu một tên
# lặp lại thì các đoạn khớp với nó phải BẰNG nhau. Mọi ký tự khác GIỮ NGHĨA REGEX (``.`` là ký tự
# bất kỳ, ``|`` là nhánh thay thế — thoát khỏi neo ``^``…). ``:id`` (cú pháp keyMatch2) KHÔNG phải
# tham số ở đây: nó là chữ ``:id``.
#
# NGỮ PHÁP G được hỗ trợ (đối tượng ``v1`` của dòng ``p``):
#     doi_tuong := ( "/" doan )+
#     doan      := "*"            — ≥ 1 đoạn đầy đủ bất kỳ (kể cả nhiều đoạn), ở bất kỳ vị trí nào
#                | "{" ten "}"    — đúng MỘT đoạn; ten = 1+ ký tự ngoài "/", "{", "}";
#                                   cùng ten xuất hiện ≥ 2 lần ⇒ các đoạn ấy phải bằng nhau
#                | chu            — 0+ ký tự ngoài "/" và . ^ $ * + ? { } [ ] \ | ( ) — so cả đoạn
# Ví dụ trong G: ``/*``, ``/api/*``, ``…/sets/{set_id}``, ``…/sets/{id}`` (đổi tên — cùng nghĩa),
# ``…/sets/*``, ``/api/v2/admissions/*/choices/*``, ``…/sets/:id`` (chữ, không khớp route thật nào).
# Ngoài G: ``*`` trần (regex hỏng — Casbin tự ném lỗi), ``…/sets*``, ``…/sets/5[0-9]``,
# ``(?i)…``, ``a|b``, ``{a}{b}`` trong một đoạn.
#
# Quyết định cho TỪNG dòng (allow lẫn deny; MỌI chủ thể, MỌI hành động — chủ ý: dòng theo id ở bất
# kỳ vai nào là vi phạm hợp đồng, tắt cờ của mọi người để người vận hành sửa policy, không phụ
# thuộc phép phân giải kế thừa vai):
#   1. đối tượng không phải chuỗi ⇒ VI PHẠM (fail-closed);
#   2. ngoài G ⇒ VI PHẠM nếu CÓ THỂ khớp một đường của module (fail-closed CHỦ Ý: không chứng minh
#      được không phụ thuộc id); "có thể" = chứa ``|``, hoặc phần chữ đứng trước ký tự regex đầu
#      tiên (bỏ thêm một ký tự nếu ký tự ấy là lượng từ ``* + ? {``) tương thích với tiền tố module
#      (chuỗi này là tiền tố của chuỗi kia). Không thể ⇒ bỏ qua (module khác không làm tắt cờ);
#   3. trong G ⇒ gọi CHÍNH hàm khớp của enforcer trên mọi route của module, MỖI vị trí tham số độc
#      lập, giá trị = {1, 57, 2147483647} ∪ {số chuẩn đứng thành một đoạn chữ của dòng hoặc của
#      route} ∪ {k số mới lớn hơn mọi số ấy} (k = số tham số của route), lấy MỌI tổ hợp; kết quả
#      khác nhau ⇒ PHỤ THUỘC ID ⇒ VI PHẠM.
#   Có vi phạm ⇒ MỌI cờ tắt + log ``council_document_flag_policy_ngoai_mau``. Matcher của enforcer
#   khác ``MATCHER_WITH_COUNCIL_DOCUMENTS`` / không lấy được hàm khớp / không đọc được policy / route
#   của module ngoài dạng ``/chu/{ten}`` ⇒ cũng tắt mọi cờ (ngữ pháp không còn đúng).
# Vì sao bước 3 ĐỦ với G: giá trị tham số là số thập phân chuẩn, không chứa ``/`` ⇒ ranh giới đoạn
# của đường cố định. Trong regex của G, mỗi đoạn chữ đứng giữa ``/`` và ``/``-hoặc-``$`` nên chỉ có
# thể khớp BẰNG cả đoạn; ``([^/]+)`` và ``.*`` không nhìn nội dung ⇒ cả quá trình khớp (kể cả đường
# quay lui regex chọn và phép so tên lặp lại) chỉ phụ thuộc: mỗi giá trị bằng số chữ nào của dòng /
# route, và giá trị nào bằng giá trị nào. Tập thử phủ MỌI kiểu ấy ⇒ dòng không đổi trên tập thử thì
# không đổi với mọi id ⇒ tập dòng khớp đường mẫu = tập dòng khớp đường thật ⇒ cờ = Casbin thật.
# Phạm vi giá trị: id thập phân chuẩn (thứ giao diện gửi). Đường phi chuẩn (``/sets/057``,
# ``/sets/+57``) không thuộc cam kết của cờ — pydantic nhận chúng là 57 (đo lượt H), nên một dòng
# Casbin theo id cụ thể còn bị lách bằng cách viết id khác đi: thêm một lý do hợp đồng cấm nó.
# Khoá: ``tests/unit/test_council_flag_policy_grammar.py`` (ngữ pháp + so với vét cạn bằng hàm
# khớp thật) và ``tests/api/test_council_documents_hop_dong_api.py`` (cờ ↔ route thật, id ≠ 1).
MATCHER_WITH_COUNCIL_DOCUMENTS = (
    "g(r_sub, p_sub) && keyMatch4(r_obj, p_obj) && regexMatch(r_act, p_act)"
)
_OBJECT_MATCH_FUNCTION = "keyMatch4"
_POLICY_REGEX_CHARS = frozenset(".^$*+?{}[]\\|()")
_REGEX_QUANTIFIERS = frozenset("*+?{")
FIXED_PROBE_IDS = ("1", "57", "2147483647")


def _is_standard_id(s: str) -> bool:
    """Số thập phân chuẩn (không số 0 ở đầu) — dạng id giao diện gửi."""
    return s.isascii() and s.isdigit() and (s == "0" or s[0] != "0")


def _guess_object_in_grammar(policy_object: str) -> Optional[List[str]]:
    """Các đoạn của ``doi_tuong`` nếu nó thuộc NGỮ PHÁP G (khối chú thích trên); ngoài G ⇒ None."""
    import re

    if not policy_object.startswith("/"):
        return None
    segments = policy_object.split("/")[1:]
    for d in segments:
        if d == "*" or re.fullmatch(r"\{[^/{}]+\}", d):
            continue
        if _POLICY_REGEX_CHARS.intersection(d):
            return None
    return segments


def _guess_route(path: str) -> Optional[List[Optional[str]]]:
    """``/a/{x}/b`` ⇒ ``["a", None, "b"]`` (None = vị trí tham số). Tham số không chiếm trọn
    một đoạn, hoặc có bộ chuyển đổi (``{x:path}`` — giá trị chứa được ``/``) ⇒ None."""
    import re

    out: List[Optional[str]] = []
    for d in path.split("/")[1:]:
        if re.fullmatch(r"\{[A-Za-z_][A-Za-z0-9_]*\}", d):
            out.append(None)
        elif "{" in d or "}" in d:
            return None
        else:
            out.append(d)
    return out


def _may_match_module(policy_object: str, module_prefix: str) -> bool:
    """Bước 2 của ngữ pháp: dòng NGOÀI G có thể khớp một đường bắt đầu bằng ``tien_to_module``
    không (đánh giá BẢO THỦ — "có thể" khi không loại trừ được)."""
    if "|" in policy_object:
        return True
    i = next(
        (k for k, c in enumerate(policy_object) if c in _POLICY_REGEX_CHARS),
        len(policy_object),
    )
    prefix_text = policy_object[:i]
    if i < len(policy_object) and policy_object[i] in _REGEX_QUANTIFIERS:
        prefix_text = prefix_text[:-1]
    return prefix_text.startswith(module_prefix) or module_prefix.startswith(prefix_text)


def _dependency_ids(
    policy_object: str,
    object_segments: List[str],
    route_segments: List[List[Optional[str]]],
    match_fn: Callable[..., Any],
) -> bool:
    """Bước 3: hàm khớp THẬT trả kết quả khác nhau giữa các tổ hợp id ⇒ True. Hàm khớp ném lỗi
    ⇒ True (fail-closed)."""
    import itertools

    numeric_segments = [d for d in object_segments if _is_standard_id(d)]
    for segments in route_segments:
        positions = [i for i, d in enumerate(segments) if d is None]
        if not positions:
            continue
        route_numbers = [d for d in segments if d is not None and _is_standard_id(d)]
        values = list(dict.fromkeys(list(FIXED_PROBE_IDS) + numeric_segments + route_numbers))
        next_value = max(int(v) for v in values) + 1
        values += [str(next_value + j) for j in range(len(positions))]
        outcomes = set()
        for combo in itertools.product(values, repeat=len(positions)):
            concrete = list(segments)
            for i, v in zip(positions, combo):
                concrete[i] = v
            try:
                outcomes.add(bool(match_fn("/" + "/".join(concrete), policy_object)))
            except Exception:  # noqa: BLE001 — hàm khớp ném lỗi ⇒ không chứng minh được
                return True
            if len(outcomes) > 1:
                return True
    return False


def _analyze_module_routes(route_paths: List[str]) -> Optional[tuple]:
    """``(đoạn của từng route, tiền tố module)``; route ngoài dạng ``/chu/{ten}`` ⇒ None.
    Tiền tố = phần chung của các đường, cắt trước ``{`` đầu tiên rồi tới ``/`` cuối — mọi đường
    CỤ THỂ của module đều bắt đầu bằng nó."""
    import os.path

    route_segments = [_guess_route(p) for p in route_paths]
    if not route_segments or any(d is None for d in route_segments):
        return None
    common = os.path.commonprefix(sorted(route_paths)).split("{", 1)[0]
    return route_segments, common.rsplit("/", 1)[0] + "/"


def _single_row_reason(
    policy_object: Any,
    route_segments: List[List[Optional[str]]],
    prefix: str,
    match_fn: Callable[..., Any],
) -> Optional[str]:
    if not isinstance(policy_object, str):
        return "khong_phai_chuoi"
    if not _may_match_module(policy_object, prefix):
        return None  # bước 2: loại trừ được cho MỌI chuỗi (trong hay ngoài G)
    segments = _guess_object_in_grammar(policy_object)
    if segments is None:
        return "ngoai_ngu_phap"
    if _dependency_ids(policy_object, segments, route_segments, match_fn):
        return "phu_thuoc_id"
    return None


def policy_outside_contract_reason(
    policy_object: Any,
    route_paths: List[str],
    match_fn: Callable[..., Any],
) -> Optional[str]:
    """MỘT dòng policy (đối tượng ``doi_tuong``) có vi phạm hợp đồng cờ của module không, xét
    trên các route ``cac_duong_route`` (đường mẫu FastAPI) với hàm khớp ``ham_khop`` (hàm của
    enforcer cho ``keyMatch4``). None = hợp lệ; ngược lại là lý do: ``khong_phai_chuoi`` ·
    ``ngoai_ngu_phap`` · ``phu_thuoc_id`` · ``route_ngoai_ngu_phap``. Ngữ pháp + chứng minh:
    khối chú thích ngay trên."""
    analysis = _analyze_module_routes(list(route_paths))
    if analysis is None:
        return "route_ngoai_ngu_phap"
    return _single_row_reason(policy_object, analysis[0], analysis[1], match_fn)


def _policy_outside_route_pattern(
    request: Request,
    enforcer: Any,
    endpoint_by_flag: Mapping[str, Callable[..., Any]],
) -> List[tuple]:
    """``[(đối tượng, lý do)]`` của các dòng policy vi phạm hợp đồng cờ (khối chú thích trên),
    đọc policy + matcher + hàm khớp THẬT của enforcer mỗi lần tính cờ. Không có enforcer /
    không có route nào ⇒ ``[]`` (cờ tự tắt ở bước sau). Mọi lỗi đọc ⇒ fail-closed."""
    from fastapi.routing import APIRoute

    if enforcer is None:
        return []
    functions = set(endpoint_by_flag.values())
    paths = sorted(
        {
            r.path
            for r in request.app.routes
            if isinstance(r, APIRoute) and r.endpoint in functions
        }
    )
    if not paths:
        return []
    try:
        model = enforcer.get_model()
        matcher = model["m"]["m"].value
        obj_index = list(model["p"]["p"].tokens).index("p_obj")
        match_fn = enforcer.fm.get_functions()[_OBJECT_MATCH_FUNCTION]
    # Không đọc được matcher / hàm khớp ⇒ fail-closed.
    except Exception:  # noqa: BLE001
        return [("<khong-doc-duoc-matcher>", "matcher_khac")]
    if "".join(str(matcher).split()) != "".join(MATCHER_WITH_COUNCIL_DOCUMENTS.split()):
        return [("<matcher-khac>", "matcher_khac")]
    analysis = _analyze_module_routes(paths)
    if analysis is None:
        return [("<route-ngoai-ngu-phap>", "route_ngoai_ngu_phap")]
    try:
        policies = list(enforcer.get_policy())
    # Không đọc được policy ⇒ fail-closed: coi là ngoài mẫu.
    except Exception:  # noqa: BLE001
        return [("<khong-doc-duoc-policy>", "khong_doc_duoc_policy")]
    out = []
    for d in policies:
        policy_object = d[obj_index] if len(d) > obj_index else None
        reason = _single_row_reason(policy_object, analysis[0], analysis[1], match_fn)
        if reason is not None:
            out.append((policy_object, reason))
    return out


def route_pattern_path(path: str) -> str:
    """``/sets/{set_id}/files/{thu_tu}`` ⇒ ``/sets/1/files/1`` — đường cụ thể để hỏi Casbin."""
    import re

    return re.sub(r"\{[^}/]+\}", "1", path)


async def council_document_permissions(
    request: Request,
    current_user: models.User,
    endpoint_by_flag: Mapping[str, Callable[..., Any]],
    only_flag: Optional[str] = None,
) -> Dict[str, bool]:
    """``{cờ: bool}`` cho người gọi — mỗi cờ ứng với ĐÚNG MỘT route (tìm theo HÀM xử lý trong
    bảng route thật của app). Không tìm được đúng một route / route nhiều phương thức /
    enforcer chưa có ⇒ cờ False.

    ``only_flag`` (review max PR #724 R14): chỉ tính MỘT cờ — route chỉ cần một cờ (``GET /sets``, ``GET /sets/{id}``
    cần ``ghi_nhan_qd``) khỏi chạy ~31 lần hỏi Casbin đồng bộ trên event loop mỗi request. Phép chứng minh văn phạm
    chính sách (F237, fail-closed) VẪN chạy trên TOÀN bộ bảng cờ — chỉ bớt phần hỏi Casbin của các cờ không cần.

    Từng cờ: bộ đánh giá chung ``dependency_gates_met`` (menu đồng bộ quyền L1 dời khối này thành hàm chung — hành vi
    giữ nguyên, khoá bằng ``tests/api/test_council_documents_quyen_api.py`` chạy KHÔNG sửa)."""
    enforcer = getattr(request.app.state, "enforcer", None)
    try:
        scope: Optional[CouncilDocumentScope] = await get_council_document_scope(
            current_user
        )
    except PermissionDeniedError:
        scope = None
    admin_only_met = False
    if scope is not None:
        try:
            await require_council_document_admin(scope)
            admin_only_met = True
        except PermissionDeniedError:
            admin_only_met = False

    out: Dict[str, bool] = {}
    # F237 (Codex lần 8 → lần 9) — HỢP ĐỒNG: mọi dòng policy khớp đường của route như nhau với
    # MỌI id (ngữ pháp G + cách quyết: khối chú thích trên ``MATCHER_WITH_COUNCIL_DOCUMENTS``). Cờ hỏi
    # Casbin bằng đường mẫu (id 1); một dòng phụ thuộc id (vd deny ``…/sets/57/files/*``) làm cờ
    # khác hành vi thật của bộ 57 ⇒ gặp dòng như thế: MỌI cờ tắt (fail-closed) + log (số dòng +
    # lý do, không in đối tượng). Phạm vi theo bộ thuộc ``deps`` (đơn vị), không thuộc Casbin.
    outside_pattern = _policy_outside_route_pattern(request, enforcer, endpoint_by_flag)
    requested_flags = (
        endpoint_by_flag if only_flag is None else {only_flag: endpoint_by_flag[only_flag]}
    )
    if outside_pattern:
        log.warning(
            "council_document_flag_policy_ngoai_mau",
            row_count=len(outside_pattern),
            reason=sorted({reason for _, reason in outside_pattern}),
        )
        return {flag: False for flag in requested_flags}
    # Kết quả hai cổng riêng của module (tính MỘT lần ở trên, bằng chính hàm cổng); Casbin do bộ
    # đánh giá chung hỏi theo từng route.
    gate_outcomes = {_HAS_GATE_SCOPE: scope is not None, _HAS_GATE_ADMIN_ONLY: admin_only_met}
    for flag, check in requested_flags.items():
        r = find_single_route(request.app, check)
        if enforcer is None or r is None:
            out[flag] = False
            continue
        out[flag] = dependency_gates_met(
            r,
            enforcer=enforcer,
            current_user=current_user,
            gate_outcomes=gate_outcomes,
            non_gates=_NON_COUNCIL_DOCUMENT_GATES,
            log_event="council_document_flag_unknown_dependency",
            flag=flag,
        )
    return out


# =====================================================================================================================
# GĐ1b — lô duyệt giấy + duyệt chéo tạm thời (agent lô). Hợp đồng API GĐ1b bản 4 §2.1, §2.2; đặc tả bản 3.6 §5, §6.
# CHỈ THÊM hàm mới, không sửa hàm có sẵn. Quyền / IDOR ở đây; 404 CÙNG THÂN cho "không có" và "không được xem".
# =====================================================================================================================
from uuid import UUID as _GD1B_UUID  # noqa: E402

from ..schemas.document_bulk import CrossReviewActionRequest as _CrossReviewActionRequest  # noqa: E402

#: Thân 404 chung của đường duyệt chéo (người không có quyền còn hiệu lực / hồ sơ ngoài phạm vi quyền).
CROSS_REVIEW_NOT_FOUND_DETAIL = "Không tìm thấy"


async def require_bulk_verify_reviewer(
    current_user: models.User = Depends(check_permission),
) -> models.User:
    """Lô duyệt giấy (§5): Quản lý CÓ đơn vị / Admin. Casbin đã chặn vai khác; Quản lý chưa gán đơn vị ⇒ 403 (fail-closed —
    kho lọc coi ``unit_id=None`` là "mọi đơn vị")."""
    if bulk_verify_reviewer_allowed(current_user):
        return current_user
    if current_user.role == UserRole.MANAGER:
        manager_unit_scope_or_deny(current_user)  # ném câu "chưa gán đơn vị"
    raise PermissionDeniedError(detail="Admin or Manager access required for this operation.")


def bulk_verify_reviewer_allowed(current_user: models.User) -> bool:
    """MỘT vị từ (sau Casbin) cho cổng ``require_bulk_verify_reviewer`` VÀ cờ ``bulk_verify_eligible`` (bổ sung hợp đồng bản 6
    C1): Admin; Quản lý CÓ đơn vị."""
    if current_user.role == UserRole.ADMIN:
        return True
    return current_user.role == UserRole.MANAGER and current_user.unit_id is not None


def bulk_verify_eligible(request: Request, current_user: models.User) -> bool:
    """Cờ giao diện "được chạy lô duyệt giấy" = ĐÚNG các cổng của ``POST …/bulk-verify/preview``: Casbin (cùng hàm
    ``casbin_allows`` của ``check_permission``, trên đường dẫn THẬT của route) VÀ ``bulk_verify_reviewer_allowed``. Không
    có enforcer ⇒ False (fail-closed)."""
    enforcer = getattr(request.app.state, "enforcer", None)
    if not enforcer:
        return False
    path = request.app.url_path_for("preview_bulk_verify")
    return casbin_allows(enforcer, current_user, path, "POST") and bulk_verify_reviewer_allowed(current_user)


async def _gd1b_bulk_batch_for(
    db: AsyncSession,
    batch_id: _GD1B_UUID,
    user: models.User,
    *,
    allow_admin: bool,
    review_mode: Optional[str],
):
    """§5.3 bước 0 / §5.6 / §5.7 bước 0: đọc dòng lô KHÔNG khoá, kiểm quyền TRƯỚC mọi truy vấn khoá. Không có / không phải
    người tạo (/ không phải Admin khi được xem) / mã không phải UUID v4 / sai đường ⇒ 404 CÙNG THÂN."""
    from ..repositories import document_bulk_repository as bulk_repo
    from ..services.document_bulk_verify_service import BatchNotFound

    if batch_id.version != 4:
        raise BatchNotFound()
    batch = await bulk_repo.read_batch(db, batch_id)
    if batch is None or (review_mode is not None and batch.review_mode != review_mode):
        raise BatchNotFound()
    if batch.actor_user_id == user.id:
        return batch
    if allow_admin and user.role == UserRole.ADMIN:
        return batch
    raise BatchNotFound()


async def get_bulk_batch_for_execute(
    batch_id: _GD1B_UUID = Path(..., description="Batch ID (UUID v4)"),
    current_user: models.User = Depends(require_bulk_verify_reviewer),
    db: AsyncSession = Depends(database.get_db),
):
    """CHỈ người tạo chạy lô (§5.3) — quyền xem của Admin KHÔNG suy ra quyền chạy."""
    return await _gd1b_bulk_batch_for(db, batch_id, current_user, allow_admin=False, review_mode="batch")


async def get_bulk_batch_for_view(
    batch_id: _GD1B_UUID = Path(..., description="Batch ID (UUID v4)"),
    current_user: models.User = Depends(require_bulk_verify_reviewer),
    db: AsyncSession = Depends(database.get_db),
):
    """Xem / chốt (§5.6, §5.7) trên đường lô THƯỜNG: người tạo hoặc Admin (ngoại lệ X3). Admin thấy lô mọi chế độ (kể cả
    lô chéo); người khác chỉ lô ``review_mode = batch`` LƯU trong CSDL (PR-B lượt 3, Codex điểm chặn 1 — Cán bộ vừa đổi vai
    sang Quản lý không xem / chốt được lô CHÉO cũ của mình qua đường này). Không đạt ⇒ 404 cùng thân lô không tồn tại."""
    from ..services.document_bulk_verify_service import BatchNotFound, regular_route_shows

    batch = await _gd1b_bulk_batch_for(db, batch_id, current_user, allow_admin=True, review_mode=None)
    if not regular_route_shows(batch.review_mode, current_user.role):
        raise BatchNotFound()
    return batch


async def require_cross_review_admin(
    current_user: models.User = Depends(check_permission),
) -> models.User:
    """Cấp / thu hồi / liệt kê quyền duyệt chéo: CHỈ Admin (§6, C3)."""
    if current_user.role != UserRole.ADMIN:
        raise PermissionDeniedError(detail="Admin access required for this operation.")
    return current_user


async def _cross_reviewer_gate(current_user: models.User, db: AsyncSession, action: Optional[str]) -> list:
    """Owner Q1 (20-11) — cổng vào MỌI API thực hiện duyệt chéo, chạy TRƯỚC mọi lần tra hồ sơ / lô:

    1. vai KHÁC Cán bộ ⇒ **403** (cùng thân 403 của Casbin — Kế toán / Cộng tác viên đã bị Casbin chặn; Quản lý / Admin đi
       qua Casbin nhờ kế thừa / ký tự đại diện, chặn ở đây);
    2. Cán bộ không có quyền chéo còn hiệu lực (``clock_timestamp()``) cho ĐÚNG thao tác (``action`` ``None`` = thao tác
       bất kỳ) ⇒ **404** cùng thân.

    Trả các quyền còn hiệu lực (đã lọc theo thao tác). Đúng ĐƠN VỊ kiểm theo từng API (hồ sơ ở cổng duyệt lẻ, lô ở xem
    trước); lõi / §5.4 kiểm lại dưới khoá (``cross_grant_authorizes``)."""
    from ..repositories import document_bulk_repository as bulk_repo
    from ..services.document_bulk_verify_service import grant_allows

    if current_user.role != UserRole.OFFICER:
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)
    grants = await bulk_repo.active_grants_for_user(db, current_user.id)
    if action is not None:
        grants = [g for g in grants if grant_allows(g, action)]
    if not grants:
        raise ResourceNotFoundError(detail=CROSS_REVIEW_NOT_FOUND_DETAIL)
    return grants


async def require_cross_reviewer(
    current_user: models.User = Depends(check_permission),
    db: AsyncSession = Depends(database.get_db),
) -> models.User:
    """Đường duyệt chéo (§6) không gắn một thao tác (hàng đợi, xem / chốt / liệt kê lô chéo): Cán bộ đang hoạt động có ÍT
    NHẤT MỘT quyền còn hiệu lực. Vai khác ⇒ 403; Cán bộ không có quyền ⇒ 404 cùng thân (owner Q1)."""
    await _cross_reviewer_gate(current_user, db, None)
    return current_user


async def require_cross_verifier(
    current_user: models.User = Depends(check_permission),
    db: AsyncSession = Depends(database.get_db),
) -> models.User:
    """Xem trước / chạy lô chéo (thao tác ``verify``): như :func:`require_cross_reviewer` nhưng quyền phải cho DUYỆT."""
    from ..services.document_review_rules import ACTION_VERIFY

    await _cross_reviewer_gate(current_user, db, ACTION_VERIFY)
    return current_user


def _cross_batch_not_found(exc: Exception) -> Exception:
    """Lô chéo không có / không phải người tạo / sai đường ⇒ CÙNG thân 404 của luồng chéo (owner Q1: không phân biệt được
    "không có quyền" với "lô không tồn tại")."""
    return ResourceNotFoundError(detail=CROSS_REVIEW_NOT_FOUND_DETAIL)


async def _cross_batch_in_scope(db: AsyncSession, batch_id: _GD1B_UUID, current_user: models.User):
    """Cổng lô CHÉO (tra / chạy / chốt) — Codex lượt 1 PR-B điểm chặn 1 + owner câu 10: lô phải của chính người gọi VÀ người
    gọi còn quyền DUYỆT đúng ĐƠN VỊ của lô (đơn vị ghi trên quyền tạo lô). Còn quyền ở đơn vị KHÁC không mở được lô cũ.
    Kiểm TRƯỚC khi trả chi tiết (mã hồ sơ / mã giấy) hoặc đổi trạng thái. Không đạt ⇒ 404 CÙNG THÂN như lô không tồn tại."""
    from ..services.document_bulk_verify_service import (
        BatchNotFound,
        cross_batch_unit,
        has_cross_right,
        unit_scope,
    )
    from ..services.document_review_rules import ACTION_VERIFY

    try:
        batch = await _gd1b_bulk_batch_for(db, batch_id, current_user, allow_admin=False, review_mode="cross")
    except BatchNotFound as exc:
        raise _cross_batch_not_found(exc)
    unit_id = await cross_batch_unit(db, batch)
    if unit_id is None or not await has_cross_right(db, current_user, ACTION_VERIFY, unit_scope(unit_id)):
        raise _cross_batch_not_found(None)
    return batch


async def get_cross_bulk_batch_for_execute(
    batch_id: _GD1B_UUID = Path(..., description="Batch ID (UUID v4)"),
    current_user: models.User = Depends(require_cross_verifier),
    db: AsyncSession = Depends(database.get_db),
):
    return await _cross_batch_in_scope(db, batch_id, current_user)


async def get_cross_bulk_batch_for_view(
    batch_id: _GD1B_UUID = Path(..., description="Batch ID (UUID v4)"),
    current_user: models.User = Depends(require_cross_reviewer),
    db: AsyncSession = Depends(database.get_db),
):
    return await _cross_batch_in_scope(db, batch_id, current_user)


async def get_cross_review_verify_target(
    body: _CrossReviewActionRequest,
    current_user: models.User = Depends(require_cross_reviewer),
    db: AsyncSession = Depends(database.get_db),
) -> _CrossReviewActionRequest:
    """``POST …/cross-review/verify`` — vai (403) đã kiểm ở ``require_cross_reviewer`` TRƯỚC khi tra hồ sơ."""
    from ..services.document_review_rules import ACTION_VERIFY

    return await get_cross_review_action_target(body, current_user, db, action=ACTION_VERIFY)


async def get_cross_review_reject_target(
    body: _CrossReviewActionRequest,
    current_user: models.User = Depends(require_cross_reviewer),
    db: AsyncSession = Depends(database.get_db),
) -> _CrossReviewActionRequest:
    """``POST …/cross-review/reject`` — vai (403) đã kiểm ở ``require_cross_reviewer`` TRƯỚC khi tra hồ sơ."""
    from ..services.document_review_rules import ACTION_REJECT

    return await get_cross_review_action_target(body, current_user, db, action=ACTION_REJECT)


async def get_cross_review_action_target(
    body: _CrossReviewActionRequest,
    current_user: models.User,
    db: AsyncSession,
    *,
    action: str,
) -> _CrossReviewActionRequest:
    """Duyệt / từ chối chéo lẻ (owner Q1): hồ sơ phải tồn tại, lead chưa xoá mềm, KHÔNG do chính người gọi phụ trách, thuộc
    ĐƠN VỊ của một quyền còn hiệu lực của người gọi cho ĐÚNG ``action`` — MỘT vị từ ``cross_grant_authorizes`` với lõi /
    §5.4. Không thì 404 cùng thân (không lộ hồ sơ có thật). Đúng ``grant_id`` do lõi kiểm DƯỚI khoá."""
    from sqlalchemy import select as _select

    from ..repositories import document_bulk_repository as bulk_repo
    from ..services.document_bulk_verify_service import cross_grant_authorizes

    row = (
        await db.execute(
            _select(models.Lead.unit_id, models.Lead.assigned_officer_id, models.Lead.deleted_at)
            .join(models.AdmissionProfile, models.AdmissionProfile.lead_id == models.Lead.id)
            .where(models.AdmissionProfile.id == body.profile_id)
        )
    ).first()
    grants = await bulk_repo.active_grants_for_user(db, current_user.id)
    if (
        row is None
        or not any(cross_grant_authorizes(current_user, row, (g, True), action) for g in grants)
    ):
        raise ResourceNotFoundError(detail=CROSS_REVIEW_NOT_FOUND_DETAIL)
    return body


# =====================================================================================================================
# GĐ2-0 — minh chứng ưu tiên (quyết định owner C1, 17-11). CHỈ THÊM hàm mới.
# =====================================================================================================================
#: Câu 403 khi người trong phạm vi hồ sơ (vd cán bộ phụ trách) không phải người duyệt minh chứng ưu tiên.
PRIORITY_EVIDENCE_REVIEWER_DETAIL = (
    "Chỉ Quản lý trong đơn vị của hồ sơ hoặc Admin được duyệt / từ chối minh chứng ưu tiên."
)


async def require_priority_evidence_reviewer(
    current_user: models.User = Depends(check_permission),
    profile: models.AdmissionProfile = Depends(get_admission_for_user),
) -> models.AdmissionProfile:
    """C1(b) — TẦNG CHỦ SỞ HỮU của câu "ai được duyệt / từ chối minh chứng ưu tiên": Admin hoặc Quản lý trong đơn vị của
    hồ sơ (vị từ MỘT nguồn ``document_review_rules.priority_evidence_reviewer`` — cũng là nguồn của cờ
    ``permissions.verify_priority_object``). Thứ tự: Casbin (vai) → ``get_admission_for_user`` (phạm vi, khoá hồ sơ
    ``FOR UPDATE``; ngoài phạm vi ⇒ 404) → ở đây: trong phạm vi mà không phải người duyệt ⇒ 403 (hồ sơ người gọi vốn đã
    thấy — không lộ gì). Luật "người tải không tự duyệt" (C1a) đọc dòng giấy DƯỚI khoá ở ``priority_override_service``."""
    from ..services.admission_document_policy import DocumentActionPolicy
    from ..services.document_review_rules import priority_evidence_reviewer

    if not priority_evidence_reviewer(DocumentActionPolicy.for_(profile, current_user)):
        raise PermissionDeniedError(detail=PRIORITY_EVIDENCE_REVIEWER_DETAIL)
    return profile


# =====================================================================================================================
# GĐ2-A — bảng chỉ tiêu năm / nhóm ngành (đặc tả GĐ2 bản 3 §10: "Bảng chỉ tiêu … Admin — lớp 'chỉ Admin'"). CHỈ THÊM.
# Tầng chủ sở hữu VAI = Casbin (chỉ admin có dòng — wildcard; migration KHÔNG thêm dòng cho vai khác). Dependency dưới
# đây là LỚP PHỤ fail-closed (khuôn ``require_council_document_admin``): vai khác lọt Casbin (cấu hình sai) vẫn 403.
# Quyền xem của Ban thư ký (đặc tả §11 "GET + Ban thư ký"): GĐ2-C C2 — route GET dùng ``require_review_secretary``; ba route
# GHI giữ lớp này. ``quota_table_write_allowed`` = MỘT vị từ cho lớp này VÀ cờ ``available_actions`` của GET (người xem không
# ghi được ⇒ cờ rỗng).
# =====================================================================================================================
def quota_table_write_allowed(user: Any) -> bool:
    """Người này được sửa / khoá / mở khoá bảng chỉ tiêu năm (chỉ Admin)."""
    return user.role == UserRole.ADMIN


async def require_quota_table_admin(
    current_user: models.User = Depends(check_permission),
) -> models.User:
    if not quota_table_write_allowed(current_user):
        raise PermissionDeniedError(detail="Chỉ Admin được sửa, khoá hoặc mở khoá bảng chỉ tiêu năm.")
    return current_user


# =====================================================================================================================
# GĐ2-B — lần xét nháp, điểm sàn, chạy kiểm hồ sơ, xem run / dòng (hợp đồng API GĐ2-B bản 4 §1.2; đặc tả bản 4 §8;
# QĐB:26 — CHỈ Admin ở GĐ2-B). CHỈ THÊM. Tầng chủ sở hữu VAI = Casbin (Admin có dòng wildcard ``/*``; migration GĐ2-B KHÔNG
# thêm dòng cho vai khác). Dependency dưới đây là LỚP PHỤ fail-closed (khuôn ``require_quota_table_admin``): vai khác lọt Casbin
# (cấu hình sai) vẫn 403. Kiểm vai TRƯỚC khi đọc bất cứ gì của lần xét (biên bản K3 21-11: 404 "lần xét không có" ở dịch vụ, SAU
# 422 / 400 trùng học vụ). GĐ2-C mở thêm Ban thư ký cho E3, E6–E9 — chỉ NỚI quyền ở đây; khi đó người có vai mà không có quyền
# gán nhận 404 (khuôn ``require_cross_reviewer``).
# =====================================================================================================================
#: Câu 403 của lớp phụ — không dữ liệu cá nhân.
REVIEW_ADMIN_ONLY_DETAIL = "Chỉ Admin được dùng lần xét tuyển (lần xét nháp, điểm sàn, kiểm hồ sơ) ở giai đoạn này."


async def require_review_admin(
    current_user: models.User = Depends(check_permission),
) -> models.User:
    if current_user.role != UserRole.ADMIN:
        raise PermissionDeniedError(detail=REVIEW_ADMIN_ONLY_DETAIL)
    return current_user


# =====================================================================================================================
# GĐ2-C C1 — quyền "Thư ký Hội đồng" (QĐB:26; thiết kế GĐ2-C 22-11 §4). CHỈ THÊM hàm mới.
# - Gán / thu hồi / liệt kê: CHỈ Admin. Vai = Casbin (chỉ admin có dòng — wildcard; C1 KHÔNG thêm dòng Casbin nào) + lớp phụ
#   fail-closed ở đây (khuôn ``require_cross_review_admin`` / ``require_quota_table_admin``).
# - ``require_review_secretary``: cổng cho route Ban thư ký từ GĐ2-C C2 (Casbin mở ``manager``, ``officer`` ở PR ấy). Đọc
#   vai / trạng thái người gọi + quyền gán còn hiệu lực TRONG giao dịch của chính yêu cầu, khoá ``FOR SHARE`` — phiên
#   ``database.get_db`` là MỘT cho cả cổng lẫn route (FastAPI dùng lại kết quả dependency trong một yêu cầu) ⇒ thu hồi / khoá
#   tài khoản chen giữa hai lần bấm thì lần bấm sau bị chặn; tới khi lần bấm đang ghi thì CHỜ lần bấm ấy commit (T17). Admin
#   ĐANG HOẠT ĐỘNG luôn là Thư ký (owner 22-11 câu 1) — luật "người đề xuất ≠ người khoá" vẫn áp cho Admin ở C4 / C5b. Không
#   đạt ⇒ 404 cùng thân (không lộ lần xét có tồn tại).
# =====================================================================================================================
async def require_review_secretary_admin(
    current_user: models.User = Depends(check_permission),
) -> models.User:
    if current_user.role != UserRole.ADMIN:
        raise PermissionDeniedError(detail="Chỉ Admin được gán / thu hồi / xem quyền Thư ký Hội đồng.")
    return current_user


async def require_review_secretary(
    current_user: models.User = Depends(check_permission),
    db: AsyncSession = Depends(database.get_db),
) -> models.User:
    """Người gọi phải là Thư ký Hội đồng: Admin đang hoạt động (luôn là Thư ký, không cần gán), hoặc Quản lý / Cán bộ đang
    hoạt động có quyền gán CÒN HIỆU LỰC. Dòng người + dòng quyền khoá ``FOR SHARE`` tới hết giao dịch của yêu cầu — route dùng
    cổng này phải ghi trên CÙNG ``db`` (khai ``Depends(database.get_db)``), không mở phiên riêng. Không đạt ⇒ 404
    ``Không tìm thấy``. Cổng này KHÔNG miễn luật "người đề xuất ≠ người khoá" cho ai (kiểm ở dịch vụ lần xét, C4 / C5b)."""
    from ..services.review_secretary_service import require_secretary_access

    await require_secretary_access(db, user=current_user)
    return current_user


class ReviewViewScope(NamedTuple):
    """S1 — người gọi thấy lần xét nào và làm được gì. Dịch vụ nhận bộ này, không tự hỏi vai."""

    user: models.User
    #: Admin: gọi được route ghi và E7–E10. Người khác chỉ xem.
    can_manage: bool
    #: Phạm vi lần xét được thấy; ngoài tập này ⇒ 404 như không có.
    scope_kinds: Tuple[str, ...]


async def require_review_viewer(
    current_user: models.User = Depends(check_permission),
    db: AsyncSession = Depends(database.get_db),
) -> ReviewViewScope:
    """S1 — cổng XEM lần xét (E2, E3, M1–M3): gọi thẳng ``require_review_secretary`` (một nguồn "ai là Ban thư ký" — không đạt ⇒ 404),
    rồi suy phạm vi: Admin thấy mọi lần xét; Ban thư ký CHỈ thấy lần xét theo danh sách (lần xét toàn năm giữ nguyên như trước S1:
    chỉ Admin). Mọi route ghi vẫn dùng ``require_review_admin``."""
    user = await require_review_secretary(current_user=current_user, db=db)
    if user.role == UserRole.ADMIN:
        return ReviewViewScope(user, True, REVIEW_SCOPE_KINDS)
    return ReviewViewScope(user, False, (REVIEW_SCOPE_LIST,))


async def can_open_profile_page(request: Request, current_user: models.User, db: AsyncSession, profile_id: int) -> bool:
    """S1 — người này mở được trang hồ sơ (``GET /api/admissions/{profile_id}``) không: đủ CẢ HAI cổng của route thật — Casbin trên đúng đường
    có id thật (``casbin_allows``, hàm chặn request của ``check_permission``), rồi phạm vi đơn vị / người phụ trách. Ban thư ký thấy danh
    sách toàn trường nên màn phải biết trước để không vẽ một liên kết dẫn tới 403 / 404. Chỉ HỎI: không ném lỗi, không ghi vết bị từ chối."""
    from ..services import admission_service

    path = request.app.url_path_for("get_admission_profile", profile_id=profile_id)
    if not casbin_allows(request.app.state.enforcer, current_user, path, "GET"):
        return False
    return await admission_service.profile_in_user_scope(db, profile_id, current_user)


async def get_review_snapshot() -> AsyncIterator[AsyncSession]:
    """S1 — phiên chỉ đọc trên MỘT ảnh chụp cho các route ĐỌC trả cờ "đã cũ" (E2, E3, E7, E8, M1, ô tìm, M2, hai route đọc lựa chọn).
    Khai SAU cổng quyền trong chữ ký route ⇒ người không qua cổng không tốn thêm kết nối."""
    from ..services import admission_review_service

    async with admission_review_service.read_snapshot(database.engine) as db:
        yield db


# =====================================================================================================================
# Menu đồng bộ quyền — lượt L1b (kế hoạch ``KE-HOACH-L1B-API-HAI-MUC-MENU-BAN-3-2026-12-04.md`` §2.2 / §2.6 / §3; owner
# R145 Q-L1b-1: PA1 + khoá tĩnh PA4 + phép dò lúc chạy). "Bảng chỉ tiêu năm" hiện ⇔ người gọi qua ĐÚNG hai cổng của route
# thật ``GET /api/admission-config/quota-tables/{academic_year}`` ở NĂM HIỆN HÀNH (đọc chặt — ``system_config``):
#   1. Casbin trên đường CHUẨN của route thật với ``{academic_year}`` := ``str(năm)`` (KHÔNG ``route_pattern_path`` — dòng
#      Casbin gắn năm cụ thể phải được xét ở đúng năm);
#   2. GỌI THẲNG ``require_review_secretary`` (cổng của route thật) — không gọi tầng dịch vụ bên dưới: thêm điều kiện vào
#      thân cổng ấy thì vị từ tự theo (CLAUDE.md §7 — một nguồn; ca B22 khoá bằng HÀNH VI).
# Một vị từ cho cả API quyền ``GET /api/admission-config/quota-table-access`` lẫn menu (``NAV_GATE_EVALUATORS``) ⇒ menu và
# trang không thể lệch năm. Không đệm: đọc năm + hỏi enforcer MỖI lần gọi.
# Năm hiện hành vắng / sai (phương án A, owner 06-12): xét Casbin trên ĐƯỜNG MẪU ``…/{academic_year}`` — 404 chỉ với người có
# quyền mẫu; không có ⇒ 403 cùng thân với nhánh năm đúng (người bị Casbin chặn không dò được trạng thái cấu hình năm).
# =====================================================================================================================
#: Phép dò lúc chạy chỉ ĐẾM, không đổi quyết định: đối tượng Casbin ``…/quota-tables/<đoạn năm>`` mà đoạn năm KHÔNG phải
#: dạng mẫu chung. Khoá tĩnh PA4 (ca B20, gọi CHÍNH ``_is_year_specific_quota_object``) giữ mẫu + migration ở dạng mẫu chung; dòng thêm tay trên production lộ ở
#: đây. FAIL-CLOSED (Codex L1b lượt 1 K1): keyMatch4 coi đối tượng là BIỂU THỨC CHÍNH QUY, nên năm còn viết được bằng lớp
#: ký tự / lượng từ (``202[0-9]``, ``[0-9]+``, ``\d{4}``, ``20*``, ``(2026|2027)``) — bản trước chỉ bắt chữ số trần. Nay mọi
#: đoạn năm KHÔNG khớp nguyên vẹn một tham số ``{tên}`` hay ``*`` đều bị đếm. Giới hạn đã biết: biểu thức đặt NGOÀI đoạn năm
#: (vd ``quota-table[s]/2026``) không bị đếm.
QUOTA_TABLE_YEAR_SEGMENT = re.compile(r"/quota-tables/([^/]+)")
QUOTA_TABLE_GENERIC_YEAR_SEGMENT = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}|\*")


def _is_year_specific_quota_object(obj: str) -> bool:
    return any(
        not QUOTA_TABLE_GENERIC_YEAR_SEGMENT.fullmatch(m.group(1)) for m in QUOTA_TABLE_YEAR_SEGMENT.finditer(obj)
    )


#: Câu 503 khi không xét được quyền "Bảng chỉ tiêu năm" (thiếu enforcer / bảng route không như dự kiến).
QUOTA_TABLE_ACCESS_UNAVAILABLE_DETAIL = "Không kiểm được quyền bảng chỉ tiêu. Vui lòng thử lại."

#: Số đếm đã báo trong tiến trình này (chống ồn: một dòng CRITICAL cho mỗi giá trị đếm KHÁC).
_REPORTED_YEAR_SPECIFIC_COUNTS: set = set()


def report_year_specific_quota_policies(enforcer: Any) -> int:
    """Đếm dòng ``p`` có đối tượng gắn năm cụ thể của bảng chỉ tiêu (mọi hành động, allow / deny). > 0 ⇒ log CRITICAL
    ``quota_table_year_specific_policy`` với ĐÚNG số đếm (không chủ thể, không đối tượng) — một lần mỗi tiến trình cho mỗi
    số đếm khác. Lý do: Casbin so đường THÔ, nên dòng gắn năm có thể lệch với năm FastAPI hiểu (vd ``02026``). Trả số đếm."""
    count = sum(
        1
        for rule in enforcer.get_policy()
        if len(rule) > 1 and _is_year_specific_quota_object(str(rule[1]))
    )
    if count > 0 and count not in _REPORTED_YEAR_SPECIFIC_COUNTS:
        _REPORTED_YEAR_SPECIFIC_COUNTS.add(count)
        log.critical("quota_table_year_specific_policy", so_dong=count)
    return count


def _quota_table_route_template(app: Any) -> str:
    """Đường MẪU của route bảng chỉ tiêu thật (``…/quota-tables/{academic_year}`` — đoạn năm là THAM SỐ, đúng dạng route
    được khai trong chính sách Casbin) — tìm route theo HÀM xử lý; route phải có ĐÚNG MỘT tham số ``{academic_year}``.
    Không như dự kiến ⇒ 503 (fail-closed, không đoán đường)."""
    from ..routers import admission_review

    route = find_catalog_route(app, admission_review.get_quota_table)
    if route is None or route.path.count("{") != 1 or "{academic_year}" not in route.path:
        log.error("quota_table_access_unavailable", reason="route_shape")
        raise ServiceUnavailableError(detail=QUOTA_TABLE_ACCESS_UNAVAILABLE_DETAIL)
    return route.path


def _quota_table_route_path(app: Any, year: int) -> str:
    """Đường CHUẨN của route bảng chỉ tiêu thật ở ``year`` (đường mẫu với ``{academic_year}`` := ``str(year)``)."""
    return _quota_table_route_template(app).replace("{academic_year}", str(year))


def _require_quota_table_casbin(enforcer: Any, current_user: models.User, object_path: str) -> None:
    """Casbin ``GET`` trên ``object_path``; từ chối ⇒ ``PermissionDeniedError`` thân Casbin chung. MỘT chỗ ném cho CẢ hai
    nhánh của ``quota_table_view_year`` (năm đúng / năm hỏng) ⇒ cùng lớp ngoại lệ, cùng thân."""
    if not casbin_allows(enforcer, current_user, object_path, "GET"):
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)


async def quota_table_view_year(request: Request, current_user: models.User, db: AsyncSession) -> int:
    """Vị từ CHUNG (PA1): năm hiện hành nếu người gọi xem được bảng chỉ tiêu năm ấy; ngược lại ném. Thứ tự:

    * không có enforcer ⇒ 503 (xét TRƯỚC mọi thứ khác);
    * năm vắng / sai ⇒ xét Casbin ``GET`` trên ĐƯỜNG MẪU ``…/quota-tables/{academic_year}``: không có quyền mẫu ⇒
      ``PermissionDeniedError`` (403, CÙNG lớp + CÙNG thân với nhánh "năm đúng, Casbin từ chối"); có quyền mẫu ⇒
      ``QuotaTableCurrentYearUnavailable`` (404, chỉ ẩn mục này). **404 chỉ với người có quyền mẫu** (owner chọn phương án
      A, 06-12 — Codex L1b lượt 1 K1): người bị Casbin chặn không phân biệt được "cấu hình năm hỏng" với "năm đúng, không
      quyền". Hệ quả đã chấp nhận: người chỉ có dòng Casbin gắn năm cụ thể (phép dò báo CRITICAL) nhận 403 khi năm hỏng;
    * năm đúng — Casbin từ chối ``GET`` trên đường chuẩn có năm ⇒ ``PermissionDeniedError`` (403, thân Casbin chung);
    * cổng Thư ký thật từ chối ⇒ lỗi của chính cổng ấy (404 ``Không tìm thấy``)."""
    from ..services.system_config_service import read_current_intake_year_strict
    from ..utils.exceptions import QuotaTableCurrentYearUnavailable

    enforcer = getattr(request.app.state, "enforcer", None)
    if enforcer is None:
        log.error("quota_table_access_unavailable", reason="no_enforcer")
        raise ServiceUnavailableError(detail=QUOTA_TABLE_ACCESS_UNAVAILABLE_DETAIL)
    report_year_specific_quota_policies(enforcer)
    try:
        year = await read_current_intake_year_strict(db)
    except QuotaTableCurrentYearUnavailable:
        # Năm hỏng: 404 chỉ với người có quyền MẪU; không có ⇒ 403 như nhánh năm đúng (không lộ trạng thái cấu hình).
        _require_quota_table_casbin(enforcer, current_user, _quota_table_route_template(request.app))
        raise
    _require_quota_table_casbin(enforcer, current_user, _quota_table_route_path(request.app, year))
    # Gọi THẲNG cổng của route thật (bỏ qua Depends(check_permission) mặc định — Casbin đã xét ở dòng trên, đúng năm).
    await require_review_secretary(current_user=current_user, db=db)
    return year


async def require_quota_table_viewer(
    request: Request,
    current_user: models.User = Depends(get_current_active_user),
    db: AsyncSession = Depends(database.get_db),
) -> int:
    """Cổng của ``GET /api/admission-config/quota-table-access`` — KHÔNG ``CasbinAuth`` trên đường mới (sẽ hỏi Casbin trên
    chính đường mới ⇒ phải cấp quyền mới). Trả năm đã xét."""
    return await quota_table_view_year(request, current_user, db)


# =====================================================================================================================
# Menu một nguồn — lượt L3a (kế hoạch ``KE-HOACH-L3-MENU-MOT-NGUON-BAN-5/6-2026-12-09.md`` mục C). Khuôn chung của API quyền
# mới = khuôn "Bảng chỉ tiêu năm" L1b: API ``GET`` không tham số đường, KHÔNG ``CasbinAuth`` trên đường mới (không dòng
# Casbin mới, không migration); cổng = Casbin ``GET`` trên đường route DỮ LIỆU THẬT của trang (tìm theo HÀM xử lý) + luật
# vai. MỘT hàm cổng cho cả API quyền lẫn menu (``NAV_GATE_EVALUATORS``) ⇒ menu và API không thể lệch.
#   * "Tham số hệ thống" (C3, owner Q-L3-1 09-12): route dữ liệu KHÔNG có Casbin ⇒ cổng = ``require_admin`` (đã phân loại —
#     không cần hàm mới);
#   * "Đơn vị và ngành đào tạo" (C4, R126): ``require_organization_menu_access``;
#   * "CTV của tôi" (C5, Q-L3-2): ``require_own_collaborators_menu_access``;
#   * "Văn bản Hội đồng" (C6): ``require_council_documents_menu_access``.
# =====================================================================================================================
#: Câu 503 khi không xét được quyền của một API quyền menu (thiếu enforcer / route dữ liệu không như dự kiến).
MENU_ACCESS_UNAVAILABLE_DETAIL = "Không kiểm được quyền mục menu. Vui lòng thử lại."


def _require_casbin_get_on_data_route(
    request: Request, current_user: models.User, handler: Callable[..., Any], item: str
) -> None:
    """Casbin ``GET`` trên đường THẬT của route dữ liệu ``handler`` (bảng route của app, tìm theo HÀM xử lý — không viết lại
    đường). Từ chối ⇒ ``PermissionDeniedError`` thân Casbin chung. Không có enforcer / route không phải ĐÚNG MỘT route
    ``GET`` không tham số đường ⇒ 503 (fail-closed, không đoán đường)."""
    enforcer = getattr(request.app.state, "enforcer", None)
    if enforcer is None:
        log.error("menu_access_unavailable", reason="no_enforcer", item=item)
        raise ServiceUnavailableError(detail=MENU_ACCESS_UNAVAILABLE_DETAIL)
    route = find_catalog_route(request.app, handler)
    if route is None or route.methods != {"GET"} or "{" in route.path:
        log.error("menu_access_unavailable", reason="route_shape", item=item)
        raise ServiceUnavailableError(detail=MENU_ACCESS_UNAVAILABLE_DETAIL)
    if not casbin_allows(enforcer, current_user, route.path, "GET"):
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)


async def require_organization_menu_access(
    request: Request,
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """Cổng của ``GET /api/organization-units/menu-access`` (mục "Đơn vị và ngành đào tạo", R126: CHỈ Admin): vai Admin
    (``require_admin``) VÀ Casbin ``GET`` trên đường route dữ liệu thật ``GET /api/organization-units``
    (``organization.get_all_organization_units``) — dòng ``deny`` cho Admin ở đường ấy ẩn mục (ca K-L3a-2c)."""
    from ..routers import organization

    await require_admin(current_user)
    _require_casbin_get_on_data_route(request, current_user, organization.get_all_organization_units, "organization")
    return current_user


async def require_own_collaborators_menu_access(
    request: Request,
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """Cổng của ``GET /api/collaborators/menu-access`` (mục "CTV của tôi", Q-L3-2: CHỈ Cán bộ): vai Cán bộ VÀ Casbin ``GET``
    trên đường route dữ liệu thật ``GET /api/collaborators`` (``collaborators.list_collaborators``). Trang
    ``dashboard/officer/collaborators`` giữ chặn theo vai làm lớp PHỤ — tầng chủ sở hữu luật "chỉ Cán bộ" là hàm này."""
    from ..routers import collaborators

    if current_user.role != UserRole.OFFICER:
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)
    _require_casbin_get_on_data_route(request, current_user, collaborators.list_collaborators, "own_collaborators")
    return current_user


async def require_council_documents_menu_access(
    request: Request,
    current_user: models.User = Depends(get_current_active_user),
) -> models.User:
    """Cổng của ``GET /api/admission-config/council-documents/menu-access`` (mục "Văn bản Hội đồng"):

    1. Casbin ``GET`` trên đường route ``/quyen`` thật (trang cần cờ để hiện thẻ "Bộ văn bản" — "mục hiện ⇒ trang dùng
       được"; kế hoạch bản 5 G3 điểm 2, khuyến nghị);
    2. cờ ``xem_danh_sach_bo`` do CHÍNH hàm tính cờ của ``GET /quyen`` (``council_document_permissions``,
       ``only_flag="xem_danh_sach_bo"``) — gồm phép chứng minh văn phạm chính sách F237 (dòng ngoài mẫu ⇒ MỌI cờ tắt) và
       cổng phạm vi ``get_council_document_scope`` (Admin; Quản lý CÓ đơn vị). Cờ tắt ⇒ 403 thân Casbin chung."""
    from ..routers import council_documents

    _require_casbin_get_on_data_route(
        request, current_user, council_documents.get_council_document_permissions, "council_documents"
    )
    flags = await council_document_permissions(
        request, current_user, council_documents.ENDPOINT_BY_FLAG, only_flag="xem_danh_sach_bo"
    )
    if flags.get("xem_danh_sach_bo") is not True:
        raise PermissionDeniedError(detail=CASBIN_PERMISSION_DENIED_DETAIL)
    return current_user


# =====================================================================================================================
# Menu đồng bộ quyền — lượt L1(kế hoạch ``KE-HOACH-MENU-DONG-BO-QUYEN-2026-12-03.md`` §2 (A), owner R128 / R131).
# "Mục menu nào NGƯỜI GỌI được vào" = với từng dòng bản kê (``app/core/navigation_catalog.py``: ``href`` → hàm xử lý API
# chính GET không tham số đường), người gọi có qua MỌI cổng trên cây dependency THẬT của route ấy không — bằng bộ đánh giá
# chung ``dependency_gates_met`` (cùng bộ với cờ văn bản Hội đồng). KHÔNG có bảng "vai nào thấy mục nào" thứ hai.
#
# Phân loại MỌI hàm có thể nằm trên cây dependency của route trong bản kê (LV7 — mỗi dòng một lý do; ca K2 buộc):
#   * cổng Casbin: ``check_permission`` — bộ đánh giá chung hỏi ``casbin_allows`` (enforcer THẬT, đường THẬT của route);
#   * ``NAV_GATE_EVALUATORS``: cổng KHÁC — gọi CHÍNH hàm cổng với người gọi (và phiên CSDL của request khi cổng cần);
#     ném ``PermissionDeniedError`` / ``ResourceNotFoundError`` / ``AuthenticationError`` / ``HTTPException`` 401·403·404 ⇒
#     KHÔNG qua; trả về, hoặc ném lỗi DỮ LIỆU trong DANH SÁCH TƯỜNG MINH ``NAVIGATION_DATA_ERROR_STATUS`` (400 / 422 —
#     vd Quản lý chưa gán đơn vị ở cổng phạm vi bảng điều khiển) ⇒ QUA; MỌI lỗi khác (họ ``ServiceUnavailableError``, 5xx,
#     409, 410, ``HTTPException`` mã lạ, ngoại lệ không phải miền) ⇒ 503 cả phản hồi (Codex L1 K2 + lượt 2 Q-L1-8,
#     04-12). Ca K3 dùng CÙNG luật: 2xx hoặc mã trong danh sách = qua, 401 / 403 / 404 = từ chối, mã khác = ca ĐỎ;
#   * ``NAV_NON_GATES``: không phải cổng — xác thực (route menu đã qua cùng hàm cho cùng người), phiên CSDL, bộ lọc / bộ
#     giải phạm vi dữ liệu không từ chối ai (hoặc chỉ từ chối ca R128 Q9 đã chấp nhận: Quản lý chưa gán đơn vị);
#   * hàm KHÔNG thuộc tập nào ⇒ mục ấy KHÔNG được vào (fail-closed) + log ``navigation_unknown_dependency``.
# Giới hạn (kế hoạch §2): chặn nằm TRONG THÂN handler / service không thấy được từ cây dependency — chỉ ca K3 (request thật)
# thấy; bản kê khai SAI API chính mà API ấy có thật (V2) không guard máy chủ nào bắt — luật LV2 + người rà.
# Hợp đồng lỗi (K5): không có enforcer, hoặc enforcer ném lỗi, hoặc một cổng ném lỗi ngoài "từ chối" VÀ ngoài danh sách lỗi
# dữ liệu ⇒ ``ServiceUnavailableError`` (503) cho CẢ phản hồi — không trả danh sách một phần, không bao giờ "mọi mục".
# Đệm: KHÔNG ở L1 (lý do + số đo: bàn giao L1). Mỗi lần gọi hỏi lại enforcer ⇒ đổi quyền lúc chạy (``load_policy``) thấy ngay
# ở lần gọi kế (K4 canh, kể cả khi sau này thêm đệm).
# =====================================================================================================================
#: Câu 503 khi không tính được quyền menu — giao diện ẩn mục cần kiểm + nút "Thử lại" (R128 Q3).
NAVIGATION_UNAVAILABLE_DETAIL = "Không tải được quyền menu. Vui lòng thử lại."


#: Mã HTTP của lỗi DỮ LIỆU / NGHIỆP VỤ — DANH SÁCH TƯỜNG MINH (Codex L1 K2, 04-12). Cổng ném lỗi mang một mã ở đây (và
#: thuộc lớp được liệt kê ở ``_navigation_data_error``) ⇒ người gọi ĐÃ qua phần vai, dừng vì dữ liệu ⇒ mục tính "qua".
#: Ca K3 (request thật) dùng CHÍNH hằng này cho vế "qua" (một nguồn — CLAUDE.md §7):
#:   * 400 — ``ValidationError`` và lớp con (``BusinessRuleViolation``…): Quản lý chưa gán đơn vị ở cổng phạm vi bảng điều
#:     khiển (R128 Q9), hồ sơ CTV không hoạt động ở ``get_own_collaborator`` — dữ liệu của người gọi, không phải quyền;
#:     ``HTTPException(400)``: tham số phạm vi sai của ``get_officer_dashboard_scope``;
#:   * 422 — ``HTTPException(422)``: đầu vào không hợp lệ.
#: KHÔNG ở đây (⇒ 503 cả phản hồi): ``ServiceUnavailableError`` + MỌI lớp con (họ 503 fail-closed), ``ServiceError`` (500),
#: ``GoneError`` (410), ``HTTPException`` mã khác (5xx, 409, 410, 429, mã lạ), ngoại lệ KHÔNG phải miền, và:
#:   * 409 — ``ConflictError`` / ``DuplicateResourceError`` / ``HTTPException(409)`` (Codex L1 lượt 2, Q-L1-8): 409 KHÔNG an
#:     toàn để coi là "dữ liệu" — ``ConflictError`` còn mang lỗi HẠ TẦNG trá hình: deadlock CSDL
#:     (``admission_choice_engine_service.py`` / ``admission_service.py``: SQLSTATE deadlock ⇒ ``ConflictError``) và kill-switch
#:     hạ tầng sổ sách (``AccountingOperationLocked``). Hiện không cổng nào ném 409 ⇒ giữ trong danh sách không có lợi.
#:   * lớp miền 422 ``BulkVerifyUnprocessable`` (``document_bulk_verify_service.py``; kế thừa thẳng ``BaseAppException``,
#:     KHÔNG phải ``ValidationError``) — không thuộc lớp được liệt kê ở ``_navigation_data_error`` ⇒ hiện đi nhánh 503 (an
#:     toàn: fail-closed; không cổng nào ném nó). Chỉ ``HTTPException(422)`` là 422 "qua".
NAVIGATION_DATA_ERROR_STATUS = frozenset({400, 422})


def _navigation_denial(exc: BaseException) -> bool:
    """Lỗi cổng nghĩa là "người gọi KHÔNG được vào" (cùng luật với ca K3: 401 / 403 / 404)."""
    from starlette.exceptions import HTTPException as StarletteHTTPException

    if isinstance(exc, (PermissionDeniedError, ResourceNotFoundError, AuthenticationError)):
        return True
    return isinstance(exc, StarletteHTTPException) and exc.status_code in (401, 403, 404)


def _navigation_data_error(exc: BaseException) -> bool:
    """Lỗi DỮ LIỆU / NGHIỆP VỤ được LIỆT KÊ (``NAVIGATION_DATA_ERROR_STATUS``): request thật đã qua cổng vai, dừng vì dữ
    liệu ⇒ coi là QUA. Mọi thứ khác — kể cả lỗi miền ngoài danh sách (họ ``ServiceUnavailableError``, ``ServiceError``,
    ``ConflictError`` / ``DuplicateResourceError`` 409, ``GoneError`` 410…) — KHÔNG phải dữ liệu ⇒ người gọi để lỗi đi lên
    nhánh 503."""
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from ..utils.exceptions import BaseAppException, ValidationError as DomainValidationError

    if isinstance(exc, ServiceUnavailableError):
        return False
    if isinstance(exc, BaseAppException):
        return isinstance(exc, DomainValidationError) and exc.status_code in NAVIGATION_DATA_ERROR_STATUS
    return isinstance(exc, StarletteHTTPException) and exc.status_code in NAVIGATION_DATA_ERROR_STATUS


async def _nav_gate_user(gate: Callable[..., Any], request: Request, user: models.User, db: AsyncSession) -> None:
    """Cổng chỉ đọc người gọi: gọi CHÍNH hàm cổng với người gọi."""
    await gate(user)


async def _nav_gate_user_db(gate: Callable[..., Any], request: Request, user: models.User, db: AsyncSession) -> None:
    """Cổng theo dữ liệu người (cần phiên CSDL): gọi CHÍNH hàm cổng trên phiên CSDL của request menu."""
    await gate(current_user=user, db=db)


async def _nav_gate_request_user_db(
    gate: Callable[..., Any], request: Request, user: models.User, db: AsyncSession
) -> None:
    """Cổng cần CẢ request (bảng route + enforcer của app) lẫn người + phiên CSDL (L1b: ``require_quota_table_viewer``):
    gọi CHÍNH hàm cổng với request menu, người gọi và phiên CSDL của request menu."""
    await gate(request=request, current_user=user, db=db)


async def _nav_gate_request_user(
    gate: Callable[..., Any], request: Request, user: models.User, db: AsyncSession
) -> None:
    """Cổng cần request (bảng route + enforcer của app) và người gọi, không cần phiên CSDL (L3a: ba API quyền menu mới):
    gọi CHÍNH hàm cổng với request menu và người gọi."""
    await gate(request=request, current_user=user)


async def _nav_gate_dashboard_scope(
    gate: Callable[..., Any], request: Request, user: models.User, db: AsyncSession
) -> None:
    """Bộ giải phạm vi bảng điều khiển với phạm vi MẶC ĐỊNH theo vai (cán bộ ⇒ cá nhân, Quản lý ⇒ đơn vị, vai khác ⇒ toàn
    trường — đúng luật mặc định ``get_lead_list_filter`` dùng). Vai ngoài Admin / Quản lý / Cán bộ ⇒ 403 với MỌI phạm vi;
    Quản lý chưa gán đơn vị ⇒ 400 (lỗi dữ liệu, không phải từ chối — R128 Q9)."""
    default_scope = {UserRole.OFFICER: "personal", UserRole.MANAGER: "unit"}.get(
        user.role, "organization"
    )
    await gate(scope=default_scope, officer_id=None, unit_id=None, db=db, current_user=user)


#: Cổng KHÁC Casbin: hàm cổng → (cách gọi chính hàm ấy, lý do). Thêm cổng mới trên route trong bản kê ⇒ thêm MỘT dòng ở
#: đây (hoặc ở ``NAV_NON_GATES`` kèm lý do) — thiếu thì mục ấy ẩn với mọi người và ca K2 đỏ (LV7).
#: Luật thêm cổng (Codex L1 lượt 3, NỢ — 04-12): cổng mới KHÔNG được đổi lỗi HẠ TẦNG (CSDL, Redis, đĩa, tệp, quan hệ chưa
#: nạp…) thành 400 / 422 — bộ xếp loại tin mã ấy là "dữ liệu" ⇒ mục hiện ra thay vì 503. Ngoài đường cổng hôm nay vẫn có
#: lỗi hạ tầng mang nhãn 400 (KHÔNG cổng nào đi qua — đừng gọi chúng từ cổng): nhập danh mục bắt mọi lỗi kể cả CSDL ⇒
#: ``BadRequest`` (``config_service.py`` ~:78-80); ghi tệp hỏng (đĩa đầy) ⇒ ``BadRequest`` (``admission_service.py``
#: ~:9083-9097); đọc tệp tải lên hỏng ⇒ 400 (``routers/leads.py`` ~:1678-1686); ``TargetLevelConfigGap`` loại
#: ``relation_not_loaded`` (lỗi mã của nơi gọi) mang 400 (``utils/exceptions.py`` ~:1016-1023).
NAV_GATE_EVALUATORS: Dict[Callable[..., Any], tuple] = {
    require_admin: (_nav_gate_user, "vai cứng: chỉ Admin"),
    require_admin_or_manager: (_nav_gate_user, "vai cứng: Admin hoặc Quản lý"),
    require_finance_staff: (_nav_gate_user, "vai cứng: Admin, Quản lý, Kế toán"),
    require_collaborator_role: (_nav_gate_user, "vai cứng: chỉ Cộng tác viên (cây con của get_own_collaborator)"),
    get_own_collaborator: (
        _nav_gate_user_db,
        "theo người: Cộng tác viên phải có hồ sơ CTV (404) đang hoạt động (400 — coi là qua, lỗi dữ liệu)",
    ),
    require_cross_review_admin: (_nav_gate_user, "lớp phụ sau Casbin: chỉ Admin (quyền duyệt chéo)"),
    require_cross_reviewer: (
        _nav_gate_user_db,
        "theo người: Cán bộ có quyền duyệt chéo còn hiệu lực (vai khác 403, Cán bộ không có quyền 404)",
    ),
    require_bulk_verify_reviewer: (_nav_gate_user, "lớp phụ sau Casbin: Admin hoặc Quản lý CÓ đơn vị (lô duyệt giấy)"),
    require_review_admin: (_nav_gate_user, "lớp phụ sau Casbin: chỉ Admin (lần xét tuyển)"),
    require_review_viewer: (
        _nav_gate_user_db,
        "theo người (S1): Admin, hoặc Quản lý / Cán bộ có quyền Thư ký Hội đồng còn hiệu lực; không có ⇒ 404",
    ),
    require_review_secretary_admin: (_nav_gate_user, "lớp phụ sau Casbin: chỉ Admin (gán Thư ký Hội đồng)"),
    get_council_document_scope: (
        _nav_gate_user,
        "phạm vi văn bản Hội đồng: Admin; Quản lý CÓ đơn vị; vai khác / Quản lý chưa gán đơn vị 403",
    ),
    get_officer_dashboard_scope: (
        _nav_gate_dashboard_scope,
        "phạm vi bảng điều khiển: vai ngoài Admin / Quản lý / Cán bộ ⇒ 403 với mọi phạm vi",
    ),
    require_quota_table_viewer: (
        _nav_gate_request_user_db,
        "vị từ chung (L1b): Casbin GET bảng chỉ tiêu năm hiện hành (đọc chặt) + gọi thẳng require_review_secretary",
    ),
    require_organization_menu_access: (
        _nav_gate_request_user,
        "API quyền L3a: chỉ Admin + Casbin GET trên route dữ liệu thật /api/organization-units",
    ),
    require_own_collaborators_menu_access: (
        _nav_gate_request_user,
        "API quyền L3a: chỉ Cán bộ + Casbin GET trên route dữ liệu thật /api/collaborators",
    ),
    require_council_documents_menu_access: (
        _nav_gate_request_user,
        "API quyền L3a: Casbin GET trên /quyen thật + cờ xem_danh_sach_bo (F237 + phạm vi văn bản Hội đồng)",
    ),
}

#: Không phải cổng: hàm → lý do (LV7). Chỉ hàm KHÔNG từ chối ai mà Casbin / cổng vai đã cho qua, hoặc chỉ từ chối ca R128 Q9
#: đã chấp nhận (Quản lý chưa gán đơn vị — trang tự báo lỗi phạm vi).
NAV_NON_GATES: Dict[Callable[..., Any], str] = {
    get_current_user: "xác thực — route menu đã qua CÙNG hàm cho CÙNG người",
    get_current_active_user: "người dùng hoạt động + MFA bắt buộc — route menu đã qua CÙNG hàm",
    oauth2_scheme: "đọc token (auto_error=False) — không từ chối",
    database.get_db: "phiên CSDL",
    get_review_snapshot: "phiên CSDL chỉ đọc trên một ảnh chụp (S1) — không từ chối",
    get_lead_list_filter: "bộ lọc phạm vi lead; chỉ từ chối Quản lý chưa gán đơn vị (R128 Q9 chấp nhận)",
    get_lead_visibility: "điều kiện xem lead của trang cán bộ — không từ chối (không có quyền = danh sách rỗng)",
    get_user_directory_scope: "bộ giải phạm vi danh sách tài khoản — không từ chối (phạm vi rỗng = danh sách rỗng)",
    get_user_admin_directory_scope: "bộ giải phạm vi danh sách tài khoản (dạng đầy đủ) — không từ chối",
}

#: Tập hàm "không phải cổng" ở dạng ``bộ đánh giá chung`` nhận.
NAV_NON_GATE_SET = frozenset(NAV_NON_GATES)


def find_catalog_route(app: Any, handler: Callable[..., Any]) -> Optional["APIRoute"]:
    """Route của một dòng bản kê. Tên hàm trong module có thể là LỚP BỌC của ``@limiter.limit`` đặt TRÊN ``@router.*``
    (nợ thứ tự decorator — ``tests/security/ratelimit_wrong_order_allowlist.txt``): khi ấy FastAPI phục vụ hàm GỐC
    (``__wrapped__``) ⇒ tìm theo hàm trong module trước, không thấy thì theo hàm gốc của nó (MỘT lớp)."""
    route = find_single_route(app, handler)
    inner = getattr(handler, "__wrapped__", None)
    if route is None and inner is not None:
        route = find_single_route(app, inner)
    return route


async def navigation_permissions(
    request: Request,
    current_user: models.User,
    db: AsyncSession,
    catalog: Mapping[str, Callable[..., Any]],
) -> List[str]:
    """``href`` (theo thứ tự ``catalog``) mà người gọi được vào — mỗi ``href`` ứng với ĐÚNG MỘT route GET không tham số
    đường (tìm theo HÀM xử lý trong bảng route thật). Hợp đồng: khối chú thích đầu mục này."""
    enforcer = getattr(request.app.state, "enforcer", None)
    if enforcer is None:
        log.error("navigation_permissions_unavailable", reason="no_enforcer")
        raise ServiceUnavailableError(detail=NAVIGATION_UNAVAILABLE_DETAIL)
    routes = {href: find_catalog_route(request.app, handler) for href, handler in catalog.items()}
    called = set()
    for r in routes.values():
        if r is not None:
            called |= _functions_in_dependency_tree(r.dependant)
    try:
        gate_outcomes: Dict[Callable[..., Any], bool] = {}
        for gate in called:
            entry = NAV_GATE_EVALUATORS.get(gate)
            if entry is None:
                continue
            try:
                await entry[0](gate, request, current_user, db)
                gate_outcomes[gate] = True
            except Exception as exc:  # noqa: BLE001 — phân loại ngay dưới; lỗi lạ đi lên ⇒ 503
                if _navigation_denial(exc):
                    gate_outcomes[gate] = False
                elif _navigation_data_error(exc):
                    gate_outcomes[gate] = True
                else:  # hạ tầng (503 / 5xx), HTTPException mã lạ, ngoại lệ không phải miền ⇒ 503 cả phản hồi
                    raise
        allowed: List[str] = []
        for href, r in routes.items():
            if r is None or r.methods != {"GET"} or "{" in r.path:
                log.warning("navigation_catalog_route_invalid", href=href)
                continue
            if dependency_gates_met(
                r,
                enforcer=enforcer,
                current_user=current_user,
                gate_outcomes=gate_outcomes,
                non_gates=NAV_NON_GATE_SET,
                log_event="navigation_unknown_dependency",
                href=href,
            ):
                allowed.append(href)
    # Fail-closed (K5): enforcer ném lỗi / cổng ném lỗi ngoài "từ chối" + danh sách dữ liệu ⇒ 503 cho CẢ phản hồi.
    except Exception as exc:  # noqa: BLE001
        log.error("navigation_permissions_unavailable", reason="evaluation_error", error_type=type(exc).__name__)
        raise ServiceUnavailableError(detail=NAVIGATION_UNAVAILABLE_DETAIL) from exc
    return allowed
