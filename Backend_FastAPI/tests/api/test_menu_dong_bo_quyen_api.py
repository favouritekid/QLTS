# -*- coding: utf-8 -*-
"""Menu đồng bộ quyền — lượt L1: ``GET /api/me/navigation`` qua REQUEST THẬT (app thật + lifespan + Casbin seed theo mẫu +
middleware), CSDL test, DỮ LIỆU GIẢ. Đo WIRING (router → deps → enforcer), không gọi thẳng hàm.

* K3 — cờ = hành vi thật: với từng vai (6 vai), ``href`` có trong ``GET /api/me/navigation`` ⇔ ``GET <API chính>`` của vai ấy
  KHÔNG trả 401 / 403 / 404 (mã khác — 200, 400, 422… — nghĩa là đã qua cổng). Đây cũng là chỗ bắt chặn nằm trong thân
  handler (kế hoạch Q8). Bảng quyền = mẫu (seed lúc khởi động) + dòng chỉ-có-trong-migration liên quan menu
  (``role:manager /api/reopen-requests GET`` — ``leadreopen_b_20260609``).
* K4 — đổi quyền lúc chạy qua ĐÚNG đường quản trị (``POST /api/admin/roles/policies`` — thêm dòng rồi ``load_policy``) ⇒ lần
  gọi KẾ TIẾP thấy ngay (canh mọi lớp đệm sau này).
* K5 — fail-closed: không có enforcer / enforcer ném lỗi ⇒ 503, không bao giờ danh sách.
* K6 — chỉ của chính mình: chưa đăng nhập 401; người bị khoá bị chặn như endpoint đăng nhập khác; tham số lạ không đổi chủ thể.

Mỗi ca một bất biến (CLAUDE.md §3). Ca thuần (K1, K2, đo thời gian): ``tests/unit/test_menu_dong_bo_quyen_catalog.py``.
"""
import pytest
from sqlalchemy import text

from app.core import deps
from app.core.navigation_catalog import NAV_CATALOG
from app.database import AsyncSessionLocal
from app.main import fastapi_app
from tests.conftest import _create_user_and_role, _get_token_headers
from tests.fixtures.constants import TestUsers

pytestmark = pytest.mark.integration

DUONG_MENU = "/api/me/navigation"
#: 401 / 403 / 404 = từ chối (cổng duyệt chéo / Thư ký trả 404 cùng thân — owner Q1); mã khác = đã qua cổng.
MA_TU_CHOI = (401, 403, 404)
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


async def _hanh_vi_that(client, h):
    """``{href: API chính KHÔNG bị từ chối}`` — gọi đúng đường của route trong bảng route thật."""
    out, ma = {}, {}
    for href, ham in NAV_CATALOG.items():
        r_route = deps.find_catalog_route(fastapi_app, ham)
        assert r_route is not None, href  # K1 (ca thuần) lo phần này
        try:
            r = await client.get(r_route.path, headers=h)
        except Exception as exc:  # noqa: BLE001 — handler đổ SAU khi đã qua mọi cổng (dependency chạy trước thân)
            ma[href] = "loi:%s" % type(exc).__name__
            out[href] = True
            continue
        ma[href] = r.status_code
        out[href] = r.status_code not in MA_TU_CHOI
    return out, ma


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
