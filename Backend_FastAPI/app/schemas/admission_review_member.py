# app/schemas/admission_review_member.py
"""S1 "lần xét theo danh sách" — thân request / phản hồi M1–M7 (hợp đồng API S1 §4). Bảng kiểm, khung chi tiết, xem trước danh sách
dán, thêm, bỏ, sửa Quyết định cũ. S2 thêm kết quả cuối của từng em và dấu "đưa nhầm" của em đã bỏ.

Mọi thân request ``extra = "forbid"``. KHÔNG trường nào của phản hồi mang CCCD, điện thoại, địa chỉ. CCCD chỉ đi vào ở thân M4
(:class:`MemberPreviewIn`): phần tử khai kiểu LỎNG để giá trị sai dạng ra dòng lỗi ``bad_format`` của dịch vụ chứ không ra 422; lỗi 422
còn lại của route ấy (thiếu trường, quá số phần tử…) không lặp lại giá trị gửi lên (``exception_handlers.NO_ECHO_422_PREFIXES``).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..models.admission_review_member import REMOVE_REASON_MAX, REVIEW_MEMBER_LIMIT
from .admission_review import RowOut, parse_old_decision_number, parse_reason
from .admission_review_decision import DecisionSource, MemberDecisionOut, Outcome
from .admission_review_selection import INT4_MAX

MEMBER_QUERY_MAX_LENGTH = 100
MEMBER_PAGE_SIZE_DEFAULT = 50
MEMBER_PAGE_SIZE_MAX = 200

MemberResult = Literal[
    "passed", "passed_with_warning", "needs_decision", "incomplete", "not_passed", "withdrawn", "not_checked"
]
#: Bộ lọc nhận thêm nhóm gộp "cần xử lý".
MemberResultFilter = Literal[
    "passed",
    "passed_with_warning",
    "needs_decision",
    "incomplete",
    "not_passed",
    "withdrawn",
    "not_checked",
    "action_needed",
]
OwnerGroup = Literal["document_reviewer", "accountant", "profile_officer", "secretary", "school_decision", "admin"]
PreviewErrorCode = Literal[
    "bad_format", "duplicate", "not_found", "wrong_year", "multiple_profiles", "already_member", "in_other_draft_list"
]


# ═══════════════════════════════════════════ request ═══════════════════════════════════════════
class MemberPreviewIn(BaseModel):
    """M4 — số CCCD đã dán, đúng thứ tự (``line_no`` của phản hồi = vị trí trong mảng, đếm từ 1)."""

    codes: List[Any] = Field(..., min_length=1, max_length=REVIEW_MEMBER_LIMIT)

    model_config = ConfigDict(extra="forbid")


class MemberSearchIn(BaseModel):
    """Route tìm (bổ sung 3 §2) — bộ lọc của M1 + ``q`` (họ tên hoặc mã hồ sơ). Chữ tìm đi trong THÂN để số CCCD dán nhầm không lên URL
    và nhật ký truy cập; lỗi 422 của route này cũng không lặp lại giá trị gửi lên."""

    q: str = Field(..., max_length=MEMBER_QUERY_MAX_LENGTH)
    result: Optional[MemberResultFilter] = None
    owner_group: Optional[OwnerGroup] = None
    page: int = Field(1, ge=1, le=INT4_MAX)
    page_size: int = Field(MEMBER_PAGE_SIZE_DEFAULT, ge=1, le=MEMBER_PAGE_SIZE_MAX)

    model_config = ConfigDict(extra="forbid")


class MembersAddIn(BaseModel):
    """M5 — thêm theo id đã xem trước; ``version`` = ``session_version`` của M4."""

    profile_ids: List[int] = Field(..., min_length=1, max_length=REVIEW_MEMBER_LIMIT)
    version: int = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")

    @field_validator("profile_ids")
    @classmethod
    def _profile_ids(cls, v: List[int]) -> List[int]:
        if any(i < 1 or i > INT4_MAX for i in v):
            raise ValueError("id hồ sơ không hợp lệ")
        return v


class MemberRemoveIn(BaseModel):
    """M6 — bỏ một em; lý do bắt buộc (1–500 ký tự sau khi cắt khoảng trắng). ``as_mistake``: em không có tên trên Quyết định cũ ⇒ không tính
    vào tổng số em; thiếu ⇒ có tính (màn hình bản cũ không gửi khoá này)."""

    reason: str
    as_mistake: bool = False
    version: int = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        return parse_reason(v, name="lý do bỏ", max_length=REMOVE_REASON_MAX)


class MemberRemovalMarkIn(BaseModel):
    """S2 — sửa dấu "đưa nhầm" của một em đã bỏ; lý do bắt buộc, chỉ lưu ở vết."""

    as_mistake: bool
    reason: str
    version: int = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        return parse_reason(v, name="lý do sửa dấu", max_length=REMOVE_REASON_MAX)


class OldDecisionPutIn(BaseModel):
    """M7 — sửa Quyết định cũ. Bốn trường BẮT BUỘC có mặt, cho phép ``null``. ``expected_*`` = giá trị người sửa đang thấy (lệch giá
    trị đang lưu ⇒ 409). Thiếu một nửa số / ngày ⇒ 400 của dịch vụ, không phải 422."""

    number: Optional[str]
    signed_on: Optional[date]
    expected_number: Optional[str]
    expected_signed_on: Optional[date]

    model_config = ConfigDict(extra="forbid")

    @field_validator("number")
    @classmethod
    def _number(cls, v: Optional[str]) -> Optional[str]:
        return parse_old_decision_number(v)


# ═══════════════════════════════════════════ phản hồi ═══════════════════════════════════════════
class MemberIssueOut(BaseModel):
    """Một mục "còn thiếu gì" / "cảnh báo" — câu, nhóm xử lý, bước tiếp theo do bảng tra của máy chủ viết."""

    code: str
    text: str
    detail: Optional[str]
    owner_group: OwnerGroup
    owner_group_label: str
    next_step: str


class MemberItemOut(BaseModel):
    member_id: int
    profile_id: int
    profile_code: str
    #: Hồ sơ nháp có thể chưa có họ tên ⇒ chuỗi rỗng.
    full_name: str
    added_at: datetime
    added_by_full_name: Optional[str]
    result: MemberResult
    result_label: str
    issues: List[MemberIssueOut]
    warnings: List[MemberIssueOut]
    can_remove: bool
    #: S2 — kết quả cuối; ``null`` khi em chưa có kết quả, chưa kiểm, hoặc lượt kiểm đã cũ.
    outcome: Optional[Outcome]
    outcome_label: str
    decision_source: Optional[DecisionSource]


class MemberRunRefOut(BaseModel):
    """Lượt kiểm XONG mới nhất mà bảng đang dựa vào."""

    id: int
    finished_at: datetime


class MemberCountsOut(BaseModel):
    passed: int
    passed_with_warning: int
    needs_decision: int
    incomplete: int
    not_passed: int
    withdrawn: int
    not_checked: int
    action_needed: int


class MemberOwnerGroupOut(BaseModel):
    code: OwnerGroup
    label: str
    member_count: int


class MemberPageOut(BaseModel):
    """M1. ``counts`` / ``owner_groups`` đếm trên CẢ danh sách, không theo bộ lọc."""

    session_id: int
    session_version: int
    run: Optional[MemberRunRefOut]
    input_outdated: bool
    rule_outdated: bool
    notice: Optional[str]
    member_count: int
    member_limit: int
    removed_count: int
    #: ``null`` khi chưa kiểm hoặc kết quả đã cũ — không hiện số đạt không còn đúng.
    passed_total: Optional[int]
    counts: MemberCountsOut
    owner_groups: List[MemberOwnerGroupOut]
    can_export: bool
    export_blocked_text: Optional[str]
    items: List[MemberItemOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class MemberDetailOut(BaseModel):
    """M2. ``row`` cùng khuôn E9; ``null`` khi em chưa có dòng ở lượt mới nhất, khi ấy ``decision`` cũng ``null``. ``can_open_profile``: người
    gọi mở được trang hồ sơ của em ấy không (đủ mọi cổng của ``GET /admissions/{id}``: ``deps.can_open_profile_page``)."""

    item: MemberItemOut
    run: Optional[MemberRunRefOut]
    input_outdated: bool
    row: Optional[RowOut]
    decision: Optional[MemberDecisionOut]
    can_open_profile: bool


class MemberPreviewProfileOut(BaseModel):
    profile_id: int
    profile_code: str
    full_name: str


class MemberPreviewRowOut(BaseModel):
    """Một dòng đã dán. KHÔNG lặp lại CCCD — giao diện ghép theo ``line_no``."""

    line_no: int
    status: Literal["ok", "warning", "error"]
    error_code: Optional[PreviewErrorCode]
    text: Optional[str]
    profile: Optional[MemberPreviewProfileOut]


class MemberPreviewOut(BaseModel):
    session_version: int
    member_count: int
    member_limit: int
    ok_count: int
    error_count: int
    can_confirm: bool
    rows: List[MemberPreviewRowOut]
