# app/schemas/admission_review_selection.py
"""Schema GĐ2-C C2 — lựa chọn của Ban thư ký (``PUT / GET /review-sessions/{session_id}/selections…``). Tên trường tiếng Anh
(quy ước owner 17-11).

Thân request ``extra = "forbid"`` (khoá lạ ⇒ 422). ``supersedes_id`` BẮT BUỘC có mặt (``null`` = hồ sơ chưa có lựa chọn) — người
bấm khai lựa chọn hiệu lực mình đã thấy (409 ``SELECTION_CHANGED`` nếu đã đổi). ``note`` = lý do: chuỗi trắng coi như không có
(dịch vụ chuẩn hoá) — để lỗi "thiếu lý do" luôn là 400 ``selection_reason_required`` của dịch vụ, không chia đôi 400 / 422.
Phản hồi: chỉ id, mã, mã băm, lý do, tên CÁN BỘ ghi — không họ tên / CCCD học sinh.

Hai danh sách loại: :data:`SelectionKind` để Ban thư ký GỬI (sáu loại), :data:`SelectionKindRead` để ĐỌC (thêm hai loại Admin điều chỉnh
và năm loại bỏ lựa chọn). Mọi danh sách mã đóng ở đây có ca so với hằng của mô hình và dịch vụ: sót một mã là cả màn trả 500.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .admission_review import parse_reason

INT4_MAX = 2**31 - 1
#: Mã băm của dòng kiểm.
ROW_HASH_PATTERN = r"^[0-9a-f]{64}$"
#: Trần độ dài lý do — cùng trần lý do của quyền Thư ký (C1) / quyền duyệt chéo GĐ1b.
NOTE_MAX_LENGTH = 500

SelectionKind = Literal[
    "admit_over_major_quota",
    "consider_next_choice",
    "defer_supplement",
    "admit_without_ethnic_bonus",
    "exclude_this_session",
    "keep_despite_inactive",
]


SelectionKindRead = Literal[
    "admit_over_major_quota",
    "consider_next_choice",
    "defer_supplement",
    "admit_without_ethnic_bonus",
    "exclude_this_session",
    "keep_despite_inactive",
    "admin_add",
    "admin_remove",
    "clear_seat",
    "clear_ethnic",
    "clear_inactive",
    "clear_exclude",
    "clear_admin",
]
#: Câu hỏi mà một loại trả lời, đúng thứ tự hiển thị.
SelectionQuestion = Literal["seat", "ethnic", "inactive", "exclude", "admin"]
#: Câu hỏi của Ban thư ký. Câu "admin" có đường ghi và đường bỏ riêng, chỉ Admin gọi được.
SecretaryQuestion = Literal["seat", "ethnic", "inactive", "exclude"]
AdjustmentKind = Literal["admin_add", "admin_remove"]
StaleReason = Literal["row_changed", "rule_outdated", "input_outdated", "session_cancelled", "replaced_by_old_rule"]


class SelectionPut(BaseModel):
    kind: SelectionKind
    based_on_row_hash: str = Field(..., pattern=ROW_HASH_PATTERN)
    supersedes_id: Optional[int] = Field(..., ge=1, le=INT4_MAX)
    note: Optional[str] = Field(None, max_length=NOTE_MAX_LENGTH)
    #: S1 — lượt mà người chọn đang xem. Lần xét theo danh sách BẮT BUỘC (thiếu ⇒ 400 ``based_on_run_id_required`` của dịch vụ, không
    #: phải 422 — khuôn chung chưa biết phạm vi); toàn năm tuỳ chọn. Gửi mà khác lượt mới nhất ⇒ 409 ``SELECTION_STALE``.
    based_on_run_id: Optional[int] = Field(None, ge=1, le=INT4_MAX)

    model_config = ConfigDict(extra="forbid")


class SelectionClearIn(BaseModel):
    """S2 — bỏ câu trả lời của MỘT câu hỏi. ``supersedes_id`` = dòng cuối của em, mọi câu hỏi; bắt buộc là số, vì em chưa có lựa chọn nào thì
    không có gì để bỏ."""

    question: SecretaryQuestion
    supersedes_id: int = Field(..., ge=1, le=INT4_MAX)

    model_config = ConfigDict(extra="forbid")


class AdjustmentPut(BaseModel):
    """S2 — Admin cho em vào (``admin_add``, kèm nguyện vọng) hoặc loại em ra (``admin_remove``, không kèm). Lý do luôn bắt buộc."""

    kind: AdjustmentKind
    choice_id: Optional[int] = Field(..., ge=1, le=INT4_MAX)
    note: str
    based_on_run_id: int = Field(..., ge=1, le=INT4_MAX)
    based_on_row_hash: str = Field(..., pattern=ROW_HASH_PATTERN)
    supersedes_id: Optional[int] = Field(..., ge=1, le=INT4_MAX)

    model_config = ConfigDict(extra="forbid")

    @field_validator("note")
    @classmethod
    def _note(cls, v: str) -> str:
        return parse_reason(v, name="lý do điều chỉnh", max_length=NOTE_MAX_LENGTH)

    @model_validator(mode="after")
    def _choice_goes_with_add(self) -> "AdjustmentPut":
        if (self.choice_id is None) == (self.kind == "admin_add"):
            raise ValueError("cho em vào thì phải kèm nguyện vọng; loại em ra thì không kèm nguyện vọng")
        return self


class AdjustmentClearIn(BaseModel):
    """S2 — bỏ điều chỉnh của Admin. ``supersedes_id``: như :class:`SelectionClearIn`."""

    supersedes_id: int = Field(..., ge=1, le=INT4_MAX)

    model_config = ConfigDict(extra="forbid")


class SelectionView(BaseModel):
    id: int
    session_id: int
    profile_id: int
    question: SelectionQuestion
    kind: SelectionKindRead
    choice_id: Optional[int] = None
    based_on_run_id: int
    based_on_row_hash: str
    decided_by_user_id: int
    decided_by_username: Optional[str] = None
    decided_by_full_name: Optional[str] = None
    decided_at: datetime
    note: Optional[str] = None
    supersedes_id: Optional[int] = None
    #: Lựa chọn đã CŨ — ``True`` đúng khi ``stale_reasons`` không rỗng (giữ cho người gọi cũ; R32 / W3 mở rộng sang luật cũ).
    is_stale: bool
    #: R40 / Y4 (owner 28-11): nguyên nhân, thứ tự cố định — ``row_changed`` (dòng hiện tại không còn hồ sơ / mã băm lệch),
    #: ``rule_outdated`` (lượt mới nhất / lượt dựa vào tính theo luật cũ), ``input_outdated`` (S1, chỉ lần xét theo danh sách: danh sách,
    #: điểm sàn, số tối đa hoặc bảng chỉ tiêu hiện tại khác lượt dựa vào), ``session_cancelled`` (S1, chỉ lần xét theo danh sách: lần xét đã
    #: huỷ), ``replaced_by_old_rule`` (S2: sau dòng này có một lần chọn ghi ở bản phần mềm cũ, bản ấy coi dòng mới thay hẳn mọi dòng trước).
    #: Rỗng = không cũ. Giao diện hiện câu riêng cho từng lý do.
    stale_reasons: List[StaleReason]


class SelectionListOut(BaseModel):
    """``items``: câu trả lời đang có của từng câu hỏi, mọi hồ sơ (kể cả câu đã cũ), sắp theo hồ sơ rồi theo thứ tự câu hỏi."""

    session_id: int
    latest_run_id: Optional[int] = None
    items: List[SelectionView]


class CurrentAnswerOut(BaseModel):
    question: SelectionQuestion
    selection_id: int


class SelectionHistoryOut(BaseModel):
    """``effective_selection_id``: dòng CUỐI chuỗi của em, mọi loại — gửi lại ở ``supersedes_id``. ``current_answers``: câu trả lời đang có
    của từng câu hỏi (kể cả câu đã cũ). ``items``: cả lịch sử, mới trước, gồm những lần bỏ lựa chọn."""

    session_id: int
    profile_id: int
    effective_selection_id: Optional[int] = None
    current_answers: List[CurrentAnswerOut]
    items: List[SelectionView]
