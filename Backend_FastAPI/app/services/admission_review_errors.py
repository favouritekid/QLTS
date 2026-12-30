# app/services/admission_review_errors.py
"""GĐ2-B — MỌI lỗi miền của hợp đồng API GĐ2-B bản 4 §5 (lần xét nháp, điểm sàn, chạy kiểm hồ sơ, xem kết quả). Khuôn
``admission_quota_table_service.QuotaTableConflict``: ``public_payload`` mang ``reason_code`` (chữ thường) + dữ liệu CÔNG KHAI (chỉ
id / số / mã), handler đổ payload TRƯỚC rồi ``detail`` / ``error_code`` ghi đè (``middleware/exception_handlers.py``).

Quy ước mã (hợp đồng §1.3):

* 400 — ``error_code = "VALIDATION_ERROR"`` + ``reason_code`` (:class:`ReviewValidationError`);
* 404 — ``error_code = "RESOURCE_NOT_FOUND"`` + ``reason_code`` (:class:`ReviewNotFound`); run không có và run thuộc lần xét
  KHÁC trả CÙNG thân ``review_run_not_found`` (không lộ run có tồn tại ở lần xét khác);
* 409 riêng — ``error_code = reason_code`` viết hoa (:class:`ReviewConflict`);
* 409 ``ACADEMIC_INFO_IN_REVIEW_FLOOR`` — KHÔNG có ``reason_code`` (hợp đồng §5), câu báo chỉ tới HAI thao tác làm được
  (:class:`AcademicInfoInReviewFloor`; đặc tả §4.3);
* 503 cấu hình — MỘT ``error_code`` ``REVIEW_CONFIG_UNAVAILABLE``, phân biệt bằng ``reason_code`` (:class:`ReviewConfigUnavailable`);
* 503 ``PRIORITY_RATE_NOT_CONFIGURED`` — dùng NGUYÊN lớp có sẵn :class:`app.utils.exceptions.PriorityRateNotConfigured` (một nguồn;
  chỉ nhập lại ở đây cho đủ danh mục).

401 / 403 / 422 / 429 / 503 đóng băng / 500 đi đường có sẵn (``deps``, pydantic, bộ giới hạn, ``admission_freeze``, handler chung).

Lỗi trigger điểm sàn (SQLSTATE ``QLC02`` — ``app.models.admission_review_ddl``) được ``database_error_handler`` đổi ra ĐÚNG thân của
:func:`review_session_not_draft` gọi KHÔNG có ``status`` — MỘT nguồn câu / mã cho cả hai tầng.

``detail`` và payload KHÔNG chứa họ tên, CCCD hay dữ liệu cá nhân. Dịch vụ thuần: không import FastAPI.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from app.models.admission_review import REVIEW_SESSION_LOCKED
from app.utils.exceptions import (
    ConflictError,
    PriorityRateNotConfigured,
    ResourceNotFoundError,
    ServiceUnavailableError,
    ValidationError,
)

__all__ = [
    "AcademicInfoInReviewFloor",
    "PriorityRateNotConfigured",
    "ReviewConfigUnavailable",
    "ReviewConflict",
    "ReviewNotFound",
    "ReviewValidationError",
    "based_on_run_id_required",
    "fee_gate_mode_invalid",
    "member_mark_not_latest",
    "member_mark_unchanged",
    "old_decision_incomplete",
    "old_decision_scope_invalid",
    "residence_proof_doc_type_missing",
    "review_cap_bad_member",
    "review_cap_duplicate",
    "review_export_not_ready",
    "review_floor_bad_member",
    "review_floor_duplicate",
    "review_list_empty",
    "review_member_limit",
    "review_member_not_found",
    "review_member_year_changed",
    "review_members_invalid",
    "review_old_decision_changed",
    "review_quota_table_missing",
    "review_round_archived",
    "review_round_invalid",
    "review_run_in_progress",
    "review_run_not_done",
    "review_run_not_found",
    "review_scope_not_list",
    "review_session_not_draft",
    "review_session_not_found",
    "review_session_stale",
    "run_input_outdated",
]

# ── Mã lý do (``reason_code``) — hợp đồng §5 ───────────────────────────────────────────────────────────────────────────
REVIEW_ROUND_INVALID = "review_round_invalid"
#: Phụ lục HĐ4 E10 §G1 (owner G1 24-11): E1 không nhận đợt đã lưu trữ (đợt Ngừng vẫn nhận).
REVIEW_ROUND_ARCHIVED = "review_round_archived"
REVIEW_FLOOR_DUPLICATE = "review_floor_duplicate"
REVIEW_FLOOR_BAD_MEMBER = "review_floor_bad_member"
REVIEW_SESSION_NOT_FOUND = "review_session_not_found"
REVIEW_RUN_NOT_FOUND = "review_run_not_found"
REVIEW_QUOTA_TABLE_MISSING = "review_quota_table_missing"
REVIEW_SESSION_STALE = "review_session_stale"
REVIEW_SESSION_NOT_DRAFT = "review_session_not_draft"
REVIEW_RUN_IN_PROGRESS = "review_run_in_progress"
REVIEW_RUN_NOT_DONE = "review_run_not_done"
FEE_GATE_MODE_INVALID = "fee_gate_mode_invalid"
RESIDENCE_PROOF_DOC_TYPE_MISSING = "residence_proof_doc_type_missing"
# S1 "lần xét theo danh sách" — hợp đồng API S1 §5.
OLD_DECISION_INCOMPLETE = "old_decision_incomplete"
OLD_DECISION_SCOPE_INVALID = "old_decision_scope_invalid"
REVIEW_MEMBERS_INVALID = "review_members_invalid"
BASED_ON_RUN_ID_REQUIRED = "based_on_run_id_required"
REVIEW_MEMBER_NOT_FOUND = "review_member_not_found"
REVIEW_SCOPE_NOT_LIST = "review_scope_not_list"
REVIEW_MEMBER_LIMIT_EXCEEDED = "review_member_limit"
REVIEW_LIST_EMPTY = "review_list_empty"
REVIEW_MEMBER_YEAR_CHANGED = "review_member_year_changed"
REVIEW_OLD_DECISION_CHANGED = "review_old_decision_changed"
REVIEW_EXPORT_NOT_READY = "review_export_not_ready"
RUN_INPUT_OUTDATED = "run_input_outdated"
# S2 — số em trên Quyết định cũ, và dấu "đưa nhầm" của em đã bỏ.
REVIEW_CAP_DUPLICATE = "review_cap_duplicate"
REVIEW_CAP_BAD_MEMBER = "review_cap_bad_member"
MEMBER_MARK_NOT_LATEST = "member_mark_not_latest"
MEMBER_MARK_UNCHANGED = "member_mark_unchanged"

#: Số mã hồ sơ tối đa kèm theo một lỗi, và số mã nêu ngay trong câu báo (phần còn lại chỉ nói số em).
PROFILE_CODES_MAX = 50
PROFILE_CODES_IN_SENTENCE = 10

ERROR_CODE_REVIEW_CONFIG_UNAVAILABLE = "REVIEW_CONFIG_UNAVAILABLE"
ERROR_CODE_ACADEMIC_INFO_IN_REVIEW_FLOOR = "ACADEMIC_INFO_IN_REVIEW_FLOOR"

#: Câu báo (tiếng Việt, không dữ liệu cá nhân) theo mã lý do. Câu có ``{…}`` được điền bằng số công khai ở hàm dựng lỗi.
MESSAGES: Dict[str, str] = {
    REVIEW_ROUND_INVALID: "Đợt tuyển sinh không tồn tại hoặc không thuộc năm của lần xét.",
    # [ĐX] — câu đề xuất, chờ owner duyệt cùng câu chữ giao diện (G8).
    REVIEW_ROUND_ARCHIVED: (
        "Đợt tuyển sinh này đã lưu trữ — không tạo lần xét trên đợt đã lưu trữ. Khôi phục đợt hoặc chọn đợt khác rồi làm lại."
    ),
    REVIEW_FLOOR_DUPLICATE: "Một học vụ xuất hiện nhiều lần trong danh sách điểm sàn — mỗi học vụ chỉ nhập một mức.",
    REVIEW_FLOOR_BAD_MEMBER: "Có học vụ không thuộc năm {academic_year} (không tồn tại, đã xoá, hoặc khác năm).",
    REVIEW_SESSION_NOT_FOUND: "Không tìm thấy lần xét.",
    REVIEW_RUN_NOT_FOUND: "Không tìm thấy lượt kiểm hồ sơ của lần xét này.",
    REVIEW_QUOTA_TABLE_MISSING: "Năm {academic_year} chưa có bảng chỉ tiêu — tạo bảng chỉ tiêu năm trước khi tạo lần xét.",
    # Owner 25-11 (Q4): bỏ đuôi "hãy tải lại rồi làm lại" — màn điểm sàn ĐÃ tự tải lại và hiện bảng so; E5 / E6 giao diện
    # dùng câu riêng (``CANCEL_STALE`` / ``runStale``). Một chỗ khai cho cả E4 / E5 / E6.
    REVIEW_SESSION_STALE: "Lần xét đã được sửa ở nơi khác sau khi bạn mở.",
    REVIEW_SESSION_NOT_DRAFT: (
        "Lần xét không còn ở trạng thái nháp — không sửa điểm sàn, không chạy kiểm hồ sơ và không huỷ được nữa."
    ),
    REVIEW_RUN_IN_PROGRESS: (
        "Lần xét này đang có một lượt kiểm hồ sơ chạy — chờ lượt ấy xong rồi xem kết quả, không bấm lại."
    ),
    REVIEW_RUN_NOT_DONE: "Lượt kiểm hồ sơ chưa xong — chưa có dòng kết quả để xem.",
    FEE_GATE_MODE_INVALID: (
        "Cấu hình chế độ cổng học phí trên máy chủ không hợp lệ — không chạy kiểm hồ sơ. Báo quản trị hệ thống."
    ),
    RESIDENCE_PROOF_DOC_TYPE_MISSING: (
        "Máy chủ chưa cấu hình loại giấy xác nhận thông tin về cư trú — không chạy kiểm hồ sơ. Báo quản trị hệ thống."
    ),
    # S1 — câu có dấu ngoặc nhọn được điền bằng số công khai ở hàm dựng lỗi; không câu nào mang CCCD hay họ tên.
    OLD_DECISION_INCOMPLETE: "Quyết định cũ phải có đủ cả số và ngày ký, hoặc để trống cả hai.",
    OLD_DECISION_SCOPE_INVALID: "Chỉ lần xét theo danh sách mới gắn được Quyết định cũ.",
    REVIEW_MEMBERS_INVALID: "Danh sách có {count} em không thêm được — chưa thêm em nào. Xem trước lại rồi xác nhận.",
    BASED_ON_RUN_ID_REQUIRED: "Thiếu lượt kiểm mà lựa chọn này dựa vào — tải lại kết quả rồi chọn lại.",
    REVIEW_MEMBER_NOT_FOUND: "Không tìm thấy em này trong danh sách của lần xét.",
    REVIEW_SCOPE_NOT_LIST: "Lần xét này xét toàn năm, không có danh sách hồ sơ.",
    REVIEW_MEMBER_LIMIT_EXCEEDED: "Một danh sách có tối đa {limit} em — hiện đã có {member_count} em.",
    REVIEW_LIST_EMPTY: "Danh sách chưa có em nào — thêm hồ sơ rồi mới kiểm.",
    REVIEW_MEMBER_YEAR_CHANGED: (
        "Có {count} em trong danh sách đã chuyển sang năm tuyển sinh khác ({codes}) — bỏ các em ấy khỏi danh sách hoặc sửa lại năm của "
        "hồ sơ, rồi kiểm lại."
    ),
    REVIEW_OLD_DECISION_CHANGED: "Quyết định cũ đã được sửa ở nơi khác sau khi bạn mở — tải lại rồi sửa tiếp.",
    REVIEW_EXPORT_NOT_READY: "Chưa tải được bảng kiểm — kiểm hồ sơ lại rồi tải.",
    # Ban thư ký cũng nhận câu này mà không có quyền chạy kiểm ⇒ chỉ nêu sự thật.
    RUN_INPUT_OUTDATED: "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm nên chưa ghi được.",
    # S2.
    REVIEW_CAP_DUPLICATE: "Có ngành xuất hiện nhiều lần — mỗi ngành chỉ nhập một số.",
    # Màn nhập số tự chuyển số của ngành ấy xuống phần ghi theo tên và tự dặn bước kế: dặn nhập lại ở đây là thành hai số.
    REVIEW_CAP_BAD_MEMBER: "Có ngành không thuộc năm {academic_year} (không tồn tại, đã xoá, hoặc khác năm).",
    MEMBER_MARK_NOT_LATEST: (
        "Chỉ sửa được dấu ở lần bỏ gần nhất của em đang không có trong danh sách — tải lại rồi xem lại."
    ),
    MEMBER_MARK_UNCHANGED: "Em này đang mang đúng dấu ấy, không có gì để sửa.",
}

#: 500 riêng cho SQLSTATE ``QLC04`` (trigger ``admission_review_session_guard``: huỷ lần xét ở mức cô lập khác ``read
#: committed``) — LỖI LẬP TRÌNH phía máy chủ (dịch vụ E5 phải chạy READ COMMITTED), không phải lỗi người dùng ⇒ giữ 500 nhưng có
#: mã riêng để phân biệt với 500 chung (Codex 22-11 lượt 2 mục B, E5). Không ghi gì (giao dịch đã lùi).
ERROR_CODE_REVIEW_ISOLATION_UNSUPPORTED = "REVIEW_ISOLATION_UNSUPPORTED"
MESSAGE_REVIEW_ISOLATION_UNSUPPORTED = "Lỗi hệ thống khi huỷ lần xét (mức cô lập giao dịch không đúng) — chưa ghi gì."

#: Câu 409 ``ACADEMIC_INFO_IN_REVIEW_FLOOR`` — chỉ tới thao tác làm được (đặc tả §4.3; hợp đồng §5). Lần xét đã khoá cũng giữ điểm sàn,
#: mà sàn của nó không sửa được và nó cũng không huỷ được ⇒ câu riêng: mở khoá trước.
MESSAGE_ACADEMIC_INFO_IN_REVIEW_FLOOR = (
    "Học vụ đang có điểm sàn ở lần xét nháp số {seq_no} năm {academic_year} — bỏ học vụ này khỏi danh sách sàn (lưu lại "
    "sàn) hoặc huỷ lần xét nháp đó, rồi làm lại."
)
MESSAGE_ACADEMIC_INFO_IN_LOCKED_REVIEW_FLOOR = (
    "Học vụ đang có điểm sàn ở lần xét số {seq_no} năm {academic_year}, lần xét ấy đã khoá — mở khoá lần xét trước, bỏ học vụ này "
    "khỏi danh sách sàn (lưu lại sàn), rồi làm lại."
)


def _payload(reason_code: str, extra: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {"reason_code": reason_code, **(extra or {})}


def _ids(values: Iterable[int]) -> List[int]:
    """Danh sách id công khai: số nguyên, bỏ trùng, TĂNG DẦN (hợp đồng §1.4 "Danh sách mã … đã sắp tăng dần")."""
    return sorted({int(v) for v in values})


class ReviewValidationError(ValidationError):
    """400 ``VALIDATION_ERROR`` + ``reason_code``."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None, *, detail: Optional[str] = None):
        super().__init__(detail=detail or MESSAGES[reason_code], public_payload=_payload(reason_code, payload))
        self.reason_code = reason_code


class ReviewNotFound(ResourceNotFoundError):
    """404 ``RESOURCE_NOT_FOUND`` + ``reason_code``."""

    def __init__(self, reason_code: str):
        super().__init__(detail=MESSAGES[reason_code], public_payload=_payload(reason_code, None))
        self.reason_code = reason_code


class ReviewConflict(ConflictError):
    """409 có mã lý do: ``error_code`` = ``reason_code`` viết hoa (khuôn ``QuotaTableConflict``)."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None, *, detail: Optional[str] = None):
        super().__init__(detail=detail or MESSAGES[reason_code], public_payload=_payload(reason_code, payload))
        self.reason_code = reason_code
        self.error_code = reason_code.upper()


class ReviewConfigUnavailable(ServiceUnavailableError):
    """503 ``REVIEW_CONFIG_UNAVAILABLE`` — cấu hình máy chủ thiếu / hỏng ⇒ không chạy kiểm hồ sơ (fail-closed). Không ghi gì."""

    error_code = ERROR_CODE_REVIEW_CONFIG_UNAVAILABLE

    def __init__(self, reason_code: str):
        super().__init__(detail=MESSAGES[reason_code], public_payload=_payload(reason_code, None))
        self.reason_code = reason_code


class AcademicInfoInReviewFloor(ConflictError):
    """409 ``ACADEMIC_INFO_IN_REVIEW_FLOOR`` (``PATCH`` học vụ có sẵn): dời năm học vụ đang có điểm sàn ở một lần xét nháp hoặc đã khoá.
    Không có ``reason_code`` / trường thêm (hợp đồng §5). Khuôn ``admission_quota_table_service.AcademicInfoInQuotaGroup`` (R4). Nhiều lần
    xét cùng giữ học vụ ⇒ người gọi truyền lần có ``seq_no`` NHỎ NHẤT (phụ lục kỹ thuật biên bản 21-11, điểm 5)."""

    error_code = ERROR_CODE_ACADEMIC_INFO_IN_REVIEW_FLOOR

    def __init__(self, seq_no: int, academic_year: int, status: str):
        text = (
            MESSAGE_ACADEMIC_INFO_IN_LOCKED_REVIEW_FLOOR
            if status == REVIEW_SESSION_LOCKED
            else MESSAGE_ACADEMIC_INFO_IN_REVIEW_FLOOR
        )
        super().__init__(detail=text.format(seq_no=int(seq_no), academic_year=int(academic_year)))


# ── Hàm dựng — MỘT chỗ cho mỗi dòng của hợp đồng §5 ────────────────────────────────────────────────────────────────────
def review_round_invalid(admission_round_id: int) -> ReviewValidationError:
    """400 — E1: đợt không có / khác năm."""
    return ReviewValidationError(REVIEW_ROUND_INVALID, {"admission_round_id": int(admission_round_id)})


def review_round_archived(admission_round_id: int) -> ReviewValidationError:
    """400 — E1: đợt đã lưu trữ (phụ lục HĐ4 E10 §G1). Kiểm SAU ``review_round_invalid`` (đợt khác năm VÀ đã lưu trữ ⇒
    ``review_round_invalid``), TRƯỚC ``REVIEW_QUOTA_TABLE_MISSING``."""
    return ReviewValidationError(REVIEW_ROUND_ARCHIVED, {"admission_round_id": int(admission_round_id)})


def review_floor_duplicate(offering_academic_info_ids: Iterable[int]) -> ReviewValidationError:
    """400 — E4: học vụ trùng trong thân (danh sách id bị trùng, tăng dần)."""
    return ReviewValidationError(
        REVIEW_FLOOR_DUPLICATE, {"duplicate_offering_academic_info_ids": _ids(offering_academic_info_ids)}
    )


def review_floor_bad_member(offering_academic_info_ids: Iterable[int], academic_year: int) -> ReviewValidationError:
    """400 — E4: học vụ không có / đã xoá mềm / khác năm (kể cả vừa bị ``PATCH`` dời năm chạy trước). Liệt kê ĐỦ, tăng dần."""
    return ReviewValidationError(
        REVIEW_FLOOR_BAD_MEMBER,
        {"offering_academic_info_ids": _ids(offering_academic_info_ids)},
        detail=MESSAGES[REVIEW_FLOOR_BAD_MEMBER].format(academic_year=int(academic_year)),
    )


def review_session_not_found() -> ReviewNotFound:
    """404 — E3–E9: lần xét không có."""
    return ReviewNotFound(REVIEW_SESSION_NOT_FOUND)


def review_run_not_found() -> ReviewNotFound:
    """404 — E8, E9: run không có HOẶC thuộc lần xét khác (cùng thân)."""
    return ReviewNotFound(REVIEW_RUN_NOT_FOUND)


def review_quota_table_missing(academic_year: int) -> ReviewConflict:
    """409 — E1: năm chưa có bảng chỉ tiêu."""
    return ReviewConflict(
        REVIEW_QUOTA_TABLE_MISSING,
        {"academic_year": int(academic_year)},
        detail=MESSAGES[REVIEW_QUOTA_TABLE_MISSING].format(academic_year=int(academic_year)),
    )


def review_session_stale(current_version: int) -> ReviewConflict:
    """409 — E4, E5, E6: ``version`` gửi lên lệch phiên bản hiện tại. Không ghi gì."""
    return ReviewConflict(REVIEW_SESSION_STALE, {"current_version": int(current_version)})


def review_session_not_draft(status: Optional[str] = None) -> ReviewConflict:
    """409 — E4, E5, E6: lần xét không ở ``draft`` (cả khi huỷ chen giữa). ``status`` có khi dịch vụ biết; đường trigger CSDL
    (``QLC02``) gọi KHÔNG có ``status`` (hợp đồng §1.3 "trường ``status`` có thể vắng ở đường này")."""
    return ReviewConflict(REVIEW_SESSION_NOT_DRAFT, {"status": str(status)} if status is not None else None)


def review_run_in_progress() -> ReviewConflict:
    """409 — E6: lượt khác của cùng lần xét đang chạy (khoá thử bận)."""
    return ReviewConflict(REVIEW_RUN_IN_PROGRESS)


def review_run_not_done(status: str) -> ReviewConflict:
    """409 — E9: xem dòng của lượt chưa xong (chỉ có khi chạy nền — GĐ2-C)."""
    return ReviewConflict(REVIEW_RUN_NOT_DONE, {"status": str(status)})


def fee_gate_mode_invalid() -> ReviewConfigUnavailable:
    """503 — E6: chế độ cổng học phí không rõ / không hợp lệ (QĐB:19)."""
    return ReviewConfigUnavailable(FEE_GATE_MODE_INVALID)


def residence_proof_doc_type_missing() -> ReviewConfigUnavailable:
    """503 — E6: thiếu cấu hình loại giấy xác nhận cư trú."""
    return ReviewConfigUnavailable(RESIDENCE_PROOF_DOC_TYPE_MISSING)


# ── S1 "lần xét theo danh sách" — MỘT chỗ cho mỗi dòng của hợp đồng API S1 §5 ───────────────────────────────────────────
def old_decision_incomplete() -> ReviewValidationError:
    """400 — E1, M7: chỉ có một nửa (số hoặc ngày) của Quyết định cũ."""
    return ReviewValidationError(OLD_DECISION_INCOMPLETE)


def old_decision_scope_invalid() -> ReviewValidationError:
    """400 — E1: lần xét toàn năm mà gửi Quyết định cũ."""
    return ReviewValidationError(OLD_DECISION_SCOPE_INVALID)


def review_members_invalid(rows: List[Dict[str, Any]]) -> ReviewValidationError:
    """400 — M5: có em sai; ``rows`` = ``[{line_no, error_code, text}]`` (``line_no`` = vị trí trong ``profile_ids``, đếm từ 1).
    Không thêm em nào."""
    return ReviewValidationError(
        REVIEW_MEMBERS_INVALID,
        {"rows": list(rows)},
        detail=MESSAGES[REVIEW_MEMBERS_INVALID].format(count=len(rows)),
    )


def based_on_run_id_required() -> ReviewValidationError:
    """400 — ghi lựa chọn ở lần xét theo danh sách mà không nêu lượt kiểm đã nhìn."""
    return ReviewValidationError(BASED_ON_RUN_ID_REQUIRED)


def review_member_not_found() -> ReviewNotFound:
    """404 — M2, M6: em không thuộc lần xét, hoặc đã bỏ (cùng thân)."""
    return ReviewNotFound(REVIEW_MEMBER_NOT_FOUND)


def review_scope_not_list() -> ReviewConflict:
    """409 — M1–M7 gọi vào lần xét toàn năm."""
    return ReviewConflict(REVIEW_SCOPE_NOT_LIST)


def review_member_limit(limit: int, member_count: int) -> ReviewConflict:
    """409 — M5: thêm nữa thì vượt trần số em còn hiệu lực. ``member_count`` = số em ĐANG có (đếm dưới khoá)."""
    return ReviewConflict(
        REVIEW_MEMBER_LIMIT_EXCEEDED,
        {"limit": int(limit), "member_count": int(member_count)},
        detail=MESSAGES[REVIEW_MEMBER_LIMIT_EXCEEDED].format(limit=int(limit), member_count=int(member_count)),
    )


def review_list_empty() -> ReviewConflict:
    """409 — E6 trên danh sách rỗng: không tạo lượt, KHÔNG rơi về xét toàn năm."""
    return ReviewConflict(REVIEW_LIST_EMPTY)


def profile_codes_text(codes: Sequence[str]) -> str:
    """Các mã hồ sơ viết trong MỘT câu báo: nêu tối đa :data:`PROFILE_CODES_IN_SENTENCE` mã, còn lại chỉ nói số em."""
    shown = ", ".join(codes[:PROFILE_CODES_IN_SENTENCE])
    rest = len(codes) - PROFILE_CODES_IN_SENTENCE
    return shown if rest <= 0 else "%s và %d em khác" % (shown, rest)


def review_member_year_changed(profile_codes: Sequence[str]) -> ReviewConflict:
    """409 — E6: có em trong danh sách mà hồ sơ đã sang năm khác. Nêu MÃ HỒ SƠ (đúng mã mà bảng kiểm đang hiện, để tìm ra em mà bỏ), không
    họ tên; không âm thầm bỏ em ra."""
    codes = list(profile_codes)
    return ReviewConflict(
        REVIEW_MEMBER_YEAR_CHANGED,
        {"count": len(codes), "profile_codes": codes[:PROFILE_CODES_MAX]},
        detail=MESSAGES[REVIEW_MEMBER_YEAR_CHANGED].format(count=len(codes), codes=profile_codes_text(codes)),
    )


def review_old_decision_changed() -> ReviewConflict:
    """409 — M7: giá trị ``expected_*`` lệch giá trị đang lưu."""
    return ReviewConflict(REVIEW_OLD_DECISION_CHANGED)


def review_export_not_ready(text: Optional[str] = None) -> ReviewConflict:
    """409 — M3: chưa tải được bảng kiểm; ``text`` = đúng câu ``export_blocked_text`` của M1."""
    return ReviewConflict(REVIEW_EXPORT_NOT_READY, detail=text)


def run_input_outdated() -> ReviewConflict:
    """409 — ghi lựa chọn ở lần xét theo danh sách khi danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã khác đầu vào của lượt kiểm
    mới nhất."""
    return ReviewConflict(RUN_INPUT_OUTDATED)


# ── S2 — số em trên Quyết định cũ, dấu "đưa nhầm" ───────────────────────────────────────────────────────────────────────
def review_cap_duplicate(offering_academic_info_ids: Iterable[int], paper_only_rows: Iterable[int]) -> ReviewValidationError:
    """400 — lưu số em: một học vụ, hoặc một tên ngành (không phân biệt hoa thường), xuất hiện nhiều lần. ``paper_only_rows``: vị trí, đếm từ
    0, của mọi dòng ``paper_only`` có tên trùng; không trả lại chữ người dùng đã gõ."""
    return ReviewValidationError(
        REVIEW_CAP_DUPLICATE,
        {"offering_academic_info_ids": _ids(offering_academic_info_ids), "paper_only_rows": sorted(paper_only_rows)},
    )


def review_cap_bad_member(offering_academic_info_ids: Iterable[int], academic_year: int) -> ReviewValidationError:
    """400 — lưu số em: học vụ không có / đã xoá mềm / khác năm (cùng vị từ với điểm sàn). Liệt kê ĐỦ, tăng dần."""
    return ReviewValidationError(
        REVIEW_CAP_BAD_MEMBER,
        {"offering_academic_info_ids": _ids(offering_academic_info_ids)},
        detail=MESSAGES[REVIEW_CAP_BAD_MEMBER].format(academic_year=int(academic_year)),
    )


def member_mark_not_latest() -> ReviewConflict:
    """409 — sửa dấu "đưa nhầm": em đang có trong danh sách, hoặc dòng không phải lần bỏ gần nhất của em."""
    return ReviewConflict(MEMBER_MARK_NOT_LATEST)


def member_mark_unchanged() -> ReviewValidationError:
    """400 — sửa dấu "đưa nhầm" thành đúng dấu đang có."""
    return ReviewValidationError(MEMBER_MARK_UNCHANGED)
