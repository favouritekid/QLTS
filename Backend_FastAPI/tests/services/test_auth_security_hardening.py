# tests/services/test_auth_security_hardening.py
"""
Security hardening tests for auth flow.

Covers:
1. Reset token lifecycle — only latest token accepted, older ones rejected
2. Reset password fail-closed — rollback when session invalidation fails
3. Account lockout service contract — "Redis could not answer" is its own
   answer (neither "locked" nor "not locked"); an unreadable attempt counter
   is never reset
4. Forgot-password throttling fail-closed — silently blocked when Redis is down
5. Refresh blocked by the user-level blacklist
6. /auth/login lockout, asserted at the endpoint: a lockout Redis confirmed
   with a real TTL ⇒ 429; a lockout state that cannot be verified (no answer
   to EXISTS or TTL, an unexpected error, a key with no expiry) ⇒ 503
   AUTH_STATE_UNAVAILABLE with nothing created (cookies, body, DB sessions,
   Redis keys, counters); TTL -2 ⇒ not locked. ``AuthStateUnavailable`` is
   the one source of that 503's code and Retry-After.
7. /auth/verify-mfa: the Layer-3 attempt counter is never reset by a read error
8. Strict Redis read helpers (``redis_*_or_raise``)
9. /auth/refresh: Redis not answering the jti-blacklist / user-blacklist /
   session read is a 503 BEFORE any write (never scored as token abuse, never
   a rotation), and it is exactly ``/login``'s 503 (one source:
   ``AuthStateUnavailable``); any OTHER error on the jti-blacklist read is a
   plain 500 (never that retryable 503, never a fall-through); none of these
   paths logs the jti, the key or the exception message
10. ``get_current_user`` (HTTP), Socket.IO connect and ``revalidate_auth``:
   Redis not answering the ``user_blacklist`` read is never "not blacklisted"
   (HTTP 503 ``AUTH_STATE_UNAVAILABLE`` / connection refused / disconnected),
   for a blacklisted and a normal user alike; any other error on that read
   over HTTP is a plain 500. Also with STEP 2's read ANSWERED and STEP 3's
   alone unanswered (breaker OPEN / everything else down), so STEP 2 being
   strict too cannot hide a lenient STEP 3
11. ``get_current_user`` STEP 2: Redis not answering the ``blacklist:{access_jti}``
   read is the same 503 (a logged-out and a live token alike), any other error
   a plain 500. ``session:{r_jti}`` (HTTP STEP 4, ``revalidate_auth``) Redis
   cannot answer is neither a miss nor a pass: the DB row decides — live ⇒
   allowed, revoked or unreadable ⇒ refused; an ANSWERED miss is still refused
   over HTTP; ``revalidate_auth`` (gói D D3, R114) reads ``blacklist:{jti}``
   strictly on an ANSWERED miss, then the DB row decides
12. ONE ``session:`` fault, two readers: ``/auth/check-status`` lets the DB row
   decide (200) while ``/refresh`` answers the 503 (never scored, never a
   rotation); the access token's 503 (STEP 2 and STEP 3) takes code, text and
   ``Retry-After`` from ``AuthStateUnavailable`` itself
"""
import hashlib
import logging
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, AsyncMock, MagicMock

import pyotp
import pytest
import pytest_asyncio
from aiobreaker import CircuitBreakerState
from cryptography.fernet import Fernet
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError as RedisResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from httpx import AsyncClient

from app import database as db_module
from app import models
from app.config import settings
from app.security import account_lockout as lockout_module
from app.security import get_password_hash, create_password_reset_token
from app.services import mfa_service, user_service
from app.services.auth_service import verify_password_reset_token
from app.utils.exceptions import AccountLockoutStateUnavailable, AuthStateUnavailable


# =============================================================================
# FIXTURES
# =============================================================================

def _reset_redis_breaker(breaker) -> None:
    """Put the singleton breaker back to its initial state: CLOSED, counter 0.

    Same recipe as ``_force_redis_breaker_closed`` in
    ``tests/services/test_resilience.py``. Without it an OPEN breaker leaks into
    the next test of the same process and every ``safe_redis_*`` there gets
    ``CircuitBreakerError`` for 60 seconds.
    """
    breaker.close()
    breaker._state_storage.reset_counter()
    breaker._state_storage.opened_at = None
    assert breaker.current_state is CircuitBreakerState.CLOSED
    assert breaker.fail_counter == 0


@pytest.fixture
def redis_breaker_reset():
    """Clean breaker BEFORE the test and hand it back clean AFTER (even on red)."""
    breaker = db_module.redis_breaker
    _reset_redis_breaker(breaker)
    try:
        yield breaker
    finally:
        _reset_redis_breaker(breaker)


def _redis_command_failing_on(command: str, key_prefix: str, exc_type, calls: list):
    """Patch ONE client command so it raises ``exc_type`` for keys under ``key_prefix``.

    Every other key goes to the real (fake) server, so exactly one check of the
    code under test sees the outage.

    The failure is injected at the CLIENT (``redis_client.<command>``) with a
    plain ``async def``, never an AsyncMock/MagicMock: ``call_async`` reads
    ``getattr(func, "_ignore_on_call", False)`` and a Mock answers truthy, which
    silently routes the call AROUND the breaker.
    """
    original = getattr(db_module.redis_client, command)

    async def _command(*args, **kwargs):
        key = args[0] if args else None
        if isinstance(key, str) and key.startswith(key_prefix):
            calls.append(key)
            raise exc_type("simulated Redis outage")
        return await original(*args, **kwargs)

    return patch.object(db_module.redis_client, command, _command)


_REDIS_COMMANDS_USED_BY_LOGIN = (
    "get", "exists", "set", "delete", "ttl", "incr", "expire", "getdel", "eval",
)


@contextmanager
def _redis_down(exc_type=RedisConnectionError):
    """Every Redis command used by the login path raises ``exc_type``."""
    calls = []

    async def _command(*args, **kwargs):
        calls.append(args[0] if args else None)
        raise exc_type("simulated Redis outage")

    with ExitStack() as stack:
        for name in _REDIS_COMMANDS_USED_BY_LOGIN:
            stack.enter_context(patch.object(db_module.redis_client, name, _command))
        yield calls


@contextmanager
def _redis_down_except(exact_key: str, exc_type=RedisConnectionError):
    """``_redis_down``, except that Redis still answers every command on ``exact_key``.

    Yields ``(served, failed)``: ``(command, key)`` of each command that reached
    Redis for ``exact_key``, and the key of each command that failed. A case can
    then prove the ONE read it spares was really answered (an OPEN breaker
    would refuse it before the client is called, leaving ``served`` empty).
    """
    served, failed = [], []
    client = db_module.redis_client

    def _make(name):
        original = getattr(client, name)

        async def _command(*args, **kwargs):
            key = args[0] if args else None
            if key == exact_key:
                served.append((name, key))
                return await original(*args, **kwargs)
            failed.append(key)
            raise exc_type("simulated Redis outage")

        return _command

    with ExitStack() as stack:
        for name in _REDIS_COMMANDS_USED_BY_LOGIN:
            stack.enter_context(patch.object(client, name, _make(name)))
        yield served, failed


@pytest_asyncio.fixture
async def mfa_login_user(setup_test_database, monkeypatch) -> dict:
    """An ACTIVE user with TOTP MFA enabled, COMMITTED so the app's own sessions see it."""
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", Fernet.generate_key().decode())
    secret = pyotp.random_base32()
    username = "lockout_mfa_user"
    password = "LockoutMfaPass123!"
    async with db_module.AsyncSessionLocal() as session:
        async with session.begin():
            user = models.User(
                username=username,
                email="lockout_mfa_user@example.com",
                password_hash=get_password_hash(password),
                role="user",
                status="active",
                full_name="Lockout MFA User",
                mfa_enabled=True,
                totp_secret_encrypted=mfa_service.encrypt_secret(secret),
            )
            session.add(user)
            await session.flush()
            user_id = user.id
    return {"id": user_id, "username": username, "password": password, "secret": secret}


@pytest_asyncio.fixture
async def reset_user(db: AsyncSession) -> models.User:
    """Create a user for password reset tests."""
    user = models.User(
        username="reset_test_user",
        email="reset_test@example.com",
        password_hash=get_password_hash("OldPassword123!"),
        role="user",
        status="active",
        full_name="Reset Test User",
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


# =============================================================================
# 1. RESET TOKEN LIFECYCLE
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.security
class TestResetTokenLifecycle:
    """Gói D (D1.2): chỉ link mang ĐÚNG thế hệ (chuỗi ngẫu nhiên 22 ký tự) Redis đang giữ ở ``reset_gen:{uid}`` được nhận.

    Bốn ca cũ của lớp này dựng ``reset_gen`` SỐ và ``generation=1/2`` (bộ đếm INCR) — sửa có chủ đích:
    - ``test_verify_token_without_gen_defaults_to_1`` ⇒ ``…_returns_none`` (bỏ mặc định ``gen=1``, bắt biến thể V4);
    - ``test_stale_token_rejected_when_newer_exists`` ⇒ G5 (thế hệ chuỗi KHÁC ⇒ R82);
    - ``test_latest_token_accepted`` ⇒ đối chứng bằng thế hệ chuỗi;
    - ``test_token_single_use_enforced`` (câu "already been used" của SET NX) ⇒ thay bằng G2 (``TestResetLinkGeneration``);
    - ``test_token_claimed_atomically_via_set_nx`` (khoá ``reset_token_used`` — R90 BỎ) ⇒ thay bằng G3 + G9.
    """

    async def test_verify_token_returns_dict_with_gen(self):
        """verify_password_reset_token returns dict with email and the generation string, unchanged."""
        token = create_password_reset_token("test@example.com", generation="AbCdEfGhIjKlMnOpQrSt_-")
        result = verify_password_reset_token(token)

        assert result is not None
        assert result["email"] == "test@example.com"
        assert result["gen"] == "AbCdEfGhIjKlMnOpQrSt_-"

    async def test_verify_token_without_gen_returns_none(self):
        """Token thiếu ``gen`` ⇒ ``gen`` là ``None`` — không bịa thế hệ ``1`` (biến thể V4 giữ mặc định ⇒ ĐỎ ở đây)."""
        import jwt
        from app.config import settings

        payload = {
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "sub": "legacy@example.com",
            "scope": "password_reset",
            # no "gen" field
        }
        token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        result = verify_password_reset_token(token)

        assert result is not None
        assert result["email"] == "legacy@example.com"
        assert result["gen"] is None

    async def test_g5_other_generation_string_rejected_r82(
        self, db: AsyncSession, reset_user: models.User, clear_redis_keys, test_redis_client
    ):
        """G5 — ``reset_gen`` giữ một chuỗi 22 ký tự KHÁC thế hệ của link ⇒ ``InvalidToken`` câu R82.

        Đỏ-trước trên a57c6c70 CHỈ vì câu chữ (mã cũ từ chối qua ``ValueError``) — không dùng làm bằng chứng bất biến."""
        from app.utils.exceptions import InvalidToken

        await test_redis_client.set(f"reset_gen:{reset_user.id}", "ZZZZZZZZZZZZZZZZZZZZZZ", ex=1800)
        token = create_password_reset_token(reset_user.email, generation="AAAAAAAAAAAAAAAAAAAAAA")

        with patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=(False, 0)):
            with pytest.raises(InvalidToken) as loi:
                await user_service.reset_password(db, token=token, new_password="BrandNewPass123!")

        assert loi.value.detail == CAU_R82

    async def test_latest_token_accepted(
        self, db: AsyncSession, reset_user: models.User, clear_redis_keys, test_redis_client
    ):
        """Đối chứng: link mang ĐÚNG thế hệ ``reset_gen`` đang giữ ⇒ được nhận."""
        the_he = "MoiNhatMoiNhatMoiNhat_"
        await test_redis_client.set(f"reset_gen:{reset_user.id}", the_he, ex=1800)
        token = create_password_reset_token(reset_user.email, generation=the_he)

        # Mock HIBP to avoid external call
        with patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=(False, 0)):
            user, callback = await user_service.reset_password(
                db, token=token, new_password="BrandNewPass123!"
            )
            assert user.id == reset_user.id

    async def test_g6_legacy_numeric_link_rejected_r82(
        self, db: AsyncSession, reset_user: models.User, clear_redis_keys, test_redis_client
    ):
        """G6 — link dạng CŨ (cấp trước D1): ``reset_gen`` = ``"1"``, token ``gen`` = số ``1`` ⇒ R82, không đổi mật khẩu.

        Đỏ trên a57c6c70 (mã cũ nhận). Hai lớp cùng che ca này: bước 2 (``gen`` phải là chuỗi 22 ký tự) và bước 4 (so
        ``"1"`` với ``1`` ⇒ lệch). Biến thể V20 bỏ CẢ HAI lớp mới làm ca này đỏ."""
        from app.utils.exceptions import InvalidToken

        await test_redis_client.set(f"reset_gen:{reset_user.id}", "1", ex=1800)
        token = create_password_reset_token(reset_user.email, generation=1)  # cố ý: số, như link cấp trước D1
        hash_truoc = reset_user.password_hash

        with patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=(False, 0)):
            with pytest.raises(InvalidToken) as loi:
                await user_service.reset_password(db, token=token, new_password="BrandNewPass123!")

        assert (loi.value.detail, reset_user.password_hash) == (CAU_R82, hash_truoc)

    async def test_g9_garbage_token_writes_no_redis_key(
        self, db: AsyncSession, clear_redis_keys, test_redis_client
    ):
        """G9 — chuỗi rác ⇒ ``InvalidToken`` và KHÔNG khoá ``reset_*`` nào được ghi (B-D1d: không ghi trước khi biết link
        thật). Đếm bằng SCAN theo tiền tố (không ``DBSIZE``). Đỏ trên a57c6c70: SET NX ghi ``reset_token_used:*`` TRƯỚC kiểm
        chữ ký."""
        from app.utils.exceptions import InvalidToken

        async def _dem() -> int:
            return len([k async for k in test_redis_client.scan_iter(match="reset_*")])

        truoc = await _dem()
        with pytest.raises(InvalidToken):
            await user_service.reset_password(db, token="rac-khong-phai-jwt", new_password="BrandNewPass123!")

        assert await _dem() == truoc


# =============================================================================
# 2. RESET PASSWORD FAIL-CLOSED
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.security
class TestResetPasswordFailClosed:
    """Password reset should rollback if session invalidation fails."""

    async def test_reset_password_rollback_preserves_old_password(
        self,
        db: AsyncSession,
        reset_user: models.User,
    ):
        """After flush + rollback, the DB still has the old password hash.

        This proves the fail-closed contract: if session invalidation fails
        and router rolls back, the password change is undone.

        We test the service layer directly: change_password() has the same
        flush-only contract and doesn't need Redis token infrastructure.
        """
        from app.security import verify_password
        from sqlalchemy import select

        user_id = reset_user.id
        # Commit user first so it survives a rollback
        await db.commit()

        # Use change_password (same flush-only contract, no Redis token needed)
        with patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=(False, 0)):
            _, callback = await user_service.change_password(
                db,
                user=reset_user,
                old_password="OldPassword123!",
                new_password="FailClosedTest123!",
            )

        # After flush: in-memory hash is updated
        assert not verify_password("OldPassword123!", reset_user.password_hash), \
            "In-memory hash should be updated after flush"

        # Simulate router fail-closed: session invalidation failed → rollback
        await db.rollback()

        # Re-read from DB to verify persisted state
        result = await db.execute(
            select(models.User.password_hash).where(models.User.id == user_id)
        )
        persisted_hash = result.scalar_one()
        assert verify_password("OldPassword123!", persisted_hash), \
            "After rollback, DB must still have the old password hash"


# =============================================================================
# 3. ACCOUNT LOCKOUT FAIL-CLOSED
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.security
class TestAccountLockoutServiceContract:
    """``AccountLockoutService`` when Redis cannot answer.

    The outage is injected at the Redis CLIENT, not at a ``safe_redis_*``
    wrapper. The previous version of these two tests patched
    ``safe_redis_exists``/``safe_redis_get`` in ``account_lockout`` — names the
    service no longer reads, so such a patch is silently inert (or raises
    ``AttributeError``). It also made the wrapper RAISE, which the real
    wrapper never does: it swallows the error and answers "absent".
    """

    async def test_check_lockout_raises_unavailable_when_exists_unreadable(
        self, clear_redis_keys, redis_breaker_reset
    ):
        """No answer from Redis ⇒ ``AccountLockoutStateUnavailable``, not ``(True, 60)``.

        ``(True, 60)`` made ``/login`` answer every user with the 429 "account
        temporarily locked"; ``(False, None)`` would let the login through.
        """
        from app.security.account_lockout import AccountLockoutService

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", RedisConnectionError, calls):
            with pytest.raises(AccountLockoutStateUnavailable) as excinfo:
                await AccountLockoutService.check_lockout("test_user")

        assert calls, "the lockout EXISTS never reached the Redis client"
        assert excinfo.value.status_code == 503
        assert excinfo.value.error_code == "AUTH_STATE_UNAVAILABLE"

    async def test_record_failed_attempt_unreadable_counter_is_not_reset(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Counter not recordable ⇒ stored count untouched, nothing locked, returns False (``fail_closed=False``).

        The return value now means "THIS call wrote the lockout key". The old
        ``True`` claimed "account is now locked" while nothing was locked; both
        callers (``/login``, ``/verify-mfa``) discard the value either way.

        Gói D D2: counting is ONE script (``eval``), no more GET then SET — the
        fault is injected on that script (``_redis_eval_failing_on``, key at
        ``args[2]``); the old GET injection would never fire (empty ``calls``).
        ``fail_closed=False`` is the ``/verify-mfa`` mode (R108); ``/login``'s
        mode (R107, 503) is pinned by D2-4.
        """
        from app.security.account_lockout import AccountLockoutService

        attempts_key = "login_attempts:test_user"
        await test_redis_client.set(attempts_key, "3", ex=1800)

        calls = []
        with _redis_eval_failing_on("login_attempts:", RedisConnectionError, calls):
            locked_now = await AccountLockoutService.record_failed_attempt(
                db=AsyncMock(), username="test_user", ip_address="1.2.3.4", fail_closed=False
            )

        assert calls, "the attempt-counter script never reached the Redis client"
        assert locked_now is False
        assert await test_redis_client.get(attempts_key) == "3"
        assert await test_redis_client.exists("account_lockout:test_user") == 0


# =============================================================================
# 4. FORGOT-PASSWORD THROTTLING FAIL-CLOSED
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.security
class TestForgotPasswordThrottlingFailClosed:
    """Forgot-password per-email throttling should fail-closed when Redis is down."""

    async def test_forgot_password_blocked_when_redis_down(
        self,
        db: AsyncSession,
        reset_user: models.User,
    ):
        """When Redis is down, forgot-password should silently block (no email sent)."""
        # safe_redis_get is called first in the rate-limit check; if it raises,
        # the function should return early (fail-closed) without sending email.
        with (
            patch("app.database.redis_breaker.call_async", side_effect=ConnectionError("Redis down")),
            patch("app.services.user_service.create_password_reset_token") as mock_token,
        ):
            await user_service.handle_forgot_password(db, email_in=reset_user.email)

        # Token should NOT have been created (blocked before reaching that point)
        mock_token.assert_not_called()

    async def test_forgot_password_no_email_when_gen_write_fails(
        self,
        db: AsyncSession,
        reset_user: models.User,
        clear_redis_keys,
        redis_breaker_reset,
    ):
        """Ghi thế hệ ``reset_gen`` không được Redis xác nhận ⇒ KHÔNG tạo token, KHÔNG gửi thư (fail-closed, vẫn 202).

        Gói D (D1.2): bản cũ vá ``safe_redis_pipeline`` cho lượt INCR thế hệ — đường ấy không còn (thế hệ là chuỗi ngẫu
        nhiên ghi bằng ``SET``). Giả lỗi ĐÚNG lệnh ``SET reset_gen:*``; hạn mức theo email (GET + pipeline) chạy thật.
        """
        from app import celery_utils

        calls = []
        with _redis_command_failing_on("set", "reset_gen:", RedisConnectionError, calls), \
                patch("app.services.user_service.create_password_reset_token") as mock_token, \
                patch.object(celery_utils.send_password_reset_email_task, "delay") as mock_mail:
            await user_service.handle_forgot_password(db, email_in=reset_user.email)

        assert calls, "lệnh SET reset_gen chưa tới Redis — ca không đo gì"
        mock_token.assert_not_called()
        mock_mail.assert_not_called()


# =============================================================================
# 5. REFRESH ENDPOINT — USER BLACKLIST CHECK
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.security
class TestRefreshBlockedByUserBlacklist:
    """Refresh endpoint must reject requests when user is in global blacklist."""

    async def test_refresh_rejected_when_user_blacklisted(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
    ):
        """After user_blacklist is set, /auth/refresh must return 401."""
        from app.database import safe_redis_set

        # Login to get valid tokens
        login_res = await client.post("/api/auth/login", data={
            "username": regular_user_in_db["username"],
            "password": regular_user_in_db["password"],
        })
        assert login_res.status_code == 200
        user_data = login_res.json().get("user", {})
        user_id = user_data.get("id")
        assert user_id is not None

        # Simulate password change invalidation: set user_blacklist
        await safe_redis_set(f"user_blacklist:{user_id}", "1", ex=3600)

        # Attempt refresh — should be blocked
        refresh_res = await client.post("/api/auth/refresh")
        assert refresh_res.status_code == 401, \
            f"Refresh should be blocked when user is blacklisted, got {refresh_res.status_code}"


# =============================================================================
# 6. /auth/login LOCKOUT — "LOCKED" (429) vs "CANNOT VERIFY" (503)
# =============================================================================
#
# ``check_lockout`` reads ``account_lockout:{username}`` (EXISTS, then TTL)
# BEFORE the password is checked. Every Redis answer maps to ONE response:
#   * EXISTS=0, or EXISTS=1 then TTL=-2 ⇒ no lockout: correct 200, wrong 401
#   * EXISTS=1 then TTL>=0              ⇒ 429, Retry-After = that TTL
#   * EXISTS=1 then TTL=-1 (no expiry)  ⇒ 503 AUTH_STATE_UNAVAILABLE + alert log
#   * no answer to EXISTS or to TTL     ⇒ 503 AUTH_STATE_UNAVAILABLE
#     (ConnectionError, TimeoutError, breaker OPEN; an unexpected error too,
#     under its own log event, with the traceback)
# Every 503: any password, body exactly {detail, error_code}, Retry-After 60,
# and NOTHING created or changed: no token (cookie, Set-Cookie, body: access,
# refresh or mfa), no DB session, no login_history row, no ``session:*`` key,
# no counter write.
#
# Before (9028b26b): TTL unreadable ⇒ 429 with Retry-After 900 (a duration
# nobody read); TTL -1 ⇒ "not locked" ⇒ 200. Before that (base): no answer to
# EXISTS ⇒ ``(True, 60)`` ⇒ the 429 "Tài khoản tạm thời bị khóa..." to everyone.

LOGIN_URL = "/api/auth/login"
VERIFY_MFA_URL = "/api/auth/verify-mfa"
WRONG_PASSWORD = "Definitely-Wrong-Password-1!"
# Owner policy values, pinned as literals here; ``AuthStateUnavailable`` is
# checked against them (TestAuthStateUnavailableSingleSource).
AUTH_STATE_ERROR_CODE = "AUTH_STATE_UNAVAILABLE"
AUTH_STATE_RETRY_AFTER = "60"
# A lockout TTL that no code path produces on its own (not 60, not the full
# duration), so the header shows WHICH value the endpoint used.
LOCKOUT_KEY_TTL = 777
PRESET_ATTEMPTS = "2"
_TOKEN_NAMES = ("access_token", "refresh_token", "mfa_token")
# Log events of ``app.security.account_lockout`` for a lockout state it could
# not verify. Two causes, two events: they must never be merged.
_EVENT_OUTAGE = "account_lockout_state_unavailable"
_EVENT_UNEXPECTED = "account_lockout_check_unexpected_error"
_EVENT_NO_EXPIRY = "account_lockout_key_without_expiry"


async def _post_login(client: AsyncClient, username: str, password: str):
    client.cookies.clear()
    res = await client.post(LOGIN_URL, data={"username": username, "password": password})
    client.cookies.clear()
    return res


async def _post_verify_mfa(client: AsyncClient, mfa_token: str, code: str):
    client.cookies.clear()
    res = await client.post(VERIFY_MFA_URL, json={"mfa_token": mfa_token, "code": code})
    client.cookies.clear()
    return res


async def _live_session_count(user_id: int) -> int:
    """Non-revoked DB session rows of ``user_id`` — what a successful login creates."""
    async with db_module.AsyncSessionLocal() as session:
        result = await session.execute(
            select(func.count())
            .select_from(models.UserSession)
            .where(
                models.UserSession.user_id == user_id,
                models.UserSession.revoked_at.is_(None),
            )
        )
        return result.scalar_one()


async def _login_history_count(user_id: int) -> int:
    async with db_module.AsyncSessionLocal() as session:
        result = await session.execute(
            select(func.count())
            .select_from(models.LoginHistory)
            .where(models.LoginHistory.user_id == user_id)
        )
        return result.scalar_one()


async def _auth_state(test_redis_client, user: dict) -> dict:
    """Everything a login attempt can create or change, read around the request.

    Read through ``test_redis_client`` (same fake server, NOT the app's client,
    so an injected outage or an OPEN breaker does not hide what is stored).
    """
    username = user["username"]
    return {
        "live_db_sessions": await _live_session_count(user["id"]),
        "login_history_rows": await _login_history_count(user["id"]),
        "session_keys": sorted(await test_redis_client.keys("session:*")),
        "login_attempts": await test_redis_client.get(f"login_attempts:{username}"),
        "account_lockout": await test_redis_client.get(f"account_lockout:{username}"),
        "mfa_attempts": await test_redis_client.get(f"mfa_attempts:{username}"),
    }


def _assert_no_tokens(res) -> None:
    """No token in a cookie, a Set-Cookie header, or the body."""
    for name in ("access_token", "refresh_token"):
        assert name not in res.cookies, res.headers
    for header in res.headers.get_list("set-cookie"):
        assert not header.startswith(("access_token=", "refresh_token=")), header
    for name in _TOKEN_NAMES:
        assert name not in res.text, res.text


def _assert_auth_state_unavailable(res) -> None:
    """The 503 of "lockout state could not be verified", and nothing else."""
    assert res.status_code == 503, res.text
    body = res.json()
    assert body == {
        "detail": AuthStateUnavailable.detail,
        "error_code": AUTH_STATE_ERROR_CODE,
    }, body
    assert res.headers.get("retry-after") == AUTH_STATE_RETRY_AFTER, res.headers
    _assert_no_tokens(res)


def _assert_locked_429(res) -> None:
    assert res.status_code == 429, res.text
    assert set(res.json()) == {"detail"}, res.text
    assert "khóa" in res.json()["detail"], res.text
    _assert_no_tokens(res)


def _password_for(user: dict, kind: str) -> str:
    return user["password"] if kind == "correct" else WRONG_PASSWORD


def _wrong_totp(secret: str) -> str:
    """A 6-digit code that is NOT valid anywhere near now (verify window is ±1 step)."""
    totp = pyotp.TOTP(secret)
    now = totp.timecode(datetime.now(timezone.utc))
    near = {totp.generate_otp(now + k) for k in range(-3, 4)}
    for candidate in ("000000", "111111", "222222", "333333", "444444", "555555",
                      "666666", "777777", "888888"):
        if candidate not in near:
            return candidate
    raise AssertionError("no wrong TOTP candidate available")


async def _preset_attempts(test_redis_client, username: str) -> None:
    await test_redis_client.set(f"login_attempts:{username}", PRESET_ATTEMPTS, ex=1800)


async def _lock(test_redis_client, username: str) -> None:
    await test_redis_client.set(f"account_lockout:{username}", "1", ex=LOCKOUT_KEY_TTL)


async def _lock_without_expiry(test_redis_client, username: str) -> None:
    key = f"account_lockout:{username}"
    await test_redis_client.set(key, "1")
    assert await test_redis_client.ttl(key) == -1


@contextmanager
def _lockout_expires_before_ttl_read(calls: list):
    """EXISTS still sees the lockout key; it expires right before TTL is read.

    Redis then really answers TTL=-2 ("no such key"). This is the race of a
    lockout that ends between the two reads of ``check_lockout``.
    """
    original_ttl = db_module.redis_client.ttl
    original_delete = db_module.redis_client.delete

    async def _ttl(*args, **kwargs):
        key = args[0] if args else None
        if isinstance(key, str) and key.startswith("account_lockout:"):
            await original_delete(key)
            answer = await original_ttl(*args, **kwargs)
            calls.append((key, answer))
            return answer
        return await original_ttl(*args, **kwargs)

    with patch.object(db_module.redis_client, "ttl", _ttl):
        yield calls


@contextmanager
def _lockout_log():
    """Record what ``app.security.account_lockout`` logs during the block."""
    recorder = _LogRecorder()
    with patch.object(lockout_module, "log", recorder):
        yield recorder


def _only_event(recorder, event: str):
    """``(level, kwargs)`` of the ONE record of ``event``; fails on 0 or 2+."""
    records = recorder.by_event().get(event, [])
    assert len(records) == 1, (event, recorder.events)
    return records[0]


@pytest.mark.asyncio
@pytest.mark.security
class TestLoginLockoutAnswered:
    """Controls: Redis ANSWERED. These pin the two sides the 503 must not widen into."""

    async def test_not_locked_correct_password_logs_in(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        user = regular_user_in_db

        res = await _post_login(client, user["username"], user["password"])

        assert res.status_code == 200, res.text
        assert "access_token" in res.cookies and "refresh_token" in res.cookies
        state = await _auth_state(test_redis_client, user)
        assert state["live_db_sessions"] == 1
        assert len(state["session_keys"]) == 1

    async def test_not_locked_wrong_password_is_401_and_counted(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        user = regular_user_in_db
        await _preset_attempts(test_redis_client, user["username"])

        res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert res.status_code == 401, res.text
        _assert_no_tokens(res)
        assert await test_redis_client.get(f"login_attempts:{user['username']}") == "3"

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    async def test_locked_is_429_with_real_ttl(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, password_kind,
    ):
        """A lockout Redis CONFIRMED ⇒ 429, ``Retry-After`` = the key's real TTL."""
        user = regular_user_in_db
        await _lock(test_redis_client, user["username"])
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        res = await _post_login(client, user["username"], _password_for(user, password_kind))

        _assert_locked_429(res)
        assert LOCKOUT_KEY_TTL - 60 < int(res.headers["retry-after"]) <= LOCKOUT_KEY_TTL, res.headers
        after = await _auth_state(test_redis_client, user)
        assert after == before, (before, after)


@pytest.mark.asyncio
@pytest.mark.security
class TestLoginLockoutStateUnavailable:
    """Redis did NOT answer the lockout EXISTS ⇒ 503, for any password, nothing created."""

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_exists_unreadable_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, exc_type, password_kind,
    ):
        """Breaker still CLOSED, only the lockout EXISTS fails.

        Before: 429 "account temporarily locked" for both passwords. A wrong
        password must not be recorded either: the request never reaches the
        credential check, so the preset counter stays exactly as it was.
        """
        user = regular_user_in_db
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", exc_type, calls):
            res = await _post_login(client, user["username"], _password_for(user, password_kind))

        assert calls, "the lockout EXISTS never reached the Redis client"
        assert redis_breaker_reset.current_state is CircuitBreakerState.CLOSED
        _assert_auth_state_unavailable(res)
        after = await _auth_state(test_redis_client, user)
        assert after == before, (before, after)
        assert after["login_attempts"] == PRESET_ATTEMPTS

    async def test_exists_unreadable_on_a_locked_account_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Even when the account IS locked in Redis: unverifiable ⇒ 503 (never 200)."""
        user = regular_user_in_db
        await _lock(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", RedisConnectionError, calls):
            res = await _post_login(client, user["username"], user["password"])

        assert calls
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before

    async def test_mfa_user_gets_no_mfa_token(
        self, client, mfa_login_user, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """MFA user, correct password: 503 comes BEFORE the mfa_token is minted."""
        user = mfa_login_user
        before = await _auth_state(test_redis_client, user)

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", RedisConnectionError, calls):
            res = await _post_login(client, user["username"], user["password"])

        assert calls
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before

    async def test_mfa_user_control_gets_mfa_token(
        self, client, mfa_login_user, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Control for the case above: with Redis answering, the same request mints one."""
        user = mfa_login_user

        res = await _post_login(client, user["username"], user["password"])

        assert res.status_code == 200, res.text
        assert res.json().get("mfa_required") is True
        assert res.json().get("mfa_token")

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    async def test_breaker_open_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, password_kind,
    ):
        """Breaker OPEN ⇒ the same 503 as a CLOSED-breaker outage: one outage, one answer."""
        user = regular_user_in_db
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)
        redis_breaker_reset.open()

        res = await _post_login(client, user["username"], _password_for(user, password_kind))

        assert redis_breaker_reset.current_state is CircuitBreakerState.OPEN
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before

    async def test_redis_down_is_never_429(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Control: every Redis command fails, account NOT locked, correct password.

        The one status this must never be is 429 — 429 is reserved for a
        lockout Redis confirmed.
        """
        user = regular_user_in_db
        before = await _auth_state(test_redis_client, user)

        with _redis_down() as calls:
            res = await _post_login(client, user["username"], user["password"])

        assert calls, "state 'down' was never exercised: no Redis call was made"
        assert res.status_code != 429, res.text
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before

    async def test_outage_is_logged_as_outage_without_traceback(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Control for the next test: a Redis outage has ITS event, no traceback, no key."""
        user = regular_user_in_db

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", RedisConnectionError, calls), \
                _lockout_log() as recorder:
            res = await _post_login(client, user["username"], user["password"])

        assert calls
        _assert_auth_state_unavailable(res)
        level, fields = _only_event(recorder, _EVENT_OUTAGE)
        assert level == "error"
        assert fields["step"] == "exists"
        assert not fields.get("exc_info"), fields
        assert _EVENT_UNEXPECTED not in recorder.by_event(), recorder.events
        # The real key (the label "auth.account_lockout" is fine: it names no account).
        assert f"account_lockout:{user['username']}" not in repr(recorder.events), recorder.events

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    @pytest.mark.parametrize(
        "exc_type", [RuntimeError, RedisResponseError], ids=["bug", "unexpected-reply"]
    )
    async def test_unexpected_error_is_503_with_its_own_log(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, exc_type, password_kind,
    ):
        """NOT an outage (a bug, an unexpected reply) ⇒ still the same 503, but
        logged as its OWN event WITH the traceback, never filed as "Redis down".
        """
        user = regular_user_in_db
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        calls = []
        with _redis_command_failing_on("exists", "account_lockout:", exc_type, calls), \
                _lockout_log() as recorder:
            res = await _post_login(client, user["username"], _password_for(user, password_kind))

        assert calls, "the lockout EXISTS never reached the Redis client"
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before
        level, fields = _only_event(recorder, _EVENT_UNEXPECTED)
        assert level == "error"
        assert fields.get("exc_info") is True, fields
        assert fields["step"] == "exists"
        assert fields["error_type"] == exc_type.__name__
        assert _EVENT_OUTAGE not in recorder.by_event(), recorder.events


@pytest.mark.asyncio
@pytest.mark.security
class TestLoginLockoutTtlUnverifiable:
    """EXISTS answered "locked", but no usable TTL came back ⇒ 503, never 429, never 200.

    Before (9028b26b): TTL unreadable ⇒ 429 with the full lockout duration as
    Retry-After (a duration nobody read); TTL -1 ⇒ "not locked" ⇒ 200 and
    tokens for an account Redis holds a lock for.
    """

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_ttl_unreadable_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, exc_type, password_kind,
    ):
        user = regular_user_in_db
        await _lock(test_redis_client, user["username"])
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        calls = []
        with _redis_command_failing_on("ttl", "account_lockout:", exc_type, calls), \
                _lockout_log() as recorder:
            res = await _post_login(client, user["username"], _password_for(user, password_kind))

        assert calls, "the lockout TTL never reached the Redis client"
        assert redis_breaker_reset.current_state is CircuitBreakerState.CLOSED
        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before
        level, fields = _only_event(recorder, _EVENT_OUTAGE)
        assert fields["step"] == "ttl"

    @pytest.mark.parametrize("password_kind", ["correct", "wrong"])
    async def test_key_without_expiry_is_503_and_alerts_without_the_key(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, password_kind,
    ):
        """TTL -1: a lock that never ends and that this service did not write.

        Refused (503) and alerted. The log names the account (``username``,
        like every event of the module), never the Redis key.
        """
        user = regular_user_in_db
        await _lock_without_expiry(test_redis_client, user["username"])
        await _preset_attempts(test_redis_client, user["username"])
        before = await _auth_state(test_redis_client, user)

        with _lockout_log() as recorder:
            res = await _post_login(client, user["username"], _password_for(user, password_kind))

        _assert_auth_state_unavailable(res)
        assert await _auth_state(test_redis_client, user) == before
        level, fields = _only_event(recorder, _EVENT_NO_EXPIRY)
        assert level == "error"
        assert fields == {"username": user["username"], "ttl": -1}, fields
        # The real key (the label "auth.account_lockout" is fine: it names no account).
        assert f"account_lockout:{user['username']}" not in repr(recorder.events), recorder.events


@pytest.mark.asyncio
@pytest.mark.security
class TestLoginLockoutExpiredBetweenReads:
    """EXISTS=1, then TTL=-2: Redis ANSWERED that the lockout is gone ⇒ not locked.

    OWNER-CONFIRMATION POINT: -2 is an answer ("no such key"), not an outage,
    so the login goes on like any unlocked one: correct 200, wrong 401 and
    counted. A 503 here would refuse a user whose lockout has just ended.
    """

    async def test_correct_password_logs_in(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        user = regular_user_in_db
        await _lock(test_redis_client, user["username"])

        calls = []
        with _lockout_expires_before_ttl_read(calls):
            res = await _post_login(client, user["username"], user["password"])

        assert calls == [(f"account_lockout:{user['username']}", -2)], calls
        assert res.status_code == 200, res.text
        assert "access_token" in res.cookies and "refresh_token" in res.cookies
        state = await _auth_state(test_redis_client, user)
        assert state["live_db_sessions"] == 1
        assert len(state["session_keys"]) == 1
        assert state["account_lockout"] is None

    async def test_wrong_password_is_401_and_counted(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        user = regular_user_in_db
        await _lock(test_redis_client, user["username"])
        await _preset_attempts(test_redis_client, user["username"])

        calls = []
        with _lockout_expires_before_ttl_read(calls):
            res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert calls == [(f"account_lockout:{user['username']}", -2)], calls
        assert res.status_code == 401, res.text
        _assert_no_tokens(res)
        state = await _auth_state(test_redis_client, user)
        assert state["login_attempts"] == str(int(PRESET_ATTEMPTS) + 1)
        assert state["live_db_sessions"] == 0
        assert state["session_keys"] == []
        assert state["account_lockout"] is None


@pytest.mark.asyncio
@pytest.mark.security
class TestAuthStateUnavailableSingleSource:
    """``AuthStateUnavailable`` is the ONE source of the 503's code, text and Retry-After."""

    async def test_contract_values(self):
        assert AuthStateUnavailable.status_code == 503
        assert AuthStateUnavailable.error_code == AUTH_STATE_ERROR_CODE
        assert str(AuthStateUnavailable.retry_after_seconds) == AUTH_STATE_RETRY_AFTER
        assert AuthStateUnavailable().headers == {"Retry-After": AUTH_STATE_RETRY_AFTER}
        assert issubclass(AccountLockoutStateUnavailable, AuthStateUnavailable)
        exc = AccountLockoutStateUnavailable()
        assert (exc.status_code, exc.error_code, exc.detail, exc.headers) == (
            503,
            AUTH_STATE_ERROR_CODE,
            AuthStateUnavailable.detail,
            {"Retry-After": AUTH_STATE_RETRY_AFTER},
        )

    async def test_endpoint_takes_everything_from_the_class(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, monkeypatch,
    ):
        """Change the class and the endpoint's 503 must follow.

        A router, a handler or a subclass that re-declares the code, the text or
        the header value answers with the SAME values as the class today, so
        only a changed class tells the copy apart from the source.
        """
        monkeypatch.setattr(AuthStateUnavailable, "error_code", "AUTH_STATE_SOURCE_PROBE")
        monkeypatch.setattr(AuthStateUnavailable, "detail", "single-source probe")
        monkeypatch.setattr(AuthStateUnavailable, "retry_after_seconds", 137)
        user = regular_user_in_db
        redis_breaker_reset.open()

        res = await _post_login(client, user["username"], user["password"])

        assert res.status_code == 503, res.text
        assert res.json() == {
            "detail": "single-source probe",
            "error_code": "AUTH_STATE_SOURCE_PROBE",
        }, res.text
        assert res.headers.get("retry-after") == "137", res.headers
        _assert_no_tokens(res)


@pytest.mark.asyncio
@pytest.mark.security
class TestLoginAttemptCounterUnreadable:
    """P5 on /auth/login: an unreadable counter is never written back as "1".

    Gói D D2 (sửa có chủ đích): đếm là MỘT script (``eval``) — không còn GET rồi SET — nên lỗi được tiêm vào script
    (``_redis_eval_failing_on``); và theo R107 lần sai KHÔNG ghi được nay là 503 (không phải 401). Bất biến của lớp
    này GIỮ NGUYÊN: bộ đếm không bị đặt lại, lần không ghi được không "mua thêm" lượt thử.
    """

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_counter_unreadable_is_not_reset(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client,
        redis_breaker_reset, exc_type,
    ):
        """Only the counting script fails ⇒ no token, count still 3, nothing locked.

        Before (pre-P5): ``safe_redis_get`` answered ``None`` ⇒ ``0 + 1`` ⇒ ``SET "1"``. The status (503 since R107)
        is D2-4's invariant, not this one's.
        """
        user = regular_user_in_db
        attempts_key = f"login_attempts:{user['username']}"
        await test_redis_client.set(attempts_key, "3", ex=1800)

        calls = []
        with _redis_eval_failing_on("login_attempts:", exc_type, calls):
            res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert calls, "the attempt-counter script never reached the Redis client"
        _assert_no_tokens(res)
        assert await test_redis_client.get(attempts_key) == "3"
        assert await test_redis_client.exists(f"account_lockout:{user['username']}") == 0

    async def test_unreadable_counter_does_not_buy_extra_attempts(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Endpoint effect: one short of the threshold + one unrecordable attempt (503, R107), then
        one more wrong password (Redis healthy) still locks; the correct password
        afterwards gets 429 and no tokens.
        """
        max_attempts = settings.ACCOUNT_LOCKOUT_MAX_ATTEMPTS
        assert max_attempts >= 3, "the scenario needs room below the threshold"
        user = regular_user_in_db
        attempts_key = f"login_attempts:{user['username']}"
        await test_redis_client.set(attempts_key, str(max_attempts - 1), ex=1800)

        calls = []
        with _redis_eval_failing_on("login_attempts:", RedisConnectionError, calls):
            first = await _post_login(client, user["username"], WRONG_PASSWORD)
        assert calls, "the attempt-counter script never reached the Redis client"
        assert first.status_code == 503, first.text

        second = await _post_login(client, user["username"], WRONG_PASSWORD)
        assert second.status_code == 401, second.text

        res = await _post_login(client, user["username"], user["password"])

        _assert_locked_429(res)
        assert await _live_session_count(user["id"]) == 0


# =============================================================================
# 7. /auth/verify-mfa — LAYER-3 ATTEMPT COUNTER
# =============================================================================
#
# /verify-mfa feeds a wrong code into ``record_failed_attempt`` (Layer 3, the
# same ``login_attempts:{username}`` counter as /login). It does not call
# ``check_lockout``: an unreadable Redis there is refused by the Layer-2
# reservation (503, existing behaviour, not changed here).

@pytest.mark.asyncio
@pytest.mark.security
class TestVerifyMfaAttemptCounter:

    async def test_wrong_code_is_counted_control(
        self, client, mfa_login_user, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Control: Redis healthy, wrong code ⇒ 401 and the Layer-3 counter goes 3 → 4."""
        user = mfa_login_user
        attempts_key = f"login_attempts:{user['username']}"
        await test_redis_client.set(attempts_key, "3", ex=1800)
        mfa_token = await mfa_token_nhu_login(username=user["username"], user_id=user["id"])

        res = await _post_verify_mfa(client, mfa_token, _wrong_totp(user["secret"]))

        assert res.status_code == 401, res.text
        _assert_no_tokens(res)
        assert await test_redis_client.get(attempts_key) == "4"

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_counter_unreadable_is_not_reset(
        self, client, mfa_login_user, clear_redis_keys, test_redis_client,
        redis_breaker_reset, exc_type,
    ):
        """Wrong code + unrecordable Layer-3 counter ⇒ 401, count still 3, nothing created.

        Gói D D2 (sửa có chủ đích): lỗi tiêm vào SCRIPT đếm (``eval``, khoá ở ``args[2]``) — đếm không còn đi qua GET.
        """
        user = mfa_login_user
        attempts_key = f"login_attempts:{user['username']}"
        await test_redis_client.set(attempts_key, "3", ex=1800)
        mfa_token = await mfa_token_nhu_login(username=user["username"], user_id=user["id"])

        calls = []
        with _redis_eval_failing_on("login_attempts:", exc_type, calls):
            res = await _post_verify_mfa(client, mfa_token, _wrong_totp(user["secret"]))

        assert calls, "the attempt-counter script never reached the Redis client"
        assert res.status_code == 401, res.text
        _assert_no_tokens(res)
        state = await _auth_state(test_redis_client, user)
        assert state["login_attempts"] == "3"
        assert state["account_lockout"] is None
        assert state["live_db_sessions"] == 0
        assert state["session_keys"] == []


# =============================================================================
# 8. STRICT REDIS READS
# =============================================================================

class _LogRecorder:
    """Stands in for a module's structlog ``log``: records every call, formats nothing."""

    def __init__(self):
        self.events = []

    def _level(level):  # noqa: N805 — class-body factory, deleted below
        def _record(self, event, *args, **kwargs):
            self.events.append((level, event, args, kwargs))
        return _record

    error = _level("error")
    warning = _level("warning")
    info = _level("info")
    debug = _level("debug")
    critical = _level("critical")
    exception = _level("exception")
    del _level

    def by_event(self) -> dict:
        """``{event: [(level, kwargs), ...]}``."""
        grouped = {}
        for level, event, _args, kwargs in self.events:
            grouped.setdefault(event, []).append((level, kwargs))
        return grouped


#: Gói D D5 — dòng lỗi máy chủ THẬT; ngoại lệ dựng bằng bộ đọc lỗi của redis-py (``DefaultParser.parse_error``).
_D5_OOM = "OOM command not allowed when used memory > 'maxmemory'."
_D5_READONLY = "READONLY You can't write against a read only replica."
_D5_MISCONF = "MISCONF Errors writing to the AOF file: No space left on device"
_D5_BUSY = "BUSY Redis is busy running a script. You can only call SCRIPT KILL or SHUTDOWN NOSAVE."
_D5_WRONGTYPE = "WRONGTYPE Operation against a key holding the wrong kind of value"


def _d5_loi_redis(dong_tra_ve: str):
    """Nhà máy ngoại lệ cho ``_redis_command_failing_on`` / ``_redis_eval_failing_on`` (chúng gọi ``exc_type(<chữ>)``):
    bỏ qua chữ, trả ngoại lệ redis-py THẬT dựng từ ``dong_tra_ve``."""
    from redis.connection import DefaultParser

    return lambda _chu: DefaultParser.parse_error(dong_tra_ve)


@pytest.mark.asyncio
@pytest.mark.security
class TestStrictRedisReads:
    """``redis_*_or_raise``: a value ONLY when Redis answered, otherwise one exception."""

    _KEY = "login_attempts:strict-read-probe-user"

    async def test_answered_absent_is_a_value_not_an_error(
        self, clear_redis_keys, redis_breaker_reset
    ):
        assert await db_module.redis_get_or_raise(self._KEY, "test.label") is None
        assert await db_module.redis_exists_or_raise(self._KEY, "test.label") is False
        assert await db_module.redis_ttl_or_raise(self._KEY, "test.label") == -2

    async def test_answered_present_is_returned(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        await test_redis_client.set(self._KEY, "42", ex=300)
        assert await db_module.redis_get_or_raise(self._KEY, "test.label") == "42"
        assert await db_module.redis_exists_or_raise(self._KEY, "test.label") is True
        assert 0 < await db_module.redis_ttl_or_raise(self._KEY, "test.label") <= 300

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    @pytest.mark.parametrize("command", ["get", "exists", "ttl"])
    async def test_client_error_raises_unavailable(
        self, clear_redis_keys, redis_breaker_reset, command, exc_type
    ):
        """Outage ⇒ ``RedisUnavailableError``, counted by the breaker, key never echoed."""
        helper = getattr(db_module, f"redis_{command}_or_raise")
        calls = []
        recorder = _LogRecorder()
        with _redis_command_failing_on(command, "login_attempts:", exc_type, calls), \
                patch.object(db_module, "log", recorder):
            with pytest.raises(db_module.RedisUnavailableError) as excinfo:
                await helper(self._KEY, "test.label")

        assert calls
        assert redis_breaker_reset.current_state is CircuitBreakerState.CLOSED
        assert redis_breaker_reset.fail_counter == 1, "the read did not go through the breaker"
        message = str(excinfo.value)
        assert "test.label" in message
        assert self._KEY not in message and "simulated" not in message
        assert recorder.events, "the outage was not logged"
        logged = repr(recorder.events)
        assert self._KEY not in logged and "simulated" not in logged, logged

    @pytest.mark.parametrize("command", ["get", "exists", "ttl"])
    async def test_breaker_open_raises_unavailable(
        self, clear_redis_keys, redis_breaker_reset, command
    ):
        helper = getattr(db_module, f"redis_{command}_or_raise")
        redis_breaker_reset.open()
        with pytest.raises(db_module.RedisUnavailableError):
            await helper(self._KEY, "test.label")

    @pytest.mark.parametrize(
        "dong", [_D5_OOM, _D5_READONLY, _D5_MISCONF, _D5_BUSY], ids=["oom", "readonly", "misconf", "busy"]
    )
    async def test_d5_15_operational_refusal_raises_unavailable(self, clear_redis_keys, redis_breaker_reset, dong):
        """D5-15 (B-D5c, R98) — Redis TỪ CHỐI vì lý do vận hành ở đọc nghiêm ⇒ ``RedisUnavailableError`` (cùng nhánh
        "không kiểm được" của mọi nơi gọi), không phải ``ResponseError`` lọt ra thành 500."""
        calls = []
        with _redis_command_failing_on("get", "login_attempts:", _d5_loi_redis(dong), calls):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_get_or_raise(self._KEY, "test.label")

        assert calls, "lệnh GET chưa tới Redis — ca không đo gì"

    async def test_d5_15b_command_error_is_not_unavailable(self, clear_redis_keys, redis_breaker_reset):
        """D5-15b (B-D5b, đối chứng) — lỗi LỆNH (``WRONGTYPE``) ở đọc nghiêm KHÔNG bị đổi thành ``RedisUnavailableError``:
        nổi lên NGUYÊN lớp ``ResponseError`` (500), không thành câu "thử lại sau" của 503."""
        calls = []
        with _redis_command_failing_on("get", "login_attempts:", _d5_loi_redis(_D5_WRONGTYPE), calls):
            with pytest.raises(RedisResponseError) as excinfo:
                await db_module.redis_get_or_raise(self._KEY, "test.label")

        assert calls, "lệnh GET chưa tới Redis — ca không đo gì"
        assert type(excinfo.value) is RedisResponseError, type(excinfo.value)




# =============================================================================
# 9. REFRESH — "REDIS DID NOT ANSWER" IS A 503, NEVER A VERDICT ON THE TOKEN
# =============================================================================
#
# Three Redis reads decide whether ``POST /auth/refresh`` may rotate a token:
# ``blacklist:{jti}`` (EXISTS, STEP 2, before the DB is even read),
# ``user_blacklist:{user_id}`` (EXISTS) and ``session:{jti}`` (GET). All three
# go through the strict helpers of ``app/database.py``. When Redis does not answer
# (ConnectionError / TimeoutError while the breaker is CLOSED, or an OPEN
# breaker) the endpoint raises ``RefreshStateUnavailable`` BEFORE any write,
# and the global handler answers the SAME 503 as ``/login``'s (section 6):
# code, text and ``Retry-After`` all come from ``AuthStateUnavailable``:
#   * nothing is counted in ``refresh_fail:{username}`` and
#     ``invalidate_all_sessions`` never runs, however often it repeats;
#   * the jti is not blacklisted, ``session:{jti}`` is untouched, the DB session
#     row is untouched and no cookie is set;
#   * the SAME token rotates once Redis answers again.
# The frontend classifies exactly this pair as ``safe-retryable`` (the only 5xx
# it retries) BECAUSE of "before any write", so that property is pinned here
# from the outside: a Redis write recorder, the auth keys' values and TTLs, the
# DB rows and ``Set-Cookie``. The 503s raised AFTER the rotation started (Redis
# rotate / DB commit failure) must keep a DIFFERENT code, or the frontend would
# retry a token the server may already have rotated.
#
# An ANSWERED blacklist / mismatch keeps the old contract: 401, counted, and at
# ``REFRESH_MAX_FAILURES`` ``invalidate_all_sessions`` runs once. An ANSWERED
# miss does too, but since gói D D3 (R114) only for a jti no DB row of the user
# carries (rotated away / forged); a miss on a LIVE row's jti rotates.
#
# Uses the module-level helpers of this file (breaker reset, Redis failure
# injection, the 503 assertion) — one copy each.

import jwt  # noqa: E402

from app.utils.exceptions import RefreshStateUnavailable  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.security
class TestRefreshRedisStateUnavailable:
    """``POST /auth/refresh`` must tell "Redis did not answer" from "token is bad"."""

    REFRESH_URL = "/api/auth/refresh"
    LOGIN_URL = "/api/auth/login"
    LOGOUT_URL = "/api/auth/logout"
    # The wire contract with the frontend (``safe-retry.ts`` retries exactly
    # this pair) is pinned by the module literals ``AUTH_STATE_ERROR_CODE`` /
    # ``AUTH_STATE_RETRY_AFTER``, shared with the ``/login`` tests.
    AUTH_KEY_PATTERNS = ("session:*", "blacklist:*", "refresh_fail:*", "user_blacklist:*")
    # Every client command that can change a key, plus ``pipeline`` (the rotation
    # and its compensation are both pipelines).
    WRITE_COMMANDS = ("set", "setex", "delete", "expire", "incr", "getdel", "eval")
    ALL_COMMANDS = (
        "get", "exists", "set", "setex", "delete", "ttl", "incr", "expire", "getdel", "eval",
    )

    # --- fixtures & helpers (local to this class) ---------------------------------

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def logged_in(self, client, regular_user_in_db, clear_redis_keys, breaker):
        """Log in with Redis healthy; return the user plus both tokens."""
        user = regular_user_in_db
        client.cookies.clear()
        res = await client.post(
            self.LOGIN_URL, data={"username": user["username"], "password": user["password"]}
        )
        client.cookies.clear()
        assert res.status_code == 200, res.text
        access, refresh = res.cookies.get("access_token"), res.cookies.get("refresh_token")
        assert access and refresh, "login did not set both auth cookies"
        return {"user": user, "access": access, "refresh": refresh, "jti": self._jti(refresh)}

    async def _refresh(self, client, refresh: str):
        client.cookies.clear()
        res = await client.post(self.REFRESH_URL, headers={"Cookie": f"refresh_token={refresh}"})
        client.cookies.clear()
        return res

    @staticmethod
    def _jti(refresh: str) -> str:
        payload = jwt.decode(refresh, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        assert payload.get("type") == "refresh"
        return payload["jti"]

    @staticmethod
    async def _session_rows(user_id: int) -> list:
        """Every DB session row of the user, as comparable tuples."""
        async with db_module.AsyncSessionLocal() as session:
            result = await session.execute(
                select(models.UserSession)
                .where(models.UserSession.user_id == user_id)
                .order_by(models.UserSession.id)
            )
            return [
                (row.id, row.refresh_jti, row.revoked_at, row.last_activity_at)
                for row in result.scalars()
            ]

    async def _auth_keys(self, redis) -> dict:
        """``{key: (value, ttl)}`` for every auth key, read through the test client."""
        snapshot = {}
        for pattern in self.AUTH_KEY_PATTERNS:
            async for key in redis.scan_iter(match=pattern):
                snapshot[key] = (await redis.get(key), await redis.ttl(key))
        return snapshot

    @staticmethod
    def _assert_auth_keys_unchanged(before: dict, after: dict) -> None:
        assert sorted(after) == sorted(before), (before, after)
        for key, (value, ttl) in before.items():
            after_value, after_ttl = after[key]
            assert after_value == value, (key, value, after_value)
            assert ttl - 5 <= after_ttl <= ttl, (key, ttl, after_ttl)

    @contextmanager
    def _redis_all_down(self, exc_type=RedisConnectionError):
        calls = []

        async def _down(*args, **kwargs):
            calls.append(args[0] if args else None)
            raise exc_type("simulated Redis outage")

        with ExitStack() as stack:
            for name in self.ALL_COMMANDS:
                stack.enter_context(patch.object(db_module.redis_client, name, _down))
            yield calls

    @contextmanager
    def _record_redis_writes(self):
        """Record every write command and every pipeline the app issues."""
        client = db_module.redis_client
        writes = []
        with ExitStack() as stack:
            for name in self.WRITE_COMMANDS:
                original = getattr(client, name)

                async def _recording(*args, _cmd=name, _orig=original, **kwargs):
                    writes.append((_cmd, args[0] if args else None))
                    return await _orig(*args, **kwargs)

                stack.enter_context(patch.object(client, name, _recording))

            original_pipeline = client.pipeline

            def _pipeline(*args, **kwargs):
                writes.append(("pipeline", None))
                return original_pipeline(*args, **kwargs)

            stack.enter_context(patch.object(client, "pipeline", _pipeline))
            yield writes

    @staticmethod
    @contextmanager
    def _spy_revocations():
        """Record every ``invalidate_all_sessions`` call, then run the real one."""
        original = user_service.invalidate_all_sessions
        calls = []

        async def _spy(*args, **kwargs):
            calls.append(args)
            return await original(*args, **kwargs)

        with patch.object(user_service, "invalidate_all_sessions", _spy):
            yield calls

    @staticmethod
    def _assert_state_unavailable(res) -> None:
        """Exactly ``/login``'s 503 (section 6), and not a single cookie set."""
        _assert_auth_state_unavailable(res)
        assert res.headers.get_list("set-cookie") == [], res.headers.get_list("set-cookie")

    async def _assert_rotates(self, client, refresh: str, user_id: int) -> None:
        """The SAME token rotates: 200, a new refresh cookie, the DB row follows it."""
        res = await self._refresh(client, refresh)
        assert res.status_code == 200, res.text
        new_refresh = res.cookies.get("refresh_token")
        assert new_refresh and new_refresh != refresh
        new_jti = self._jti(new_refresh)
        assert [row[1] for row in await self._session_rows(user_id)] == [new_jti]

    # --- controls: Redis ANSWERED ------------------------------------------------

    async def test_valid_token_rotates(self, client, logged_in, test_redis_client):
        """Redis healthy + valid token ⇒ 200 rotation; the old jti is retired."""
        jti = logged_in["jti"]

        await self._assert_rotates(client, logged_in["refresh"], logged_in["user"]["id"])

        assert await test_redis_client.exists(f"session:{jti}") == 0
        assert await test_redis_client.get(f"blacklist:{jti}") == "rotated"
        username = logged_in["user"]["username"]
        assert await test_redis_client.exists(f"refresh_fail:{username}") == 0

    async def test_answered_user_blacklist_is_401_and_counted(
        self, client, logged_in, test_redis_client
    ):
        """Redis ANSWERED "user blacklisted" ⇒ 401 INVALID_TOKEN + counted, as before."""
        user = logged_in["user"]
        await test_redis_client.set(
            f"user_blacklist:{user['id']}", "sessions_invalidated", ex=3600
        )

        res = await self._refresh(client, logged_in["refresh"])

        assert res.status_code == 401, res.text
        assert res.json().get("error_code") == "INVALID_TOKEN", res.text
        assert "refresh_token" not in res.cookies
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") == "1"

    async def _rotate_then_lose_blacklist(self, client, logged_in, test_redis_client) -> None:
        """Rotate the token once, then drop ``blacklist:{old}`` as an eviction would.

        Gói D D3 (owner Q-D9 / R114, 03-12): an ANSWERED miss on the jti of a
        LIVE DB row is no longer reuse (the row decides — D3-1 in
        ``test_session_revocation.py``). The reuse signal left is a miss on a
        jti NO row carries: after a rotation ``session:{old}`` is gone and the
        row carries the new jti; with ``blacklist:{old}`` gone too, only that
        DB lookup BY JTI still tells the replay apart.
        """
        jti = logged_in["jti"]
        rotated = await self._refresh(client, logged_in["refresh"])
        assert rotated.status_code == 200, rotated.text
        assert await test_redis_client.exists(f"session:{jti}") == 0
        assert await test_redis_client.delete(f"blacklist:{jti}") == 1

    @pytest.mark.parametrize("answer", ["miss", "mismatch"])
    async def test_answered_session_miss_or_mismatch_is_reuse_and_counted(
        self, client, logged_in, test_redis_client, answer
    ):
        """Redis ANSWERED "no such session" for a jti no DB row carries (rotated away, D3) /
        "another user's" ⇒ 401 + reuse + counted."""
        user, jti = logged_in["user"], logged_in["jti"]
        if answer == "miss":
            await self._rotate_then_lose_blacklist(client, logged_in, test_redis_client)
        else:
            await test_redis_client.set(f"session:{jti}", str(user["id"] + 1000), ex=3600)

        res = await self._refresh(client, logged_in["refresh"])

        assert res.status_code == 401, res.text
        assert res.json().get("error_code") == "INVALID_TOKEN", res.text
        assert "refresh_token" not in res.cookies
        assert await test_redis_client.get(f"blacklist:{jti}") == "reuse_attempt"
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") == "1"

    async def test_answered_misses_revoke_exactly_once_at_threshold(
        self, client, logged_in, test_redis_client
    ):
        """``REFRESH_MAX_FAILURES`` ANSWERED misses ⇒ ``invalidate_all_sessions`` once.

        Also proves the spy used by the outage tests below CAN see the call.
        Gói D D3: rebuilt on a rotated-away jti (``_rotate_then_lose_blacklist``)
        — a miss on a LIVE row's jti now rotates (200), never counts.
        """
        await self._rotate_then_lose_blacklist(client, logged_in, test_redis_client)

        with self._spy_revocations() as revoked:
            statuses = [
                (await self._refresh(client, logged_in["refresh"])).status_code
                for _ in range(settings.REFRESH_MAX_FAILURES)
            ]

        assert statuses == [401] * settings.REFRESH_MAX_FAILURES, statuses
        assert len(revoked) == 1, revoked

    # --- Redis did NOT answer ------------------------------------------------------

    async def _assert_outage_is_state_unavailable(
        self, client, logged_in, test_redis_client, failing
    ) -> None:
        """Run ``REFRESH_MAX_FAILURES + 1`` refreshes under ``failing`` and pin the contract."""
        user, refresh, jti = logged_in["user"], logged_in["refresh"], logged_in["jti"]
        attempts = settings.REFRESH_MAX_FAILURES + 1
        rows_before = await self._session_rows(user["id"])
        keys_before = await self._auth_keys(test_redis_client)
        assert rows_before and keys_before.get(f"session:{jti}"), "precondition: live session"

        failed = []
        with self._spy_revocations() as revoked, self._record_redis_writes() as writes:
            with failing(failed):
                responses = [await self._refresh(client, refresh) for _ in range(attempts)]

        # Headline invariant first, so a red run names the real damage.
        statuses = [res.status_code for res in responses]
        assert revoked == [], (
            f"invalidate_all_sessions ran {len(revoked)}x; statuses={statuses}"
        )
        for res in responses:
            self._assert_state_unavailable(res)
        assert len(failed) == attempts, failed  # every refresh met the outage
        # Nothing written: no counter, no reuse blacklist, no rotation pipeline.
        assert writes == [], writes
        self._assert_auth_keys_unchanged(keys_before, await self._auth_keys(test_redis_client))
        assert await self._session_rows(user["id"]) == rows_before

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_session_unreadable_is_503_never_scored_then_rotates(
        self, client, logged_in, test_redis_client, breaker, exc_type
    ):
        """``session:{jti}`` GET gets no answer, more times than the abuse threshold."""
        await self._assert_outage_is_state_unavailable(
            client, logged_in, test_redis_client,
            lambda failed: _redis_command_failing_on("get", "session:", exc_type, failed),
        )
        # Each failing read sits between answered ones, and an answer resets a
        # CLOSED breaker: this partial outage never opens it, so every refresh
        # above met the ConnectionError/TimeoutError path, not the OPEN one.
        assert breaker.current_state is CircuitBreakerState.CLOSED

        await self._assert_rotates(client, logged_in["refresh"], logged_in["user"]["id"])

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_user_blacklist_unreadable_is_503_never_scored_then_rotates(
        self, client, logged_in, test_redis_client, breaker, exc_type
    ):
        """``user_blacklist:{id}`` EXISTS gets no answer, more times than the threshold."""
        await self._assert_outage_is_state_unavailable(
            client, logged_in, test_redis_client,
            lambda failed: _redis_command_failing_on("exists", "user_blacklist:", exc_type, failed),
        )
        assert breaker.current_state is CircuitBreakerState.CLOSED

        await self._assert_rotates(client, logged_in["refresh"], logged_in["user"]["id"])

    STEP3_REFUSED_EVENT = "Refresh refused: user blacklist check failed"

    @pytest.mark.parametrize(
        "exc_type", [RedisResponseError, TypeError], ids=["response_error", "type_error"]
    )
    async def test_user_blacklist_other_error_is_500_fail_closed(
        self, client, logged_in, test_redis_client, breaker, exc_type
    ):
        """STEP 3 like STEP 2: not "Redis did not answer" ⇒ a plain 500, never counted.

        Before, ``except Exception`` answered it with the counted 401: an ACL
        ``NOPERM`` on ``user_blacklist:`` scored every refresh as token abuse
        and, at the threshold, ran ``invalidate_all_sessions``.
        """
        user = logged_in["user"]
        attempts = settings.REFRESH_MAX_FAILURES + 1
        rows_before = await self._session_rows(user["id"])
        keys_before = await self._auth_keys(test_redis_client)

        failed = []
        with ExitStack() as stack:
            revoked = stack.enter_context(self._spy_revocations())
            writes = stack.enter_context(self._record_redis_writes())
            stack.enter_context(
                _redis_command_failing_on("exists", "user_blacklist:", exc_type, failed)
            )
            responses = [
                await self._refresh(client, logged_in["refresh"]) for _ in range(attempts)
            ]

        statuses = [res.status_code for res in responses]
        assert revoked == [], f"invalidate_all_sessions ran; statuses={statuses}"
        for res in responses:
            self._assert_fail_closed_500(res)
        assert len(failed) == attempts, failed
        assert writes == [], writes
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") is None
        self._assert_auth_keys_unchanged(keys_before, await self._auth_keys(test_redis_client))
        assert await self._session_rows(user["id"]) == rows_before
        assert breaker.current_state is CircuitBreakerState.CLOSED

        await self._assert_rotates(client, logged_in["refresh"], user["id"])

    @pytest.mark.parametrize("fault", ["response_error", "type_error"])
    async def test_step3_error_log_carries_no_jti_key_or_message(
        self, client, logged_in, test_redis_client, breaker, caplog, fault
    ):
        """STEP 3's refusal logs event/action, user_id and the exception CLASS.

        Never the JTI, the Redis key or the exception message.
        The injected message is a canary (the old arm logged ``error=str(e)``);
        the key and the jti must not ride on the refusal event either.
        Asserting the event first proves the capture sees these logs at all.
        """
        user = logged_in["user"]
        key = f"user_blacklist:{user['id']}"
        message = f"CANARYMSG{uuid.uuid4().hex}"
        exc_type = {"response_error": RedisResponseError, "type_error": TypeError}[fault]
        original = db_module.redis_client.exists
        hits = []

        async def _exists(*args, **kwargs):
            if args and args[0] == key:
                hits.append(key)
                raise exc_type(message)
            return await original(*args, **kwargs)

        caplog.set_level(logging.DEBUG)
        with patch.object(db_module.redis_client, "exists", _exists):
            res = await self._refresh(client, logged_in["refresh"])

        self._assert_fail_closed_500(res)
        assert hits == [key], hits
        lines = [record.getMessage() for record in caplog.records]
        refused = [line for line in lines if self.STEP3_REFUSED_EVENT in line]
        assert refused, lines
        assert all(exc_type.__name__ in line for line in refused), refused
        for line in refused:
            assert key not in line, line
            assert logged_in["jti"] not in line, line
        for text in lines + [caplog.text]:
            assert message[:9] not in text, text

    async def test_blacklisted_user_unreadable_is_503_then_401_once_answered(
        self, client, logged_in, test_redis_client
    ):
        """User REALLY blacklisted but EXISTS unanswered ⇒ 503 (never 200); answered ⇒ 401."""
        user = logged_in["user"]
        await test_redis_client.set(
            f"user_blacklist:{user['id']}", "sessions_invalidated", ex=3600
        )

        failed = []
        with _redis_command_failing_on("exists", "user_blacklist:", RedisConnectionError, failed):
            res = await self._refresh(client, logged_in["refresh"])

        assert failed, "the user-blacklist EXISTS never reached the Redis client"
        self._assert_state_unavailable(res)
        assert await test_redis_client.exists(f"refresh_fail:{user['username']}") == 0

        after = await self._refresh(client, logged_in["refresh"])
        assert after.status_code == 401, after.text
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") == "1"

    async def test_breaker_open_is_503_never_scored_then_rotates(
        self, client, logged_in, test_redis_client, breaker
    ):
        """Breaker OPEN ⇒ 503 (was 401 ⇒ client logout); the same token rotates after."""
        user = logged_in["user"]
        rows_before = await self._session_rows(user["id"])
        keys_before = await self._auth_keys(test_redis_client)

        breaker.open()
        with self._spy_revocations() as revoked, self._record_redis_writes() as writes:
            responses = [
                await self._refresh(client, logged_in["refresh"])
                for _ in range(settings.REFRESH_MAX_FAILURES + 1)
            ]
        assert breaker.current_state is CircuitBreakerState.OPEN

        assert revoked == []
        for res in responses:
            self._assert_state_unavailable(res)
        assert writes == [], writes
        _reset_redis_breaker(breaker)
        self._assert_auth_keys_unchanged(keys_before, await self._auth_keys(test_redis_client))
        assert await self._session_rows(user["id"]) == rows_before

        await self._assert_rotates(client, logged_in["refresh"], user["id"])

    # --- STEP 2: the jti blacklist read, the FIRST of the three -----------------
    #
    # ``blacklist:{jti}`` is read before the DB is touched. Logout, session
    # revocation, re-login on the same device, the session cap and a detected
    # reuse all write it; when such a revocation could not delete
    # ``session:{jti}`` nor revoke the DB row, this key is the ONLY record that
    # the token is dead (``_seed_revoked_but_live``). The lenient read answered
    # an outage with "not blacklisted" and that dead token rotated. Now:
    #   * no answer (ConnectionError / TimeoutError / OPEN breaker) ⇒ the 503,
    #     decided AT STEP 2, before any write and before the DB is read;
    #   * any other error (a Redis ``ResponseError``, a bug) ⇒ a plain 500:
    #     never the retryable 503 pair, never a fall-through;
    #   * an ANSWERED "blacklisted" ⇒ 401, counted, as before;
    # and none of it logs the jti, the key or the exception message.

    STEP2_DEFERRED_EVENT = "Refresh deferred: jti blacklist unreadable"
    STEP2_REFUSED_EVENT = "Refresh refused: jti blacklist check failed"
    STEP2_BLACKLISTED_EVENT = "Refresh token is blacklisted"

    @staticmethod
    @contextmanager
    def _spy_user_lookups():
        """Record every ``get_user_for_refresh`` call: the first DB read after STEP 2."""
        original = user_service.get_user_for_refresh
        calls = []

        async def _spy(*args, **kwargs):
            calls.append(args)
            return await original(*args, **kwargs)

        with patch.object(user_service, "get_user_for_refresh", _spy):
            yield calls

    @staticmethod
    @contextmanager
    def _step2_exists_trips_breaker(breaker, seen: list):
        """STEP 2's EXISTS fails as the ``fail_max``-th consecutive failure.

        The counter is raised to ``fail_max - 1`` INSIDE the call, standing in
        for concurrent failures of other requests: the answered ``refresh_fail``
        GET just before STEP 2 resets a CLOSED breaker's counter, so setting it
        ahead of the request would not survive to STEP 2. Records the breaker
        (state, counter) at the moment STEP 2 fails.
        """
        original = db_module.redis_client.exists

        async def _exists(*args, **kwargs):
            key = args[0] if args else None
            if isinstance(key, str) and key.startswith("blacklist:"):
                storage = breaker._state_storage
                while breaker.fail_counter < breaker.fail_max - 1:
                    storage.increment_counter()
                seen.append((breaker.current_state, breaker.fail_counter))
                raise RedisConnectionError("simulated Redis outage")
            return await original(*args, **kwargs)

        with patch.object(db_module.redis_client, "exists", _exists):
            yield seen

    @staticmethod
    @contextmanager
    def _fail_exists_with(exact_key: str, exc: BaseException, hits: list):
        """EXISTS of exactly ``exact_key`` raises ``exc``; every other key is real."""
        original = db_module.redis_client.exists

        async def _exists(*args, **kwargs):
            if args and args[0] == exact_key:
                hits.append("exists:blacklist")
                raise exc
            return await original(*args, **kwargs)

        with patch.object(db_module.redis_client, "exists", _exists):
            yield hits

    async def _seed_revoked_but_live(self, test_redis_client, logged_in) -> None:
        """What a revocation leaves when its session DELETE and its DB write failed.

        ``blacklist:{jti}`` set, ``session:{jti}`` still there, DB row live:
        only STEP 2 can tell that the token is dead.
        """
        jti = logged_in["jti"]
        await test_redis_client.set(f"blacklist:{jti}", "revoked", ex=3600)
        assert await test_redis_client.exists(f"session:{jti}") == 1
        rows = await self._session_rows(logged_in["user"]["id"])
        assert [(row[1], row[2]) for row in rows] == [(jti, None)], rows

    @staticmethod
    def _assert_fail_closed_500(res) -> None:
        """A plain 500: NOT the retryable 503 pair, no Retry-After, no cookie, no token."""
        assert res.status_code == 500, res.text
        assert res.json() == {
            "detail": "An unexpected error occurred",
            "error_code": "HTTP_500",
        }, res.text
        assert "retry-after" not in res.headers, dict(res.headers)
        assert res.headers.get_list("set-cookie") == [], res.headers.get_list("set-cookie")
        _assert_no_tokens(res)

    @pytest.mark.parametrize("token", ["live", "revoked_session_left"])
    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_jti_blacklist_unreadable_is_503_never_scored(
        self, client, logged_in, test_redis_client, breaker, exc_type, token
    ):
        """``blacklist:{jti}`` EXISTS gets no answer ⇒ the 503, never a rotation.

        ``revoked_session_left`` is the fail-open this pins: the lenient read
        fell through, STEP 4 found the session and the revoked token rotated
        into a usable pair. Once Redis answers, the SAME token is judged on the
        facts: a live one rotates, a revoked one is a counted 401.
        """
        user = logged_in["user"]
        if token == "revoked_session_left":
            await self._seed_revoked_but_live(test_redis_client, logged_in)

        with self._spy_user_lookups() as looked_up:
            await self._assert_outage_is_state_unavailable(
                client, logged_in, test_redis_client,
                lambda failed: _redis_command_failing_on("exists", "blacklist:", exc_type, failed),
            )
        assert looked_up == [], "STEP 2 must refuse before the DB is read"
        # Each failing read sits between answered ones and an answer resets a
        # CLOSED breaker: every refresh above met the ConnectionError /
        # TimeoutError path, never the OPEN one.
        assert breaker.current_state is CircuitBreakerState.CLOSED

        if token == "live":
            await self._assert_rotates(client, logged_in["refresh"], user["id"])
        else:
            after = await self._refresh(client, logged_in["refresh"])
            assert after.status_code == 401, after.text
            assert after.json().get("error_code") == "INVALID_TOKEN", after.text
            assert await test_redis_client.get(f"refresh_fail:{user['username']}") == "1"

    @pytest.mark.parametrize("how", ["forced_open", "tripped_by_step2"])
    async def test_jti_blacklist_breaker_open_is_503_decided_at_step2(
        self, client, logged_in, test_redis_client, breaker, how
    ):
        """OPEN breaker at STEP 2 ⇒ the 503, decided there, before the DB is read.

        * ``forced_open``: ``breaker.open()`` before the request, so the
          breaker is OPEN (counter 0) before and after. Since gói D D2 the
          ``refresh_fail`` read ahead of STEP 2 is strict too, so it is the
          one that refuses (same 503, still before the DB is read); before
          D2 it swallowed ``CircuitBreakerError`` and STEP 2 decided.
        * ``tripped_by_step2``: CLOSED with ``fail_max - 1`` failures when
          STEP 2's EXISTS fails; that failure opens it (CLOSED before, OPEN
          after) — the request that trips the breaker.

        The lenient read also ended in a 503 here, but only because STEP 3
        happened to be strict: the user row had already been read and locked.
        """
        user = logged_in["user"]
        await self._seed_revoked_but_live(test_redis_client, logged_in)
        rows_before = await self._session_rows(user["id"])
        keys_before = await self._auth_keys(test_redis_client)
        seen = []

        with ExitStack() as stack:
            if how == "forced_open":
                breaker.open()
                seen.append((breaker.current_state, breaker.fail_counter))
            else:
                assert breaker.current_state is CircuitBreakerState.CLOSED
                stack.enter_context(self._step2_exists_trips_breaker(breaker, seen))
            revoked = stack.enter_context(self._spy_revocations())
            writes = stack.enter_context(self._record_redis_writes())
            looked_up = stack.enter_context(self._spy_user_lookups())
            res = await self._refresh(client, logged_in["refresh"])
        state_after = breaker.current_state
        _reset_redis_breaker(breaker)

        if how == "forced_open":
            assert seen == [(CircuitBreakerState.OPEN, 0)], seen
        else:
            assert seen == [(CircuitBreakerState.CLOSED, breaker.fail_max - 1)], seen
        assert state_after is CircuitBreakerState.OPEN, state_after
        self._assert_state_unavailable(res)
        assert looked_up == [], "an OPEN breaker must be decided AT STEP 2"
        assert revoked == [] and writes == [], (revoked, writes)
        self._assert_auth_keys_unchanged(keys_before, await self._auth_keys(test_redis_client))
        assert await self._session_rows(user["id"]) == rows_before

    @pytest.mark.parametrize(
        "exc_type", [RedisResponseError, TypeError], ids=["response_error", "type_error"]
    )
    async def test_jti_blacklist_other_error_is_500_fail_closed(
        self, client, logged_in, test_redis_client, breaker, exc_type
    ):
        """Not "Redis did not answer" ⇒ a plain 500: never the 503, never a fall-through.

        A ``ResponseError`` is Redis ANSWERING with an error (WRONGTYPE,
        NOPERM, OOM …) and a ``TypeError`` is a bug. Neither says that retrying
        is safe and may work, so neither gets the retryable pair; neither lets
        the token through (the lenient read logged both and rotated it).
        """
        user = logged_in["user"]
        await self._seed_revoked_but_live(test_redis_client, logged_in)
        attempts = settings.REFRESH_MAX_FAILURES + 1
        rows_before = await self._session_rows(user["id"])
        keys_before = await self._auth_keys(test_redis_client)

        failed = []
        with ExitStack() as stack:
            revoked = stack.enter_context(self._spy_revocations())
            writes = stack.enter_context(self._record_redis_writes())
            looked_up = stack.enter_context(self._spy_user_lookups())
            stack.enter_context(
                _redis_command_failing_on("exists", "blacklist:", exc_type, failed)
            )
            responses = [
                await self._refresh(client, logged_in["refresh"]) for _ in range(attempts)
            ]

        statuses = [res.status_code for res in responses]
        assert revoked == [], f"invalidate_all_sessions ran; statuses={statuses}"
        for res in responses:
            self._assert_fail_closed_500(res)
        assert len(failed) == attempts, failed
        assert looked_up == [], "STEP 2 must refuse before the DB is read"
        assert writes == [], writes
        self._assert_auth_keys_unchanged(keys_before, await self._auth_keys(test_redis_client))
        assert await self._session_rows(user["id"]) == rows_before
        assert breaker.current_state is CircuitBreakerState.CLOSED

        after = await self._refresh(client, logged_in["refresh"])
        assert after.status_code == 401, after.text

    async def test_answered_jti_blacklist_is_401_and_counted(
        self, client, logged_in, test_redis_client
    ):
        """Redis ANSWERED "blacklisted" ⇒ 401 INVALID_TOKEN + counted, as before.

        ``session:{jti}`` and the DB row are still live, so STEP 2 is the only
        check that can refuse this token.
        """
        user, jti = logged_in["user"], logged_in["jti"]
        await self._seed_revoked_but_live(test_redis_client, logged_in)
        rows_before = await self._session_rows(user["id"])

        with self._record_redis_writes() as writes, self._spy_user_lookups() as looked_up:
            res = await self._refresh(client, logged_in["refresh"])

        assert res.status_code == 401, res.text
        assert res.json().get("error_code") == "INVALID_TOKEN", res.text
        assert "refresh_token" not in res.cookies and "access_token" not in res.cookies
        assert looked_up == [], looked_up
        # Gói D D2 (sửa có chủ đích): lượt đếm duy nhất là MỘT script nguyên tử (trước: một ``SET`` sau ``GET``).
        assert writes == [("eval", db_module._LUA_DEM_LAN_SAI)], writes
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") == "1"
        assert await test_redis_client.get(f"blacklist:{jti}") == "revoked"
        assert await test_redis_client.exists(f"session:{jti}") == 1
        assert await self._session_rows(user["id"]) == rows_before

    @pytest.mark.parametrize(
        "fault",
        [
            "connection",
            "timeout",
            "breaker_open",
            "response_error",
            "type_error",
            "answered_blacklisted",
        ],
    )
    async def test_step2_logs_carry_no_jti_key_or_message(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, breaker,
        caplog, fault,
    ):
        """STEP 2 logs a label and the exception class: never the jti, the key, the message.

        Read from the RENDERED records (structlog → stdlib → ``caplog``, the
        path production logs take). The jti is a canary signed into a real
        refresh token, so a truncated jti (``jti[:8]``) is caught too; the
        injected exception message is a second canary (the lenient read logged
        ``error=str(e)`` plus a traceback). Asserting the expected event first
        proves the capture sees these logs at all.
        """
        user = regular_user_in_db
        jti = f"CANARYJTI{uuid.uuid4().hex}"
        message = f"CANARYMSG{uuid.uuid4().hex}"
        refresh = jwt.encode(
            {
                "sub": user["username"],
                "jti": jti,
                "type": "refresh",
                "exp": datetime.now(timezone.utc) + timedelta(hours=1),
            },
            settings.JWT_SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        exc_types = {
            "connection": RedisConnectionError,
            "timeout": RedisTimeoutError,
            "response_error": RedisResponseError,
            "type_error": TypeError,
        }
        # Gói D D2 (sửa có chủ đích, B-D2e): breaker MỞ nay dừng ở lượt đọc NGHIÊM ``refresh_fail`` — đứng TRƯỚC STEP 2
        # (trước D2 lượt đọc lỏng ấy nuốt ``CircuitBreakerError`` nên STEP 2 là nơi quyết). Ba canary (jti, chữ lỗi)
        # vẫn soi y như cũ; chỉ sự kiện mong đợi là sự kiện của lượt đọc ĐẦU TIÊN.
        status, event = {
            "connection": (503, self.STEP2_DEFERRED_EVENT),
            "timeout": (503, self.STEP2_DEFERRED_EVENT),
            "breaker_open": (503, REFRESH_FAIL_DEFERRED_EVENT),
            "response_error": (500, self.STEP2_REFUSED_EVENT),
            "type_error": (500, self.STEP2_REFUSED_EVENT),
            "answered_blacklisted": (401, self.STEP2_BLACKLISTED_EVENT),
        }[fault]
        if fault == "answered_blacklisted":
            await test_redis_client.set(f"blacklist:{jti}", "revoked", ex=3600)

        hits = []
        caplog.set_level(logging.DEBUG)
        with ExitStack() as stack:
            if fault == "breaker_open":
                breaker.open()
            elif fault in exc_types:
                stack.enter_context(
                    self._fail_exists_with(f"blacklist:{jti}", exc_types[fault](message), hits)
                )
            res = await self._refresh(client, refresh)
        _reset_redis_breaker(breaker)

        assert res.status_code == status, res.text
        assert hits == (["exists:blacklist"] if fault in exc_types else []), hits
        lines = [record.getMessage() for record in caplog.records]
        assert any(event in line for line in lines), lines
        if fault in ("response_error", "type_error"):
            assert any(exc_types[fault].__name__ in line for line in lines), lines
        for text in lines + [caplog.text]:
            assert jti[:8] not in text, text
            assert message[:9] not in text, text

    # --- the code is emitted ONLY before the rotation ----------------------------

    @pytest.mark.parametrize("stage", ["redis_rotate", "db_commit"])
    async def test_failure_after_rotation_started_is_not_state_unavailable(
        self, client, logged_in, stage
    ):
        """Both strict reads answered; the rotation itself fails ⇒ 503 WITHOUT the code.

        The frontend retries ``AUTH_STATE_UNAVAILABLE`` because it proves the
        token was never rotated. A failure at STEP 7/8 proves nothing of the
        sort, so it must stay the generic 503 the client treats as ambiguous.
        """
        injected = []
        with ExitStack() as stack:
            if stage == "redis_rotate":
                original_pipeline = db_module.redis_client.pipeline

                def _pipeline(*args, **kwargs):
                    pipe = original_pipeline(*args, **kwargs)
                    if not injected:  # the rotation; the compensation runs for real

                        async def _execute(*_a, **_k):
                            injected.append("execute")
                            raise RedisConnectionError("simulated Redis outage")

                        pipe.execute = _execute
                    return pipe

                stack.enter_context(
                    patch.object(db_module.redis_client, "pipeline", _pipeline)
                )
            else:

                async def _commit(*_a, **_k):
                    injected.append("commit")
                    raise RuntimeError("simulated DB commit failure")

                stack.enter_context(patch.object(AsyncSession, "commit", _commit))
            res = await self._refresh(client, logged_in["refresh"])

        assert injected, "the rotation-stage failure was never reached"
        assert res.status_code == 503, res.text
        assert res.json().get("error_code") != AUTH_STATE_ERROR_CODE, res.text
        # R2 (owner 26-11): câu tiếng Việt đã duyệt (cùng câu 503 xác thực, bảng câu chữ 6.1), mã chung SERVICE_UNAVAILABLE —
        # KHÔNG phải mã thử-lại-an-toàn (trước: "Auth service unavailable" / HTTP_503).
        assert res.json() == {
            "detail": "Hệ thống xác thực tạm thời không sẵn sàng. Vui lòng thử lại sau.",
            "error_code": "SERVICE_UNAVAILABLE",
        }, res.text
        assert "retry-after" not in res.headers, res.headers

    # --- a logged-out token never rotates ----------------------------------------

    # Which client reads fail in each state. Logout leaves ``blacklist:{jti}``
    # = "revoked", deleted ``session:{jti}`` and a revoked DB row; STEP 2 reads
    # that blacklist FIRST (strict read), so an outage on a later key alone is
    # never reached — the answered STEP 2 already says 401 — and an outage on
    # STEP 2 itself is the 503.
    LOGGED_OUT_OUTAGES = {
        "healthy": [],
        "session_unreadable": [("get", "session:")],
        "user_blacklist_unreadable": [("exists", "user_blacklist:")],
        "jti_blacklist_unreadable": [("exists", "blacklist:")],
        "jti_blacklist_and_session_unreadable": [("exists", "blacklist:"), ("get", "session:")],
        "jti_blacklist_and_user_blacklist_unreadable": [
            ("exists", "blacklist:"),
            ("exists", "user_blacklist:"),
        ],
    }

    @pytest.mark.parametrize(
        "redis_state, expected_status, outage_reached",
        [
            ("healthy", 401, False),
            ("session_unreadable", 401, False),
            ("user_blacklist_unreadable", 401, False),
            # STEP 2 unanswered ⇒ the 503 (strict read). It was a 401 only by
            # luck: the lenient read fell through and STEP 4 found the session
            # gone because logout ALSO deleted it. Where that DELETE had failed,
            # the same outage rotated the logged-out token
            # (``test_jti_blacklist_unreadable_is_503_never_scored``).
            ("jti_blacklist_unreadable", 503, True),
            ("jti_blacklist_and_session_unreadable", 503, True),
            ("jti_blacklist_and_user_blacklist_unreadable", 503, True),
            ("all_down", 503, True),
            ("breaker_open", 503, True),
        ],
    )
    async def test_logged_out_token_never_rotates(
        self, client, logged_in, test_redis_client, breaker,
        redis_state, expected_status, outage_reached,
    ):
        """CONTROL: whatever Redis does, a logged-out refresh token is never rotated."""
        user, refresh, jti = logged_in["user"], logged_in["refresh"], logged_in["jti"]
        client.cookies.clear()
        out = await client.post(
            self.LOGOUT_URL,
            headers={
                "Cookie": f"access_token={logged_in['access']}; refresh_token={refresh}",
                "Authorization": f"Bearer {logged_in['access']}",
            },
        )
        client.cookies.clear()
        assert out.status_code == 204, out.text
        rows_before = await self._session_rows(user["id"])
        assert [row[1] for row in rows_before] == [jti], rows_before
        assert rows_before[0][2] is not None, "precondition: the DB row is revoked"
        assert await test_redis_client.exists(f"session:{jti}") == 0
        assert await test_redis_client.get(f"blacklist:{jti}") == "revoked"

        failed = []
        with ExitStack() as stack:
            if redis_state == "all_down":
                failed = stack.enter_context(self._redis_all_down())
            elif redis_state == "breaker_open":
                breaker.open()
                failed.append("breaker")
            else:
                for command, prefix in self.LOGGED_OUT_OUTAGES[redis_state]:
                    stack.enter_context(
                        _redis_command_failing_on(command, prefix, RedisConnectionError, failed)
                    )
            res = await self._refresh(client, refresh)
        _reset_redis_breaker(breaker)

        assert bool(failed) is outage_reached, (redis_state, failed)
        assert res.status_code == expected_status, res.text
        assert "refresh_token" not in res.cookies and "access_token" not in res.cookies
        assert await self._session_rows(user["id"]) == rows_before
        # ... and once Redis answers again, still no rotation.
        again = await self._refresh(client, refresh)
        assert again.status_code == 401, again.text
        assert await self._session_rows(user["id"]) == rows_before

    # --- ONE source: /refresh's 503 IS /login's 503 --------------------------------

    async def test_refresh_503_is_the_login_503(
        self, client, logged_in, test_redis_client, breaker
    ):
        """Same status, same body, same ``Retry-After`` on both endpoints.

        ``/login`` (lockout EXISTS unanswered) and ``/refresh`` (session GET
        unanswered) raise different subclasses; the client must not be able to
        tell them apart, because it branches on this exact pair.
        """
        user = logged_in["user"]
        login_calls, refresh_calls = [], []
        with _redis_command_failing_on(
            "exists", "account_lockout:", RedisConnectionError, login_calls
        ):
            login_res = await _post_login(client, user["username"], user["password"])
        with _redis_command_failing_on("get", "session:", RedisConnectionError, refresh_calls):
            refresh_res = await self._refresh(client, logged_in["refresh"])

        assert login_calls and refresh_calls, (login_calls, refresh_calls)
        assert (login_res.status_code, refresh_res.status_code) == (503, 503)
        assert refresh_res.json() == login_res.json(), (refresh_res.json(), login_res.json())
        assert refresh_res.headers.get("retry-after") == login_res.headers.get("retry-after")
        self._assert_state_unavailable(refresh_res)
        _assert_auth_state_unavailable(login_res)

    @pytest.mark.parametrize("reader", ["session", "user_blacklist", "breaker_open"])
    async def test_refresh_takes_everything_from_the_class(
        self, client, logged_in, test_redis_client, breaker, monkeypatch, reader
    ):
        """Change ``AuthStateUnavailable`` and ``/refresh``'s 503 must follow.

        A router, a handler or ``RefreshStateUnavailable`` that re-declares the
        code, the text or the header value answers with the SAME values as the
        class today, so only a changed class tells the copy apart from the
        source (same probe as ``TestAuthStateUnavailableSingleSource``).
        """
        assert issubclass(RefreshStateUnavailable, AuthStateUnavailable)
        monkeypatch.setattr(AuthStateUnavailable, "error_code", "AUTH_STATE_SOURCE_PROBE")
        monkeypatch.setattr(AuthStateUnavailable, "detail", "single-source probe")
        monkeypatch.setattr(AuthStateUnavailable, "retry_after_seconds", 137)

        failed = []
        with ExitStack() as stack:
            if reader == "session":
                stack.enter_context(
                    _redis_command_failing_on("get", "session:", RedisConnectionError, failed)
                )
            elif reader == "user_blacklist":
                stack.enter_context(
                    _redis_command_failing_on(
                        "exists", "user_blacklist:", RedisConnectionError, failed
                    )
                )
            else:
                breaker.open()
                failed.append("breaker")
            res = await self._refresh(client, logged_in["refresh"])

        assert failed
        assert res.status_code == 503, res.text
        assert res.json() == {
            "detail": "single-source probe",
            "error_code": "AUTH_STATE_SOURCE_PROBE",
        }, res.text
        assert res.headers.get("retry-after") == "137", dict(res.headers)
        assert res.headers.get_list("set-cookie") == []


# =============================================================================
# 10. get_current_user (HTTP) and Socket.IO: the ``user_blacklist`` read
# =============================================================================
#
# ``user_blacklist:{user_id}`` is what ``invalidate_all_sessions`` leaves when
# it ends every session of a user. The DB revoke that goes with it is only
# staged in the caller's transaction, and a caller that rolls back or never
# commits leaves the key as the ONLY record. So a read Redis did not answer
# (connection/timeout error, breaker OPEN) must never count as "not
# blacklisted". The lenient ``safe_redis_*`` reads did exactly that, and the
# old DB fallback ("the user has SOME active session") passed the user once
# the breaker was OPEN.
#
# While Redis does not answer, nobody can tell a blacklisted user from a
# normal one, so both get the same outcome:
#
# * HTTP (``get_current_user`` STEP 3): 503 ``AUTH_STATE_UNAVAILABLE`` — never
#   200 (blacklisted user), never 401 (normal user: a 401 says the token is
#   bad). Any OTHER error on that read ⇒ a plain 500.
# * Socket connect (``_get_user_from_token``): refused.
# * ``revalidate_auth``: disconnected, ``valid`` False.
#
# Every case keeps the user's DB session row and ``session:{jti}`` LIVE, so the
# blacklist read is the only check left that can refuse, and first asks the
# same question with Redis healthy (the control) so the answer an outage hides
# is known.

from app import socket_manager  # noqa: E402

_BLACKLIST_PREFIX = "user_blacklist:"
_FAULT_EXC = {"connection": RedisConnectionError, "timeout": RedisTimeoutError}


async def _session_id_of(refresh_jti: str) -> int:
    """``UserSession.id`` of the row carrying ``refresh_jti`` — what a socket is bound to (F103)."""
    async with db_module.AsyncSessionLocal() as session:
        return (
            await session.execute(
                select(models.UserSession.id).where(
                    models.UserSession.refresh_jti == refresh_jti
                )
            )
        ).scalar_one()


@pytest.mark.asyncio
@pytest.mark.security
class TestUserBlacklistUnreadable:
    """HTTP auth and Socket.IO must tell "Redis did not answer" from "not blacklisted"."""

    CHECK_URL = "/api/auth/check-status"
    SID = "sid-user-blacklist-unreadable"

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def authed(self, client, regular_user_in_db, clear_redis_keys, breaker):
        """Log in with Redis healthy; return the user, the access token and its session jti."""
        user = regular_user_in_db
        client.cookies.clear()
        res = await client.post(
            "/api/auth/login", data={"username": user["username"], "password": user["password"]}
        )
        client.cookies.clear()
        assert res.status_code == 200, res.text
        access = res.cookies.get("access_token")
        assert access, "login did not set the access cookie"
        payload = jwt.decode(access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        return {
            "user": user,
            "access": access,
            "r_jti": payload["r_jti"],
            "session_id": await _session_id_of(payload["r_jti"]),
        }

    # --- helpers -----------------------------------------------------------------

    async def _check(self, client, access: str):
        client.cookies.clear()
        try:
            return await client.get(self.CHECK_URL, headers={"Cookie": f"access_token={access}"})
        finally:
            client.cookies.clear()

    @staticmethod
    async def _blacklist(redis, user_id: int) -> None:
        await redis.set(f"{_BLACKLIST_PREFIX}{user_id}", "sessions_invalidated", ex=3600)

    @staticmethod
    @contextmanager
    def _blacklist_unreadable(exc_type):
        """GET and EXISTS on ``user_blacklist:*`` raise ``exc_type``; every other key is served.

        Both commands, so the case does not depend on which one the code under
        test reads the key with.
        """
        failed = []
        with ExitStack() as stack:
            for command in ("get", "exists"):
                stack.enter_context(
                    _redis_command_failing_on(command, _BLACKLIST_PREFIX, exc_type, failed)
                )
            yield failed

    @staticmethod
    @contextmanager
    def _breaker_opens_after_session_read(breaker):
        """The ``session:*`` GET is answered, then the breaker is OPEN for what follows.

        Socket connect and ``revalidate_auth`` read ``session:{jti}`` BEFORE the
        blacklist; opening the breaker up front would refuse at that first read
        and never reach the one under test.
        """
        original = db_module.redis_client.get
        opened = []

        async def _get(*args, **kwargs):
            value = await original(*args, **kwargs)
            if args and isinstance(args[0], str) and args[0].startswith("session:"):
                breaker.open()
                opened.append(args[0])
            return value

        with patch.object(db_module.redis_client, "get", _get):
            yield opened

    @contextmanager
    def _http_fault(self, fault, breaker):
        if fault in _FAULT_EXC:
            with self._blacklist_unreadable(_FAULT_EXC[fault]) as failed:
                yield failed
        elif fault == "breaker_open":
            breaker.open()
            yield ["breaker"]
        else:
            assert fault == "all_down", fault
            with _redis_down() as calls:
                yield calls

    @contextmanager
    def _socket_fault(self, fault, breaker):
        if fault in _FAULT_EXC:
            with self._blacklist_unreadable(_FAULT_EXC[fault]) as failed:
                yield failed
        else:
            assert fault == "breaker_open", fault
            with self._breaker_opens_after_session_read(breaker) as opened:
                yield opened

    @staticmethod
    def _fake_sio(user_id: int, session_id: int):
        """The socket session ``connect`` saves (F103: the stable ``session_id``, no jti)."""
        fake = MagicMock()
        fake.get_session = AsyncMock(
            return_value={"user_id": user_id, "session_id": session_id}
        )
        fake.disconnect = AsyncMock()
        return fake

    # --- HTTP: get_current_user STEP 3 ---------------------------------------------

    @pytest.mark.parametrize("who", ["blacklisted", "normal"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open", "all_down"])
    async def test_http_unreadable_is_503_whatever_the_answer_would_be(
        self, client, authed, test_redis_client, breaker, who, fault
    ):
        """No answer ⇒ 503: never 200 for the blacklisted user, never 401 for the normal one.

        ``all_down`` is the outage as it starts (breaker CLOSED, every command
        fails); ``breaker_open`` is the outage once it has settled. Nothing the
        outage touches is revoked: the DB row and the Redis session key stay.
        """
        user, access, jti = authed["user"], authed["access"], authed["r_jti"]
        if who == "blacklisted":
            await self._blacklist(test_redis_client, user["id"])
        control = await self._check(client, access)
        assert control.status_code == (401 if who == "blacklisted" else 200), control.text
        rows_before = await TestRefreshRedisStateUnavailable._session_rows(user["id"])

        with self._http_fault(fault, breaker) as failed:
            res = await self._check(client, access)

        assert failed, "the fault never reached Redis"
        _assert_auth_state_unavailable(res)
        _reset_redis_breaker(breaker)
        assert await TestRefreshRedisStateUnavailable._session_rows(user["id"]) == rows_before
        assert await test_redis_client.get(f"session:{jti}") == str(user["id"])

    STEP2_DEFERRED_EVENT = "Access deferred: access token blacklist unreadable"
    STEP3_DEFERRED_EVENT = "Access deferred: user blacklist unreadable"

    @pytest.mark.parametrize("who", ["blacklisted", "normal"])
    @pytest.mark.parametrize("fault", ["breaker_open", "all_down_but_step2"])
    async def test_http_step3_alone_unreadable_is_503(
        self, client, authed, test_redis_client, breaker, caplog, who, fault
    ):
        """STEP 3 alone gets no answer; STEP 2's ``blacklist:{access_jti}`` read IS answered.

        STEP 2 is a strict read too, and it runs first: in the ``breaker_open``
        and ``all_down`` cases above it is STEP 2 that answers the 503, so those
        cases pass with a lenient STEP 3 as well. Here the outage spares exactly
        STEP 2's read, so the 503 can only come from STEP 3:

        * ``breaker_open`` — the REAL breaker is OPEN for the ``user_blacklist``
          read only, CLOSED again right after (``_reads_unanswered``);
        * ``all_down_but_step2`` — every Redis command fails with the breaker
          CLOSED, except those on STEP 2's key (``_redis_down_except``).
        """
        user, access = authed["user"], authed["access"]
        access_jti = jwt.decode(
            access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )["jti"]
        step2_key = f"blacklist:{access_jti}"
        step3_key = f"{_BLACKLIST_PREFIX}{user['id']}"
        if who == "blacklisted":
            await self._blacklist(test_redis_client, user["id"])
        control = await self._check(client, access)
        assert control.status_code == (401 if who == "blacklisted" else 200), control.text
        caplog.clear()

        served = None
        with caplog.at_level(logging.WARNING, logger="app"), ExitStack() as stack:
            if fault == "breaker_open":
                failed = stack.enter_context(
                    _reads_unanswered("breaker_open", _BLACKLIST_PREFIX, breaker)
                )
            else:
                served, failed = stack.enter_context(_redis_down_except(step2_key))
            res = await self._check(client, access)
        _reset_redis_breaker(breaker)

        _assert_auth_state_unavailable(res)
        assert step3_key in failed, failed
        if fault == "breaker_open":
            assert failed == [step3_key], failed
        else:
            assert served == [("exists", step2_key)], served
        assert _logged(caplog, "app.core.deps", self.STEP3_DEFERRED_EVENT), (
            "the 503 did not come from STEP 3"
        )
        assert not _logged(caplog, "app.core.deps", self.STEP2_DEFERRED_EVENT), (
            "STEP 2 did not get its answer: the case no longer isolates STEP 3"
        )
        assert await test_redis_client.get(f"session:{authed['r_jti']}") == str(user["id"])

    @pytest.mark.parametrize(
        "exc_type", [RedisResponseError, TypeError], ids=["response_error", "type_error"]
    )
    async def test_http_other_error_is_500_never_200(
        self, client, authed, test_redis_client, breaker, exc_type
    ):
        """Redis ANSWERED with an error (NOPERM, WRONGTYPE…) or a bug ⇒ plain 500, not a pass."""
        user = authed["user"]
        await self._blacklist(test_redis_client, user["id"])

        with self._blacklist_unreadable(exc_type) as failed:
            res = await self._check(client, authed["access"])

        assert failed, "the fault never reached Redis"
        TestRefreshRedisStateUnavailable._assert_fail_closed_500(res)
        assert breaker.current_state is CircuitBreakerState.CLOSED

    @pytest.mark.parametrize("fault", ["connection", "response_error"])
    async def test_http_error_logs_carry_no_key_jti_or_message(
        self, client, authed, test_redis_client, breaker, caplog, fault
    ):
        """The refusal logs event/action, user_id and (500) the exception CLASS.

        Never the Redis key, the session jti or the exception message (a canary).
        Asserting the event first proves the capture sees these logs at all.
        """
        user = authed["user"]
        key = f"{_BLACKLIST_PREFIX}{user['id']}"
        message = f"CANARYMSG{uuid.uuid4().hex}"
        exc_type = {"connection": RedisConnectionError, "response_error": RedisResponseError}[fault]
        event = {
            "connection": "Access deferred: user blacklist unreadable",
            "response_error": "Access refused: user blacklist check failed",
        }[fault]
        original = db_module.redis_client.exists

        async def _exists(*args, **kwargs):
            if args and args[0] == key:
                raise exc_type(message)
            return await original(*args, **kwargs)

        caplog.set_level(logging.DEBUG)
        with patch.object(db_module.redis_client, "exists", _exists):
            res = await self._check(client, authed["access"])

        assert res.status_code == (503 if fault == "connection" else 500), res.text
        lines = [record.getMessage() for record in caplog.records]
        refused = [line for line in lines if event in line]
        assert refused, lines
        for line in refused:
            assert "user_id" in line, line
            assert key not in line, line
            assert authed["r_jti"] not in line, line
        for text in lines + [caplog.text]:
            assert message[:9] not in text, text

    # --- Socket.IO connect: _get_user_from_token -----------------------------------

    @pytest.mark.parametrize("who", ["blacklisted", "normal"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_socket_connect_unreadable_is_refused(
        self, authed, test_redis_client, breaker, who, fault
    ):
        """No answer ⇒ the connection is refused, blacklisted or not.

        Before, a connection/timeout error read as "not blacklisted" and an OPEN
        breaker fell back to "the user has SOME active session" — already true
        for the exact-jti DB check that runs just before.
        """
        user, access = authed["user"], authed["access"]
        if who == "blacklisted":
            await self._blacklist(test_redis_client, user["id"])
            with pytest.raises(ConnectionRefusedError):
                await socket_manager._get_user_from_token(access)
        else:
            assert (await socket_manager._get_user_from_token(access)).user.id == user["id"]

        with self._socket_fault(fault, breaker) as failed:
            with pytest.raises(ConnectionRefusedError):
                await socket_manager._get_user_from_token(access)

        assert failed, "the fault never reached Redis"

    # --- Socket.IO periodic check: revalidate_auth ---------------------------------

    @pytest.mark.parametrize("who", ["blacklisted", "normal"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_socket_revalidate_unreadable_disconnects(
        self, authed, test_redis_client, breaker, who, fault
    ):
        """No answer ⇒ ``valid`` False and the socket is disconnected, blacklisted or not.

        Before, a connection/timeout error read as "not blacklisted" and the
        socket stayed connected. For a normal user the frontend treats any
        server disconnect as a logout (``frontend/src/lib/socket/client.ts``);
        that is the price of not serving a socket nobody can vouch for.
        """
        user = authed["user"]
        fake_sio = self._fake_sio(user["id"], authed["session_id"])
        if who == "blacklisted":
            await self._blacklist(test_redis_client, user["id"])

        with patch.object(socket_manager, "sio", fake_sio):
            control = await socket_manager.revalidate_auth(self.SID)
            assert control["valid"] is (who == "normal"), control
            fake_sio.disconnect.reset_mock()

            with self._socket_fault(fault, breaker) as failed:
                verdict = await socket_manager.revalidate_auth(self.SID)

        assert failed, "the fault never reached Redis"
        assert verdict["valid"] is False, verdict
        fake_sio.disconnect.assert_awaited_once_with(self.SID)


# =============================================================================
# 11. get_current_user STEP 2 (``blacklist:{access_jti}``), and the
#     ``session:{r_jti}`` read of HTTP STEP 4 and ``revalidate_auth``
# =============================================================================
#
# STEP 2 reads a record only Redis may hold: logout writes
# ``blacklist:{access_jti}`` BEFORE its COMMIT, so when that COMMIT fails the
# DB row stays live and only Redis records the logout. No answer ⇒
# the same 503 as STEP 3, for a logged-out and a live token alike; any other
# error ⇒ a plain 500.
#
# ``session:{r_jti}`` is a CACHE of the DB row that deps STEP 4b and the
# exact-jti check of ``revalidate_auth`` read on every path. No answer is
# neither a miss (a 401, or a disconnect the frontend turns into a logout) nor
# a pass: the DB row decides — live ⇒ allowed; revoked, or the DB unreadable
# too ⇒ refused. An ANSWERED miss stays the fast reject over HTTP (deps); for
# ``revalidate_auth`` see ``TestSocketAnsweredSessionMissD3`` (gói D D3).
#
# ``fault``: ``connection``/``timeout`` raise at the CLIENT for GET/EXISTS of
# the keys under test (breaker CLOSED); ``breaker_open`` is the REAL breaker
# OPEN for exactly that read and CLOSED again for the next one, so the read
# under test is the only one Redis does not answer.

from sqlalchemy import update  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

from app.repositories import SessionRepository  # noqa: E402

_READ_COMMANDS = ("get", "exists")


@contextmanager
def _reads_unanswered(fault: str, key_prefix: str, breaker):
    """Redis does not answer GET/EXISTS of keys under ``key_prefix``; every other key is served.

    Yields the keys the fault hit, so a case can prove the fault reached the
    read it is about.
    """
    hit: list = []
    if fault in _FAULT_EXC:
        with ExitStack() as stack:
            for command in _READ_COMMANDS:
                stack.enter_context(
                    _redis_command_failing_on(command, key_prefix, _FAULT_EXC[fault], hit)
                )
            yield hit
        return
    assert fault == "breaker_open", fault
    original = breaker.call_async

    async def _call(func, *args, **kwargs):
        key = args[0] if args else None
        if (
            getattr(func, "__name__", None) in _READ_COMMANDS
            and isinstance(key, str)
            and key.startswith(key_prefix)
        ):
            hit.append(key)
            breaker.open()
            try:
                return await original(func, *args, **kwargs)
            finally:
                _reset_redis_breaker(breaker)
        return await original(func, *args, **kwargs)

    with patch.object(breaker, "call_async", _call):
        yield hit


@contextmanager
def _session_row_unreadable():
    """The exact-jti DB read (``get_by_refresh_jti_and_user``) raises; yields its calls."""
    calls: list = []

    async def _down(self, jti, user_id):
        calls.append((jti, user_id))
        raise OperationalError("SELECT", {}, Exception("injected: DB did not answer"))

    with patch.object(SessionRepository, "get_by_refresh_jti_and_user", _down):
        yield calls


async def _login_tokens(client, user: dict) -> dict:
    """Log in with Redis healthy: the access token, its jti and its session's ``r_jti``."""
    client.cookies.clear()
    res = await client.post(
        "/api/auth/login", data={"username": user["username"], "password": user["password"]}
    )
    client.cookies.clear()
    assert res.status_code == 200, res.text
    access = res.cookies.get("access_token")
    assert access, "login did not set the access cookie"
    payload = jwt.decode(access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    return {
        "user": user,
        "access": access,
        "access_jti": payload["jti"],
        "r_jti": payload["r_jti"],
        "session_id": await _session_id_of(payload["r_jti"]),
    }


async def _check_status(client, access: str):
    """``/api/auth/check-status`` with only the access cookie."""
    client.cookies.clear()
    try:
        return await client.get(
            "/api/auth/check-status", headers={"Cookie": f"access_token={access}"}
        )
    finally:
        client.cookies.clear()


async def _revoke_row_in_db_only(jti: str) -> None:
    """Revoke the DB row and commit; ``session:{jti}`` stays in Redis (a stale cache)."""
    async with db_module.AsyncSessionLocal() as session:
        await session.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(revoked_at=datetime.now(timezone.utc))
        )
        await session.commit()


def _assert_401(res) -> None:
    assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), res.text
    _assert_no_tokens(res)


def _logged(caplog, logger: str, text: str) -> bool:
    return any(text in r.getMessage() for r in caplog.records if r.name == logger)


@pytest.mark.asyncio
@pytest.mark.security
class TestAccessJtiBlacklistUnreadable:
    """HTTP STEP 2 must tell "Redis did not answer" from "not logged out"."""

    PREFIX = "blacklist:"

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def authed(self, client, regular_user_in_db, clear_redis_keys, breaker):
        return await _login_tokens(client, regular_user_in_db)

    @staticmethod
    async def _log_out_in_redis_only(redis, access_jti: str) -> None:
        """What a logout leaves when its ``session:`` delete was lost and its COMMIT failed.

        ``blacklist:{access_jti}`` is set; the DB row and ``session:{r_jti}``
        stay live, so STEP 2 is the ONLY check that refuses the token.
        """
        await redis.set(f"blacklist:{access_jti}", "revoked", ex=900)

    @pytest.mark.parametrize("who", ["logged_out", "live"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_unreadable_is_503_whatever_the_answer_would_be(
        self, client, authed, test_redis_client, breaker, who, fault
    ):
        """No answer ⇒ 503: never 200 for the logged-out token, never 401 for the live one."""
        user, access = authed["user"], authed["access"]
        if who == "logged_out":
            await self._log_out_in_redis_only(test_redis_client, authed["access_jti"])
        control = await _check_status(client, access)
        assert control.status_code == (401 if who == "logged_out" else 200), control.text
        rows_before = await TestRefreshRedisStateUnavailable._session_rows(user["id"])

        with _reads_unanswered(fault, self.PREFIX, breaker) as hit:
            res = await _check_status(client, access)

        assert hit == [f"blacklist:{authed['access_jti']}"], hit
        _assert_auth_state_unavailable(res)
        assert breaker.current_state is CircuitBreakerState.CLOSED
        assert await TestRefreshRedisStateUnavailable._session_rows(user["id"]) == rows_before
        assert await test_redis_client.get(f"session:{authed['r_jti']}") == str(user["id"])

    @pytest.mark.parametrize(
        "exc_type", [RedisResponseError, TypeError], ids=["response_error", "type_error"]
    )
    async def test_other_error_is_500_never_200(
        self, client, authed, test_redis_client, breaker, exc_type
    ):
        """Redis ANSWERED with an error (NOPERM, WRONGTYPE…) or a bug ⇒ plain 500, not a pass."""
        await self._log_out_in_redis_only(test_redis_client, authed["access_jti"])
        hit: list = []
        with ExitStack() as stack:
            for command in _READ_COMMANDS:
                stack.enter_context(
                    _redis_command_failing_on(command, self.PREFIX, exc_type, hit)
                )
            res = await _check_status(client, authed["access"])

        assert hit, "the fault never reached Redis"
        TestRefreshRedisStateUnavailable._assert_fail_closed_500(res)
        assert breaker.current_state is CircuitBreakerState.CLOSED

    @pytest.mark.parametrize("fault", ["connection", "response_error"])
    async def test_error_logs_carry_no_key_jti_or_message(
        self, client, authed, breaker, caplog, fault
    ):
        """The refusal logs event/action and (500) the exception CLASS.

        Never the Redis key, the access jti, the session jti or the exception
        message (a canary). Asserting the event first proves the capture sees
        these logs at all.
        """
        key = f"blacklist:{authed['access_jti']}"
        message = f"CANARYMSG{uuid.uuid4().hex}"
        exc_type = {"connection": RedisConnectionError, "response_error": RedisResponseError}[fault]
        event, action = {
            "connection": (
                "Access deferred: access token blacklist unreadable",
                "auth.access_state_unavailable",
            ),
            "response_error": (
                "Access refused: access token blacklist check failed",
                "auth.access_jti_blacklist_error",
            ),
        }[fault]
        original = db_module.redis_client.exists

        async def _exists(*args, **kwargs):
            if args and args[0] == key:
                raise exc_type(message)
            return await original(*args, **kwargs)

        caplog.set_level(logging.DEBUG)
        with patch.object(db_module.redis_client, "exists", _exists):
            res = await _check_status(client, authed["access"])

        assert res.status_code == (503 if fault == "connection" else 500), res.text
        lines = [record.getMessage() for record in caplog.records]
        refused = [line for line in lines if event in line]
        assert refused, lines
        for line in refused:
            assert action in line, line
            assert key not in line, line
            assert authed["access_jti"] not in line, line
            assert authed["r_jti"] not in line, line
        for text in lines + [caplog.text]:
            assert message[:9] not in text, text


@pytest.mark.asyncio
@pytest.mark.security
class TestSessionCacheUnreadable:
    """``session:{r_jti}`` Redis did not answer: neither a miss nor a pass — the DB row decides."""

    PREFIX = "session:"
    SID = "sid-session-cache-unreadable"

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def authed(self, client, regular_user_in_db, clear_redis_keys, breaker):
        return await _login_tokens(client, regular_user_in_db)

    # --- HTTP: get_current_user STEP 4 / 4b ----------------------------------------

    @pytest.mark.parametrize("row", ["live", "revoked"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_http_unreadable_lets_the_db_row_decide(
        self, client, authed, test_redis_client, breaker, caplog, row, fault
    ):
        """Live row ⇒ 200 (not the 401 of a miss); revoked row ⇒ 401 from STEP 4b.

        The key stays in Redis for the revoked row (a stale cache): with Redis
        healthy that row is refused by STEP 4b too, never by the fast path.
        """
        user, access, jti = authed["user"], authed["access"], authed["r_jti"]
        control = await _check_status(client, access)
        assert control.status_code == 200, control.text
        if row == "revoked":
            await _revoke_row_in_db_only(jti)
        assert await test_redis_client.get(f"session:{jti}") == str(user["id"])

        with caplog.at_level(logging.WARNING, logger="app"):
            with _reads_unanswered(fault, self.PREFIX, breaker) as hit:
                res = await _check_status(client, access)

        assert hit == [f"session:{jti}"], hit
        if row == "live":
            assert res.status_code == 200, res.text
            assert res.json()["user_id"] == user["id"], res.text
        else:
            _assert_401(res)
            assert _logged(caplog, "app.core.deps", "no non-revoked DB row"), (
                "the 401 did not come from the DB row (STEP 4b)"
            )
        assert breaker.current_state is CircuitBreakerState.CLOSED

    @pytest.mark.parametrize("fault", ["connection", "breaker_open"])
    async def test_http_unreadable_and_db_unreadable_is_refused(
        self, client, authed, breaker, fault
    ):
        """Neither Redis nor the DB answered ⇒ refused (STEP 4b's own 401), never 200."""
        with _reads_unanswered(fault, self.PREFIX, breaker) as hit, \
                _session_row_unreadable() as db_calls:
            res = await _check_status(client, authed["access"])

        assert hit == [f"session:{authed['r_jti']}"], hit
        assert db_calls == [(authed["r_jti"], authed["user"]["id"])], db_calls
        _assert_401(res)

    async def test_http_answered_miss_is_still_refused(
        self, client, authed, test_redis_client, breaker
    ):
        """Redis ANSWERED "no such session" ⇒ 401, even though the DB row is live."""
        await test_redis_client.delete(f"session:{authed['r_jti']}")
        rows = await TestRefreshRedisStateUnavailable._session_rows(authed["user"]["id"])
        assert [(row[1], row[2]) for row in rows] == [(authed["r_jti"], None)], rows

        res = await _check_status(client, authed["access"])

        _assert_401(res)

    # --- Socket.IO periodic check: revalidate_auth ---------------------------------

    @pytest.mark.parametrize("who", ["live", "session_revoked", "user_blacklisted"])
    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_socket_revalidate_unreadable_lets_the_db_row_decide(
        self, authed, test_redis_client, breaker, caplog, who, fault
    ):
        """No answer ⇒ not "Session revoked": the strict blacklist read and the DB row decide.

        Live ⇒ ``valid`` True and no disconnect (before: disconnected, and the
        frontend logs the user out on that). Revoked row ⇒ refused by the DB
        check; blacklisted user ⇒ refused by the strict ``user_blacklist``
        read. Nothing passes on the unreadable read alone.
        """
        user, jti = authed["user"], authed["r_jti"]
        fake_sio = TestUserBlacklistUnreadable._fake_sio(user["id"], authed["session_id"])
        expected = {
            "live": {"valid": True},
            "session_revoked": {"valid": False, "reason": "Session revoked"},
            "user_blacklisted": {"valid": False, "reason": "User session invalidated"},
        }[who]

        with patch.object(socket_manager, "sio", fake_sio):
            control = await socket_manager.revalidate_auth(self.SID)
            assert control == {"valid": True}, control
            fake_sio.disconnect.reset_mock()
            if who == "session_revoked":
                await _revoke_row_in_db_only(jti)
            elif who == "user_blacklisted":
                await test_redis_client.set(
                    f"user_blacklist:{user['id']}", "sessions_invalidated", ex=3600
                )

            with caplog.at_level(logging.WARNING, logger="app"):
                with _reads_unanswered(fault, self.PREFIX, breaker) as hit:
                    verdict = await socket_manager.revalidate_auth(self.SID)

        assert hit == [f"session:{jti}"], hit
        assert verdict == expected, verdict
        if who == "live":
            fake_sio.disconnect.assert_not_awaited()
        else:
            fake_sio.disconnect.assert_awaited_once_with(self.SID)
        if who == "session_revoked":
            assert _logged(caplog, "app.socket_manager", "in DB (exact jti)"), (
                "the refusal did not come from the exact-jti DB check"
            )
        assert breaker.current_state is CircuitBreakerState.CLOSED

    @pytest.mark.parametrize("fault", ["connection", "breaker_open"])
    async def test_socket_revalidate_unreadable_and_db_unreadable_disconnects(
        self, authed, breaker, fault
    ):
        """Neither Redis nor the DB answered ⇒ disconnected, never ``valid`` True."""
        user, jti = authed["user"], authed["r_jti"]
        fake_sio = TestUserBlacklistUnreadable._fake_sio(user["id"], authed["session_id"])

        with patch.object(socket_manager, "sio", fake_sio), \
                _reads_unanswered(fault, self.PREFIX, breaker) as hit, \
                _session_row_unreadable() as db_calls:
            verdict = await socket_manager.revalidate_auth(self.SID)

        assert hit == [f"session:{jti}"], hit
        assert db_calls == [(jti, user["id"])], db_calls
        assert verdict == {"valid": False, "reason": "Validation error"}, verdict
        fake_sio.disconnect.assert_awaited_once_with(self.SID)


# Gói D D3 (R114 — owner Q-D9, 03-12): ``revalidate_auth`` when Redis ANSWERED
# "no ``session:{jti}``". The key is a cache an eviction can drop, and the
# frontend wipes the 30-day refresh token on ``"Session revoked"``. That miss
# alone no longer refuses: ``blacklist:{jti}`` (what a revoke leaves in Redis —
# logout writes it before its COMMIT) is read STRICTLY, then the
# ``user_blacklist`` read and the exact-jti DB row decide as when the key is
# present. Replaces ``test_socket_revalidate_answered_miss_is_still_revoked``.
# One invariant per case; Redis is read back through the test client, the DB
# through a fresh session.


async def _evict_session_key(redis, user: dict, jti: str) -> None:
    """Redis "evicts" ``session:{jti}``: delete exactly that key; preconditions checked here."""
    assert await redis.get(f"session:{jti}") == str(user["id"]), "precondition: key present"
    assert await redis.delete(f"session:{jti}") == 1
    assert not await redis.exists(f"blacklist:{jti}"), "precondition: jti not blacklisted"


@pytest.mark.asyncio
@pytest.mark.security
class TestSocketAnsweredSessionMissD3:
    """``revalidate_auth``: an ANSWERED ``session:`` miss is a cache miss, not a revoke."""

    SID = "sid-session-cache-answered-miss"

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def authed(self, client, regular_user_in_db, clear_redis_keys, breaker):
        return await _login_tokens(client, regular_user_in_db)

    async def _revalidate_after_eviction(self, authed, redis, fake_sio):
        """Control (key present ⇒ valid, disconnect mock reset), then evict ``session:{r_jti}``."""
        user, jti = authed["user"], authed["r_jti"]
        with patch.object(socket_manager, "sio", fake_sio):
            control = await socket_manager.revalidate_auth(self.SID)
        assert control == {"valid": True}, control
        fake_sio.disconnect.reset_mock()
        await _evict_session_key(redis, user, jti)

    async def test_d3_6_answered_miss_live_row_stays_valid(
        self, authed, test_redis_client, breaker
    ):
        """D3-6 (B-D3e): key evicted, no ``blacklist:``, DB row live ⇒ ``valid`` True, not cut."""
        fake_sio = TestUserBlacklistUnreadable._fake_sio(authed["user"]["id"], authed["session_id"])
        await self._revalidate_after_eviction(authed, test_redis_client, fake_sio)

        with patch.object(socket_manager, "sio", fake_sio):
            verdict = await socket_manager.revalidate_auth(self.SID)

        assert verdict == {"valid": True}, verdict
        fake_sio.disconnect.assert_not_awaited()

    async def test_d3_7_answered_miss_with_refresh_jti_blacklist_is_revoked(
        self, authed, test_redis_client, breaker
    ):
        """D3-7 (B-D3e): key evicted + ``blacklist:{jti}`` present ⇒ ``Session revoked``, cut —
        even though the DB row is live (a logout whose COMMIT failed)."""
        fake_sio = TestUserBlacklistUnreadable._fake_sio(authed["user"]["id"], authed["session_id"])
        await self._revalidate_after_eviction(authed, test_redis_client, fake_sio)
        await test_redis_client.set(f"blacklist:{authed['r_jti']}", "revoked", ex=3600)

        with patch.object(socket_manager, "sio", fake_sio):
            verdict = await socket_manager.revalidate_auth(self.SID)

        assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
        fake_sio.disconnect.assert_awaited_once_with(self.SID)

    async def test_d3_8_answered_miss_revoked_row_is_refused_by_the_db_row(
        self, authed, test_redis_client, breaker, caplog
    ):
        """D3-8 (B-D3e): key evicted, no ``blacklist:``, DB row revoked ⇒ ``Session revoked``
        from the exact-jti DB check (the source is pinned by its log)."""
        fake_sio = TestUserBlacklistUnreadable._fake_sio(authed["user"]["id"], authed["session_id"])
        await self._revalidate_after_eviction(authed, test_redis_client, fake_sio)
        await _revoke_row_in_db_only(authed["r_jti"])

        with caplog.at_level(logging.WARNING, logger="app"):
            with patch.object(socket_manager, "sio", fake_sio):
                verdict = await socket_manager.revalidate_auth(self.SID)

        assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
        assert _logged(caplog, "app.socket_manager", "in DB (exact jti)"), (
            "the refusal did not come from the exact-jti DB check"
        )

    @pytest.mark.parametrize("fault", ["connection", "timeout", "breaker_open"])
    async def test_d3_9_answered_miss_blacklist_unreadable_is_auth_state_unavailable(
        self, authed, test_redis_client, breaker, fault
    ):
        """D3-9 (B-D3e): key evicted + the ``blacklist:{jti}`` read NOT answered ⇒
        ``Auth state unavailable`` (same contract as the ``user_blacklist`` read), cut —
        never ``valid`` True on a read nobody answered."""
        fake_sio = TestUserBlacklistUnreadable._fake_sio(authed["user"]["id"], authed["session_id"])
        await self._revalidate_after_eviction(authed, test_redis_client, fake_sio)

        with patch.object(socket_manager, "sio", fake_sio), \
                _reads_unanswered(fault, "blacklist:", breaker) as hit:
            verdict = await socket_manager.revalidate_auth(self.SID)

        assert hit == [f"blacklist:{authed['r_jti']}"], hit
        assert verdict == {"valid": False, "reason": "Auth state unavailable"}, verdict
        fake_sio.disconnect.assert_awaited_once_with(self.SID)
        assert breaker.current_state is CircuitBreakerState.CLOSED

    async def test_d3_9b_answered_miss_blacklist_other_error_is_validation_error(
        self, authed, test_redis_client, breaker
    ):
        """D3-9b: key evicted + the ``blacklist:{jti}`` read fails with another error
        (``ResponseError``: WRONGTYPE…) ⇒ ``Validation error``, cut — never a pass."""
        fake_sio = TestUserBlacklistUnreadable._fake_sio(authed["user"]["id"], authed["session_id"])
        await self._revalidate_after_eviction(authed, test_redis_client, fake_sio)
        hit: list = []

        with patch.object(socket_manager, "sio", fake_sio), \
                _redis_command_failing_on("exists", "blacklist:", RedisResponseError, hit):
            verdict = await socket_manager.revalidate_auth(self.SID)

        assert hit == [f"blacklist:{authed['r_jti']}"], hit
        assert verdict == {"valid": False, "reason": "Validation error"}, verdict
        fake_sio.disconnect.assert_awaited_once_with(self.SID)


# =============================================================================
# 12. ONE outage, TWO readers: ``get_current_user`` and ``/refresh``
# =============================================================================
#
# ``session:{r_jti}`` Redis cannot answer is read two ways ON PURPOSE:
# ``get_current_user`` lets the DB row decide (section 11: it only admits an
# existing session, and only once the Redis-only records were ANSWERED), while
# ``/refresh`` answers the 503 (section 9: its 401 is scored as token abuse,
# and its 200 mints a fresh 30-day credential). Each half has its own cases;
# here both run under ONE injected fault, so neither can drift alone.
#
# The access token's 503 (``AccessStateUnavailable``, STEP 2 and STEP 3) must
# take code, text and ``Retry-After`` from ``AuthStateUnavailable`` itself. The
# cases above compare with the literal ``"60"``, which a subclass re-declaring
# the same value passes too; only a changed class tells the copy apart.

from app.utils.exceptions import AccessStateUnavailable  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.security
class TestAccessAndRefreshUnderOneOutage:
    """HTTP deps and ``/refresh`` under the same Redis fault."""

    REFRESH_URL = "/api/auth/refresh"

    @pytest.fixture
    def breaker(self, redis_breaker_reset):
        """The module's ``redis_breaker_reset``: clean before AND after, even on red."""
        return redis_breaker_reset

    @pytest_asyncio.fixture
    async def logged_in(self, client, regular_user_in_db, clear_redis_keys, breaker):
        """Log in with Redis healthy: both tokens, the access jti and the session jti."""
        user = regular_user_in_db
        client.cookies.clear()
        res = await client.post(
            "/api/auth/login", data={"username": user["username"], "password": user["password"]}
        )
        client.cookies.clear()
        assert res.status_code == 200, res.text
        access, refresh = res.cookies.get("access_token"), res.cookies.get("refresh_token")
        assert access and refresh, "login did not set both auth cookies"
        payload = jwt.decode(access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        return {
            "user": user,
            "access": access,
            "refresh": refresh,
            "access_jti": payload["jti"],
            "r_jti": payload["r_jti"],
        }

    async def _refresh(self, client, refresh: str):
        client.cookies.clear()
        try:
            return await client.post(
                self.REFRESH_URL, headers={"Cookie": f"refresh_token={refresh}"}
            )
        finally:
            client.cookies.clear()

    @staticmethod
    async def _rows(user_id: int) -> list:
        """``(id, refresh_jti, revoked_at)`` of every DB session row of the user."""
        rows = await TestRefreshRedisStateUnavailable._session_rows(user_id)
        return [row[:3] for row in rows]

    @pytest.mark.parametrize("fault", ["connection", "breaker_open"])
    async def test_session_unreadable_check_status_200_but_refresh_503(
        self, client, logged_in, test_redis_client, breaker, fault
    ):
        """Same fault, same session: ``/check-status`` 200 (DB row live) and ``/refresh`` 503.

        The 503 is ``/login``'s (code, text, ``Retry-After``, no cookie), and the
        refresh is never scored: no ``refresh_fail``, no reuse blacklist, no
        rotation, the Redis session key and the DB row as they were.
        """
        user, jti = logged_in["user"], logged_in["r_jti"]
        rows_before = await self._rows(user["id"])
        assert [row[1:] for row in rows_before] == [(jti, None)], rows_before

        with _reads_unanswered(fault, "session:", breaker) as hit:
            access_res = await _check_status(client, logged_in["access"])
            refresh_res = await self._refresh(client, logged_in["refresh"])

        assert hit == [f"session:{jti}", f"session:{jti}"], hit
        assert access_res.status_code == 200, (
            f"HTTP deps did not let the live DB row decide: {access_res.text}"
        )
        assert access_res.json()["user_id"] == user["id"], access_res.text
        TestRefreshRedisStateUnavailable._assert_state_unavailable(refresh_res)
        assert await test_redis_client.get(f"refresh_fail:{user['username']}") is None
        assert not await test_redis_client.exists(f"blacklist:{jti}")
        assert await test_redis_client.get(f"session:{jti}") == str(user["id"])
        assert await self._rows(user["id"]) == rows_before
        assert breaker.current_state is CircuitBreakerState.CLOSED

    @pytest.mark.parametrize("step", ["step2", "step3"])
    async def test_access_503_takes_everything_from_the_class(
        self, client, logged_in, breaker, monkeypatch, step
    ):
        """Change ``AuthStateUnavailable`` and the access token's 503 must follow.

        Same probe as ``TestAuthStateUnavailableSingleSource`` (``/login``) and
        ``test_refresh_takes_everything_from_the_class`` (``/refresh``), for the
        two reads of ``get_current_user`` that raise ``AccessStateUnavailable``.
        """
        assert issubclass(AccessStateUnavailable, AuthStateUnavailable)
        prefix, key = {
            "step2": ("blacklist:", f"blacklist:{logged_in['access_jti']}"),
            "step3": ("user_blacklist:", f"user_blacklist:{logged_in['user']['id']}"),
        }[step]
        monkeypatch.setattr(AuthStateUnavailable, "error_code", "AUTH_STATE_SOURCE_PROBE")
        monkeypatch.setattr(AuthStateUnavailable, "detail", "single-source probe")
        monkeypatch.setattr(AuthStateUnavailable, "retry_after_seconds", 137)

        with _reads_unanswered("connection", prefix, breaker) as hit:
            res = await _check_status(client, logged_in["access"])

        assert hit == [key], hit
        assert res.status_code == 503, res.text
        assert res.json() == {
            "detail": "single-source probe",
            "error_code": "AUTH_STATE_SOURCE_PROBE",
        }, res.text
        assert res.headers.get("retry-after") == "137", dict(res.headers)
        _assert_no_tokens(res)


# =============================================================================
# 13. GÓI D — LƯỢT D1 (kế hoạch bản 3.1 §4 D1.2–D1.6; quyết định owner R82, R84–R97)
# =============================================================================
#
# Mỗi ca canh MỘT bất biến, đo ở tầng nó sống: hash bằng phiên CSDL RIÊNG, khoá Redis bằng client RIÊNG
# (``test_redis_client``), phản hồi qua request THẬT. Link đặt lại lấy THẬT từ ``handle_forgot_password`` (vá
# ``send_password_reset_email_task.delay`` để bắt ``reset_url``), trừ ca ghi "dựng tay". Mọi ca vá
# ``check_password_breached`` — HIBP KHÔNG bị tắt khi chạy test (kế hoạch §6 mục 12).
#
# R2 (bảng câu chữ owner duyệt 26-11): câu "Chưa xử lý được yêu cầu đặt lại mật khẩu. Vui lòng thử lại sau." khi Redis
# không trả lời. Ca cũ ``test_r2_redis_khong_nhan_luot_gianh_ma_dat_lai_thi_tu_choi_cau_tieng_viet`` vá
# ``user_service.redis_client.set`` cho nhánh SET NX với token "tok-r2" — sau D1 nhánh ấy không còn (R90) và "tok-r2"
# dừng ở bước chữ ký. THAY bằng G7 (bước 4, đọc) + G8 (bước 7, tiêu) trên token THẬT: R93 dùng lại ĐÚNG câu R2, giữ
# lớp ``InvalidToken`` / 401.

import asyncio  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

from sqlalchemy import update  # noqa: E402

from app import celery_utils  # noqa: E402
from app.security import verify_password  # noqa: E402
from app.services import zalo_bot_link_service  # noqa: E402
from app.utils.exceptions import InvalidToken  # noqa: E402

RESET_PASSWORD_URL = "/api/auth/reset-password"
CHANGE_PASSWORD_URL = "/api/auth/change-password"
ZALO_LINK_CODE_URL = "/api/zalo-bot/link-code"
#: Câu owner duyệt — ghim NGUYÊN VĂN (không đọc lại từ hằng của mã: lệch câu phải làm ca đỏ).
CAU_R82 = "Liên kết đặt lại mật khẩu không còn hiệu lực. Vui lòng yêu cầu liên kết mới."
CAU_R93 = "Chưa xử lý được yêu cầu đặt lại mật khẩu. Vui lòng thử lại sau."
CAU_R94 = "Không thu hồi được phiên đăng nhập cũ của tài khoản — chưa thay đổi gì, vui lòng thử lại."
CAU_R87 = "Hệ thống đang tạm gián đoạn. Vui lòng thử lại sau ít phút."
MAT_KHAU_A = "DatLaiMoi!2026Aa"
MAT_KHAU_B = "DatLaiMoi!2026Bb"
ZALO_PREFIX = "zalo_bot:link:"


def _redis_eval_failing_on(key_prefix: str, exc_type, calls: list):
    """``_redis_command_failing_on`` cho ``eval``: khoá ĐẦU của script ở ``args[2]`` (``args[0]`` là MÃ script,
    ``args[1]`` là số khoá) — khuôn cũ so ``args[0]`` nên không bao giờ giả được lỗi cho script. Ca dùng nó phải
    ``assert calls`` trước khi kết luận."""
    original = db_module.redis_client.eval

    async def _eval(*args, **kwargs):
        key = args[2] if len(args) > 2 else None
        if isinstance(key, str) and key.startswith(key_prefix):
            calls.append(key)
            raise exc_type("simulated Redis outage")
        return await original(*args, **kwargs)

    return patch.object(db_module.redis_client, "eval", _eval)


async def _cho_ben_kia(hang_rao: "asyncio.Barrier", han: float = 30.0) -> None:
    """Một nhịp hàng rào ``asyncio.Barrier`` có hạn — hết hạn KHÔNG được nuốt: bên kia không tới ⇒ ca ĐỎ.

    Vì sao không nuốt (Codex K6, lượt D1b): ở biến thể "GET rồi SET riêng" (V5) hai bên tới lượt đọc ở bước 7 cách nhau
    MỘT lần ``bcrypt`` cost 15 (bước 6, ``verify_password``) — chạy ĐỒNG BỘ, chặn cả vòng sự kiện. Bên tới trước đứng chờ
    ở hàng rào, bên kia kẹt trong bcrypt; trên runner chậm bcrypt vượt hạn chờ ⇒ nếu hết hạn bị nuốt, bên tới trước đi
    tiếp MỘT MÌNH (đọc rồi ghi xong trước khi bên kia kịp đọc) ⇒ cuộc đua không xảy ra ⇒ chỉ một bên thắng ⇒ ca XANH GIẢ
    (V5 lọt). Nuốt hết giờ nghĩa là "không đo được đua" bị đọc thành "đạt". Nên: (1) hạn rộng (30 s ≫ một lần bcrypt),
    (2) hết hạn / hàng rào vỡ ⇒ ``pytest.fail`` — ca đỏ thật, thông báo nói đúng nguyên nhân.

    Mã ĐÚNG không bị ảnh hưởng: G11 chỉ đi qua hàng rào ở bước 4 (cả hai bên tới nhau không qua bcrypt); Z2 thì mã mới
    không gọi ``get`` trên con trỏ nên hàng rào không bao giờ được chạm. ``Barrier`` dùng lại được qua nhiều nhịp (M8)."""
    try:
        await asyncio.wait_for(hang_rao.wait(), timeout=han)
    except (asyncio.TimeoutError, asyncio.BrokenBarrierError):
        pytest.fail("hàng rào chưa đầy — ca không đo được đua", pytrace=False)


def _hibp(lo=(False, 0)):
    return patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=lo)


async def _cap_link(email: str) -> str:
    """Xin link THẬT (``handle_forgot_password``, phiên CSDL riêng) và trả token trong ``reset_url`` của thư."""
    with patch.object(celery_utils.send_password_reset_email_task, "delay") as thu:
        async with db_module.AsyncSessionLocal() as s:
            await user_service.handle_forgot_password(s, email_in=email)
    assert thu.call_count == 1, "tiền đề: handle_forgot_password không xếp thư"
    return parse_qs(urlparse(thu.call_args.kwargs["reset_url"]).query)["token"][0]


def _the_he_cua(token: str) -> str:
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])["gen"]


def _token_dung_tay(email: str, gen, *, exp_phut: int = 30, khoa: str | None = None) -> str:
    payload = {
        "exp": datetime.now(timezone.utc) + timedelta(minutes=exp_phut),
        "sub": email,
        "scope": "password_reset",
        "gen": gen,
    }
    return jwt.encode(payload, khoa or settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


async def _dat_lai(client: AsyncClient, token: str, mat_khau: str, *, lo=(False, 0)):
    """``POST /api/auth/reset-password`` THẬT (router commit); HIBP và thư xác nhận được vá."""
    client.cookies.clear()
    with _hibp(lo), patch.object(celery_utils.send_password_reset_confirmation_email_task, "delay"):
        return await client.post(RESET_PASSWORD_URL, json={"token": token, "new_password": mat_khau})


async def _hash_cua(user_id: int) -> str:
    async with db_module.AsyncSessionLocal() as s:
        return (
            await s.execute(select(models.User.password_hash).where(models.User.id == user_id))
        ).scalar_one()


async def _dat_trang_thai(user_id: int, trang_thai: str) -> None:
    async with db_module.AsyncSessionLocal() as s:
        await s.execute(update(models.User).where(models.User.id == user_id).values(status=trang_thai))
        await s.commit()


def _tu_choi(res) -> tuple:
    """(HTTP, ``detail``) của một phản hồi."""
    return res.status_code, (res.json().get("detail") if res.content else None)


def _ma_loi(res):
    """``error_code`` của một phản hồi lỗi (``None`` khi không có thân hoặc thân không phải đối tượng JSON). Lớp
    ``InvalidToken`` ⇒ ``"INVALID_TOKEN"``."""
    thanh = res.json() if res.content else None
    return thanh.get("error_code") if isinstance(thanh, dict) else None


async def _dang_nhap(client: AsyncClient, user: dict) -> str:
    client.cookies.clear()
    res = await client.post("/api/auth/login", data={"username": user["username"], "password": user["password"]})
    client.cookies.clear()
    assert res.status_code == 200, res.text
    access = res.cookies.get("access_token")
    assert access, "login did not set the access cookie"
    return access


async def _doi_mat_khau(client: AsyncClient, access: str, cu: str, moi: str):
    """``POST /api/auth/change-password`` chỉ mang cookie ``access_token``; HIBP vá."""
    client.cookies.clear()
    try:
        with _hibp():
            return await client.post(
                CHANGE_PASSWORD_URL,
                json={"old_password": cu, "new_password": moi},
                headers={"Cookie": f"access_token={access}"},
            )
    finally:
        client.cookies.clear()


# --- G12: mô phỏng mã a57c6c70 (đích lùi) bằng hai hàm thuần chép NGUYÊN logic cũ ------------------------------
def _ma_cu_tu_choi(v, token_gen) -> bool:
    """``True`` = mã a57c6c70 TỪ CHỐI link mang ``token_gen`` khi ``reset_gen`` = ``v``.

    Chép NGUYÊN ``user_service.py:1420-1435`` @a57c6c70::

        current_gen = int(current_gen_str) if current_gen_str else None
        if current_gen is not None and token_gen < current_gen: raise InvalidToken(...)
        ... except Exception: raise InvalidToken(...)
    """
    try:
        current_gen = int(v) if v else None
        if current_gen is not None and token_gen < current_gen:
            return True
    except Exception:
        return True
    return False


async def _ma_cu_cap_duoc(test_redis_client, v):
    """Mã a57c6c70 CẤP link mới khi ``reset_gen`` = ``v`` — chép ``user_service.py:1340-1346`` @a57c6c70: MULTI /
    INCR / EXPIRE 1800 / EXEC rồi ``int(results[0])``, chạy trên khoá NHÁP mang ``v`` (TTL 100). Trả ``None`` khi mã cũ
    KHÔNG cấp được (mọi ngoại lệ ⇒ ``:1347-1354`` không gửi thư)."""
    nhap = f"g12_nhap:{uuid.uuid4().hex}"
    await test_redis_client.set(nhap, v, ex=100)
    try:
        pipe = test_redis_client.pipeline(transaction=True)
        pipe.incr(nhap)
        pipe.expire(nhap, 1800)
        results = await pipe.execute()
        return int(results[0])
    except Exception:
        return None
    finally:
        await test_redis_client.delete(nhap)


async def _khang_dinh_lui_an_toan(test_redis_client, v, gen_chuoi: str) -> None:
    """G12 (CHẶN K2 — B-D1i): với giá trị ``v`` mã MỚI để lại sau khi tiêu / huỷ link, mã a57c6c70 (a) từ chối link
    thế hệ chuỗi, (b) từ chối mọi link thế hệ số 1..1000, (c) vẫn CẤP được link mới, (d) ``v`` là số ≥ 10^12."""
    assert _ma_cu_tu_choi(v, gen_chuoi), f"(a) mã cũ NHẬN link thế hệ chuỗi khi reset_gen={v!r}"
    nhan = [k for k in range(1, 1001) if not _ma_cu_tu_choi(v, k)]
    assert not nhan, f"(b) mã cũ NHẬN link thế hệ số {nhan[:5]}… khi reset_gen={v!r}"
    cap = await _ma_cu_cap_duoc(test_redis_client, v)
    assert cap is not None and cap > 10**12, f"(c) mã cũ KHÔNG cấp được link mới khi reset_gen={v!r} (được {cap!r})"
    assert isinstance(v, str) and re.fullmatch(r"\d+", v) and int(v) >= 10**12, f"(d) reset_gen={v!r} không phải số ≥ 10^12"


@pytest.mark.asyncio
@pytest.mark.security
class TestResetLinkGeneration:
    """D1.2 (R82, R85, R90, R92, R93) + R96 + R97 — đường ``POST /api/auth/reset-password`` thật."""

    async def test_g1_evicted_generation_reissued_does_not_revive_old_link(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G1 — T1 thật; ``reset_gen`` bị xoá (mô phỏng evict); xin link lần nữa ⇒ T1 bị 401 R82, hash không đổi.

        Đỏ trên a57c6c70: INCR từ 0 lại ra thế hệ 1 = thế hệ của T1 ⇒ T1 được nhận (B-D1b: thế hệ không suy ra được)."""
        u = regular_user_in_db
        t1 = await _cap_link(u["email"])
        await test_redis_client.delete(f"reset_gen:{u['id']}")
        await _cap_link(u["email"])
        hash_truoc = await _hash_cua(u["id"])

        res = await _dat_lai(client, t1, MAT_KHAU_A)

        assert (_tu_choi(res), await _hash_cua(u["id"])) == ((401, CAU_R82), hash_truoc), res.text

    async def test_g2_used_link_cannot_reset_again(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G2 — T đặt lại THÀNH CÔNG; xoá mọi ``reset_token_used:*`` (no-op sau D1, R90); dùng lại T ⇒ 401 R82, hash giữ
        nguyên hash sau lần 1. Đỏ trên a57c6c70: ``reset_gen`` còn số cũ ⇒ T khớp ⇒ đặt lại lần hai."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        lan_1 = await _dat_lai(client, t, MAT_KHAU_A)
        assert lan_1.status_code == 200, f"tiền đề: lần dùng đầu phải thành công: {lan_1.text}"
        hash_sau_lan_1 = await _hash_cua(u["id"])
        for khoa in [k async for k in test_redis_client.scan_iter(match="reset_token_used:*")]:
            await test_redis_client.delete(khoa)

        res = await _dat_lai(client, t, MAT_KHAU_B)

        assert (_tu_choi(res), await _hash_cua(u["id"])) == ((401, CAU_R82), hash_sau_lan_1), res.text

    async def test_g3_consumed_generation_is_numeric_tombstone_with_new_ttl(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G3 — sau đặt lại thành công: ``reset_gen`` == ``RESET_GEN_TOMBSTONE`` VÀ 1800 < TTL ≤ 1860 (hạn MỚI, R92)."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        res = await _dat_lai(client, t, MAT_KHAU_A)
        assert res.status_code == 200, f"tiền đề: {res.text}"

        khoa = f"reset_gen:{u['id']}"
        gia_tri, ttl = await test_redis_client.get(khoa), await test_redis_client.ttl(khoa)
        assert gia_tri == user_service.RESET_GEN_TOMBSTONE and 1800 < ttl <= 1860, (gia_tri, ttl)

    async def test_g4_absent_generation_rejects_before_same_password_check(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G4 — ``reset_gen`` VẮNG + token dạng mới (dựng tay) + mật khẩu ứng viên = MẬT KHẨU HIỆN TẠI ⇒ 401 R82, KHÔNG
        phải 400 "trùng". Đỏ trên a57c6c70 (vắng ⇒ bỏ qua kiểm ⇒ tới "trùng" ⇒ 400). Mật khẩu hiện tại là cố ý: mật khẩu
        khác thì bước 7 (so-và-ghi-đè trả 0) cũng ra R82 và ca xanh giả dưới biến thể V1."""
        u = regular_user_in_db
        await test_redis_client.delete(f"reset_gen:{u['id']}")
        token = _token_dung_tay(u["email"], secrets.token_urlsafe(16))

        res = await _dat_lai(client, token, u["password"])

        assert _tu_choi(res) == (401, CAU_R82), res.text

    @pytest.mark.parametrize("fault", ["connection", "breaker_open"])
    async def test_g7_generation_unreadable_is_r93_not_reset(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset, fault
    ):
        """G7 — Redis KHÔNG trả lời lệnh đọc ``reset_gen`` (bước 4) ⇒ 401 + câu R2/R93 + ``error_code`` ``INVALID_TOKEN``
        (giữ lớp ``InvalidToken`` — FE / bộ chặn 401 dựa vào mã này), hash không đổi.

        Đỏ trên a57c6c70: ``safe_redis_get`` nuốt lỗi kết nối thành ``None`` ⇒ bỏ qua kiểm ⇒ đặt lại thành công."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        hash_truoc = await _hash_cua(u["id"])

        calls = []
        with ExitStack() as stack:
            if fault == "connection":
                stack.enter_context(_redis_command_failing_on("get", "reset_gen:", RedisConnectionError, calls))
            else:
                redis_breaker_reset.open()
            res = await _dat_lai(client, t, MAT_KHAU_A)
        _reset_redis_breaker(redis_breaker_reset)

        if fault == "connection":
            assert calls, "lệnh GET reset_gen chưa tới Redis — ca không đo gì"
        trang_thai = (_tu_choi(res), _ma_loi(res), await _hash_cua(u["id"]))
        assert trang_thai == ((401, CAU_R93), "INVALID_TOKEN", hash_truoc), res.text

    async def test_g8_consume_unanswered_is_r93_and_link_untouched(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """G8 — Redis không trả lời lệnh TIÊU (so-và-ghi-đè, bước 7) ⇒ 401 + câu R2/R93 + ``error_code``
        ``INVALID_TOKEN``; hash không đổi; ``reset_gen`` vẫn == thế hệ của link. Đỏ trên a57c6c70 ở ``assert calls`` —
        đúng lý do: mã cũ không có bước tiêu bằng script."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        gen = _the_he_cua(t)
        hash_truoc = await _hash_cua(u["id"])

        calls = []
        with _redis_eval_failing_on("reset_gen:", RedisConnectionError, calls):
            res = await _dat_lai(client, t, MAT_KHAU_A)

        assert calls, "script tiêu link chưa được gọi"
        trang_thai = (
            _tu_choi(res), _ma_loi(res), await _hash_cua(u["id"]), await test_redis_client.get(f"reset_gen:{u['id']}")
        )
        assert trang_thai == ((401, CAU_R93), "INVALID_TOKEN", hash_truoc, gen), res.text

    async def test_g10_same_password_rejection_does_not_burn_link(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G10 — mật khẩu = mật khẩu hiện tại ⇒ 400 "must be different"; CÙNG link với mật khẩu khác ⇒ THÀNH CÔNG.
        Đỏ trên a57c6c70: SET NX đã đốt link ⇒ lần hai "already been used"."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        lan_1 = await _dat_lai(client, t, u["password"])
        assert lan_1.status_code == 400 and "must be different" in lan_1.json()["detail"], lan_1.text

        res = await _dat_lai(client, t, MAT_KHAU_A)

        assert res.status_code == 200, res.text

    async def test_g11_concurrent_use_of_one_link_exactly_one_wins(
        self, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G11 (đua, B-D1c) — hai ``reset_password`` cùng T, HAI ``AsyncSession`` riêng; hàng rào ``asyncio.Barrier(2)``
        bọc ``redis_client.get`` của ``reset_gen:`` buộc CẢ HAI đọc thế hệ (bước 4) trước khi bên nào tiêu (bước 7) ⇒
        đúng MỘT thành công, bên kia R82; hash = mật khẩu bên thắng.

        Khoá bất biến MỚI (so-và-ghi-đè nguyên tử) — không cần đỏ-trước. Biến thể V5 (GET rồi SET riêng) ⇒ cả hai thắng."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        get_goc = db_module.redis_client.get

        async def _get(*args, **kwargs):
            key = args[0] if args else None
            if not (isinstance(key, str) and key.startswith("reset_gen:")):
                return await get_goc(*args, **kwargs)
            # Hai nhịp: cả hai cùng tới lệnh đọc, cả hai ĐỌC XONG, rồi mới trả kết quả — bên tới sau không kịp đọc rồi
            # ghi trước khi bên kia đọc (mỗi lượt đọc reset_gen đều qua đây, kể cả lượt đọc của biến thể GET-rồi-SET).
            await _cho_ben_kia(hang_rao)
            gia_tri = await get_goc(*args, **kwargs)
            await _cho_ben_kia(hang_rao)
            return gia_tri

        hang_rao = asyncio.Barrier(2)

        async def _mot_luot(mat_khau: str):
            async with db_module.AsyncSessionLocal() as s:
                try:
                    await user_service.reset_password(s, token=t, new_password=mat_khau)
                except InvalidToken as loi:
                    await s.rollback()
                    return ("tu_choi", loi.detail)
                await s.commit()
                return ("thang", mat_khau)

        with patch.object(db_module.redis_client, "get", _get), _hibp():
            ket_qua = await asyncio.gather(_mot_luot(MAT_KHAU_A), _mot_luot(MAT_KHAU_B))

        thang = [k for k in ket_qua if k[0] == "thang"]
        tu_choi = [k for k in ket_qua if k[0] == "tu_choi"]
        assert len(thang) == 1 and tu_choi == [("tu_choi", CAU_R82)], ket_qua
        assert verify_password(thang[0][1], await _hash_cua(u["id"])), "hash không phải mật khẩu của bên thắng"

    async def test_g12_old_code_rejects_used_link_and_still_issues_new_one(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G12 (CHẶN K2, B-D1i) — sau đặt lại thành công, giá trị ``reset_gen`` để lại làm mã a57c6c70 (đích lùi) từ chối
        mọi link cấp trước đó (chuỗi lẫn số) mà vẫn cấp được link mới. Đỏ trên a57c6c70 (v = số INCR nhỏ ⇒ (b)) và trên
        bản 2 (xoá ⇒ (a))."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        gen = _the_he_cua(t)
        res = await _dat_lai(client, t, MAT_KHAU_A)
        assert res.status_code == 200, f"tiền đề: {res.text}"

        await _khang_dinh_lui_an_toan(test_redis_client, await test_redis_client.get(f"reset_gen:{u['id']}"), gen)

    async def test_g13_breached_checked_before_same_password(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G13 (B-D1j) — HIBP báo lộ + mật khẩu ứng viên = mật khẩu HIỆN TẠI ⇒ 400 "data breaches" (không phải "must be
        different": người cầm link không dò được mật khẩu hiện tại); link không bị tiêu. Đỏ trên a57c6c70 ("trùng" trước)."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        gen = _the_he_cua(t)

        res = await _dat_lai(client, t, u["password"], lo=(True, 5))

        chi_tiet = res.json().get("detail", "")
        trang_thai = (res.status_code, "data breaches" in chi_tiet, await test_redis_client.get(f"reset_gen:{u['id']}"))
        assert trang_thai == (400, True, gen), res.text

    async def test_g16_new_link_overwrites_live_generation_without_clearing_key(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G16 (SỬA 1 của Codex K1, lượt D1b) — đường CẤP phải GHI ĐÈ thế hệ đang SỐNG: xin T1, rồi xin T2 mà KHÔNG xoá
        khoá giữa chừng ⇒ đặt lại bằng T1: 401 câu R82 và hash không đổi; đặt lại bằng T2: thành công (hash = mật khẩu
        mới). Bất biến: link xin SAU thay link xin TRƯỚC.

        G1 xoá ``reset_gen`` trước khi xin lại (mô phỏng bị đẩy ra) nên KHÔNG bắt biến thể cấp bằng ``SET NX`` / "giữ
        thế hệ đang sống" — thế hệ T1 còn nguyên, T2 mang thế hệ khác ⇒ T1 dùng được, T2 bị từ chối. Ca này bắt."""
        u = regular_user_in_db
        t1 = await _cap_link(u["email"])
        t2 = await _cap_link(u["email"])
        assert _the_he_cua(t1) != _the_he_cua(t2), "tiền đề: hai lần xin phải mang hai thế hệ khác nhau"
        hash_truoc = await _hash_cua(u["id"])

        lan_t1 = await _dat_lai(client, t1, MAT_KHAU_A)
        hash_sau_t1 = await _hash_cua(u["id"])
        lan_t2 = await _dat_lai(client, t2, MAT_KHAU_B)

        ket_qua = (
            _tu_choi(lan_t1),
            hash_sau_t1 == hash_truoc,
            lan_t2.status_code,
            verify_password(MAT_KHAU_B, await _hash_cua(u["id"])),
        )
        assert ket_qua == ((401, CAU_R82), True, 200, True), (lan_t1.text, lan_t2.text)

    async def test_g17_new_link_right_after_successful_reset_is_usable(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G17 (SỬA 1) — đặt lại THÀNH CÔNG bằng T (khoá giữ DẤU SỐ) ⇒ xin link mới T' NGAY ⇒ đặt lại bằng T' thành công.

        Đây là tiền đề của R92 "xin link mới được ngay" cho mã mới: đường cấp phải đè được cả DẤU, không chỉ thế hệ
        chữ. Cấp bằng ``SET NX`` hoặc "không đè dấu" ⇒ T' mang thế hệ mới còn khoá vẫn giữ dấu ⇒ R82 (người dùng bị
        chặn ~31 phút sau mỗi lần dùng link)."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        lan_1 = await _dat_lai(client, t, MAT_KHAU_A)
        assert lan_1.status_code == 200, f"tiền đề: lần đặt lại đầu phải thành công: {lan_1.text}"
        gia_tri = await test_redis_client.get(f"reset_gen:{u['id']}")
        assert gia_tri == user_service.RESET_GEN_TOMBSTONE, f"tiền đề: khoá phải đang giữ dấu, đang giữ {gia_tri!r}"

        t_moi = await _cap_link(u["email"])
        res = await _dat_lai(client, t_moi, MAT_KHAU_B)

        assert (res.status_code, verify_password(MAT_KHAU_B, await _hash_cua(u["id"]))) == (200, True), res.text

    async def test_g17b_new_link_right_after_self_change_is_usable(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """G17b (SỬA 1) — như G17 nhưng dấu do TỰ ĐỔI mật khẩu để lại (R89, như P1; khoá giữ dấu dù trước đó chưa có link
        nào) ⇒ xin link mới ⇒ đặt lại bằng link ấy thành công. Cùng đường cấp với G17, khác nguồn của dấu:
        ``cancel_password_reset_links`` (huỷ vô điều kiện) thay vì bước tiêu của ``reset_password``."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        doi = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)
        assert doi.status_code == 204, f"tiền đề: tự đổi mật khẩu phải thành công: {doi.text}"
        gia_tri = await test_redis_client.get(f"reset_gen:{u['id']}")
        assert gia_tri == user_service.RESET_GEN_TOMBSTONE, f"tiền đề: khoá phải đang giữ dấu, đang giữ {gia_tri!r}"

        t = await _cap_link(u["email"])
        res = await _dat_lai(client, t, MAT_KHAU_B)

        assert (res.status_code, verify_password(MAT_KHAU_B, await _hash_cua(u["id"]))) == (200, True), res.text

    @pytest.mark.parametrize("kieu", ["het_han", "sai_chu_ky"])
    async def test_r96_step1_expired_or_forged_link_is_r82(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, kieu
    ):
        """R96 bước 1 — link hết hạn / sai chữ ký ⇒ 401 câu R82 (trước: câu tiếng Anh "Could not validate credentials…")."""
        u = regular_user_in_db
        gen = secrets.token_urlsafe(16)
        await test_redis_client.set(f"reset_gen:{u['id']}", gen, ex=1800)
        token = (
            _token_dung_tay(u["email"], gen, exp_phut=-5)
            if kieu == "het_han"
            else _token_dung_tay(u["email"], gen, khoa="khoa-ky-gia-mao-d1-r96-khong-phai-khoa-that")
        )

        res = await _dat_lai(client, token, MAT_KHAU_A)

        assert _tu_choi(res) == (401, CAU_R82), res.text

    async def test_r96_step3_unknown_account_is_r82_not_404(self, client, clear_redis_keys, setup_test_database):
        """R96 bước 3 — link HỢP LỆ mà không thấy tài khoản ⇒ 401 câu R82 (trước: 404 "User associated with this token
        not found.")."""
        token = _token_dung_tay("khong-co-tai-khoan-d1@example.com", secrets.token_urlsafe(16))

        res = await _dat_lai(client, token, MAT_KHAU_A)

        assert _tu_choi(res) == (401, CAU_R82), res.text

    @pytest.mark.parametrize("trang_thai", ["inactive", "locked"])
    async def test_r97_non_active_account_is_refused_r82(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, trang_thai
    ):
        """R97 — tài khoản có trạng thái KHÔNG hoạt động (cùng vị từ cổng đăng nhập) ⇒ 401 R82, mật khẩu không đổi."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        await _dat_trang_thai(u["id"], trang_thai)
        hash_truoc = await _hash_cua(u["id"])

        res = await _dat_lai(client, t, MAT_KHAU_A)

        assert (_tu_choi(res), await _hash_cua(u["id"])) == ((401, CAU_R82), hash_truoc), res.text

    async def test_r97_refusal_does_not_consume_link(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """R97 — từ chối vì trạng thái KHÔNG tiêu link: ``reset_gen`` vẫn == thế hệ của link (biến thể "kiểm trạng thái
        SAU bước tiêu" ⇒ ĐỎ ở đây, ca trên vẫn xanh)."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        gen = _the_he_cua(t)
        await _dat_trang_thai(u["id"], "inactive")

        res = await _dat_lai(client, t, MAT_KHAU_A)

        assert (res.status_code, await test_redis_client.get(f"reset_gen:{u['id']}")) == (401, gen), res.text

    async def test_r97_control_temporary_lockout_can_still_reset(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """Đối chứng R97 — khoá TẠM do sai mật khẩu (``account_lockout:{username}``, không đổi ``user.status``) KHÔNG chặn
        đặt lại: đặt lại là đường người dùng tự gỡ khoá ấy."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        await test_redis_client.set(f"account_lockout:{u['username']}", "1", ex=900)

        res = await _dat_lai(client, t, MAT_KHAU_A)

        assert res.status_code == 200, res.text


@pytest.mark.asyncio
@pytest.mark.security
class TestCancelResetLinksOnPasswordChange:
    """D1.3 (R89, R92, R94) — đường TỰ đổi mật khẩu. Đường Quản trị đặt (P4, P5) ở
    ``tests/security/test_session_revocation.py`` cạnh nhóm F154."""

    async def test_p1_self_change_kills_outstanding_link(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """P1 — T thật; đăng nhập; đổi mật khẩu 204 ⇒ T bị 401 R82; hash = hash sau khi đổi."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        access = await _dang_nhap(client, u)
        doi = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)
        assert doi.status_code == 204, f"tiền đề: {doi.text}"
        hash_sau_doi = await _hash_cua(u["id"])

        res = await _dat_lai(client, t, MAT_KHAU_B)

        assert (_tu_choi(res), await _hash_cua(u["id"])) == ((401, CAU_R82), hash_sau_doi), res.text

    async def test_p2_self_change_leaves_numeric_tombstone(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """P2 — sau đổi mật khẩu 204: ``reset_gen`` == dấu, 1800 < TTL ≤ 1860, và giá trị ấy làm mã a57c6c70 từ chối
        link cũ mà vẫn cấp link mới (G12 (a)–(d))."""
        u = regular_user_in_db
        gen = _the_he_cua(await _cap_link(u["email"]))
        access = await _dang_nhap(client, u)
        doi = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)
        assert doi.status_code == 204, f"tiền đề: {doi.text}"

        khoa = f"reset_gen:{u['id']}"
        gia_tri, ttl = await test_redis_client.get(khoa), await test_redis_client.ttl(khoa)
        assert gia_tri == user_service.RESET_GEN_TOMBSTONE and 1800 < ttl <= 1860, (gia_tri, ttl)
        await _khang_dinh_lui_an_toan(test_redis_client, gia_tri, gen)

    async def test_p3_cancel_unconfirmed_refuses_change_r94(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """P3 (B-D1l) — ``SET reset_gen:*`` lỗi ⇒ 503 ``SERVICE_UNAVAILABLE`` + câu R94 nguyên văn; hash không đổi; phiên
        của người dùng KHÔNG bị thu hồi."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        hash_truoc = await _hash_cua(u["id"])
        phien_truoc = await _live_session_count(u["id"])

        calls = []
        with _redis_command_failing_on("set", "reset_gen:", RedisConnectionError, calls):
            res = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)

        assert calls, "lệnh SET reset_gen chưa tới Redis — ca không đo gì"
        ma = res.json().get("error_code") if res.content else None
        assert (res.status_code, ma, _tu_choi(res)[1]) == (503, "SERVICE_UNAVAILABLE", CAU_R94), res.text
        assert (await _hash_cua(u["id"]), await _live_session_count(u["id"])) == (hash_truoc, phien_truoc)

    async def test_p6_rejected_change_does_not_touch_link(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """P6 (B-D1m) — tự đổi với mật khẩu cũ SAI ⇒ 400; ``reset_gen`` giữ nguyên thế hệ của link."""
        u = regular_user_in_db
        gen = _the_he_cua(await _cap_link(u["email"]))
        access = await _dang_nhap(client, u)

        res = await _doi_mat_khau(client, access, "Sai-Mat-Khau-Cu!2026", MAT_KHAU_A)

        assert (res.status_code, await test_redis_client.get(f"reset_gen:{u['id']}")) == (400, gen), res.text

    async def test_p7_cancel_writes_tombstone_even_when_key_absent(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """P7 — khoá ``reset_gen`` VẮNG ⇒ tự đổi 204 ⇒ khoá == dấu (ghi VÔ ĐIỀU KIỆN; biến thể ``SET … XX`` ⇒ đỏ)."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        await test_redis_client.delete(f"reset_gen:{u['id']}")

        res = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)

        trang_thai = (res.status_code, await test_redis_client.get(f"reset_gen:{u['id']}"))
        assert trang_thai == (204, user_service.RESET_GEN_TOMBSTONE), res.text


@pytest.mark.asyncio
@pytest.mark.security
class TestStrictRedisWritesD1:
    """Helper ghi / xoá / so-và-ghi-đè nghiêm của ``app/database.py`` (L7, G15) — cùng khuôn ``TestStrictRedisReads``."""

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_l7_delete_client_error_raises_unavailable(
        self, clear_redis_keys, redis_breaker_reset, exc_type
    ):
        """L7 — lỗi kết nối / hết giờ ở ``DEL`` ⇒ ``RedisUnavailableError`` (không phải ``0``), đi qua breaker."""
        calls = []
        with _redis_command_failing_on("delete", "user_blacklist:", exc_type, calls):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_delete_or_raise("user_blacklist:l7-probe", "auth.user_blacklist")

        assert calls
        assert redis_breaker_reset.fail_counter == 1, "lệnh xoá không đi qua breaker"

    async def test_l7_delete_breaker_open_raises_unavailable(self, clear_redis_keys, redis_breaker_reset):
        redis_breaker_reset.open()
        with pytest.raises(db_module.RedisUnavailableError):
            await db_module.redis_delete_or_raise("user_blacklist:l7-probe", "auth.user_blacklist")

    async def test_l7_delete_answered_count_is_a_value(self, clear_redis_keys, test_redis_client, redis_breaker_reset):
        """"Redis TRẢ LỜI: không có khoá" ⇒ ``0`` (giá trị, không phải lỗi); có khoá ⇒ ``1``."""
        khoa = "user_blacklist:l7-probe"
        vang = await db_module.redis_delete_or_raise(khoa, "auth.user_blacklist")
        await test_redis_client.set(khoa, "x", ex=60)
        co = await db_module.redis_delete_or_raise(khoa, "auth.user_blacklist")
        assert (vang, co, await test_redis_client.exists(khoa)) == (0, 1, 0)

    @pytest.mark.parametrize("ket_qua", [None, 0, 1, "OK", False], ids=["none", "zero", "one", "ok_str", "false"])
    async def test_g15_set_result_other_than_true_is_unavailable(self, redis_breaker_reset, ket_qua):
        """G15 — ``SET`` trả bất cứ gì KHÁC ``True`` ⇒ ``RedisUnavailableError`` (không coi là đã ghi)."""

        async def _set(*args, **kwargs):
            return ket_qua

        with patch.object(db_module.redis_client, "set", _set):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_set_or_raise("g15:probe", "v", 60, "test.label")

    @pytest.mark.parametrize(
        "ket_qua", [2, -1, "1", None, True], ids=["hai", "am_mot", "chuoi_mot", "none", "true"]
    )
    async def test_g15_compare_and_set_result_outside_0_1_is_unavailable(self, redis_breaker_reset, ket_qua):
        """G15 — so-và-ghi-đè trả ngoài ``{0, 1}`` kiểu ``int`` ⇒ ``RedisUnavailableError`` (không phải "đã tiêu")."""

        async def _eval(*args, **kwargs):
            return ket_qua

        with patch.object(db_module.redis_client, "eval", _eval):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_compare_and_set_or_raise("g15:probe", "a", "b", 60, "test.label")

    @pytest.mark.parametrize("ket_qua", [2, "1", None, True], ids=["hai", "chuoi_mot", "none", "true"])
    async def test_swap_link_code_result_outside_domain_is_unavailable(self, redis_breaker_reset, ket_qua):
        """Cùng hợp đồng cho script đổi mã Zalo: ngoài ``{1, 0, -1}`` kiểu ``int`` ⇒ ``RedisUnavailableError``."""

        async def _eval(*args, **kwargs):
            return ket_qua

        with patch.object(db_module.redis_client, "eval", _eval):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_swap_link_code_or_raise(
                    f"{ZALO_PREFIX}user:1", f"{ZALO_PREFIX}ABC123", "ABC123", "1", 600, ZALO_PREFIX, "test.label"
                )


async def _ma_song_cua(test_redis_client, user_id) -> list:
    """Các mã liên kết Zalo ĐANG SỐNG mang giá trị ``user_id`` (quét bằng client riêng, bỏ khoá con trỏ)."""
    ra = []
    async for khoa in test_redis_client.scan_iter(match=f"{ZALO_PREFIX}*"):
        if khoa.startswith(f"{ZALO_PREFIX}user:"):
            continue
        if await test_redis_client.get(khoa) == str(user_id):
            ra.append(khoa[len(ZALO_PREFIX):])
    return sorted(ra)


async def _tao_ma_zalo(client: AsyncClient, access: str):
    client.cookies.clear()
    try:
        return await client.post(ZALO_LINK_CODE_URL, headers={"Cookie": f"access_token={access}"})
    finally:
        client.cookies.clear()


@pytest.mark.asyncio
@pytest.mark.security
class TestZaloLinkCodeSwap:
    """D1.5 (R84, R87) — đổi mã liên kết Zalo NGUYÊN TỬ bằng một script (``redis_swap_link_code_or_raise``)."""

    _UID = 880001

    async def test_m7_fakeredis_runs_string_match_and_key_outside_keys(self, clear_redis_keys, test_redis_client):
        """M7 (kế hoạch §4 D1.0 — điểm DUY NHẤT phải chạy thử): fakeredis + lupa chạy ``string.match`` và cho script ghi
        khoá KHÔNG khai trong ``KEYS`` — hai thứ script đổi mã (Z1–Z6) và công cụ lùi (LT1–LT3) dựa vào."""
        script = (
            "if string.match(ARGV[1], '^[A-Z0-9][A-Z0-9]$') then "
            "redis.call('SET', ARGV[2] .. ARGV[1], 'x', 'EX', 60) return 1 end return 0"
        )
        khop = await test_redis_client.eval(script, 0, "A1", "m7_ngoai:")
        khong_khop = await test_redis_client.eval(script, 0, "a:", "m7_ngoai:")
        assert (khop, khong_khop, await test_redis_client.get("m7_ngoai:A1")) == (1, 0, "x")

    async def test_z1_regenerate_revokes_previous_code(self, clear_redis_keys, test_redis_client):
        """Z1 — tạo A rồi B ⇒ ``…:A`` vắng, ``…:B`` = u, con trỏ = B."""
        a, _ = await zalo_bot_link_service.generate_link_code(None, self._UID)
        b, _ = await zalo_bot_link_service.generate_link_code(None, self._UID)

        con_tro = await test_redis_client.get(f"{ZALO_PREFIX}user:{self._UID}")
        assert a != b and (await _ma_song_cua(test_redis_client, self._UID), con_tro) == ([b], b)

    async def test_z2_concurrent_generation_leaves_one_live_code(self, clear_redis_keys, test_redis_client):
        """Z2 (đua, B-D1f) — hai lượt đồng thời cho u; hàng rào ``asyncio.Barrier(2)`` bọc ``redis_client.get`` của con
        trỏ ⇒ đúng MỘT mã sống của u và nó là mã con trỏ trỏ tới. Mã cũ (đọc con trỏ bằng lệnh riêng) ⇒ 2 mã ⇒ đỏ; mã
        mới không gọi ``get`` ⇒ hàng rào không chặn ai."""
        con_tro_khoa = f"{ZALO_PREFIX}user:{self._UID}"
        hang_rao = asyncio.Barrier(2)
        get_goc = db_module.redis_client.get

        async def _get(*args, **kwargs):
            if not (args and args[0] == con_tro_khoa):
                return await get_goc(*args, **kwargs)
            await _cho_ben_kia(hang_rao)
            gia_tri = await get_goc(*args, **kwargs)
            await _cho_ben_kia(hang_rao)
            return gia_tri

        with patch.object(db_module.redis_client, "get", _get):
            await asyncio.gather(
                zalo_bot_link_service.generate_link_code(None, self._UID),
                zalo_bot_link_service.generate_link_code(None, self._UID),
            )

        song = await _ma_song_cua(test_redis_client, self._UID)
        assert len(song) == 1 and song == [await test_redis_client.get(con_tro_khoa)], song

    async def test_z3_script_unanswered_is_503_r87(
        self, client, regular_user_in_db, clear_redis_keys, redis_breaker_reset
    ):
        """Z3 (B-D1g, R87) — script đổi mã không được Redis trả lời ⇒ ``POST /api/zalo-bot/link-code`` 503
        ``SERVICE_UNAVAILABLE`` + câu gián đoạn chung."""
        access = await _dang_nhap(client, regular_user_in_db)
        calls = []
        with _redis_eval_failing_on(ZALO_PREFIX, RedisConnectionError, calls):
            res = await _tao_ma_zalo(client, access)

        assert calls, "script đổi mã chưa được gọi"
        assert (res.status_code, res.json()) == (503, {"detail": CAU_R87, "error_code": "SERVICE_UNAVAILABLE"}), res.text

    async def test_z4_script_unanswered_leaves_no_new_code(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Z4 (B-D1g) — như Z3 ⇒ không có mã mới nào mang giá trị u (không để mã sống thiếu con trỏ)."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        calls = []
        with _redis_eval_failing_on(ZALO_PREFIX, RedisConnectionError, calls):
            res = await _tao_ma_zalo(client, access)

        assert calls and res.status_code >= 500, res.text
        assert await _ma_song_cua(test_redis_client, u["id"]) == []

    async def test_z5_malformed_pointer_never_deletes_foreign_key(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client
    ):
        """Z5 (B-D1h) — con trỏ của u = ``"user:999"`` và có khoá ``zalo_bot:link:user:999`` của người khác ⇒ 503, khoá
        người khác CÒN. Mã cũ xoá ``zalo_bot:link:<con trỏ>`` bất kể dạng ⇒ đỏ."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        await test_redis_client.set(f"{ZALO_PREFIX}user:{u['id']}", "user:999", ex=600)
        await test_redis_client.set(f"{ZALO_PREFIX}user:999", "QQQQQQ", ex=600)

        res = await _tao_ma_zalo(client, access)

        assert (res.status_code, await test_redis_client.get(f"{ZALO_PREFIX}user:999")) == (503, "QQQQQQ"), res.text

    async def test_z6_collision_never_takes_over_foreign_code(self, clear_redis_keys, test_redis_client):
        """Z6 — mã sinh ra TRÙNG ``zalo_bot:link:XXXXXX`` của người khác (ép ``secrets.choice``) ⇒ khoá người khác còn
        nguyên VÀ con trỏ của u không trỏ tới nó (biến thể "ghi con trỏ trước kiểm trùng" ⇒ đỏ)."""
        await test_redis_client.set(f"{ZALO_PREFIX}XXXXXX", "777777", ex=600)
        chuoi = iter("XXXXXX" + "YYYYYY")

        with patch.object(zalo_bot_link_service, "secrets", SimpleNamespace(choice=lambda _bang: next(chuoi))):
            ma, _ = await zalo_bot_link_service.generate_link_code(None, self._UID)

        con_tro = await test_redis_client.get(f"{ZALO_PREFIX}user:{self._UID}")
        assert (ma, await test_redis_client.get(f"{ZALO_PREFIX}XXXXXX"), con_tro) == ("YYYYYY", "777777", "YYYYYY")


@pytest.mark.asyncio
@pytest.mark.security
class TestD5OperationalRefusalOnD1Paths:
    """Gói D D5 nối D1 (B-D5c): Redis TỪ CHỐI vì lý do vận hành ở các helper nghiêm của D1 ⇒ đúng HỢP ĐỒNG của từng nơi
    gọi (R87, R93, R94), không phải 500. Đường request THẬT (router commit); hash đo bằng phiên CSDL riêng."""

    async def test_d5_17_link_code_script_misconf_is_503_r87(
        self, client, regular_user_in_db, clear_redis_keys, redis_breaker_reset
    ):
        """D5-17 (R87) — script đổi mã liên kết Zalo bị MISCONF ⇒ ``POST /api/zalo-bot/link-code`` 503
        ``SERVICE_UNAVAILABLE`` + câu gián đoạn chung (trước D5: ``ResponseError`` lọt ⇒ 500)."""
        access = await _dang_nhap(client, regular_user_in_db)
        calls = []
        with _redis_eval_failing_on(ZALO_PREFIX, _d5_loi_redis(_D5_MISCONF), calls):
            res = await _tao_ma_zalo(client, access)

        assert calls, "script đổi mã chưa được gọi"
        assert (res.status_code, res.json()) == (503, {"detail": CAU_R87, "error_code": "SERVICE_UNAVAILABLE"}), res.text

    async def test_d5_18_consume_readonly_is_r93_not_500(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D5-18 (R93) — lệnh TIÊU link (so-và-ghi-đè, bước 7) bị READONLY ⇒ 401 + câu R2/R93 + ``INVALID_TOKEN``, hash
        không đổi (trước D5: ``ReadOnlyError`` lọt ⇒ 500)."""
        u = regular_user_in_db
        t = await _cap_link(u["email"])
        hash_truoc = await _hash_cua(u["id"])
        calls = []
        with _redis_eval_failing_on("reset_gen:", _d5_loi_redis(_D5_READONLY), calls):
            res = await _dat_lai(client, t, MAT_KHAU_A)

        assert calls, "script tiêu link chưa được gọi"
        assert (_tu_choi(res), _ma_loi(res), await _hash_cua(u["id"])) == ((401, CAU_R93), "INVALID_TOKEN", hash_truoc), (
            res.text
        )

    async def test_d5_25_cancel_link_misconf_refuses_change_r94(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D5-25 (R94) — ``SET reset_gen:*`` (huỷ link khi tự đổi mật khẩu) bị MISCONF ⇒ ``/api/auth/change-password`` 503
        ``SERVICE_UNAVAILABLE`` + câu R94, mật khẩu KHÔNG đổi (trước D5: ``ResponseError`` lọt ⇒ 500)."""
        u = regular_user_in_db
        access = await _dang_nhap(client, u)
        hash_truoc = await _hash_cua(u["id"])
        calls = []
        with _redis_command_failing_on("set", "reset_gen:", _d5_loi_redis(_D5_MISCONF), calls):
            res = await _doi_mat_khau(client, access, u["password"], MAT_KHAU_A)

        assert calls, "lệnh SET reset_gen chưa tới Redis — ca không đo gì"
        thay = (res.status_code, _ma_loi(res), _tu_choi(res)[1], await _hash_cua(u["id"]))
        assert thay == (503, "SERVICE_UNAVAILABLE", CAU_R94, hash_truoc), res.text


# =============================================================================
# GÓI D LƯỢT D2 — BỘ ĐẾM NGUYÊN TỬ (R2 + R5; R106–R109)
# =============================================================================
#
# Bất biến (kế hoạch bản 3.1 §4 D2):
#   B-D2a mỗi lần sai đếm đúng một lần, kể cả N request đồng thời (ca ĐUA: Redis THẬT,
#         ``tests/integration/test_failure_counter_real_redis.py`` — D2-1, D2-5);
#   B-D2b khoá đếm luôn có TTL dương sau mỗi lần ghi (tự chữa khoá cũ không TTL) — D2-2, D2-8..10;
#   B-D2c chạm ngưỡng ⇒ đặt khoá VÀ xoá bộ đếm trong CÙNG script — D2-3;
#   B-D2d ``/login`` không chứng minh được việc đếm ⇒ 503 (R107) — D2-4, D2-4b; ``/verify-mfa`` giữ 401 (R108) — D2-7;
#   B-D2e đọc ``refresh_fail`` không được ⇒ 503 ``RefreshStateUnavailable`` — D2-6.
# Mỗi ca MỘT bất biến. Lỗi tiêm vào SCRIPT bằng ``_redis_eval_failing_on`` (khoá ở ``args[2]``) và mọi ca dùng nó
# ``assert calls`` trước khi kết luận (khuôn ``args[0]`` cũ không bao giờ bắn cho ``eval``).

import inspect  # noqa: E402

from app.routers import zalo_bot_link as zalo_link_router  # noqa: E402
from app.routers import zalo_bot_webhooks as zalo_webhook_router  # noqa: E402
from app.services import notification_dispatcher  # noqa: E402
from app.utils.exceptions import FailedLoginAttemptUnrecorded  # noqa: E402
from tests.fixtures.mfa_tokens import mfa_token_nhu_login  # noqa: E402

#: Sự kiện log của lượt đọc NGHIÊM ``refresh_fail`` (B-D2e) — lượt đọc Redis ĐẦU TIÊN của ``/refresh``.
REFRESH_FAIL_DEFERRED_EVENT = "Refresh deferred: refresh failure counter unreadable"
REFRESH_URL_D2 = "/api/auth/refresh"


async def _d2_dang_nhap_lay_refresh(client: AsyncClient, user: dict) -> str:
    client.cookies.clear()
    res = await client.post(LOGIN_URL, data={"username": user["username"], "password": user["password"]})
    client.cookies.clear()
    assert res.status_code == 200, res.text
    refresh = res.cookies.get("refresh_token")
    assert refresh, "login did not set the refresh cookie"
    return refresh


async def _d2_lam_moi(client: AsyncClient, refresh: str):
    client.cookies.clear()
    try:
        return await client.post(REFRESH_URL_D2, headers={"Cookie": f"refresh_token={refresh}"})
    finally:
        client.cookies.clear()


def _d2_eval_tra_ve(key_prefix: str, gia_tri, calls: list):
    """``eval`` của khoá ``key_prefix…`` TRẢ ``gia_tri`` (Redis "trả lời" một thứ không diễn giải được); khoá khác chạy
    thật. Hàm ``async def`` thường, không Mock (Mock đi vòng breaker)."""
    original = db_module.redis_client.eval

    async def _eval(*args, **kwargs):
        key = args[2] if len(args) > 2 else None
        if isinstance(key, str) and key.startswith(key_prefix):
            calls.append(key)
            return gia_tri
        return await original(*args, **kwargs)

    return patch.object(db_module.redis_client, "eval", _eval)


@pytest.mark.asyncio
@pytest.mark.security
class TestAtomicFailureCountersD2:
    """Gói D D2 — phần KHÔNG đua (fakeredis + lupa chạy được ``EVAL``; ca M7 của D1 khoá điều đó)."""

    # --- hợp đồng gọi: mỗi nơi gọi PHẢI tự chọn /login (R107) hay /verify-mfa (R108) -------------------------

    async def test_d2_record_failed_attempt_requires_explicit_fail_closed(self):
        """``fail_closed`` là tham số CHỈ-TỪ-KHOÁ, KHÔNG mặc định ⇒ nơi gọi mới không thể vô tình rơi vào một trong hai
        chế độ (hai nơi gọi hôm nay: ``/login`` ``True``, ``/verify-mfa`` ``False`` — D2-4 / D2-7 khoá hành vi)."""
        from app.security.account_lockout import AccountLockoutService

        tham_so = inspect.signature(AccountLockoutService.record_failed_attempt).parameters["fail_closed"]

        assert (tham_so.kind, tham_so.default) == (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty)

    # --- B-D2b / B-D2c trên đường /login thật ----------------------------------------------------------------

    async def test_d2_2_login_counter_without_ttl_gets_ttl_after_one_failure(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-2 (B-D2b) — ``login_attempts:u`` có sẵn KHÔNG hạn ⇒ sau MỘT lần sai mật khẩu: hạn dương ≤ cửa sổ."""
        user = regular_user_in_db
        khoa = f"login_attempts:{user['username']}"
        await test_redis_client.set(khoa, "2")
        assert await test_redis_client.ttl(khoa) == -1, "tiền đề: khoá đếm không hạn"

        res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert res.status_code == 401, res.text
        assert 0 < await test_redis_client.ttl(khoa) <= settings.ACCOUNT_LOCKOUT_WINDOW_MINUTES * 60

    async def test_d2_3_reaching_threshold_locks_and_clears_counter_in_one_script(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-3 (B-D2c) — lần sai thứ ``MAX`` ⇒ ``account_lockout:u`` có hạn ≈ thời lượng khoá VÀ ``login_attempts:u``
        vắng."""
        user = regular_user_in_db
        khoa_dem, khoa_khoa = f"login_attempts:{user['username']}", f"account_lockout:{user['username']}"
        await test_redis_client.set(khoa_dem, str(settings.ACCOUNT_LOCKOUT_MAX_ATTEMPTS - 1), ex=1800)
        han_khoa = settings.ACCOUNT_LOCKOUT_DURATION_MINUTES * 60

        res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert res.status_code == 401, res.text
        ttl_khoa = await test_redis_client.ttl(khoa_khoa)
        assert (han_khoa - 5 <= ttl_khoa <= han_khoa, await test_redis_client.exists(khoa_dem)) == (True, 0), ttl_khoa

    # --- B-D2d: /login (R107) và /verify-mfa (R108) — hai ca RIÊNG ------------------------------------------

    @pytest.mark.parametrize(
        "exc_type",
        [RedisConnectionError, RedisTimeoutError, _d5_loi_redis(_D5_MISCONF)],
        ids=["connection", "timeout", "misconf"],
    )
    async def test_d2_4_login_unrecorded_failure_is_503_not_401(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset, exc_type
    ):
        """D2-4 (R107) — script đếm lần sai không trả lời / bị từ chối ⇒ ``/login`` sai mật khẩu trả 503
        ``AUTH_STATE_UNAVAILABLE`` (trước D2: 401 và lần sai KHÔNG được đếm ⇒ dò mật khẩu không giới hạn)."""
        user = regular_user_in_db
        calls = []
        with _redis_eval_failing_on("login_attempts:", exc_type, calls):
            res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert calls, "script đếm lần sai chưa tới Redis — ca không đo gì"
        _assert_auth_state_unavailable(res)

    @pytest.mark.parametrize(
        "tra_ve",
        [[1, 0, 1800], [2, 1, 900], "OK", None],
        ids=["dem_0", "khoa_duoi_nguong", "chuoi", "none"],
    )
    async def test_d2_4b_login_uninterpretable_count_reply_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset, tra_ve
    ):
        """D2-4b (R107, kiểu chặt) — Redis TRẢ LỜI thứ không diễn giải được (đếm 0, "đã khoá" dưới ngưỡng, chuỗi,
        ``None``) ⇒ không coi là đã đếm ⇒ 503, không 401."""
        user = regular_user_in_db
        calls = []
        with _d2_eval_tra_ve("login_attempts:", tra_ve, calls):
            res = await _post_login(client, user["username"], WRONG_PASSWORD)

        assert calls, "script đếm lần sai chưa được gọi — ca không đo gì"
        _assert_auth_state_unavailable(res)

    async def test_d2_4c_unrecorded_login_raises_its_own_class(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-4c — ``fail_closed=True`` ném ``FailedLoginAttemptUnrecorded`` (lớp con ``AuthStateUnavailable``: mã, câu,
        ``Retry-After`` một nguồn; tên riêng để log phân biệt)."""
        from app.security.account_lockout import AccountLockoutService

        calls = []
        with _redis_eval_failing_on("login_attempts:", RedisConnectionError, calls):
            with pytest.raises(FailedLoginAttemptUnrecorded) as excinfo:
                await AccountLockoutService.record_failed_attempt(
                    db=AsyncMock(), username="d2_svc_user", ip_address="1.2.3.4", fail_closed=True
                )

        assert calls, "script đếm lần sai chưa tới Redis"
        assert isinstance(excinfo.value, AuthStateUnavailable)

    async def test_d2_7_verify_mfa_unrecorded_failure_keeps_401(
        self, client, mfa_login_user, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-7 (R108) — ``/verify-mfa`` mã sai, lớp 3 (đếm ``login_attempts``) hỏng ⇒ GIỮ 401 "mã không đúng", chỉ log
        (owner chọn không đổi; lớp 2 đã fail-closed trước khi kiểm mã)."""
        user = mfa_login_user
        mfa_token = await mfa_token_nhu_login(username=user["username"], user_id=user["id"])
        calls = []
        with _redis_eval_failing_on("login_attempts:", RedisConnectionError, calls):
            res = await _post_verify_mfa(client, mfa_token, _wrong_totp(user["secret"]))

        assert calls, "script đếm lớp 3 chưa tới Redis — ca không đo gì"
        assert (res.status_code, res.json().get("detail")) == (401, "Invalid verification code"), res.text

    # --- B-D2e: đọc refresh_fail NGHIÊM; làm mới giữ như cũ khi KHÔNG đếm được (R107) -------------------------

    @pytest.mark.parametrize(
        "exc_type", [RedisConnectionError, RedisTimeoutError], ids=["connection", "timeout"]
    )
    async def test_d2_6_refresh_fail_unreadable_is_503(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset, exc_type
    ):
        """D2-6 (B-D2e) — đọc ``refresh_fail:u`` không được ⇒ 503 ``RefreshStateUnavailable`` (cặp thử-lại-an-toàn),
        không cookie (trước D2: đọc lỏng ⇒ "0 lần" ⇒ bỏ qua cổng)."""
        refresh = await _d2_dang_nhap_lay_refresh(client, regular_user_in_db)
        calls = []
        with _redis_command_failing_on("get", "refresh_fail:", exc_type, calls):
            res = await _d2_lam_moi(client, refresh)

        assert calls, "lượt đọc refresh_fail chưa tới Redis — ca không đo gì"
        _assert_auth_state_unavailable(res)
        assert res.headers.get_list("set-cookie") == [], res.headers.get_list("set-cookie")

    async def test_d2_6_control_answered_counter_at_threshold_is_429(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-6 đối chứng — Redis TRẢ LỜI ``refresh_fail:u`` = ngưỡng ⇒ 429 ``REFRESH_ABUSE_LOCKED`` (cổng vẫn đọc ĐÚNG
        giá trị; đọc nghiêm không được biến thành "luôn 0")."""
        user = regular_user_in_db
        refresh = await _d2_dang_nhap_lay_refresh(client, user)
        await test_redis_client.set(f"refresh_fail:{user['username']}", str(settings.REFRESH_MAX_FAILURES), ex=300)

        res = await _d2_lam_moi(client, refresh)

        assert (res.status_code, res.json().get("error_code")) == (429, "REFRESH_ABUSE_LOCKED"), res.text

    async def test_d2_6b_refresh_fail_unparsable_is_500_never_through(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-6b — ``refresh_fail:u`` mang giá trị không phải số (chỉ có thể do bên ngoài ghi) ⇒ 500 trơn như STEP 2:
        không cặp 503 thử-lại, không đi tiếp (trước D2: nuốt lỗi ⇒ bỏ qua cổng)."""
        user = regular_user_in_db
        refresh = await _d2_dang_nhap_lay_refresh(client, user)
        await test_redis_client.set(f"refresh_fail:{user['username']}", "khong-phai-so", ex=300)

        res = await _d2_lam_moi(client, refresh)

        assert (res.status_code, res.json()) == (
            500, {"detail": "An unexpected error occurred", "error_code": "HTTP_500"}
        ), res.text

    async def test_d2_refresh_unrecorded_failure_keeps_counted_401(
        self, client, regular_user_in_db, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """R107 (vế làm mới) — token bị từ chối (``blacklist:{jti}`` Redis TRẢ LỜI có) mà script đếm ``refresh_fail``
        hỏng ⇒ GIỮ 401 ``INVALID_TOKEN`` như cũ, không 503 (trình duyệt không được thử lại một token đã biết là hỏng)."""
        user = regular_user_in_db
        refresh = await _d2_dang_nhap_lay_refresh(client, user)
        jti = jwt.decode(refresh, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])["jti"]
        await test_redis_client.set(f"blacklist:{jti}", "revoked", ex=3600)
        calls = []
        with _redis_eval_failing_on("refresh_fail:", RedisConnectionError, calls):
            res = await _d2_lam_moi(client, refresh)

        assert calls, "script đếm refresh_fail chưa tới Redis — ca không đo gì"
        assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), res.text

    # --- B-D2b cho ba bộ đếm cửa sổ CỐ ĐỊNH (R109) ---------------------------------------------------------

    async def test_d2_8_link_code_counter_without_ttl_gets_ttl(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-8 (R109) — ``zalo_bot:ratelimit:link_code:{uid}`` KHÔNG hạn ⇒ sau một lần tạo mã: hạn dương ≤ 600."""
        uid = 880201
        khoa = f"zalo_bot:ratelimit:link_code:{uid}"
        await test_redis_client.set(khoa, "1")

        await zalo_link_router._check_link_code_rate_limit(uid)

        assert 0 < await test_redis_client.ttl(khoa) <= 600

    async def test_d2_9_webhook_chat_counter_without_ttl_gets_ttl(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-9 (R109) — ``zalo_bot:webhook_rl:{chat}`` KHÔNG hạn ⇒ sau một tin: hạn dương ≤ 60."""
        chat = f"d2chat{uuid.uuid4().hex[:10]}"
        khoa = f"zalo_bot:webhook_rl:{chat}"
        await test_redis_client.set(khoa, "1")

        await zalo_webhook_router._rate_limit_chat(chat)

        assert 0 < await test_redis_client.ttl(khoa) <= 60

    async def test_d2_10_notification_rate_counter_without_ttl_gets_ttl(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-10 (R109) — ``notif:rate:{uid}`` KHÔNG hạn ⇒ sau một lần đếm: hạn dương ≤ 3600 (trước D2: quá 50 thông
        báo là người ấy bị tắt tiếng VĨNH VIỄN)."""
        uid = 880202
        khoa = f"notif:rate:{uid}"
        await test_redis_client.set(khoa, "1")

        await notification_dispatcher._notification_rate_limited(uid)

        assert 0 < await test_redis_client.ttl(khoa) <= 3600

    async def test_d2_10b_notification_rate_unavailable_still_sends(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-10b (R109) — Redis không đếm được hạn mức thông báo ⇒ VẪN GỬI (``False``), như hôm nay."""
        calls = []
        with _redis_eval_failing_on("notif:rate:", RedisConnectionError, calls):
            bi_chan = await notification_dispatcher._notification_rate_limited(880203)

        assert calls, "script đếm hạn mức thông báo chưa tới Redis"
        assert bi_chan is False

    async def test_d2_8b_link_code_unavailable_falls_back_in_process(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """D2-8b (F-2 giữ nguyên) — Redis không đếm được hạn mức tạo mã ⇒ lùi bộ đếm TRONG TIẾN TRÌNH (không fail-open,
        không 503)."""
        calls = []
        with _redis_eval_failing_on("zalo_bot:ratelimit:link_code:", RedisConnectionError, calls), \
                patch.object(zalo_link_router, "fallback_incr", wraps=zalo_link_router.fallback_incr) as lui:
            await zalo_link_router._check_link_code_rate_limit(880204)

        assert calls, "script đếm hạn mức tạo mã chưa tới Redis"
        assert lui.call_count == 1

    @pytest.mark.parametrize("dang_luu", ["2", "0"], ids=["dang_dem", "vua_tra_ve_0"])
    async def test_d2_8c_fixed_window_is_not_extended(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset, dang_luu
    ):
        """D2-8c (R109: cửa sổ CỐ ĐỊNH, không trượt) — khoá đang có hạn 30 s ⇒ đếm thêm KHÔNG kéo hạn về cửa sổ, kể cả khi
        bộ đếm vừa được trả về 0 nên lần đếm này lại ra 1."""
        khoa = f"zalo_bot:webhook_rl:d2fixed{uuid.uuid4().hex[:8]}"
        await test_redis_client.set(khoa, dang_luu, ex=30)

        await db_module.redis_fixed_window_incr_or_raise(khoa, 600, "d2.test")

        assert 0 < await test_redis_client.ttl(khoa) <= 30

    @pytest.mark.parametrize(
        "dang_luu, con_lai",
        [("3", "2"), ("1", "0"), ("0", "0"), ("-1", "-1"), ("khong-phai-so", "khong-phai-so"), (None, None)],
        ids=["ba", "mot", "da_ve_0", "am", "hong", "het_han"],
    )
    async def test_d2_fixed_window_refund_takes_back_one_count(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset, dang_luu, con_lai
    ):
        """Trả lại một lần đếm: bớt đúng một, hạn của cửa sổ giữ nguyên. Bộ đếm đã hết hạn, đã về 0 hay đang hỏng thì để
        yên: trừ một khoá vắng là tạo ra khoá ``-1`` không hạn, từ đó mọi lần đếm sau đều hỏng."""
        khoa = "d2_tra_lai:cua_so"
        if dang_luu is not None:
            await test_redis_client.set(khoa, dang_luu, ex=500)

        await db_module.redis_fixed_window_refund_or_raise(khoa, "d2.test")

        assert await test_redis_client.get(khoa) == con_lai
        han = await test_redis_client.ttl(khoa)
        assert (han == -2) if dang_luu is None else (480 < han <= 500)

    async def test_d2_notification_rate_refund_unavailable_does_not_stop_the_sender(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset
    ):
        """Redis mất lúc trả suất thì thôi: các bước sau khi lưu chạy nối nhau, ném lỗi ở đây là các lời nhắc sau không
        được xếp hàng."""
        calls = []
        with _redis_eval_failing_on("notif:rate:", RedisConnectionError, calls):
            await notification_dispatcher._refund_notification_rate(880205)

        assert calls == ["notif:rate:880205"], "script trả suất chưa tới Redis"

    # --- helper: kiểu chặt + giá trị hỏng (khuôn G15 của D1) ---------------------------------------------

    @pytest.mark.parametrize(
        "tra_ve",
        [[1, 0, 1800], [1, 5, 1800], [2, 3, 900], [1, 1, 0], [True, 1, 1], [1, 1], "OK", None],
        ids=["dem_0", "chua_khoa_ma_da_nguong", "khoa_duoi_nguong", "ttl_0", "bool", "thieu_o", "chuoi", "none"],
    )
    async def test_d2_count_helper_rejects_uninterpretable_reply(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset, tra_ve
    ):
        """Helper đếm lần sai: kết quả không diễn giải được ⇒ ``RedisUnavailableError`` (không bao giờ "đã đếm")."""
        calls = []
        with _d2_eval_tra_ve("login_attempts:", tra_ve, calls):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_count_failure_or_raise(
                    "login_attempts:d2_helper", 1800, "d2.test",
                    lock_key="account_lockout:d2_helper", max_attempts=5, lock_seconds=900,
                )

        assert calls, "script chưa được gọi"

    @pytest.mark.parametrize(
        "tra_ve",
        [[0, 60], [1, 0], [1, -1], [-1, 0], [True, 60], [1], "OK", None],
        ids=["dem_0", "ttl_0", "ttl_am", "hong", "bool", "thieu_o", "chuoi", "none"],
    )
    async def test_d2_fixed_window_helper_rejects_uninterpretable_reply(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset, tra_ve
    ):
        """Helper cửa sổ cố định: kết quả không diễn giải được ⇒ ``RedisUnavailableError``."""
        calls = []
        with _d2_eval_tra_ve("notif:rate:", tra_ve, calls):
            with pytest.raises(db_module.RedisUnavailableError):
                await db_module.redis_fixed_window_incr_or_raise("notif:rate:d2_helper", 3600, "d2.test")

        assert calls, "script chưa được gọi"

    @pytest.mark.parametrize("helper", ["count", "fixed"])
    async def test_d2_corrupt_stored_counter_is_unavailable_and_untouched(
        self, clear_redis_keys, test_redis_client, redis_breaker_reset, helper
    ):
        """Giá trị đang lưu không phải số nguyên ≥ 0 ⇒ ``RedisUnavailableError`` VÀ không ghi gì (không "đếm lại từ 0")."""
        khoa = f"d2_hong:{helper}"
        await test_redis_client.set(khoa, "khong-phai-so", ex=500)

        with pytest.raises(db_module.RedisUnavailableError):
            if helper == "count":
                await db_module.redis_count_failure_or_raise(khoa, 1800, "d2.test")
            else:
                await db_module.redis_fixed_window_incr_or_raise(khoa, 60, "d2.test")

        assert (await test_redis_client.get(khoa), 480 < await test_redis_client.ttl(khoa) <= 500) == (
            "khong-phai-so", True
        )
