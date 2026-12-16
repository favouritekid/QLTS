# tests/integration/services/test_auth_session_integration.py
"""
✅ CONSOLIDATED INTEGRATION TESTS FOR AUTH & SESSION MODULES

This file consolidates all auth-related tests into a single location with consistent patterns.
Follows the same class-based structure as test_lead_service_integration.py.

Tests cover:
1. Login/Logout flows
2. Token refresh/rotation
3. Password change/reset
4. Session management
5. Security features (cookie security, token blacklisting, etc.)
"""
import logging
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from httpx import AsyncClient, ASGITransport

from app import models
from app.services import session_service
from app.security import get_password_hash, create_password_reset_token

log = logging.getLogger(__name__)


# =============================================================================
# FIXTURES
# =============================================================================


@pytest.fixture(autouse=True)
def mock_hibp():
    """Chặn MỌI lời gọi mạng tới HIBP trong tệp này.

    Đích patch là NƠI DÙNG (``app.services.user_service``), KHÔNG phải nơi
    ĐỊNH NGHĨA (``app.security.hibp``): ``user_service`` dùng ``from``-import
    lúc nạp module, nên các call-site phân giải tên qua globals của chính nó
    và không bao giờ hỏi lại ``app.security.hibp``. Patch nhầm nơi định nghĩa
    là no-op IM LẶNG: test vẫn xanh trong khi request thật vẫn bay ra mạng.

    ``new_callable=AsyncMock`` ghi tường minh vì ``check_password_breached``
    là ``async def`` và mọi call-site đều ``await`` nó.

    Trước bản vá này, các ca đổi/đặt lại mật khẩu gọi HIBP THẬT: mật khẩu
    ghim cứng lộ 47 lần nên ``change_password`` trả 400 thay vì 204, còn
    ``HIBP_TIMEOUT`` fail-open biến sự cố mạng thành xanh giả (dao động).

    Mặc định ``(False, 0)`` = chưa lộ. Ca cần trạng thái khác thì tự đặt
    ``mock_hibp.return_value = (True, 47)``.
    """
    with patch(
        "app.services.user_service.check_password_breached",
        new_callable=AsyncMock,
        return_value=(False, 0),
    ) as mock:
        yield mock


@pytest_asyncio.fixture
async def auth_test_user(db: AsyncSession) -> models.User:
    """Create a user for auth tests."""
    user = models.User(
        username="auth_test_user",
        email="auth_test@example.com",
        password_hash=get_password_hash("TestPassword123!"),
        role="officer",
        status="active",
        full_name="Auth Test User"
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


@pytest_asyncio.fixture
async def auth_user_session(db: AsyncSession, auth_test_user: models.User) -> models.UserSession:
    """Create an active session for auth test user."""
    session = models.UserSession(
        user_id=auth_test_user.id,
        refresh_jti="auth-test-jti-123",
        ip_address="192.168.1.1",
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
        device_type="desktop",
        browser="Chrome 120.0.0.0",
        os="Windows 10",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        created_at=datetime.now(timezone.utc),
        last_activity_at=datetime.now(timezone.utc),
        is_suspicious=False,
    )
    db.add(session)
    await db.flush()
    await db.refresh(session)
    return session


# =============================================================================
# LOGIN TESTS
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestLogin:
    """Tests for login functionality."""

    async def test_login_success_sets_cookies(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test successful login sets httpOnly cookies."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })

        assert login_res.status_code == 200
        assert "access_token" in login_res.cookies
        assert "refresh_token" in login_res.cookies
        
        # Verify httpOnly attribute
        set_cookies = login_res.headers.get_list("set-cookie")
        access_cookie = [h for h in set_cookies if "access_token=" in h][0]
        assert "HttpOnly" in access_cookie or "httponly" in access_cookie.lower()

    async def test_login_invalid_password_rejected(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test login with wrong password is rejected."""
        username = regular_user_in_db["username"]

        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": "WrongPassword123!"
        })

        assert login_res.status_code == 401

    async def test_login_nonexistent_user_rejected(
        self,
        client: AsyncClient
    ):
        """Test login with non-existent user is rejected."""
        login_res = await client.post("/api/auth/login", data={
            "username": "nonexistent_user_12345",
            "password": "AnyPassword123!"
        })

        assert login_res.status_code == 401


# =============================================================================
# LOGOUT TESTS
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestLogout:
    """Tests for logout functionality."""

    async def test_logout_success_clears_cookies(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test logout clears httpOnly cookies."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login first
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Logout
        logout_res = await client.post("/api/auth/logout")
        assert logout_res.status_code == 204

        # Verify cookies deleted
        logout_cookies = logout_res.headers.get_list("set-cookie")
        access_delete = [h for h in logout_cookies if "access_token=" in h]
        if access_delete:
            assert "Max-Age=0" in access_delete[0] or "max-age=0" in access_delete[0].lower()

    async def test_logout_keeps_csrf_token_cookie(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Đăng xuất GIỮ NGUYÊN cookie `csrf_token` — chỉ đăng nhập / làm mới mới đặt lại nó.

        Gói socket việc 1 lượt 9 (owner chọn cách G, 13-12-2026): sau khi đăng xuất, giao diện chỉ dọn nhật ký làm mới
        (`frontend/src/lib/api/refresh-coordination/lifecycle.ts`) khi CHỨNG MINH được chưa ai đăng nhập lại — bằng chứng là
        `csrf_token` vẫn đúng giá trị chụp ngay trước lệnh đăng xuất. Nếu đăng xuất xoá / đặt lại `csrf_token`, giao diện lùi về
        hướng an toàn (giữ nhật ký) nhưng các tab khác của cùng người có thể kẹt ở "đang giữ phiên" thay vì về trang đăng nhập.
        """
        login_res = await client.post("/api/auth/login", data={
            "username": regular_user_in_db["username"],
            "password": regular_user_in_db["password"]
        })
        assert login_res.status_code == 200
        csrf_truoc = client.cookies.get("csrf_token")
        assert csrf_truoc, "tiền đề: đăng nhập đặt cookie csrf_token"

        logout_res = await client.post("/api/auth/logout")
        assert logout_res.status_code == 204

        set_cookies = logout_res.headers.get_list("set-cookie")
        # Đối chứng: phép đọc header THẤY được lần xoá cookie phiên — không thì "không có csrf_token" là đọc mù.
        assert any(h.startswith("access_token=") for h in set_cookies), set_cookies
        assert not any(h.startswith("csrf_token=") for h in set_cookies), set_cookies
        # Đo ở đúng chỗ trình duyệt thấy: hũ cookie của client sau phản hồi đăng xuất.
        assert client.cookies.get("csrf_token") == csrf_truoc

    async def test_logout_unauthenticated_rejected(
        self,
        client: AsyncClient
    ):
        """Test logout without authentication is rejected."""
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            logout_res = await new_client.post("/api/auth/logout")
        
        assert logout_res.status_code == 401

    async def test_logout_invalidates_token(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test old token cannot be used after logout."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        old_access_token = login_res.cookies.get("access_token")

        # Logout
        await client.post("/api/auth/logout")

        # Try to use old token
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            new_client.cookies.set("access_token", old_access_token)
            profile_res = await new_client.get("/api/profile")
        
        assert profile_res.status_code == 401


# =============================================================================
# TOKEN REFRESH TESTS
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestTokenRefresh:
    """Tests for token refresh functionality."""

    async def test_refresh_returns_new_tokens(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test refresh endpoint returns new tokens."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        old_access = login_res.cookies.get("access_token")
        old_refresh = login_res.cookies.get("refresh_token")

        # Refresh
        refresh_res = await client.post("/api/auth/refresh")
        
        assert refresh_res.status_code == 200
        assert "access_token" in refresh_res.cookies
        assert "refresh_token" in refresh_res.cookies

        # Tokens should be different
        assert refresh_res.cookies.get("access_token") != old_access
        assert refresh_res.cookies.get("refresh_token") != old_refresh

    async def test_refresh_old_token_rejected_after_rotation(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test old refresh token cannot be reused after rotation."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        old_refresh = login_res.cookies.get("refresh_token")

        # First refresh (succeeds)
        refresh_res = await client.post("/api/auth/refresh")
        assert refresh_res.status_code == 200

        # Try to reuse old refresh token
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            new_client.cookies.set("refresh_token", old_refresh)
            replay_res = await new_client.post("/api/auth/refresh")
        
        assert replay_res.status_code == 401

    async def test_refresh_without_token_rejected(
        self,
        client: AsyncClient
    ):
        """Test refresh without refresh token is rejected."""
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            refresh_res = await new_client.post("/api/auth/refresh")
        
        assert refresh_res.status_code == 401


# =============================================================================
# PASSWORD CHANGE TESTS
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestPasswordChange:
    """Tests for password change functionality."""

    async def test_change_password_success(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        mock_hibp,
    ):
        """Test password change with correct old password."""
        username = regular_user_in_db["username"]
        old_password = regular_user_in_db["password"]
        new_password = "NewSecurePassword123!"

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": old_password
        })
        assert login_res.status_code == 200

        # Change password
        change_res = await client.post("/api/auth/change-password", json={
            "old_password": old_password,
            "new_password": new_password
        })
        
        assert change_res.status_code == 204

        # HIBP phải được AWAIT đúng một lần, với mật khẩu MỚI. Dùng họ
        # ``assert_awaited_*`` chứ không phải ``assert_called_*``: trên
        # AsyncMock, gọi mà QUÊN ``await`` vẫn ghi nhận ``called``. Đã đo
        # trên chính ca này: biến thể "gọi nhưng không await" làm phép
        # await ĐỎ, còn phép ``called`` vẫn XANH.
        mock_hibp.assert_awaited_once_with(new_password)

        # Login with new password
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            new_login_res = await new_client.post("/api/auth/login", data={
                "username": username,
                "password": new_password
            })
        
        assert new_login_res.status_code == 200

    async def test_change_password_wrong_old_password(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test password change with wrong old password is rejected."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Try change with wrong old password
        change_res = await client.post("/api/auth/change-password", json={
            "old_password": "WrongOldPassword123!",
            "new_password": "NewPassword123!"
        })
        
        assert change_res.status_code == 400

    async def test_change_password_bi_tu_choi_khi_hibp_bao_lo(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        mock_hibp,
    ):
        """HIBP báo đã lộ ⇒ 400; mật khẩu CŨ còn dùng, mật khẩu MỚI thì không."""
        from app.main import fastapi_app

        username = regular_user_in_db["username"]
        old_password = regular_user_in_db["password"]
        new_password = "NewSecurePassword123!"

        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": old_password
        })
        assert login_res.status_code == 200

        # TẤT ĐỊNH, không phụ thuộc mạng. Chọn 47 vì < 1000 nên f"{n:,}"
        # không chèn dấu phẩy, chuỗi "47" nằm nguyên trong detail.
        mock_hibp.return_value = (True, 47)

        change_res = await client.post("/api/auth/change-password", json={
            "old_password": old_password,
            "new_password": new_password
        })
        assert change_res.status_code == 400
        assert "47 data breaches" in change_res.text
        mock_hibp.assert_awaited_once_with(new_password)

        # Mật khẩu CŨ vẫn dùng được — không có ghi nửa vời.
        async with AsyncClient(
            transport=ASGITransport(app=fastapi_app), base_url="http://test"
        ) as c_old:
            res_old = await c_old.post("/api/auth/login", data={
                "username": username,
                "password": old_password
            })
        assert res_old.status_code == 200

        # Mật khẩu MỚI KHÔNG dùng được.
        async with AsyncClient(
            transport=ASGITransport(app=fastapi_app), base_url="http://test"
        ) as c_new:
            res_new = await c_new.post("/api/auth/login", data={
                "username": username,
                "password": new_password
            })
        assert res_new.status_code == 401

    async def test_change_password_response_sets_no_session_cookie(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client,
        clear_redis_keys,
        mock_hibp,
    ):
        """BE1 (gói socket việc 1, S4) — đổi mật khẩu 204 KHÔNG gửi ``Set-Cookie`` nào cho
        ``access_token`` / ``refresh_token`` / ``csrf_token``.

        Luật: API chỉ ĐẶT cookie phiên ở đăng nhập / MFA / làm mới và chỉ XOÁ ở ``/logout``.
        Một lệnh xoá trong phản hồi đổi mật khẩu được trình duyệt áp vào LÚC PHẢN HỒI VỀ: nếu
        tab khác đã đăng nhập lại trong lúc chờ, nó xoá nhầm cookie của phiên mới. Phiên cũ vẫn
        bị thu hồi phía máy chủ (tiền đề ``user_blacklist`` bên dưới).
        """
        user = regular_user_in_db
        login_res = await client.post("/api/auth/login", data={
            "username": user["username"],
            "password": user["password"],
        })
        assert login_res.status_code == 200
        access = login_res.cookies.get("access_token")
        assert access, "tiền đề: đăng nhập đặt cookie access_token"

        client.cookies.clear()
        try:
            change_res = await client.post(
                "/api/auth/change-password",
                json={"old_password": user["password"], "new_password": "NewSecurePassword123!"},
                headers={"Cookie": f"access_token={access}"},
            )
        finally:
            client.cookies.clear()
        assert change_res.status_code == 204, change_res.text
        # Tiền đề: đã đi TRỌN nhánh thành công (thu hồi mọi phiên) — không thì "không có
        # Set-Cookie" chỉ là đọc một phản hồi lỗi sớm.
        assert await test_redis_client.exists(f"user_blacklist:{user['id']}") == 1, (
            "tiền đề: đổi mật khẩu phải thu hồi mọi phiên"
        )

        # Chỉ TÊN cookie (giá trị là token — log CI của kho công khai).
        ten = [h.split("=", 1)[0].strip() for h in change_res.headers.get_list("set-cookie")]
        cham = [n for n in ten if n in ("access_token", "refresh_token", "csrf_token")]
        assert cham == [], f"phản hồi đổi mật khẩu còn chạm cookie phiên: {cham}"

    async def test_relogin_after_password_change_with_stale_cookies_sets_three_new_cookies(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client,
        clear_redis_keys,
        mock_hibp,
    ):
        """BE3 (gói socket việc 1) — sau khi đổi mật khẩu, đăng nhập lại bằng mật khẩu mới
        trong lúc trình duyệt VẪN gửi ba cookie cũ (access / refresh / csrf) ⇒ 200 và phản hồi
        đặt đủ ba cookie MỚI: khác rỗng, khác giá trị cũ.

        Đây là đường giao diện đi khi phản hồi đổi mật khẩu thôi xoá cookie (BE1): cookie cũ
        còn trong trình duyệt tới lượt đăng nhập kế tiếp, và lượt ấy phải thay được cả ba.
        """
        user = regular_user_in_db
        new_password = "NewSecurePassword123!"
        login_res = await client.post("/api/auth/login", data={
            "username": user["username"],
            "password": user["password"],
        })
        assert login_res.status_code == 200
        names = ("access_token", "refresh_token", "csrf_token")
        cu = {n: login_res.cookies.get(n) for n in names}
        assert [n for n in names if not cu[n]] == [], "tiền đề: đăng nhập đặt đủ ba cookie"

        client.cookies.clear()
        try:
            change_res = await client.post(
                "/api/auth/change-password",
                json={"old_password": user["password"], "new_password": new_password},
                headers={"Cookie": f"access_token={cu['access_token']}"},
            )
        finally:
            client.cookies.clear()
        assert change_res.status_code == 204, change_res.text
        assert await test_redis_client.exists(f"user_blacklist:{user['id']}") == 1, (
            "tiền đề: phiên cũ đã bị thu hồi"
        )

        client.cookies.clear()
        try:
            relogin = await client.post(
                "/api/auth/login",
                data={"username": user["username"], "password": new_password},
                headers={"Cookie": "; ".join(f"{n}={v}" for n, v in cu.items())},
            )
        finally:
            client.cookies.clear()
        assert relogin.status_code == 200, relogin.text

        moi = {n: relogin.cookies.get(n) for n in names}
        # Chỉ in TÊN cookie hỏng (giá trị là token — log CI của kho công khai).
        hong = [n for n in names if not moi[n] or moi[n] == cu[n]]
        assert hong == [], f"đăng nhập lại không thay được cookie: {hong}"


# =============================================================================
# PASSWORD RESET TESTS
# =============================================================================

# Nợ 60 (29-11-2026, CI 46273686108): lớp này PHẢI bắt đầu mỗi ca với Redis SẠCH.
# `handle_forgot_password` tăng `reset_gen:{user.id}` (TTL 1800s) và `reset_password` từ chối token có `gen` nhỏ hơn
# giá trị hiện tại. Fixture dựng người dùng đầu tiên sau `TRUNCATE … RESTART IDENTITY` ⇒ id luôn là 1, nên khoá này
# SỐNG SÓT sang ca khác. Khi lát Tier 2a cũ còn `test_user.py::TestForgotPassword` (tăng `reset_gen:1`) và
# `test_auth.py` cách nhau bởi `test_mfa_single_use_atomic.py` (`clear_redis_keys` dọn ở đầu/cuối mỗi ca) thì khoá
# sót biến mất — chuyện may rủi theo thứ tự; sau khi chẻ lát, hai tệp đứng liền nhau trong 2d và ca
# `test_reset_password_with_valid_token` đỏ `401` ("superseded", current_gen=2). Cô lập ở ĐÂY, không dời tệp.
@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.usefixtures("clear_redis_keys")
class TestPasswordReset:
    """Tests for password reset functionality."""

    async def test_forgot_password_always_returns_202(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test forgot password returns 202 (no user enumeration)."""
        user_email = regular_user_in_db["email"]

        res = await client.post("/api/auth/forgot-password", json={
            "email": user_email
        })
        
        assert res.status_code == 202

    async def test_forgot_password_nonexistent_email_returns_202(
        self,
        client: AsyncClient
    ):
        """Test forgot password with non-existent email still returns 202."""
        res = await client.post("/api/auth/forgot-password", json={
            "email": "nonexistent@email.com"
        })
        
        # Same response for security (no user enumeration)
        assert res.status_code == 202

    async def test_reset_password_with_valid_token(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client,
    ):
        """Test password reset with valid token."""
        user_email = regular_user_in_db["email"]
        username = regular_user_in_db["username"]
        new_password = "ResetNewPassword123!"

        # Trạng thái generation do CHÍNH ca dựng (Redis đã sạch nhờ `usefixtures` của lớp): người dùng đã yêu cầu đặt lại
        # MỘT lần ⇒ `reset_gen` giữ thế hệ của link ấy, và token hợp lệ mang ĐÚNG thế hệ đó. Gói D (D1.2): thế hệ là chuỗi
        # ngẫu nhiên 22 ký tự (trước: bộ đếm `1`) — chỉ link khớp ĐÚNG chuỗi Redis đang giữ được nhận.
        the_he = "TheHeHopLeCuaCaNay_22c"
        await test_redis_client.set(f"reset_gen:{regular_user_in_db['id']}", the_he, ex=1800)

        # Generate valid token
        token = create_password_reset_token(email=user_email, generation=the_he)

        reset_res = await client.post("/api/auth/reset-password", json={
            "token": token,
            "new_password": new_password
        })
        
        assert reset_res.status_code == 200

        # Login with new password
        from app.main import fastapi_app
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            login_res = await new_client.post("/api/auth/login", data={
                "username": username,
                "password": new_password
            })
        
        assert login_res.status_code == 200


# =============================================================================
# SESSION SERVICE TESTS
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestSessionCreate:
    """Tests for session_service.create_session"""

    async def test_create_session_parses_mobile_user_agent(
        self,
        db: AsyncSession,
        auth_test_user: models.User
    ):
        """Test create_session detects mobile device."""
        with patch.object(session_service, 'safe_redis_delete', new_callable=AsyncMock):
            with patch.object(session_service, 'safe_redis_set', new_callable=AsyncMock):
                session, _callback = await session_service.create_session(
                    db=db,
                    user_id=auth_test_user.id,
                    refresh_jti="mobile-test-jti",
                    ip_address="10.0.0.1",
                    user_agent_string="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/605.1.15",
                    expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                )

        assert session.device_type == "mobile"
        assert "Safari" in session.browser
        assert "iOS" in session.os

    async def test_create_session_parses_desktop_user_agent(
        self,
        db: AsyncSession,
        auth_test_user: models.User
    ):
        """Test create_session detects desktop device."""
        with patch.object(session_service, 'safe_redis_delete', new_callable=AsyncMock):
            with patch.object(session_service, 'safe_redis_set', new_callable=AsyncMock):
                session, _callback = await session_service.create_session(
                    db=db,
                    user_id=auth_test_user.id,
                    refresh_jti="desktop-test-jti",
                    ip_address="10.0.0.2",
                    user_agent_string="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
                    expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                )

        assert session.device_type == "desktop"
        assert "Chrome" in session.browser


@pytest.mark.asyncio
@pytest.mark.integration
class TestSessionRevoke:
    """Tests for session_service.revoke_session"""

    async def test_revoke_session_success(
        self,
        db: AsyncSession,
        auth_test_user: models.User,
        auth_user_session: models.UserSession
    ):
        """Test revoking an active session."""
        with patch.object(session_service, 'safe_redis_set', new_callable=AsyncMock):
            with patch.object(session_service, 'safe_redis_delete', new_callable=AsyncMock):
                with patch.object(session_service, 'dispatcher'):
                    result, _callback = await session_service.revoke_session(
                        db=db,
                        session_id=auth_user_session.id,
                        user_id=auth_test_user.id
                    )

        await db.refresh(auth_user_session)

        assert result is True
        assert auth_user_session.revoked_at is not None

    async def test_revoke_session_wrong_user_rejected(
        self,
        db: AsyncSession,
        auth_user_session: models.UserSession
    ):
        """Test revoking session with wrong user ID is rejected."""
        with patch.object(session_service, 'safe_redis_set', new_callable=AsyncMock):
            with patch.object(session_service, 'safe_redis_delete', new_callable=AsyncMock):
                result, _callback = await session_service.revoke_session(
                    db=db,
                    session_id=auth_user_session.id,
                    user_id=999999  # Wrong user
                )

        assert result is False
        
        await db.refresh(auth_user_session)
        assert auth_user_session.revoked_at is None


@pytest.mark.asyncio
@pytest.mark.integration  
class TestSessionRevokeAll:
    """Tests for session_service.revoke_all_other_sessions"""

    async def test_revoke_all_preserves_current_session(
        self,
        db: AsyncSession,
        auth_test_user: models.User
    ):
        """Test revoke_all preserves the specified session."""
        # Create 3 sessions
        sessions = []
        for i in range(3):
            session = models.UserSession(
                user_id=auth_test_user.id,
                refresh_jti=f"revoke-all-jti-{i}",
                ip_address=f"192.168.1.{100+i}",
                device_type="desktop",
                browser="Chrome",
                os="Windows",
                expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                created_at=datetime.now(timezone.utc),
                last_activity_at=datetime.now(timezone.utc),
            )
            db.add(session)
            sessions.append(session)
        await db.flush()
        for s in sessions:
            await db.refresh(s)
        
        preserve_id = sessions[1].id
        
        with patch.object(session_service, 'safe_redis_set', new_callable=AsyncMock):
            with patch.object(session_service, 'safe_redis_delete', new_callable=AsyncMock):
                with patch.object(session_service, 'dispatcher'):
                    count, _callback = await session_service.revoke_all_other_sessions(
                        db=db,
                        user_id=auth_test_user.id,
                        except_session_id=preserve_id
                    )

        assert count == 2
        
        for s in sessions:
            await db.refresh(s)
        
        # Preserved session should NOT be revoked
        assert sessions[1].revoked_at is None
        # Others should be revoked
        assert sessions[0].revoked_at is not None
        assert sessions[2].revoked_at is not None


# =============================================================================
# COOKIE SECURITY TESTS (Unique from test_cookie_auth.py)
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestCookieSecurity:
    """Tests for cookie security attributes and edge cases."""

    async def test_cookie_only_auth_works(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test API endpoints authenticate using cookies only (no Authorization header)."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Access protected endpoint with cookies only
        profile_res = await client.get("/api/profile")
        assert profile_res.status_code == 200
        assert profile_res.json()["username"] == username

    async def test_expired_cookie_rejected(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client
    ):
        """Test expired/invalidated session cookie is rejected."""
        import jwt
        from app.config import settings
        
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Extract r_jti and invalidate session
        access_token = login_res.cookies.get("access_token")
        payload = jwt.decode(
            access_token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM]
        )
        r_jti = payload.get("r_jti")
        await test_redis_client.delete(f"session:{r_jti}")

        # Try to access protected endpoint
        profile_res = await client.get("/api/profile")
        assert profile_res.status_code == 401

    async def test_blacklisted_user_rejected(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client
    ):
        """Test cookie from blacklisted user is rejected."""
        user_id = regular_user_in_db["id"]
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Blacklist user
        await test_redis_client.set(f"user_blacklist:{user_id}", "password_changed", ex=3600)

        # Try to access protected endpoint
        profile_res = await client.get("/api/profile")
        assert profile_res.status_code == 401

        # Cleanup
        await test_redis_client.delete(f"user_blacklist:{user_id}")

    async def test_backward_compatibility_header_auth(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test both cookie and Authorization header work (backwards compatibility)."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        access_token = login_res.cookies.get("access_token")

        # Test header-based auth with new client (no cookies)
        from app.main import fastapi_app
        headers = {"Authorization": f"Bearer {access_token}"}
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as new_client:
            profile_res = await new_client.get("/api/profile", headers=headers)
        
        assert profile_res.status_code == 200


# =============================================================================
# SECURITY FIXES TESTS (Unique from test_authentication.py)
# =============================================================================

@pytest.mark.asyncio
@pytest.mark.integration
class TestSecurityFixes:
    """Tests for specific security fixes and regressions."""

    async def test_logout_cookie_path_correct(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test logout deletes cookies with correct paths (FIX-1)."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Logout
        logout_res = await client.post("/api/auth/logout")
        assert logout_res.status_code == 204

        # Verify cookie paths
        set_cookie_headers = logout_res.headers.get_list("set-cookie")
        for header in set_cookie_headers:
            if "access_token" in header:
                assert "Path=/" in header or "path=/" in header.lower()
            if "refresh_token" in header:
                assert "Path=/api" in header or "path=/api" in header.lower()

    async def test_refresh_cookie_path_consistency(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test refresh endpoint uses correct cookie paths (FIX-1)."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Refresh
        refresh_res = await client.post("/api/auth/refresh")
        assert refresh_res.status_code == 200

        # Verify cookie paths
        set_cookie_headers = refresh_res.headers.get_list("set-cookie")
        for header in set_cookie_headers:
            if "access_token=" in header:
                assert "Path=/" in header or "path=/" in header.lower()
                assert "HttpOnly" in header or "httponly" in header.lower()
            if "refresh_token=" in header:
                assert "Path=/api" in header or "path=/api" in header.lower()
                assert "HttpOnly" in header or "httponly" in header.lower()

    async def test_change_password_invalidation_failure_returns_500(
        self,
        client: AsyncClient,
        regular_user_in_db: dict
    ):
        """Test change password returns 500 if session invalidation fails (FIX-2)."""
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Login
        login_res = await client.post("/api/auth/login", data={
            "username": username,
            "password": password
        })
        assert login_res.status_code == 200

        # Mock invalidate_all_sessions to fail
        with patch(
            "app.services.user_service.invalidate_all_sessions",
            new_callable=AsyncMock,
            side_effect=Exception("Redis connection failed")
        ):
            change_res = await client.post("/api/auth/change-password", json={
                "old_password": password,
                "new_password": "NewSecurePassword!123"
            })
            assert change_res.status_code == 500

    async def test_reset_password_invalidation_failure_returns_500(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        clear_redis_keys
    ):
        """Test reset password returns 500 if session invalidation fails (FIX-2).

        Gói D (D1.2): link phải mang thế hệ chuỗi 22 ký tự KHỚP ``reset_gen`` mới qua được bước kiểm / tiêu và tới bước
        thu hồi phiên (trước: token thiếu ``gen`` được ngầm coi là ``1`` và ``reset_gen`` vắng thì bỏ qua kiểm). Dựng đủ
        hai thứ để giữ ĐÚNG bất biến cũ: thu hồi phiên hỏng SAU bước tiêu ⇒ 500.
        """
        from app.security import create_password_reset_token
        from app import database as db_module

        user_email = regular_user_in_db["email"]
        the_he = "TheHeCaThuHoiHong_22ch"
        await db_module.redis_client.set(f"reset_gen:{regular_user_in_db['id']}", the_he, ex=1800)
        reset_token = create_password_reset_token(email=user_email, generation=the_he)

        # Mock invalidate_all_sessions to fail
        with patch(
            "app.services.user_service.invalidate_all_sessions",
            new_callable=AsyncMock,
            side_effect=Exception("Database connection lost")
        ):
            reset_res = await client.post("/api/auth/reset-password", json={
                "token": reset_token,
                "new_password": "NewSecurePassword!123"
            })
            assert reset_res.status_code == 500

    async def test_password_change_invalidates_all_sessions(
        self,
        client: AsyncClient,
        regular_user_in_db: dict,
        test_redis_client,
        clear_redis_keys
    ):
        """Test password change invalidates all user sessions (FIX-2)."""
        user_id = regular_user_in_db["id"]
        username = regular_user_in_db["username"]
        password = regular_user_in_db["password"]

        # Create 2 sessions from different "devices" (different User-Agent)
        # to avoid auto-revocation of session 1 when session 2 is created
        from app.main import fastapi_app

        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client_a:
            login1_res = await client_a.post(
                "/api/auth/login",
                data={"username": username, "password": password},
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120"}
            )
            assert login1_res.status_code == 200
            session1_cookies = dict(login1_res.cookies)

        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client_b:
            login2_res = await client_b.post(
                "/api/auth/login",
                data={"username": username, "password": password},
                headers={"User-Agent": "Mozilla/5.0 (Macintosh) Safari/17.0"}
            )
            assert login2_res.status_code == 200
            session2_cookies = dict(login2_res.cookies)

        # Change password from session 1
        new_password = "NewSecurePassword!123"
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as change_client:
            change_client.cookies.update(session1_cookies)
            change_res = await change_client.post("/api/auth/change-password", json={
                "old_password": password,
                "new_password": new_password
            })
        assert change_res.status_code == 204

        # Verify user_blacklist is set
        blacklist_exists = await test_redis_client.exists(f"user_blacklist:{user_id}")
        assert blacklist_exists == 1

        # Verify both sessions are now invalid
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as check_client:
            check_client.cookies.update(session1_cookies)
            profile1_res = await check_client.get("/api/profile")
        
        async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as check_client2:
            check_client2.cookies.update(session2_cookies)
            profile2_res = await check_client2.get("/api/profile")

        assert profile1_res.status_code == 401
        assert profile2_res.status_code == 401

