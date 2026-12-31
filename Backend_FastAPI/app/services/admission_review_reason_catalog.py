# app/services/admission_review_reason_catalog.py
"""S1 "lần xét theo danh sách" — BẢNG TRA lý do cho người đọc: mỗi mã máy xét sinh ra ⇒ câu dễ hiểu, nhóm xử lý, bước tiếp theo
(hợp đồng API S1 §6; chữ NGUYÊN VĂN hợp đồng). MỘT nguồn cho bảng kiểm (M1), khung chi tiết (M2) và tệp XLSX (M3); giao diện chỉ
hiện, không suy luật.

Module THUẦN: không CSDL, không log, không FastAPI. Mã mới của máy xét phải vào đây — ca khoá ``tests/unit/test_s1_bang_tra_ly_do.py``
gom mọi mã máy xét sinh ra được rồi so. Lúc chạy thật gặp mã lạ: :func:`reason_entry` trả một mục nói rõ mã và giao Admin
(:func:`is_known_reason` để nơi gọi ghi log cảnh báo) — không ném lỗi, không giấu.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Tuple

# ── nhóm xử lý (đúng thứ tự hiển thị) ─────────────────────────────────────────────────────────────────────────────────
GROUP_DOCUMENT_REVIEWER = "document_reviewer"
GROUP_ACCOUNTANT = "accountant"
GROUP_PROFILE_OFFICER = "profile_officer"
GROUP_SECRETARY = "secretary"
GROUP_SCHOOL_DECISION = "school_decision"
GROUP_ADMIN = "admin"
OWNER_GROUPS: Tuple[Tuple[str, str], ...] = (
    (GROUP_DOCUMENT_REVIEWER, "Người duyệt giấy"),
    (GROUP_ACCOUNTANT, "Kế toán"),
    (GROUP_PROFILE_OFFICER, "Cán bộ hồ sơ"),
    (GROUP_SECRETARY, "Ban thư ký"),
    (GROUP_SCHOOL_DECISION, "Trường cân nhắc"),
    (GROUP_ADMIN, "Admin"),
)
OWNER_GROUP_LABELS: Mapping[str, str] = dict(OWNER_GROUPS)


@dataclass(frozen=True)
class ReasonEntry:
    code: str
    text: str
    owner_group: str
    next_step: str


#: Bước gỡ khoản học phí ghi khác ngành — MỘT câu cho danh sách em và thẻ "Chốt lần xét" (``admission_review_outcome.BLOCKERS``). Việc bắt
#: đầu ở hồ sơ, kế toán không có nút đổi ngành mà chỉ xác nhận học phí ở bước cuối ⇒ hai màn cùng giao Cán bộ hồ sơ.
TUITION_MAJOR_MISMATCH_NEXT_STEP = (
    'Quản lý hoặc Admin mở hồ sơ. Còn nút "Yêu cầu sửa" thì bấm, tích "Cho phép đổi ngành", cán bộ soát nguyện vọng rồi nộp lại, kế '
    'toán xác nhận học phí. Không còn nút ấy, hoặc không sửa, thì Ban thư ký chọn "Loại khỏi lần này".'
)

#: Hợp đồng §6.1 — trạng thái, tiền, giấy.
_STATUS_FEE_DOCUMENT: Tuple[ReasonEntry, ...] = (
    ReasonEntry("profile_draft", "Hồ sơ còn là bản nháp, chưa nộp", GROUP_PROFILE_OFFICER, "Hoàn thiện rồi nộp hồ sơ."),
    ReasonEntry(
        "profile_rejected", "Hồ sơ đang ở trạng thái bị từ chối", GROUP_PROFILE_OFFICER,
        "Xem lý do từ chối, bổ sung rồi nộp lại.",
    ),
    ReasonEntry(
        "profile_withdrawn", "Đã rút", GROUP_ADMIN,
        "Nếu trường quyết định bỏ em khỏi lần xét, Admin bỏ em và ghi lý do.",
    ),
    ReasonEntry(
        "withdrawal_fee_partly_refunded", "Đang chờ rút, đã hoàn một phần", GROUP_ACCOUNTANT,
        "Đối chiếu phiếu hoàn và số học phí còn giữ.",
    ),
    ReasonEntry(
        "withdrawal_fee_short", "Đang chờ rút, học phí học kỳ 1 chưa đủ", GROUP_ACCOUNTANT,
        "Đối chiếu khoản học phí với yêu cầu rút.",
    ),
    ReasonEntry(
        "status_not_in_pool", "Trạng thái hồ sơ chưa vào được bước xét (đang yêu cầu bổ sung)", GROUP_PROFILE_OFFICER,
        "Bổ sung theo yêu cầu rồi nộp lại.",
    ),
    ReasonEntry(
        "legacy_approved_without_decision", "Đã phê duyệt theo cách cũ, chưa có Quyết định trong phần mềm", GROUP_ADMIN,
        "Đối chiếu Quyết định giấy rồi quyết cách xử lý.",
    ),
    ReasonEntry(
        "legacy_engine_state", "Hồ sơ còn ở luồng xét cũ (đã công bố hoặc danh sách chờ)", GROUP_ADMIN,
        "Đưa hồ sơ về luồng hiện hành rồi kiểm lại.",
    ),
    ReasonEntry("tuition_not_cleared", "Học phí học kỳ 1 chưa đủ", GROUP_ACCOUNTANT, "Đối chiếu khoản học phí và chứng từ."),
    ReasonEntry(
        "thieu_hoc_phi_hk1", "Chưa có khoản học phí học kỳ 1", GROUP_ACCOUNTANT,
        "Đối chiếu ngành xét và lập khoản học phí.",
    ),
    ReasonEntry(
        "hoc_phi_chua_gan_nganh", "Khoản học phí học kỳ 1 chưa gắn ngành", GROUP_ACCOUNTANT,
        "Gắn ngành cho khoản học phí.",
    ),
    ReasonEntry(
        "tuition_major_mismatch", "Học phí ghi khác ngành đang xét", GROUP_PROFILE_OFFICER, TUITION_MAJOR_MISMATCH_NEXT_STEP,
    ),
    ReasonEntry(
        "application_fee_not_cleared", "Chưa đóng hoặc miễn lệ phí xét tuyển", GROUP_ACCOUNTANT,
        "Đối chiếu lệ phí với chứng từ.",
    ),
    ReasonEntry(
        "mandatory_document_missing", "Thiếu giấy bắt buộc", GROUP_PROFILE_OFFICER,
        "Nhắc em nộp, hoặc nộp lại giấy bị từ chối, rồi tải lên hồ sơ.",
    ),
    ReasonEntry(
        "mandatory_document_not_verified", "Giấy bắt buộc chờ duyệt", GROUP_DOCUMENT_REVIEWER,
        "Mở hồ sơ để duyệt từng giấy.",
    ),
    ReasonEntry(
        "document_config_missing", "Hồ sơ chưa có danh mục giấy bắt buộc", GROUP_ADMIN,
        "Kiểm cấu hình giấy tờ của đường xét.",
    ),
    ReasonEntry(
        "document_config_invalid", "Danh mục giấy bắt buộc của hồ sơ bị hỏng", GROUP_ADMIN,
        "Kiểm cấu hình giấy tờ của đường xét.",
    ),
    ReasonEntry(
        "da_co_quyet_dinh", "Đã có tên trong một Quyết định đang hiệu lực", GROUP_ADMIN,
        "Đối chiếu Quyết định ấy; nếu đúng thì bỏ em khỏi danh sách.",
    ),
    ReasonEntry(
        "cho_admin_quyet", "Quyết định trước của em đã bị huỷ, chờ cho phép xét lại", GROUP_ADMIN,
        "Quyết có cho xét lại hay không.",
    ),
    ReasonEntry(
        "reserved_in_other_session", "Đang giữ chỗ ở lần xét khác đã khoá", GROUP_ADMIN,
        "Bỏ em khỏi danh sách này. Muốn xét lại em ở đây thì mở khoá lần xét kia trước.",
    ),
)

#: Hợp đồng §6.2 — nguyện vọng, điểm, khu vực, cấu hình.
_CHOICE_SCORE_CONFIG: Tuple[ReasonEntry, ...] = (
    ReasonEntry(
        "academic_info_deleted", "Ngành hoặc loại hình của nguyện vọng đã bị xoá", GROUP_ADMIN,
        "Khôi phục ngành hoặc sửa nguyện vọng.",
    ),
    ReasonEntry(
        "choice_academic_year_mismatch", "Nguyện vọng thuộc năm tuyển sinh khác", GROUP_PROFILE_OFFICER,
        "Sửa nguyện vọng về đúng năm của lần xét.",
    ),
    ReasonEntry(
        "choice_config_incomplete", "Nguyện vọng thiếu đường xét, tổ hợp hoặc ngành", GROUP_PROFILE_OFFICER,
        "Chọn lại đủ đường xét, tổ hợp và ngành.",
    ),
    ReasonEntry("quota_not_configured", "Ngành chưa có chỉ tiêu", GROUP_ADMIN, "Nhập chỉ tiêu ở Bảng chỉ tiêu năm."),
    ReasonEntry("group_missing", "Ngành chưa thuộc nhóm chỉ tiêu nào", GROUP_ADMIN, "Xếp nhóm cho ngành ở Bảng chỉ tiêu năm."),
    ReasonEntry("floor_missing", "Lần xét chưa có điểm sàn cho ngành này", GROUP_ADMIN, "Nhập điểm sàn cho ngành ở lần xét này."),
    ReasonEntry(
        "target_level_not_configured", "Ngành chưa cấu hình trình độ đào tạo", GROUP_ADMIN,
        "Khai trình độ đào tạo của ngành.",
    ),
    ReasonEntry(
        "luong_khong_xac_dinh", "Không xác định được hồ sơ một hay nhiều nguyện vọng", GROUP_ADMIN,
        "Kiểm dữ liệu hồ sơ.",
    ),
    ReasonEntry("nhieu_nv_khong_co_nv", "Hồ sơ chưa có nguyện vọng nào", GROUP_PROFILE_OFFICER, "Nhập nguyện vọng cho hồ sơ."),
    ReasonEntry(
        "mot_nv_khong_co_dong_nguyen_vong", "Hồ sơ kiểu cũ chưa có dòng nguyện vọng", GROUP_ADMIN,
        "Dựng dòng nguyện vọng cho hồ sơ.",
    ),
    ReasonEntry(
        "mot_nv_nhieu_dong_nguyen_vong", "Hồ sơ kiểu cũ có nhiều dòng nguyện vọng", GROUP_ADMIN,
        "Xác định dòng nguyện vọng đúng.",
    ),
    ReasonEntry(
        "mot_nv_khong_xac_dinh_nganh", "Chưa xác định được ngành của hồ sơ", GROUP_PROFILE_OFFICER,
        "Chọn lại ngành trong hồ sơ.",
    ),
    ReasonEntry(
        "mot_nv_khong_xac_dinh_duong_xet", "Chưa xác định được đường xét của hồ sơ", GROUP_PROFILE_OFFICER,
        "Chọn lại đường xét trong hồ sơ.",
    ),
    ReasonEntry(
        "mot_nv_khong_xac_dinh_to_hop", "Hồ sơ chưa ghi tổ hợp đã chọn", GROUP_PROFILE_OFFICER,
        "Chọn tổ hợp trong hồ sơ.",
    ),
    ReasonEntry(
        "mot_nv_khac_nganh", "Ngành trên nguyện vọng khác ngành của hồ sơ", GROUP_PROFILE_OFFICER,
        "Đối chiếu rồi sửa cho khớp.",
    ),
    ReasonEntry(
        "mot_nv_khac_duong_xet", "Đường xét trên nguyện vọng khác của hồ sơ", GROUP_PROFILE_OFFICER,
        "Đối chiếu rồi sửa cho khớp.",
    ),
    ReasonEntry(
        "mot_nv_khac_to_hop", "Tổ hợp trên nguyện vọng khác tổ hợp hồ sơ đã chọn", GROUP_PROFILE_OFFICER,
        "Đối chiếu rồi sửa cho khớp.",
    ),
    ReasonEntry(
        "mot_nv_diem_lech", "Điểm ở nguyện vọng khác bảng điểm hồ sơ", GROUP_PROFILE_OFFICER,
        "Đối chiếu học bạ rồi sửa điểm cho khớp.",
    ),
    ReasonEntry(
        "diem_hai_nguon_khac", "Hai bảng điểm của hồ sơ ghi khác nhau", GROUP_PROFILE_OFFICER,
        "Đối chiếu học bạ rồi sửa điểm cho khớp.",
    ),
    ReasonEntry(
        "thieu_khu_vuc", "Chưa xác định được khu vực ưu tiên", GROUP_PROFILE_OFFICER,
        "Đối chiếu quá trình học và thông tin thường trú.",
    ),
    ReasonEntry(
        "khu_vuc_cho_xac_minh", "Khu vực ưu tiên đang chờ xác minh", GROUP_PROFILE_OFFICER,
        "Xác minh trường từ học bạ rồi tính lại khu vực.",
    ),
    ReasonEntry(
        "khu_vuc_thu_cong_khong_hieu_luc", "Khu vực ấn định tay không còn hiệu lực", GROUP_ADMIN,
        "Ấn định lại hoặc cho tính lại khu vực.",
    ),
    ReasonEntry(
        "khu_vuc_doi_sau_anh_chup", "Khu vực đã đổi so với lúc nộp hồ sơ", GROUP_PROFILE_OFFICER,
        "Đối chiếu quá trình học rồi tính lại khu vực.",
    ),
    ReasonEntry(
        "khu_vuc_khong_tinh_lai_duoc", "Không tính lại được khu vực từ dữ liệu hiện có", GROUP_PROFILE_OFFICER,
        "Bổ sung quá trình học trong hồ sơ.",
    ),
    ReasonEntry("chua_co_muc_khu_vuc", "Chưa có mức điểm khu vực cho năm này", GROUP_ADMIN, "Khai mức điểm khu vực của năm."),
    ReasonEntry(
        "muc_khu_vuc_khong_nhat_quan", "Mức điểm khu vực của năm khai trùng nhau", GROUP_ADMIN,
        "Sửa mức điểm khu vực của năm.",
    ),
    ReasonEntry(
        "khong_xac_dinh_luat_cong_diem_kv", "Chưa xác định được luật cộng điểm khu vực", GROUP_ADMIN,
        "Kiểm cấu hình đường xét.",
    ),
    ReasonEntry(
        "khong_xac_dinh_luat_cong_diem_ut", "Chưa xác định được luật cộng điểm đối tượng", GROUP_ADMIN,
        "Kiểm cấu hình đường xét.",
    ),
    ReasonEntry("thieu_ma_ho_so", "Hồ sơ chưa có số CCCD", GROUP_PROFILE_OFFICER, "Bổ sung số CCCD vào hồ sơ."),
    ReasonEntry(
        "tham_chieu_trung", "Danh mục địa giới, khu vực hoặc dân tộc bị trùng", GROUP_ADMIN,
        "Sửa danh mục rồi kiểm lại.",
    ),
    ReasonEntry("over_major_quota", "Vượt chỉ tiêu ngành", GROUP_SECRETARY, "Quyết em nào được nhận vào chỗ còn lại."),
    ReasonEntry("tie_at_last_seat", "Bằng điểm ở chỗ cuối", GROUP_SECRETARY, "Đối chiếu kết quả xếp chỗ."),
    ReasonEntry(
        "over_session_cap", "Vượt số tối đa của lần xét", GROUP_SECRETARY,
        "Quyết em nào được nhận. Thường do có em đã đổi ngành sau Quyết định cũ.",
    ),
    ReasonEntry("tie_at_session_cap", "Bằng điểm ở chỗ cuối của số tối đa", GROUP_SECRETARY, "Đối chiếu kết quả xếp chỗ."),
    ReasonEntry(
        "ethnic_priority_undetermined", "Chưa xác định được ưu tiên dân tộc", GROUP_SECRETARY,
        "Quyết nhận không cộng điểm này, hoặc chờ em bổ sung giấy.",
    ),
)

#: Hợp đồng §6.3 — mã chỉ xuất hiện trong từng nguyện vọng (``per_choice[].reason_codes``).
_PER_CHOICE: Tuple[ReasonEntry, ...] = (
    ReasonEntry("below_floor", "Dưới điểm sàn", GROUP_SCHOOL_DECISION, "Đối chiếu điểm của nguyện vọng."),
    ReasonEntry("quota_closed", "Ngành đã đóng tuyển", GROUP_SCHOOL_DECISION, "Tư vấn em đổi nguyện vọng."),
    ReasonEntry("MISSING_REQUIRED_SUBJECTS", "Thiếu điểm môn trong tổ hợp", GROUP_PROFILE_OFFICER, "Bổ sung điểm trong hồ sơ."),
    ReasonEntry("NO_VALID_SCORES", "Chưa có điểm hợp lệ", GROUP_PROFILE_OFFICER, "Nhập điểm trong hồ sơ."),
    ReasonEntry("INVALID_SUBJECT_GROUP", "Tổ hợp không hợp lệ với đường xét", GROUP_PROFILE_OFFICER, "Chọn lại tổ hợp."),
    ReasonEntry(
        "MISSING_GPA_OVERALL", "Thiếu điểm trung bình cả năm", GROUP_PROFILE_OFFICER,
        "Bổ sung điểm trung bình trong hồ sơ.",
    ),
    ReasonEntry(
        "BELOW_MIN_SCORE", "Tổng điểm dưới mức tối thiểu của đường xét", GROUP_SCHOOL_DECISION,
        "Đối chiếu điểm của nguyện vọng.",
    ),
    ReasonEntry("BELOW_MIN_GPA", "Điểm trung bình dưới mức tối thiểu", GROUP_SCHOOL_DECISION, "Đối chiếu điểm của nguyện vọng."),
    ReasonEntry(
        "SUBJECT_BELOW_THRESHOLD", "Có môn dưới mức điểm tối thiểu", GROUP_SCHOOL_DECISION,
        "Đối chiếu điểm của nguyện vọng.",
    ),
    ReasonEntry(
        "GRADUATION_YEAR_OUT_OF_RANGE", "Năm tốt nghiệp ngoài khoảng cho phép", GROUP_SCHOOL_DECISION,
        "Đối chiếu năm tốt nghiệp.",
    ),
)

#: Mã trình độ văn hoá mang phần đuôi thay đổi (``ELIGIBILITY_FAIL:<lý do>``) ⇒ tra theo phần đầu.
ELIGIBILITY_FAIL_PREFIX = "ELIGIBILITY_FAIL:"
_ELIGIBILITY_FAIL = ("Không đạt điều kiện trình độ văn hoá", GROUP_PROFILE_OFFICER, "Đối chiếu bằng cấp trong hồ sơ.")

#: "Không nguyện vọng nào đạt": câu của ``all_choices_failed`` do ``admission_review_member_view`` dựng từ ``per_choice``; ở đây là câu
#: chung (ca pha trộn), nhóm và bước tiếp theo.
ALL_CHOICES_FAILED = "all_choices_failed"
_ALL_CHOICES_FAILED = ReasonEntry(
    ALL_CHOICES_FAILED,
    "Không nguyện vọng nào đạt",
    GROUP_SCHOOL_DECISION,
    "Đối chiếu điểm và nguyện vọng của em, rồi quyết hướng xử lý.",
)

#: Hợp đồng §6.4 — cờ TÍNH LÀ CẢNH BÁO (chỉ sáu cờ này). Dấu trúng tuyển AppSheet không tính (nếu tính thì gần như mọi em hệ cũ đều có
#: cảnh báo); ``quota_closed`` và ``ethnic_priority_undetermined`` đã là mã của kết quả.
WARNINGS: Tuple[ReasonEntry, ...] = (
    ReasonEntry(
        "withdrawal_pending_unrefunded", "Đang chờ rút, chưa hoàn phí", GROUP_SCHOOL_DECISION,
        "Đối chiếu tình trạng hoàn phí trước bước khoá.",
    ),
    ReasonEntry(
        "same_citizen_admitted_previous_year", "Năm trước em đã trúng tuyển hoặc đang chiếm chỗ", GROUP_SCHOOL_DECISION,
        "Đối chiếu hồ sơ năm trước.",
    ),
    ReasonEntry("offering_inactive", "Loại hình đang ngừng", GROUP_SECRETARY, "Quyết có giữ nguyện vọng này không."),
    ReasonEntry("major_inactive", "Ngành đang ngừng", GROUP_SECRETARY, "Quyết có giữ nguyện vọng này không."),
    ReasonEntry(
        "residence_proof_missing", "Thiếu giấy xác nhận cư trú, đang tạm cộng điểm theo xã", GROUP_PROFILE_OFFICER,
        "Nhắc em nộp giấy xác nhận cư trú.",
    ),
    ReasonEntry(
        "selected_in_other_draft_session", "Đang được xếp ở một lần xét nháp khác", GROUP_SECRETARY,
        "Đối chiếu hai danh sách trước khi quyết.",
    ),
)
WARNING_BY_FLAG: Mapping[str, ReasonEntry] = {e.code: e for e in WARNINGS}

#: Mục mà việc phải làm là NỘP / TẢI giấy lên hồ sơ. Hồ sơ đang ở trạng thái không nhận giấy (``admission_document_policy.
#: APPLICANT_DOC_MUTATION_STATES``) thì bước "tải lên" không làm được ⇒ nơi hiện đổi sang một trong hai cách dưới (bổ sung 3 §4).
PAPER_SUBMISSION_CODES = frozenset({"mandatory_document_missing", "residence_proof_missing"})
#: Mục mà việc phải làm là DUYỆT giấy đã nộp — khoá ở ``admission_document_policy.REVIEWER_DOC_MUTATION_BLOCKED_STATES`` (bổ sung 4 §4).
PAPER_REVIEW_CODES = frozenset({"mandatory_document_not_verified"})
#: Trạng thái CUỐI (đã nhập học): không nhận, không duyệt thêm giấy và không có đường đưa về bước bổ sung ⇒ chỉ còn quyết định của trường.
PAPER_BLOCKED_BY_FINAL_STATE = (
    GROUP_SCHOOL_DECISION,
    "Hồ sơ đã nhập học nên không nhận hay duyệt thêm giấy và không đưa về bước trước được. Quyết cách xử lý phần giấy này của em.",
)
#: Đang chờ rút: việc rút phải được quyết trước.
PAPER_BLOCKED_BY_WITHDRAWAL = (
    GROUP_SCHOOL_DECISION, "Hồ sơ đang chờ rút nên chưa nhận thêm giấy. Quyết việc rút trước, rồi mới bổ sung giấy.",
)
#: Trạng thái khoá giấy khác mà còn đưa về bước bổ sung được (đang xét, đã phê duyệt…).
PAPER_BLOCKED_BY_STATUS = (
    GROUP_ADMIN, "Hồ sơ đang ở bước không nhận thêm giấy. Đưa hồ sơ về bước bổ sung trước, rồi nhắc em nộp giấy.",
)

#: Lần xét ĐÃ HUỶ: lý do vẫn hiện để tra lại, nhưng không còn việc nào làm được ở lần xét này (bổ sung 5 §5).
SESSION_CLOSED_NEXT_STEP = "Lần xét đã huỷ, không còn việc phải làm ở đây."
#: Lần xét ĐANG KHOÁ: cũng không bước nào của bảng tra làm được ngay, nhưng còn đường quay lại — mở khoá.
SESSION_LOCKED_NEXT_STEP = "Lần xét đã khoá. Muốn sửa thì Admin mở khoá lần xét trước."

_REASONS: Tuple[ReasonEntry, ...] = (*_STATUS_FEE_DOCUMENT, *_CHOICE_SCORE_CONFIG, *_PER_CHOICE, _ALL_CHOICES_FAILED)
REASON_BY_CODE: Mapping[str, ReasonEntry] = {e.code: e for e in _REASONS}
_ORDER: Dict[str, int] = {e.code: i for i, e in enumerate(_REASONS)}

UNKNOWN_REASON_NEXT_STEP = "Báo Admin kiểm mã lý do này."


def is_known_reason(code: str) -> bool:
    return code in REASON_BY_CODE or code.startswith(ELIGIBILITY_FAIL_PREFIX)


def reason_entry(code: str) -> ReasonEntry:
    """Mục tra của một mã; mã lạ ⇒ mục giao Admin, nêu đúng mã."""
    entry = REASON_BY_CODE.get(code)
    if entry is not None:
        return entry
    if code.startswith(ELIGIBILITY_FAIL_PREFIX):
        return ReasonEntry(code, *_ELIGIBILITY_FAIL)
    return ReasonEntry(code, "Lý do khác (mã: %s)" % code, GROUP_ADMIN, UNKNOWN_REASON_NEXT_STEP)


def reason_order(code: str) -> Tuple[int, str]:
    """Khoá sắp mục: thứ tự bảng (việc của hồ sơ trước, cấu hình sau), mã lạ cuối, cùng bậc theo chữ."""
    return _ORDER.get(code, len(_ORDER)), code


# ── kết quả từng em (hợp đồng §6) ─────────────────────────────────────────────────────────────────────────────────────
RESULT_PASSED = "passed"
RESULT_PASSED_WITH_WARNING = "passed_with_warning"
RESULT_NEEDS_DECISION = "needs_decision"
RESULT_INCOMPLETE = "incomplete"
RESULT_NOT_PASSED = "not_passed"
RESULT_WITHDRAWN = "withdrawn"
RESULT_NOT_CHECKED = "not_checked"
RESULT_LABELS: Mapping[str, str] = {
    RESULT_PASSED: "Đạt",
    RESULT_PASSED_WITH_WARNING: "Đạt, có cảnh báo",
    RESULT_NEEDS_DECISION: "Cần quyết",
    RESULT_INCOMPLETE: "Chưa đủ",
    RESULT_NOT_PASSED: "Không đạt",
    RESULT_WITHDRAWN: "Đã rút",
    RESULT_NOT_CHECKED: "Chưa kiểm",
}
#: Bộ lọc gộp "cần xử lý".
RESULT_ACTION_NEEDED = "action_needed"
ACTION_NEEDED_RESULTS: Tuple[str, ...] = (RESULT_NEEDS_DECISION, RESULT_INCOMPLETE, RESULT_NOT_PASSED)
ACTION_NEEDED_LABEL = "Cần xử lý"
