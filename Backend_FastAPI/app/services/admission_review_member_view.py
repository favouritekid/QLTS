# app/services/admission_review_member_view.py
"""S1 "lần xét theo danh sách" — MỘT nơi tính kết quả từng em, số đếm, bộ lọc và dòng xuất cho bảng kiểm (M1), khung chi tiết (M2)
và tệp XLSX (M3). Ba màn hỏi cùng một câu ⇒ cùng một hàm: số trên ô đếm, số dòng khi bấm lọc và số em trong tệp luôn khớp nhau.

Module THUẦN: nhận hàng đã đọc (danh sách em, dòng kết quả của lượt xong mới nhất, tên loại giấy), không CSDL, không log, không
FastAPI. Câu chữ lấy từ ``admission_review_reason_catalog``.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.models.admission_review import (
    REVIEW_SESSION_CANCELLED,
    REVIEW_SESSION_DRAFT,
    REVIEW_SESSION_LOCKED,
    REVIEW_TAB_AUTO,
    REVIEW_TAB_INELIGIBLE,
    REVIEW_TAB_NEEDS_DECISION,
    REVIEW_TAB_NOT_PASSED,
)
from app.services import admission_review_reason_catalog as catalog
from app.services.admission_document_policy import APPLICANT_DOC_MUTATION_STATES, REVIEWER_DOC_MUTATION_BLOCKED_STATES
from app.services.admission_review_decision_view import outcome_fields
from app.services.admission_review_outcome import ProfileOutcome
from app.services.admission_review_rules import (
    ALL_CHOICES_FAILED,
    CHOICE_BELOW_FLOOR,
    CHOICE_FAILED_GATE,
    CHOICE_QUOTA_CLOSED,
    MANDATORY_DOCUMENT_MISSING,
    MANDATORY_DOCUMENT_NOT_VERIFIED,
    FLAG_SELECTED_IN_OTHER_DRAFT_SESSION,
    PROFILE_WITHDRAWN,
    QUOTA_CLOSED,
    WITHDRAWAL_PENDING_STATUS,
)
from app.services.admission_state_machine import is_final_state
from app.services.council_document_render_service import strip_accents

#: Mã giấy ⇒ khoá của ``document_gaps`` chứa danh sách mã loại giấy.
_DOCUMENT_GAP_KEYS: Mapping[str, str] = {
    MANDATORY_DOCUMENT_MISSING: "missing",
    MANDATORY_DOCUMENT_NOT_VERIFIED: "not_verified",
}
_RESULT_BY_TAB: Mapping[str, str] = {
    REVIEW_TAB_INELIGIBLE: catalog.RESULT_INCOMPLETE,
    REVIEW_TAB_NEEDS_DECISION: catalog.RESULT_NEEDS_DECISION,
    REVIEW_TAB_NOT_PASSED: catalog.RESULT_NOT_PASSED,
}
#: "Không đạt": câu khi MỌI nguyện vọng trượt cùng một kiểu; pha trộn ⇒ câu chung của bảng tra.
_ALL_FAILED_TEXT: Mapping[str, str] = {
    CHOICE_BELOW_FLOOR: "Mọi nguyện vọng dưới điểm sàn",
    CHOICE_QUOTA_CLOSED: "Mọi ngành đăng ký đã đóng tuyển",
    CHOICE_FAILED_GATE: "Không nguyện vọng nào qua điều kiện xét",
}
_CHOICE_STATUS_TEXT: Mapping[str, str] = {
    CHOICE_BELOW_FLOOR: "dưới điểm sàn",
    CHOICE_QUOTA_CLOSED: "ngành đã đóng tuyển",
    CHOICE_FAILED_GATE: "không qua điều kiện xét",
}
DETAIL_SEPARATOR = "; "
#: Lần xét không còn nháp ⇒ mọi mục dùng chung MỘT bước tiếp theo, tuỳ trạng thái. Trạng thái mới phải có câu riêng ở đây (ca khoá).
_NEXT_STEP_BY_CLOSED_STATUS: Mapping[str, str] = {
    REVIEW_SESSION_LOCKED: catalog.SESSION_LOCKED_NEXT_STEP,
    REVIEW_SESSION_CANCELLED: catalog.SESSION_CLOSED_NEXT_STEP,
}


def closed_next_step(session_status: str) -> Optional[str]:
    """Câu "lần xét không còn sửa được" theo trạng thái; ``None`` = còn nháp."""
    return None if session_status == REVIEW_SESSION_DRAFT else _NEXT_STEP_BY_CLOSED_STATUS[session_status]


class UnknownReviewTab(ValueError):
    """Dòng kết quả mang tab ngoài danh mục — dữ liệu hỏng ⇒ dừng, không đoán kết quả."""


@dataclass(frozen=True)
class MemberView:
    """Một em trên bảng kiểm. ``item`` = ``MemberItemOut``; ``unknown_codes`` = mã chưa có trong bảng tra (nơi gọi ghi log)."""

    item: Dict[str, Any]
    unknown_codes: Tuple[str, ...]


# ═══════════════════════════════════════════ kết quả từng em ═══════════════════════════════════════════
def profile_code(academic_year: int, profile_id: int) -> str:
    """Mã hồ sơ hiển thị (cùng dạng màn hồ sơ): ``HS-<năm>-<id đệm 5 số>``."""
    return "HS-%d-%05d" % (int(academic_year), int(profile_id))


def warning_entries(row: Any, *, in_other_draft: bool) -> List[catalog.ReasonEntry]:
    """Cờ của dòng được TÍNH là cảnh báo, đúng thứ tự bảng. Riêng "đang được xếp ở một lần xét nháp khác" nói về lần xét KHÁC, đổi được mà
    lần xét này không hề đổi ⇒ theo ``in_other_draft`` (tính lúc xem), không theo cờ đã ghi lúc chạy (bổ sung 5 §1)."""
    flags = set(row.flags or ()) - {FLAG_SELECTED_IN_OTHER_DRAFT_SESSION}
    if in_other_draft:
        flags.add(FLAG_SELECTED_IN_OTHER_DRAFT_SESSION)
    return [e for e in catalog.WARNINGS if e.code in flags]


def result_of(row: Optional[Any], *, in_other_draft: bool) -> str:
    """Kết quả của em, theo đúng thứ tự: chưa có dòng → đã rút → tab. Tab lạ ⇒ :class:`UnknownReviewTab`."""
    if row is None:
        return catalog.RESULT_NOT_CHECKED
    if PROFILE_WITHDRAWN in (row.reason_codes or ()):
        return catalog.RESULT_WITHDRAWN
    if row.tab == REVIEW_TAB_AUTO:
        warned = warning_entries(row, in_other_draft=in_other_draft)
        return catalog.RESULT_PASSED_WITH_WARNING if warned else catalog.RESULT_PASSED
    if row.tab not in _RESULT_BY_TAB:
        raise UnknownReviewTab("Tab kết quả lạ: %r" % (row.tab,))
    return _RESULT_BY_TAB[row.tab]


def _issue(entry: catalog.ReasonEntry, *, text: Optional[str] = None, detail: Optional[str] = None) -> Dict[str, Any]:
    return {
        "code": entry.code,
        "text": text or entry.text,
        "detail": detail,
        "owner_group": entry.owner_group,
        "owner_group_label": catalog.OWNER_GROUP_LABELS[entry.owner_group],
        "next_step": entry.next_step,
    }


def _actionable(entry: catalog.ReasonEntry, profile_status: str) -> catalog.ReasonEntry:
    """Mục về giấy mà trạng thái hồ sơ KHÔNG cho làm (nộp / tải, hoặc duyệt) ⇒ đổi nhóm xử lý và bước tiếp theo sang việc phải làm trước
    (gỡ trạng thái ấy); trạng thái cuối thì không gỡ được ⇒ trường quyết. Trạng thái = lúc chạy kiểm (``profile_status`` của dòng), cùng
    thời điểm với mọi mục khác. "Có nhận giấy không", "có duyệt được không", "có phải trạng thái cuối không" đều hỏi ĐÚNG nguồn mà nút giấy
    và bảng chuyển trạng thái dùng."""
    if entry.code in catalog.PAPER_SUBMISSION_CODES:
        blocked = profile_status not in APPLICANT_DOC_MUTATION_STATES
    elif entry.code in catalog.PAPER_REVIEW_CODES:
        blocked = profile_status in REVIEWER_DOC_MUTATION_BLOCKED_STATES
    else:
        blocked = False
    if not blocked:
        return entry
    if is_final_state(profile_status):
        owner_group, next_step = catalog.PAPER_BLOCKED_BY_FINAL_STATE
    elif profile_status == WITHDRAWAL_PENDING_STATUS:
        owner_group, next_step = catalog.PAPER_BLOCKED_BY_WITHDRAWAL
    else:
        owner_group, next_step = catalog.PAPER_BLOCKED_BY_STATUS
    return dataclasses.replace(entry, owner_group=owner_group, next_step=next_step)


def document_codes(rows: Iterable[Any]) -> List[str]:
    """Mã loại giấy cần tên của mọi dòng (nơi gọi đọc tên MỘT câu)."""
    out = set()
    for row in rows:
        gaps = row.document_gaps or {}
        for key in _DOCUMENT_GAP_KEYS.values():
            out.update(gaps.get(key) or ())
    return sorted(out)


def _document_detail(row: Any, code: str, document_names: Mapping[str, str]) -> Optional[str]:
    codes = (row.document_gaps or {}).get(_DOCUMENT_GAP_KEYS[code]) or ()
    return DETAIL_SEPARATOR.join(document_names.get(c, c) for c in codes) or None


def _choice_detail(choice: Mapping[str, Any]) -> str:
    """``NV<thứ tự>: <vì sao>``; trượt điều kiện xét thì kèm câu của từng mã."""
    status = choice["status"]
    text = _CHOICE_STATUS_TEXT.get(status, "lý do khác (mã: %s)" % status)
    codes = sorted(choice.get("reason_codes") or (), key=catalog.reason_order)
    if status == CHOICE_FAILED_GATE and codes:
        text += " (%s)" % ", ".join(catalog.reason_entry(c).text for c in codes)
    return "NV%d: %s" % (int(choice["display_order"]), text)


def _missing_data_codes(choices: Sequence[Mapping[str, Any]]) -> List[str]:
    """Mọi nguyện vọng trượt CHỈ vì thiếu dữ liệu (mọi mã thuộc việc của cán bộ hồ sơ) ⇒ các mã ấy, để cán bộ thấy việc của mình.
    Có một nguyện vọng trượt vì lý do khác ⇒ rỗng."""
    codes = set()
    for choice in choices:
        own = choice.get("reason_codes") or ()
        if choice["status"] != CHOICE_FAILED_GATE or not own:
            return []
        if any(catalog.reason_entry(c).owner_group != catalog.GROUP_PROFILE_OFFICER for c in own):
            return []
        codes.update(own)
    return sorted(codes, key=catalog.reason_order)


def _not_passed_issues(row: Any) -> List[Dict[str, Any]]:
    """"Không đạt": MỘT mục tổng hợp từ ``per_choice`` + mục riêng cho dữ liệu thiếu. ``quota_closed`` của em đã nằm trong câu này."""
    choices = sorted(row.per_choice or (), key=lambda c: int(c["display_order"]))
    kinds = {c["status"] for c in choices}
    text = _ALL_FAILED_TEXT.get(next(iter(kinds))) if len(kinds) == 1 else None
    detail = DETAIL_SEPARATOR.join(_choice_detail(c) for c in choices) or None
    return [_issue(catalog.reason_entry(ALL_CHOICES_FAILED), text=text, detail=detail)] + [
        _issue(catalog.reason_entry(c)) for c in _missing_data_codes(choices)
    ]


def _issues(row: Any, result: str, document_names: Mapping[str, str]) -> List[Dict[str, Any]]:
    if result == catalog.RESULT_WITHDRAWN:  # em đã rút: không giục giấy tờ hay học phí
        return [_issue(catalog.reason_entry(PROFILE_WITHDRAWN))]
    if result not in catalog.ACTION_NEEDED_RESULTS:
        return []
    codes = set(row.reason_codes or ())
    out: List[Dict[str, Any]] = []
    if result == catalog.RESULT_NOT_PASSED:
        out.extend(_not_passed_issues(row))
        codes -= {ALL_CHOICES_FAILED, QUOTA_CLOSED}
    for code in sorted(codes, key=catalog.reason_order):
        detail = _document_detail(row, code, document_names) if code in _DOCUMENT_GAP_KEYS else None
        out.append(_issue(_actionable(catalog.reason_entry(code), row.profile_status), detail=detail))
    return out


def _unknown_codes(row: Any) -> Tuple[str, ...]:
    codes = set(row.reason_codes or ())
    for choice in row.per_choice or ():
        codes.update(choice.get("reason_codes") or ())
    return tuple(sorted(c for c in codes if not catalog.is_known_reason(c)))


def member_view(
    member: Any,
    row: Optional[Any],
    *,
    document_names: Mapping[str, str],
    can_remove: bool,
    in_other_draft: bool,
    session_status: str,
    outcome: Optional[ProfileOutcome],
) -> MemberView:
    """``MemberItemOut`` của một em. ``member`` = hàng của ``admission_review_member_repository.list_members``; ``row`` = dòng của lượt
    xong mới nhất, ``None`` khi em chưa được kiểm. ``in_other_draft`` — xem :func:`warning_entries`. ``session_status`` = trạng thái lần xét;
    không còn nháp thì mọi mục giữ lý do nhưng bước tiếp theo là câu chung của trạng thái ấy (:data:`_NEXT_STEP_BY_CLOSED_STATUS`): không
    bước nào của bảng tra (bỏ em, nhập điểm sàn, kiểm lại…) làm được ở lần xét này. ``outcome`` = kết quả cuối của em; ``None`` khi em chưa
    được kiểm hoặc lượt kiểm đã cũ."""
    result = result_of(row, in_other_draft=in_other_draft)
    issues = _issues(row, result, document_names) if row is not None else []
    warnings = (
        [_issue(_actionable(e, row.profile_status)) for e in warning_entries(row, in_other_draft=in_other_draft)]
        if row is not None
        else []
    )
    next_step = closed_next_step(session_status)
    if next_step is not None:
        issues, warnings = ([{**entry, "next_step": next_step} for entry in group] for group in (issues, warnings))
    return MemberView(
        item={
            "member_id": int(member.member_id),
            "profile_id": int(member.profile_id),
            "profile_code": profile_code(member.academic_year, member.profile_id),
            "full_name": member.full_name or "",
            "added_at": member.added_at,
            "added_by_full_name": member.added_by_full_name,
            "result": result,
            "result_label": catalog.RESULT_LABELS[result],
            "issues": issues,
            "warnings": warnings,
            "can_remove": bool(can_remove),
            **outcome_fields(outcome),
        },
        unknown_codes=_unknown_codes(row) if row is not None else (),
    )


# ═══════════════════════════════════════════ đếm + lọc ═══════════════════════════════════════════
#: Cột "Loại mục" của tệp xuất.
ENTRY_ISSUE = "Còn thiếu"
ENTRY_WARNING = "Cảnh báo"


def _entries(item: Mapping[str, Any]) -> List[Tuple[str, Mapping[str, Any]]]:
    """Mọi mục của em theo thứ tự hiện: còn thiếu rồi cảnh báo."""
    return [(ENTRY_ISSUE, i) for i in item["issues"]] + [(ENTRY_WARNING, w) for w in item["warnings"]]


def matches_result(item: Mapping[str, Any], result: Optional[str]) -> bool:
    if result is None:
        return True
    if result == catalog.RESULT_ACTION_NEEDED:
        return item["result"] in catalog.ACTION_NEEDED_RESULTS
    return item["result"] == result


def matches_owner_group(item: Mapping[str, Any], owner_group: Optional[str]) -> bool:
    return owner_group is None or any(e["owner_group"] == owner_group for _, e in _entries(item))


def fold_search_text(value: str) -> str:
    """Chữ để tìm: bỏ dấu, không phân biệt hoa thường, ``đ`` = ``d``, gộp khoảng trắng."""
    return " ".join(strip_accents(value).casefold().split())


def matches_query(item: Mapping[str, Any], q: Optional[str]) -> bool:
    needle = fold_search_text(q or "")
    return not needle or needle in fold_search_text(item["full_name"]) or needle in fold_search_text(item["profile_code"])


def filter_items(
    items: Iterable[Mapping[str, Any]], *, result: Optional[str], owner_group: Optional[str], q: Optional[str] = None
) -> List[Mapping[str, Any]]:
    """Ba bộ lọc kết hợp VÀ; giữ thứ tự danh sách. ``q`` chỉ route tìm dùng — tệp tải về không lọc theo nó."""
    return [i for i in items if matches_result(i, result) and matches_owner_group(i, owner_group) and matches_query(i, q)]


def result_counts(items: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    """Số em theo từng kết quả + nhóm gộp "cần xử lý" — đếm bằng ĐÚNG vị từ của bộ lọc."""
    return {r: sum(matches_result(i, r) for i in items) for r in (*catalog.RESULT_LABELS, catalog.RESULT_ACTION_NEEDED)}


def owner_group_counts(items: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Đủ sáu nhóm, đúng thứ tự; số EM có ít nhất một mục của nhóm — đếm bằng ĐÚNG vị từ của bộ lọc."""
    return [
        {"code": code, "label": label, "member_count": sum(matches_owner_group(i, code) for i in items)}
        for code, label in catalog.OWNER_GROUPS
    ]


# ═══════════════════════════════════════════ dòng xuất ═══════════════════════════════════════════
EXPORT_HEADERS: Tuple[str, ...] = (
    "STT",
    "Mã hồ sơ",
    "Họ tên",
    "Kết quả",
    "Loại mục",
    "Còn thiếu gì",
    "Chi tiết",
    "Ai xử lý",
    "Bước tiếp theo",
)


def export_rows(items: Iterable[Mapping[str, Any]], *, owner_group: Optional[str]) -> List[Tuple[Any, ...]]:
    """Dòng của tệp: mỗi mục một dòng (còn thiếu rồi cảnh báo), em không có mục nào ⇒ một dòng với các cột mục để trống. Lọc theo nhóm
    ⇒ CHỈ mục của nhóm ấy. ``STT`` đếm theo EM (các dòng của cùng một em mang cùng số)."""
    out: List[Tuple[Any, ...]] = []
    for stt, item in enumerate(items, 1):
        head = (stt, item["profile_code"], item["full_name"], item["result_label"])
        entries = [(k, e) for k, e in _entries(item) if owner_group is None or e["owner_group"] == owner_group]
        if not entries:
            out.append((*head, None, None, None, None, None))
        for kind, e in entries:
            out.append((*head, kind, e["text"], e["detail"], e["owner_group_label"], e["next_step"]))
    return out
