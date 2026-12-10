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
* L3b C6 (kế hoạch L3b bản 2 §8, nợ Codex): K-L3b-503 ×2 — hai nhánh 503 của cổng menu "Văn bản Hội đồng" (không enforcer;
  route ``/quyen`` đổi hình) — sau khối K-L3a-4c / 4d.
* L3b C7 (owner Q2 = A; kế hoạch L3b bản 2 §6.4): K-L3b-C7 ×3 — công cụ đo Thư ký CHỈ ĐỌC ``do_menu_thu_ky``: không ghi CSDL
  (cùng tiến trình), tiến trình thật (dòng in đóng + mã thoát + không PII), bước chỉ đọc do CSDL ép (SQLSTATE 25006) — cuối tệp.
* Gói "Tham số hệ thống chỉ Admin đọc" (owner Q-SC-1 = C, 10-12; kế hoạch bản 1 §7.2 + bản 2 V5): K-SC-1 ×6 (THAY ca cũ
  ``test_k_l3a_1b_api_du_lieu_tham_so_he_thong_van_mo``), K-SC-2 ×5 (kèm đếm lời gọi đọc = 0), K-SC-3a / 3b / 3c / 3d — sau khối
  K-L3a-1.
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


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# Lượt L3a — menu một nguồn (kế hoạch L3 bản 5 mục G; bản 6 T5). Bốn API quyền mới (C3–C6), bản chụp menu từng vai (6a / 6b),
# cổng Thư ký theo vai (6e), công cụ cảnh báo (8a). Ca thuần 5 / 6c / 6d / 8f / 8g: ``tests/unit/test_menu_dong_bo_quyen_catalog.py``;
# 8b–8e: ``tests/unit/test_deploy_startup_gates.py``.
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
from app.core.menu_chup_tung_vai import MANAGER_NO_UNIT_KEY, MENU_SNAPSHOT_BY_ROLE  # noqa: E402

TS = "/admin/system-config"
DV = "/admin/organization"
CTV_CUA_TOI = "/dashboard/officer/collaborators"
VB_HD = "/admin/council-documents"
CHEO = "/cross-review"
#: Thân 200 của mọi API quyền menu không mang năm (``MenuItemAccess(academic_year=None)``).
THAN_QUYEN_KHONG_NAM = {"academic_year": None}
#: Vai có đơn vị ở người chuẩn (bản chụp 6a).
VAI_CO_DON_VI = ("manager", "officer", "accountant")


def _handler_du_lieu(href):
    """Route DỮ LIỆU THẬT của trang (không phải API quyền) — tra lúc chạy ca."""
    from app.routers import admin_v2_system_config, collaborators, council_documents, organization

    return {
        TS: admin_v2_system_config.list_system_config,
        DV: organization.get_all_organization_units,
        CTV_CUA_TOI: collaborators.list_collaborators,
        VB_HD: council_documents.list_council_document_sets,
    }[href]


async def _mot_gia_tri(cau: str, **ts):
    async with AsyncSessionLocal() as s:
        return (await s.execute(text(cau), ts)).scalar_one()


async def _tao_ho_so_ctv(user_id: int, unit_id: int) -> None:
    """Hồ sơ CTV ĐANG HOẠT ĐỘNG gắn người dùng (fixture cũ không tạo — ``/ctv`` 404 khi thiếu)."""
    from app import models

    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(models.Collaborator(code=("L3A%d" % user_id)[:20], full_name="CTV chuẩn L3a", phone="09%08d" % (user_id % 10**8),
                                      status="active", unit_id=unit_id, user_id=user_id))


async def _so_quyen_thu_ky(user_id: int) -> int:
    return await _mot_gia_tri(
        "SELECT count(*) FROM admission_review_secretary_grant WHERE user_id = :u AND revoked_at IS NULL", u=user_id)


async def _so_quyen_cheo(user_id: int) -> int:
    return await _mot_gia_tri(
        "SELECT count(*) FROM document_cross_review_grant WHERE grantee_user_id = :u AND revoked_at IS NULL", u=user_id)


async def _so_ho_so_ctv(user_id: int) -> int:
    return await _mot_gia_tri("SELECT count(*) FROM collaborator WHERE user_id = :u AND status = 'active'", u=user_id)


async def _tien_de_du_lieu(nguoi_id: int, *, unit_id, thu_ky: int = 0, cheo: int = 0, ho_so_ctv=None) -> None:
    """Tiền đề của người ở MỨC DỮ LIỆU (bản 6 T5 — không hỏi hàm cổng): đang hoạt động; đơn vị đúng; số dòng quyền Thư ký /
    duyệt chéo còn hiệu lực; hồ sơ CTV (``None`` = không xét); năm hiện hành = ``NAM``."""
    async with AsyncSessionLocal() as s:
        trang_thai, don_vi = (
            await s.execute(text('SELECT status, unit_id FROM "user" WHERE id = :u'), {"u": nguoi_id})
        ).one()
        nam = (
            await s.execute(text("SELECT value #>> '{}' FROM system_config WHERE key = 'current_intake_year'"))
        ).scalar_one_or_none()
    assert trang_thai == "active", "tiền đề: người không hoạt động"
    assert don_vi == unit_id, "tiền đề: đơn vị %r ≠ %r" % (don_vi, unit_id)
    assert nam == str(NAM), "tiền đề: năm hiện hành %r" % (nam,)
    assert await _so_quyen_thu_ky(nguoi_id) == thu_ky, "tiền đề: số dòng quyền Thư ký còn hiệu lực"
    assert await _so_quyen_cheo(nguoi_id) == cheo, "tiền đề: số dòng quyền duyệt chéo chưa thu hồi"
    if ho_so_ctv is not None:
        assert await _so_ho_so_ctv(nguoi_id) == ho_so_ctv, "tiền đề: số hồ sơ CTV đang hoạt động"


def _lech_ban_chup(menu, mong) -> str:
    thua = [h for h in menu if h not in mong]
    thieu = [h for h in mong if h not in menu]
    return "" if not thua and not thieu else "THUA=%s THIEU=%s" % (",".join(thua), ",".join(thieu))


async def _nguoi_chuan(client, vai: str, unit_id: int, ten: str) -> dict:
    nguoi = await _nguoi("%s_%s" % (ten, vai), vai, unit_id if vai in VAI_CO_DON_VI else None)
    if vai == "collaborator":
        await _tao_ho_so_ctv(nguoi["id"], unit_id)
    await _tien_de_du_lieu(nguoi["id"], unit_id=unit_id if vai in VAI_CO_DON_VI else None,
                           ho_so_ctv=1 if vai == "collaborator" else None)
    return nguoi


# ── K-L3a-6a — người chuẩn mỗi vai: menu KHỚP ĐÚNG bản chụp ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_l3a_6a_menu_nguoi_chuan_khop_dung_ban_chup(client, nam_hien_hanh, seed_lead_dependencies, vai):
    await _them_dong_chi_co_trong_migration()
    nguoi = await _nguoi_chuan(client, vai, seed_lead_dependencies["unit_id"], "l3a6a")
    menu = await _menu(client, await _dn(client, nguoi))
    assert _lech_ban_chup(menu, MENU_SNAPSHOT_BY_ROLE[vai]) == "", (vai, _lech_ban_chup(menu, MENU_SNAPSHOT_BY_ROLE[vai]))


# ── K-L3a-6b — menu phụ thuộc NGƯỜI (ngoài bản chụp), mỗi ca một điều ────────────────────────────────────────────────────
async def test_k_l3a_6b_quan_ly_la_thu_ky_them_bang_chi_tieu(client, nam_hien_hanh, seed_lead_dependencies):
    await _them_dong_chi_co_trong_migration()
    unit = seed_lead_dependencies["unit_id"]
    admin = await _nguoi("l3a6b_admin", "admin", None)
    ql = await _nguoi("l3a6b_ql_tk", "manager", unit)
    await _gan_thu_ky(client, admin, ql)
    await _tien_de_du_lieu(ql["id"], unit_id=unit, thu_ky=1)
    menu = await _menu(client, await _dn(client, ql))
    mong = list(MENU_SNAPSHOT_BY_ROLE["manager"]) + [BCT]
    assert _lech_ban_chup(menu, mong) == "", _lech_ban_chup(menu, mong)


async def test_k_l3a_6b_can_bo_co_quyen_duyet_cheo_them_muc_cheo(client, nam_hien_hanh, seed_lead_dependencies, seed_other_unit):
    from tests.api.gd1b_cheo_tro_giup import cap

    await _them_dong_chi_co_trong_migration()
    admin = await _nguoi("l3a6b_admin_cheo", "admin", None)
    cb = await _nguoi("l3a6b_cb_cheo", "officer", seed_other_unit["unit_id"])
    await cap(client, admin, cb["id"], seed_lead_dependencies["unit_id"], verify=True)
    await _tien_de_du_lieu(cb["id"], unit_id=seed_other_unit["unit_id"], cheo=1)
    menu = await _menu(client, await _dn(client, cb))
    mong = list(MENU_SNAPSHOT_BY_ROLE["officer"]) + [CHEO]
    assert _lech_ban_chup(menu, mong) == "", _lech_ban_chup(menu, mong)


async def test_k_l3a_6b_quan_ly_chua_gan_don_vi_dung_dong_rieng(client, nam_hien_hanh, seed_lead_dependencies):
    await _them_dong_chi_co_trong_migration()
    ql = await _nguoi("l3a6b_ql_khong_dv", "manager", None)
    await _tien_de_du_lieu(ql["id"], unit_id=None)
    menu = await _menu(client, await _dn(client, ql))
    mong = MENU_SNAPSHOT_BY_ROLE[MANAGER_NO_UNIT_KEY]
    assert _lech_ban_chup(menu, mong) == "", _lech_ban_chup(menu, mong)


async def test_k_l3a_6b_ctv_khong_co_ho_so_thieu_muc_ctv(client, nam_hien_hanh, seed_lead_dependencies):
    ctv = await _nguoi("l3a6b_ctv_khong_hs", "collaborator", None)
    await _tien_de_du_lieu(ctv["id"], unit_id=None, ho_so_ctv=0)
    menu = await _menu(client, await _dn(client, ctv))
    mong = [h for h in MENU_SNAPSHOT_BY_ROLE["collaborator"] if h != "/ctv"]
    assert _lech_ban_chup(menu, mong) == "", _lech_ban_chup(menu, mong)


# ── K-L3a-6e — phán quyết của cổng Thư ký theo từng vai (bản 6 T5), mỗi ô một khẳng định ────────────────────────────────
@pytest.mark.parametrize(
    "vai,gan,qua",
    [("admin", False, True), ("manager", True, True), ("manager", False, False), ("officer", True, True),
     ("officer", False, False), ("accountant", False, False)],
    ids=["admin-theo-vai", "quan-ly-co-quyen", "quan-ly-khong-quyen", "can-bo-co-quyen", "can-bo-khong-quyen",
         "ke-toan-chan-o-buoc-vai"],
)
async def test_k_l3a_6e_phan_quyet_cong_thu_ky_theo_vai(client, seed_lead_dependencies, vai, gan, qua):
    from app import models
    from app.services.review_secretary_service import ReviewSecretaryNotGranted, require_secretary_access

    admin = await _nguoi("l3a6e_admin", "admin", None)
    nguoi = admin if vai == "admin" else await _nguoi("l3a6e_%s_%d" % (vai, gan), vai, seed_lead_dependencies["unit_id"])
    if gan:
        await _gan_thu_ky(client, admin, nguoi)
    assert await _so_quyen_thu_ky(nguoi["id"]) == (1 if gan else 0), "tiền đề dữ liệu"
    async with AsyncSessionLocal() as s:
        try:
            await require_secretary_access(s, user=await s.get(models.User, nguoi["id"]))
            thuc = True
        except ReviewSecretaryNotGranted:
            thuc = False
        finally:
            await s.rollback()
    assert thuc is qua, (vai, gan)


# ── K-L3a-1 — "Tham số hệ thống" chỉ Admin (menu + API quyền) ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_l3a_1_tham_so_he_thong_chi_admin(client, seed_lead_dependencies, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    co = TS in await _menu(client, h)
    ma = await _ma(client, _duong_quyen(TS), h)
    assert (co, ma) == ((True, 200) if vai == "admin" else (False, 403)), (vai, co, ma)


@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_l3a_1b_api_du_lieu_tham_so_he_thong_van_mo(client, seed_lead_dependencies, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    assert await _ma(client, _duong(_handler_du_lieu(TS)), h) == 200, vai


# ══════════════ Gói "Tham số hệ thống chỉ Admin ĐỌC" (owner Q-SC-1 = C, 10-12-2026; kế hoạch bản 1 §7 + bản 2 V5) ══════════════
# Hai GET dữ liệu ``/api/v2/admin/system-config`` và ``…/{key}`` đổi từ ``get_current_active_user`` sang ``require_admin``.
# K-SC-1 THAY ca cũ ``test_k_l3a_1b_api_du_lieu_tham_so_he_thong_van_mo`` (6 ô, khoá thiết kế CŨ "mọi người đăng nhập đọc được";
# V-CU: chạy ca cũ trên mã mới ⇒ đỏ 5/6). Khoá tĩnh mọi route dưới tiền tố (B4b) và mẫu Casbin nhật ký hoạt động (K-SC-5):
# ``tests/unit/test_menu_dong_bo_quyen_catalog.py``.
#: Thân 403 của ``require_admin`` — VIẾT TAY (không đọc hằng ứng dụng): ``PermissionDeniedError`` qua bộ xử lý lỗi chung.
THAN_403_CHI_ADMIN = {"detail": "Admin access required for this operation.", "error_code": "PERMISSION_DENIED"}
#: Năm vai KHÔNG phải Admin.
NAM_VAI_KHONG_ADMIN = [v for v in SAU_VAI if v != "admin"]
#: Khoá không tồn tại trong ``system_config``.
KHOA_VANG = "khoa_khong_co"
#: Trạng thái năm hiện hành (VĂN BẢN JSON cho ``_dat_nam``; ``None`` = xoá dòng): đúng / vắng / sai kiểu / ngoài biên.
TRANG_THAI_NAM = {"dung": str(NAM), "vang": None, "sai_kieu": '"abc"', "ngoai_bien": "2101"}


def _duong_khoa(khoa: str) -> str:
    """Đường THẬT của ``GET …/system-config/{key}`` (tra bảng route lúc chạy ca) với ``khoa``."""
    from app.routers import admin_v2_system_config

    mau = _duong(admin_v2_system_config.get_system_config)
    assert mau.endswith("/{key}"), mau
    return mau.replace("{key}", khoa)


def _dem_doc_system_config(monkeypatch) -> dict:
    """Bọc ``SystemConfigService.list_all`` / ``get_by_key`` THẬT để ĐẾM lời gọi — không đổi kết quả trả về (gọi nguyên hàm gốc,
    trả nguyên coroutine của nó). Bắt kiểu "đọc rồi mới trả đúng 403" (V-SC-8) mà phép so mã / thân không thấy."""
    from app.services.system_config_service import SystemConfigService

    dem = {"list_all": 0, "get_by_key": 0}
    for ten in dem:
        goc = getattr(SystemConfigService, ten)

        def _boc(self, *a, _goc=goc, _ten=ten, **k):
            dem[_ten] += 1
            return _goc(self, *a, **k)

        monkeypatch.setattr(SystemConfigService, ten, _boc)
    return dem


# ── K-SC-1 (I1) — ``GET …/system-config``: Admin 200; năm vai còn lại 403 thân ``require_admin`` ───────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_sc_1_api_du_lieu_tham_so_he_thong_chi_admin(client, seed_lead_dependencies, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    r = await client.get(_duong(_handler_du_lieu(TS)), headers=h)
    if vai == "admin":
        assert r.status_code == 200 and set(r.json()) == {"total", "items"}, (vai, r.status_code, r.text)
    else:
        assert (r.status_code, r.json()) == (403, THAN_403_CHI_ADMIN), (vai, r.status_code, r.text)


# ── K-SC-2 (I2 + bản 2 V5) — người không phải Admin: kiểm quyền TRƯỚC mọi lần đọc ``system_config`` ────────────────────────
# Một ca mỗi vai; trong ca: bốn trạng thái năm × ba request (danh sách, khoá có thật ``current_intake_year``, khoá vắng) ⇒ MỌI
# (mã, thân) bằng nhau và = (403, thân ``require_admin``); số lời gọi ``list_all`` / ``get_by_key`` = 0. Đối chứng cuối ca: Admin
# gọi cùng hai đường ⇒ bộ đếm TĂNG (phép bọc nằm đúng đường đọc thật — không thì "0 lời gọi" xanh rỗng).
@pytest.mark.parametrize("vai", NAM_VAI_KHONG_ADMIN)
async def test_k_sc_2_khong_phai_admin_bi_tu_choi_truoc_moi_lan_doc(client, seed_lead_dependencies, monkeypatch, vai):
    _, h_admin = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    dem = _dem_doc_system_config(monkeypatch)
    duong = {
        "danh_sach": _duong(_handler_du_lieu(TS)),
        "khoa_co_that": _duong_khoa("current_intake_year"),
        "khoa_vang": _duong_khoa(KHOA_VANG),
    }
    thay = {}
    for trang_thai, gia_tri in TRANG_THAI_NAM.items():
        await _dat_nam(gia_tri)
        for ten, d in duong.items():
            r = await client.get(d, headers=h)
            thay[(trang_thai, ten)] = (r.status_code, r.json())
    lech = {k: v for k, v in thay.items() if v != (403, THAN_403_CHI_ADMIN)}
    assert len(thay) == 12 and not lech, (vai, lech)
    assert dem == {"list_all": 0, "get_by_key": 0}, ("đã ĐỌC system_config trước khi từ chối", vai, dem)
    # Đối chứng: bộ đếm nằm trên đường đọc thật.
    assert (await client.get(duong["danh_sach"], headers=h_admin)).status_code == 200
    assert (await client.get(duong["khoa_co_that"], headers=h_admin)).status_code == 200
    assert dem["list_all"] >= 1 and dem["get_by_key"] >= 1, ("phép đo không hợp lệ: bộ đếm không nằm trên đường đọc", dem)


# ── K-SC-3a (I3a) — Admin vẫn đọc được dữ liệu thật (không thắt quá tay) ─────────────────────────────────────────────────
async def test_k_sc_3a_admin_doc_danh_sach_co_nam_hien_hanh(client, nam_hien_hanh, seed_lead_dependencies):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    r = await client.get(_duong(_handler_du_lieu(TS)), headers=h)
    assert r.status_code == 200, r.text
    assert ("current_intake_year", NAM) in {(i["key"], i["value"]) for i in r.json()["items"]}, r.text


# ── K-SC-3b (I3b) — Admin đọc khoá vắng ⇒ 404 (không bị "giấu" thành 403) ────────────────────────────────────────────────
async def test_k_sc_3b_admin_doc_khoa_vang_thi_404(client, seed_lead_dependencies):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    r = await client.get(_duong_khoa(KHOA_VANG), headers=h)
    assert (r.status_code, r.json().get("error_code")) == (404, "RESOURCE_NOT_FOUND"), r.text


# ── K-SC-3c (bản 2 V5) — Admin đọc MỘT khoá có thật ⇒ 200, giá trị = ``NAM`` ───────────────────────────────────────────────
async def test_k_sc_3c_admin_doc_khoa_co_that(client, nam_hien_hanh, seed_lead_dependencies):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    r = await client.get(_duong_khoa("current_intake_year"), headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["key"], r.json()["value"]) == ("current_intake_year", NAM), r.text


# ── K-SC-3d (bản 2 V5) — Admin đọc danh sách ở ba trạng thái năm HỎNG trong MỘT ca: vắng / sai kiểu / ngoài biên ⇒ 200 ──────
# Admin được thấy trạng thái năm (người sửa cấu hình) — trang hiện giá trị hỏng để Admin sửa; đường đọc HTTP không lọc / chặn.
async def test_k_sc_3d_admin_doc_danh_sach_khi_nam_vang_sai_kieu_ngoai_bien(client, seed_lead_dependencies):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    duong = _duong(_handler_du_lieu(TS))
    mong = {"vang": None, "sai_kieu": "abc", "ngoai_bien": 2101}
    thay = {}
    for trang_thai in mong:
        await _dat_nam(TRANG_THAI_NAM[trang_thai])
        r = await client.get(duong, headers=h)
        assert r.status_code == 200, (trang_thai, r.text)
        dong = [i for i in r.json()["items"] if i["key"] == "current_intake_year"]
        thay[trang_thai] = dong[0]["value"] if dong else None
        if trang_thai == "vang":
            assert dong == [], ("năm vắng mà danh sách vẫn có dòng", r.text)
    assert thay == mong, thay


# ── K-L3a-2 / 2c — "Đơn vị và ngành đào tạo" chỉ Admin + Casbin trên route dữ liệu thật ───────────────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_l3a_2_don_vi_va_nganh_chi_admin(client, seed_lead_dependencies, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    co = DV in await _menu(client, h)
    ma = await _ma(client, _duong_quyen(DV), h)
    assert (co, ma) == ((True, 200) if vai == "admin" else (False, 403)), (vai, co, ma)


async def test_k_l3a_2c_cam_admin_tren_route_du_lieu_thi_an_muc(client, seed_lead_dependencies, bang_quyen):
    admin = await _nguoi("l3a2c_admin", "admin", None)
    await _cam("role:admin", _duong(_handler_du_lieu(DV)))
    h = await _dn(client, admin)
    assert await _ma(client, _duong(_handler_du_lieu(DV)), h) == 403, "phép đo không hợp lệ: dòng deny không có tác dụng"
    assert DV not in await _menu(client, h)
    assert await _ma(client, _duong_quyen(DV), h) == 403


# ── K-L3a-3 / 3c / 3b — "CTV của tôi" chỉ Cán bộ ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("vai", SAU_VAI)
async def test_k_l3a_3_ctv_cua_toi_chi_can_bo(client, seed_lead_dependencies, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    co = CTV_CUA_TOI in await _menu(client, h)
    ma = await _ma(client, _duong_quyen(CTV_CUA_TOI), h)
    assert (co, ma) == ((True, 200) if vai == "officer" else (False, 403)), (vai, co, ma)


async def test_k_l3a_3c_cam_can_bo_tren_route_du_lieu_thi_an_muc(client, seed_lead_dependencies, bang_quyen):
    cb = await _nguoi("l3a3c_cb", "officer", seed_lead_dependencies["unit_id"])
    await _cam("role:officer", _duong(_handler_du_lieu(CTV_CUA_TOI)))
    h = await _dn(client, cb)
    assert await _ma(client, _duong(_handler_du_lieu(CTV_CUA_TOI)), h) == 403, "phép đo không hợp lệ: deny không có tác dụng"
    assert CTV_CUA_TOI not in await _menu(client, h)
    assert await _ma(client, _duong_quyen(CTV_CUA_TOI), h) == 403


async def test_k_l3a_3b_cong_cu_hop_dong_dat_voi_hang_admin_khong_thay_moi(client, nam_hien_hanh):
    await _them_dong_chi_co_trong_migration()
    await _nguoi("l3a3b_admin", "admin", None)
    kq = _chay_cong_cu("--toi-thieu", "3")
    phai_thay = len(NAV_CATALOG) - len(NAV_ADMIN_HIDDEN_BY_DESIGN)
    assert kq.returncode == 0, (kq.stdout[-2000:], kq.stderr[-2000:])
    dong = kq.stdout.splitlines()
    assert "SO_MUC=%d/%d" % (phai_thay, phai_thay) in dong and "KET_QUA=DAT" in dong, dong
    assert CTV_CUA_TOI in NAV_ADMIN_HIDDEN_BY_DESIGN


# ── K-L3a-4 / 4b — "Văn bản Hội đồng": F237 + phạm vi ─────────────────────────────────────────────────────────────────
async def test_k_l3a_4_dong_quyen_ngoai_mau_f237_thi_an_muc_va_api_quyen_tu_choi(client, seed_lead_dependencies):
    from app.routers import council_documents

    admin = await _nguoi("l3a4_admin", "admin", None)
    h = await _dn(client, admin)
    assert VB_HD in await _menu(client, h), "đối chứng trước: Admin thấy mục"
    tien_to = "/api" + council_documents.ROUTER_PREFIX
    dong = ["role:admin", tien_to + "/sets/57/files/*", "GET", "deny"]
    mo_hinh = fastapi_app.state.enforcer.get_model()
    assert mo_hinh.add_policy("p", "p", dong), dong
    try:
        quyen = await client.get(_duong(council_documents.get_council_document_permissions), headers=h)
        assert quyen.status_code == 200 and not any(quyen.json()["permissions"].values()), (
            "phép đo không hợp lệ: dòng ngoài mẫu không kích F237", quyen.text)
        assert VB_HD not in await _menu(client, h)
        assert await _ma(client, _duong_quyen(VB_HD), h) == 403
    finally:
        mo_hinh.remove_policy("p", "p", dong)
    assert VB_HD in await _menu(client, h), "đối chứng sau: gỡ dòng ⇒ mục trở lại"


async def test_k_l3a_4b_quan_ly_chua_gan_don_vi_khong_co_van_ban_hoi_dong(client, seed_lead_dependencies):
    ql = await _nguoi("l3a4b_ql", "manager", None)
    await _tien_de_du_lieu_don_vi_rong(ql["id"])
    h = await _dn(client, ql)
    assert VB_HD not in await _menu(client, h)
    assert await _ma(client, _duong_quyen(VB_HD), h) == 403


async def _tien_de_du_lieu_don_vi_rong(nguoi_id: int) -> None:
    assert await _mot_gia_tri('SELECT unit_id FROM "user" WHERE id = :u', u=nguoi_id) is None, "tiền đề: đã có đơn vị"


# ── K-L3a-4c / 4d — "Văn bản Hội đồng": HAI BƯỚC của cổng, mỗi bước MỘT ca (Codex rà L3a, K3 SỬA, 09-12) ─────────────────
# Cổng ``require_council_documents_menu_access`` = (1) Casbin ``GET`` trên route ``/quyen`` + (2) cờ ``xem_danh_sach_bo``.
# Ca 4 / 4b cũ tắt MỌI cờ (F237) hoặc chặn ở phạm vi nên không phân biệt được "đúng cờ" với "cờ khác / cờ bất kỳ", và không ca
# nào dựng "``/quyen`` cho qua mà cờ tắt" nên bước (1) bỏ đi cũng không ai thấy. Dòng ``deny`` dưới đây đều ở ĐÚNG đường mẫu của
# một route trong ``ENDPOINT_BY_FLAG`` (cùng khuôn ``test_council_documents_hop_dong_api.py``) — không phụ thuộc id, KHÔNG kích F237
# ⇒ chỉ cờ của route ấy đổi, các cờ khác giữ nguyên.
async def test_k_l3a_4c_cam_route_danh_sach_bo_thi_an_muc_du_quyen_cho_qua(client, seed_lead_dependencies, bang_quyen):
    """Bước (2): Casbin cho ``GET …/quyen`` QUA nhưng dòng ``deny`` trên ``GET …/sets`` tắt đúng cờ ``xem_danh_sach_bo`` khi
    còn cờ khác bật ⇒ mục ẩn + API quyền 403. Cổng xét cờ KHÁC / cờ BẤT KỲ thay vì ``xem_danh_sach_bo`` ⇒ mục hiện ⇒ đỏ."""
    from app.routers import council_documents

    admin = await _nguoi("l3a4c_admin", "admin", None)
    h = await _dn(client, admin)
    assert VB_HD in await _menu(client, h), "đối chứng trước: Admin thấy mục"
    duong_ds = _duong(council_documents.list_council_document_sets)
    await _cam("role:admin", duong_ds)
    assert await _ma(client, duong_ds, h) == 403, "phép đo không hợp lệ: dòng deny không có tác dụng trên route danh sách bộ"
    quyen = await client.get(_duong(council_documents.get_council_document_permissions), headers=h)
    assert quyen.status_code == 200, ("phép đo không hợp lệ: Casbin phải cho /quyen QUA", quyen.text)
    co = quyen.json()["permissions"]
    assert co["xem_danh_sach_bo"] is False, ("phép đo không hợp lệ: cờ xem_danh_sach_bo phải tắt", co)
    khac_bat = sorted(k for k, v in co.items() if k != "xem_danh_sach_bo" and v is True)
    assert khac_bat, ("phép đo không hợp lệ: phải còn ít nhất một cờ KHÁC bật (không phải F237 tắt hết)", co)
    assert VB_HD not in await _menu(client, h)
    assert await _ma(client, _duong_quyen(VB_HD), h) == 403


async def test_k_l3a_4d_cam_route_quyen_thi_an_muc_du_co_danh_sach_bo_van_bat(client, seed_lead_dependencies, bang_quyen):
    """Bước (1): dòng ``deny`` trên ``GET …/quyen`` ⇒ mục ẩn + API quyền 403 DÙ cờ ``xem_danh_sach_bo`` (tính thẳng bằng chính
    hàm tính cờ của ``/quyen``, không qua route) vẫn bật — chỉ bước Casbin ``/quyen`` còn chặn. Bỏ bước (1) ⇒ mục hiện ⇒ đỏ."""
    from starlette.requests import Request

    from app import models
    from app.routers import council_documents

    admin = await _nguoi("l3a4d_admin", "admin", None)
    h = await _dn(client, admin)
    assert VB_HD in await _menu(client, h), "đối chứng trước: Admin thấy mục"
    duong_quyen = _duong(council_documents.get_council_document_permissions)
    await _cam("role:admin", duong_quyen)
    assert await _ma(client, duong_quyen, h) == 403, "phép đo không hợp lệ: dòng deny không có tác dụng trên /quyen"
    async with AsyncSessionLocal() as s:
        nguoi = await s.get(models.User, admin["id"])
        co = await deps.council_document_permissions(
            Request({"type": "http", "app": fastapi_app, "headers": []}), nguoi, council_documents.ENDPOINT_BY_FLAG,
            only_flag="xem_danh_sach_bo")
    assert co == {"xem_danh_sach_bo": True}, ("phép đo không hợp lệ: cờ phải còn BẬT khi chỉ /quyen bị cấm", co)
    assert VB_HD not in await _menu(client, h)
    assert await _ma(client, _duong_quyen(VB_HD), h) == 403


# ── K-L3b-503 (L3b C6, nợ Codex) — hai nhánh 503 của cổng menu "Văn bản Hội đồng" ─────────────────────────────────────
# Sau L3b danh sách máy chủ là nguồn DUY NHẤT của menu giao diện ⇒ nhánh fail-closed của cổng quan trọng hơn: không xét được
# quyền (``deps._require_casbin_get_on_data_route``) thì 503 + câu ``MENU_ACCESS_UNAVAILABLE_DETAIL`` — KHÔNG 404 / 403 (giả như
# "không có quyền") và KHÔNG cho qua. Mỗi ca MỘT nhánh; đối chứng trước: cùng người, cùng đường ⇒ 200.
async def test_k_l3b_503_cong_van_ban_hoi_dong_khong_co_enforcer(client, seed_lead_dependencies, monkeypatch):
    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    duong = _duong_quyen(VB_HD)
    assert await _ma(client, duong, h) == 200, "đối chứng trước: có enforcer thì Admin qua cổng"
    monkeypatch.setattr(fastapi_app.state, "enforcer", None)
    r = await client.get(duong, headers=h)
    assert (r.status_code, r.json().get("detail")) == (503, deps.MENU_ACCESS_UNAVAILABLE_DETAIL), r.text


async def test_k_l3b_503_cong_van_ban_hoi_dong_route_quyen_doi_hinh(client, seed_lead_dependencies, monkeypatch):
    """Route ``GET …/quyen`` (đích Casbin của cổng) đổi sang hình CÓ tham số đường — dạng trôi nguy hiểm nhất: bỏ phép kiểm hình
    thì Casbin xét trên một MẪU đường và có thể cho qua lặng lẽ. Cổng phải 503, không đoán đường."""
    from types import SimpleNamespace

    from app.routers import council_documents

    _, h = await _dang_nhap(client, "admin", seed_lead_dependencies["unit_id"])
    duong = _duong_quyen(VB_HD)
    assert await _ma(client, duong, h) == 200, "đối chứng trước: route /quyen đúng hình thì Admin qua cổng"
    goc = deps.find_catalog_route
    da_doi = []

    def route_doi_hinh(app, ham):
        r = goc(app, ham)
        if ham is council_documents.get_council_document_permissions:
            da_doi.append(r.path)
            return SimpleNamespace(path=r.path + "/{bo_id}", methods={"GET"})
        return r

    monkeypatch.setattr(deps, "find_catalog_route", route_doi_hinh)
    r = await client.get(duong, headers=h)
    assert da_doi, "phép đo không hợp lệ: cổng không tra route /quyen qua find_catalog_route"
    assert (r.status_code, r.json().get("detail")) == (503, deps.MENU_ACCESS_UNAVAILABLE_DETAIL), r.text


# ── K-L3a-9 — bốn API quyền tới ĐÚNG handler (không bị route tham số nuốt) ─────────────────────────────────────────────
@pytest.mark.parametrize("href,vai", [(TS, "admin"), (DV, "admin"), (CTV_CUA_TOI, "officer"), (VB_HD, "admin")],
                         ids=["tham-so-he-thong", "don-vi-va-nganh", "ctv-cua-toi", "van-ban-hoi-dong"])
async def test_k_l3a_9_api_quyen_toi_dung_handler(client, seed_lead_dependencies, href, vai):
    _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
    r = await client.get(_duong_quyen(href), headers=h)
    assert (r.status_code, r.json()) == (200, THAN_QUYEN_KHONG_NAM), (href, r.status_code, r.text)
    assert _duong_quyen(href).endswith("/menu-access"), _duong_quyen(href)


# ── K3 mở rộng (L3a) — mục hiện ⇒ API DỮ LIỆU thật của trang không từ chối ───────────────────────────────────────────────
async def test_k3_l3a_muc_hien_thi_api_du_lieu_cua_trang_khong_tu_choi(client, seed_lead_dependencies):
    da_thay, hong = set(), []
    for vai in SAU_VAI:
        _, h = await _dang_nhap(client, vai, seed_lead_dependencies["unit_id"])
        menu = set(await _menu(client, h))
        for href in (TS, DV, CTV_CUA_TOI, VB_HD):
            if href not in menu:
                continue
            da_thay.add(href)
            ma = await _ma(client, _duong(_handler_du_lieu(href)), h)
            if _phan_loai_ma(ma) is not True:
                hong.append((vai, href, ma))
    assert hong == [], hong
    assert da_thay == {TS, DV, CTV_CUA_TOI, VB_HD}, "neo: mỗi mục phải hiện ở ít nhất một vai — %s" % sorted(da_thay)


# ── K-L3a-8a — công cụ cảnh báo ``canh_bao_menu_tung_vai`` ────────────────────────────────────────────────────────────────
async def _thua_cua(monkeypatch, nguoi_id: int, vai: str):
    """``extra_items_for_role`` của CHÍNH công cụ trên người ``nguoi_id`` (thay bước chọn người — CSDL test có thể có người
    khác cùng vai mã nhỏ hơn). Phiên riêng, ``rollback()`` ở cuối."""
    from app import models
    from app.scripts import canh_bao_menu_tung_vai as cong_cu

    async def _chon(session, role):
        assert role == vai
        return await session.get(models.User, nguoi_id)

    monkeypatch.setattr(cong_cu, "_first_active_user", _chon)
    async with AsyncSessionLocal() as s:
        try:
            return await cong_cu.extra_items_for_role(s, vai)
        finally:
            await s.rollback()


async def test_k_l3a_8a_neo_can_bo_chuan_khong_thua(client, nam_hien_hanh, seed_lead_dependencies, monkeypatch):
    await _them_dong_chi_co_trong_migration()
    cb = await _nguoi_chuan(client, "officer", seed_lead_dependencies["unit_id"], "l3a8a_neo")
    assert await _thua_cua(monkeypatch, cb["id"], "officer") == []


async def test_k_l3a_8a_cap_tay_quyen_mo_lai_cho_can_bo_thi_thua(client, nam_hien_hanh, seed_lead_dependencies, bang_quyen,
                                                                monkeypatch):
    """Ví dụ Codex câu 7: cấp cho Cán bộ quyền xem danh sách yêu cầu mở lại ⇒ ``THUA=/reopen-requests``."""
    await _them_dong_chi_co_trong_migration()
    admin = await _nguoi("l3a8a_admin", "admin", None)
    cb = await _nguoi_chuan(client, "officer", seed_lead_dependencies["unit_id"], "l3a8a_mo_lai")
    await _cho_phep(client, await _dn(client, admin), "role:officer", _duong(NAV_CATALOG["/reopen-requests"]))
    assert await _thua_cua(monkeypatch, cb["id"], "officer") == ["/reopen-requests"]


async def test_k_l3a_8a_quan_ly_la_thu_ky_khong_bao_gia(client, nam_hien_hanh, seed_lead_dependencies, monkeypatch):
    await _them_dong_chi_co_trong_migration()
    unit = seed_lead_dependencies["unit_id"]
    admin = await _nguoi("l3a8a_admin_tk", "admin", None)
    ql = await _nguoi("l3a8a_ql_tk", "manager", unit)
    await _gan_thu_ky(client, admin, ql)
    assert BCT in await _menu(client, await _dn(client, ql)), "phép đo không hợp lệ: mục bảng chỉ tiêu không hiện"
    assert await _thua_cua(monkeypatch, ql["id"], "manager") == []


async def test_k_l3a_8a_can_bo_co_quyen_cheo_khong_bao_gia(client, nam_hien_hanh, seed_lead_dependencies, seed_other_unit,
                                                           monkeypatch):
    from tests.api.gd1b_cheo_tro_giup import cap

    await _them_dong_chi_co_trong_migration()
    admin = await _nguoi("l3a8a_admin_cheo", "admin", None)
    cb = await _nguoi("l3a8a_cb_cheo", "officer", seed_other_unit["unit_id"])
    await cap(client, admin, cb["id"], seed_lead_dependencies["unit_id"], verify=True)
    assert CHEO in await _menu(client, await _dn(client, cb)), "phép đo không hợp lệ: mục duyệt chéo không hiện"
    assert await _thua_cua(monkeypatch, cb["id"], "officer") == []


@pytest.mark.parametrize("vai", ["manager", "collaborator"], ids=["quan-ly-chua-gan-don-vi", "ctv-khong-ho-so"])
async def test_k_l3a_8a_muc_thieu_khong_bao(client, nam_hien_hanh, seed_lead_dependencies, monkeypatch, vai):
    await _them_dong_chi_co_trong_migration()
    nguoi = await _nguoi("l3a8a_thieu_%s" % vai, vai, None)
    menu = await _menu(client, await _dn(client, nguoi))
    assert set(MENU_SNAPSHOT_BY_ROLE[vai]) - set(menu), "phép đo không hợp lệ: người này không thiếu mục nào"
    assert await _thua_cua(monkeypatch, nguoi["id"], vai) == []


class _PhienGia:
    def __init__(self):
        self.rollback_lan = 0

    async def rollback(self):
        self.rollback_lan += 1

    async def close(self):
        pass


@pytest.mark.parametrize(
    "ket_qua,dong_mong",
    [
        ({"officer": ["/x"], "user": None}, ["VAI=officer THUA=/x", "VAI=user BO_QUA=khong_co_nguoi", "CANH_BAO_MENU=CO"]),
        ({}, ["CANH_BAO_MENU=KHONG"]),
        ({"manager": RuntimeError, "officer": ["/x"]}, ["VAI=officer THUA=/x", "CANH_BAO_MENU=KHONG_KIEM_DUOC"]),
    ],
    ids=["co", "khong", "mot-vai-loi-thi-khong-kiem-duoc"],
)
async def test_k_l3a_8a_ket_luan_chung_va_rollback_moi_vai(monkeypatch, capsys, ket_qua, dong_mong):
    """Kết luận CHUNG: một vai lỗi ⇒ ``KHONG_KIEM_DUOC`` (không bao giờ ``KHONG``), các vai SAU vẫn được hỏi; ``rollback()``
    sau MỖI vai (6 lần) kể cả vai lỗi."""
    from app.scripts import canh_bao_menu_tung_vai as cong_cu

    da_hoi = []

    async def _gia(session, role):
        da_hoi.append(role)
        kq = ket_qua.get(role, [])
        if kq is RuntimeError:
            raise RuntimeError("giả")
        return kq

    monkeypatch.setattr(cong_cu, "extra_items_for_role", _gia)
    phien = _PhienGia()
    ket_luan = await cong_cu.kiem(session=phien, enforcer=fastapi_app.state.enforcer)
    assert da_hoi == list(cong_cu.ROLES) and phien.rollback_lan == len(cong_cu.ROLES), (da_hoi, phien.rollback_lan)
    assert capsys.readouterr().out.splitlines() == dong_mong
    assert ket_luan == dong_mong[-1].split("=", 1)[1]


async def test_k_l3a_8a_cong_cu_khong_ghi_csdl_cung_tien_trinh(client, nam_hien_hanh, seed_lead_dependencies):
    """Khuôn B25: móc ``after_commit`` / ``after_flush`` toàn cục; bảng công cụ có thể chạm không đổi."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.scripts import canh_bao_menu_tung_vai as cong_cu

    await _them_dong_chi_co_trong_migration()
    admin = await _nguoi("l3a8a_b25_admin", "admin", None)
    ql = await _nguoi("l3a8a_b25_ql", "manager", seed_lead_dependencies["unit_id"])
    await _gan_thu_ky(client, admin, ql)  # cổng Thư ký thật sự chạy (khoá FOR SHARE) trong lượt của công cụ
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
            ket_luan = await cong_cu.kiem(session=s, enforcer=fastapi_app.state.enforcer)
    finally:
        event.remove(Session, "after_commit", _commit)
        event.remove(Session, "after_flush", _flush)
    assert ket_luan in ("CO", "KHONG"), ket_luan
    assert dem == {"commit": 0, "flush_ban": 0}, dem
    assert await _dau_bang() == truoc


#: Dòng stdout DUY NHẤT công cụ cảnh báo được in.
_DONG_CANH_BAO_DUOC_IN = re.compile(
    r"^(VAI=(admin|manager|officer|accountant|collaborator|user) (THUA=[/\w,\-]+|BO_QUA=khong_co_nguoi)"
    r"|CANH_BAO_MENU=(CO|KHONG|KHONG_KIEM_DUOC))$"
)


async def test_k_l3a_8a_cong_cu_khong_in_pii_va_chi_in_dong_duoc_phep(client, nam_hien_hanh, seed_lead_dependencies):
    """Khuôn B23: tiến trình con THẬT (``python -m``), dấu PII giả ở MỌI người đang hoạt động; soi cả stdout lẫn stderr."""
    await _them_dong_chi_co_trong_migration()
    moc = "mocl3a%s" % uuid.uuid4().hex[:10]
    for vai in SAU_VAI:
        await _nguoi("l3a8a_pii_%s" % vai, vai, seed_lead_dependencies["unit_id"] if vai in VAI_CO_DON_VI else None)
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text("UPDATE \"user\" SET full_name = 'Ten ' || :m || ' ' || id WHERE status = 'active'"), {"m": moc})
            pii = [v for r in (await s.execute(text("SELECT username, email, full_name FROM \"user\" WHERE status = 'active'"))).all()
                   for v in r if v and len(v) >= 6]
    assert pii, "phép đo không hợp lệ: không có người đang hoạt động"
    kq = subprocess.run(
        [sys.executable, "-m", "app.scripts.canh_bao_menu_tung_vai"],
        cwd=str(GOC_BE), env=_moi_truong_test(), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240, stdin=subprocess.DEVNULL,
    )
    dong = [d for d in kq.stdout.splitlines() if d.strip()]
    assert dong and dong[-1].startswith("CANH_BAO_MENU="), (kq.returncode, kq.stdout[-2000:], kq.stderr[-2000:])
    assert kq.returncode == (0 if dong[-1] in ("CANH_BAO_MENU=CO", "CANH_BAO_MENU=KHONG") else 1), (kq.returncode, dong)
    assert [d for d in dong if not _DONG_CANH_BAO_DUOC_IN.match(d)] == [], dong
    for luong in (kq.stdout, kq.stderr):
        assert moc not in luong and not [v for v in pii if v in luong]


# ── K-L3b-C7 — công cụ đo Thư ký CHỈ ĐỌC ``do_menu_thu_ky`` (owner Q2 = A; kế hoạch L3b bản 2 §6.4) ─────────────────────────
# Cùng dựng: một Cán bộ là Thư ký (gán qua API thật), Quản lý không ai ⇒ công cụ đi qua cổng Thư ký THẬT (khoá ``FOR SHARE``) và
# bộ đánh giá menu cho Cán bộ, vai Quản lý ``khong_co_nguoi`` ⇒ ``DAT_CHUA_DAU_CUOI``. Ca thuần (bảng chân trị, lỗi giữa lượt,
# ghim ``_S6_CLI``): ``tests/unit/test_menu_dong_bo_quyen_catalog.py`` (Tier 5).
_DONG_DO_THU_KY_MOT_CAN_BO = [
    "NAM=doc_duoc", "CASBIN_MANAGER=cho", "CASBIN_OFFICER=cho", "THU_KY_MANAGER=0", "THU_KY_OFFICER=1",
    "MENU_THU_KY_MANAGER=khong_co_nguoi", "MENU_THU_KY_OFFICER=co", "KET_LUAN=DAT_CHUA_DAU_CUOI",
]


async def _mot_can_bo_la_thu_ky(client, unit_id, ten: str) -> None:
    admin = await _nguoi("%s_admin" % ten, "admin", None)
    cb = await _nguoi("%s_cb" % ten, "officer", unit_id)
    await _gan_thu_ky(client, admin, cb)


async def _chup_trang_thai_csdl() -> dict:
    """Số hàng + ``max(id)`` của MỌI bảng thường trong lược đồ hiện hành và ``last_value`` của MỌI sequence — đọc từ phiên
    RIÊNG. ``id`` kiểu số so theo SỐ (so theo chữ thì 10 < 9), kiểu khác so theo chữ."""
    ra = {}
    async with AsyncSessionLocal() as s:
        bang = (
            await s.execute(
                text(
                    "SELECT t.table_name, c.data_type FROM information_schema.tables t"
                    " LEFT JOIN information_schema.columns c ON c.table_schema = t.table_schema"
                    " AND c.table_name = t.table_name AND c.column_name = 'id'"
                    " WHERE t.table_schema = current_schema() AND t.table_type = 'BASE TABLE' ORDER BY t.table_name"
                )
            )
        ).all()
        for ten, kieu in bang:
            cot = "NULL" if kieu is None else ("max(id)" if kieu in ("smallint", "integer", "bigint") else "max(id::text)")
            ra["bang:%s" % ten] = tuple((await s.execute(text('SELECT count(*), %s FROM "%s"' % (cot, ten)))).one())
        for ten, gia_tri in (
            await s.execute(
                text("SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = current_schema() ORDER BY sequencename")
            )
        ).all():
            ra["seq:%s" % ten] = gia_tri
    assert "bang:user" in ra and any(k.startswith("seq:") for k in ra), "phép đo không hợp lệ: không thấy bảng / sequence"
    return ra


def _lech_chup(truoc: dict, sau: dict) -> dict:
    """Khoá nào của hai bản chụp (``_chup_trang_thai_csdl``) khác nhau ⇒ ``{khoá: (trước, sau)}``; rỗng = không lệch."""
    return {k: (truoc.get(k), sau.get(k)) for k in set(truoc) | set(sau) if truoc.get(k) != sau.get(k)}


async def test_k_l3b_c7_cong_cu_do_thu_ky_khong_ghi_csdl(client, nam_hien_hanh, seed_lead_dependencies, capsys):
    """CÙNG tiến trình (khuôn B25 / K-L3a-8a; Codex L3b V4-4): móc ``after_commit`` / ``after_flush`` toàn cục bắt cả
    ``commit()`` RỖNG; số hàng + ``max(id)`` MỌI bảng, ``last_value`` MỌI sequence và nội dung các bảng công cụ có thể chạm
    (``_dau_bang``) TRƯỚC = SAU."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.scripts import do_menu_thu_ky as cong_cu

    await _mot_can_bo_la_thu_ky(client, seed_lead_dependencies["unit_id"], "l3bc7_ghi")
    truoc = (await _chup_trang_thai_csdl(), await _dau_bang())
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
            ket_luan = await cong_cu.kiem(session=s, enforcer=fastapi_app.state.enforcer)
    finally:
        event.remove(Session, "after_commit", _commit)
        event.remove(Session, "after_flush", _flush)
    dong = capsys.readouterr().out.splitlines()
    assert "MENU_THU_KY_OFFICER=co" in dong and ket_luan == "DAT_CHUA_DAU_CUOI", (
        "phép đo không hợp lệ: lượt không đi qua cổng Thư ký + bộ đánh giá menu", dong)
    assert dem == {"commit": 0, "flush_ban": 0}, dem
    sau = (await _chup_trang_thai_csdl(), await _dau_bang())
    lech = _lech_chup(truoc[0], sau[0])
    assert lech == {} and sau[1] == truoc[1], (lech, truoc[1], sau[1])


async def test_k_l3b_c7_cong_cu_do_thu_ky_tien_trinh_that_dong_in_dong_va_ma_thoat(client, nam_hien_hanh, seed_lead_dependencies):
    """Khuôn B23: tiến trình con THẬT (``python -m`` — bồn nuốt chữ lúc nạp, cửa ra ``__main__``, mã thoát). stdout ĐÚNG tám
    dòng đã biết (mã người ở dòng nào cũng làm lệch), mã thoát 3 (``DAT_CHUA_DAU_CUOI``); dấu PII giả ở MỌI người đang hoạt
    động không lọt ra stdout lẫn stderr."""
    await _mot_can_bo_la_thu_ky(client, seed_lead_dependencies["unit_id"], "l3bc7_tt")
    moc = "mocl3bc7%s" % uuid.uuid4().hex[:10]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text("UPDATE \"user\" SET full_name = 'Ten ' || :m || ' ' || id WHERE status = 'active'"), {"m": moc})
            pii = [v for r in (await s.execute(text("SELECT username, email, full_name FROM \"user\" WHERE status = 'active'"))).all()
                   for v in r if v and len(v) >= 6]
    assert pii, "phép đo không hợp lệ: không có người đang hoạt động"
    kq = subprocess.run(
        [sys.executable, "-m", "app.scripts.do_menu_thu_ky"],
        cwd=str(GOC_BE), env=_moi_truong_test(), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240, stdin=subprocess.DEVNULL,
    )
    dong = [d for d in kq.stdout.splitlines() if d.strip()]
    assert dong == _DONG_DO_THU_KY_MOT_CAN_BO, (kq.returncode, kq.stdout[-2000:], kq.stderr[-2000:])
    assert kq.returncode == 3, (kq.returncode, kq.stderr[-2000:])
    for luong in (kq.stdout, kq.stderr):
        assert moc not in luong and not [v for v in pii if v in luong]


async def test_k_l3b_c7_cong_cu_do_thu_ky_tien_trinh_that_khong_ghi_csdl(client, nam_hien_hanh, seed_lead_dependencies):
    """NỢ-4 sau L3b (Codex rà mã L3b): ca "không ghi" ở trên gọi ``kiem()`` CÙNG tiến trình — truyền phiên và bộ thực thi Casbin
    của chính ca, nên KHÔNG đi qua đường chỉ tiến trình thật có: ``main()`` → ``kiem(session=None)`` tự dựng bộ thực thi từ
    ``casbin_rule``, mở phiên riêng, rồi ``engine.dispose()``. Ghi nào ở các nhánh ấy (hay ở ``main()``) lọt qua ca cùng tiến trình.
    Ở đây chạy ``python -m app.scripts.do_menu_thu_ky`` THẬT và bọc bản chụp CSDL quanh nó: số hàng + ``max(id)`` MỌI bảng,
    ``last_value`` MỌI sequence, nội dung các bảng công cụ có thể chạm (``_dau_bang``) TRƯỚC = SAU — đo từ phiên RIÊNG của ca.
    Điều kiện hợp lệ của phép đo (không thì "trước = sau" xanh rỗng khi tiến trình con chết sớm hoặc chạy dở): mã thoát 3 VÀ stdout
    ĐÚNG bộ tám dòng chuẩn ``_DONG_DO_THU_KY_MOT_CAN_BO`` (cùng thước với ca ``…_dong_in_dong_va_ma_thoat`` ngay trên) — không chỉ
    dòng cuối: một tiến trình in thiếu bước đo vẫn có thể thoát 3 với dòng cuối đúng (Codex rà mã nợ L3b, V3).

    Thông báo ``assert`` KHÔNG kèm stdout / stderr thô (khi lỗi chúng có thể mang PII — khoá tĩnh ``test_che_log_pii`` quét ``app/``
    và CLI, không quét thông báo pytest này): chỉ mã thoát, số dòng, tên khoá của dòng chuẩn còn thiếu, số dòng lạ.

    Giới hạn ĐÃ BIẾT của phép đo (không đo, ghi lại cho khỏi đọc quá): (1) ``UPDATE`` ở bảng NGOÀI sáu bảng băm của ``_dau_bang``
    mà không đổi số hàng và ``max(id)`` thì lọt; (2) thay một hàng bằng hàng khác giữ nguyên số hàng + ``max(id)`` ở bảng ngoài
    sáu bảng ấy cũng lọt; (3) sequence đổi trạng thái mà giữ ``last_value`` (vd ``setval(…, false)``) không thấy; (4) ghi rồi hoàn
    tác trong CÙNG một giao dịch của tiến trình con không ai thấy được. Sáu bảng băm = bốn bảng công cụ đọc / khoá (``user``,
    ``casbin_rule``, ``system_config``, ``admission_review_secretary_grant``) cộng hai bảng nhật ký. CHƯA mở rộng bảng băm: mã công
    cụ không có câu ghi nào; ``deps.navigation_permissions`` chạy thêm các cổng phụ thuộc của route (có thể ĐỌC bảng khác, chưa rà
    từng cổng) — nếu sau này thấy một cổng ghi, thêm bảng ấy vào ``_dau_bang`` rồi mới dựa vào ca này."""
    await _mot_can_bo_la_thu_ky(client, seed_lead_dependencies["unit_id"], "l3bc7_tt_ghi")
    truoc = (await _chup_trang_thai_csdl(), await _dau_bang())
    kq = subprocess.run(
        [sys.executable, "-m", "app.scripts.do_menu_thu_ky"],
        cwd=str(GOC_BE), env=_moi_truong_test(), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240, stdin=subprocess.DEVNULL,
    )
    sau = (await _chup_trang_thai_csdl(), await _dau_bang())
    dong = [d for d in kq.stdout.splitlines() if d.strip()]
    khoa_thieu = [d.split("=", 1)[0] for d in _DONG_DO_THU_KY_MOT_CAN_BO if d not in dong]  # từ HẰNG của ca, không phải từ đầu ra
    so_dong_la = len([d for d in dong if d not in _DONG_DO_THU_KY_MOT_CAN_BO])  # chỉ ĐẾM, không in nội dung
    assert kq.returncode == 3 and dong == _DONG_DO_THU_KY_MOT_CAN_BO, (
        "phép đo không hợp lệ: tiến trình thật không chạy hết hoặc không in đúng bộ tám dòng chuẩn",
        "ma_thoat=%s" % kq.returncode, "so_dong=%d/%d" % (len(dong), len(_DONG_DO_THU_KY_MOT_CAN_BO)),
        "khoa_thieu=%s" % khoa_thieu, "so_dong_la=%d" % so_dong_la)
    lech = _lech_chup(truoc[0], sau[0])
    assert lech == {} and sau[1] == truoc[1], (lech, truoc[1], sau[1])


async def test_k_l3b_c7_buoc_chi_doc_do_csdl_ep(client, nam_hien_hanh, monkeypatch, capsys):
    """(i)–(iii) chạy trong giao dịch READ ONLY do CSDL ÉP (Codex L3b V4-4), không chỉ do kỷ luật: một câu GHI chen vào bước
    đọc năm bị PostgreSQL từ chối với SQLSTATE 25006 (``read_only_sql_transaction``) ⇒ ``KHONG_KIEM_DUOC``, mã thoát 1. Câu ghi
    là ``UPDATE … WHERE false`` (khớp 0 hàng): ngoài giao dịch chỉ đọc nó chạy êm ⇒ không bắt được gì ⇒ ca ĐỎ."""
    from app.repositories.council_decision_repository import db_error_codes
    from app.scripts import do_menu_thu_ky as cong_cu

    doc_nam_that = cong_cu.read_current_intake_year_strict
    bat = []

    async def _chen_cau_ghi(db):
        try:
            await db.execute(text("UPDATE system_config SET key = key WHERE false"))
        except Exception as exc:  # noqa: BLE001 — chỉ đọc SQLSTATE (thuộc tính), không đọc chữ lỗi
            bat.append(db_error_codes(exc)[0])
            raise
        return await doc_nam_that(db)

    monkeypatch.setattr(cong_cu, "read_current_intake_year_strict", _chen_cau_ghi)
    async with AsyncSessionLocal() as s:
        ket_luan = await cong_cu.kiem(session=s, enforcer=fastapi_app.state.enforcer)
    assert bat == ["25006"], bat
    assert (ket_luan, cong_cu.exit_code(ket_luan)) == ("KHONG_KIEM_DUOC", 1)
    # Codex rà mã L3b SỬA-1: lỗi CSDL THẬT ở bước đo ⇒ đúng MỘT dòng chẩn đoán ở stderr mang SQLSTATE (đọc từ thuộc tính).
    loi = [d for d in capsys.readouterr().err.splitlines() if d.startswith("LOI=")]
    assert len(loi) == 1 and "sqlstate=25006" in loi[0], loi
