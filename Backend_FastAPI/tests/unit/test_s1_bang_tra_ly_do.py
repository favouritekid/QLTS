# -*- coding: utf-8 -*-
"""S1 "lần xét theo danh sách" — bảng tra lý do, kết quả từng em, số đếm / bộ lọc / dòng xuất và tệp XLSX (module THUẦN, không CSDL).

* Bảng tra: chữ từng dòng ĐÚNG hợp đồng API S1 §6 (chép tay ở đây, không lấy từ mã); phủ HẾT mã máy xét sinh ra được — gom từ nguồn
  sinh mã, nên thêm mã mà quên bảng là đỏ.
* "Không đạt": bốn ca bốn câu khác nhau, đo cả trên dòng THẬT của máy xét.
* Số trên ô đếm = số dòng khi bấm lọc = số em trong tệp xuất.
* XLSX: đọc lại bằng openpyxl rồi so TỪNG Ô; họ tên mở đầu ``=`` vẫn là chữ.

Mỗi ca kiểm MỘT bất biến (thiết kế bản 4 §5.9 mục 12). Dữ liệu GIẢ.
"""
import ast
import inspect
import io
from datetime import date, datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.services import admission_review_member_view as V
from app.services import admission_review_reason_catalog as C
from app.services import admission_review_rules as R
from tests.unit import test_gd2b_luat_thuan as B

pytestmark = pytest.mark.unit

# ── bảng vàng: (mã, câu, nhóm, bước tiếp theo) — chép NGUYÊN hợp đồng ─────────────────────────────────────────────────
VANG_6_1 = (
    ("profile_draft", "Hồ sơ còn là bản nháp, chưa nộp", "profile_officer", "Hoàn thiện rồi nộp hồ sơ."),
    ("profile_rejected", "Hồ sơ đang ở trạng thái bị từ chối", "profile_officer", "Xem lý do từ chối, bổ sung rồi nộp lại."),
    ("profile_withdrawn", "Đã rút", "admin", "Nếu trường quyết định bỏ em khỏi lần xét, Admin bỏ em và ghi lý do."),
    (
        "withdrawal_fee_partly_refunded", "Đang chờ rút, đã hoàn một phần", "accountant",
        "Đối chiếu phiếu hoàn và số học phí còn giữ.",
    ),
    (
        "withdrawal_fee_short", "Đang chờ rút, học phí học kỳ 1 chưa đủ", "accountant",
        "Đối chiếu khoản học phí với yêu cầu rút.",
    ),
    (
        "status_not_in_pool", "Trạng thái hồ sơ chưa vào được bước xét (đang yêu cầu bổ sung)", "profile_officer",
        "Bổ sung theo yêu cầu rồi nộp lại.",
    ),
    (
        "legacy_approved_without_decision", "Đã phê duyệt theo cách cũ, chưa có Quyết định trong phần mềm", "admin",
        "Đối chiếu Quyết định giấy rồi quyết cách xử lý.",
    ),
    (
        "legacy_engine_state", "Hồ sơ còn ở luồng xét cũ (đã công bố hoặc danh sách chờ)", "admin",
        "Đưa hồ sơ về luồng hiện hành rồi kiểm lại.",
    ),
    ("tuition_not_cleared", "Học phí học kỳ 1 chưa đủ", "accountant", "Đối chiếu khoản học phí và chứng từ."),
    ("thieu_hoc_phi_hk1", "Chưa có khoản học phí học kỳ 1", "accountant", "Đối chiếu ngành xét và lập khoản học phí."),
    ("hoc_phi_chua_gan_nganh", "Khoản học phí học kỳ 1 chưa gắn ngành", "accountant", "Gắn ngành cho khoản học phí."),
    (
        "tuition_major_mismatch", "Học phí ghi khác ngành đang xét", "profile_officer",
        'Quản lý hoặc Admin mở hồ sơ. Còn nút "Yêu cầu sửa" thì bấm, tích "Cho phép đổi ngành", cán bộ soát nguyện vọng rồi nộp lại, kế '
        'toán xác nhận học phí. Không còn nút ấy, hoặc không sửa, thì Ban thư ký chọn "Loại khỏi lần này".',
    ),
    ("application_fee_not_cleared", "Chưa đóng hoặc miễn lệ phí xét tuyển", "accountant", "Đối chiếu lệ phí với chứng từ."),
    ("mandatory_document_missing", "Thiếu giấy bắt buộc", "profile_officer",
     "Nhắc em nộp, hoặc nộp lại giấy bị từ chối, rồi tải lên hồ sơ."),
    ("mandatory_document_not_verified", "Giấy bắt buộc chờ duyệt", "document_reviewer", "Mở hồ sơ để duyệt từng giấy."),
    ("document_config_missing", "Hồ sơ chưa có danh mục giấy bắt buộc", "admin", "Kiểm cấu hình giấy tờ của đường xét."),
    ("document_config_invalid", "Danh mục giấy bắt buộc của hồ sơ bị hỏng", "admin", "Kiểm cấu hình giấy tờ của đường xét."),
    (
        "da_co_quyet_dinh", "Đã có tên trong một Quyết định đang hiệu lực", "admin",
        "Đối chiếu Quyết định ấy; nếu đúng thì bỏ em khỏi danh sách.",
    ),
    ("cho_admin_quyet", "Quyết định trước của em đã bị huỷ, chờ cho phép xét lại", "admin", "Quyết có cho xét lại hay không."),
    (
        "reserved_in_other_session", "Đang giữ chỗ ở lần xét khác đã khoá", "admin",
        "Bỏ em khỏi danh sách này. Muốn xét lại em ở đây thì mở khoá lần xét kia trước.",
    ),
)
VANG_6_2 = (
    (
        "academic_info_deleted", "Ngành hoặc loại hình của nguyện vọng đã bị xoá", "admin",
        "Khôi phục ngành hoặc sửa nguyện vọng.",
    ),
    (
        "choice_academic_year_mismatch", "Nguyện vọng thuộc năm tuyển sinh khác", "profile_officer",
        "Sửa nguyện vọng về đúng năm của lần xét.",
    ),
    (
        "choice_config_incomplete", "Nguyện vọng thiếu đường xét, tổ hợp hoặc ngành", "profile_officer",
        "Chọn lại đủ đường xét, tổ hợp và ngành.",
    ),
    ("quota_not_configured", "Ngành chưa có chỉ tiêu", "admin", "Nhập chỉ tiêu ở Bảng chỉ tiêu năm."),
    ("group_missing", "Ngành chưa thuộc nhóm chỉ tiêu nào", "admin", "Xếp nhóm cho ngành ở Bảng chỉ tiêu năm."),
    ("floor_missing", "Lần xét chưa có điểm sàn cho ngành này", "admin", "Nhập điểm sàn cho ngành ở lần xét này."),
    ("target_level_not_configured", "Ngành chưa cấu hình trình độ đào tạo", "admin", "Khai trình độ đào tạo của ngành."),
    ("luong_khong_xac_dinh", "Không xác định được hồ sơ một hay nhiều nguyện vọng", "admin", "Kiểm dữ liệu hồ sơ."),
    ("nhieu_nv_khong_co_nv", "Hồ sơ chưa có nguyện vọng nào", "profile_officer", "Nhập nguyện vọng cho hồ sơ."),
    ("mot_nv_khong_co_dong_nguyen_vong", "Hồ sơ kiểu cũ chưa có dòng nguyện vọng", "admin", "Dựng dòng nguyện vọng cho hồ sơ."),
    ("mot_nv_nhieu_dong_nguyen_vong", "Hồ sơ kiểu cũ có nhiều dòng nguyện vọng", "admin", "Xác định dòng nguyện vọng đúng."),
    ("mot_nv_khong_xac_dinh_nganh", "Chưa xác định được ngành của hồ sơ", "profile_officer", "Chọn lại ngành trong hồ sơ."),
    (
        "mot_nv_khong_xac_dinh_duong_xet", "Chưa xác định được đường xét của hồ sơ", "profile_officer",
        "Chọn lại đường xét trong hồ sơ.",
    ),
    ("mot_nv_khong_xac_dinh_to_hop", "Hồ sơ chưa ghi tổ hợp đã chọn", "profile_officer", "Chọn tổ hợp trong hồ sơ."),
    ("mot_nv_khac_nganh", "Ngành trên nguyện vọng khác ngành của hồ sơ", "profile_officer", "Đối chiếu rồi sửa cho khớp."),
    ("mot_nv_khac_duong_xet", "Đường xét trên nguyện vọng khác của hồ sơ", "profile_officer", "Đối chiếu rồi sửa cho khớp."),
    (
        "mot_nv_khac_to_hop", "Tổ hợp trên nguyện vọng khác tổ hợp hồ sơ đã chọn", "profile_officer",
        "Đối chiếu rồi sửa cho khớp.",
    ),
    (
        "mot_nv_diem_lech", "Điểm ở nguyện vọng khác bảng điểm hồ sơ", "profile_officer",
        "Đối chiếu học bạ rồi sửa điểm cho khớp.",
    ),
    (
        "diem_hai_nguon_khac", "Hai bảng điểm của hồ sơ ghi khác nhau", "profile_officer",
        "Đối chiếu học bạ rồi sửa điểm cho khớp.",
    ),
    (
        "thieu_khu_vuc", "Chưa xác định được khu vực ưu tiên", "profile_officer",
        "Đối chiếu quá trình học và thông tin thường trú.",
    ),
    (
        "khu_vuc_cho_xac_minh", "Khu vực ưu tiên đang chờ xác minh", "profile_officer",
        "Xác minh trường từ học bạ rồi tính lại khu vực.",
    ),
    (
        "khu_vuc_thu_cong_khong_hieu_luc", "Khu vực ấn định tay không còn hiệu lực", "admin",
        "Ấn định lại hoặc cho tính lại khu vực.",
    ),
    (
        "khu_vuc_doi_sau_anh_chup", "Khu vực đã đổi so với lúc nộp hồ sơ", "profile_officer",
        "Đối chiếu quá trình học rồi tính lại khu vực.",
    ),
    (
        "khu_vuc_khong_tinh_lai_duoc", "Không tính lại được khu vực từ dữ liệu hiện có", "profile_officer",
        "Bổ sung quá trình học trong hồ sơ.",
    ),
    ("chua_co_muc_khu_vuc", "Chưa có mức điểm khu vực cho năm này", "admin", "Khai mức điểm khu vực của năm."),
    ("muc_khu_vuc_khong_nhat_quan", "Mức điểm khu vực của năm khai trùng nhau", "admin", "Sửa mức điểm khu vực của năm."),
    ("khong_xac_dinh_luat_cong_diem_kv", "Chưa xác định được luật cộng điểm khu vực", "admin", "Kiểm cấu hình đường xét."),
    ("khong_xac_dinh_luat_cong_diem_ut", "Chưa xác định được luật cộng điểm đối tượng", "admin", "Kiểm cấu hình đường xét."),
    ("thieu_ma_ho_so", "Hồ sơ chưa có số CCCD", "profile_officer", "Bổ sung số CCCD vào hồ sơ."),
    ("tham_chieu_trung", "Danh mục địa giới, khu vực hoặc dân tộc bị trùng", "admin", "Sửa danh mục rồi kiểm lại."),
    ("over_major_quota", "Vượt chỉ tiêu ngành", "secretary", "Quyết em nào được nhận vào chỗ còn lại."),
    ("tie_at_last_seat", "Bằng điểm ở chỗ cuối", "secretary", "Đối chiếu kết quả xếp chỗ."),
    (
        "over_session_cap", "Vượt số tối đa của lần xét", "secretary",
        "Quyết em nào được nhận. Thường do có em đã đổi ngành sau Quyết định cũ.",
    ),
    ("tie_at_session_cap", "Bằng điểm ở chỗ cuối của số tối đa", "secretary", "Đối chiếu kết quả xếp chỗ."),
    (
        "ethnic_priority_undetermined", "Chưa xác định được ưu tiên dân tộc", "secretary",
        "Quyết nhận không cộng điểm này, hoặc chờ em bổ sung giấy.",
    ),
)
#: ``ELIGIBILITY_FAIL:*`` tra theo phần đầu ⇒ ca riêng.
VANG_6_3 = (
    ("below_floor", "Dưới điểm sàn", "school_decision", "Đối chiếu điểm của nguyện vọng."),
    ("quota_closed", "Ngành đã đóng tuyển", "school_decision", "Tư vấn em đổi nguyện vọng."),
    ("MISSING_REQUIRED_SUBJECTS", "Thiếu điểm môn trong tổ hợp", "profile_officer", "Bổ sung điểm trong hồ sơ."),
    ("NO_VALID_SCORES", "Chưa có điểm hợp lệ", "profile_officer", "Nhập điểm trong hồ sơ."),
    ("INVALID_SUBJECT_GROUP", "Tổ hợp không hợp lệ với đường xét", "profile_officer", "Chọn lại tổ hợp."),
    ("MISSING_GPA_OVERALL", "Thiếu điểm trung bình cả năm", "profile_officer", "Bổ sung điểm trung bình trong hồ sơ."),
    ("BELOW_MIN_SCORE", "Tổng điểm dưới mức tối thiểu của đường xét", "school_decision", "Đối chiếu điểm của nguyện vọng."),
    ("BELOW_MIN_GPA", "Điểm trung bình dưới mức tối thiểu", "school_decision", "Đối chiếu điểm của nguyện vọng."),
    ("SUBJECT_BELOW_THRESHOLD", "Có môn dưới mức điểm tối thiểu", "school_decision", "Đối chiếu điểm của nguyện vọng."),
    ("GRADUATION_YEAR_OUT_OF_RANGE", "Năm tốt nghiệp ngoài khoảng cho phép", "school_decision", "Đối chiếu năm tốt nghiệp."),
    ("ELIGIBILITY_FAIL:*", "Không đạt điều kiện trình độ văn hoá", "profile_officer", "Đối chiếu bằng cấp trong hồ sơ."),
)
VANG_6_4 = (
    (
        "withdrawal_pending_unrefunded", "Đang chờ rút, chưa hoàn phí", "school_decision",
        "Đối chiếu tình trạng hoàn phí trước bước khoá.",
    ),
    (
        "same_citizen_admitted_previous_year", "Năm trước em đã trúng tuyển hoặc đang chiếm chỗ", "school_decision",
        "Đối chiếu hồ sơ năm trước.",
    ),
    ("offering_inactive", "Loại hình đang ngừng", "secretary", "Quyết có giữ nguyện vọng này không."),
    ("major_inactive", "Ngành đang ngừng", "secretary", "Quyết có giữ nguyện vọng này không."),
    (
        "residence_proof_missing", "Thiếu giấy xác nhận cư trú, đang tạm cộng điểm theo xã", "profile_officer",
        "Nhắc em nộp giấy xác nhận cư trú.",
    ),
    (
        "selected_in_other_draft_session", "Đang được xếp ở một lần xét nháp khác", "secretary",
        "Đối chiếu hai danh sách trước khi quyết.",
    ),
)
SAU_NHOM = (
    ("document_reviewer", "Người duyệt giấy"),
    ("accountant", "Kế toán"),
    ("profile_officer", "Cán bộ hồ sơ"),
    ("secretary", "Ban thư ký"),
    ("school_decision", "Trường cân nhắc"),
    ("admin", "Admin"),
)


# ── dựng dữ kiện ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _dong(tab="ineligible", codes=(), flags=(), per_choice=(), gaps=None, trang_thai="submitted"):
    return SimpleNamespace(
        tab=tab, reason_codes=list(codes), flags=list(flags), per_choice=list(per_choice), document_gaps=gaps,
        profile_status=trang_thai,
    )


def _nv(thu_tu, status, *codes):
    return {"display_order": thu_tu, "status": status, "reason_codes": list(codes)}


def _em(pid=7, ten="Họ Giả Một", mid=1):
    return SimpleNamespace(
        member_id=mid, profile_id=pid, academic_year=2026, full_name=ten,
        added_at=datetime(2026, 9, 1, tzinfo=timezone.utc), added_by_full_name="Người Giả",
    )


def _xem(dong, *, ten_giay=None, em=None, can_remove=False, noi_khac=False, lan_xet="draft"):
    return V.member_view(
        em or _em(), dong, document_names=ten_giay or {}, can_remove=can_remove, in_other_draft=noi_khac, session_status=lan_xet,
        outcome=None,
    )


def _muc(dong, **kw):
    return _xem(dong, **kw).item


def _khong_dat(*nv, codes=("all_choices_failed",)):
    return _muc(_dong("not_passed", codes=codes, per_choice=nv))["issues"]


def _dong_that(ket_qua):
    """Dòng THẬT của máy xét, ở đúng dạng đọc ra từ ``admission_review_row``."""
    return [SimpleNamespace(**r.column_values()) for r in ket_qua.rows]


# ═══════════════════════════════════════════ bảng tra = hợp đồng ═══════════════════════════════════════════
def _bang(muc):
    return [(e.code, e.text, e.owner_group, e.next_step) for e in muc]


def test_bang_trang_thai_tien_giay_dung_chu_hop_dong():
    assert _bang(C._STATUS_FEE_DOCUMENT) == list(VANG_6_1)


def test_bang_nguyen_vong_diem_cau_hinh_dung_chu_hop_dong():
    assert _bang(C._CHOICE_SCORE_CONFIG) == list(VANG_6_2)


def test_bang_ma_trong_tung_nguyen_vong_dung_chu_hop_dong():
    assert _bang(C._PER_CHOICE) == [r for r in VANG_6_3 if r[0] != "ELIGIBILITY_FAIL:*"]


def test_ma_trinh_do_van_hoa_tra_theo_phan_dau_dung_chu_hop_dong():
    e = C.reason_entry("ELIGIBILITY_FAIL:chua_tot_nghiep_thcs")
    assert ("ELIGIBILITY_FAIL:*", e.text, e.owner_group, e.next_step) == VANG_6_3[-1]


def test_bang_canh_bao_dung_sau_co_dung_chu_hop_dong():
    assert _bang(C.WARNINGS) == list(VANG_6_4) and len(VANG_6_4) == 6


def test_sau_nhom_xu_ly_dung_thu_tu_dung_nhan():
    assert C.OWNER_GROUPS == SAU_NHOM


def test_khong_ma_nao_khai_hai_lan_va_moi_nhom_co_that():
    ma = [e.code for e in C._REASONS]
    assert len(ma) == len(set(ma))
    assert {e.owner_group for e in (*C._REASONS, *C.WARNINGS)} <= {k for k, _ in SAU_NHOM}


# ═══════════════════════════════════════════ bảng tra phủ hết mã ═══════════════════════════════════════════
def _ma_ly_do_cua_luat():
    """Mọi hằng khai trong khối "mã lý do" của ``admission_review_rules`` (đọc nguồn — thêm hằng mới là tự vào ca này)."""
    nguon = inspect.getsource(R)
    dau, cuoi = nguon.index("# ── mã lý do"), nguon.index("# ── cờ (hợp đồng")
    assert dau < cuoi
    return {
        nut.targets[0].id: nut.value.value
        for nut in ast.parse(nguon[dau:cuoi]).body
        if isinstance(nut, ast.Assign) and isinstance(nut.value, ast.Constant)
    }


def test_ma_giu_cho_do_cong_dung_chung_sinh_la_ma_cua_may_xet():
    """Mã sinh ở cổng của bộ văn bản, bảng tra và máy xét chỉ đọc ⇒ hai mô-đun phải ghi cùng một chữ."""
    from app.services import council_set_gate_service as cong

    em = SimpleNamespace(qd_hieu_luc_id=None, qd_chuoi_id=None, cho_quyet_id=None, dau_appsheet=False, held_session_id=9)
    assert cong.decision_state_block_reason(em) == [R.RESERVED_IN_OTHER_SESSION]


def test_bang_tra_phu_het_ma_cua_luat_may_xet():
    ma = _ma_ly_do_cua_luat()
    assert len(ma) >= 25, "tiền đề: đọc được khối hằng (không so tập rỗng)"
    assert [v for v in ma.values() if v not in C.REASON_BY_CODE] == []


def test_bang_tra_phu_het_ma_chan_cua_cong_du_lieu():
    """Mã E6 / E7 đi thẳng từ ``council_set_gate_service`` vào ``reason_codes``. Trừ hai mã trạng thái của GĐ1, các mã chỉ sinh khi
    dựng bộ văn bản (chế độ ``council_set``), và dấu trúng tuyển AppSheet (lần xét đổi nó thành CỜ, không phải mã trượt — ca sau)."""
    from app.services import council_set_gate_service as cong

    bo = {"trang_thai_chan", "trang_thai_la", R.E7_APPSHEET_CODE, *cong.COUNCIL_SET_ONLY_CODES}
    can = set(cong.BLOCK_REASONS) - bo
    assert len(can) >= 25
    assert sorted(can - set(C.REASON_BY_CODE)) == []


def test_dau_appsheet_khong_bao_gio_la_ma_truot():
    """Căn cứ của phép trừ ở ca trên, đo trên luật thật ở phạm vi danh sách."""
    dong = B._dong(B._ho_so(status="draft", dau_appsheet=True), run=B._run(scope_kind="list"))
    assert (dong.reason_codes, dong.flags) == (("profile_draft",), (R.E7_APPSHEET_CODE,))


def test_bang_tra_phu_het_ma_cau_hinh_giay():
    from app.services.document_review_rules import DOCUMENT_CONFIG_INVALID, DOCUMENT_CONFIG_MISSING

    assert {DOCUMENT_CONFIG_INVALID, DOCUMENT_CONFIG_MISSING} <= set(C.REASON_BY_CODE)


def test_bang_tra_phu_het_ma_truot_cua_cong_nguyen_vong():
    from app.services.admission_scoring_service import DisqualificationReason

    assert [m.value for m in DisqualificationReason if m.value not in C.REASON_BY_CODE] == []


def test_moi_co_cua_luat_hoac_la_canh_bao_hoac_da_quyet_la_khong():
    """Cờ mới mà không ai quyết có tính cảnh báo không ⇒ đỏ."""
    co = {v for k, v in vars(R).items() if k.startswith("FLAG_") and isinstance(v, str)}
    khong_tinh = {"dau_trung_tuyen_appsheet", "quota_closed", "ethnic_priority_undetermined"}
    assert co == set(C.WARNING_BY_FLAG) | khong_tinh and not khong_tinh & set(C.WARNING_BY_FLAG)


def test_ma_tren_dong_that_cua_may_xet_deu_co_trong_bang():
    """Đi từ đầu ra THẬT của luật (năm / danh sách, đủ bốn tab), không từ danh sách hằng."""
    dong = _dong_that(B._run_hon_hop()) + _dong_that(
        B._chay(
            B._ho_so(1, status="draft", nvs=[], tuition=None, app_fees=(), docs={}, thieu_ma_ho_so=True),
            B._ho_so(2, status="withdrawal_pending", tuition=R.FeeFacts(1, "partial", D("1"))),
            B._ho_so(3, nvs=[B._nv(31, 1, B.HV1, subject_total=D("5")), B._nv(32, 2, B.HV2, subject_total=D("5"))]),
            run=B._run(scope_kind="list"),
        )
    )
    assert {r.tab for r in dong} == {"auto", "needs_decision", "not_passed", "ineligible"}
    for r in dong:
        assert _xem(r).unknown_codes == (), r


# ── mã lạ (hợp đồng §6.5) ──
def test_ma_la_hien_ro_ma_va_giao_admin_khong_nem_loi():
    muc = _muc(_dong(codes=["ma_chua_ai_biet"]))["issues"]
    assert [(m["text"], m["owner_group"], m["next_step"]) for m in muc] == [
        ("Lý do khác (mã: ma_chua_ai_biet)", "admin", "Báo Admin kiểm mã lý do này.")
    ]


def test_ma_la_duoc_bao_cho_noi_goi_ke_ca_khi_nam_trong_nguyen_vong():
    dong = _dong("not_passed", ["all_choices_failed", "la_1"], per_choice=[_nv(1, "failed_gate", "la_2", "BELOW_MIN_GPA")])
    assert _xem(dong).unknown_codes == ("la_1", "la_2")


# ═══════════════════════════════════════════ kết quả từng em ═══════════════════════════════════════════
@pytest.mark.parametrize(
    "dong, mong, nhan",
    [
        (None, "not_checked", "Chưa kiểm"),
        (_dong("auto"), "passed", "Đạt"),
        (_dong("auto", flags=["major_inactive"]), "passed_with_warning", "Đạt, có cảnh báo"),
        (_dong("needs_decision", ["over_major_quota"]), "needs_decision", "Cần quyết"),
        (_dong("ineligible", ["thieu_khu_vuc"]), "incomplete", "Chưa đủ"),
        (_dong("not_passed", ["all_choices_failed"], per_choice=[_nv(1, "below_floor", "below_floor")]), "not_passed", "Không đạt"),
        (_dong("ineligible", ["profile_withdrawn", "tuition_not_cleared"]), "withdrawn", "Đã rút"),
    ],
)
def test_ket_qua_va_nhan_theo_dong(dong, mong, nhan):
    muc = _muc(dong)
    assert (muc["result"], muc["result_label"]) == (mong, nhan)


@pytest.mark.parametrize("co", ["dau_trung_tuyen_appsheet", "quota_closed", "ethnic_priority_undetermined"])
def test_co_khong_tinh_canh_bao_thi_van_la_dat(co):
    muc = _muc(_dong("auto", flags=[co]))
    assert (muc["result"], muc["warnings"]) == ("passed", [])


def test_tab_la_thi_loi_khong_doan_ket_qua():
    with pytest.raises(V.UnknownReviewTab):
        _muc(_dong("excluded"))


def test_em_da_rut_chi_mot_muc_khong_giuc_giay_to_hoc_phi():
    muc = _muc(_dong("ineligible", ["mandatory_document_missing", "profile_withdrawn", "thieu_hoc_phi_hk1"],
                     gaps={"missing": ["cccd"], "not_verified": []}))
    assert [m["code"] for m in muc["issues"]] == ["profile_withdrawn"]


def test_em_dat_khong_co_muc_con_thieu():
    muc = _muc(_dong("auto", flags=["withdrawal_pending_unrefunded"]))
    assert (muc["issues"], [w["code"] for w in muc["warnings"]]) == ([], ["withdrawal_pending_unrefunded"])


# ── cảnh báo "đang được xếp ở nơi khác" theo lúc xem, không theo cờ đã ghi (bổ sung 5 §1) ──
XEP_NOI_KHAC = "selected_in_other_draft_session"


@pytest.mark.parametrize("da_ghi", [True, False], ids=["co_co_da_ghi", "khong_co_co"])
@pytest.mark.parametrize("dang_xep", [True, False], ids=["dang_xep_noi_khac", "khong_con_xep"])
def test_canh_bao_xep_noi_khac_theo_luc_xem(da_ghi, dang_xep):
    muc = _muc(_dong("auto", flags=[XEP_NOI_KHAC] if da_ghi else []), noi_khac=dang_xep)
    assert (muc["result"], [w["code"] for w in muc["warnings"]]) == (
        ("passed_with_warning", [XEP_NOI_KHAC]) if dang_xep else ("passed", [])
    )


def test_canh_bao_khac_van_theo_co_da_ghi():
    muc = _muc(_dong("auto", flags=["major_inactive", XEP_NOI_KHAC]))
    assert [w["code"] for w in muc["warnings"]] == ["major_inactive"]


def test_em_chua_kiem_thi_khong_canh_bao_du_dang_xep_noi_khac():
    muc = _muc(None, noi_khac=True)
    assert (muc["result"], muc["warnings"]) == ("not_checked", [])


# ── lần xét không còn nháp ⇒ không chỉ việc nào của bảng tra (bổ sung 5 §5); mỗi trạng thái MỘT câu chung, gõ TAY ──
CAU_NGOAI_NHAP = {
    "cancelled": "Lần xét đã huỷ, không còn việc phải làm ở đây.",
    "locked": "Lần xét đã khoá. Muốn sửa thì Admin mở khoá lần xét trước.",
}
NGOAI_NHAP = pytest.mark.parametrize("lan_xet", sorted(CAU_NGOAI_NHAP))


def _moi_ma_moi_co():
    """Từng mã và từng cờ của bảng tra, mỗi thứ một dòng — thêm mã mới là tự vào ca dưới."""
    dong = [_dong(codes=[e.code]) for e in C._REASONS if e.code != "ELIGIBILITY_FAIL:*"]
    dong += [_dong("auto", flags=[e.code]) for e in C.WARNINGS] + [_dong(codes=["ma_la"])]
    dong.append(_dong("not_passed", ["all_choices_failed"], per_choice=[_nv(1, "failed_gate", "BELOW_MIN_GPA")]))
    return dong


@NGOAI_NHAP
def test_lan_xet_khong_con_nhap_thi_khong_muc_nao_chi_viec(lan_xet):
    so_muc = 0
    for dong in _moi_ma_moi_co():
        for trang_thai in ("submitted", "withdrawal_pending", "enrolled", "approved"):
            dong.profile_status = trang_thai
            muc = _muc(dong, noi_khac=True, lan_xet=lan_xet)
            cac = [*muc["issues"], *muc["warnings"]]
            assert {m["next_step"] for m in cac} == {CAU_NGOAI_NHAP[lan_xet]}, dong
            so_muc += len(cac)
    assert so_muc > 100  # tiền đề: thật sự có mục để so


@NGOAI_NHAP
def test_lan_xet_khong_con_nhap_van_giu_ly_do_va_nhom_xu_ly(lan_xet):
    dong = _dong("needs_decision", ["quota_not_configured", "floor_missing"], flags=["major_inactive"])
    nhap, sau = _muc(dong), _muc(dong, lan_xet=lan_xet)
    bo = lambda muc: [{k: v for k, v in m.items() if k != "next_step"} for m in (*muc["issues"], *muc["warnings"])]  # noqa: E731
    assert bo(nhap) == bo(sau) and bo(sau) and nhap["result"] == sau["result"]


def test_moi_trang_thai_ngoai_nhap_co_cau_rieng():
    """Câu của "đã huỷ" nói sai ở lần xét đã khoá. Thêm trạng thái mới (ký) ⇒ phải có câu riêng trước."""
    from app.models.admission_review import REVIEW_SESSION_STATUSES

    assert set(REVIEW_SESSION_STATUSES) == {"draft", *CAU_NGOAI_NHAP}


def test_ma_giay_kem_ten_loai_giay_khong_co_ten_thi_hien_ma():
    muc = _muc(
        _dong(codes=["mandatory_document_missing", "mandatory_document_not_verified"],
              gaps={"missing": ["hoc_ba_thpt", "ma_la"], "not_verified": ["giay_khai_sinh"]}),
        ten_giay={"hoc_ba_thpt": "Học bạ THPT", "giay_khai_sinh": "Giấy khai sinh"},
    )
    assert [(m["code"], m["detail"]) for m in muc["issues"]] == [
        ("mandatory_document_missing", "Học bạ THPT; ma_la"),
        ("mandatory_document_not_verified", "Giấy khai sinh"),
    ]


def test_ma_khac_khong_co_chi_tiet():
    assert [m["detail"] for m in _muc(_dong(codes=["thieu_khu_vuc", "profile_draft"]))["issues"]] == [None, None]


def test_muc_xep_theo_thu_tu_bang_khong_theo_chu():
    """Việc của hồ sơ trước, cấu hình sau — ``reason_codes`` trong CSDL sắp theo chữ."""
    ma = sorted(
        ["quota_not_configured", "profile_draft", "application_fee_not_cleared", "mandatory_document_missing", "thieu_ma_ho_so"]
    )
    assert [m["code"] for m in _muc(_dong(codes=ma))["issues"]] == [
        "profile_draft", "application_fee_not_cleared", "mandatory_document_missing", "quota_not_configured", "thieu_ma_ho_so",
    ]


def test_ma_ho_so_hien_thi():
    assert _muc(None, em=_em(pid=42))["profile_code"] == "HS-2026-00042"


def test_ho_ten_trong_thi_tra_chuoi_rong():
    assert _muc(None, em=_em(ten=None))["full_name"] == ""


# ── thiếu giấy khi hồ sơ không nhận giấy (bổ sung 3 §4) ──
CHO_RUT = ("school_decision", "Hồ sơ đang chờ rút nên chưa nhận thêm giấy. Quyết việc rút trước, rồi mới bổ sung giấy.")
KHOA_GIAY = ("admin", "Hồ sơ đang ở bước không nhận thêm giấy. Đưa hồ sơ về bước bổ sung trước, rồi nhắc em nộp giấy.")


def _thieu_giay(trang_thai):
    """(nhóm, bước tiếp theo) của mục "Thiếu giấy bắt buộc" và của cảnh báo "Thiếu giấy xác nhận cư trú"."""
    muc = _muc(_dong(codes=["mandatory_document_missing"], flags=["residence_proof_missing"],
                     gaps={"missing": ["cccd"], "not_verified": []}, trang_thai=trang_thai))
    return [(m["owner_group"], m["next_step"]) for m in (*muc["issues"], *muc["warnings"])]


@pytest.mark.parametrize("trang_thai", ["draft", "submitted", "rejected", "resubmitted", "revision_requested"])
def test_thieu_giay_o_trang_thai_nhan_giay_thi_giao_can_bo_ho_so(trang_thai):
    assert _thieu_giay(trang_thai) == [
        ("profile_officer", "Nhắc em nộp, hoặc nộp lại giấy bị từ chối, rồi tải lên hồ sơ."),
        ("profile_officer", "Nhắc em nộp giấy xác nhận cư trú."),
    ]


def test_thieu_giay_khi_dang_cho_rut_thi_quyet_viec_rut_truoc():
    """Codex S6: trạng thái chờ rút khoá cả tải giấy lẫn ghi nhận bản giấy ⇒ không bảo Cán bộ hồ sơ "tải lên"."""
    assert _thieu_giay("withdrawal_pending") == [CHO_RUT, CHO_RUT]


@pytest.mark.parametrize("trang_thai", ["reviewing", "approved"])
def test_thieu_giay_o_trang_thai_khoa_giay_khac_thi_giao_admin(trang_thai):
    assert _thieu_giay(trang_thai) == [KHOA_GIAY, KHOA_GIAY]


def test_nhan_giay_hay_khong_hoi_dung_luat_cua_nut_tai_giay():
    """Mọi trạng thái hồ sơ: bước "tải lên" chỉ hiện khi luật của nút tải giấy cho tải."""
    from app.services.admission_document_policy import APPLICANT_DOC_MUTATION_STATES
    from app.services.admission_state_machine import ALLOWED_TRANSITIONS

    moi = {str(getattr(s, "value", s)) for s in ALLOWED_TRANSITIONS}
    assert len(moi) >= 14 and APPLICANT_DOC_MUTATION_STATES <= moi  # tiền đề: đọc được danh mục trạng thái
    assert {t for t in moi if _thieu_giay(t)[0][0] == "profile_officer"} == set(APPLICANT_DOC_MUTATION_STATES)


NHAP_HOC = (
    "school_decision",
    "Hồ sơ đã nhập học nên không nhận hay duyệt thêm giấy và không đưa về bước trước được. Quyết cách xử lý phần giấy này của em.",
)


def _giay_cho_duyet(trang_thai):
    (muc,) = _muc(_dong(codes=["mandatory_document_not_verified"], gaps={"missing": [], "not_verified": ["cccd"]},
                        trang_thai=trang_thai))["issues"]
    return muc["owner_group"], muc["next_step"]


def test_thieu_giay_cua_em_da_nhap_hoc_thi_truong_quyet():
    """Codex R6: đã nhập học là trạng thái cuối, không có đường đưa về bước bổ sung ⇒ không bảo Admin làm việc không làm được."""
    assert _thieu_giay("enrolled") == [NHAP_HOC, NHAP_HOC]


def test_giay_cho_duyet_cua_em_da_nhap_hoc_thi_truong_quyet():
    assert _giay_cho_duyet("enrolled") == NHAP_HOC


def test_duyet_giay_hay_khong_hoi_dung_luat_cua_nut_duyet():
    """Mọi trạng thái hồ sơ: bước "duyệt từng giấy" chỉ hiện khi luật của nút duyệt cho duyệt."""
    from app.services.admission_document_policy import REVIEWER_DOC_MUTATION_BLOCKED_STATES
    from app.services.admission_state_machine import ALLOWED_TRANSITIONS

    moi = {s.value for s in ALLOWED_TRANSITIONS}
    assert REVIEWER_DOC_MUTATION_BLOCKED_STATES and REVIEWER_DOC_MUTATION_BLOCKED_STATES <= moi  # tiền đề
    assert {t for t in moi if _giay_cho_duyet(t)[0] != "document_reviewer"} == set(REVIEWER_DOC_MUTATION_BLOCKED_STATES)


def test_cau_dua_ve_buoc_bo_sung_chi_hien_khi_con_duong_di():
    """Đi theo bảng chuyển trạng thái: nơi nào còn đường tới một trạng thái nhận giấy thì mới được bảo "gỡ trạng thái rồi bổ sung giấy"."""
    from app.services.admission_document_policy import APPLICANT_DOC_MUTATION_STATES
    from app.services.admission_state_machine import ALLOWED_TRANSITIONS, get_allowed_transitions

    def toi_duoc(tu):
        da, cho = set(), [tu]
        while cho:
            for t in get_allowed_transitions(cho.pop()) - da:
                da.add(t)
                cho.append(t)
        return da

    khoa = {s.value for s in ALLOWED_TRANSITIONS} - set(APPLICANT_DOC_MUTATION_STATES)
    con_duong = {t for t in khoa if toi_duoc(t) & set(APPLICANT_DOC_MUTATION_STATES)}
    assert {t for t in khoa if _thieu_giay(t)[0] in (KHOA_GIAY, CHO_RUT)} == con_duong
    assert "enrolled" in khoa - con_duong  # tiền đề: có ca hết đường


def test_da_nhap_hoc_thieu_giay_tren_dong_that_cua_may_xet():
    (dong,) = _dong_that(B._chay(B._ho_so(1, status="enrolled", docs={}), run=B._run(scope_kind="list")))
    muc = next(m for m in _muc(dong)["issues"] if m["code"] == "mandatory_document_missing")
    assert (muc["owner_group"], muc["next_step"]) == NHAP_HOC


def test_cho_rut_chi_doi_muc_nop_giay_muc_khac_giu_nguyen():
    """Giấy CHỜ DUYỆT vẫn duyệt được khi chờ rút; mục học phí không đổi."""
    muc = _muc(_dong(codes=["mandatory_document_not_verified", "withdrawal_fee_short"],
                     gaps={"missing": [], "not_verified": ["cccd"]}, trang_thai="withdrawal_pending"))
    assert [(m["code"], m["owner_group"]) for m in muc["issues"]] == [
        ("withdrawal_fee_short", "accountant"), ("mandatory_document_not_verified", "document_reviewer"),
    ]


def test_cho_rut_thieu_giay_tren_dong_that_cua_may_xet():
    """Khoá tên cột trạng thái mà bảng kiểm đọc với dòng máy xét GHI."""
    (dong,) = _dong_that(B._chay(B._ho_so(1, status="withdrawal_pending", docs={}), run=B._run(scope_kind="list")))
    muc = next(m for m in _muc(dong)["issues"] if m["code"] == "mandatory_document_missing")
    assert (muc["owner_group"], muc["next_step"]) == CHO_RUT


# ── "Không đạt" (hợp đồng §6.3) ──
BON_CA = {
    "duoi_san": ((_nv(1, "below_floor", "below_floor"), _nv(2, "below_floor", "below_floor")), "Mọi nguyện vọng dưới điểm sàn"),
    "dong_tuyen": ((_nv(1, "quota_closed", "quota_closed"), _nv(2, "quota_closed", "quota_closed")),
                   "Mọi ngành đăng ký đã đóng tuyển"),
    "truot_cong": ((_nv(1, "failed_gate", "BELOW_MIN_GPA"), _nv(2, "failed_gate", "BELOW_MIN_SCORE")),
                   "Không nguyện vọng nào qua điều kiện xét"),
    "pha_tron": ((_nv(1, "below_floor", "below_floor"), _nv(2, "quota_closed", "quota_closed")), "Không nguyện vọng nào đạt"),
}


@pytest.mark.parametrize("ca", sorted(BON_CA))
def test_khong_dat_dung_cau_theo_tung_kieu_truot(ca):
    nv, cau = BON_CA[ca]
    muc = _khong_dat(*nv)
    assert [(m["code"], m["text"], m["owner_group"], m["next_step"]) for m in muc] == [
        ("all_choices_failed", cau, "school_decision", "Đối chiếu điểm và nguyện vọng của em, rồi quyết hướng xử lý.")
    ]


def test_khong_dat_bon_ca_bon_cau_khac_nhau():
    assert len({_khong_dat(*nv)[0]["text"] for nv, _ in BON_CA.values()}) == 4


def test_khong_dat_chi_tiet_neu_tung_nguyen_vong_theo_thu_tu():
    """``per_choice`` trong CSDL không hứa thứ tự ⇒ đưa vào ngược để thấy phép sắp."""
    muc = _khong_dat(_nv(2, "quota_closed", "quota_closed"), _nv(1, "below_floor", "below_floor"))
    assert muc[0]["detail"] == "NV1: dưới điểm sàn; NV2: ngành đã đóng tuyển"


def test_khong_dat_truot_dieu_kien_kem_cau_cua_tung_ma():
    muc = _khong_dat(_nv(1, "failed_gate", "BELOW_MIN_GPA", "ELIGIBILITY_FAIL:x"))
    assert muc[0]["detail"] == (
        "NV1: không qua điều kiện xét (Điểm trung bình dưới mức tối thiểu, Không đạt điều kiện trình độ văn hoá)"
    )


def test_khong_dat_ma_dong_tuyen_cua_em_khong_thanh_muc_rieng():
    muc = _khong_dat(_nv(1, "quota_closed", "quota_closed"), codes=("all_choices_failed", "quota_closed"))
    assert [m["code"] for m in muc] == ["all_choices_failed"]


def test_khong_dat_chi_vi_thieu_du_lieu_thi_them_muc_cho_can_bo_ho_so():
    muc = _khong_dat(_nv(1, "failed_gate", "NO_VALID_SCORES"), _nv(2, "failed_gate", "MISSING_REQUIRED_SUBJECTS"))
    assert [(m["code"], m["owner_group"]) for m in muc] == [
        ("all_choices_failed", "school_decision"),
        ("MISSING_REQUIRED_SUBJECTS", "profile_officer"),
        ("NO_VALID_SCORES", "profile_officer"),
    ]


def test_khong_dat_co_mot_nguyen_vong_truot_that_thi_khong_them_muc_thieu_du_lieu():
    muc = _khong_dat(_nv(1, "failed_gate", "NO_VALID_SCORES"), _nv(2, "below_floor", "below_floor"))
    assert [m["code"] for m in muc] == ["all_choices_failed"]


def test_khong_dat_tren_dong_that_cua_may_xet():
    """Khoá tên trạng thái ``per_choice`` mà bảng kiểm đọc với tên máy xét GHI: dưới sàn và đóng tuyển, đo từ luật."""
    duoi = B._ho_so(1, nvs=[B._nv(11, 1, B.HV1, subject_total=D("5"))])
    dong = B._ho_so(2, nvs=[B._nv(21, 1, B.HV2)])
    hv = {B.HV1: B._hv(B.HV1), B.HV2: B._hv(B.HV2, annual_quota=0), B.HV3: B._hv(B.HV3)}
    that = _dong_that(B._chay(duoi, dong, run=B._run(hv=hv, scope_kind="list")))
    assert {r.profile_id: _muc(r)["issues"][0]["text"] for r in that} == {
        1: "Mọi nguyện vọng dưới điểm sàn", 2: "Mọi ngành đăng ký đã đóng tuyển",
    }


# ═══════════════════════════════════════════ đếm = lọc = xuất ═══════════════════════════════════════════
def _danh_sach():
    """Chín em phủ đủ bảy kết quả và sáu nhóm; em 6 có HAI mục cùng nhóm (đếm em, không đếm mục)."""
    dong = [
        _dong("auto"),
        _dong("auto", flags=["major_inactive", "withdrawal_pending_unrefunded"]),
        _dong("needs_decision", ["over_major_quota"], flags=["residence_proof_missing"]),
        _dong("ineligible", ["mandatory_document_not_verified"], gaps={"missing": [], "not_verified": ["cccd"]}),
        _dong("ineligible", ["quota_not_configured", "tuition_not_cleared"]),
        _dong("ineligible", ["profile_draft", "thieu_ma_ho_so"]),
        _dong("not_passed", ["all_choices_failed"], per_choice=[_nv(1, "failed_gate", "NO_VALID_SCORES")]),
        _dong("ineligible", ["profile_withdrawn", "thieu_ma_ho_so"]),
        None,
    ]
    ten = ["Đặng Giả Ân", "Lê Giả Bình", "Đỗ Giả Ân", "Giả Tư", "Giả Năm", "Giả Sáu", "Giả Bảy", "Giả Tám", "Giả Chín"]
    return [_muc(d, em=_em(pid=100 + i, ten=ten[i], mid=i + 1)) for i, d in enumerate(dong)]


def _loc(items, result=None, owner_group=None, q=None):
    return V.filter_items(items, result=result, owner_group=owner_group, q=q)


def test_so_dem_theo_ket_qua_go_tay():
    assert V.result_counts(_danh_sach()) == {
        "passed": 1, "passed_with_warning": 1, "needs_decision": 1, "incomplete": 3, "not_passed": 1, "withdrawn": 1,
        "not_checked": 1, "action_needed": 5,
    }


def test_so_dem_theo_nhom_go_tay_dem_em_khong_dem_muc():
    assert [(g["code"], g["member_count"]) for g in V.owner_group_counts(_danh_sach())] == [
        ("document_reviewer", 1), ("accountant", 1), ("profile_officer", 3), ("secretary", 2), ("school_decision", 2), ("admin", 2),
    ]


def test_so_dem_bang_so_dong_khi_bam_loc():
    items = _danh_sach()
    for k, n in V.result_counts(items).items():
        assert len(_loc(items, result=k)) == n, k
    for g in V.owner_group_counts(items):
        assert len(_loc(items, owner_group=g["code"])) == g["member_count"], g["code"]


def test_loc_can_xu_ly_dung_ba_ket_qua():
    assert {i["result"] for i in _loc(_danh_sach(), result="action_needed")} == {"needs_decision", "incomplete", "not_passed"}


def test_ba_bo_loc_ket_hop_va():
    assert [i["profile_id"] for i in _loc(_danh_sach(), result="needs_decision", owner_group="profile_officer", q="an")] == [102]


@pytest.mark.parametrize("q, mong", [("an", [100, 102]), ("ÂN", [100, 102]), ("  đặng   giả ", [100]), ("dang gia an", [100]),
                                     ("hs-2026-00103", [103]), ("00104", [104]), ("", list(range(100, 109))), ("khongco", [])])
def test_tim_khong_phan_biet_dau_hoa_thuong(q, mong):
    assert [i["profile_id"] for i in _loc(_danh_sach(), q=q)] == mong


def test_dong_xuat_du_moi_em_dung_thu_tu_khi_khong_loc_nhom():
    items = _danh_sach()
    dong = V.export_rows(items, owner_group=None)
    assert [r[0] for r in dong] == [1, 2, 2, 3, 3, 4, 5, 5, 6, 6, 7, 7, 8, 9]
    assert list(dict.fromkeys(r[1] for r in dong)) == [i["profile_code"] for i in items]


def test_dong_xuat_loc_nhom_chi_muc_cua_nhom_ay():
    items = _loc(_danh_sach(), owner_group="secretary")
    dong = V.export_rows(items, owner_group="secretary")
    assert [(r[2], r[4], r[7]) for r in dong] == [
        ("Lê Giả Bình", "Cảnh báo", "Ban thư ký"), ("Đỗ Giả Ân", "Còn thiếu", "Ban thư ký"),
    ]


def test_em_khong_co_muc_nao_van_co_dong_xuat():
    dong = V.export_rows([_muc(_dong("auto"))], owner_group=None)
    assert dong == [(1, "HS-2026-00007", "Họ Giả Một", "Đạt", None, None, None, None, None)]


# ═══════════════════════════════════════════ XLSX ═══════════════════════════════════════════
def _doc_lai(heading, rows):
    from openpyxl import load_workbook

    from app.services.admission_review_member_export import build_workbook

    ws = load_workbook(io.BytesIO(build_workbook(heading=heading, rows=rows))).active
    return ws


DAU_TEP = [("Lần xét", "Lần 3 năm 2026"), ("Kết quả nháp, chưa giữ chỗ; đủ ở bước kiểm chưa phải trúng tuyển.", None)]


def test_xlsx_doc_lai_so_tung_o():
    rows = V.export_rows(_danh_sach(), owner_group=None)
    ws = _doc_lai(DAU_TEP, rows)
    assert ws.title == "Kiểm hồ sơ"
    assert (ws.cell(1, 1).value, ws.cell(1, 3).value) == ("Lần xét", "Lần 3 năm 2026")
    assert (ws.cell(2, 1).value, ws.cell(2, 3).value) == (DAU_TEP[1][0], None)
    assert [c.value for c in ws[4]] == list(V.EXPORT_HEADERS) and [c.value for c in ws[3]] == [None] * 9
    doc = [tuple(c.value for c in dong) for dong in ws.iter_rows(min_row=5)]
    assert doc == [tuple(r) for r in rows]


@pytest.mark.parametrize("ten", ["=1+1", "=HYPERLINK(\"http://example.invalid\",\"x\")", "+84", "-1", "@SUM(A1)"])
def test_xlsx_ho_ten_mo_dau_dau_bang_khong_thanh_cong_thuc(ten):
    ws = _doc_lai(DAU_TEP, V.export_rows([_muc(_dong("auto"), em=_em(ten=ten))], owner_group=None))
    o = ws.cell(5, 3)
    assert (o.value, o.data_type) == (ten, "s")


def test_xlsx_chu_o_phan_dau_cung_khong_thanh_cong_thuc():
    """Chữ người dùng gõ còn nằm ở phần đầu tệp (số Quyết định cũ)."""
    ws = _doc_lai([("Quyết định cũ", "=1+1")], [])
    assert (ws.cell(1, 3).value, ws.cell(1, 3).data_type) == ("=1+1", "s")


def test_xlsx_ky_tu_dieu_khien_trong_ho_ten_khong_lam_hong_tep():
    ws = _doc_lai(DAU_TEP, V.export_rows([_muc(_dong("auto"), em=_em(ten="Họ\x00 Giả\x0b\ufffe Một"))], owner_group=None))
    assert ws.cell(5, 3).value == "Họ Giả Một"


def test_ten_tep_va_chu_phan_dau():
    from app.services import admission_review_member_export as X

    assert X.export_filename(3, 2026) == "kiem-ho-so-lan-xet-3-nam-2026.xlsx"
    assert X.old_decision_text(None) == "Chưa gắn"
    assert X.old_decision_text({"number": "12/QĐ", "signed_on": date(2026, 9, 5)}) == "Số 12/QĐ, ngày ký 05/09/2026"
    # 17:30 UTC = 00:30 hôm sau giờ Việt Nam.
    assert X.checked_at_text(8, datetime(2026, 9, 5, 17, 30, tzinfo=timezone.utc)) == "00:30 ngày 06/09/2026 (lượt #8)"
    assert X.filter_text(result=None, owner_group=None) == "Toàn bộ danh sách"
    assert X.filter_text(result="action_needed", owner_group="accountant") == "Kết quả: Cần xử lý; Ai xử lý: Kế toán"


def test_ham_dung_tep_khong_co_cho_nhan_chu_tim():
    """Codex S7: số CCCD dán nhầm ở ô tìm từng nằm trong đầu tệp. Bất biến ở CHỮ KÝ: đường tải tệp không nhận chữ tìm vào bất cứ đâu."""
    from app.services import admission_review_member_export as X
    from app.services import admission_review_member_service as dv

    assert "q" not in inspect.signature(X.filter_text).parameters
    assert set(inspect.signature(dv.export_members).parameters) == {
        "db", "engine", "session_id", "scope_kinds", "can_manage", "result", "owner_group", "actor_user_id",
    }
