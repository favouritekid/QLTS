# -*- coding: utf-8 -*-
"""GĐ2-B (lát L1) — danh mục lỗi của hợp đồng API GĐ2-B bản 4 §5 (HĐ2 phần không cần route): mỗi dòng của bảng §5 do
``app/services/admission_review_errors.py`` dựng ra ĐÚNG mã HTTP + ``error_code`` + ``reason_code`` + trường thêm, đi qua ĐÚNG handler
đã đăng ký (``register_exception_handlers`` — đo cả dây nối, không gọi thẳng handler). Bảng kỳ vọng dưới đây gõ TAY theo hợp đồng
(nguồn thứ hai, độc lập với mô-đun). ``detail`` không chứa dữ liệu cá nhân (chỉ số công khai). Mỗi ca kiểm một dòng của §5.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.exception_handlers import register_exception_handlers
from app.services import admission_review_errors as e

pytestmark = pytest.mark.unit

#: (tên ca, hàm dựng lỗi, HTTP, error_code, phần thân KỲ VỌNG ngoài ``detail`` / ``error_code``) — hợp đồng §5, gõ tay.
HOP_DONG_5 = [
    ("dot_sai", lambda: e.review_round_invalid(7), 400, "VALIDATION_ERROR",
     {"reason_code": "review_round_invalid", "admission_round_id": 7}),
    # Phụ lục HĐ4 E10 §G1 (owner G1 24-11): đợt đã lưu trữ.
    ("dot_da_luu_tru", lambda: e.review_round_archived(8), 400, "VALIDATION_ERROR",
     {"reason_code": "review_round_archived", "admission_round_id": 8}),
    ("san_trung", lambda: e.review_floor_duplicate([5, 3, 5]), 400, "VALIDATION_ERROR",
     {"reason_code": "review_floor_duplicate", "duplicate_offering_academic_info_ids": [3, 5]}),
    ("san_sai_hoc_vu", lambda: e.review_floor_bad_member([9, 2, 9], 2026), 400, "VALIDATION_ERROR",
     {"reason_code": "review_floor_bad_member", "offering_academic_info_ids": [2, 9]}),
    ("khong_co_lan_xet", e.review_session_not_found, 404, "RESOURCE_NOT_FOUND",
     {"reason_code": "review_session_not_found"}),
    ("khong_co_luot", e.review_run_not_found, 404, "RESOURCE_NOT_FOUND", {"reason_code": "review_run_not_found"}),
    ("chua_co_bang_chi_tieu", lambda: e.review_quota_table_missing(2026), 409, "REVIEW_QUOTA_TABLE_MISSING",
     {"reason_code": "review_quota_table_missing", "academic_year": 2026}),
    ("phien_ban_cu", lambda: e.review_session_stale(4), 409, "REVIEW_SESSION_STALE",
     {"reason_code": "review_session_stale", "current_version": 4}),
    ("khong_con_nhap_co_trang_thai", lambda: e.review_session_not_draft("cancelled"), 409, "REVIEW_SESSION_NOT_DRAFT",
     {"reason_code": "review_session_not_draft", "status": "cancelled"}),
    ("khong_con_nhap_khong_trang_thai", e.review_session_not_draft, 409, "REVIEW_SESSION_NOT_DRAFT",
     {"reason_code": "review_session_not_draft"}),
    ("dang_chay", e.review_run_in_progress, 409, "REVIEW_RUN_IN_PROGRESS", {"reason_code": "review_run_in_progress"}),
    ("luot_chua_xong", lambda: e.review_run_not_done("running"), 409, "REVIEW_RUN_NOT_DONE",
     {"reason_code": "review_run_not_done", "status": "running"}),
    ("che_do_hoc_phi_sai", e.fee_gate_mode_invalid, 503, "REVIEW_CONFIG_UNAVAILABLE",
     {"reason_code": "fee_gate_mode_invalid"}),
    ("thieu_loai_giay_cu_tru", e.residence_proof_doc_type_missing, 503, "REVIEW_CONFIG_UNAVAILABLE",
     {"reason_code": "residence_proof_doc_type_missing"}),
    ("hoc_vu_dang_co_san", lambda: e.AcademicInfoInReviewFloor(3, 2026, "draft"), 409, "ACADEMIC_INFO_IN_REVIEW_FLOOR", {}),
    ("thieu_muc_uu_tien", lambda: e.PriorityRateNotConfigured(
        table="priority_object_config", academic_year=2026, missing_codes=["01"]), 503, "PRIORITY_RATE_NOT_CONFIGURED",
     {"table": "priority_object_config", "academic_year": 2026, "missing_codes": ["01"]}),
    # ── S1 "lần xét theo danh sách" (hợp đồng API S1 §5 + bổ sung 1 §3, §4) — thêm dòng, không đổi dòng cũ ──
    ("s1_quyet_dinh_cu_thieu_nua", e.old_decision_incomplete, 400, "VALIDATION_ERROR",
     {"reason_code": "old_decision_incomplete"}),
    ("s1_quyet_dinh_cu_sai_pham_vi", e.old_decision_scope_invalid, 400, "VALIDATION_ERROR",
     {"reason_code": "old_decision_scope_invalid"}),
    ("s1_co_em_sai", lambda: e.review_members_invalid([{"line_no": 2, "error_code": "not_found", "text": "Câu giả"}]), 400,
     "VALIDATION_ERROR",
     {"reason_code": "review_members_invalid", "rows": [{"line_no": 2, "error_code": "not_found", "text": "Câu giả"}]}),
    ("s1_lua_chon_thieu_luot", e.based_on_run_id_required, 400, "VALIDATION_ERROR",
     {"reason_code": "based_on_run_id_required"}),
    ("s1_khong_co_em", e.review_member_not_found, 404, "RESOURCE_NOT_FOUND", {"reason_code": "review_member_not_found"}),
    ("s1_khong_phai_danh_sach", e.review_scope_not_list, 409, "REVIEW_SCOPE_NOT_LIST",
     {"reason_code": "review_scope_not_list"}),
    ("s1_qua_tran", lambda: e.review_member_limit(1000, 998), 409, "REVIEW_MEMBER_LIMIT",
     {"reason_code": "review_member_limit", "limit": 1000, "member_count": 998}),
    ("s1_danh_sach_rong", e.review_list_empty, 409, "REVIEW_LIST_EMPTY", {"reason_code": "review_list_empty"}),
    ("s1_em_doi_nam", lambda: e.review_member_year_changed(["HS-2026-00007"]), 409, "REVIEW_MEMBER_YEAR_CHANGED",
     {"reason_code": "review_member_year_changed", "count": 1, "profile_codes": ["HS-2026-00007"]}),
    ("s1_quyet_dinh_cu_da_doi", e.review_old_decision_changed, 409, "REVIEW_OLD_DECISION_CHANGED",
     {"reason_code": "review_old_decision_changed"}),
    ("s1_chua_tai_duoc", lambda: e.review_export_not_ready("Câu giả"), 409, "REVIEW_EXPORT_NOT_READY",
     {"reason_code": "review_export_not_ready"}),
    ("s1_dau_vao_da_doi", e.run_input_outdated, 409, "RUN_INPUT_OUTDATED", {"reason_code": "run_input_outdated"}),
    # ── S2: số em trên Quyết định cũ, dấu "đưa nhầm" ──
    ("s2_so_tren_giay_trung_nganh", lambda: e.review_cap_duplicate([7, 5, 7], [2, 0]), 400, "VALIDATION_ERROR",
     {"reason_code": "review_cap_duplicate", "offering_academic_info_ids": [5, 7], "paper_only_rows": [0, 2]}),
    ("s2_so_tren_giay_sai_nganh", lambda: e.review_cap_bad_member([9, 4], 2026), 400, "VALIDATION_ERROR",
     {"reason_code": "review_cap_bad_member", "offering_academic_info_ids": [4, 9]}),
    ("s2_dau_khong_phai_lan_bo_gan_nhat", e.member_mark_not_latest, 409, "MEMBER_MARK_NOT_LATEST",
     {"reason_code": "member_mark_not_latest"}),
    ("s2_dau_dang_dung_nhu_the", e.member_mark_unchanged, 400, "VALIDATION_ERROR", {"reason_code": "member_mark_unchanged"}),
]


@pytest.fixture(scope="module")
def may():
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/loi/{i}")
    def _nem(i: int):
        raise HOP_DONG_5[i][1]()

    return TestClient(app)


@pytest.mark.parametrize("i", range(len(HOP_DONG_5)), ids=[c[0] for c in HOP_DONG_5])
def test_moi_dong_hop_dong_5_dung_ma_va_than(may, i):
    _, dung, http, ma, phan = HOP_DONG_5[i]
    r = may.get("/loi/%d" % i)
    assert r.status_code == http, r.text
    than = r.json()
    assert than["error_code"] == ma
    assert isinstance(than["detail"], str) and than["detail"]
    assert {k: v for k, v in than.items() if k not in ("detail", "error_code")} == phan


#: Owner 25-11 (Q4 — ``gd2\gd2b\giao-dien\QUYET-DINH-OWNER-CAU-CHU-GD2B-Q1-Q6-2026-11-25.md``): câu 409 "lần xét vừa được sửa ở nơi
#: khác" BỎ đuôi "hãy tải lại rồi làm lại" (màn điểm sàn ĐÃ tự tải lại và hiện bảng so). Chép từ quyết định — KHÔNG đọc từ
#: ``e.MESSAGES`` (đọc từ mã thì sửa chữ vẫn xanh).
CAU_409_LAN_XET_VUA_SUA = "Lần xét đã được sửa ở nơi khác sau khi bạn mở."


def test_409_lan_xet_vua_sua_cau_owner_q4_qua_handler(may):
    i = next(k for k, c in enumerate(HOP_DONG_5) if c[0] == "phien_ban_cu")
    r = may.get("/loi/%d" % i)
    assert r.json()["detail"] == CAU_409_LAN_XET_VUA_SUA, r.text


def test_409_hoc_vu_dang_co_san_chi_toi_hai_thao_tac_lam_duoc():
    """Đặc tả §4.3: câu báo nêu lần xét nháp số N năm Y và HAI thao tác làm được (bỏ khỏi danh sách sàn / huỷ lần xét nháp)."""
    d = e.AcademicInfoInReviewFloor(3, 2026, "draft").detail
    assert "lần xét nháp số 3 năm 2026" in d
    assert "bỏ học vụ này khỏi danh sách sàn" in d and "huỷ lần xét nháp" in d


def test_409_hoc_vu_dang_co_san_o_lan_da_khoa_noi_mo_khoa_truoc():
    """Lần xét đã khoá không sửa được sàn, cũng không huỷ được ⇒ câu cũ sẽ chỉ người bấm tới hai việc không làm được."""
    d = e.AcademicInfoInReviewFloor(3, 2026, "locked").detail
    assert "lần xét số 3 năm 2026" in d and "mở khoá lần xét trước" in d
    assert "nháp" not in d and "huỷ" not in d


def test_san_sai_hoc_vu_cau_bao_neu_nam():
    assert "năm 2026" in e.review_floor_bad_member([1], 2026).detail


def test_so_tren_giay_sai_hoc_vu_cau_bao_neu_nam_khong_do_cho_nganh_da_xoa():
    """Ngành đã xoá mà đúng năm thì cổng lưu nhận, nên câu không được nêu nó làm lý do. Cách gỡ do màn nhập số nói, kèm tên ngành."""
    d = e.review_cap_bad_member([1], 2026).detail
    assert "năm 2026" in d and "xoá" not in d and "nhập" not in d


def test_moi_ma_ly_do_co_cau_bao():
    """Mỗi mã lý do của hợp đồng §5 có câu tiếng Việt riêng (không rơi về chính mã)."""
    ma = {
        "review_round_invalid", "review_round_archived", "review_floor_duplicate", "review_floor_bad_member",
        "review_session_not_found",
        "review_run_not_found", "review_quota_table_missing", "review_session_stale", "review_session_not_draft",
        "review_run_in_progress", "review_run_not_done", "fee_gate_mode_invalid", "residence_proof_doc_type_missing",
        # S1 (hợp đồng API S1 §5)
        "old_decision_incomplete", "old_decision_scope_invalid", "review_members_invalid", "based_on_run_id_required",
        "review_member_not_found", "review_scope_not_list", "review_member_limit", "review_list_empty",
        "review_member_year_changed", "review_old_decision_changed", "review_export_not_ready", "run_input_outdated",
        # S2
        "review_cap_duplicate", "review_cap_bad_member", "member_mark_not_latest", "member_mark_unchanged",
    }
    assert set(e.MESSAGES) == ma
    assert all(e.MESSAGES[k] and e.MESSAGES[k] != k for k in ma)
