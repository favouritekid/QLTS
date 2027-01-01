# tests/unit/test_gd2b_lan_xet_hop_dong.py
"""GĐ2-B đợt 2 (L3a + L4) — phần hợp đồng API kiểm được KHÔNG cần CSDL (hợp đồng API GĐ2-B bản 4 ``b877fba1…``):

* HĐ1 — 9 route (method + đường dẫn) + E10 của S1 (phụ lục HĐ4 E10) có trên bảng route THẬT của ``app.main`` với đúng mã thành công
  (E1 201, E6 202, còn lại 200); tên trường request / phản hồi GHIM theo hợp đồng §2, §3 (bảng kỳ vọng gõ TAY — đổi tên một trường ⇒
  đỏ). Dưới cùng tiền tố còn ĐÚNG 3 route lựa chọn của GĐ2-C C2 (sổ ``ROUTE_LUA_CHON_C2``, cổng Thư ký) và các route S1: M1–M7 + route tìm (sổ
  ``ROUTE_THANH_VIEN_S1``) — route lạ ngoài ba sổ ⇒ đỏ.
* HĐ9 — MỌI route trong 9 có CẢ Casbin (``deps.check_permission``) LẪN lớp phụ trong cây dependency: ``deps.require_review_admin``,
  riêng E2, E3 (S1 nới cho Ban thư ký) là ``deps.require_review_viewer`` (bỏ lớp phụ khỏi một route ⇒ đỏ); giới hạn tần suất đúng thứ
  tự decorator (``__wrapped__``).
* HĐ10 — không trường / tham số nào kiểu "vượt" (``bypass*`` / ``override*``) ở thân request lẫn tham số truy vấn của 9 route.
* §1.4 — điểm sàn nhận số / chuỗi, ≤ 2 chữ số thập phân, 0–999,99; ``bool`` / mũ / dấu âm ⇒ lỗi.
* §3.1 / §4.2 — ``available_actions`` và cổng ghi E4 / E5 / E6 đi qua MỘT hàm (``session_actions``); AST: dịch vụ chạy kiểm và bộ nạp
  không còn so trạng thái riêng.
* §6.8 — thứ tự khoá của E4 / E5 (đọc năm → khoá năm CHIA SẺ → dòng lần xét; E1 ĐỘC QUYỀN — quyết định owner 23-11) và phép đọc
  sàn ở ``check_academic_info_move_allowed`` (AST — lớp thứ hai; hành vi + chế độ khoá đo bằng hai phiên ở
  ``tests/api/test_gd2b_lan_xet_hai_phien_api.py``).
"""
from __future__ import annotations

import ast
import inspect
import textwrap
from decimal import Decimal

import pytest
from fastapi.routing import APIRoute

pytestmark = pytest.mark.unit

P = "/api/admission-config/review-sessions"
#: Hợp đồng §0 — (method, đường dẫn, mã thành công). Gõ TAY.
CHIN_ROUTE = {
    ("POST", P): 201,
    ("GET", P): 200,
    ("GET", P + "/{session_id}"): 200,
    ("PUT", P + "/{session_id}/floors"): 200,
    ("POST", P + "/{session_id}/cancel"): 200,
    ("POST", P + "/{session_id}/runs"): 202,
    ("GET", P + "/{session_id}/runs"): 200,
    ("GET", P + "/{session_id}/runs/{run_id}"): 200,
    ("GET", P + "/{session_id}/runs/{run_id}/rows"): 200,
}
#: Phụ lục HĐ4 E10 (S1, 24-11) — route thứ mười, chỉ đọc. Gõ TAY. Ca riêng của E10: ``tests/api/test_gd2b_s1_hoc_vu_nhap_san_api.py``.
E10_ROUTE = {("GET", P + "/{session_id}/floor-candidates"): 200}
ROUTE_HOP_DONG = {**CHIN_ROUTE, **E10_ROUTE}
#: GĐ2-C C2 (gộp 23-11): 3 route lựa chọn của Ban thư ký nằm DƯỚI cùng tiền tố nhưng thuộc module RIÊNG
#: ``app.routers.admission_review_selection`` và đi qua cổng Thư ký (``deps.require_review_secretary``), KHÔNG qua lớp phụ chỉ-Admin
#: của 9 route — hợp đồng + cổng của chúng khoá ở ``tests/unit/test_gd2c_c2_ddl_lockin.py``. Gõ TAY: route mới dưới tiền tố mà không
#: thuộc sổ nào trong các sổ ở đây ⇒ HĐ1 đỏ. S2 thêm ba route: bỏ một câu trả lời, và hai route điều chỉnh của Admin.
ROUTE_LUA_CHON_C2 = frozenset(
    {
        ("GET", P + "/{session_id}/selections"),
        ("GET", P + "/{session_id}/selections/{profile_id}"),
        ("PUT", P + "/{session_id}/selections/{profile_id}"),
        ("POST", P + "/{session_id}/selections/{profile_id}/clear"),
        ("PUT", P + "/{session_id}/adjustments/{profile_id}"),
        ("POST", P + "/{session_id}/adjustments/{profile_id}/clear"),
    }
)


#: S1 "lần xét theo danh sách": M1–M7 ở module RIÊNG ``app.routers.admission_review_member`` — hợp đồng + cổng khoá ở
#: ``tests/unit/test_s1_hop_dong_api.py``. Gõ TAY.
ROUTE_THANH_VIEN_S1 = frozenset(
    {
        ("GET", P + "/{session_id}/members"),
        ("GET", P + "/{session_id}/members/export"),
        ("GET", P + "/{session_id}/members/{member_id}"),
        ("POST", P + "/{session_id}/members/search"),
        ("POST", P + "/{session_id}/members/preview"),
        ("POST", P + "/{session_id}/members"),
        ("POST", P + "/{session_id}/members/{member_id}/remove"),
        ("POST", P + "/{session_id}/members/{member_id}/removal-mark"),
        ("PUT", P + "/{session_id}/old-decision"),
    }
)
#: S2: bảng tổng của lần xét và số em trên Quyết định cũ ở module RIÊNG ``app.routers.admission_review_outcome`` — hợp đồng + cổng khoá ở
#: ``tests/unit/test_s2_hop_dong_api.py``. Gõ TAY.
ROUTE_S2 = frozenset(
    {
        ("GET", P + "/{session_id}/outcome"),
        ("GET", P + "/{session_id}/caps"),
        ("PUT", P + "/{session_id}/caps"),
    }
)
ROUTE_MODULE_KHAC = ROUTE_LUA_CHON_C2 | ROUTE_THANH_VIEN_S1 | ROUTE_S2
#: S1 — hai route đọc mở cho Ban thư ký (chỉ thấy lần xét theo danh sách). Gõ TAY.
ROUTE_NOI_BAN_THU_KY = frozenset({("GET", P), ("GET", P + "/{session_id}")})


def _route_duoi_tien_to():
    """MỌI route có đường bắt đầu bằng tiền tố lần xét (mọi module)."""
    from app.main import fastapi_app

    out = {}
    for r in fastapi_app.routes:
        if isinstance(r, APIRoute) and r.path.startswith(P):
            for m in r.methods:
                out[(m, r.path)] = r
    return out


def _route_lan_xet():
    """9 route lần xét của GĐ2-B + E10 — bỏ các route thuộc module khác (``ROUTE_MODULE_KHAC``)."""
    return {k: r for k, r in _route_duoi_tien_to().items() if k not in ROUTE_MODULE_KHAC}


def test_hd1_dung_9_route_cong_e10_dung_ma_thanh_cong():
    assert set(_route_duoi_tien_to()) == set(ROUTE_HOP_DONG) | ROUTE_MODULE_KHAC
    routes = _route_lan_xet()
    assert set(routes) == set(ROUTE_HOP_DONG)
    for k, ma in ROUTE_HOP_DONG.items():
        assert (routes[k].status_code or 200) == ma, k


def _goi_trong_cay(dependant) -> set:
    out = set()
    for dep in dependant.dependencies:
        out.add(dep.call)
        out |= _goi_trong_cay(dep)
    return out


def test_hd9_moi_route_co_casbin_va_lop_phu_chi_admin_va_gioi_han_tan_suat():
    from app.core import deps

    for k, r in _route_lan_xet().items():
        goi = _goi_trong_cay(r.dependant)
        assert deps.check_permission in goi, k
        cong = deps.require_review_viewer if k in ROUTE_NOI_BAN_THU_KY else deps.require_review_admin
        assert goi & {deps.require_review_viewer, deps.require_review_admin} == {cong}, k
        assert hasattr(r.endpoint, "__wrapped__"), k  # @router.* ĐỨNG TRÊN @limiter.limit (tests/security/test_ratelimit_order_guard.py)


def _truong(model) -> set:
    return set(model.model_fields)


def test_hd1_ghim_ten_truong_request_va_khoa_la_bi_cam():
    from app.schemas import admission_review as s

    ky_vong = {
        s.ReviewSessionCreateIn: {
            "academic_year", "admission_round_id",
            "scope_kind", "old_decision_number", "old_decision_date",  # S1 §3.1
        },
        s.ReviewFloorsPutIn: {"version", "floors"},
        s.ReviewFloorIn: {"offering_academic_info_id", "floor_score"},
        s.ReviewSessionCancelIn: {"version", "reason"},
        s.ReviewRunCreateIn: {"kind", "session_version"},
    }
    for model, ten in ky_vong.items():
        assert _truong(model) == ten, model.__name__
        assert model.model_config.get("extra") == "forbid", model.__name__


def test_hd1_ghim_ten_truong_phan_hoi():
    from app.schemas import admission_review as s

    # Phụ lục S3/S7 (24-11, loại "thêm trường phản hồi — không phá" HĐ4 §1.8): ``*_by_full_name`` (S3) và ``RowOut.unit_name`` (S7).
    # Hợp đồng API S1 §3 + bổ sung 1 (cùng loại "thêm trường"): dòng có chú thích "S1".
    ky_vong = {
        s.SessionOut: {
            "id", "academic_year", "admission_round", "seq_no", "status", "version", "created_by_user_id",
            "created_by_full_name", "created_at", "updated_at", "cancelled_by_user_id", "cancelled_by_full_name",
            "cancelled_at", "cancel_reason", "quota_table", "floors", "latest_run", "latest_done_run_id", "available_actions",
            "scope_kind", "old_decision", "member_count", "can_view_runs",  # S1
            "locked_by_user_id", "locked_by_full_name", "locked_at",  # S2
            "unlocked_by_user_id", "unlocked_by_full_name", "unlocked_at", "unlock_reason", "has_selections",  # S2
        },
        s.OldDecisionOut: {"number", "signed_on"},  # S1
        s.AdmissionRoundRefOut: {"id", "round_code", "round_name"},
        s.QuotaTableStateOut: {"status", "version", "quota_fingerprint"},
        s.FloorOut: {
            "offering_academic_info_id", "floor_score", "major_code", "major_name", "offering_type", "annual_admission_quota",
            "group_code", "is_deleted", "updated_by_user_id", "updated_by_full_name", "updated_at",
        },
        s.SessionListItemOut: {
            "id", "academic_year", "admission_round", "seq_no", "status", "version", "created_by_user_id",
            "created_by_full_name", "created_at", "floor_count", "latest_run",
            "scope_kind", "old_decision", "member_count",  # S1
        },
        s.RunSummaryOut: {
            "id", "kind", "status", "rule_version", "requested_by_user_id", "requested_by_full_name", "requested_at",
            "finished_at", "duration_ms", "tab_counts", "config_changed_since_run", "rule_outdated",
            "input_outdated", "scope_kind",  # S1
        },
        s.RunOut: {
            "id", "session_id", "kind", "status", "rule_version", "requested_by_user_id", "requested_by_full_name",
            "requested_at", "started_at", "finished_at", "duration_ms", "error_code", "inputs", "summary", "quota_view",
            "config_changed_since_run", "rule_outdated",
            "input_outdated", "scope_kind",  # S1
        },
        s.RunInputsOut: {
            "academic_year", "session_version", "floors", "quota_table", "fee_gate_mode", "snapshot_at",
            "scope_kind", "member_count", "member_set_sha256",  # S1 — VẮNG ở lượt toàn năm (``test_s1_hop_dong_api.py``)
            "session_caps", "session_caps_unmatched",  # S2 — số tối đa từng ngành theo Quyết định cũ; cũng VẮNG ở lượt toàn năm
        },
        s.RunSummaryCountsOut: {"rows_total", "pool_total", "tab_counts", "reason_counts", "flag_counts", "warnings"},
        s.QuotaViewOut: {"majors", "groups"},
        s.QuotaViewMajorOut: {
            "offering_academic_info_id", "offering_id", "major_code", "major_name", "offering_type", "group_id", "group_code",
            "annual_admission_quota", "floor_score", "used_publish", "used_approved", "used", "remaining", "state",
            "candidates", "auto", "needs_decision", "offering_inactive", "major_inactive",
        },
        s.QuotaViewGroupOut: {
            "group_id", "code", "name", "ceiling", "used_publish", "used_approved", "used", "auto_in_run",
            "remaining_after_auto", "would_exceed",
        },
        s.RowOut: {
            "profile_id", "full_name", "unit_id", "unit_name", "profile_status", "tab", "reason_codes", "flags", "decision_hints",
            "document_gaps", "considered_choice", "review_total", "score_parts", "floor_score", "rank_in_major", "within_seats",
            "ethnic_priority_state", "per_choice", "prior_year_findings", "row_hash",
            "seat_ties",  # S2
        },
        s.SeatTieOut: {"limit", "seats", "tied"},  # S2
        s.ConsideredChoiceOut: {
            "choice_id", "display_order", "offering_academic_info_id", "offering_id", "admission_path_id", "major_code",
            "major_name", "offering_type",
        },
        s.ScorePartsOut: {"subject_total", "area", "object", "priority_total"},
        s.PerChoiceOut: {"choice_id", "display_order", "offering_academic_info_id", "status", "reason_codes", "review_total",
                         "floor_score",
                         "offering_id", "admission_path_id", "tuition_major_matches", "offering_inactive", "major_inactive"},  # S2
        s.DocumentGapsOut: {"missing", "not_verified"},
        s.PriorYearFindingOut: {"year", "basis", "status"},
        s.SessionPageOut: {"items", "total", "page", "page_size", "total_pages", "can_create", "supports_list_scope"},  # S1
        s.RunPageOut: {"items", "total", "page", "page_size", "total_pages", "scope_kind", "supports_list_scope"},  # S1 bổ sung 6, 7
        s.RowPageOut: {"items", "total", "page", "page_size", "total_pages", "tab_counts"},
    }
    for model, ten in ky_vong.items():
        assert _truong(model) == ten, (model.__name__, sorted(_truong(model) ^ ten))


def test_hd1_ghim_tham_so_truy_van_e2_e7_e9():
    routes = _route_lan_xet()

    def ten(k):
        return {p.name for p in routes[k].dependant.query_params}

    assert ten(("GET", P)) == {"academic_year", "status", "scope_kind", "page", "page_size"}  # ``scope_kind``: S1 §3.3
    assert ten(("GET", P + "/{session_id}/runs")) == {"page", "page_size"}
    assert ten(("GET", P + "/{session_id}/runs/{run_id}/rows")) == {
        "tab", "offering_academic_info_id", "reason_code", "flag", "page", "page_size",
    }


def test_hd10_khong_truong_hay_tham_so_vuot_chi_tieu():
    from app.main import fastapi_app

    tai_lieu = fastapi_app.openapi()
    cam = ("bypass", "override", "force", "vuot")
    for (m, duong) in ROUTE_HOP_DONG:
        op = tai_lieu["paths"][duong][m.lower()]
        for p in op.get("parameters", []):
            assert not any(c in p["name"].lower() for c in cam), (m, duong, p["name"])
    from app.schemas import admission_review as s

    for model in (s.ReviewSessionCreateIn, s.ReviewFloorsPutIn, s.ReviewFloorIn, s.ReviewSessionCancelIn, s.ReviewRunCreateIn):
        assert not any(c in f.lower() for f in model.model_fields for c in cam), model.__name__


# ── điểm sàn (hợp đồng §1.4) ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "vao, ra",
    [(0, "0.00"), (15, "15.00"), (18.25, "18.25"), (12.5, "12.50"), ("7", "7.00"), ("18.5", "18.50"), (" 18.25 ", "18.25"),
     ("999.99", "999.99"), (999.99, "999.99"), (Decimal("3.10"), "3.10"), (-0.0, "0.00")],
)
def test_diem_san_hop_le(vao, ra):
    from app.schemas.admission_review import parse_floor_score

    assert format(parse_floor_score(vao), "f") == ra


@pytest.mark.parametrize(
    "vao",
    [True, False, None, -1, -0.01, "-1", 1000, 999.995, "1000", "18.255", 18.255, 0.1 + 0.2, "1e1", "abc", "", " ", "0x10",
     float("nan"), float("inf"), Decimal("NaN"), Decimal("1E+3"), [1], {"a": 1}, "١٢"],
)
def test_diem_san_sai(vao):
    from app.schemas.admission_review import parse_floor_score

    with pytest.raises(ValueError):
        parse_floor_score(vao)


# ── available_actions = cổng ghi (một nguồn) ─────────────────────────────────────────────────────────────────────────
def test_thao_tac_theo_trang_thai():
    from app.services.admission_review_service import session_actions

    # Ba tham số bắt buộc (phạm vi, Admin, Ban thư ký); ca theo danh sách ở ``test_s1_luat_thuan.py``.
    nam = {"scope_kind": "year", "can_manage": True, "is_secretary": True}
    assert session_actions("draft", **nam) == ["edit_floors", "run_evaluate", "cancel", "select"]
    assert session_actions("cancelled", **nam) == []
    assert session_actions("locked", **nam) == [] and session_actions("", **nam) == []  # trạng thái lạ ⇒ rỗng (fail-closed)


@pytest.mark.parametrize("trang_thai", ["cancelled", "locked", "signed", ""])
@pytest.mark.parametrize("thao_tac", ["edit_floors", "run_evaluate", "cancel", "select"])
def test_cong_ghi_tu_choi_khi_khong_con_thao_tac(trang_thai, thao_tac):
    from app.services import admission_review_errors as e
    from app.services.admission_review_service import require_session_action

    with pytest.raises(e.ReviewConflict) as loi:
        require_session_action(trang_thai, thao_tac, "year")
    assert loi.value.reason_code == "review_session_not_draft"
    assert loi.value.public_payload == {"reason_code": "review_session_not_draft", "status": trang_thai}


def test_cong_ghi_cho_qua_khi_nhap():
    from app.services.admission_review_service import require_session_action

    for thao_tac in ("edit_floors", "run_evaluate", "cancel", "select"):
        require_session_action("draft", thao_tac, "year")


def _ast_ham(mod, ten):
    goc = textwrap.dedent(inspect.getsource(mod))
    for nut in ast.walk(ast.parse(goc)):
        if isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef)) and nut.name == ten:
            return nut
    raise AssertionError("không thấy hàm %s" % ten)


def _ten_goi(nut) -> list:
    """Tên các lời gọi trong thân hàm theo THỨ TỰ xuất hiện trong mã (``a.b(...)`` ⇒ ``b``)."""
    out = []
    for n in ast.walk(nut):
        if isinstance(n, ast.Call):
            f = n.func
            out.append((n.lineno, n.col_offset, f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)))
    return [t for _, _, t in sorted(out)]


def test_ast_chay_kiem_va_bo_nap_dung_chung_cong_require_session_action():
    """CLAUDE.md §7: cổng "lần xét còn chạy được" của E6 (bước 1, bước ghi, và ảnh chụp của bộ nạp) đi qua ĐÚNG
    ``require_session_action`` — không còn so ``REVIEW_SESSION_DRAFT`` riêng."""
    from app.services import admission_review_loader as loader
    from app.services import admission_review_run_service as run_service

    for mod, ten, so in ((run_service, "run_evaluate", 2), (loader, "load_run_facts", 1)):
        nut = _ast_ham(mod, ten)
        assert _ten_goi(nut).count("require_session_action") == so, (mod.__name__, ten)
        assert "REVIEW_SESSION_DRAFT" not in ast.unparse(nut), (mod.__name__, ten)


def test_ast_thu_tu_khoa_e4_e5_doc_nam_khoa_nam_roi_dong_lan_xet():
    """§6.8 + quyết định owner 23-11 (E4 / E5 khoá năm CHIA SẺ, E1 ĐỘC QUYỀN) — lớp AST; chế độ khoá đo ở CSDL (``pg_locks.mode``) bằng
    ca hai phiên (e), (f) của ``tests/api/test_gd2b_lan_xet_hai_phien_api.py``."""
    from app.services import admission_review_service as svc

    khoa = ("read_session_year", "lock_review_year", "lock_review_years", "lock_review_years_shared", "lock_session")
    goi = _ten_goi(_ast_ham(svc, "_locked_session"))
    assert [g for g in goi if g in khoa] == ["read_session_year", "lock_review_years_shared", "lock_session"]
    for ham in ("replace_floors", "cancel_session"):
        goi = _ten_goi(_ast_ham(svc, ham))
        assert goi.index("_locked_session") < goi.index("delete_floors"), ham
        assert not [g for g in goi if g in khoa], ham  # chỉ qua MỘT chỗ khoá — không tự lấy thêm / nâng khoá năm
    goi = _ten_goi(_ast_ham(svc, "create_session"))
    assert [g for g in goi if g in khoa] == ["lock_review_year"]  # E1 ĐỘC QUYỀN (cấp seq_no)
    assert goi.index("lock_review_year") < goi.index("max_seq_no") < goi.index("insert_session")


def test_i1_route_ghi_kiem_phan_hoi_dung_response_model_truoc_commit():
    """Rà hợp nhất 23-11 I1 (lớp AST; hành vi đo bằng request thật ở ``test_i1_*`` của hai tệp API): route nào trong 9 có
    ``db.commit()`` thì gọi ``response_checked_before_commit(<response_model CỦA CHÍNH route>, …)`` ĐÚNG một lần và TRƯỚC commit.
    Tập route ghi gõ TAY (E1, E4, E5, E6) — route mới có commit mà quên kiểm ⇒ đỏ."""
    import app.routers.admission_review as mod

    cay = ast.parse(inspect.getsource(mod))
    ham = {n.name: n for n in ast.walk(cay) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    co_commit = set()
    for k, r in _route_lan_xet().items():
        nut = ham[r.endpoint.__name__]
        commit = [n for n in ast.walk(nut) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                  and n.func.attr == "commit"]
        kiem = [n for n in ast.walk(nut) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "response_checked_before_commit"]
        if not commit:
            assert not kiem, k
            continue
        co_commit.add(k)
        assert len(commit) == 1 and len(kiem) == 1, k
        assert (kiem[0].lineno, kiem[0].col_offset) < (commit[0].lineno, commit[0].col_offset), k
        assert isinstance(kiem[0].args[0], ast.Name) and kiem[0].args[0].id == r.response_model.__name__, k
    assert co_commit == {
        ("POST", P), ("PUT", P + "/{session_id}/floors"), ("POST", P + "/{session_id}/cancel"), ("POST", P + "/{session_id}/runs"),
    }


def test_ast_doi_nam_hoc_vu_doc_san_lan_xet_nhap():
    from app.services import admission_quota_table_service as q

    goi = _ten_goi(_ast_ham(q, "check_academic_info_move_allowed"))
    assert "sessions_with_floor_for_academic_info" in goi and "AcademicInfoInReviewFloor" in goi


def test_ket_qua_doi_cau_hinh_sau_run():
    """Lần xét TOÀN NĂM: cách tính cũ, giữ nguyên (S1 bổ sung 1 §2; ca theo danh sách ở ``test_s1_luat_thuan.py``)."""
    from app.services.admission_review_rules import SessionInputs
    from app.services.admission_review_service import config_changed_since_run

    qt = {"status": "draft", "version": 3, "quota_fingerprint": "a" * 64}
    vao = {"session_version": 2, "quota_table": dict(qt)}
    nam = {"current": SessionInputs("year")}
    assert config_changed_since_run(vao, session_version=2, quota_table=qt, **nam) is False
    assert config_changed_since_run(vao, session_version=3, quota_table=qt, **nam) is True
    for k, v in (("status", "locked"), ("version", 4), ("quota_fingerprint", "b" * 64)):
        assert config_changed_since_run(vao, session_version=2, quota_table={**qt, k: v}, **nam) is True, k


# ── BT25 / BT42 cho mã MỚI của L3a / L4 (khuôn ``test_gd2b_vi_tu_mot_nguon.py`` — module máy xét đã có ca riêng) ──────────────
MODULE_L4 = ("routers/admission_review.py", "services/admission_review_service.py", "schemas/admission_review.py")
CAM_GOI = {"evaluate_cascade", "publish_result", "freeze_priority_snapshot", "transition", "state_transition",
           "_assert_quota_or_bypass"}


def _cay_app(rel: str) -> ast.Module:
    from pathlib import Path

    return ast.parse((Path(__file__).resolve().parents[2] / "app" / rel).read_text(encoding="utf-8"))


@pytest.mark.parametrize("rel", MODULE_L4)
def test_bt25_bt42_ma_l4_khong_goi_ham_ghi_ho_so_hay_vuot_chi_tieu_khong_dinh_danh_bypass(rel):
    cay = _cay_app(rel)
    assert not (set(_ten_goi(cay)) & CAM_GOI), rel
    ten = set()
    for n in ast.walk(cay):
        if isinstance(n, ast.Name):
            ten.add(n.id)
        elif isinstance(n, ast.Attribute):
            ten.add(n.attr)
        elif isinstance(n, ast.arg):
            ten.add(n.arg)
        elif isinstance(n, ast.keyword) and n.arg:
            ten.add(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            ten.add(n.name)
        elif isinstance(n, ast.alias):
            ten.add(n.asname or n.name)
    assert not [t for t in ten if "bypass" in t.lower()], rel


async def test_hd4_e9_order_by_ket_thuc_bang_profile_id_tang():
    """HĐ4 — câu SQL thật của E9 (``admission_review_repository.list_rows``, biên dịch theo PostgreSQL): ORDER BY = tab → ngành →
    học vụ → tổng điểm GIẢM → ``profile_id`` TĂNG ở CUỐI (khoá phụ chỉ để phân trang ổn định). Bắt câu bằng một đối tượng ghi lại
    lời gọi ``execute`` (không CSDL) — hành vi trên dữ liệu đo ở ``tests/api/test_gd2b_chay_kiem_api.py``."""
    from sqlalchemy.dialects import postgresql

    from app.repositories import admission_review_repository as repo

    cau = []

    class _KetQua:
        def scalar_one(self):
            return 0

        def scalars(self):
            return []

    class _GhiLai:
        async def execute(self, stmt, *a, **k):
            cau.append(stmt)
            return _KetQua()

    await repo.list_rows(_GhiLai(), 1, offset=0, limit=50)
    sql = str(cau[-1].compile(dialect=postgresql.dialect()))
    thu_tu = [x.strip() for x in sql.split("ORDER BY", 1)[1].split("LIMIT", 1)[0].split(",")]
    assert thu_tu[-1] == "admission_review_row.profile_id ASC", thu_tu
    assert thu_tu[-2] == "admission_review_row.review_total DESC NULLS LAST", thu_tu
    assert thu_tu[1:3] == [
        "admission_review_row.considered_major_code ASC NULLS LAST",
        "admission_review_row.considered_offering_academic_info_id ASC NULLS LAST",
    ], thu_tu


# ═══════════════════════ R2 nhóm 1 (owner 26-11) — danh mục câu lý do của máy chủ ═══════════════════════
#: Câu owner duyệt (bảng câu chữ 26-11, nhóm 1, mục 1.1–1.7 + 1.9) — gõ TAY, không lấy từ mã.
_CAU_DUYET_NHOM_1 = {
    "thieu_khu_vuc": "Hồ sơ chưa có khu vực ưu tiên đã phân giải",
    "thieu_ma_ho_so": "Hồ sơ chưa có số CCCD — mã hồ sơ in trên văn bản sẽ trống; bổ sung CCCD rồi kiểm lại",
    "thieu_hoc_phi_hk1": "Chưa có khoản học phí học kỳ 1 — không có mã ngành để in",
    "nhieu_nv_khong_co_nv": "Hồ sơ nhiều nguyện vọng không có nguyện vọng nào",
    "khu_vuc_doi_sau_anh_chup": (
        "Khu vực tính lại từ dữ liệu hiện tại của hồ sơ khác khu vực sẽ in (ảnh chụp lúc nộp / chấm) — dữ liệu khu vực đã "
        "đổi sau lần chụp"
    ),
    "mot_nv_khong_xac_dinh_to_hop": "Hồ sơ một nguyện vọng: hồ sơ chưa ghi tổ hợp đã chọn",
    "mot_nv_khong_co_dong_nguyen_vong": (
        "Hồ sơ một nguyện vọng (kiểu cũ) không có dòng ở bảng nguyện vọng — văn bản chưa in được điểm từ bảng điểm hồ sơ "
        "(chưa hỗ trợ)"
    ),
    "MISSING_GPA_OVERALL": "Chưa có điểm trung bình chung",
}
DUONG_DANH_MUC_LY_DO = "/api/admission-config/review-reasons"


def test_r2_danh_muc_ly_do_dung_cau_owner_duyet_nguyen_van():
    from app.services import admission_review_service as review_service

    danh_muc = review_service.reason_catalog()
    for ma, cau in _CAU_DUYET_NHOM_1.items():
        assert danh_muc[ma] == cau, ma


def test_r2_danh_muc_ly_do_mot_nguon_block_reasons_chi_viet_hoa_chu_dau():
    """MỌI mã của ``BLOCK_REASONS`` có mặt (mục 1.8 — duyệt cả bảng), câu = câu máy chủ chỉ viết hoa chữ đầu; thêm đúng một mã
    dự phòng ``MISSING_GPA_OVERALL``."""
    from app.services import admission_review_service as review_service
    from app.services.council_set_gate_service import BLOCK_REASONS

    danh_muc = review_service.reason_catalog()
    assert set(danh_muc) == set(BLOCK_REASONS) | {"MISSING_GPA_OVERALL"}
    for ma, goc in BLOCK_REASONS.items():
        assert danh_muc[ma] == goc[:1].upper() + goc[1:], ma
        assert danh_muc[ma][:1].isupper(), ma


def test_r2_route_danh_muc_ly_do_cung_cong_doc_lan_xet():
    """Route ``GET /api/admission-config/review-reasons``: Casbin + lớp phụ chỉ-Admin + giới hạn tần suất (cùng cổng route ĐỌC lần
    xét); nằm NGOÀI tiền tố lần xét nên sổ 9 + E10 route của HĐ1 không đổi."""
    from app.core import deps
    from app.main import fastapi_app

    r = [x for x in fastapi_app.routes if isinstance(x, APIRoute) and x.path == DUONG_DANH_MUC_LY_DO and "GET" in x.methods]
    assert len(r) == 1
    goi = _goi_trong_cay(r[0].dependant)
    assert deps.check_permission in goi and deps.require_review_admin in goi
    assert hasattr(r[0].endpoint, "__wrapped__")
    assert not DUONG_DANH_MUC_LY_DO.startswith(P)


# ═══════════════════ R20 (Codex S1) — cờ ``rule_outdated`` trên bản xem lượt chạy ═══════════════════
def _luot_gia(luat):
    from types import SimpleNamespace

    return SimpleNamespace(
        id=1, session_id=2, kind="evaluate", status="done", rule_version=luat, requested_by_user_id=3, requested_at=None,
        started_at=None, finished_at=None, duration_ms=None, error_code=None, summary=None, quota_view=None,
        inputs={"session_version": 1, "quota_table": {"status": "locked", "version": 1, "quota_fingerprint": "x"}},
    )


@pytest.mark.parametrize("luat, cu", [("gd2b-1", True), ("__HIEN_HANH__", False)], ids=["luat_cu", "luat_hien_hanh"])
def test_r20_ban_xem_luot_chay_co_co_rule_outdated(luat, cu):
    """``RunSummaryOut`` / ``RunOut`` mang ``rule_outdated`` = lượt tính theo bộ luật khác ``RULE_VERSION`` hiện hành (giao diện
    báo "chạy kiểm hồ sơ lại")."""
    from app.services import admission_review_rules as rules
    from app.services import admission_review_service as review_service

    luot = _luot_gia(rules.RULE_VERSION if luat == "__HIEN_HANH__" else luat)
    bang = {"status": "locked", "version": 1, "quota_fingerprint": "x"}
    for ham in (review_service.run_summary_out, review_service.run_out):
        ban = ham(luot, session_version=1, quota_table=bang, names={}, current=rules.SessionInputs("year"))
        assert ban["rule_outdated"] is cu, ham.__name__
        assert ban["input_outdated"] is False, ham.__name__  # S1: cờ này CHỈ có nghĩa với lần xét theo danh sách
        assert ban["scope_kind"] == "year", ham.__name__  # S1 bổ sung 5 §2: khoá mốc, có ở MỌI lượt


def test_luot_cua_danh_sach_mang_pham_vi_danh_sach():
    from app.services import admission_review_rules as rules
    from app.services import admission_review_service as review_service

    bang = {"status": "locked", "version": 1, "quota_fingerprint": "x"}
    for ham in (review_service.run_summary_out, review_service.run_out):
        ban = ham(
            _luot_gia(rules.RULE_VERSION_LIST), session_version=1, quota_table=bang, names={}, current=rules.SessionInputs("list")
        )
        assert ban["scope_kind"] == "list", ham.__name__
