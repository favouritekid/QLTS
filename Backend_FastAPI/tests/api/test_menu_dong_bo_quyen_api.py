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
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core import deps
from app.core.navigation_catalog import NAV_CATALOG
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
    assert set(r.json()) == {"hrefs"}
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

    async def _nem(gate, user, db):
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
