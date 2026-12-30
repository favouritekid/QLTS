# app/services/admission_review_outcome.py
"""Kết quả cuối của từng em trong một lần xét: trúng, loại, hay chưa có kết quả và còn vướng gì. Hàm thuần: không CSDL, không log.

Màn hình, cổng ghi lựa chọn và các bước chốt lần xét gọi CÙNG mô-đun này. Đầu vào là dòng kiểm của em (:class:`OutcomeRow`) và câu trả
lời đang có của từng câu hỏi (``admission_review_answers.read_answers``). Dòng kiểm phải của một lượt theo bộ luật HIỆN HÀNH: lượt cũ
thiếu khoá trong ``per_choice``, nơi gọi chỉ báo "phải kiểm lại", không hỏi từng em.

Ba bước (:func:`profile_outcome`):

1. **Loại.** "Admin loại ra" còn dùng được ⇒ loại. "Loại khỏi lần này" của Ban thư ký còn dùng được mà Admin không điều chỉnh ⇒ loại.
   "Admin cho vào" thắng "Loại" của Ban thư ký, bất kể ai bấm trước.
2. **Nguyện vọng cuối** = nguyện vọng máy xếp; không có thì nguyện vọng của "Admin cho vào". Không có cả hai ⇒ chưa có kết quả.
3. **Hỏi từng câu** trên nguyện vọng cuối; mọi câu đều có trả lời thì em mới trúng.

=========================================== ============ ==============================================
Điều thấy ở nguyện vọng cuối                Câu hỏi      Gỡ được bằng
=========================================== ============ ==============================================
mã về chỗ của dòng (``SEAT_REASON_CODES``)  ``seat``     ``admit_over_major_quota``, hoặc ``admin_add``
dưới điểm sàn                               ``admin``    chỉ ``admin_add``
ưu tiên dân tộc ``undetermined``            ``ethnic``   ``admit_without_ethnic_bonus``
ngành / loại hình đang ngừng                ``inactive`` ``keep_despite_inactive``
giới hạn cứng (:func:`hard_limit_codes`)    không có     không gì gỡ được
=========================================== ============ ==============================================

Ba luật dễ làm sai:

* ``admin_add`` KHÔNG trả lời thay câu dân tộc và câu ngành ngừng. Hai câu ấy đọc ở cột ``ethnic_priority_state`` và ở phần tử
  ``per_choice`` của chính nguyện vọng, không đọc ``flags`` hay mã lý do: với em dưới sàn hai nơi ấy không ghi.
* Câu trả lời ĐÃ CŨ thì vướng, không bị bỏ qua im lặng. "Loại" và điều chỉnh của Admin là quyết định chứ không phải trả lời câu máy hỏi, nên
  hễ đã cũ là vướng, kể cả khi máy thấy em đạt. "Admin loại ra" đã cũ thì chỉ vướng đúng điều ấy tới khi Admin quyết lại.
* Mã lý do lạ ở dòng ⇒ vướng. Máy xét thêm mã mà quên thêm ở đây thì em ấy không lặng lẽ thành trúng.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.models.admission_review import (
    DECISION_SOURCE_ADMIN,
    DECISION_SOURCE_MACHINE,
    DECISION_SOURCE_SECRETARY,
    ETHNIC_UNDETERMINED,
    REVIEW_OUTCOME_ADMITTED,
    REVIEW_OUTCOME_EXCLUDED,
)
from app.models.admission_review_selection import (
    SELECTION_ADMIN_ADD,
    SELECTION_ADMIN_REMOVE,
    SELECTION_ADMIT_OVER_MAJOR_QUOTA,
    SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS,
    SELECTION_CONSIDER_NEXT_CHOICE,
    SELECTION_DEFER_SUPPLEMENT,
    SELECTION_EXCLUDE_THIS_SESSION,
    SELECTION_KEEP_DESPITE_INACTIVE,
    SELECTION_KINDS,
    SELECTION_QUESTION_ADMIN,
    SELECTION_QUESTION_BY_KIND,
    SELECTION_QUESTION_ETHNIC,
    SELECTION_QUESTION_EXCLUDE,
    SELECTION_QUESTION_INACTIVE,
    SELECTION_QUESTION_SEAT,
    SELECTION_QUESTIONS,
)
from app.services.admission_review_answers import ReadSelection
from app.services.admission_review_reason_catalog import (
    GROUP_ADMIN,
    GROUP_PROFILE_OFFICER,
    GROUP_SECRETARY,
)
from app.services.admission_review_rules import (
    ALL_CHOICES_FAILED,
    CHOICE_BELOW_FLOOR,
    CHOICE_PASSED_FLOOR,
    ETHNIC_PRIORITY_UNDETERMINED,
    HINT_ADMIT_OVER_MAJOR_QUOTA,
    HINT_CONSIDER_NEXT_CHOICE,
    QUOTA_CLOSED,
    SEAT_REASON_CODES,
    TUITION_MAJOR_MISMATCH,
    SeatTie,
)

# ═══════════════════════════════════════════ danh mục điều vướng ═══════════════════════════════════════════
BLOCK_RUN_MISSING = "run_missing"
BLOCK_RUN_OUTDATED = "run_outdated"
BLOCK_QUOTA_TABLE_NOT_LOCKED = "quota_table_not_locked"
BLOCK_PROFILE_INELIGIBLE = "profile_ineligible"
BLOCK_ANSWER_MISSING = "answer_missing"
BLOCK_ANSWER_STALE = "answer_stale"
BLOCK_WAITING_SUPPLEMENT = "waiting_supplement"
BLOCK_NEXT_CHOICE_UNAVAILABLE = "next_choice_unavailable"
BLOCK_TUITION_MAJOR_MISMATCH = TUITION_MAJOR_MISMATCH
BLOCK_SESSION_CAP_MISSING = "session_cap_missing"
BLOCK_SESSION_CAP_TOTAL_MISMATCH = "session_cap_total_mismatch"
BLOCK_GROUP_CEILING_EXCEEDED = "group_ceiling_exceeded"
BLOCK_OCCUPANTS_MAJOR_UNCLEAR = "occupants_major_unclear"
BLOCK_NOBODY_ADMITTED = "nobody_admitted"
BLOCK_BELOW_FLOOR = "below_floor"
BLOCK_ADJUSTMENT_STALE = "adjustment_stale"
BLOCK_ADJUSTMENT_HARD_LIMIT = "adjustment_hard_limit"
WARN_MAJOR_OVER_QUOTA = "major_over_quota"
WARN_MAJOR_OVER_SESSION_CAP = "major_over_session_cap"
WARN_PATH_OVER_QUOTA = "path_over_quota"
WARN_SESSION_CAP_DIFFERS = "session_cap_differs"
WARN_TIE_SEATS_LEFT = "tie_seats_left"
WARN_BELOW_FLOOR_ANSWERS_OPEN = "below_floor_answers_open"


@dataclass(frozen=True)
class BlockerEntry:
    """Một điều vướng của lần xét: ai gỡ, có chặn bước đề xuất / bước khoá không, gỡ bằng cách nào. ``owner_group`` là ``None`` ở đúng
    ``profile_ineligible``: người gỡ theo từng mã của dòng (``admission_review_reason_catalog``)."""

    code: str
    owner_group: Optional[str]
    blocks_proposal: bool
    blocks_lock: bool
    next_step: str


#: Trigger bảng chỉ tiêu không cho mở khoá bảng khi năm ấy còn lần xét đang khoá.
_RAISE_CEILING = (
    "Admin nâng trần ở Bảng chỉ tiêu năm. Bảng đang khoá thì mở khoá hết các lần xét đang khoá của năm, rồi mở khoá bảng."
)
#: Hai lối ra của nhóm vượt trần mà người gỡ là Admin chứ không phải Ban thư ký. Một: nhóm đã vượt từ trước lần xét này.
NEXT_STEP_GROUP_ALREADY_OVER = "Nhóm đã vượt trần từ trước lần này, bớt hết em cũng chưa đủ. " + _RAISE_CEILING
#: Hai: riêng số em Admin cho vào đã vượt chỗ còn lại, mà Ban thư ký không loại được em Admin cho vào (:func:`answer_refusal`).
NEXT_STEP_GROUP_OVER_BY_ADMIN = (
    "Số em Admin cho vào nhiều hơn số chỗ còn lại của nhóm, Ban thư ký không loại được các em ấy. Admin bỏ điều chỉnh hoặc loại bớt em. "
    "Không bớt được thì " + _RAISE_CEILING
)

#: Danh sách chưa có em nào thì nút chạy kiểm đang khoá.
NEXT_STEP_EMPTY_LIST = "Thêm em vào danh sách rồi kiểm hồ sơ."

#: MỘT bảng cho mọi điều vướng, đúng thứ tự hiển thị. Không mã nào chặn mà thiếu lối ra. ``nobody_admitted`` thôi chặn bước đề xuất khi còn
#: em dưới sàn (:func:`app.services.admission_review_session_outcome.session_outcome`). Câu chỉ gọi tên nút đang có trên màn, và nêu ai bấm khi
#: người đứng tên mục ấy không có nút. ``run_missing`` không gọi tên nút: lượt đầu bị hỏng thì nút đã đổi chữ thành "Kiểm lại".
BLOCKERS: Tuple[BlockerEntry, ...] = (
    BlockerEntry(BLOCK_RUN_MISSING, GROUP_ADMIN, True, True, "Chạy kiểm hồ sơ."),
    BlockerEntry(BLOCK_RUN_OUTDATED, GROUP_ADMIN, True, True, 'Bấm "Kiểm lại".'),
    BlockerEntry(BLOCK_QUOTA_TABLE_NOT_LOCKED, GROUP_ADMIN, True, True, "Khoá Bảng chỉ tiêu năm."),
    BlockerEntry(
        BLOCK_PROFILE_INELIGIBLE, None, True, True,
        'Xử lý hồ sơ theo từng lý do rồi Admin kiểm lại, hoặc Ban thư ký chọn "Loại khỏi lần này".',
    ),
    BlockerEntry(
        BLOCK_ANSWER_MISSING, GROUP_SECRETARY, True, True, 'Trả lời câu còn thiếu, hoặc chọn "Loại khỏi lần này".',
    ),
    BlockerEntry(BLOCK_ANSWER_STALE, GROUP_SECRETARY, True, True, "Chọn lại, hoặc bỏ lựa chọn cũ."),
    BlockerEntry(
        BLOCK_WAITING_SUPPLEMENT, GROUP_SECRETARY, True, True,
        'Em đã bổ sung giấy: chờ Admin kiểm lại rồi chọn lại. Không đợi em bổ sung nữa: chọn câu khác, hoặc "Loại khỏi lần này".',
    ),
    BlockerEntry(
        BLOCK_NEXT_CHOICE_UNAVAILABLE, GROUP_SECRETARY, True, True,
        "Phần mềm chưa xét nguyện vọng kế trong cùng một lần xét. Em muốn học ngành khác thì Quản lý hoặc Admin yêu cầu sửa hồ sơ, cho "
        'phép đổi ngành. Không thì chọn câu khác, bỏ lựa chọn này, hoặc chọn "Loại khỏi lần này".',
    ),
    BlockerEntry(
        BLOCK_TUITION_MAJOR_MISMATCH, GROUP_PROFILE_OFFICER, True, True,
        'Quản lý hoặc Admin mở hồ sơ. Còn nút "Yêu cầu sửa" thì bấm, tích "Cho phép đổi ngành", cán bộ soát nguyện vọng rồi nộp lại, kế '
        'toán xác nhận học phí. Không còn nút ấy, hoặc không sửa, thì Ban thư ký chọn "Loại khỏi lần này".',
    ),
    BlockerEntry(
        BLOCK_SESSION_CAP_MISSING, GROUP_ADMIN, True, True, 'Nhập số em của ngành ở thẻ "Số em theo Quyết định".',
    ),
    BlockerEntry(
        BLOCK_SESSION_CAP_TOTAL_MISMATCH, GROUP_ADMIN, True, True,
        'Soát số em từng ngành trên Quyết định, danh sách em, và dấu "Đưa nhầm" của các em đã bỏ.',
    ),
    BlockerEntry(
        BLOCK_GROUP_CEILING_EXCEEDED, GROUP_SECRETARY, True, True,
        "Bớt số em trúng của nhóm. Không bớt được thì " + _RAISE_CEILING,
    ),
    BlockerEntry(
        BLOCK_OCCUPANTS_MAJOR_UNCLEAR, GROUP_PROFILE_OFFICER, True, True,
        "Em chưa có Quyết định: Admin trả hồ sơ về nháp, cán bộ chọn lại nguyện vọng đúng ngành, đúng năm rồi nộp lại. Em đã có Quyết "
        "định: Admin huỷ ghi nhận Quyết định ấy, sửa bộ văn bản rồi ghi nhận lại.",
    ),
    BlockerEntry(
        BLOCK_NOBODY_ADMITTED, GROUP_SECRETARY, True, True,
        "Chọn lại, hoặc Admin cho em vào. Đúng là không em nào trúng thì Admin huỷ lần xét.",
    ),
    BlockerEntry(
        BLOCK_BELOW_FLOOR, GROUP_ADMIN, False, True, 'Admin cho vào hoặc loại ra, hoặc Ban thư ký chọn "Loại khỏi lần này".',
    ),
    BlockerEntry(BLOCK_ADJUSTMENT_STALE, GROUP_ADMIN, False, True, "Admin điều chỉnh lại, hoặc bỏ điều chỉnh."),
    BlockerEntry(
        BLOCK_ADJUSTMENT_HARD_LIMIT, GROUP_ADMIN, False, True, "Admin bỏ điều chỉnh, rồi xử lý hồ sơ theo từng lý do.",
    ),
    BlockerEntry(WARN_MAJOR_OVER_QUOTA, GROUP_SECRETARY, False, False, "Soát lại số em trúng của ngành."),
    BlockerEntry(WARN_MAJOR_OVER_SESSION_CAP, GROUP_SECRETARY, False, False, "Soát lại số em trúng của ngành."),
    BlockerEntry(WARN_PATH_OVER_QUOTA, GROUP_SECRETARY, False, False, "Soát lại số em trúng của đường xét."),
    BlockerEntry(
        WARN_SESSION_CAP_DIFFERS, GROUP_ADMIN, False, False,
        "Soát số đã nhập với Quyết định cũ. Có em đổi ngành sau Quyết định thì lệch là đúng.",
    ),
    BlockerEntry(WARN_TIE_SEATS_LEFT, GROUP_SECRETARY, False, False, "Cho thêm em trong nhóm bằng điểm, hoặc để trống chỗ."),
    BlockerEntry(
        WARN_BELOW_FLOOR_ANSWERS_OPEN, GROUP_SECRETARY, False, False,
        "Trả lời trước thì Admin cho em vào xong là khoá được, không phải đề xuất lại.",
    ),
)
BLOCKER_BY_CODE: Mapping[str, BlockerEntry] = {e.code: e for e in BLOCKERS}
BLOCKER_CODES: Tuple[str, ...] = tuple(e.code for e in BLOCKERS)
BLOCKS_PROPOSAL: FrozenSet[str] = frozenset(e.code for e in BLOCKERS if e.blocks_proposal)
BLOCKS_LOCK: FrozenSet[str] = frozenset(e.code for e in BLOCKERS if e.blocks_lock)

#: Mã riêng của mô-đun này cho ca dữ liệu không đúng hình đã hứa. Không ca nào xảy ra với dòng do máy xét dựng; có mặt để dòng lạ thì vướng.
ROW_UNEXPLAINED = "row_unexplained"  # dòng không có nguyện vọng cuối mà cũng không nêu lý do nào
CHOICE_NOT_IN_ROW = "choice_not_in_row"  # nguyện vọng được hỏi không có trong dòng kiểm
OTHER_CHOICE_PLACED = "other_choice_placed"  # Admin cho vào nguyện vọng khác nguyện vọng máy đã xếp

# ── mã từ chối của cổng ghi (400) ──
REFUSE_KIND_NOT_APPLICABLE = "selection_kind_not_applicable"
REFUSE_ADMIN_ADD_IN_FORCE = "admin_add_in_force"
REFUSE_ADJUSTMENT_NOT_NEEDED = "adjustment_not_needed"
REFUSE_ADJUSTMENT_HARD_LIMIT = "adjustment_hard_limit"

#: Ba câu máy hỏi trên một nguyện vọng ⇒ loại DUY NHẤT của Ban thư ký gỡ được câu ấy.
_RESOLVING_KIND: Mapping[str, str] = {
    SELECTION_QUESTION_SEAT: SELECTION_ADMIT_OVER_MAJOR_QUOTA,
    SELECTION_QUESTION_ETHNIC: SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS,
    SELECTION_QUESTION_INACTIVE: SELECTION_KEEP_DESPITE_INACTIVE,
}
#: Hai câu trả lời KHÔNG gỡ được gì: em vẫn vướng tới khi có người chọn câu khác.
_PENDING_KIND: Mapping[str, str] = {
    SELECTION_CONSIDER_NEXT_CHOICE: BLOCK_NEXT_CHOICE_UNAVAILABLE,
    SELECTION_DEFER_SUPPLEMENT: BLOCK_WAITING_SUPPLEMENT,
}
#: Câu hỏi của Ban thư ký, đúng thứ tự hiển thị.
SECRETARY_QUESTIONS: Tuple[str, ...] = tuple(q for q in SELECTION_QUESTIONS if q != SELECTION_QUESTION_ADMIN)


# ═══════════════════════════════════════════ dòng kiểm ═══════════════════════════════════════════
@dataclass(frozen=True)
class RowChoice:
    """Một phần tử ``per_choice`` của dòng kiểm. Ba trường cuối là ``None`` khi dòng không ghi ⇒ coi như chưa đạt, không coi là đạt."""

    choice_id: int
    display_order: int
    status: str
    reason_codes: Tuple[str, ...]
    offering_academic_info_id: Optional[int]
    offering_id: Optional[int]
    admission_path_id: Optional[int]
    review_total: Optional[Decimal]
    floor_score: Optional[Decimal]
    tuition_major_matches: Optional[bool]
    offering_inactive: Optional[bool]
    major_inactive: Optional[bool]


@dataclass(frozen=True)
class OutcomeRow:
    """Phần của một dòng kiểm mà kết quả cuối cần tới."""

    profile_id: int
    row_hash: str
    reason_codes: Tuple[str, ...]
    decision_hints: FrozenSet[str]
    considered_choice_id: Optional[int]
    ethnic_priority_state: Optional[str]
    choices: Tuple[RowChoice, ...]
    seat_ties: Mapping[str, SeatTie] = field(default_factory=dict)

    def choice(self, choice_id: Optional[int]) -> Optional[RowChoice]:
        return next((c for c in self.choices if c.choice_id == choice_id), None)

    @property
    def placed(self) -> Optional[RowChoice]:
        """Nguyện vọng máy xếp."""
        return self.choice(self.considered_choice_id) if self.considered_choice_id is not None else None


def row_from_columns(columns: Mapping[str, Any]) -> OutcomeRow:
    """Dựng từ tên cột của ``admission_review_row``. Nhận cả dòng đọc từ CSDL lẫn ``ReviewRow.column_values()`` của lượt vừa tính lại: hai
    nơi cùng một hình, nên màn hình và bước khoá không thể hiểu khác nhau."""

    def score(value: Any) -> Optional[Decimal]:
        return Decimal(str(value)) if value is not None else None

    return OutcomeRow(
        profile_id=int(columns["profile_id"]),
        row_hash=columns["row_hash"],
        reason_codes=tuple(columns["reason_codes"] or ()),
        decision_hints=frozenset(columns["decision_hints"] or ()),
        considered_choice_id=columns["considered_choice_id"],
        ethnic_priority_state=columns["ethnic_priority_state"],
        choices=tuple(
            RowChoice(
                choice_id=c["choice_id"],
                display_order=c["display_order"],
                status=c["status"],
                reason_codes=tuple(c["reason_codes"] or ()),
                offering_academic_info_id=c["offering_academic_info_id"],
                offering_id=c.get("offering_id"),
                admission_path_id=c.get("admission_path_id"),
                review_total=score(c["review_total"]),
                floor_score=score(c["floor_score"]),
                tuition_major_matches=c.get("tuition_major_matches"),
                offering_inactive=c.get("offering_inactive"),
                major_inactive=c.get("major_inactive"),
            )
            for c in (columns["per_choice"] or ())
        ),
        seat_ties={limit: SeatTie(int(t["seats"]), int(t["tied"])) for limit, t in (columns.get("seat_ties") or {}).items()},
    )


def hard_limit_codes(row: OutcomeRow, choice_id: Optional[int]) -> Tuple[str, ...]:
    """Lý do mà KHÔNG AI vượt được, kể cả Admin, khi đưa em vào nguyện vọng ``choice_id``; rỗng = không vướng. Đọc chính dòng kiểm, không
    hỏi lại CSDL: hồ sơ trượt điều kiện chung (dòng không có nguyện vọng nào), nguyện vọng trượt cổng / thiếu cấu hình / ngành đóng, ngành
    của khoản học phí khác ngành của nguyện vọng. Dưới điểm sàn và hết chỗ KHÔNG phải giới hạn cứng."""
    if not row.choices:
        return tuple(sorted(set(row.reason_codes))) or (ROW_UNEXPLAINED,)
    choice = row.choice(choice_id)
    if choice is None:
        return (CHOICE_NOT_IN_ROW,)
    codes: Set[str] = set()
    if choice.status not in (CHOICE_PASSED_FLOOR, CHOICE_BELOW_FLOOR):
        codes.update(choice.reason_codes or (choice.status,))
    if choice.tuition_major_matches is not True:
        codes.add(TUITION_MAJOR_MISMATCH)
    return tuple(sorted(codes))


def below_floor_choices(row: OutcomeRow) -> Tuple[RowChoice, ...]:
    """Nguyện vọng dưới sàn mà Admin cho vào được: không vướng giới hạn cứng, theo thứ tự nguyện vọng. Máy đã xếp em vào một nguyện vọng ⇒
    rỗng, vì khi ấy chỉ còn chuyện của chính nguyện vọng ấy."""
    if row.considered_choice_id is not None:
        return ()
    return tuple(c for c in row.choices if c.status == CHOICE_BELOW_FLOOR and not hard_limit_codes(row, c.choice_id))


def unknown_reason_codes(row: OutcomeRow) -> Tuple[str, ...]:
    """Mã của dòng mà bảng ở đầu tệp không biết quy về đâu. Dòng có nguyện vọng được xếp: chỉ biết mã về chỗ, lệch ngành học phí, ưu tiên dân
    tộc chưa rõ. Dòng không có: chỉ biết hai mã chung và những mã đã nêu ở từng nguyện vọng."""
    if row.considered_choice_id is not None:
        known = SEAT_REASON_CODES | {TUITION_MAJOR_MISMATCH, ETHNIC_PRIORITY_UNDETERMINED}
    else:
        known = {ALL_CHOICES_FAILED, QUOTA_CLOSED}.union(*(c.reason_codes for c in row.choices))
    return tuple(sorted(set(row.reason_codes) - known))


# ═══════════════════════════════════════════ câu hỏi trên một nguyện vọng ═══════════════════════════════════════════
def asked_questions(row: OutcomeRow, choice: Optional[RowChoice]) -> Tuple[str, ...]:
    """Câu mà máy đang hỏi Ban thư ký khi xét em ở nguyện vọng ``choice``. Câu về chỗ chỉ có ở nguyện vọng máy xếp."""
    if choice is None:
        return ()
    asked = []
    if choice.choice_id == row.considered_choice_id and SEAT_REASON_CODES.intersection(row.reason_codes):
        asked.append(SELECTION_QUESTION_SEAT)
    if row.ethnic_priority_state == ETHNIC_UNDETERMINED:
        asked.append(SELECTION_QUESTION_ETHNIC)
    if choice.offering_inactive is not False or choice.major_inactive is not False:
        asked.append(SELECTION_QUESTION_INACTIVE)
    return tuple(asked)


class _Verdict(NamedTuple):
    blocker: Optional[str]  # None = câu này không còn gì phải hỏi
    used: Optional[ReadSelection]  # dòng đã gỡ câu hỏi


def _verdict(
    question: str,
    *,
    asked: bool,
    choice: Optional[RowChoice],
    answer: Optional[ReadSelection],
    admin_add: Optional[ReadSelection],
) -> _Verdict:
    """Một câu hỏi đã xong chưa. "Admin cho vào" gỡ câu về chỗ, dù Ban thư ký đã trả lời câu ấy thế nào (kể cả "Xét nguyện vọng kế"). Hai
    câu kia thì không: câu trả lời "chờ" (:data:`_PENDING_KIND`) còn mới là vướng, dù máy có đang hỏi câu ấy hay không, vì đã có người nói em
    còn phải chờ."""
    if question == SELECTION_QUESTION_SEAT and admin_add is not None:
        return _Verdict(None, admin_add)
    if answer is not None and not answer.is_stale and answer.kind in _PENDING_KIND:
        return _Verdict(_PENDING_KIND[answer.kind], None)
    if not asked:
        return _Verdict(None, None)
    if answer is None:
        return _Verdict(BLOCK_ANSWER_MISSING, None)
    if answer.is_stale:
        return _Verdict(BLOCK_ANSWER_STALE, None)
    if answer.kind == _RESOLVING_KIND[question] and choice is not None and answer.choice_id == choice.choice_id:
        return _Verdict(None, answer)
    return _Verdict(BLOCK_ANSWER_MISSING, None)  # trả lời cho nguyện vọng khác ⇒ câu ở nguyện vọng này vẫn trống


@dataclass(frozen=True)
class _Standing:
    """Tình trạng quyết định của em trước khi hỏi từng câu. ``removed_by`` / ``excluded_by``: dòng đang làm em bị loại (bước 1).
    ``admin_add``: "Admin cho vào" còn dùng được. ``adjustment_stale``: Admin có điều chỉnh mà không còn dùng được. ``only_admin_left``: điều
    chỉnh đã cũ mà quyết định đang có về em vẫn là "loại" (chính "Admin loại ra" ấy, hoặc "Loại" còn dùng được của Ban thư ký) ⇒ chỉ còn việc
    của Admin, Ban thư ký không phải trả lời câu nào trong lúc chờ."""

    removed_by: Optional[ReadSelection]
    excluded_by: Optional[ReadSelection]
    admin_add: Optional[ReadSelection]
    adjustment_stale: bool
    only_admin_left: bool = False

    @property
    def out(self) -> Optional[ReadSelection]:
        return self.removed_by or self.excluded_by


def _standing(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> _Standing:
    adjustment = answers.get(SELECTION_QUESTION_ADMIN)
    exclusion = answers.get(SELECTION_QUESTION_EXCLUDE)
    if adjustment is None:
        excluded = exclusion if exclusion is not None and not exclusion.is_stale else None
        return _Standing(None, excluded, None, False)
    if not adjustment.is_stale:
        if adjustment.kind == SELECTION_ADMIN_REMOVE:
            return _Standing(adjustment, None, None, False)
        # Máy đã xếp em vào một nguyện vọng thì Admin chỉ cho vào chính nguyện vọng ấy; trỏ nguyện vọng khác ⇒ như điều chỉnh đã cũ.
        if row.considered_choice_id is None or adjustment.choice_id == row.considered_choice_id:
            return _Standing(None, None, adjustment, False)
    still_out = adjustment.kind == SELECTION_ADMIN_REMOVE or (exclusion is not None and not exclusion.is_stale)
    return _Standing(None, None, None, True, only_admin_left=still_out)


def _asked_choice(row: OutcomeRow, standing: _Standing) -> Optional[RowChoice]:
    """Nguyện vọng để hỏi các câu của Ban thư ký: nguyện vọng máy xếp; không có thì của "Admin cho vào"; chưa có nữa thì nguyện vọng dưới sàn
    đầu tiên mà Admin cho vào được (trả lời trước)."""
    if row.considered_choice_id is not None:
        return row.placed
    if standing.admin_add is not None:
        return row.choice(standing.admin_add.choice_id)
    return next(iter(below_floor_choices(row)), None)


# ═══════════════════════════════════════════ kết quả của một em ═══════════════════════════════════════════
@dataclass(frozen=True)
class ProfileBlocker:
    """Một điều vướng của em. ``question``: câu hỏi còn vướng (mã về câu trả lời). ``reason_codes``: mã của dòng (``profile_ineligible``,
    ``adjustment_hard_limit``)."""

    code: str
    question: Optional[str] = None
    reason_codes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ProfileOutcome:
    """``outcome``: ``admitted`` / ``excluded`` / ``None`` = chưa có, khi ấy ``blockers`` nêu HẾT điều còn vướng. ``selection_ids``: mọi dòng
    lựa chọn đã dùng để ra kết quả. ``final_choice``: nguyện vọng em được xét ở đó — chỉ là nguyện vọng TRÚNG khi ``outcome`` là
    ``admitted``. ``open_in_advance``: câu hỏi trước cho em dưới sàn mà chưa có câu trả lời dùng được; không chặn gì, chỉ nhắc."""

    profile_id: int
    outcome: Optional[str]
    decision_source: Optional[str]
    selection_ids: Tuple[int, ...]
    final_choice: Optional[RowChoice]
    blockers: Tuple[ProfileBlocker, ...] = ()
    open_in_advance: Tuple[str, ...] = ()


def _blocker_order(blocker: ProfileBlocker) -> Tuple[int, int]:
    question = SELECTION_QUESTIONS.index(blocker.question) if blocker.question is not None else -1
    return BLOCKER_CODES.index(blocker.code), question


def profile_outcome(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> ProfileOutcome:
    """Kết quả cuối của một em (ba bước ở đầu tệp). Nêu HẾT điều vướng, không dừng ở cái đầu; trừ khi chỉ còn chờ Admin
    (``_Standing.only_admin_left``) thì nêu đúng một điều ấy."""
    standing = _standing(row, answers)
    if standing.out is not None:
        source = DECISION_SOURCE_ADMIN if standing.removed_by is not None else DECISION_SOURCE_SECRETARY
        return ProfileOutcome(row.profile_id, REVIEW_OUTCOME_EXCLUDED, source, (standing.out.id,), row.placed)

    if standing.only_admin_left:
        return ProfileOutcome(row.profile_id, None, None, (), row.placed, (ProfileBlocker(BLOCK_ADJUSTMENT_STALE),))

    admin_add, exclusion = standing.admin_add, answers.get(SELECTION_QUESTION_EXCLUDE)
    blockers: List[ProfileBlocker] = [ProfileBlocker(BLOCK_ADJUSTMENT_STALE)] if standing.adjustment_stale else []
    if admin_add is None and exclusion is not None:
        blockers.append(ProfileBlocker(BLOCK_ANSWER_STALE, SELECTION_QUESTION_EXCLUDE))

    # Bước 2: nguyện vọng cuối, và giới hạn cứng ở đó.
    choice = _asked_choice(row, standing)
    in_advance = row.considered_choice_id is None and admin_add is None
    final = None if in_advance else choice
    ineligible = set(unknown_reason_codes(row)) if row.choices else set()
    if admin_add is not None:
        limits = hard_limit_codes(row, admin_add.choice_id)
        if limits:
            blockers.append(ProfileBlocker(BLOCK_ADJUSTMENT_HARD_LIMIT, reason_codes=limits))
    elif row.considered_choice_id is not None:
        limits = hard_limit_codes(row, row.considered_choice_id)
        if TUITION_MAJOR_MISMATCH in limits:
            blockers.append(ProfileBlocker(BLOCK_TUITION_MAJOR_MISMATCH))
        ineligible.update(c for c in limits if c != TUITION_MAJOR_MISMATCH)
    elif choice is not None:
        blockers.append(ProfileBlocker(BLOCK_BELOW_FLOOR))
    else:
        ineligible.update(row.reason_codes or (ROW_UNEXPLAINED,))
        for c in row.choices:
            if c.status == CHOICE_BELOW_FLOOR:
                ineligible.update(hard_limit_codes(row, c.choice_id))
    if ineligible:
        blockers.append(ProfileBlocker(BLOCK_PROFILE_INELIGIBLE, reason_codes=tuple(sorted(ineligible))))

    # Bước 3: từng câu của Ban thư ký trên nguyện vọng ấy.
    asked = asked_questions(row, choice)
    used: Dict[int, ReadSelection] = {admin_add.id: admin_add} if admin_add is not None else {}
    open_in_advance: List[str] = []
    for question in _RESOLVING_KIND:
        verdict = _verdict(
            question, asked=question in asked, choice=choice, answer=answers.get(question), admin_add=admin_add
        )
        if verdict.used is not None:
            used[verdict.used.id] = verdict.used
        if verdict.blocker is None:
            continue
        if in_advance:
            open_in_advance.append(question)
        else:
            blockers.append(ProfileBlocker(verdict.blocker, question))
    if blockers:
        ordered = tuple(sorted(blockers, key=_blocker_order))
        return ProfileOutcome(row.profile_id, None, None, (), final, ordered, tuple(open_in_advance))
    if admin_add is not None:
        source = DECISION_SOURCE_ADMIN
    else:
        source = DECISION_SOURCE_SECRETARY if used else DECISION_SOURCE_MACHINE
    return ProfileOutcome(row.profile_id, REVIEW_OUTCOME_ADMITTED, source, tuple(sorted(used)), final)


# ═══════════════════════════════════════════ lựa chọn nào ghi được ═══════════════════════════════════════════
def _row_accepts(kind: str, row: OutcomeRow, choice: Optional[RowChoice]) -> bool:
    """Loại này có nghĩa với dòng kiểm của em không, chưa kể tình trạng quyết định. Câu hỏi phải đang có; hai loại về chỗ còn đọc gợi ý của máy
    xét: cho trúng vượt khi nhóm còn chỗ, xét nguyện vọng kế khi còn nguyện vọng sau. Với dòng có nguyện vọng được xếp, kết quả trùng từng
    ca với cách hỏi cũ (đọc ``decision_hints`` và ``flags``) — có ca khoá trên mọi tổ hợp mã của máy xét."""
    if kind == SELECTION_EXCLUDE_THIS_SESSION:
        return True
    if kind == SELECTION_CONSIDER_NEXT_CHOICE:
        return row.considered_choice_id is not None and HINT_CONSIDER_NEXT_CHOICE in row.decision_hints
    if SELECTION_QUESTION_BY_KIND.get(kind) not in asked_questions(row, choice):
        return False
    return kind != SELECTION_ADMIT_OVER_MAJOR_QUOTA or HINT_ADMIT_OVER_MAJOR_QUOTA in row.decision_hints


def answer_refusal(kind: str, row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> Optional[str]:
    """``None`` = Ban thư ký ghi được loại ``kind`` cho em lúc này; ngược lại mã từ chối. MỘT vị từ cho cổng ghi và cho danh sách nút trên màn.

    Em đang bị loại thì không nhận câu nào khác (một lần bấm không trả lời ngầm hai câu): muốn đổi thì bỏ lựa chọn "Loại" trước. Đang có
    "Admin cho vào" thì "Loại" (kể cả khi điều chỉnh ấy đã cũ) và câu về chỗ bị từ chối vì bấm cũng không có tác dụng; Admin bỏ điều chỉnh
    thì hai câu ấy mở lại."""
    if kind not in SELECTION_KINDS:
        return REFUSE_KIND_NOT_APPLICABLE
    standing = _standing(row, answers)
    adjustment = answers.get(SELECTION_QUESTION_ADMIN)
    if kind == SELECTION_EXCLUDE_THIS_SESSION:
        if adjustment is not None and adjustment.kind == SELECTION_ADMIN_ADD:
            return REFUSE_ADMIN_ADD_IN_FORCE
        return REFUSE_KIND_NOT_APPLICABLE if standing.removed_by is not None else None
    if standing.admin_add is not None and SELECTION_QUESTION_BY_KIND[kind] == SELECTION_QUESTION_SEAT:
        return REFUSE_ADMIN_ADD_IN_FORCE
    if standing.out is not None or not _row_accepts(kind, row, _asked_choice(row, standing)):
        return REFUSE_KIND_NOT_APPLICABLE
    return None


def applicable_kinds(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> List[str]:
    """Các loại Ban thư ký ghi được cho em lúc này, đúng thứ tự hiển thị."""
    return [k for k in SELECTION_KINDS if answer_refusal(k, row, answers) is None]


def answer_choice_id(kind: str, row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> Optional[int]:
    """``choice_id`` phải ghi cùng câu trả lời của Ban thư ký, đúng luật của trigger ở ``admission_review_selection``: nguyện vọng máy xếp; dòng
    không có thì chỉ hai loại gỡ câu dân tộc và câu ngành ngừng mang nguyện vọng dưới sàn đang được hỏi, loại khác để trống."""
    if row.considered_choice_id is not None:
        return row.considered_choice_id
    if kind not in (SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS, SELECTION_KEEP_DESPITE_INACTIVE):
        return None
    choice = _asked_choice(row, _standing(row, answers))
    return choice.choice_id if choice is not None else None


@dataclass(frozen=True)
class Refusal:
    """Vì sao không nhận một điều chỉnh của Admin. ``codes``: giới hạn cứng đang chạm (chỉ ``adjustment_hard_limit``)."""

    code: str
    codes: Tuple[str, ...] = ()


def waits_next_choice(answers: Mapping[str, ReadSelection]) -> bool:
    """Ban thư ký đang chọn "Xét nguyện vọng kế" ⇒ em vướng ở câu về chỗ, kể cả khi máy không hỏi câu ấy vì ngành còn chỗ."""
    seat = answers.get(SELECTION_QUESTION_SEAT)
    return seat is not None and seat.kind == SELECTION_CONSIDER_NEXT_CHOICE and not seat.is_stale


def adjustment_refusal(
    kind: str, choice_id: Optional[int], row: OutcomeRow, answers: Mapping[str, ReadSelection]
) -> Optional[Refusal]:
    """``None`` = Admin ghi được điều chỉnh này. "Loại ra" luôn ghi được. "Cho vào" phải trỏ đúng nguyện vọng máy xếp (không có thì một nguyện
    vọng dưới sàn), không chạm giới hạn cứng, và phải có việc để làm: em có câu về chỗ, dưới sàn, hoặc Ban thư ký đang loại em hay chọn
    "Xét nguyện vọng kế"."""
    if kind == SELECTION_ADMIN_REMOVE:
        return None
    if kind != SELECTION_ADMIN_ADD:
        return Refusal(REFUSE_KIND_NOT_APPLICABLE)
    limits = hard_limit_codes(row, choice_id)
    if not limits and row.considered_choice_id is not None and choice_id != row.considered_choice_id:
        limits = (OTHER_CHOICE_PLACED,)
    if limits:
        return Refusal(REFUSE_ADJUSTMENT_HARD_LIMIT, limits)
    choice = row.choice(choice_id)
    needed = (
        SELECTION_QUESTION_SEAT in asked_questions(row, choice)
        or choice.status == CHOICE_BELOW_FLOOR
        or SELECTION_QUESTION_EXCLUDE in answers
        or waits_next_choice(answers)
    )
    return None if needed else Refusal(REFUSE_ADJUSTMENT_NOT_NEEDED)


def answers_needed_if_added(
    row: OutcomeRow, answers: Mapping[str, ReadSelection], choice_id: int
) -> Tuple[str, ...]:
    """Câu Ban thư ký còn phải trả lời nếu Admin cho em vào nguyện vọng ``choice_id`` — để Admin biết trước khi bấm. Không có câu về chỗ:
    "Admin cho vào" gỡ câu ấy."""
    choice = row.choice(choice_id)
    asked = asked_questions(row, choice)
    return tuple(
        question
        for question in _RESOLVING_KIND
        if question != SELECTION_QUESTION_SEAT
        and _verdict(question, asked=question in asked, choice=choice, answer=answers.get(question), admin_add=None).blocker
    )


@dataclass(frozen=True)
class QuestionState:
    """Một câu hỏi của Ban thư ký trên màn chi tiết của em. ``asked``: máy đang hỏi câu này. ``required``: em chưa có kết quả vì câu này, hoặc sẽ
    như vậy nếu bỏ câu trả lời đang có (:func:`_blocks_result`). ``in_advance``: em dưới sàn, trả lời trước phòng khi Admin cho vào.
    ``kinds``: loại ghi được lúc này. ``answer``: câu trả lời đang có, kể cả đã cũ."""

    question: str
    asked: bool
    required: bool
    in_advance: bool
    kinds: Tuple[str, ...]
    answer: Optional[ReadSelection]


def _blocks_result(question: str, row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> bool:
    """Câu này có đang làm em vướng, hoặc sẽ làm em vướng nếu bỏ câu trả lời đang có. Hỏi thẳng :func:`profile_outcome`: tính riêng ở đây thì
    sớm muộn màn nói "không cần trả lời" trong khi kết quả của em vướng đúng câu ấy."""
    without = {q: a for q, a in answers.items() if q != question}
    return any(question == b.question for given in (answers, without) for b in profile_outcome(row, given).blockers)


def question_states(row: OutcomeRow, answers: Mapping[str, ReadSelection]) -> Tuple[QuestionState, ...]:
    """Bốn câu của Ban thư ký, đúng thứ tự. Câu nào máy không hỏi, ``kinds`` rỗng, không có câu trả lời thì màn không cần hiện."""
    standing = _standing(row, answers)
    choice = _asked_choice(row, standing)
    asked: Sequence[str] = () if standing.out is not None else asked_questions(row, choice)
    advance = row.considered_choice_id is None and standing.admin_add is None
    applicable = applicable_kinds(row, answers)
    return tuple(
        QuestionState(
            question=question,
            asked=question in asked,
            required=_blocks_result(question, row, answers),
            in_advance=question in asked and advance,
            kinds=tuple(k for k in applicable if SELECTION_QUESTION_BY_KIND[k] == question),
            answer=answers.get(question),
        )
        for question in SECRETARY_QUESTIONS
    )
