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

Gói "Tham số hệ thống chỉ Admin đọc" (10-12-2026): B4b (khoá tĩnh mọi route dưới tiền tố ``/api/v2/admin/system-config``) và
K-SC-5 (mẫu năm vai thường không cho đọc nhật ký hoạt động) — sau ca B4.

Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-1 = A, Q-NK-2, 10-12-2026; kế hoạch 10-12 §6.2 + bản 2 11-12): K-NK-1 (khoá
tĩnh mọi route dưới tiền tố ``/api/admin/audit-logs``: đúng ba cặp, mỗi route chỉ ``require_admin``) — sau K-SC-5; K-NK-4 (bảng
cấm của Quản lý giữ ô "Nhật ký thao tác") — sau khối 6c. Hằng ``SO_O_BANG_CAM`` 16→17, ``SO_HREF_CHUP`` Quản lý 22→21 / chưa
gán đơn vị 20→19, neo tổng ``href`` 113→111.
"""
import ast
import fnmatch
import json
import re
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import casbin
import pytest
from casbin.model import Model

from app.casbin_config.policy_templates import SYSTEM_ROLES, apply_template
from app.core import deps
from app.core.academic_year import ACADEMIC_YEAR_MAX, ACADEMIC_YEAR_MIN
from app.core.constants import ROLE_INHERITANCE
from app.core.navigation_catalog import NAV_ADMIN_HIDDEN_BY_DESIGN, NAV_CATALOG, NAV_WITHOUT_PRIMARY_API
from app.main import fastapi_app
from app.routers import admin_priority_config, admission_review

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


TEP_VISIBILITY = GOC_KHO / "frontend" / "src" / "lib" / "navigation" / "visibility.ts"


def test_l2_hai_tap_ngoai_le_deu_rong():
    """Lượt L2 (kế hoạch bản 2 §3.1): không còn mục menu nào đi đường riêng — (i) bản kê không-API rỗng; (ii) bản kê máy chủ
    BẰNG tuyệt đối tập href menu giao diện (hai chiều, không qua hợp); (iii) giao diện không khai tập "chỉ theo vai" nào."""
    assert NAV_WITHOUT_PRIMARY_API == {}
    href_menu = set(re.findall(r'^\s*href:\s*"([^"]+)"', TEP_MENU.read_text(encoding="utf-8"), re.M))
    assert len(href_menu) >= 50, "phép đọc navigation.ts hỏng: %d href" % len(href_menu)
    assert set(NAV_CATALOG) == href_menu, {
        "menu_khong_co_dong_ban_ke": sorted(href_menu - set(NAV_CATALOG)),
        "ban_ke_khong_co_trong_menu": sorted(set(NAV_CATALOG) - href_menu),
    }
    assert TEP_VISIBILITY.is_file(), "thiếu %s — ca này cần checkout CẢ kho" % TEP_VISIBILITY
    van_ban = TEP_VISIBILITY.read_text(encoding="utf-8")
    ten_xuat = set(re.findall(r"(?m)^\s*export\s+(?:declare\s+)?(?:const|let|var|function|type|interface|enum|class)\s+([A-Za-z_$][\w$]*)", van_ban))
    for khoi in re.findall(r"export\s*(?:type\s*)?\{([^}]*)\}", van_ban):
        ten_xuat |= {p.split(" as ")[-1].strip() for p in khoi.split(",") if p.strip()}
    assert len(ten_xuat) >= 5, "phép đọc export visibility.ts hỏng: %r" % sorted(ten_xuat)
    cam = sorted(t for t in ten_xuat if t.endswith("_ONLY_HREFS") or "ROLE_ONLY" in t)
    assert cam == [], cam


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


# ═════════════════════════════ LƯỢT L1b — hai mục menu có API quyền (kế hoạch bản 3 §4) ═════════════════════════════
#: Hai mục L1b và hàm API quyền của chúng.
MUC_L1B = {
    "/quota-tables": admission_review.get_quota_table_access,
    "/admin/priority-config": admin_priority_config.get_access,
}
def _cong_cua(route):
    """Cổng của route = MỌI hàm trong cây dependency TRỪ các hàm đã khai "không phải cổng" (``NAV_NON_GATES``).

    Bản đầu lọc theo GIAO với {``check_permission``} ∪ ``NAV_GATE_EVALUATORS`` — nhưng cổng của route THẬT "Bảng chỉ
    tiêu năm" (``require_review_secretary``) không thuộc bộ đánh giá menu (mục menu trỏ API quyền, không trỏ route ấy) nên
    bị lọc mất (CI run 47481182941, B3: ``['app.core.deps.check_permission']``); và một cổng MỚI chưa phân loại cũng sẽ bị
    lọc mất thay vì làm ca đỏ. Lấy phần bù của "không phải cổng" thì mọi cổng — kể cả cổng lạ — đều hiện ra."""
    return deps._functions_in_dependency_tree(route.dependant) - deps.NAV_NON_GATE_SET


# B1 — hai dòng bản kê trỏ đúng một route GET không tham số; hết danh sách "không có API chính".
def test_b1_hai_muc_l1b_tro_route_get_khong_tham_so_va_het_danh_sach_khong_api():
    for href, ham in MUC_L1B.items():
        assert NAV_CATALOG.get(href) is ham, href
        r = deps.find_catalog_route(fastapi_app, ham)
        assert r is not None and r.methods == {"GET"} and "{" not in r.path, (href, r and r.path)
    assert NAV_WITHOUT_PRIMARY_API == {}


# B1b (phương án (a), 05-12) — hằng "Admin không thấy theo thiết kế" chỉ chứa khoá CÓ trong bản kê (khoá trôi khỏi bản kê
# làm tiêu chí của công cụ ``kiem_hop_dong_menu`` mất nghĩa mà không ai thấy). Bằng nhau với hành vi thật: ca B6b (A).
def test_b1b_hang_admin_khong_thay_chi_chua_khoa_ban_ke():
    assert NAV_ADMIN_HIDDEN_BY_DESIGN, "hằng rỗng — phương án (a) có đúng hai mục"  # neo: phép ⊆ không xanh rỗng
    assert set(NAV_ADMIN_HIDDEN_BY_DESIGN) <= set(NAV_CATALOG), sorted(set(NAV_ADMIN_HIDDEN_BY_DESIGN) - set(NAV_CATALOG))


# B1c — mỗi mục của hằng có lý do MỘT dòng (cùng luật LV7: không có mục "ẩn" nào thiếu lý do).
def test_b1c_moi_muc_hang_admin_khong_thay_co_ly_do_mot_dong():
    thieu = [h for h, ly_do in NAV_ADMIN_HIDDEN_BY_DESIGN.items() if not (isinstance(ly_do, str) and ly_do.strip())]
    nhieu_dong = [h for h, ly_do in NAV_ADMIN_HIDDEN_BY_DESIGN.items() if isinstance(ly_do, str) and "\n" in ly_do]
    assert not thieu and not nhieu_dong, {"thieu_ly_do": thieu, "ly_do_nhieu_dong": nhieu_dong}


# B2 — cổng mới đã được phân loại (bộ đánh giá biết cách gọi nó).
def test_b2_cong_bang_chi_tieu_moi_da_phan_loai():
    assert deps.require_quota_table_viewer in deps.NAV_GATE_EVALUATORS


# B3 — hai bản bằng nhau (tĩnh): route thật "Bảng chỉ tiêu năm" chỉ có hai cổng mà vị từ chung tái hiện.
def test_b3_cong_cua_route_bang_chi_tieu_dung_hai_cong():
    r = deps.find_catalog_route(fastapi_app, admission_review.get_quota_table)
    assert r is not None and "{academic_year}" in r.path
    assert _cong_cua(r) == {deps.check_permission, deps.require_review_secretary}, sorted(map(_ten, _cong_cua(r)))


# B4 — hai bản bằng nhau (tĩnh): MỌI GET của module cấu hình ưu tiên chỉ có cổng ``require_admin``.
def test_b4_moi_get_cau_hinh_uu_tien_chi_co_require_admin():
    get_cua_module = [
        r
        for r in fastapi_app.routes
        if getattr(getattr(r, "endpoint", None), "__module__", None) == admin_priority_config.__name__
        and "GET" in (getattr(r, "methods", None) or ())
    ]
    assert len(get_cua_module) >= 2, "phép quét hỏng: %d GET" % len(get_cua_module)  # neo: API quyền + ≥ 1 GET dữ liệu
    lech = {r.path: sorted(map(_ten, _cong_cua(r))) for r in get_cua_module if _cong_cua(r) != {deps.require_admin}}
    assert not lech, lech


# ═══════════════ Gói "Tham số hệ thống chỉ Admin ĐỌC" (owner Q-SC-1 = C, 10-12-2026; kế hoạch bản 1 §7 + bản 2 V1 / V5) ═══════════════
# B4b — khoá tĩnh theo TIỀN TỐ URL (bản 2 V5), KHÔNG theo ``endpoint.__module__``: một route dưới tiền tố này khai ở module KHÁC
# (vd router tiền tố ``/api/v2/admin`` khai ``/system-config/…``) lọt phép quét theo module (biến thể V-SC-5b). Neo ĐÚNG bốn cặp
# (phương thức, đường) VIẾT TAY — route lạ / route trùng / phép quét hỏng (V-SC-5n) đều đỏ; mọi GET DỮ LIỆU (trừ API quyền
# ``menu-access``) có tập cổng đúng bằng ``{require_admin}`` (``get_current_active_user`` thuộc ``NAV_NON_GATES`` ⇒ route chỉ
# có nó cho tập cổng RỖNG ⇒ đỏ đúng lý do).
TIEN_TO_THAM_SO = "/api/v2/admin/system-config"
BON_CAP_THAM_SO = (
    ("GET", TIEN_TO_THAM_SO),
    ("GET", TIEN_TO_THAM_SO + "/menu-access"),
    ("GET", TIEN_TO_THAM_SO + "/{key}"),
    ("PATCH", TIEN_TO_THAM_SO + "/{key}"),
)


def test_b4b_route_duoi_tien_to_tham_so_he_thong_dung_bon_cap_va_get_du_lieu_chi_require_admin():
    duoi_tien_to = [r for r in fastapi_app.routes if (getattr(r, "path", None) or "").startswith(TIEN_TO_THAM_SO)]
    cap = sorted(
        (m, r.path) for r in duoi_tien_to for m in (sorted(getattr(r, "methods", None) or ()) or ["<khong-phuong-thuc>"])
    )
    assert cap == sorted(BON_CAP_THAM_SO), {
        "thua": sorted(set(cap) - set(BON_CAP_THAM_SO)),
        "thieu": sorted(set(BON_CAP_THAM_SO) - set(cap)),
        "cap": cap,
    }
    get_du_lieu = [r for r in duoi_tien_to if "GET" in r.methods and r.path != TIEN_TO_THAM_SO + "/menu-access"]
    lech = {r.path: sorted(map(_ten, _cong_cua(r))) for r in get_du_lieu if _cong_cua(r) != {deps.require_admin}}
    assert len(get_du_lieu) == 2 and not lech, (len(get_du_lieu), lech)


# K-SC-5 (bản 2 V1) — giới hạn trên của đường đọc LỊCH SỬ giá trị tham số: PATCH ghi ``changes.value_set`` THẬT vào nhật ký hoạt
# động và ``GET /api/admin/activity-logs`` (``CasbinAuth``) trả nguyên ``changes``. Mẫu của năm vai hệ thống KHÔNG phải Admin
# (``SYSTEM_ROLES``) không được cho GET route này — ai thêm quyền nhật ký vào mẫu một vai thường (V-SC-10) thì giới hạn trên thành
# lộ thật và ca này đỏ. Hỏi bằng ĐÚNG hàm khớp của bộ thực thi (``deps.casbin_allows``) trên bộ dòng dựng từ MẪU + kế thừa vai
# (``_enforcer_co_production``, khuôn ca ĐO ở trên). KHÔNG bắt Admin gán mẫu kiểm toán / gói "Xem Báo cáo" lúc chạy — NỢ N4.
def test_k_sc_5_mau_nam_vai_khong_phai_admin_khong_cho_doc_nhat_ky_hoat_dong():
    from app.routers.admin import get_activity_logs

    r = deps.find_catalog_route(fastapi_app, get_activity_logs)
    assert r is not None and r.methods == {"GET"}, "phép đo không hợp lệ: không thấy đúng một route GET nhật ký hoạt động"
    enf, _ = _enforcer_co_production()
    # Neo: đường route THẬT trùng đối tượng mà mẫu kiểm toán cấp — không thì "không cho" xanh rỗng vì hỏi sai đường.
    for d in apply_template("auditor", "role:_kiem_toan_do"):
        enf.add_policy(d["subject"], d["object"], d["action"], d["eft"])
    assert deps.casbin_allows(enf, SimpleNamespace(role="_kiem_toan_do"), r.path, "GET"), (
        "phép đo không hợp lệ: mẫu kiểm toán không cho %s" % r.path)
    assert deps.casbin_allows(enf, SimpleNamespace(role="admin"), r.path, "GET"), "đối chứng: Admin đọc được nhật ký"
    lot = sorted(v for v in SAU_VAI if v != "admin" and deps.casbin_allows(enf, SimpleNamespace(role=v), r.path, "GET"))
    assert lot == [], ("mẫu vai thường cho đọc nhật ký hoạt động (giá trị tham số hệ thống)", lot)


# ═══════════════ Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-1 = A, 10-12-2026; kế hoạch 10-12 §6.2, bản 2 11-12) ═══════════════
# K-NK-1 (I1) — khoá tĩnh theo TIỀN TỐ URL (bài học B4b), KHÔNG theo ``endpoint.__module__``: một route dưới tiền tố khai ở
# module KHÁC (vd ``…/audit-logs/export`` trong ``deleted_items.py`` — biến thể V-NK-3) lọt phép quét theo module. Neo ĐÚNG ba
# cặp (phương thức, đường) VIẾT TAY — route lạ / route trùng / phép quét hỏng đều đỏ; MỖI route (kể cả thống kê và lịch sử theo
# thực thể, hai route không nằm trong bản kê menu nên ca menu 6a không thấy) có tập cổng đúng bằng ``{require_admin}``. Route
# chỉ còn ``get_current_active_user`` (thuộc ``NAV_NON_GATES``) cho tập cổng RỖNG ⇒ đỏ đúng lý do (V-NK-4).
TIEN_TO_NHAT_KY = "/api/admin/audit-logs"
BA_CAP_NHAT_KY = (
    ("GET", TIEN_TO_NHAT_KY),
    ("GET", TIEN_TO_NHAT_KY + "/entity/{entity_type}/{entity_id}"),
    ("GET", TIEN_TO_NHAT_KY + "/summary"),
)


def test_k_nk_1_route_duoi_tien_to_nhat_ky_dung_ba_cap_va_chi_require_admin():
    duoi_tien_to = [r for r in fastapi_app.routes if (getattr(r, "path", None) or "").startswith(TIEN_TO_NHAT_KY)]
    cap = sorted(
        (m, r.path) for r in duoi_tien_to for m in (sorted(getattr(r, "methods", None) or ()) or ["<khong-phuong-thuc>"])
    )
    assert cap == sorted(BA_CAP_NHAT_KY), {
        "thua": sorted(set(cap) - set(BA_CAP_NHAT_KY)),
        "thieu": sorted(set(BA_CAP_NHAT_KY) - set(cap)),
        "cap": cap,
    }
    lech = {r.path: sorted(map(_ten, _cong_cua(r))) for r in duoi_tien_to if _cong_cua(r) != {deps.require_admin}}
    assert len(duoi_tien_to) == 3 and not lech, (len(duoi_tien_to), lech)


# B20 — khoá tĩnh PA4: mọi đối tượng Casbin ``quota-tables/…`` trong mẫu + migration là DẠNG MẪU (không gắn năm cụ thể).
# MỘT nguồn vị từ (Codex L1b lượt 2, NỢ §7): "gắn năm cụ thể" là ĐÚNG hàm của phép dò lúc chạy
# ``deps._is_year_specific_quota_object`` — bản trước tự viết ``startswith("{academic_year}")`` nên lọt ``{academic_year}6``
# (keyMatch4 coi đối tượng là biểu thức chính quy ⇒ khớp đúng một năm) trong khi phép dò đếm nó. B20b khoá việc dùng chung.
_DOI_TUONG_QUOTA = re.compile(r"quota-tables/([^\"'\s,)]*)")


def test_b20_dong_casbin_quota_tables_trong_mau_va_migration_deu_la_dang_mau():
    goc_be = Path(__file__).resolve().parents[2]
    tep = [goc_be / "app" / "casbin_config" / "policy_templates.py"] + sorted((goc_be / "alembic" / "versions").glob("*.py"))
    thay, sai = 0, []
    for p in tep:
        for so, dong in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            for m in _DOI_TUONG_QUOTA.finditer(dong):
                thay += 1
                if deps._is_year_specific_quota_object("/" + m.group(0)):
                    sai.append("%s:%d %s" % (p.name, so, m.group(0)))
    assert thay >= 2, "phép quét hỏng: chỉ thấy %d đối tượng quota-tables" % thay  # mẫu + migration gd2cs20261122
    assert not sai, "dòng Casbin bảng chỉ tiêu theo NĂM CỤ THỂ (phải là {academic_year}): %s" % sai


def test_b20b_khoa_tinh_dung_chung_vi_tu_cua_phep_do_luc_chay(monkeypatch):
    """B20 hỏi ĐÚNG ``deps._is_year_specific_quota_object`` cho từng đối tượng nó quét (một nguồn với phép dò lúc chạy).

    Thay vị từ bằng bản giả "mọi thứ đều gắn năm" ⇒ B20 phải ĐỎ và bản giả phải được gọi. B20 tự viết lại phép so riêng
    (vd quay về ``startswith``) thì không hỏi bản giả ⇒ B20 vẫn xanh ⇒ ca này đỏ.
    """
    da_hoi = []

    def _gia(doi_tuong):
        da_hoi.append(doi_tuong)
        return True

    monkeypatch.setattr(deps, "_is_year_specific_quota_object", _gia)
    with pytest.raises(AssertionError, match="NĂM CỤ THỂ"):
        test_b20_dong_casbin_quota_tables_trong_mau_va_migration_deu_la_dang_mau()
    assert len(da_hoi) >= 2, da_hoi
    assert all(d.startswith("/quota-tables/") for d in da_hoi), da_hoi


# B28c — phép dò dòng Casbin gắn năm cụ thể là FAIL-CLOSED (Codex L1b lượt 1 K1): keyMatch4 coi đối tượng là biểu thức chính
# quy, nên năm viết bằng lớp ký tự / lượng từ cũng cấp quyền ở một năm cụ thể. Mọi đoạn năm không phải ``{tên}`` / ``*`` ⇒ đếm.
_DT_BCT = "/api/admission-config/quota-tables/"


@pytest.mark.parametrize(
    "doi_tuong, dem",
    [
        pytest.param(_DT_BCT + "2026", 1, id="so-tran"),
        pytest.param(_DT_BCT + "02026", 1, id="so-0-dau"),
        pytest.param(_DT_BCT + "202[0-9]", 1, id="lop-ky-tu"),
        pytest.param(_DT_BCT + "[0-9]+", 1, id="lop-ky-tu-lap"),
        pytest.param(_DT_BCT + r"\d{4}", 1, id="luong-tu-ngoac-nhon"),
        pytest.param(_DT_BCT + "20*", 1, id="sao-trong-doan-nam"),
        pytest.param(_DT_BCT + "(2026|2027)", 1, id="nhanh-hoac"),
        pytest.param(_DT_BCT + "{academic_year}6", 1, id="tham-so-ghep-chu-so"),
        pytest.param(_DT_BCT + "2026/rows", 1, id="nam-giua-duong"),
        pytest.param(_DT_BCT + "{academic_year}", 0, id="neo-mau-chung"),
        pytest.param(_DT_BCT + "*", 0, id="neo-sao-ca-doan"),
        pytest.param("/api/admission-config/quota-table-access", 0, id="neo-khong-phai-bang-chi-tieu"),
    ],
)
def test_b28c_phep_do_dong_gan_nam_dem_ca_dang_bieu_thuc(doi_tuong, dem, monkeypatch):
    monkeypatch.setattr(deps, "_REPORTED_YEAR_SPECIFIC_COUNTS", set())
    enforcer = SimpleNamespace(get_policy=lambda: [["role:officer", doi_tuong, "GET"]])
    assert deps.report_year_specific_quota_policies(enforcer) == dem


@pytest.mark.parametrize("doi_tuong", [_DT_BCT + "202[0-9]", _DT_BCT + "[0-9]+", _DT_BCT + "2026"])
def test_b28c_dang_bieu_thuc_dem_duoc_that_su_cap_quyen_o_nam_cu_the(doi_tuong):
    """Neo của ca trên: các dạng ấy KHÔNG phải giả định — keyMatch4 thật cho chúng khớp đường năm 2026."""
    assert casbin.util.key_match4(_DT_BCT + "2026", doi_tuong)


# B29 — biên năm MỘT nguồn: hằng = ``ge`` / ``le`` của tham số đường trên route thật.
def test_b29_bien_nam_bang_metadata_route_that():
    r = deps.find_catalog_route(fastapi_app, admission_review.get_quota_table)
    tham_so = [p for p in r.dependant.path_params if p.name == "academic_year"]
    assert len(tham_so) == 1
    ge = [m.ge for m in tham_so[0].field_info.metadata if getattr(m, "ge", None) is not None]
    le = [m.le for m in tham_so[0].field_info.metadata if getattr(m, "le", None) is not None]
    assert (ge, le) == ([ACADEMIC_YEAR_MIN], [ACADEMIC_YEAR_MAX]), (ge, le)


# B30 — G1: MỘT hàm kiểm nhận GỐC cây; chạy trên cây THẬT và các cây tổng hợp (Codex lượt 3 SỬA 2 + lượt 4 K2).
DUONG_API_MENU = "/api/me/navigation"
DONG_COPY = "COPY --from=builder /app/nav-contract.json ./nav-contract.json"
_GAN_DUONG_MENU = re.compile(r"([A-Za-z_$][\w$]*)\s*[:=]\s*[\"'`]" + re.escape(DUONG_API_MENU) + r"[\"'`]")


def _la_tep_test(duong: str) -> bool:
    # Lượt L2: thư mục hỗ trợ test của giao diện `src/test/**` (máy chủ giả MSW — `src/test/mocks/handlers/navigation.ts`
    # khai URL API menu) không vào ảnh chạy, không phải "tệp gọi". CHỈ đúng gốc `src/test/`; thư mục tên `test` ở chỗ khác vẫn tính.
    if duong.startswith("src/test/"):
        return True
    return "__tests__" in duong or "/tests/" in duong or re.search(r"\.(test|spec)\.[jt]sx?$", duong) is not None


def _dau_tep_goi_menu(goc: Path) -> tuple:
    """``MENU_API_MARKERS`` đọc từ ``scripts/nav_contract_gate.py`` của CÂY bằng ``ast`` (không import)."""
    cay = ast.parse((goc / "scripts" / "nav_contract_gate.py").read_text(encoding="utf-8"))
    for n in cay.body:
        dich = [n.target] if isinstance(n, ast.AnnAssign) else getattr(n, "targets", [])
        if any(isinstance(t, ast.Name) and t.id == "MENU_API_MARKERS" for t in dich):
            return tuple(ast.literal_eval(n.value))
    raise AssertionError("scripts/nav_contract_gate.py không có MENU_API_MARKERS")


def _hang_hop_dong_backend(goc: Path) -> int:
    cay = ast.parse((goc / "Backend_FastAPI" / "app" / "core" / "navigation_contract.py").read_text(encoding="utf-8"))
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(cay)), "navigation_contract.py có import"
    gan = [
        n for n in cay.body
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NAV_CONTRACT_VERSION" for t in n.targets)
    ]
    assert len(gan) == 1 and isinstance(gan[0].value, ast.Constant) and type(gan[0].value.value) is int, "hằng hợp đồng sai dạng"
    return gan[0].value.value


def _tep_goi_api_menu(fe: Path) -> set:
    """``T`` — tệp ``src/**`` (trừ test) GỌI API menu: chứa chuỗi đường, HOẶC dùng một định danh được gán bằng chuỗi ấy ở
    bất kỳ đâu (đổi tên hằng / giữ import vẫn bị thấy — Codex lượt 4 K2). Tệp CHỈ định nghĩa (bỏ phép gán đi thì không còn
    gì nói tới menu) không phải tệp gọi."""
    nguon = {}
    for p in sorted((fe / "src").rglob("*")):
        rel = p.relative_to(fe).as_posix()
        if p.is_file() and p.suffix in (".ts", ".tsx", ".js", ".jsx") and not _la_tep_test(rel):
            nguon[rel] = p.read_text(encoding="utf-8", errors="replace")
    ten = {m.group(1) for than in nguon.values() for m in _GAN_DUONG_MENU.finditer(than)}
    goi = set()
    for rel, than in nguon.items():
        con_lai = _GAN_DUONG_MENU.sub("", than)
        if DUONG_API_MENU in con_lai or any(re.search(r"(?<![\w$])%s(?![\w$])" % re.escape(t), con_lai) for t in ten):
            goi.add(rel)
    return goi


TEP_NAV_CONTRACT_TS = "src/lib/navigation/nav-contract.ts"
_IMPORT_HOP_DONG = re.compile(r"^import\s+([A-Za-z_$][\w$]*)\s+from\s+[\"']\.\./\.\./\.\./nav-contract\.json[\"']\s*;?\s*$", re.M)


def _kiem_nav_contract_ts(fe: Path, cay_goi_menu: bool) -> list:
    """G1 vế (ii) (lượt L2): ``nav-contract.ts`` import ĐÚNG MỘT thứ — ``../../../nav-contract.json`` — và xuất
    ``REQUIRED_NAV_CONTRACT`` bằng đúng ``<tên>.required_nav_contract``; ngoài chú thích không có chữ số nào (không số viết tay,
    không ``|| 2``). Cây gọi API menu mà thiếu tệp ⇒ đỏ."""
    p = fe / TEP_NAV_CONTRACT_TS
    if not p.is_file():
        return ["(ii) cây gọi API menu mà thiếu %s" % TEP_NAV_CONTRACT_TS] if cay_goi_menu else []
    than = re.sub(r"/\*.*?\*/", "", p.read_text(encoding="utf-8"), flags=re.S)
    than = re.sub(r"(?m)//[^\n]*$", "", than)
    loi = []
    imports = re.findall(r"(?m)^\s*import\b.*$", than)
    khop = _IMPORT_HOP_DONG.findall(than)
    if len(imports) != 1 or len(khop) != 1:
        return ["(ii) %s phải import ĐÚNG MỘT câu: <tên> from '../../../nav-contract.json' (thấy %r)" % (TEP_NAV_CONTRACT_TS, imports)]
    xuat = re.compile(
        r"(?m)^export\s+const\s+REQUIRED_NAV_CONTRACT(?:\s*:\s*number)?\s*=\s*%s\.required_nav_contract\s*;?\s*$" % re.escape(khop[0])
    )
    if len(xuat.findall(than)) != 1:
        loi.append("(ii) REQUIRED_NAV_CONTRACT phải = %s.required_nav_contract (không biểu thức khác)" % khop[0])
    bo_chuoi = re.sub(r"\"[^\"\n]*\"|'[^'\n]*'|`[^`]*`", "", than)
    if re.search(r"\d", bo_chuoi):
        loi.append("(ii) %s có chữ số ngoài chú thích — số viết tay" % TEP_NAV_CONTRACT_TS)
    return loi


TEP_MENU_REL = "src/lib/config/navigation.ts"
_DONG_ROLES = re.compile(r"(?m)^\s*roles\s*:")


def _navigation_con_roles(fe: Path) -> bool:
    """``navigation.ts`` của cây còn dòng khai ``roles:`` (đầu dòng, không tính chú thích) không. Thiếu tệp ⇒ coi như KHÔNG còn
    (fail-closed: luật (vi) "đòi ≥ 3" được áp). L3b: ngoại lệ (2, 3) đã gỡ — hàm chỉ còn phục vụ luật (vi)."""
    p = fe / TEP_MENU_REL
    if not p.is_file():
        return False
    return _DONG_ROLES.search(p.read_text(encoding="utf-8")) is not None


def _kiem_g1(goc: Path) -> list:
    """Luật G1 trên cây ``goc`` (gốc kho) ⇒ danh sách vi phạm (rỗng = đạt)."""
    loi, fe = [], goc / "frontend"
    # (i) tệp hợp đồng giao diện
    try:
        du_lieu = json.loads((fe / "nav-contract.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ["(i) nav-contract.json không đọc được: %s" % type(exc).__name__]
    if not isinstance(du_lieu, dict) or set(du_lieu) != {"required_nav_contract"}:
        return ["(i) nav-contract.json phải có đúng một khoá required_nav_contract"]
    doi = du_lieu["required_nav_contract"]
    if type(doi) is not int or doi < 0:
        return ["(i) required_nav_contract phải là số nguyên ≥ 0"]
    # (iii) Dockerfile chép tệp vào stage runner; .dockerignore không loại
    dong = (fe / "Dockerfile").read_text(encoding="utf-8").splitlines()
    runner = [i for i, d in enumerate(dong) if re.match(r"\s*FROM\s+\S+\s+AS\s+runner\s*$", d, re.I)]
    copy = [i for i, d in enumerate(dong) if d.strip() == DONG_COPY]
    if len(runner) != 1 or len(copy) != 1 or copy[0] < runner[0]:
        loi.append("(iii) Dockerfile thiếu dòng %r SAU 'FROM … AS runner'" % DONG_COPY)
    di = fe / ".dockerignore"
    for mau in (di.read_text(encoding="utf-8").splitlines() if di.is_file() else []):
        mau = mau.strip()
        if mau and not mau.startswith(("#", "!")) and fnmatch.fnmatch("nav-contract.json", mau.lstrip("/")):
            loi.append("(iii) .dockerignore loại nav-contract.json (mẫu %r)" % mau)
    # (v) hằng backend; (iv) T và số đòi
    hang = _hang_hop_dong_backend(goc)
    dau = _dau_tep_goi_menu(goc)
    if "src/lib/api/navigation.ts" not in dau:
        loi.append("(iv) MENU_API_MARKERS mất dấu đầu src/lib/api/navigation.ts (danh sách CHỈ THÊM)")
    t = _tep_goi_api_menu(fe)
    # (ii) lượt L2: số giao diện đòi đọc từ nav-contract.json, KHÔNG viết tay số thứ hai
    loi.extend(_kiem_nav_contract_ts(fe, bool(t)))
    if t - set(dau):
        loi.append("(iv) tệp gọi API menu NGOÀI MENU_API_MARKERS: %s" % sorted(t - set(dau)))
    # Lượt L3a từng cho ngoại lệ ĐÚNG MỘT cặp (đòi 2, hằng 3) chừng nào navigation.ts còn dòng ``roles:``. L3b (kế hoạch bản 2
    # §4.2 C4, nợ bàn giao L3a §8): giao diện hết lọc theo vai và đòi 3 ⇒ GỠ ngoại lệ — cây gọi API menu phải đòi ĐÚNG hằng.
    con_roles = _navigation_con_roles(fe)
    if t and doi != hang:
        loi.append("(iv) giao diện gọi API menu (%s) nhưng đòi %d ≠ hằng backend %d" % (sorted(t), doi, hang))
    if t and not con_roles and doi < 3:
        loi.append("(vi) navigation.ts không còn dòng roles: (menu chỉ theo máy chủ) nhưng giao diện đòi %d < 3" % doi)
    if not t and doi != 0:
        loi.append("(iv) giao diện KHÔNG gọi API menu nhưng đòi %d (phải 0)" % doi)
    return loi


def test_b30_g1_cay_that_dat():
    assert _kiem_g1(GOC_KHO) == []


def _cay_tong_hop(tmp_path: Path, doi, tep: dict, hang: int = 2) -> Path:
    goc = tmp_path / "kho"
    (goc / "scripts").mkdir(parents=True)
    shutil.copy(GOC_KHO / "scripts" / "nav_contract_gate.py", goc / "scripts" / "nav_contract_gate.py")
    core = goc / "Backend_FastAPI" / "app" / "core"
    core.mkdir(parents=True)
    (core / "navigation_contract.py").write_text("NAV_CONTRACT_VERSION = %d\n" % hang, encoding="utf-8")
    fe = goc / "frontend"
    (fe / "src" / "app").mkdir(parents=True)
    (fe / "src" / "app" / "page.tsx").write_text("export default function P() { return null }\n", encoding="utf-8")
    (fe / "Dockerfile").write_text("FROM node:20-alpine AS builder\nFROM node:20-alpine AS runner\n%s\n" % DONG_COPY, encoding="utf-8")
    (fe / ".dockerignore").write_text("node_modules\n*.md\n", encoding="utf-8")
    (fe / "nav-contract.json").write_text(json.dumps({"required_nav_contract": doi}), encoding="utf-8")
    # Vế (ii): mặc định chép nav-contract.ts THẬT của kho (ca muốn khác thì ghi đè qua ``tep``; ``None`` = xoá tệp).
    # Mặc định chép CẢ navigation.ts THẬT (L3b: KHÔNG còn dòng ``roles:``; tệp thật không chứa đường API menu nên không thành
    # "tệp gọi"); ca cần "còn roles" ghi đè bằng ``_MENU_CON_ROLES``; ``None`` = xoá tệp.
    tep = {
        TEP_NAV_CONTRACT_TS: (GOC_KHO / "frontend" / TEP_NAV_CONTRACT_TS).read_text(encoding="utf-8"),
        TEP_MENU_REL: TEP_MENU.read_text(encoding="utf-8"),
        **tep,
    }
    for rel, than in tep.items():
        if than is None:
            continue
        (fe / rel).parent.mkdir(parents=True, exist_ok=True)
        (fe / rel).write_text(than, encoding="utf-8")
    return goc


_GOI_THANG = {"src/lib/api/navigation.ts": "export const get = () => api.get('/api/me/navigation')\n"}
_DOI_TEN_HANG = {
    "src/lib/api/endpoints.ts": "export const ENDPOINTS = {\n  MENU_DONG_BO: '/api/me/navigation',\n}\n",
    "src/lib/api/navigation.ts": "import { ENDPOINTS } from './endpoints'\nexport const get = () => api.get(ENDPOINTS.MENU_DONG_BO)\n",
}


# L3b (kế hoạch bản 2 §4.2 C4, Codex V2-3): cây tổng hợp chép navigation.ts THẬT — sau L3b KHÔNG còn ``roles:`` ⇒ luật (vi)
# đòi ≥ 3. Bảng B30 chuyển nền từ cặp (đòi 2, hằng 2) sang (3, 3): ba ô mong ĐẠT (bằng hằng / K2 đổi tên hằng / src/test)
# và các ô ĐỎ vì MỘT luật khác (tệp ngoài dấu, vế (ii)) — để mỗi ô đỏ vẫn chỉ vi phạm MỘT bất biến, không thêm (vi).
# Ngoại lệ có lý do: ``T-co-doi-0`` / ``T-co-doi-1`` / ``K2-doi-ten-hang-doi-0`` (đòi < 3 khi cây gọi menu) vi phạm cả (iv)
# lẫn (vi) — không tránh được khi tệp menu không còn ``roles:``; ô K2 vẫn chỉ bắt việc NHÌN THẤY tệp gọi (thấy sót ⇒ cả hai
# luật đều im ⇒ đạt ⇒ ca đỏ).
_HANG_B30 = 3

_CA_B30 = [
        ("T-rong-doi-0", 0, {}, True),
        ("T-rong-doi-2", 2, {}, False),
        ("T-co-doi-3-bang-hang", 3, _GOI_THANG, True),
        ("T-co-doi-0", 0, _GOI_THANG, False),
        ("T-co-doi-1", 1, _GOI_THANG, False),
        ("T-co-tep-ngoai-dau", 3, {**_GOI_THANG, "src/components/MenuX.tsx": "fetch('/api/me/navigation')\n"}, False),
        # Codex lượt 4 K2: đổi tên hằng đường, giữ import — tệp gọi KHÔNG chứa chuỗi đường mà vẫn phải bị thấy.
        ("K2-doi-ten-hang-doi-0", 0, _DOI_TEN_HANG, False),
        ("K2-doi-ten-hang-doi-3", 3, _DOI_TEN_HANG, True),
        # Lượt L2 — vế (ii): nav-contract.ts đọc số từ nav-contract.json, không số viết tay (số viết tay BẰNG số tệp — tinh vi nhất).
        ("L2-ii-so-viet-tay", 3, {**_GOI_THANG, TEP_NAV_CONTRACT_TS: "export const REQUIRED_NAV_CONTRACT: number = 3\n"}, False),
        (
            "L2-ii-giu-import-them-du-phong-so",
            3,
            {
                **_GOI_THANG,
                TEP_NAV_CONTRACT_TS: 'import contract from "../../../nav-contract.json"\n\n'
                "export const REQUIRED_NAV_CONTRACT: number = contract.required_nav_contract ?? 3\n",
            },
            False,
        ),
        (
            "L2-ii-import-tep-khac",
            3,
            {
                **_GOI_THANG,
                TEP_NAV_CONTRACT_TS: 'import contract from "../../../nav-contract.local.json"\n\n'
                "export const REQUIRED_NAV_CONTRACT: number = contract.required_nav_contract\n",
            },
            False,
        ),
        ("L2-ii-thieu-tep-khi-cay-goi-menu", 3, {**_GOI_THANG, TEP_NAV_CONTRACT_TS: None}, False),
        ("L2-ii-thieu-tep-khi-cay-khong-goi", 0, {TEP_NAV_CONTRACT_TS: None}, True),
        # Lượt L2 — máy chủ giả MSW ở `src/test/**` khai URL menu: không phải tệp gọi; thư mục `test` ở chỗ khác vẫn tính.
        ("L2-src-test-khong-tinh", 3, {**_GOI_THANG, "src/test/mocks/handlers/menu.ts": "export const U = `${A}/api/me/navigation`\n"}, True),
        ("L2-thu-muc-test-khac-van-tinh", 3, {**_GOI_THANG, "src/components/test/MenuX.tsx": "fetch('/api/me/navigation')\n"}, False),
]


@pytest.mark.parametrize("ten,doi,tep,dat", _CA_B30, ids=[c[0] for c in _CA_B30])
def test_b30_g1_cay_tong_hop(tmp_path, ten, doi, tep, dat):
    goc = _cay_tong_hop(tmp_path, doi, tep, hang=_HANG_B30)
    # Tiền đề: nền B30 là tệp menu THẬT không còn ``roles:`` (sau L3b).
    assert not _navigation_con_roles(goc / "frontend"), ten
    loi = _kiem_g1(goc)
    assert (loi == []) is dat, (ten, loi)


# ═══════════════ K-L3b-5 — luật G1 sau L3b: GỠ ngoại lệ (đòi 2, hằng 3) (kế hoạch L3b bản 2 §7.2; thay K-L3a-5) ═══════════════
#: navigation.ts KHÔNG còn dòng ``roles:`` (dạng sau L3b) — chú thích có chữ ``roles:`` giữa dòng KHÔNG được tính.
_MENU_KHONG_ROLES = (
    "// Menu chỉ theo máy chủ (sau L3b) — chú thích nhắc roles: [] không phải dòng khai\n"
    "export const navigation = [\n  { title: \"Tổng quan\", items: [{ title: \"Hiệu suất\", href: \"/dashboard/officer\" }] },\n]\n"
)
#: navigation.ts TỔNG HỢP còn dòng ``roles:`` (dạng trước L3b) — tệp thật không còn ``roles:`` nên ô "còn roles" phải dựng tay.
_MENU_CON_ROLES = (
    "export const navigation = [\n"
    "  {\n"
    "    title: \"Tổng quan\",\n"
    "    items: [\n"
    "      {\n"
    "        label: \"Hiệu suất\",\n"
    "        href: \"/dashboard/officer\",\n"
    "        roles: [\"admin\", \"manager\", \"officer\"],\n"
    "      },\n"
    "    ],\n"
    "  },\n"
    "]\n"
)

_CA_L3B_5 = [
    # (tên, đòi, hằng, navigation.ts: _MENU_CON_ROLES / _MENU_KHONG_ROLES / "XOA" = xoá tệp, đạt?)
    # Ô then chốt (M-K5): ngoại lệ (2, 3) đã gỡ ⇒ còn ``roles:`` cũng ĐỎ (K-L3a-5 cũ mong ĐẠT).
    ("doi2-hang3-con-roles", 2, 3, _MENU_CON_ROLES, False),
    ("doi3-hang3-con-roles", 3, 3, _MENU_CON_ROLES, True),
    ("doi3-hang3-khong-roles", 3, 3, _MENU_KHONG_ROLES, True),
    ("doi2-hang3-khong-roles", 2, 3, _MENU_KHONG_ROLES, False),
    ("doi2-hang3-thieu-tep-menu", 2, 3, "XOA", False),
    # Luật (vi): không còn ``roles:`` ⇒ đòi ≥ 3 dù bằng hằng.
    ("doi2-hang2-khong-roles", 2, 2, _MENU_KHONG_ROLES, False),
    # Đối chứng của (vi): cùng cặp (2, 2) mà tệp CÒN ``roles:`` ⇒ đạt — luật (vi) đọc ĐÚNG trạng thái tệp menu.
    ("doi2-hang2-con-roles", 2, 2, _MENU_CON_ROLES, True),
    ("doi1-hang3-con-roles", 1, 3, _MENU_CON_ROLES, False),
    ("doi4-hang3-con-roles", 4, 3, _MENU_CON_ROLES, False),
    ("doi3-hang4-con-roles", 3, 4, _MENU_CON_ROLES, False),
    ("doi3-hang4-khong-roles", 3, 4, _MENU_KHONG_ROLES, False),
]


@pytest.mark.parametrize("ten,doi,hang,menu,dat", _CA_L3B_5, ids=[c[0] for c in _CA_L3B_5])
def test_k_l3b_5_luat_g1_go_ngoai_le_doi2_hang3(tmp_path, ten, doi, hang, menu, dat):
    tep = dict(_GOI_THANG)
    tep[TEP_MENU_REL] = None if menu == "XOA" else menu
    goc = _cay_tong_hop(tmp_path, doi, tep, hang=hang)
    # Tiền đề của từng ô (không thì ca xanh / đỏ vì dựng cây sai): cây GỌI API menu; trạng thái "còn roles" đúng như tên ô.
    assert _tep_goi_api_menu(goc / "frontend"), ten
    assert _navigation_con_roles(goc / "frontend") is (menu is _MENU_CON_ROLES), ten
    loi = _kiem_g1(goc)
    assert (loi == []) is dat, (ten, loi)


def test_k_l3b_neo_tep_menu_that_khong_con_roles_va_khong_goi_api_menu():
    """K-L3b-neo (thay neo K-L3a-5): sau L3b tệp menu THẬT KHÔNG còn dòng khai ``roles:`` / ``excludeRoles:`` /
    ``serverFlag:`` (giao diện hết lọc theo vai — phía giao diện khoá bằng R7, ``menu-mot-chuoi-loc.static.test.ts``) và KHÔNG
    tự thành "tệp gọi API menu". Thêm lại MỘT dòng ``roles:`` ⇒ đỏ ở đây; G1 trên cây thật KHÔNG bắt (cặp (3, 3) còn ``roles:``
    vẫn đạt — ô ``doi3-hang3-con-roles``)."""
    nguon = TEP_MENU.read_text(encoding="utf-8")
    assert re.search(r'(?m)^\s*href\s*:\s*"/', nguon), "neo: tệp menu thật có mục (không xanh rỗng)"
    assert not _navigation_con_roles(GOC_KHO / "frontend")
    assert re.search(r"(?m)^\s*(?:roles|excludeRoles|serverFlag)\s*:", nguon) is None
    assert DUONG_API_MENU not in nguon


# ═══════════════ K-L3a-6c — bản chụp menu từng vai + bảng cấm (thuần, không CSDL; 6d gỡ ở L3b C5) ═══════════════
# Bản chụp ``app/core/menu_chup_tung_vai.py`` + bảng cấm ``app/core/menu_bi_cam_theo_vai.py`` (kế hoạch L3 bản 5 G3 điểm 10;
# bản 6 T5). Ca HTTP so menu THẬT với bản chụp (6a / 6b / 6e): ``tests/api/test_menu_dong_bo_quyen_api.py``.
from app.core.menu_bi_cam_theo_vai import MENU_FORBIDDEN_BY_ROLE  # noqa: E402
from app.core.menu_chup_tung_vai import MANAGER_NO_UNIT_KEY, MENU_SNAPSHOT_BY_ROLE  # noqa: E402

#: Số ô của bảng cấm (biên bản đọc quyền 03-12: Quản lý 7 · CTV 4 · user 3 · Kế toán 2; gói "Nhật ký thao tác chỉ Quản trị viên"
#: 11-12: Quản lý +1 "Nhật ký thao tác" ⇒ 8). L3b: bản TS và ca 6d đã xoá — neo đếm ô chuyển vào ca 6c "bản chụp ∩ bảng cấm = ∅"
#: (không thì ca ấy xanh rỗng khi bảng bị làm rỗng).
SO_O_BANG_CAM = 17


def _vai_goc_cua_dong(khoa: str) -> str:
    """Dòng ``manager_no_unit`` là MỘT người Quản lý ⇒ đối chiếu với bảng cấm của Quản lý."""
    return "manager" if khoa == MANAGER_NO_UNIT_KEY else khoa


def test_k_l3a_6c_khoa_ban_chup_dung_sau_vai_va_dong_quan_ly_chua_gan_don_vi():
    assert set(MENU_SNAPSHOT_BY_ROLE) == set(SAU_VAI) | {MANAGER_NO_UNIT_KEY}, sorted(MENU_SNAPSHOT_BY_ROLE)


def test_k_l3a_6c_moi_href_cua_ban_chup_va_bang_cam_co_trong_ban_ke():
    la = []
    for khoa, dong in MENU_SNAPSHOT_BY_ROLE.items():
        la += ["chụp %s: %s" % (khoa, h) for h in dong if h not in NAV_CATALOG]
    for vai, muc in MENU_FORBIDDEN_BY_ROLE.items():
        la += ["cấm %s: %s" % (vai, h) for _, h in muc if h not in NAV_CATALOG]
    assert la == [], la


def test_k_l3a_6c_ban_chup_giao_bang_cam_rong_voi_moi_vai():
    # Neo (từ 6d cũ, L3b): bảng cấm đủ 17 ô — bảng rỗng thì phép giao dưới đây xanh rỗng.
    assert sum(len(v) for v in MENU_FORBIDDEN_BY_ROLE.values()) == SO_O_BANG_CAM
    giao = {}
    for khoa, dong in MENU_SNAPSHOT_BY_ROLE.items():
        cam = {h for _, h in MENU_FORBIDDEN_BY_ROLE.get(_vai_goc_cua_dong(khoa), ())}
        chung = sorted(set(dong) & cam)
        if chung:
            giao[khoa] = chung
    assert giao == {}, "bản chụp chứa mục BỊ CẤM: %s" % giao


def test_k_l3a_6c_moi_dong_ban_chup_co_ly_do_mot_dong():
    hong = [(k, h) for k, d in MENU_SNAPSHOT_BY_ROLE.items() for h, ly_do in d.items()
            if not isinstance(ly_do, str) or not ly_do.strip() or "\n" in ly_do]
    assert hong == [], hong


# K-NK-4 (I4, gói "Nhật ký thao tác chỉ Quản trị viên") — bảng cấm của Quản lý giữ ĐÚNG ô (nhãn, ``href``) của mục. Neo đếm 17 của
# 6c không đủ: gỡ ô này rồi thêm một mục cấm khác vẫn đủ 17 ô và 6c vẫn xanh (biến thể V-NK-6b). Một dòng ``manager`` cho cả hai
# dòng bản chụp Quản lý (``manager_no_unit`` đối chiếu với bảng của Quản lý — ``_vai_goc_cua_dong``).
def test_k_nk_4_bang_cam_quan_ly_giu_muc_nhat_ky_thao_tac():
    assert ("Nhật ký thao tác", "/admin/audit-logs") in MENU_FORBIDDEN_BY_ROLE["manager"], MENU_FORBIDDEN_BY_ROLE["manager"]


def _bo_chu_thich_ts(nguon: str) -> str:
    """Bỏ chú thích ``/* … */`` và ``// …`` theo MỘT lượt quét trái → phải như bộ đọc TS (chuỗi ``"…"`` / ``'…'`` / `` `…` ``
    giữ nguyên): ``/api/ctv/*`` trong một chú thích ``//`` không được mở nhầm chú thích khối."""
    ra, i, n = [], 0, len(nguon)
    while i < n:
        c = nguon[i]
        if nguon.startswith("//", i):
            j = nguon.find("\n", i)
            i = n if j < 0 else j
        elif nguon.startswith("/*", i):
            j = nguon.find("*/", i + 2)
            assert j >= 0, "chú thích khối không đóng"
            ra.append(" ")
            i = j + 2
        elif c in "\"'`":
            j = i + 1
            while j < n and nguon[j] != c:
                j += 2 if nguon[j] == "\\" else 1
            assert j < n, "chuỗi không đóng"
            ra.append(nguon[i:j + 1])
            i = j + 1
        else:
            ra.append(c)
            i += 1
    return "".join(ra)


# ═══════════════ K-L3b-6e — bản chụp TS (dữ liệu test giao diện) BẰNG ĐÚNG bản chụp Python ═══════════════
# Kế hoạch L3b bản 2 §7.3: sau L3b giao diện không còn luật vai ⇒ test giao diện dùng bản chụp máy chủ theo vai
# (``frontend/src/test/menu-chup-may-chu.ts``) thay bảng cấm TS. Bản TS là bản sao THỨ HAI của dữ liệu máy chủ ⇒ khoá bằng nhau
# (CLAUDE.md §7): cùng dòng, cùng thứ tự dòng, cùng thứ tự ``href``. Thiếu tệp TS ⇒ ĐỎ (``read_text`` ném lỗi).
TEP_CHUP_TS = GOC_KHO / "frontend" / "src" / "test" / "menu-chup-may-chu.ts"
#: Số ``href`` của bản chụp (owner xác nhận 10-12: Admin 51 · Quản lý 22 · Quản lý chưa gán đơn vị 20 · Cán bộ 8 · Kế toán 10 ·
#: CTV 1 · user 1; owner Q-NK-2 duyệt 10-12, gói "Nhật ký thao tác chỉ Quản trị viên": Quản lý 22→21 · chưa gán đơn vị 20→19).
SO_HREF_CHUP = {"admin": 51, "manager": 21, MANAGER_NO_UNIT_KEY: 19, "officer": 8, "accountant": 10, "collaborator": 1, "user": 1}
_KHUON_DONG_CHUP = re.compile(r"([A-Za-z_]\w*)\s*:\s*\[")
_KHUON_PHAN_TU_CHUP = re.compile(r"\"([^\"\\]*)\"|(\S)")


def _doc_ban_chup_ts(nguon: str) -> dict:
    """Đọc ``MENU_CHUP_MAY_CHU`` của tệp TS thành ``{khoá dòng: (href, …)}``. Chỉ nhận dạng ``khoá: [ "href", … ]``; gặp cú pháp
    không hiểu ⇒ ``AssertionError`` (fail-closed: không bỏ dòng / ô nào lặng lẽ)."""
    sach = _bo_chu_thich_ts(nguon)
    dau = re.search(r"\bMENU_CHUP_MAY_CHU\b[^=]*=\s*\{", sach)
    assert dau, "không thấy khai báo MENU_CHUP_MAY_CHU"
    i, sau = dau.end(), 1
    j = i
    while sau:
        assert j < len(sach), "MENU_CHUP_MAY_CHU không đóng ngoặc"
        sau += {"{": 1, "}": -1}.get(sach[j], 0)
        j += 1
    than = sach[i:j - 1]
    bang, vi_tri = {}, 0
    for m in _KHUON_DONG_CHUP.finditer(than):
        assert than[vi_tri:m.start()].strip(" \t\r\n,") == "", "đoạn lạ trước dòng %s: %r" % (m.group(1), than[vi_tri:m.start()])
        k = than.index("]", m.end())
        o = []
        for t in _KHUON_PHAN_TU_CHUP.finditer(than[m.end():k]):
            if t.group(1) is not None:
                o.append(t.group(1))
            else:
                assert t.group(2) == ",", "ký tự lạ trong dòng %s: %r" % (m.group(1), t.group(2))
        assert m.group(1) not in bang, "dòng lặp: %s" % m.group(1)
        bang[m.group(1)] = tuple(o)
        vi_tri = k + 1
    assert than[vi_tri:].strip(" \t\r\n,") == "", "đoạn lạ cuối bản chụp: %r" % than[vi_tri:]
    return bang


def _ban_chup_python() -> dict:
    return {k: tuple(v) for k, v in MENU_SNAPSHOT_BY_ROLE.items()}


def test_k_l3b_6e_ban_chup_ts_bang_dung_ban_python_tung_dong_cung_thu_tu():
    ts = _doc_ban_chup_ts(TEP_CHUP_TS.read_text(encoding="utf-8"))
    py = _ban_chup_python()
    assert list(ts) == list(py), (list(ts), list(py))
    assert ts == py, {k: (ts.get(k), py.get(k)) for k in set(ts) | set(py) if ts.get(k) != py.get(k)}


def test_k_l3b_6e_neo_bo_doc_ts_dem_du_111_href():
    """Neo: bộ đọc TS thấy ĐỦ 7 dòng / 111 ``href`` (không thì phép so bằng có thể xanh vì đọc sót ở CẢ hai phía). Gói "Nhật ký
    thao tác chỉ Quản trị viên" (11-12): 113→111 (hai dòng Quản lý bớt ``/admin/audit-logs``); tên ca đổi theo số."""
    ts = _doc_ban_chup_ts(TEP_CHUP_TS.read_text(encoding="utf-8"))
    assert {k: len(v) for k, v in ts.items()} == SO_HREF_CHUP, ts
    assert sum(len(v) for v in ts.values()) == 111
    assert {k: len(v) for k, v in MENU_SNAPSHOT_BY_ROLE.items()} == SO_HREF_CHUP


@pytest.mark.parametrize(
    "ten,sua",
    [
        # Dòng đầu chứa cặp này là dòng ``manager`` (Admin có "/dashboard" đứng trước) — đổi thứ tự trong MỘT dòng.
        ("doi-thu-tu", lambda s: s.replace('"/dashboard/officer",\n    "/notifications",', '"/notifications",\n    "/dashboard/officer",', 1)),
        ("doi-mot-href", lambda s: s.replace('collaborator: ["/ctv"]', 'collaborator: ["/ctvx"]')),
        ("href-la", lambda s: s.replace('user: ["/notifications"]', 'user: ["/notifications", "/leads"]')),
        ("bot-dong", lambda s: s.replace('  collaborator: ["/ctv"],\n', "")),
    ],
)
def test_k_l3b_6e_bo_doc_ts_bat_duoc_lech(ten, sua):
    """Mỗi ô đổi MỘT chỗ của bản TS THẬT ⇒ phép so đỏ (hoặc bộ đọc từ chối) — bộ đọc không nuốt lệch."""
    goc = TEP_CHUP_TS.read_text(encoding="utf-8")
    moi = sua(goc)
    assert moi != goc, "phép sửa không khớp tệp thật: %s" % ten
    try:
        ts = _doc_ban_chup_ts(moi)
    except AssertionError:
        return
    assert ts != _ban_chup_python(), ten


# ═══════════════ K-L3a-8f — mọi CLI Python do deploy.sh / docker-entrypoint.sh gọi đều ở ``_S6_CLI`` ═══════════════
# Kế hoạch L3 bản 5 B5-5 + bản 6 T3: luật chặn traceback (``test_che_log_pii.py`` v6 / v7 + quét S6) chỉ áp cho tệp trong
# ``_S6_CLI`` ⇒ một CLI mới gọi lúc deploy mà quên thêm vào danh sách thì đầu ra lỗi (có thể mang dữ liệu) vào log Deploy
# của kho PUBLIC mà không ca nào đỏ. Quét theo LỆNH (nối dòng ``\``), cả HAI dạng gọi (``-m mo.dun`` và ``… tep.py``), cả
# HAI tệp. Tên module không xác định được (qua biến) ⇒ ĐỎ, không bỏ qua.
#
# PHẠM VI (L3b C6 — nợ Codex K5 của mã L3a: GHI phạm vi ở đây; phần ĐÓNG HẲN hoãn sang gói dọn deploy): bộ quét chỉ nhận lời gọi
# có chữ ``python`` / ``python3`` NẰM TRONG lệnh. Lời gọi qua BIẾN giữ đường trình thông dịch — khuôn
# ``_G2_PY=$(command -v python3 || command -v python)`` rồi ``"$_G2_PY" -I "$SCRIPT_DIR/nav_contract_gate.py" …`` (khối G2 của
# ``deploy.sh``), hay ``"$_py" -c '…'`` (hàm đọc JSON của ``deploy.sh``) — KHÔNG được thấy (khác vế "tên module qua biến" ở
# trên: ở đây chính trình thông dịch nằm trong biến). Hôm nay các lời gọi ấy chạy công cụ trên máy chủ, ngoài container
# (``scripts/nav_contract_gate.py``) hoặc mã nội tuyến ``-c``, KHÔNG phải CLI của ``Backend_FastAPI`` ⇒ chưa CLI nào lọt; một CLI
# backend MỚI gọi theo khuôn ấy SẼ lọt mà ca 8f vẫn xanh. Đóng hẳn = đổi bộ quét lệnh (theo phép gán ``X=$(command -v python…)``).
from tests.unit.test_che_log_pii import _S6_CLI  # noqa: E402

TEP_GOI_CLI = (GOC_KHO / "scripts" / "deploy.sh", GOC_KHO / "Backend_FastAPI" / "docker-entrypoint.sh")
#: CLI gọi lúc deploy nhưng CHƯA theo khuôn ``_S6_CLI`` (cửa ra ``thoat_cli_an_toan``) — miễn ĐÃ GHI, chờ owner (bàn giao L3a,
#: chỗ dừng): ``preflight_config`` tự bắt lỗi nạp cấu hình và in qua ``mo_ta_loi_an_toan`` (không traceback) nhưng không có
#: cửa ra chung ⇒ thêm vào ``_S6_CLI`` làm v6 đỏ. Đưa nó về khuôn chung = việc riêng ngoài L3a. Khi tệp vào ``_S6_CLI`` thì
#: PHẢI gỡ mục tương ứng ở đây: ``test_k_l3a_8f_mien_tru_khong_thua_khi_cli_chua_o_s6_cli`` đỏ cho tới khi gỡ.
#: Gỡ 09-12-2026 khi ghép gói dọn nhỏ: ``scripts/preflight_config.py`` đã theo khuôn ``thoat_cli_an_toan`` và vào ``_S6_CLI``.
MIEN_8F: dict = {}
_PYTHON_TRONG_LENH = re.compile(r"(?<![\w/$.-])python3?(?![\w.])")
_DUNG_DOC_DOI_SO = ("|", ";", "&", ")", "<", ">", "-c")


def _lenh_logic(van_ban: str) -> list:
    """Văn bản shell → các LỆNH LOGIC: nối dòng kết thúc bằng ``\\``; bỏ dòng chú thích đứng riêng."""
    ra, dem = [], ""
    for d in van_ban.split("\n"):
        s = d.rstrip()
        if not dem and s.lstrip().startswith("#"):
            continue
        if s.endswith("\\"):
            dem += s[:-1] + " "
            continue
        ra.append(dem + s)
        dem = ""
    if dem:
        ra.append(dem)
    return ra


def _cli_python_trong(van_ban: str) -> list:
    """Mỗi lời gọi Python trong văn bản ⇒ ``("mo-dun", tên)`` hoặc ``("duong", đường)``; tên chứa ``$`` / dấu nháy ⇒ giữ
    NGUYÊN để người gọi báo đỏ (không xác định được)."""
    ra = []
    for lenh in _lenh_logic(van_ban):
        for m in _PYTHON_TRONG_LENH.finditer(lenh):
            tu = lenh[m.end():].split()
            for i, t in enumerate(tu):
                if t.startswith(_DUNG_DOC_DOI_SO):
                    break
                if t == "-m":
                    ra.append(("mo-dun", tu[i + 1] if i + 1 < len(tu) else ""))
                    break
                if t.strip("\"'").endswith(".py"):
                    ra.append(("duong", t))
                    break
    return ra


def _duong_cua_cli(loai: str, gia_tri: str):
    """Hai dạng về MỘT dạng (đường tệp tương đối ``Backend_FastAPI/``, như ``_S6_CLI``); ``None`` = không xác định được."""
    if not gia_tri or any(c in gia_tri for c in "$\"'`{}*"):
        return None
    if loai == "mo-dun":
        return None if not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", gia_tri) else gia_tri.replace(".", "/") + ".py"
    return gia_tri


def _kiem_8f(van_ban_theo_tep: dict, s6, mien) -> list:
    loi, thay = [], set()
    for tep, van_ban in van_ban_theo_tep.items():
        for loai, gia_tri in _cli_python_trong(van_ban):
            duong = _duong_cua_cli(loai, gia_tri)
            if duong is None:
                loi.append("%s: lời gọi Python không xác định được tệp (%s %r)" % (tep, loai, gia_tri))
                continue
            thay.add(duong)
            if duong not in s6 and duong not in mien:
                loi.append("%s: %s gọi lúc deploy nhưng KHÔNG có trong _S6_CLI" % (tep, duong))
    loi += ["miễn trừ không còn được gọi (gỡ khỏi MIEN_8F): %s" % m for m in sorted(set(mien) - thay)]
    return loi


def _van_ban_that() -> dict:
    return {p.name: p.read_text(encoding="utf-8") for p in TEP_GOI_CLI}


def test_k_l3a_8f_moi_cli_python_goi_luc_deploy_deu_o_s6_cli():
    assert _kiem_8f(_van_ban_that(), set(_S6_CLI), MIEN_8F) == []


def test_k_l3a_8f_neo_quet_thay_du_cac_loi_goi_that():
    """Neo: phép quét THẤY đủ các lời gọi đang có (không thì ca trên xanh vì quét mù)."""
    thay = {(tep, _duong_cua_cli(*x)) for tep, v in _van_ban_that().items() for x in _cli_python_trong(v)}
    assert {
        ("deploy.sh", "app/scripts/kiem_hop_dong_menu.py"),
        ("deploy.sh", "app/scripts/canh_bao_menu_tung_vai.py"),
        ("deploy.sh", "scripts/preflight_config.py"),
        ("deploy.sh", "scripts/pre_deploy_check.py"),
        ("docker-entrypoint.sh", "app/scripts/sync_notification_rules.py"),
    } <= thay, sorted(thay)


_LENH_MAU_8F = 'docker compose run --rm --no-deps --entrypoint python backend -m app.scripts.canh_bao_menu_tung_vai </dev/null\n'


@pytest.mark.parametrize(
    "ten,van_ban,s6",
    [
        ("quen-s6", _LENH_MAU_8F, set(_S6_CLI) - {"app/scripts/canh_bao_menu_tung_vai.py"}),
        ("tach-hai-dong-quen-s6", _LENH_MAU_8F.replace(" -m ", " -m \\\n    "), set(_S6_CLI) - {"app/scripts/canh_bao_menu_tung_vai.py"}),
        ("mo-dun-qua-bien", _LENH_MAU_8F.replace("app.scripts.canh_bao_menu_tung_vai", '"$CONG_CU"'), set(_S6_CLI)),
        ("duong-quen-s6", "timeout 5 docker compose run --rm --no-deps --entrypoint python backend scripts/moi.py\n", set(_S6_CLI)),
    ],
)
def test_k_l3a_8f_ban_pha_tong_hop_deu_do(ten, van_ban, s6):
    """Bản 6 T3 — ba bản phá + dạng đường dẫn: mỗi ô một văn bản tổng hợp (không sửa tệp thật)."""
    loi = _kiem_8f({"tong-hop": van_ban}, s6, {})
    assert [x for x in loi if x.startswith("tong-hop:")], (ten, loi)


def test_k_l3a_8f_doi_chung_lenh_hop_le_khong_do():
    assert _kiem_8f({"tong-hop": _LENH_MAU_8F.replace(" -m ", " -m \\\n    ")}, set(_S6_CLI), {}) == []


# Miễn trừ THỪA (Codex rà L3a, K7 SỬA, 09-12): ``MIEN_8F`` chỉ dành cho CLI CHƯA theo khuôn ``_S6_CLI``. Khi tệp của một mục
# miễn trừ đã vào ``_S6_CLI`` (tức đã theo khuôn ``thoat_cli_an_toan``) mà mục vẫn còn, ``_kiem_8f`` im lặng — nó chỉ bắt miễn
# trừ KHÔNG CÒN ĐƯỢC GỌI — nên miễn trừ thừa che mất việc gỡ. Luật riêng, KHÔNG nằm trong ``_kiem_8f`` (để ca 8f cũ giữ nguyên
# sức bắt, đo được riêng ở bản phá).
def _mien_thua_da_o_s6(s6, mien) -> list:
    return ["miễn trừ thừa: %s đã ở _S6_CLI — gỡ khỏi MIEN_8F" % m for m in sorted(set(mien) & set(s6))]


def test_k_l3a_8f_mien_tru_khong_thua_khi_cli_chua_o_s6_cli():
    """Mọi mục ``MIEN_8F`` phải là CLI CHƯA ở ``_S6_CLI``. Đã đo (09-12): bản ghép main + gói dọn nhỏ còn giữ mục
    ``preflight_config`` ⇒ ca này ĐỎ; gỡ mục ⇒ xanh."""
    assert _mien_thua_da_o_s6(set(_S6_CLI), MIEN_8F) == []


@pytest.mark.parametrize(
    "da_o_s6,mong",
    [({"scripts/mien_a.py"}, ["scripts/mien_a.py"]), ({"scripts/mien_b.py"}, ["scripts/mien_b.py"]),
     ({"scripts/mien_a.py", "scripts/mien_b.py"}, ["scripts/mien_a.py", "scripts/mien_b.py"])],
    ids=["chi-muc-dau", "chi-muc-sau", "ca-hai"],
)
def test_k_l3a_8f_mien_tru_thua_ban_pha_tong_hop_do(da_o_s6, mong):
    """Hai mục miễn trừ giả: ``_S6_CLI`` giả chứa MỘT hay CẢ HAI ⇒ báo ĐÚNG các mục ấy (không chỉ mục đầu, không bỏ sót)."""
    mien = {"scripts/mien_a.py": "lý do a", "scripts/mien_b.py": "lý do b"}
    loi = _mien_thua_da_o_s6(set(_S6_CLI) | da_o_s6, mien)
    assert loi == ["miễn trừ thừa: %s đã ở _S6_CLI — gỡ khỏi MIEN_8F" % m for m in mong], loi


# ═══════════════ K-L3a-8g — công cụ cảnh báo KHÔNG tự dựng / nạp enforcer ═══════════════
TEP_CONG_CU_CANH_BAO = GOC_KHO / "Backend_FastAPI" / "app" / "scripts" / "canh_bao_menu_tung_vai.py"


def test_k_l3a_8g_cong_cu_canh_bao_khong_cham_api_casbin_doi_trang_thai():
    """Không ``load_policy`` / ``add_*`` / … — giữ số của ``test_casbin_lock_coverage`` (2 miễn, 20 chỗ chạm)."""
    from tests.unit.test_casbin_lock_coverage import quet_nguon

    assert quet_nguon(TEP_CONG_CU_CANH_BAO.read_text(encoding="utf-8")) == []


def test_k_l3a_8g_cong_cu_canh_bao_dung_lai_build_enforcer_cua_kiem_hop_dong_menu():
    cay = ast.parse(TEP_CONG_CU_CANH_BAO.read_text(encoding="utf-8"))
    nhap = {(n.module, a.name) for n in ast.walk(cay) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert ("app.scripts.kiem_hop_dong_menu", "_build_enforcer") in nhap, sorted(nhap)
    assert not [m for m, _ in nhap if m and m.split(".")[0] in ("casbin", "casbin_async_sqlalchemy_adapter")], sorted(nhap)
    assert not [n for n in ast.walk(cay) if isinstance(n, ast.Import) and any(a.name.split(".")[0] == "casbin" for a in n.names)]
    ham = {n.name: n for n in ast.walk(cay) if isinstance(n, ast.AsyncFunctionDef)}
    goi = [n for n in ast.walk(ham["kiem"]) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_build_enforcer"]
    assert len(goi) == 1, "kiem() phải dựng enforcer bằng _build_enforcer() của kiem_hop_dong_menu"


# ═══════════════ K-L3b-C7 — công cụ đo Thư ký CHỈ ĐỌC ``do_menu_thu_ky`` (owner Q2 = A; kế hoạch L3b bản 2 §6.4) ═══════════
# Ca thuần ở đây (Tier 5): bảng chân trị ``KET_LUAN`` (mỗi HÀNG một ô), lỗi giữa lượt đo, ghim ``_S6_CLI``. Ca CSDL thật (không
# ghi, tiến trình thật — dòng in đóng + mã thoát, chỉ đọc do CSDL ép): ``tests/api/test_menu_dong_bo_quyen_api.py`` (Tier 5n).
_HAI_VAI_CHO = {"manager": True, "officer": True}


# Đầu vào mỗi ô chọn sao cho GỠ hàng ấy thì một hàng SAU nó khớp ⇒ ô đỏ (không hàng nào gỡ được mà bảng vẫn xanh).
@pytest.mark.parametrize(
    "dau_vao,ket_luan,ma_thoat",
    [
        # Hàng 1 — mọi thứ khác ĐẠT, chỉ cờ lỗi bật (gỡ hàng 1 ⇒ ra DAT).
        (dict(failed=True, year_ok=True, casbin=_HAI_VAI_CHO, secretaries={"manager": 1, "officer": 1},
              menu={"manager": True, "officer": True}), "KHONG_KIEM_DUOC", 1),
        # Hàng 2 — năm hiện hành vắng / sai; các bước sau không đo.
        (dict(year_ok=False), "KHONG_DAT", 2),
        # Hàng 3 — Casbin chặn Cán bộ, ĐÚNG vai chưa có Thư ký (gỡ hàng 3 ⇒ hàng 5 khớp: DAT_CHUA_DAU_CUOI).
        (dict(year_ok=True, casbin={"manager": True, "officer": False}, secretaries={"manager": 1, "officer": 0},
              menu={"manager": True, "officer": None}), "KHONG_DAT", 2),
        # Hàng 4 — Thư ký Quản lý đang hiệu lực KHÔNG thấy mục, Cán bộ chưa có ai (gỡ hàng 4 ⇒ hàng 5 khớp).
        (dict(year_ok=True, casbin=_HAI_VAI_CHO, secretaries={"manager": 2, "officer": 0},
              menu={"manager": False, "officer": None}), "KHONG_DAT", 2),
        # Hàng 5 — chưa có Thư ký nào (production hôm nay) (gỡ hàng 5 ⇒ hàng 6 khớp: DAT).
        (dict(year_ok=True, casbin=_HAI_VAI_CHO, secretaries={"manager": 0, "officer": 0},
              menu={"manager": None, "officer": None}), "DAT_CHUA_DAU_CUOI", 3),
        # Hàng 6 — cả hai vai có Thư ký và đều thấy mục.
        (dict(year_ok=True, casbin=_HAI_VAI_CHO, secretaries={"manager": 1, "officer": 3},
              menu={"manager": True, "officer": True}), "DAT", 0),
        # Hàng 5 (dạng thứ hai) — MỘT vai có Thư ký và thấy mục, vai kia chưa có ai. Điều phối thêm sau bàn giao mã L3b §7.4:
        # biến thể đổi "ít nhất một vai chưa có người" (``any``) thành "mọi vai chưa có người" (``all``) chỉ bị hai ca CSDL thật
        # Tier 5n bắt; ô này đưa phép bắt ấy về bảng chân trị (gỡ hàng 5 hay đổi any → all ⇒ ra DAT ⇒ ô đỏ).
        (dict(year_ok=True, casbin=_HAI_VAI_CHO, secretaries={"manager": 0, "officer": 1},
              menu={"manager": None, "officer": True}), "DAT_CHUA_DAU_CUOI", 3),
    ],
    ids=["1-loi-bat-ky", "2-nam-hong", "3-casbin-chan-ca-khi-vai-chua-co-thu-ky", "4-menu-khong-o-thu-ky-dang-hieu-luc",
         "5-chua-co-thu-ky-nao", "6-dat", "7-mot-vai-co-thu-ky-vai-kia-chua"],
)
def test_k_l3b_c7_bang_chan_tri_ket_luan(dau_vao, ket_luan, ma_thoat):
    from app.scripts import do_menu_thu_ky as cong_cu

    kl = cong_cu.verdict(cong_cu.Measurement(**dau_vao))
    assert (kl, cong_cu.exit_code(kl)) == (ket_luan, ma_thoat)


class _PhienGiaC7:
    """Phiên giả — đếm ``rollback()``; công cụ không được đóng phiên do ca đưa vào."""

    def __init__(self):
        self.rollback_lan = 0

    async def rollback(self):
        self.rollback_lan += 1

    async def close(self):
        raise AssertionError("công cụ đóng phiên do ca đưa vào")


async def test_k_l3b_c7_loi_o_mot_ung_vien_thi_khong_kiem_duoc(monkeypatch, capsys):
    """Ứng viên 7 (Quản lý, thấy mục) và 8 (Cán bộ, thấy mục) đo xong, ứng viên 9 NÉM LỖI ⇒ ``KHONG_KIEM_DUOC``, mã thoát 1 —
    không bao giờ ``DAT`` (nuốt lỗi một ứng viên = đọc thiếu người thành đạt); không in số Thư ký / menu đo DỞ; ``rollback()``
    sau MỖI giao dịch (bước chỉ đọc + 3 ứng viên), kể cả giao dịch lỗi."""
    from app.scripts import do_menu_thu_ky as cong_cu

    async def _buoc_chi_doc(session, enforcer, m):
        m.year_ok = True
        m.casbin = dict(_HAI_VAI_CHO)
        return [7, 8, 9]

    async def _buoc_ung_vien(session, user_id, roles_needing_menu):
        if user_id == 9:
            raise RuntimeError("giả")
        return {7: ("manager", True), 8: ("officer", True)}[user_id]

    enforcer_gia = object()
    monkeypatch.setattr(cong_cu, "_read_only_step", _buoc_chi_doc)
    monkeypatch.setattr(cong_cu, "_secretary_step", _buoc_ung_vien)
    monkeypatch.setattr(cong_cu.fastapi_app.state, "enforcer", enforcer_gia, raising=False)
    phien = _PhienGiaC7()
    ket_luan = await cong_cu.kiem(session=phien, enforcer=enforcer_gia)
    ra = capsys.readouterr()
    assert ra.out.splitlines() == [
        "NAM=doc_duoc", "CASBIN_MANAGER=cho", "CASBIN_OFFICER=cho", "KET_LUAN=KHONG_KIEM_DUOC",
    ]
    # Codex rà mã L3b SỬA-1: lỗi bước đo để lại ĐÚNG MỘT dòng chẩn đoán ở stderr — loại lỗi, KHÔNG thông điệp ("giả").
    assert ra.err.splitlines() == ["LOI=RuntimeError"], ra.err
    assert (ket_luan, cong_cu.exit_code(ket_luan), phien.rollback_lan) == ("KHONG_KIEM_DUOC", 1, 4)


def test_k_l3b_c7_cong_cu_do_thu_ky_nam_trong_s6_cli():
    """Quét S6 (v5) BỎ QUA tệp ``/scripts/`` không có trong ``_S6_CLI``; v6 / v7 chỉ lặp trên ``_S6_CLI``; 8f chỉ xét CLI do
    deploy gọi (Codex L3b V5-1) ⇒ gỡ công cụ khỏi danh sách thì bộ cũ vẫn XANH — chỉ ca này đỏ. Đường lấy từ CHÍNH mô-đun."""
    from app.scripts import do_menu_thu_ky as cong_cu

    duong = Path(cong_cu.__file__).resolve().relative_to((GOC_KHO / "Backend_FastAPI").resolve()).as_posix()
    assert duong in _S6_CLI, (duong, _S6_CLI)
