"""S-SD — SD-I1 trên REDIS THẬT: máy con A tắt KHÔNG chạm người dùng của máy con B (kế hoạch bản 1 §D dòng 369, sửa vòng 1
5.1).

Lỗi gốc: lifespan cũ phát ``sio.emit("server_shutdown")`` KHÔNG phòng qua trình quản lý Redis ⇒ lời báo "máy chủ khởi động
lại" tới người dùng của MỌI máy con mỗi lần MỘT máy con nghỉ (Gunicorn tái sinh máy con theo ``max_requests``).

Dàn dựng: hai ``socketio.AsyncServer`` A và B trong cùng tiến trình, mỗi máy một ``AsyncRedisManager`` trên CÙNG một kênh
riêng của ca. Trình quản lý tự dựng client bằng ``redis.asyncio.Redis.from_url`` — classmethod KHÔNG bị vá
(``tests/fixtures/redis.py`` chỉ vá hàm module ``redis.asyncio.from_url`` và classmethod ĐỒNG BỘ ``redis.Redis.from_url``);
ca vẫn kiểm kiểu client sau lượt làm nóng (FakeRedis cũng chuyển được tin giữa hai máy — "thông" chưa chứng minh "thật").
Mỗi máy một socket giả, ghi nhận qua ``manager.connect(eio_sid, "/")`` (mã Socket.IO khác mã Engine.IO), CÙNG một người
dùng ở cả hai máy (cùng ``user_room_*`` / ``role_*``, có phiên) để bắt cả biến thể "báo theo phòng". Gói gửi đi được GHI ở
tầng Engine.IO (``eio.send_packet`` / ``eio.send`` của từng máy) theo mã Engine.IO. Chạy ``shutdown_local_sockets`` thật
trên A qua ``shutdown_socket_layer`` — đúng hàm lifespan gọi (``sm.sio`` = A).

Bất biến DUY NHẤT: B nhận 0 gói trong lượt tắt của A. Hai điều kiện hợp lệ (không phải bất biến thứ hai — sửa vòng 1 3.5):
A nhận lời báo rồi DISCONNECT cho đúng socket của nó; và kênh Redis giữa A và B THÔNG cả TRƯỚC lẫn SAU lượt tắt (đối chứng
dương: một sự kiện thường A phát qua hàng đợi PHẢI tới B) — nhờ đó "0" có nghĩa.

Không tới được Redis ⇒ ĐỎ, không skip ("không đo được" không phải "đạt"). Thông báo lỗi không mang URL.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import socketio

from app import socket_manager as sm
from tests.fixtures.redis import _original_from_url_async

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

SU_KIEN_TAT = "server_shutdown"
SU_KIEN_DOI_CHUNG = "sd_i1_doi_chung"
#: Cùng một người dùng ở cả hai máy con.
PHONG_NGUOI_DUNG = ("user_room_7", "role_officer")
PHIEN = {"user_id": 7, "username": "sd-i1", "role": "officer", "unit_id": None, "session_id": 70}


def _url() -> str:
    url = os.getenv("REDIS_URL")
    if not url:
        pytest.fail("Thiếu REDIS_URL — SD-I1 cần Redis THẬT (service redis của CI). Không skip: không đo được không phải đạt.")
    return url


async def _neu_cho(gia_tri):
    """Một số hàm của trình quản lý là coroutine ở bản này, hàm thường ở bản khác — chờ khi cần."""
    return await gia_tri if inspect.isawaitable(gia_tri) else gia_tri


def _dung_may(url: str, kenh: str):
    """``(server, nhật ký gói)`` của MỘT máy con. Nhật ký: ``(mã Engine.IO, chuỗi gói Socket.IO)`` — ``"2…"`` là EVENT,
    ``"1"`` là DISCONNECT."""
    mgr = socketio.AsyncRedisManager(url, channel=kenh)
    srv = socketio.AsyncServer(async_mode="asgi", client_manager=mgr, logger=False, engineio_logger=False)
    nhat_ky = []

    async def _send_packet(eio_sid, pkt, *a, **k):
        nhat_ky.append((eio_sid, str(getattr(pkt, "data", pkt))))

    async def _send(eio_sid, data, *a, **k):
        nhat_ky.append((eio_sid, str(data)))

    srv.eio.send_packet = _send_packet
    srv.eio.send = _send
    return srv, nhat_ky


async def _noi_socket(srv, eio_sid: str) -> str:
    """Ghi nhận MỘT socket giả (có phiên, vào phòng người dùng) vào máy ``srv``; trả mã Socket.IO."""
    srv.eio.sockets[eio_sid] = SimpleNamespace(session={}, closed=False)
    sid = await _neu_cho(srv.manager.connect(eio_sid, "/"))
    assert sid and sid != eio_sid, "HẠ TẦNG: mã Socket.IO phải khác mã Engine.IO"
    for phong in PHONG_NGUOI_DUNG:
        await _neu_cho(srv.manager.enter_room(sid, "/", phong, eio_sid=eio_sid))
    await srv.save_session(sid, dict(PHIEN))
    return sid


async def _doi_chung(a, nhat_ky_b, han: float = 5.0) -> bool:
    """A phát MỘT sự kiện thường QUA HÀNG ĐỢI Redis, lặp tới khi B nhận được (≤ ``han`` giây)."""
    vong = asyncio.get_running_loop()
    het = vong.time() + han
    while vong.time() < het:
        await a.emit(SU_KIEN_DOI_CHUNG, {"n": 1})
        for _ in range(10):
            await asyncio.sleep(0.02)
            if any(SU_KIEN_DOI_CHUNG in du_lieu for _, du_lieu in nhat_ky_b):
                return True
    return False


def _client_that(srv) -> bool:
    r = getattr(srv.manager, "redis", None)
    return r is not None and "fakeredis" not in (type(r).__module__ or "")


@pytest.fixture(autouse=True)
def _cong_mac_dinh():
    """Cổng cưỡng chế là biến MODULE: ca bắt đầu và kết thúc ở trạng thái mặc định (khoá chuyển trạng thái mới)."""
    sm._socket_gate.reset()
    yield
    sm._socket_gate.reset()


@pytest_asyncio.fixture
async def hai_may():
    url = _url()
    thu = _original_from_url_async(url)
    try:
        assert await thu.ping() is True
    except Exception as exc:
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    finally:
        with contextlib.suppress(Exception):
            await thu.aclose()
    kenh = "qlts-sd-i1-" + uuid.uuid4().hex
    a, nhat_ky_a = _dung_may(url, kenh)
    b, nhat_ky_b = _dung_may(url, kenh)
    try:
        for srv in (a, b):
            # Bình thường do lượt bắt tay đầu tiên: khởi trình nghe kênh (task nền ``manager.thread``).
            srv.manager_initialized = True
            await _neu_cho(srv.manager.initialize())
        await _noi_socket(a, "eA")
        await _noi_socket(b, "eB")
        yield a, nhat_ky_a, b, nhat_ky_b
    finally:
        for srv in (a, b):
            task = getattr(srv.manager, "thread", None)
            if task is not None:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
            for ten in ("pubsub", "redis"):
                doi_tuong = getattr(srv.manager, ten, None)
                if doi_tuong is not None:
                    with contextlib.suppress(Exception):
                        await doi_tuong.aclose()


async def test_sd_i1_may_a_tat_khong_cham_nguoi_dung_cua_may_b(hai_may):
    a, nhat_ky_a, b, nhat_ky_b = hai_may
    assert await _doi_chung(a, nhat_ky_b), "HẠ TẦNG: kênh Redis A→B không thông TRƯỚC lượt tắt — '0' sẽ vô nghĩa"
    assert _client_that(a) and _client_that(b), "HẠ TẦNG: trình quản lý không chạy trên client Redis thật — ca mất ý nghĩa"
    nhat_ky_a.clear()
    nhat_ky_b.clear()

    # Đi qua ĐÚNG hàm lifespan gọi (§10 — đo ở chỗ nối): ``shutdown_socket_layer`` → ``shutdown_local_sockets``. Dừng
    # heartbeat / rút tên là việc của SD-U5 (spy), ở đây thay bằng giả để ca chỉ đo lời báo + lệnh ngắt.
    with patch.object(sm, "sio", a), \
            patch.object(sm, "stop_heartbeat_thread", MagicMock()), \
            patch.object(sm, "deregister_socket_worker", AsyncMock()):
        ok = await asyncio.wait_for(sm.shutdown_socket_layer(), 15)
    await asyncio.sleep(1.0)  # đủ lâu cho một lệnh QUA hàng đợi (nếu bản lỗi phát) tới được B
    b_nhan = list(nhat_ky_b)

    bao_a = [i for i, (e, d) in enumerate(nhat_ky_a) if e == "eA" and SU_KIEN_TAT in d]
    ngat_a = [i for i, (e, d) in enumerate(nhat_ky_a) if e == "eA" and d[:1] == "1"]
    assert ok is True and bao_a and ngat_a and bao_a[0] < ngat_a[0], (
        "HẠ TẦNG: A không nhận lời báo rồi DISCONNECT cho đúng socket của nó: ok=%s %s" % (ok, nhat_ky_a)
    )
    assert await _doi_chung(a, nhat_ky_b), "HẠ TẦNG: kênh Redis A→B không thông SAU lượt tắt — '0' sẽ vô nghĩa"

    assert b_nhan == [], b_nhan
