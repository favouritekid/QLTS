"""S-IP — bộ đếm kết nối socket trên REDIS THẬT, qua chuỗi THẬT của một lượt bắt tay (kế hoạch bản 1 §D, sửa vòng 1 5.1,
sửa vòng 2 5.1: IP-I1a, IP-I1b, IP-I2, IP-I3, IP-I4).

Chuỗi: scope ASGI (đầu kia TCP = container nginx) → ``uvicorn.middleware.proxy_headers.ProxyHeadersMiddleware``
(``trusted_hosts="*"``, như ``forwarded_allow_ips="*"`` của Gunicorn) → ``engineio.async_drivers.asgi.translate_request``
→ handler ``socket_manager.connect`` THẬT. Không token ⇒ lượt đã QUA bộ đếm thì bị từ chối vì xác thực ("được đếm"); lượt
vượt trần bị từ chối vì giới hạn ("bị chặn").

Giới hạn BẬT: script Lua thật nạp vào Redis thật (callable gốc lưu trước lúc vá FakeRedis — ``tests/fixtures/redis.py``),
trần 2 lượt / phút, ``APP_ENV`` khác ``development`` (development bỏ qua giới hạn). Khoá nginx–máy chủ SINH lúc chạy.
Mỗi ca: lượt bị chặn ở lần thứ 3 của cùng bộ đếm là ĐỐI CHỨNG DƯƠNG (giới hạn đang bật) — điều kiện hợp lệ, không phải bất
biến thứ hai.

An toàn: chỉ khoá ``socket_rate_limit:*`` (họ khoá của chính bộ đếm này), xoá TRƯỚC và SAU mỗi ca. KHÔNG ``FLUSHDB``.
Không tới được Redis ⇒ ĐỎ, không skip. Thông báo lỗi không mang URL.
"""
from __future__ import annotations

import os
import secrets
from unittest.mock import patch

import pytest
import pytest_asyncio
from engineio.async_drivers.asgi import translate_request
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import socket_manager as sm
from tests.fixtures.redis import _original_from_url_async

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TIEN_TO = "socket_rate_limit:"
TRAN = 2
#: Đầu kia TCP mà backend thấy sau nginx (mạng Docker) — không phải địa chỉ người dùng.
NGINX_PEER = ("172.18.0.5", 40000)
DUOC_DEM, BI_CHAN = "duoc_dem", "bi_chan"
BA_LUOT_CUNG_BO_DEM = [DUOC_DEM, DUOC_DEM, BI_CHAN]


def _url() -> str:
    url = os.getenv("REDIS_URL")
    if not url:
        pytest.fail("Thiếu REDIS_URL — ca S-IP cần Redis THẬT (service redis của CI). Không skip: không đo được không phải đạt.")
    return url


async def _xoa_bo_dem(r) -> None:
    async for k in r.scan_iter(match=TIEN_TO + "*"):
        await r.delete(k)


async def _bo_dem(r) -> dict:
    """``{bộ đếm: giá trị}`` của mọi khoá ``socket_rate_limit:*`` trên Redis thật."""
    ra = {}
    async for k in r.scan_iter(match=TIEN_TO + "*"):
        ra[k[len(TIEN_TO):]] = await r.get(k)
    return ra


@pytest_asyncio.fixture
async def gioi_han_that():
    try:
        r = _original_from_url_async(_url(), decode_responses=True)
    except Exception as exc:  # pragma: no cover - lỗi cấu hình
        pytest.fail(f"Không dựng được client Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    assert "fakeredis" not in (type(r).__module__ or ""), "HẠ TẦNG: client vẫn là FakeRedis — ca mất ý nghĩa"
    try:
        assert await r.ping() is True
    except Exception as exc:
        await r.aclose()
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    khoa = secrets.token_hex(32)
    cong = sm.SocketEnforcementGate()
    cong.open(0.0)  # cổng mở: ca canh bộ đếm, không canh cổng cưỡng chế
    await _xoa_bo_dem(r)
    try:
        with patch.object(sm, "redis_client", r), \
                patch.object(sm, "RATE_LIMIT_SCRIPT_SHA", None), \
                patch.object(sm.settings, "SOCKET_MAX_CONN_PER_MINUTE", TRAN), \
                patch.object(sm.settings, "APP_ENV", "test"), \
                patch.object(sm.settings, "SOCKET_PROXY_KEY", khoa), \
                patch.object(sm, "_socket_gate", cong):
            await sm.load_rate_limit_script()
            assert sm.RATE_LIMIT_SCRIPT_SHA, "HẠ TẦNG: không nạp được script Lua giới hạn vào Redis thật"
            yield r, khoa
    finally:
        await _xoa_bo_dem(r)
        await r.aclose()


async def _environ_that(headers: dict) -> dict:
    """``environ`` mà handler ``connect`` nhận cho MỘT lượt bắt tay polling mang ``headers`` (đi qua chuỗi thật)."""
    bat = {}

    async def _ung_dung(scope, receive, send):
        bat["environ"] = await translate_request(scope, receive, send)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/socket.io/",
        "raw_path": b"/socket.io/",
        "root_path": "",
        "query_string": b"EIO=4&transport=polling",
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        "client": NGINX_PEER,
        "server": ("backend", 8000),
    }

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message):
        return None

    await ProxyHeadersMiddleware(_ung_dung, trusted_hosts="*")(scope, _receive, _send)
    assert "environ" in bat, "HẠ TẦNG: translate_request không trả environ"
    return bat["environ"]


async def _mot_luot(headers: dict) -> str:
    """MỘT lượt bắt tay tới ``connect`` thật: ``"bi_chan"`` (vượt trần) hay ``"duoc_dem"`` (qua bộ đếm, rồi bị từ chối vì
    không token). Lý do khác (cổng đóng, lỗi lạ) trả nguyên văn để ca ĐỎ đúng chỗ, không bị đọc nhầm thành "được đếm"."""
    environ = await _environ_that(headers)
    try:
        await sm.connect("sid-" + secrets.token_hex(4), environ, None)
    except Exception as exc:
        thong_diep = str((getattr(exc, "error_args", None) or {}).get("message") or exc)
        if "Rate limit exceeded" in thong_diep:
            return BI_CHAN
        if "Authentication failed" in thong_diep:
            return DUOC_DEM
        return "khac:%s:%s" % (type(exc).__name__, thong_diep[:80])
    return "vao_khong_token"  # không được xảy ra: không token thì không vào


async def test_ip_i1a_nguon_b_van_vao_khi_nguon_a_bi_chan(gioi_han_that):
    """IP-1: hai người dùng sau CÙNG một nginx (khoá khớp, ``X-Real-IP`` khác nhau) có hai bộ đếm — A vượt trần thì B vẫn
    vào. Trước S-IP mọi lượt bắt tay chung một bộ đếm (P-X1: trường địa chỉ WSGI cố định)."""
    _, khoa = gioi_han_that
    nguon_a = {"x-real-ip": "203.0.113.10", "x-qlts-proxy-key": khoa}
    nguon_b = {"x-real-ip": "203.0.113.20", "x-qlts-proxy-key": khoa}
    kq_a = [await _mot_luot(nguon_a) for _ in range(3)]
    assert kq_a == BA_LUOT_CUNG_BO_DEM, "HẠ TẦNG: giới hạn không bật — đối chứng dương hỏng: %s" % kq_a
    assert await _mot_luot(nguon_b) == DUOC_DEM


async def test_ip_i1b_bo_dem_la_dia_chi_nginx_do(gioi_han_that):
    """IP-2: bộ đếm Redis đúng là địa chỉ nginx đo — A = 3, B = 1, không khoá nào khác (không ``127.0.0.1``, không bộ đếm
    chung)."""
    r, khoa = gioi_han_that
    for _ in range(3):
        await _mot_luot({"x-real-ip": "203.0.113.10", "x-qlts-proxy-key": khoa})
    await _mot_luot({"x-real-ip": "203.0.113.20", "x-qlts-proxy-key": khoa})
    assert await _bo_dem(r) == {"203.0.113.10": "3", "203.0.113.20": "1"}


async def test_ip_i2_x_forwarded_for_client_tu_dat_khong_doi_bo_dem(gioi_han_that):
    """IP-3 (backend): ``X-Real-IP`` cố định, ``X-Forwarded-For`` client tự đặt đổi mỗi lần (sau ProxyHeaders, đầu kia ASGI
    = chặng trái nhất giả) ⇒ cả ba lần vào CÙNG bộ đếm, lần 3 bị chặn; không khoá ``198.51.100.*``."""
    r, khoa = gioi_han_that
    kq = [
        await _mot_luot({"x-real-ip": "203.0.113.10", "x-forwarded-for": "198.51.100.%d" % i, "x-qlts-proxy-key": khoa})
        for i in (1, 2, 3)
    ]
    assert (kq, await _bo_dem(r)) == (BA_LUOT_CUNG_BO_DEM, {"203.0.113.10": "3"})


async def test_ip_i3_nginx_cu_khong_khoa_thi_mot_bo_dem_chung(gioi_han_that):
    """IP-10 (nginx cũ, chưa gửi khoá): ``X-Real-IP`` đổi mỗi lần nhưng KHÔNG khoá ⇒ cả ba vào bộ đếm chung cố định, lần 3 bị
    chặn; Redis chỉ có ``untrusted-proxy`` = 3 — không khoá ``203.0.113.*``, không ``127.0.0.1``."""
    r, _ = gioi_han_that
    kq = [await _mot_luot({"x-real-ip": "203.0.113.%d" % i}) for i in (1, 2, 3)]
    assert (kq, await _bo_dem(r)) == (BA_LUOT_CUNG_BO_DEM, {"untrusted-proxy": "3"})


async def test_ip_i4_x_forwarded_for_khong_khoa_thi_mot_bo_dem_chung(gioi_han_that):
    """IP-10 (XFF): không ``X-Real-IP``, không khoá, ``X-Forwarded-For`` đổi mỗi lần ⇒ cùng kỳ vọng IP-I3 — không khoá
    ``198.51.100.*``."""
    r, _ = gioi_han_that
    kq = [await _mot_luot({"x-forwarded-for": "198.51.100.%d" % i}) for i in (1, 2, 3)]
    assert (kq, await _bo_dem(r)) == (BA_LUOT_CUNG_BO_DEM, {"untrusted-proxy": "3"})
