# app/services/admission_review_answers.py
"""Đọc chuỗi lựa chọn của MỘT em trong một lần xét thành câu trả lời của từng câu hỏi. Hàm thuần: không CSDL, không log.

Mọi lựa chọn của một em (Ban thư ký, Admin điều chỉnh, bỏ lựa chọn) nối thành MỘT chuỗi thẳng ở ``admission_review_selection``. Mỗi loại
thuộc đúng một câu hỏi (``SELECTION_QUESTION_BY_KIND``), và câu trả lời của một câu hỏi là dòng MỚI NHẤT trong chuỗi thuộc câu hỏi ấy;
dòng ấy là ``clear_*`` thì chưa có câu trả lời. Trả lời câu này không đụng câu kia.

**Mốc.** Có lúc phần mềm hiểu khác: dòng mới thay hẳn mọi dòng trước, dù khác câu hỏi. Dòng nào ghi theo cách ấy thì nhận ra được qua bộ
luật của lượt kiểm mà nó dựa vào (:data:`RULE_VERSIONS_BEFORE_QUESTIONS`). Dòng CUỐI CÙNG như vậy là mốc, và mọi câu trả lời từ mốc trở về
trước đều đã cũ, dù bộ luật và mã băm của chính nó còn khớp. Thiếu mốc thì câu trả lời sống dậy: bản mới ghi câu về chỗ, lùi về bản cũ ghi
câu về dân tộc thay hẳn câu ấy, tiến lại rồi kiểm lại thì câu về chỗ lại khớp cả bộ luật lẫn mã băm.

**"Đã cũ" không phải là "chưa có".** Câu trả lời đã cũ vẫn nằm trong :attr:`SelectionChain.answers`, kèm lý do, để nơi gọi bắt người có
trách nhiệm quyết lại. Coi như chưa có thì em từng bị loại lại thành trúng sau một lần kiểm lại mà không ai quyết.

Ba nơi hỏi cùng một câu "lựa chọn này còn dùng được không" đều đi qua đây: kết quả cuối của em (``admission_review_outcome``), danh sách
lựa chọn của lần xét, lịch sử của một em.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from app.models.admission_review import REVIEW_SCOPE_LIST, REVIEW_SCOPE_YEAR
from app.models.admission_review_selection import SELECTION_KINDS_CLEAR, SELECTION_QUESTION_BY_KIND
from app.services.admission_review_rules import rule_outdated as run_rule_outdated

#: Bộ luật của những bản phần mềm coi "dòng mới thay hẳn mọi dòng trước". Hằng RIÊNG, không suy từ "khác bộ luật hiện hành": sau này tăng bộ
#: luật rồi lùi lại, một dòng của bộ luật kia sẽ xoá hiệu lực các câu còn đúng đứng trước nó, dù bản ấy cũng hỏi theo từng câu. KHÔNG thêm
#: bộ luật nào của bản đã hỏi theo từng câu vào đây.
RULE_VERSIONS_BEFORE_QUESTIONS_YEAR: Tuple[str, ...] = ("gd2b-1", "gd2b-2", "gd2b-3")
RULE_VERSIONS_BEFORE_QUESTIONS_LIST: Tuple[str, ...] = ("gd2c-list-1", "gd2c-list-2")
RULE_VERSIONS_BEFORE_QUESTIONS: Mapping[str, Tuple[str, ...]] = {
    REVIEW_SCOPE_YEAR: RULE_VERSIONS_BEFORE_QUESTIONS_YEAR,
    REVIEW_SCOPE_LIST: RULE_VERSIONS_BEFORE_QUESTIONS_LIST,
}

#: Lý do một lựa chọn "đã cũ" — máy chủ nói RÕ nguyên nhân để giao diện hiện câu riêng.
#: ``row_changed``: dòng hiện tại (lượt ``evaluate`` xong mới nhất) không còn hồ sơ này, hoặc mã băm dòng lệch mã băm lựa chọn dựa vào.
#: ``rule_outdated``: lượt mới nhất / lượt dựa vào tính theo bộ luật khác luật hiện hành (:func:`selection_rule_outdated`).
#: ``input_outdated`` (chỉ lần xét theo danh sách): danh sách / điểm sàn / bảng chỉ tiêu / số tối đa hiện tại khác lượt mà lựa chọn dựa vào.
#: ``session_cancelled`` (chỉ lần xét theo danh sách): lần xét đã huỷ — thay cho ``input_outdated``.
#: ``replaced_by_old_rule``: dòng đứng trước mốc (đầu tệp), tức là sau nó có một lần chọn ghi theo cách cũ.
STALE_REASON_ROW_CHANGED = "row_changed"
STALE_REASON_RULE_OUTDATED = "rule_outdated"
STALE_REASON_INPUT_OUTDATED = "input_outdated"
STALE_REASON_SESSION_CANCELLED = "session_cancelled"
STALE_REASON_REPLACED_BY_OLD_RULE = "replaced_by_old_rule"


class SelectionChainError(ValueError):
    """Các dòng đưa vào không phải trọn chuỗi của một em. CSDL đã giữ chuỗi thẳng, nên lỗi này nghĩa là nơi gọi đọc thiếu dòng: bỏ sót dòng
    làm mốc thì câu trả lời đã cũ bị coi là còn mới, nên dừng ngay chứ không đọc tiếp."""


@dataclass(frozen=True)
class SelectionLine:
    """Một dòng ``admission_review_selection`` kèm bộ luật của lượt kiểm mà nó dựa vào."""

    id: int
    kind: str
    choice_id: Optional[int]
    based_on_run_id: int
    based_on_row_hash: str
    based_on_rule_version: Optional[str]
    supersedes_id: Optional[int]


@dataclass(frozen=True)
class ReadSelection:
    """Một dòng sau khi đọc: thuộc câu hỏi nào, đã cũ vì những lý do gì (rỗng = còn dùng được)."""

    line: SelectionLine
    question: str
    stale_reasons: Tuple[str, ...]

    @property
    def id(self) -> int:
        return self.line.id

    @property
    def kind(self) -> str:
        return self.line.kind

    @property
    def choice_id(self) -> Optional[int]:
        return self.line.choice_id

    @property
    def is_stale(self) -> bool:
        return bool(self.stale_reasons)


@dataclass(frozen=True)
class SelectionChain:
    """Trọn chuỗi của một em. ``lines``: mọi dòng, cũ trước. ``answers``: {câu hỏi: câu trả lời đang có}, kể cả câu đã cũ; câu đã bỏ lựa chọn
    hoặc chưa ai trả lời thì vắng khoá. ``last_selection_id``: dòng cuối, mọi loại — giá trị ``supersedes_id`` của lần ghi kế."""

    lines: Tuple[ReadSelection, ...] = ()
    answers: Mapping[str, ReadSelection] = field(default_factory=dict)
    last_selection_id: Optional[int] = None


def selection_rule_outdated(
    latest_run_rule_version: Optional[str], based_on_run_rule_version: Optional[str], scope_kind: str
) -> bool:
    """Lựa chọn CŨ theo luật khi lượt ``evaluate`` xong mới nhất HOẶC lượt mà lựa chọn dựa vào tính theo bộ luật khác bộ luật hiện hành của
    PHẠM VI lần xét (``admission_review_rules.rule_outdated`` — cùng vị từ với cổng ghi và cờ ``rule_outdated`` của lượt). Mã băm dòng khớp
    KHÔNG cứu được: dữ liệu vào giống nhau nhưng kết quả theo luật cũ."""
    return run_rule_outdated(latest_run_rule_version, scope_kind) or run_rule_outdated(based_on_run_rule_version, scope_kind)


def selection_stale_reasons(
    current_row_hash: Optional[str], based_on_row_hash: Optional[str], *, rule_outdated: bool, input_reason: Optional[str]
) -> List[str]:
    """Lý do "đã cũ" của MỘT dòng, chưa kể mốc. Thứ tự cố định: ``row_changed``, ``rule_outdated``, rồi lý do theo đầu vào
    (``input_reason``: ``input_outdated`` hoặc ``session_cancelled``); nhiều lý do ⇒ đủ cả; rỗng = không cũ. Hai tham số sau bắt buộc
    truyền, không mặc định."""
    reasons: List[str] = []
    if current_row_hash is None or current_row_hash != based_on_row_hash:
        reasons.append(STALE_REASON_ROW_CHANGED)
    if rule_outdated:
        reasons.append(STALE_REASON_RULE_OUTDATED)
    if input_reason is not None:
        reasons.append(input_reason)
    return reasons


def _ordered_chain(lines: Iterable[SelectionLine]) -> List[SelectionLine]:
    """Các dòng theo thứ tự ghi, đã kiểm là trọn một chuỗi thẳng: dòng đầu không thay dòng nào, mỗi dòng sau thay đúng dòng ngay trước."""
    ordered = sorted(lines, key=lambda line: line.id)
    previous: Optional[int] = None
    for line in ordered:
        if line.supersedes_id != previous:
            raise SelectionChainError(
                "Lựa chọn %s nối sau %s, chuỗi đưa vào có dòng ngay trước là %s." % (line.id, line.supersedes_id, previous)
            )
        previous = line.id
    return ordered


def read_answers(
    lines: Iterable[SelectionLine],
    *,
    scope_kind: str,
    current_row_hash: Optional[str],
    latest_run_rule_version: Optional[str],
    input_reason_of: Callable[[int], Optional[str]],
) -> SelectionChain:
    """Đọc TRỌN chuỗi của một em (thứ tự đưa vào không quan trọng; thiếu dòng ⇒ :class:`SelectionChainError`).

    ``current_row_hash``: mã băm dòng của em ở lượt kiểm xong mới nhất, ``None`` khi lượt ấy không có em. ``latest_run_rule_version``: bộ
    luật của lượt ấy. ``input_reason_of(based_on_run_id)``: lý do cũ theo số liệu vào của lượt mà lựa chọn DỰA VÀO, không phải của lượt mới
    nhất — kiểm lại không làm lý do ấy mất đi."""
    ordered = _ordered_chain(lines)
    before_questions = RULE_VERSIONS_BEFORE_QUESTIONS[scope_kind]
    marker = max((i for i, line in enumerate(ordered) if line.based_on_rule_version in before_questions), default=-1)
    read: List[ReadSelection] = []
    answers: Dict[str, ReadSelection] = {}
    for i, line in enumerate(ordered):
        reasons = selection_stale_reasons(
            current_row_hash,
            line.based_on_row_hash,
            rule_outdated=selection_rule_outdated(latest_run_rule_version, line.based_on_rule_version, scope_kind),
            input_reason=input_reason_of(line.based_on_run_id),
        )
        if i < marker:
            reasons.append(STALE_REASON_REPLACED_BY_OLD_RULE)
        item = ReadSelection(line, SELECTION_QUESTION_BY_KIND[line.kind], tuple(reasons))
        read.append(item)
        if line.kind in SELECTION_KINDS_CLEAR:
            answers.pop(item.question, None)
        else:
            answers[item.question] = item
    return SelectionChain(tuple(read), answers, ordered[-1].id if ordered else None)
