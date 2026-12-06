"""Z1 — bí mật / chữ của Zalo KHÔNG lọt ra log, ngoại lệ, cột ``error_reason``, API quản trị.

Căn cứ: kế hoạch Zalo -201 bản 2 §3 (sha ``267643ac…``) + SỬA Codex lượt 2 (K2).

Luật (tầng CHỦ SỞ HỮU = ``app/gateways/zalo.py``): ra ngoài cổng CHỈ được mã số
nguyên + nhãn nội bộ cố định + tên lớp ngoại lệ. Lớp hai (phòng thủ chiều sâu, có
ca RIÊNG): ``zalo_channel.py`` + nhánh ngoại lệ kênh ``zalo`` của ``delivery_tasks``.
Bộ che log là lớp ba — KHÔNG tính là bằng chứng (chỉ đo ở các ca ``b``/``httpx``).

Dấu nhận diện: ``ZCANARY`` + 24 hex NGẪU NHIÊN mỗi lần chạy, KHÔNG ở dạng
``khoá=giá trị`` (bộ che regex không vô tình che hộ). Mỗi chỗ đặt dấu một giá trị
riêng; phép đo tìm GIÁ TRỊ đầy đủ (không tìm tiền tố — dòng mã nguồn trong
traceback không được làm đỏ giả).

Bồn đo (mỗi ca MỘT bồn + MỘT điểm vào; tên ca ghi rõ):
  (a) sự kiện log THÔ trước bộ che (``structlog.testing.capture_logs`` + handler riêng
      gắn THẲNG vào logger của task — chạy trước handler gốc có bộ che);
  (b) sự kiện log SAU chuỗi processor THẬT (``structlog_processors`` + JSON ujson);
  (c) đối tượng ngoại lệ: ``str`` / ``repr`` / ``args`` / traceback định dạng + MỌI
      mắt xích ``__cause__`` / ``__context__`` (kể cả bị ``suppress``);
  (d) cột ``notification_delivery.error_reason`` đọc bằng phiên KHÁC;
  (e) API quản trị ``GET /api/notification-deliveries`` + ``/failures``;
  (g) đầu ra của cổng: ``ZaloSendResult`` / ``ZaloBotSendResult`` / ``ChannelResult``.

Zalo giả bằng ``httpx.MockTransport``; không gọi mạng; không gọi API Zalo thật.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
import sys
import traceback
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import structlog
from sqlalchemy import select

from app.config import settings
from app.core.redis_keys import ZALO_REFRESH_TOKEN_KEY

BACKEND = Path(__file__).resolve().parents[2]

# Lớp gốc, chụp TRƯỚC mọi lần vá (vá ``<mô-đun>.httpx.AsyncClient`` là vá thuộc tính
# của CHÍNH mô-đun httpx ⇒ nhà máy giả phải gọi lớp gốc, không gọi lại tên đã vá).
_ASYNC_CLIENT_GOC = httpx.AsyncClient


# ---------------------------------------------------------------------------
# Hạ tầng chung
# ---------------------------------------------------------------------------


def _dau() -> str:
    """Một dấu mới: ``ZCANARY`` + 24 hex ngẫu nhiên."""
    return "ZCANARY" + secrets.token_hex(12)


def _lo(van_ban: str, *daus: str) -> list:
    return [d for d in daus if d and d in van_ban]


def _chu_ngoai_le(exc: BaseException) -> str:
    """Bồn (c): str/repr/args + traceback định dạng + MỌI mắt xích cause/context (kể cả
    ``__suppress_context__`` — người tiêu thụ khác như Sentry có thể đi tiếp)."""
    phan = []
    da_xet = set()
    e = exc
    while isinstance(e, BaseException) and id(e) not in da_xet:
        da_xet.add(id(e))
        phan += [str(e), repr(e), repr(getattr(e, "args", ()))]
        phan += traceback.format_exception(type(e), e, e.__traceback__)
        e = e.__cause__ if e.__cause__ is not None else e.__context__
    return "\n".join(phan)


def _su_kien_tho(cap: list) -> str:
    """Bồn (a): sự kiện structlog trước mọi processor."""
    return "\n".join(repr(ev) for ev in cap)


def _qua_bo_che(cap: list) -> str:
    """Bồn (b): chạy sự kiện thô qua CHUỖI PROCESSOR THẬT (``configure_logging`` dựng)
    với renderer JSON ujson như production, rồi qua ``redact_text`` (bộ lọc handler gốc)."""
    import ujson

    from app.core.log_redaction import redact_text, structlog_processors

    chuoi = structlog_processors(structlog.processors.JSONRenderer(serializer=ujson.dumps))
    lg = logging.getLogger("z1.bo_che")
    ra = []
    for ev in cap:
        ed = dict(ev)
        method = ed.pop("log_level", "info")
        for p in chuoi:
            ed = p(lg, method, ed)
        ra.append(redact_text(ed if isinstance(ed, str) else str(ed)))
    return "\n".join(ra)


@contextmanager
def _zalo_gia(handler, module: str = "app.gateways.zalo"):
    """Mọi ``httpx.AsyncClient`` mà cổng tạo đi qua ``MockTransport(handler)``."""

    def _tao(*a, **kw):
        kw.pop("transport", None)
        return _ASYNC_CLIENT_GOC(*a, transport=httpx.MockTransport(handler), **kw)

    with patch(f"{module}.httpx.AsyncClient", _tao):
        yield


def _tra_json(than: dict, status: int = 200):
    def _h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=than)

    return _h


def _nem(loi: BaseException):
    def _h(request: httpx.Request) -> httpx.Response:
        raise loi

    return _h


@contextmanager
def _ha_tang_lam_moi(rt: str):
    """Khoá Redis + kho token giả: lượt làm mới đọc RT ``rt`` và đi thẳng tới Zalo (giả)."""
    from app.gateways.zalo import ZaloGateway

    @asynccontextmanager
    async def _khoa(*a, **kw):
        yield True

    async def _get(key):
        return rt if key == ZALO_REFRESH_TOKEN_KEY else None

    with patch("app.utils.redis_lock.acquire_redis_lock", _khoa), \
            patch("app.database.safe_redis_get", _get), \
            patch("app.database.safe_redis_set", new=AsyncMock()), \
            patch.object(ZaloGateway, "_save_to_db", new=AsyncMock()):
        yield


async def _lam_moi_hong(handler, rt: str) -> BaseException:
    """Điểm vào: ``ZaloGateway.refresh_access_token`` — PHẢI ném ``RuntimeError`` (hợp đồng
    cũ, mã gọi cũ bắt ``RuntimeError``); trả đối tượng ngoại lệ để đo bồn (c)."""
    from app.gateways.zalo import ZaloGateway

    with _ha_tang_lam_moi(rt), _zalo_gia(handler):
        with pytest.raises(RuntimeError) as ei:
            await ZaloGateway().refresh_access_token()
    return ei.value


class _PhienGia:
    """Phiên CSDL giả cho ``_load_from_db`` / ``_save_to_db``: tiêm lỗi ở ``execute`` / ``commit``."""

    def __init__(self, loi_execute=None, loi_commit=None):
        self.loi_execute, self.loi_commit = loi_execute, loi_commit

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, *a, **kw):
        if self.loi_execute is not None:
            raise self.loi_execute
        r = MagicMock()
        r.scalar_one_or_none.return_value = None
        return r

    def add(self, obj):
        pass

    async def commit(self):
        if self.loi_commit is not None:
            raise self.loi_commit


class _GhiTho(logging.Handler):
    """Bồn (a) cho logger ``logging`` thường: gắn THẲNG vào logger của task ⇒ chạy TRƯỚC
    khi bản ghi lan lên handler gốc (nơi ``RedactingFilter`` sửa bản ghi tại chỗ)."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.dong: list = []

    def emit(self, record):
        s = record.getMessage()
        if record.exc_info:
            s += "".join(traceback.format_exception(*record.exc_info))
        if record.exc_text:
            s += record.exc_text
        self.dong.append(s)


@contextmanager
def _ghi_log_task():
    lg = logging.getLogger("execute_notification_delivery")
    h = _GhiTho()
    lg.addHandler(h)
    try:
        yield h
    finally:
        lg.removeHandler(h)


# ---------------------------------------------------------------------------
# Đường ống thật: execute_notification_delivery ⇒ ZaloChannel ⇒ cổng (giả mạng)
# ---------------------------------------------------------------------------


async def _tao_giao_hang(max_retries: int = 1) -> int:
    from app.database import AsyncSessionLocal
    from app.models.notification_delivery import NotificationDelivery

    async with AsyncSessionLocal() as s:
        async with s.begin():
            d = NotificationDelivery(
                event="z1_khong_lo_bi_mat",
                channel="zalo",
                recipient_kind="internal",
                destination="0901234567",
                status="queued",
                max_retries=max_retries,  # mặc định 1: hỏng lượt 1 ⇒ dead-letter ngay (đo cột dead-letter, L12)
                payload_snapshot={"zalo_template_id": "tpl_z1", "zalo_template_data": {"a": "b"}},
            )
            s.add(d)
            await s.flush()
            return d.id


async def _doc_cot(delivery_id: int) -> tuple:
    """Bồn (d): đọc bằng phiên KHÁC (không phải phiên của task)."""
    from app.database import AsyncSessionLocal
    from app.models.notification_delivery import NotificationDelivery

    async with AsyncSessionLocal() as s:
        row = (await s.execute(
            select(NotificationDelivery).where(NotificationDelivery.id == delivery_id)
        )).scalar_one()
        return row.status, row.error_reason or ""


@contextmanager
def _ha_tang_task():
    """Vá đúng những thứ Redis / chính sách mà task chạm trước khi tới kênh; kênh ``zalo`` chỉ
    được đăng ký khi ``ZALO_ENABLED`` lúc nạp mô-đun ⇒ đăng ký tạm ``ZaloChannel`` THẬT."""
    from app.services.notification_channels import CHANNEL_REGISTRY
    from app.services.notification_channels.zalo_channel import ZaloChannel

    with patch.dict(CHANNEL_REGISTRY, {"zalo": ZaloChannel}), patch(
        "app.services.notification_delivery_service.check_delivery_eligibility",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.notification_quota_service.check_quota",
        new=AsyncMock(return_value=True),
    ), patch(
        "app.services.notification_circuit_breaker.check_channel_health",
        new=AsyncMock(return_value=True),
    ), patch(
        "app.services.notification_circuit_breaker.record_failure",
        new=AsyncMock(),
    ):
        yield


async def _chay_task(delivery_id: int) -> dict:
    from app.tasks.delivery_tasks import execute_notification_delivery

    return execute_notification_delivery.run(delivery_id)


# ===========================================================================
# Z1-1 — gửi hỏng, thân lỗi mang dấu ở ``message`` + trường lạ
# ===========================================================================


def _than_loi_gui(dau_msg: str, dau_la: str) -> dict:
    return {"error": -100, "message": "Loi tu Zalo %s" % dau_msg, "truong_la": dau_la}


@pytest.mark.asyncio
async def test_z1_1g_cong_gui_hong_ket_qua_khong_mang_chu_zalo():
    """(g) ``ZaloSendResult`` — điểm vào ``send_template_message``. Đỏ khi M1."""
    from app.gateways.zalo import ZaloGateway

    at, dm, dl = _dau(), _dau(), _dau()
    with patch.object(ZaloGateway, "get_access_token", new=AsyncMock(return_value=at)), \
            _zalo_gia(_tra_json(_than_loi_gui(dm, dl))):
        kq = await ZaloGateway().send_template_message("84901234567", "tpl", {"a": "b"})
    assert kq.success is False and kq.error_code == -100, "HẠ TẦNG: cổng không đi nhánh lỗi -100: %r" % (kq,)
    lo = _lo(repr(kq) + kq.error_message, at, dm, dl)
    assert lo == [], "ZaloSendResult mang chữ / token của Zalo: %r" % (kq,)


@pytest.mark.asyncio
async def test_z1_1a_cong_gui_hong_log_tho_khong_mang_chu_zalo():
    """(a) log thô trong lượt gửi hỏng qua kênh — điểm vào ``ZaloChannel.execute_delivery``."""
    from app.gateways.zalo import zalo_gateway
    from app.services.notification_channels.zalo_channel import ZaloChannel

    at, dm, dl = _dau(), _dau(), _dau()
    delivery = SimpleNamespace(id=1, destination="0901234567", user_id=None, recipient_kind="internal",
                               source_type=None, source_id=None,
                               payload_snapshot={"zalo_template_id": "tpl"})
    with patch.object(zalo_gateway, "get_access_token", new=AsyncMock(return_value=at)), \
            _zalo_gia(_tra_json(_than_loi_gui(dm, dl))), structlog.testing.capture_logs() as cap:
        kq = await ZaloChannel().execute_delivery(delivery, AsyncMock())
    assert kq.success is False, "HẠ TẦNG: kênh không đi nhánh lỗi"
    assert _co_su_kien(cap, "Zalo delivery failed", error_code=-100, error_label="provider_error"), (
        "HẠ TẦNG: không có sự kiện log lỗi đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_su_kien_tho(cap), at, dm, dl) == [], "log thô mang chữ Zalo: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_1d_dead_letter_cot_error_reason_khong_mang_chu_zalo(setup_test_database):
    """(d) cột dead-letter — điểm vào ``execute_notification_delivery`` trọn đường. Lớp hai
    (kênh) che M1 ở bồn này — đúng thiết kế; M1 đỏ ở ``z1_1g``."""
    from app.gateways.zalo import zalo_gateway

    at, dm, dl = _dau(), _dau(), _dau()
    did = await _tao_giao_hang()
    with _ha_tang_task(), patch.object(zalo_gateway, "get_access_token", new=AsyncMock(return_value=at)), \
            _zalo_gia(_tra_json(_than_loi_gui(dm, dl))):
        kq = await _chay_task(did)
    trang_thai, cot = await _doc_cot(did)
    assert kq["status"] == "dead_lettered" and trang_thai == "dead_lettered", "HẠ TẦNG: %r / %s" % (kq, trang_thai)
    assert _lo(cot, at, dm, dl) == [], "cột error_reason mang chữ Zalo: %r" % cot
    assert cot == "max_retries_exceeded (1): Zalo error -100: provider_error", "định dạng cột lệch: %r" % cot


@pytest.mark.asyncio
async def test_z1_1e_api_quan_tri_khong_mang_chu_zalo(setup_test_database, client, admin_token_headers):
    """(e) API quản trị (danh sách + gom lỗi) sau một lượt dead-letter thật."""
    from app.gateways.zalo import zalo_gateway

    at, dm, dl = _dau(), _dau(), _dau()
    did = await _tao_giao_hang()
    with _ha_tang_task(), patch.object(zalo_gateway, "get_access_token", new=AsyncMock(return_value=at)), \
            _zalo_gia(_tra_json(_than_loi_gui(dm, dl))):
        await _chay_task(did)
    ds = await client.get("/api/notification-deliveries?channel=zalo", headers=admin_token_headers)
    gom = await client.get("/api/notification-deliveries/failures", headers=admin_token_headers)
    assert ds.status_code == 200 and gom.status_code == 200, "HẠ TẦNG: %s / %s" % (ds.status_code, gom.status_code)
    assert "Zalo error -100" in ds.text, "HẠ TẦNG: hàng dead-letter không có trong danh sách"
    assert _lo(ds.text + gom.text, at, dm, dl) == [], "API quản trị mang chữ Zalo"


# ===========================================================================
# Z1-2 — làm mới hỏng CÓ CẤU TRÚC, dấu ở ``error_description`` (+ ``message``)
# ===========================================================================


def _than_lam_moi_tu_choi(dd: str, dm: str) -> dict:
    return {"error": -14002, "error_name": "Invalid refresh token",
            "error_description": "refresh bi tu choi %s" % dd, "message": dm}


@pytest.mark.asyncio
async def test_z1_2c_lam_moi_tu_choi_ngoai_le_khong_mang_chu_zalo():
    """(c) đối tượng ngoại lệ — điểm vào ``refresh_access_token``. Đỏ khi M2."""
    rt, dd, dm = _dau(), _dau(), _dau()
    exc = await _lam_moi_hong(_tra_json(_than_lam_moi_tu_choi(dd, dm)), rt)
    assert _lo(_chu_ngoai_le(exc), rt, dd, dm) == [], "ngoại lệ làm mới mang chữ Zalo: %s" % _chu_ngoai_le(exc)


@pytest.mark.asyncio
async def test_z1_2c_lam_moi_tu_choi_mang_ma_so_va_nhan():
    """Hợp đồng ngoại lệ mới: lớp con RuntimeError, ``code`` = mã số Zalo, nhãn cố định."""
    from app.gateways.zalo import ZaloTokenRefreshError

    exc = await _lam_moi_hong(_tra_json(_than_lam_moi_tu_choi(_dau(), _dau())), _dau())
    assert isinstance(exc, ZaloTokenRefreshError) and exc.code == -14002 and exc.label == "refresh_rejected"
    assert str(exc) == "Zalo token refresh failed: code=-14002"


@pytest.mark.asyncio
async def test_z1_2a_lam_moi_tu_choi_log_tho_khong_mang_chu_zalo():
    """(a) log thô — điểm vào ``refresh_access_token``. Đỏ khi M3 (``response=data``)."""
    rt, dd, dm = _dau(), _dau(), _dau()
    with structlog.testing.capture_logs() as cap:
        await _lam_moi_hong(_tra_json(_than_lam_moi_tu_choi(dd, dm)), rt)
    assert _co_su_kien(cap, "Zalo token refresh failed", error_code=-14002, error_label="refresh_rejected"), (
        "HẠ TẦNG: không có log lỗi làm mới đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_su_kien_tho(cap), rt, dd, dm) == [], "log thô làm mới mang chữ Zalo: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_2b_lam_moi_tu_choi_bo_che_khong_cuu_duoc():
    """(b) SAU chuỗi processor thật. ``error_description`` không phải tên khoá bí mật ⇒ bộ che
    KHÔNG cứu M3: ca này cho thấy lớp ba không thay được tầng chủ sở hữu (đỏ khi M3)."""
    rt, dd, dm = _dau(), _dau(), _dau()
    with structlog.testing.capture_logs() as cap:
        await _lam_moi_hong(_tra_json(_than_lam_moi_tu_choi(dd, dm)), rt)
    # Codex lượt 2 K3: khẳng định sự kiện CÓ mặt — ``cap`` rỗng thì "vắng dấu" tự xanh.
    assert _co_su_kien(cap, "Zalo token refresh failed", error_code=-14002, error_label="refresh_rejected"), (
        "HẠ TẦNG: không có log lỗi làm mới đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_qua_bo_che(cap), rt, dd, dm) == [], "log sau bộ che mang chữ Zalo: %s" % _qua_bo_che(cap)


# ===========================================================================
# Z1-3 — làm mới: ngoại lệ mạng / thân phản hồi hỏng mang dấu
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_3c_lam_moi_loi_mang_khong_noi_chuoi_ngoai_le_goc():
    """(c) ``httpx.ConnectError`` mang dấu — đối tượng ngoại lệ + MỌI mắt xích. Đỏ khi M4."""
    rt, dn = _dau(), _dau()
    exc = await _lam_moi_hong(_nem(httpx.ConnectError("ket noi hong %s" % dn)), rt)
    assert _lo(_chu_ngoai_le(exc), rt, dn) == [], "ngoại lệ làm mới nối chữ lỗi mạng: %s" % _chu_ngoai_le(exc)


@pytest.mark.asyncio
async def test_z1_3c_lam_moi_expires_in_hong_khong_mang_chu_zalo():
    """(c) Codex K2-iii: ``int(expires_in)`` hỏng (``ValueError`` nhúng giá trị) — phần đọc
    phản hồi được bọc TRỌN."""
    rt, dat, drt, dx = _dau(), _dau(), _dau(), _dau()
    exc = await _lam_moi_hong(
        _tra_json({"access_token": dat, "refresh_token": drt, "expires_in": "x%s" % dx}), rt)
    assert getattr(exc, "label", None) == "invalid_response", "HẠ TẦNG: không đi nhánh phản hồi hỏng: %r" % exc
    assert _lo(_chu_ngoai_le(exc), rt, dat, drt, dx) == [], "ngoại lệ mang chữ Zalo: %s" % _chu_ngoai_le(exc)


@pytest.mark.asyncio
async def test_z1_3a_lam_moi_loi_mang_log_tho_khong_mang_chu():
    """(a) log thô khi làm mới gặp lỗi mạng mang dấu."""
    rt, dn = _dau(), _dau()
    with structlog.testing.capture_logs() as cap:
        await _lam_moi_hong(_nem(httpx.ConnectError("ket noi hong %s" % dn)), rt)
    # Codex lượt 1 K3: khẳng định ĐÚNG sự kiện + mã + nhãn — không chỉ "vắng dấu".
    assert _co_su_kien(cap, "Zalo token refresh failed", error_code=-998, error_label="transport_error"), (
        "HẠ TẦNG: không có log lỗi làm mới đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_su_kien_tho(cap), rt, dn) == [], "log thô mang chữ lỗi mạng: %s" % _su_kien_tho(cap)


# ===========================================================================
# Z1-4 — gửi: ngoại lệ mạng / phản hồi hỏng mang dấu
# ===========================================================================


async def _gui(handler, at: str):
    from app.gateways.zalo import ZaloGateway

    with patch.object(ZaloGateway, "get_access_token", new=AsyncMock(return_value=at)), _zalo_gia(handler):
        return await ZaloGateway().send_template_message("84901234567", "tpl", {"a": "b"})


@pytest.mark.asyncio
async def test_z1_4g_gui_loi_mang_ket_qua_khong_mang_chu():
    """(g) ``ZaloSendResult`` khi gửi gặp ``ConnectError`` mang dấu. Đỏ khi M6."""
    at, dn = _dau(), _dau()
    kq = await _gui(_nem(httpx.ConnectError("ket noi hong %s" % dn)), at)
    assert kq.success is False and kq.error_code == -998, "HẠ TẦNG: %r" % (kq,)
    assert _lo(repr(kq), at, dn) == [], "ZaloSendResult mang chữ lỗi mạng: %r" % (kq,)


@pytest.mark.asyncio
async def test_z1_4a_gui_loi_mang_log_tho_khong_mang_chu():
    """(a) log thô khi gửi gặp ``ConnectError`` mang dấu. Đỏ khi M5."""
    at, dn = _dau(), _dau()
    with structlog.testing.capture_logs() as cap:
        await _gui(_nem(httpx.ConnectError("ket noi hong %s" % dn)), at)
    assert _co_su_kien(cap, "Zalo API call failed", error_type="ConnectError", error_label="transport_error"), (
        "HẠ TẦNG: không có log lỗi gửi đúng loại / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_su_kien_tho(cap), at, dn) == [], "log thô mang chữ lỗi mạng: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_4g_gui_quota_hong_ket_qua_khong_mang_chu():
    """(g) nhánh thành công đọc ``remainingQuota`` hỏng (``ValueError`` nhúng giá trị Zalo)."""
    at, dq = _dau(), _dau()
    kq = await _gui(_tra_json({"error": 0, "data": {"msg_id": "m1", "quota": {"remainingQuota": "q%s" % dq}}}), at)
    assert kq.success is False and kq.error_code == -998, "HẠ TẦNG: %r" % (kq,)
    assert _lo(repr(kq), at, dq) == [], "ZaloSendResult mang chữ Zalo: %r" % (kq,)


# ===========================================================================
# Z1-5 — lỗi CSDL khi ghi / đọc bảng token (tham số = AT/RT mang dấu)
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_5a_ghi_token_loi_csdl_that_log_tho_khong_mang_token(setup_test_database, monkeypatch):
    """(a) lỗi CSDL THẬT (``oa_id`` dài hơn ``String(50)`` ⇒ cắt chuỗi) — tham số bind = AT/RT.
    Đỏ khi M7. Bồn (b) KHÔNG đỏ dưới M7 (``[parameters: …]`` do lớp phụ che hộ) ⇒ chỉ (a)
    chứng minh tầng chủ sở hữu."""
    from datetime import datetime, timedelta, timezone

    from app.gateways.zalo import ZaloGateway

    at, rt, doa = _dau(), _dau(), _dau()
    monkeypatch.setattr(settings, "ZALO_OA_ID", "oa_" + doa + "x" * 40)
    with structlog.testing.capture_logs() as cap:
        await ZaloGateway()._save_to_db(at, rt, datetime.now(timezone.utc) + timedelta(hours=1))
    loi = [ev for ev in cap if ev.get("event") == "Failed to save Zalo token to DB"]
    assert loi, "HẠ TẦNG: lỗi CSDL không xảy ra (không có log lỗi ghi token)"
    assert _lo(_su_kien_tho(cap), at, rt, doa) == [], "log thô lỗi CSDL mang token: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_5a_ghi_token_loi_commit_tiem_log_tho_khong_mang_chu():
    """(a) lỗi COMMIT tiêm vào, thông điệp mang dấu. Đỏ khi M7."""
    from datetime import datetime, timedelta, timezone

    from app.gateways.zalo import ZaloGateway

    at, rt, dc = _dau(), _dau(), _dau()
    with patch("app.database.AsyncSessionLocal", lambda: _PhienGia(loi_commit=RuntimeError("commit hong %s" % dc))), \
            structlog.testing.capture_logs() as cap:
        await ZaloGateway()._save_to_db(at, rt, datetime.now(timezone.utc) + timedelta(hours=1))
    assert any(ev.get("event") == "Failed to save Zalo token to DB" for ev in cap), "HẠ TẦNG: không có log lỗi"
    assert _lo(_su_kien_tho(cap), at, rt, dc) == [], "log thô mang chữ lỗi commit: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_5a_doc_token_loi_tiem_log_tho_khong_mang_chu():
    """(a) ``_load_from_db`` (dòng anh em ``:368``) gặp lỗi mang dấu. Đỏ khi M15."""
    from app.gateways.zalo import ZaloGateway

    de = _dau()
    with patch("app.database.AsyncSessionLocal", lambda: _PhienGia(loi_execute=RuntimeError("doc hong %s" % de))), \
            structlog.testing.capture_logs() as cap:
        kq = await ZaloGateway()._load_from_db()
    assert kq is None and any(ev.get("event") == "Failed to load Zalo token from DB" for ev in cap), "HẠ TẦNG"
    assert _lo(_su_kien_tho(cap), de) == [], "log thô mang chữ lỗi đọc: %s" % _su_kien_tho(cap)


# ===========================================================================
# Z1-6 — ngoại lệ lạ mang dấu lan tới ``delivery_tasks`` (kênh zalo)
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_6d_task_ngoai_le_la_cot_khong_mang_chu(setup_test_database):
    """(d) cột — điểm vào ``execute_notification_delivery`` (cổng ném ngoại lệ lạ). Đỏ khi M8."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    did = await _tao_giao_hang()
    with _ha_tang_task(), patch.object(
            zalo_gateway, "send_template_message", new=AsyncMock(side_effect=RuntimeError("la %s" % de))):
        await _chay_task(did)
    trang_thai, cot = await _doc_cot(did)
    assert trang_thai == "dead_lettered", "HẠ TẦNG: %s / %r" % (trang_thai, cot)
    assert _lo(cot, de) == [], "cột error_reason mang chữ ngoại lệ: %r" % cot
    assert cot == "max_retries_exceeded (1): Unexpected error: RuntimeError", "định dạng cột lệch: %r" % cot


@pytest.mark.asyncio
async def test_z1_6a_task_ngoai_le_la_log_tho_khong_mang_chu(setup_test_database):
    """(a) log THÔ của logger task (thông điệp + traceback). Đỏ khi M9."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    did = await _tao_giao_hang()
    with _ha_tang_task(), _ghi_log_task() as h, patch.object(
            zalo_gateway, "send_template_message", new=AsyncMock(side_effect=RuntimeError("la %s" % de))):
        await _chay_task(did)
    dong = [d for d in h.dong if "exception" in d]
    assert dong, "HẠ TẦNG: không có dòng log ngoại lệ: %r" % (h.dong,)
    assert _lo("\n".join(h.dong), de) == [], "log thô của task mang chữ ngoại lệ: %r" % (h.dong,)
    assert "RuntimeError" in dong[0] and "frames=" in dong[0], "dòng log thiếu loại / khung: %r" % dong[0]


@pytest.mark.asyncio
async def test_z1_6d_task_lam_moi_hong_cot_mang_ma_so(setup_test_database):
    """(d) ``ZaloTokenRefreshError`` lan tới task ⇒ cột chỉ còn loại + mã số Zalo."""
    from app.gateways.zalo import ZaloTokenRefreshError, zalo_gateway

    did = await _tao_giao_hang()
    with _ha_tang_task(), patch.object(
            zalo_gateway, "send_template_message",
            new=AsyncMock(side_effect=ZaloTokenRefreshError(-14002, "refresh_rejected"))):
        await _chay_task(did)
    _, cot = await _doc_cot(did)
    assert cot == "max_retries_exceeded (1): Unexpected error: ZaloTokenRefreshError[code=-14002]", repr(cot)


# ===========================================================================
# Z1-7 — LỚP HAI: cổng GIẢ trả kết quả mang dấu ⇒ kênh vẫn sạch
# ===========================================================================


def _giao_hang_gia():
    return SimpleNamespace(id=7, destination="0901234567", user_id=None, recipient_kind="internal",
                           source_type=None, source_id=None, payload_snapshot={"zalo_template_id": "tpl"})


async def _kenh_voi_ket_qua(ket_qua):
    from app.gateways.zalo import zalo_gateway
    from app.services.notification_channels.zalo_channel import ZaloChannel

    with patch.object(zalo_gateway, "send_template_message", new=AsyncMock(return_value=ket_qua)), \
            structlog.testing.capture_logs() as cap:
        kq = await ZaloChannel().execute_delivery(_giao_hang_gia(), AsyncMock())
    return kq, cap


@pytest.mark.asyncio
async def test_z1_7g_kenh_chuan_hoa_lai_chu_cua_cong():
    """(g) ``ChannelResult`` khi cổng (giả) trả ``error_message`` mang dấu. Đỏ khi M10."""
    from app.gateways.zalo import ZaloSendResult

    de = _dau()
    kq, _ = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code=-100, error_message="x %s" % de))
    assert _lo(repr(kq), de) == [], "ChannelResult mang chữ cổng: %r" % (kq,)
    assert kq.error_message == "Zalo error -100: provider_error", "định dạng lệch: %r" % kq.error_message


@pytest.mark.asyncio
async def test_z1_7a_kenh_log_tho_khong_mang_chu_cua_cong():
    """(a) log thô của kênh khi cổng (giả) trả chữ mang dấu."""
    from app.gateways.zalo import ZaloSendResult

    de = _dau()
    _, cap = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code=-100, error_message="x %s" % de))
    # Codex lượt 1 K3: khẳng định ĐÚNG sự kiện + mã + nhãn — không chỉ "vắng dấu".
    assert _co_su_kien(cap, "Zalo delivery failed", delivery_id=7, error_code=-100, error_label="provider_error"), (
        "HẠ TẦNG: không có sự kiện lỗi kênh đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(_su_kien_tho(cap), de) == [], "log thô của kênh mang chữ cổng: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_7g_kenh_chuan_hoa_ma_tho_mang_dau():
    """(g) Mã thô của Zalo (``ZaloSendResult.error_code`` giữ THÔ theo Codex K2-b) mang dấu ⇒
    kênh chuẩn hoá thành ``-997`` trước khi ra ``ChannelResult`` / log."""
    from app.gateways.zalo import ZaloSendResult

    de = _dau()
    kq, cap = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code="-2%s" % de, error_message="x"))
    # Codex lượt 2 K3 (quét cùng khuôn): sự kiện log CÓ mặt với mã đã chuẩn hoá.
    assert _co_su_kien(cap, "Zalo delivery failed", delivery_id=7, error_code=-997, error_label="provider_error"), (
        "HẠ TẦNG: không có sự kiện lỗi kênh đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(repr(kq) + _su_kien_tho(cap), de) == [], "mã thô mang dấu lọt qua kênh"
    assert kq.error_message == "Zalo error -997: provider_error", repr(kq.error_message)


# ===========================================================================
# Z1-8 — KHOÁ PHÂN LOẠI: mã số không đổi; đổi chữ ⇒ ghi rõ ca ĐỔI để owner quyết
# ===========================================================================

#: (mã Zalo, ``_is_permanent_error`` ở ``65c5915a``). Đo ở ``65c5915a``: kênh ghi
#: ``f"Zalo error {mã}: {chữ}"`` với chữ trung tính (không chứa phần tử ``PERMANENT_ERRORS``).
_BANG_MA_65C5915A = [
    (-201, False), (-202, True), (-204, True), (-210, False), (-216, True), (-217, False),
    (-230, True), (-124, False), ("-216", True), (-100, False), ("abc", False), (-2160, True),
    ("-0216", False),  # Codex lượt 1 K2 — mọi dạng khác: ``_BANG_MA_K2`` (Z1-8b)
]

#: (mã, chữ Zalo, KQ ở 65c5915a, KQ sau Z1, ĐỔI?). Chữ đi qua CỔNG THẬT (``message`` của thân
#: phản hồi) rồi kênh. Ở 65c5915a cổng chuyển tiếp ``message`` ⇒ ``_is_permanent_error`` so
#: chuỗi con trên chữ của Zalo; sau Z1 chữ thành ``provider_error``.
_BANG_DOI_CHU = [
    (-100, "no_phone", True, False, True),
    (-100, "invalid_phone number", True, False, True),
    (-100, "user_not_found", True, False, True),
    (-100, "empty_text", True, False, True),
    (-217, "invalid_phone", True, False, True),
    (-216, "no_phone", True, True, False),
    (-100, "Template khong hop le", False, False, False),
]


def test_z1_8_khong_nhan_nao_chua_phan_tu_permanent_errors():
    """Tĩnh: nhãn trong tập đóng KHÔNG chứa (chuỗi con) phần tử ``PERMANENT_ERRORS``."""
    from app.gateways.zalo import ZALO_SAFE_LABELS
    from app.tasks.delivery_tasks import PERMANENT_ERRORS

    va_cham = sorted((n, pe) for n in ZALO_SAFE_LABELS for pe in PERMANENT_ERRORS if pe in n)
    assert va_cham == [], "nhãn chứa phần tử PERMANENT_ERRORS ⇒ đổi phân loại: %s" % va_cham


@pytest.mark.asyncio
@pytest.mark.parametrize("ma,kq_65c5915a", _BANG_MA_65C5915A)
async def test_z1_8_phan_loai_theo_ma_khong_doi(ma, kq_65c5915a):
    """Kênh (thật) trên kết quả cổng mang mã ``ma`` ⇒ ``_is_permanent_error`` BẰNG ``65c5915a``."""
    from app.gateways.zalo import ZaloSendResult
    from app.tasks.delivery_tasks import _is_permanent_error

    chu = "Template khong hop le"
    assert _is_permanent_error(f"Zalo error {ma}: {chu}") is kq_65c5915a, "HẠ TẦNG: bảng ghi cứng lệch công thức cũ"
    kq, _ = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code=ma, error_message=chu))
    assert _is_permanent_error(kq.error_message) is kq_65c5915a, "phân loại ĐỔI cho mã %r: %r" % (ma, kq.error_message)


@pytest.mark.asyncio
@pytest.mark.parametrize("ma,chu,kq_cu,kq_moi,doi", _BANG_DOI_CHU)
async def test_z1_8_phan_loai_khi_doi_chu(ma, chu, kq_cu, kq_moi, doi):
    """Chữ Zalo chứa ``no_phone`` / ``invalid_phone`` / ``user_not_found`` / ``empty_text`` ⇒ ở
    ``65c5915a`` thành VĨNH VIỄN (dead-letter ngay); sau Z1 là TẠM THỜI (thử lại). Các ca
    ``doi=True`` là thay đổi hành vi CÓ CHỦ Ý — cần owner quyết (bàn giao Z1 §Z1-8)."""
    from app.services.notification_channels.zalo_channel import ZaloChannel
    from app.gateways.zalo import zalo_gateway
    from app.tasks.delivery_tasks import _is_permanent_error

    assert _is_permanent_error(f"Zalo error {ma}: {chu}") is kq_cu, "HẠ TẦNG: bảng ghi cứng lệch công thức cũ"
    assert (kq_cu != kq_moi) is doi, "HẠ TẦNG: cột ĐỔI ghi sai"
    with patch.object(zalo_gateway, "get_access_token", new=AsyncMock(return_value="at_z1")), \
            _zalo_gia(_tra_json({"error": ma, "message": chu})):
        kq = await ZaloChannel().execute_delivery(_giao_hang_gia(), AsyncMock())
    assert _is_permanent_error(kq.error_message) is kq_moi, "phân loại sau Z1 lệch bảng: %r" % kq.error_message


@pytest.mark.asyncio
async def test_z1_8_zalo_bot_doi_chu_phan_loai():
    """Zalo Bot (``zalo_bot.py:74``): ở ``65c5915a`` kênh bot ghi ``Zalo Bot error <mã>: <description>``;
    description chứa ``user_not_found`` ⇒ VĨNH VIỄN. Sau Z1 ⇒ TẠM THỜI (ĐỔI — owner quyết).
    Định dạng của ``zalo_bot_channel.py:160`` (không đổi ở Z1) chép lại ở đây để tính."""
    from app.gateways.zalo_bot import ZaloBotGateway
    from app.tasks.delivery_tasks import _is_permanent_error

    assert _is_permanent_error("Zalo Bot error 400: user_not_found") is True  # 65c5915a
    with _zalo_gia(_tra_json({"ok": False, "error_code": 400, "description": "user_not_found"}),
                   module="app.gateways.zalo_bot"):
        kq = await ZaloBotGateway().send_message("chat", "hi")
    assert _is_permanent_error(f"Zalo Bot error {kq.error_code}: {kq.error_message}") is False


# ===========================================================================
# Z1-8b — Codex lượt 1 K2: MỌI DẠNG MÃ phân loại BẰNG 65c5915a (phần mã không thuộc (b))
# ===========================================================================

_CHU_TRUNG_TINH = "Template khong hop le"


def _z1_51fef871_chu(ma) -> str:
    """Bản CHÉP công thức của Z1 lượt đầu (``51fef871``): ``-?[0-9]{1,6}`` ⇒ ``int``. Chỉ để
    tự kiểm cột ``kq_51fef871`` của bảng (cột ấy là lý do K2 CHẶN), KHÔNG dùng để đo mã."""
    if isinstance(ma, int) and not isinstance(ma, bool):
        so = ma
    elif isinstance(ma, str) and re.fullmatch(r"-?[0-9]{1,6}", ma):
        so = int(ma)
    else:
        so = -997
    return f"Zalo error {so}: provider_error"


#: (mã THÔ của Zalo, ``_is_permanent_error`` ở 65c5915a, ở 51fef871). 65c5915a ghi
#: ``f"Zalo error {mã}: {chữ}"`` (``str()`` của giá trị thô); chữ trung tính. Sau sửa: PHẢI
#: bằng cột 65c5915a cho MỌI hàng. Các hàng cột 2 ≠ cột 3 là chỗ Z1 lượt đầu đổi phân loại.
_BANG_MA_K2 = [
    (-216, True, True), (-2160, True, True), (-2160000, True, True), (216, False, False),
    ("-216", True, True), ("0216", False, False), ("-0", False, False), ("abc", False, False),
    ("-0216", False, True),       # Codex K2: số 0 đầu ⇒ Z1 lượt đầu dead-letter ngay
    ("-00216", False, True),
    ("-02160", False, True),
    (" -216", False, False),
    ("-216 ", True, False),       # khoảng trắng cuối
    ("-216\n", True, False),
    ("+216", False, False),
    ("+-216", False, False),
    ("-2160000", True, False),    # chuỗi > 6 chữ số
    ("-216.0", True, False),      # chuỗi số thực
    (-216.0, True, False),        # số thực JSON
    (-230.5, True, False),
    (216.0, False, False),
    ("-216abc", True, False),
    ("no_phone", True, False),    # mã là chữ chứa phần tử PERMANENT_ERRORS
    ("x Zalo error -230", True, False),
    (None, False, False),
    (True, False, False),
    ([-216], False, False),
    ({"c": -216}, False, False),
]


def _phan_ma_hop_le(ma) -> set:
    """Phần mã ĐƯỢC PHÉP ra ngoài: số chuẩn tắc, ``-997``, hoặc hằng ``PERMANENT_ERRORS``."""
    from app.gateways.zalo import ZALO_UNREADABLE_CODE, normalize_zalo_code
    from app.tasks.delivery_tasks import PERMANENT_ERRORS

    hop_le = {str(ZALO_UNREADABLE_CODE)}
    hop_le |= {m[len("Zalo error "):] if m.startswith("Zalo error ") else m for m in PERMANENT_ERRORS}
    if normalize_zalo_code(ma) != ZALO_UNREADABLE_CODE:
        hop_le.add(str(normalize_zalo_code(ma)))
    return hop_le


@pytest.mark.asyncio
@pytest.mark.parametrize("ma,kq_65c5915a,kq_51fef871", _BANG_MA_K2)
async def test_z1_8b_phan_loai_moi_dang_ma_bang_65c5915a(ma, kq_65c5915a, kq_51fef871):
    """Kênh THẬT + ``_is_permanent_error`` THẬT trên kết quả cổng mang mã ``ma`` ⇒ phân loại
    BẰNG 65c5915a; phần mã ra ngoài chỉ thuộc tập hợp lệ. Đỏ khi quay lại chuẩn hoá cũ
    (biến thể z1b-a) ở các hàng cột 2 ≠ cột 3."""
    from app.gateways.zalo import ZaloSendResult
    from app.tasks.delivery_tasks import _is_permanent_error

    assert _is_permanent_error(f"Zalo error {ma}: {_CHU_TRUNG_TINH}") is kq_65c5915a, (
        "HẠ TẦNG: cột 65c5915a lệch công thức cũ")
    assert _is_permanent_error(_z1_51fef871_chu(ma)) is kq_51fef871, "HẠ TẦNG: cột 51fef871 lệch công thức Z1 đầu"
    kq, _ = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code=ma, error_message=_CHU_TRUNG_TINH))
    assert _is_permanent_error(kq.error_message) is kq_65c5915a, (
        "phân loại ĐỔI so với 65c5915a cho mã %r: %r" % (ma, kq.error_message))
    m = re.fullmatch(r"Zalo error (.+): provider_error", kq.error_message)
    assert m and m.group(1) in _phan_ma_hop_le(ma), "phần mã ra ngoài không thuộc tập hợp lệ: %r" % kq.error_message


@pytest.mark.asyncio
async def test_z1_8b_ma_tho_mang_dau_giu_phan_loai_va_sach():
    """Mã thô = phần tử vĩnh viễn + DẤU (``"-216<dấu>"`` ⇒ 65c5915a VĨNH VIỄN): kênh giữ
    VĨNH VIỄN mà dấu không ra ``ChannelResult`` / log."""
    from app.gateways.zalo import ZaloSendResult
    from app.tasks.delivery_tasks import _is_permanent_error

    de = _dau()
    ma = "-216" + de
    assert _is_permanent_error(f"Zalo error {ma}: {_CHU_TRUNG_TINH}") is True  # 65c5915a
    kq, cap = await _kenh_voi_ket_qua(ZaloSendResult(success=False, error_code=ma, error_message="x"))
    # Codex lượt 2 K3 (quét cùng khuôn): sự kiện log CÓ mặt với mã đã chuẩn hoá.
    assert _co_su_kien(cap, "Zalo delivery failed", delivery_id=7, error_code=-997, error_label="provider_error"), (
        "HẠ TẦNG: không có sự kiện lỗi kênh đúng mã / nhãn: %s" % _su_kien_tho(cap))
    assert _lo(repr(kq) + _su_kien_tho(cap), de) == [], "mã thô mang dấu lọt qua kênh"
    assert kq.error_message == "Zalo error -216: provider_error", repr(kq.error_message)
    assert _is_permanent_error(kq.error_message) is True


@pytest.mark.asyncio
async def test_z1_8b_task_ma_0216_thu_lai_khong_dead_letter(setup_test_database):
    """(d) Trọn đường ``execute_notification_delivery`` (Codex K2): Zalo trả ``"error": "-0216"``
    ⇒ 65c5915a THỬ LẠI (``retry_scheduled``), không dead-letter ngay lần đầu."""
    from app.gateways.zalo import zalo_gateway

    did = await _tao_giao_hang(max_retries=5)
    with _ha_tang_task(), patch.object(zalo_gateway, "get_access_token", new=AsyncMock(return_value="at_z1")), \
            _zalo_gia(_tra_json({"error": "-0216", "message": _CHU_TRUNG_TINH})):
        kq = await _chay_task(did)
    trang_thai, cot = await _doc_cot(did)
    assert kq["status"] == "retry_scheduled", "mã \"-0216\" bị dead-letter ngay: %r / %s / %r" % (kq, trang_thai, cot)
    assert cot == "Zalo error -997: provider_error", "định dạng cột lệch: %r" % cot


#: Zalo Bot: (mã THÔ, 65c5915a). 65c5915a ghi ``f"Zalo Bot error {mã}: {description}"``.
_BANG_MA_BOT_K2 = [
    (400, False), (-216, False), ("-0216", False), ("400 ", False),
    ("no_phone", True), ("user_not_found", True), ("x empty_text", True), (None, False),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("ma,kq_65c5915a", _BANG_MA_BOT_K2)
async def test_z1_8b_zalo_bot_phan_loai_moi_dang_ma_bang_65c5915a(ma, kq_65c5915a):
    """Zalo Bot: cổng THẬT (mạng giả) ⇒ kênh THẬT ⇒ ``_is_permanent_error`` BẰNG 65c5915a
    (``"no_phone"`` làm mã ⇒ 51fef871 chuẩn hoá thành ``-997`` ⇒ TẠM THỜI — đổi phân loại)."""
    from app.services.notification_channels.zalo_bot_channel import ZaloBotChannel
    from app.tasks.delivery_tasks import _is_permanent_error

    assert _is_permanent_error(f"Zalo Bot error {ma}: {_CHU_TRUNG_TINH}") is kq_65c5915a, "HẠ TẦNG"
    repo = MagicMock()
    repo.get_active_by_user_id = AsyncMock(return_value=SimpleNamespace(chat_id="chat_z1", user_id=42))
    giao = SimpleNamespace(id=9, user_id=42, payload_snapshot={"title": "T", "message": "M"})
    with patch("app.repositories.staff_zalo_bot_link_repository.StaffZaloBotLinkRepository", return_value=repo), \
            _zalo_gia(_tra_json({"ok": False, "error_code": ma, "description": _CHU_TRUNG_TINH}),
                      module="app.gateways.zalo_bot"):
        kq = await ZaloBotChannel().execute_delivery(giao, AsyncMock())
    assert kq.success is False and kq.error_message.startswith("Zalo Bot error "), "HẠ TẦNG: %r" % (kq,)
    assert _is_permanent_error(kq.error_message) is kq_65c5915a, (
        "phân loại Zalo Bot ĐỔI so với 65c5915a cho mã %r: %r" % (ma, kq.error_message))


# ===========================================================================
# Codex lượt 1 K1 — mã THÔ không vào ``repr`` / ``str`` của kết quả cổng
# ===========================================================================


def test_z1_k1_ket_qua_gui_repr_khong_mang_ma_tho():
    """(g) ``ZaloSendResult.error_code`` giữ NGUYÊN giá trị (để so ``-201``) nhưng không vào
    ``repr`` / ``str`` / f-string / ``%``. Cùng luật cho ``ZaloBotSendResult.raw_error_code``.
    Đỏ khi bỏ ``repr=False`` (biến thể z1b-d)."""
    from app.gateways.zalo import ZaloSendResult
    from app.gateways.zalo_bot import ZaloBotSendResult

    de = _dau()
    kq = ZaloSendResult(success=False, error_code="-201" + de, error_message="provider_error")
    bot = ZaloBotSendResult(success=False, error_code=-997, error_message="provider_error", raw_error_code="x" + de)
    chu = repr(kq) + str(kq) + f"{kq} {kq!r}" + "%s %r" % (kq, kq) + repr(bot) + str(bot)
    assert _lo(chu, de) == [], "kết quả cổng mang mã thô: %s" % chu
    assert kq.error_code == "-201" + de and bot.raw_error_code == "x" + de, "giá trị mã thô bị đổi"
    assert ZaloSendResult(success=False, error_code=-201).error_code == -201


@pytest.mark.asyncio
async def test_z1_k1_gui_201_van_lam_moi_va_gui_lai():
    """Luồng ``-201`` (so ``error_code`` THÔ) không đổi: lượt 1 ``-201`` ⇒ làm mới đúng 1 lần ⇒
    gửi lại thành công."""
    from app.gateways.zalo import ZaloGateway

    luot = []

    def _h(request: httpx.Request) -> httpx.Response:
        luot.append(request.headers.get("access_token"))
        if len(luot) == 1:
            return httpx.Response(200, json={"error": -201, "message": "het han"})
        return httpx.Response(200, json={"error": 0, "data": {"msg_id": "m2"}})

    lam_moi = AsyncMock(return_value=("at_moi", "rt_moi"))
    with patch.object(ZaloGateway, "get_access_token", new=AsyncMock(return_value="at_cu")), \
            patch.object(ZaloGateway, "refresh_access_token", new=lam_moi), _zalo_gia(_h):
        kq = await ZaloGateway().send_template_message("84901234567", "tpl", {"a": "b"})
    assert kq.success is True and kq.msg_id == "m2", repr(kq)
    assert lam_moi.await_count == 1 and luot == ["at_cu", "at_moi"], (lam_moi.await_count, luot)


# ===========================================================================
# Z1-9 — webhook ghi chữ Zalo vào cột (``routers/zalo_webhooks.py:263``)
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_9d_webhook_callback_loi_cot_khong_mang_chu_zalo(client):
    """(d) cột — điểm vào ``POST /api/webhooks/zalo`` (chữ ký hợp lệ). Đỏ khi M13."""
    from app.database import AsyncSessionLocal
    from app.gateways.zalo import zalo_gateway
    from app.models.notification_delivery import NotificationDelivery

    dm, ds = _dau(), _dau()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            d = NotificationDelivery(event="z1_webhook", channel="zalo", status="sent",
                                     provider_message_id="msg_z1_webhook")
            s.add(d)
            await s.flush()
            did = d.id
    than = json.dumps({"event_name": "oa_send_template", "msg_id": "msg_z1_webhook",
                       "error": "-216%s" % dm, "status": "FAILED %s" % ds})
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True):
        r = await client.post("/api/webhooks/zalo", content=than.encode(),
                              headers={"Content-Type": "application/json", "X-ZEvent-Signature": "z1"})
    trang_thai, cot = await _doc_cot(did)
    assert r.status_code == 200 and trang_thai == "failed", "HẠ TẦNG: %s / %s" % (r.status_code, trang_thai)
    assert _lo(cot, dm, ds) == [], "cột mang chữ Zalo từ webhook: %r" % cot
    assert cot == "Zalo callback error -997: provider_error", "định dạng cột lệch: %r" % cot


def _co_su_kien(cap: list, event: str, **truong) -> bool:
    """Có sự kiện ``event`` mang ĐÚNG các trường ``truong`` (so bằng ``==``)."""
    return any(ev.get("event") == event and all(ev.get(k) == v for k, v in truong.items()) for ev in cap)


def _ghi_log_day_du(cap: list, caplog) -> str:
    """Bồn (a) + (b) + log ``logging`` thường (``caplog``) của CÙNG request."""
    return _su_kien_tho(cap) + "\n" + _qua_bo_che(cap) + "\n" + caplog.text


@pytest.mark.asyncio
async def test_z1_9ad_webhook_callback_loi_log_va_cot_khong_mang_chu_zalo(client, caplog):
    """Codex lượt 1 K4 — CÙNG dấu ở ``status`` + ``error`` của callback (chữ ký hợp lệ): log
    (thô + sau processor thật + ``caplog``) LẪN cột đều sạch; callback đi ĐÚNG nhánh cập nhật.
    Đỏ khi trả ``raw_data=data`` (biến thể z1b-b)."""
    from app.database import AsyncSessionLocal
    from app.gateways.zalo import zalo_gateway
    from app.models.notification_delivery import NotificationDelivery

    dm, ds = _dau(), _dau()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            d = NotificationDelivery(event="z1_webhook", channel="zalo", status="sent",
                                     provider_message_id="msg_z1_webhook_log")
            s.add(d)
            await s.flush()
            did = d.id
    than = json.dumps({"event_name": "oa_send_template", "msg_id": "msg_z1_webhook_log",
                       "error": "-216%s" % dm, "status": "FAILED %s" % ds})
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), \
            structlog.testing.capture_logs() as cap:
        r = await client.post("/api/webhooks/zalo", content=than.encode(),
                              headers={"Content-Type": "application/json", "X-ZEvent-Signature": "z1"})
    trang_thai, cot = await _doc_cot(did)
    assert r.status_code == 200 and trang_thai == "failed", "HẠ TẦNG: %s / %s" % (r.status_code, trang_thai)
    assert _co_su_kien(cap, "Zalo webhook received", event_name="oa_send_template", signature_valid=True,
                       error_code=-997), "HẠ TẦNG: thiếu sự kiện nhận webhook đúng mã: %s" % _su_kien_tho(cap)
    assert _co_su_kien(cap, "Delivery status updated via Zalo webhook", delivery_id=did, new_status="failed"), (
        "HẠ TẦNG: callback không đi nhánh cập nhật: %s" % _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), dm, ds) == [], "log webhook mang chữ Zalo: %s" % _su_kien_tho(cap)
    assert _lo(cot, dm, ds) == [] and cot == "Zalo callback error -997: provider_error", repr(cot)


def _app_webhook_khong_csdl(db=None):
    """Router webhook THẬT gắn vào app tối giản; ``get_db`` thay bằng phiên giả (``db`` hoặc
    ``AsyncMock``) — chỉ dùng cho nhánh KHÔNG cần CSDL thật."""
    from fastapi import FastAPI

    from app.database import get_db
    from app.routers.zalo_webhooks import router

    a = FastAPI()
    a.include_router(router)

    async def _db():
        yield db if db is not None else AsyncMock()

    a.dependency_overrides[get_db] = _db
    return a


async def _goi_webhook(than: dict, chu_ky: str = "z1", them_header: dict = None, db=None):
    async with _ASYNC_CLIENT_GOC(transport=httpx.ASGITransport(app=_app_webhook_khong_csdl(db)),
                                 base_url="http://test") as c:
        return await c.post("/api/webhooks/zalo", content=json.dumps(than).encode(),
                            headers={"Content-Type": "application/json", "X-ZEvent-Signature": chu_ky,
                                     **(them_header or {})})


@pytest.mark.asyncio
async def test_z1_9a_webhook_log_nhan_khong_mang_status_error_truoc_kiem_chu_ky(caplog):
    """(a)+(b) K4: dòng ``Zalo webhook received`` ghi TRƯỚC khi kiểm chữ ký ⇒ chữ ký SAI vẫn
    ghi; dấu ở ``status`` / ``error`` KHÔNG được vào log. Nhánh đúng: bị từ chối, không ghi CSDL.
    Đỏ khi trả ``raw_data=data`` (biến thể z1b-b). Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    dm, ds = _dau(), _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "oa_send_template", "msg_id": "msg_z1",
                                "error": "-216%s" % dm, "status": "FAILED %s" % ds})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name="oa_send_template", signature_valid=False,
                       error_code=-997, msg_id="msg_z1"), "HẠ TẦNG: thiếu sự kiện nhận: %s" % _su_kien_tho(cap)
    assert any(str(ev.get("event", "")).startswith("Zalo delivery-status callback rejected") for ev in cap), (
        "HẠ TẦNG: callback chữ ký sai không đi nhánh từ chối: %s" % _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), dm, ds) == [], "log webhook mang chữ Zalo: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_9c_webhook_chu_ky_nem_log_chi_ten_lop(caplog):
    """(a)+(b) K4: ``verify_webhook_signature`` ném ngoại lệ mang dấu ⇒ log chỉ tên lớp.
    Đỏ khi trả ``error=str(e)`` (biến thể z1b-c). Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", side_effect=RuntimeError("chu ky hong %s" % de)), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "oa_send_template", "msg_id": "msg_z1", "error": 0})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "verify_webhook_signature raised", error_type="RuntimeError"), (
        "HẠ TẦNG: thiếu sự kiện chữ ký ném: %s" % _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log mang chữ ngoại lệ chữ ký: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_9a_webhook_feedback_hong_log_chi_ten_lop(caplog):
    """(a)+(b) cùng khuôn K4 (quét cả tệp): ``ValidationError`` của feedback nhúng giá trị
    payload ⇒ log chỉ tên lớp. Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway
    from app.utils.exceptions import ValidationError

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), patch(
            "app.services.admission_survey_service.record_feedback",
            new=AsyncMock(side_effect=ValidationError("rate out of range 1..5: %s" % de))), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "user_feedback", "message": {"rate": 9, "tracking_id": "t1"}})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo user_feedback malformed — 200-acked, not persisted", error_type="ValidationError"), (
        "HẠ TẦNG: feedback hỏng không đi nhánh malformed: %s" % _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log feedback mang dấu: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_9a_webhook_feedback_rate_la_khong_vao_log(caplog):
    """(a)+(b) cùng khuôn K4: ``rate`` không phải số nguyên (ghi TRƯỚC khi kiểm chữ ký) ⇒ log
    ghi ``rate=None``. Nhánh đúng: chữ ký sai ⇒ từ chối. Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        # Codex lượt 2 K4: tracking_id phải đúng khuôn hệ thống phát (``survey_<16 hex>``) mới được ghi nguyên.
        r = await _goi_webhook({"event_name": "user_feedback",
                                "message": {"rate": de, "tracking_id": "survey_0123456789abcdef"}})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name="user_feedback",
                       tracking_id="survey_0123456789abcdef"), (
        "HẠ TẦNG: thiếu sự kiện nhận feedback: %s" % _su_kien_tho(cap))
    assert any(str(ev.get("event", "")).startswith("Zalo user_feedback rejected") for ev in cap), "HẠ TẦNG: nhánh"
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log feedback mang rate lạ: %s" % _su_kien_tho(cap)
    assert _co_su_kien(cap, "Zalo webhook received", rate=None), "rate lạ không thành None"


# ===========================================================================
# Codex lượt 2 K2a — ``event_name`` THÔ không vào log (log nhận ghi TRƯỚC khi kiểm chữ ký)
# ===========================================================================


def _cay_router_webhook():
    import ast

    return ast.parse((BACKEND / "app" / "routers" / "zalo_webhooks.py").read_text(encoding="utf-8"))


def _cac_loi_goi_log(cay) -> list:
    """Mọi lời gọi ``log.<mức>(...)`` trong cây (kể cả lệnh trải nhiều dòng)."""
    import ast

    return [n for n in ast.walk(cay) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "log"]


def _co_su_kien_dau(cap: list, dau_event: str, **truong) -> bool:
    """Như ``_co_su_kien`` nhưng so TIỀN TỐ của ``event`` (thông điệp từ chối rất dài)."""
    return any(str(ev.get("event", "")).startswith(dau_event) and all(ev.get(k) == v for k, v in truong.items())
               for ev in cap)


def test_z1_k2a_tap_su_kien_khop_nhanh_xu_ly():
    """Tĩnh (CLAUDE.md §7): ``_HANDLED_EVENT_NAMES`` BẰNG tập hằng của MỌI phép so ``event_name ==`` /
    ``event_name in (…)`` trong router — thêm nhánh mà quên tập (hoặc ngược lại) ⇒ đỏ."""
    import ast

    from app.routers.zalo_webhooks import _HANDLED_EVENT_NAMES

    ten = set()
    for n in ast.walk(_cay_router_webhook()):
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "event_name":
            for op, ve_phai in zip(n.ops, n.comparators):
                if isinstance(op, ast.Eq) and isinstance(ve_phai, ast.Constant):
                    ten.add(ve_phai.value)
                elif isinstance(op, ast.In) and isinstance(ve_phai, (ast.Tuple, ast.List, ast.Set)):
                    ten |= {e.value for e in ve_phai.elts if isinstance(e, ast.Constant)}
    assert ten, "HẠ TẦNG: không đọc được phép so event_name nào"
    assert ten == set(_HANDLED_EVENT_NAMES), "tập sự kiện lệch nhánh xử lý: %s ≠ %s" % (
        sorted(ten), sorted(_HANDLED_EVENT_NAMES))


def test_z1_k2a_moi_log_event_name_qua_nhan_an_toan():
    """Tĩnh: MỌI lời gọi ``log.*`` trong router có ``event_name=`` truyền ``_safe_event_label(...)``
    (log nhận ×2 + log từ chối ×1; lệnh trải nhiều dòng vẫn thấy vì đọc cây AST)."""
    import ast

    sai, dem = [], 0
    for c in _cac_loi_goi_log(_cay_router_webhook()):
        for kw in c.keywords:
            if kw.arg == "event_name":
                dem += 1
                v = kw.value
                if not (isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "_safe_event_label"):
                    sai.append(c.lineno)
    assert dem >= 3, "HẠ TẦNG: chỉ thấy %d lời gọi log có event_name" % dem
    assert sai == [], "dòng log ghi event_name KHÔNG qua _safe_event_label: %s" % sai


#: Dạng ``event_name`` lạ mang dấu (giá trị JSON tự do).
_EVENT_NAME_LA = {
    "chuoi_tu_do": lambda d: "oa_send_template %s" % d,
    "chuoi_dai": lambda d: "x" * 5000 + d,
    "doi_tuong_long": lambda d: {"ten": d},
    "danh_sach": lambda d: ["oa_send_template", d],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("dang", sorted(_EVENT_NAME_LA))
async def test_z1_k2a_event_name_la_chu_ky_sai_log_nhan_co_dinh(dang, caplog):
    """(a)+(b) ``event_name`` lạ mang dấu + chữ ký SAI ⇒ sự kiện ``Zalo webhook received`` CÓ mặt với
    nhãn cố định ``unknown``; dấu không vào log. Luồng không đổi: tên lạ không khớp nhánh nào ⇒
    không sự kiện nhánh nào, vẫn 200. Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False) as xac_minh, \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": _EVENT_NAME_LA[dang](de), "msg_id": "msg_z1", "error": 0})
    assert r.status_code == 200 and r.json() == {"status": "ok"}, "HẠ TẦNG: %s %s" % (r.status_code, r.text)
    assert xac_minh.call_count == 1, "HẠ TẦNG: không đi tới bước kiểm chữ ký"
    assert _co_su_kien(cap, "Zalo webhook received", event_name="unknown", signature_valid=False,
                       msg_id="msg_z1"), "thiếu sự kiện nhận với nhãn cố định: %s" % _su_kien_tho(cap)[:3000]
    assert [ev.get("event") for ev in cap] == ["Zalo webhook received"], (
        "tên lạ lại đi vào một nhánh xử lý: %s" % [ev.get("event") for ev in cap])
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log mang event_name thô: %s" % _su_kien_tho(cap)[:3000]


_TU_CHOI_GIAO = "Zalo delivery-status callback rejected"

#: (event_name hợp lệ, header thêm, tiền tố sự kiện NHÁNH mong đợi khi chữ ký sai, nhánh có ghi event_name?)
_SU_KIEN_HOP_LE = [
    ("oa_send_text", {}, _TU_CHOI_GIAO, True),
    ("oa_send_template", {}, _TU_CHOI_GIAO, True),
    ("user_received_message", {"X-ZEvent-Server": "ZNS"}, _TU_CHOI_GIAO, True),
    ("user_received_message", {}, None, False),  # biên nhận đọc chat: không nhánh nào
    ("user_feedback", {}, "Zalo user_feedback rejected", False),
    ("user_follow_oa", {}, "Zalo user followed OA", False),
    ("user_unfollow_oa", {}, "Zalo user unfollowed OA", False),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("ten,them_header,nhanh,nhanh_co_ten", _SU_KIEN_HOP_LE)
async def test_z1_k2a_event_name_hop_le_log_giu_dung_ten(ten, them_header, nhanh, nhanh_co_ten):
    """(a) ``event_name`` thuộc tập xử lý ⇒ log nhận (và log từ chối) giữ ĐÚNG tên; nhánh xử lý vẫn
    chạy như cũ (chữ ký sai ⇒ từ chối). Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    than = {"event_name": ten, "msg_id": "msg_z1", "follower": {"id": "1234567890"},
            "message": {"tracking_id": "survey_0123456789abcdef", "rate": 5}}
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook(than, them_header=them_header)
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name=ten, signature_valid=False), (
        "log nhận không giữ đúng tên %r: %s" % (ten, _su_kien_tho(cap)))
    if nhanh is None:
        assert [ev.get("event") for ev in cap] == ["Zalo webhook received"], _su_kien_tho(cap)
    else:
        assert _co_su_kien_dau(cap, nhanh), "nhánh %r không chạy: %s" % (nhanh, _su_kien_tho(cap))
    if nhanh_co_ten:
        assert _co_su_kien_dau(cap, nhanh, event_name=ten), "log từ chối không giữ đúng tên: %s" % _su_kien_tho(cap)


# ===========================================================================
# Codex lượt 2 K2b — nhánh feedback ném ngoại lệ KHÁC ``ValidationError``: chỉ tên lớp
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_k2b_feedback_ngoai_le_khac_log_chi_ten_lop(caplog):
    """(a)+(b) chữ ký HỢP LỆ, ``record_feedback`` ném ``RuntimeError`` mang dấu ⇒ sự kiện
    ``…handler failed unexpectedly`` CÓ mặt với ``error_type``, KHÔNG ``exc_info`` / traceback, dấu
    không vào log; vẫn 200, không commit. Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), patch(
            "app.services.admission_survey_service.record_feedback",
            new=AsyncMock(side_effect=RuntimeError("feedback hong %s" % de))) as ghi, \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "user_feedback",
                                "message": {"rate": 5, "tracking_id": "survey_0123456789abcdef"}})
    assert r.status_code == 200 and ghi.await_count == 1, "HẠ TẦNG: %s / %s" % (r.status_code, ghi.await_count)
    ev = [e for e in cap if e.get("event") == "Zalo user_feedback handler failed unexpectedly"]
    assert len(ev) == 1, "HẠ TẦNG: không có (đúng một) sự kiện lỗi feedback: %s" % _su_kien_tho(cap)
    assert "exc_info" not in ev[0] and "exception" not in ev[0], "log lỗi feedback mang exc_info / traceback: %r" % ev[0]
    assert ev[0].get("error_type") == "RuntimeError", "log lỗi feedback thiếu error_type: %r" % ev[0]
    assert "Traceback" not in caplog.text, "log thường mang traceback: %s" % caplog.text
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log feedback mang chữ ngoại lệ: %s" % _su_kien_tho(cap)


def test_z1_k2b_router_webhook_khong_log_ngoai_le_tho():
    """Tĩnh (§6 — quét CẢ tệp router): không ``log.exception``, không ``exc_info=``; tên ngoại lệ bắt
    được (``except … as e``) chỉ được vào log dưới dạng ``type(e).__name__``."""
    import ast

    cay = _cay_router_webhook()
    ten_loi = {h.name for h in ast.walk(cay) if isinstance(h, ast.ExceptHandler) and h.name}
    assert ten_loi, "HẠ TẦNG: không thấy except … as … nào"
    sai = []
    for c in _cac_loi_goi_log(cay):
        if c.func.attr == "exception":
            sai.append((c.lineno, "log.exception"))
        for kw in c.keywords:
            if kw.arg == "exc_info":
                sai.append((c.lineno, "exc_info"))
        cho_phep = set()
        for n in ast.walk(c):
            # type(e).__name__  ⇒ Attribute(Call(Name type, [Name e]), "__name__")
            if (isinstance(n, ast.Attribute) and n.attr == "__name__" and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Name) and n.value.func.id == "type"
                    and len(n.value.args) == 1 and isinstance(n.value.args[0], ast.Name)):
                cho_phep.add(id(n.value.args[0]))
        for n in ast.walk(c):
            if isinstance(n, ast.Name) and n.id in ten_loi and id(n) not in cho_phep:
                sai.append((c.lineno, "dùng %s ngoài type(%s).__name__" % (n.id, n.id)))
    assert sai == [], "router webhook log ngoại lệ thô: %s" % sai


# ===========================================================================
# Codex lượt 2 K4 — ``msg_id`` / ``tracking_id`` / ``uid`` / ``user_id`` THÔ không vào log
# ===========================================================================

#: khoá log ⇒ tên khuôn mà ``_safe_log_id`` PHẢI dùng cho khoá ấy.
_KHUON_THEO_KHOA = {"msg_id": "_MSG_ID_RE", "tracking_id": "_TRACKING_ID_RE",
                    "uid": "_ZALO_UID_RE", "user_id": "_ZALO_UID_RE"}


def test_z1_k4_moi_log_dinh_danh_qua_ham_lam_sach():
    """Tĩnh: MỌI lời gọi ``log.*`` trong router có ``msg_id=`` / ``tracking_id=`` / ``uid=`` /
    ``user_id=`` truyền ``_safe_log_id(<giá trị>, <ĐÚNG khuôn của khoá>)``."""
    import ast

    sai, dem = [], 0
    for c in _cac_loi_goi_log(_cay_router_webhook()):
        for kw in c.keywords:
            if kw.arg in _KHUON_THEO_KHOA:
                dem += 1
                v = kw.value
                dung = (isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "_safe_log_id"
                        and len(v.args) == 2 and isinstance(v.args[1], ast.Name)
                        and v.args[1].id == _KHUON_THEO_KHOA[kw.arg])
                if not dung:
                    sai.append((c.lineno, kw.arg))
    assert dem >= 12, "HẠ TẦNG: chỉ thấy %d tham số định danh trong log" % dem
    assert sai == [], "dòng log ghi định danh KHÔNG qua _safe_log_id đúng khuôn: %s" % sai


_DINH_DANH_HOP_LE = [
    ("_MSG_ID_RE", "a1B2_c-3"), ("_MSG_ID_RE", "f" * 128), ("_MSG_ID_RE", "msg_z1"),
    ("_TRACKING_ID_RE", "delivery_5"), ("_TRACKING_ID_RE", "delivery_1234567890123456789"),
    ("_TRACKING_ID_RE", "survey_0123456789abcdef"),
    ("_ZALO_UID_RE", "1234567890123456789"), ("_ZALO_UID_RE", "7"),
]
_DINH_DANH_SAI = [
    ("_MSG_ID_RE", ""), ("_MSG_ID_RE", "f" * 129), ("_MSG_ID_RE", "abc\n"), ("_MSG_ID_RE", "abc def"),
    ("_MSG_ID_RE", "a/b"), ("_MSG_ID_RE", 123), ("_MSG_ID_RE", True), ("_MSG_ID_RE", {"v": "a"}),
    ("_MSG_ID_RE", ["a"]),
    # Codex lượt 3 (NỢ): khoá TẬP KÝ TỰ của ``_MSG_ID_RE`` — chữ có dấu (nới ``[\w-]``) và dấu chấm.
    ("_MSG_ID_RE", "m\u00e3_tin_1"), ("_MSG_ID_RE", "a1.b2"),
    ("_TRACKING_ID_RE", "delivery_"), ("_TRACKING_ID_RE", "delivery_05"), ("_TRACKING_ID_RE", "delivery_5x"),
    ("_TRACKING_ID_RE", "delivery_12345678901234567890"), ("_TRACKING_ID_RE", "t1"),
    ("_TRACKING_ID_RE", "survey_0123456789ABCDEF"), ("_TRACKING_ID_RE", "survey_0123456789abcde"),
    ("_TRACKING_ID_RE", "xdelivery_5"), ("_TRACKING_ID_RE", 5),
    ("_ZALO_UID_RE", "12a"), ("_ZALO_UID_RE", "1" * 33), ("_ZALO_UID_RE", "١٢"),
    ("_ZALO_UID_RE", 1234567890), ("_ZALO_UID_RE", " 12"),
]


@pytest.mark.parametrize("khuon,gia_tri", _DINH_DANH_HOP_LE)
def test_z1_k4_lam_sach_dinh_danh_hop_le_giu_nguyen(khuon, gia_tri):
    import app.routers.zalo_webhooks as w

    assert w._safe_log_id(gia_tri, getattr(w, khuon)) == gia_tri


@pytest.mark.parametrize("khuon,gia_tri", _DINH_DANH_SAI)
def test_z1_k4_lam_sach_dinh_danh_sai_khuon_chi_ghi_co(khuon, gia_tri):
    import app.routers.zalo_webhooks as w

    assert w._safe_log_id(gia_tri, getattr(w, khuon)) == w.INVALID_ID_LABEL
    assert w._safe_log_id(None, getattr(w, khuon)) is None


def test_z1_k4_lam_sach_khong_nhan_lop_con_cua_str():
    """Lớp con ``str`` (``__str__`` / ``__repr__`` tuỳ ý) không được coi là ``str`` hợp lệ."""
    import app.routers.zalo_webhooks as w

    class _Chuoi(str):
        pass

    assert w._safe_log_id(_Chuoi("abc"), w._MSG_ID_RE) == w.INVALID_ID_LABEL
    assert w._safe_event_label(_Chuoi("oa_send_text")) == w.UNKNOWN_EVENT_LABEL


@pytest.mark.parametrize("gia_tri,ky_vong", [
    ("oa_send_text", "oa_send_text"), ("user_feedback", "user_feedback"), ("OA_SEND_TEXT", "unknown"),
    ("oa_send_text ", "unknown"), ("", "unknown"), (None, "unknown"), (7, "unknown"), ({"a": 1}, "unknown"),
])
def test_z1_k2a_bang_nhan_su_kien(gia_tri, ky_vong):
    from app.routers.zalo_webhooks import _safe_event_label

    assert _safe_event_label(gia_tri) == ky_vong


# ===========================================================================
# Codex lượt 3 — tập tên "biết nhưng không xử lý" (log nhận giữ đúng tên, KHÔNG phải nhánh)
# ===========================================================================

#: Bản chép TAY danh sách tài liệu Zalo (``TEN-SU-KIEN-ZALO-TAI-LIEU-2026-12-06.md`` mục A + B, trừ tên
#: router đã xử lý). Khoá CẢ số lượng lẫn nội dung của ``_KNOWN_UNHANDLED_EVENT_NAMES``.
_TEN_BIET_KHONG_XU_LY = (
    "user_send_text", "user_send_image", "user_send_link", "user_send_audio", "user_send_video",
    "user_send_sticker", "user_send_location", "user_send_business_card", "user_send_file",
    "user_click_chatnow", "user_reacted_message", "oa_reacted_message",
    "oa_send_image", "oa_send_gif", "oa_send_list", "oa_send_file", "oa_send_sticker",
    "oa_send_anonymous_text", "oa_send_anonymous_image", "oa_send_anonymous_file", "oa_send_anonymous_sticker",
    "anonymous_send_text", "anonymous_send_image", "anonymous_send_file", "anonymous_send_sticker",
    "user_seen_message",
    "create_group", "user_join_group", "user_request_join_group", "accept_request_join_group",
    "reject_request_join_group", "add_group_admin", "remove_group_admin", "update_group_info",
    "user_out_group", "delete_group",
    "oa_send_group_text", "oa_send_group_image", "oa_send_group_link", "oa_send_group_audio",
    "oa_send_group_location", "oa_send_group_video", "oa_send_group_business_card", "oa_send_group_sticker",
    "oa_send_group_gif", "oa_send_group_file",
    "user_send_group_text", "user_send_group_image", "user_send_group_link", "user_send_group_audio",
    "user_send_group_video", "user_send_group_business_card", "user_send_group_sticker", "user_send_group_gif",
    "user_send_group_file",
    "oa_send_consent", "user_reply_consent", "user_call_oa", "oa_call_user",
    "extension_purchased",
    "user_submit_info", "follow", "unfollow", "add_user_to_tag", "remove_user_from_tag", "remove_tag",
    "widget_interaction_accepted", "widget_failed_to_sync_user_external_id", "user_withdraw", "update_user_info",
    "change_template_status", "change_template_quality", "user_click_response_button",
    "change_oa_daily_quota", "event_journey_time_out", "event_journey_acknowledged",
)


def test_z1_l3_hai_tap_ten_su_kien_khong_giao_nhau():
    """Tập "biết nhưng không xử lý" KHÔNG chứa tên nào của tập rẽ nhánh (một tên chỉ ở MỘT tập)."""
    from app.routers.zalo_webhooks import _HANDLED_EVENT_NAMES, _KNOWN_UNHANDLED_EVENT_NAMES

    assert _HANDLED_EVENT_NAMES and _KNOWN_UNHANDLED_EVENT_NAMES, "HẠ TẦNG: tập rỗng"
    assert not (_HANDLED_EVENT_NAMES & _KNOWN_UNHANDLED_EVENT_NAMES), "hai tập giao nhau: %s" % sorted(
        _HANDLED_EVENT_NAMES & _KNOWN_UNHANDLED_EVENT_NAMES)


def test_z1_l3_tap_biet_khong_xu_ly_dung_danh_sach_tai_lieu():
    """Tập mới BẰNG ĐÚNG danh sách tài liệu (76 tên): thêm / bớt / đổi một tên ⇒ đỏ."""
    from app.routers.zalo_webhooks import _KNOWN_UNHANDLED_EVENT_NAMES

    assert len(_TEN_BIET_KHONG_XU_LY) == len(set(_TEN_BIET_KHONG_XU_LY)) == 76, "HẠ TẦNG: bản chép trong test lệch"
    assert _KNOWN_UNHANDLED_EVENT_NAMES == frozenset(_TEN_BIET_KHONG_XU_LY), "tập lệch tài liệu: thừa %s, thiếu %s" % (
        sorted(_KNOWN_UNHANDLED_EVENT_NAMES - set(_TEN_BIET_KHONG_XU_LY)),
        sorted(set(_TEN_BIET_KHONG_XU_LY) - _KNOWN_UNHANDLED_EVENT_NAMES))


class _ChuoiCon(str):
    pass


#: Tên GẦN GIỐNG tên thuộc tập mới ⇒ vẫn ``unknown`` (không chuẩn hoá, không tiền tố, không mẫu).
_TEN_GAN_GIONG = {
    "hoa_Follow": "Follow",
    "hoa_USER_SEND_TEXT": "USER_SEND_TEXT",
    "hoa_tron_User_send_text": "User_send_text",
    "cach_dau": " user_send_text",
    "cach_cuoi": "user_send_text ",
    "cach_dau_follow": " follow",
    "tab_cuoi": "follow\t",
    "xuong_dong_cuoi": "user_send_text\n",
    "xuong_dong_cuoi_follow": "follow\n",
    "thua_ky_tu": "user_send_textx",
    "thua_ky_tu_follow": "followx",
    "thua_khong_rong": "user_send_text\u200b",
    "chi_tien_to": "user_send_",
    "chi_tien_to_nhom": "oa_send_group_",
    "thieu_ky_tu_cuoi": "follo",
    "cyrillic_e": "user_s\u0435nd_text",
    "cyrillic_o": "f\u043ellow",
    "danh_sach": ["user_send_text"],
    "doi_tuong": {"event_name": "user_send_text"},
    "lop_con_str": _ChuoiCon("user_send_text"),
}


@pytest.mark.parametrize("dang", sorted(_TEN_GAN_GIONG))
def test_z1_l3_ten_gan_giong_van_la_unknown(dang):
    """Bảng tên gần giống tên "biết nhưng không xử lý" ⇒ ``unknown`` (khớp NGUYÊN chuỗi, đúng ``str``)."""
    from app.routers.zalo_webhooks import UNKNOWN_EVENT_LABEL, _safe_event_label

    assert _safe_event_label(_TEN_GAN_GIONG[dang]) == UNKNOWN_EVENT_LABEL


@pytest.mark.asyncio
@pytest.mark.parametrize("ten", ["user_send_text", "follow"])
async def test_z1_l3_ten_biet_khong_xu_ly_log_nhan_giu_dung_ten(ten):
    """(a) Router THẬT: tên thuộc tập mới ⇒ sự kiện ``Zalo webhook received`` CÓ mặt với ĐÚNG tên đó
    (không còn ``unknown``). Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": ten, "sender": {"id": "1234567890"}})
    assert r.status_code == 200 and r.json() == {"status": "ok"}, "HẠ TẦNG: %s %s" % (r.status_code, r.text)
    assert _co_su_kien(cap, "Zalo webhook received", event_name=ten, signature_valid=False), (
        "log nhận không giữ đúng tên %r: %s" % (ten, _su_kien_tho(cap)))


#: Dạng định danh lạ mang dấu (giá trị JSON tự do).
_DANG_ID_LA = {
    "chuoi_tu_do": lambda d: "id la %s" % d,
    "doi_tuong_long": lambda d: {"v": d},
    "danh_sach": lambda d: [d],
}

#: chỗ đặt ⇒ (dựng thân từ giá trị, event_name, khoá trong log nhận).
_CHO_ID = {
    "msg_id_goc": (lambda v: {"msg_id": v}, "oa_send_template", "msg_id"),
    "msg_id_trong_message": (lambda v: {"message": {"msg_id": v}}, "oa_send_template", "msg_id"),
    "tracking_id": (lambda v: {"tracking_id": v}, "oa_send_template", "tracking_id"),
    "uid_sender": (lambda v: {"sender": {"id": v}}, "oa_send_template", "uid"),
    "uid_recipient": (lambda v: {"recipient": {"id": v}}, "oa_send_text", "uid"),
    "uid_user_id": (lambda v: {"user_id": v}, "user_received_message", "uid"),
    "feedback_tracking_id": (lambda v: {"message": {"tracking_id": v}}, "user_feedback", "tracking_id"),
    "feedback_msg_id": (lambda v: {"message": {"msg_id": v}}, "user_feedback", "msg_id"),
    # Codex lượt 3 (NỢ): uid của log nhận NHÁNH feedback (dòng log riêng của ``user_feedback``).
    "feedback_uid_sender": (lambda v: {"sender": {"id": v}}, "user_feedback", "uid"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("cho", sorted(_CHO_ID))
@pytest.mark.parametrize("dang", sorted(_DANG_ID_LA))
async def test_z1_k4_dinh_danh_la_log_nhan_chi_ghi_co(cho, dang, caplog):
    """(a)+(b) định danh lạ mang dấu, chữ ký SAI ⇒ sự kiện ``Zalo webhook received`` CÓ mặt với
    khoá ấy = ``<invalid>``; dấu không vào log. Không cần CSDL."""
    from app.gateways.zalo import zalo_gateway

    dung_than, ten, khoa = _CHO_ID[cho]
    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": ten, **dung_than(_DANG_ID_LA[dang](de))})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name=ten, signature_valid=False, **{khoa: "<invalid>"}), (
        "log nhận không ghi %s=<invalid>: %s" % (khoa, _su_kien_tho(cap)))
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log nhận mang định danh thô: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
@pytest.mark.parametrize("cho,gia_tri", [
    ("msg_id_goc", "a1B2_c-3"), ("msg_id_trong_message", "f0e1d2c3b4a5"), ("tracking_id", "delivery_5"),
    ("uid_sender", "1234567890123456789"), ("uid_recipient", "987654321"), ("uid_user_id", "42"),
    ("feedback_tracking_id", "survey_0123456789abcdef"), ("feedback_msg_id", "m1"),
    ("feedback_uid_sender", "1234567890"),
])
async def test_z1_k4_dinh_danh_hop_le_log_nhan_giu_nguyen(cho, gia_tri):
    """(a) định danh đúng khuôn ⇒ log nhận giữ NGUYÊN giá trị (khả năng đối soát không mất)."""
    from app.gateways.zalo import zalo_gateway

    dung_than, ten, khoa = _CHO_ID[cho]
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": ten, **dung_than(gia_tri)})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name=ten, **{khoa: gia_tri}), (
        "log nhận không giữ %s=%r: %s" % (khoa, gia_tri, _su_kien_tho(cap)))


@pytest.mark.asyncio
@pytest.mark.parametrize("ten,su_kien", [("user_follow_oa", "Zalo user followed OA"),
                                         ("user_unfollow_oa", "Zalo user unfollowed OA")])
@pytest.mark.parametrize("dang", sorted(_DANG_ID_LA))
async def test_z1_k4_follow_uid_la_chi_ghi_co(ten, su_kien, dang, caplog):
    """(a)+(b) §6: ``follower.id`` lạ mang dấu ⇒ log nhận ``uid`` VÀ log follow/unfollow ``user_id`` đều
    ``<invalid>``; dấu không vào log. Dạng hợp lệ: ca ``…follow_uid_hop_le…``."""
    from app.gateways.zalo import zalo_gateway

    de = _dau()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": ten, "follower": {"id": _DANG_ID_LA[dang](de)}})
    assert r.status_code == 200, "HẠ TẦNG: %s" % r.status_code
    assert _co_su_kien(cap, "Zalo webhook received", event_name=ten, uid="<invalid>"), _su_kien_tho(cap)
    assert _co_su_kien(cap, su_kien, user_id="<invalid>"), "log follow không ghi user_id=<invalid>: %s" % (
        _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), de) == [], "log follow mang uid thô: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
@pytest.mark.parametrize("ten,su_kien", [("user_follow_oa", "Zalo user followed OA"),
                                         ("user_unfollow_oa", "Zalo user unfollowed OA")])
async def test_z1_k4_follow_uid_hop_le_giu_nguyen(ten, su_kien):
    from app.gateways.zalo import zalo_gateway

    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=False), \
            structlog.testing.capture_logs() as cap:
        await _goi_webhook({"event_name": ten, "follower": {"id": "1234567890123456789"}})
    assert _co_su_kien(cap, "Zalo webhook received", uid="1234567890123456789"), _su_kien_tho(cap)
    assert _co_su_kien(cap, su_kien, user_id="1234567890123456789"), _su_kien_tho(cap)


class _CsdlGia:
    """Phiên CSDL giả cho ``_handle_delivery_status``: mỗi ``execute`` trả lần lượt một hàng (hết ⇒ None)."""

    def __init__(self, *hang):
        self.hang = list(hang)
        self.so_execute = 0
        self.so_commit = 0

    async def execute(self, *a, **kw):
        self.so_execute += 1
        r = MagicMock()
        r.scalar_one_or_none.return_value = self.hang.pop(0) if self.hang else None
        return r

    async def commit(self):
        self.so_commit += 1


@pytest.mark.asyncio
@pytest.mark.parametrize("dang_msg", ["chuoi_tu_do", "doi_tuong_long"])
async def test_z1_k4_callback_khong_tim_thay_log_chi_ghi_co(dang_msg, caplog):
    """(a)+(b) chữ ký HỢP LỆ, ``msg_id`` lạ + ``tracking_id = "delivery_x<dấu>"`` ⇒ hai dòng
    ``Invalid tracking_id format`` + ``Delivery not found for Zalo callback`` CÓ mặt với ``<invalid>``;
    dấu không vào log; không commit. CSDL giả (``execute`` trả None)."""
    from app.gateways.zalo import zalo_gateway

    dm, dt = _dau(), _dau()
    db = _CsdlGia()
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "oa_send_template", "msg_id": _DANG_ID_LA[dang_msg](dm),
                                "tracking_id": "delivery_x%s" % dt, "error": 0}, db=db)
    assert r.status_code == 200 and db.so_execute == 1 and db.so_commit == 0, (
        "HẠ TẦNG: %s / execute=%s / commit=%s" % (r.status_code, db.so_execute, db.so_commit))
    assert _co_su_kien(cap, "Invalid tracking_id format", tracking_id="<invalid>"), _su_kien_tho(cap)
    assert _co_su_kien(cap, "Delivery not found for Zalo callback", msg_id="<invalid>", tracking_id="<invalid>"), (
        "dòng không tìm thấy giao hàng không ghi <invalid>: %s" % _su_kien_tho(cap))
    assert _lo(_ghi_log_day_du(cap, caplog), dm, dt) == [], "log callback mang định danh thô: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_k4_callback_tim_qua_tracking_id_log_chi_ghi_co(caplog):
    """(a)+(b) chữ ký HỢP LỆ, ``msg_id`` tự do mang dấu không khớp hàng nào, ``tracking_id = delivery_5``
    khớp ⇒ ``Webhook fallback…`` + ``Delivery status updated…`` CÓ mặt, ``msg_id=<invalid>``,
    ``tracking_id`` hợp lệ giữ nguyên; dấu không vào log. CSDL giả."""
    from app.gateways.zalo import zalo_gateway

    dm = _dau()
    hang = SimpleNamespace(id=5, status="queued", sent_at=None, provider_message_id=None, error_reason=None)
    db = _CsdlGia(None, hang)
    caplog.set_level(logging.DEBUG)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "oa_send_template", "msg_id": "id la %s" % dm,
                                "tracking_id": "delivery_5", "error": 0}, db=db)
    assert r.status_code == 200 and db.so_execute == 2 and db.so_commit == 1 and hang.status == "sent", (
        "HẠ TẦNG: %s / %s / %s / %s" % (r.status_code, db.so_execute, db.so_commit, hang.status))
    assert _co_su_kien(cap, "Webhook fallback: msg_id lookup missed, found via tracking_id", msg_id="<invalid>",
                       tracking_id="delivery_5", delivery_id=5), _su_kien_tho(cap)
    assert _co_su_kien(cap, "Delivery status updated via Zalo webhook", delivery_id=5, new_status="sent",
                       msg_id="<invalid>"), _su_kien_tho(cap)
    assert _lo(_ghi_log_day_du(cap, caplog), dm) == [], "log callback mang msg_id thô: %s" % _su_kien_tho(cap)


@pytest.mark.asyncio
async def test_z1_k4_callback_msg_id_hop_le_giu_nguyen():
    """(a) ``msg_id`` đúng khuôn khớp hàng ⇒ ``Delivery status updated…`` giữ NGUYÊN ``msg_id``. CSDL giả."""
    from app.gateways.zalo import zalo_gateway

    hang = SimpleNamespace(id=6, status="sent", sent_at=None, provider_message_id="f0e1d2c3", error_reason=None)
    db = _CsdlGia(hang)
    with patch.object(zalo_gateway, "verify_webhook_signature", return_value=True), \
            structlog.testing.capture_logs() as cap:
        r = await _goi_webhook({"event_name": "oa_send_template", "msg_id": "f0e1d2c3", "error": 0}, db=db)
    assert r.status_code == 200 and hang.status == "delivered", "HẠ TẦNG: %s / %s" % (r.status_code, hang.status)
    assert _co_su_kien(cap, "Delivery status updated via Zalo webhook", delivery_id=6, new_status="delivered",
                       msg_id="f0e1d2c3"), _su_kien_tho(cap)


# ===========================================================================
# Z1-10 — Zalo Bot chuyển tiếp ``description`` (``gateways/zalo_bot.py:74``)
# ===========================================================================


@pytest.mark.asyncio
async def test_z1_10g_zalo_bot_ket_qua_khong_mang_description():
    """(g) ``ZaloBotSendResult`` khi API bot trả ``ok=false`` mang dấu. Đỏ khi M14."""
    from app.gateways.zalo_bot import ZaloBotGateway

    dd = _dau()
    with _zalo_gia(_tra_json({"ok": False, "error_code": 400, "description": "bad %s" % dd}),
                   module="app.gateways.zalo_bot"):
        kq = await ZaloBotGateway().send_message("chat", "hi")
    assert kq.success is False and kq.error_code == 400, "HẠ TẦNG: %r" % (kq,)
    assert _lo(repr(kq), dd) == [], "ZaloBotSendResult mang description: %r" % (kq,)


# ===========================================================================
# CHÌA ZALO BOT trong log httpx — đo ĐÚNG như worker (configure_logging("celery")) và web
# ===========================================================================
#
# Tầng CHỦ SỞ HỮU: mức logger ``httpx`` / ``httpcore`` (``log_redaction._MUC_LOGGER``).
# Lớp phòng thủ chiều sâu: ``log_redaction._ZALO_BOT_URL_RE`` trong ``redact_text``.
# Mỗi tiến trình con (worker / web) chạy BỐN kịch bản nối tiếp, mỗi kịch bản một
# lượt ``ZaloBotGateway.send_message`` qua ``MockTransport`` với
# ``ZALO_BOT_TOKEN`` = dấu:
#   sx        — cấu hình như production (cả hai lớp)         ⇒ sạch
#   chi_muc   — chỉ lớp mức logger (quy tắc che bị thay bằng regex không khớp) ⇒ sạch
#   chi_che   — chỉ lớp quy tắc che (logger httpx đặt lại INFO)                ⇒ sạch
#   khong_lop — bỏ cả hai                                     ⇒ dấu PHẢI có mặt
#               (đối chứng: chứng minh bồn đo THẤY được rò rỉ thật)

_DRIVER_HTTPX = r'''
import asyncio, logging, re, sys
proc = sys.argv[1]
if proc == "celery":
    from app.celery_app import celery_app
    # Đúng lời gọi của celery.apps.worker.Worker.setup_logging ⇒ configure_logging("celery")
    celery_app.log.setup(logging.INFO, None, redirect_stdouts=False, hostname="z1@dau-do")
else:
    import app.main  # noqa: F401 — configure_logging("web") như tiến trình web thật
import httpx
from app.core import log_redaction as lr
import app.gateways.zalo_bot as zb

_goc = httpx.AsyncClient


def _h(request):
    return httpx.Response(200, json={"ok": True, "result": {"message_id": "m1"}})


def _tao(*a, **kw):
    kw.pop("transport", None)
    return _goc(*a, transport=httpx.MockTransport(_h), **kw)


zb.httpx.AsyncClient = _tao
_re_goc = getattr(lr, "_ZALO_BOT_URL_RE", None)
_khong_khop = re.compile(r"(?!)")
_muc_goc = logging.getLogger("httpx").level
sys.stderr.write("Z1MUC|httpx=%s|httpcore=%s\n" % (
    logging.getLogger("httpx").getEffectiveLevel(), logging.getLogger("httpcore").getEffectiveLevel()))


def chay(kb, bo_che, bo_muc):
    if _re_goc is not None:
        lr._ZALO_BOT_URL_RE = _khong_khop if bo_che else _re_goc
    logging.getLogger("httpx").setLevel(logging.INFO if bo_muc else _muc_goc)
    sys.stderr.write("Z1MOC|%s|BAT_DAU\n" % kb)
    sys.stderr.flush()
    kq = asyncio.run(zb.ZaloBotGateway().send_message("chat_z1", "xin chao"))
    sys.stderr.flush()
    sys.stderr.write("Z1MOC|%s|HET|success=%s\n" % (kb, kq.success))
    sys.stderr.flush()


chay("sx", False, False)
chay("chi_muc", True, False)
chay("chi_che", False, True)
chay("khong_lop", True, True)
print("Z1_XONG")
'''


def _chay_driver_httpx(proc: str, dau: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "LOG_LEVEL": "INFO", "ZALO_BOT_TOKEN": dau})
    env.pop("PYTHONSTARTUP", None)
    return subprocess.run([sys.executable, "-c", _DRIVER_HTTPX, proc], cwd=str(BACKEND),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=240, env=env)


@pytest.fixture(scope="module")
def httpx_dau() -> str:
    return _dau()


@pytest.fixture(scope="module")
def httpx_worker(httpx_dau) -> subprocess.CompletedProcess:
    return _chay_driver_httpx("celery", httpx_dau)


@pytest.fixture(scope="module")
def httpx_web(httpx_dau) -> subprocess.CompletedProcess:
    return _chay_driver_httpx("web", httpx_dau)


def _doan(r: subprocess.CompletedProcess, kb: str) -> str:
    """Đầu ra (stderr) của MỘT kịch bản, sau khi xác nhận tiến trình chạy hết và cổng đã gửi."""
    out = r.stdout + "\n" + r.stderr
    assert r.returncode == 0 and "Z1_XONG" in out, "HẠ TẦNG: tiến trình con hỏng (rc=%s)\n%s" % (
        r.returncode, r.stderr[-3000:])
    m = re.search(r"Z1MOC\|%s\|BAT_DAU\n(.*?)Z1MOC\|%s\|HET\|success=(\w+)" % (kb, kb), r.stderr, re.S)
    assert m and m.group(2) == "True", "HẠ TẦNG: kịch bản %s không gửi xong" % kb
    return m.group(1)


@pytest.mark.parametrize("proc", ["httpx_worker", "httpx_web"])
def test_z1_httpx_sx_ca_hai_lop_sach(proc, request, httpx_dau):
    """(b) cấu hình như production — chìa bot không có trong log."""
    doan = _doan(request.getfixturevalue(proc), "sx")
    assert httpx_dau not in doan, "chìa Zalo Bot lọt log (%s): %s" % (proc, doan)


@pytest.mark.parametrize("proc", ["httpx_worker", "httpx_web"])
def test_z1_httpx_chi_ha_muc_van_sach(proc, request, httpx_dau):
    """Chỉ lớp MỨC LOGGER (quy tắc che tắt) vẫn sạch. Đỏ khi bỏ hạ mức httpx."""
    doan = _doan(request.getfixturevalue(proc), "chi_muc")
    assert httpx_dau not in doan, "chỉ còn lớp mức logger mà chìa vẫn lọt (%s): %s" % (proc, doan)


@pytest.mark.parametrize("proc", ["httpx_worker", "httpx_web"])
def test_z1_httpx_chi_quy_tac_che_van_sach(proc, request, httpx_dau):
    """Chỉ lớp QUY TẮC CHE (httpx đặt lại INFO): dòng ``HTTP Request:`` CÓ ghi nhưng chìa bị che.
    Đỏ khi bỏ quy tắc che."""
    doan = _doan(request.getfixturevalue(proc), "chi_che")
    assert "HTTP Request:" in doan and "bot-api.zaloplatforms.com" in doan, (
        "HẠ TẦNG: httpx không ghi dòng request khi đặt INFO (%s): %s" % (proc, doan))
    assert httpx_dau not in doan, "chỉ còn quy tắc che mà chìa vẫn lọt (%s): %s" % (proc, doan)


@pytest.mark.parametrize("proc", ["httpx_worker", "httpx_web"])
def test_z1_httpx_doi_chung_bo_ca_hai_lop_thi_lo(proc, request, httpx_dau):
    """Đối chứng: bỏ CẢ HAI lớp ⇒ chìa PHẢI xuất hiện — chứng minh bồn đo thấy rò rỉ thật
    (httpx ghi URL đầy đủ ở INFO, cả ở worker lẫn web)."""
    doan = _doan(request.getfixturevalue(proc), "khong_lop")
    assert httpx_dau in doan and "HTTP Request:" in doan, (
        "ĐỐI CHỨNG hỏng: bỏ cả hai lớp mà không thấy chìa (%s) — bồn đo mù: %s" % (proc, doan))


@pytest.mark.parametrize("dang", [
    "https://bot-api.zaloplatforms.com/bot{d}/sendMessage",
    "https:\\/\\/bot-api.zaloplatforms.com\\/bot{d}\\/sendMessage",
    "https%3A%2F%2Fbot-api.zaloplatforms.com%2Fbot{d}%2FsendMessage",
    'HTTP Request: POST https://bot-api.zaloplatforms.com/bot{d}/getMe "HTTP/1.1 200 OK"',
])
def test_z1_quy_tac_che_url_zalo_bot_moi_dang(dang):
    """Quy tắc che (lớp phòng thủ chiều sâu) phủ dạng ``/``, ``\\/`` (ujson) và ``%2F``; idempotent."""
    from app.core.log_redaction import REDACTED, redact_text

    d = _dau()
    ra = redact_text(dang.format(d=d))
    assert d not in ra and REDACTED in ra, "chìa bot không bị che ở dạng %r: %s" % (dang, ra)
    assert redact_text(ra) == ra, "không idempotent: %s" % ra


def test_z1_quy_tac_che_khong_che_nham_host_khac():
    """``/bot`` của host KHÁC không bị che (quy tắc neo đúng host Zalo Bot)."""
    from app.core.log_redaction import redact_text

    s = "https://example.com/bot12345/sendMessage"
    assert redact_text(s) == s


def test_z1_host_zalo_bot_hai_ban_chep_bang_nhau():
    """CLAUDE.md §7: host trong bộ che là bản CHÉP của ``ZALO_BOT_API_BASE`` ⇒ khoá bằng nhau."""
    from app.core.log_redaction import ZALO_BOT_API_HOST
    from app.gateways.zalo_bot import ZALO_BOT_API_BASE

    assert ZALO_BOT_API_BASE == "https://" + ZALO_BOT_API_HOST


def test_z1_muc_logger_thu_vien_http_trong_cau_hinh():
    """Tĩnh: ``_MUC_LOGGER`` hạ ``httpx`` / ``httpcore`` / ``urllib3`` ≥ WARNING."""
    from app.core.log_redaction import _MUC_LOGGER

    muc = dict(_MUC_LOGGER)
    thieu = [t for t in ("httpx", "httpcore", "urllib3") if muc.get(t, 0) < logging.WARNING]
    assert thieu == [], "logger thư viện HTTP chưa hạ mức: %s" % thieu
