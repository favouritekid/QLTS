# tests/security/test_session_revocation.py
# -*- coding: utf-8 -*-
"""
✅ TARGETED REVOCATION TESTS (PHASE 6)

Verifies that revoking a specific session only affects that session's Socket.IO connection
while other sessions for the same user remain connected.
"""
import asyncio
import inspect
import logging
import uuid
from contextlib import ExitStack, asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
import pytest_asyncio
import socketio
from aiobreaker import CircuitBreaker, CircuitBreakerState
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import OutOfMemoryError as RedisOutOfMemoryError
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError
from user_agents import parse as parse_user_agent

from app import database as db_module
from app import models, security, socket_manager
from app.config import settings
from app.core import deps
from app.database import AsyncSessionLocal
from app.services import session_service
from .socket_test_helpers import assert_redis_sach, get_user_auth

log = logging.getLogger(__name__)

# Select these Socket.IO revocation tests under `-m security`.
pytestmark = pytest.mark.security

# Hai lượt đăng nhập PHẢI tạo ra hai dấu vân tay repository khác nhau — khác ít
# nhất một trong `device_type`, `browser` hoặc `os` — nếu không phiên thứ hai
# giết phiên thứ nhất trước khi test kịp đo bất cứ điều gì: `session_service` gọi
# `_revoke_previous_sessions_on_device(user_id, device_type, browser, os)` ở
# mỗi lượt đăng nhập, và `SessionRepository.get_active_on_device` thu hồi những
# phiên có cùng dấu vân tay thiết bị do repository định nghĩa: trùng đồng thời
# `device_type`, `browser` và `os`. Bản test cũ đăng nhập hai lần từ CÙNG một
# httpx client — cùng User-Agent ⇒ trùng cả ba ⇒ phiên A bị thu hồi ngay lúc
# đăng nhập B, và lời gọi API tiếp theo trả `401 Session revoked or expired`.
# Tiền đề "người dùng có hai phiên sống" của ca test khi ấy không hề tồn tại.
UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 "
    "Safari/604.1"
)


@pytest_asyncio.fixture(autouse=True)
async def _socket_redis_isolation(clear_redis_keys, test_redis_client):
    """
    Socket.IO tests write session/presence keys into the shared FakeRedis
    server. `clear_redis_keys` flushes on setup AND teardown; this fixture
    depends on it, so its own teardown runs FIRST and can assert the test
    left Redis clean before the flush wipes the evidence.
    """
    yield
    await assert_redis_sach(test_redis_client)


def _r_jti(access_token: str, nhan: str) -> str:
    """Rút `r_jti` — jti của refresh token — ra khỏi access token.

    `r_jti` là `UserSession.refresh_jti` HIỆN HÀNH của phiên trong CSDL (và là
    thứ payload `force_logout_batch` nêu). Nó KHÔNG còn là khoá room: từ F103
    room thu hồi khoá theo `UserSession.id` (`socket_manager.session_room`), vì
    /auth/refresh xoay `refresh_jti` trên cùng hàng còn `id` thì không đổi.
    """
    payload = jwt.decode(
        access_token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )
    gia_tri = payload.get("r_jti")
    assert gia_tri, f"Không rút được r_jti từ access token của {nhan}"
    return gia_tri


def _kiem_ua_phan_loai_dong() -> None:
    """Chứng minh hai chuỗi UA thật sự được `user_agents` xếp khác loại.

    Không tin cái tên `UA_DESKTOP`/`UA_MOBILE`: `session_service` phân loại bằng
    thư viện, và một chuỗi bị sửa/hỏng vẫn giữ nguyên tên hằng trong khi rơi về
    `unknown` cho CẢ HAI — lúc đó `device_type` lại bằng nhau và ta quay về đúng
    lỗi cũ, chỉ khác là bây giờ nó im lặng. Kiểm ngay ở đây để hỏng thì hỏng tại
    dòng này, không phải sau ba mươi giây dựng Socket.IO.

    Kiểm đủ ba cờ chứ không chỉ cờ mong đợi: app quyết định bằng một chuỗi
    `if/elif` có THỨ TỰ (`is_mobile` → `is_tablet` → `is_pc`), nên một chuỗi vừa
    `is_pc` vừa `is_mobile` sẽ ra "mobile" dù `is_pc` đúng.
    """
    desktop = parse_user_agent(UA_DESKTOP)
    mobile = parse_user_agent(UA_MOBILE)

    assert (desktop.is_pc, desktop.is_mobile, desktop.is_tablet) == (True, False, False), (
        "UA_DESKTOP không được `user_agents` xếp là PC: "
        f"is_pc={desktop.is_pc} is_mobile={desktop.is_mobile} "
        f"is_tablet={desktop.is_tablet} browser={desktop.browser.family} "
        f"os={desktop.os.family}"
    )
    assert (mobile.is_mobile, mobile.is_tablet) == (True, False), (
        "UA_MOBILE không được `user_agents` xếp là mobile: "
        f"is_pc={mobile.is_pc} is_mobile={mobile.is_mobile} "
        f"is_tablet={mobile.is_tablet} browser={mobile.browser.family} "
        f"os={mobile.os.family}"
    )


def _theo_jti(danh_sach: list) -> dict:
    """Lập bảng tra phiên theo `refresh_jti`.

    Ghép theo KHOÁ chứ không theo THỨ TỰ: `get_active_sessions` không hứa hẹn
    thứ tự nào, và ca test cũ chọn "phiên A" bằng cách quét tìm phần tử đầu tiên
    không phải `is_current` — một phép ghép đúng do may mắn, sẽ đổi nghĩa lặng lẽ
    nếu thứ tự sắp xếp đổi hoặc số phiên tăng.
    """
    bang = {}
    for phien in danh_sach:
        khoa = phien["refresh_jti"]
        assert khoa not in bang, f"refresh_jti trùng trong danh sách phiên: {khoa}"
        bang[khoa] = phien
    return bang


@pytest.mark.asyncio
async def test_targeted_revocation_flow(test_server, client, regular_user_in_db):
    """
    Test Scenario:
    1. User logs in twice — desktop + mobile — creating 2 CO-EXISTING sessions
    2. Both sessions connect to Socket.IO
    3. Revoke Session A only, via DELETE /api/sessions/{id}
    4. Client A should be forced to logout
    5. Client B should remain connected AND still revalidate as valid

    NOTE: Requires real Uvicorn server + aiohttp for Socket.IO WebSocket connections.
    A handshake/connect failure is a FAILURE, not a skip: the previous
    skip-on-any-exception swallowed every error and turned this test into a
    permanent no-op that still reported green.
    """
    import aiohttp

    username = regular_user_in_db["username"]
    password = regular_user_in_db["password"]

    _kiem_ua_phan_loai_dong()

    # --- Bước 1: hai lượt đăng nhập từ HAI loại thiết bị --------------------
    token_a, _ = await get_user_auth(client, username, password, user_agent=UA_DESKTOP)
    token_b, _ = await get_user_auth(client, username, password, user_agent=UA_MOBILE)

    r_jti_a = _r_jti(token_a, "phiên A (desktop)")
    r_jti_b = _r_jti(token_b, "phiên B (mobile)")
    assert r_jti_a != r_jti_b, (
        "Hai lượt đăng nhập trả về CÙNG r_jti — không có hai phiên nào cả, và "
        "mọi phép đo 'thu hồi có mục tiêu' phía dưới sẽ vô nghĩa."
    )
    log.info("✅ Session A r_jti=%s… / Session B r_jti=%s…", r_jti_a[:8], r_jti_b[:8])

    # `client` là một httpx client DÙNG CHUNG: lượt đăng nhập sau ghi đè cookie
    # của lượt trước, nên mọi lời gọi API dưới đây đi bằng thông tin của B.
    # Khẳng định điều đó thay vì giả định — nếu ai đó đảo thứ tự hai lượt đăng
    # nhập, phép này đỏ ngay, còn không thì ta sẽ đi thu hồi nhầm phiên.
    assert client.cookies.get("access_token") == token_b, (
        "Cookie access_token hiện tại không phải của phiên B — các lời gọi "
        "/api/sessions phía dưới sẽ không chạy dưới danh nghĩa B như thiết kế."
    )

    # --- Bước 2: chốt TIỀN ĐỀ trước khi đụng tới Socket.IO ------------------
    # Đo trước khi bắt tay WebSocket có chủ ý: nếu tiền đề "hai phiên sống" sai
    # thì phải đỏ TẠI ĐÂY, ở một thông điệp nói đúng nguyên nhân, chứ không phải
    # đỏ ba mươi giây sau bằng một cái timeout không giải thích được gì.
    ss_res = await client.get("/api/sessions")
    assert ss_res.status_code == 200, f"GET /api/sessions lỗi: {ss_res.text}"
    ss_body = ss_res.json()

    dang_hoat_dong = [s for s in ss_body["sessions"] if s["is_active"]]
    theo_jti = _theo_jti(dang_hoat_dong)
    assert set(theo_jti) == {r_jti_a, r_jti_b}, (
        "Tiền đề hỏng: người dùng phải có ĐÚNG hai phiên đang hoạt động "
        f"({r_jti_a[:8]}… desktop, {r_jti_b[:8]}… mobile), thực tế có "
        f"{len(dang_hoat_dong)}: {sorted(k[:8] for k in theo_jti)}. Hai lượt "
        "đăng nhập có cùng dấu vân tay thiết bị do repository định nghĩa "
        "(trùng đồng thời `device_type`, `browser` và `os`) sẽ thu hồi lẫn nhau."
    )

    phien_a, phien_b = theo_jti[r_jti_a], theo_jti[r_jti_b]
    assert phien_a["device_type"] == "desktop", (
        f"Phiên A phải là desktop, backend ghi {phien_a['device_type']!r}"
    )
    assert phien_b["device_type"] == "mobile", (
        f"Phiên B phải là mobile, backend ghi {phien_b['device_type']!r}"
    )
    assert ss_body["current_session_id"] == phien_b["id"], (
        "Phiên hiện tại phải là B (lượt đăng nhập sau cùng): backend trả "
        f"current_session_id={ss_body['current_session_id']}, B có id={phien_b['id']}"
    )

    session_a_id = phien_a["id"]
    session_b_id = phien_b["id"]
    log.info(
        "✅ Hai phiên sống song song: A id=%s desktop, B id=%s mobile (current)",
        session_a_id,
        session_b_id,
    )

    # --- Bước 3: nối cả hai phiên vào Socket.IO ----------------------------
    session_a = aiohttp.ClientSession()
    sio_a = socketio.AsyncClient(http_session=session_a)

    session_b = aiohttp.ClientSession()
    sio_b = socketio.AsyncClient(http_session=session_b)

    try:
        # No `except` here on purpose. A handshake/connect error must surface
        # as FAILED; the `finally` block below still disconnects both clients
        # and closes both aiohttp sessions, so nothing leaks.
        await sio_a.connect(test_server, auth={"token": token_a}, transports=["websocket"])
        await sio_b.connect(test_server, auth={"token": token_b}, transports=["websocket"])

        assert sio_a.connected and sio_b.connected
        log.info("✅ Both Socket.IO clients connected successfully")

        logout_a = asyncio.Event()
        logout_b = asyncio.Event()
        nhan_a: list = []
        nhan_b: list = []

        @sio_a.on("force_logout_batch")
        def on_logout_a(data):
            log.info(f"Client A received force_logout_batch: {data}")
            nhan_a.append(data)
            logout_a.set()

        @sio_b.on("force_logout_batch")
        def on_logout_b(data):
            log.info(f"Client B received force_logout_batch: {data}")
            nhan_b.append(data)
            logout_b.set()

        # --- Bước 4: thu hồi phiên A, bằng đúng đường người dùng đi --------
        # `DELETE /api/sessions/{id}` là endpoint quản lý phiên thật sự
        # (`revoke_session` → callback dispatch `USER_FORCE_LOGOUT`).
        #
        # Bản cũ gọi `POST /api/security/revoke-session/{id}` — một endpoint
        # KHÔNG TỒN TẠI: router `security` chỉ khai login-history,
        # suspicious-logins, confirm-login, secure-account và trusted-devices.
        # Nó lại lấy `id` từ `/api/security/login-history`, tức bảng LỊCH SỬ
        # ĐĂNG NHẬP chứ không phải `user_session`. Ca test cũ vì thế hỏng ở HAI
        # tầng độc lập, và chữa riêng chuyện hai phiên cùng thiết bị không đủ
        # để nó xanh.
        revoke_res = await client.delete(f"/api/sessions/{session_a_id}")
        assert revoke_res.status_code == 204, (
            f"DELETE /api/sessions/{session_a_id} phải trả 204, nhận "
            f"{revoke_res.status_code}: {revoke_res.text}"
        )
        log.info(f"✅ Revoked Session A (id={session_a_id})")

        # --- Bước 5: A phải bị đá, và đá vì ĐÚNG phiên của nó -------------
        try:
            await asyncio.wait_for(logout_a.wait(), timeout=10)
        except asyncio.TimeoutError:
            pytest.fail(
                "Client A KHÔNG nhận force_logout_batch sau 10s. "
                "`emit_force_logout` bắn vào room "
                f"{socket_manager.session_room(session_a_id)}; A không nhận "
                "nghĩa là nó không ở trong room đó, hoặc callback hậu-commit của "
                "revoke_session đã không chạy."
            )
        assert nhan_a == [{"revoked_jtis": [r_jti_a]}], (
            "Payload A nhận phải nêu ĐÚNG r_jti của phiên A. Một sự kiện "
            "`revoked_jtis: []` là lệnh đăng xuất TOÀN BỘ phiên — đúng cái mà "
            f"thu hồi có mục tiêu phải tránh. Thực nhận: {nhan_a}"
        )
        log.info("✅ Client A correctly received targeted logout event")

        # --- Bước 6: B không được hề hấn gì -------------------------------
        await asyncio.sleep(1.5)  # Wait to ensure no stray event
        assert not logout_b.is_set(), (
            "❌ BUG: Client B nhận force_logout_batch dù phiên B không bị thu "
            f"hồi. Payload: {nhan_b}"
        )
        assert sio_b.connected, "❌ BUG: Client B was unexpectedly disconnected!"

        # Còn kết nối chưa chứng minh còn HỢP LỆ: socket đứt hay không là việc
        # của tầng vận chuyển. `revalidate_auth` là phép kiểm phía server, đi qua
        # cả ba tầng — Redis `session:{jti}`, `user_blacklist:{user_id}`, và một
        # hàng CSDL khớp ĐÚNG jti — nên nó phân biệt được "B còn sống" với "B đã
        # bị thu hồi nhưng socket chưa kịp rụng".
        ack_b = await sio_b.call("revalidate_auth", timeout=10)
        assert ack_b == {"valid": True}, (
            f"revalidate_auth của B phải trả valid=True, thực nhận: {ack_b}"
        )
        log.info(
            "✅ Client B remains connected AND revalidates — Targeted Revocation VERIFIED!"
        )

        # --- Bước 7: sổ phiên phía server cũng phải khớp -------------------
        sau_res = await client.get("/api/sessions")
        assert sau_res.status_code == 200, f"GET /api/sessions lỗi: {sau_res.text}"
        sau_body = sau_res.json()
        con_lai = [s for s in sau_body["sessions"] if s["is_active"]]
        assert [s["refresh_jti"] for s in con_lai] == [r_jti_b], (
            "Sau thu hồi, chỉ phiên B được còn hoạt động. Thực tế: "
            f"{[(s['id'], s['device_type'], s['refresh_jti'][:8]) for s in con_lai]}"
        )
        assert sau_body["current_session_id"] == session_b_id, (
            "current_session_id sau thu hồi phải vẫn là B "
            f"(id={session_b_id}), backend trả {sau_body['current_session_id']}"
        )

    finally:
        if sio_a.connected:
            await sio_a.disconnect()
        if sio_b.connected:
            await sio_b.disconnect()
        await session_a.close()
        await session_b.close()


# =============================================================================
# /auth/refresh KHÔNG được hồi sinh phiên đã chết trong CSDL
# =============================================================================
#
# Sự cố (đã đo bằng probe trên nền 876be1a4): logout khi lệnh GHI Redis lỗi thì
# `safe_redis_delete` nuốt lỗi và `safe_redis_set` ném nhưng logout nuốt tiếp ⇒
# `/auth/logout` trả 204, hàng `user_session` ĐÃ `revoked`, nhưng khoá
# `session:{jti}` còn nguyên và không có `blacklist:{jti}`. Redis hồi thì
# `/auth/refresh` trả 200 và XOAY chính hàng đã thu hồi, vì
# `update_session_activity` tra hàng bằng `get_by_jti` — không lọc
# `revoked_at`, không lọc hết hạn.
#
# Tầng chủ sở hữu bất biến "chỉ xoay phiên còn sống": repository
# (`get_live_by_refresh_jti_for_update`, dùng chung vị từ với
# `get_by_refresh_jti_and_user` của deps.py STEP 4b). Service chỉ phân loại
# hàng chết (401 INVALID_TOKEN) với hàng không có (desync, 401 thường).
#
# Chính sách với hàng chết — KHUYẾN NGHỊ của bản preview, CHỜ owner chốt (các ca
# ghim nó mang hậu tố `OWNER_DECISION`): 401 `INVALID_TOKEN` y như mọi refresh bị
# từ chối, nhưng KHÔNG tăng `refresh_fail`, KHÔNG gọi `invalidate_all_sessions`
# và KHÔNG gửi lệnh Redis nào. Khoá `session:{jti}` sót lại được để yên: mọi nơi
# đọc nó (refresh, deps STEP 4b, socket connect, `revalidate_auth`) đều tra lại
# hàng CSDL, và nó hết hạn cùng token. Router phân biệt bằng lỗi miền
# `RefreshSessionNotLive`, bắt TRƯỚC các nhánh `InvalidToken` chung.

LOGIN_URL = "/api/auth/login"
LOGOUT_URL = "/api/auth/logout"
REFRESH_URL = "/api/auth/refresh"
CHECK_STATUS_URL = "/api/auth/check-status"

# Lệnh GHI của redis-py mà logout/refresh có thể chạm. Lệnh ĐỌC để nguyên — đúng
# kiểu sự cố probe đã đo: Redis trả lời GET/EXISTS nhưng mọi lệnh ghi đều lỗi.
_REDIS_WRITE_COMMANDS = ("set", "delete", "expire", "incr", "getdel", "eval", "setex")


def _new_breaker() -> CircuitBreaker:
    """Breaker mới, đóng, đếm lỗi = 0 (cùng tham số với `app/database.py`)."""
    return CircuitBreaker(fail_max=5, timeout_duration=timedelta(seconds=60))


@pytest.fixture
def fresh_breaker(monkeypatch):
    """Mỗi ca một circuit breaker RIÊNG — ca này cố ý làm Redis lỗi.

    `redis_breaker` là singleton cấp module (`fail_max=5`); dùng chung thì lỗi
    tiêm ở đây có thể mở breaker và làm đỏ ca KHÁC. `safe_redis_*` tra
    `redis_breaker` như biến toàn cục của module lúc gọi, nên thay ở đây là đủ.
    Gọi giá trị trả về = "Redis hồi": breaker đóng, sạch bộ đếm lỗi.
    """
    monkeypatch.setattr(db_module, "redis_breaker", _new_breaker())

    def _recover():
        monkeypatch.setattr(db_module, "redis_breaker", _new_breaker())

    return _recover


@contextmanager
def _redis_writes_down():
    """Mọi lệnh GHI của client Redis dùng chung với app đều ném ConnectionError."""

    async def _down(*args, **kwargs):
        raise RedisConnectionError("tiêm lỗi: Redis từ chối lệnh ghi")

    with ExitStack() as stack:
        for name in _REDIS_WRITE_COMMANDS:
            stack.enter_context(patch.object(db_module.redis_client, name, _down))
        yield


async def _post_with_cookies(client, url: str, **cookies):
    """POST chỉ mang ĐÚNG các cookie truyền vào (như FE: không có Bearer header)."""
    client.cookies.clear()
    try:
        return await client.post(
            url,
            headers={"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())},
        )
    finally:
        client.cookies.clear()


async def _check_access(client, access_token: str):
    """Một request cần đăng nhập, chỉ mang cookie access_token."""
    client.cookies.clear()
    try:
        return await client.get(
            CHECK_STATUS_URL, headers={"Cookie": f"access_token={access_token}"}
        )
    finally:
        client.cookies.clear()


async def _login_as(client, user: dict, ua: str | None = None):
    """Đăng nhập, trả (access_token, refresh_token, refresh_jti)."""
    client.cookies.clear()
    try:
        res = await client.post(
            LOGIN_URL,
            data={"username": user["username"], "password": user["password"]},
            headers={"User-Agent": ua} if ua else None,
        )
    finally:
        client.cookies.clear()
    assert res.status_code == 200, res.text
    access = res.cookies.get("access_token")
    refresh = res.cookies.get("refresh_token")
    assert access and refresh, "login phải đặt cả hai cookie"
    jti = jwt.decode(
        refresh, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
    )["jti"]
    return access, refresh, jti


async def _row_by_id(row_id: int):
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(
                select(models.UserSession).where(models.UserSession.id == row_id)
            )
        ).scalar_one()


async def _row_by_jti(jti: str):
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(
                select(models.UserSession).where(models.UserSession.refresh_jti == jti)
            )
        ).scalar_one_or_none()


def _issued_token_cookies(res) -> list:
    """Các Set-Cookie PHÁT token mới (access/refresh có giá trị khác rỗng).

    Cookie xoá (giá trị rỗng) không tính: một 401 xoá cookie là hợp lệ, một 401
    phát token mới thì không.
    """
    issued = []
    for raw in res.headers.get_list("set-cookie"):
        name, _, rest = raw.partition("=")
        value = rest.split(";", 1)[0].strip().strip('"')
        if name.strip() in ("access_token", "refresh_token") and value:
            issued.append(raw)
    return issued


async def _logout_during_redis_write_outage(
    client, test_redis_client, user: dict, access: str, refresh: str, jti: str, recover
):
    """Logout trong lúc Redis từ chối lệnh ghi; Redis hồi. Trả hàng CSDL sau logout.

    Kiểm TIỀN ĐỀ ngay tại đây — không có chúng thì ca kiểm phía sau xanh/đỏ
    chẳng chứng minh gì: logout 204, hàng CSDL đã thu hồi, khoá `session:` còn
    nguyên, không có blacklist.
    """
    with _redis_writes_down():
        out = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    recover()

    assert out.status_code == 204, out.text
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "tiền đề: logout phải ghi được revoked_at vào CSDL"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: lệnh ghi Redis phải hỏng thật — khoá session: còn nguyên"
    )
    assert not await test_redis_client.exists(f"blacklist:{jti}"), (
        "tiền đề: không có blacklist cho refresh jti"
    )
    return row


async def _kill_session_during_redis_write_outage(
    client, test_redis_client, user: dict, recover, ua: str | None = None
):
    """Đăng nhập rồi logout trong lúc Redis từ chối lệnh ghi (tiền đề: hàm trên)."""
    access, refresh, jti = await _login_as(client, user, ua)
    row = await _logout_during_redis_write_outage(
        client, test_redis_client, user, access, refresh, jti, recover
    )
    return access, refresh, jti, row


async def _dead_session(
    kind: str, client, test_redis_client, user: dict, recover, ua: str | None = None
):
    """Một phiên CHẾT trong CSDL mà khoá `session:{jti}` còn nguyên — hai cách chết.

    * ``revoked``: logout trong lúc Redis từ chối lệnh ghi (sự cố probe đã đo).
    * ``expired``: `expires_at` đã qua, chưa ai thu hồi.
    """
    if kind == "revoked":
        return await _kill_session_during_redis_write_outage(
            client, test_redis_client, user, recover, ua=ua
        )
    assert kind == "expired", kind
    access, refresh, jti = await _login_as(client, user, ua)
    row = await _expire_row_in_db_only(test_redis_client, user, jti)
    return access, refresh, jti, row


async def _expire_row_in_db_only(
    test_redis_client, user: dict, jti: str, ago: timedelta = timedelta(minutes=1)
):
    """Hàng CSDL của ``jti`` HẾT HẠN (`expires_at` đã qua ``ago``), CHƯA bị thu hồi;
    khoá `session:{jti}` còn nguyên. Trả hàng sau khi sửa.

    Không phải trạng thái dựng: /refresh xoay giữ `expires_at` TUYỆT ĐỐI của
    phiên (`test_refresh_rotation_keeps_absolute_session_expiry`) nhưng đặt
    `session:{jti mới}` với trọn TTL của refresh token mới — khoá sống lâu hơn
    hàng. ``ago`` nhỏ thì một "ân hạn" lén thêm vào vị từ cũng bị thấy.
    """
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(expires_at=datetime.now(timezone.utc) - ago)
        )
        await s.commit()
    row = await _row_by_jti(jti)
    assert row.revoked_at is None and row.expires_at <= datetime.now(timezone.utc), (
        "tiền đề: hàng phải hết hạn và CHƯA bị thu hồi"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: khoá session: còn nguyên"
    )
    return row


def _refresh_fail_key(user: dict) -> str:
    return f"refresh_fail:{user['username']}"


@pytest.mark.asyncio
async def test_refresh_after_logout_during_redis_write_outage_is_refused(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Phiên đã thu hồi trong CSDL ⇒ refresh 401 INVALID_TOKEN, dù Redis còn khoá."""
    _, refresh, _, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 401, res.text
    assert res.json().get("error_code") == "INVALID_TOKEN", res.text


@pytest.mark.asyncio
async def test_refused_dead_session_refresh_writes_no_new_redis_session(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """CSDL quyết TRƯỚC khi ghi xoay: không có khoá `session:` MỚI nào sau 401."""
    _, refresh, jti, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )

    await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    session_keys = set(await test_redis_client.keys("session:*"))
    assert session_keys <= {f"session:{jti}"}, (
        f"refresh bị từ chối vẫn ghi xoay vào Redis: {sorted(session_keys)}"
    )


@pytest.mark.asyncio
async def test_refused_dead_session_refresh_issues_no_new_cookies(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Không phát cookie token mới cho phiên đã chết."""
    _, refresh, _, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert _issued_token_cookies(res) == [], (
        f"status={res.status_code} vẫn phát token: {_issued_token_cookies(res)}"
    )


@pytest.mark.asyncio
async def test_refused_dead_session_refresh_leaves_db_row_untouched(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Hàng đã thu hồi giữ nguyên refresh_jti, last_activity_at, revoked_at."""
    _, refresh, jti, before = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )

    await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.last_activity_at, after.revoked_at) == (
        jti,
        before.last_activity_at,
        before.revoked_at,
    ), "hàng đã thu hồi bị xoay/chạm tới"


# Lệnh GHI (kể cả `pipeline`, cửa vào MULTI/EXEC) mà app có thể gửi qua client
# Redis dùng chung. Rộng hơn `_REDIS_WRITE_COMMANDS` có chủ ý: ở đây ta GHI LẠI
# chứ không tiêm lỗi, và một lệnh sót khỏi danh sách là một lệnh ghi lọt máy đo.
_REDIS_WRITE_SPY = (
    "set", "setex", "psetex", "setnx", "getset", "getdel", "getex",
    "delete", "unlink", "expire", "pexpire", "expireat", "persist",
    "incr", "incrby", "decr", "decrby", "eval", "evalsha",
    "hset", "hdel", "sadd", "srem", "zadd", "zrem", "lpush", "rpush",
    "publish", "pipeline",
)


@contextmanager
def _record_redis_writes():
    """Ghi lại (tên lệnh, 16 ký tự đầu của khoá — `session:` + tiền tố JTI, không
    in nguyên JTI) MỌI lệnh ghi app gửi qua client Redis dùng chung; lệnh vẫn
    được chuyển tiếp thật."""
    calls: list = []

    def _spy(name, real):
        if inspect.iscoroutinefunction(real):
            async def _recorded(*args, **kwargs):
                calls.append((name, str(args[0])[:16] if args else ""))
                return await real(*args, **kwargs)
        else:
            def _recorded(*args, **kwargs):
                calls.append((name, str(args[0])[:16] if args else ""))
                return real(*args, **kwargs)
        return _recorded

    with ExitStack() as stack:
        for name in _REDIS_WRITE_SPY:
            real = getattr(db_module.redis_client, name, None)
            if real is not None:
                stack.enter_context(
                    patch.object(db_module.redis_client, name, _spy(name, real))
                )
        yield calls


@pytest.mark.asyncio
async def test_refused_dead_session_refresh_sends_no_redis_write(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Nhánh hàng chết không gửi lệnh GHI Redis nào: không dọn khoá, không
    blacklist, không đếm `refresh_fail`. CSDL đã quyết; một lệnh Redis ở đây chỉ
    có thể đổi 401 thành lỗi (breaker mở) hoặc thành một kết cục khác."""
    _, refresh, _, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )

    with _record_redis_writes() as writes:
        # Máy đo phải bắt được lệnh ghi đi qua ĐÚNG đường app dùng, nếu không
        # "0 lệnh ghi" bên dưới chẳng chứng minh gì.
        await db_module.safe_redis_set("p1c:spy-probe", "1", ex=5)
        assert writes == [("set", "p1c:spy-probe")], f"máy đo hỏng: {writes}"
        writes.clear()

        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
    await test_redis_client.delete("p1c:spy-probe")

    assert res.status_code == 401, res.text
    assert writes == [], f"refresh bị từ chối vẫn ghi Redis: {writes}"


@pytest.mark.asyncio
async def test_refused_dead_session_refresh_leaves_stale_session_key_in_place(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Khoá `session:{jti}` sót lại KHÔNG bị dọn hay sửa, dù refresh lặp nhiều lần.

    Để yên là chủ đích: nó không cấp gì (xem nhóm ca "khoá cũ còn mà không cấp
    quyền" phía dưới) và tự hết hạn cùng token.
    """
    user = regular_user_in_db
    _, refresh, jti, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, user, fresh_breaker
    )
    key = f"session:{jti}"
    ttl_before = await test_redis_client.ttl(key)
    try:
        for _ in range(settings.REFRESH_MAX_FAILURES + 1):
            await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

        assert await test_redis_client.get(key) == str(user["id"]), (
            "khoá session: cũ bị xoá/sửa sau khi CSDL đã từ chối"
        )
        assert 0 < await test_redis_client.ttl(key) <= ttl_before, "TTL khoá cũ bị đổi"
    finally:
        # Bản dọn khoá + đếm (đối chứng âm) chạm ngưỡng ⇒ user_blacklist; dọn để
        # ca đỏ vì ĐÚNG một lý do, không kèm lỗi teardown `assert_redis_sach`.
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_repeated_dead_session_refresh_does_not_revoke_other_sessions_OWNER_DECISION(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Cookie của MỘT phiên chết gửi lại quá ngưỡng `REFRESH_MAX_FAILURES` vẫn
    không kéo theo `invalidate_all_sessions`: không `user_blacklist`, phiên KHÁC
    của cùng người dùng còn sống và còn refresh được."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    _, refresh_dead, _, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, user, fresh_breaker, ua=UA_DESKTOP
    )
    _, refresh_live, jti_live = await _login_as(client, user, ua=UA_MOBILE)
    try:
        for _ in range(settings.REFRESH_MAX_FAILURES + 1):
            await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_dead)

        assert not await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "phiên chết kéo theo user_blacklist cho cả người dùng"
        )
        assert (await _row_by_jti(jti_live)).revoked_at is None
        live = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_live)
        assert live.status_code == 200, (
            f"phiên còn sống của cùng người dùng bị kéo chết theo: {live.text}"
        )
    finally:
        # Ca đỏ không được để rác làm đỏ ca KHÁC (hàng rào `assert_redis_sach`).
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["revoked", "expired"])
async def test_repeated_dead_session_refresh_is_not_counted_OWNER_DECISION(
    kind, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Hàng chết KHÔNG được đếm là lạm dụng: gửi lại quá ngưỡng, lần nào cũng 401
    `INVALID_TOKEN` (không bao giờ 429 `REFRESH_ABUSE_LOCKED`), `refresh_fail`
    vắng mặt từ đầu tới cuối."""
    user = regular_user_in_db
    _, refresh, _, _ = await _dead_session(
        kind, client, test_redis_client, user, fresh_breaker
    )
    lan = settings.REFRESH_MAX_FAILURES + 1
    try:
        answers = []
        for _ in range(lan):
            res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
            answers.append((res.status_code, res.json().get("error_code")))

        assert answers == [(401, "INVALID_TOKEN")] * lan, answers
        assert await test_redis_client.get(_refresh_fail_key(user)) is None
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_refresh_refuses_expired_session_row(
    client, regular_user_in_db, fresh_breaker
):
    """Hàng hết hạn (`expires_at` đã qua) không được xoay, dù JWT và Redis còn hạn.

    deps.py STEP 4b đã từ chối access token của hàng hết hạn; trước bản vá,
    refresh vẫn xoay nó và phát token mà deps sẽ từ chối ngay sau đó.
    """
    _, refresh, jti = await _login_as(client, regular_user_in_db)
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        )
        await s.commit()

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 401, res.text
    assert res.json().get("error_code") == "INVALID_TOKEN", res.text


@pytest.mark.asyncio
async def test_refresh_does_not_rotate_row_owned_by_another_user(
    client, regular_user_in_db, fresh_breaker
):
    """Hàng mang jti của token nhưng thuộc người dùng KHÁC ⇒ không xoay (401)."""
    _, refresh, jti = await _login_as(client, regular_user_in_db)
    async with AsyncSessionLocal() as s:
        other = models.User(
            username="p1_other_session_owner",
            email="p1_other_session_owner@test.com",
            password_hash="x",
            role="user",
            status="active",
        )
        s.add(other)
        await s.flush()
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(user_id=other.id)
        )
        await s.commit()

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 401, res.text
    assert (await _row_by_jti(jti)) is not None, "hàng của người khác bị xoay mất jti"


@pytest.mark.asyncio
async def test_refresh_with_no_db_row_for_jti_is_uncounted_desync_401(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Redis `session:{jti}` matches the user but NO DB row carries the jti
    (desync) ⇒ the plain re-login 401 (`HTTP_401`, not the dead-row
    `INVALID_TOKEN`), not counted in `refresh_fail`, no token cookie issued."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(refresh_jti=str(uuid.uuid4()))
        )
        await s.commit()
    assert await _row_by_jti(jti) is None, "tiền đề: không hàng nào còn mang jti"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: khoá session: còn nguyên, khớp người dùng"
    )

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    outcome = (
        res.status_code,
        res.json().get("error_code"),
        await test_redis_client.get(_refresh_fail_key(user)),
    )
    assert outcome == (401, "HTTP_401", None), res.text
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)


@pytest.mark.asyncio
async def test_refresh_rotation_keeps_absolute_session_expiry(
    client, regular_user_in_db, fresh_breaker
):
    """A successful refresh rotates the row's `refresh_jti` but never moves
    `expires_at`: the session keeps the absolute deadline set at login."""
    _, refresh, jti = await _login_as(client, regular_user_in_db)
    before = await _row_by_jti(jti)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
    after = await _row_by_id(before.id)

    assert res.status_code == 200, res.text
    assert after.refresh_jti != jti, "tiền đề: hàng phải được xoay"
    assert after.expires_at == before.expires_at, (
        f"refresh dời hạn phiên: {before.expires_at} -> {after.expires_at}"
    )


async def _wait_for_lock_waiter(timeout: float = 15.0) -> None:
    """Chờ tới khi có một backend đang CHỜ KHOÁ trong CSDL test.

    Mỗi lượt hỏi một kết nối mới: `pg_stat_activity` bị chụp một lần mỗi giao
    dịch, hỏi lại trong cùng giao dịch sẽ không thấy gì mới.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with AsyncSessionLocal() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
                    )
                )
            ).scalar()
        if waiting:
            return
        await asyncio.sleep(0.05)
    pytest.fail("refresh không hề chờ khoá hàng user_session — tiền đề ca kiểm hỏng")


@pytest.mark.asyncio
async def test_refresh_waits_for_inflight_revoke_then_refuses(
    client, regular_user_in_db, fresh_breaker
):
    """Revoke đang bay (đã UPDATE, chưa COMMIT) thắng refresh đến sau.

    `FOR UPDATE` bắt refresh chờ khoá hàng; PostgreSQL kiểm lại vị từ trên bản
    đã commit ⇒ hàng đã thu hồi ⇒ 401. Thiếu khoá: refresh đọc bản cũ (chưa thu
    hồi), xoay, rồi ghi đè lên đúng hàng vừa bị thu hồi ⇒ 200.
    """
    _, refresh, jti = await _login_as(client, regular_user_in_db)
    row = await _row_by_jti(jti)

    blocker = AsyncSessionLocal()
    try:
        await blocker.execute(
            update(models.UserSession)
            .where(models.UserSession.id == row.id)
            .values(revoked_at=datetime.now(timezone.utc))
        )
        pending = asyncio.create_task(
            _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
        )
        try:
            await _wait_for_lock_waiter()
        finally:
            await blocker.commit()
        res = await asyncio.wait_for(pending, timeout=30)
    finally:
        await blocker.close()

    assert res.status_code == 401, res.text


# -----------------------------------------------------------------------------
# Breaker mở GIỮA lúc đọc `session:{jti}` thành công và lúc CSDL từ chối: nhánh
# hàng chết không gọi Redis nên kết cục vẫn là 401. Ca này là CHUÔNG cho ai thêm
# lại một lệnh Redis vào nhánh chết: `safe_redis_*` chỉ nuốt
# ConnectionError/TimeoutError, `CircuitBreakerError` đi xuyên qua và rơi vào
# `except Exception` của router ⇒ 500.
# -----------------------------------------------------------------------------

_DEAD_ROW_REFUSAL = ("INVALID_TOKEN", "Invalid or expired refresh token")


async def _assert_refused_like_plain_dead_row(res, test_redis_client, jti, before):
    """Kết cục của refresh bằng hàng chết khi Redis trục trặc phải trùng ca thường."""
    assert res.status_code == 401, res.text
    body = res.json()
    assert (body.get("error_code"), body.get("detail")) == _DEAD_ROW_REFUSAL, res.text
    assert not {"access_token", "refresh_token", "token_type", "user"} & set(body), (
        f"401 mà thân phản hồi mang token/phiên: {res.text}"
    )
    assert "eyJ" not in res.text, f"thân phản hồi chứa chuỗi dạng JWT: {res.text}"
    assert _issued_token_cookies(res) == [], (
        f"status={res.status_code} vẫn phát token: {_issued_token_cookies(res)}"
    )
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.last_activity_at) == (
        jti,
        before.revoked_at,
        before.last_activity_at,
    ), "hàng đã thu hồi bị xoay/chạm tới"
    session_keys = set(await test_redis_client.keys("session:*"))
    assert session_keys <= {f"session:{jti}"}, (
        f"refresh bị từ chối vẫn ghi xoay vào Redis: {sorted(session_keys)}"
    )


@pytest.mark.asyncio
async def test_dead_session_refresh_stays_401_when_breaker_opens_after_session_read(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Breaker mở ngay sau phép GET khoá phiên (tải đồng thời) ⇒ vẫn 401 như thường."""
    _, refresh, jti, before = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )
    real_get = db_module.redis_client.get
    tripped_after = []

    async def _get_then_trip_breaker(key, *args, **kwargs):
        value = await real_get(key, *args, **kwargs)
        if key == f"session:{jti}":
            db_module.redis_breaker.open()
            tripped_after.append(key)
        return value

    with patch.object(db_module.redis_client, "get", _get_then_trip_breaker):
        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    # Tiền đề: lỗi đã được tiêm THẬT — breaker mở ngay sau phép đọc khoá phiên.
    assert tripped_after == [f"session:{jti}"]
    assert db_module.redis_breaker.current_state == CircuitBreakerState.OPEN

    await _assert_refused_like_plain_dead_row(res, test_redis_client, jti, before)


# -----------------------------------------------------------------------------
# Không đếm ≠ không ghi nhận: từ chối vì hàng chết vẫn là một sự kiện bảo mật,
# và log của nó chỉ mang TIỀN TỐ JTI.
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dead_session_refusal_is_logged_as_security_event(
    client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Đúng MỘT sự kiện `REFRESH_DEAD_SESSION`, mang tiền tố JTI và id hàng."""
    _, refresh, jti, before = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"):
        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 401, res.text
    events = [
        r.getMessage()
        for r in caplog.records
        if r.name == "app.services.session_service"
        and "REFRESH_DEAD_SESSION" in r.getMessage()
    ]
    assert len(events) == 1, events
    assert f'"old_refresh_jti":"{jti[:8]}"' in events[0], events[0]
    assert f'"session_id":{before.id}' in events[0], events[0]


@pytest.mark.asyncio
async def test_dead_session_refusal_logs_never_carry_the_full_jti(
    client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Không log nào của app (mọi mức, mọi module) trên đường từ chối hàng chết
    in NGUYÊN refresh JTI của phiên."""
    _, refresh, jti, _ = await _kill_session_during_redis_write_outage(
        client, test_redis_client, regular_user_in_db, fresh_breaker
    )
    caplog.clear()

    with caplog.at_level(logging.DEBUG, logger="app"):
        await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    app_logs = [r.getMessage() for r in caplog.records if r.name.startswith("app")]
    assert app_logs, "máy đo hỏng: không bắt được log nào của app"
    lo = [m[:200] for m in app_logs if jti in m]
    assert lo == [], f"log in nguyên JTI của phiên: {lo}"


# -----------------------------------------------------------------------------
# Khoá `session:{jti}` cũ CÒN mà không cấp gì. Mỗi nơi đọc khoá ấy tự tra hàng
# CSDL: refresh (ở trên), deps.py STEP 4b (HTTP), socket connect
# (`_get_user_from_token`) và `revalidate_auth`. Mỗi ca có ĐỐI CHỨNG: cùng token,
# lúc hàng còn sống, được nhận — nên thứ duy nhất đổi giữa hai lần là hàng CSDL.
# -----------------------------------------------------------------------------


@asynccontextmanager
async def _sio():
    """Một Socket.IO client riêng (aiohttp), luôn đóng sạch."""
    import aiohttp

    http = aiohttp.ClientSession()
    sio = socketio.AsyncClient(http_session=http)
    try:
        yield sio
    finally:
        if sio.connected:
            await sio.disconnect()
        await http.close()


@pytest.mark.asyncio
async def test_stale_session_key_does_not_authenticate_http_request(
    client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Access token của phiên đã chết: khoá `session:` còn, deps STEP 4b từ chối."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    assert (await _check_access(client, access)).status_code == 200, (
        "đối chứng hỏng: token phải được nhận khi hàng còn sống"
    )
    before = await _logout_during_redis_write_outage(
        client, test_redis_client, user, access, refresh, jti, fresh_breaker
    )
    access_jti = jwt.decode(
        access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
    )["jti"]
    assert not await test_redis_client.exists(f"blacklist:{access_jti}"), (
        "tiền đề: access token không bị blacklist"
    )
    assert not await test_redis_client.exists(f"user_blacklist:{user['id']}")
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"):
        res = await _check_access(client, access)

    assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), (
        res.text
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    assert any(
        "no non-revoked DB row" in r.getMessage()
        for r in caplog.records
        if r.name == "app.core.deps"
    ), "401 không đến từ phép đối chiếu CSDL của deps STEP 4b"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.last_activity_at) == (
        jti,
        before.revoked_at,
        before.last_activity_at,
    )


@pytest.mark.asyncio
async def test_stale_session_key_does_not_open_socket_connection(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Socket connect (`_get_user_from_token`) bằng access token của phiên chết:
    khoá `session:` còn, CSDL từ chối, kết nối bị khước."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert sio.connected, "đối chứng hỏng: phải kết nối được khi hàng còn sống"

    before = await _logout_during_redis_write_outage(
        client, test_redis_client, user, access, refresh, jti, fresh_breaker
    )
    assert not await test_redis_client.exists(f"user_blacklist:{user['id']}")
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"):
        async with _sio() as sio:
            with pytest.raises(socketio.exceptions.ConnectionError):
                await sio.connect(
                    test_server, auth={"token": access}, transports=["websocket"]
                )
            assert not sio.connected

    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "khoá session: phải CÒN — thứ khước từ là CSDL, không phải Redis"
    )
    assert any(
        "no non-revoked DB session" in r.getMessage()
        for r in caplog.records
        if r.name == "app.socket_manager"
    ), "khước từ không đến từ phép đối chiếu CSDL của socket connect"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.last_activity_at) == (
        jti,
        before.revoked_at,
        before.last_activity_at,
    )


@pytest.mark.asyncio
async def test_stale_session_key_fails_socket_revalidation(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Socket ĐANG nối, phiên bị thu hồi trong CSDL mà Redis không hay biết:
    `revalidate_auth` trả không hợp lệ dù khoá `session:` còn.

    Lần kiểm SAU chạy handler thật của server với sid thật, gọi thẳng thay vì qua
    ACK: handler ngắt kết nối TRƯỚC khi trả, nên ACK có thể rơi (cùng lý do
    test_websocket_security chấp nhận TimeoutError) — gọi thẳng thì phán quyết
    luôn đọc được.
    """
    user = regular_user_in_db
    access, _, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ khi hàng còn sống"
        )
        sid = sio.get_sid("/")

        async with AsyncSessionLocal() as s:
            await s.execute(
                update(models.UserSession)
                .where(models.UserSession.refresh_jti == jti)
                .values(revoked_at=datetime.now(timezone.utc))
            )
            await s.commit()
        before = await _row_by_jti(jti)
        assert await test_redis_client.get(f"session:{jti}") == str(user["id"])
        assert not await test_redis_client.exists(f"user_blacklist:{user['id']}")
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"):
            verdict = await socket_manager.revalidate_auth(sid)

    assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "khoá session: phải CÒN — thứ khước từ là CSDL, không phải Redis"
    )
    # Bộ render JSON của log thoát "/" thành "\/" — so phần KHÔNG có "/".
    assert any(
        "in DB (exact jti)" in r.getMessage()
        for r in caplog.records
        if r.name == "app.socket_manager"
    ), "phán quyết không đến từ phép đối chiếu CSDL của revalidate_auth"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.last_activity_at) == (
        jti,
        before.revoked_at,
        before.last_activity_at,
    )


# -----------------------------------------------------------------------------
# LOGOUT: 204 CHỈ KHI HÀNG CSDL ĐÃ THU HỒI VÀ ĐÃ COMMIT. Hàng CSDL là thứ mọi
# đường đọc phiên tin (deps STEP 4b, socket, `/refresh`); lệnh ghi Redis chỉ là
# lối nhanh — Redis hỏng một mình thì hàng CSDL vẫn khước từ (nhóm ca "khoá cũ
# còn mà không cấp quyền" ngay trên). Khi chính hàng CSDL không được commit, 204
# là lời nói dối: client (`useAuth.ts`) đọc nó là "backend xác nhận phiên chết".
# -----------------------------------------------------------------------------


@contextmanager
def _request_db_commit_fails():
    """Session CSDL của request có `commit()` ném `OperationalError`; mọi thứ khác
    thật. Trả danh sách lượt COMMIT đã thử — để ca kiểm chứng minh lỗi tiêm tới
    được đúng chỗ, không xanh vì COMMIT chưa từng được gọi."""
    from app.main import fastapi_app

    attempts: list = []

    async def _get_db_commit_fails():
        async with AsyncSessionLocal() as s:
            async def _commit():
                attempts.append("commit")
                raise OperationalError(
                    "COMMIT", {}, Exception("tiêm lỗi: CSDL từ chối COMMIT")
                )

            s.commit = _commit
            yield s

    fastapi_app.dependency_overrides[db_module.get_db] = _get_db_commit_fails
    try:
        yield attempts
    finally:
        fastapi_app.dependency_overrides.pop(db_module.get_db, None)


def _status_and_code(res) -> tuple:
    """(status, error_code) — `error_code` là None khi thân rỗng (204)."""
    return res.status_code, (res.json().get("error_code") if res.content else None)


def _deleted_auth_cookies(res) -> set:
    """(tên, path) các cookie token mà phản hồi XOÁ (`Max-Age=0`)."""
    deleted = set()
    for raw in res.headers.get_list("set-cookie"):
        name, _, rest = raw.partition("=")
        attrs = {}
        for part in rest.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            attrs[key.lower()] = value
        if name.strip() in ("access_token", "refresh_token") and attrs.get("max-age") == "0":
            deleted.add((name.strip(), attrs.get("path")))
    return deleted


@pytest.mark.asyncio
async def test_logout_is_not_204_when_db_revoke_is_not_committed(
    client, regular_user_in_db, test_redis_client
):
    """COMMIT hỏng, Redis lành ⇒ 500 `SESSION_REVOCATION_ERROR`, không phải 204.

    Tiền đề đo ngay trong ca: lệnh ghi Redis đã chạy (khoá `session:` mất) mà
    hàng CSDL — đọc bằng session MỚI — vẫn sống. Redis lành không cứu được: nguồn
    chuẩn vẫn ghi phiên này là đang sống.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)

    with _request_db_commit_fails() as commits:
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )

    assert commits, "tiền đề: logout phải thử COMMIT"
    assert not await test_redis_client.exists(f"session:{jti}"), (
        "tiền đề: lệnh ghi Redis của logout phải đã chạy"
    )
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, (
        "tiền đề: hàng CSDL phải còn sống sau COMMIT hỏng"
    )
    assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), (
        f"logout báo {res.status_code} trong khi hàng CSDL chưa thu hồi: {res.text!r}"
    )


@pytest.mark.asyncio
async def test_logout_is_not_204_when_neither_redis_nor_db_revoked_the_session(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Redis từ chối lệnh ghi VÀ COMMIT hỏng ⇒ không 204.

    Không tầng nào thu hồi: Redis hồi lại thì access token cũ vẫn được nhận như
    chưa hề logout. Tiền đề ấy đo TRƯỚC, để thấy một 204 ở đây nói ngược hẳn sự
    thật.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)

    with _redis_writes_down(), _request_db_commit_fails() as commits:
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    fresh_breaker()

    assert commits, "tiền đề: logout phải thử COMMIT"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: lệnh ghi Redis phải hỏng thật — khoá session: còn nguyên"
    )
    assert (await _check_access(client, access)).status_code == 200, (
        "tiền đề: phiên phải còn nguyên — access token cũ vẫn được nhận"
    )
    assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), (
        f"logout báo {res.status_code} trong khi phiên còn sống: {res.text!r}"
    )


@pytest.mark.asyncio
async def test_logout_failure_response_still_clears_auth_cookies(
    client, regular_user_in_db
):
    """Logout thất bại vẫn XOÁ hai cookie token, đúng path như nhánh 204:
    trình duyệt áp `Set-Cookie` ở mọi mã trạng thái, và client đằng nào cũng đã
    dọn trạng thái cục bộ."""
    access, refresh, _ = await _login_as(client, regular_user_in_db)

    with _request_db_commit_fails() as commits:
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )

    assert commits, "tiền đề: logout phải thử COMMIT"
    assert _deleted_auth_cookies(res) == {("access_token", "/"), ("refresh_token", "/api")}, (
        res.status_code,
        res.headers.get_list("set-cookie"),
    )


# -----------------------------------------------------------------------------
# ĐỐI CHỨNG: thứ KHÔNG phải hàng chết vẫn đếm như cũ. Nhánh không-đếm phải hẹp
# đúng một lỗi miền; nới nó ra là mất bộ đếm chống lạm dụng của mọi ca khác.
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_blacklisted_refresh_token_is_still_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """`blacklist:{jti}` (token đã xoay/đã logout) ⇒ 401 VÀ `refresh_fail` = 1."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await test_redis_client.set(f"blacklist:{jti}", "rotated", ex=300)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), (
        res.text
    )
    assert await test_redis_client.get(_refresh_fail_key(user)) == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["expired"])
async def test_dead_session_token_already_blacklisted_is_still_counted(
    kind, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """BE-RC-a4[expired] — hàng HẾT HẠN mà CHƯA thu hồi (`revoked_at` NULL), token
    đã có `blacklist:{jti}` ⇒ bị chặn ở STEP 2 và giữ chính sách đếm cũ: 401
    `INVALID_TOKEN`, `refresh_fail` = 1 (hết hạn ≠ chủ động thu hồi).

    Gói socket việc 1 (owner Q2 15-12-2026, kế hoạch bản 2 B3-8): tham số
    `revoked` của ca này đã ĐẢO CHIỀU có chủ đích và tách sang
    `test_revoked_session_token_already_blacklisted_is_not_counted` — tách tham số,
    không xoá ca."""
    user = regular_user_in_db
    _, refresh, jti, _ = await _dead_session(
        kind, client, test_redis_client, user, fresh_breaker
    )
    await test_redis_client.set(f"blacklist:{jti}", "revoked", ex=300)
    try:
        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

        assert (res.status_code, res.json().get("error_code")) == (
            401,
            "INVALID_TOKEN",
        ), res.text
        assert await test_redis_client.get(_refresh_fail_key(user)) == "1"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_revoked_session_token_already_blacklisted_is_not_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """BE-RC-a4[revoked] — ĐẢO CHIỀU có chủ đích (gói socket việc 1, owner Q2
    15-12-2026): hàng ĐÃ THU HỒI (đăng xuất ghi được CSDL), token mang đúng jti
    cuối của hàng, đúng người; đã có `blacklist:{jti}` ⇒ STEP 2 chặn ⇒ 401
    `INVALID_TOKEN` nhưng KHÔNG đếm: `refresh_fail` vắng mặt.

    Trước việc 1 ca này là tham số `revoked` của
    `test_dead_session_token_already_blacklisted_is_still_counted` và khẳng định
    `refresh_fail` = 1."""
    user = regular_user_in_db
    _, refresh, jti, _ = await _dead_session(
        "revoked", client, test_redis_client, user, fresh_breaker
    )
    await test_redis_client.set(f"blacklist:{jti}", "revoked", ex=300)
    try:
        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

        outcome = (
            res.status_code,
            res.json().get("error_code"),
            await test_redis_client.get(_refresh_fail_key(user)),
        )
        assert outcome == (401, "INVALID_TOKEN", None), res.text
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_d3_3_rotated_away_jti_with_both_redis_keys_gone_is_still_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-3 (gói D D3, chặn nới lỏng — kế hoạch §4 D3, §8): token đã XOAY, Redis
    mất CẢ `blacklist:{cũ}` LẪN `session:{cũ}` ⇒ dùng lại token cũ vẫn là tái
    dùng: 401 `INVALID_TOKEN` VÀ `refresh_fail` = 1 — dù người dùng còn một phiên
    SỐNG (chính hàng vừa xoay).

    Thay `test_session_miss_refresh_is_still_counted` (owner Q-D9 / R114, 03-12):
    nay khoá `session:` vắng mà hàng CSDL của ĐÚNG jti sống thì làm mới được
    (D3-1). Thứ còn phải đếm là jti KHÔNG hàng nào mang — CSDL hỏi theo jti, không
    theo người dùng: hỏi "người dùng còn phiên sống nào không" thì ca này lọt.
    Vẫn đi qua nhánh `except InvalidToken` BÊN TRONG savepoint."""
    user = regular_user_in_db
    _, refresh_old, jti_old = await _login_as(client, user)
    _, jti_new = await _rotate(client, refresh_old)
    assert await _live_session_jtis(user["id"]) == [jti_new], (
        "tiền đề: người dùng còn ĐÚNG một phiên sống — hàng đã xoay sang jti mới"
    )
    assert not await test_redis_client.exists(f"session:{jti_old}"), (
        "tiền đề: lượt xoay đã xoá session:{cũ}"
    )
    assert await test_redis_client.delete(f"blacklist:{jti_old}") == 1, (
        "tiền đề: lượt xoay đã đặt blacklist:{cũ} — nay giả nó bị Redis đẩy ra"
    )

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_old)

    outcome = (
        res.status_code,
        res.json().get("error_code"),
        await test_redis_client.get(_refresh_fail_key(user)),
    )
    assert outcome == (401, "INVALID_TOKEN", "1"), res.text


@pytest.mark.asyncio
async def test_d3_5_session_key_naming_another_user_is_still_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-5 (gói D D3, đối chứng B-D3d): `session:{jti}` CÓ nhưng mang id người
    dùng KHÁC ⇒ nhánh tái dùng cũ: 401 `INVALID_TOKEN` VÀ `refresh_fail` = 1.

    Chỉ Redis TRẢ LỜI "không có" mới để CSDL quyết; một khoá lệch người dùng
    không phải bản cache bị đẩy ra — dù hàng CSDL của jti ấy vẫn sống."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await test_redis_client.set(f"session:{jti}", str(user["id"] + 1000), ex=300)
    assert (await _row_by_jti(jti)).revoked_at is None, "tiền đề: hàng CSDL còn sống"

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    outcome = (
        res.status_code,
        res.json().get("error_code"),
        await test_redis_client.get(_refresh_fail_key(user)),
    )
    assert outcome == (401, "INVALID_TOKEN", "1"), res.text


@pytest.mark.asyncio
async def test_access_token_presented_as_refresh_is_still_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Sai loại token (access token trong cookie refresh) ⇒ 401 VÀ đếm."""
    user = regular_user_in_db
    access, _, _ = await _login_as(client, user)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=access)

    assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), (
        res.text
    )
    assert await test_redis_client.get(_refresh_fail_key(user)) == "1"


@pytest.mark.asyncio
async def test_counted_failures_still_revoke_all_sessions_at_threshold(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """`REFRESH_MAX_FAILURES` lần lỗi ĐƯỢC ĐẾM ⇒ vẫn `invalidate_all_sessions`:
    có `user_blacklist`, phiên khác của người dùng hết refresh được."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    _, refresh_bad, jti_bad = await _login_as(client, user, ua=UA_DESKTOP)
    _, refresh_live, _ = await _login_as(client, user, ua=UA_MOBILE)
    await test_redis_client.set(f"blacklist:{jti_bad}", "rotated", ex=300)
    try:
        for _ in range(settings.REFRESH_MAX_FAILURES):
            await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_bad)

        assert await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "ngưỡng lạm dụng không còn kích hoạt invalidate_all_sessions"
        )
        # Cổng M4 khoá theo USERNAME nên phiên kia nhận 429 REFRESH_ABUSE_LOCKED
        # (hoặc 401 nếu cổng ấy đổi) — điều ca này canh là: KHÔNG còn xoay được.
        live = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_live)
        assert live.status_code != 200 and _issued_token_cookies(live) == [], live.text
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# -----------------------------------------------------------------------------
# GÓI D D3 (R114 — owner Q-D9, 03-12): Redis TRẢ LỜI "không có `session:{jti}`".
# Khoá ấy chỉ là CACHE (Redis `allkeys-lru` đẩy được nó ra); hàng CSDL của ĐÚNG
# `refresh_jti` quyết: sống ⇒ làm mới bình thường; chết ⇒ 401 không đếm; không
# hàng nào mang jti ấy ⇒ tái dùng (đếm — D3-3 / D3-5 ở nhóm đối chứng trên).
# Mỗi ca MỘT bất biến; Redis đo bằng client riêng, CSDL bằng phiên riêng.
# -----------------------------------------------------------------------------


async def _evict_session_key(test_redis_client, user: dict, jti: str) -> None:
    """Giả Redis ĐẨY khoá `session:{jti}` ra: xoá đúng khoá ấy bằng client riêng.

    Kiểm TIỀN ĐỀ tại chỗ: khoá có và mang đúng id người dùng trước khi xoá, đã
    mất sau khi xoá, và không có `blacklist:{jti}` (không phải phiên đã đăng xuất
    / đã xoay) — nếu không, ca phía sau không đo điều nó tuyên bố.
    """
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: khoá session: phải có và khớp người dùng trước khi bị đẩy ra"
    )
    assert await test_redis_client.delete(f"session:{jti}") == 1
    assert not await test_redis_client.exists(f"blacklist:{jti}"), (
        "tiền đề: không có blacklist cho jti"
    )


@contextmanager
def _record_blacklist_sets():
    """Ghi (khoá, giá trị) của MỌI lệnh SET `blacklist:*` app gửi qua client dùng
    chung — kể cả giá trị bị ghi đè ngay sau đó (lượt xoay đặt lại `blacklist:{cũ}`
    = `rotated` trong pipeline, nên trạng thái CUỐI không cho thấy một
    `reuse_attempt` đã từng được ghi). Lệnh vẫn được chuyển tiếp thật."""
    original = db_module.redis_client.set
    calls: list = []

    async def _set(*args, **kwargs):
        key = args[0] if args else None
        if isinstance(key, str) and key.startswith("blacklist:"):
            calls.append((key, args[1] if len(args) > 1 else kwargs.get("value")))
        return await original(*args, **kwargs)

    with patch.object(db_module.redis_client, "set", _set):
        yield calls


@pytest.mark.asyncio
async def test_d3_1_evicted_session_key_with_live_row_refresh_rotates(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-1 (B-D3a): `session:{jti}` bị đẩy ra, hàng CSDL của đúng jti SỐNG ⇒
    /refresh 200 (trước D3: 401, khoá token 30 ngày, tính là lạm dụng)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _evict_session_key(test_redis_client, user, jti)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 200, res.text


@pytest.mark.asyncio
async def test_d3_2_evicted_session_key_with_live_row_is_not_counted(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-2 (B-D3a): như D3-1 ⇒ `refresh_fail` KHÔNG tăng (khoá vắng)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _evict_session_key(test_redis_client, user, jti)

    await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert await test_redis_client.get(_refresh_fail_key(user)) is None


@pytest.mark.asyncio
async def test_d3_2b_evicted_session_key_with_live_row_writes_no_reuse_marker(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-2b (B-D3a): như D3-1 ⇒ KHÔNG một lệnh nào ghi `reuse_attempt` cho jti
    (đo ở client Redis: trạng thái cuối bị lượt xoay ghi đè thành `rotated`)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _evict_session_key(test_redis_client, user, jti)

    with _record_blacklist_sets() as sets:
        await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert (f"blacklist:{jti}", "reuse_attempt") not in sets, sets


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["revoked", "expired"])
async def test_d3_4_evicted_session_key_with_dead_row_is_uncounted_401(
    kind, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-4 (B-D3c): hàng CSDL của đúng jti đã CHẾT (thu hồi / hết hạn) và khoá
    `session:` vắng ⇒ 401 `INVALID_TOKEN` KHÔNG đếm (`RefreshSessionNotLive`):
    server tự kết thúc phiên này, không phải bằng chứng lạm dụng."""
    user = regular_user_in_db
    _, refresh, jti, _ = await _dead_session(
        kind, client, test_redis_client, user, fresh_breaker
    )
    await _evict_session_key(test_redis_client, user, jti)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    outcome = (
        res.status_code,
        res.json().get("error_code"),
        await test_redis_client.get(_refresh_fail_key(user)),
    )
    assert outcome == (401, "INVALID_TOKEN", None), res.text


@pytest.mark.asyncio
async def test_d3_5b_evicted_session_key_row_of_another_user_is_counted_reuse(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-5b (B-D3b/d): khoá `session:` vắng; hàng mang jti ấy thuộc người dùng
    KHÁC ⇒ không phải phiên của token này ⇒ tái dùng: 401 `INVALID_TOKEN` VÀ đếm.

    Canh vị từ "phiên sống" phải gồm điều kiện CHÍNH người dùng (vị từ chung
    `_live_session_by_refresh_jti`): bỏ nó thì nhánh hỏi CSDL thấy hàng sống của
    người khác, đi tiếp, và lượt xoay trả 401 desync KHÔNG đếm."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    async with AsyncSessionLocal() as s:
        other = models.User(
            username="d3_other_session_owner",
            email="d3_other_session_owner@test.com",
            password_hash="x",
            role="user",
            status="active",
        )
        s.add(other)
        await s.flush()
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(user_id=other.id)
        )
        await s.commit()
        other_id = other.id
    row = await _row_by_jti(jti)
    assert (row.user_id, row.revoked_at) == (other_id, None), (
        "tiền đề: hàng mang jti phải SỐNG và thuộc người dùng khác"
    )
    await _evict_session_key(test_redis_client, user, jti)

    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    outcome = (
        res.status_code,
        res.json().get("error_code"),
        await test_redis_client.get(_refresh_fail_key(user)),
    )
    assert outcome == (401, "INVALID_TOKEN", "1"), res.text


# --- B-D3f: mọi đường thu hồi ghi `blacklist:{jti}` TRƯỚC khi xoá `session:{jti}` ---
#
# Sau D3, "khoá `session:` vắng" để hàng CSDL quyết. Đường thu hồi nào xoá
# `session:` TRƯỚC rồi mới ghi `blacklist:` thì khi lệnh ghi bị từ chối (Redis
# `noeviction` đầy bộ nhớ: DEL vẫn chạy, SET bị từ chối) và COMMIT sau đó hỏng,
# phiên đã thu hồi sống lại. Tiêm ĐÚNG lỗi ấy: SET `blacklist:*` ném
# `OutOfMemoryError`, mọi lệnh khác (kể cả DEL) đi thật. Bất biến đo: khoá
# `session:{jti}` CÒN (lệnh xoá không chạy khi lệnh ghi hỏng).


@contextmanager
def _blacklist_write_refused():
    """Redis TỪ CHỐI đúng lệnh SET `blacklist:*` (OOM); trả các khoá bị từ chối."""
    original = db_module.redis_client.set
    refused: list = []

    async def _set(*args, **kwargs):
        key = args[0] if args else None
        if isinstance(key, str) and key.startswith("blacklist:"):
            refused.append(key)
            raise RedisOutOfMemoryError("tiêm lỗi: OOM command not allowed")
        return await original(*args, **kwargs)

    with patch.object(db_module.redis_client, "set", _set):
        yield refused


@pytest.mark.asyncio
async def test_d3_10_relogin_same_device_keeps_session_key_when_blacklist_write_refused(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-10 (B-D3f) — thu hồi khi đăng nhập lại CÙNG thiết bị
    (`_revoke_previous_sessions_on_device`)."""
    user = regular_user_in_db
    _, _, jti = await _login_as(client, user, ua=UA_DESKTOP)

    with _blacklist_write_refused() as refused:
        await _login_as(client, user, ua=UA_DESKTOP)

    assert f"blacklist:{jti}" in refused, f"tiền đề: lệnh ghi blacklist phải bị từ chối: {refused}"
    assert (await _row_by_jti(jti)).revoked_at is not None, "tiền đề: phiên cũ đã thu hồi"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "session:{jti} bị xoá dù blacklist:{jti} không ghi được"
    )


@pytest.mark.asyncio
async def test_d3_10_fifo_eviction_keeps_session_key_when_blacklist_write_refused(
    client, regular_user_in_db, test_redis_client, fresh_breaker, monkeypatch
):
    """D3-10 (B-D3f) — thu hồi khi vượt trần phiên (`_enforce_max_sessions`)."""
    _kiem_ua_phan_loai_dong()
    monkeypatch.setattr(settings, "ANOMALY_MAX_SESSIONS_PER_USER", 1)
    user = regular_user_in_db
    _, _, jti = await _login_as(client, user, ua=UA_DESKTOP)

    with _blacklist_write_refused() as refused:
        await _login_as(client, user, ua=UA_MOBILE)

    assert f"blacklist:{jti}" in refused, f"tiền đề: lệnh ghi blacklist phải bị từ chối: {refused}"
    assert (await _row_by_jti(jti)).revoked_at is not None, "tiền đề: phiên cũ bị đẩy ra"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "session:{jti} bị xoá dù blacklist:{jti} không ghi được"
    )


@pytest.mark.asyncio
async def test_d3_10_logout_keeps_session_key_when_blacklist_write_refused(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-10 (B-D3f) — logout (`revoke_sessions_on_logout`)."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)

    with _blacklist_write_refused() as refused:
        out = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )

    assert out.status_code == 204, out.text
    assert f"blacklist:{jti}" in refused, f"tiền đề: lệnh ghi blacklist phải bị từ chối: {refused}"
    assert (await _row_by_jti(jti)).revoked_at is not None, "tiền đề: logout đã thu hồi hàng"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "session:{jti} bị xoá dù blacklist:{jti} không ghi được"
    )


# -----------------------------------------------------------------------------
# NGƯỠNG LẠM DỤNG: `invalidate_all_sessions` chỉ flush — router phải COMMIT. Nhánh
# ngưỡng từng không commit: hàng CSDL quay lui khi session của request đóng, còn
# phía Redis (`user_blacklist`, `session:*`) đã ghi — trạng thái tách đôi. Mọi
# phép đọc CSDL ở đây dùng session MỚI, không phải session của request.
# -----------------------------------------------------------------------------


async def _live_session_jtis(user_id: int) -> list:
    """`refresh_jti` các hàng CHƯA thu hồi của người dùng (session CSDL mới)."""
    async with AsyncSessionLocal() as s:
        rows = await s.execute(
            select(models.UserSession.refresh_jti).where(
                models.UserSession.user_id == user_id,
                models.UserSession.revoked_at.is_(None),
            )
        )
        return sorted(rows.scalars().all())


async def _two_live_sessions_one_blacklisted(client, test_redis_client, user: dict):
    """Hai phiên sống (desktop + mobile); refresh token phiên desktop đã blacklist."""
    _kiem_ua_phan_loai_dong()
    _, refresh_bad, jti_bad = await _login_as(client, user, ua=UA_DESKTOP)
    _, _, jti_live = await _login_as(client, user, ua=UA_MOBILE)
    await test_redis_client.set(f"blacklist:{jti_bad}", "rotated", ex=300)
    assert await _live_session_jtis(user["id"]) == sorted([jti_bad, jti_live]), (
        "tiền đề: hai hàng phiên phải cùng sống trước khi chạm ngưỡng"
    )
    return refresh_bad, jti_bad, jti_live


@pytest.mark.asyncio
async def test_refresh_abuse_threshold_revocation_is_committed(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Chạm `REFRESH_MAX_FAILURES` ⇒ mọi hàng phiên của người dùng đã thu hồi VÀ
    đã commit — đọc bằng session CSDL mới sau khi request kết thúc.

    Tiền đề: phía Redis của `invalidate_all_sessions` đã chạy (`user_blacklist`);
    thiếu nó thì "hàng còn sống" có thể chỉ vì nhánh ngưỡng không chạy.
    """
    user = regular_user_in_db
    refresh_bad, _, _ = await _two_live_sessions_one_blacklisted(
        client, test_redis_client, user
    )
    try:
        for _ in range(settings.REFRESH_MAX_FAILURES):
            await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_bad)

        assert await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "tiền đề: nhánh ngưỡng phải chạy invalidate_all_sessions"
        )
        live = await _live_session_jtis(user["id"])
        assert live == [], (
            f"Redis đã thu hồi mà {len(live)} hàng phiên vẫn sống trong CSDL"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_refresh_abuse_threshold_commit_failure_is_still_401(
    client, regular_user_in_db, test_redis_client, fresh_breaker, monkeypatch, caplog
):
    """COMMIT của nhánh ngưỡng hỏng ⇒ vẫn 401 `INVALID_TOKEN` như mọi lần đếm,
    không 500, và lỗi được ghi log. Hàng phiên khi ấy còn sống: đó là trạng thái
    tách đôi duy nhất còn lại, và nó hiện trong log thay vì im lặng."""
    from app.services import user_service

    user = regular_user_in_db
    refresh_bad, _, _ = await _two_live_sessions_one_blacklisted(
        client, test_redis_client, user
    )
    real_invalidate = user_service.invalidate_all_sessions
    commits: list = []

    async def _invalidate_then_break_commit(db, target, **kwargs):
        await real_invalidate(db, target, **kwargs)

        async def _commit():
            commits.append("commit")
            raise OperationalError("COMMIT", {}, Exception("tiêm lỗi: CSDL từ chối COMMIT"))

        db.commit = _commit

    try:
        for _ in range(settings.REFRESH_MAX_FAILURES - 1):
            await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_bad)
        monkeypatch.setattr(
            user_service, "invalidate_all_sessions", _invalidate_then_break_commit
        )
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="app"):
            res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_bad)

        assert commits, "tiền đề: nhánh ngưỡng phải thử COMMIT"
        assert (res.status_code, res.json().get("error_code")) == (401, "INVALID_TOKEN"), (
            res.text
        )
        assert any(
            "Failed to revoke sessions after refresh abuse" in r.getMessage()
            for r in caplog.records
            if r.name == "app.routers.auth"
        ), "COMMIT hỏng mà không có dòng log nào"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_concurrent_threshold_crossings_commit_one_consistent_revocation(
    client, regular_user_in_db, test_redis_client, fresh_breaker, monkeypatch, caplog
):
    """Hai refresh hỏng CÙNG vượt ngưỡng ⇒ hai `invalidate_all_sessions` + COMMIT
    song song: cả hai 401 (không 500), không kẹt khoá, trạng thái cuối nhất quán
    — mọi hàng đã thu hồi (session CSDL mới), có `user_blacklist`, hết `session:`.

    Hai rào ép đúng kịch bản thay vì trông vào lập lịch: cả hai request đọc bộ
    đếm ở cổng M4 TRƯỚC khi request nào ghi nó (nên cả hai qua cổng và cùng chạm
    ngưỡng: cổng đọc rồi mới đếm — gói D D2 đếm NGUYÊN TỬ nên hai lượt ra ngưỡng và
    ngưỡng + 1, cả hai `>=` ngưỡng), rồi cả hai vào
    `invalidate_all_sessions` cùng lúc (nên hai `SELECT … FOR UPDATE` tranh nhau
    thật). Rào hết giờ ⇒ đỏ ở tiền đề, không treo.

    Gói D D2 (sửa có chủ đích): cổng đọc `refresh_fail` NGHIÊM bằng
    `redis_get_or_raise(khoá, nhãn)` (B-D2e) — rào đặt trên tên ấy của router;
    `safe_redis_get` không còn trong `routers.auth`.
    """
    from app.routers import auth as auth_router
    from app.services import user_service

    user = regular_user_in_db
    fail_key = _refresh_fail_key(user)
    refresh_bad, jti_bad, jti_live = await _two_live_sessions_one_blacklisted(
        client, test_redis_client, user
    )
    await test_redis_client.set(fail_key, str(settings.REFRESH_MAX_FAILURES - 1), ex=300)

    gate = asyncio.Barrier(2)
    revoke = asyncio.Barrier(2)
    gate_reads: list = []
    passed_gate: list = []
    entered_revoke: list = []
    real_get = auth_router.redis_get_or_raise
    real_invalidate = user_service.invalidate_all_sessions

    async def _get(key, *args, **kwargs):
        value = await real_get(key, *args, **kwargs)
        if key == fail_key and len(gate_reads) < 2:
            gate_reads.append(value)
            await asyncio.wait_for(gate.wait(), 10)
            passed_gate.append(value)
        return value

    async def _invalidate(db, target, **kwargs):
        await asyncio.wait_for(revoke.wait(), 10)
        entered_revoke.append(target.id)
        return await real_invalidate(db, target, **kwargs)

    monkeypatch.setattr(auth_router, "redis_get_or_raise", _get)
    monkeypatch.setattr(user_service, "invalidate_all_sessions", _invalidate)

    async def _refresh():
        return await client.post(
            REFRESH_URL, headers={"Cookie": f"refresh_token={refresh_bad}"}
        )

    try:
        client.cookies.clear()
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="app"):
            results = await asyncio.wait_for(asyncio.gather(_refresh(), _refresh()), 60)
        client.cookies.clear()

        assert passed_gate == [str(settings.REFRESH_MAX_FAILURES - 1)] * 2, (
            "tiền đề: cả hai phải đọc bộ đếm ở cổng trước khi nó bị ghi",
            gate_reads,
            passed_gate,
        )
        assert entered_revoke == [user["id"]] * 2, (
            "tiền đề: cả hai phải cùng vào invalidate_all_sessions",
            entered_revoke,
        )
        assert [r.status_code for r in results] == [401, 401], [r.text for r in results]
        failures = [
            r.getMessage()
            for r in caplog.records
            if r.name == "app.routers.auth"
            and "Failed to revoke sessions after refresh abuse" in r.getMessage()
        ]
        assert failures == [], failures
        assert await _live_session_jtis(user["id"]) == [], (
            "hàng phiên vẫn sống trong CSDL sau hai lần thu hồi"
        )
        assert await test_redis_client.exists(f"user_blacklist:{user['id']}")
        assert (
            await test_redis_client.exists(f"session:{jti_bad}", f"session:{jti_live}") == 0
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# -----------------------------------------------------------------------------
# LOGOUT KHÔNG PHỤ THUỘC REDIS. `get_current_user` trả 503 khi Redis không trả
# lời lượt đọc `user_blacklist` — đúng cho mọi endpoint CẤP quyền. `/logout` chỉ
# HUỶ phiên, không cấp gì, nên đi đường riêng (`deps.get_logout_target`): chữ ký
# của access token + hàng CSDL của CHÍNH user đó. Hàng CSDL quyết định kết quả;
# lệnh ghi Redis chỉ là lối nhanh, và chỉ chạm jti đã được xác nhận là của user.
# -----------------------------------------------------------------------------

_REDIS_READ_COMMANDS = ("get", "exists", "ttl")


@contextmanager
def _redis_unreachable(fault: str):
    """Redis không trả lời, hai trạng thái của một sự cố thật.

    * ``connection``: mọi lệnh ĐỌC lẫn GHI của client dùng chung ném
      ConnectionError, breaker còn CLOSED (sự cố vừa bắt đầu).
    * ``breaker_open``: breaker OPEN (sự cố đã ổn định) — lệnh không tới Redis.

    Cần fixture ``fresh_breaker`` (breaker riêng mỗi ca) và gọi nó sau khối này.
    """
    if fault == "breaker_open":
        db_module.redis_breaker.open()
        yield
        return
    assert fault == "connection", fault

    async def _down(*args, **kwargs):
        raise RedisConnectionError("tiêm lỗi: Redis không trả lời")

    with ExitStack() as stack:
        for name in _REDIS_READ_COMMANDS + _REDIS_WRITE_COMMANDS:
            stack.enter_context(patch.object(db_module.redis_client, name, _down))
        yield


_AUTH_COOKIES_CLEARED = {("access_token", "/"), ("refresh_token", "/api")}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_logout_revokes_the_db_session_while_redis_does_not_answer(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Redis không trả lời ⇒ logout vẫn thu hồi hàng CSDL, COMMIT, 204, xoá cookie.

    Tiền đề đo SAU ca: lệnh ghi Redis đã hỏng thật (khoá `session:` còn nguyên).
    204 phải là sự thật: Redis hồi, access token cũ bị khước từ ở deps STEP 4b
    chỉ nhờ hàng CSDL đã thu hồi.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)

    with _redis_unreachable(fault):
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    fresh_breaker()

    assert res.status_code == 204, f"logout khi Redis không trả lời: {res.text!r}"
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, res.headers.get_list(
        "set-cookie"
    )
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "hàng CSDL phải đã thu hồi VÀ commit (đọc bằng session mới)"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: lệnh ghi Redis phải hỏng thật — khoá session: còn nguyên"
    )
    assert (await _check_access(client, access)).status_code == 401, (
        "Redis hồi mà access token cũ vẫn được nhận: 204 đã nói sai"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_logout_commit_failure_while_redis_does_not_answer_is_not_204(
    fault, client, regular_user_in_db, fresh_breaker
):
    """Redis không trả lời VÀ COMMIT hỏng ⇒ 500 `SESSION_REVOCATION_ERROR`, xoá cookie.

    Không tầng nào xác nhận được việc thu hồi, nên không có 204; cookie vẫn xoá
    như mọi phản hồi logout.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)

    with _redis_unreachable(fault), _request_db_commit_fails() as commits:
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    fresh_breaker()

    assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), (
        f"logout báo {res.status_code} trong khi không gì được thu hồi: {res.text!r}"
    )
    assert commits, "tiền đề: logout phải thử COMMIT"
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, res.headers.get_list(
        "set-cookie"
    )
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, (
        "tiền đề: hàng CSDL phải còn sống sau COMMIT hỏng"
    )


@pytest.mark.asyncio
async def test_logout_with_another_users_refresh_cookie_leaves_that_session_alone(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """Access token của A + cookie refresh của B ⇒ phiên của B không bị đụng tới.

    Không thu hồi hàng CSDL của B, không xoá `session:{jti_B}`, không ghi
    `blacklist:{jti_B}`, và access token của B vẫn được nhận. Bản trước ghi Redis
    cho jti của cookie refresh TRƯỚC khi kiểm hàng phiên thuộc ai.
    """
    victim = admin_user_in_db
    victim_access, victim_refresh, victim_jti = await _login_as(client, victim)
    access, _, _ = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(
        client, LOGOUT_URL, access_token=access, refresh_token=victim_refresh
    )

    victim_row = await _row_by_jti(victim_jti)
    assert victim_row is not None and victim_row.revoked_at is None, (
        "logout của A đã thu hồi hàng phiên của B"
    )
    assert await test_redis_client.get(f"session:{victim_jti}") == str(victim["id"]), (
        f"logout của A đã xoá khoá session: của B (status {res.status_code})"
    )
    assert not await test_redis_client.exists(f"blacklist:{victim_jti}"), (
        "logout của A đã blacklist refresh jti của B"
    )
    assert (await _check_access(client, victim_access)).status_code == 200, (
        "access token của B bị khước từ sau logout của A"
    )


@pytest.mark.asyncio
async def test_bearer_only_logout_revokes_the_session_of_the_access_token(
    client, regular_user_in_db
):
    """Không có cookie refresh (client chỉ gửi Bearer) ⇒ vẫn thu hồi phiên mà
    access token thuộc về (`r_jti`), rồi mới 204. Bản trước trả 204 mà không thu
    hồi gì — nợ A2 ghi lại."""
    access, _, jti = await _login_as(client, regular_user_in_db)

    client.cookies.clear()
    try:
        res = await client.post(LOGOUT_URL, headers={"Authorization": f"Bearer {access}"})
    finally:
        client.cookies.clear()

    assert res.status_code == 204, res.text
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "logout chỉ-Bearer trả 204 mà hàng phiên của access token vẫn sống"
    )


_LOGOUT_DB_READS = {
    "user": "app.services.user_service.get_user_by_username",
    "session_row": (
        "app.repositories.session_repository.SessionRepository.get_by_refresh_jti_and_user"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("read", sorted(_LOGOUT_DB_READS))
async def test_logout_db_read_failure_in_dependency_is_not_204_and_writes_nothing(
    read, client, regular_user_in_db, test_redis_client
):
    """`get_logout_target` không đọc được CSDL (tra user, hoặc tra hàng phiên) ⇒
    500 `SESSION_REVOCATION_ERROR`, xoá cả hai cookie, KHÔNG ghi Redis, hàng phiên
    vẫn sống. Không biết hàng nào của ai thì không được thu hồi gì, không được
    nói 204 (nhánh `sessions=None`).

    Redis đo bằng khoá THẬT sau request: lệnh ghi của logout sẽ xoá
    `session:{jti}` hoặc đặt `blacklist:{jti}` / `blacklist:{access_jti}`.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    access_jti = jwt.decode(
        access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
    )["jti"]
    hits: list = []

    async def _db_read_fails(*args, **kwargs):
        hits.append(read)
        raise OperationalError("SELECT", {}, Exception("tiêm lỗi: CSDL không đọc được"))

    with patch(_LOGOUT_DB_READS[read], new=_db_read_fails):
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )

    assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), (
        f"logout báo {res.status_code} khi chưa đọc được CSDL: {res.text!r}"
    )
    assert hits, "tiền đề: lỗi phải được tiêm tới đúng lượt đọc CSDL của dependency"
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, res.headers.get_list(
        "set-cookie"
    )
    assert not await test_redis_client.exists(f"blacklist:{access_jti}"), (
        "logout đã blacklist access token khi chưa đọc được CSDL"
    )
    assert not await test_redis_client.exists(f"blacklist:{jti}"), (
        "logout đã blacklist refresh jti khi chưa đọc được CSDL"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "logout đã xoá khoá session: khi chưa đọc được CSDL"
    )
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, (
        "hàng phiên bị thu hồi dù CSDL không đọc được"
    )


@pytest.mark.asyncio
async def test_logout_ends_both_sessions_when_access_token_and_refresh_cookie_differ(
    client, regular_user_in_db, test_redis_client
):
    """Access token của phiên 1 + cookie refresh của phiên 2, CÙNG user ⇒ 204 và
    CẢ HAI phiên kết thúc: hai hàng CSDL thu hồi, hai khoá `session:` mất, hai
    `blacklist:` được đặt. Lựa chọn thiết kế ghi ở docstring `get_logout_target`;
    đổi thành "chỉ một phiên" thì phải sửa ca này."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_1, _, jti_1 = await _login_as(client, user, ua=UA_DESKTOP)
    _, refresh_2, jti_2 = await _login_as(client, user, ua=UA_MOBILE)
    sessions = {"phiên của access token": jti_1, "phiên của cookie refresh": jti_2}
    assert jti_1 != jti_2
    for label, jti in sessions.items():
        row = await _row_by_jti(jti)
        assert row is not None and row.revoked_at is None, f"tiền đề: {label} phải sống"

    res = await _post_with_cookies(
        client, LOGOUT_URL, access_token=access_1, refresh_token=refresh_2
    )

    assert res.status_code == 204, res.text
    for label, jti in sessions.items():
        row = await _row_by_jti(jti)
        assert row is not None and row.revoked_at is not None, f"{label} vẫn sống"
        assert not await test_redis_client.exists(f"session:{jti}"), (
            f"khoá session: của {label} còn"
        )
        assert await test_redis_client.get(f"blacklist:{jti}") == "revoked", (
            f"thiếu blacklist cho {label}"
        )


# -----------------------------------------------------------------------------
# TÍCH HỢP: "`session:` không trả lời ⇒ hàng CSDL quyết" (deps STEP 4/4b và
# `revalidate_auth`) GẶP logout COMMIT hỏng (A2), ngưỡng `refresh_fail` (A1) và
# refresh xoay. Để hàng CSDL quyết chỉ an toàn khi mọi thu hồi đã COMMIT vào
# hàng CSDL, hoặc khi bản ghi CHỈ Redis giữ (`blacklist:{access_jti}`) được TRẢ
# LỜI trước STEP 4. Mỗi ca chạy CHUỖI THẬT (đăng nhập → logout / ngưỡng / xoay →
# request) rồi mới tiêm lỗi đọc, để thấy TẦNG NÀO đang khước từ.
#
# `_reads_unanswered`: `connection` ném ConnectionError ở CLIENT cho GET/EXISTS
# các khoá dưới tiền tố (breaker CLOSED); `breaker_open` là breaker THẬT mở đúng
# cho lượt đọc ấy rồi đóng lại — lượt đọc đang xét là lượt DUY NHẤT Redis không
# trả lời. Cùng cơ chế với `_reads_unanswered` của
# tests/services/test_auth_security_hardening.py; bản này đọc
# `db_module.redis_breaker` lúc vào khối nên đi với `fresh_breaker`.
# -----------------------------------------------------------------------------

_UNANSWERED_READS = ("get", "exists")


def _dong_breaker(breaker) -> None:
    """Breaker về CLOSED, bộ đếm 0 (như `_reset_redis_breaker` của tệp hardening)."""
    breaker.close()
    breaker._state_storage.reset_counter()
    breaker._state_storage.opened_at = None
    assert breaker.current_state is CircuitBreakerState.CLOSED


@contextmanager
def _reads_unanswered(fault: str, *prefixes: str):
    """Redis KHÔNG trả lời GET/EXISTS các khoá dưới ``prefixes``; khoá khác vẫn được phục vụ.

    Trả danh sách khoá lỗi đã chạm — để ca kiểm chứng minh lỗi tới đúng lượt
    đọc đang xét (hoặc chứng minh lượt ấy KHÔNG được chạm).
    """
    hit: list = []
    if fault == "connection":

        def _wrap(command):
            original = getattr(db_module.redis_client, command)

            async def _command(*args, **kwargs):
                key = args[0] if args else None
                if isinstance(key, str) and key.startswith(prefixes):
                    hit.append(key)
                    raise RedisConnectionError("tiêm lỗi: Redis không trả lời lượt đọc này")
                return await original(*args, **kwargs)

            return _command

        with ExitStack() as stack:
            for command in _UNANSWERED_READS:
                stack.enter_context(
                    patch.object(db_module.redis_client, command, _wrap(command))
                )
            yield hit
        return
    assert fault == "breaker_open", fault
    breaker = db_module.redis_breaker
    original_call = breaker.call_async

    async def _call(func, *args, **kwargs):
        key = args[0] if args else None
        if (
            getattr(func, "__name__", None) in _UNANSWERED_READS
            and isinstance(key, str)
            and key.startswith(prefixes)
        ):
            hit.append(key)
            breaker.open()
            try:
                return await original_call(func, *args, **kwargs)
            finally:
                _dong_breaker(breaker)
        return await original_call(func, *args, **kwargs)

    with patch.object(breaker, "call_async", _call):
        yield hit


@contextmanager
def _spy_session_row_reads():
    """Ghi lại mọi lượt `get_by_refresh_jti_and_user` (deps STEP 4b, socket) rồi chạy thật."""
    from app.repositories import SessionRepository

    original = SessionRepository.get_by_refresh_jti_and_user
    calls: list = []

    async def _spy(self, *args, **kwargs):
        calls.append(args)
        return await original(self, *args, **kwargs)

    with patch.object(SessionRepository, "get_by_refresh_jti_and_user", _spy):
        yield calls


def _access_jti(access_token: str) -> str:
    return jwt.decode(
        access_token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
    )["jti"]


def _logs(caplog, logger: str) -> list:
    return [r.getMessage() for r in caplog.records if r.name == logger]


async def _logout_commit_fails(
    client, test_redis_client, user: dict, access: str, refresh: str, jti: str
):
    """A2 theo luồng THẬT: logout mà COMMIT hỏng, Redis lành. Trả hàng CSDL sau đó.

    Kiểm TIỀN ĐỀ ngay tại đây: logout báo 500 `SESSION_REVOCATION_ERROR`; hàng
    CSDL còn SỐNG (COMMIT hỏng); lệnh ghi Redis của logout đã chạy — khoá
    `session:` mất, `blacklist:{access_jti}` đã đặt (bản ghi CHỈ Redis giữ).
    """
    with _request_db_commit_fails() as commits:
        out = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    assert commits, "tiền đề: logout phải thử COMMIT"
    assert _status_and_code(out) == (500, "SESSION_REVOCATION_ERROR"), out.text
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, (
        "tiền đề: hàng CSDL phải còn sống sau COMMIT hỏng"
    )
    assert not await test_redis_client.exists(f"session:{jti}"), (
        "tiền đề: logout phải đã xoá khoá session:"
    )
    assert await test_redis_client.get(f"blacklist:{_access_jti(access)}") == "revoked", (
        "tiền đề: logout phải đã blacklist access token của nó"
    )
    assert not await test_redis_client.exists(f"user_blacklist:{user['id']}")
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_logout_commit_failure_then_session_cache_unreadable_is_refused_at_step2(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Ô b1: A2 rồi access token CŨ khi CHỈ `session:` không trả lời ⇒ 401 từ STEP 2.

    Hàng CSDL còn sống, nên nếu request tới STEP 4 thì lượt đọc `session:` không
    trả lời ⇒ hàng CSDL quyết ⇒ 200. Thứ duy nhất khước từ token này là
    `blacklist:{access_jti}` mà STEP 2 đọc và Redis TRẢ LỜI. Nguồn được đo, không
    suy: lượt đọc `session:` (STEP 4) và phép đối chiếu CSDL (STEP 4b) đều KHÔNG
    được chạm.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    assert (await _check_access(client, access)).status_code == 200, (
        "đối chứng hỏng: token phải được nhận trước logout"
    )
    await _logout_commit_fails(client, test_redis_client, user, access, refresh, jti)

    with _reads_unanswered(fault, "session:") as hit, _spy_session_row_reads() as db_reads:
        res = await _check_access(client, access)

    assert _status_and_code(res) == (401, "INVALID_TOKEN"), (
        f"access token đã logout (COMMIT hỏng) được nhận: {res.text!r}"
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    assert hit == [], f"STEP 4 đã được chạm — từ chối không đến từ STEP 2: {hit}"
    assert db_reads == [], f"STEP 4b đã được chạm: {db_reads}"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_logout_commit_failure_then_access_blacklist_unreadable_too_is_503(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Ô b1, biến thể: `blacklist:` CŨNG không trả lời ⇒ 503 `AUTH_STATE_UNAVAILABLE`.

    Không bao giờ 200 từ nhánh "hàng CSDL quyết": STEP 2 không có câu trả lời thì
    dừng ở 503, trước khi `session:` hay hàng CSDL được hỏi.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    await _logout_commit_fails(client, test_redis_client, user, access, refresh, jti)

    with _reads_unanswered(fault, "blacklist:", "session:") as hit, \
            _spy_session_row_reads() as db_reads:
        res = await _check_access(client, access)

    assert _status_and_code(res) == (503, "AUTH_STATE_UNAVAILABLE"), (
        f"STEP 2 không trả lời mà không phải 503: {res.status_code} {res.text!r}"
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    assert hit == [f"blacklist:{_access_jti(access)}"], hit
    assert db_reads == [], f"STEP 4b đã được chạm: {db_reads}"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_threshold_revocation_then_relogin_old_access_token_is_refused_by_db_row(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b6: ngưỡng `refresh_fail` (A1) → đăng nhập lại → access token CŨ khi
    `session:` không trả lời ⇒ 401 từ STEP 4b.

    Đăng nhập lại xoá `user_blacklist` — bản ghi Redis của việc thu hồi toàn bộ;
    khoá `session:` cũ đã bị xoá nhưng lượt đọc nó không được trả lời, nên hàng
    CSDL quyết. Hàng ấy chết CHỈ vì nhánh ngưỡng đã COMMIT: thiếu COMMIT thì hàng
    quay lui về sống và token cũ được nhận (200).

    Đăng nhập lại từ THIẾT BỊ KHÁC: cùng thiết bị thì chính lượt đăng nhập thu hồi
    hàng cũ và che mất điều đang đo.
    """
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_old, refresh_old, jti_old = await _login_as(client, user, ua=UA_MOBILE)
    assert (await _check_access(client, access_old)).status_code == 200, (
        "đối chứng hỏng: token phải được nhận trước khi chạm ngưỡng"
    )
    await test_redis_client.set(f"blacklist:{jti_old}", "rotated", ex=300)
    try:
        statuses = [
            (await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_old)).status_code
            for _ in range(settings.REFRESH_MAX_FAILURES)
        ]
        assert statuses == [401] * settings.REFRESH_MAX_FAILURES, statuses
        assert await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "tiền đề: nhánh ngưỡng phải chạy invalidate_all_sessions"
        )
        assert not await test_redis_client.exists(f"session:{jti_old}"), (
            "tiền đề: invalidate_all_sessions phải xoá khoá session: cũ"
        )

        await _login_as(client, user, ua=UA_DESKTOP)
        assert not await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "tiền đề: đăng nhập lại phải xoá user_blacklist"
        )
        # Redis lành: miss đã trả lời khước từ ở lối nhanh, dù hàng CSDL sống
        # hay chết — đối chứng này KHÔNG phân biệt được nhánh ngưỡng có COMMIT.
        assert (await _check_access(client, access_old)).status_code == 401
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"):
            with _reads_unanswered(fault, "session:") as hit:
                res = await _check_access(client, access_old)

        assert _status_and_code(res) == (401, "INVALID_TOKEN"), (
            f"access token của phiên đã thu hồi ở ngưỡng được nhận: {res.text!r}"
        )
        assert hit == [f"session:{jti_old}"], hit
        assert any(
            "no non-revoked DB row" in m for m in _logs(caplog, "app.core.deps")
        ), "401 không đến từ phép đối chiếu CSDL của deps STEP 4b"
        row = await _row_by_jti(jti_old)
        assert row is not None and row.revoked_at is not None, (
            "hàng phiên cũ phải đã thu hồi VÀ commit"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_failed_logout_socket_session_unreadable_stays_valid_OWNER_DECISION(
    fault, test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Ô b7 — GHIM một ĐÁNH ĐỔI có chủ ý, KHÔNG phải hành vi mong muốn.

    A2: logout COMMIT hỏng (client nhận 500) ⇒ hàng CSDL sống, Redis đã xoá
    `session:` và đặt `blacklist:{access_jti}`. Socket không đọc
    `blacklist:{access_jti}` (cả connect lẫn revalidate). Khi RIÊNG lượt đọc
    `session:` không được trả lời, `revalidate_auth` để hàng CSDL quyết ⇒
    `valid: True` (trước khi `session:` được đọc theo ba câu trả lời: ngắt).
    Đánh đổi ghi ở báo cáo lát S24 (§2 "Đánh đổi", §8 mục 3): nó chỉ kéo dài
    trong lúc chính lượt đọc ấy không được trả lời — Redis trả lời lại thì ngắt
    ngay. Từ gói D D3 (R114) "trả lời lại" ngắt NHỜ `blacklist:{refresh_jti}` mà
    logout ghi TRƯỚC COMMIT, không còn nhờ riêng chữ "không có `session:`"
    (`test_d3_7r_failed_logout_answered_session_miss_is_revoked_by_refresh_jti_blacklist`
    ngay dưới; ca đơn vị D3-7 ở tệp hardening). Đổi hành vi này (ngắt, hay đọc
    thêm `blacklist:` ở nhánh không trả lời) là quyết định của owner: sửa ca này
    cùng lúc.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ trước logout"
        )
        sid = sio.get_sid("/")
        await _logout_commit_fails(client, test_redis_client, user, access, refresh, jti)

        with _reads_unanswered(fault, "session:") as hit:
            verdict = await socket_manager.revalidate_auth(sid)

    assert hit == [f"session:{jti}"], hit
    assert verdict == {"valid": True}, verdict


@pytest.mark.asyncio
async def test_d3_7r_failed_logout_answered_session_miss_is_revoked_by_refresh_jti_blacklist(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-7 theo luồng THẬT (gói D D3, B-D3e): logout mà COMMIT hỏng ⇒ hàng CSDL
    SỐNG, `session:` đã xoá, `blacklist:{refresh_jti}` đã ghi. Redis TRẢ LỜI
    "không có `session:`" ⇒ socket đọc `blacklist:{refresh_jti}` ⇒ `Session
    revoked`. Hàng CSDL sống nên chỉ lượt đọc `blacklist:` cứu được ca này: bỏ nó
    là tab của phiên vừa đăng xuất vẫn nhận sự kiện."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ trước logout"
        )
        sid = sio.get_sid("/")
        await _logout_commit_fails(client, test_redis_client, user, access, refresh, jti)
        assert await test_redis_client.exists(f"blacklist:{jti}"), (
            "tiền đề: logout phải đã ghi blacklist:{refresh_jti}"
        )

        verdict = await socket_manager.revalidate_auth(sid)

    assert verdict == {"valid": False, "reason": "Session revoked"}, verdict


@pytest.mark.asyncio
async def test_d3_6r_evicted_session_key_live_row_socket_stays_served(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """D3-6 theo luồng THẬT (gói D D3, B-D3e): socket đã nối; `session:{jti}` bị
    đẩy ra, hàng CSDL sống, không `blacklist:` ⇒ revalidate `valid: True` VÀ
    server vẫn phục vụ socket (trước D3: `Session revoked` ⇒ giao diện xoá
    refresh token 30 ngày)."""
    user = regular_user_in_db
    access, _, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        await _evict_session_key(test_redis_client, user, jti)

        verdict = await socket_manager.revalidate_auth(sid)
        still_served = socket_manager.sio.manager.is_connected(sid, "/")

    assert (verdict, still_served) == ({"valid": True}, True), (verdict, still_served)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["answered", "connection", "breaker_open"])
async def test_socket_revalidate_after_refresh_rotation_stays_valid(
    fault, test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b8 (ĐẢO CHIỀU ở F103): socket nối TRƯỚC khi /refresh xoay vẫn `valid: True`
    sau xoay, Redis trả lời `session:` hay không.

    Trước F103 ca này GHIM lỗi: `connect` lưu `r_jti` lúc bắt tay vào phiên
    socket, /refresh xoá `session:{cũ}` và đổi jti của hàng ⇒ revalidate luôn
    `Session revoked` ⇒ frontend đăng xuất (đo trên prod 26-10). Nay phiên socket
    mang `session_id` = `UserSession.id`, KHÔNG mang jti; revalidate tra jti HIỆN
    HÀNH của hàng ấy rồi mới hỏi Redis/CSDL. Bằng chứng là chính lượt đọc cache:
    lỗi tiêm chạm `session:{MỚI}`, không phải `session:{cũ}`.
    """
    user = regular_user_in_db
    access, refresh, jti_old = await _login_as(client, user)
    session_id = (await _row_by_jti(jti_old)).id
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ trước khi xoay"
        )
        sid = sio.get_sid("/")
        phien_socket = await socket_manager.sio.get_session(sid)
        assert phien_socket.get("session_id") == session_id, phien_socket
        assert "jti" not in phien_socket, f"phiên socket còn giữ jti: {phien_socket}"

        _, jti_new = await _rotate(client, refresh)
        assert jti_new != jti_old
        assert await _row_by_jti(jti_old) is None, "tiền đề: hàng CSDL phải đã mang jti mới"
        assert (await _row_by_jti(jti_new)).id == session_id, "tiền đề: xoay giữ đúng hàng"
        assert not await test_redis_client.exists(f"session:{jti_old}")
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), ExitStack() as stack:
            hit = _unanswered_unless(fault, stack, "session:")
            verdict = await socket_manager.revalidate_auth(sid)
        still_served = socket_manager.sio.manager.is_connected(sid, "/")

    assert verdict == {"valid": True}, verdict
    assert still_served, "server đã ngắt socket của một phiên còn sống"
    assert hit == ([] if fault == "answered" else [f"session:{jti_new}"]), hit
    logs = _logs(caplog, "app.socket_manager")
    assert not any("Revalidation failed" in m for m in logs), logs


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["answered", "connection", "breaker_open"])
async def test_old_access_token_after_refresh_rotation_is_refused(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b8, nửa HTTP: access token CŨ sau xoay ⇒ 401, Redis trả lời hay không.

    Xoay KHÔNG blacklist access token cũ (chỉ refresh jti cũ); token ấy sống tới
    `exp` và chỉ bị khước từ ở STEP 4: Redis trả lời ⇒ lối nhanh (`session:{cũ}`
    đã xoá); Redis không trả lời ⇒ STEP 4b (hàng CSDL đã mang jti mới).
    """
    user = regular_user_in_db
    access_old, refresh, jti_old = await _login_as(client, user)
    rotated = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
    assert rotated.status_code == 200, rotated.text
    assert not await test_redis_client.exists(f"blacklist:{_access_jti(access_old)}"), (
        "tiền đề: xoay không blacklist access token cũ"
    )
    assert await _row_by_jti(jti_old) is None, "tiền đề: hàng CSDL phải đã mang jti mới"
    assert (await _check_access(client, rotated.cookies.get("access_token"))).status_code == 200, (
        "đối chứng hỏng: phiên sau xoay phải sống"
    )
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"), ExitStack() as stack:
        hit = (
            []
            if fault == "answered"
            else stack.enter_context(_reads_unanswered(fault, "session:"))
        )
        res = await _check_access(client, access_old)

    assert _status_and_code(res) == (401, "INVALID_TOKEN"), (
        f"access token cũ sau xoay được nhận: {res.text!r}"
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    logs = _logs(caplog, "app.core.deps")
    from_db = any("no non-revoked DB row" in m for m in logs)
    fast_path = any("Session not found in Redis" in m for m in logs)
    if fault == "answered":
        assert hit == []
        assert fast_path and not from_db, f"401 không đến từ lối nhanh: {logs}"
    else:
        assert hit == [f"session:{jti_old}"], hit
        assert from_db and not fast_path, f"401 không đến từ STEP 4b: {logs}"


# -----------------------------------------------------------------------------
# Ô a3 · b2 · b4 của ma trận tích hợp (lát HS), cùng helper với nhóm b1–b8 ngay
# trên (`_reads_unanswered`, `_spy_session_row_reads`, `_logs`, `_sio`).
#
# Nguồn của mỗi lời từ chối được ĐO, không suy: STEP 4b / phép đối chiếu
# exact-jti của socket để lại log riêng và lượt gọi `get_by_refresh_jti_and_user`
# (spy); lối nhanh (Redis TRẢ LỜI "không có phiên") để lại log khác và không gọi
# CSDL. Kết quả đúng mà sai nguồn là một ca ĐỎ.
# -----------------------------------------------------------------------------

_DEPS_STEP4B_REFUSAL = "no non-revoked DB row"
_DEPS_FAST_PATH_REFUSAL = "Session not found in Redis"
# Log của phép đối chiếu CSDL trong `revalidate_auth` có "/" ("revoked/expired"),
# mà bộ render JSON thoát "/" — so phần không có "/".
_SOCKET_DB_REFUSAL = "in DB (exact jti)"
_SOCKET_FAST_PATH_REFUSAL = "Revalidation failed: Session revoked"
# Ô a3: hết hạn 1 giây trước lượt đọc. Thời điểm do CÙNG tiến trình Python sinh
# (cả `expires_at` lẫn `now` của vị từ), không phải đồng hồ của PostgreSQL ⇒
# không có độ lệch đồng hồ; một ân hạn ≥ 1 giây thêm vào vị từ làm ca ĐỎ.
_A3_EXPIRED_AGO = timedelta(seconds=1)


def _unanswered_unless(fault: str, stack: ExitStack, *prefixes: str) -> list:
    """``answered`` ⇒ không tiêm lỗi (trả ``[]``); khác ⇒ ``_reads_unanswered``."""
    if fault == "answered":
        return []
    return stack.enter_context(_reads_unanswered(fault, *prefixes))


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["answered", "connection", "breaker_open"])
async def test_expired_row_is_refused_by_the_shared_predicate_whatever_session_cache_answers(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô a3 (HTTP): hàng CSDL HẾT HẠN, chưa thu hồi, khoá `session:` còn ⇒ 401 từ STEP 4b.

    Khi `session:` không trả lời, deps để hàng CSDL quyết; hàng hết hạn chỉ bị
    khước từ vì vị từ CHUNG `_live_session_by_refresh_jti`
    (`app/repositories/session_repository.py`) đòi `expires_at > now`. Biến thể
    `revoked` đã có (`TestSessionCacheUnreadable` ở tệp hardening); đây là biến
    thể `expired`. ``answered``: khoá còn ⇒ Redis trả lời "có" ⇒ STEP 4b cũng
    quyết — cùng vị từ, đường khác.
    """
    user = regular_user_in_db
    access, _, jti = await _login_as(client, user)
    assert (await _check_access(client, access)).status_code == 200, (
        "đối chứng hỏng: token phải được nhận khi hàng còn hạn"
    )
    before = await _expire_row_in_db_only(
        test_redis_client, user, jti, ago=_A3_EXPIRED_AGO
    )
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"), ExitStack() as stack:
        hit = _unanswered_unless(fault, stack, "session:")
        db_reads = stack.enter_context(_spy_session_row_reads())
        res = await _check_access(client, access)

    assert _status_and_code(res) == (401, "INVALID_TOKEN"), (
        f"access token của phiên HẾT HẠN được nhận: {res.text!r}"
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    assert hit == ([] if fault == "answered" else [f"session:{jti}"]), hit
    assert db_reads == [(jti, user["id"])], f"STEP 4b không hỏi đúng hàng: {db_reads}"
    logs = _logs(caplog, "app.core.deps")
    assert any(_DEPS_STEP4B_REFUSAL in m for m in logs), f"401 không đến từ STEP 4b: {logs}"
    assert not any(_DEPS_FAST_PATH_REFUSAL in m for m in logs), f"401 đến từ lối nhanh: {logs}"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.expires_at) == (
        jti,
        None,
        before.expires_at,
    ), "phép kiểm quyền không được ghi vào hàng"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["answered", "connection", "breaker_open"])
async def test_socket_revalidate_expired_row_is_refused_by_the_shared_predicate(
    fault, test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô a3 (socket): socket nối khi hàng còn hạn; hàng HẾT HẠN (chưa thu hồi, khoá
    `session:` còn) ⇒ revalidate `Session revoked` từ phép đối chiếu CSDL exact-jti.

    Cùng vị từ chung với HTTP STEP 4b. Không bao giờ `valid: True`, Redis trả lời
    `session:` hay không: trả lời ⇒ "có" (khoá còn) ⇒ CSDL quyết; không trả lời ⇒
    CSDL quyết.
    """
    user = regular_user_in_db
    access, _, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ khi hàng còn hạn"
        )
        sid = sio.get_sid("/")
        before = await _expire_row_in_db_only(
            test_redis_client, user, jti, ago=_A3_EXPIRED_AGO
        )
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), ExitStack() as stack:
            hit = _unanswered_unless(fault, stack, "session:")
            db_reads = stack.enter_context(_spy_session_row_reads())
            verdict = await socket_manager.revalidate_auth(sid)

    assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
    assert hit == ([] if fault == "answered" else [f"session:{jti}"]), hit
    assert db_reads == [(jti, user["id"])], f"socket không hỏi đúng hàng: {db_reads}"
    logs = _logs(caplog, "app.socket_manager")
    assert any(_SOCKET_DB_REFUSAL in m for m in logs) and not any(
        _SOCKET_FAST_PATH_REFUSAL in m for m in logs
    ), f"khước từ không đến từ phép đối chiếu CSDL: {logs}"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at, after.expires_at) == (
        jti,
        None,
        before.expires_at,
    ), "revalidate không được ghi vào hàng"


@contextmanager
def _lenh_ngat_that_lac():
    """Lệnh ngắt hậu-commit của thu hồi theo phiên (F108) KHÔNG tới worker nào:
    ``force_disconnect_sessions_strict`` ném như kênh liên worker hỏng. Trả danh
    sách lượt gọi — để ca kiểm chứng minh lệnh ĐÃ được phát (và thất lạc), không
    xanh vì đường ngắt chưa từng chạy."""
    goi: list = []

    async def _hong(pairs, *args, **kwargs):
        goi.append(pairs)
        raise RedisConnectionError("tiêm lỗi: lệnh ngắt thất lạc trên kênh liên worker")

    with patch.object(socket_manager, "force_disconnect_sessions_strict", _hong):
        yield goi


async def _logout_while_redis_does_not_answer(
    fault, client, test_redis_client, user: dict, access: str, refresh: str, jti: str, recover
):
    """B2 theo luồng THẬT: logout qua `get_logout_target` trong lúc Redis không trả
    lời (``fault``), rồi Redis hồi. Trả hàng CSDL sau đó.

    Kiểm TIỀN ĐỀ ngay tại đây: 204; hàng CSDL đã thu hồi VÀ commit (đọc bằng
    session mới); mọi lệnh ghi Redis của logout đã hỏng — khoá `session:` còn,
    `blacklist:{access_jti}` KHÔNG có, nên STEP 2 không có gì để khước từ.
    """
    with _redis_unreachable(fault):
        out = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
    recover()

    assert out.status_code == 204, f"tiền đề: logout khi Redis không trả lời: {out.text!r}"
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "tiền đề: logout phải thu hồi VÀ commit hàng CSDL"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: lệnh ghi Redis phải hỏng thật — khoá session: còn nguyên"
    )
    assert not await test_redis_client.exists(f"blacklist:{_access_jti(access)}"), (
        "tiền đề: access token KHÔNG bị blacklist (STEP 2 sẽ trả lời 'không')"
    )
    assert not await test_redis_client.exists(f"user_blacklist:{user['id']}")
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_logout_during_redis_outage_then_session_cache_unreadable_is_refused_by_db_row(
    fault, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b2 (HTTP): logout B2 khi Redis không trả lời (204, hàng CSDL thu hồi, khoá
    `session:` còn, KHÔNG blacklist access token) ⇒ Redis hồi, trừ lượt đọc
    `session:` ⇒ access token cũ ⇒ 401 từ STEP 4b.

    STEP 2 và STEP 3 được Redis TRẢ LỜI "không"; lượt đọc `session:` không trả lời
    ⇒ hàng CSDL quyết. Hàng ấy chết CHỈ vì logout B2 đã COMMIT việc thu hồi mà
    không cần Redis; 204 của nó phải là sự thật cả khi lượt đọc `session:` sau đó
    không có câu trả lời.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    assert (await _check_access(client, access)).status_code == 200, (
        "đối chứng hỏng: token phải được nhận trước logout"
    )
    before = await _logout_while_redis_does_not_answer(
        fault, client, test_redis_client, user, access, refresh, jti, fresh_breaker
    )
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"), \
            _reads_unanswered(fault, "session:") as hit, \
            _spy_session_row_reads() as db_reads:
        res = await _check_access(client, access)

    assert _status_and_code(res) == (401, "INVALID_TOKEN"), (
        f"access token đã logout (204) được nhận: {res.text!r}"
    )
    assert _issued_token_cookies(res) == [], _issued_token_cookies(res)
    assert hit == [f"session:{jti}"], hit
    assert db_reads == [(jti, user["id"])], f"STEP 4b không hỏi đúng hàng: {db_reads}"
    logs = _logs(caplog, "app.core.deps")
    assert any(_DEPS_STEP4B_REFUSAL in m for m in logs), f"401 không đến từ STEP 4b: {logs}"
    assert not any(_DEPS_FAST_PATH_REFUSAL in m for m in logs), f"401 đến từ lối nhanh: {logs}"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at) == (jti, before.revoked_at)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_socket_revalidate_after_logout_during_redis_outage_is_refused_by_db_row(
    fault, test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b2 (socket): socket nối TRƯỚC logout; logout B2 khi Redis không trả lời ⇒
    Redis hồi, trừ lượt đọc `session:` ⇒ revalidate `Session revoked` từ phép đối
    chiếu CSDL exact-jti, không bao giờ `valid: True`.

    Ô này canh revalidate cho socket đã LỠ lệnh ngắt hậu-commit của logout (F108
    nhánh anh em). Kênh liên worker chỉ hỏng tự nhiên ở ``connection``;
    ``breaker_open`` không chặn ``publish`` nên lệnh tới nơi và socket bị cắt ngay
    lúc logout ⇒ tiêm thất lạc cho CẢ HAI tham số. Logout ngắt thật được canh ở
    ``test_f108s_logout_cuts_every_tab_of_that_session_only``.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ trước logout"
        )
        sid = sio.get_sid("/")
        with _lenh_ngat_that_lac() as lenh_ngat:
            before = await _logout_while_redis_does_not_answer(
                fault, client, test_redis_client, user, access, refresh, jti, fresh_breaker
            )
        assert len(lenh_ngat) == 1, f"tiền đề: logout phải phát lệnh ngắt (rồi thất lạc): {lenh_ngat}"
        assert _phuc_vu({"socket": sid}) == {"socket": True}, (
            "tiền đề: lệnh ngắt thất lạc ⇒ server vẫn phục vụ socket"
        )
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), \
                _reads_unanswered(fault, "session:") as hit, \
                _spy_session_row_reads() as db_reads:
            verdict = await socket_manager.revalidate_auth(sid)

    assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
    assert hit == [f"session:{jti}"], hit
    assert db_reads == [(jti, user["id"])], f"socket không hỏi đúng hàng: {db_reads}"
    logs = _logs(caplog, "app.socket_manager")
    assert any(_SOCKET_DB_REFUSAL in m for m in logs) and not any(
        _SOCKET_FAST_PATH_REFUSAL in m for m in logs
    ), f"khước từ không đến từ phép đối chiếu CSDL: {logs}"
    after = await _row_by_id(before.id)
    assert (after.refresh_jti, after.revoked_at) == (jti, before.revoked_at)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["connection", "breaker_open"])
async def test_socket_revalidate_total_outage_disconnects_as_auth_state_unavailable(
    fault, test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Ô b4: CẢ HAI lượt đọc Redis của revalidate (`session:` rồi `user_blacklist:`)
    không trả lời, hàng CSDL SỐNG ⇒ ngắt với lý do `Auth state unavailable`.

    Không bao giờ `valid: True`: hàng CSDL sống nhưng không ai trả lời được
    `user_blacklist`, bản ghi CHỈ Redis giữ khi `invalidate_all_sessions` chưa
    commit. Phép đối chiếu hàng SỐNG (exact-jti) không được hỏi — nó không được
    quyết thay `user_blacklist`; từ F103, bước tra jti hiện hành theo
    `UserSession.id` (`get_refresh_jti_for_share`) chạy TRƯỚC, nhưng chỉ để biết
    hỏi Redis khoá nào, không phán hợp lệ. Sự cố không thu hồi gì, không xoá khoá nào.

    Ghim cả LÝ DO, không chỉ `valid: False`: lý do này là thứ duy nhất phân biệt
    "không xác định được" với "đã thu hồi" (`Session revoked`) hay lỗi lạ
    (`Validation error`) — hai lý do mà sự cố này từng cho ra trước khi `session:`
    được đọc theo ba câu trả lời. Frontend hiện đăng xuất với MỌI `valid: false`
    (`frontend/src/lib/socket/client.ts`); muốn đổi điều đó thì phải dựa vào lý do này.
    """
    user = regular_user_in_db
    access, _, jti = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ khi Redis lành"
        )
        sid = sio.get_sid("/")
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), \
                _reads_unanswered(fault, "session:", "user_blacklist:") as hit, \
                _spy_session_row_reads() as db_reads:
            verdict = await socket_manager.revalidate_auth(sid)

    assert verdict == {"valid": False, "reason": "Auth state unavailable"}, verdict
    assert hit == [f"session:{jti}", f"user_blacklist:{user['id']}"], hit
    assert db_reads == [], f"hàng SỐNG không được quyết thay user_blacklist: {db_reads}"
    assert any(
        "Revalidation deferred: user blacklist unreadable" in m
        for m in _logs(caplog, "app.socket_manager")
    ), _logs(caplog, "app.socket_manager")
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "sự cố Redis đã thu hồi phiên"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "sự cố Redis đã xoá khoá session:"
    )


# -----------------------------------------------------------------------------
# F103 (đo trên prod `4e5707e0`, 26-10): socket bám refresh jti của LÚC BẮT TAY.
# Client refresh chủ động (~phút 12) ⇒ /auth/refresh xoá `session:{cũ}` và đổi
# `refresh_jti` của hàng ⇒ lượt `revalidate_auth` phút 15 thấy khoá vắng ⇒ server
# ngắt trước khi ACK ⇒ client "io server disconnect" ⇒ `useAuthStore.logout()`.
# Room thu hồi cũng khoá theo jti ấy ⇒ sau refresh, thu hồi phiên bắn vào room
# của jti MỚI mà socket chưa từng vào.
#
# Nay socket bám `UserSession.id` — định danh ổn định do server đặt lúc đăng nhập
# — cho CẢ `revalidate_auth` (tra jti hiện hành của hàng ấy, giữ `FOR SHARE`)
# LẪN room thu hồi (`socket_manager.session_room`). Mỗi ca vi phạm MỘT bất biến,
# khẳng định nằm trong thân ca; mọi socket nối TRƯỚC lần xoay đầu tiên.
# -----------------------------------------------------------------------------


async def _rotate(client, refresh_token: str) -> tuple:
    """Một /auth/refresh THẬT chỉ mang cookie refresh; trả (refresh mới, jti mới)."""
    res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_token)
    assert res.status_code == 200, res.text
    new_refresh = res.cookies.get("refresh_token")
    assert new_refresh, "refresh không phát cookie refresh mới"
    new_jti = jwt.decode(
        new_refresh, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
    )["jti"]
    return new_refresh, new_jti


def _ghi_force_logout(sio) -> tuple:
    """Ghi mọi `force_logout_batch` socket nhận; trả (danh sách payload, cờ đã nhận)."""
    nhan: list = []
    co = asyncio.Event()

    def _on(data):
        nhan.append(data)
        co.set()

    sio.on("force_logout_batch", _on)
    return nhan, co


def _cho_ngat(sio) -> asyncio.Event:
    """Cờ bật khi CLIENT thấy socket bị ngắt (gói DISCONNECT của server tới nơi)."""
    ngat = asyncio.Event()
    sio.on("disconnect", lambda *args: ngat.set())
    return ngat


@contextmanager
def _session_jti_lookup_unreadable():
    """CSDL không trả lời bước tra jti theo `UserSession.id`; trả các lượt gọi."""
    from app.repositories import SessionRepository

    calls: list = []

    async def _down(self, session_id, user_id):
        calls.append((session_id, user_id))
        raise OperationalError("SELECT", {}, Exception("tiêm lỗi: CSDL không trả lời"))

    with patch.object(SessionRepository, "get_refresh_jti_for_share", _down):
        yield calls


@contextmanager
def _refresh_pauses_after_redis_rotate():
    """/auth/refresh THẬT dừng ngay SAU pipeline Redis xoay (STEP 7), TRƯỚC COMMIT
    (STEP 8): hàng phiên đang bị refresh giữ `FOR UPDATE`, Redis đã có
    `session:{mới}` và mất `session:{cũ}`, còn CSDL đã commit vẫn mang jti CŨ.

    Trả (rotated, release): chờ ``rotated``; đặt ``release`` để refresh đi tiếp.
    """
    from app.routers import auth as auth_router

    original = auth_router.safe_redis_pipeline
    rotated, release = asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def _pipeline(*args, **kwargs):
        async with original(*args, **kwargs) as pipe:
            execute = pipe.execute

            async def _execute_then_pause(*a, **k):
                out = await execute(*a, **k)
                rotated.set()
                await release.wait()
                return out

            pipe.execute = _execute_then_pause
            yield pipe

    with patch.object(auth_router, "safe_redis_pipeline", _pipeline):
        yield rotated, release


async def _task_waits_on_row_lock(task: "asyncio.Task", timeout: float = 15.0) -> bool:
    """True khi một backend CHỜ KHOÁ trong CSDL test lúc ``task`` CHƯA xong.

    False nếu ``task`` xong trước (nó không chờ gì) hoặc hết giờ. Mỗi lượt hỏi
    một kết nối mới (cùng lý do với `_wait_for_lock_waiter`).
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if task.done():
            return False
        async with AsyncSessionLocal() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
                    )
                )
            ).scalar()
        if waiting:
            return True
        await asyncio.sleep(0.05)
    return False


@pytest.mark.asyncio
async def test_f103_revalidate_valid_across_consecutive_refreshes(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(1) Ba lần /refresh LIÊN TIẾP; sau MỖI lần, `revalidate_auth` qua ACK thật
    vẫn `valid: True` và socket còn nối.

    Tiền đề kiểm sau mỗi lần xoay — jti đổi, vẫn đúng hàng, `session:{cũ}` đã xoá —
    để ca không xanh vì refresh thôi xoay.
    """
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    session_id = (await _row_by_jti(jti)).id
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert await sio.call("revalidate_auth", timeout=10) == {"valid": True}, (
            "đối chứng hỏng: revalidate phải hợp lệ trước khi xoay"
        )
        da_thay = [jti]
        for lan in (1, 2, 3):
            refresh, jti = await _rotate(client, refresh)
            assert jti not in da_thay, f"tiền đề: lần xoay {lan} không đổi jti"
            assert (await _row_by_jti(jti)).id == session_id, "tiền đề: xoay giữ đúng hàng"
            assert not await test_redis_client.exists(f"session:{da_thay[-1]}"), (
                f"tiền đề: lần xoay {lan} không xoá khoá session: cũ"
            )
            da_thay.append(jti)

            ack = await sio.call("revalidate_auth", timeout=10)

            assert ack == {"valid": True}, f"sau lần xoay {lan}: {ack}"
            assert sio.connected, f"sau lần xoay {lan}: socket bị ngắt"


@pytest.mark.asyncio
async def test_f103_every_tab_of_session_valid_after_refresh(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(2) HAI socket (hai tab) của CÙNG một phiên — cùng access token — nối trước
    khi xoay; sau một /refresh, CẢ HAI `revalidate_auth` đều `valid: True`."""
    user = regular_user_in_db
    access, refresh, jti_old = await _login_as(client, user)
    async with _sio() as tab_1, _sio() as tab_2:
        for tab in (tab_1, tab_2):
            await tab.connect(test_server, auth={"token": access}, transports=["websocket"])
        assert tab_1.get_sid("/") != tab_2.get_sid("/"), "tiền đề: hai socket riêng"
        _, jti_new = await _rotate(client, refresh)
        assert jti_new != jti_old

        ack_1 = await tab_1.call("revalidate_auth", timeout=10)
        ack_2 = await tab_2.call("revalidate_auth", timeout=10)

        assert ack_1 == {"valid": True}, f"tab 1: {ack_1}"
        assert ack_2 == {"valid": True}, f"tab 2: {ack_2}"
        assert tab_1.connected and tab_2.connected, "một tab bị ngắt"


@pytest.mark.asyncio
async def test_f103_revoked_after_refresh_refused_and_server_disconnects(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """(3a) Sau xoay, hàng phiên bị THU HỒI trong CSDL (khoá `session:{mới}` còn —
    chỉ CSDL nói "chết") ⇒ `Session revoked` từ đối chiếu exact-jti trên jti MỚI,
    và SERVER tự ngắt: handler được gọi thẳng phía server, không qua client."""
    user = regular_user_in_db
    access, refresh, _ = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        ngat = _cho_ngat(sio)
        _, jti_new = await _rotate(client, refresh)
        await _revoke_row_in_db_only(test_redis_client, user, jti_new)
        assert socket_manager.sio.manager.is_connected(sid, "/"), "tiền đề: socket đang được phục vụ"
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), _spy_session_row_reads() as db_reads:
            verdict = await socket_manager.revalidate_auth(sid)

        assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
        assert db_reads == [(jti_new, user["id"])], f"không đối chiếu jti MỚI: {db_reads}"
        assert any(_SOCKET_DB_REFUSAL in m for m in _logs(caplog, "app.socket_manager"))
        assert not socket_manager.sio.manager.is_connected(sid, "/"), (
            "server KHÔNG tự ngắt socket của phiên đã thu hồi"
        )
        await asyncio.wait_for(ngat.wait(), timeout=10)


@pytest.mark.asyncio
async def test_f103_expired_after_refresh_refused_and_server_disconnects(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """(3b) Như (3a) nhưng hàng HẾT HẠN (chưa thu hồi; khoá `session:{mới}` còn)."""
    user = regular_user_in_db
    access, refresh, _ = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        ngat = _cho_ngat(sio)
        _, jti_new = await _rotate(client, refresh)
        await _expire_row_in_db_only(test_redis_client, user, jti_new, ago=_A3_EXPIRED_AGO)
        assert socket_manager.sio.manager.is_connected(sid, "/"), "tiền đề: socket đang được phục vụ"
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), _spy_session_row_reads() as db_reads:
            verdict = await socket_manager.revalidate_auth(sid)

        assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
        assert db_reads == [(jti_new, user["id"])], f"không đối chiếu jti MỚI: {db_reads}"
        assert any(_SOCKET_DB_REFUSAL in m for m in _logs(caplog, "app.socket_manager"))
        assert not socket_manager.sio.manager.is_connected(sid, "/"), (
            "server KHÔNG tự ngắt socket của phiên đã hết hạn"
        )
        await asyncio.wait_for(ngat.wait(), timeout=10)


@pytest.mark.asyncio
async def test_f103_other_live_session_does_not_rescue_revoked_one(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """(4) Phiên A (socket nối, đã xoay) bị thu hồi trong CSDL; phiên B của CÙNG
    người dùng SỐNG (đăng nhập sau, thiết bị khác). Socket của A ⇒ `Session
    revoked` từ đối chiếu exact-jti của CHÍNH A — B sống không cứu được A."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_a, refresh_a, _ = await _login_as(client, user, ua=UA_DESKTOP)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access_a}, transports=["websocket"])
        sid = sio.get_sid("/")
        _, jti_a = await _rotate(client, refresh_a)
        _, _, jti_b = await _login_as(client, user, ua=UA_MOBILE)
        assert await _live_session_jtis(user["id"]) == sorted([jti_a, jti_b]), (
            "tiền đề: A (đã xoay) và B cùng sống"
        )
        await _revoke_row_in_db_only(test_redis_client, user, jti_a)
        assert await _live_session_jtis(user["id"]) == [jti_b], "tiền đề: B còn sống"
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), _spy_session_row_reads() as db_reads:
            verdict = await socket_manager.revalidate_auth(sid)

        assert verdict == {"valid": False, "reason": "Session revoked"}, verdict
        assert db_reads == [(jti_a, user["id"])], f"không hỏi đúng hàng của A: {db_reads}"
        assert any(_SOCKET_DB_REFUSAL in m for m in _logs(caplog, "app.socket_manager"))
        assert not socket_manager.sio.manager.is_connected(sid, "/")


@pytest.mark.asyncio
async def test_f103_redis_down_after_refresh_is_auth_state_unavailable(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(5a) Sau xoay, Redis không trả lời CẢ `session:` lẫn `user_blacklist:` ⇒
    `Auth state unavailable` và server ngắt — hợp đồng fail-closed của b4, nay
    trên jti MỚI (lượt đọc cache chạm `session:{mới}`)."""
    user = regular_user_in_db
    access, refresh, _ = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        _, jti_new = await _rotate(client, refresh)

        with _reads_unanswered("connection", "session:", "user_blacklist:") as hit:
            verdict = await socket_manager.revalidate_auth(sid)

        assert verdict == {"valid": False, "reason": "Auth state unavailable"}, verdict
        assert hit == [f"session:{jti_new}", f"user_blacklist:{user['id']}"], hit
        assert not socket_manager.sio.manager.is_connected(sid, "/")


@pytest.mark.asyncio
async def test_f103_session_row_unreadable_is_validation_error(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(5b) CSDL không trả lời bước tra jti theo `UserSession.id` ⇒ `Validation
    error` và server ngắt (hợp đồng của mọi lỗi CSDL trong revalidate)."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    session_id = (await _row_by_jti(jti)).id
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        await _rotate(client, refresh)

        with _session_jti_lookup_unreadable() as calls:
            verdict = await socket_manager.revalidate_auth(sid)

        assert verdict == {"valid": False, "reason": "Validation error"}, verdict
        assert calls == [(session_id, user["id"])], calls
        assert not socket_manager.sio.manager.is_connected(sid, "/")


@pytest.mark.asyncio
async def test_f103_revalidate_waits_for_inflight_refresh_then_valid(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(6) /refresh ĐANG BAY — Redis đã xoay, CSDL chưa COMMIT — đúng lúc socket
    revalidate. Đọc thường thấy jti CŨ đã commit mà `session:{cũ}` đã xoá ⇒
    "Session revoked" GIẢ ⇒ đăng xuất (cùng triệu chứng F103). `FOR SHARE` bắt
    revalidate CHỜ COMMIT rồi đọc jti MỚI ⇒ `valid: True`."""
    user = regular_user_in_db
    access, refresh, jti_old = await _login_as(client, user)
    async with _sio() as sio:
        await sio.connect(test_server, auth={"token": access}, transports=["websocket"])
        sid = sio.get_sid("/")
        pending_verdict = None
        with _refresh_pauses_after_redis_rotate() as (rotated, release):
            pending_refresh = asyncio.create_task(
                _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)
            )
            try:
                await asyncio.wait_for(rotated.wait(), timeout=10)
                assert not await test_redis_client.exists(f"session:{jti_old}"), (
                    "tiền đề: Redis phải đã xoay"
                )
                assert await _row_by_jti(jti_old) is not None, (
                    "tiền đề: CSDL đã commit phải còn mang jti cũ"
                )
                pending_verdict = asyncio.create_task(socket_manager.revalidate_auth(sid))
                waited = await _task_waits_on_row_lock(pending_verdict)
            finally:
                release.set()
            res = await asyncio.wait_for(pending_refresh, timeout=30)
        verdict = await asyncio.wait_for(pending_verdict, timeout=30)

    assert res.status_code == 200, res.text
    assert waited, f"revalidate không chờ refresh đang bay; phán quyết: {verdict}"
    assert verdict == {"valid": True}, verdict


@pytest.mark.asyncio
async def test_f103_revoke_after_refresh_reaches_every_tab_of_session(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(7) Nhánh anh em — room thu hồi. Hai tab của phiên A nối TRƯỚC khi A xoay;
    B thu hồi A qua `DELETE /api/sessions/{id}` ⇒ CẢ HAI tab nhận
    `force_logout_batch` nêu jti HIỆN HÀNH của A. Room khoá theo jti lúc bắt tay
    thì lệnh thu hồi sau xoay rơi vào room của jti MỚI, không socket nào nghe."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as tab_1, _sio() as tab_2:
        nhan_1, co_1 = _ghi_force_logout(tab_1)
        nhan_2, co_2 = _ghi_force_logout(tab_2)
        for tab in (tab_1, tab_2):
            await tab.connect(test_server, auth={"token": h["access_a"]}, transports=["websocket"])
        _, jti_a_new = await _rotate(client, h["refresh_a"])

        client.cookies.clear()
        try:
            res = await client.delete(
                f"/api/sessions/{h['id_a']}",
                headers={"Cookie": f"access_token={h['access_b']}"},
            )
        finally:
            client.cookies.clear()
        assert res.status_code == 204, res.text
        await asyncio.wait_for(asyncio.gather(co_1.wait(), co_2.wait()), timeout=10)

    assert nhan_1 == [{"revoked_jtis": [jti_a_new]}], nhan_1
    assert nhan_2 == [{"revoked_jtis": [jti_a_new]}], nhan_2


@pytest.mark.asyncio
async def test_f103_revoke_all_after_refresh_reaches_other_session_tab(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(8) Nhánh anh em thứ hai — `POST /api/sessions/revoke-all` (giữ phiên B đang
    gọi, thu hồi A). Socket của A nối TRƯỚC khi A xoay vẫn nhận `force_logout_batch`
    nêu jti HIỆN HÀNH của A."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as tab_a:
        nhan_a, co_a = _ghi_force_logout(tab_a)
        await tab_a.connect(test_server, auth={"token": h["access_a"]}, transports=["websocket"])
        _, jti_a_new = await _rotate(client, h["refresh_a"])

        res = await _revoke_all(client, h["access_b"])
        assert res.status_code == 204, res.text
        await asyncio.wait_for(co_a.wait(), timeout=10)

    assert nhan_a == [{"revoked_jtis": [jti_a_new]}], nhan_a


# -----------------------------------------------------------------------------
# F108 (review 26-10): thu hồi có mục tiêu từng chỉ PHÁT `force_logout_batch` —
# client bỏ qua sự kiện và không gọi `revalidate_auth` thì giữ socket mãi. Nay
# chính thao tác thu hồi CƯỠNG CHẾ ngắt phía server qua kênh liên worker sẵn có
# (`socket:force_disconnect`, lệnh `sessions` nhắm `session_room(id)`), ACK từ MỌI
# worker sống; không xác nhận được thì ghi là CHƯA xác nhận, thu hồi trong CSDL
# vẫn đứng. Mỗi ca vi phạm MỘT bất biến.
# -----------------------------------------------------------------------------


async def _delete_session_as(client, access_token: str, session_id: int):
    """`DELETE /api/sessions/{id}` chỉ mang cookie ``access_token`` (như FE)."""
    client.cookies.clear()
    try:
        return await client.delete(
            f"/api/sessions/{session_id}",
            headers={"Cookie": f"access_token={access_token}"},
        )
    finally:
        client.cookies.clear()


@asynccontextmanager
async def _worker_thu_hai(test_redis_client, *, ack: bool):
    """Một worker THỨ HAI giả lập (không giữ socket nào): đăng ký vào
    `socket:workers` với heartbeat sống — nên bên phát BẮT BUỘC chờ nó ACK — và
    nghe kênh `socket:force_disconnect`. ``ack=True``: ACK như worker thật;
    ``ack=False``: nhận lệnh mà không ACK (worker treo). Trả các lệnh đã nhận."""
    import json

    wid = f"w-thu-hai-{uuid.uuid4().hex[:8]}"
    await test_redis_client.set(socket_manager._WORKER_HB_PREFIX + wid, "1", ex=60)
    await test_redis_client.sadd(socket_manager._WORKERS_SET, wid)
    nhan: list = []
    pubsub = test_redis_client.pubsub()
    await pubsub.subscribe(socket_manager.FORCE_DISCONNECT_CHANNEL)

    async def _nghe():
        async for msg in pubsub.listen():
            if not msg or msg.get("type") != "message":
                continue
            lenh = json.loads(msg["data"])
            nhan.append(lenh)
            if ack:
                await test_redis_client.sadd(
                    socket_manager._ACK_PREFIX + lenh["command_id"], wid
                )

    task = asyncio.create_task(_nghe())
    try:
        yield nhan
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await pubsub.unsubscribe(socket_manager.FORCE_DISCONNECT_CHANNEL)
        await pubsub.aclose()
        await test_redis_client.srem(socket_manager._WORKERS_SET, wid)
        await test_redis_client.delete(socket_manager._WORKER_HB_PREFIX + wid)


@contextmanager
def _spy_enforcement():
    """Ghi kết quả THẬT của `_enforce_session_revocation` (True = mọi worker ACK)."""
    original = socket_manager._enforce_session_revocation
    ket_qua: list = []

    async def _spy(*args, **kwargs):
        out = await original(*args, **kwargs)
        ket_qua.append(out)
        return out

    with patch.object(socket_manager, "_enforce_session_revocation", _spy):
        yield ket_qua


@pytest.mark.asyncio
async def test_f108_revoke_cuts_every_tab_of_session_even_if_client_ignores(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(Q1 — ca quyết định) Hai tab của phiên A (ĐÃ refresh) và một tab của phiên
    B. Tab A KHÔNG nghe `force_logout_batch` và KHÔNG gọi `revalidate_auth` —
    client cố tình bỏ qua. B thu hồi A ⇒ lúc `DELETE` trả 204, SERVER đã ngắt
    CẢ HAI tab A (`manager.is_connected` False; client nhận DISCONNECT); tab B
    vẫn được phục vụ."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1, _sio() as a_2, _sio() as b_1:
        for tab, access in ((a_1, h["access_a"]), (a_2, h["access_a"]), (b_1, h["access_b"])):
            await tab.connect(test_server, auth={"token": access}, transports=["websocket"])
        ngat_1, ngat_2 = _cho_ngat(a_1), _cho_ngat(a_2)
        sids = {"tab A1": a_1.get_sid("/"), "tab A2": a_2.get_sid("/"), "tab B": b_1.get_sid("/")}
        await _rotate(client, h["refresh_a"])

        res = await _delete_session_as(client, h["access_b"], h["id_a"])

        assert res.status_code == 204, res.text
        dang_phuc_vu = {
            ten: socket_manager.sio.manager.is_connected(sid, "/") for ten, sid in sids.items()
        }
        assert dang_phuc_vu == {"tab A1": False, "tab A2": False, "tab B": True}, (
            f"server không ngắt đúng phiên A khi thu hồi: {dang_phuc_vu}"
        )
        await asyncio.wait_for(asyncio.gather(ngat_1.wait(), ngat_2.wait()), timeout=10)
        assert b_1.connected, "tab B bị ngắt dù phiên B không bị thu hồi"


@pytest.mark.asyncio
async def test_f108_revoke_is_enforced_through_inter_worker_channel(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """(Q1 — đa worker) Một worker THỨ HAI nghe `socket:force_disconnect` và ACK
    như worker thật. Thu hồi A (đã refresh) ⇒ worker ấy nhận ĐÚNG MỘT lệnh, nêu
    đúng phiên A (id + jti HIỆN HÀNH), không có `user_ids`; việc ngắt chỉ được
    xác nhận vì CẢ HAI worker đã ACK."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1:
        await a_1.connect(test_server, auth={"token": h["access_a"]}, transports=["websocket"])
        _, jti_a = await _rotate(client, h["refresh_a"])

        with _spy_enforcement() as ket_qua:
            async with _worker_thu_hai(test_redis_client, ack=True) as nhan:
                res = await _delete_session_as(client, h["access_b"], h["id_a"])

    assert res.status_code == 204, res.text
    khong_ma_lenh = [{k: v for k, v in lenh.items() if k != "command_id"} for lenh in nhan]
    assert khong_ma_lenh == [{"sessions": [[h["id_a"], jti_a]]}], (
        f"lệnh trên kênh liên worker sai đích: {nhan}"
    )
    assert ket_qua == [True], f"ngắt không được xác nhận dù mọi worker ACK: {ket_qua}"


@pytest.mark.asyncio
async def test_f108_unacked_worker_reported_unconfirmed_revoke_stands(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """(Q1 — nhánh không xác nhận) Worker thứ hai NHẬN lệnh mà KHÔNG ACK. Thu hồi
    A ⇒ vẫn 204, hàng A đã thu hồi trong CSDL (nguồn sự thật); việc ngắt được ghi
    là CHƯA xác nhận — không bao giờ báo là đã ngắt."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1:
        await a_1.connect(test_server, auth={"token": h["access_a"]}, transports=["websocket"])
        await _rotate(client, h["refresh_a"])
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), _spy_enforcement() as ket_qua:
            async with _worker_thu_hai(test_redis_client, ack=False) as nhan:
                res = await _delete_session_as(client, h["access_b"], h["id_a"])

    assert res.status_code == 204, res.text
    assert len(nhan) == 1, f"tiền đề: worker thứ hai phải NHẬN lệnh: {nhan}"
    assert ket_qua == [False], f"ngắt chưa xác nhận mà bị báo là xong: {ket_qua}"
    assert any(
        "socket disconnect NOT confirmed" in m for m in _logs(caplog, "app.socket_manager")
    ), _logs(caplog, "app.socket_manager")
    assert (await _row_by_id(h["id_a"])).revoked_at is not None, "thu hồi trong CSDL không đứng"


# -----------------------------------------------------------------------------
# F108 — NHÁNH ANH EM (review 26-10 ~06:05Z): mọi đường thu hồi khác cũng phải
# để SERVER ngắt socket, và CHỈ SAU COMMIT. Thu hồi THEO PHIÊN (logout, đăng nhập
# lại cùng thiết bị, FIFO) ngắt đúng phiên ấy, phiên khác của cùng người dùng
# sống; CHỈ thu hồi toàn bộ (`invalidate_all_sessions`: đổi/đặt lại mật khẩu,
# ngưỡng refresh) ngắt toàn user. Giao dịch rollback ⇒ không ngắt gì. Không ACK ⇒
# "chưa xác nhận", HTTP giữ nguyên. Offboarding giữ cơ chế strict trước commit.
# -----------------------------------------------------------------------------

UA_FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
CHANGE_PASSWORD_URL = "/api/auth/change-password"
MAT_KHAU_MOI = "NewSecurePassword!123"


def _phuc_vu(sids: dict) -> dict:
    """{tên tab: server còn phục vụ socket ấy không} — đo ở `manager`, phía server."""
    return {ten: socket_manager.sio.manager.is_connected(sid, "/") for ten, sid in sids.items()}


async def _noi(tab, test_server, access_token: str) -> str:
    """Nối một tab Socket.IO bằng access token; trả sid."""
    await tab.connect(test_server, auth={"token": access_token}, transports=["websocket"])
    return tab.get_sid("/")


async def _doi_mat_khau(client, access_token: str, cu: str, moi: str = MAT_KHAU_MOI):
    """`POST /api/auth/change-password` chỉ mang cookie ``access_token``."""
    client.cookies.clear()
    try:
        return await client.post(
            CHANGE_PASSWORD_URL,
            json={"old_password": cu, "new_password": moi},
            headers={"Cookie": f"access_token={access_token}"},
        )
    finally:
        client.cookies.clear()


@contextmanager
def _spy_ket_qua(ten_ham: str):
    """Ghi kết quả THẬT của ``socket_manager.<ten_ham>`` (True = mọi worker ACK)."""
    original = getattr(socket_manager, ten_ham)
    ket_qua: list = []

    async def _spy(*args, **kwargs):
        out = await original(*args, **kwargs)
        ket_qua.append(out)
        return out

    with patch.object(socket_manager, ten_ham, _spy):
        yield ket_qua


@pytest.mark.asyncio
async def test_f108s_logout_cuts_every_tab_of_that_session_only(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Logout của phiên A (hai tab) ⇒ khi 204 về, server đã ngắt CẢ HAI tab A; tab
    của phiên B (cùng người dùng) vẫn được phục vụ."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1, _sio() as a_2, _sio() as b_1:
        sids = {
            "tab A1": await _noi(a_1, test_server, h["access_a"]),
            "tab A2": await _noi(a_2, test_server, h["access_a"]),
            "tab B": await _noi(b_1, test_server, h["access_b"]),
        }

        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=h["access_a"], refresh_token=h["refresh_a"]
        )

        assert res.status_code == 204, res.text
        assert _phuc_vu(sids) == {"tab A1": False, "tab A2": False, "tab B": True}, (
            f"logout không ngắt đúng phiên A: {_phuc_vu(sids)}"
        )


@pytest.mark.asyncio
async def test_f108s_relogin_same_device_cuts_old_session_only(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Đăng nhập lại từ CÙNG thiết bị với phiên A thu hồi A
    (`_revoke_previous_sessions_on_device`) ⇒ khi lượt đăng nhập trả 200, tab của
    A đã bị server ngắt; tab của phiên B (thiết bị khác) vẫn được phục vụ."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1, _sio() as b_1:
        sids = {
            "tab A": await _noi(a_1, test_server, h["access_a"]),
            "tab B": await _noi(b_1, test_server, h["access_b"]),
        }

        await _login_as(client, user, ua=UA_DESKTOP)

        assert (await _row_by_id(h["id_a"])).revoked_at is not None, (
            "tiền đề: đăng nhập lại cùng thiết bị phải thu hồi phiên A"
        )
        assert _phuc_vu(sids) == {"tab A": False, "tab B": True}, (
            f"đăng nhập lại không ngắt đúng phiên cũ: {_phuc_vu(sids)}"
        )


@pytest.mark.asyncio
async def test_f108s_fifo_eviction_cuts_evicted_session_only(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, monkeypatch
):
    """Giới hạn 2 phiên; đăng nhập THỨ BA từ thiết bị thứ ba đẩy phiên CŨ NHẤT (A)
    ra (`_enforce_max_sessions`) ⇒ tab A bị server ngắt; tab B vẫn sống."""
    monkeypatch.setattr(settings, "ANOMALY_MAX_SESSIONS_PER_USER", 2)
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1, _sio() as b_1:
        sids = {
            "tab A": await _noi(a_1, test_server, h["access_a"]),
            "tab B": await _noi(b_1, test_server, h["access_b"]),
        }

        await _login_as(client, user, ua=UA_FIREFOX_LINUX)

        assert (await _row_by_id(h["id_a"])).revoked_at is not None, (
            "tiền đề: FIFO phải đẩy phiên A (cũ nhất) ra"
        )
        assert (await _row_by_id(h["id_b"])).revoked_at is None, "tiền đề: B phải còn sống"
        assert _phuc_vu(sids) == {"tab A": False, "tab B": True}, (
            f"FIFO không ngắt đúng phiên bị đẩy: {_phuc_vu(sids)}"
        )


@pytest.mark.asyncio
async def test_f108s_revoke_all_cuts_every_socket_of_the_user(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Đổi mật khẩu = thu hồi TOÀN BỘ (`invalidate_all_sessions`) ⇒ khi 204 về,
    server đã ngắt socket của MỌI phiên của người dùng (A và B) — sau COMMIT."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    try:
        async with _sio() as a_1, _sio() as b_1:
            sids = {
                "tab A": await _noi(a_1, test_server, h["access_a"]),
                "tab B": await _noi(b_1, test_server, h["access_b"]),
            }

            res = await _doi_mat_khau(client, h["access_a"], user["password"])

            assert res.status_code == 204, res.text
            assert _phuc_vu(sids) == {"tab A": False, "tab B": False}, (
                f"thu hồi toàn bộ không ngắt mọi socket của người dùng: {_phuc_vu(sids)}"
            )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f108s_rolled_back_revoke_all_cuts_nothing(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Đổi mật khẩu mà COMMIT hỏng ⇒ thu hồi rollback ⇒ KHÔNG socket nào bị ngắt
    (lệnh ngắt chỉ chạy sau commit).

    Route đổi mật khẩu không tự bắt lỗi COMMIT: người dùng nhận 500 từ
    ServerErrorMiddleware, còn ``client`` (``ASGITransport`` mặc định) ném lại
    ngoại lệ ⇒ gọi qua transport ``raise_app_exceptions=False`` để đo đúng mã đó."""
    from app.main import fastapi_app

    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    try:
        async with _sio() as a_1, _sio() as b_1, AsyncClient(
            transport=ASGITransport(app=fastapi_app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client_500:
            sids = {
                "tab A": await _noi(a_1, test_server, h["access_a"]),
                "tab B": await _noi(b_1, test_server, h["access_b"]),
            }

            with _request_db_commit_fails() as commits:
                res = await _doi_mat_khau(client_500, h["access_a"], user["password"])

            assert commits, "tiền đề: đổi mật khẩu phải thử COMMIT"
            assert res.status_code >= 500, res.text
            assert await _live_session_jtis(user["id"]) == sorted([h["jti_a"], h["jti_b"]]), (
                "tiền đề: thu hồi phải đã rollback"
            )
            assert _phuc_vu(sids) == {"tab A": True, "tab B": True}, (
                f"giao dịch rollback mà socket bị ngắt: {_phuc_vu(sids)}"
            )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f108s_rolled_back_logout_cuts_nothing(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """Logout mà COMMIT hỏng (500, phiên A vẫn sống) ⇒ không tab nào bị ngắt."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1, _sio() as b_1:
        sids = {
            "tab A": await _noi(a_1, test_server, h["access_a"]),
            "tab B": await _noi(b_1, test_server, h["access_b"]),
        }

        with _request_db_commit_fails() as commits:
            res = await _post_with_cookies(
                client, LOGOUT_URL, access_token=h["access_a"], refresh_token=h["refresh_a"]
            )

        assert commits, "tiền đề: logout phải thử COMMIT"
        assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), res.text
        assert (await _row_by_id(h["id_a"])).revoked_at is None, "tiền đề: phiên A còn sống"
        assert _phuc_vu(sids) == {"tab A": True, "tab B": True}, (
            f"logout rollback mà socket bị ngắt: {_phuc_vu(sids)}"
        )


@pytest.mark.asyncio
async def test_f108s_unacked_logout_cut_unconfirmed_http_unchanged(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Logout khi một worker NHẬN lệnh mà không ACK ⇒ vẫn 204 (thu hồi đã commit);
    việc ngắt được ghi là CHƯA xác nhận, không bao giờ là đã ngắt."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    async with _sio() as a_1:
        await _noi(a_1, test_server, h["access_a"])
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger="app"), \
                _spy_ket_qua("_enforce_session_revocation") as ket_qua:
            async with _worker_thu_hai(test_redis_client, ack=False) as nhan:
                res = await _post_with_cookies(
                    client, LOGOUT_URL, access_token=h["access_a"], refresh_token=h["refresh_a"]
                )

    assert res.status_code == 204, res.text
    assert len(nhan) == 1, f"tiền đề: worker thứ hai phải NHẬN lệnh: {nhan}"
    assert ket_qua == [False], f"ngắt chưa xác nhận mà bị báo là xong: {ket_qua}"
    assert any(
        "socket disconnect NOT confirmed" in m for m in _logs(caplog, "app.socket_manager")
    ), _logs(caplog, "app.socket_manager")


@pytest.mark.asyncio
async def test_f108s_unacked_revoke_all_unconfirmed_http_unchanged(
    test_server, client, regular_user_in_db, test_redis_client, fresh_breaker, caplog
):
    """Đổi mật khẩu khi một worker NHẬN lệnh mà không ACK ⇒ vẫn 204 (thu hồi toàn
    bộ đã commit); việc ngắt toàn user được ghi là CHƯA xác nhận."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    try:
        async with _sio() as a_1:
            await _noi(a_1, test_server, h["access_a"])
            caplog.clear()

            with caplog.at_level(logging.WARNING, logger="app"), \
                    _spy_ket_qua("_enforce_user_revocation") as ket_qua:
                async with _worker_thu_hai(test_redis_client, ack=False) as nhan:
                    res = await _doi_mat_khau(client, h["access_a"], user["password"])

        assert res.status_code == 204, res.text
        assert len(nhan) == 1, f"tiền đề: worker thứ hai phải NHẬN lệnh: {nhan}"
        assert ket_qua == [False], f"ngắt chưa xác nhận mà bị báo là xong: {ket_qua}"
        assert any(
            "Revoke-all: socket disconnect NOT confirmed" in m
            for m in _logs(caplog, "app.socket_manager")
        ), _logs(caplog, "app.socket_manager")
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# -----------------------------------------------------------------------------
# F62 (S24 sau deploy, 10-10): đăng xuất khi ACCESS TOKEN ĐÃ HẾT HẠN nhưng phiên
# refresh còn sống. Cookie `access_token` sống bằng refresh (max_age = refresh_ttl)
# nên trình duyệt VẪN gửi token hết hạn cùng cookie refresh. Đo trên prod: logout
# 401, phiên không bị thu hồi, lượt tải sau làm mới được ⇒ người dùng tưởng đã
# thoát. Hợp đồng: token hết hạn CHỈ được chấp nhận khi đúng chữ ký, đúng loại
# `access`, và cookie refresh có chữ ký hợp lệ trỏ ĐÚNG phiên mà token ấy cưỡi
# (`jti` cookie == `r_jti` token) — quyền sở hữu vẫn do
# `get_by_refresh_jti_and_user` quyết. Mỗi ca phá MỘT bất biến.
#
# Mở rộng 15-12-2026 (UR1-1, owner chốt kể cả (d)): access token KHÔNG chứng minh
# được phiên (thiếu / không giải mã được / thiếu trường, sai loại / hết hạn mà
# cookie trỏ phiên KHÁC) thì không còn là 401 ngay: xét RIÊNG cookie refresh, ứng
# viên DUY NHẤT là phiên của chính cookie. Ba ca F62 cũ đổi theo (ghi ở từng ca):
# "hết hạn + cookie phiên khác", "sai chữ ký", "token loại refresh ở chỗ access".
# Điều chúng canh vẫn giữ: token không chứng minh được thì phiên nó trỏ CÒN SỐNG.
# -----------------------------------------------------------------------------


def _resign(token: str, *, exp_offset: int = -60, key: str | None = None, **overrides) -> str:
    """Ký lại ĐÚNG claims của ``token`` (chữ ký khoá thật trừ khi ``key``), chỉ đổi ``exp`` và các trường ``overrides``."""
    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"verify_exp": False},
    )
    payload["exp"] = int(datetime.now(timezone.utc).timestamp()) + exp_offset
    payload.update(overrides)
    return jwt.encode(payload, key or settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


async def _refresh_with(client, refresh_token: str):
    return await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_token)


def _issued_token_names(res) -> list:
    """Tên cookie token được phát mới — CHỈ tên: assertion đỏ in giá trị so sánh ra log (CI của kho public)."""
    return [raw.partition("=")[0].strip() for raw in _issued_token_cookies(res)]


@pytest.mark.asyncio
async def test_f62_logout_fresh_token_revokes_and_blocks_refresh(client, regular_user_in_db):
    """Đối chứng: access còn hạn ⇒ 204, hàng thu hồi, cookie refresh không mở lại được phiên."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=access, refresh_token=refresh)

    assert res.status_code == 204, res.text
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, "phiên còn sống sau logout"
    again = await _refresh_with(client, refresh)
    assert again.status_code == 401, (again.status_code, again.text)
    assert _issued_token_names(again) == [], "refresh sau logout phát token mới"


@pytest.mark.asyncio
async def test_f62_logout_expired_access_same_session_revokes(client, regular_user_in_db):
    """F62: access HẾT HẠN (đúng chữ ký) + cookie refresh CÙNG phiên ⇒ 204, hàng thu hồi, cookie xoá, refresh 401."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)
    expired = _resign(access)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=expired, refresh_token=refresh)

    assert res.status_code == 204, f"logout với access hết hạn trả {res.status_code}: {res.text!r}"
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, "logout không xoá đủ cookie token"
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, "phiên còn sống sau logout (F62)"
    again = await _refresh_with(client, refresh)
    assert again.status_code == 401, (
        f"phiên mở lại được bằng cookie refresh sau logout: {again.status_code} {again.text!r}"
    )
    assert _issued_token_names(again) == [], "refresh sau logout phát token mới (F62)"


@pytest.mark.asyncio
async def test_f62_expired_access_without_refresh_cookie_401(client, regular_user_in_db):
    """Access hết hạn, KHÔNG có cookie refresh ⇒ 401, không thu hồi gì (token hết hạn một mình không đủ)."""
    access, _refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=_resign(access))

    assert res.status_code == 401, (res.status_code, res.text)
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "thu hồi phiên chỉ bằng access token hết hạn"


@pytest.mark.asyncio
async def test_f62_expired_access_with_other_session_cookie_ends_only_the_cookie_session(
    client, regular_user_in_db
):
    """(d) Access hết hạn của phiên S1 + cookie refresh của phiên S2 (cùng user) ⇒ 204, CHỈ S2 bị đóng, S1 CÒN sống.

    Thay ca cũ ``test_f62_expired_access_with_other_session_cookie_401`` (401, không phiên nào bị đóng) — owner chốt
    15-12-2026 áp luật cookie cho cả (d). Token hết hạn không chứng minh được S1 (cookie không trỏ S1), nên ``r_jti``
    của nó KHÔNG BAO GIỜ là ứng viên; với token CÒN hạn thì logout đóng cả hai (ca ``..._ends_both_sessions_...``)."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_1, _r1, jti_1 = await _login_as(client, user, ua=UA_DESKTOP)
    _a2, refresh_2, jti_2 = await _login_as(client, user, ua=UA_MOBILE)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=_resign(access_1), refresh_token=refresh_2)

    row_1, row_2 = await _row_by_jti(jti_1), await _row_by_jti(jti_2)
    assert (res.status_code, row_1.revoked_at is None, row_2.revoked_at is None) == (204, True, False), (
        "(status, S1 còn sống, S2 còn sống) — chỉ phiên của cookie được đóng"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("exp_offset", [-60, 600], ids=["het_han", "con_han"])
async def test_f62_wrong_signature_access_never_names_its_session(exp_offset, client, regular_user_in_db):
    """Access của S1 ký bằng KHOÁ KHÁC (hết hạn / còn hạn) + cookie refresh của S2 (cùng user) ⇒ S1 CÒN sống.

    Thay ca cũ ``test_f62_expired_access_wrong_signature_401`` (cookie CÙNG phiên ⇒ 401): từ 15-12-2026 cookie hợp lệ
    tự đóng được phiên của nó, nên ca cũ không còn đo được chữ ký. Ở đây cookie trỏ phiên KHÁC: token sai chữ ký mà
    được nhận thì ``r_jti`` (S1) thành ứng viên và S1 bị đóng. Đúng luật: 204, chỉ S2 bị đóng."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_1, _r1, jti_1 = await _login_as(client, user, ua=UA_DESKTOP)
    _a2, refresh_2, jti_2 = await _login_as(client, user, ua=UA_MOBILE)
    forged = _resign(access_1, exp_offset=exp_offset, key=settings.JWT_SECRET_KEY + "-wrong-key")

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=forged, refresh_token=refresh_2)

    row_1, row_2 = await _row_by_jti(jti_1), await _row_by_jti(jti_2)
    assert (res.status_code, row_1.revoked_at is None, row_2.revoked_at is None) == (204, True, False), (
        "(status, S1 còn sống, S2 còn sống) — token sai chữ ký không được đóng phiên nó trỏ"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("exp_offset", [-60, 600], ids=["het_han", "con_han"])
async def test_f62_refresh_type_token_as_access_never_names_its_session(exp_offset, client, regular_user_in_db):
    """Token đúng chữ ký của S1 nhưng ``type=refresh`` đặt vào chỗ access (hết hạn / còn hạn) + cookie của S2 ⇒ S1 CÒN sống.

    Thay ca cũ ``test_f62_expired_refresh_type_token_as_access_401`` (cookie CÙNG phiên ⇒ 401) — cùng lý do với ca sai
    chữ ký ngay trên: (c) sai loại ⇒ chỉ phiên của cookie được đóng (204), ``r_jti`` của token không là ứng viên."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    access_1, _r1, jti_1 = await _login_as(client, user, ua=UA_DESKTOP)
    _a2, refresh_2, jti_2 = await _login_as(client, user, ua=UA_MOBILE)

    res = await _post_with_cookies(
        client,
        LOGOUT_URL,
        access_token=_resign(access_1, exp_offset=exp_offset, type="refresh"),
        refresh_token=refresh_2,
    )

    row_1, row_2 = await _row_by_jti(jti_1), await _row_by_jti(jti_2)
    assert (res.status_code, row_1.revoked_at is None, row_2.revoked_at is None) == (204, True, False), (
        "(status, S1 còn sống, S2 còn sống) — token sai loại không được đóng phiên nó trỏ"
    )


@pytest.mark.asyncio
async def test_f62_decode_expired_token_only_accepts_expired(client, regular_user_in_db):
    """``decode_expired_token`` chỉ nhận token ĐÃ hết hạn (đúng chữ ký): token còn hạn ⇒ None — bên gọi phải dùng ``decode_token``."""
    access, _refresh, _jti = await _login_as(client, regular_user_in_db)
    # So trên bool/jti, không đưa ``access`` vào biểu thức assert — pytest in đối số khi đỏ.
    accepted_fresh = security.decode_expired_token(access) is not None
    expected_jti = jwt.decode(access, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])["jti"]
    payload = security.decode_expired_token(_resign(access))

    assert not accepted_fresh, "nhận token còn hạn ở nhánh hết hạn"
    assert payload is not None and payload["jti"] == expected_jti, "token hết hạn đúng chữ ký phải trả đúng payload"


# F64: access hết hạn ĐÚNG phiên + cookie refresh mang ĐÚNG jti của phiên ấy, nhưng
# cookie hỏng đúng MỘT thuộc tính — chữ ký, hạn, hoặc loại. ``jti`` khớp ``r_jti``
# không đủ: cookie phải là refresh token hợp lệ thì mới chứng minh được phiên.


@pytest.mark.asyncio
async def test_f62_expired_access_refresh_cookie_wrong_signature_401(client, regular_user_in_db):
    """Cookie refresh đúng jti, CÒN hạn, đúng loại nhưng ký bằng KHOÁ KHÁC ⇒ 401, phiên còn sống."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)
    forged_refresh = _resign(refresh, exp_offset=3600, key=settings.JWT_SECRET_KEY + "-wrong-key")

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=_resign(access), refresh_token=forged_refresh)

    assert res.status_code == 401, (res.status_code, res.text)
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "thu hồi phiên bằng cookie refresh sai chữ ký"


@pytest.mark.asyncio
async def test_f62_expired_access_expired_refresh_cookie_401(client, regular_user_in_db):
    """Cookie refresh đúng jti, đúng chữ ký, đúng loại nhưng ĐÃ HẾT HẠN ⇒ 401, phiên còn sống."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(
        client, LOGOUT_URL, access_token=_resign(access), refresh_token=_resign(refresh, exp_offset=-60)
    )

    assert res.status_code == 401, (res.status_code, res.text)
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "thu hồi phiên bằng cookie refresh đã hết hạn"


@pytest.mark.asyncio
async def test_f62_expired_access_refresh_cookie_wrong_type_401(client, regular_user_in_db):
    """Cookie refresh đúng jti, đúng chữ ký, CÒN hạn nhưng ``type=access`` ⇒ 401, phiên còn sống."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)
    wrong_type = _resign(refresh, exp_offset=3600, type="access")

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=_resign(access), refresh_token=wrong_type)

    assert res.status_code == 401, (res.status_code, res.text)
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "thu hồi phiên bằng cookie sai loại"


# -----------------------------------------------------------------------------
# UR1-1 (ultrareview việc 1, owner chốt 15-12-2026): access token không chứng minh
# được gì ⇒ xét RIÊNG cookie refresh — chữ ký đúng, CÒN hạn, `type=refresh`, có
# `sub` + `jti`; người theo `sub`; ứng viên DUY NHẤT là `jti` của cookie, sở hữu
# qua `get_by_refresh_jti_and_user`. Sự cố gốc: trình duyệt mất cookie
# `access_token` (bị dọn / cookie 15 phút cũ) mà còn `refresh_token` ⇒ đăng xuất
# 401 ⇒ giao diện về /login trần, phiên máy chủ vẫn sống, máy dùng chung mở lại
# được bằng `/auth/refresh`. Mỗi ca phá MỘT bất biến; bản phá riêng ghi ở tệp dự
# đoán `DU-DOAN-BIEN-THE-VIEC-1-SUA-THEO-ULTRAREVIEW-2026-12-15.md`.
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_logout_without_access_token_ends_the_refresh_cookie_session(client, regular_user_in_db):
    """(a) KHÔNG có access token, cookie refresh sống ⇒ 204, hàng có `revoked_at`, phản hồi xoá cả hai cookie;
    `POST /auth/refresh` bằng chính cookie ấy sau đó ⇒ 401, không phát token."""
    _access, refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(client, LOGOUT_URL, refresh_token=refresh)

    assert res.status_code == 204, _status_and_code(res)
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, "logout không xoá đủ cookie token"
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, "204 mà phiên của cookie còn sống"
    again = await _refresh_with(client, refresh)
    assert (again.status_code, _issued_token_names(again)) == (401, []), (
        "cookie refresh cũ mở lại được phiên sau đăng xuất"
    )


@pytest.mark.asyncio
async def test_logout_with_undecodable_access_token_ends_the_refresh_cookie_session(client, regular_user_in_db):
    """(b) access token RÁC (không giải mã được) + cookie refresh sống ⇒ 204, phiên của cookie bị đóng."""
    _access, refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token="khong-phai-jwt", refresh_token=refresh)

    row = await _row_by_jti(jti)
    assert (res.status_code, row.revoked_at is not None) == (204, True), (
        "(status, phiên của cookie đã đóng) — token hỏng không được chặn đường cookie"
    )


@pytest.mark.asyncio
async def test_logout_without_access_token_expired_refresh_cookie_401_writes_nothing(
    client, regular_user_in_db, test_redis_client
):
    """Cookie refresh đúng chữ ký, đúng loại, đúng jti của phiên SỐNG nhưng JWT ĐÃ HẾT HẠN; không access token ⇒ 401,
    không ghi gì: hàng còn sống, khoá `session:` còn, không `blacklist:`."""
    user = regular_user_in_db
    _access, refresh, jti = await _login_as(client, user)

    res = await _post_with_cookies(client, LOGOUT_URL, refresh_token=_resign(refresh, exp_offset=-60))

    row = await _row_by_jti(jti)
    da_ghi = (
        row.revoked_at is not None,
        await test_redis_client.get(f"session:{jti}") != str(user["id"]),
        bool(await test_redis_client.exists(f"blacklist:{jti}")),
    )
    assert (res.status_code, da_ghi) == (401, (False, False, False)), (
        "(status, (hàng bị đóng, khoá session: mất, có blacklist:)) — cookie hết hạn không chứng minh được gì"
    )


@pytest.mark.asyncio
async def test_logout_without_access_token_refresh_cookie_of_type_access_401(client, regular_user_in_db):
    """Cookie mang ĐÚNG claims của refresh token, đúng chữ ký, CÒN hạn nhưng `type=access`; không access token ⇒ 401,
    phiên còn sống."""
    _access, refresh, jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(
        client, LOGOUT_URL, refresh_token=_resign(refresh, exp_offset=3600, type="access")
    )

    row = await _row_by_jti(jti)
    assert (res.status_code, row.revoked_at is None) == (401, True), (
        "(status, phiên còn sống) — cookie sai loại không được đóng phiên"
    )


@pytest.mark.asyncio
async def test_logout_cookie_naming_another_users_session_leaves_it_alive(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """Cookie refresh ký đúng khoá, `sub` = A nhưng `jti` = phiên SỐNG của B; không access token ⇒ 401 hoặc 204,
    nhưng phiên của B KHÔNG bị đụng: hàng sống, khoá `session:` còn, không `blacklist:`."""
    a, b = regular_user_in_db, admin_user_in_db
    _access_b, _refresh_b, jti_b = await _login_as(client, b, ua=UA_FIREFOX_LINUX)
    gia = jwt.encode(
        {
            "sub": a["username"],
            "jti": jti_b,
            "type": "refresh",
            "exp": int(datetime.now(timezone.utc).timestamp()) + 3600,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    res = await _post_with_cookies(client, LOGOUT_URL, refresh_token=gia)

    row_b = await _row_by_jti(jti_b)
    phien_b = (
        row_b.revoked_at is None,
        await test_redis_client.get(f"session:{jti_b}") == str(b["id"]),
        bool(await test_redis_client.exists(f"blacklist:{jti_b}")),
    )
    assert (res.status_code in (204, 401), phien_b) == (True, (True, True, False)), (
        f"(status hợp lệ, (hàng B sống, khoá session: B còn, có blacklist: B)) — status {res.status_code}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("read", sorted(_LOGOUT_DB_READS))
async def test_logout_db_read_failure_without_access_token_is_not_204_and_writes_nothing(
    read, client, regular_user_in_db, test_redis_client
):
    """Không access token, cookie refresh sống, `get_logout_target` không đọc được CSDL (tra user / tra hàng phiên) ⇒
    ĐÚNG đường `SessionRevocationError`: 500, xoá cả hai cookie, KHÔNG ghi Redis, hàng còn sống. Nhánh lỗi không được
    đòi access token."""
    user = regular_user_in_db
    _access, refresh, jti = await _login_as(client, user)
    hits: list = []

    async def _db_read_fails(*args, **kwargs):
        hits.append(read)
        raise OperationalError("SELECT", {}, Exception("tiêm lỗi: CSDL không đọc được"))

    with patch(_LOGOUT_DB_READS[read], new=_db_read_fails):
        res = await _post_with_cookies(client, LOGOUT_URL, refresh_token=refresh)

    assert _status_and_code(res) == (500, "SESSION_REVOCATION_ERROR"), (
        f"logout báo {res.status_code} khi chưa đọc được CSDL"
    )
    assert hits, "tiền đề: lỗi phải được tiêm tới đúng lượt đọc CSDL của dependency"
    assert _deleted_auth_cookies(res) == _AUTH_COOKIES_CLEARED, "phản hồi lỗi không xoá đủ cookie token"
    assert not await test_redis_client.exists(f"blacklist:{jti}"), "đã blacklist refresh jti khi chưa đọc được CSDL"
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), "đã xoá khoá session: khi chưa đọc được CSDL"
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is None, "hàng phiên bị thu hồi dù CSDL không đọc được"


# -----------------------------------------------------------------------------
# Codex R1 (rà ba commit cuối PR #798, owner chốt 16-12-2026): MỘT hàm kiểm claim
# chung `deps.parse_access_claims` — chỉ công nhận `type == "access"` GHI RÕ (thiếu
# `type` ⇒ không chứng minh), `sub` / `jti` / `r_jti` là CHUỖI KHÁC RỖNG, `exp` là
# `int` không phải `bool`. Đường đăng xuất dùng nó ở CẢ hai nhánh giải mã (còn hạn
# và F62 hết hạn). Lỗi cũ: `payload.get("type", "access")` coi token thiếu loại là
# access, và `r_jti` khác rỗng mà không phải chuỗi vẫn thành ứng viên (Codex
# deps.py:565-575, 644-645) — trái luật UR1-1 trường hợp (c).
#
# Lưu ý đo [SUY — PyJWT 2.15]: `jwt.decode` tự từ chối `sub` / `jti` KHÔNG phải
# chuỗi, nên ở tầng HTTP hai claim ấy không tới được hàm chung; bảng ca thuần dưới
# đây là guard của chúng. `r_jti`, `type`, `exp` thì PyJWT không kiểm kiểu.
#
# R4 (Codex): token không chứng minh được thì KHÔNG có `blacklist:{jti}` của nó;
# đối chứng dương: `test_logout_proving_access_token_is_blacklisted`.
# Mỗi ca phá MỘT bất biến; bản phá: tệp dự đoán
# `DU-DOAN-BIEN-THE-SUA-THEO-CODEX-BA-COMMIT-CUOI-2026-12-16.md`.
# -----------------------------------------------------------------------------

_BO = object()  # giá trị đặc biệt: BỎ HẲN claim khỏi payload

#: Payload access token ĐÚNG khuôn `create_access_token` (giá trị giả).
_CLAIMS_DUNG = {
    "sub": "nguoi_gia",
    "role": "user",
    "exp": 2_000_000_000,
    "jti": "access-jti-gia",
    "type": "access",
    "r_jti": "refresh-jti-gia",
}


def _claims_doi(**doi) -> dict:
    """``_CLAIMS_DUNG`` đổi ĐÚNG các claim trong ``doi`` (``_BO`` = bỏ hẳn claim)."""
    payload = dict(_CLAIMS_DUNG)
    for khoa, gia_tri in doi.items():
        if gia_tri is _BO:
            payload.pop(khoa, None)
        else:
            payload[khoa] = gia_tri
    return payload


_PAYLOAD_KHONG_CHUNG_MINH = {
    "thieu_type": _claims_doi(type=_BO),
    "type_refresh": _claims_doi(type="refresh"),
    "type_mfa": _claims_doi(type="mfa"),
    "type_rong": _claims_doi(type=""),
    "sub_so": _claims_doi(sub=123),
    "sub_danh_sach": _claims_doi(sub=["nguoi_gia"]),
    "sub_rong": _claims_doi(sub=""),
    "sub_thieu": _claims_doi(sub=_BO),
    "jti_so": _claims_doi(jti=123),
    "jti_danh_sach": _claims_doi(jti=["access-jti-gia"]),
    "jti_rong": _claims_doi(jti=""),
    "jti_thieu": _claims_doi(jti=_BO),
    "rjti_so": _claims_doi(r_jti=123),
    "rjti_danh_sach": _claims_doi(r_jti=["refresh-jti-gia"]),
    "rjti_rong": _claims_doi(r_jti=""),
    "rjti_thieu": _claims_doi(r_jti=_BO),
    "exp_true": _claims_doi(exp=True),
    "exp_false": _claims_doi(exp=False),
    "exp_chuoi_so": _claims_doi(exp="2000000000"),
    "exp_thieu": _claims_doi(exp=_BO),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("dang", sorted(_PAYLOAD_KHONG_CHUNG_MINH))
async def test_parse_access_claims_refuses_what_proves_nothing(dang):
    """Bảng ca THUẦN: payload lệch ĐÚNG MỘT điều khỏi khuôn access token ⇒ ``parse_access_claims`` trả ``None``."""
    assert deps.parse_access_claims(_PAYLOAD_KHONG_CHUNG_MINH[dang]) is None, (
        f"{dang}: payload không chứng minh được gì mà vẫn được công nhận là access token"
    )


@pytest.mark.asyncio
async def test_parse_access_claims_accepts_a_well_formed_access_token():
    """Đối chứng dương: payload đúng khuôn ⇒ ĐÚNG bộ ``AccessClaims(username, access_jti, refresh_jti, access_exp)``."""
    ket_qua = deps.parse_access_claims(_claims_doi())

    assert (type(ket_qua), tuple(ket_qua or ())) == (
        deps.AccessClaims,
        ("nguoi_gia", "access-jti-gia", "refresh-jti-gia", 2_000_000_000),
    )


def _ky_claims(token: str, *, exp_offset: int = 600, **doi) -> str:
    """Ký lại claims của ``token`` bằng KHOÁ THẬT của môi trường test: ``exp`` = bây giờ + ``exp_offset``, rồi đổi
    ĐÚNG các claim trong ``doi`` (``_BO`` = bỏ hẳn claim; ``exp=…`` trong ``doi`` đè ``exp_offset``)."""
    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"verify_exp": False},
    )
    payload["exp"] = int(datetime.now(timezone.utc).timestamp()) + exp_offset
    for khoa, gia_tri in doi.items():
        if gia_tri is _BO:
            payload.pop(khoa, None)
        else:
            payload[khoa] = gia_tri
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


#: Access token CÒN hạn, chữ ký đúng, lệch ĐÚNG MỘT claim ⇒ không chứng minh được. Hàm nhận ``r_jti`` THẬT mà token
#: gốc trỏ (để dạng "không phải chuỗi" mang đúng giá trị ấy trong một danh sách — truthy, trông như trỏ phiên ấy).
_TOKEN_KHONG_CHUNG_MINH = {
    "thieu_type": lambda r_jti: {"type": _BO},
    "rjti_khong_chuoi": lambda r_jti: {"r_jti": [r_jti]},
    "rjti_rong": lambda r_jti: {"r_jti": ""},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("dang", sorted(_TOKEN_KHONG_CHUNG_MINH))
async def test_logout_unproving_access_token_ends_only_the_cookie_session(dang, client, regular_user_in_db):
    """Cookie refresh hợp lệ của phiên A + access token CÒN hạn của phiên B SỐNG (cùng người) lệch đúng một claim ⇒
    204, CHỈ phiên A bị đóng, phiên B CÒN sống (luật UR1-1 trường hợp (c): xét riêng cookie).

    Trước bản sửa: ``thieu_type`` được coi là access ⇒ ``r_jti`` (B) thành ứng viên ⇒ B bị đóng theo;
    ``rjti_khong_chuoi`` thành ứng viên ⇒ lượt tra CSDL nhận một danh sách thay cho chuỗi [SUY: trình điều khiển
    từ chối] ⇒ nhánh lỗi CSDL ⇒ 500 và A CÒN sống. ``rjti_rong``: ca giữ luật cũ (chuỗi rỗng không trỏ hàng nào nên
    ở tầng HTTP chỉ thấy được qua blacklist — ca R4)."""
    _kiem_ua_phan_loai_dong()
    user = regular_user_in_db
    _a1, refresh_a, jti_a = await _login_as(client, user, ua=UA_DESKTOP)
    access_b, _r2, jti_b = await _login_as(client, user, ua=UA_MOBILE)
    token = _ky_claims(access_b, **_TOKEN_KHONG_CHUNG_MINH[dang](jti_b))

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=token, refresh_token=refresh_a)

    row_a, row_b = await _row_by_jti(jti_a), await _row_by_jti(jti_b)
    assert (res.status_code, row_a.revoked_at is not None, row_b.revoked_at is None) == (204, True, True), (
        f"{dang}: (status, phiên A của cookie đã đóng, phiên B token trỏ còn sống) — token không chứng minh được"
    )


#: Access token HẾT hạn (chữ ký đúng ⇒ nhánh F62) lệch claim. ``sub`` đổi sang NGƯỜI KHÁC có thật trong CSDL: ở
#: F62, ``r_jti`` buộc phải bằng ``jti`` của cookie nên token không thể trỏ phiên khác — thứ duy nhất token sai
#: được nhận làm đổi là NGƯỜI được tra (người khác ⇒ không hàng nào của họ mang ``jti`` ấy ⇒ phiên của cookie sống).
_TOKEN_HET_HAN_KHONG_CHUNG_MINH = {
    "exp_bool": {"exp": True},
    "thieu_type": {"type": _BO},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("dang", sorted(_TOKEN_HET_HAN_KHONG_CHUNG_MINH))
async def test_logout_expired_unproving_token_ends_the_cookie_session(
    dang, client, regular_user_in_db, admin_user_in_db
):
    """F62 + claim sai: access token HẾT hạn của phiên A (``r_jti`` = ``jti`` cookie, ``sub`` = người KHÁC) lệch
    đúng một claim + cookie refresh hợp lệ của A ⇒ 204 và phiên A BỊ ĐÓNG (đi đường cookie, người theo cookie).

    Nhánh hết hạn mà bỏ qua hàm chung (kiểm lỏng cũ: ``exp`` kiểu ``bool`` lọt ``isinstance(int)``, thiếu ``type``
    mặc định là access) ⇒ token "chứng minh" được ⇒ tra phiên của NGƯỜI KHÁC ⇒ không hàng nào ⇒ 204 mà A CÒN sống."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)
    token = _ky_claims(
        access, exp_offset=-60, sub=admin_user_in_db["username"], **_TOKEN_HET_HAN_KHONG_CHUNG_MINH[dang]
    )
    di_nhanh_f62 = security.decode_expired_token(token) is not None
    assert di_nhanh_f62, "tiền đề: token phải đi nhánh F62 (chữ ký đúng, CHỈ hết hạn)"

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=token, refresh_token=refresh)

    row = await _row_by_jti(jti)
    assert (res.status_code, row.revoked_at is not None) == (204, True), (
        f"{dang}: (status, phiên của cookie đã đóng) — token hết hạn lệch claim không được quyết đăng xuất"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("dang", ["rjti_rong", "thieu_type"])
async def test_logout_unproving_access_token_is_not_blacklisted(
    dang, client, regular_user_in_db, test_redis_client
):
    """R4 — access token CÒN hạn, chữ ký đúng, không chứng minh được (``dang``) + cookie refresh hợp lệ cùng phiên ⇒
    204 và KHÔNG có ``blacklist:{jti}`` của token ấy (nó không thuộc phiên nào đã chứng minh)."""
    access, refresh, jti = await _login_as(client, regular_user_in_db)
    token = _ky_claims(access, **_TOKEN_KHONG_CHUNG_MINH[dang](jti))
    token_jti = _access_jti(token)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=token, refresh_token=refresh)

    assert res.status_code == 204, f"tiền đề: đăng xuất bằng cookie phải 204, nhận {res.status_code}"
    assert not await test_redis_client.exists(f"blacklist:{token_jti}"), (
        f"{dang}: token không chứng minh được mà bị blacklist"
    )


@pytest.mark.asyncio
async def test_logout_proving_access_token_is_blacklisted(client, regular_user_in_db, test_redis_client):
    """Đối chứng dương của R4: access token CHỨNG MINH được + cookie cùng phiên ⇒ 204 và ``blacklist:{jti}`` của nó
    = ``revoked`` — phép đo của R4 thấy được khoá khi khoá có thật."""
    access, refresh, _jti = await _login_as(client, regular_user_in_db)

    res = await _post_with_cookies(client, LOGOUT_URL, access_token=access, refresh_token=refresh)

    assert res.status_code == 204, f"tiền đề: đăng xuất phải 204, nhận {res.status_code}"
    assert await test_redis_client.get(f"blacklist:{_access_jti(access)}") == "revoked", (
        "token chứng minh được mà không bị blacklist"
    )


# -----------------------------------------------------------------------------
# POST /api/sessions/revoke-all — phiên GIỮ LẠI lấy từ TOKEN, không từ body.
#
# Lỗi cũ: router giữ phiên mà body `current_session_id` nêu. Client gửi id một
# phiên KHÁC của chính mình ⇒ phiên ấy được giữ, phiên đang dùng bị thu hồi.
# (Truy vấn thu hồi vẫn lọc theo user_id: chưa có bằng chứng thu hồi chéo tài
# khoản — các ca 2a/2b canh điều đó.)
#
# Hợp đồng mới: phiên giữ lại = `deps.get_current_session` — hàng SỐNG của CHÍNH
# người dùng mang `r_jti` của access token đã xác thực. Body được nhận (FE cũ vẫn
# gửi) nhưng không quyết định gì. Không xác định được phiên ⇒ thu hồi MỌI phiên.
#
# Mỗi ca canh MỘT bất biến; khẳng định nằm ngay trong thân ca (bộ chấm đột biến
# đòi khung traceback cuối là thân ca). Không `pytest.raises`, không parametrize.
# Tên ca ≤ 72 ký tự: tiêu đề khối lỗi của pytest (80 cột) mới còn ≥ 3 dấu `_`
# mỗi bên — bộ chấm đột biến tìm khối lỗi theo đúng mẫu đó.
# -----------------------------------------------------------------------------

REVOKE_ALL_URL = "/api/sessions/revoke-all"
_KHONG_BODY = object()


async def _revoke_all(client, access_token: str, body=_KHONG_BODY):
    """POST revoke-all chỉ mang cookie ``access_token`` (như FE), body JSON tuỳ chọn.

    ``_KHONG_BODY`` = không gửi body nào (không byte, không Content-Type JSON).
    """
    client.cookies.clear()
    try:
        kwargs = {} if body is _KHONG_BODY else {"json": body}
        return await client.post(
            REVOKE_ALL_URL, headers={"Cookie": f"access_token={access_token}"}, **kwargs
        )
    finally:
        client.cookies.clear()


async def _hai_phien_song(client, user: dict) -> dict:
    """Hai phiên SỐNG của cùng người dùng: A (desktop) và B (mobile).

    Khác dấu vân tay thiết bị — nếu không, lượt đăng nhập B thu hồi A ngay (xem
    chú thích ở `UA_DESKTOP`).
    """
    _kiem_ua_phan_loai_dong()
    access_a, refresh_a, jti_a = await _login_as(client, user, ua=UA_DESKTOP)
    access_b, _, jti_b = await _login_as(client, user, ua=UA_MOBILE)
    assert await _live_session_jtis(user["id"]) == sorted([jti_a, jti_b]), (
        "tiền đề: hai phiên A và B phải cùng sống"
    )
    return {
        "access_a": access_a,
        "refresh_a": refresh_a,
        "jti_a": jti_a,
        "id_a": (await _row_by_jti(jti_a)).id,
        "access_b": access_b,
        "jti_b": jti_b,
        "id_b": (await _row_by_jti(jti_b)).id,
    }


async def _revoke_row_in_db_only(test_redis_client, user: dict, jti: str):
    """Hàng CSDL của ``jti`` bị THU HỒI; khoá `session:{jti}` còn nguyên (CSDL quyết)."""
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(revoked_at=datetime.now(timezone.utc))
        )
        await s.commit()
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "tiền đề: hàng phải đã bị thu hồi"
    )
    assert await test_redis_client.get(f"session:{jti}") == str(user["id"]), (
        "tiền đề: khoá session: còn nguyên"
    )
    return row


async def _get_current_session_for(user_id: int, refresh_jti: str):
    """Gọi THẲNG `deps.get_current_session` như FastAPI gọi sau `get_current_user`.

    `get_current_user` chỉ cho qua `r_jti` có hàng sống của chính người dùng, nên
    qua HTTP các nhánh "jti của người khác / hàng đã chết" của dependency không
    với tới được — chúng chỉ mở ra khi có request thu hồi khác COMMIT xen giữa.
    Gọi thẳng để canh từng điều kiện của vị từ.
    """
    async with AsyncSessionLocal() as s:
        return await deps.get_current_session(
            request=SimpleNamespace(state=SimpleNamespace(refresh_jti=refresh_jti)),
            current_user=SimpleNamespace(id=user_id),
            db=s,
        )


@pytest.mark.asyncio
async def test_revoke_all_keeps_token_session_not_body_session(client, regular_user_in_db):
    """Ca 1 — access token của phiên A, body nêu ID phiên B (của CHÍNH mình) ⇒
    còn sống ĐÚNG phiên A; B bị thu hồi.

    Bản cũ giữ phiên body nêu: B sống, phiên đang dùng A bị thu hồi.
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    res = await _revoke_all(client, p["access_a"], {"current_session_id": p["id_b"]})

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "phiên còn sống sau revoke-all phải ĐÚNG là phiên của access token (A), "
        f"không phải phiên body nêu (B, id={p['id_b']})"
    )


@pytest.mark.asyncio
async def test_revoke_all_with_other_users_session_id_leaves_that_user_untouched(
    client, regular_user_in_db, admin_user_in_db
):
    """Ca 2a — body nêu ID phiên của NGƯỜI KHÁC ⇒ mọi phiên của người ấy không đổi:
    hàng CSDL còn sống và access token của họ vẫn được nhận."""
    victim = admin_user_in_db
    victim_access, _, victim_jti = await _login_as(client, victim)
    victim_session_id = (await _row_by_jti(victim_jti)).id
    access, _, _ = await _login_as(client, regular_user_in_db)

    res = await _revoke_all(client, access, {"current_session_id": victim_session_id})

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(victim["id"]) == [victim_jti], (
        "revoke-all của một người dùng đã thu hồi phiên của người khác"
    )
    assert (await _check_access(client, victim_access)).status_code == 200, (
        "access token của người kia bị khước từ sau revoke-all của người dùng khác"
    )


@pytest.mark.asyncio
async def test_revoke_all_with_other_users_session_id_still_keeps_token_session(
    client, regular_user_in_db, admin_user_in_db
):
    """Ca 2b — body nêu ID phiên của NGƯỜI KHÁC ⇒ body bị bỏ qua: phiên A (của
    token) vẫn được giữ, phiên B của chính mình bị thu hồi.

    Bản cũ dùng ID lạ làm phiên giữ lại ⇒ không phiên nào của người gọi khớp ⇒
    cả phiên đang dùng cũng bị thu hồi.
    """
    _, _, victim_jti = await _login_as(client, admin_user_in_db)
    victim_session_id = (await _row_by_jti(victim_jti)).id
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    res = await _revoke_all(client, p["access_a"], {"current_session_id": victim_session_id})

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "body nêu phiên của người khác đã làm mất phiên của access token (A)"
    )


@pytest.mark.asyncio
async def test_revoke_all_without_body_keeps_token_session(client, regular_user_in_db):
    """Ca 3a — KHÔNG gửi body ⇒ 204, còn sống ĐÚNG phiên A (lấy từ token).

    Bản cũ bắt buộc body ⇒ 422 và không thu hồi gì.
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    res = await _revoke_all(client, p["access_a"])

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "revoke-all không body phải giữ ĐÚNG phiên của access token"
    )


@pytest.mark.asyncio
async def test_revoke_all_with_empty_body_keeps_token_session(client, regular_user_in_db):
    """Ca 3b — body rỗng ``{}`` ⇒ còn sống ĐÚNG phiên A (lấy từ token).

    Bản cũ hiểu "không nêu phiên" là "không giữ phiên nào" ⇒ thu hồi cả A.
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    res = await _revoke_all(client, p["access_a"], {})

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "revoke-all với body rỗng phải giữ ĐÚNG phiên của access token"
    )


@pytest.mark.asyncio
async def test_revoke_all_with_null_session_id_keeps_token_session(client, regular_user_in_db):
    """Ca 3c — ``{"current_session_id": null}`` ⇒ còn sống ĐÚNG phiên A (lấy từ token).

    Đây là đúng body FE gửi khi chưa biết phiên hiện tại (`sessions.ts`).
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    res = await _revoke_all(client, p["access_a"], {"current_session_id": None})

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "revoke-all với current_session_id=null phải giữ ĐÚNG phiên của access token"
    )


@pytest.mark.asyncio
async def test_revoke_all_by_revoked_session_is_401_and_revokes_nothing(
    client, regular_user_in_db, test_redis_client
):
    """Ca 4a — phiên A đã bị THU HỒI trong CSDL (khoá `session:` còn) ⇒
    `get_current_user` khước từ 401 trước khi vào endpoint; phiên B không bị đụng.

    Đo thật: ở tầng HTTP, "phiên hiện tại đã chết" không bao giờ tới được router.
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    await _revoke_row_in_db_only(test_redis_client, user, p["jti_a"])

    res = await _revoke_all(client, p["access_a"], {"current_session_id": p["id_a"]})

    assert res.status_code == 401, (res.status_code, res.text)
    row_b = await _row_by_jti(p["jti_b"])
    assert row_b is not None and row_b.revoked_at is None, (
        "access token của một phiên ĐÃ THU HỒI đã điều khiển được revoke-all"
    )


@pytest.mark.asyncio
async def test_revoke_all_by_expired_session_is_401_and_revokes_nothing(
    client, regular_user_in_db, test_redis_client
):
    """Ca 4b — phiên A đã HẾT HẠN trong CSDL (chưa thu hồi, khoá `session:` còn) ⇒
    401 trước khi vào endpoint; phiên B không bị đụng."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    await _expire_row_in_db_only(test_redis_client, user, p["jti_a"])

    res = await _revoke_all(client, p["access_a"], {"current_session_id": p["id_a"]})

    assert res.status_code == 401, (res.status_code, res.text)
    row_b = await _row_by_jti(p["jti_b"])
    assert row_b is not None and row_b.revoked_at is None, (
        "access token của một phiên ĐÃ HẾT HẠN đã điều khiển được revoke-all"
    )


@pytest.mark.asyncio
async def test_revoke_all_when_current_session_unresolved_is_401_revokes_nothing(
    client, app_instance, regular_user_in_db
):
    """Ca 4c — `get_current_user` đã cho qua nhưng `get_current_session` trả None
    (hàng bị thu hồi/hết hạn XEN GIỮA STEP 4b và lượt tra — dựng bằng override)
    ⇒ 401 và KHÔNG thu hồi phiên nào (review F27, owner 11-10): không biết phiên cần
    giữ thì không mở rộng thao tác phá huỷ; body KHÔNG được dùng làm phương án dự
    phòng, kể cả khi nó nêu đúng phiên của token."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)

    async def _khong_xac_dinh_duoc():
        return None

    app_instance.dependency_overrides[deps.get_current_session] = _khong_xac_dinh_duoc
    try:
        res = await _revoke_all(client, p["access_a"], {"current_session_id": p["id_a"]})
    finally:
        app_instance.dependency_overrides.pop(deps.get_current_session, None)

    assert res.status_code == 401, res.text
    assert sorted(await _live_session_jtis(user["id"])) == sorted([p["jti_a"], p["jti_b"]]), (
        "không xác định được phiên hiện tại mà vẫn thu hồi phiên"
    )


@pytest.mark.asyncio
async def test_current_session_dependency_ignores_other_users_session(
    client, regular_user_in_db, admin_user_in_db
):
    """Guard user_id — `get_current_session` với `r_jti` là phiên SỐNG của người
    KHÁC ⇒ None (không trả hàng của người kia)."""
    _, _, victim_jti = await _login_as(client, admin_user_in_db)
    user = regular_user_in_db
    _, _, own_jti = await _login_as(client, user)
    own = await _get_current_session_for(user["id"], own_jti)
    assert own is not None and own.refresh_jti == own_jti, (
        "đối chứng hỏng: jti sống của chính mình phải ra đúng hàng"
    )

    found = await _get_current_session_for(user["id"], victim_jti)

    assert found is None, (
        f"get_current_session trả phiên của người dùng khác (user_id={found.user_id})"
    )


@pytest.mark.asyncio
async def test_current_session_dependency_ignores_revoked_own_session(
    client, regular_user_in_db, test_redis_client
):
    """Guard "chưa thu hồi" — `r_jti` là phiên của chính mình nhưng ĐÃ THU HỒI ⇒ None."""
    user = regular_user_in_db
    _, _, jti = await _login_as(client, user)
    own = await _get_current_session_for(user["id"], jti)
    assert own is not None and own.refresh_jti == jti, (
        "đối chứng hỏng: jti sống của chính mình phải ra đúng hàng"
    )
    await _revoke_row_in_db_only(test_redis_client, user, jti)

    found = await _get_current_session_for(user["id"], jti)

    assert found is None, "get_current_session trả một phiên ĐÃ THU HỒI"


@pytest.mark.asyncio
async def test_current_session_dependency_ignores_expired_own_session(
    client, regular_user_in_db, test_redis_client
):
    """Guard "chưa hết hạn" — `r_jti` là phiên của chính mình nhưng ĐÃ HẾT HẠN ⇒ None."""
    user = regular_user_in_db
    _, _, jti = await _login_as(client, user)
    own = await _get_current_session_for(user["id"], jti)
    assert own is not None and own.refresh_jti == jti, (
        "đối chứng hỏng: jti sống của chính mình phải ra đúng hàng"
    )
    await _expire_row_in_db_only(test_redis_client, user, jti)

    found = await _get_current_session_for(user["id"], jti)

    assert found is None, "get_current_session trả một phiên ĐÃ HẾT HẠN"


@pytest.mark.asyncio
async def test_revoke_all_after_refresh_rotation_keeps_the_rotated_session(
    client, regular_user_in_db
):
    """Ca 5a — đăng nhập → /refresh (xoay jti trên CÙNG hàng A) → revoke-all bằng
    access token MỚI ⇒ còn sống đúng hàng A (mang jti mới); B bị thu hồi."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    rotated = await _post_with_cookies(client, REFRESH_URL, refresh_token=p["refresh_a"])
    assert rotated.status_code == 200, rotated.text
    access_moi = rotated.cookies.get("access_token")
    jti_moi = jwt.decode(
        rotated.cookies.get("refresh_token"),
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )["jti"]
    row_a = await _row_by_jti(jti_moi)
    assert access_moi and jti_moi != p["jti_a"] and row_a is not None and row_a.id == p["id_a"], (
        "tiền đề: /refresh phải xoay jti trên CHÍNH hàng A và phát access token mới"
    )

    res = await _revoke_all(client, access_moi)

    assert res.status_code == 204, res.text
    assert await _live_session_jtis(user["id"]) == [jti_moi], (
        "revoke-all bằng access token sau xoay phải giữ ĐÚNG hàng A (jti mới)"
    )


@pytest.mark.asyncio
async def test_revoke_all_by_pre_rotation_token_is_401_and_revokes_nothing(
    client, regular_user_in_db
):
    """Ca 5b — sau /refresh, access token CŨ (mang jti trước xoay) gọi revoke-all,
    body nêu đúng hàng A ⇒ 401; không phiên nào bị thu hồi. jti cũ không chọn
    được phiên nào để giữ hay để thu hồi."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    rotated = await _post_with_cookies(client, REFRESH_URL, refresh_token=p["refresh_a"])
    assert rotated.status_code == 200, rotated.text
    jti_moi = jwt.decode(
        rotated.cookies.get("refresh_token"),
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )["jti"]
    assert jti_moi != p["jti_a"], "tiền đề: /refresh phải xoay jti"

    res = await _revoke_all(client, p["access_a"], {"current_session_id": p["id_a"]})

    assert res.status_code == 401, (res.status_code, res.text)
    assert await _live_session_jtis(user["id"]) == sorted([jti_moi, p["jti_b"]]), (
        "access token CŨ (trước xoay) đã thu hồi được phiên"
    )


# -----------------------------------------------------------------------------
# Anh em của revoke-all: secure-account và MFA-enable (hợp đồng owner 12-10)
#
# Cả hai dùng CHUNG `deps.get_current_session` (r_jti của access token đã xác
# thực), không còn tự giải mã cookie refresh. Hành vi khi KHÔNG xác định được
# phiên là RIÊNG từng thao tác:
#   * secure-account: thu hồi TOÀN BỘ phiên (kể cả phiên này), trả
#     `relogin_required=true` — bảo mật tài khoản không được bỏ dở. Gói socket
#     việc 1 lượt 3 (owner 12-12-2026): phản hồi KHÔNG xoá cookie (phản hồi về
#     muộn sẽ xoá cookie của lần đăng nhập mới hơn ở tab khác); giao diện xoá
#     qua lối `force_login` có kiểm phiên.
#   * MFA-enable: 401 TRƯỚC mọi thay đổi CSDL/Redis — `enable_mfa` với
#     `current_session_id=None` bật MFA mà KHÔNG thu hồi phiên nào.
# -----------------------------------------------------------------------------

SECURE_ACCOUNT_URL = "/api/security/secure-account"
MFA_SETUP_URL = "/api/auth/mfa/setup"
MFA_ENABLE_URL = "/api/auth/mfa/enable"


async def _post_cookies_json(client, url: str, cookies: dict, body=None):
    """POST chỉ mang ĐÚNG các cookie truyền vào (như FE), body JSON tuỳ chọn."""
    client.cookies.clear()
    try:
        kwargs = {} if body is None else {"json": body}
        return await client.post(
            url,
            headers={"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())},
            **kwargs,
        )
    finally:
        client.cookies.clear()


async def _login_id_moi_nhat(user_id: int) -> int:
    """Một hàng `login_history` của chính người dùng (session CSDL mới)."""
    async with AsyncSessionLocal() as s:
        row = await s.execute(
            select(models.LoginHistory.id)
            .where(models.LoginHistory.user_id == user_id)
            .order_by(models.LoginHistory.id.desc())
            .limit(1)
        )
        login_id = row.scalar_one_or_none()
    assert login_id is not None, "tiền đề: người dùng phải có lịch sử đăng nhập"
    return login_id


async def _secure_account(client, cookies: dict, login_id: int):
    return await _post_cookies_json(
        client, f"{SECURE_ACCOUNT_URL}?login_id={login_id}", cookies
    )


@contextmanager
def _phien_khong_xac_dinh(app_instance):
    """`get_current_user` đã cho qua nhưng `get_current_session` trả None (hàng bị
    thu hồi/hết hạn XEN GIỮA STEP 4b và lượt tra — dựng bằng override)."""

    async def _khong_xac_dinh_duoc():
        return None

    app_instance.dependency_overrides[deps.get_current_session] = _khong_xac_dinh_duoc
    try:
        yield
    finally:
        app_instance.dependency_overrides.pop(deps.get_current_session, None)


def _cookie_bi_xoa(res, ten: str) -> bool:
    """Phản hồi có `Set-Cookie` xoá cookie ``ten`` (Max-Age=0 hoặc hết hạn quá khứ)."""
    for h in res.headers.get_list("set-cookie"):
        dau = h.split(";", 1)[0].strip()
        if dau.split("=", 1)[0] == ten and (
            "max-age=0" in h.lower() or "1970" in h
        ):
            return True
    return False


@pytest.mark.asyncio
async def test_secure_account_unresolved_session_revokes_every_session(
    client, app_instance, regular_user_in_db
):
    """Không xác định được phiên ⇒ thu hồi TOÀN BỘ, kể cả phiên của request."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    login_id = await _login_id_moi_nhat(user["id"])

    with _phien_khong_xac_dinh(app_instance):
        res = await _secure_account(client, {"access_token": p["access_a"]}, login_id)

    assert res.status_code == 200, res.text
    assert await _live_session_jtis(user["id"]) == [], (
        "secure-account không xác định được phiên mà vẫn để phiên sống"
    )


@pytest.mark.asyncio
async def test_secure_account_unresolved_session_forces_relogin(
    client, app_instance, regular_user_in_db
):
    """Không xác định được phiên ⇒ báo `relogin_required` (giao diện tự đưa về đăng nhập)."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    login_id = await _login_id_moi_nhat(user["id"])

    with _phien_khong_xac_dinh(app_instance):
        res = await _secure_account(client, {"access_token": p["access_a"]}, login_id)

    assert res.status_code == 200, res.text
    assert res.json().get("relogin_required") is True, (
        f"chưa buộc đăng nhập lại: {res.json()}"
    )


@pytest.mark.asyncio
async def test_secure_account_relogin_response_does_not_delete_auth_cookies(
    client, app_instance, regular_user_in_db
):
    """Gói socket việc 1 lượt 3 (owner 12-12-2026): phản hồi `relogin_required`
    KHÔNG có `Set-Cookie` xoá `access_token` / `refresh_token`.

    `Set-Cookie` được trình duyệt áp lúc phản hồi VỀ: phản hồi của phiên A về
    muộn, sau khi tab khác đã đăng nhập phiên B, sẽ xoá cookie của B. Phần "vẫn
    thu hồi MỌI phiên" ghi kèm làm tiền đề — để ca này không xanh nhờ một nhánh
    khác (vd không vào nhánh relogin); bất biến được canh là KHÔNG xoá cookie.
    """
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    login_id = await _login_id_moi_nhat(user["id"])

    with _phien_khong_xac_dinh(app_instance):
        res = await _secure_account(client, {"access_token": p["access_a"]}, login_id)

    assert res.status_code == 200, res.text
    assert res.json().get("relogin_required") is True, (
        f"tiền đề: phải vào nhánh relogin_required — {res.json()}"
    )
    assert await _live_session_jtis(user["id"]) == [], (
        "tiền đề: nhánh relogin_required vẫn phải thu hồi MỌI phiên"
    )
    xoa = {t: _cookie_bi_xoa(res, t) for t in ("access_token", "refresh_token")}
    assert not any(xoa.values()), (
        f"phản hồi relogin_required còn xoá cookie xác thực: {xoa}"
    )


@pytest.mark.asyncio
async def test_secure_account_keeps_token_session_without_refresh_cookie(
    client, regular_user_in_db
):
    """Chỉ mang cookie access (không cookie refresh) ⇒ giữ ĐÚNG phiên của token."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    login_id = await _login_id_moi_nhat(user["id"])

    res = await _secure_account(client, {"access_token": p["access_a"]}, login_id)

    assert res.status_code == 200, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "secure-account phải giữ phiên của access token, thu hồi phiên còn lại"
    )


@pytest.mark.asyncio
async def test_secure_account_ignores_refresh_cookie_of_other_session(
    client, regular_user_in_db
):
    """Cookie refresh nêu phiên B, access token của phiên A ⇒ giữ A, không giữ B."""
    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    _, refresh_b, jti_b = await _login_as(client, user, ua=UA_MOBILE)
    login_id = await _login_id_moi_nhat(user["id"])

    res = await _secure_account(
        client, {"access_token": p["access_a"], "refresh_token": refresh_b}, login_id
    )

    assert res.status_code == 200, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "secure-account giữ phiên do cookie refresh nêu thay vì phiên của token"
    )


async def _mfa_setup(client, access_token: str) -> str:
    res = await _post_cookies_json(client, MFA_SETUP_URL, {"access_token": access_token})
    assert res.status_code == 200, res.text
    return res.json()["secret"]


async def _mfa_trang_thai(user_id: int) -> bool:
    async with AsyncSessionLocal() as s:
        return bool((await s.get(models.User, user_id)).mfa_enabled)


@pytest.mark.asyncio
async def test_mfa_enable_unresolved_session_is_401_changes_nothing(
    client, app_instance, regular_user_in_db, test_redis_client
):
    """Không xác định được phiên ⇒ 401 và KHÔNG đổi gì: MFA vẫn tắt, khoá
    `mfa_setup:` còn, hai phiên vẫn sống."""
    import pyotp

    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    secret = await _mfa_setup(client, p["access_a"])
    ma = pyotp.TOTP(secret).now()

    with _phien_khong_xac_dinh(app_instance):
        res = await _post_cookies_json(
            client, MFA_ENABLE_URL, {"access_token": p["access_a"]}, {"code": ma}
        )

    con_khoa = await test_redis_client.get(f"mfa_setup:{user['id']}") is not None
    sau = {
        "status": res.status_code,
        "mfa_enabled": await _mfa_trang_thai(user["id"]),
        "mfa_setup_con": con_khoa,
        "phien_song": await _live_session_jtis(user["id"]),
    }
    assert sau == {
        "status": 401,
        "mfa_enabled": False,
        "mfa_setup_con": True,
        "phien_song": sorted([p["jti_a"], p["jti_b"]]),
    }, f"MFA-enable không xác định được phiên mà vẫn đổi trạng thái: {sau}"


@pytest.mark.asyncio
async def test_mfa_enable_keeps_token_session_not_refresh_cookie_one(
    client, regular_user_in_db, test_redis_client
):
    """Cookie refresh nêu phiên B, access token của phiên A ⇒ bật MFA, giữ A."""
    import pyotp

    user = regular_user_in_db
    p = await _hai_phien_song(client, user)
    _, refresh_b, _ = await _login_as(client, user, ua=UA_MOBILE)
    secret = await _mfa_setup(client, p["access_a"])

    res = await _post_cookies_json(
        client,
        MFA_ENABLE_URL,
        {"access_token": p["access_a"], "refresh_token": refresh_b},
        {"code": pyotp.TOTP(secret).now()},
    )

    assert res.status_code == 200, res.text
    assert await _live_session_jtis(user["id"]) == [p["jti_a"]], (
        "MFA-enable giữ phiên do cookie refresh nêu thay vì phiên của token"
    )


# -----------------------------------------------------------------------------
# F154 (owner 25-11, gói A): Quản trị ĐẶT mật khẩu cho người khác ⇒ mọi phiên cũ
# của người đích chết (CSDL + Redis), mọi socket bị server cắt — TRƯỚC commit qua
# CƠ CHẾ CHUNG `user_service.revoke_all_access_before_commit` (cũng là cơ chế khoá
# tài khoản / đổi vai / đổi đơn vị); người đích bị BẮT đổi mật khẩu ở lần đăng
# nhập kế (Q-A1); không thu hồi được (Redis / worker) ⇒ 503, KHÔNG đổi gì (Q-A9).
# Đổi vai / đổi đơn vị qua PUT cũng thu hồi + cắt (Q-A10). Mỗi ca canh MỘT bất
# biến, đo ở tầng nó sống: hàng CSDL bằng session riêng, token cũ gọi lại thật,
# socket đo ở `manager` phía server.
# -----------------------------------------------------------------------------

MAT_KHAU_ADMIN_DAT = "AdminDatLai!2026x"
PUT_USER_URL = "/api/admin/users/{}"


async def _admin_dat_mat_khau(client, admin_access: str, target_id: int, moi: str = MAT_KHAU_ADMIN_DAT):
    """`POST /api/admin/users/{id}/password` chỉ mang cookie ``access_token`` của Quản trị (như FE)."""
    client.cookies.clear()
    try:
        return await client.post(
            f"/api/admin/users/{target_id}/password",
            json={"new_password": moi},
            headers={"Cookie": f"access_token={admin_access}"},
        )
    finally:
        client.cookies.clear()


async def _admin_sua(client, admin_access: str, target_id: int, data: dict):
    """`PUT /api/admin/users/{id}` (form) chỉ mang cookie ``access_token`` của Quản trị."""
    client.cookies.clear()
    try:
        return await client.put(
            PUT_USER_URL.format(target_id), data=data, headers={"Cookie": f"access_token={admin_access}"}
        )
    finally:
        client.cookies.clear()


async def _hash_cua(user_id: int) -> str:
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(select(models.User.password_hash).where(models.User.id == user_id))
        ).scalar_one()


async def _role_cua(user_id: int) -> str:
    async with AsyncSessionLocal() as s:
        return (await s.execute(select(models.User.role).where(models.User.id == user_id))).scalar_one()


async def _dem_nhat_ky_dat_mat_khau(target_id: int) -> int:
    async with AsyncSessionLocal() as s:
        return len(
            (
                await s.execute(
                    select(models.UserActivityLog.id).where(
                        models.UserActivityLog.action == "admin_set_password",
                        models.UserActivityLog.target_user_id == target_id,
                    )
                )
            ).all()
        )


@contextmanager
def _redis_set_user_blacklist_loi():
    """CHỈ lệnh ``SET user_blacklist:*`` ném ConnectionError; mọi lệnh khác thật (xác thực của Quản trị vẫn chạy)."""
    goc = db_module.redis_client.set
    da_tiem: list = []

    async def _set(key, *args, **kwargs):
        if str(key).startswith("user_blacklist:"):
            da_tiem.append(key)
            raise RedisConnectionError("tiêm lỗi: Redis từ chối SET user_blacklist")
        return await goc(key, *args, **kwargs)

    with patch.object(db_module.redis_client, "set", _set):
        yield da_tiem


class _PipelineLoi:
    """Pipeline giả: nhận lệnh, ``execute`` ném ConnectionError (dọn ``session:{jti}`` hụt)."""

    def __init__(self, da_tiem: list):
        self._da_tiem = da_tiem

    def delete(self, *args, **kwargs):
        return self

    def set(self, *args, **kwargs):
        return self

    async def execute(self):
        self._da_tiem.append("execute")
        raise RedisConnectionError("tiêm lỗi: Redis từ chối pipeline dọn phiên")

    async def reset(self):
        return None


@contextmanager
def _redis_don_phien_loi():
    """Bước dọn ``session:{jti}`` + đặt ``blacklist:{jti}`` (pipeline) lỗi; ``user_blacklist`` vẫn đặt được."""
    da_tiem: list = []
    with patch.object(db_module.redis_client, "pipeline", lambda *a, **k: _PipelineLoi(da_tiem)):
        yield da_tiem


@pytest.mark.asyncio
async def test_f154_dat_mat_khau_thu_hoi_moi_phien_trong_csdl(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """K1a — sau 200, MỌI hàng ``user_session`` của người đích có ``revoked_at`` (đọc bằng session CSDL riêng)."""
    user = regular_user_in_db
    await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])

        assert res.status_code == 200, res.text
        assert await _live_session_jtis(user["id"]) == [], "đặt mật khẩu mà phiên cũ vẫn sống trong CSDL"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_dat_mat_khau_access_token_cu_bi_tu_choi(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """K1b — access token cũ của CẢ HAI phiên, gọi lại thật, bị từ chối 401 ngay khi lệnh đặt trả về."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, res.text

        ket_qua = {
            "A": (await _check_access(client, h["access_a"])).status_code,
            "B": (await _check_access(client, h["access_b"])).status_code,
        }
        assert ket_qua == {"A": 401, "B": 401}, f"access token cũ còn dùng được: {ket_qua}"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_dat_mat_khau_refresh_token_cu_khong_doi_duoc_token(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """K1c — refresh token cũ không xoay được: 401 và KHÔNG phát cookie token mới."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, res.text

        lam_moi = await _post_with_cookies(client, REFRESH_URL, refresh_token=h["refresh_a"])
        assert (lam_moi.status_code, _issued_token_cookies(lam_moi)) == (401, []), lam_moi.text
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_access_cu_van_chet_sau_khi_nguoi_dich_dang_nhap_lai(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """K2 — người đích đăng nhập lại bằng mật khẩu mới (gỡ ``user_blacklist``) ⇒ access token CŨ vẫn 401: CSDL tự
    chặn (hàng phiên đã thu hồi), không dựa vào khoá Redis."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, res.text
        await _login_as(client, {**user, "password": MAT_KHAU_ADMIN_DAT}, ua=UA_FIREFOX_LINUX)
        assert not await test_redis_client.exists(f"user_blacklist:{user['id']}"), (
            "tiền đề: đăng nhập lại phải gỡ user_blacklist"
        )

        assert (await _check_access(client, h["access_a"])).status_code == 401, (
            "đăng nhập lại xong, access token cũ sống lại — CSDL không chặn"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_khong_dung_phien_quan_tri_va_nguoi_thu_ba(
    client, regular_user_in_db, admin_user_in_db, officer_user_in_db, test_redis_client
):
    """K3 — chỉ phiên của người đích chết: phiên của Quản trị thao tác và của một người thứ ba còn sống."""
    user = regular_user_in_db
    await _hai_phien_song(client, user)
    admin_access, _, admin_jti = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    _, _, ba_jti = await _login_as(client, officer_user_in_db, ua=UA_DESKTOP)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, res.text

        con_song = {
            "admin": await _live_session_jtis(admin_user_in_db["id"]),
            "người thứ ba": await _live_session_jtis(officer_user_in_db["id"]),
        }
        assert con_song == {"admin": [admin_jti], "người thứ ba": [ba_jti]}, (
            f"đặt mật khẩu thu hồi nhầm phiên của người khác: {con_song}"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_dat_mat_khau_cat_moi_socket_cua_nguoi_dich(
    test_server, client, regular_user_in_db, admin_user_in_db, officer_user_in_db, test_redis_client
):
    """W1 — khi 200 về, SERVER đã cắt mọi socket của người đích (hai phiên, client không nghe gì); socket của Quản
    trị và của người thứ ba vẫn được phục vụ."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    ba_access, _, _ = await _login_as(client, officer_user_in_db, ua=UA_DESKTOP)
    try:
        async with _sio() as a_1, _sio() as b_1, _sio() as ad_1, _sio() as ba_1:
            sids = {
                "đích A": await _noi(a_1, test_server, h["access_a"]),
                "đích B": await _noi(b_1, test_server, h["access_b"]),
                "admin": await _noi(ad_1, test_server, admin_access),
                "người thứ ba": await _noi(ba_1, test_server, ba_access),
            }

            res = await _admin_dat_mat_khau(client, admin_access, user["id"])

            assert res.status_code == 200, res.text
            assert _phuc_vu(sids) == {"đích A": False, "đích B": False, "admin": True, "người thứ ba": True}, (
                f"đặt mật khẩu không cắt đúng socket của người đích: {_phuc_vu(sids)}"
            )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_dat_mat_khau_buoc_doi_mat_khau_lan_dang_nhap_ke(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """Q-A1 — đăng nhập bằng mật khẩu Quản trị vừa đặt ⇒ route nghiệp vụ trả 403 ``PASSWORD_CHANGE_REQUIRED``."""
    user = regular_user_in_db
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, res.text
        access_moi, _, _ = await _login_as(client, {**user, "password": MAT_KHAU_ADMIN_DAT}, ua=UA_DESKTOP)

        kiem = await _check_access(client, access_moi)
        chi_tiet = kiem.json().get("detail") if kiem.content else None
        assert (kiem.status_code, isinstance(chi_tiet, dict) and chi_tiet.get("code")) == (
            403,
            "PASSWORD_CHANGE_REQUIRED",
        ), f"mật khẩu do Quản trị đặt không bị buộc đổi: HTTP {kiem.status_code} {kiem.text[:200]}"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_redis_loi_khi_thu_hoi_mat_khau_khong_doi(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """K7a — ``SET user_blacklist`` lỗi ⇒ mật khẩu (hash trong CSDL) KHÔNG đổi."""
    user = regular_user_in_db
    hash_truoc = await _hash_cua(user["id"])
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)

    with _redis_set_user_blacklist_loi() as da_tiem:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])

    assert da_tiem, "tiền đề: lỗi phải được tiêm đúng lệnh SET user_blacklist"
    assert await _hash_cua(user["id"]) == hash_truoc, f"Redis lỗi mà mật khẩu vẫn đổi (HTTP {res.status_code})"


@pytest.mark.asyncio
async def test_f154_redis_loi_khi_thu_hoi_tra_503_ho_fail_closed(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """K7-mã — cùng lỗi ⇒ 503 ``SERVICE_UNAVAILABLE`` (họ fail-closed, thử lại có ích), không phải 500 / 200."""
    user = regular_user_in_db
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)

    with _redis_set_user_blacklist_loi() as da_tiem:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])

    assert da_tiem, "tiền đề: lỗi phải được tiêm đúng lệnh SET user_blacklist"
    assert _status_and_code(res) == (503, "SERVICE_UNAVAILABLE"), res.text


@pytest.mark.asyncio
async def test_f154_redis_loi_khi_thu_hoi_khong_ghi_nhat_ky(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """K7b — bị từ chối thì KHÔNG có hàng nhật ký ``admin_set_password`` (nhật ký cùng giao dịch, rollback cùng)."""
    user = regular_user_in_db
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)

    with _redis_set_user_blacklist_loi() as da_tiem:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])

    assert da_tiem, "tiền đề: lỗi phải được tiêm đúng lệnh SET user_blacklist"
    assert res.status_code >= 500, f"tiền đề: lệnh phải bị từ chối: {res.status_code}"
    assert await _dem_nhat_ky_dat_mat_khau(user["id"]) == 0, "bị từ chối mà vẫn còn hàng nhật ký"


@pytest.mark.asyncio
async def test_f154_don_session_redis_loi_thi_mat_khau_khong_doi(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """K7c — chế độ NGHIÊM: dọn ``session:{jti}`` hụt cũng là "không thu hồi được" ⇒ hash KHÔNG đổi (chế độ lỏng
    kiểu đổi-mật-khẩu sẽ cho qua)."""
    user = regular_user_in_db
    await _hai_phien_song(client, user)
    hash_truoc = await _hash_cua(user["id"])
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        with _redis_don_phien_loi() as da_tiem:
            res = await _admin_dat_mat_khau(client, admin_access, user["id"])

        assert da_tiem, "tiền đề: bước dọn session:{jti} phải chạy (người đích có phiên sống)"
        assert await _hash_cua(user["id"]) == hash_truoc, (
            f"dọn phiên Redis hụt mà mật khẩu vẫn đổi (HTTP {res.status_code})"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_worker_khong_ack_thi_mat_khau_khong_doi(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """K8 — một worker socket NHẬN lệnh cắt mà không ACK ⇒ không xác nhận được việc cắt ⇒ hash KHÔNG đổi."""
    user = regular_user_in_db
    hash_truoc = await _hash_cua(user["id"])
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        async with _worker_thu_hai(test_redis_client, ack=False) as nhan:
            res = await _admin_dat_mat_khau(client, admin_access, user["id"])

        assert nhan, "tiền đề: worker thứ hai phải NHẬN lệnh cắt"
        assert await _hash_cua(user["id"]) == hash_truoc, (
            f"không worker nào xác nhận cắt socket mà mật khẩu vẫn đổi (HTTP {res.status_code})"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_doi_vai_thu_hoi_access_token_cu(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """R1 (Q-A10) — Quản trị đổi VAI (user → officer) ⇒ access token cũ của người ấy 401 ngay."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_sua(client, admin_access, user["id"], {"role": "officer"})
        assert res.status_code == 200, res.text

        assert (await _check_access(client, h["access_a"])).status_code == 401, (
            "đổi vai mà phiên mang vai cũ vẫn dùng được"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_doi_don_vi_thu_hoi_access_token_cu(
    client, regular_user_in_db, admin_user_in_db, seed_lead_dependencies, test_redis_client
):
    """R2 (Q-A10) — Quản trị đổi ĐƠN VỊ (không đơn vị → đơn vị seed) ⇒ access token cũ 401 ngay."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_sua(client, admin_access, user["id"], {"unit_id": str(seed_lead_dependencies["unit_id"])})
        assert res.status_code == 200, res.text

        assert (await _check_access(client, h["access_a"])).status_code == 401, (
            "đổi đơn vị mà phiên mang đơn vị cũ vẫn dùng được"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_doi_vai_cat_socket_cua_nguoi_do(
    test_server, client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """R3 (Q-A10) — đổi vai ⇒ khi 200 về, server đã cắt socket (đang giữ phòng ``role_*`` cũ) của người ấy; socket của
    Quản trị vẫn được phục vụ."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        async with _sio() as a_1, _sio() as ad_1:
            sids = {
                "người bị đổi vai": await _noi(a_1, test_server, h["access_a"]),
                "admin": await _noi(ad_1, test_server, admin_access),
            }

            res = await _admin_sua(client, admin_access, user["id"], {"role": "officer"})

            assert res.status_code == 200, res.text
            assert _phuc_vu(sids) == {"người bị đổi vai": False, "admin": True}, (
                f"đổi vai không cắt socket của người ấy: {_phuc_vu(sids)}"
            )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_doi_ho_ten_khong_thu_hoi_phien(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """R4 (đối chứng) — sửa HỌ TÊN (không đổi vai / đơn vị / trạng thái) ⇒ KHÔNG thu hồi: access token cũ vẫn 200."""
    user = regular_user_in_db
    h = await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_sua(client, admin_access, user["id"], {"full_name": "Ten Moi F154"})
        assert res.status_code == 200, res.text

        assert (await _check_access(client, h["access_a"])).status_code == 200, (
            "sửa họ tên mà đăng xuất người dùng — thu hồi quá tay"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_f154_doi_vai_worker_khong_ack_thi_vai_khong_doi(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """R5 — đổi vai mà một worker không ACK lệnh cắt ⇒ từ chối, vai trong CSDL KHÔNG đổi (cùng cơ chế nghiêm)."""
    user = regular_user_in_db
    await _hai_phien_song(client, user)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        async with _worker_thu_hai(test_redis_client, ack=False) as nhan:
            res = await _admin_sua(client, admin_access, user["id"], {"role": "officer"})

        assert nhan, "tiền đề: worker thứ hai phải NHẬN lệnh cắt"
        assert await _role_cua(user["id"]) == "user", (
            f"không xác nhận cắt được socket mà vai vẫn đổi (HTTP {res.status_code})"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# -----------------------------------------------------------------------------
# F154 — ĐƯỜNG ANH EM (owner 25-11, `QUYET-DINH-OWNER-GOI-A-DUONG-ANH-EM-2026-11-25.md`):
# (1) mọi đường ĐỔI VAI CSDL còn lại — gỡ vai hàng loạt, xoá vai tự tạo, đồng bộ vai, gắn tài khoản làm CTV — thu hồi mọi
#     phiên + cắt socket của ĐÚNG những người bị đổi vai (người không đổi vai trong cùng lệnh không bị đụng);
# (2) xoá tài khoản lẻ + hàng loạt ⇒ cắt socket NGAY. Cả hai qua `user_service.revoke_all_access_before_commit`.
# Mỗi ca một bất biến, đo ở tầng nó sống (hàng phiên CSDL / token cũ gọi lại / socket phía server).
# -----------------------------------------------------------------------------

MAT_KHAU_ANH_EM = "AnhEmF154!2026x"


async def _tao_nguoi_ae(username: str, role: str, vai_casbin: tuple, unit_id=None) -> dict:
    """Người dùng thật (mật khẩu băm) + các dòng ``g, user:<id>, <vai>`` trong ``casbin_rule``."""
    from casbin_async_sqlalchemy_adapter.adapter import CasbinRule
    from sqlalchemy import insert

    from app.main import fastapi_app

    async with AsyncSessionLocal() as s:
        async with s.begin():
            u = models.User(
                username=username,
                email=f"{username}@example.com",
                password_hash=security.get_password_hash(MAT_KHAU_ANH_EM),
                role=role,
                status="active",
                full_name=f"F154 {username}",
                unit_id=unit_id,
            )
            s.add(u)
            await s.flush()
            uid = u.id
            for vai in vai_casbin:
                await s.execute(insert(CasbinRule).values(ptype="g", v0=f"user:{uid}", v1=vai))
    await fastapi_app.state.enforcer.load_policy()
    return {"id": uid, "username": username, "password": MAT_KHAU_ANH_EM}


async def _goi_admin(client, admin_access: str, method: str, url: str, **kw):
    client.cookies.clear()
    try:
        return await client.request(method, url, headers={"Cookie": f"access_token={admin_access}"}, **kw)
    finally:
        client.cookies.clear()


async def _don_blacklist(test_redis_client, *nguoi):
    for n in nguoi:
        await test_redis_client.delete(f"user_blacklist:{n['id']}")


async def _go_vai_officer_hang_loat(client, admin_user_in_db):
    """A: chỉ có vai Cán bộ (gỡ ⇒ vai CSDL user — ĐỔI). B: Quản lý có thêm vai Cán bộ phụ (gỡ ⇒ vai CSDL vẫn Quản lý)."""
    a = await _tao_nguoi_ae("f154_ae_go_a", "officer", ("role:officer",))
    b = await _tao_nguoi_ae("f154_ae_go_b", "manager", ("role:manager", "role:officer"))
    _, _, jti_a = await _login_as(client, a, ua=UA_DESKTOP)
    _, _, jti_b = await _login_as(client, b, ua=UA_DESKTOP)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    res = await _goi_admin(
        client, admin_access, "DELETE", "/api/admin/roles/role:officer/users",
        json={"user_ids": [a["id"], b["id"]], "role_to_remove": "role:officer"},
    )
    return {"a": a, "b": b, "jti_a": jti_a, "jti_b": jti_b, "res": res}


@pytest.mark.asyncio
async def test_f154_go_vai_hang_loat_thu_hoi_phien_nguoi_bi_doi_vai(
    client, admin_user_in_db, test_redis_client
):
    """AE1a — gỡ vai hàng loạt: người bị ĐỔI vai CSDL ⇒ mọi hàng phiên của họ bị thu hồi trong CSDL (đọc session riêng)."""
    g = await _go_vai_officer_hang_loat(client, admin_user_in_db)
    try:
        assert g["res"].status_code == 200, g["res"].text
        assert await _role_cua(g["a"]["id"]) == "user", "tiền đề: A phải bị đổi vai CSDL"
        assert await _live_session_jtis(g["a"]["id"]) == [], "bị gỡ vai (đổi vai CSDL) mà phiên cũ vẫn sống trong CSDL"
    finally:
        await _don_blacklist(test_redis_client, g["a"], g["b"])


@pytest.mark.asyncio
async def test_f154_go_vai_hang_loat_khong_dung_nguoi_khong_doi_vai(
    client, admin_user_in_db, test_redis_client
):
    """AE1b — cùng lệnh: người chỉ mất một vai Casbin PHỤ (vai CSDL giữ nguyên) ⇒ phiên còn sống (không đăng xuất oan)."""
    g = await _go_vai_officer_hang_loat(client, admin_user_in_db)
    try:
        assert g["res"].status_code == 200, g["res"].text
        assert await _role_cua(g["b"]["id"]) == "manager", "tiền đề: B giữ vai CSDL"
        assert await _live_session_jtis(g["b"]["id"]) == [g["jti_b"]], "người không bị đổi vai CSDL cũng bị đăng xuất"
    finally:
        await _don_blacklist(test_redis_client, g["a"], g["b"])


@pytest.mark.asyncio
async def test_f154_xoa_vai_tu_tao_thu_hoi_access_nguoi_mang_vai(
    client, admin_user_in_db, test_redis_client
):
    """AE2 — xoá một vai TỰ TẠO ⇒ người đang mang vai ấy bị đổi về ``user`` ⇒ access token cũ 401 ngay."""
    from app.main import fastapi_app

    enf = fastapi_app.state.enforcer
    quyen = ("role:f154_tam", "/api/f154_tam_probe", "GET", "allow")
    await enf.add_policy(*quyen)
    c = await _tao_nguoi_ae("f154_ae_vai_tam", "f154_tam", ("role:f154_tam",))
    try:
        access_c, _, _ = await _login_as(client, c, ua=UA_DESKTOP)
        admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
        res = await _goi_admin(client, admin_access, "DELETE", "/api/admin/roles/role:f154_tam")
        assert res.status_code == 200, res.text

        assert (await _check_access(client, access_c)).status_code == 401, "vai bị xoá mà phiên mang vai cũ vẫn dùng được"
    finally:
        if quyen in [tuple(p) for p in enf.get_policy()]:
            await enf.remove_policy(*quyen)
        await _don_blacklist(test_redis_client, c)


async def _dong_bo_hai_nguoi(client, admin_user_in_db):
    """D: vai CSDL ``user`` nhưng Casbin có thêm Cán bộ (đồng bộ ⇒ ĐỔI). E: vai CSDL = vai Casbin (không đổi)."""
    d = await _tao_nguoi_ae("f154_ae_sync_d", "user", ("role:user", "role:officer"))
    e = await _tao_nguoi_ae("f154_ae_sync_e", "officer", ("role:officer",))
    access_d, _, _ = await _login_as(client, d, ua=UA_DESKTOP)
    access_e, _, _ = await _login_as(client, e, ua=UA_DESKTOP)
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    res = await _goi_admin(client, admin_access, "POST", "/api/admin/users/sync", json={"user_ids": [d["id"], e["id"]]})
    return {"d": d, "e": e, "access_d": access_d, "access_e": access_e, "res": res}


@pytest.mark.asyncio
async def test_f154_dong_bo_vai_thu_hoi_access_nguoi_bi_doi(
    client, admin_user_in_db, test_redis_client
):
    """AE3a — đồng bộ vai Casbin → CSDL: người bị đổi vai ⇒ access token cũ 401 ngay."""
    g = await _dong_bo_hai_nguoi(client, admin_user_in_db)
    try:
        assert g["res"].status_code == 200, g["res"].text
        assert await _role_cua(g["d"]["id"]) == "officer", "tiền đề: D phải bị đổi vai CSDL"
        assert (await _check_access(client, g["access_d"])).status_code == 401, "đồng bộ đổi vai mà phiên cũ còn dùng được"
    finally:
        await _don_blacklist(test_redis_client, g["d"], g["e"])


@pytest.mark.asyncio
async def test_f154_dong_bo_vai_khong_dung_nguoi_khong_doi(
    client, admin_user_in_db, test_redis_client
):
    """AE3b — cùng lệnh đồng bộ: người có vai CSDL đã khớp Casbin ⇒ access token cũ vẫn 200."""
    g = await _dong_bo_hai_nguoi(client, admin_user_in_db)
    try:
        assert g["res"].status_code == 200, g["res"].text
        assert (await _check_access(client, g["access_e"])).status_code == 200, "người không đổi vai cũng bị đăng xuất"
    finally:
        await _don_blacklist(test_redis_client, g["d"], g["e"])


@pytest.mark.asyncio
async def test_f154_gan_tai_khoan_lam_ctv_thu_hoi_access(
    client, admin_user_in_db, seed_lead_dependencies, test_redis_client
):
    """AE4 — Quản trị gắn một tài khoản ``user`` vào hồ sơ CTV (vai đổi sang ``collaborator``) ⇒ access token cũ 401."""
    unit_id = seed_lead_dependencies["unit_id"]
    f = await _tao_nguoi_ae("f154_ae_ctv_f", "user", ("role:user",), unit_id=unit_id)
    try:
        access_f, _, _ = await _login_as(client, f, ua=UA_DESKTOP)
        admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
        res = await _goi_admin(
            client, admin_access, "POST", "/api/collaborators",
            json={"full_name": "F154 CTV gan", "phone": "0912154001", "unit_id": unit_id, "user_id": f["id"]},
        )
        assert res.status_code == 201, res.text
        assert await _role_cua(f["id"]) == "collaborator", "tiền đề: tài khoản phải bị đổi vai sang CTV"

        assert (await _check_access(client, access_f)).status_code == 401, "gắn làm CTV mà phiên vai cũ còn dùng được"
    finally:
        await _don_blacklist(test_redis_client, f)


@pytest.mark.asyncio
async def test_f154_xoa_tai_khoan_cat_socket_ngay(
    test_server, client, admin_user_in_db, test_redis_client
):
    """AE5 — xoá MỘT tài khoản ⇒ khi lệnh trả về, server đã cắt socket của người bị xoá; socket Quản trị vẫn sống."""
    g = await _tao_nguoi_ae("f154_ae_xoa_g", "user", ("role:user",))
    try:
        access_g, _, _ = await _login_as(client, g, ua=UA_DESKTOP)
        admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
        async with _sio() as g_1, _sio() as ad_1:
            sids = {
                "người bị xoá": await _noi(g_1, test_server, access_g),
                "admin": await _noi(ad_1, test_server, admin_access),
            }

            res = await _goi_admin(client, admin_access, "DELETE", f"/api/admin/users/{g['id']}")

            assert res.status_code == 200, res.text
            assert _phuc_vu(sids) == {"người bị xoá": False, "admin": True}, (
                f"xoá tài khoản mà socket của người ấy vẫn được phục vụ: {_phuc_vu(sids)}"
            )
    finally:
        await _don_blacklist(test_redis_client, g)


@pytest.mark.asyncio
async def test_f154_xoa_hang_loat_chi_cat_socket_nguoi_bi_xoa(
    test_server, client, admin_user_in_db, test_redis_client
):
    """AE6 — xoá HÀNG LOẠT hai người ⇒ socket của ĐÚNG hai người ấy bị cắt; người thứ ba (không bị xoá) vẫn được phục vụ."""
    g1 = await _tao_nguoi_ae("f154_ae_xhl_1", "user", ("role:user",))
    g2 = await _tao_nguoi_ae("f154_ae_xhl_2", "user", ("role:user",))
    h = await _tao_nguoi_ae("f154_ae_xhl_h", "user", ("role:user",))
    try:
        acc = {n["username"]: (await _login_as(client, n, ua=UA_DESKTOP))[0] for n in (g1, g2, h)}
        admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
        async with _sio() as t1, _sio() as t2, _sio() as th:
            sids = {
                "xoá 1": await _noi(t1, test_server, acc[g1["username"]]),
                "xoá 2": await _noi(t2, test_server, acc[g2["username"]]),
                "giữ": await _noi(th, test_server, acc[h["username"]]),
            }

            res = await _goi_admin(
                client, admin_access, "POST", "/api/admin/users/bulk",
                json={"action": "delete", "user_ids": [g1["id"], g2["id"]]},
            )

            assert res.status_code == 200, res.text
            assert _phuc_vu(sids) == {"xoá 1": False, "xoá 2": False, "giữ": True}, (
                f"xoá hàng loạt không cắt đúng socket: {_phuc_vu(sids)}"
            )
    finally:
        await _don_blacklist(test_redis_client, g1, g2, h)


# -----------------------------------------------------------------------------
# Gói D, lượt D1 (kế hoạch bản 3.1 §4 D1.3 + D1.4; owner R86, R89, R92, R94).
#
# D1.4 (R86) — L1..L6: đăng nhập mà Redis KHÔNG xác nhận được việc gỡ dấu "đã đăng xuất mọi nơi"
# ``user_blacklist:{id}`` ⇒ TỪ CHỐI 503 ``AUTH_STATE_UNAVAILABLE`` (lớp ``LoginBlacklistClearUnavailable``) TRƯỚC mọi
# token / cookie / hàng phiên / khoá ``session:*``. Trước D1, lỗi bị nuốt và đăng nhập đi tiếp. L7 (helper
# ``redis_delete_or_raise``) ở ``tests/services/test_auth_security_hardening.py::TestStrictRedisWritesD1``.
#
# D1.3 (R89 / R94) — P4, P5: Quản trị ĐẶT mật khẩu ⇒ mọi link đặt lại còn hạn của người đích hết hiệu lực; không huỷ
# được ⇒ 503 câu R94, KHÔNG đổi gì (huỷ đứng TRƯỚC thu hồi phiên). P1–P3, P6, P7 (tự đổi) ở tệp hardening.
# -----------------------------------------------------------------------------

import pyotp  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402
from unittest.mock import AsyncMock  # noqa: E402

from app import celery_utils  # noqa: E402
from app.services import mfa_service, user_service  # noqa: E402
from tests.fixtures.mfa_tokens import mfa_token_nhu_login  # noqa: E402

VERIFY_MFA_URL = "/api/auth/verify-mfa"
RESET_PASSWORD_URL = "/api/auth/reset-password"
#: Câu owner duyệt — ghim NGUYÊN VĂN.
CAU_R86 = "Hệ thống xác thực tạm thời không sẵn sàng. Vui lòng thử lại sau."
CAU_R82 = "Liên kết đặt lại mật khẩu không còn hiệu lực. Vui lòng yêu cầu liên kết mới."
CAU_R94 = "Không thu hồi được phiên đăng nhập cũ của tài khoản — chưa thay đổi gì, vui lòng thử lại."


@contextmanager
def _redis_xoa_user_blacklist_loi():
    """CHỈ lệnh ``DEL user_blacklist:*`` ném ConnectionError; mọi lệnh khác thật."""
    goc = db_module.redis_client.delete
    da_tiem: list = []

    async def _delete(*keys, **kwargs):
        if keys and str(keys[0]).startswith("user_blacklist:"):
            da_tiem.append(keys[0])
            raise RedisConnectionError("tiêm lỗi: Redis không trả lời DEL user_blacklist")
        return await goc(*keys, **kwargs)

    with patch.object(db_module.redis_client, "delete", _delete):
        yield da_tiem


@contextmanager
def _redis_set_reset_gen_loi():
    """CHỈ lệnh ``SET reset_gen:*`` ném ConnectionError; mọi lệnh khác thật (xác thực của Quản trị vẫn chạy)."""
    goc = db_module.redis_client.set
    da_tiem: list = []

    async def _set(key, *args, **kwargs):
        if str(key).startswith("reset_gen:"):
            da_tiem.append(key)
            raise RedisConnectionError("tiêm lỗi: Redis từ chối SET reset_gen")
        return await goc(key, *args, **kwargs)

    with patch.object(db_module.redis_client, "set", _set):
        yield da_tiem


async def _dang_nhap_tho(client, user: dict, headers: dict | None = None):
    """``POST /api/auth/login`` — trả phản hồi THÔ (không khẳng định 200)."""
    client.cookies.clear()
    try:
        return await client.post(
            LOGIN_URL, data={"username": user["username"], "password": user["password"]}, headers=headers
        )
    finally:
        client.cookies.clear()


async def _dem_hang_phien(user_id: int) -> int:
    async with AsyncSessionLocal() as s:
        return len(
            (await s.execute(select(models.UserSession.id).where(models.UserSession.user_id == user_id))).all()
        )


def _the_r86(res) -> tuple:
    return res.status_code, (res.json() if res.content else None), res.headers.get("retry-after")


_R86_MONG = (503, {"detail": CAU_R86, "error_code": "AUTH_STATE_UNAVAILABLE"}, "60")


@pytest_asyncio.fixture
async def nguoi_mfa_d1(setup_test_database, monkeypatch) -> dict:
    """Người dùng ACTIVE bật TOTP, đã COMMIT (phiên của app thấy được)."""
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", Fernet.generate_key().decode())
    bi_mat = pyotp.random_base32()
    ten, mat_khau = "d1_r86_mfa_user", "D1R86MfaPass!2026"
    async with AsyncSessionLocal() as s:
        async with s.begin():
            u = models.User(
                username=ten,
                email="d1_r86_mfa_user@example.com",
                password_hash=security.get_password_hash(mat_khau),
                role="user",
                status="active",
                full_name="D1 R86 MFA",
                mfa_enabled=True,
                totp_secret_encrypted=mfa_service.encrypt_secret(bi_mat),
            )
            s.add(u)
            await s.flush()
            uid = u.id
    return {"id": uid, "username": ten, "password": mat_khau, "secret": bi_mat}


@pytest.mark.asyncio
async def test_d1_l1_login_blacklist_clear_unanswered_is_503_r86(client, regular_user_in_db, fresh_breaker):
    """L1 — ``DEL user_blacklist:*`` không được Redis trả lời ⇒ ``/login`` 503, ``AUTH_STATE_UNAVAILABLE``, câu R86,
    ``Retry-After: 60``. Đỏ trên a57c6c70 (lỗi bị nuốt ⇒ 200)."""
    with _redis_xoa_user_blacklist_loi() as da_tiem:
        res = await _dang_nhap_tho(client, regular_user_in_db)

    assert da_tiem, "tiền đề: lệnh DEL user_blacklist phải tới Redis"
    assert _the_r86(res) == _R86_MONG, res.text


@pytest.mark.asyncio
async def test_d1_l2_login_refusal_r86_keeps_cors(client, regular_user_in_db, fresh_breaker):
    """L2 — như L1, request có ``Origin`` được phép ⇒ phản hồi 503 vẫn mang ``access-control-allow-origin`` (lớp lỗi đi
    qua handler ``BaseAppException`` chạy trong CORS, không phải 500 trần)."""
    from app.main import _cors_origins

    assert _cors_origins and _cors_origins[0] != "*", _cors_origins
    nguon = _cors_origins[0]
    with _redis_xoa_user_blacklist_loi() as da_tiem:
        res = await _dang_nhap_tho(client, regular_user_in_db, headers={"Origin": nguon})

    assert da_tiem
    assert (res.status_code, res.headers.get("access-control-allow-origin")) == (503, nguon), dict(res.headers)


@pytest.mark.asyncio
async def test_d1_l3_login_refusal_r86_creates_nothing(
    client, regular_user_in_db, test_redis_client, fresh_breaker
):
    """L3 — như L1 ⇒ không ``Set-Cookie`` token, không thêm hàng ``user_session`` (phiên CSDL riêng), không thêm khoá
    ``session:*`` (client riêng)."""
    uid = regular_user_in_db["id"]
    hang_truoc = await _dem_hang_phien(uid)
    khoa_truoc = sorted(await test_redis_client.keys("session:*"))

    with _redis_xoa_user_blacklist_loi() as da_tiem:
        res = await _dang_nhap_tho(client, regular_user_in_db)

    assert da_tiem and res.status_code == 503, res.text
    sau = (_issued_token_cookies(res), await _dem_hang_phien(uid), sorted(await test_redis_client.keys("session:*")))
    assert sau == ([], hang_truoc, khoa_truoc), sau


@pytest.mark.asyncio
@pytest.mark.parametrize("co_khoa", [False, True], ids=["vang", "co"])
async def test_d1_l4_login_with_answered_blacklist_delete_succeeds(
    client, regular_user_in_db, test_redis_client, co_khoa
):
    """L4 (đối chứng) — Redis TRẢ LỜI lệnh xoá (khoá vắng ⇒ 0, khoá có ⇒ 1) ⇒ đăng nhập bình thường, khoá không còn."""
    khoa = f"user_blacklist:{regular_user_in_db['id']}"
    if co_khoa:
        await test_redis_client.set(khoa, "sessions_invalidated", ex=600)

    res = await _dang_nhap_tho(client, regular_user_in_db)

    assert (res.status_code, await test_redis_client.exists(khoa)) == (200, 0), res.text


@pytest.mark.asyncio
async def test_d1_l5_verify_mfa_blacklist_clear_unanswered_is_503_r86(client, nguoi_mfa_d1, fresh_breaker):
    """L5 — ``/verify-mfa`` (cùng ``_complete_login_flow``) với cùng lỗi ⇒ 503 + ``AUTH_STATE_UNAVAILABLE`` + câu R86."""
    u = nguoi_mfa_d1
    mfa_token = await mfa_token_nhu_login(username=u["username"], user_id=u["id"])
    ma = pyotp.TOTP(u["secret"]).now()

    with _redis_xoa_user_blacklist_loi() as da_tiem:
        client.cookies.clear()
        res = await client.post(VERIFY_MFA_URL, json={"mfa_token": mfa_token, "code": ma})
        client.cookies.clear()

    assert da_tiem, "tiền đề: phải tới bước gỡ user_blacklist (mã TOTP đúng, mfa_token đã tiêu)"
    assert _the_r86(res) == _R86_MONG, res.text


@pytest.mark.asyncio
async def test_d1_l6_after_r86_refusal_same_mfa_token_is_spent(client, nguoi_mfa_d1, fresh_breaker):
    """L6 — sau từ chối R86 ở ``/verify-mfa``, gửi lại CÙNG ``mfa_token`` + mã TOTP của bước KẾ ⇒ 401 "MFA token already
    used" (đăng nhập lại TỪ ĐẦU — R91 giữ câu giao diện). Không dời lệnh gỡ blacklist lên trước bước tiêu MFA."""
    u = nguoi_mfa_d1
    mfa_token = await mfa_token_nhu_login(username=u["username"], user_id=u["id"])
    totp = pyotp.TOTP(u["secret"])
    moc = datetime.now(timezone.utc)
    with _redis_xoa_user_blacklist_loi():
        client.cookies.clear()
        lan_1 = await client.post(VERIFY_MFA_URL, json={"mfa_token": mfa_token, "code": totp.at(moc)})
    assert lan_1.status_code == 503, f"tiền đề: {lan_1.text}"

    client.cookies.clear()
    res = await client.post(VERIFY_MFA_URL, json={"mfa_token": mfa_token, "code": totp.at(moc + timedelta(seconds=30))})
    client.cookies.clear()

    assert res.status_code == 401 and "MFA token already used" in res.json().get("detail", ""), res.text


async def _cap_link_d1(email: str) -> str:
    """Xin link đặt lại THẬT (``handle_forgot_password``) và trả token trong ``reset_url`` của thư."""
    with patch.object(celery_utils.send_password_reset_email_task, "delay") as thu:
        async with AsyncSessionLocal() as s:
            await user_service.handle_forgot_password(s, email_in=email)
    assert thu.call_count == 1, "tiền đề: handle_forgot_password không xếp thư"
    return parse_qs(urlparse(thu.call_args.kwargs["reset_url"]).query)["token"][0]


@pytest.mark.asyncio
async def test_d1_p4_admin_set_password_kills_outstanding_reset_link(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """P4 (R89) — T của người đích; Quản trị đặt mật khẩu 200 ⇒ T bị 401 câu R82."""
    user = regular_user_in_db
    t = await _cap_link_d1(user["email"])
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)
    try:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])
        assert res.status_code == 200, f"tiền đề: {res.text}"

        client.cookies.clear()
        with patch("app.services.user_service.check_password_breached", new_callable=AsyncMock, return_value=(False, 0)):
            lai = await client.post(RESET_PASSWORD_URL, json={"token": t, "new_password": "DatLaiSauQuanTri!2026"})

        assert (lai.status_code, lai.json().get("detail")) == (401, CAU_R82), lai.text
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_d1_p5_admin_cancel_unconfirmed_refuses_r94_and_changes_nothing(
    client, regular_user_in_db, admin_user_in_db, test_redis_client, fresh_breaker
):
    """P5 (B-D1l, R94) — ``SET reset_gen:*`` lỗi trên đường Quản trị ⇒ 503 ``SERVICE_UNAVAILABLE`` + câu R94; hash
    không đổi; 0 hàng nhật ký ``admin_set_password``; ``user_blacklist:{id}`` KHÔNG có (huỷ đứng TRƯỚC thu hồi)."""
    user = regular_user_in_db
    hash_truoc = await _hash_cua(user["id"])
    admin_access, _, _ = await _login_as(client, admin_user_in_db, ua=UA_FIREFOX_LINUX)

    with _redis_set_reset_gen_loi() as da_tiem:
        res = await _admin_dat_mat_khau(client, admin_access, user["id"])

    assert da_tiem, "tiền đề: lỗi phải được tiêm đúng lệnh SET reset_gen"
    # Mã trạng thái TRƯỚC khi đọc thân: biến thể nuốt lỗi huỷ link (đổi mật khẩu vẫn thành công, thân phản hồi có thể là
    # ``null``) phải đỏ bằng thông báo nói đúng bất biến, không phải ``AttributeError`` khi gọi ``.get`` trên ``None``.
    assert res.status_code == 503, (
        "R94: huỷ link đặt lại không được Redis xác nhận thì Quản trị đặt mật khẩu phải bị TỪ CHỐI 503, "
        f"nhận {res.status_code}: {res.text}"
    )
    ma = res.json().get("error_code") if res.content else None
    assert (res.status_code, ma, res.json().get("detail")) == (503, "SERVICE_UNAVAILABLE", CAU_R94), res.text
    sau = (
        await _hash_cua(user["id"]),
        await _dem_nhat_ky_dat_mat_khau(user["id"]),
        await test_redis_client.exists(f"user_blacklist:{user['id']}"),
    )
    assert sau == (hash_truoc, 0, 0), sau


# =============================================================================
# Gói D lượt D5 nối D1 (R86, B-D5c): Redis TỪ CHỐI vì lý do vận hành ở lệnh gỡ ``user_blacklist`` lúc đăng nhập
# =============================================================================
_D5_MISCONF = "MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk."


@contextmanager
def _redis_xoa_user_blacklist_tu_choi(dong_tra_ve: str):
    """CHỈ lệnh ``DEL user_blacklist:*`` bị Redis TỪ CHỐI (ngoại lệ redis-py THẬT dựng từ ``dong_tra_ve`` bằng
    ``DefaultParser.parse_error``); mọi lệnh khác thật."""
    from redis.connection import DefaultParser

    goc = db_module.redis_client.delete
    da_tiem: list = []

    async def _delete(*keys, **kwargs):
        if keys and str(keys[0]).startswith("user_blacklist:"):
            da_tiem.append(keys[0])
            raise DefaultParser.parse_error(dong_tra_ve)
        return await goc(*keys, **kwargs)

    with patch.object(db_module.redis_client, "delete", _delete):
        yield da_tiem


@pytest.mark.asyncio
async def test_d5_16_login_blacklist_clear_misconf_is_503_r86(client, regular_user_in_db, fresh_breaker):
    """D5-16 (B-D5c nối D1 L1) — ``DEL user_blacklist:*`` bị MISCONF ⇒ ``/login`` 503 ``AUTH_STATE_UNAVAILABLE`` + câu
    R86 + ``Retry-After: 60`` — đúng hợp đồng R86 như khi Redis không trả lời (trước D5: ``ResponseError`` lọt ⇒ 500)."""
    with _redis_xoa_user_blacklist_tu_choi(_D5_MISCONF) as da_tiem:
        res = await _dang_nhap_tho(client, regular_user_in_db)

    assert da_tiem, "tiền đề: lệnh DEL user_blacklist phải tới Redis"
    assert _the_r86(res) == _R86_MONG, res.text



# =============================================================================
# Gói socket việc 1 (15-12-2026) — token của phiên ĐÃ CHỦ ĐỘNG THU HỒI không bị
# đếm vào `refresh_fail:` (owner Q2 + D6/D7). Kế hoạch: KE-HOACH-VIEC-1 bản 2
# B3-8, sửa theo Codex vòng 1 (S2), chốt vòng 2 (W2, W6).
#
# Vị từ "không đếm" (MỘT nguồn: `session_service.refresh_jti_names_revoked_session`):
# token làm mới giải mã được, có hàng `user_session` mang ĐÚNG `refresh_jti` ấy,
# thuộc ĐÚNG người trong `sub`, và hàng có `revoked_at`. Hết hạn mà chưa thu hồi,
# jti đã bị thay khi xoay, hàng của người khác, lỗi CSDL khi phân loại ⇒ VẪN ĐẾM.
#
# Dựng bộ đếm (CHOT W2.2): xoay thành công tự xoá `refresh_fail:` ⇒ đặt
# NGƯỠNG−1 SAU lần xoay thành công CUỐI, đọc lại xác nhận NGAY trước lần phát
# lại (sai ⇒ đỏ với chữ "dựng sai", không phải bằng chứng). Một ca canh MỘT bất
# biến và đỏ ở lời khẳng định cuối.
#
# Mã ca của kế hoạch ↔ ca kiểm:
#   BE-RC-a1[nguồn]  test_token_of_actively_revoked_session_is_not_counted
#   BE-RC-a2[nguồn]  test_token_of_actively_revoked_session_leaves_other_session_usable
#   BE-RC-a3         test_password_change_revoked_token_reaching_user_blacklist_step_is_not_counted
#   BE-RC-a4         test_revoked_session_token_already_blacklisted_is_not_counted (revoked) +
#                    test_dead_session_token_already_blacklisted_is_still_counted[expired]
#   BE-RC-b1 / b2    test_rotated_away_token_with_revoked_sibling_session_is_still_counted /
#                    test_rotated_away_token_with_revoked_sibling_session_revokes_all_at_threshold
#   BE-RC-c          test_revoked_session_jti_of_another_user_is_still_counted
#   BE-RC-d          test_blacklisted_refresh_token_is_still_counted (ca cũ, giữ)
#   BE-RC-e          test_repeated_dead_session_refresh_is_not_counted_OWNER_DECISION (ca cũ, giữ)
#   BE-RC-f0..f3     test_classifier_db_error_*
#   BE-RC-g0 / g     test_idle_closed_session_token_is_not_counted /
#                    test_idle_closed_session_token_blocked_by_user_blacklist_is_not_counted
#   BE-RC-g2-a / b   test_idle_closed_session_then_password_change_token_is_not_counted /
#                    test_idle_closed_session_then_password_change_new_login_can_refresh
#   BE-RC-h          test_expired_unrevoked_session_token_blocked_by_user_blacklist_is_counted
#   BE-RC-i          test_expired_refresh_jwt_is_refused_uncounted
#   BE-RC-log        test_revoked_session_refresh_log_carries_no_username (Codex R3, 16-12)
#   LO9-BE[access]   test_lo9_logout_without_csrf_cookie_is_refused_then_refresh_restores_it
# =============================================================================


# Giá trị `blacklist:{jti}` mà mỗi đường thu hồi CHỦ ĐỘNG ghi (đọc từ mã:
# `session_service._revoke_previous_sessions_on_device`, `revoke_session`, `logout_sessions`).
_NGUON_THU_HOI = {
    "dang_nhap_lai": "auto_revoked_on_relogin",
    "dang_xuat": "revoked",
    "revoke_session": "revoked_by_user",
}


async def _dat_bo_dem_nguong_tru_mot(test_redis_client, user: dict) -> None:
    """CHOT W2.2 bước 2: `refresh_fail:` = NGƯỠNG−1. Chỉ gọi SAU lần xoay thành công cuối."""
    await test_redis_client.set(
        _refresh_fail_key(user), str(settings.REFRESH_MAX_FAILURES - 1), ex=300
    )


async def _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user: dict, refresh: str):
    """CHOT W2.2 bước 3–4: đọc lại bộ đếm (phải đúng NGƯỠNG−1) rồi phát lại token NGAY."""
    dem = await test_redis_client.get(_refresh_fail_key(user))
    assert dem == str(settings.REFRESH_MAX_FAILURES - 1), (
        f"dựng sai: bộ đếm phải là NGƯỠNG−1 ngay trước lần phát lại, đọc được {dem!r}"
    )
    return await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)


def _ket_qua(res, dem) -> tuple:
    """(status, error_code, refresh_fail) — một bộ, một phép so."""
    return (*_status_and_code(res), dem)


def _khong_dem() -> tuple:
    return (401, "INVALID_TOKEN", str(settings.REFRESH_MAX_FAILURES - 1))


def _da_dem() -> tuple:
    return (401, "INVALID_TOKEN", str(settings.REFRESH_MAX_FAILURES))


async def _doi_mat_khau_hibp_va(client, access_token: str, cu: str, moi: str = MAT_KHAU_MOI):
    """`_doi_mat_khau` với HIBP vá ``(False, 0)`` — không gọi mạng, không dao động."""
    with patch(
        "app.services.user_service.check_password_breached",
        new_callable=AsyncMock,
        return_value=(False, 0),
    ):
        return await _doi_mat_khau(client, access_token, cu, moi)


async def _phien_a_bi_thu_hoi_phien_b_song(
    client, test_redis_client, user: dict, nguon: str
) -> dict:
    """Hai phiên: A bị thu hồi CHỦ ĐỘNG qua API thật bằng đường ``nguon``; B còn sống."""
    _kiem_ua_phan_loai_dong()
    access_a, refresh_a, jti_a = await _login_as(client, user, ua=UA_DESKTOP)
    # Đăng nhập lại CÙNG thiết bị là chính đường thu hồi ⇒ B cùng UA với A.
    ua_b = UA_DESKTOP if nguon == "dang_nhap_lai" else UA_MOBILE
    access_b, refresh_b, jti_b = await _login_as(client, user, ua=ua_b)
    if nguon == "dang_xuat":
        res = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access_a, refresh_token=refresh_a
        )
        assert res.status_code == 204, f"tiền đề: đăng xuất A trả {res.status_code}"
    elif nguon == "revoke_session":
        res = await _delete_session_as(client, access_b, (await _row_by_jti(jti_a)).id)
        assert res.status_code == 204, f"tiền đề: B thu hồi A trả {res.status_code}"
    else:
        assert nguon == "dang_nhap_lai", nguon
    row_a = await _row_by_jti(jti_a)
    assert row_a is not None and row_a.revoked_at is not None, (
        "tiền đề: hàng của A phải đã bị thu hồi"
    )
    assert await _live_session_jtis(user["id"]) == [jti_b], "tiền đề: chỉ phiên B còn sống"
    assert await test_redis_client.get(f"blacklist:{jti_a}") == _NGUON_THU_HOI[nguon], (
        "tiền đề: blacklist của A phải mang đúng giá trị của đường thu hồi"
    )
    return {
        "refresh_a": refresh_a,
        "jti_a": jti_a,
        "refresh_b": refresh_b,
        "id_b": (await _row_by_jti(jti_b)).id,
    }


async def _phien_da_xoay_kem_bay(client, user: dict, bay: bool) -> dict:
    """Phiên A (desktop) đăng nhập rồi XOAY một lần: jti1 (đã bị thay) → jti2 (sống).

    ``bay``: TRƯỚC lần xoay, thêm phiên C (mobile) rồi ĐĂNG XUẤT C — người dùng CÓ
    một phiên đã thu hồi thật, chỉ là không phải phiên mà jti1 từng mang. Bộ phân
    loại hỏi "người này có phiên nào đã thu hồi" thay vì "jti NÀY thuộc hàng đã thu
    hồi" thì rơi vào bẫy (X22).

    Không đặt bộ đếm ở đây: ca tự đặt SAU khi hàm này trả (CHOT W2.2).
    """
    _kiem_ua_phan_loai_dong()
    _, refresh_1, jti_1 = await _login_as(client, user, ua=UA_DESKTOP)
    if bay:
        access_c, refresh_c, jti_c = await _login_as(client, user, ua=UA_MOBILE)
        out = await _post_with_cookies(
            client, LOGOUT_URL, access_token=access_c, refresh_token=refresh_c
        )
        assert out.status_code == 204, f"tiền đề (bẫy): đăng xuất C trả {out.status_code}"
        row_c = await _row_by_jti(jti_c)
        assert row_c is not None and row_c.revoked_at is not None, (
            "tiền đề (bẫy): hàng C phải đã bị thu hồi"
        )
    _, jti_2 = await _rotate(client, refresh_1)
    row_2 = await _row_by_jti(jti_2)
    assert row_2 is not None and row_2.revoked_at is None, "tiền đề: hàng mang jti2 phải sống"
    assert await _row_by_jti(jti_1) is None, (
        "tiền đề: không hàng nào còn mang jti1 (đã bị thay khi xoay)"
    )
    return {"refresh_1": refresh_1, "jti_1": jti_1, "jti_2": jti_2}


@contextmanager
def _get_by_jti_hong_csdl(goi: list):
    """`SessionRepository.get_by_jti` gửi một câu SQL HỎNG THẬT (chia cho 0) lên CSDL:
    lỗi CSDL thật, giao dịch thật bị PostgreSQL huỷ — không phải ngoại lệ Python giả.
    Mỗi lần gọi ghi vào ``goi`` (chỉ để ĐẾM, không in)."""
    from app.repositories import SessionRepository

    async def _hong(self, jti):
        goi.append(jti)
        await self.db.execute(text("SELECT 1/0"))
        raise AssertionError("không tới được: câu SQL phải hỏng")

    with patch.object(SessionRepository, "get_by_jti", _hong):
        yield


async def _revoked_at_qua_engine_rieng(jti: str) -> list:
    """`revoked_at` của các hàng mang ``jti``, đọc bằng MỘT ENGINE MỚI (kết nối riêng,
    không chung pool với ứng dụng) — đo đúng thứ đã COMMIT, không thứ còn trong phiên."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    eng = create_async_engine(db_module.engine.url, poolclass=NullPool)
    try:
        async with eng.connect() as conn:
            rows = await conn.execute(
                select(models.UserSession.revoked_at).where(
                    models.UserSession.refresh_jti == jti
                )
            )
            return list(rows.scalars().all())
    finally:
        await eng.dispose()


async def _don_phien_bo_khong_nhu_tac_vu(test_redis_client, user: dict, jti: str):
    """Phiên của ``jti`` bị tác vụ dọn phiên bỏ không đóng — làm ĐÚNG như
    `cleanup_idle_sessions_task` (`app/tasks/session_tasks.py`): chọn hàng
    `revoked_at IS NULL AND last_activity_at < now − IDLE_SESSION_TIMEOUT_DAYS`,
    đặt `revoked_at = now`, xoá `session:{jti}`, KHÔNG ghi `blacklist:`.

    Không gọi chính tác vụ: nó là tác vụ Celery tự dựng vòng lặp sự kiện + phiên
    CSDL riêng. Phép chọn ở đây chép NGUYÊN vị từ của tác vụ."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=settings.IDLE_SESSION_TIMEOUT_DAYS)
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.UserSession)
            .where(models.UserSession.refresh_jti == jti)
            .values(last_activity_at=cutoff - timedelta(days=1))
        )
        don = await s.execute(
            update(models.UserSession)
            .where(
                models.UserSession.refresh_jti == jti,
                models.UserSession.revoked_at.is_(None),
                models.UserSession.last_activity_at < cutoff,
            )
            .values(revoked_at=now)
        )
        assert don.rowcount == 1, "tiền đề: vị từ của tác vụ dọn phải chọn đúng hàng này"
        await s.commit()
    assert await test_redis_client.delete(f"session:{jti}") == 1, (
        "tiền đề: khoá session: phải còn để tác vụ dọn xoá"
    )
    row = await _row_by_jti(jti)
    assert row is not None and row.revoked_at is not None, (
        "tiền đề: hàng phải đã bị tác vụ dọn đóng"
    )
    assert not await test_redis_client.exists(f"blacklist:{jti}"), (
        "tiền đề: tác vụ dọn không ghi blacklist"
    )
    return row


# --- BE-RC-a1 / a2: thu hồi CHỦ ĐỘNG qua ba đường --------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("nguon", sorted(_NGUON_THU_HOI))
async def test_token_of_actively_revoked_session_is_not_counted(
    nguon, client, regular_user_in_db, test_redis_client
):
    """BE-RC-a1 — token của phiên đã bị thu hồi chủ động (đăng nhập lại cùng thiết bị /
    đăng xuất / "Thu hồi phiên") ⇒ 401 `INVALID_TOKEN`, bộ đếm GIỮ NGƯỠNG−1."""
    user = regular_user_in_db
    h = await _phien_a_bi_thu_hoi_phien_b_song(client, test_redis_client, user, nguon)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_a"]
        )

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _khong_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
@pytest.mark.parametrize("nguon", sorted(_NGUON_THU_HOI))
async def test_token_of_actively_revoked_session_leaves_other_session_usable(
    nguon, client, regular_user_in_db, test_redis_client
):
    """BE-RC-a2 — sau lần phát lại token của phiên đã thu hồi (bộ đếm đang NGƯỠNG−1),
    phiên B KHÁC của cùng người vẫn sống và làm mới được (không bị "thu hồi tất cả")."""
    user = regular_user_in_db
    h = await _phien_a_bi_thu_hoi_phien_b_song(client, test_redis_client, user, nguon)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res_a = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_a"]
        )
        assert res_a.status_code == 401, "tiền đề: token của phiên đã thu hồi phải bị từ chối"

        res_b = await _post_with_cookies(client, REFRESH_URL, refresh_token=h["refresh_b"])

        row_b = await _row_by_id(h["id_b"])
        assert (*_status_and_code(res_b), row_b.revoked_at is None) == (200, None, True)
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-log (Codex R3, 16-12-2026): sự kiện REFRESH_REVOKED_SESSION không mang tên đăng nhập ---------------


@pytest.mark.asyncio
async def test_revoked_session_refresh_log_carries_no_username(
    client, regular_user_in_db, test_redis_client, caplog
):
    """Token làm mới của phiên ĐÃ ĐĂNG XUẤT ⇒ đúng MỘT bản ghi ``REFRESH_REVOKED_SESSION``, mang 8 ký tự đầu của jti,
    KHÔNG có khoá ``username`` và tên đăng nhập không nằm ở GIÁ TRỊ nào của bản ghi (Codex R3, owner chốt 16-12)."""
    import json

    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user)
    out = await _post_with_cookies(client, LOGOUT_URL, access_token=access, refresh_token=refresh)
    assert out.status_code == 204, f"tiền đề: đăng xuất phải 204, nhận {out.status_code}"
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="app"):
        res = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh)

    assert res.status_code == 401, f"tiền đề: làm mới bằng phiên đã đóng phải 401, nhận {res.status_code}"
    su_kien = []
    for r in caplog.records:
        if r.name != "app.services.session_service":
            continue
        try:
            ban_ghi = json.loads(r.getMessage())
        except (TypeError, ValueError):
            continue
        if isinstance(ban_ghi, dict) and ban_ghi.get("security_event") == "REFRESH_REVOKED_SESSION":
            su_kien.append(ban_ghi)
    assert len(su_kien) == 1, f"tiền đề: cần đúng một sự kiện REFRESH_REVOKED_SESSION, có {len(su_kien)}"
    ban_ghi = su_kien[0]
    tien_to_dung = ban_ghi.get("old_refresh_jti") == jti[:8]
    assert tien_to_dung, "tiền đề: bản ghi phải mang ĐÚNG 8 ký tự đầu của jti phiên"
    lo = ("username" in ban_ghi, sorted(k for k, v in ban_ghi.items() if user["username"] in str(v)))
    assert lo == (False, []), f"(có khoá username, các khoá mang tên đăng nhập) = {lo}"


# --- BE-RC-a3: đổi mật khẩu, token dừng ở bước user_blacklist ---------------------


@pytest.mark.asyncio
async def test_password_change_revoked_token_reaching_user_blacklist_step_is_not_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-a3 — phiên bị thu hồi vì ĐỔI MẬT KHẨU; `blacklist:{jti}` đã mất (Redis dọn /
    hết hạn) nên token đi qua STEP 2 và bị chặn ở STEP 3 (`user_blacklist`) ⇒ vẫn KHÔNG
    đếm: bộ phân loại móc ở nhánh đếm, không ở STEP 2 (X21)."""
    user = regular_user_in_db
    access, refresh, jti = await _login_as(client, user, ua=UA_DESKTOP)
    try:
        doi = await _doi_mat_khau_hibp_va(client, access, user["password"])
        assert doi.status_code == 204, f"tiền đề: đổi mật khẩu trả {doi.status_code}"
        assert await test_redis_client.exists(f"user_blacklist:{user['id']}") == 1, (
            "tiền đề: đổi mật khẩu phải đặt user_blacklist"
        )
        row = await _row_by_jti(jti)
        assert row is not None and row.revoked_at is not None, "tiền đề: hàng phải đã bị thu hồi"
        assert await test_redis_client.get(f"blacklist:{jti}") == "password_changed", (
            "tiền đề: đổi mật khẩu ghi blacklist password_changed"
        )
        assert await test_redis_client.delete(f"blacklist:{jti}") == 1, (
            "tiền đề: gỡ blacklist của jti để token tới STEP 3"
        )
        await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)

        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user, refresh)

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _khong_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-b1 / b2: jti đã bị thay khi xoay, người dùng CÓ phiên khác đã thu hồi --


@pytest.mark.asyncio
async def test_rotated_away_token_with_revoked_sibling_session_is_still_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-b1 — phát lại jti1 đã bị thay khi xoay (tín hiệu dùng lại token) VẪN ĐẾM,
    kể cả khi người dùng có một phiên khác đã thu hồi thật (bẫy X22)."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=True)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_1"]
        )

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _da_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_rotated_away_token_with_revoked_sibling_session_revokes_all_at_threshold(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-b2 — cùng dựng như b1: lần đếm chạm NGƯỠNG ⇒ bảo vệ kích hoạt — hàng của
    jti2 (phiên đang sống) bị thu hồi và `user_blacklist` được đặt."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=True)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_1"]
        )
        assert res.status_code == 401, "tiền đề: phát lại jti1 phải bị từ chối"

        row_2 = await _row_by_jti(h["jti_2"])
        khoa = await test_redis_client.exists(f"user_blacklist:{user['id']}")
        assert (row_2.revoked_at is not None, khoa) == (True, 1)
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-c: jti của phiên đã thu hồi nhưng của NGƯỜI KHÁC -----------------------


@pytest.mark.asyncio
async def test_revoked_session_jti_of_another_user_is_still_counted(
    client, regular_user_in_db, admin_user_in_db, test_redis_client
):
    """BE-RC-c — token ký đúng khoá, `sub` = X nhưng `jti` là của phiên ĐÃ THU HỒI của Y
    ⇒ VẪN ĐẾM cho X: miễn đếm đòi hàng thuộc ĐÚNG người trong `sub` (X24)."""
    x, y = regular_user_in_db, admin_user_in_db
    access_y, refresh_y, jti_y = await _login_as(client, y, ua=UA_FIREFOX_LINUX)
    out = await _post_with_cookies(
        client, LOGOUT_URL, access_token=access_y, refresh_token=refresh_y
    )
    assert out.status_code == 204, f"tiền đề: đăng xuất Y trả {out.status_code}"
    row_y = await _row_by_jti(jti_y)
    assert row_y is not None and row_y.revoked_at is not None and row_y.user_id == y["id"], (
        "tiền đề: hàng của Y phải đã bị thu hồi"
    )
    gia = jwt.encode(
        {
            "sub": x["username"],
            "jti": jti_y,
            "type": "refresh",
            "exp": int(datetime.now(timezone.utc).timestamp()) + 3600,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, x)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, x, gia)

        dem = await test_redis_client.get(_refresh_fail_key(x))
        assert _ket_qua(res, dem) == _da_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{x['id']}")
        await test_redis_client.delete(f"user_blacklist:{y['id']}")


# --- BE-RC-f0..f3: CSDL hỏng ở bộ phân loại ⇒ ĐẾM như cũ (owner Q2) --------------


@pytest.mark.asyncio
async def test_classifier_db_error_still_asks_the_db_exactly_once(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-f0 — token đã bị thay khi xoay (blacklist `rotated`): bộ phân loại vẫn hỏi
    CSDL đúng MỘT lần — không lối tắt "blacklist là rotated thì khỏi hỏi" (X98)."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=False)
    assert await test_redis_client.get(f"blacklist:{h['jti_1']}") == "rotated", (
        "tiền đề: jti1 mang blacklist rotated"
    )
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    goi: list = []
    try:
        with _get_by_jti_hong_csdl(goi):
            await _phat_lai_sau_khi_xac_nhan_bo_dem(
                client, test_redis_client, user, h["refresh_1"]
            )

        assert len(goi) == 1, f"bộ phân loại hỏi CSDL {len(goi)} lần (phải đúng 1)"
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_classifier_db_error_is_counted(client, regular_user_in_db, test_redis_client):
    """BE-RC-f1 — CSDL hỏng khi phân loại ⇒ ĐẾM (không suy ra "đã thu hồi", X25)."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=False)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        with _get_by_jti_hong_csdl([]):
            await _phat_lai_sau_khi_xac_nhan_bo_dem(
                client, test_redis_client, user, h["refresh_1"]
            )

        assert await test_redis_client.get(_refresh_fail_key(user)) == str(
            settings.REFRESH_MAX_FAILURES
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_classifier_db_error_then_threshold_revocation_is_committed(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-f2 — CSDL hỏng khi phân loại, lần đếm chạm NGƯỠNG ⇒ "thu hồi tất cả" vẫn
    được COMMIT: hàng jti2 có `revoked_at`, đọc bằng engine riêng SAU phản hồi. Lỗi của
    bộ phân loại không được làm hỏng giao dịch dùng chung (savepoint, X26)."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=False)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        with _get_by_jti_hong_csdl([]):
            await _phat_lai_sau_khi_xac_nhan_bo_dem(
                client, test_redis_client, user, h["refresh_1"]
            )

        ds = await _revoked_at_qua_engine_rieng(h["jti_2"])
        assert [v is not None for v in ds] == [True], (
            f"hàng jti2 sau ngưỡng: {len(ds)} hàng, đã thu hồi = {[v is not None for v in ds]}"
        )
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_classifier_db_error_answer_stays_401_invalid_token(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-f3 — CSDL hỏng khi phân loại ⇒ câu trả lời VẪN là 401 `INVALID_TOKEN`
    (không 500, không 503)."""
    user = regular_user_in_db
    h = await _phien_da_xoay_kem_bay(client, user, bay=False)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        with _get_by_jti_hong_csdl([]):
            res = await _phat_lai_sau_khi_xac_nhan_bo_dem(
                client, test_redis_client, user, h["refresh_1"]
            )

        assert _status_and_code(res) == (401, "INVALID_TOKEN")
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-g0 / g / g2-a / g2-b: phiên bị tác vụ dọn đóng sau 7 ngày bỏ không (D6) ---


@pytest.mark.asyncio
async def test_idle_closed_session_token_is_not_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-g0 — phiên bị đóng vì bỏ không, không có user_blacklist ⇒ 401, bộ đếm GIỮ
    (nhánh "hàng chết" sẵn có trước việc 1; ca đối chứng của g)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _don_phien_bo_khong_nhu_tac_vu(test_redis_client, user, jti)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)

    res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user, refresh)

    dem = await test_redis_client.get(_refresh_fail_key(user))
    assert _ket_qua(res, dem) == _khong_dem()


@pytest.mark.asyncio
async def test_idle_closed_session_token_blocked_by_user_blacklist_is_not_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-g — phiên bị đóng vì bỏ không, người dùng đang có `user_blacklist` (token dừng
    ở STEP 3) ⇒ 401, bộ đếm GIỮ: đóng vì bỏ không cũng là "đã thu hồi" (owner D6)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _don_phien_bo_khong_nhu_tac_vu(test_redis_client, user, jti)
    await test_redis_client.set(f"user_blacklist:{user['id']}", "sessions_invalidated", ex=300)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user, refresh)

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _khong_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


async def _bo_khong_roi_doi_mat_khau(client, test_redis_client, user: dict) -> dict:
    """Đối chứng owner D6 (4/5): phiên S (desktop) bị tác vụ dọn đóng vì bỏ không; người
    dùng đổi mật khẩu bằng phiên L (mobile) đang sống. Đổi mật khẩu chỉ blacklist hàng còn
    sống ⇒ jti của S KHÔNG có `blacklist:`, token S sẽ dừng ở `user_blacklist`."""
    _kiem_ua_phan_loai_dong()
    _, refresh_s, jti_s = await _login_as(client, user, ua=UA_DESKTOP)
    access_l, _, _ = await _login_as(client, user, ua=UA_MOBILE)
    await _don_phien_bo_khong_nhu_tac_vu(test_redis_client, user, jti_s)
    doi = await _doi_mat_khau_hibp_va(client, access_l, user["password"])
    assert doi.status_code == 204, f"tiền đề: đổi mật khẩu trả {doi.status_code}"
    assert await test_redis_client.exists(f"user_blacklist:{user['id']}") == 1, (
        "tiền đề: đổi mật khẩu phải đặt user_blacklist"
    )
    assert not await test_redis_client.exists(f"blacklist:{jti_s}"), (
        "tiền đề: đổi mật khẩu không blacklist hàng đã đóng"
    )
    return {"refresh_s": refresh_s}


@pytest.mark.asyncio
async def test_idle_closed_session_then_password_change_token_is_not_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-g2-a — bỏ không 7 ngày rồi đổi mật khẩu; token của phiên bỏ không bị phát lại
    ⇒ 401, bộ đếm GIỮ NGƯỠNG−1 (owner D6: "giữ 4")."""
    user = regular_user_in_db
    try:
        h = await _bo_khong_roi_doi_mat_khau(client, test_redis_client, user)
        await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)

        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_s"]
        )

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _khong_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


@pytest.mark.asyncio
async def test_idle_closed_session_then_password_change_new_login_can_refresh(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-g2-b — tiếp g2-a: đăng nhập bằng mật khẩu MỚI ⇒ phiên mới làm mới được
    (owner D6: "phiên mới dùng được"), hàng phiên mới không bị thu hồi."""
    user = regular_user_in_db
    try:
        h = await _bo_khong_roi_doi_mat_khau(client, test_redis_client, user)
        await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
        res_s = await _phat_lai_sau_khi_xac_nhan_bo_dem(
            client, test_redis_client, user, h["refresh_s"]
        )
        assert res_s.status_code == 401, "tiền đề: token phiên bỏ không phải bị từ chối"
        _, refresh_b, jti_b = await _login_as(
            client, {**user, "password": MAT_KHAU_MOI}, ua=UA_FIREFOX_LINUX
        )
        id_b = (await _row_by_jti(jti_b)).id

        res_b = await _post_with_cookies(client, REFRESH_URL, refresh_token=refresh_b)

        row_b = await _row_by_id(id_b)
        assert (*_status_and_code(res_b), row_b.revoked_at is None) == (200, None, True)
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-h: hàng HẾT HẠN mà chưa thu hồi, dừng ở user_blacklist ⇒ vẫn đếm ------


@pytest.mark.asyncio
async def test_expired_unrevoked_session_token_blocked_by_user_blacklist_is_counted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-h — hàng HẾT HẠN, CHƯA thu hồi (`revoked_at` NULL), không blacklist; token dừng
    ở `user_blacklist` (STEP 3) ⇒ VẪN ĐẾM: hết hạn ≠ chủ động thu hồi (X27)."""
    user = regular_user_in_db
    _, refresh, jti = await _login_as(client, user)
    await _expire_row_in_db_only(test_redis_client, user, jti)
    assert not await test_redis_client.exists(f"blacklist:{jti}"), "tiền đề: không blacklist"
    await test_redis_client.set(f"user_blacklist:{user['id']}", "sessions_invalidated", ex=300)
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)
    try:
        res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user, refresh)

        dem = await test_redis_client.get(_refresh_fail_key(user))
        assert _ket_qua(res, dem) == _da_dem()
    finally:
        await test_redis_client.delete(f"user_blacklist:{user['id']}")


# --- BE-RC-i: JWT làm mới HẾT HẠN ⇒ 401 không đếm (CHOT W2.3) -------------------


@pytest.mark.asyncio
async def test_expired_refresh_jwt_is_refused_uncounted(
    client, regular_user_in_db, test_redis_client
):
    """BE-RC-i — token làm mới ký đúng khoá, `sub` đúng, `type` refresh nhưng `exp` đã qua
    ⇒ giải mã hỏng TRƯỚC khi biết tên người dùng ⇒ 401 `INVALID_TOKEN`, bộ đếm GIỮ."""
    user = regular_user_in_db
    _, refresh, _ = await _login_as(client, user)
    het_han = _resign(refresh, exp_offset=-60)
    claims = jwt.decode(
        het_han,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"verify_exp": False},
    )
    assert (
        claims["sub"] == user["username"],
        claims["type"],
        claims["exp"] < datetime.now(timezone.utc).timestamp(),
    ) == (True, "refresh", True), "tiền đề: token hết hạn, đúng người, đúng loại"
    await _dat_bo_dem_nguong_tru_mot(test_redis_client, user)

    res = await _phat_lai_sau_khi_xac_nhan_bo_dem(client, test_redis_client, user, het_han)

    dem = await test_redis_client.get(_refresh_fail_key(user))
    assert _ket_qua(res, dem) == _khong_dem()


# --- LO9-BE: mất cookie csrf_token ⇒ đăng xuất 403 ⇒ làm mới phát lại ⇒ đăng xuất 204 --


@pytest.mark.asyncio
@pytest.mark.parametrize("access_luc_dang_xuat", ["con_han", "het_han"])
async def test_lo9_logout_without_csrf_cookie_is_refused_then_refresh_restores_it(
    access_luc_dang_xuat, client, regular_user_in_db, test_redis_client, monkeypatch
):
    """LO9-BE — CSRF BẬT THẬT (lớp `CSRFMiddleware` bọc ứng dụng, cờ test bật):

    1. trình duyệt mất cookie `csrf_token` ⇒ `POST /logout` 403 `CSRF_TOKEN_MISSING`,
       phiên VẪN sống (đọc bằng phiên CSDL riêng);
    2. `POST /refresh` không cần mã CSRF ⇒ 200 + `csrf_token` MỚI;
    3. `POST /logout` kèm mã mới (access còn hạn, hoặc hết hạn + cookie refresh cùng
       phiên — mẫu F62) ⇒ 204, hàng có `revoked_at`;
    4. làm mới bằng refresh mới nhất ⇒ 401, không phát token.
    """
    from app.main import fastapi_app
    from app.middleware.csrf import CSRF_HEADER_NAME, CSRFMiddleware

    user = regular_user_in_db
    monkeypatch.setattr(settings, "CSRF_PROTECTION_IN_TEST", True)
    access, refresh, jti = await _login_as(client, user)
    row_id = (await _row_by_jti(jti)).id
    async with AsyncClient(
        transport=ASGITransport(app=CSRFMiddleware(fastapi_app, enabled=True)),
        base_url="http://test",
    ) as csrf_client:
        chan = await _post_with_cookies(
            csrf_client, LOGOUT_URL, access_token=access, refresh_token=refresh
        )
        assert _status_and_code(chan) == (403, "CSRF_TOKEN_MISSING")
        assert (await _row_by_id(row_id)).revoked_at is None, (
            "đăng xuất bị chặn mà phiên đã bị thu hồi"
        )

        lm = await _post_with_cookies(csrf_client, REFRESH_URL, refresh_token=refresh)
        assert lm.status_code == 200, _status_and_code(lm)
        moi = {n: lm.cookies.get(n) for n in ("access_token", "refresh_token", "csrf_token")}
        assert [n for n, v in moi.items() if not v] == [], "làm mới phải phát lại đủ ba cookie"

        access_dx = moi["access_token"] if access_luc_dang_xuat == "con_han" else _resign(
            moi["access_token"]
        )
        csrf_client.cookies.clear()
        try:
            dx = await csrf_client.post(
                LOGOUT_URL,
                headers={
                    "Cookie": (
                        f"access_token={access_dx}; refresh_token={moi['refresh_token']}; "
                        f"csrf_token={moi['csrf_token']}"
                    ),
                    CSRF_HEADER_NAME: moi["csrf_token"],
                },
            )
        finally:
            csrf_client.cookies.clear()
        assert dx.status_code == 204, _status_and_code(dx)
        assert (await _row_by_id(row_id)).revoked_at is not None, "đăng xuất 204 mà phiên còn sống"

        lai = await _post_with_cookies(csrf_client, REFRESH_URL, refresh_token=moi["refresh_token"])
        assert (lai.status_code, _issued_token_names(lai)) == (401, [])
