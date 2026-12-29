# app/schemas/admission_review.py
"""GĐ2-B — thân request / phản hồi của 9 API lần xét nháp (hợp đồng API GĐ2-B bản 4 ``b877fba1…`` §1–§4, E1–E9).

Tên trường tiếng Anh (owner 17-11); mã có sẵn của GĐ1 / engine giữ nguyên chữ trong giá trị. Mọi thân request ``extra = "forbid"``
(khoá lạ ⇒ 422 — kể cả mọi khoá kiểu "vượt chỉ tiêu": hợp đồng §1.1, HĐ10). Giới hạn số phần tử / độ dài là giới hạn KỸ THUẬT
(hợp đồng ghi rõ), không phải con số nghiệp vụ.

Điểm (hợp đồng §1.4): request nhận SỐ hoặc CHUỖI thập phân, ``>= 0``, tối đa hai chữ số thập phân, ``<= 999.99``; phản hồi luôn là
CHUỖI đúng hai chữ số (``admission_review_rules.format_score`` — một nguồn). Phản hồi KHÔNG có CCCD, điện thoại, ngày sinh, địa
chỉ, tên dân tộc, và không có trường / tham số nào cho phép vượt chỉ tiêu (hợp đồng §3.5, §1.8).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

from ..models.admission_review import OLD_DECISION_NUMBER_MAX

#: Chuỗi điểm của phản hồi (hợp đồng §1.4, HĐ3).
SCORE_TEXT_PATTERN = r"^\d{1,3}\.\d{2}$"
#: Chuỗi điểm của REQUEST: 1–3 chữ số ASCII phần nguyên, tối đa 2 chữ số thập phân (không dấu, không mũ; ``[0-9]`` chứ không ``\d`` —
#: ``\d`` của Python khớp cả chữ số Unicode khác, ``Decimal`` lại nhận chúng).
_SCORE_IN_TEXT = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,2})?$")
_CENT = Decimal("0.01")
FLOOR_SCORE_MAX = Decimal("999.99")  # NUMERIC(5,2) của ``admission_review_floor.floor_score`` — giới hạn kỹ thuật

#: Giới hạn kỹ thuật (hợp đồng §2 E4, E5; §1.6).
FLOORS_MAX_ITEMS = 500
CANCEL_REASON_MAX_LENGTH = 1000
LIST_PAGE_SIZE_MAX = 100  # E2, E7
LIST_PAGE_SIZE_DEFAULT = 20
ROWS_PAGE_SIZE_MAX = 200  # E9
ROWS_PAGE_SIZE_DEFAULT = 50
#: E9 — mẫu tham số lọc (hợp đồng §2 E9).
ROW_REASON_CODE_PATTERN = r"^[A-Za-z0-9_:]+$"
ROW_FLAG_PATTERN = r"^[a-z0-9_]+$"

#: Hai danh sách mã đóng, mỗi danh sách có ca so với hằng của mô hình / dịch vụ: sót một mã là cả màn trả 500.
SessionStatus = Literal["draft", "cancelled", "locked"]
SessionAction = Literal[
    "edit_members",
    "edit_old_decision",
    "edit_floors",
    "run_evaluate",
    "cancel",
    "edit_caps",
    "adjust",
    "lock",
    "unlock",
    "select",
    "propose",
]
SeatLimit = Literal["major_quota", "session_cap"]
ScopeKind = Literal["year", "list"]  # S1 — phạm vi lần xét, chọn lúc tạo, không bao giờ đổi
RowTab = Literal["auto", "needs_decision", "not_passed", "ineligible"]  # hợp đồng §4.5


def parse_floor_score(value: Any) -> Decimal:
    """Điểm sàn gửi lên ⇒ ``Decimal`` hai chữ số. Số nguyên / số thực (giá trị phải biểu diễn được bằng ≤ 2 chữ số thập phân) hoặc
    chuỗi ``^[0-9]{1,3}(\\.[0-9]{1,2})?$``; ``>= 0``; ``<= 999.99``. ``bool``, NaN, vô cực, chuỗi mũ / có dấu ⇒ lỗi (⇒ 422). Số thực đi qua
    ``repr`` (chuỗi ngắn nhất) — ``0.1 + 0.2`` không lọt thành ``0.30``."""
    if isinstance(value, bool):
        raise ValueError("điểm sàn phải là số hoặc chuỗi thập phân")
    if isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("điểm sàn không hợp lệ")
        d = Decimal(repr(value))
    elif isinstance(value, str):
        s = value.strip()
        if not _SCORE_IN_TEXT.fullmatch(s):
            raise ValueError("điểm sàn phải là số thập phân, tối đa hai chữ số sau dấu chấm")
        d = Decimal(s)
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("điểm sàn không hợp lệ")
        d = value
    else:
        raise ValueError("điểm sàn phải là số hoặc chuỗi thập phân")
    try:
        q = d.quantize(_CENT)
    except InvalidOperation:
        raise ValueError("điểm sàn không hợp lệ") from None
    if q != d:
        raise ValueError("điểm sàn tối đa hai chữ số sau dấu chấm")
    if q < 0 or q > FLOOR_SCORE_MAX:
        raise ValueError("điểm sàn phải trong khoảng 0 đến 999.99")
    if q == 0:
        q = Decimal("0.00")  # không để "-0.00"
    return q


def parse_old_decision_number(value: Optional[str]) -> Optional[str]:
    """Số Quyết định cũ (E1, M7): cắt khoảng trắng hai đầu, 1–100 ký tự; ``None`` = không có."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("số Quyết định cũ không được để trống")
    if len(value) > OLD_DECISION_NUMBER_MAX:
        raise ValueError("số Quyết định cũ tối đa %d ký tự" % OLD_DECISION_NUMBER_MAX)
    return value


def parse_reason(value: Optional[str], *, name: str, max_length: int) -> str:
    """Lý do BẮT BUỘC của một thao tác (``name`` = tên trong câu lỗi): cắt khoảng trắng hai đầu, không trống, không quá dài."""
    value = (value or "").strip()
    if not value:
        raise ValueError("%s không được để trống" % name)
    if len(value) > max_length:
        raise ValueError("%s tối đa %d ký tự" % (name, max_length))
    return value


# ═══════════════════════════════════════════ request ═══════════════════════════════════════════
class ReviewSessionCreateIn(BaseModel):
    """E1 — tạo lần xét nháp cho một năm + một đợt (đợt phải thuộc đúng năm). S1: ``scope_kind`` thiếu ⇒ toàn năm; số và ngày Quyết
    định cũ chỉ đi với lần xét theo danh sách, cùng có hoặc cùng trống (dịch vụ trả 400 có mã, không phải 422)."""

    academic_year: int = Field(..., ge=2000, le=2100, description="Năm tuyển sinh")
    admission_round_id: int = Field(..., ge=1, description="Đợt tuyển sinh — thuộc đúng năm")
    scope_kind: ScopeKind = Field("year", description="Phạm vi: toàn năm / theo danh sách")
    old_decision_number: Optional[str] = Field(None, description="Số Quyết định cũ — chỉ lần xét theo danh sách")
    old_decision_date: Optional[date] = Field(None, description="Ngày ký Quyết định cũ")

    model_config = ConfigDict(extra="forbid")

    @field_validator("old_decision_number")
    @classmethod
    def _old_decision_number(cls, v: Optional[str]) -> Optional[str]:
        return parse_old_decision_number(v)


class ReviewFloorIn(BaseModel):
    offering_academic_info_id: int = Field(..., ge=1, description="Học vụ cùng năm với lần xét, có thật, chưa xoá mềm")
    floor_score: Decimal = Field(
        ..., description="Số hoặc chuỗi thập phân, >= 0, tối đa 2 chữ số thập phân, <= 999.99 — so với tổng điểm ĐÃ cộng ưu tiên"
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("floor_score", mode="before")
    @classmethod
    def _floor_score(cls, v: Any) -> Decimal:
        return parse_floor_score(v)


class ReviewFloorsPutIn(BaseModel):
    """E4 — thay TOÀN BỘ điểm sàn; mảng rỗng = xoá hết. ``version`` = phiên bản lần xét đang xem (lệch ⇒ 409, không ghi gì)."""

    version: int = Field(..., ge=1)
    floors: List[ReviewFloorIn] = Field(..., max_length=FLOORS_MAX_ITEMS)

    model_config = ConfigDict(extra="forbid")


class ReviewSessionCancelIn(BaseModel):
    """E5 — huỷ lần xét nháp (giải phóng mọi điểm sàn). Lý do bắt buộc (1–1000 ký tự sau khi cắt khoảng trắng), lưu vết."""

    version: int = Field(..., ge=1)
    reason: str = Field(..., description="Lý do huỷ — bắt buộc, lưu vết")

    model_config = ConfigDict(extra="forbid")

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        return parse_reason(v, name="lý do huỷ", max_length=CANCEL_REASON_MAX_LENGTH)


class ReviewRunCreateIn(BaseModel):
    """E6 — chạy kiểm hồ sơ. KHÔNG có trường nào khác (không vượt chỉ tiêu / sàn / điều kiện — hợp đồng §2 E6, HĐ10)."""

    kind: Literal["evaluate"]
    session_version: int = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")


# ═══════════════════════════════════════════ phản hồi ═══════════════════════════════════════════
class AdmissionRoundRefOut(BaseModel):
    id: int
    round_code: str
    round_name: str


class QuotaTableStateOut(BaseModel):
    """Bảng chỉ tiêu năm — ``SessionOut.quota_table`` là trạng thái HIỆN TẠI; ``RunInputs.quota_table`` là lúc chạy."""

    status: str
    version: int
    quota_fingerprint: str


class FloorOut(BaseModel):
    offering_academic_info_id: int
    floor_score: str = Field(..., pattern=SCORE_TEXT_PATTERN)
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    offering_type: Optional[str] = None
    #: ``null`` = chưa cấu hình; ``0`` = đóng tuyệt đối (hợp đồng §1.4).
    annual_admission_quota: Optional[int] = None
    group_code: Optional[str] = None
    is_deleted: bool
    updated_by_user_id: int
    #: S3 (phụ lục S3/S7) — họ tên HIỆN TẠI của người lưu sàn, đọc lúc GET; ``null`` = người ấy chưa khai họ tên.
    updated_by_full_name: Optional[str] = None
    updated_at: datetime


class RunSummaryOut(BaseModel):
    """Một dòng của danh sách run (E7) / ``latest_run`` (E2, E3)."""

    id: int
    kind: str
    status: str
    rule_version: str
    requested_by_user_id: int
    #: S3 — họ tên HIỆN TẠI của người chạy, đọc lúc GET; ``null`` = chưa khai họ tên.
    requested_by_full_name: Optional[str] = None
    requested_at: datetime
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    tab_counts: Optional[Dict[str, int]] = None
    config_changed_since_run: bool
    #: R20 (Codex S1) — ``True`` ⇔ ``rule_version`` khác bộ luật HIỆN HÀNH của máy chủ: kết quả theo luật cũ, không ghi lựa chọn
    #: được (409 ``SELECTION_RUN_RULE_OUTDATED``) — giao diện báo "chạy kiểm hồ sơ lại".
    rule_outdated: bool = False
    #: S1 — danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lượt này; CHỈ lần xét theo danh sách, toàn năm luôn ``False``.
    input_outdated: bool
    #: S1 — phạm vi của lần xét. Khoá mốc để giao diện biết phản hồi là của máy chủ có S1 (bổ sung 5 §2).
    scope_kind: ScopeKind


class OldDecisionOut(BaseModel):
    """S1 — Quyết định cũ gắn vào lần xét theo danh sách (chỉ ghi nhớ, không lấy danh sách từ đó)."""

    number: str
    signed_on: date


class SessionOut(BaseModel):
    """E1, E3, E4, E5, M5–M7 — chi tiết lần xét. ``floors`` luôn ``[]`` khi ``cancelled`` (P4)."""

    id: int
    academic_year: int
    admission_round: AdmissionRoundRefOut
    seq_no: int
    status: str
    version: int
    created_by_user_id: int
    #: S3 — họ tên HIỆN TẠI của người tạo / người huỷ, đọc lúc GET; ``null`` = chưa khai họ tên (người huỷ: cả khi chưa huỷ).
    created_by_full_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    cancelled_by_user_id: Optional[int] = None
    cancelled_by_full_name: Optional[str] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    #: S2 — có đủ ba trường khi và chỉ khi lần xét đang khoá.
    locked_by_user_id: Optional[int]
    locked_by_full_name: Optional[str]
    locked_at: Optional[datetime]
    #: S2 — lần mở khoá GẦN NHẤT; chưa mở lần nào ⇒ ``null``.
    unlocked_by_user_id: Optional[int]
    unlocked_by_full_name: Optional[str]
    unlocked_at: Optional[datetime]
    unlock_reason: Optional[str]
    quota_table: QuotaTableStateOut
    floors: List[FloorOut]
    latest_run: Optional[RunSummaryOut] = None
    latest_done_run_id: Optional[int] = None
    #: CÙNG hàm với cổng ghi (``admission_review_service.session_actions``) — giao diện hiện nút theo cờ này, không theo ``status``.
    available_actions: List[SessionAction]
    scope_kind: ScopeKind
    #: ``null`` khi chưa gắn, hoặc lần xét toàn năm.
    old_decision: Optional[OldDecisionOut]
    #: Số em còn trong danh sách; ``null`` khi lần xét toàn năm.
    member_count: Optional[int]
    #: ``False`` ⇒ người gọi không gọi được E7–E9.
    can_view_runs: bool
    #: S2 — có ít nhất một câu trả lời của Ban thư ký hoặc điều chỉnh của Admin chưa bị bỏ, của em đang trong danh sách (toàn năm: của mọi em).
    #: Giao diện dùng để nhắc trước khi sửa danh sách; không phải tải cả danh sách lựa chọn về chỉ để biết có hay không.
    has_selections: bool


class SessionListItemOut(BaseModel):
    id: int
    academic_year: int
    admission_round: AdmissionRoundRefOut
    seq_no: int
    status: str
    version: int
    created_by_user_id: int
    #: S3 — như ``SessionOut.created_by_full_name``.
    created_by_full_name: Optional[str] = None
    created_at: datetime
    floor_count: int
    latest_run: Optional[RunSummaryOut] = None
    #: S1 — như ``SessionOut``.
    scope_kind: ScopeKind
    old_decision: Optional[OldDecisionOut]
    member_count: Optional[int]


class SessionPageOut(BaseModel):
    items: List[SessionListItemOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    #: S1 (bổ sung 1 §1) — người gọi được phép gọi E1 hay không.
    can_create: bool
    #: S1 (bổ sung 5 §2) — E1 của máy chủ này nhận ``scope_kind``. Có khoá này thì trang RỖNG thiếu ``can_create`` cũng không bị giao diện
    #: đọc nhầm thành trang của máy chủ trước S1.
    supports_list_scope: Literal[True] = True


class RunFloorInputOut(BaseModel):
    offering_academic_info_id: int
    floor_score: str = Field(..., pattern=SCORE_TEXT_PATTERN)


#: Các khoá ``inputs`` chỉ lượt của lần xét theo danh sách có (ba khoá đầu của S1, hai khoá sau của S2).
LIST_RUN_INPUT_KEYS = ("scope_kind", "member_count", "member_set_sha256", "session_caps", "session_caps_unmatched")


class RunSessionCapInputOut(BaseModel):
    """Số tối đa của một ngành trên Quyết định cũ, đã chụp lúc chạy."""

    offering_academic_info_id: int
    max_admissions: int


class RunSessionCapUnmatchedInputOut(BaseModel):
    """Số của một ngành trên Quyết định cũ không còn học vụ: chỉ để cộng tổng, không xếp hạng ai theo nó."""

    major_label: str
    max_admissions: int


class RunInputsOut(BaseModel):
    """Đầu vào của run — BẤT BIẾN; ``floors`` là ẢNH CHỤP GIÁ TRỊ (P4), không tham chiếu bảng sàn. Các khoá của lượt theo danh sách
    (:data:`LIST_RUN_INPUT_KEYS`) VẮNG hẳn ở lượt toàn năm (hai khoá số tối đa vắng cả ở lượt chạy trước khi có chúng) — không trả
    ``null``: phản hồi giữ đúng JSON đã ghi, và giao diện khai chúng là "có thể vắng", không phải "có thể null"."""

    academic_year: int
    session_version: int
    floors: List[RunFloorInputOut]
    quota_table: QuotaTableStateOut
    fee_gate_mode: str
    snapshot_at: datetime
    scope_kind: Optional[ScopeKind] = None
    member_count: Optional[int] = None
    member_set_sha256: Optional[str] = None
    session_caps: Optional[List[RunSessionCapInputOut]] = None
    session_caps_unmatched: Optional[List[RunSessionCapUnmatchedInputOut]] = None

    @model_serializer(mode="wrap")
    def _drop_absent_list_keys(self, handler):
        out = handler(self)
        for key in LIST_RUN_INPUT_KEYS:
            if out.get(key) is None:
                out.pop(key, None)
        return out


class RunSummaryCountsOut(BaseModel):
    """``RunSummary`` (hợp đồng §3.3) — chỉ số đếm + mã."""

    rows_total: int
    pool_total: int
    tab_counts: Dict[str, int]
    reason_counts: Dict[str, int]
    flag_counts: Dict[str, int]
    warnings: List[str]


class QuotaViewMajorOut(BaseModel):
    offering_academic_info_id: int
    offering_id: Optional[int] = None
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    offering_type: Optional[str] = None
    group_id: Optional[int] = None
    group_code: Optional[str] = None
    annual_admission_quota: Optional[int] = None
    floor_score: Optional[str] = None
    used_publish: int
    used_approved: int
    used: int
    remaining: Optional[int] = None
    state: str
    candidates: int
    auto: int
    needs_decision: int
    offering_inactive: bool
    major_inactive: bool


class QuotaViewGroupOut(BaseModel):
    group_id: int
    code: str
    name: str
    ceiling: int
    used_publish: int
    used_approved: int
    used: int
    auto_in_run: int
    remaining_after_auto: int
    would_exceed: bool


class QuotaViewOut(BaseModel):
    majors: List[QuotaViewMajorOut]
    groups: List[QuotaViewGroupOut]


class RunOut(BaseModel):
    """E6 (202), E8 — chi tiết run. Mọi trường trừ ``config_changed_since_run`` (tính lúc GET) và ``requested_by_full_name`` (S3 —
    đọc lúc GET) là bất biến (hợp đồng §7)."""

    id: int
    session_id: int
    kind: str
    status: str
    rule_version: str
    requested_by_user_id: int
    #: S3 — như ``RunSummaryOut.requested_by_full_name``.
    requested_by_full_name: Optional[str] = None
    requested_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error_code: Optional[str] = None
    inputs: RunInputsOut
    summary: Optional[RunSummaryCountsOut] = None
    quota_view: Optional[QuotaViewOut] = None
    config_changed_since_run: bool
    #: R20 (Codex S1) — như ``RunSummaryOut.rule_outdated``.
    rule_outdated: bool = False
    #: S1 — như ``RunSummaryOut.input_outdated`` / ``scope_kind``.
    input_outdated: bool
    scope_kind: ScopeKind


class RunPageOut(BaseModel):
    items: List[RunSummaryOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    #: S1 (bổ sung 6 §2) — phạm vi của lần xét. Có khoá này ở TRANG thì một lượt mất hết khoá S1 cũng không bị giao diện đọc nhầm thành
    #: lượt của máy chủ trước S1.
    scope_kind: ScopeKind
    #: S1 (bổ sung 7 §2) — khoá thứ hai của trang, như trang E2: trang RỖNG mất ``scope_kind`` cũng không bị đọc nhầm thành trang của máy
    #: chủ trước S1.
    supports_list_scope: Literal[True] = True


class DocumentGapsOut(BaseModel):
    missing: List[str]
    not_verified: List[str]


class ConsideredChoiceOut(BaseModel):
    choice_id: int
    display_order: int
    offering_academic_info_id: int
    offering_id: int
    admission_path_id: int
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    offering_type: Optional[str] = None


class ScorePartsOut(BaseModel):
    subject_total: Optional[str] = None
    area: Optional[str] = None
    object: Optional[str] = None
    priority_total: Optional[str] = None


class SeatTieOut(BaseModel):
    """S2 — em nằm trong nhóm bằng điểm ở chỗ cuối của một giới hạn: nhóm có ``tied`` em, còn ``seats`` chỗ."""

    limit: SeatLimit
    seats: int
    tied: int


class PerChoiceOut(BaseModel):
    choice_id: int
    display_order: int
    offering_academic_info_id: Optional[int] = None
    status: str
    reason_codes: List[str]
    review_total: Optional[str] = None
    floor_score: Optional[str] = None
    #: S2 — ``null`` ở dòng ghi trước khi có năm khoá này, hoặc khi máy xét không biết.
    offering_id: Optional[int] = None
    admission_path_id: Optional[int] = None
    tuition_major_matches: Optional[bool] = None
    offering_inactive: Optional[bool] = None
    major_inactive: Optional[bool] = None


class PriorYearFindingOut(BaseModel):
    """Cờ A13 kèm năm + căn cứ (phụ lục kỹ thuật đợt 1 §1 — thêm trường phản hồi, loại "không phá")."""

    year: int
    basis: str
    status: Optional[str] = None


class RowOut(BaseModel):
    """E9 — một em trong một run. ``full_name`` / ``unit_id`` / ``unit_name`` đọc LÚC GET (không bất biến); mọi trường khác bất
    biến."""

    profile_id: int
    full_name: Optional[str] = None
    unit_id: Optional[int] = None
    #: S7 (phụ lục S3/S7) — tên của CHÍNH đơn vị ``unit_id`` (đọc cùng câu); ``null`` khi ``unit_id`` ``null`` (hồ sơ không còn).
    unit_name: Optional[str] = None
    profile_status: str
    tab: str
    reason_codes: List[str]
    flags: List[str]
    decision_hints: List[str]
    document_gaps: Optional[DocumentGapsOut] = None
    considered_choice: Optional[ConsideredChoiceOut] = None
    review_total: Optional[str] = None
    score_parts: Optional[ScorePartsOut] = None
    floor_score: Optional[str] = None
    rank_in_major: Optional[int] = None
    within_seats: Optional[bool] = None
    ethnic_priority_state: Optional[str] = None
    per_choice: List[PerChoiceOut]
    #: S2 — rỗng khi em không ở nhóm bằng điểm nào.
    seat_ties: List[SeatTieOut]
    prior_year_findings: List[PriorYearFindingOut]
    row_hash: str


class RowPageOut(BaseModel):
    items: List[RowOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    #: Số dòng theo tab của CẢ run (không theo bộ lọc).
    tab_counts: Dict[str, int]


# ═══════════════════════════════════ S1 — E10 floor-candidates (phụ lục HĐ4 E10) ═══════════════════════════════════
class FloorCandidateOut(BaseModel):
    """Một học vụ của năm lần xét cho màn nhập điểm sàn. Ba cờ do MÁY CHỦ tính (giao diện không suy luật):
    ``state`` = ``quota_state`` (hợp đồng §4.10, mở rộng được); ``floor_applicable`` = sàn có tác dụng ở máy xét (``state`` ∈
    {``ok``, ``floor_missing``}); ``floor_accepted`` = E4 nhận học vụ này (CÙNG vị từ ``review_floor_bad_member``)."""

    offering_academic_info_id: int
    offering_id: Optional[int] = None
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    offering_type: Optional[str] = None
    #: ``null`` = chưa cấu hình; ``0`` = đóng tuyệt đối (hợp đồng §1.4).
    annual_admission_quota: Optional[int] = None
    group_id: Optional[int] = None
    group_code: Optional[str] = None
    is_deleted: bool
    offering_inactive: bool
    major_inactive: bool
    #: Mức ĐANG lưu ở lần xét (``null`` = chưa có sàn).
    floor_score: Optional[str] = Field(None, pattern=SCORE_TEXT_PATTERN)
    state: str
    floor_applicable: bool
    floor_accepted: bool


class FloorCandidatesOut(BaseModel):
    """E10 — đọc trong MỘT ảnh chụp: lần xét (``version``, trạng thái, ``available_actions``), bảng chỉ tiêu HIỆN TẠI, học vụ."""

    session_id: int
    academic_year: int
    session_version: int
    session_status: str
    #: CÙNG hàm với E3 / cổng ghi (``admission_review_service.session_actions``) — có ``edit_floors`` thì mới soạn sàn được.
    available_actions: List[SessionAction]
    quota_table: QuotaTableStateOut
    items: List[FloorCandidateOut]
    #: Số học vụ theo ``state`` — đủ mọi giá trị §4.10 (0 khi không có).
    state_counts: Dict[str, int]
