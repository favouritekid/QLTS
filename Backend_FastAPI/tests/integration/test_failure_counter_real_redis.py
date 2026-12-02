"""Gói D lượt D2 — bộ đếm nguyên tử chạy trên REDIS THẬT (D2-1, D2-5 đua; D2-3r, D2-8r hành vi script).

Vì sao tệp này tồn tại: toàn bộ pytest còn lại chạy trên FakeRedis (``tests/fixtures/redis.py`` thay
``redis.asyncio.from_url`` TRƯỚC khi app được import). ``lupa`` chỉ là trình chạy Lua cho fakeredis — không phải bằng
chứng rằng script chạy đúng trên Redis thật, và một cuộc ĐUA trên FakeRedis trong cùng vòng sự kiện không chứng minh
được gì về tính nguyên tử dưới tải đồng thời thật (kế hoạch bản 3.1 §4 D2: "Ca đua không tin fakeredis").

- **D2-1** (B-D2a, R5): 20 lần sai mật khẩu ĐỒNG THỜI qua ``AccountLockoutService.record_failed_attempt`` (hàm sản
  phẩm, ngưỡng nâng lên để không khoá) ⇒ ``login_attempts:u`` = 20. Cách cũ GET → +1 → SET: các lượt cùng đọc n, cùng
  ghi n+1 ⇒ đếm hụt.
- **D2-5** (B-D2a, R2): như D2-1 cho ``refresh_fail`` qua ``routers.auth._count_refresh_failure`` (hàm sản phẩm).
- **D2-3r** (B-D2c): lượt chạm ngưỡng trên Redis thật ⇒ khoá có hạn ≈ thời lượng khoá VÀ bộ đếm vắng (cùng script).
- **D2-8r** (B-D2b, R109): helper cửa sổ cố định trên khoá có sẵn KHÔNG hạn ⇒ có hạn dương sau một lần đếm.

Khách hàng Redis dựng bằng callable GỐC lưu trước lúc patch (cùng khuôn ``test_mfa_reservation_real_redis.py``,
``test_reset_gen_tombstone_real_redis.py``) ⇒ kết nối thật tới server thật. Không tới được ⇒ ĐỎ, không skip: "không đo
được" không phải "đạt". Thông báo lỗi KHÔNG mang URL / thông điệp ngoại lệ (``REDIS_URL`` có thể chứa mật khẩu).

Nhẹ có chủ ý (lát 2a sát trần, nợ 60): 4 ca, mỗi ca vài chục lệnh Redis, không HTTP, không CSDL, không bcrypt — ước
dưới 1 giây cả tệp.

An toàn: khoá riêng có UUID, xoá trong ``finally``. KHÔNG ``FLUSHDB``.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from app import database as db_mod
from app.config import settings
from tests.fixtures.redis import _original_from_url_async

pytestmark = pytest.mark.asyncio

#: Số lượt đồng thời của hai ca đua. 20 ≫ 1: GET → +1 → SET trên Redis thật đếm hụt gần như chắc chắn.
SO_LUOT_DUA = 20


def _redis_url() -> str:
    """URL Redis thật. CI Tier 2 dựng redis:7-alpine ở localhost:6379."""
    return os.getenv("REDIS_URL") or "redis://localhost:6379/0"


@pytest_asyncio.fixture
async def redis_that():
    try:
        client = _original_from_url_async(_redis_url(), decode_responses=True)
    except Exception as exc:  # pragma: no cover - lỗi cấu hình
        pytest.fail(f"Không dựng được client Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    assert "fakeredis" not in (type(client).__module__ or ""), "client vẫn là FakeRedis — ca mất ý nghĩa"
    try:
        assert await client.ping() is True
        info = await client.info("server")
    except Exception as exc:
        await client.aclose()
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    assert info.get("redis_version"), "INFO không trả redis_version — không phải server thật"
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def breaker_sach():
    """Breaker singleton sạch TRƯỚC và SAU ca (một ca đỏ không được để breaker MỞ rò sang ca khác)."""
    breaker = db_mod.redis_breaker

    def _dat_lai():
        breaker.close()
        breaker._state_storage.reset_counter()
        breaker._state_storage.opened_at = None

    _dat_lai()
    try:
        yield breaker
    finally:
        _dat_lai()


@pytest_asyncio.fixture
async def app_tren_redis_that(redis_that, breaker_sach, monkeypatch):
    """Trỏ ``app.database.redis_client`` (mọi helper sản phẩm đọc nó lúc gọi) vào Redis THẬT cho riêng ca này."""
    monkeypatch.setattr(db_mod, "redis_client", redis_that)
    return redis_that


def _ten_moi() -> str:
    return f"d2itest_{uuid.uuid4().hex}"


async def test_d2_1_dang_nhap_sai_dong_thoi_dem_du_tung_lan(app_tren_redis_that, monkeypatch):
    """D2-1 (B-D2a) — ``SO_LUOT_DUA`` lần sai ĐỒNG THỜI ⇒ ``login_attempts:u`` = ``SO_LUOT_DUA`` (đọc bằng client riêng)."""
    from app.security.account_lockout import AccountLockoutService

    monkeypatch.setattr(settings, "ACCOUNT_LOCKOUT_MAX_ATTEMPTS", 10_000)  # không chạm ngưỡng: chỉ đo phép ĐẾM
    u = _ten_moi()
    khoa_dem, khoa_khoa = f"login_attempts:{u}", f"account_lockout:{u}"
    try:
        ket_qua = await asyncio.gather(
            *(
                AccountLockoutService.record_failed_attempt(
                    db=AsyncMock(), username=u, ip_address="203.0.113.7", fail_closed=True
                )
                for _ in range(SO_LUOT_DUA)
            )
        )

        assert ket_qua == [False] * SO_LUOT_DUA, "tiền đề: không lượt nào được khoá (ngưỡng đã nâng)"
        assert await app_tren_redis_that.get(khoa_dem) == str(SO_LUOT_DUA)
    finally:
        await app_tren_redis_that.delete(khoa_dem, khoa_khoa)


async def test_d2_5_lam_moi_sai_dong_thoi_dem_du_tung_lan(app_tren_redis_that):
    """D2-5 (B-D2a, R2) — ``SO_LUOT_DUA`` lượt làm mới bị từ chối ĐỒNG THỜI ⇒ ``refresh_fail:u`` = ``SO_LUOT_DUA``."""
    from app.routers import auth as auth_router

    u = _ten_moi()
    khoa = f"refresh_fail:{u}"
    try:
        dem = await asyncio.gather(*(auth_router._count_refresh_failure(u) for _ in range(SO_LUOT_DUA)))

        assert None not in dem, f"tiền đề: có lượt không đếm được trên Redis thật: {dem}"
        assert await app_tren_redis_that.get(khoa) == str(SO_LUOT_DUA)
    finally:
        await app_tren_redis_that.delete(khoa)


async def test_d2_3r_cham_nguong_tren_redis_that_dat_khoa_va_xoa_bo_dem(app_tren_redis_that):
    """D2-3r (B-D2c) — bộ đếm ở ``MAX - 1``, thêm một lần sai ⇒ ``account_lockout:u`` có hạn ≈ thời lượng khoá VÀ
    ``login_attempts:u`` vắng (đặt khoá + xoá bộ đếm trong CÙNG script, trên Redis thật)."""
    from app.security.account_lockout import AccountLockoutService

    u = _ten_moi()
    khoa_dem, khoa_khoa = f"login_attempts:{u}", f"account_lockout:{u}"
    han_khoa = settings.ACCOUNT_LOCKOUT_DURATION_MINUTES * 60
    try:
        await app_tren_redis_that.set(khoa_dem, str(settings.ACCOUNT_LOCKOUT_MAX_ATTEMPTS - 1), ex=1800)

        db = MagicMock(commit=AsyncMock(), rollback=AsyncMock())  # hàng nhật ký khoá: không cần CSDL thật ở ca này
        da_khoa = await AccountLockoutService.record_failed_attempt(
            db=db, username=u, ip_address="203.0.113.7", fail_closed=True
        )

        ttl_khoa = await app_tren_redis_that.ttl(khoa_khoa)
        assert (da_khoa, await app_tren_redis_that.exists(khoa_dem)) == (True, 0), ttl_khoa
        assert han_khoa - 5 <= ttl_khoa <= han_khoa, ttl_khoa
    finally:
        await app_tren_redis_that.delete(khoa_dem, khoa_khoa)


async def test_d2_8r_cua_so_co_dinh_chua_khoa_khong_han_tren_redis_that(app_tren_redis_that):
    """D2-8r (B-D2b, R109) — khoá đếm có sẵn KHÔNG hạn (``TTL -1``: ``EXPIRE`` lần đầu từng hỏng) ⇒ một lần đếm qua
    ``redis_fixed_window_incr_or_raise`` ⇒ hạn dương ≤ cửa sổ, số đếm tiếp tục (không đếm lại từ 0)."""
    khoa = f"zalo_bot:webhook_rl:{_ten_moi()}"
    try:
        await app_tren_redis_that.set(khoa, "3")
        assert await app_tren_redis_that.ttl(khoa) == -1, "tiền đề: khoá không hạn"

        dem = await db_mod.redis_fixed_window_incr_or_raise(khoa, 60, "d2.itest")

        assert dem.count == 4, "tiền đề: đếm tiếp từ giá trị cũ (không đếm lại từ 0)"
        assert 0 < await app_tren_redis_that.ttl(khoa) <= 60
    finally:
        await app_tren_redis_that.delete(khoa)
