# app/services/admission_review_caps_service.py
"""S2 — số em từng ngành trên Quyết định cũ của lần xét theo danh sách ("số tối đa"), và dấu "đưa nhầm" của em đã bỏ khỏi danh sách. Dịch vụ
thuần: không import FastAPI, ném lỗi miền, chỉ ``flush`` — router commit.

Hai thứ đi cùng nhau vì cùng trả lời một câu: số em trên giấy có bằng số em trong danh sách cộng số em đã bỏ có lý do hay không. Phép so ở
``admission_review_session_outcome.compare_with_paper``; :func:`read_paper` là MỘT chỗ nạp số cho phép so ấy, dùng cho cả màn nhập số lẫn
bảng tổng của lần xét, nên hai thẻ trên một màn không ra hai số khác nhau.

Thứ tự kiểm và thứ tự khoá của hai đường ghi giống các lệnh sửa danh sách em (``admission_review_member_service``): năm (chia sẻ) → dòng lần
xét ``FOR UPDATE`` → đúng phạm vi → còn nháp → ``version`` → nội dung. Cả hai tăng ``version``: đề xuất đã có phải thành cũ. Đổi số theo học
vụ thì lượt kiểm và lựa chọn cũng thành cũ (số ấy là số liệu vào của phép xếp hạng); đổi số theo tên hay đổi dấu thì không.

Vết và log chỉ id, số đếm, tên ngành; không họ tên em.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import AbstractSet, Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admission_review import REVIEW_SCOPE_KINDS
from app.models.admission_review_session_cap import CAP_LABEL_MAX, normalized_cap_label
from app.repositories import admission_review_member_repository as member_repo
from app.repositories import admission_review_repository as review_repo
from app.services import admission_review_errors as errors
from app.services import admission_review_member_service as member_service
from app.services import admission_review_service as review_service
from app.services.admission_review_majors import MajorRef, major_name_text, major_order, major_out, major_refs
from app.services.admission_review_member_view import profile_code
from app.services.admission_review_session_outcome import (
    MemberLine,
    PaperComparison,
    PaperOther,
    compare_with_paper,
    latest_lines,
)

log = structlog.get_logger(__name__)

AUDIT_ACTION_CAPS_REPLACED = "caps_replaced"
AUDIT_ACTION_MEMBER_MARK_CORRECTED = "member_mark_corrected"


# ═══════════════════════════════════════════ nạp ═══════════════════════════════════════════
def member_line(row: Any, first_choice_academic_info_id: Optional[int] = None) -> MemberLine:
    """Một hàng của ``admission_review_member_repository.member_lines``, dưới dạng mà phép so với giấy đọc."""
    return MemberLine(
        member_id=int(row.member_id),
        profile_id=int(row.profile_id),
        removed=row.removed_at is not None,
        as_mistake=bool(row.removed_as_mistake),
        first_choice_academic_info_id=first_choice_academic_info_id,
    )


@dataclass(frozen=True)
class PaperBoard:
    """Danh sách em, kể cả em đã bỏ, đặt cạnh số em trên giấy."""

    #: {hồ sơ: dòng nói lên tình trạng của em bây giờ} (``latest_lines``).
    lines: Mapping[int, MemberLine]
    #: {``member_id``: hàng đọc từ CSDL}.
    line_rows: Mapping[int, Any]
    #: Học vụ ở MỌI nguyện vọng hiện tại của em từng có trong danh sách.
    choice_majors: FrozenSet[int]
    caps: review_repo.SessionCaps
    #: {học vụ: hàng của ``read_major_rows``} và tên của chúng.
    major_rows: Mapping[int, Any]
    majors: Mapping[int, MajorRef]
    #: Học vụ mà cổng nhập điểm sàn nhận, trong số các học vụ đã đọc.
    accepted: FrozenSet[int]
    comparison: PaperComparison


async def read_paper(
    db: AsyncSession, session: Any, *, other_majors: Iterable[int] = (), whole_year: bool = False
) -> PaperBoard:
    """Bốn câu đọc, không theo số em. Gọi trong một ảnh chụp, hoặc khi đang giữ dòng lần xét. ``other_majors``: học vụ nơi gọi cần thêm tên và
    chỉ tiêu; ``whole_year``: đọc cả mọi học vụ khác của năm."""
    sid, year = int(session.id), int(session.academic_year)
    line_rows = await member_repo.member_lines(db, sid)
    first_choice: Dict[int, Optional[int]] = {}
    choice_majors: Set[int] = set()
    for choice in await member_repo.choices_of_session_profiles(db, sid):  # đã sắp theo thứ tự nguyện vọng của từng em
        major = int(choice.academic_info_id) if choice.academic_info_id is not None else None
        first_choice.setdefault(int(choice.profile_id), major)
        if major is not None:
            choice_majors.add(major)
    caps = (await review_repo.caps_by_session(db, [sid])).get(sid, review_repo.NO_SESSION_CAPS)
    major_rows = await review_repo.read_major_rows(
        db, {*choice_majors, *caps.by_academic_info, *other_majors}, academic_year=year if whole_year else None
    )
    accepted = frozenset(int(r.id) for r in major_rows if review_service.floor_member_accepted(r, year))
    lines = [member_line(r, first_choice.get(int(r.profile_id))) for r in line_rows]
    return PaperBoard(
        lines=latest_lines(lines),
        line_rows={int(r.member_id): r for r in line_rows},
        choice_majors=frozenset(choice_majors),
        caps=caps,
        major_rows={int(r.id): r for r in major_rows},
        majors=major_refs(major_rows),
        accepted=accepted,
        comparison=compare_with_paper(
            lines,
            caps=caps.by_academic_info,
            caps_by_label=caps.by_label,
            accepted_majors=accepted,
            compared=session.old_decision_number is not None,
        ),
    )


# ═══════════════════════════════════════════ khuôn phản hồi ═══════════════════════════════════════════
def totals_out(comparison: PaperComparison) -> Dict[str, Any]:
    return {
        "paper_total": comparison.paper_total,
        "member_count": comparison.member_count,
        "removed_counted": comparison.removed_counted,
        "removed_as_mistake": comparison.removed_as_mistake,
        "compared": comparison.compared,
        "matches": comparison.matches,
    }


def other_on_paper_out(other: Optional[PaperOther]) -> Optional[Dict[str, Any]]:
    if other is None:
        return None
    return {
        "paper_total": other.on_paper,
        "in_list": other.in_list,
        "removed_counted": other.removed_counted,
        "differs": other.differs,
    }


def _free_label(name: str, taken: Set[str]) -> str:
    """``name`` dưới dạng lưu; đã có trong ``taken`` (tên viết thường) thì thêm " (2)", " (3)"… ở cuối, vẫn trong ``CAP_LABEL_MAX``. Cổng lưu từ
    chối hai tên trùng nhau, nên tên điền sẵn mà trùng là khoá cả màn nhập."""
    base, n = normalized_cap_label(name), 1
    label = normalized_cap_label(base[:CAP_LABEL_MAX])
    while label.casefold() in taken:
        n += 1
        tail = " (%d)" % n
        label = normalized_cap_label(base[: CAP_LABEL_MAX - len(tail)] + tail)
    return label


def _paper_only(board: PaperBoard) -> List[Dict[str, Any]]:
    """Các dòng theo tên, rồi các dòng theo học vụ mà học vụ nay không còn hợp lệ, tên điền sẵn. Giữ chúng ở đây để tổng trên màn luôn đủ,
    và để người nhập không phải gõ lại số đã có. Dòng sau kèm học vụ gốc: màn nhập gửi lại mã ấy thì số vẫn là của học vụ, và người khác
    đang soạn số của chính học vụ ấy vẫn nối được vào đúng dòng."""
    out: List[Dict[str, Any]] = [
        {"major_label": label, "max_admissions": n, "from_removed_major": False, "offering_academic_info_id": None}
        for label, n in board.caps.by_label
    ]
    taken = {label.casefold() for label, _ in board.caps.by_label}
    lost = (board.majors[ai] for ai in set(board.caps.by_academic_info) - board.accepted)
    for ref in sorted(lost, key=major_order):
        major = ref.offering_academic_info_id
        label = _free_label(major_name_text(ref), taken)
        taken.add(label.casefold())
        out.append(
            {
                "major_label": label,
                "max_admissions": board.caps.by_academic_info[major],
                "from_removed_major": True,
                "offering_academic_info_id": major,
            }
        )
    return out


def _removed_members(session: Any, board: PaperBoard, *, can_correct: bool) -> List[Dict[str, Any]]:
    """Mỗi em đã bỏ một dòng: lần bỏ GẦN NHẤT, mới nhất trước. Em đã được đưa lại thì không có mặt."""
    rows = [board.line_rows[line.member_id] for line in board.lines.values() if line.removed]
    return [
        {
            "member_id": int(r.member_id),
            "profile_id": int(r.profile_id),
            "profile_code": profile_code(session.academic_year, r.profile_id),
            "full_name": r.full_name or "",
            "removed_at": r.removed_at,
            "removed_by_full_name": r.removed_by_full_name,
            "remove_reason": r.remove_reason,
            "removed_as_mistake": bool(r.removed_as_mistake),
            "can_correct_mark": can_correct,
        }
        for r in sorted(rows, key=lambda r: (r.removed_at, r.member_id), reverse=True)
    ]


def caps_out(session: Any, board: PaperBoard) -> Dict[str, Any]:
    """``CapsOut``, chỉ Admin xem được. Sẵn một dòng cho mỗi ngành ở nguyện vọng của em đang có hoặc đã bỏ, và mỗi ngành đã nhập số; ngành khác
    của năm nằm ở ``other_majors`` để thêm tay. Chỉ kể ngành mà cổng lưu nhận."""
    actions = review_service.session_actions(
        session.status, scope_kind=session.scope_kind, can_manage=True, is_secretary=True
    )
    compared = {m.offering_academic_info_id: m for m in board.comparison.majors}
    listed = board.choice_majors | set(board.caps.by_academic_info)
    rows, others = [], []
    for ref in sorted((board.majors[ai] for ai in board.accepted), key=major_order):
        major = ref.offering_academic_info_id
        if major not in listed:
            others.append(major_out(ref))
            continue
        line = compared.get(major)
        rows.append(
            {
                **major_out(ref),
                "max_admissions": board.caps.by_academic_info.get(major),
                "in_list": line.in_list if line is not None else 0,
                "removed_counted": line.removed_counted if line is not None else 0,
                "differs": line is not None and line.differs,
            }
        )
    return {
        "session_id": int(session.id),
        "session_version": int(session.version),
        "available_actions": actions,
        "has_old_decision": board.comparison.compared,
        "rows": rows,
        "paper_only": _paper_only(board),
        "other_on_paper": other_on_paper_out(board.comparison.other),
        "other_majors": others,
        "totals": totals_out(board.comparison),
        "removed_members": _removed_members(
            session, board, can_correct=review_service.ACTION_EDIT_MEMBERS in actions
        ),
    }


# ═══════════════════════════════════════════ đọc, ghi số trên giấy ═══════════════════════════════════════════
async def get_caps(db: AsyncSession, session_id: int) -> Dict[str, Any]:
    """Số đã nhập đặt cạnh số em. ``db`` là một ảnh chụp (``admission_review_service.read_snapshot``)."""
    session = await member_service._list_session(db, session_id, scope_kinds=REVIEW_SCOPE_KINDS)  # route chỉ Admin gọi được
    return caps_out(session, await read_paper(db, session, whole_year=True))


def _caps_json(caps: review_repo.SessionCaps) -> Dict[str, Any]:
    return {
        "caps": [
            {"offering_academic_info_id": ai, "max_admissions": n} for ai, n in sorted(caps.by_academic_info.items())
        ],
        "paper_only": [{"major_label": label, "max_admissions": n} for label, n in caps.by_label],
    }


class PaperLine(NamedTuple):
    """Một dòng "ngành khác trên giấy" vừa gửi lên; tên đã chuẩn hoá ở khuôn thân gửi. ``offering_academic_info_id``: học vụ gốc của dòng,
    ``None`` ở dòng ghi theo tên."""

    major_label: str
    max_admissions: int
    offering_academic_info_id: Optional[int]


def duplicate_caps(academic_info_ids: Iterable[int], labels: Iterable[str]) -> Tuple[List[int], List[int]]:
    """``(học vụ, vị trí dòng theo tên, đếm từ 0)`` bị trùng; tên so không phân biệt hoa thường. Hai dòng cho một ngành là gõ nhầm: cộng dồn
    hay lấy dòng sau đều là đoán. Nêu vị trí chứ không nêu tên: tên là chữ người dùng tự gõ."""
    by_key: Dict[str, List[int]] = defaultdict(list)
    for i, label in enumerate(labels):
        by_key[label.casefold()].append(i)
    return (
        sorted(ai for ai, n in Counter(academic_info_ids).items() if n > 1),
        sorted(i for same in by_key.values() if len(same) > 1 for i in same),
    )


def _caps_to_store(
    caps: Mapping[int, int], paper_only: Sequence[PaperLine], *, years: Mapping[int, int], year: int, saved: AbstractSet[int]
) -> review_repo.SessionCaps:
    """Số sẽ lưu. Dòng trên giấy có học vụ gốc thì vẫn lưu theo học vụ: đổi nó thành dòng theo tên là mất dấu, người đang soạn số của học vụ ấy
    không nối lại được và gửi thành hai số. Học vụ gốc phải còn trong ``years`` ({học vụ: năm}) và đúng năm của lần xét, hoặc chính lần xét này
    đang lưu số của nó (``saved``: học vụ vừa bị dời năm); không thì lưu theo tên."""
    by_academic_info, by_label = dict(caps), []
    for line in paper_only:
        ai = line.offering_academic_info_id
        if ai in years and (years[ai] == year or ai in saved):
            by_academic_info[ai] = line.max_admissions
        else:
            by_label.append((line.major_label, line.max_admissions))
    return review_repo.SessionCaps(by_academic_info, tuple(by_label))


async def replace_caps(
    db: AsyncSession,
    session_id: int,
    *,
    version: int,
    caps: Sequence[Tuple[int, int]],
    paper_only: Sequence[PaperLine],
    actor_user_id: int,
) -> Tuple[Dict[str, Any], member_service.AfterCommit]:
    """Thay TOÀN BỘ số trên giấy (hai danh sách rỗng = xoá hết); ``version`` + 1. Lỗi đúng thứ tự: 400 ``review_cap_duplicate`` → 404 → 409
    phạm vi → 409 không còn nháp → 409 ``REVIEW_SESSION_STALE`` → 400 ``review_cap_bad_member`` (``caps`` có học vụ mà cổng nhập điểm sàn
    không nhận; đọc dưới khoá năm)."""
    origins = [p.offering_academic_info_id for p in paper_only if p.offering_academic_info_id is not None]
    twice, rows_twice = duplicate_caps([*(ai for ai, _ in caps), *origins], [p.major_label for p in paper_only])
    if twice or rows_twice:
        raise errors.review_cap_duplicate(twice, rows_twice)
    year, session = await member_service._locked_list_session(db, session_id, review_service.ACTION_EDIT_CAPS)
    member_service._check_version(session, version)
    sid = int(session.id)
    wanted = dict(caps)
    infos = {int(r.id): r for r in await review_repo.read_academic_info_years(db, [*wanted, *origins])}
    rejected = {ai for ai in wanted if ai not in infos or not review_service.floor_member_accepted(infos[ai], year)}
    if rejected:
        raise errors.review_cap_bad_member(rejected, year)
    old = (await review_repo.caps_by_session(db, [sid])).get(sid, review_repo.NO_SESSION_CAPS)
    years = {ai: int(r.academic_year) for ai, r in infos.items()}
    new = _caps_to_store(wanted, paper_only, years=years, year=year, saved=old.by_academic_info.keys())
    await review_repo.delete_caps(db, sid)
    await review_repo.insert_caps(
        db,
        session_id=sid,
        by_academic_info=sorted(new.by_academic_info.items()),
        by_label=new.by_label,
        updated_by_user_id=actor_user_id,
    )
    old_version = int(session.version)  # chụp TRƯỚC ``update_session`` (câu UPDATE ORM ghi giá trị mới vào chính đối tượng này)
    new_version = await member_service._bump_version(db, sid, old_version)
    await review_service._audit(
        db,
        sid,
        AUDIT_ACTION_CAPS_REPLACED,
        actor_user_id,
        old_value={"version": old_version, **_caps_json(old)},
        new_value={"version": new_version, **_caps_json(new)},
    )
    await db.refresh(session)
    out = caps_out(session, await read_paper(db, session, whole_year=True))
    log.info("admission_review_caps_replaced", session_id=sid, version=new_version, cap_count=len(new.by_academic_info),
             paper_only_count=len(new.by_label), actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ dấu "đưa nhầm" ═══════════════════════════════════════════
async def correct_removal_mark(
    db: AsyncSession,
    session_id: int,
    member_id: int,
    *,
    as_mistake: bool,
    reason: str,
    version: int,
    actor_user_id: int,
) -> Tuple[Dict[str, Any], member_service.AfterCommit]:
    """Sửa dấu "đưa nhầm" của một lần bỏ; ``version`` + 1. Dòng không thuộc lần xét ⇒ 404; em đang có trong danh sách, hoặc không phải lần bỏ
    gần nhất của em ⇒ 409 ``MEMBER_MARK_NOT_LATEST``; trùng dấu đang có ⇒ 400 ``member_mark_unchanged``. KHÔNG hỏi năm hay trạng thái hồ sơ:
    dấu chỉ đổi cách đếm ở lần xét này, và em đã sang năm khác vẫn phải sửa được, không thì tổng số em lệch mãi."""
    _, session = await member_service._locked_list_session(db, session_id, review_service.ACTION_EDIT_MEMBERS)
    member_service._check_version(session, version)
    sid = int(session.id)
    lines = [member_line(r) for r in await member_repo.member_lines(db, sid)]
    line = next((m for m in lines if m.member_id == int(member_id)), None)
    if line is None:
        raise errors.review_member_not_found()
    if not line.removed or latest_lines(lines)[line.profile_id] != line:
        raise errors.member_mark_not_latest()
    if line.as_mistake == bool(as_mistake):
        raise errors.member_mark_unchanged()
    if await member_repo.set_removed_as_mistake(db, line.member_id, as_mistake) != 1:
        raise errors.member_mark_not_latest()
    old_version = int(session.version)  # chụp TRƯỚC ``update_session``
    new_version = await member_service._bump_version(db, sid, old_version)
    who = {"member_id": line.member_id, "profile_id": line.profile_id}
    await review_service._audit(
        db,
        sid,
        AUDIT_ACTION_MEMBER_MARK_CORRECTED,
        actor_user_id,
        old_value={"version": old_version, **who, "as_mistake": line.as_mistake},
        new_value={"version": new_version, **who, "as_mistake": bool(as_mistake)},
        reason=reason,
    )
    await db.refresh(session)
    out = await review_service.build_session_out(db, session, can_manage=True)
    log.info("admission_review_member_mark_corrected", session_id=sid, version=new_version, member_id=line.member_id,
             profile_id=line.profile_id, as_mistake=bool(as_mistake), actor_id=actor_user_id)
    return out, None
