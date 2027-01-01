# app/schemas/admission_review_decision.py
"""S2 — phần "kết quả cuối" của MỘT em ở chi tiết danh sách: trúng hay loại, ai quyết, Ban thư ký còn trả lời câu nào, Admin điều chỉnh được
gì. Chỉ khuôn phản hồi; mọi câu chữ và mọi cờ bấm được do máy chủ tính (``admission_review_decision_view``).

Không họ tên, không CCCD của học sinh. Mọi danh sách mã đóng có ca so với hằng của mô hình: sót một mã là cả màn trả 500.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel

from .admission_review import SeatTieOut
from .admission_review_selection import SelectionKind, SelectionQuestion, SelectionView

Outcome = Literal["admitted", "excluded"]
DecisionSource = Literal["machine", "secretary", "admin"]


class MajorRefOut(BaseModel):
    """Một học vụ. ``degree_level`` luôn hiện cùng tên: nhiều ngành có cả dòng cao đẳng lẫn dòng trung cấp trùng tên."""

    offering_academic_info_id: int
    major_code: Optional[str]
    major_name: Optional[str]
    degree_level: Optional[str]
    offering_type: Optional[str]


class QuestionOptionOut(BaseModel):
    kind: SelectionKind
    label: str
    note_required: bool
    enabled: bool
    #: Vì sao nút tắt; ``null`` khi kết quả của em cho phép chọn (người xem có quyền hay không thì xem ``enabled``).
    blocked_text: Optional[str]


class QuestionOut(BaseModel):
    """Một câu hỏi của Ban thư ký. ``required``: chưa trả lời thì em chưa có kết quả. ``in_advance``: em dưới điểm sàn, trả lời trước phòng khi
    Admin cho vào. ``answer``: câu trả lời đang có, kể cả đã cũ (xem ``is_stale`` của nó)."""

    question: SelectionQuestion
    text: str
    required: bool
    in_advance: bool
    answer: Optional[SelectionView]
    options: List[QuestionOptionOut]
    can_clear: bool


class AddChoiceOut(BaseModel):
    choice_id: int
    major: MajorRefOut
    review_total: Optional[str]
    floor_score: Optional[str]


class AdjustmentOut(BaseModel):
    """Phần Admin điều chỉnh. ``add_warnings``: mọi điều đang vượt nếu cho em vào; ``answers_needed``: câu Ban thư ký còn phải trả lời nếu cho
    vào."""

    current: Optional[SelectionView]
    add_choices: List[AddChoiceOut]
    can_add: bool
    add_blocked_text: Optional[str]
    add_warnings: List[str]
    answers_needed: List[SelectionQuestion]
    can_remove: bool
    remove_blocked_text: Optional[str]
    can_clear: bool


class MemberDecisionOut(BaseModel):
    """``last_selection_id``: gửi lại nguyên ở ``supersedes_id`` của MỌI thao tác ghi cho em này; ``based_on_run_id``, ``row_hash``: gửi lại ở
    các thao tác ghi dựa vào kết quả kiểm. Lượt kiểm đã cũ ⇒ ``outcome`` là ``null``. ``rule_outdated``: lượt kiểm tính theo bộ luật cũ ⇒
    ``questions`` chỉ gồm câu ĐÃ có trả lời, để đọc: không nút, không câu nào bắt buộc."""

    rule_outdated: bool
    based_on_run_id: int
    row_hash: str
    last_selection_id: Optional[int]
    seat_ties: List[SeatTieOut]
    outcome: Optional[Outcome]
    decision_source: Optional[DecisionSource]
    final_choice_id: Optional[int]
    questions: List[QuestionOut]
    adjustment: AdjustmentOut
    can_answer: bool
    can_adjust: bool
