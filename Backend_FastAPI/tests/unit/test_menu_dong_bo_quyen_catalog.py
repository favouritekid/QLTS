# -*- coding: utf-8 -*-
"""Menu đồng bộ quyền — lượt L1: các ca THUẦN (không CSDL, không mạng) của bản kê menu + bộ đánh giá.

* K1 — mỗi dòng bản kê trỏ ĐÚNG MỘT route có thật, GET, không tham số đường (bảng route THẬT của app).
* K2 — mọi hàm trên cây dependency của mọi route trong bản kê đã được PHÂN LOẠI (cổng / không phải cổng); đỏ thì in tên.
* LV7 — mỗi dòng phân loại có một lý do.
* Phủ menu (F3 sớm, phía máy chủ) — tập ``href`` của ``frontend/src/lib/config/navigation.ts`` = bản kê ∪ danh sách "không có
  API chính" (đọc tệp giao diện ⇒ cần checkout cả kho; thiếu tệp là ĐỎ, không bỏ qua).
* ĐO — thời gian hỏi Casbin cho cả bản kê trên bộ dòng cỡ production (424 dòng) — [PHẢI-ĐO] của bàn giao L1; đọc số bằng
  ``pytest -rP``. Trần rộng (phát hiện bệnh lý, không phải mục tiêu hiệu năng).

Mỗi ca một bất biến (CLAUDE.md §3). Ca HTTP (K3–K6): ``tests/api/test_menu_dong_bo_quyen_api.py``; K7 = bộ test cờ văn bản
Hội đồng có sẵn chạy KHÔNG sửa.
"""
import re
import time
from pathlib import Path
from types import SimpleNamespace

import casbin
import pytest
from casbin.model import Model

from app.casbin_config.policy_templates import SYSTEM_ROLES, apply_template
from app.core import deps
from app.core.constants import ROLE_INHERITANCE
from app.core.navigation_catalog import NAV_CATALOG, NAV_WITHOUT_PRIMARY_API
from app.main import fastapi_app

pytestmark = pytest.mark.unit

GOC_KHO = Path(__file__).resolve().parents[3]
TEP_MENU = GOC_KHO / "frontend" / "src" / "lib" / "config" / "navigation.ts"
MO_HINH = Path(__file__).resolve().parents[2] / "auth_model.conf"
SAU_VAI = ("admin", "manager", "officer", "accountant", "collaborator", "user")
#: Cỡ bảng quyền production (biên bản đọc quyền 03-12, giao việc L1 mục 4).
SO_DONG_PRODUCTION = 424


def _route(href):
    return deps.find_catalog_route(fastapi_app, NAV_CATALOG[href])


def _ten(fn):
    return "%s.%s" % (getattr(fn, "__module__", "?"), deps.callable_name(fn))


# ═══════════════════════════ K1 — bản kê trỏ route có thật ══════════════════════════════
def test_k1_moi_dong_ban_ke_tro_dung_mot_route_get_khong_tham_so():
    hong = []
    for href in NAV_CATALOG:
        r = _route(href)
        if r is None:
            hong.append((href, "không có đúng MỘT route một phương thức"))
        elif r.methods != {"GET"} or "{" in r.path:
            hong.append((href, sorted(r.methods), r.path))
    assert not hong, hong
    assert len(NAV_CATALOG) >= 50  # neo: bản kê không rỗng (54 mục menu − 2 không có API chính)


# ═══════════════════════════ K2 — mọi dependency đã được phân loại ══════════════════════
def test_k2_moi_dependency_tren_cay_da_duoc_phan_loai():
    da_phan_loai = {deps.check_permission} | set(deps.NAV_GATE_EVALUATORS) | set(deps.NAV_NON_GATES)
    la = {}
    for href in NAV_CATALOG:
        r = _route(href)
        assert r is not None, href  # K1 lo phần này; ở đây chỉ để thông báo rõ
        for fn in deps._functions_in_dependency_tree(r.dependant) - da_phan_loai:
            la.setdefault(_ten(fn), []).append(href)
    assert not la, "Cổng CHƯA phân loại (thêm vào NAV_GATE_EVALUATORS hoặc NAV_NON_GATES kèm lý do — LV7): %s" % la


# ═══════════════════════════ LV7 — mỗi dòng phân loại có lý do ══════════════════════════
def test_lv7_moi_dong_phan_loai_co_ly_do():
    thieu = [
        _ten(fn)
        for fn, (cach_goi, ly_do) in deps.NAV_GATE_EVALUATORS.items()
        if not (callable(cach_goi) and isinstance(ly_do, str) and ly_do.strip())
    ] + [_ten(fn) for fn, ly_do in deps.NAV_NON_GATES.items() if not (isinstance(ly_do, str) and ly_do.strip())]
    assert not thieu, thieu
    assert not set(deps.NAV_GATE_EVALUATORS) & set(deps.NAV_NON_GATES)  # một hàm không ở cả hai tập


# ═══════════════════════════ phủ menu (F3 sớm, phía máy chủ) ════════════════════════════
def test_ban_ke_phu_dung_moi_href_cua_navigation_ts():
    assert TEP_MENU.is_file(), "thiếu %s — ca này cần checkout CẢ kho (không bỏ qua)" % TEP_MENU
    href_menu = set(re.findall(r'^\s*href:\s*"([^"]+)"', TEP_MENU.read_text(encoding="utf-8"), re.M))
    assert len(href_menu) >= 50, "phép đọc navigation.ts hỏng: %d href" % len(href_menu)
    assert not set(NAV_CATALOG) & set(NAV_WITHOUT_PRIMARY_API)
    ban_ke = set(NAV_CATALOG) | set(NAV_WITHOUT_PRIMARY_API)
    assert href_menu == ban_ke, {
        "menu_khong_co_dong_ban_ke": sorted(href_menu - ban_ke),
        "ban_ke_khong_co_trong_menu": sorted(ban_ke - href_menu),
    }


# ═══════════════════════════ ĐO — Casbin cho cả bản kê, bộ dòng cỡ production ═══════════
def _enforcer_co_production():
    m = Model()
    m.load_model_from_text(MO_HINH.read_text(encoding="utf-8"))
    enf = casbin.Enforcer(m)
    dong_p = []
    for vai in SYSTEM_ROLES:
        if vai.get("template_id"):
            dong_p += [
                [p["subject"], p["object"], p["action"], p["eft"]]
                for p in apply_template(vai["template_id"], vai["name"])
            ]
    dong_g = [["role:%s" % con, "role:%s" % cha] for con, cha in ROLE_INHERITANCE]
    # Đệm bằng dòng allow của một vai không ai mang để đủ cỡ production (matcher vẫn duyệt qua từng dòng).
    i = 0
    while len(dong_p) + len(dong_g) < SO_DONG_PRODUCTION:
        dong_p.append(["role:_do_dem", "/api/_do_dem/%d" % i, "GET", "allow"])
        i += 1
    for d in dong_p:
        enf.add_policy(*d)
    for d in dong_g:
        enf.add_grouping_policy(*d)
    return enf, len(dong_p) + len(dong_g)


def test_do_thoi_gian_hoi_casbin_ca_ban_ke_bo_dong_co_production(record_property):
    enf, so_dong = _enforcer_co_production()
    assert so_dong >= SO_DONG_PRODUCTION
    duong_casbin = []
    for href in NAV_CATALOG:
        r = _route(href)
        if deps.check_permission in deps._functions_in_dependency_tree(r.dependant):
            duong_casbin.append(r.path)
    assert duong_casbin  # neo: có mục hỏi Casbin
    ket_qua = {}
    for vai in SAU_VAI:
        nguoi = SimpleNamespace(role=vai)
        bat_dau = time.perf_counter()
        for duong in duong_casbin:
            deps.casbin_allows(enf, nguoi, duong, "GET")
        ket_qua[vai] = round((time.perf_counter() - bat_dau) * 1000, 2)
    print(
        "DO_MENU_L1 so_dong=%d so_lan_hoi_moi_vai=%d ms_moi_lan_goi_menu=%s"
        % (so_dong, len(duong_casbin), ket_qua)
    )
    record_property("do_menu_l1_ms", ket_qua)
    # Trần RỘNG — chỉ để lộ bệnh lý (vd enforcer dựng lại mỗi lần hỏi), không phải mục tiêu hiệu năng.
    assert max(ket_qua.values()) < 2000, ket_qua
