# app/services/admission_review_outcome_text.py
"""Câu chữ của phần chốt lần xét: câu hỏi cho Ban thư ký, nhãn nút, vì sao một nút tắt, và câu của từng điều còn vướng. Hàm thuần: không
CSDL, không log.

Màn hình và cổng ghi dùng CÙNG câu: nút tắt vì lý do gì thì gọi thẳng máy chủ cũng nhận đúng câu ấy. Luật không ở đây; mọi câu chọn theo
kết quả của ``admission_review_outcome`` và ``admission_review_session_outcome``. Câu chỉ nêu số em, tên ngành, tên nhóm, tên đường xét:
không họ tên, không số CCCD.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.models.admission_review import DECISION_SOURCE_ADMIN, REVIEW_OUTCOME_EXCLUDED
from app.models.admission_review_selection import (
    SELECTION_ADMIN_ADD,
    SELECTION_ADMIT_OVER_MAJOR_QUOTA,
    SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS,
    SELECTION_CONSIDER_NEXT_CHOICE,
    SELECTION_DEFER_SUPPLEMENT,
    SELECTION_EXCLUDE_THIS_SESSION,
    SELECTION_KEEP_DESPITE_INACTIVE,
    SELECTION_KINDS,
    SELECTION_QUESTION_BY_KIND,
    SELECTION_QUESTION_ETHNIC,
    SELECTION_QUESTION_EXCLUDE,
    SELECTION_QUESTION_INACTIVE,
    SELECTION_QUESTION_SEAT,
)
from app.services import admission_review_outcome as outcome
from app.services import quota_occupancy_service as occupancy
from app.services.admission_review_answers import ReadSelection
from app.services.admission_review_majors import MajorRef, major_order, major_text
from app.services.admission_review_outcome import OutcomeRow, Refusal
from app.services.admission_review_reason_catalog import reason_entry, reason_order
from app.services.admission_review_rules import (
    CHOICE_NOT_CONSIDERED,
    CHOICE_NOT_REACHED,
    HINT_ADMIT_OVER_MAJOR_QUOTA,
    SEAT_LIMIT_CODES,
    SEAT_LIMIT_MAJOR_QUOTA,
    SEAT_LIMIT_SESSION_CAP,
    SEAT_REASON_CODES,
    format_score,
)
from app.services.admission_review_session_outcome import MEMBER_WITHOUT_ROW, SessionBlocker

# ═══════════════════════════════════════════ lý do của máy xét ═══════════════════════════════════════════
#: Câu của các mã mà bảng tra lý do không có, vì không dòng kiểm nào mang chúng.
_OWN_CODE_TEXT: Mapping[str, str] = {
    outcome.ROW_UNEXPLAINED: "Kết quả kiểm không nêu lý do",
    outcome.CHOICE_NOT_IN_ROW: "Nguyện vọng này không có trong kết quả kiểm",
    outcome.OTHER_CHOICE_PLACED: "Em đang được xếp ở nguyện vọng khác",
    CHOICE_NOT_CONSIDERED: "Em đang được xếp ở nguyện vọng khác",
    CHOICE_NOT_REACHED: "Máy chưa xét tới nguyện vọng này",
    MEMBER_WITHOUT_ROW: "Em chưa có trong kết quả kiểm",
}


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def reasons_text(codes: Iterable[str]) -> str:
    """Các lý do nối bằng dấu chấm phẩy, đúng thứ tự bảng tra, viết thường chữ đầu để đứng giữa câu."""
    return "; ".join(
        _lower_first(_OWN_CODE_TEXT.get(code) or reason_entry(code).text) for code in sorted(set(codes), key=reason_order)
    )


# ═══════════════════════════════════════════ câu hỏi và nút của Ban thư ký ═══════════════════════════════════════════
QUESTION_TEXT: Mapping[str, str] = {
    SELECTION_QUESTION_SEAT: "Có nhận em này vào chỗ còn lại không?",
    SELECTION_QUESTION_ETHNIC: "Chưa đủ căn cứ để cộng điểm ưu tiên dân tộc. Xét em này thế nào?",
    SELECTION_QUESTION_INACTIVE: "Ngành hoặc loại hình của em đang ngừng. Có giữ em ở nguyện vọng này không?",
    SELECTION_QUESTION_EXCLUDE: "Có loại em này khỏi lần xét không?",
}
#: Câu về chỗ khi máy KHÔNG hỏi chuyện chỗ, mà chỉ còn lại lựa chọn xét nguyện vọng kế.
SEAT_QUESTION_NEXT_CHOICE_ONLY = "Có xét em này ở nguyện vọng kế không?"

OPTION_LABELS: Mapping[str, str] = {
    SELECTION_ADMIT_OVER_MAJOR_QUOTA: "Trúng vượt chỉ tiêu ngành",
    SELECTION_CONSIDER_NEXT_CHOICE: "Xét nguyện vọng kế",
    SELECTION_DEFER_SUPPLEMENT: "Chờ bổ sung",
    SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS: "Xét không cộng điểm dân tộc",
    SELECTION_EXCLUDE_THIS_SESSION: "Loại khỏi lần này",
    SELECTION_KEEP_DESPITE_INACTIVE: "Vẫn giữ",
}
#: Em bằng điểm ở chỗ cuối, hoặc vướng số tối đa của lần xét, thì chưa chắc vượt chỉ tiêu ngành.
OPTION_LABEL_ADMIT = "Cho trúng"

BLOCKED_EXCLUDED = "Em đang bị loại khỏi lần này. Bỏ lựa chọn loại trước rồi chọn lại."
BLOCKED_REMOVED_BY_ADMIN = "Admin đã loại em này ra. Admin bỏ điều chỉnh trước rồi chọn lại."
BLOCKED_ADMIN_ADD_IN_FORCE = "Admin đã cho em này vào, nên chưa loại được — Admin bỏ điều chỉnh trước rồi chọn lại."
BLOCKED_SEAT_BY_ADMIN = "Admin đã cho em này vào, nên không cần trả lời câu này."
BLOCKED_GROUP_FULL = "Nhóm ngành đã hết chỗ, không cho trúng thêm được."
BLOCKED_NO_NEXT_CHOICE = "Em không còn nguyện vọng nào sau nguyện vọng đang xét."
BLOCKED_NOT_ASKED = "Lựa chọn này không áp dụng cho em ở kết quả kiểm hiện tại."


def question_text(question: str, *, asked: bool) -> str:
    """``asked``: máy đang hỏi câu ấy."""
    if question == SELECTION_QUESTION_SEAT and not asked:
        return SEAT_QUESTION_NEXT_CHOICE_ONLY
    return QUESTION_TEXT[question]


def option_label(kind: str, row: OutcomeRow) -> str:
    """Nhãn nút. ``admit_over_major_quota`` chỉ mang chữ "vượt chỉ tiêu ngành" khi em vượt đúng chỉ tiêu ngành và không vướng gì khác về chỗ."""
    over_quota, _ = SEAT_LIMIT_CODES[SEAT_LIMIT_MAJOR_QUOTA]
    if kind == SELECTION_ADMIT_OVER_MAJOR_QUOTA and SEAT_REASON_CODES.intersection(row.reason_codes) != {over_quota}:
        return OPTION_LABEL_ADMIT
    return OPTION_LABELS[kind]


def answer_blocked_text(kind: str, row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> Optional[str]:
    """Vì sao Ban thư ký chưa ghi được loại ``kind`` cho em; ``None`` = ghi được. Hỏi đúng vị từ của cổng ghi
    (``admission_review_outcome.answer_refusal``), ở đây chỉ chọn câu."""
    refusal = outcome.answer_refusal(kind, row, answers)
    if refusal is None:
        return None
    if refusal == outcome.REFUSE_ADMIN_ADD_IN_FORCE:
        return BLOCKED_ADMIN_ADD_IN_FORCE if kind == SELECTION_EXCLUDE_THIS_SESSION else BLOCKED_SEAT_BY_ADMIN
    result = outcome.profile_outcome(row, answers)
    if result.outcome == REVIEW_OUTCOME_EXCLUDED:
        return BLOCKED_REMOVED_BY_ADMIN if result.decision_source == DECISION_SOURCE_ADMIN else BLOCKED_EXCLUDED
    asked = {s.question for s in outcome.question_states(row, answers) if s.asked}
    if kind == SELECTION_ADMIT_OVER_MAJOR_QUOTA and SELECTION_QUESTION_BY_KIND[kind] in asked:
        return BLOCKED_GROUP_FULL
    if kind == SELECTION_CONSIDER_NEXT_CHOICE and SELECTION_QUESTION_BY_KIND[kind] in asked:
        return BLOCKED_NO_NEXT_CHOICE
    return BLOCKED_NOT_ASKED


def kinds_of(question: str) -> List[str]:
    """Các loại trả lời một câu hỏi của Ban thư ký, đúng thứ tự hiển thị."""
    return [k for k in SELECTION_KINDS if SELECTION_QUESTION_BY_KIND[k] == question]


# ═══════════════════════════════════════════ Admin điều chỉnh ═══════════════════════════════════════════
ADD_NOT_NEEDED = "Em này không vượt chỗ, không dưới điểm sàn và không bị loại, nên không cần Admin cho vào."
ADD_HARD_LIMIT = "Không cho em này vào được, kể cả Admin: %s."
WARN_ADD_OVERRIDES_EXCLUSION = 'Ban thư ký đã chọn "Loại khỏi lần này".'
WARN_ADD_OVERRIDES_NEXT_CHOICE = 'Ban thư ký đã chọn "Xét nguyện vọng kế".'
WARN_ADD_GROUP_FULL = 'Nhóm ngành đã hết chỗ. Cho vào thì lần xét vượt trần nhóm, chưa khoá được. Cách gỡ ghi ở phần "Còn phải xử lý".'
_SEAT_OVER_TEXT: Mapping[str, str] = {
    SEAT_LIMIT_MAJOR_QUOTA: "Ngành đã hết chỉ tiêu.",
    SEAT_LIMIT_SESSION_CAP: "Vượt số tối đa của lần xét.",
}
_SEAT_TIE_TEXT: Mapping[str, str] = {
    SEAT_LIMIT_MAJOR_QUOTA: "Bằng điểm ở chỗ cuối của chỉ tiêu ngành: nhóm %d em, còn %d chỗ.",
    SEAT_LIMIT_SESSION_CAP: "Bằng điểm ở chỗ cuối của số tối đa: nhóm %d em, còn %d chỗ.",
}


def adjustment_refusal_text(refusal: Refusal) -> str:
    """Câu của một lần không cho Admin điều chỉnh; dùng cho cả nút tắt lẫn thân lỗi."""
    if refusal.code == outcome.REFUSE_ADJUSTMENT_HARD_LIMIT:
        return ADD_HARD_LIMIT % reasons_text(refusal.codes)
    if refusal.code == outcome.REFUSE_ADJUSTMENT_NOT_NEEDED:
        return ADD_NOT_NEEDED
    return BLOCKED_NOT_ASKED


def add_choices(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> List[outcome.RowChoice]:
    """Nguyện vọng mà Admin cho em vào được lúc này, theo thứ tự nguyện vọng."""
    return [
        c for c in row.choices if outcome.adjustment_refusal(SELECTION_ADMIN_ADD, c.choice_id, row, answers) is None
    ]


def add_blocked_text(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> Optional[str]:
    """Vì sao Admin không cho em vào được ở nguyện vọng nào; ``None`` = có ít nhất một nguyện vọng nhận. Máy đã xếp em thì chỉ nói về nguyện
    vọng ấy; chưa xếp thì gộp lý do của mọi nguyện vọng, trừ những nguyện vọng chưa được xét tới: chúng chờ một nguyện vọng đứng trước đang
    thiếu cấu hình, nêu điều thiếu ấy là đủ."""
    if add_choices(row, answers):
        return None
    asked = [row.considered_choice_id] if row.considered_choice_id is not None else [c.choice_id for c in row.choices]
    refusals = [outcome.adjustment_refusal(SELECTION_ADMIN_ADD, choice_id, row, answers) for choice_id in asked or [None]]
    codes = {code for refusal in refusals for code in refusal.codes} - {CHOICE_NOT_REACHED}
    if codes:
        return adjustment_refusal_text(Refusal(outcome.REFUSE_ADJUSTMENT_HARD_LIMIT, tuple(sorted(codes))))
    return adjustment_refusal_text(refusals[0])


def _score_text(value: Optional[Decimal]) -> str:
    """Điểm để đọc trong câu: dấu phẩy thập phân, như mọi chỗ khác trên màn. Khuôn dữ liệu (``format_score``) vẫn là dấu chấm."""
    return str(format_score(value)).replace(".", ",")


def add_warnings(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> List[str]:
    """Mọi điều đang vượt nếu Admin cho em vào, để người bấm thấy trước. Rỗng khi không cho vào được."""
    choices = add_choices(row, answers)
    if not choices:
        return []
    out: List[str] = []
    for limit, (over, tied) in SEAT_LIMIT_CODES.items():
        if over in row.reason_codes:
            out.append(_SEAT_OVER_TEXT[limit])
        elif tied in row.reason_codes:
            out.append(_SEAT_TIE_TEXT[limit] % (row.seat_ties[limit].tied, row.seat_ties[limit].seats))
    if out and HINT_ADMIT_OVER_MAJOR_QUOTA not in row.decision_hints:
        out.append(WARN_ADD_GROUP_FULL)
    if row.considered_choice_id is None:
        out.extend(
            "Dưới điểm sàn ở nguyện vọng %d: được %s điểm, điểm sàn %s."
            % (c.display_order, _score_text(c.review_total), _score_text(c.floor_score))
            for c in choices
        )
    if outcome.waits_next_choice(answers):
        out.append(WARN_ADD_OVERRIDES_NEXT_CHOICE)
    if SELECTION_QUESTION_EXCLUDE in answers:
        out.append(WARN_ADD_OVERRIDES_EXCLUSION)
    return out


# ═══════════════════════════════════════════ điều còn vướng của cả lần xét ═══════════════════════════════════════════
#: Bước đề xuất và khoá chưa có route nhận ⇒ hai nút luôn tắt với một câu.
STEP_NOT_AVAILABLE = "Phần mềm chưa mở bước đề xuất và khoá lần xét."

_ANSWER_TOPIC: Mapping[str, str] = {
    SELECTION_QUESTION_SEAT: "chỗ còn lại",
    SELECTION_QUESTION_ETHNIC: "ưu tiên dân tộc",
    SELECTION_QUESTION_INACTIVE: "ngành hoặc loại hình đang ngừng",
}
_UNCLEAR_CAUSE_TEXT: Mapping[str, str] = {
    occupancy.CAUSE_NOT_COUNTED: "không tìm ra ngành",
    occupancy.CAUSE_KEYS_CONFLICT: "ghi hai ngành hay hai năm khác nhau",
}


def claimed_majors_text(claims: Sequence[Tuple[MajorRef, int]]) -> Optional[str]:
    """Em chưa rõ ngành: những ngành mà hồ sơ, hoặc Quyết định của em, đang ghi, mỗi ngành kèm năm. Không còn ghi ngành nào thì ``None``."""
    if not claims:
        return None
    ordered = sorted(claims, key=lambda c: (major_order(c[0]), c[1]))
    return "Đang ghi ngành %s." % "; ".join("%s, năm %d" % (major_text(ref), year) for ref, year in ordered)


def _count(b: SessionBlocker) -> int:
    return len(b.profile_ids)


def _answer_stale(b: SessionBlocker) -> str:
    if b.question == SELECTION_QUESTION_EXCLUDE:
        return '%d em có lựa chọn "Loại khỏi lần này" đã cũ.' % _count(b)
    return "%d em có câu trả lời về %s đã cũ." % (_count(b), _ANSWER_TOPIC[b.question])


def _over(name: str, b: SessionBlocker, limit_name: str) -> str:
    c = b.counts
    return "%s vượt %s: đã dùng %d, lần này trúng %d, %s là %d." % (
        name, limit_name, c["used"], c["admitted"], limit_name, c["limit"],
    )


def _cap_differs(b: SessionBlocker, major: Optional[str]) -> str:
    c = b.counts
    return "%s: %s, danh sách có %d em, đã bỏ có lý do %d em." % (
        "Ngành " + major if major is not None else "Các ngành khác trên giấy",
        "trên Quyết định %d em" % c["on_paper"] if "on_paper" in c else "chưa nhập số trên Quyết định",
        c["in_list"],
        c["removed_counted"],
    )


_Names = Mapping[str, Optional[str]]
_BLOCKER_TEXT: Mapping[str, Callable[[SessionBlocker, _Names], str]] = {
    outcome.BLOCK_RUN_MISSING: lambda b, n: "Lần xét chưa kiểm hồ sơ.",
    outcome.BLOCK_RUN_OUTDATED: lambda b, n: (
        "Kết quả kiểm đã cũ: danh sách, điểm sàn, số tối đa, bảng chỉ tiêu hoặc luật xét đã đổi sau lần kiểm."
    ),
    outcome.BLOCK_QUOTA_TABLE_NOT_LOCKED: lambda b, n: "Bảng chỉ tiêu năm chưa khoá.",
    outcome.BLOCK_PROFILE_INELIGIBLE: lambda b, n: "%d em chưa đạt điều kiện: %s." % (_count(b), reasons_text(b.reason_codes)),
    outcome.BLOCK_ANSWER_MISSING: lambda b, n: "%d em chưa có câu trả lời về %s." % (_count(b), _ANSWER_TOPIC[b.question]),
    outcome.BLOCK_ANSWER_STALE: lambda b, n: _answer_stale(b),
    outcome.BLOCK_WAITING_SUPPLEMENT: lambda b, n: "%d em đang chờ bổ sung giấy ưu tiên dân tộc." % _count(b),
    outcome.BLOCK_NEXT_CHOICE_UNAVAILABLE: lambda b, n: '%d em đang được chọn "Xét nguyện vọng kế".' % _count(b),
    outcome.BLOCK_TUITION_MAJOR_MISMATCH: lambda b, n: "%d em có khoản học phí ghi khác ngành đang xét." % _count(b),
    outcome.BLOCK_SESSION_CAP_MISSING: lambda b, n: "Chưa nhập số em theo Quyết định của ngành %s." % n["major"],
    outcome.BLOCK_SESSION_CAP_TOTAL_MISMATCH: lambda b, n: (
        "Các số trên Quyết định cộng lại là %d em, mà danh sách có %d em và đã bỏ có lý do %d em."
        % (b.counts["paper_total"], b.counts["member_count"], b.counts["removed_counted"])
    ),
    outcome.BLOCK_GROUP_CEILING_EXCEEDED: lambda b, n: _over("Nhóm %s" % n["group"], b, "trần"),
    outcome.BLOCK_OCCUPANTS_MAJOR_UNCLEAR: lambda b, n: (
        "%d em đang chiếm chỗ mà %s." % (_count(b), _UNCLEAR_CAUSE_TEXT[b.cause])
    ),
    outcome.BLOCK_NOBODY_ADMITTED: lambda b, n: "Chưa em nào trúng.",
    outcome.BLOCK_BELOW_FLOOR: lambda b, n: "%d em dưới điểm sàn, chưa có ai quyết." % _count(b),
    outcome.BLOCK_ADJUSTMENT_STALE: lambda b, n: "%d em có điều chỉnh của Admin đã cũ." % _count(b),
    outcome.BLOCK_ADJUSTMENT_HARD_LIMIT: lambda b, n: (
        "%d em được Admin cho vào nhưng nay không vào được: %s." % (_count(b), reasons_text(b.reason_codes))
    ),
    outcome.WARN_MAJOR_OVER_QUOTA: lambda b, n: _over("Ngành %s" % n["major"], b, "chỉ tiêu"),
    outcome.WARN_MAJOR_OVER_SESSION_CAP: lambda b, n: (
        "Ngành %s có %d em trúng, nhiều hơn số tối đa là %d." % (n["major"], b.counts["admitted"], b.counts["limit"])
    ),
    outcome.WARN_PATH_OVER_QUOTA: lambda b, n: _over("Đường xét %s" % n["path"], b, "chỉ tiêu"),
    outcome.WARN_SESSION_CAP_DIFFERS: lambda b, n: _cap_differs(b, n["major"]),
    outcome.WARN_TIE_SEATS_LEFT: lambda b, n: (
        "Nhóm bằng điểm của ngành %s còn trống %d chỗ." % (n["major"], b.counts["seats_left"])
    ),
    outcome.WARN_BELOW_FLOOR_ANSWERS_OPEN: lambda b, n: "%d em dưới điểm sàn còn câu Ban thư ký chưa trả lời." % _count(b),
}


def blocker_text(
    blocker: SessionBlocker,
    *,
    majors: Mapping[int, MajorRef],
    group_names: Mapping[int, str],
    path_names: Mapping[int, str],
) -> str:
    """Câu của một điều vướng, đã điền số và tên. Ba bảng tên phải có khoá cho mọi ô mà điều vướng nêu."""
    ai, group, path = blocker.offering_academic_info_id, blocker.group_id, blocker.admission_path_id
    names: Dict[str, Optional[str]] = {
        "major": major_text(majors[ai]) if ai is not None else None,
        "group": group_names[group] if group is not None else None,
        "path": path_names[path] if path is not None else None,
    }
    return _BLOCKER_TEXT[blocker.code](blocker, names)
