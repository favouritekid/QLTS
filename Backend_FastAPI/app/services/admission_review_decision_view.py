# app/services/admission_review_decision_view.py
"""Phần "kết quả cuối" của từng em trên màn lần xét: trúng hay loại, ai quyết, Ban thư ký còn phải trả lời câu nào, Admin điều chỉnh được
gì. Hàm thuần: không CSDL, không log.

Luật ở ``admission_review_outcome``, câu chữ ở ``admission_review_outcome_text``; ở đây chỉ ghép thành khuôn phản hồi. Nút nào hiện là bấm
được thì cổng ghi cũng nhận, vì hai nơi hỏi cùng một hàm.

Kết quả đã cũ hoặc chưa kiểm thì KHÔNG em nào có kết quả: số trúng của một lượt cũ trông y như số thật mà không khoá được.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.models.admission_review import REVIEW_OUTCOME_ADMITTED, REVIEW_OUTCOME_EXCLUDED
from app.models.admission_review_selection import (
    SELECTION_KINDS_REASON_REQUIRED,
    SELECTION_QUESTION_ADMIN,
    SELECTION_QUESTION_EXCLUDE,
    SELECTION_QUESTIONS,
)
from app.services import admission_review_outcome_text as texts
from app.services.admission_review_answers import ReadSelection, SelectionChain
from app.services.admission_review_majors import MajorRef, major_out
from app.services.admission_review_outcome import (
    SECRETARY_QUESTIONS,
    OutcomeRow,
    ProfileOutcome,
    QuestionState,
    answers_needed_if_added,
    profile_outcome,
    question_states,
)
from app.services.admission_review_rules import SEAT_LIMIT_CODES, format_score

OUTCOME_LABELS: Mapping[Optional[str], str] = {
    REVIEW_OUTCOME_ADMITTED: "Trúng",
    REVIEW_OUTCOME_EXCLUDED: "Loại",
    None: "Chưa có kết quả",
}
#: Người xem không phải Admin: khối điều chỉnh chỉ để đọc.
ADJUST_ADMIN_ONLY = "Chỉ Admin được cho em vào hoặc loại em ra."


def outcome_fields(result: Optional[ProfileOutcome]) -> Dict[str, Any]:
    """Ba khoá về kết quả cuối ở danh sách em. ``None`` = em chưa được kiểm, hoặc lượt kiểm đã cũ."""
    value = result.outcome if result is not None else None
    return {
        "outcome": value,
        "outcome_label": OUTCOME_LABELS[value],
        "decision_source": result.decision_source if result is not None else None,
    }


@dataclass(frozen=True)
class DecisionGate:
    """Người xem ghi được gì ở lần xét này. ``can_answer`` / ``can_adjust``: theo vai và trạng thái lần xét. ``blocked_text``: vì sao lúc này
    không ai ghi được gì (lần xét đã khoá hay đã huỷ, lượt kiểm đã cũ); ``None`` = ghi được. ``rule_outdated``: lượt kiểm tính theo bộ luật
    cũ, dòng của nó thiếu dữ kiện để dựng câu hỏi ⇒ chỉ nêu các câu đã có trả lời, để đọc (:func:`_answered_questions`)."""

    can_answer: bool
    can_adjust: bool
    blocked_text: Optional[str]
    rule_outdated: bool


def _question_shown(state: QuestionState, asked_if_kept: Optional[QuestionState]) -> bool:
    """Câu "loại" luôn hiện. Câu khác hiện khi máy đang hỏi, còn loại nào chọn được, hoặc đã có câu trả lời. Em đang bị loại thì xét như
    chưa bị loại: người muốn đổi ý phải thấy câu nào đang chờ, kèm lời "bỏ lựa chọn loại trước"."""
    if state.question == SELECTION_QUESTION_EXCLUDE:
        return True
    return any(s.asked or bool(s.kinds) or s.answer is not None for s in (state, asked_if_kept) if s is not None)


def _question_out(
    state: QuestionState,
    *,
    asked: bool,
    row: OutcomeRow,
    answers: Mapping[str, ReadSelection],
    answer_view: Optional[Mapping[str, Any]],
    gate: DecisionGate,
) -> Dict[str, Any]:
    options = []
    for kind in texts.kinds_of(state.question):
        blocked = gate.blocked_text or texts.answer_blocked_text(kind, row, answers)
        options.append(
            {
                "kind": kind,
                "label": texts.option_label(kind, row),
                "note_required": kind in SELECTION_KINDS_REASON_REQUIRED,
                "enabled": gate.can_answer and blocked is None,
                "blocked_text": blocked,
            }
        )
    return {
        "question": state.question,
        "text": texts.question_text(state.question, asked=asked),
        "required": state.required,
        "in_advance": state.in_advance,
        "answer": answer_view,
        "options": options,
        "can_clear": gate.can_answer and gate.blocked_text is None and answer_view is not None,
    }


def _questions(
    row: OutcomeRow,
    answers: Mapping[str, ReadSelection],
    *,
    excluded: bool,
    answer_views: Mapping[str, Mapping[str, Any]],
    gate: DecisionGate,
) -> List[Dict[str, Any]]:
    if_kept: Dict[str, QuestionState] = {}
    if excluded:
        kept = {q: a for q, a in answers.items() if q not in (SELECTION_QUESTION_EXCLUDE, SELECTION_QUESTION_ADMIN)}
        if_kept = {s.question: s for s in question_states(row, kept)}
    out = []
    for state in question_states(row, answers):
        kept_state = if_kept.get(state.question)
        if not _question_shown(state, kept_state):
            continue
        asked = any(s.asked for s in (state, kept_state) if s is not None)
        out.append(
            _question_out(
                state, asked=asked, row=row, answers=answers, answer_view=answer_views.get(state.question), gate=gate
            )
        )
    return out


def _answered_questions(answer_views: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Các câu Ban thư ký ĐÃ trả lời, chỉ để đọc. Dùng khi dòng kiểm không đủ dữ kiện để biết máy đang hỏi gì: không nút nào, không nói câu
    nào bắt buộc."""
    return [
        {
            "question": question,
            "text": texts.question_text(question, asked=True),
            "required": False,
            "in_advance": False,
            "answer": answer_views[question],
            "options": [],
            "can_clear": False,
        }
        for question in SECRETARY_QUESTIONS
        if question in answer_views
    ]


def adjustment_out(
    row: OutcomeRow,
    answers: Mapping[str, ReadSelection],
    *,
    current: Optional[Mapping[str, Any]],
    majors: Mapping[int, MajorRef],
    gate: DecisionGate,
) -> Dict[str, Any]:
    """``AdjustmentOut``. Người xem không phải Admin vẫn thấy điều chỉnh đang có, chỉ không thấy nút."""
    blocked = gate.blocked_text or (None if gate.can_adjust else ADJUST_ADMIN_ONLY)
    choices = [] if gate.rule_outdated else texts.add_choices(row, answers)
    needed = {q for c in choices for q in answers_needed_if_added(row, answers, c.choice_id)}
    add_blocked = blocked or texts.add_blocked_text(row, answers)
    return {
        "current": current,
        "add_choices": [
            {
                "choice_id": c.choice_id,
                "major": major_out(majors[c.offering_academic_info_id]),
                "review_total": format_score(c.review_total),
                "floor_score": format_score(c.floor_score),
            }
            for c in choices
        ],
        "can_add": add_blocked is None,
        "add_blocked_text": add_blocked,
        "add_warnings": [] if gate.rule_outdated else texts.add_warnings(row, answers),
        "answers_needed": [q for q in SELECTION_QUESTIONS if q in needed],
        "can_remove": blocked is None,
        "remove_blocked_text": blocked,
        "can_clear": blocked is None and current is not None,
    }


def choice_major_ids(row: OutcomeRow) -> Tuple[int, ...]:
    """Học vụ cần tên khi dựng ``decision`` của em."""
    return tuple(sorted({c.offering_academic_info_id for c in row.choices if c.offering_academic_info_id is not None}))


def member_decision(
    row: OutcomeRow,
    chain: SelectionChain,
    *,
    run_id: int,
    results_current: bool,
    answer_views: Mapping[str, Mapping[str, Any]],
    majors: Mapping[int, MajorRef],
    gate: DecisionGate,
) -> Dict[str, Any]:
    """``MemberDecisionOut`` của một em ĐÃ có dòng ở lượt kiểm mới nhất. ``answer_views``: {câu hỏi: bản xem của câu trả lời đang có}."""
    result = profile_outcome(row, chain.answers) if not gate.rule_outdated else None
    shown = result if results_current else None
    return {
        "rule_outdated": gate.rule_outdated,
        "based_on_run_id": int(run_id),
        "row_hash": row.row_hash,
        "last_selection_id": chain.last_selection_id,
        "seat_ties": [
            {"limit": limit, "seats": row.seat_ties[limit].seats, "tied": row.seat_ties[limit].tied}
            for limit in SEAT_LIMIT_CODES
            if limit in row.seat_ties
        ],
        "outcome": shown.outcome if shown is not None else None,
        "decision_source": shown.decision_source if shown is not None else None,
        "final_choice_id": shown.final_choice.choice_id if shown is not None and shown.final_choice is not None else None,
        "questions": (
            _answered_questions(answer_views)
            if result is None
            else _questions(
                row,
                chain.answers,
                excluded=result.outcome == REVIEW_OUTCOME_EXCLUDED,
                answer_views=answer_views,
                gate=gate,
            )
        ),
        "adjustment": adjustment_out(
            row, chain.answers, current=answer_views.get(SELECTION_QUESTION_ADMIN), majors=majors, gate=gate
        ),
        "can_answer": gate.can_answer,
        "can_adjust": gate.can_adjust,
    }
