# tests/unit/test_s1_hop_dong_api.py
"""S1 "lần xét theo danh sách" — phần hợp đồng API kiểm được KHÔNG cần CSDL (``HOP-DONG-API-S1`` §1–§5 + bổ sung 1, 3): bảy route M1–M7,
route tìm và route sửa dấu "đưa nhầm" (S2) trên bảng route THẬT của ``app.main``, cổng từng route, tên trường request / phản hồi, thứ tự khai,
ghim "kiểm phản hồi trước commit", đóng băng, 422 không lặp lại CCCD, khuôn ``inputs`` của lượt.

Bảng kỳ vọng gõ TAY theo hợp đồng — đổi tên một trường ⇒ đỏ. Mỗi ca kiểm MỘT bất biến. Hành vi qua request thật:
``tests/api/test_s1_danh_sach_api.py``, ``tests/api/test_s1_quyen_api.py``.
"""
from __future__ import annotations

import ast
import inspect
import re
from datetime import date

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError

pytestmark = pytest.mark.unit

P = "/api/admission-config/review-sessions"
M1, M3, M2 = ("GET", P + "/{session_id}/members"), ("GET", P + "/{session_id}/members/export"), (
    "GET", P + "/{session_id}/members/{member_id}")
M4, M5 = ("POST", P + "/{session_id}/members/preview"), ("POST", P + "/{session_id}/members")
M6, M7 = ("POST", P + "/{session_id}/members/{member_id}/remove"), ("PUT", P + "/{session_id}/old-decision")
TIM = ("POST", P + "/{session_id}/members/search")  # bổ sung 3 §2 — POST CHỈ ĐỌC: chữ tìm đi trong thân
SUA_DAU = ("POST", P + "/{session_id}/members/{member_id}/removal-mark")  # S2 — sửa dấu "đưa nhầm" của em đã bỏ
CHI_DOC = (M1, M2, M3, TIM)
ROUTE_GHI = (M4, M5, M6, M7, SUA_DAU)  # M4 không ghi CSDL nhưng là POST ⇒ cùng cổng + cùng cần gạt đóng băng


def _bang_route():
    from app.main import fastapi_app

    return [
        ((m, r.path), r)
        for r in fastapi_app.routes
        if isinstance(r, APIRoute) and r.endpoint.__module__ == "app.routers.admission_review_member"
        for m in sorted(r.methods)
    ]


def _goi_trong_cay(dependant) -> set:
    out = set()
    for dep in dependant.dependencies:
        out.add(dep.call)
        out |= _goi_trong_cay(dep)
    return out


def _truong(model) -> set:
    return set(model.model_fields)


# ═══════════════════════════════════════════ route + cổng ═══════════════════════════════════════════
def test_dung_chin_route_deu_tra_200():
    bang = dict(_bang_route())
    assert set(bang) == {M1, M2, M3, M4, M5, M6, M7, TIM, SUA_DAU} and len(_bang_route()) == 9
    assert {r.status_code or 200 for r in bang.values()} == {200}


def test_tai_tep_khai_truoc_chi_tiet_mot_em():
    """Khai sau thì ``/members/export`` rơi vào route ``{member_id}`` và trả 422."""
    thu_tu = [k for k, _ in _bang_route()]
    assert thu_tu.index(M3) < thu_tu.index(M2)


@pytest.mark.parametrize("k", CHI_DOC, ids=lambda k: k[1].rsplit("/", 1)[-1])
def test_route_doc_qua_casbin_va_cong_xem(k):
    from app.core import deps

    goi = _goi_trong_cay(dict(_bang_route())[k].dependant)
    assert deps.check_permission in goi
    assert goi & {deps.require_review_viewer, deps.require_review_admin} == {deps.require_review_viewer}


@pytest.mark.parametrize("k", ROUTE_GHI, ids=lambda k: k[1].rsplit("/", 1)[-1])
def test_route_ghi_qua_casbin_va_cong_chi_admin(k):
    from app.core import deps

    goi = _goi_trong_cay(dict(_bang_route())[k].dependant)
    assert deps.check_permission in goi
    assert goi & {deps.require_review_viewer, deps.require_review_admin} == {deps.require_review_admin}


#: Route đọc dưới tiền tố lần xét KHÔNG lấy phiên ảnh chụp từ ``deps`` — mỗi cái một lý do.
DOC_KHONG_QUA_PHIEN_ANH_CHUP = {
    M3: "mở ảnh chụp trong dịch vụ, ``db`` để ghi vết tải tệp",
    ("GET", P + "/{session_id}/floor-candidates"): "dịch vụ tự mở ảnh chụp (E10)",
    ("GET", P + "/{session_id}/runs/{run_id}/rows"): "dòng kết quả bất biến, không trả cờ đã cũ (E9)",
}


def _route_doc_lan_xet():
    from app.main import fastapi_app

    return {
        (m, r.path): r
        for r in fastapi_app.routes
        if isinstance(r, APIRoute) and r.path.startswith(P)
        for m in r.methods
        if m == "GET" or (m, r.path) == TIM
    }


def test_moi_route_doc_lay_mot_anh_chup_sau_cong_quyen():
    """Cờ "đã cũ" và cảnh báo "đang được xếp nơi khác" ghép từ nhiều câu (bổ sung 6 §1). Route đọc MỚI phải vào một trong hai nhóm."""
    from app import database
    from app.core import deps

    bang = _route_doc_lan_xet()
    assert set(DOC_KHONG_QUA_PHIEN_ANH_CHUP) < set(bang) and len(bang) == 14
    for k, r in bang.items():
        goi = [d.call for d in r.dependant.dependencies]
        if k in DOC_KHONG_QUA_PHIEN_ANH_CHUP:
            assert deps.get_review_snapshot not in goi, k
            continue
        assert goi.count(deps.get_review_snapshot) == 1 and database.get_db not in goi, k
        cong = {deps.require_review_viewer, deps.require_review_admin, deps.require_review_secretary} & set(goi)
        assert len(cong) == 1 and goi.index(cong.pop()) < goi.index(deps.get_review_snapshot), k


def test_moi_route_co_gioi_han_tan_suat_dung_thu_tu_decorator():
    assert [k for k, r in _bang_route() if not hasattr(r.endpoint, "__wrapped__")] == []


def test_cong_xem_goi_dung_cong_ban_thu_ky_mot_nguon():
    """Cổng xem không tự viết lại "ai là Ban thư ký": đổi luật gán quyền ở cổng cũ thì cổng này tự theo."""
    from app.core import deps

    nut = ast.parse(inspect.getsource(deps.require_review_viewer))
    goi = {n.func.id for n in ast.walk(nut) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "require_review_secretary" in goi


def test_cong_xem_co_trong_bo_do_menu():
    """Menu "Lần xét tuyển" hỏi quyền bằng chính cổng của E2 — thiếu ở đây thì mục menu tắt với mọi người."""
    from app.core import deps

    assert deps.require_review_viewer in deps.NAV_GATE_EVALUATORS


def test_moi_route_ghi_va_route_tim_khai_dong_bang():
    from app.middleware.admission_freeze import ADMISSION_ROUTER_MODULES, ADMISSION_WRITE_ROUTES

    assert {*ROUTE_GHI, TIM} <= set(ADMISSION_WRITE_ROUTES)
    assert "app.routers.admission_review_member" in ADMISSION_ROUTER_MODULES


# ═══════════════════════════════════════════ khuôn request ═══════════════════════════════════════════
def test_ten_truong_than_request_va_cam_khoa_la():
    from app.schemas import admission_review_member as s

    for model, ten in (
        (s.MemberPreviewIn, {"codes"}),
        (s.MemberSearchIn, {"q", "result", "owner_group", "page", "page_size"}),
        (s.MembersAddIn, {"profile_ids", "version"}),
        (s.MemberRemoveIn, {"reason", "as_mistake", "version"}),
        (s.MemberRemovalMarkIn, {"as_mistake", "reason", "version"}),
        (s.OldDecisionPutIn, {"number", "signed_on", "expected_number", "expected_signed_on"}),
    ):
        assert _truong(model) == ten, model.__name__
        assert model.model_config.get("extra") == "forbid", model.__name__


def test_tham_so_truy_van_cua_bang_kiem_va_tep_tai():
    """Không route nào nhận chữ tìm trên URL (nhật ký truy cập ghi cả URL)."""
    bang = dict(_bang_route())
    assert {p.name for p in bang[M1].dependant.query_params} == {"result", "owner_group", "page", "page_size"}
    assert {p.name for p in bang[M3].dependant.query_params} == {"result", "owner_group"}
    assert [k for k, r in bang.items() if k not in (M1, M3) and r.dependant.query_params] == []


def test_than_route_tim_cung_mac_dinh_va_gioi_han_voi_bang_kiem():
    from app.schemas.admission_review_member import MemberSearchIn

    than = MemberSearchIn(q="an")
    assert (than.result, than.owner_group, than.page, than.page_size) == (None, None, 1, 50)
    for hong in ({"q": "x" * 101}, {"q": "an", "page": 0}, {"q": "an", "page_size": 201}, {"q": "an", "result": "khac"}, {}):
        with pytest.raises(ValidationError):
            MemberSearchIn(**hong)


def test_co_trang_mac_dinh_50_toi_da_200():
    from app.main import fastapi_app

    ts = {p["name"]: p["schema"] for p in fastapi_app.openapi()["paths"][M1[1]]["get"]["parameters"]}
    assert (ts["page_size"]["default"], ts["page_size"]["maximum"], ts["page_size"]["minimum"]) == (50, 200, 1)


@pytest.mark.parametrize("so", [0, 1001])
def test_danh_sach_dan_1_toi_1000_phan_tu(so):
    from app.schemas.admission_review_member import MemberPreviewIn, MembersAddIn

    with pytest.raises(ValidationError):
        MemberPreviewIn(codes=["x"] * so)
    with pytest.raises(ValidationError):
        MembersAddIn(profile_ids=[1] * so, version=1)


def test_ma_dan_sai_kieu_khong_bi_chan_o_khuon():
    """Giá trị sai kiểu phải ra dòng ``bad_format`` có số dòng, không phải 422 cho cả danh sách."""
    from app.schemas.admission_review_member import MemberPreviewIn

    assert MemberPreviewIn(codes=[None, 5, {"a": 1}, "x"]).codes == [None, 5, {"a": 1}, "x"]


@pytest.mark.parametrize("ly_do", ["", "   ", "x" * 501])
def test_ly_do_bo_em_sai_do_dai(ly_do):
    from app.schemas.admission_review_member import MemberRemoveIn

    with pytest.raises(ValidationError):
        MemberRemoveIn(reason=ly_do, version=1)


def test_ly_do_bo_em_cat_khoang_trang_roi_moi_dem():
    from app.schemas.admission_review_member import MemberRemoveIn

    assert MemberRemoveIn(reason="  %s  " % ("x" * 500), version=1).reason == "x" * 500


@pytest.mark.parametrize("thieu", ["number", "signed_on", "expected_number", "expected_signed_on"])
def test_sua_quyet_dinh_cu_bon_truong_bat_buoc_co_mat(thieu):
    from app.schemas.admission_review_member import OldDecisionPutIn

    du = {"number": None, "signed_on": None, "expected_number": None, "expected_signed_on": None}
    assert OldDecisionPutIn(**du).number is None
    du.pop(thieu)
    with pytest.raises(ValidationError):
        OldDecisionPutIn(**du)


def test_tao_lan_xet_thieu_pham_vi_thi_toan_nam():
    """Mục 1 §5.9: giao diện cũ (không gửi trường mới) vẫn tạo đúng lần xét toàn năm."""
    from app.schemas.admission_review import ReviewSessionCreateIn

    than = ReviewSessionCreateIn(academic_year=2026, admission_round_id=1)
    assert (than.scope_kind, than.old_decision_number, than.old_decision_date) == ("year", None, None)


@pytest.mark.parametrize("so", ["", "   ", "x" * 101])
def test_so_quyet_dinh_cu_1_toi_100_ky_tu(so):
    from app.schemas.admission_review import ReviewSessionCreateIn

    with pytest.raises(ValidationError):
        ReviewSessionCreateIn(
            academic_year=2026, admission_round_id=1, scope_kind="list", old_decision_number=so, old_decision_date=date(2026, 9, 1)
        )


def test_ghi_lua_chon_nhan_ma_luot_tuy_chon():
    """Tuỳ chọn ở KHUÔN (lần xét toàn năm không bắt buộc); lần xét theo danh sách thiếu nó thì dịch vụ trả 400 có mã."""
    from app.schemas.admission_review_selection import SelectionPut

    assert _truong(SelectionPut) == {"kind", "based_on_row_hash", "supersedes_id", "note", "based_on_run_id"}
    assert not SelectionPut.model_fields["based_on_run_id"].is_required()


# ═══════════════════════════════════════════ khuôn phản hồi ═══════════════════════════════════════════
def test_ten_truong_phan_hoi():
    from app.schemas import admission_review_member as s

    ky_vong = {
        s.MemberPageOut: {
            "session_id", "session_version", "run", "input_outdated", "rule_outdated", "notice", "member_count", "member_limit",
            "removed_count", "passed_total", "counts", "owner_groups", "can_export", "export_blocked_text", "items", "total",
            "page", "page_size", "total_pages",
        },
        s.MemberRunRefOut: {"id", "finished_at"},
        s.MemberCountsOut: {
            "passed", "passed_with_warning", "needs_decision", "incomplete", "not_passed", "withdrawn", "not_checked", "action_needed",
        },
        s.MemberOwnerGroupOut: {"code", "label", "member_count"},
        s.MemberItemOut: {
            "member_id", "profile_id", "profile_code", "full_name", "added_at", "added_by_full_name", "result", "result_label",
            "issues", "warnings", "can_remove",
            "outcome", "outcome_label", "decision_source",  # S2
        },
        s.MemberIssueOut: {"code", "text", "detail", "owner_group", "owner_group_label", "next_step"},
        s.MemberDetailOut: {"item", "run", "input_outdated", "row", "can_open_profile", "decision"},  # S2 thêm khoá cuối
        s.MemberPreviewOut: {
            "session_version", "member_count", "member_limit", "ok_count", "error_count", "can_confirm", "rows",
        },
        s.MemberPreviewRowOut: {"line_no", "status", "error_code", "text", "profile"},
        s.MemberPreviewProfileOut: {"profile_id", "profile_code", "full_name"},
    }
    for model, ten in ky_vong.items():
        assert _truong(model) == ten, (model.__name__, sorted(_truong(model) ^ ten))


def test_moi_route_ghi_danh_sach_tra_khuon_lan_xet():
    from app.schemas.admission_review import SessionOut

    bang = dict(_bang_route())
    assert [bang[k].response_model for k in (M5, M6, M7, SUA_DAU)] == [SessionOut] * 4


def test_khong_khuon_nao_mang_du_lieu_dinh_danh():
    """Không trường nào của các route (vào hoặc ra) tên là CCCD / điện thoại / ngày sinh / địa chỉ. Số CCCD chỉ đi trong mảng
    ``codes`` của M4 — tên trường ấy cố ý không nói là gì."""
    from pydantic import BaseModel

    from app.schemas import admission_review_member as s

    cam = ("citizen", "cccd", "phone", "birth", "dob", "address", "ethnic")
    khuon = [m for m in vars(s).values() if inspect.isclass(m) and issubclass(m, BaseModel) and m.__module__ == s.__name__]
    assert len(khuon) >= 14
    assert [(m.__name__, f) for m in khuon for f in m.model_fields if any(c in f.lower() for c in cam)] == []


def _dau_vao_luot(**them):
    return {
        "academic_year": 2026, "session_version": 2, "floors": [], "fee_gate_mode": "legacy",
        "quota_table": {"status": "draft", "version": 1, "quota_fingerprint": "f" * 64},
        "snapshot_at": "2026-09-01T00:00:00+00:00", **them,
    }


def test_dau_vao_luot_toan_nam_vang_han_cac_khoa_cua_danh_sach():
    """Mục 1 §5.9: phản hồi của lượt toàn năm giữ đúng JSON cũ — vắng khoá, không phải ``null``."""
    from app.schemas.admission_review import RunInputsOut

    ra = RunInputsOut.model_validate(_dau_vao_luot()).model_dump(mode="json")
    assert set(ra) == {"academic_year", "session_version", "floors", "quota_table", "fee_gate_mode", "snapshot_at"}


def test_dau_vao_luot_danh_sach_du_nam_khoa_luot_truoc_khi_co_so_toi_da_van_doc_duoc():
    from app.schemas.admission_review import RunInputsOut

    ba = {"scope_kind": "list", "member_count": 0, "member_set_sha256": "a" * 64}
    nam = {
        **ba, "session_caps": [{"offering_academic_info_id": 41, "max_admissions": 0}],
        "session_caps_unmatched": [{"major_label": "Ngành giả", "max_admissions": 2}],
    }
    ra, cu = (RunInputsOut.model_validate(_dau_vao_luot(**x)).model_dump(mode="json") for x in (nam, ba))
    assert {k: ra[k] for k in nam} == nam
    assert {k: cu[k] for k in ba} == ba and not set(cu) & (set(nam) - set(ba))


# ═══════════════════════════════════════════ mã lỗi ═══════════════════════════════════════════
def test_ma_loi_http_error_code_reason_code_dung_bang():
    """Hợp đồng §5 + bổ sung 1 §3, §4 (``reason_code`` luôn chữ thường). Gõ TAY."""
    from app.services import admission_review_errors as e

    loi = [
        (e.old_decision_incomplete(), 400, "VALIDATION_ERROR", "old_decision_incomplete"),
        (e.old_decision_scope_invalid(), 400, "VALIDATION_ERROR", "old_decision_scope_invalid"),
        (e.review_members_invalid([]), 400, "VALIDATION_ERROR", "review_members_invalid"),
        (e.based_on_run_id_required(), 400, "VALIDATION_ERROR", "based_on_run_id_required"),
        (e.review_member_not_found(), 404, "RESOURCE_NOT_FOUND", "review_member_not_found"),
        (e.review_scope_not_list(), 409, "REVIEW_SCOPE_NOT_LIST", "review_scope_not_list"),
        (e.review_member_limit(1000, 998), 409, "REVIEW_MEMBER_LIMIT", "review_member_limit"),
        (e.review_list_empty(), 409, "REVIEW_LIST_EMPTY", "review_list_empty"),
        (e.review_member_year_changed(["HS-2026-00001"]), 409, "REVIEW_MEMBER_YEAR_CHANGED", "review_member_year_changed"),
        (e.review_old_decision_changed(), 409, "REVIEW_OLD_DECISION_CHANGED", "review_old_decision_changed"),
        (e.review_export_not_ready("Câu"), 409, "REVIEW_EXPORT_NOT_READY", "review_export_not_ready"),
        (e.run_input_outdated(), 409, "RUN_INPUT_OUTDATED", "run_input_outdated"),
    ]
    for loi_, http, ma, ly_do in loi:
        assert (loi_.status_code, loi_.error_code, loi_.public_payload["reason_code"]) == (http, ma, ly_do), ly_do


def test_loi_kem_dung_so_lieu():
    from app.services import admission_review_errors as e

    assert e.review_member_limit(1000, 998).public_payload == {
        "reason_code": "review_member_limit", "limit": 1000, "member_count": 998,
    }
    assert e.review_member_year_changed(["HS-2026-00001", "HS-2026-00002"]).public_payload == {
        "reason_code": "review_member_year_changed", "count": 2, "profile_codes": ["HS-2026-00001", "HS-2026-00002"],
    }


def test_em_doi_nam_neu_ma_ho_so_trong_cau_nhieu_thi_noi_so_con_lai():
    """Người bấm phải tìm ra đúng em mà bỏ ⇒ câu nêu mã hồ sơ, không họ tên; danh sách dài thì câu không dài theo."""
    from app.services import admission_review_errors as e

    ma = ["HS-2026-%05d" % i for i in range(1, 61)]
    assert "(HS-2026-00001, HS-2026-00002)" in e.review_member_year_changed(ma[:2]).detail
    nhieu = e.review_member_year_changed(ma)
    assert "HS-2026-00010 và 50 em khác" in nhieu.detail and "HS-2026-00011" not in nhieu.detail
    assert (nhieu.public_payload["count"], len(nhieu.public_payload["profile_codes"])) == (60, 50)


# ═══════════════════════════════════════════ 422 không lặp lại dữ liệu của một em ═══════════════════════════════════════════
def _moi_route_cua_phan_mem():
    from app.main import fastapi_app

    return {(m, r.path): r for r in fastapi_app.routes if isinstance(r, APIRoute) for m in r.methods or ()}


def test_moi_route_nhan_than_cua_lan_xet_giau_gia_tri_o_loi_422():
    """Không chỉ route có ô lý do: gửi thừa lý do tới route không có ô ấy thì chữ đã gõ cũng quay lại trong lỗi "khoá lạ"."""
    from app.middleware.exception_handlers import route_hides_422_input

    nhan_than = {k: r for k, r in _moi_route_cua_phan_mem().items() if k[1].startswith(P) and r.body_field is not None}
    assert {M4, M5, M6, M7, TIM, SUA_DAU} < set(nhan_than)
    assert [k for k, r in nhan_than.items() if not route_hides_422_input(r)] == []


@pytest.mark.parametrize("duong, o, truong", [("floors", "floors", "floor_score"), ("caps", "paper_only", "major_label")])
def test_loi_422_giau_gia_tri_nhung_van_chi_dung_dong_sai(duong, o, truong):
    """Màn nhập điểm sàn tô đỏ dòng theo vị trí trong lỗi: giấu luôn vị trí thì người nhập không biết sửa dòng nào."""
    from app.middleware.exception_handlers import _declared_names_of_route, normalize_422_errors

    ten = _declared_names_of_route(_moi_route_cua_phan_mem()["PUT", P + "/{session_id}/" + duong])
    (loi,) = normalize_422_errors([{"type": "value_error", "loc": ("body", o, 3, truong), "msg": "thô", "input": "chữ đã gõ"}], ten)
    assert loi["loc"] == ["body", o, 3, truong] and set(loi) == {"type", "loc", "msg"} and "thô" not in loi["msg"]


def test_giau_gia_tri_o_loi_422_khong_lan_sang_route_khac():
    """Màn khác còn đọc câu lỗi thật của từng ô: tiền tố rộng hơn cần thiết là các màn ấy mất câu lỗi."""
    from app.middleware.exception_handlers import NO_ECHO_422_PREFIXES, route_hides_422_input, route_receives_password

    assert NO_ECHO_422_PREFIXES == (P,)
    ngoai = {k: r for k, r in _moi_route_cua_phan_mem().items() if not (k[1] + "/").startswith(P + "/")}
    assert len(ngoai) > 100
    assert [k for k, r in ngoai.items() if route_hides_422_input(r) != route_receives_password(r)] == []


# ═══════════════════════════════════════════ kiểm phản hồi TRƯỚC commit ═══════════════════════════════════════════
def _nut_ham():
    import app.routers.admission_review_member as mod

    return {n.name: n for n in ast.walk(ast.parse(inspect.getsource(mod))) if isinstance(n, ast.AsyncFunctionDef)}


def _vi_tri(nut, ten):
    return [
        (n.lineno, n.col_offset)
        for n in ast.walk(nut)
        if isinstance(n, ast.Call) and (getattr(n.func, "id", None) == ten or getattr(n.func, "attr", None) == ten)
    ]


@pytest.mark.parametrize("k", (M5, M6, M7, SUA_DAU), ids=lambda k: k[1].rsplit("/", 1)[-1])
def test_route_ghi_kiem_phan_hoi_truoc_commit(k):
    nut = _nut_ham()[dict(_bang_route())[k].endpoint.__name__]
    kiem, commit = _vi_tri(nut, "response_checked_before_commit"), _vi_tri(nut, "commit")
    assert len(kiem) == 1 and len(commit) == 1 and kiem[0] < commit[0]


def test_tai_tep_ghi_vet_ben_truoc_khi_tra_tep():
    nut = _nut_ham()["export_review_members"]
    commit, tra = _vi_tri(nut, "commit"), _vi_tri(nut, "Response")
    assert len(commit) == 1 and commit[0] < min(tra)


def test_xem_truoc_va_ba_route_doc_khong_commit():
    ham = _nut_ham()
    for ten in ("preview_review_members", "list_review_members", "search_review_members", "get_review_member"):
        assert _vi_tri(ham[ten], "commit") == [], ten


def test_dich_vu_khong_import_fastapi_khong_commit():
    from app.repositories import admission_review_member_repository as kho
    from app.services import admission_review_member_service as dv

    for mod in (dv, kho):
        cay = ast.parse(inspect.getsource(mod))
        nhap = {(getattr(n, "module", None) or "").split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.ImportFrom)}
        nhap |= {a.name.split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.Import) for a in n.names}
        assert "fastapi" not in nhap, mod.__name__
        assert _vi_tri(cay, "commit") == [], mod.__name__


def test_dich_vu_danh_sach_khong_ghi_ho_so_hay_tien():
    """S1 không đề xuất, không khoá, không giữ chỗ, không đổi trạng thái hồ sơ: kho dữ liệu của gói chỉ GHI đúng bảng danh sách."""
    from sqlalchemy.sql.elements import TextClause

    from app.repositories import admission_review_member_repository as kho

    bang = "admission_review_session_member"
    orm = {
        ast.unparse(n.args[0])
        for n in ast.walk(ast.parse(inspect.getsource(kho)))
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) in ("insert", "update", "delete")
    }
    assert orm == {"M"} and kho.M.__tablename__ == bang
    tho = [
        dich
        for cau in vars(kho).values()
        if isinstance(cau, TextClause)
        for dich in re.findall(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(\w+)", cau.text)
    ]
    assert tho == [bang]
