# tests/unit/test_d4b1_khoa_tinh_redis_bao_mat.py
# -*- coding: utf-8 -*-
"""Gói D lượt D4b-1 — D4B-11: khoá TĨNH (AST, không Redis, không CSDL) cho định tuyến họ khoá bảo mật.

Vì sao tĩnh: định tuyến chỉ đúng khi MỌI lệnh chạm họ khoá bảo mật đi qua các hàm bọc của ``app/database.py`` (chúng chọn
client + cầu dao theo khoá). Một ``redis_client.set("session:…")`` viết thẳng ở tệp khác vẫn chạy ĐÚNG hôm nay (hai URL trùng)
và chỉ hỏng — lặng lẽ, ghi nhầm máy — khi lượt D4c tách Redis. Ca HTTP không thấy lỗi ấy trước D4c; khoá tĩnh thấy ngay.

* **11a (i)** tệp nào ngoài ``app/database.py`` dùng client Redis THÔ (``redis_client`` / ``get_redis``) phải nằm trong
  ``DUOC_DUNG_CLIENT_THO`` kèm lý do; và trong các tệp ấy, KHÔNG lời gọi client thô nào nhận khoá họ bảo mật viết thẳng.
* **11b (ii)** chuỗi / f-string MỞ ĐẦU bằng tiền tố họ bảo mật chỉ được có ở ``DUOC_VIET_HO_BAO_MAT`` (nơi dựng khoá rồi
  đưa vào hàm bọc định tuyến).
* **11c (iii)** MỌI lời gọi ``safe_redis_pipeline(`` có ``dich=``; và (D4B-3 phần tĩnh) với mỗi pipeline: đích khai báo =
  đích của MỌI khoá viết thẳng trong thân ``async with`` — liệt kê đủ trong ``PIPELINE_KY_VONG``.
* **11d** (R133-2) không nơi nào trong ``app/`` còn GHI họ ``pending_login_notif:`` — chỉ còn hằng chặn của công cụ quản trị.
* **11e** trong ``app/database.py``, ``redis_client`` / ``redis_breaker`` chỉ được chạm ở chỗ định tuyến + ping cache (mọi
  hàm bọc khác đi qua ``_route``).

Bảng họ khoá bảo mật ở đây là bảng ĐỘC LẬP (kế hoạch D4b §1.1 nhóm A, R133-2) — không lấy từ ``SECURITY_KEY_PREFIXES``.
"""
import ast
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]  # tests/unit/<tệp> → Backend_FastAPI/
APP = BACKEND / "app"

HO_BAO_MAT = (
    "session:",
    "blacklist:",
    "user_blacklist:",
    "reset_gen:",
    "mfa_used:",
    "totp_used:",
    "mfa_setup:",
    "mfa_attempts:",
    "refresh_fail:",
    "zalo_bot:link:",
)
KHOA_CHINH_XAC = ("zalo:access_token", "zalo:refresh_token")

#: (i) Tệp được dùng client Redis THÔ (không qua hàm bọc định tuyến) — chỉ cho họ khoá KHÔNG bảo mật.
DUOC_DUNG_CLIENT_THO = {
    "app/main.py": "đóng client lúc tắt (aclose), không lệnh khoá",
    "app/routers/admin/cache.py": "công cụ quản trị cache; lọc bằng is_admin_cache_protected_key (R110/R111/R113-a)",
    "app/routers/monitoring.py": "INFO + đếm hộp thư user_inbox: (cache)",
    "app/services/distribution_service.py": "con trỏ phân bổ lead (cache)",
    "app/services/notification_alert_service.py": "khoá cảnh báo thông báo (cache)",
    "app/services/notification_circuit_breaker.py": "cầu dao kênh thông báo (cache)",
    "app/services/notification_quota_service.py": "hạn mức gửi thông báo (cache)",
    "app/socket_manager.py": "heartbeat / tập worker / ACK / pubsub / rate limit socket (hạ tầng, C1–C2 ở lại Redis chung)",
}

#: (ii) Tệp được VIẾT khoá họ bảo mật (dựng khoá, đưa vào hàm bọc định tuyến của app/database.py).
DUOC_VIET_HO_BAO_MAT = {
    "app/database.py",
    "app/core/deps.py",
    "app/core/redis_keys.py",
    "app/routers/auth.py",
    "app/services/mfa_service.py",
    "app/services/session_service.py",
    "app/services/user_service.py",
    "app/services/zalo_bot_link_service.py",
    "app/socket_manager.py",
    "app/tasks/session_tasks.py",
}

#: (iii) Mọi pipeline của app/: (tệp, đích) → số lần. Thêm / đổi pipeline ⇒ sửa bảng này (buộc rà họ khoá).
PIPELINE_KY_VONG = {
    ("app/routers/auth.py", "SECURITY"): 2,
    ("app/services/user_service.py", "SECURITY"): 1,
    ("app/services/user_service.py", "CACHE"): 1,
    ("app/services/notification_dispatcher.py", "CACHE"): 1,
}


def _cac_tep_app():
    return sorted(p for p in APP.rglob("*.py") if "__pycache__" not in p.parts)


def _ten(p: Path) -> str:
    return p.relative_to(BACKEND).as_posix()


def _cay(p: Path):
    return ast.parse(p.read_text(encoding="utf-8"))


def _docstring_ids(cay) -> set:
    """id() của các Constant là docstring / chuỗi đứng một mình (không phải khoá)."""
    ra = set()
    for n in ast.walk(cay):
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
            ra.add(id(n.value))
    return ra


def _chuoi_dau(n):
    """Phần CHỮ đứng đầu của một chuỗi / f-string (None nếu không phải chuỗi hoặc f-string mở đầu bằng biểu thức)."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[0], ast.Constant) \
            and isinstance(n.values[0].value, str):
        return n.values[0].value
    return None


def _la_ho_bao_mat(chu) -> bool:
    return isinstance(chu, str) and (chu.startswith(HO_BAO_MAT) or chu in KHOA_CHINH_XAC)


def _ho_cua(chu):
    if not isinstance(chu, str):
        return None
    return "SECURITY" if _la_ho_bao_mat(chu) else "CACHE"


def _chuoi_ho_bao_mat_trong(cay) -> list:
    bo = _docstring_ids(cay)
    ra = []
    for n in ast.walk(cay):
        if id(n) in bo:
            continue
        if isinstance(n, (ast.Constant, ast.JoinedStr)) and _la_ho_bao_mat(_chuoi_dau(n)):
            ra.append(n)
    return ra


def _dung_client_tho(n) -> bool:
    if isinstance(n, ast.Name) and n.id in ("redis_client", "get_redis"):
        return True
    if isinstance(n, ast.Attribute) and n.attr in ("redis_client", "get_redis"):
        return True
    if isinstance(n, ast.ImportFrom) and any(a.name in ("redis_client", "get_redis") for a in n.names):
        return True
    return False


def _goi_client_tho(n) -> bool:
    """``<…>redis_client.<lệnh>(…)`` hoặc tên bí danh ``*redis_client``."""
    if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
        return False
    v = n.func.value
    return (isinstance(v, ast.Name) and v.id.endswith("redis_client")) or (
        isinstance(v, ast.Attribute) and v.attr == "redis_client"
    )


# =============================================================================
# 11a (i) — client thô
# =============================================================================


def test_d4b_11a_client_tho_chi_o_tep_duoc_phep():
    vi_pham = sorted(
        _ten(p) for p in _cac_tep_app()
        if _ten(p) != "app/database.py" and _ten(p) not in DUOC_DUNG_CLIENT_THO
        and any(_dung_client_tho(n) for n in ast.walk(_cay(p)))
    )
    assert vi_pham == [], "tệp dùng client Redis THÔ ngoài danh sách được phép (khoá bảo mật sẽ không được định tuyến): %r" % vi_pham


def test_d4b_11a_danh_sach_client_tho_khong_mo_coi():
    """Mỗi tệp trong danh sách còn tồn tại VÀ còn dùng client thô — danh sách không phình bằng mục chết."""
    mo_coi = sorted(
        t for t in DUOC_DUNG_CLIENT_THO
        if not (BACKEND / t).exists() or not any(_dung_client_tho(n) for n in ast.walk(_cay(BACKEND / t)))
    )
    assert mo_coi == [], mo_coi


def test_d4b_11a_loi_goi_client_tho_khong_nhan_khoa_ho_bao_mat():
    vi_pham = []
    for p in _cac_tep_app():
        if _ten(p) == "app/database.py":
            continue
        for n in ast.walk(_cay(p)):
            if _goi_client_tho(n) and n.args and _la_ho_bao_mat(_chuoi_dau(n.args[0])):
                vi_pham.append("%s:%d %s" % (_ten(p), n.lineno, n.func.attr))
    assert vi_pham == [], "client Redis THÔ nhận khoá họ bảo mật (đi vòng định tuyến): %r" % vi_pham


# =============================================================================
# 11b (ii) — chuỗi họ bảo mật chỉ ở tệp được phép
# =============================================================================


def test_d4b_11b_chuoi_ho_bao_mat_chi_o_tep_duoc_phep():
    vi_pham = []
    for p in _cac_tep_app():
        if _ten(p) in DUOC_VIET_HO_BAO_MAT:
            continue
        for n in _chuoi_ho_bao_mat_trong(_cay(p)):
            vi_pham.append("%s:%d %r" % (_ten(p), n.lineno, _chuoi_dau(n)[:40]))
    assert vi_pham == [], "chuỗi họ khoá bảo mật ngoài các tệp được phép: %r" % vi_pham


def test_d4b_11b_danh_sach_viet_ho_bao_mat_khong_mo_coi():
    mo_coi = sorted(
        t for t in DUOC_VIET_HO_BAO_MAT
        if not (BACKEND / t).exists() or not _chuoi_ho_bao_mat_trong(_cay(BACKEND / t))
    )
    assert mo_coi == [], mo_coi


# =============================================================================
# 11c (iii) — pipeline có dich= và đích khớp họ khoá
# =============================================================================


def _cac_pipeline():
    """[(tệp, dòng, đích | None, [đích của từng khoá viết thẳng trong thân])]."""
    ra = []
    for p in _cac_tep_app():
        cay = _cay(p)
        for n in ast.walk(cay):
            if not (isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", None)) == "safe_redis_pipeline"):
                continue
            dich = None
            for k in n.keywords:
                if k.arg == "dich" and isinstance(k.value, ast.Attribute):
                    dich = k.value.attr
            ra.append([_ten(p), n.lineno, dich, n])
    # Thân ``async with``: tìm lệnh ``<pipe>.<lệnh>(khoá, …)`` trong khối with chứa lời gọi.
    ket_qua = []
    for ten, dong, dich, goi in ra:
        cay = _cay(BACKEND / ten)
        ho = []
        for w in ast.walk(cay):
            if isinstance(w, (ast.AsyncWith, ast.With)) and any(item.context_expr is goi or (
                isinstance(item.context_expr, ast.Call) and item.context_expr.lineno == dong
                and getattr(item.context_expr.func, "id", getattr(item.context_expr.func, "attr", None)) == "safe_redis_pipeline"
            ) for item in w.items):
                bien = {item.optional_vars.id for item in w.items if isinstance(item.optional_vars, ast.Name)}
                for c in ast.walk(w):
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) \
                            and c.func.value.id in bien and c.func.attr not in ("execute", "reset") and c.args:
                        ho.append(_ho_cua(_chuoi_dau(c.args[0])))
        ket_qua.append((ten, dong, dich, ho))
    return ket_qua


def test_d4b_11c_moi_pipeline_co_dich():
    cac = _cac_pipeline()
    assert cac, "tiền đề: phải thấy ít nhất một safe_redis_pipeline("
    thieu = ["%s:%d" % (t, d) for t, d, dich, _ in cac if dich is None]
    assert thieu == [], "safe_redis_pipeline( thiếu dich=RedisTarget.<…>: %r" % thieu


def test_d4b_11c_danh_sach_pipeline_dung_bang():
    dem = {}
    for t, _, dich, _ in _cac_pipeline():
        if t == "app/database.py":
            continue
        dem[(t, dich)] = dem.get((t, dich), 0) + 1
    assert dem == PIPELINE_KY_VONG, "pipeline mới / đổi đích — rà họ khoá rồi sửa PIPELINE_KY_VONG: %r" % dem


def test_d4b_11c_dich_pipeline_khop_ho_khoa_viet_thang():
    lech = [
        "%s:%d dich=%s khoá họ %s" % (t, d, dich, h)
        for t, d, dich, ho in _cac_pipeline() for h in ho if h is not None and h != dich
    ]
    assert lech == [], "pipeline khai đích khác họ khoá trong thân: %r" % lech


# =============================================================================
# 11d — không ai ghi pending_login_notif: nữa (R133-2)
# =============================================================================


def test_d4b_11d_khong_noi_nao_ghi_pending_login_notif():
    """Chuỗi / f-string mở đầu ``pending_login_notif:`` chỉ còn ở ``app/database.py`` (hằng chặn của công cụ quản trị)."""
    vi_pham = []
    for p in _cac_tep_app():
        cay = _cay(p)
        bo = _docstring_ids(cay)
        for n in ast.walk(cay):
            chu = _chuoi_dau(n) if isinstance(n, (ast.Constant, ast.JoinedStr)) and id(n) not in bo else None
            if isinstance(chu, str) and chu.startswith("pending_login_notif"):
                vi_pham.append("%s:%d" % (_ten(p), n.lineno))
    assert [v for v in vi_pham if not v.startswith("app/database.py:")] == [], vi_pham
    assert vi_pham, "tiền đề: hằng chặn ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES phải còn trong app/database.py"


# =============================================================================
# 11e — trong app/database.py, mọi hàm bọc đi qua định tuyến
# =============================================================================

#: Hàm được chạm ``redis_client`` / ``redis_breaker`` trực tiếp trong ``app/database.py``.
DUOC_CHAM_CLIENT_CHUNG = {"get_redis", "_client_and_breaker", "safe_redis_ping"}


def test_d4b_11e_database_cham_client_chung_chi_o_cho_dinh_tuyen():
    cay = _cay(APP / "database.py")
    vi_pham = []
    for f in ast.walk(cay):
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) or f.name in DUOC_CHAM_CLIENT_CHUNG:
            continue
        for n in ast.walk(f):
            if isinstance(n, ast.Name) and n.id in ("redis_client", "redis_breaker", "security_redis_breaker") \
                    and f.name != "check_security_redis":
                vi_pham.append("%s:%d %s" % (f.name, n.lineno, n.id))
    assert vi_pham == [], "hàm bọc chạm client / cầu dao trực tiếp (đi vòng _route): %r" % vi_pham
