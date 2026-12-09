# -*- coding: utf-8 -*-
"""Menu đồng bộ quyền — lượt L1: ``GET /api/me/navigation`` qua REQUEST THẬT (app thật + lifespan + Casbin seed theo mẫu +
middleware), CSDL test, DỮ LIỆU GIẢ. Đo WIRING (router → deps → enforcer), không gọi thẳng hàm.

* K3 — cờ = hành vi thật: với từng vai (6 vai), ``href`` có trong ``GET /api/me/navigation`` ⇔ ``GET <API chính>`` của vai ấy
  QUA cổng. Phân loại mã của request thật (lượt sửa Codex 04-12, K4): 2xx hoặc mã lỗi dữ liệu trong
  ``deps.NAVIGATION_DATA_ERROR_STATUS`` (400 / 422 — CÙNG hằng với bộ đánh giá menu) = QUA; 401 / 403 / 404 = TỪ CHỐI;
  MỌI mã khác (503, 5xx, 3xx, 409, 410, 429…) hoặc ngoại lệ ⇒ ca ĐỎ kèm thông báo — không bao giờ âm thầm tính là qua (lỗi hạ
  tầng làm menu lẫn request cùng "qua" là xanh giả). Đây cũng là chỗ bắt chặn nằm trong thân handler (kế hoạch Q8). Bảng
  quyền = mẫu (seed lúc khởi động) + dòng chỉ-có-trong-migration liên quan menu (``role:manager /api/reopen-requests GET``
  — ``leadreopen_b_20260609``).
* K4 — đổi quyền lúc chạy qua ĐÚNG đường quản trị (``POST /api/admin/roles/policies`` — thêm dòng rồi ``load_policy``) ⇒ lần
  gọi KẾ TIẾP thấy ngay (canh mọi lớp đệm sau này).
* K5 — fail-closed: không có enforcer / enforcer ném lỗi / một cổng đã phân loại ném lỗi NGOÀI "từ chối" + danh sách lỗi dữ
  liệu (họ ``ServiceUnavailableError``, 5xx, mã lạ, ngoại lệ không phải miền) ⇒ 503, không bao giờ danh sách; đối chứng: cổng
  ném lỗi dữ liệu được liệt kê ⇒ mục vẫn tính QUA.
* K6 — chỉ của chính mình: chưa đăng nhập 401; người bị khoá bị chặn như endpoint đăng nhập khác; tham số lạ không đổi chủ thể.

* Ca thuần quét mã (Codex L1 lượt 3, 04-12) — MỌI mã 100–599, không gọi HTTP: bộ xếp loại lỗi cổng
  (``deps._navigation_data_error``) và ``_phan_loai_ma`` (vế request thật của K3) chỉ coi 400 / 422 là "qua vì dữ liệu";
  kỳ vọng tính từ luật VIẾT TAY ở tệp này, không đọc hằng ứng dụng.

Mỗi ca một bất biến (CLAUDE.md §3). Ca thuần (K1, K2, đo thời gian): ``tests/unit/test_menu_dong_bo_quyen_catalog.py``.

* Lượt L1b (kế hoạch bản 3 §4): B5–B19, B22 (23 ô), B23–B26 (công cụ ``kiem_hop_dong_menu``), B28, B28b — cuối tệp.
* Phương án (a) (owner 05-12): B6b (hằng Admin không thấy = hành vi thật), B23b ×3 (công cụ đòi tập Admin BẰNG ĐÚNG).
* Mục 10 — phương án A (owner 06-12, Codex L1b lượt 1 K1): B29a / B29b / B29c — năm hiện hành hỏng ⇒ 404 CHỈ với người có
  quyền Casbin mẫu; không có ⇒ 403 như năm đúng — cuối tệp.
"""
import hashlib
import json
import os
import re
import socketserver
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core import deps
from app.core.navigation_catalog import NAV_ADMIN_HIDDEN_BY_DESIGN, NAV_CATALOG
from app.database import AsyncSessionLocal
from app.main import fastapi_app
from app.services.document_bulk_verify_service import BulkVerifyUnprocessable
from app.utils.exceptions import (
    AccessStateUnavailable,
    BaseAppException,
    BusinessRuleViolation,
    ConflictError,
    DuplicateResourceError,
    GoneError,
    ServiceError,
    ServiceUnavailableError,
    ValidationError,
)
from tests.conftest import _create_user_and_role, _get_token_headers
from tests.fixtures.constants import TestUsers

pytestmark = pytest.mark.integration

DUONG_MENU = "/api/me/navigation"
#: 401 / 403 / 404 = từ chối (cổng duyệt chéo / Thư ký trả 404 cùng thân — owner Q1).
MA_TU_CHOI = (401, 403, 404)
#: Mục CHỈ có cổng ``require_admin`` (``get_health_summary``) — dùng ở ca K5 vá MỘT hàm cổng.
MUC_CHI_REQUIRE_ADMIN = "/admin/notification-deliveries"
SAU_VAI = ["admin", "manager", "officer", "accountant", "collaborator", "user"]
#: Dòng chỉ-có-trong-migration (không có trong mẫu ở ``b18b7246``) mà một API chính của menu phụ thuộc — kế hoạch §1.3.
DONG_CHI_CO_TRONG_MIGRATION = [("role:manager", "/api/reopen-requests", "GET", "allow")]

_TAI_KHOAN = {
    "admin": (TestUsers.ADMIN, "role:admin", False),
    "manager": (TestUsers.MANAGER, "role:manager", True),
    "officer": (TestUsers.OFFICER, "role:officer", True),
    "user": (TestUsers.REGULAR, "role:user", False),
    "accountant": (
        {
            "username": "menu_l1_ke_toan",
            "email": "menu_l1_ke_toan@example.com",
            "password": "KeToanMenu!2026a",
            "role": "accountant",
            "status": "active",
        },
        "role:accountant",
        True,
    ),
    "collaborator": (
        {
            "username": "menu_l1_ctv",
            "email": "menu_l1_ctv@example.com",
            "password": "CtvMenuL1!2026a",
            "role": "collaborator",
            "status": "active",
        },
        "role:collaborator",
        False,
    ),
}


async def _dang_nhap(client, vai, unit_id):
    """Đăng nhập ``vai`` và trả tiêu đề ``Authorization`` của người ấy.

    Xoá cookie của ``client`` NGAY sau đăng nhập: ``get_current_user`` lấy cookie ``access_token`` TRƯỚC tiêu đề
    (``deps._pick_access_token``), và ``client`` dùng chung một hũ cookie ⇒ không xoá thì MỌI request sau đó đi bằng vai
    đăng nhập CUỐI, bất kể tiêu đề nào được truyền (lượt CI 03-12: neo K3 đo menu Kế toán dưới tên Admin; K4 gửi
    ``POST /api/admin/roles/policies`` bằng vai "user" ⇒ 403). Xoá xong, request đi ĐÚNG vai của tiêu đề ``h``."""
    du_lieu, vai_casbin, co_don_vi = _TAI_KHOAN[vai]
    nguoi = await _create_user_and_role(du_lieu, vai_casbin, unit_id=unit_id if co_don_vi else None)
    h = await _get_token_headers(client, nguoi)
    client.cookies.clear()
    return nguoi, h


async def _menu(client, h):
    r = await client.get(DUONG_MENU, headers=h)
    assert r.status_code == 200, r.text
    # L1b: thân thêm đúng một khoá ``contract`` (hằng hợp đồng menu — ca B18 đo giá trị).
    assert set(r.json()) == {"hrefs", "contract"}
    return r.json()["hrefs"]


async def _them_dong_chi_co_trong_migration():
    enf = fastapi_app.state.enforcer
    for dong in DONG_CHI_CO_TRONG_MIGRATION:
        await enf.add_policy(*dong)
        assert enf.enforce(dong[0], dong[1], dong[2]), "phép đo không hợp lệ: dòng migration không có tác dụng"


def _phan_loai_ma(ma):
    """Mã của request thật ⇒ True (QUA: 2xx hoặc lỗi dữ liệu được liệt kê — CÙNG hằng với bộ đánh giá menu), False (TỪ
    CHỐI: 401 / 403 / 404), None (mã KHÁC — không được tính là qua hay từ chối; người gọi làm ca ĐỎ)."""
    if 200 <= ma < 300 or ma in deps.NAVIGATION_DATA_ERROR_STATUS:
        return True
    if ma in MA_TU_CHOI:
        return False
    return None


async def _do_hanh_vi_that(client, h):
    """``({href: API chính QUA cổng}, {href: mã}, {href: mã / ngoại lệ NGOÀI danh sách})`` — gọi đúng đường của route trong
    bảng route thật. Mục có mã lạ / ngoại lệ KHÔNG vào ``out`` (không âm thầm tính là qua)."""
    out, ma, la = {}, {}, {}
    for href, ham in NAV_CATALOG.items():
        r_route = deps.find_catalog_route(fastapi_app, ham)
        assert r_route is not None, href  # K1 (ca thuần) lo phần này
        try:
            r = await client.get(r_route.path, headers=h)
        except Exception as exc:  # noqa: BLE001 — ghi lại để ca ĐỎ kèm thông báo, không tính là qua
            ma[href] = la[href] = "ngoai_le:%s" % type(exc).__name__
            continue
        ma[href] = r.status_code
        qua = _phan_loai_ma(r.status_code)
        if qua is None:
            la[href] = r.status_code
        else:
            out[href] = qua
    return out, ma, la


async def _hanh_vi_that(client, h):
    """Như ``_do_hanh_vi_that`` nhưng mã lạ / ngoại lệ ⇒ ĐỎ ngay (Codex L1 K4, 04-12)."""
    out, ma, la = await _do_hanh_vi_that(client, h)
    assert not la, (
        "API chính trả mã NGOÀI danh sách (không phải 2xx / lỗi dữ liệu %s / từ chối %s) hoặc ném ngoại lệ — KHÔNG được "
        "tính là qua cổng: %s" % (sorted(deps.NAVIGATION_DATA_ERROR_STATUS), list(MA_TU_CHOI), sorted(la.items()))
    )
    return out, ma


# ═══════════════ Ca thuần — quét MỌI mã 100–599 (Codex L1 lượt 3, 04-12; không gọi HTTP) ═══════════════
# Ca 409 / 410 / 418 / 500 ở K5 chỉ thử vài mã: ai thêm 410 / 429 / 502… CHỈ vào ``deps.NAVIGATION_DATA_ERROR_STATUS`` thì
# bộ xếp loại lỗi cổng lẫn vế K3 âm thầm coi mã ấy là "qua" mà không ca nào đỏ. Hai ca dưới đây quét đủ dải mã; kỳ vọng
# tính từ luật VIẾT TAY (không đọc hằng ứng dụng).
#: Luật viết tay: lỗi DỮ LIỆU được tính "qua" CHỈ mang mã 400 / 422.
MA_LOI_DU_LIEU_VIET_TAY = (400, 422)
MOI_MA = range(100, 600)


class _LoiKiemTraGia(ValidationError):
    """Lớp con ``ValidationError`` giả (lớp ĐƯỢC liệt kê ở bộ xếp loại) — mã gán theo từng lần."""


class _LoiMienKhacGia(BaseAppException):
    """Lỗi miền KHÔNG phải ``ValidationError`` (như ``BulkVerifyUnprocessable``, ``GoneError``) — mã gán theo từng lần."""


def _loi_mien_mang_ma(lop, ma):
    loi = lop(detail="giả")
    loi.status_code = ma
    return loi


#: làn → (tạo lỗi cổng mang mã, luật viết tay: mã ⇒ bộ xếp loại có được coi là "qua vì dữ liệu" không).
_LAN_XEP_LOAI = {
    "http": (lambda ma: HTTPException(status_code=ma, detail="giả"), lambda ma: ma in MA_LOI_DU_LIEU_VIET_TAY),
    "mien_validation": (lambda ma: _loi_mien_mang_ma(_LoiKiemTraGia, ma), lambda ma: ma in MA_LOI_DU_LIEU_VIET_TAY),
    "mien_khac": (lambda ma: _loi_mien_mang_ma(_LoiMienKhacGia, ma), lambda ma: False),
}


@pytest.mark.parametrize("lan", list(_LAN_XEP_LOAI))
def test_k2_xep_loai_loi_cong_quet_moi_ma_chi_400_422_la_qua(lan):
    tao_loi, mong = _LAN_XEP_LOAI[lan]
    lech = []
    for ma in MOI_MA:
        thuc = deps._navigation_data_error(tao_loi(ma))
        if thuc is not mong(ma):
            lech.append((ma, thuc))
    assert not lech, (lan, "mã bị xếp loại khác luật viết tay (mã, thực tế)", lech)


def _phan_loai_ma_viet_tay(ma):
    """Luật VIẾT TAY của vế K3: 2xx / 400 / 422 ⇒ qua; 401 / 403 / 404 ⇒ từ chối; mọi mã khác ⇒ lạ (None)."""
    if 200 <= ma <= 299 or ma in MA_LOI_DU_LIEU_VIET_TAY:
        return True
    if ma in (401, 403, 404):
        return False
    return None


def test_k3_phan_loai_ma_quet_moi_ma_chi_2xx_400_422_la_qua():
    lech = [(ma, _phan_loai_ma(ma), _phan_loai_ma_viet_tay(ma)) for ma in MOI_MA]
    lech = [x for x in lech if x[1] is not x[2]]
    assert not lech, ("mã bị phân loại khác luật viết tay (mã, thực tế, kỳ vọng)", lech)


# ═══════════════════════════ K3 — cờ = hành vi thật, 6 vai ═══════════════════════════════
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k3_menu_khop_hanh_vi_that_cua_api_chinh(client, seed_lead_dependencies, vai):
    await _them_dong_chi_co_trong_migration()
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    menu = set(await _menu(client, h))
    hanh_vi, ma = await _hanh_vi_that(client, h)
    duoc = {href for href, qua in hanh_vi.items() if qua}
    assert menu == duoc, {
        "menu_co_ma_request_bi_tu_choi": sorted((x, ma[x]) for x in menu - duoc),
        "request_qua_ma_menu_khong_co": sorted((x, ma[x]) for x in duoc - menu),
    }


# Neo (không phải bất biến chính): phép so ở K3 không xanh RỖNG (vd fixture hỏng làm mọi request 403 và menu rỗng).
async def test_k3_neo_phep_so_co_nghia(client, seed_lead_dependencies):
    await _them_dong_chi_co_trong_migration()
    _, h_admin = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    _, h_kt = await _dang_nhap(client, "accountant", seed_lead_dependencies["unit_id"])
    menu_admin, menu_kt = set(await _menu(client, h_admin)), set(await _menu(client, h_kt))
    assert {"/leads", "/admin/users", "/admin/notification-deliveries"} <= menu_admin
    # Kế toán: deny tường minh trên /api/leads (mẫu) — menu KHÔNG có; tài chính có.
    assert "/leads" not in menu_kt and "/finance" in menu_kt


#: Lỗi giả của MỘT dependency KHÔNG phải cổng (``get_lead_list_filter`` — trên ``GET /api/leads``) → kỳ vọng ở vế request thật.
_LOI_GIA_BO_LOC = {
    "503": (ServiceUnavailableError, lambda v: v == 503),
    # ngoại lệ không phải miền: handler cuối trả 500 rồi ném lại ⇒ httpx thấy ngoại lệ (hoặc 500 nếu không ném lại)
    "ngoai_le": (lambda: RuntimeError("bộ lọc hỏng (giả)"), lambda v: v in (500, "ngoai_le:RuntimeError")),
    # Codex L1 lượt 3 (04-12): 409 ở vế K3 là mã LẠ (không phải lỗi dữ liệu) — để ai nới thành "mọi 4xx trừ 401 / 403 / 404
    # là qua" thấy đỏ (``ConflictError`` ⇒ handler trả 409).
    "409": (lambda: ConflictError(detail="xung đột (giả)"), lambda v: v == 409),
}


# K4 (Codex L1, 04-12) — vế request thật của K3 KHÔNG được coi mã lạ / ngoại lệ là "qua cổng": dependency của API chính hỏng
# (menu vẫn tính mục ấy — ``get_lead_list_filter`` không phải cổng) ⇒ mục bị ghi là LẠ (⇒ K3 ĐỎ kèm thông báo), không vào "qua".
@pytest.mark.parametrize("loai", list(_LOI_GIA_BO_LOC))
async def test_k3_ma_la_cua_api_chinh_khong_duoc_tinh_la_qua(client, seed_lead_dependencies, loai):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    tao_loi, mong = _LOI_GIA_BO_LOC[loai]

    async def _bo_loc_hong():
        raise tao_loi()

    fastapi_app.dependency_overrides[deps.get_lead_list_filter] = _bo_loc_hong
    try:
        qua, _, la = await _do_hanh_vi_that(client, h)
    finally:
        fastapi_app.dependency_overrides.pop(deps.get_lead_list_filter, None)
    assert "/leads" in la and mong(la["/leads"]) and "/leads" not in qua, (loai, sorted(la.items()))


# ═══════════════════════════ K4 — đổi quyền lúc chạy thấy ngay ═══════════════════════════
async def test_k4_them_quyen_qua_duong_quan_tri_thi_lan_goi_ke_thay_ngay(client, seed_lead_dependencies):
    _, h_admin = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    _, h_user = await _dang_nhap(client, "user", seed_lead_dependencies["unit_id"])
    assert "/leads/pipeline" not in await _menu(client, h_user)  # trước: vai "user" không có quyền bảng tiến trình
    r = await client.post(
        "/api/admin/roles/policies",
        json={"subject": "role:user", "object": "/api/pipeline/board", "action": "GET"},
        headers=h_admin,
    )
    assert r.status_code == 201, r.text
    assert "/leads/pipeline" in await _menu(client, h_user)


# ═══════════════════════════ K5 — fail-closed ═══════════════════════════════════════════
async def test_k5_khong_co_enforcer_thi_503(client, seed_lead_dependencies, monkeypatch):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    assert await _menu(client, h)  # đối chứng: có enforcer thì 200 + danh sách
    monkeypatch.setattr(fastapi_app.state, "enforcer", None)
    r = await client.get(DUONG_MENU, headers=h)
    assert r.status_code == 503, r.text
    assert "hrefs" not in r.text


async def test_k5_enforcer_nem_loi_thi_503(client, seed_lead_dependencies, monkeypatch):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    assert await _menu(client, h)  # đối chứng
    enf = fastapi_app.state.enforcer
    da_hoi = []

    def enforce(*a, **k):
        da_hoi.append(a)
        raise RuntimeError("enforcer hỏng (giả)")

    monkeypatch.setattr(enf, "enforce", enforce)
    r = await client.get(DUONG_MENU, headers=h)
    assert da_hoi, "enforcer giả không được hỏi — phép đo không hợp lệ"
    assert r.status_code == 503, r.text
    assert "hrefs" not in r.text


# Codex L1 K2 (04-12): cổng ĐÃ phân loại ném lỗi — vá đúng MỘT hàm cổng (``require_admin``) ở bộ đánh giá menu.
#: Lỗi NGOÀI "từ chối" và NGOÀI danh sách lỗi dữ liệu ⇒ 503 cả phản hồi.
#: Codex L1 lượt 2 (04-12): 409 RỜI danh sách "qua" (``ConflictError`` còn mang deadlock CSDL / kill-switch hạ tầng) ⇒
#: ``conflict_409`` chuyển từ nhóm đối chứng sang đây, thêm ``duplicate_409`` / ``http_409`` (mỗi đường vào 409 một ca);
#: ``gone_410`` (lớp miền mã < 500) — để ai rút luật thành "lỗi miền mã < 500 thì qua" thấy đỏ.
_LOI_HA_TANG = {
    "service_unavailable": ServiceUnavailableError,
    "lop_con_503": AccessStateUnavailable,
    "service_error_500": ServiceError,
    "http_500": lambda: HTTPException(status_code=500, detail="cổng hỏng (giả)"),
    "http_ma_la_418": lambda: HTTPException(status_code=418, detail="cổng mã lạ (giả)"),
    "ngoai_le_khong_mien": lambda: RuntimeError("cổng hỏng (giả)"),
    "conflict_409": lambda: ConflictError(detail="xung đột (giả)"),
    "duplicate_409": lambda: DuplicateResourceError(detail="trùng (giả)"),
    "http_409": lambda: HTTPException(status_code=409, detail="xung đột (giả)"),
    "gone_410": lambda: GoneError(detail="hết hạn (giả)"),
    # Codex L1 lượt 3 (04-12): lớp miền 422 KHÔNG phải ``ValidationError`` (``deps.py`` chú thích hằng) ⇒ 503 — để ai đổi
    # "và" thành "hoặc" ở nhánh lớp miền của ``_navigation_data_error`` thấy đỏ.
    "bulk_verify_422": lambda: BulkVerifyUnprocessable("BULK_VERIFY_GIA", "lô duyệt giấy (giả)"),
}
#: Lỗi dữ liệu ĐƯỢC LIỆT KÊ (``deps.NAVIGATION_DATA_ERROR_STATUS`` = 400 / 422) ⇒ mục vẫn tính QUA.
_LOI_DU_LIEU = {
    "business_rule_400": lambda: BusinessRuleViolation(detail="dữ liệu (giả)"),
    "http_422": lambda: HTTPException(status_code=422, detail="đầu vào (giả)"),
}


def _va_cong_require_admin(monkeypatch, tao_loi):
    """Bộ đánh giá menu gọi ``require_admin`` ⇒ ném ``tao_loi()``. Trả danh sách lần gọi (chứng minh phép vá có tác dụng)."""
    da_goi = []

    async def _nem(gate, request, user, db):  # L1b: bộ đánh giá nhận thêm ``request`` (vị từ bảng chỉ tiêu cần bảng route)
        da_goi.append(gate)
        raise tao_loi()

    monkeypatch.setitem(deps.NAV_GATE_EVALUATORS, deps.require_admin, (_nem, "giả: cổng ném lỗi"))
    return da_goi


@pytest.mark.parametrize("loai", list(_LOI_HA_TANG))
async def test_k5_cong_nem_loi_ngoai_danh_sach_du_lieu_thi_503(client, seed_lead_dependencies, monkeypatch, loai):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    assert MUC_CHI_REQUIRE_ADMIN in await _menu(client, h)  # đối chứng: cổng thật ⇒ 200 + có mục
    da_goi = _va_cong_require_admin(monkeypatch, _LOI_HA_TANG[loai])
    r = await client.get(DUONG_MENU, headers=h)
    assert da_goi, "cổng giả không được gọi — phép đo không hợp lệ"
    assert r.status_code == 503, (loai, r.status_code, r.text)
    assert "hrefs" not in r.text


@pytest.mark.parametrize("loai", list(_LOI_DU_LIEU))
async def test_k5_doi_chung_cong_nem_loi_du_lieu_duoc_liet_ke_thi_muc_van_qua(
    client, seed_lead_dependencies, monkeypatch, loai
):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    assert MUC_CHI_REQUIRE_ADMIN in await _menu(client, h)  # đối chứng trước khi vá
    da_goi = _va_cong_require_admin(monkeypatch, _LOI_DU_LIEU[loai])
    menu = await _menu(client, h)
    assert da_goi, "cổng giả không được gọi — phép đo không hợp lệ"
    assert MUC_CHI_REQUIRE_ADMIN in menu, (loai, menu)


# ═══════════════════════════ K6 — chỉ của chính mình ═════════════════════════════════════
async def test_k6_chua_dang_nhap_thi_401(client):
    r = await client.get(DUONG_MENU)
    assert r.status_code == 401, r.text


async def test_k6_nguoi_bi_khoa_bi_chan_nhu_endpoint_dang_nhap_khac(client, seed_lead_dependencies):
    nguoi, h = await _dang_nhap(client, "officer", seed_lead_dependencies["unit_id"])
    assert await _menu(client, h)  # đối chứng: đang hoạt động thì 200
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text('UPDATE "user" SET status = \'inactive\' WHERE id = :i'), {"i": nguoi["id"]})
    r_menu = await client.get(DUONG_MENU, headers=h)
    # Đối chứng: một endpoint khác chỉ cần ``get_current_active_user`` (cờ duyệt chéo).
    r_khac = await client.get("/api/admissions/cross-review/eligibility", headers=h)
    assert r_khac.status_code != 200, "phép đo không hợp lệ: endpoint đối chứng vẫn cho người bị khoá"
    assert r_menu.status_code == r_khac.status_code, (r_menu.status_code, r_khac.status_code, r_menu.text)


async def test_k6_tham_so_nguoi_dung_bi_bo_qua(client, seed_lead_dependencies):
    admin, _ = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    _, h = await _dang_nhap(client, "officer", seed_lead_dependencies["unit_id"])
    cua_minh = await _menu(client, h)
    r = await client.get(DUONG_MENU, params={"user_id": admin["id"], "role": "admin"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["hrefs"] == cua_minh
    assert "/admin/audit-logs" not in cua_minh  # neo: cán bộ không có mục chỉ Admin / Quản lý nên phép so có nghĩa


# ══════════════════════════════════ LƯỢT L1b — hai mục có API quyền (kế hoạch bản 3 §4) ══════════════════════════════════
# Năm hiện hành của bộ ca: KHÁC năm đồng hồ (B15 — biến thể "năm đồng hồ" phải lộ), trong biên [2000, 2100].
NAM = 2031
BCT = "/quota-tables"
UT = "/admin/priority-config"
DOI_TUONG_MAU = "/api/admission-config/quota-tables/{academic_year}"
#: Dòng mẫu kế thừa (Quản lý, Kế toán kế thừa Cán bộ) — ô ``chiY`` / ``chiY1`` gỡ nó.
DONG_MAU = ("role:officer", DOI_TUONG_MAU, "GET")


def _dt(nam) -> str:
    return "/api/admission-config/quota-tables/%s" % nam


def _duong(ham) -> str:
    r = deps.find_catalog_route(fastapi_app, ham)
    assert r is not None
    return r.path


def _duong_quyen(href: str) -> str:
    """Đường API quyền của một mục — tra bản kê LÚC CHẠY CA, không ở cấp module (Codex L1b lượt 1 K4): tra ở cấp module thì
    bỏ một mục khỏi bản kê (V-B12) làm LỖI COLLECT cả tệp thay vì chỉ đỏ đúng các ca canh mục ấy."""
    assert href in NAV_CATALOG, "mục %s không còn trong NAV_CATALOG — API quyền của nó không còn được menu đánh giá" % href
    return _duong(NAV_CATALOG[href])


def _duong_quyen_bct() -> str:
    return _duong_quyen(BCT)


def _duong_quyen_ut() -> str:
    return _duong_quyen(UT)


async def _dat_nam(gia_tri_json) -> None:
    """``current_intake_year`` = ``gia_tri_json`` (VĂN BẢN JSON, đi thẳng vào JSONB); ``None`` ⇒ XOÁ dòng (ô "vắng")."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text("DELETE FROM system_config WHERE key = 'current_intake_year'"))
            if gia_tri_json is not None:
                await s.execute(
                    text(
                        "INSERT INTO system_config (key, value, updated_at)"
                        " VALUES ('current_intake_year', CAST(:v AS jsonb), now())"
                    ),
                    {"v": gia_tri_json},
                )


async def _tao_bang(nam: int) -> None:
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                text("INSERT INTO admission_quota_table (academic_year) VALUES (:y) ON CONFLICT DO NOTHING"), {"y": nam}
            )


@pytest.fixture
async def nam_hien_hanh(seed_lead_dependencies):
    """Năm hiện hành = ``NAM`` (số nguyên JSON) + bảng chỉ tiêu năm ``NAM`` đã có (route thật trả 200 cho người qua cổng)."""
    await _dat_nam(str(NAM))
    await _tao_bang(NAM)
    return NAM


async def _nguoi(ten: str, vai: str, unit_id):
    from tests.api.gd1b_cheo_tro_giup import tao_nguoi

    return await tao_nguoi("l1b_%s" % ten, vai, unit_id)


async def _dn(client, nguoi) -> dict:
    from tests.api.gd1b_lo_tro_giup import dn

    return await dn(client, nguoi)


async def _gan_thu_ky(client, admin, nguoi) -> dict:
    from tests.api.gd2c_thu_ky_tro_giup import gan

    return await gan(client, admin, nguoi["id"])


async def _ma(client, duong, h) -> int:
    return (await client.get(duong, headers=h)).status_code


# ── Luật trả lại dòng Casbin — đo HAI nguồn (kế hoạch §4, Codex lượt 3 SỬA 6) ──────────────────────────────────────────
async def _hang_that():
    """Hàng THẬT ``casbin_rule`` qua một phiên CSDL RIÊNG (không phải phiên của route), đủ MỌI cột, theo ``id``."""
    async with AsyncSessionLocal() as s:
        return [dict(r) for r in (await s.execute(text("SELECT * FROM casbin_rule ORDER BY id"))).mappings().all()]


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _bo_nho():
    enf = fastapi_app.state.enforcer
    return sorted(map(list, enf.get_policy())), sorted(map(list, enf.get_grouping_policy()))


def _chieu(hang):
    """Phép chiếu hàng thật ⇒ (p, g) như enforcer nạp: ``v0…v5`` bỏ phần đuôi rỗng."""
    p, g = [], []
    for r in hang:
        v = [r.get("v%d" % i) for i in range(6)]
        while v and v[-1] in (None, ""):
            v.pop()
        (p if r["ptype"] == "p" else g).append(v)
    return sorted(p), sorted(g)


@pytest.fixture
async def bang_quyen():
    """CHỤP (hàng thật + bộ nhớ) → ca đổi → TRẢ LẠI bằng SQL đúng byte + ``load_policy()`` → ĐO (a) hàng thật, (b) bộ nhớ,
    (c) bộ nhớ = phép chiếu hàng thật. Lệch ⇒ ERROR fixture (không lặng lẽ)."""
    from app.services.casbin_service import khoa_enforcer

    truoc = await _hang_that()
    bo_nho_truoc = _bo_nho()
    yield
    ids = [r["id"] for r in truoc]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text("DELETE FROM casbin_rule WHERE NOT (id = ANY(:ids))"), {"ids": ids})
            con = {r["id"] for r in (await s.execute(text("SELECT id FROM casbin_rule"))).mappings().all()}
            for r in truoc:
                if r["id"] not in con:
                    cot = list(r)
                    await s.execute(
                        text(
                            "INSERT INTO casbin_rule (%s) VALUES (%s)"
                            % (", ".join('"%s"' % c for c in cot), ", ".join(":%s" % c for c in cot))
                        ),
                        r,
                    )
    enf = fastapi_app.state.enforcer
    async with khoa_enforcer(enf):
        await enf.load_policy()
    sau = await _hang_that()
    assert (_sha(sau), len(sau)) == (_sha(truoc), len(truoc)), "TRẢ LẠI hỏng — (a) hàng thật casbin_rule lệch ảnh chụp"
    assert _sha(_bo_nho()) == _sha(bo_nho_truoc), "TRẢ LẠI hỏng — (b) bộ nhớ enforcer lệch ảnh chụp"
    assert _bo_nho() == _chieu(sau), "TRẢ LẠI hỏng — (c) bộ nhớ enforcer ≠ phép chiếu hàng thật"


async def _cho_phep(client, h_admin, chu_the, doi_tuong, them=True):
    """Dòng ``allow`` CHỈ qua đường quản trị thật (HTTP, tự ``load_policy()``)."""
    r = await client.request(
        "POST" if them else "DELETE",
        "/api/admin/roles/policies",
        json={"subject": chu_the, "object": doi_tuong, "action": "GET"},
        headers=h_admin,
    )
    assert r.status_code == (201 if them else 200), r.text


async def _cam(chu_the, doi_tuong):
    """Dòng ``deny`` — API không tạo được ⇒ đường ghi 4-phần của dịch vụ + ``load_policy()`` dưới ``khoa_enforcer``."""
    from app.services.casbin_service import CasbinPolicyService, khoa_enforcer

    enf = fastapi_app.state.enforcer
    async with AsyncSessionLocal() as s:
        kq = await CasbinPolicyService(s, enf).add_policies_batch([(chu_the, doi_tuong, "GET", "deny")], validate=False)
        await s.commit()
    async with khoa_enforcer(enf):
        await enf.load_policy()
    assert [r for r in await _hang_that() if (r["v0"], r["v1"], r["v3"]) == (chu_the, doi_tuong, "deny")], kq


# ── B5 / B6 / B18 / B19 — Admin ─────────────────────────────────────────────────────────────────────────────────────────
async def test_b5_than_200_chi_co_nam(client, nam_hien_hanh):
    admin = await _nguoi("b5_admin", "admin", None)
    h = await _dn(client, admin)
    r1, r2 = await client.get(_duong_quyen_bct(), headers=h), await client.get(_duong_quyen_ut(), headers=h)
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    assert set(r1.json()) == {"academic_year"} and type(r1.json()["academic_year"]) is int
    assert r1.json()["academic_year"] == NAM
    assert r2.json() == {"academic_year": None}


async def test_b6_admin_thay_ca_hai_muc(client, nam_hien_hanh):
    admin = await _nguoi("b6_admin", "admin", None)
    h = await _dn(client, admin)
    assert {BCT, UT} <= set(await _menu(client, h))
    assert (await _ma(client, _duong_quyen_bct(), h), await _ma(client, _duong_quyen_ut(), h)) == (200, 200)


# B6b (phương án (a), owner 05-12) — hằng ``NAV_ADMIN_HIDDEN_BY_DESIGN`` (tiêu chí công cụ G2 / G3) = ĐÚNG tập mục bản kê có
# API chính TỪ CHỐI Admin qua REQUEST THẬT (cùng cách đo B17: ``_hanh_vi_that``; B17[admin] khoá menu = hành vi). Thêm một mục
# vào hằng (Admin thật ra vào được) hoặc bỏ một mục (Admin thật bị từ chối) ⇒ ĐỎ.
async def test_b6b_hang_admin_khong_thay_bang_dung_tap_api_chinh_tu_choi_admin(client, nam_hien_hanh, seed_lead_dependencies):
    await _them_dong_chi_co_trong_migration()
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    hanh_vi, ma = await _hanh_vi_that(client, h)
    tu_choi = set(NAV_CATALOG) - {href for href, qua in hanh_vi.items() if qua}
    assert tu_choi == set(NAV_ADMIN_HIDDEN_BY_DESIGN), {
        "admin_bi_tu_choi_ma_hang_khong_co": sorted((x, ma[x]) for x in tu_choi - set(NAV_ADMIN_HIDDEN_BY_DESIGN)),
        "hang_co_ma_admin_vao_duoc": sorted((x, ma[x]) for x in set(NAV_ADMIN_HIDDEN_BY_DESIGN) - tu_choi),
    }


async def test_b18_than_menu_mang_hop_dong_3(client, seed_lead_dependencies):
    # L3a (kế hoạch L3 bản 5 mục G2): hằng 2 → 3. Số VIẾT TAY ở đây (không đọc lại hằng ứng dụng — đổi hằng phải đổi ca).
    admin = await _nguoi("b18_admin", "admin", None)
    r = await client.get(DUONG_MENU, headers=await _dn(client, admin))
    assert r.status_code == 200 and type(r.json()["contract"]) is int and r.json()["contract"] == 3, r.text


async def test_b19_duong_quyen_khong_bi_route_co_tham_so_nuot(client, nam_hien_hanh):
    admin = await _nguoi("b19_admin", "admin", None)
    r = await client.get(_duong_quyen_bct(), headers=await _dn(client, admin))
    assert r.status_code == 200, (r.status_code, r.text)  # 422 = route "/quota-tables/{academic_year}" đã nuốt


# ── B7–B12 — theo vai / theo người ────────────────────────────────────────────────────────────────────────────────────
async def test_b7_uu_tien_chi_admin(client, nam_hien_hanh, seed_lead_dependencies):
    ql = await _nguoi("b7_ql", "manager", seed_lead_dependencies["unit_id"])
    h = await _dn(client, ql)
    assert await _ma(client, _duong_quyen_ut(), h) == 403
    assert UT not in await _menu(client, h)


async def test_b8_can_bo_khong_quyen_gan_bi_an(client, nam_hien_hanh, seed_lead_dependencies):
    cb = await _nguoi("b8_cb", "officer", seed_lead_dependencies["unit_id"])
    h = await _dn(client, cb)
    assert await _ma(client, _duong_quyen_bct(), h) == 404
    assert BCT not in await _menu(client, h)


async def test_b9_can_bo_co_quyen_gan_thi_thay(client, nam_hien_hanh, seed_lead_dependencies):
    admin = await _nguoi("b9_admin", "admin", None)
    cb = await _nguoi("b9_cb", "officer", seed_lead_dependencies["unit_id"])
    await _gan_thu_ky(client, admin, cb)
    h = await _dn(client, cb)
    assert await _ma(client, _duong_quyen_bct(), h) == 200
    assert BCT in await _menu(client, h)


async def test_b10_thu_hoi_thi_mat_ngay(client, nam_hien_hanh, seed_lead_dependencies):
    from tests.api.gd2c_thu_ky_tro_giup import thu_hoi

    admin = await _nguoi("b10_admin", "admin", None)
    cb = await _nguoi("b10_cb", "officer", seed_lead_dependencies["unit_id"])
    quyen = await _gan_thu_ky(client, admin, cb)
    h = await _dn(client, cb)
    assert BCT in await _menu(client, h)  # đối chứng: trước thu hồi có
    await thu_hoi(client, admin, quyen["id"])
    h = await _dn(client, cb)
    assert await _ma(client, _duong_quyen_bct(), h) == 404
    assert BCT not in await _menu(client, h)


async def test_b11_ke_toan_bi_an(client, nam_hien_hanh, seed_lead_dependencies):
    kt = await _nguoi("b11_kt", "accountant", seed_lead_dependencies["unit_id"])
    h = await _dn(client, kt)
    assert await _ma(client, _duong_quyen_bct(), h) in (403, 404)
    assert BCT not in await _menu(client, h)


@pytest.mark.parametrize("vai", ["collaborator", "user"])
async def test_b12_ctv_va_user_bi_an(client, nam_hien_hanh, vai):
    nguoi = await _nguoi("b12_%s" % vai, vai, None)
    h = await _dn(client, nguoi)
    assert (await _ma(client, _duong_quyen_bct(), h), await _ma(client, _duong_quyen_ut(), h)) == (403, 403)
    menu = set(await _menu(client, h))
    assert BCT not in menu and UT not in menu


# ── B13 / B14 / B15 — PA1: quyền theo NĂM HIỆN HÀNH, đọc mỗi lần ────────────────────────────────────────────────────────
async def _can_bo_thu_ky_chi_nam(client, ten, unit_id, nam_dong):
    admin = await _nguoi("%s_admin" % ten, "admin", None)
    cb = await _nguoi("%s_cb" % ten, "officer", unit_id)
    await _gan_thu_ky(client, admin, cb)
    h_admin = await _dn(client, admin)
    await _cho_phep(client, h_admin, *DONG_MAU[:2], them=False)
    await _cho_phep(client, h_admin, "role:officer", _dt(nam_dong))
    return cb


async def test_b13_chi_co_quyen_nam_hien_hanh_thi_hien(client, nam_hien_hanh, seed_lead_dependencies, bang_quyen):
    cb = await _can_bo_thu_ky_chi_nam(client, "b13", seed_lead_dependencies["unit_id"], NAM)
    h = await _dn(client, cb)
    assert await _ma(client, _duong_quyen_bct(), h) == 200
    assert BCT in await _menu(client, h)


async def test_b14_chi_co_quyen_nam_khac_thi_an(client, nam_hien_hanh, seed_lead_dependencies, bang_quyen):
    cb = await _can_bo_thu_ky_chi_nam(client, "b14", seed_lead_dependencies["unit_id"], NAM + 1)
    h = await _dn(client, cb)
    assert await _ma(client, _duong_quyen_bct(), h) == 403
    assert BCT not in await _menu(client, h)


async def test_b15_nam_doc_tu_cau_hinh_moi_lan(client, nam_hien_hanh, seed_lead_dependencies, bang_quyen):
    import datetime as _dt_mod

    y1, y2 = NAM, NAM + 1
    assert _dt_mod.date.today().year not in (y1, y2), "phép đo không hợp lệ: năm cấu hình trùng năm đồng hồ"
    cb = await _can_bo_thu_ky_chi_nam(client, "b15", seed_lead_dependencies["unit_id"], y1)
    h = await _dn(client, cb)
    r = await client.get(_duong_quyen_bct(), headers=h)
    assert r.status_code == 200 and r.json() == {"academic_year": y1}, r.text
    assert BCT in await _menu(client, h)
    await _dat_nam(str(y2))  # bước 2: đổi cấu hình, dòng Casbin vẫn chỉ cho y1
    assert BCT not in await _menu(client, h)
    assert await _ma(client, _duong_quyen_bct(), h) == 403


# ── B16 — đọc CHẶT ``current_intake_year`` (×9) + đối chứng ────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "gia_tri,ly_do,kieu",
    [
        (None, "missing", None),
        ("null", "wrong_type", "NoneType"),
        ('"2026"', "wrong_type", "str"),
        ("2026.0", "wrong_type", "float"),
        ("true", "wrong_type", "bool"),
        ("false", "wrong_type", "bool"),
        ("[2026]", "wrong_type", "list"),
        ("1999", "out_of_range", "int"),
        ("2101", "out_of_range", "int"),
    ],
    ids=["vang", "null", "chuoi", "so-thuc", "true", "false", "mang", "1999", "2101"],
)
async def test_b16_nam_hien_hanh_sai_thi_an_va_log_dung_ly_do(client, seed_lead_dependencies, gia_tri, ly_do, kieu):
    import structlog

    admin = await _nguoi("b16_admin", "admin", None)
    h = await _dn(client, admin)
    await _tao_bang(2026)
    await _dat_nam(gia_tri)
    with structlog.testing.capture_logs() as dong:
        ma = await _ma(client, _duong_quyen_bct(), h)
    menu_sai = set(await _menu(client, h))
    su_kien = [d for d in dong if d.get("event") == "quota_table_current_year_invalid"]
    assert ma == 404
    assert [(d.get("reason"), d.get("value_type")) for d in su_kien] == [(ly_do, kieu)], su_kien
    await _dat_nam("2026")  # đối chứng: số nguyên hợp lệ ⇒ có; 53 mục khác không đổi
    menu_dung = set(await _menu(client, h))
    assert BCT in menu_dung and menu_sai == menu_dung - {BCT}, sorted(menu_dung ^ menu_sai)


# ── B17 — K3 mở rộng: menu ⇔ hành vi thật, 6 vai + "Cán bộ là Thư ký" ──────────────────────────────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI + ["officer_thu_ky"])
async def test_b17_k3_mo_rong_menu_khop_hanh_vi_that(client, nam_hien_hanh, seed_lead_dependencies, vai):
    await _them_dong_chi_co_trong_migration()
    if vai == "officer_thu_ky":
        admin = await _nguoi("b17_admin", "admin", None)
        cb = await _nguoi("b17_cb", "officer", seed_lead_dependencies["unit_id"])
        await _gan_thu_ky(client, admin, cb)
        h = await _dn(client, cb)
    else:
        _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    menu = set(await _menu(client, h))
    hanh_vi, ma = await _hanh_vi_that(client, h)
    duoc = {href for href, qua in hanh_vi.items() if qua}
    assert menu == duoc, {
        "menu_co_ma_request_bi_tu_choi": sorted((x, ma[x]) for x in menu - duoc),
        "request_qua_ma_menu_khong_co": sorted((x, ma[x]) for x in duoc - menu),
    }
    if vai in ("admin", "officer_thu_ky"):
        assert BCT in menu  # neo: ô có quyền thật sự đi qua nhánh "hiện"


# ── B22 — hai bản bằng nhau theo HÀNH VI: 23 ô dựng được (kế hoạch §2.3) ────────────────────────────────────────────────
# (nhóm, vai, có đơn vị, có gán Thư ký, kiểu dòng, mã dự kiến)
_O_B22 = [("admin", "admin", False, True, "wc", 200), ("admin", "admin", False, True, "wc+cam", 403)]
for _nhom, _vai, _dv in (("quan-ly-chua-don-vi", "manager", False), ("can-bo", "officer", True)):
    for _gan in (True, False):
        _O_B22 += [
            (_nhom, _vai, _dv, _gan, "mau", 200 if _gan else 404),
            (_nhom, _vai, _dv, _gan, "chiY", 200 if _gan else 404),
            (_nhom, _vai, _dv, _gan, "chiY1", 403),
            (_nhom, _vai, _dv, _gan, "mau+cam", 403),
        ]
_O_B22 += [("quan-ly-co-don-vi", "manager", True, True, "mau", 200)]
_O_B22 += [("ke-toan", "accountant", True, False, k, m) for k, m in (("mau", 404), ("chiY", 404), ("chiY1", 403), ("mau+cam", 403))]
assert len(_O_B22) == 23


def _ten_o(o):
    nhom, _, _, gan, kieu, _ = o
    return "%s/%s/%s%s" % (nhom, "co-gan" if gan else "khong-gan", kieu, "-deny-service" if "cam" in kieu else "")


@pytest.mark.parametrize("o", _O_B22, ids=[_ten_o(o) for o in _O_B22])
async def test_b22_route_that_bang_api_quyen_bang_ma_du_kien(client, nam_hien_hanh, seed_lead_dependencies, bang_quyen, o):
    _, vai, co_dv, gan, kieu, du_kien = o
    admin = await _nguoi("b22_admin", "admin", None)
    if vai == "admin":
        nguoi = admin
    else:
        nguoi = await _nguoi("b22_%s" % vai, vai, seed_lead_dependencies["unit_id"] if co_dv else None)
        if not co_dv:
            async with AsyncSessionLocal() as s:
                so_dv = (
                    await s.execute(text("SELECT count(*) FROM user_unit_assignment WHERE user_id = :u"), {"u": nguoi["id"]})
                ).scalar_one()
            assert so_dv == 0, "phép đo không hợp lệ: trợ giúp tạo người đã tự gán đơn vị"
        if gan:
            await _gan_thu_ky(client, admin, nguoi)
    h_admin = await _dn(client, admin)
    chu_the = "role:%s" % vai
    if kieu in ("chiY", "chiY1"):
        await _cho_phep(client, h_admin, *DONG_MAU[:2], them=False)
        await _cho_phep(client, h_admin, chu_the, _dt(NAM if kieu == "chiY" else NAM + 1))
    elif "cam" in kieu:
        await _cam(chu_the, _dt(NAM))
    h = await _dn(client, nguoi)
    ma_route = await _ma(client, _dt(NAM), h)
    ma_api = await _ma(client, _duong_quyen_bct(), h)
    co_muc = BCT in await _menu(client, h)
    assert (ma_route, ma_api, co_muc) == (du_kien, du_kien, du_kien == 200), _ten_o(o)


# ── B23–B26 — công cụ ``app.scripts.kiem_hop_dong_menu`` ───────────────────────────────────────────────────────────────
GOC_BE = Path(__file__).resolve().parents[2]
#: Dòng stdout DUY NHẤT công cụ được in (chữ ``app.config`` in lúc nạp bị NUỐT — Codex L1b lượt 1 K2; ca B23d).
_DONG_DUOC_IN = re.compile(r"^(HOP_DONG=\d+|TOI_THIEU=\d+|SO_MUC=\d+/\d+|THIEU=[/\w,\-]+|THUA=[/\w,\-]+|KET_QUA=(DAT|DO))$")


def _moi_truong_test(**them) -> dict:
    from app.config import settings
    from tests.fixtures.database import kiem_url_csdl_test

    assert settings.APP_ENV == "test" and kiem_url_csdl_test(settings.DATABASE_URL) is None, "từ chối: không phải CSDL test"
    return {**os.environ, "APP_ENV": "test", "DATABASE_URL": settings.DATABASE_URL, "PYTHONIOENCODING": "utf-8", **them}


def _chay_cong_cu(*doi_so, **moi_truong):
    return subprocess.run(
        [sys.executable, "-m", "app.scripts.kiem_hop_dong_menu", *doi_so],
        cwd=str(GOC_BE), env=_moi_truong_test(**moi_truong), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240, stdin=subprocess.DEVNULL,
    )


# L3a: hằng hợp đồng 3 ⇒ đòi 3 đạt, đòi 4 đỏ (ô "do" phải đỏ vì HỢP ĐỒNG, không vì tập Admin).
@pytest.mark.parametrize("toi_thieu,rc,ket_qua", [("3", 0, "DAT"), ("4", 1, "DO")], ids=["dat", "do"])
async def test_b23_cong_cu_khong_in_pii(client, nam_hien_hanh, toi_thieu, rc, ket_qua):
    moc = "mocpii%s" % uuid.uuid4().hex[:10]
    await _nguoi(moc, "admin", None)
    # Công cụ chọn Admin đang hoạt động có mã NHỎ NHẤT — có thể không phải người vừa tạo ⇒ gắn mốc cho MỌI Admin đang
    # hoạt động và đòi KHÔNG một username / email / họ tên nào của họ lọt ra (không thì ca xanh giả khi in người khác).
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                text("UPDATE \"user\" SET full_name = 'Ten ' || :m || ' ' || id WHERE role = 'admin' AND status = 'active'"),
                {"m": moc},
            )
            pii = [
                v
                for r in (
                    await s.execute(
                        text("SELECT username, email, full_name FROM \"user\" WHERE role = 'admin' AND status = 'active'")
                    )
                ).all()
                for v in r
                if v and len(v) >= 6  # chuỗi quá ngắn (vd "admin") trùng chữ thường của đầu ra ⇒ đỏ oan
            ]
    assert pii, "phép đo không hợp lệ: không có Admin đang hoạt động"
    # Codex L1b lượt 1 K2: GIÁ TRỊ cấu hình cũng không được lọt (``app.config`` từng in nguyên ``DEV_GEOIP_TEST_IP`` lúc nạp,
    # công cụ chuyển chữ lúc nạp sang stderr ⇒ IP vào log Deploy). Dấu giả, duy nhất mỗi lượt; soi CẢ stdout LẪN stderr.
    ip_gia = "198.51.100.%d" % (uuid.uuid4().int % 200 + 10)
    kq = _chay_cong_cu("--toi-thieu", toi_thieu, DEV_GEOIP_TEST_IP=ip_gia)
    assert kq.returncode == rc, (kq.returncode, kq.stdout[-2000:], kq.stderr[-2000:])
    assert "KET_QUA=%s" % ket_qua in kq.stdout.splitlines()
    for luong in (kq.stdout, kq.stderr):
        assert moc not in luong and not [v for v in pii if v in luong]
        assert ip_gia not in luong, "giá trị DEV_GEOIP_TEST_IP lọt ra đầu ra của công cụ"
    la = [d for d in kq.stdout.splitlines() if d.strip() and not _DONG_DUOC_IN.match(d)]
    assert not la, la


def test_b23c_config_khong_in_gia_tri_geoip():
    """Tầng CHỦ SỞ HỮU của "không in giá trị cấu hình lúc nạp": ``app/config.py`` (mọi CLI lúc deploy — alembic Step 6,
    pre_deploy_check Step 7, công cụ G2 / G3 — nạp nó, đầu ra vào log Deploy của kho PUBLIC). Nạp ``app.config`` ở tiến
    trình con với dấu giả: thông báo trạng thái CÓ (nhánh "bật" đã chạy), giá trị KHÔNG — ở cả stdout lẫn stderr."""
    ip_gia = "198.51.100.%d" % (uuid.uuid4().int % 200 + 10)
    kq = subprocess.run(
        [sys.executable, "-c", "import app.config"], cwd=str(GOC_BE),
        env=_moi_truong_test(DEV_GEOIP_TEST_IP=ip_gia), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL,
    )
    assert kq.returncode == 0, kq.stderr[-1500:]
    assert "GeoIP DEV MODE ENABLED" in kq.stdout, kq.stdout[-1500:]  # neo: đúng nhánh in khi biến được đặt
    assert ip_gia not in kq.stdout and ip_gia not in kq.stderr


async def test_b23d_cong_cu_nuot_chu_in_luc_nap_ca_hai_luong(client, nam_hien_hanh):
    """Tầng của CÔNG CỤ (đầu ra = kênh kết quả G2 / G3): chữ ``app.config`` in lúc nạp KHÔNG ra stdout, cũng KHÔNG ra stderr
    (Codex L1b lượt 1 K2 — bản trước chuyển sang stderr). Độc lập với nội dung ``config.py`` in: soi chính dòng ``[config.py]``.

    Dựng ca như B23 / B24 / B26: công cụ đòi MỘT Admin đang hoạt động, thiếu thì thoát 1 với ``LOI=NoActiveAdmin``
    (CI run 47600938084, đối chứng ``ci/l1b-1d12ca60`` phần 1) — ca đỏ vì dựng ca chứ chưa hề đo luồng chữ, và che luôn biến thể phá."""
    await _nguoi("b23d_admin", "admin", None)
    kq = _chay_cong_cu("--toi-thieu", "0")
    assert kq.returncode == 0, (kq.stdout[-1500:], kq.stderr[-1500:])
    assert "KET_QUA=DAT" in kq.stdout.splitlines()  # neo: công cụ chạy hết
    for ten, luong in (("stdout", kq.stdout), ("stderr", kq.stderr)):
        assert "[config.py]" not in luong, "%s của công cụ còn chữ in lúc nạp: %r" % (ten, luong[-800:])


# ── B24 — công cụ KHÔNG ghi Redis: đo ở MÁY ĐẾM LỆNH, không ở Redis của tiến trình ca ──────────────────────────────────────
# Cách đo CŨ (``INFO commandstats`` + ``DBSIZE`` qua ``redis.asyncio.from_url(settings.REDIS_URL)`` của ca) hỏng HAI lần:
#   1. ``tests/fixtures/redis.py`` thay ``redis.asyncio.from_url`` bằng FakeRedis TRƯỚC khi nạp app ⇒ client của ca là FakeRedis,
#      không có ``INFO`` (CI run 47503443321, Tier 5n: ``unknown command 'info'``) — ca chết ở bước chụp, chưa hề đo công cụ.
#   2. công cụ chạy ở TIẾN TRÌNH CON, nơi không ai vá Redis ⇒ nó nói chuyện với Redis THẬT (service của CI), không bao giờ với
#      FakeRedis của ca. Dù ``INFO`` có chạy, ca vẫn nhìn nhầm máy: công cụ ghi một khoá qua client riêng cũng KHÔNG làm đổi gì
#      ở chỗ ca nhìn ⇒ xanh giả (biến thể ``bien-the/l1b3r-v-b29-cong-cu-ghi-redis`` ghi bằng ``redis.Redis.from_url`` riêng).
# Cách đo MỚI: dựng MỘT máy chủ giao thức Redis tối thiểu ngay trong tiến trình ca (``_MayDemLenhRedis``: 127.0.0.1, cổng tự
# chọn, trả lời như một Redis RỖNG) và CHUYỂN HƯỚNG mọi kết nối redis-py của tiến trình công cụ về nó bằng ``sitecustomize``
# (``PYTHONPATH`` đầu danh sách, vá ``Connection.__init__`` của CẢ ``redis.connection`` lẫn ``redis.asyncio.connection``).
# Tiến trình con kế thừa môi trường nên cũng bị chuyển hướng. Máy đếm ghi MỌI lệnh nhận được — chỉ TÊN lệnh, không khoá / giá trị.
# Vì sao chọn cách này, không chụp keyspace trước / sau:
#   * không phụ thuộc loại Redis (Redis thật hay giả, có ``INFO`` hay không) và KHÔNG cần Redis ngoài (chạy được cả máy dev
#     không có service);
#   * thấy cả lệnh ghi KHÔNG đổi trạng thái (``SET … NX`` khi khoá đã có, ``DEL`` khoá không tồn tại, ``EXPIRE``, ``PUBLISH``) —
#     chụp keyspace không thấy; thấy cả ghi sang DB khác (``db=9``) và qua client công cụ TỰ dựng với URL / host viết cứng
#     (chuyển hướng theo lớp kết nối, không theo URL trong cấu hình);
#   * lệnh "lạ" bị coi là GHI (danh sách CHỈ-ĐỌC là danh sách trắng — ``GETEX``, ``LMOVE``, ``SORT … STORE`` không lọt).
# Giới hạn đã biết: không thấy client KHÔNG dùng redis-py (socket thô), tiến trình con xoá môi trường (``env={}``), ổ ``unix://``
# và ``rediss://`` (TLS tới máy đếm không có). Công cụ không có lý do chính đáng nào để làm các việc ấy.
_LENH_CO_LENH_CON = frozenset({"CLIENT", "CONFIG", "SCRIPT", "FUNCTION", "ACL", "OBJECT", "XINFO", "XGROUP", "MEMORY", "PUBSUB", "CLUSTER", "COMMAND", "LATENCY", "MODULE", "SLOWLOG", "DEBUG"})
#: Danh sách TRẮNG: bắt tay kết nối + lệnh chỉ đọc. Tên ngoài danh sách (kể cả tên chưa từng thấy, hay không đọc được) = GHI.
_LENH_CHI_DOC = frozenset(
    {"AUTH", "HELLO", "SELECT", "PING", "ECHO", "QUIT", "RESET", "READONLY", "CLIENT SETINFO", "CLIENT SETNAME", "CLIENT ID", "CLIENT GETNAME", "CLIENT INFO"}
    | {"INFO", "DBSIZE", "TIME", "GET", "MGET", "GETRANGE", "STRLEN", "EXISTS", "TTL", "PTTL", "EXPIRETIME", "PEXPIRETIME", "TYPE", "KEYS", "SCAN", "RANDOMKEY", "DUMP"}
    | {"HGET", "HMGET", "HGETALL", "HKEYS", "HVALS", "HLEN", "HEXISTS", "HSTRLEN", "HSCAN", "LRANGE", "LLEN", "LINDEX", "LPOS"}
    | {"SMEMBERS", "SISMEMBER", "SMISMEMBER", "SCARD", "SRANDMEMBER", "SSCAN", "SINTER", "SUNION", "SDIFF"}
    | {"ZRANGE", "ZRANGEBYSCORE", "ZREVRANGE", "ZREVRANGEBYSCORE", "ZRANGEBYLEX", "ZSCORE", "ZMSCORE", "ZCARD", "ZCOUNT", "ZLEXCOUNT", "ZRANK", "ZREVRANK", "ZSCAN"}
    | {"BITCOUNT", "GETBIT", "BITPOS", "PFCOUNT", "XLEN", "XRANGE", "XREVRANGE", "OBJECT ENCODING", "OBJECT IDLETIME", "OBJECT FREQ", "OBJECT REFCOUNT", "MEMORY USAGE", "SCRIPT EXISTS"}
)
#: Trả lời của "Redis rỗng". Mặc định ``+OK``; chỉ liệt kê lệnh đọc mà một client thật sẽ hiểu sai nếu nhận ``+OK``.
_TRA_LOI_REDIS_RONG = {
    "PING": b"+PONG\r\n",
    **{ten: b"$-1\r\n" for ten in ("GET", "HGET", "LINDEX", "ZSCORE", "RANDOMKEY")},
    **{ten: b":0\r\n" for ten in ("EXISTS", "STRLEN", "LLEN", "SCARD", "HLEN", "ZCARD", "DBSIZE", "SISMEMBER", "HEXISTS")},
    **{ten: b":-2\r\n" for ten in ("TTL", "PTTL")},
    **{ten: b"*0\r\n" for ten in ("KEYS", "SMEMBERS", "LRANGE", "HGETALL", "HKEYS", "HVALS", "ZRANGE", "MGET")},
    "SCAN": b"*2\r\n$1\r\n0\r\n*0\r\n",
}

_SITECUSTOMIZE_CHUYEN_HUONG_REDIS = r'''
import json
import os

_DICH = os.environ.get("QLTS_B24_DICH")


def _cai(dich):
    import redis.asyncio.connection as ket_noi_bat_dong_bo
    import redis.connection as ket_noi_dong_bo

    host, _, cong = dich.rpartition(":")
    cong = int(cong)
    da_gan = []
    for mo_dun in (ket_noi_dong_bo, ket_noi_bat_dong_bo):
        lop = mo_dun.Connection
        goc = lop.__dict__["__init__"]

        def khoi_tao(self, *doi_so, _goc=goc, **tu_khoa):
            _goc(self, *doi_so, **tu_khoa)
            self.host, self.port = host, cong

        lop.__init__ = khoi_tao
        if lop.__dict__["__init__"] is not khoi_tao:
            raise RuntimeError("khong va duoc Connection.__init__")
        da_gan.append(mo_dun.__name__ + ".Connection")
    with open(os.environ["QLTS_B24_SAN_SANG"], "a", encoding="utf-8") as tep:
        tep.write(json.dumps({"da_gan": da_gan, "dich": dich, "pid": os.getpid()}) + "\n")


if _DICH:
    _cai(_DICH)
'''


def _tach_mot_lenh(buf: bytes):
    """``(đối số, phần còn lại)`` nếu ``buf`` mở đầu bằng ĐỦ một mảng RESP ``*N\\r\\n$L\\r\\n<L byte>\\r\\n…``; ``(None, buf)`` nếu
    còn thiếu byte; ``ValueError`` nếu không phải RESP (redis-py luôn gửi mảng bulk-string)."""
    if not buf:
        return None, buf
    if buf[:1] != b"*":
        raise ValueError("không phải mảng RESP")
    j = buf.find(b"\r\n")
    if j < 0:
        return None, buf
    so, i, dau = int(buf[1:j]), j + 2, []
    for _ in range(so):
        if i >= len(buf):
            return None, buf
        if buf[i : i + 1] != b"$":
            raise ValueError("không phải bulk string")
        j = buf.find(b"\r\n", i)
        if j < 0:
            return None, buf
        dai = int(buf[i + 1 : j])
        i = j + 2
        if len(buf) < i + dai + 2:
            return None, buf
        dau.append(buf[i : i + dai])
        i += dai + 2
    if not dau:
        raise ValueError("lệnh rỗng")
    return dau, buf[i:]


def _ten_lenh(dau) -> str:
    ten = dau[0].decode("utf-8", "replace").upper()
    if ten in _LENH_CO_LENH_CON and len(dau) > 1:
        ten += " " + dau[1].decode("utf-8", "replace").upper()
    return ten


def _lenh_ngoai_danh_sach_chi_doc(ten_lenh) -> list:
    return sorted({t for t in ten_lenh if t not in _LENH_CHI_DOC})


class _XuLyKetNoiRedis(socketserver.BaseRequestHandler):
    def handle(self):
        may, buf = self.server, b""
        try:
            while True:
                du_lieu = self.request.recv(65536)
                if not du_lieu:
                    return
                buf += du_lieu
                while True:
                    try:
                        dau, buf = _tach_mot_lenh(buf)
                    except ValueError:
                        may.ghi_lenh("?KHONG-DOC-DUOC")
                        return
                    if dau is None:
                        break
                    ten = _ten_lenh(dau)
                    may.ghi_lenh(ten)
                    self.request.sendall(_TRA_LOI_REDIS_RONG.get(ten, b"+OK\r\n"))
        except OSError:
            return
        finally:
            may.dong_ket_noi()


class _MayDemLenhRedis(socketserver.ThreadingTCPServer):
    """Redis RỖNG tối thiểu ở ``127.0.0.1:<cong>`` — ghi TÊN mọi lệnh nhận được vào ``da_nhan`` (xem khối chú thích đầu mục B24)."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _XuLyKetNoiRedis)
        self.cong = self.server_address[1]
        self.da_nhan, self.dang_mo, self.khoa = [], 0, threading.Lock()

    def __enter__(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.shutdown()
        self.server_close()

    def process_request(self, request, client_address):
        with self.khoa:  # tính TRƯỚC khi tạo luồng: ``doi_het`` không được thấy 0 khi một kết nối đã được nhận mà chưa có luồng
            self.dang_mo += 1
        super().process_request(request, client_address)

    def ghi_lenh(self, ten):
        with self.khoa:
            self.da_nhan.append(ten)

    def dong_ket_noi(self):
        with self.khoa:
            self.dang_mo -= 1

    def doi_het(self, toi_da=20.0):
        """Gọi SAU khi tiến trình đo đã thoát: chờ ``dang_mo`` về 0 — client đã thoát ⇒ mỗi luồng xử lý hết dữ liệu còn trong bộ
        đệm rồi gặp EOF. Không đọc ``da_nhan`` khi còn lệnh đang bay (ca "gửi rồi thoát ngay": ``gui-roi-thoat-ngay…``). Kết nối
        mới nào cũng đã chờ trả lời bắt tay (``CLIENT SETINFO``) của máy đếm nên luôn được tính vào ``dang_mo`` từ trước."""
        han = time.monotonic() + toi_da
        while time.monotonic() < han:
            with self.khoa:
                if self.dang_mo == 0:
                    return
            time.sleep(0.02)
        raise AssertionError("còn kết nối tới máy đếm lệnh sau %.0fs — chưa biết đã nhận đủ lệnh chưa" % toi_da)


def _moi_truong_may_dem(tmp_path, may) -> tuple:
    """``(biến môi trường thêm, tệp "đã sẵn sàng")`` — chuyển hướng redis-py của tiến trình chạy bằng môi trường này về ``may``."""
    thu_muc = tmp_path / "chuyen-huong-redis"
    thu_muc.mkdir(exist_ok=True)
    (thu_muc / "sitecustomize.py").write_text(_SITECUSTOMIZE_CHUYEN_HUONG_REDIS, encoding="utf-8")
    san_sang = tmp_path / "san-sang.jsonl"
    san_sang.write_text("", encoding="utf-8")
    cu = os.environ.get("PYTHONPATH")
    return {
        "PYTHONPATH": str(thu_muc) + (os.pathsep + cu if cu else ""),
        "QLTS_B24_DICH": "127.0.0.1:%d" % may.cong,
        "QLTS_B24_SAN_SANG": str(san_sang),
    }, san_sang


def _so_tien_trinh_da_chuyen_huong(san_sang) -> int:
    """Số tiến trình mà ``sitecustomize`` báo đã vá xong CẢ HAI lớp kết nối. 0 ⇒ phép đo KHÔNG chạy (đỏ — chống xanh giả)."""
    so = 0
    for dong in san_sang.read_text(encoding="utf-8").splitlines():
        assert json.loads(dong)["da_gan"] == ["redis.connection.Connection", "redis.asyncio.connection.Connection"], dong
        so += 1
    return so


async def test_b24_cong_cu_khong_ghi_redis(client, nam_hien_hanh, tmp_path):
    """[PHẢI-ĐO] (i) Redis đóng ⇒ công cụ vẫn rc 0; (ii) mọi kết nối redis-py của công cụ về MÁY ĐẾM ⇒ không một lệnh ngoài
    danh sách chỉ-đọc (cách đo + lý do: khối chú thích đầu mục)."""
    await _nguoi("b24_admin", "admin", None)
    kq = _chay_cong_cu("--toi-thieu", "0", REDIS_URL="redis://127.0.0.1:1/0")
    assert kq.returncode == 0, (kq.stdout[-1500:], kq.stderr[-1500:])
    with _MayDemLenhRedis() as may:
        them, san_sang = _moi_truong_may_dem(tmp_path, may)
        kq = _chay_cong_cu("--toi-thieu", "0", **them)
        may.doi_het()
    assert kq.returncode == 0, (kq.stdout[-1500:], kq.stderr[-1500:])
    # Chống xanh giả: tiến trình công cụ THẬT SỰ bị chuyển hướng (không thì "không lệnh nào" chỉ vì máy đếm không được nối).
    assert _so_tien_trinh_da_chuyen_huong(san_sang) >= 1, ("sitecustomize không chạy ở tiến trình công cụ", kq.stderr[-1500:])
    ghi = _lenh_ngoai_danh_sach_chi_doc(may.da_nhan)
    assert not ghi, {"lenh_ngoai_danh_sach_chi_doc": ghi, "tat_ca_lenh_nhan_duoc": sorted(set(may.da_nhan))}


# Mẫu đối chứng DƯƠNG của B24: chạy bằng CÙNG cơ chế chuyển hướng như công cụ, phải bị máy đếm thấy. Mỗi mẫu một cách ghi.
# Địa chỉ ``redis.invalid:6390`` KHÔNG tồn tại — đến được máy đếm chỉ có thể nhờ chuyển hướng theo lớp kết nối (không theo URL).
_MAU_DO_REDIS = [
    ("dong-bo-host-viet-cung", "import redis\nredis.Redis(host='redis.invalid', port=6390).set('k', 'v')\n", {"SET"}),
    (
        "bat-dong-bo-url-db-khac-va-nx",
        "import asyncio\nimport redis.asyncio as a\n\n\nasync def main():\n    c = a.from_url('redis://redis.invalid:6390/9')\n"
        "    await c.set('k', 'v', nx=True)\n    await c.aclose()\n\n\nasyncio.run(main())\n",
        {"SET"},
    ),
    (
        "dong-bo-pipeline-giao-dich",
        "import redis\nr = redis.Redis(host='redis.invalid', port=6390)\ntry:\n    with r.pipeline() as p:\n        p.set('k', 'v')\n"
        "        p.incr('n')\n        p.execute()\nexcept Exception:\n    pass\n",
        {"SET", "INCRBY", "MULTI", "EXEC"},  # redis-py gửi ``incr`` thành ``INCRBY``
    ),
    ("dong-bo-eval", "import redis\nredis.Redis(host='redis.invalid', port=6390).eval('return 1', 0)\n", {"EVAL"}),
    (
        "bat-dong-bo-publish",
        "import asyncio\nimport redis.asyncio as a\n\n\nasync def main():\n    c = a.Redis(host='redis.invalid', port=6390)\n"
        "    await c.publish('kenh', 'tin')\n    await c.aclose()\n\n\nasyncio.run(main())\n",
        {"PUBLISH"},
    ),
    (
        "bat-dong-bo-getex-ghi-nguy-trang-lenh-doc",
        "import asyncio\nimport redis.asyncio as a\n\n\nasync def main():\n    c = a.Redis(host='redis.invalid', port=6390)\n"
        "    await c.getex('k', ex=10)\n    await c.aclose()\n\n\nasyncio.run(main())\n",
        {"GETEX"},
    ),
    (
        "tien-trinh-con-ke-thua-moi-truong",
        "import subprocess\nimport sys\n\nsubprocess.run([sys.executable, '-c', \"import redis; redis.Redis(host='redis.invalid', port=6390).set('k', 'v')\"], check=True)\n",
        {"SET"},
    ),
    (
        # Gửi rồi thoát NGAY, không đọc trả lời: lệnh còn nằm trong bộ đệm TCP khi tiến trình chết — ``doi_het`` phải chờ đủ.
        "gui-roi-thoat-ngay-khong-doi-tra-loi",
        "import os\nimport redis\n\nc = redis.Redis(host='redis.invalid', port=6390).connection_pool.get_connection()\n"
        "c.send_command('SET', 'k', 'v')\nos._exit(0)\n",
        {"SET"},
    ),
]


@pytest.mark.parametrize("ma,phai_la_ghi", [(m[1], m[2]) for m in _MAU_DO_REDIS], ids=[m[0] for m in _MAU_DO_REDIS])
def test_b24b_phep_do_ghi_redis_thay_duoc_moi_cach_ghi(tmp_path, ma, phai_la_ghi):
    """Đối chứng DƯƠNG: phép đo của B24 BẮT ĐƯỢC từng cách ghi (host viết cứng, URL + DB khác, ``NX``, pipeline giao dịch,
    ``EVAL``, ``PUBLISH``, lệnh ghi trông như lệnh đọc, tiến trình con). Thiếu ca này, B24 xanh có thể chỉ vì máy đếm mù."""
    with _MayDemLenhRedis() as may:
        them, san_sang = _moi_truong_may_dem(tmp_path, may)
        kq = subprocess.run(
            [sys.executable, "-c", ma], cwd=str(tmp_path), env={**os.environ, **them}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        )
        may.doi_het()
    assert kq.returncode == 0, (kq.stdout[-1500:], kq.stderr[-1500:])
    assert _so_tien_trinh_da_chuyen_huong(san_sang) >= 1, kq.stderr[-1500:]
    ghi = _lenh_ngoai_danh_sach_chi_doc(may.da_nhan)
    assert phai_la_ghi <= set(ghi), {"phai_la_ghi": sorted(phai_la_ghi), "bi_xep_la_ghi": ghi, "nhan_duoc": sorted(set(may.da_nhan))}


def test_b24b_lenh_chi_doc_khong_bi_xep_oan_va_may_dem_dem_duoc_lenh_doc(tmp_path):
    """Đối chứng ÂM + "bộ đếm lệnh đọc > 0": ``GET`` tới được máy đếm (đếm được) mà KHÔNG bị xếp là ghi."""
    ma = "import redis\nassert redis.Redis(host='redis.invalid', port=6390).get('k') is None\n"
    with _MayDemLenhRedis() as may:
        them, san_sang = _moi_truong_may_dem(tmp_path, may)
        kq = subprocess.run(
            [sys.executable, "-c", ma], cwd=str(tmp_path), env={**os.environ, **them}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        )
        may.doi_het()
    assert kq.returncode == 0, (kq.stdout[-1500:], kq.stderr[-1500:])
    assert _so_tien_trinh_da_chuyen_huong(san_sang) >= 1, kq.stderr[-1500:]
    assert "GET" in may.da_nhan, may.da_nhan
    assert _lenh_ngoai_danh_sach_chi_doc(may.da_nhan) == [], may.da_nhan


@pytest.mark.parametrize(
    "ten_lenh,bi_xep_ghi",
    [
        (["SET", "GETEX", "LMOVE", "SORT", "CLIENT KILL", "CONFIG SET", "SCRIPT LOAD", "EVALSHA", "EVAL_RO", "PUBLISH", "DEL", "MULTI", "?KHONG-DOC-DUOC"], True),
        (["GET", "SELECT", "PING", "HELLO", "CLIENT SETINFO", "CLIENT SETNAME", "INFO", "SCAN", "HGETALL", "SCRIPT EXISTS"], False),
    ],
    ids=["ten-ghi-hoac-la-bi-bat-het", "ten-chi-doc-va-bat-tay-khong-bi-oan"],
)
def test_b24c_danh_sach_trang_chi_doc_fail_closed(ten_lenh, bi_xep_ghi):
    """Phân loại là danh sách TRẮNG khớp CHÍNH XÁC: không khớp tiền tố ("SET" không kéo theo "SETNX" ra khỏi tập ghi), tên lạ = ghi."""
    ghi = _lenh_ngoai_danh_sach_chi_doc(ten_lenh)
    assert (ghi == sorted(set(ten_lenh))) if bi_xep_ghi else (ghi == []), ghi


def test_b24c_tach_lenh_resp_nhieu_lenh_mot_lan_gui_va_loi_dinh_dang():
    """Parser của máy đếm: pipeline (``MULTI``/``SET``/``EXEC`` trong MỘT lần gửi), lệnh gửi nửa chừng, và dữ liệu không phải RESP."""
    goi = b"*1\r\n$5\r\nMULTI\r\n*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$1\r\nv\r\n*2\r\n$6\r\nCONFIG\r\n$3\r\nGET\r\n"
    ra, con_lai = [], goi
    while True:
        dau, con_lai = _tach_mot_lenh(con_lai)
        if dau is None:
            break
        ra.append(_ten_lenh(dau))
    assert ra == ["MULTI", "SET", "CONFIG GET"] and con_lai == b""
    assert _tach_mot_lenh(b"*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$1\r\n") == (None, b"*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$1\r\n")  # thiếu byte ⇒ chờ
    for hong in (b"PING\r\n", b"*1\r\n:5\r\n", b"*0\r\n"):
        with pytest.raises(ValueError):
            _tach_mot_lenh(hong)


async def _dau_bang():
    """sha256 nội dung sắp xếp các bảng công cụ có thể chạm — đọc từ phiên RIÊNG."""
    ra = {}
    async with AsyncSessionLocal() as s:
        for bang in ('"user"', "casbin_rule", "system_config", "admission_review_secretary_grant", "entity_audit_log", "audit_logs"):
            if (await s.execute(text("SELECT to_regclass(:b)"), {"b": bang})).scalar_one() is None:
                continue
            dong = (await s.execute(text("SELECT t::text FROM %s t" % bang))).scalars().all()
            ra[bang] = hashlib.sha256("\n".join(sorted(dong)).encode("utf-8")).hexdigest()
    assert {'"user"', "casbin_rule", "system_config", "admission_review_secretary_grant"} <= set(ra), sorted(ra)
    return ra


async def test_b25_cong_cu_khong_ghi_csdl_cung_tien_trinh(client, nam_hien_hanh):
    """CÙNG tiến trình (Codex lượt 3 SỬA 6): móc ``after_commit`` / ``after_flush`` toàn cục bắt cả ``commit()`` RỖNG."""
    from argparse import Namespace

    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.scripts import kiem_hop_dong_menu

    await _nguoi("b25_admin", "admin", None)
    truoc = await _dau_bang()
    dem = {"commit": 0, "flush_ban": 0}

    def _commit(_s):
        dem["commit"] += 1

    def _flush(s, _ctx):
        if s.new or s.dirty or s.deleted:
            dem["flush_ban"] += 1

    event.listen(Session, "after_commit", _commit)
    event.listen(Session, "after_flush", _flush)
    try:
        async with AsyncSessionLocal() as s:
            dat = await kiem_hop_dong_menu.kiem(Namespace(toi_thieu=0), session=s, enforcer=fastapi_app.state.enforcer)
            await s.rollback()
    finally:
        event.remove(Session, "after_commit", _commit)
        event.remove(Session, "after_flush", _flush)
    assert dat is True
    assert dem == {"commit": 0, "flush_ban": 0}, dem
    assert await _dau_bang() == truoc


async def test_b26_bang_quyen_rong_thi_do_khong_nap_mau_khong_ddl(client, nam_hien_hanh, bang_quyen):
    await _nguoi("b26_admin", "admin", None)
    # SELECT đầu tiên tự mở giao dịch (autobegin) ⇒ ``s.begin()`` SAU nó ném "A transaction is already begun" (CI run
    # 47481182941) — đặt cả hai câu trong MỘT ``begin()``, commit ở cuối khối (bảng rỗng phải được ghi trước khi chạy công cụ).
    async with AsyncSessionLocal() as s:
        async with s.begin():
            bang_truoc = (
                await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"))
            ).scalars().all()
            await s.execute(text("DELETE FROM casbin_rule"))
    kq = _chay_cong_cu("--toi-thieu", "0")
    assert kq.returncode != 0
    assert "LOI=CasbinPolicyTableEmpty" in kq.stderr, kq.stderr[-1500:]
    async with AsyncSessionLocal() as s:
        assert (await s.execute(text("SELECT count(*) FROM casbin_rule"))).scalar_one() == 0
        bang_sau = (await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"))).scalars().all()
    assert bang_sau == bang_truoc


# ── B23b (phương án (a), owner 05-12) — công cụ đòi tập Admin BẰNG ĐÚNG ``NAV_CATALOG`` − ``NAV_ADMIN_HIDDEN_BY_DESIGN`` ───────
# CÙNG tiến trình (như B25), bộ đánh giá menu được thay bằng tập dựng sẵn — dữ liệu thật không dựng được Admin "thấy thừa".
# Kỳ vọng tính từ bản kê + hằng ở ĐÂY, không đọc lại hàm của công cụ. Mỗi ô một bất biến:
#   thua     — Admin thấy CẢ bản kê (gồm mục ẩn theo thiết kế) ⇒ ĐỎ;
#   thieu    — Admin thiếu MỘT mục phải thấy ⇒ ĐỎ;
#   hang-la  — hằng chứa khoá không có trong bản kê ⇒ ĐỎ (ngoại lệ ``AdminHiddenNotInCatalog``), kể cả khi tập Admin đúng.
_KHOA_LA = "/khong-co-trong-ban-ke"


def _tap_phai_thay():
    return [h for h in NAV_CATALOG if h not in NAV_ADMIN_HIDDEN_BY_DESIGN]


@pytest.mark.parametrize("o", ["thua", "thieu", "hang-la"])
async def test_b23b_cong_cu_doi_tap_admin_bang_dung_ban_ke_tru_hang(client, nam_hien_hanh, monkeypatch, capsys, o):
    from argparse import Namespace

    from app.scripts import kiem_hop_dong_menu

    await _nguoi("b23b_admin", "admin", None)
    assert set(NAV_ADMIN_HIDDEN_BY_DESIGN) and set(NAV_ADMIN_HIDDEN_BY_DESIGN) <= set(NAV_CATALOG)  # neo: ô có nghĩa
    tap = {"thua": list(NAV_CATALOG), "thieu": _tap_phai_thay()[1:], "hang-la": _tap_phai_thay()}[o]

    async def _menu_gia(_request, _user, _db, _catalog):
        return list(tap)

    monkeypatch.setattr(deps, "navigation_permissions", _menu_gia)
    if o == "hang-la":
        monkeypatch.setattr(kiem_hop_dong_menu, "NAV_ADMIN_HIDDEN_BY_DESIGN", {**NAV_ADMIN_HIDDEN_BY_DESIGN, _KHOA_LA: "thử"})
    async with AsyncSessionLocal() as s:
        if o == "hang-la":
            with pytest.raises(kiem_hop_dong_menu.AdminHiddenNotInCatalog):
                await kiem_hop_dong_menu.kiem(Namespace(toi_thieu=0), session=s, enforcer=fastapi_app.state.enforcer)
            await s.rollback()
            return
        dat = await kiem_hop_dong_menu.kiem(Namespace(toi_thieu=0), session=s, enforcer=fastapi_app.state.enforcer)
        await s.rollback()
    ra = capsys.readouterr().out.splitlines()
    assert dat is False and "KET_QUA=DO" in ra, ra


# ── K5 mở rộng (V-B13) — trợ giúp gọi vị từ bảng chỉ tiêu KHÔNG được nuốt lỗi lạ ───────────────────────────────────────
@pytest.mark.parametrize("loai", ["service_unavailable", "ngoai_le_khong_mien"])
async def test_k5_mo_rong_vi_tu_bang_chi_tieu_nem_loi_ha_tang_thi_503(client, nam_hien_hanh, monkeypatch, loai):
    admin = await _nguoi("k5m_admin", "admin", None)
    h = await _dn(client, admin)
    assert BCT in await _menu(client, h)  # đối chứng: vị từ thật ⇒ có mục
    da_goi = []

    async def _nem(request, current_user, db):
        da_goi.append(current_user.id)
        raise _LOI_HA_TANG[loai]()

    monkeypatch.setattr(deps, "quota_table_view_year", _nem)
    r = await client.get(DUONG_MENU, headers=h)
    assert da_goi, "vị từ giả không được gọi — phép đo không hợp lệ"
    assert r.status_code == 503 and "hrefs" not in r.text, (loai, r.status_code, r.text)


async def test_k5_mo_rong_doi_chung_vi_tu_nem_loi_du_lieu_thi_muc_van_qua(client, nam_hien_hanh, monkeypatch):
    admin = await _nguoi("k5md_admin", "admin", None)
    h = await _dn(client, admin)
    da_goi = []

    async def _nem(request, current_user, db):
        da_goi.append(current_user.id)
        raise _LOI_DU_LIEU["business_rule_400"]()

    monkeypatch.setattr(deps, "quota_table_view_year", _nem)
    menu = await _menu(client, h)
    assert da_goi and BCT in menu, (da_goi, menu)


# ── B28 / B28b — phép dò lúc chạy ──────────────────────────────────────────────────────────────────────────────────────
async def test_b28_dong_casbin_theo_nam_cu_the_bi_bao_critical(client, nam_hien_hanh, bang_quyen, monkeypatch):
    import structlog

    monkeypatch.setattr(deps, "_REPORTED_YEAR_SPECIFIC_COUNTS", set())
    admin = await _nguoi("b28_admin", "admin", None)
    h = await _dn(client, admin)
    await _cam("role:officer", _dt(NAM))
    with structlog.testing.capture_logs() as dong:
        await _menu(client, h)
    bao = [d for d in dong if d.get("event") == "quota_table_year_specific_policy"]
    assert len(bao) == 1, bao
    assert bao[0].get("log_level") == "critical" and bao[0].get("so_dong") == 1
    assert set(bao[0]) <= {"event", "log_level", "so_dong"}, bao[0]  # không chủ thể, không đối tượng


async def test_b28b_lach_dong_cam_bang_dang_nam_khac_ghi_ket_qua(
    client, nam_hien_hanh, seed_lead_dependencies, bang_quyen, record_property
):
    """[PHẢI-ĐO] — KHÔNG khẳng định trước: ghi mã thật của ``…/quota-tables/0<năm>`` khi có dòng cấm năm ấy."""
    admin = await _nguoi("b28b_admin", "admin", None)
    cb = await _nguoi("b28b_cb", "officer", seed_lead_dependencies["unit_id"])
    await _gan_thu_ky(client, admin, cb)
    await _cam("role:officer", _dt(NAM))
    h = await _dn(client, cb)
    ma = {"chuan": await _ma(client, _dt(NAM), h), "them_so_0": await _ma(client, _dt("0%d" % NAM), h)}
    print("DO_B28B %s" % ma)
    record_property("do_b28b", ma)
    assert ma["chuan"] == 403  # neo: dòng cấm có tác dụng ở dạng chuẩn


# ── B29 — mục 10, phương án A (owner 06-12; Codex L1b lượt 1 K1): năm hiện hành HỎNG ⇒ 404 CHỈ với người có quyền MẪU ──────
# Trước: năm hỏng ⇒ 404 cho MỌI người, năm đúng mà Casbin chặn ⇒ 403 ⇒ người bị Casbin chặn dò được "cấu hình năm có hợp lệ
# không". Nay vị từ xét Casbin ``GET`` trên ĐƯỜNG MẪU ``…/quota-tables/{academic_year}`` khi năm hỏng.
#: Ba dạng năm hỏng đi ba nhánh khác nhau của phép đọc chặt (dòng vắng / sai kiểu / ngoài biên).
_NAM_HONG = {"vang": None, "chuoi": '"2026"', "2101": "2101"}


@pytest.mark.parametrize("dang", list(_NAM_HONG))
async def test_b29a_nam_hong_nguoi_khong_quyen_mau_thi_403_than_casbin(client, seed_lead_dependencies, dang):
    """Vai ``user`` không có dòng Casbin mẫu (B12: năm đúng ⇒ 403) — năm hỏng vẫn 403, thân Casbin chung."""
    nguoi = await _nguoi("b29a_%s" % dang, "user", None)
    h = await _dn(client, nguoi)
    await _dat_nam(_NAM_HONG[dang])
    r = await client.get(_duong_quyen_bct(), headers=h)
    assert (r.status_code, r.json().get("detail")) == (403, deps.CASBIN_PERMISSION_DENIED_DETAIL), (dang, r.text)


@pytest.mark.parametrize("dang", list(_NAM_HONG))
async def test_b29b_nam_hong_nguoi_co_quyen_mau_thi_404(client, seed_lead_dependencies, dang):
    """Cán bộ là Thư ký (quyền mẫu kế thừa từ ``role:officer``; năm đúng ⇒ 200 — B9) — năm hỏng ⇒ 404: mã đến từ NĂM,
    không từ cổng Thư ký."""
    admin = await _nguoi("b29b_admin_%s" % dang, "admin", None)
    cb = await _nguoi("b29b_cb_%s" % dang, "officer", seed_lead_dependencies["unit_id"])
    await _gan_thu_ky(client, admin, cb)
    h = await _dn(client, cb)
    await _dat_nam(_NAM_HONG[dang])
    r = await client.get(_duong_quyen_bct(), headers=h)
    assert r.status_code == 404, (dang, r.status_code, r.text)


@pytest.mark.parametrize("vai", ["collaborator", "user"])
async def test_b29c_nguoi_khong_quyen_mau_khong_phan_biet_duoc_nam_hong_voi_nam_dung(client, seed_lead_dependencies, vai):
    """Người không có quyền mẫu: (mã, thân) khi năm hỏng ≡ (mã, thân) khi năm đúng — đo cả hai, so nguyên văn."""
    nguoi = await _nguoi("b29c_%s" % vai, vai, None)
    h = await _dn(client, nguoi)
    await _dat_nam(str(NAM))
    await _tao_bang(NAM)
    r_dung = await client.get(_duong_quyen_bct(), headers=h)
    await _dat_nam(None)
    r_hong = await client.get(_duong_quyen_bct(), headers=h)
    assert (r_hong.status_code, r_hong.json()) == (r_dung.status_code, r_dung.json()), (vai, r_dung.text, r_hong.text)
