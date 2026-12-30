# app/services/admission_review_session_outcome.py
"""Điều còn vướng và các số tổng của CẢ lần xét, cộng từ kết quả từng em (``admission_review_outcome``). Hàm thuần: không CSDL, không log.
Mọi số đã đọc (đã dùng, chỉ tiêu, danh sách em, số trên Quyết định cũ) là đầu vào.

Hai phần dùng riêng được:

* :func:`compare_with_paper` — so số em trong danh sách với số em trên Quyết định cũ. Màn nhập số trên giấy gọi thẳng, không cần lượt kiểm.
* :func:`session_outcome` — cộng kết quả theo ngành, nhóm, đường xét rồi liệt kê mọi điều còn vướng.

**So với Quyết định cũ: N = M + K.** N = tổng mọi số đã nhập, cả số theo học vụ lẫn số theo tên. M = số em đang trong danh sách, đếm mọi
em, kể cả em đã bị loại và em ở ngành không còn hợp lệ. K = số em đã bỏ khỏi danh sách mà lần bỏ GẦN NHẤT không đánh dấu đưa nhầm. Phép
so này không biết ai với ai: một em thừa bù một em thiếu thì tổng vẫn khớp, nên bước chốt vẫn phải có người soát tên theo giấy.

**Ngành của một em ở phép so ấy = nguyện vọng thứ nhất hiện tại**, vì Quyết định in nguyện vọng ấy. Ngành mà cổng nhập điểm sàn không nhận
(khác năm, đã xoá) thì gộp hết vào MỘT hàng "ngành khác trên giấy", không ghép theo chữ: tên trên giấy có thể khác tên trong phần mềm.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import AbstractSet, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from app.models.admission_review import DECISION_SOURCE_ADMIN, REVIEW_OUTCOME_ADMITTED, REVIEW_OUTCOME_EXCLUDED
from app.models.admission_review_selection import SELECTION_QUESTIONS
from app.services.admission_review_outcome import (
    BLOCK_ADJUSTMENT_HARD_LIMIT,
    BLOCK_BELOW_FLOOR,
    BLOCK_GROUP_CEILING_EXCEEDED,
    BLOCK_NOBODY_ADMITTED,
    BLOCK_OCCUPANTS_MAJOR_UNCLEAR,
    BLOCK_PROFILE_INELIGIBLE,
    BLOCK_QUOTA_TABLE_NOT_LOCKED,
    BLOCK_SESSION_CAP_MISSING,
    BLOCK_SESSION_CAP_TOTAL_MISMATCH,
    BLOCKER_BY_CODE,
    BLOCKER_CODES,
    NEXT_STEP_EMPTY_LIST,
    NEXT_STEP_GROUP_ALREADY_OVER,
    NEXT_STEP_GROUP_OVER_BY_ADMIN,
    WARN_BELOW_FLOOR_ANSWERS_OPEN,
    WARN_MAJOR_OVER_QUOTA,
    WARN_MAJOR_OVER_SESSION_CAP,
    WARN_PATH_OVER_QUOTA,
    WARN_SESSION_CAP_DIFFERS,
    WARN_TIE_SEATS_LEFT,
    OutcomeRow,
    ProfileOutcome,
)
from app.services.admission_review_reason_catalog import GROUP_ADMIN, OWNER_GROUPS, reason_entry
from app.services.admission_review_rules import SEAT_LIMIT_CODES
from app.services.quota_occupancy_service import group_over_ceiling

#: Em trong danh sách mà lượt kiểm dùng được lại không có dòng: không xảy ra khi dữ liệu nhất quán (danh sách đổi thì lượt đã thành cũ).
MEMBER_WITHOUT_ROW = "member_without_row"
_OWNER_ORDER: Mapping[str, int] = {group: i for i, (group, _) in enumerate(OWNER_GROUPS)}


# ═══════════════════════════════════════════ so với Quyết định cũ ═══════════════════════════════════════════
@dataclass(frozen=True)
class MemberLine:
    """MỘT dòng của bảng danh sách em, kể cả dòng đã bỏ (một em bỏ rồi đưa lại có nhiều dòng). ``first_choice_academic_info_id``: học vụ của
    nguyện vọng thứ nhất hiện tại, ``None`` khi hồ sơ không có."""

    member_id: int
    profile_id: int
    removed: bool
    as_mistake: bool
    first_choice_academic_info_id: Optional[int]


@dataclass(frozen=True)
class PaperMajor:
    """Một ngành mà cổng nhập điểm sàn nhận. ``on_paper``: số đã nhập, ``None`` = chưa nhập."""

    offering_academic_info_id: int
    on_paper: Optional[int]
    in_list: int
    removed_counted: int
    differs: bool


@dataclass(frozen=True)
class PaperOther:
    """Hàng gộp "ngành khác trên giấy". ``on_paper``: tổng các số đã nhập, ``None`` = chưa nhập dòng nào (khác với đã nhập số 0)."""

    on_paper: Optional[int]
    in_list: int
    removed_counted: int
    differs: bool


@dataclass(frozen=True)
class PaperComparison:
    """``compared``: lần xét có Quyết định cũ; không có thì các số vẫn đếm nhưng không so, mọi ``differs`` là sai và ``matches`` là
    ``None``. ``paper_total`` = N, ``member_count`` = M, ``removed_counted`` = K."""

    compared: bool
    paper_total: int
    member_count: int
    removed_counted: int
    removed_as_mistake: int
    majors: Tuple[PaperMajor, ...]
    other: Optional[PaperOther]

    @property
    def matches(self) -> Optional[bool]:
        return self.paper_total == self.member_count + self.removed_counted if self.compared else None


def latest_lines(lines: Iterable[MemberLine]) -> Dict[int, MemberLine]:
    """{hồ sơ: dòng nói lên tình trạng của em bây giờ}: dòng đang có nếu em đang trong danh sách, không thì lần bỏ GẦN NHẤT. Dấu "đưa nhầm"
    ở những lần bỏ trước không còn nghĩa."""
    out: Dict[int, MemberLine] = {}
    for line in sorted(lines, key=lambda m: m.member_id):
        current = out.get(line.profile_id)
        if current is None or current.removed:
            out[line.profile_id] = line
    return out


def compare_with_paper(
    lines: Iterable[MemberLine],
    *,
    caps: Mapping[int, int],
    caps_by_label: Sequence[Tuple[str, int]],
    accepted_majors: AbstractSet[int],
    compared: bool,
) -> PaperComparison:
    """``caps``: {học vụ: số trên giấy}; ``caps_by_label``: (tên trên giấy, số) của ngành không còn học vụ. ``accepted_majors``: học vụ mà
    cổng nhập điểm sàn nhận (``floor_member_accepted``), phủ mọi học vụ có mặt trong ``lines`` và ``caps``. Số theo học vụ của ngành nay
    không còn được nhận tính vào hàng "ngành khác trên giấy", nên tổng N không đổi khi một ngành bị xoá sau lúc nhập."""
    in_list: Dict[Optional[int], int] = defaultdict(int)
    removed: Dict[Optional[int], int] = defaultdict(int)
    mistakes = 0
    current = latest_lines(lines)
    for line in current.values():
        major = line.first_choice_academic_info_id
        key = major if major in accepted_majors else None
        if not line.removed:
            in_list[key] += 1
        elif line.as_mistake:
            mistakes += 1
        else:
            removed[key] += 1
    accepted_caps = {ai: n for ai, n in caps.items() if ai in accepted_majors}
    other_caps = [n for ai, n in caps.items() if ai not in accepted_majors] + [n for _, n in caps_by_label]
    majors = tuple(
        PaperMajor(
            offering_academic_info_id=ai,
            on_paper=accepted_caps.get(ai),
            in_list=in_list[ai],
            removed_counted=removed[ai],
            differs=compared and accepted_caps.get(ai, 0) != in_list[ai] + removed[ai],
        )
        for ai in sorted({*accepted_caps, *(k for k in (*in_list, *removed) if k is not None)})
    )
    other = None
    if other_caps or in_list[None] or removed[None]:
        on_paper = sum(other_caps) if other_caps else None
        other = PaperOther(
            on_paper=on_paper,
            in_list=in_list[None],
            removed_counted=removed[None],
            differs=compared and (on_paper or 0) != in_list[None] + removed[None],
        )
    return PaperComparison(
        compared=compared,
        paper_total=sum(accepted_caps.values()) + sum(other_caps),
        member_count=sum(in_list.values()),
        removed_counted=sum(removed.values()),
        removed_as_mistake=mistakes,
        majors=majors,
        other=other,
    )


# ═══════════════════════════════════════════ cả lần xét ═══════════════════════════════════════════
@dataclass(frozen=True)
class SeatUse:
    """Chỗ của MỘT ô (ngành, nhóm hoặc đường xét) TRƯỚC khi tính em của lần xét này. ``limit``: chỉ tiêu hoặc trần, ``None`` = chưa đặt."""

    limit: Optional[int]
    used: int


@dataclass(frozen=True)
class SessionFacts:
    """Mọi thứ :func:`session_outcome` cần. ``run_blocker``: ``run_missing`` / ``run_outdated`` khi không có lượt kiểm dùng được; khi ấy
    ``rows`` và ``outcomes`` phải rỗng. ``first_choices``: {hồ sơ ĐANG trong danh sách: học vụ của nguyện vọng thứ nhất}.
    ``group_of_major``: {học vụ: nhóm}. ``unclear_occupants``: (hồ sơ, nguyên nhân) của em chiếm chỗ mà chưa rõ ngành, của cả năm."""

    run_blocker: Optional[str]
    quota_table_locked: bool
    first_choices: Mapping[int, Optional[int]]
    paper: PaperComparison
    session_caps: Mapping[int, int]
    accepted_majors: AbstractSet[int]
    rows: Mapping[int, OutcomeRow] = field(default_factory=dict)
    outcomes: Mapping[int, ProfileOutcome] = field(default_factory=dict)
    majors: Mapping[int, SeatUse] = field(default_factory=dict)
    groups: Mapping[int, SeatUse] = field(default_factory=dict)
    paths: Mapping[int, SeatUse] = field(default_factory=dict)
    group_of_major: Mapping[int, Optional[int]] = field(default_factory=dict)
    unclear_occupants: Tuple[Tuple[int, str], ...] = ()


@dataclass(frozen=True)
class MajorTally:
    """Số em theo ngành: nguyện vọng cuối của em, chưa có nguyện vọng cuối thì nguyện vọng thứ nhất (``None`` = không xác định được).
    ``tie_seats_left``: số chỗ còn trống ở các nhóm bằng điểm đã quyết xong mà vẫn có em bị loại."""

    offering_academic_info_id: Optional[int]
    admitted: int = 0
    excluded: int = 0
    undecided: int = 0
    tie_seats_left: int = 0


@dataclass(frozen=True)
class SessionBlocker:
    """Một điều vướng (hoặc cảnh báo) của lần xét. Trường nào không liên quan thì ``None`` / rỗng. ``owner_group``, ``next_step``: ai gỡ và gỡ
    cách nào trong đúng tình trạng này. ``counts``: các con số để viết câu báo."""

    code: str
    owner_group: str
    blocks_proposal: bool
    blocks_lock: bool
    next_step: str
    question: Optional[str] = None
    cause: Optional[str] = None
    offering_academic_info_id: Optional[int] = None
    group_id: Optional[int] = None
    admission_path_id: Optional[int] = None
    reason_codes: Tuple[str, ...] = ()
    profile_ids: Tuple[int, ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SessionOutcome:
    """``group_admitted``, ``path_admitted``: {ô: số em trúng của lần này}, kể cả ô mà mọi em đứng ở đó đều bị loại hay chưa có kết quả (số 0).
    Ba số đầu cộng lại đúng bằng số em trong danh sách."""

    admitted: int
    excluded: int
    undecided: int
    majors: Tuple[MajorTally, ...]
    group_admitted: Mapping[int, int]
    path_admitted: Mapping[int, int]
    blockers: Tuple[SessionBlocker, ...]

    @property
    def blocks_proposal(self) -> bool:
        return any(b.blocks_proposal for b in self.blockers)

    @property
    def blocks_lock(self) -> bool:
        return any(b.blocks_lock for b in self.blockers)

    @property
    def exceeded_groups(self) -> FrozenSet[int]:
        """Nhóm vượt trần. Đọc từ chính danh sách điều vướng: cờ trên bảng và điều phải xử lý không thể nói khác nhau."""
        return frozenset(b.group_id for b in self.blockers if b.code == BLOCK_GROUP_CEILING_EXCEEDED)

    @property
    def exceeded_paths(self) -> FrozenSet[int]:
        """Đường xét vượt chỉ tiêu, như :attr:`exceeded_groups`."""
        return frozenset(b.admission_path_id for b in self.blockers if b.code == WARN_PATH_OVER_QUOTA)


def tie_seats_left(rows: Mapping[int, OutcomeRow], outcomes: Mapping[int, ProfileOutcome]) -> Dict[int, int]:
    """{ngành: số chỗ còn trống ở nhóm bằng điểm}. Với mỗi nhóm cùng điểm của một ngành có mã bằng điểm ở chỗ cuối, khi MỌI em trong nhóm đã
    có kết quả: số chỗ của nhóm = số nhỏ nhất qua các giới hạn (bằng điểm ⇒ ``seats``; đã vượt ⇒ 0; không vướng ⇒ không hạn chế), trừ số em
    trúng của nhóm. Còn dương mà có em cùng nhóm bị loại thì nhắc, không quá số em bị loại. Chỗ của em điểm cao hơn đã bị loại KHÔNG tính là
    trống: chỗ ấy không tự chuyển xuống nhóm dưới."""
    groups: Dict[Tuple[int, Optional[Decimal]], List[int]] = defaultdict(list)
    for profile_id, row in rows.items():
        if row.placed is not None and row.placed.offering_academic_info_id is not None:
            groups[(row.placed.offering_academic_info_id, row.placed.review_total)].append(profile_id)
    out: Dict[int, int] = defaultdict(int)
    for (major, _), profile_ids in groups.items():
        row = rows[profile_ids[0]]  # em cùng điểm cùng ngành thì cùng mã về chỗ
        limits = [
            0 if over in row.reason_codes else row.seat_ties[limit].seats
            for limit, (over, tied) in SEAT_LIMIT_CODES.items()
            if over in row.reason_codes or tied in row.reason_codes
        ]
        if not row.seat_ties or any(outcomes[p].outcome is None for p in profile_ids):
            continue
        excluded = sum(1 for p in profile_ids if outcomes[p].outcome == REVIEW_OUTCOME_EXCLUDED)
        left = min(limits) - (len(profile_ids) - excluded)
        if left > 0 and excluded:
            out[major] += min(left, excluded)
    return dict(out)


def _tallies(facts: SessionFacts, ties: Mapping[int, int]) -> Tuple[MajorTally, ...]:
    counts: Dict[Optional[int], Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for profile_id, first_choice in facts.first_choices.items():
        result = facts.outcomes.get(profile_id)
        final = result.final_choice if result is not None else None
        key = final.offering_academic_info_id if final is not None else first_choice
        name = {REVIEW_OUTCOME_ADMITTED: "admitted", REVIEW_OUTCOME_EXCLUDED: "excluded"}.get(
            result.outcome if result is not None else None, "undecided"
        )
        counts[key][name] += 1
    return tuple(
        MajorTally(major, tie_seats_left=ties.get(major, 0) if major is not None else 0, **counts[major])
        for major in sorted(counts, key=lambda k: (k is None, k or 0))
    )


def _blocker(code: str, **fields) -> SessionBlocker:
    """Theo bảng ``BLOCKERS``; ``fields`` ghi đè chỗ nào tình trạng cụ thể khác bảng."""
    e = BLOCKER_BY_CODE[code]
    of_table = dict(owner_group=e.owner_group, blocks_proposal=e.blocks_proposal, blocks_lock=e.blocks_lock, next_step=e.next_step)
    return SessionBlocker(code=code, **{**of_table, **fields})


def _profile_blockers(outcomes: Mapping[int, ProfileOutcome]) -> List[SessionBlocker]:
    """Gộp điều vướng của từng em: mỗi (mã, câu hỏi) một mục, kèm mọi hồ sơ. ``profile_ineligible`` tách theo NHÓM XỬ LÝ của từng mã, nên
    một em có thể đứng ở nhiều mục; mục nào cũng nêu đúng các mã thuộc nhóm ấy."""
    plain: Dict[Tuple[str, Optional[str]], List[int]] = defaultdict(list)
    codes_of: Dict[Tuple[str, Optional[str]], Set[str]] = defaultdict(set)
    by_owner: Dict[str, Tuple[Set[str], Set[int]]] = defaultdict(lambda: (set(), set()))
    for profile_id in sorted(outcomes):
        for b in outcomes[profile_id].blockers:
            if b.code == BLOCK_PROFILE_INELIGIBLE:
                for code in b.reason_codes:
                    codes, profiles = by_owner[reason_entry(code).owner_group]
                    codes.add(code)
                    profiles.add(profile_id)
            else:
                plain[(b.code, b.question)].append(profile_id)
                codes_of[(b.code, b.question)].update(b.reason_codes)
        if outcomes[profile_id].open_in_advance:
            plain[(WARN_BELOW_FLOOR_ANSWERS_OPEN, None)].append(profile_id)
    out = [
        _blocker(BLOCK_PROFILE_INELIGIBLE, owner_group=owner, reason_codes=tuple(sorted(c)), profile_ids=tuple(sorted(p)))
        for owner, (c, p) in by_owner.items()
    ]
    for (code, question), profile_ids in plain.items():
        out.append(
            _blocker(
                code,
                question=question,
                reason_codes=tuple(sorted(codes_of[(code, question)])) if code == BLOCK_ADJUSTMENT_HARD_LIMIT else (),
                profile_ids=tuple(profile_ids),
            )
        )
    return out


def _paper_counts(on_paper: Optional[int], in_list: int, removed_counted: int) -> Dict[str, int]:
    """Các số của một hàng lệch với giấy. Chưa nhập số thì KHÔNG có khoá ``on_paper``: ghi 0 là nói Quyết định không có em nào."""
    counts = {"in_list": in_list, "removed_counted": removed_counted}
    return counts if on_paper is None else {"on_paper": on_paper, **counts}


def _paper_blockers(facts: SessionFacts) -> List[SessionBlocker]:
    """Chỉ khi lần xét có Quyết định cũ. Thiếu số chỉ đòi ở ngành có trong nguyện vọng của em trong danh sách MÀ cổng nhập điểm sàn nhận: đòi số
    theo học vụ ở ngành cổng ấy từ chối thì không ai nhập được, kể cả khi em đã bị loại."""
    paper = facts.paper
    if not paper.compared:
        return []
    listed = {c.offering_academic_info_id for row in facts.rows.values() for c in row.choices}
    missing = sorted((listed & set(facts.accepted_majors)) - set(facts.session_caps))
    out = [_blocker(BLOCK_SESSION_CAP_MISSING, offering_academic_info_id=ai) for ai in missing]
    if not paper.matches:
        counts = {
            "paper_total": paper.paper_total,
            "member_count": paper.member_count,
            "removed_counted": paper.removed_counted,
        }
        out.append(_blocker(BLOCK_SESSION_CAP_TOTAL_MISMATCH, counts=counts))
    for m in paper.majors:
        if m.differs and m.offering_academic_info_id not in missing:
            out.append(
                _blocker(
                    WARN_SESSION_CAP_DIFFERS,
                    offering_academic_info_id=m.offering_academic_info_id,
                    counts=_paper_counts(m.on_paper, m.in_list, m.removed_counted),
                )
            )
    if paper.other is not None and paper.other.differs:
        o = paper.other
        counts = _paper_counts(o.on_paper, o.in_list, o.removed_counted)
        out.append(_blocker(WARN_SESSION_CAP_DIFFERS, counts=counts))
    return out


def _over_ceiling_way_out(used: int, by_admin: int, ceiling: int) -> Dict[str, str]:
    """Ai gỡ một nhóm đang vượt trần, khi không phải Ban thư ký; rỗng = theo bảng. Ban thư ký loại được mọi em trúng của nhóm, trừ
    ``by_admin`` em do Admin cho vào: bớt hết phần của mình mà vẫn vượt thì giao cho Ban thư ký là giao nhầm."""
    if group_over_ceiling(used, 0, ceiling):
        return {"owner_group": GROUP_ADMIN, "next_step": NEXT_STEP_GROUP_ALREADY_OVER}
    if group_over_ceiling(used, by_admin, ceiling):
        return {"owner_group": GROUP_ADMIN, "next_step": NEXT_STEP_GROUP_OVER_BY_ADMIN}
    return {}


def _seat_blockers(
    facts: SessionFacts,
    admitted: Mapping[int, int],
    groups: Mapping[int, int],
    groups_by_admin: Mapping[int, int],
    paths: Mapping[int, int],
    ties: Mapping[int, int],
) -> List[SessionBlocker]:
    """Trần nhóm chặn; vượt chỉ tiêu ngành, vượt số tối đa, vượt chỉ tiêu đường xét, còn trống chỗ ở nhóm bằng điểm thì chỉ báo. ``groups``
    và ``paths`` có cả ô không em nào trúng: "đã dùng + số em trúng > trần" đúng cả khi số em trúng là 0, vì trần có thể đã vượt từ trước."""
    out: List[SessionBlocker] = []
    for group_id, count in groups.items():
        use = facts.groups[group_id]
        if use.limit is not None and group_over_ceiling(use.used, count, use.limit):
            counts = {"used": use.used, "admitted": count, "limit": use.limit}
            way_out = _over_ceiling_way_out(use.used, groups_by_admin.get(group_id, 0), use.limit)
            out.append(_blocker(BLOCK_GROUP_CEILING_EXCEEDED, group_id=group_id, counts=counts, **way_out))
    for major, count in admitted.items():
        use = facts.majors[major]
        if use.limit is not None and use.used + count > use.limit:
            counts = {"used": use.used, "admitted": count, "limit": use.limit}
            out.append(_blocker(WARN_MAJOR_OVER_QUOTA, offering_academic_info_id=major, counts=counts))
        cap = facts.session_caps.get(major)
        if cap is not None and count > cap:
            counts = {"admitted": count, "limit": cap}
            out.append(_blocker(WARN_MAJOR_OVER_SESSION_CAP, offering_academic_info_id=major, counts=counts))
    for path_id, count in paths.items():
        use = facts.paths[path_id]
        if use.limit is not None and use.used + count > use.limit:
            counts = {"used": use.used, "admitted": count, "limit": use.limit}
            out.append(_blocker(WARN_PATH_OVER_QUOTA, admission_path_id=path_id, counts=counts))
    for major, seats in ties.items():
        out.append(_blocker(WARN_TIE_SEATS_LEFT, offering_academic_info_id=major, counts={"seats_left": seats}))
    return out


def _blocker_order(b: SessionBlocker) -> Tuple:
    """Điều chặn trước, cảnh báo sau; trong mỗi phần theo nhóm xử lý, rồi thứ tự bảng ``BLOCKERS``, rồi câu hỏi, ngành (hàng gộp "ngành khác
    trên giấy" đứng cuối), nhóm, đường xét."""
    return (
        not (b.blocks_proposal or b.blocks_lock),
        _OWNER_ORDER[b.owner_group],
        BLOCKER_CODES.index(b.code),
        SELECTION_QUESTIONS.index(b.question) if b.question is not None else -1,
        b.cause or "",
        b.offering_academic_info_id is None,
        b.offering_academic_info_id or 0,
        b.group_id or 0,
        b.admission_path_id or 0,
    )


def session_outcome(facts: SessionFacts) -> SessionOutcome:
    """Số tổng và mọi điều còn vướng. Không có lượt kiểm dùng được thì không em nào có kết quả, và chỉ nêu những điều không cần tới lượt kiểm:
    nói "chưa em nào trúng" hay "thiếu số của ngành" khi chưa kiểm là nói thừa."""
    outcomes = dict(facts.outcomes)
    if facts.run_blocker is not None and (outcomes or facts.rows):
        raise ValueError("Không có lượt kiểm dùng được mà vẫn đưa vào kết quả từng em.")
    blockers: List[SessionBlocker] = []
    if facts.run_blocker is not None:
        empty = {} if facts.first_choices else {"next_step": NEXT_STEP_EMPTY_LIST}
        blockers.append(_blocker(facts.run_blocker, **empty))
    if not facts.quota_table_locked:
        blockers.append(_blocker(BLOCK_QUOTA_TABLE_NOT_LOCKED))

    ties = tie_seats_left(facts.rows, outcomes)
    majors = _tallies(facts, ties)
    admitted: Dict[int, int] = defaultdict(int)
    # Nhóm phải hỏi trần: mọi nhóm đang có em của danh sách đứng ở một ngành của nó.
    in_groups = (facts.group_of_major.get(m.offering_academic_info_id) for m in majors)
    groups: Dict[int, int] = defaultdict(int, {g: 0 for g in in_groups if g is not None})
    groups_by_admin: Dict[int, int] = defaultdict(int)
    paths: Dict[int, int] = defaultdict(int, {p: 0 for p in facts.paths})
    for result in outcomes.values():
        if result.outcome == REVIEW_OUTCOME_ADMITTED:
            major = result.final_choice.offering_academic_info_id
            admitted[major] += 1
            paths[result.final_choice.admission_path_id] += 1
            group = facts.group_of_major.get(major)
            if group is not None:
                groups[group] += 1
                groups_by_admin[group] += result.decision_source == DECISION_SOURCE_ADMIN

    blockers += _profile_blockers(outcomes)
    if facts.run_blocker is None:
        lost = tuple(sorted(set(facts.first_choices) - set(outcomes)))
        if lost:
            owner = reason_entry(MEMBER_WITHOUT_ROW).owner_group
            blockers.append(
                _blocker(BLOCK_PROFILE_INELIGIBLE, owner_group=owner, reason_codes=(MEMBER_WITHOUT_ROW,), profile_ids=lost)
            )
        if not admitted:
            waiting = any(b.code == BLOCK_BELOW_FLOOR for r in outcomes.values() for b in r.blockers)
            blockers.append(_blocker(BLOCK_NOBODY_ADMITTED, blocks_proposal=not waiting))
    blockers += _paper_blockers(facts)
    blockers += _seat_blockers(facts, admitted, groups, groups_by_admin, paths, ties)
    causes: Dict[str, List[int]] = defaultdict(list)
    for profile_id, cause in facts.unclear_occupants:
        causes[cause].append(profile_id)
    for cause, profile_ids in causes.items():
        blockers.append(_blocker(BLOCK_OCCUPANTS_MAJOR_UNCLEAR, cause=cause, profile_ids=tuple(sorted(profile_ids))))

    results = [outcomes[p].outcome if p in outcomes else None for p in facts.first_choices]
    return SessionOutcome(
        admitted=results.count(REVIEW_OUTCOME_ADMITTED),
        excluded=results.count(REVIEW_OUTCOME_EXCLUDED),
        undecided=results.count(None),
        majors=majors,
        group_admitted=dict(groups),
        path_admitted=dict(paths),
        blockers=tuple(sorted(blockers, key=_blocker_order)),
    )
