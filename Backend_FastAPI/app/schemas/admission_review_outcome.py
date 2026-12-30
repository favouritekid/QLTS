# app/schemas/admission_review_outcome.py
"""S2 — thân request / phản hồi của bảng tổng lần xét (``GET …/outcome``) và số em trên Quyết định cũ (``GET`` / ``PUT …/caps``).

Thân request ``extra = "forbid"``. Giới hạn số dòng, độ dài, độ lớn là giới hạn KỸ THUẬT, không phải con số nghiệp vụ. Điều vướng chỉ nêu mã
hồ sơ, không họ tên; họ tên chỉ có ở danh sách em đã bỏ, mà chỉ Admin xem được. Không CCCD ở đâu cả.

Mọi danh sách mã đóng có ca so với hằng của dịch vụ: sót một mã là cả màn trả 500.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..models.admission_review_session_cap import CAP_LABEL_MAX, normalized_cap_label
from .admission_review import SessionAction, SessionStatus
from .admission_review_decision import MajorRefOut
from .admission_review_member import MemberRunRefOut, OwnerGroup
from .admission_review_selection import INT4_MAX, SelectionQuestion

CAPS_MAX_ITEMS = 500
CAP_MAX = 9999

BlockerCode = Literal[
    "run_missing",
    "run_outdated",
    "quota_table_not_locked",
    "profile_ineligible",
    "answer_missing",
    "answer_stale",
    "waiting_supplement",
    "next_choice_unavailable",
    "tuition_major_mismatch",
    "session_cap_missing",
    "session_cap_total_mismatch",
    "group_ceiling_exceeded",
    "occupants_major_unclear",
    "nobody_admitted",
    "below_floor",
    "adjustment_stale",
    "adjustment_hard_limit",
    "major_over_quota",
    "major_over_session_cap",
    "path_over_quota",
    "session_cap_differs",
    "tie_seats_left",
    "below_floor_answers_open",
]
UnclearCause = Literal["not_counted", "keys_conflict"]


# ═══════════════════════════════════════════ request ═══════════════════════════════════════════
class CapIn(BaseModel):
    offering_academic_info_id: int = Field(..., ge=1, le=INT4_MAX)
    max_admissions: int = Field(..., ge=0, le=CAP_MAX)

    model_config = ConfigDict(extra="forbid")


class PaperOnlyIn(BaseModel):
    """Ngành có trên giấy mà phần mềm không còn học vụ của năm. Tên: gộp khoảng trắng, một dạng chữ có dấu ⇒ hai cách gõ của cùng một tên
    không thành hai dòng. ``offering_academic_info_id``: học vụ gốc của dòng (``PaperOnlyOut``), số vẫn lưu theo học vụ ấy; ``null`` ở dòng
    ghi theo tên. Bắt buộc có khoá: bỏ sót mà hiểu ngầm là ``null`` thì mất học vụ gốc."""

    major_label: str
    max_admissions: int = Field(..., ge=0, le=CAP_MAX)
    offering_academic_info_id: Optional[int] = Field(..., ge=1, le=INT4_MAX)

    model_config = ConfigDict(extra="forbid")

    @field_validator("major_label")
    @classmethod
    def _major_label(cls, v: str) -> str:
        v = normalized_cap_label(v)
        if not v:
            raise ValueError("tên ngành không được để trống")
        if len(v) > CAP_LABEL_MAX:
            raise ValueError("tên ngành tối đa %d ký tự" % CAP_LABEL_MAX)
        return v


class CapsPutIn(BaseModel):
    """Thay TOÀN BỘ số trên giấy; hai danh sách rỗng = xoá hết. ``version`` = phiên bản lần xét đang xem (lệch ⇒ 409, không ghi gì)."""

    version: int = Field(..., ge=1)
    caps: List[CapIn] = Field(..., max_length=CAPS_MAX_ITEMS)
    paper_only: List[PaperOnlyIn] = Field(..., max_length=CAPS_MAX_ITEMS)

    model_config = ConfigDict(extra="forbid")


# ═══════════════════════════════════════════ phản hồi ═══════════════════════════════════════════
class CapTotalsOut(BaseModel):
    """``paper_total`` = tổng mọi số đã nhập; ``member_count`` = số em đang trong danh sách; ``removed_counted`` = số em đã bỏ mà không đánh dấu
    đưa nhầm. ``matches``: số thứ nhất có bằng tổng hai số sau không; ``null`` khi lần xét không có Quyết định cũ (``compared`` sai)."""

    paper_total: int
    member_count: int
    removed_counted: int
    removed_as_mistake: int
    compared: bool
    matches: Optional[bool]


class OtherOnPaperOut(BaseModel):
    """Hàng gộp "ngành khác trên giấy": mọi ngành mà cổng nhập điểm sàn không nhận, và em không có nguyện vọng nào. ``paper_total``: ``null`` =
    chưa nhập dòng nào; ``0`` = đã nhập số 0."""

    paper_total: Optional[int]
    in_list: int
    removed_counted: int
    differs: bool


class ProfileRefOut(BaseModel):
    """``note``: điều phải biết riêng về em này. Nay chỉ điều vướng "chưa rõ ngành" có, để nói hồ sơ đang ghi những ngành nào."""

    profile_id: int
    profile_code: str
    note: Optional[str]


class OutcomeMajorOut(MajorRefOut):
    """``admitted``, ``excluded``, ``undecided`` đếm theo nguyện vọng cuối, em chưa có thì theo nguyện vọng thứ nhất; ``in_list``,
    ``removed_counted`` luôn theo nguyện vọng thứ nhất. ``used``, ``seats_left``: trước khi tính em của lần này."""

    admitted: int
    excluded: int
    undecided: int
    in_list: int
    removed_counted: int
    session_cap: Optional[int]
    cap_differs: bool
    annual_admission_quota: Optional[int]
    used: int
    seats_left: Optional[int]
    tie_seats_left: int


class OutcomeGroupOut(BaseModel):
    group_id: int
    code: str
    name: str
    ceiling: int
    used: int
    #: Trong ``used``, bao nhiêu em mới chỉ đang giữ chỗ ở lần xét đã khoá khác.
    held: int
    admitted: int
    would_exceed: bool


class OutcomePathOut(BaseModel):
    admission_path_id: int
    name: Optional[str]
    major: MajorRefOut
    quota: Optional[int]
    used: int
    admitted: int
    would_exceed: bool


class BlockerOut(BaseModel):
    """Một điều còn vướng; ``blocks_proposal`` và ``blocks_lock`` cùng sai = chỉ cảnh báo. ``profiles`` rỗng khi điều vướng là của cả lần
    xét."""

    code: BlockerCode
    question: Optional[SelectionQuestion]
    cause: Optional[UnclearCause]
    major: Optional[MajorRefOut]
    group_id: Optional[int]
    blocks_proposal: bool
    blocks_lock: bool
    owner_group: OwnerGroup
    owner_group_label: str
    text: str
    next_step: str
    profiles: List[ProfileRefOut]


class OutcomeOut(BaseModel):
    """Bảng tổng của lần xét. ``admitted`` + ``excluded`` + ``undecided`` = ``totals.member_count``. ``run_usable`` sai (chưa kiểm, hoặc lượt
    kiểm đã cũ) ⇒ mọi em chưa có kết quả. ``proposal``, ``lock`` luôn ``null`` tới khi mở bước đề xuất và khoá."""

    session_id: int
    session_version: int
    status: SessionStatus
    run: Optional[MemberRunRefOut]
    run_usable: bool
    totals: CapTotalsOut
    admitted: int
    excluded: int
    undecided: int
    majors: List[OutcomeMajorOut]
    other_on_paper: Optional[OtherOnPaperOut]
    groups: List[OutcomeGroupOut]
    paths: List[OutcomePathOut]
    blockers: List[BlockerOut]
    proposal: None
    lock: None
    can_propose: bool
    propose_blocked_text: Optional[str]
    can_lock: bool
    lock_blocked_text: Optional[str]
    available_actions: List[SessionAction]


class CapRowOut(MajorRefOut):
    max_admissions: Optional[int]
    in_list: int
    removed_counted: int
    differs: bool


class PaperOnlyOut(BaseModel):
    """``from_removed_major``: số đã nhập theo học vụ mà học vụ ấy nay không còn hợp lệ; tên điền sẵn. ``offering_academic_info_id``: học vụ
    gốc của dòng ấy, phải gửi lại cùng số; ``null`` ở dòng nhập theo tên. Trong một danh sách không có hai tên trùng nhau."""

    major_label: str
    max_admissions: int
    from_removed_major: bool
    offering_academic_info_id: Optional[int]


class RemovedMemberOut(BaseModel):
    """Lần bỏ GẦN NHẤT của một em không còn trong danh sách."""

    member_id: int
    profile_id: int
    profile_code: str
    full_name: str
    removed_at: datetime
    removed_by_full_name: Optional[str]
    remove_reason: str
    removed_as_mistake: bool
    can_correct_mark: bool


class CapsOut(BaseModel):
    session_id: int
    session_version: int
    available_actions: List[SessionAction]
    has_old_decision: bool
    rows: List[CapRowOut]
    paper_only: List[PaperOnlyOut]
    other_on_paper: Optional[OtherOnPaperOut]
    #: Ngành khác của năm, để thêm tay.
    other_majors: List[MajorRefOut]
    totals: CapTotalsOut
    removed_members: List[RemovedMemberOut]
