# tests/security/test_d4b1_dinh_tuyen_redis_bao_mat.py
# -*- coding: utf-8 -*-
"""Gói D lượt D4b-1 — định tuyến họ khoá bảo mật sang Redis RIÊNG (deploy = no-op). Kế hoạch D4b §4, R132, R133-2.

Tầng chủ sở hữu: ``app/database.py`` (``redis_target_for_key`` → ``_client_and_breaker`` / ``_route``; ``safe_redis_pipeline``
với ``dich=``; ``check_security_redis``). ``app/config.py`` (``SECURITY_REDIS_URL``). ``routers/auth.py`` (P1: 503 khi ghi
``session:`` bị từ chối).

Mỗi ca MỘT bất biến, đo ở TẦNG THẬT:
* trạng thái Redis đọc bằng client THÔ RIÊNG trên TỪNG FakeServer (không hỏi ứng dụng) — fixture ``hai_redis`` dựng Redis
  bảo mật trên một FakeServer KHÁC qua ánh xạ URL → server của ``tests/fixtures/redis.py`` (P2);
* hàng ``user_session`` đếm từ một phiên CSDL KHÁC (``AsyncSessionLocal`` mới);
* request đi qua ASGI thật (fixture ``client``).

Danh sách ca ↔ bảng kế hoạch §4:
* D4B-0 — fixture tách server THẬT (ghi qua URL-1, client thô URL-2 không thấy).
* D4B-1 — ``POST /login`` ghi ``session:{jti}`` CHỈ sang Redis bảo mật.
* D4B-2 — mọi họ trong BẢNG ĐỘC LẬP dưới đây → bảo mật; nhóm B + cache → cache (mỗi khoá một ô).
* D4B-3 — một script / pipeline mang khoá của hai đích ⇒ ``ValueError`` (lỗi lập trình), không ghi gì.
* D4B-4 — đổi mật khẩu thật: pipeline thu hồi ghi ``blacklist:{jti}`` sang Redis bảo mật, Redis cache không nhận gì.
* D4B-5 — cầu dao cache MỞ (5 lỗi kết nối thật ở client cache) ⇒ request đã đăng nhập (chỉ đọc họ bảo mật) vẫn 200.
* D4B-6 — Redis bảo mật TỪ CHỐI ghi (OOM, dựng bằng bộ đọc lỗi của redis-py) lúc đăng nhập ⇒ 503 câu R86 (6a); và vẫn
  KHÔNG hàng phiên, KHÔNG cookie token (6b).
* D4B-7 — ``/health/detailed`` (hàm thật): đã tách + chính sách khác ``noeviction`` ⇒ log CRITICAL; ``noeviction`` ⇒ không;
  chưa tách ⇒ chỉ INFO "chưa tách".
* D4B-8 — cấu hình production: ``SECURITY_REDIS_URL`` ``redis://`` không TLS, không cờ mạng nội bộ ⇒ ``LoiCauHinh``.
* D4B-9 — mặc định NO-OP: thiếu / rỗng ``SECURITY_REDIS_URL`` ⇒ bằng ``REDIS_URL``; môi trường test (hai URL trùng) ⇒ khoá
  bảo mật đi ĐÚNG ``redis_client`` + ``redis_breaker``. (Phần đối chứng "bộ test xác thực cũ không đổi số ca" ở bàn giao.)

D4B-10 (cầu dao bảo mật bỏ qua OOM, Redis THẬT) ở ``tests/integration/test_d4b1_cau_dao_oom_real_redis.py``; D4B-11 (khoá tĩnh)
ở ``tests/unit/test_d4b1_khoa_tinh_redis_bao_mat.py``.

Lượt sửa Codex D4b-1 lượt 1 (04-12):
* D4B-12 (K4) — ở chế độ ĐÃ TÁCH, TỪNG hàm bọc công khai nhận khoá của ``app/database.py`` (bảng ``QUAN_SAT_HAM_BOC``): khoá họ
  bảo mật ⇒ chỉ Redis bảo mật thấy tác động; khoá cache ⇒ chỉ Redis chung thấy. Một hàm bọc gọi cứng
  ``_client_and_breaker(RedisTarget.CACHE)`` làm đỏ đúng ô ``[<hàm>-bao_mat]`` của nó. Ca tĩnh khoá bảng: mọi hàm công khai
  của ``database.py`` nhận khoá / chạm client / gọi bộ định tuyến phải có trong bảng hoặc trong danh sách loại trừ có lý do.
* D4B-13 (Q5) — ``/health/detailed``: Redis bảo mật (đã tách) không trả lời ⇒ ``redis_cache`` = ``down`` (13a); ⇒ 503 (13b);
  đối chứng Redis bảo mật sống ⇒ 200 + ``up`` (13c).
* Mọi fixture / trợ giúp tách (``hai_redis``, ``tach_bang_doi_tuong``, ``_health_voi_redis_bao_mat``) thay CẢ HAI cầu dao
  (cache + bảo mật) bằng cầu dao MỚI qua ``_thay_hai_cau_dao`` (``monkeypatch`` tự trả lại) ⇒ không rò trạng thái cầu dao.
"""
import ast
import uuid
from pathlib import Path
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import jwt
import pytest
import pytest_asyncio
import redis.asyncio
from aiobreaker import CircuitBreaker, CircuitBreakerError, CircuitBreakerState
from redis.connection import DefaultParser
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select

from app import database as db_module
from app import models
from app.config import LoiCauHinh, Settings, settings
from app.database import (
    AsyncSessionLocal,
    RedisTarget,
    client_for_key,
    redis_count_failure_or_raise,
    redis_target_for_key,
    safe_redis_get,
    safe_redis_pipeline,
)
from tests.fixtures.redis import (
    get_fake_server,
    register_fake_server_for_url,
    unregister_fake_server_for_url,
)

pytestmark = pytest.mark.security

LOGIN_URL = "/api/auth/login"
CHECK_STATUS_URL = "/api/auth/check-status"
CHANGE_PASSWORD_URL = "/api/auth/change-password"
MAT_KHAU_MOI = "NewSecurePassword!123"

#: URL giả của Redis bảo mật trong test (miền ``.invalid`` — không bao giờ phân giải được; fixture P2 gắn nó với FakeServer
#: RIÊNG). KHÁC ``settings.REDIS_URL`` ⇒ đúng điều kiện "đã tách".
URL_BAO_MAT_THU = "redis://redis-bao-mat-d4b1.invalid:6379/0"

#: Câu R86 đã duyệt (R132 Q7) — viết THẲNG, không lấy từ lớp lỗi (lấy từ nguồn thì đổi nguồn vẫn xanh).
CAU_R86 = "Hệ thống xác thực tạm thời không sẵn sàng. Vui lòng thử lại sau."

#: BẢNG ĐỘC LẬP (kế hoạch D4b §1.1 nhóm A, R132 Q1 + R133-2): họ khoá ĐI SANG Redis bảo mật. KHÔNG lấy từ
#: ``SECURITY_KEY_PREFIXES``: biến thể làm hụt một họ trong nguồn ấy phải làm đỏ đúng ô của họ đó.
#: Mỗi họ một khoá mẫu đúng dạng mã ghi thật; Zalo hai dạng (con trỏ + mã); hai khoá token OA khớp CHÍNH XÁC.
KHOA_BAO_MAT_KE_HOACH = {
    "session": "session:d4b1jti",
    "blacklist": "blacklist:d4b1jti",
    "user_blacklist": "user_blacklist:41",
    "reset_gen": "reset_gen:41",
    "mfa_used": "mfa_used:d4b1jti",
    "totp_used": "totp_used:41",
    "mfa_setup": "mfa_setup:41",
    "mfa_attempts": "mfa_attempts:d4b1user",
    "refresh_fail": "refresh_fail:d4b1user",
    "zalo_con_tro": "zalo_bot:link:user:41",
    "zalo_ma": "zalo_bot:link:AB12CD",
    "zalo_access_token": "zalo:access_token",
    "zalo_refresh_token": "zalo:refresh_token",
}

#: Ở LẠI Redis chung (R132 Q1: bộ đếm do người lạ tạo; R133-2: ``pending_login_notif:`` không còn ai ghi; cache / hạ tầng).
#: Kèm các tên GẦN GIỐNG họ bảo mật (bắt biến thể khớp chuỗi con / thiếu dấu ``:``).
KHOA_CACHE_KE_HOACH = {
    "login_attempts": "login_attempts:d4b1user",
    "account_lockout": "account_lockout:d4b1user",
    "forgot_pw": "rate_limit:forgot_pw:a@example.invalid",
    "mlt": "mlt:0123456789abcdef",
    "cft": "cft:0123456789abcdef",
    "pending_login_notif": "pending_login_notif:41:d4b1jti",
    "notif_cooldown": "notif:cooldown:x",
    "user_inbox": "user_inbox:41",
    "org": "org:all_units_tree",
    "lock": "lock:org_cache_rebuild",
    "zalo_bot_rate": "zalo_bot:webhook_rl:41",
    "socket_workers": "socket:workers",
    "zalo_token_hau_to": "zalo:access_token_x",
    "chua_session_o_giua": "cache:session:41",
    "user_session": "user_session:41",
}


def _loi_oom():
    """``OutOfMemoryError`` dựng bằng CHÍNH bộ đọc lỗi của redis-py từ dòng máy chủ trả (không tự gõ lớp)."""
    return DefaultParser.parse_error("OOM command not allowed when used memory > 'maxmemory'.")


def _breaker_cache_moi() -> CircuitBreaker:
    return CircuitBreaker(fail_max=5, timeout_duration=timedelta(seconds=60))


def _thay_hai_cau_dao(monkeypatch) -> None:
    """MỌI fixture / trợ giúp tách gọi hàm này: thay CẢ cầu dao cache toàn cục lẫn cầu dao bảo mật bằng cầu dao MỚI (đóng,
    đếm 0); ``monkeypatch`` trả lại đối tượng gốc khi ca xong ⇒ lỗi tiêm / OOM của ca này không mở cầu dao của ca sau
    (Codex D4b-1 lượt 1: V5 rò cầu dao ⇒ 8 ERROR ở tệp khác)."""
    monkeypatch.setattr(db_module, "security_redis_breaker", db_module._new_security_redis_breaker())
    monkeypatch.setattr(db_module, "redis_breaker", _breaker_cache_moi())


@pytest_asyncio.fixture
async def hai_redis(monkeypatch, clear_redis_keys):
    """TÁCH THẬT: client bảo mật của ứng dụng = ``from_url(URL_BAO_MAT_THU)`` (FakeServer RIÊNG nhờ P2), cầu dao bảo mật và
    cầu dao cache MỚI (không rò trạng thái sang ca khác). Trả (thô_cache, thô_bảo_mật) — hai client THÔ riêng, mỗi cái đọc
    đúng MỘT server."""
    server_bm = register_fake_server_for_url(URL_BAO_MAT_THU)
    client_bm = redis.asyncio.from_url(URL_BAO_MAT_THU, decode_responses=True)
    monkeypatch.setattr(db_module, "security_redis_client", client_bm)
    _thay_hai_cau_dao(monkeypatch)
    tho_cache = fakeredis.aioredis.FakeRedis(server=get_fake_server(), decode_responses=True)
    tho_bm = fakeredis.aioredis.FakeRedis(server=server_bm, decode_responses=True)
    await tho_bm.flushall()
    try:
        yield tho_cache, tho_bm
    finally:
        await tho_bm.flushall()
        for c in (tho_cache, tho_bm, client_bm):
            await c.aclose()
        unregister_fake_server_for_url(URL_BAO_MAT_THU)


async def _dang_nhap(client, user: dict):
    client.cookies.clear()
    try:
        return await client.post(LOGIN_URL, data={"username": user["username"], "password": user["password"]})
    finally:
        client.cookies.clear()


def _jti(refresh_token: str) -> str:
    return jwt.decode(refresh_token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])["jti"]


async def _dem_hang_phien(user_id: int) -> int:
    """Số hàng ``user_session`` của người dùng — phiên CSDL MỚI, không phải phiên của request."""
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(select(func.count()).select_from(models.UserSession).where(
                models.UserSession.user_id == user_id
            ))
        ).scalar_one()


async def _khoa_theo_mau(tho, mau: str) -> list:
    return sorted(await tho.keys(mau))


# =============================================================================
# D4B-0 — fixture tách server THẬT (P2)
# =============================================================================


async def test_d4b_0_fixture_hai_url_hai_server_that():
    """Ghi qua client URL-1 (chưa đăng ký ⇒ server chung); client URL-2 (đã đăng ký) KHÔNG thấy. Fixture cũ (mọi URL về một
    FakeServer) ⇒ URL-2 thấy giá trị ⇒ ĐỎ."""
    url_1 = "redis://d4b0-mot.invalid:6379/0"
    url_2 = "redis://d4b0-hai.invalid:6379/0"
    register_fake_server_for_url(url_2)
    khoa = "d4b0:%s" % uuid.uuid4().hex
    c1 = redis.asyncio.from_url(url_1, decode_responses=True)
    c2 = redis.asyncio.from_url(url_2, decode_responses=True)
    try:
        await c1.set(khoa, "x", ex=60)
        assert await c1.get(khoa) == "x", "tiền đề: ghi qua URL-1 phải đọc lại được"
        assert await c2.get(khoa) is None, "client URL-2 thấy khoá ghi qua URL-1 — hai URL vẫn chung MỘT FakeServer"
    finally:
        await c1.delete(khoa)
        await c1.aclose()
        await c2.aclose()
        unregister_fake_server_for_url(url_2)


# =============================================================================
# D4B-1 — đăng nhập ghi session: CHỈ sang Redis bảo mật
# =============================================================================


async def test_d4b_1_dang_nhap_ghi_session_chi_sang_redis_bao_mat(client, regular_user_in_db, hai_redis):
    tho_cache, tho_bm = hai_redis
    res = await _dang_nhap(client, regular_user_in_db)
    assert res.status_code == 200, res.text
    jti = _jti(res.cookies.get("refresh_token"))

    o_bao_mat = await tho_bm.get(f"session:{jti}")
    o_cache = await tho_cache.exists(f"session:{jti}")
    assert (o_bao_mat, o_cache) == (str(regular_user_in_db["id"]), 0), (
        "session:{jti} phải CHỈ nằm ở Redis bảo mật: (bảo mật, cache) = (%r, %r)" % (o_bao_mat, o_cache)
    )


# =============================================================================
# D4B-2 — bảng định tuyến (bảng ĐỘC LẬP, mỗi khoá một ô)
# =============================================================================


@pytest.fixture
def tach_bang_doi_tuong(monkeypatch):
    """Tách bằng một đối tượng canh (không cần Redis): ``client_for_key`` trả ĐÚNG đối tượng này ⇔ khoá đi sang bảo mật."""
    canh = object()
    monkeypatch.setattr(db_module, "security_redis_client", canh)
    _thay_hai_cau_dao(monkeypatch)
    return canh


@pytest.mark.parametrize("ho", sorted(KHOA_BAO_MAT_KE_HOACH))
def test_d4b_2_ho_bao_mat_di_sang_redis_bao_mat(tach_bang_doi_tuong, ho):
    khoa = KHOA_BAO_MAT_KE_HOACH[ho]
    assert client_for_key(khoa) is tach_bang_doi_tuong, "%s (%s) không đi sang Redis bảo mật" % (ho, khoa)


@pytest.mark.parametrize("ho", sorted(KHOA_CACHE_KE_HOACH))
def test_d4b_2_khoa_cache_o_lai_redis_chung(tach_bang_doi_tuong, ho):
    khoa = KHOA_CACHE_KE_HOACH[ho]
    assert client_for_key(khoa) is db_module.redis_client, "%s (%s) bị đưa sang Redis bảo mật" % (ho, khoa)


# =============================================================================
# D4B-3 — một lời gọi trộn hai đích ⇒ ValueError, không ghi gì
# =============================================================================


async def test_d4b_3_script_dem_lan_sai_tron_hai_dich_bi_tu_choi(hai_redis):
    """Script đếm lần sai với bộ đếm họ BẢO MẬT (``refresh_fail:``) + khoá họ CACHE (``account_lockout:``) ⇒ ``ValueError``
    TRƯỚC khi chạm Redis: không server nào có khoá."""
    tho_cache, tho_bm = hai_redis
    u = uuid.uuid4().hex[:10]
    with pytest.raises(ValueError, match="hai đích"):
        await redis_count_failure_or_raise(
            f"refresh_fail:{u}", 300, "d4b3", lock_key=f"account_lockout:{u}", max_attempts=5, lock_seconds=900
        )
    co_mat = [k for k in (f"refresh_fail:{u}", f"account_lockout:{u}") for t in (tho_cache, tho_bm) if await t.exists(k)]
    assert co_mat == [], "lời gọi trộn đích vẫn ghi: %r" % co_mat


async def test_d4b_3_pipeline_tron_hai_dich_bi_tu_choi_khong_ghi_gi(hai_redis):
    tho_cache, tho_bm = hai_redis
    u = uuid.uuid4().hex[:10]
    with pytest.raises(ValueError, match="đích khác"):
        async with safe_redis_pipeline(transaction=True, dich=RedisTarget.SECURITY) as pipe:
            pipe.set(f"session:{u}", "1", ex=60)
            pipe.set(f"user_inbox:{u}", "1", ex=60)
            await pipe.execute()
    co_mat = [k for k in (f"session:{u}", f"user_inbox:{u}") for t in (tho_cache, tho_bm) if await t.exists(k)]
    assert co_mat == [], "pipeline trộn đích vẫn ghi: %r" % co_mat


def test_d4b_3_pipeline_bat_buoc_khai_dich():
    """``dich`` không có mặc định: quên khai ⇒ ``TypeError`` ngay lúc gọi (không lặng lẽ chạy trên Redis chung)."""
    with pytest.raises(TypeError):
        safe_redis_pipeline(transaction=True)


# =============================================================================
# D4B-4 — đổi mật khẩu thật: pipeline thu hồi ghi sang Redis bảo mật
# =============================================================================


async def test_d4b_4_doi_mat_khau_ghi_blacklist_sang_redis_bao_mat(client, regular_user_in_db, hai_redis):
    tho_cache, tho_bm = hai_redis
    res = await _dang_nhap(client, regular_user_in_db)
    assert res.status_code == 200, res.text
    access, jti = res.cookies.get("access_token"), _jti(res.cookies.get("refresh_token"))

    client.cookies.clear()
    try:
        doi = await client.post(
            CHANGE_PASSWORD_URL,
            json={"old_password": regular_user_in_db["password"], "new_password": MAT_KHAU_MOI},
            headers={"Cookie": f"access_token={access}"},
        )
    finally:
        client.cookies.clear()
    assert doi.status_code == 204, doi.text

    bm = (await tho_bm.exists(f"blacklist:{jti}"), await tho_bm.exists(f"session:{jti}"))
    cache = await _khoa_theo_mau(tho_cache, "blacklist:*") + await _khoa_theo_mau(tho_cache, "session:*")
    assert (bm, cache) == ((1, 0), []), (
        "sau đổi mật khẩu: Redis bảo mật (blacklist, session) = %r (mong (1, 0)); Redis cache mang khoá phiên %r" % (bm, cache)
    )


# =============================================================================
# D4B-5 — cầu dao tách
# =============================================================================


async def test_d4b_5_cau_dao_cache_mo_request_da_dang_nhap_van_200(client, regular_user_in_db, hai_redis):
    res = await _dang_nhap(client, regular_user_in_db)
    assert res.status_code == 200, res.text
    access = res.cookies.get("access_token")

    async def _get_loi(*args, **kwargs):
        raise RedisConnectionError("tiêm lỗi: Redis cache không trả lời")

    with patch.object(db_module.redis_client, "get", _get_loi):
        for _ in range(5):
            # Lần thứ 5 chạm ngưỡng: aiobreaker MỞ cầu dao và ném ``CircuitBreakerError`` (không phải lỗi kết nối).
            try:
                await safe_redis_get("d4b5:cache")
            except CircuitBreakerError:
                pass
    assert db_module.redis_breaker.current_state == CircuitBreakerState.OPEN, "tiền đề: 5 lỗi kết nối phải MỞ cầu dao cache"

    client.cookies.clear()
    try:
        r = await client.get(CHECK_STATUS_URL, headers={"Cookie": f"access_token={access}"})
    finally:
        client.cookies.clear()
    assert r.status_code == 200, "cầu dao CACHE mở mà request chỉ đọc họ bảo mật bị chặn: %s %s" % (r.status_code, r.text)


# =============================================================================
# D4B-6 — P1: Redis bảo mật từ chối ghi session: lúc đăng nhập
# =============================================================================


@contextmanager
def _redis_bao_mat_tu_choi_ghi_session(client_bm, da_tiem: list):
    """CHỈ lệnh ``SET session:*`` trên client BẢO MẬT nhận ``OutOfMemoryError``; mọi lệnh khác chạy thật."""
    goc = client_bm.set

    async def _set(name, *args, **kwargs):
        if isinstance(name, str) and name.startswith("session:"):
            da_tiem.append(name)
            raise _loi_oom()
        return await goc(name, *args, **kwargs)

    with patch.object(client_bm, "set", _set):
        yield


async def test_d4b_6a_dang_nhap_redis_bao_mat_tu_choi_ghi_tra_503_cau_r86(client, regular_user_in_db, hai_redis):
    da_tiem: list = []
    with _redis_bao_mat_tu_choi_ghi_session(db_module.security_redis_client, da_tiem):
        res = await _dang_nhap(client, regular_user_in_db)
    assert da_tiem, "tiền đề: lệnh ghi session: phải tới Redis bảo mật và bị từ chối"
    body = res.json()
    assert (res.status_code, body.get("error_code"), body.get("detail")) == (503, "AUTH_STATE_UNAVAILABLE", CAU_R86), res.text


async def test_d4b_6b_dang_nhap_bi_tu_choi_khong_hang_phien_khong_cookie(client, regular_user_in_db, hai_redis):
    da_tiem: list = []
    with _redis_bao_mat_tu_choi_ghi_session(db_module.security_redis_client, da_tiem):
        res = await _dang_nhap(client, regular_user_in_db)
    assert da_tiem and res.status_code >= 500, "tiền đề: đăng nhập phải bị từ chối (%s)" % res.status_code
    cookie_token = [
        raw.split("=", 1)[0] for raw in res.headers.get_list("set-cookie")
        if raw.split("=", 1)[0] in ("access_token", "refresh_token") and raw.split("=", 1)[1].split(";", 1)[0]
    ]
    so_hang = await _dem_hang_phien(regular_user_in_db["id"])
    assert (so_hang, cookie_token) == (0, []), "đăng nhập bị từ chối mà vẫn có hàng phiên %d / cookie %r" % (so_hang, cookie_token)


# =============================================================================
# D4B-7 — /health/detailed: chính sách Redis bảo mật
# =============================================================================


class _GhiLog:
    """Đứng thay ``log`` structlog của ``app.database``: ghi (mức, sự kiện), không định dạng gì."""

    def __init__(self):
        self.events = []

    def __getattr__(self, muc):
        def _ghi(event, *args, **kwargs):
            self.events.append((muc, event))

        return _ghi


class _RedisBaoMatGia:
    """Redis bảo mật giả cho ca sức khoẻ: PING trả ``True``, ``INFO memory`` trả chính sách cho trước."""

    def __init__(self, chinh_sach: str):
        self._chinh_sach = chinh_sach

    async def ping(self):
        return True

    async def info(self, section=None):
        return {"maxmemory_policy": self._chinh_sach, "used_memory": 1024}


async def _health_voi_redis_bao_mat(monkeypatch, client_bm):
    from app import main as app_main

    ghi = _GhiLog()
    monkeypatch.setattr(db_module, "security_redis_client", client_bm)
    _thay_hai_cau_dao(monkeypatch)
    with patch.object(db_module, "log", ghi), \
            patch.object(app_main, "run_in_threadpool", AsyncMock(return_value={"w": []})):
        res = await app_main.detailed_health_check(db=AsyncMock())
    return res, ghi.events


EVENT_KHONG_NOEVICTION = "Redis bảo mật KHÔNG ở chế độ noeviction — khoá bảo mật có thể bị đẩy"


async def test_d4b_7_da_tach_chinh_sach_khac_noeviction_log_critical(monkeypatch):
    _, su_kien = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatGia("allkeys-lru"))
    assert ("critical", EVENT_KHONG_NOEVICTION) in su_kien, su_kien


async def test_d4b_7_doi_chung_noeviction_khong_log_critical(monkeypatch):
    _, su_kien = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatGia("noeviction"))
    assert [e for e in su_kien if e[0] == "critical"] == [], su_kien


async def test_d4b_7_chua_tach_chi_info_khong_critical(monkeypatch):
    _, su_kien = await _health_voi_redis_bao_mat(monkeypatch, None)
    assert [e for e in su_kien if e[0] == "critical"] == [] and any(
        m == "info" and "chưa tách" in e for m, e in su_kien
    ), su_kien


async def test_d4b_7_than_phan_hoi_cong_khai_khong_doi(monkeypatch):
    """R102: thân ``/health/detailed`` vẫn ĐÚNG bốn khoá, mỗi khoá chỉ ``status`` — kể cả khi đã tách."""
    res, _ = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatGia("allkeys-lru"))
    import json

    body = json.loads(res.body)
    assert {k: sorted(v) for k, v in body.items()} == {
        k: ["status"] for k in ("api", "database", "redis_cache", "celery_broker")
    }, body


# =============================================================================
# D4B-8 — cấu hình production
# =============================================================================


def _prod_hop_le(monkeypatch):
    """Mọi phép kiểm production đều qua, TLS Redis bật kiểm (không cờ mạng nội bộ), ba URL Redis cũ đều ``rediss://``."""
    from cryptography.fernet import Fernet

    for ten, gia_tri in {
        "APP_ENV": "production",
        "SECRET_KEY": "s" * 40,
        "JWT_SECRET_KEY": "j" * 40,
        "DEVICE_FINGERPRINT_SALT": "real-salt-value",
        "LOG_LEVEL": "INFO",
        "DATABASE_URL": "postgresql+asyncpg://u:p@remote/db?sslmode=require",
        "ALLOW_DOCKER_INTERNAL_NETWORK": False,
        "FRONTEND_URL": "https://app.prod",
        "PUBLIC_BACKEND_URL": "https://backend.prod",
        "MFA_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "MFA_BACKUP_CODE_PEPPER": settings.MFA_BACKUP_CODE_PEPPER or "pepper-d4b8",
        "REDIS_URL": "rediss://redis.prod:6379/1",
        "CELERY_BROKER_URL": "rediss://redis.prod:6379/2",
        "CELERY_RESULT_BACKEND_URL": "rediss://redis.prod:6379/3",
        "SECURITY_REDIS_URL": "rediss://redis-security.prod:6379/0",
    }.items():
        monkeypatch.setattr(settings, ten, gia_tri)


def test_d4b_8_security_redis_url_khong_tls_bi_tu_choi(monkeypatch):
    _prod_hop_le(monkeypatch)
    monkeypatch.setattr(settings, "SECURITY_REDIS_URL", "redis://redis-security:6379/0")
    with pytest.raises(LoiCauHinh, match="SECURITY_REDIS_URL"):
        settings._validate_production_secrets()


def test_d4b_8_doi_chung_security_redis_url_tls_qua(monkeypatch):
    _prod_hop_le(monkeypatch)
    settings._validate_production_secrets()  # không ném


# =============================================================================
# D4B-9 — mặc định no-op
# =============================================================================


def test_d4b_9_thieu_security_redis_url_bang_redis_url(monkeypatch):
    monkeypatch.delenv("SECURITY_REDIS_URL", raising=False)
    s = Settings(REDIS_URL="redis://d4b9-redis.invalid:6379/1")
    assert s.SECURITY_REDIS_URL == "redis://d4b9-redis.invalid:6379/1"


def test_d4b_9_security_redis_url_rong_bang_redis_url(monkeypatch):
    monkeypatch.delenv("SECURITY_REDIS_URL", raising=False)
    s = Settings(REDIS_URL="redis://d4b9-redis.invalid:6379/1", SECURITY_REDIS_URL="  ")
    assert s.SECURITY_REDIS_URL == "redis://d4b9-redis.invalid:6379/1"


def test_d4b_9_moi_truong_hai_url_trung_khoa_bao_mat_ve_redis_chung():
    """Hai URL trùng (môi trường test = production trước D4c) ⇒ KHÔNG dựng client riêng; khoá bảo mật đi ĐÚNG
    ``redis_client`` + ``redis_breaker`` (đối tượng toàn cục lúc gọi) ⇒ hành vi không đổi."""
    assert settings.SECURITY_REDIS_URL == settings.REDIS_URL, "tiền đề: môi trường test chưa tách"
    client, breaker = db_module._client_and_breaker(redis_target_for_key("session:x"))
    assert (db_module.security_redis_client, client, breaker) == (None, db_module.redis_client, db_module.redis_breaker)


# =============================================================================
# D4B-12 — định tuyến theo TỪNG hàm bọc công khai (Codex D4b-1 lượt 1, K4)
# =============================================================================
# D4B-2 chỉ hỏi bảng định tuyến (``client_for_key``); một hàm bọc tự chọn client CỨNG (vd. ``safe_redis_set`` gọi
# ``_client_and_breaker(RedisTarget.CACHE)``) lọt qua nó và qua cả bộ cũ (môi trường cũ chưa tách ⇒ hai đích một client).
# Ở đây mỗi hàm bọc được GỌI THẬT ở chế độ ĐÃ TÁCH (``hai_redis``: hai FakeServer) và tác động được đo bằng client THÔ trên
# TỪNG server: ``(đích thấy, nơi kia thấy)`` phải là ``(True, False)``.
#
# Khoá họ bảo mật dùng ``blacklist:`` cho MỌI hàm (họ chưa biến thể nào khác đụng tới — D4B-12 không lẫn với V1 ``session:`` /
# V2 ``totp_used:``); khoá cache dùng họ ``d4b12:``. Hàm trả về MỘT bộ hai bool; seed cả hai server bằng giá trị KHÁC nhau
# khi phép đo là đọc, để "đọc nhầm server" ra giá trị của server kia chứ không ra ``None`` mơ hồ.


async def _qs_doc(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "D", ex=600)
    await khac.set(k, "K", ex=600)
    r = await goi(k)
    return (r == "D", r == "K")


async def _qs_ton_tai(goi, k, dich, khac, muc_tieu):
    k1, k2 = k + "-1", k + "-2"
    await dich.set(k1, "1", ex=600)
    await khac.set(k2, "1", ex=600)
    return (bool(await goi(k1)), bool(await goi(k2)))


async def _qs_ghi(goi, k, dich, khac, muc_tieu):
    await goi(k)
    return (bool(await dich.exists(k)), bool(await khac.exists(k)))


async def _qs_xoa(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "D", ex=600)
    await khac.set(k, "K", ex=600)
    await goi(k)
    return (not await dich.exists(k), not await khac.exists(k))


async def _qs_ttl(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "D", ex=1000)
    await khac.set(k, "K", ex=5000)
    r = await goi(k)
    return (0 < r <= 1000, r > 1000)


async def _qs_lrange(goi, k, dich, khac, muc_tieu):
    await dich.rpush(k, "D")
    await khac.rpush(k, "K")
    r = await goi(k)
    return ("D" in r, "K" in r)


async def _qs_ltrim(goi, k, dich, khac, muc_tieu):
    await dich.rpush(k, "a", "b", "c")
    await khac.rpush(k, "a", "b", "c")
    await goi(k)
    return (await dich.llen(k) == 1, await khac.llen(k) == 1)


async def _qs_expire(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "D")
    await khac.set(k, "K")
    await goi(k)
    return (await dich.ttl(k) > 0, await khac.ttl(k) > 0)


async def _qs_so_va_ghi_de(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "cu", ex=600)
    await khac.set(k, "cu", ex=600)
    await goi(k)
    return (await dich.get(k) == "moi", await khac.get(k) == "moi")


async def _qs_tra_lan_dem(goi, k, dich, khac, muc_tieu):
    await dich.set(k, "3", ex=600)
    await khac.set(k, "3", ex=600)
    await goi(k)
    return (await dich.get(k) == "2", await khac.get(k) == "2")


async def _qs_doi_ma(goi, k, dich, khac, muc_tieu):
    """Con trỏ, mã và tiền tố mã đều cùng họ với ``k`` (cùng đích) — hàm bọc nhận ba khoá."""
    await db_module.redis_swap_link_code_or_raise(k + "-p", k + ":AB12CD", "AB12CD", "41", 600, k + ":", "d4b12")
    return (bool(await dich.exists(k + "-p")), bool(await khac.exists(k + "-p")))


async def _qs_pipeline(goi, k, dich, khac, muc_tieu):
    async with db_module.safe_redis_pipeline(transaction=True, dich=muc_tieu) as pipe:
        pipe.set(k, "1", ex=600)
        await pipe.execute()
    return (bool(await dich.exists(k)), bool(await khac.exists(k)))


async def _qs_khoa_phan_tan(goi, k, dich, khac, muc_tieu):
    khoa = f"lock:{k}"
    async with db_module.redis_distributed_lock(k, timeout=30):
        return (bool(await dich.exists(khoa)), bool(await khac.exists(khoa)))


#: BẢNG hàm bọc công khai nhận khoá của ``app/database.py`` → (cách đo, lời gọi). Lời gọi lấy hàm qua ``getattr`` LÚC GỌI
#: (đổi tên hàm ⇒ ``AttributeError``, không lặng lẽ đo hàm khác). Ca tĩnh ``test_d4b_12_bang_ham_boc_du_moi_ham_nhan_khoa``
#: buộc bảng này trùng danh sách liệt kê BẰNG MÁY.
QUAN_SAT_HAM_BOC = {
    "safe_redis_get": (_qs_doc, lambda k: db_module.safe_redis_get(k)),
    "safe_redis_exists": (_qs_ton_tai, lambda k: db_module.safe_redis_exists(k)),
    "safe_redis_set": (_qs_ghi, lambda k: db_module.safe_redis_set(k, "1", ex=600)),
    "safe_redis_delete": (_qs_xoa, lambda k: db_module.safe_redis_delete(k)),
    "safe_redis_getdel": (_qs_doc, lambda k: db_module.safe_redis_getdel(k)),
    "safe_redis_lpush": (_qs_ghi, lambda k: db_module.safe_redis_lpush(k, "x")),
    "safe_redis_ltrim": (_qs_ltrim, lambda k: db_module.safe_redis_ltrim(k, 0, 0)),
    "safe_redis_lrange": (_qs_lrange, lambda k: db_module.safe_redis_lrange(k, 0, -1)),
    "safe_redis_ttl": (_qs_ttl, lambda k: db_module.safe_redis_ttl(k)),
    "safe_redis_expire": (_qs_expire, lambda k: db_module.safe_redis_expire(k, 500)),
    "safe_redis_incr": (_qs_ghi, lambda k: db_module.safe_redis_incr(k)),
    "safe_redis_khoa_ton_tai": (_qs_ton_tai, lambda k: db_module.safe_redis_khoa_ton_tai(k, "d4b12")),
    "safe_redis_reserve_attempt": (_qs_ghi, lambda k: db_module.safe_redis_reserve_attempt(k, 300, 5)),
    "safe_redis_consume_totp_counter": (_qs_ghi, lambda k: db_module.safe_redis_consume_totp_counter(k, 5, 60)),
    "safe_redis_claim_once": (_qs_ghi, lambda k: db_module.safe_redis_claim_once(k, "1", 60)),
    "redis_get_or_raise": (_qs_doc, lambda k: db_module.redis_get_or_raise(k, "d4b12")),
    "redis_exists_or_raise": (_qs_ton_tai, lambda k: db_module.redis_exists_or_raise(k, "d4b12")),
    "redis_ttl_or_raise": (_qs_ttl, lambda k: db_module.redis_ttl_or_raise(k, "d4b12")),
    "redis_set_or_raise": (_qs_ghi, lambda k: db_module.redis_set_or_raise(k, "1", 600, "d4b12")),
    "redis_delete_or_raise": (_qs_xoa, lambda k: db_module.redis_delete_or_raise(k, "d4b12")),
    "redis_compare_and_set_or_raise": (
        _qs_so_va_ghi_de, lambda k: db_module.redis_compare_and_set_or_raise(k, "cu", "moi", 600, "d4b12"),
    ),
    "redis_swap_link_code_or_raise": (_qs_doi_ma, None),
    "redis_count_failure_or_raise": (_qs_ghi, lambda k: db_module.redis_count_failure_or_raise(k, 300, "d4b12")),
    "redis_fixed_window_incr_or_raise": (_qs_ghi, lambda k: db_module.redis_fixed_window_incr_or_raise(k, 60, "d4b12")),
    "redis_fixed_window_refund_or_raise": (
        _qs_tra_lan_dem, lambda k: db_module.redis_fixed_window_refund_or_raise(k, "d4b12"),
    ),
    "safe_redis_pipeline": (_qs_pipeline, None),
    "redis_distributed_lock": (_qs_khoa_phan_tan, None),
}

#: Hàm chỉ đo được ở MỘT hướng (khoá do hàm tự dựng, nơi gọi không chọn được họ): ``redis_distributed_lock`` luôn ghi
#: ``lock:{tên}`` — họ cache.
CHI_HUONG_CACHE = {"redis_distributed_lock"}

#: Hàm công khai của ``database.py`` mà phép liệt kê tĩnh bắt được (nhận khoá / chạm client / gọi bộ định tuyến) nhưng KHÔNG
#: phải hàm bọc ghi / đọc theo khoá — kèm lý do. Thêm hàm vào đây = khẳng định nó không gửi lệnh theo khoá nào.
KHONG_PHAI_HAM_BOC_THEO_KHOA = {
    "get_redis": "trả client CACHE thô cho nơi gọi cũ (khoá tĩnh D4B-11a canh nơi dùng client thô)",
    "is_security_key": "vị từ thuần, không gọi Redis",
    "is_admin_cache_protected_key": "vị từ thuần, không gọi Redis",
    "is_security_redis_separate": "chỉ đọc biến toàn cục, không gọi Redis",
    "redis_target_for_key": "chính bảng định tuyến (D4B-2 đo), không gọi Redis",
    "client_for_key": "chính bộ định tuyến (D4B-2 đo), không gọi Redis",
    "safe_redis_ping": "PING Redis chung, không khoá",
    "check_security_redis": "PING + INFO Redis bảo mật, không khoá (D4B-7 / D4B-13 đo)",
}

CAP_HAM_BOC_HUONG = [
    (ten, huong)
    for ten in sorted(QUAN_SAT_HAM_BOC)
    for huong in ("bao_mat", "cache")
    if not (huong == "bao_mat" and ten in CHI_HUONG_CACHE)
]


@pytest.mark.parametrize("ten,huong", CAP_HAM_BOC_HUONG, ids=[f"{t}-{h}" for t, h in CAP_HAM_BOC_HUONG])
async def test_d4b_12_ham_boc_dinh_tuyen_dung_dich(hai_redis, ten, huong):
    tho_cache, tho_bm = hai_redis
    duoi = uuid.uuid4().hex[:8]
    if huong == "bao_mat":
        k, dich, khac, muc_tieu = f"blacklist:d4b12-{ten}-{duoi}", tho_bm, tho_cache, RedisTarget.SECURITY
    else:
        k, dich, khac, muc_tieu = f"d4b12:{ten}:{duoi}", tho_cache, tho_bm, RedisTarget.CACHE
    do, goi = QUAN_SAT_HAM_BOC[ten]
    quan_sat = await do(goi, k, dich, khac, muc_tieu)
    assert quan_sat == (True, False), (
        "%s với khoá %s: (Redis %s thấy, Redis kia thấy) = %r — mong (True, False)" % (ten, huong, huong, quan_sat)
    )


def _liet_ke_ham_cong_khai_nhan_khoa() -> set:
    """Hàm công khai (không ``_`` đầu) cấp module của ``app/database.py`` mà: có tham số ``key`` / ``*_key`` / ``lock_name``,
    HOẶC gọi một bộ định tuyến nội bộ, HOẶC chạm tên client toàn cục."""
    cay = ast.parse(Path(db_module.__file__).read_text(encoding="utf-8"))
    noi_bo = {"_call_routed", "_call_or_raise_unavailable", "_route", "_client_and_breaker"}
    ten_client = {"redis_client", "security_redis_client"}
    tim = set()
    for n in cay.body:
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) or n.name.startswith("_"):
            continue
        tham_so = [a.arg for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs]
        if n.args.vararg:
            tham_so.append(n.args.vararg.arg)
        nhan_khoa = any(p == "key" or p.endswith("_key") or p == "lock_name" for p in tham_so)
        goi_noi_bo = any(
            isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in noi_bo for c in ast.walk(n)
        )
        cham_client = any(isinstance(x, ast.Name) and x.id in ten_client for x in ast.walk(n))
        if nhan_khoa or goi_noi_bo or cham_client:
            tim.add(n.name)
    return tim


def test_d4b_12_bang_ham_boc_du_moi_ham_nhan_khoa():
    """Hàm bọc MỚI nhận khoá mà không vào ``QUAN_SAT_HAM_BOC`` (và không được loại trừ có lý do) ⇒ ĐỎ: không hàm nào thoát
    phép đo định tuyến D4B-12."""
    tim = _liet_ke_ham_cong_khai_nhan_khoa()
    khai = set(QUAN_SAT_HAM_BOC) | set(KHONG_PHAI_HAM_BOC_THEO_KHOA)
    assert (sorted(tim - khai), sorted(khai - tim)) == ([], []), (
        "(có trong database.py mà chưa khai, khai mà không còn trong database.py) = %r" % ((sorted(tim - khai), sorted(khai - tim)),)
    )


# =============================================================================
# D4B-13 — /health/detailed: Redis bảo mật (đã tách) không trả lời (Q5; main.py nhánh 2b)
# =============================================================================
# Q5 (owner chấp nhận gộp): thân phản hồi KHÔNG thêm khoá (R102) ⇒ Redis bảo mật không trả lời hiện ra ở ``redis_cache``
# = ``down`` VÀ mã 503. Hai bất biến, hai ca (bỏ RIÊNG một trong hai dòng của nhánh ⇒ đúng một ca đỏ). Ca 13c là đối chứng:
# cùng môi trường (CSDL / Celery giả trả lời, Redis chung FakeRedis sống) mà Redis bảo mật sống ⇒ 200 + ``up`` — chứng minh
# 503 / ``down`` của 13a / 13b là do Redis bảo mật, không do phụ thuộc khác.


class _RedisBaoMatKhongTraLoi:
    """Redis bảo mật giả mà mọi lệnh đều mất kết nối (lớp lỗi THẬT của redis-py)."""

    async def ping(self):
        raise RedisConnectionError("tiêm lỗi: Redis bảo mật không trả lời")

    async def info(self, section=None):
        raise RedisConnectionError("tiêm lỗi: Redis bảo mật không trả lời")


def _than(res) -> dict:
    import json

    return json.loads(res.body)


async def test_d4b_13a_redis_bao_mat_khong_tra_loi_redis_cache_down(monkeypatch):
    res, _ = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatKhongTraLoi())
    assert _than(res)["redis_cache"] == {"status": "down"}, res.body


async def test_d4b_13b_redis_bao_mat_khong_tra_loi_tra_503(monkeypatch):
    res, _ = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatKhongTraLoi())
    assert res.status_code == 503, (res.status_code, res.body)


async def test_d4b_13c_doi_chung_redis_bao_mat_song_200_up(monkeypatch):
    res, _ = await _health_voi_redis_bao_mat(monkeypatch, _RedisBaoMatGia("noeviction"))
    assert (res.status_code, _than(res)["redis_cache"]) == (200, {"status": "up"}), res.body
