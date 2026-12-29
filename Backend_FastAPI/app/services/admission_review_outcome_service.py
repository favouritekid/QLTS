# app/services/admission_review_outcome_service.py
"""S2 — bảng tổng của lần xét theo danh sách: bao nhiêu em trúng, bị loại, chưa có kết quả; từng ngành, nhóm, đường xét còn bao nhiêu chỗ;
và mọi điều còn vướng trước khi khoá được. Chỉ đọc. Luật ở ``admission_review_outcome`` và ``admission_review_session_outcome``; ở đây nạp
số trong MỘT ảnh chụp (``db`` là ``admission_review_service.read_snapshot``) rồi gọi.

Số câu đọc không theo số em, chỉ theo số nhóm ngành mà danh sách chạm tới (mỗi nhóm một câu đếm).

Lượt kiểm đã cũ, hoặc chưa kiểm ⇒ không em nào có kết quả: số trúng của một lượt cũ trông y như số thật mà không khoá được. Lần xét không còn
nháp ⇒ không nêu điều vướng: không ai còn sửa được gì ở nó.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admission_quota_table import QUOTA_TABLE_LOCKED
from app.models.admission_review import REVIEW_SESSION_DRAFT
from app.repositories import admission_review_load_repository as load_repo
from app.repositories import admission_review_member_repository as member_repo
from app.repositories import admission_review_repository as review_repo
from app.services import admission_review_caps_service as caps_service
from app.services import admission_review_member_service as member_service
from app.services import admission_review_selection_service as selection_service
from app.services import admission_review_service as review_service
from app.services import quota_occupancy_service as occupancy
from app.services.admission_review_loader import read_group_of
from app.services.admission_review_majors import major_order, major_out, major_refs, major_text
from app.services.admission_review_member_view import profile_code
from app.services.admission_review_outcome import (
    BLOCK_OCCUPANTS_MAJOR_UNCLEAR,
    BLOCK_RUN_MISSING,
    BLOCK_RUN_OUTDATED,
    BLOCKER_BY_CODE,
    OutcomeRow,
    ProfileOutcome,
)
from app.services.admission_review_outcome_text import STEP_NOT_AVAILABLE, blocker_text, claimed_majors_text
from app.services.admission_review_reason_catalog import OWNER_GROUP_LABELS
from app.services.admission_review_session_outcome import (
    MajorTally,
    SeatUse,
    SessionBlocker,
    SessionFacts,
    SessionOutcome,
    session_outcome,
)


@dataclass(frozen=True)
class _Seats:
    """Chỗ đã dùng TRƯỚC khi tính em của lần này, ở mọi ô mà danh sách chạm tới; kèm tên của nhóm và đường xét."""

    majors: Mapping[int, SeatUse]
    group_rows: Sequence[Any]
    group_used: Mapping[int, Mapping[str, int]]
    group_of_major: Mapping[int, int]
    paths: Mapping[int, SeatUse]
    path_names: Mapping[int, Optional[str]]
    path_majors: Mapping[int, int]

    @property
    def groups(self) -> Dict[int, SeatUse]:
        return {int(g.id): SeatUse(int(g.ceiling), self.group_used[int(g.id)]["used"]) for g in self.group_rows}


async def _read_seats(
    db: AsyncSession, academic_year: int, board: caps_service.PaperBoard, outcomes: Mapping[int, ProfileOutcome]
) -> _Seats:
    used = await occupancy.count_by_academic_infos(db, academic_info_ids=sorted(board.major_rows))
    group_of = await read_group_of(db, academic_year)
    touched = {group_of[ai] for ai in board.major_rows if ai in group_of}
    group_rows = [g for g in await load_repo.read_groups(db, academic_year) if int(g.id) in touched]
    path_majors = {
        r.final_choice.admission_path_id: r.final_choice.offering_academic_info_id
        for r in outcomes.values()
        if r.final_choice is not None
    }
    path_rows = {int(p.id): p for p in await review_repo.read_paths(db, path_majors)}
    path_used = await occupancy.count_admitted_by_path(db, sorted(path_majors))
    return _Seats(
        majors={ai: SeatUse(r.annual_admission_quota, used[ai]["used"]) for ai, r in board.major_rows.items()},
        group_rows=group_rows,
        group_used={int(g.id): await occupancy.count_by_group(db, group_id=int(g.id)) for g in group_rows},
        group_of_major=group_of,
        paths={
            p: SeatUse(path_rows[p].admit_quota if p in path_rows else None, path_used[p]) for p in sorted(path_majors)
        },
        path_names={p: path_rows[p].display_name if p in path_rows else None for p in path_majors},
        path_majors=path_majors,
    )


# ═══════════════════════════════════════════ khuôn phản hồi ═══════════════════════════════════════════
def _majors_out(board: caps_service.PaperBoard, seats: _Seats, result: SessionOutcome) -> List[Dict[str, Any]]:
    """Mỗi ngành mà cổng nhập điểm sàn nhận và có em trong danh sách, em đã bỏ, hoặc số trên giấy. Em ở ngành khác, hoặc không có nguyện vọng
    nào, nằm ở hàng gộp ``other_on_paper`` và các số tổng."""
    tallies = {t.offering_academic_info_id: t for t in result.majors}
    compared = {m.offering_academic_info_id: m for m in board.comparison.majors}
    out = []
    for ref in sorted((board.majors[ai] for ai in board.accepted if ai in tallies or ai in compared), key=major_order):
        ai = ref.offering_academic_info_id
        tally, line, use = tallies.get(ai, MajorTally(ai)), compared.get(ai), seats.majors[ai]
        out.append(
            {
                **major_out(ref),
                "admitted": tally.admitted,
                "excluded": tally.excluded,
                "undecided": tally.undecided,
                "in_list": line.in_list if line is not None else 0,
                "removed_counted": line.removed_counted if line is not None else 0,
                "session_cap": board.caps.by_academic_info.get(ai),
                "cap_differs": line is not None and line.differs,
                "annual_admission_quota": use.limit,
                "used": use.used,
                "seats_left": max(use.limit - use.used, 0) if use.limit is not None else None,
                "tie_seats_left": tally.tie_seats_left,
            }
        )
    return out


def _groups_out(seats: _Seats, result: SessionOutcome, *, open_session: bool) -> List[Dict[str, Any]]:
    out = []
    for g in seats.group_rows:
        used, admitted = seats.group_used[int(g.id)], result.group_admitted.get(int(g.id), 0)
        out.append(
            {
                "group_id": int(g.id),
                "code": g.code,
                "name": g.name,
                "ceiling": int(g.ceiling),
                "used": used["used"],
                "held": used["held"],
                "admitted": admitted,
                "would_exceed": open_session and occupancy.group_over_ceiling(used["used"], admitted, int(g.ceiling)),
            }
        )
    return out


def _paths_out(
    board: caps_service.PaperBoard, seats: _Seats, result: SessionOutcome, *, open_session: bool
) -> List[Dict[str, Any]]:
    out = []
    for path_id, use in seats.paths.items():
        admitted = result.path_admitted.get(path_id, 0)
        out.append(
            {
                "admission_path_id": path_id,
                "name": seats.path_names[path_id],
                "major": major_out(board.majors[seats.path_majors[path_id]]),
                "quota": use.limit,
                "used": use.used,
                "admitted": admitted,
                "would_exceed": open_session and use.limit is not None and use.used + admitted > use.limit,
            }
        )
    return sorted(
        out,
        key=lambda p: (major_order(board.majors[p["major"]["offering_academic_info_id"]]), p["admission_path_id"]),
    )


async def _claimed_majors(db: AsyncSession, profile_ids: Sequence[int]) -> Dict[int, Optional[str]]:
    """{hồ sơ: câu nói em đang ghi những ngành nào} của các em chưa rõ ngành; em không còn ghi ngành nào thì vắng."""
    claims = await occupancy.major_claims(db, profile_ids)
    if not claims:
        return {}
    rows = await review_repo.read_major_rows(db, {ai for ais in claims.values() for ai in ais})
    refs, years = major_refs(rows), {int(r.id): int(r.academic_year) for r in rows}
    return {pid: claimed_majors_text([(refs[ai], years[ai]) for ai in ais]) for pid, ais in claims.items()}


def _blocker_out(
    blocker: SessionBlocker,
    board: caps_service.PaperBoard,
    seats: _Seats,
    codes: Mapping[int, str],
    notes: Mapping[int, Optional[str]],
) -> Dict[str, Any]:
    major = blocker.offering_academic_info_id
    return {
        "code": blocker.code,
        "question": blocker.question,
        "cause": blocker.cause,
        "major": major_out(board.majors[major]) if major is not None else None,
        "group_id": blocker.group_id,
        "blocks_proposal": blocker.blocks_proposal,
        "blocks_lock": blocker.blocks_lock,
        "owner_group": blocker.owner_group,
        "owner_group_label": OWNER_GROUP_LABELS[blocker.owner_group],
        "text": blocker_text(
            blocker,
            majors=board.majors,
            group_names={int(g.id): g.name for g in seats.group_rows},
            path_names={
                p: name or "ngành " + major_text(board.majors[seats.path_majors[p]])
                for p, name in seats.path_names.items()
            },
        ),
        "next_step": BLOCKER_BY_CODE[blocker.code].next_step,
        "profiles": [
            {"profile_id": pid, "profile_code": codes[pid], "note": notes.get(pid)} for pid in blocker.profile_ids
        ],
    }


async def get_outcome(
    db: AsyncSession, session_id: int, *, scope_kinds: Sequence[str], can_manage: bool
) -> Dict[str, Any]:
    """``OutcomeOut``. Ban thư ký và Admin xem được; người gọi không thấy lần xét ⇒ 404."""
    session = await member_service._list_session(db, session_id, scope_kinds=scope_kinds)
    sid, year = int(session.id), int(session.academic_year)
    open_session = session.status == REVIEW_SESSION_DRAFT
    quota_table = await review_service.quota_table_state(db, year)
    current = await review_service.session_inputs_of(db, session, quota_table=quota_table)
    run = await member_service._latest_done_run(db, sid)
    state = member_service.run_state(session, run, current)

    rows: Dict[int, OutcomeRow] = {}
    outcomes: Dict[int, ProfileOutcome] = {}
    if state.usable:
        rows = {pid: member_service.outcome_row(r) for pid, r in (await member_repo.result_rows(db, run.id)).items()}
        outcomes = await selection_service.read_profile_outcomes(db, session, rows, current=current)
    in_rows: FrozenSet[int] = frozenset(
        c.offering_academic_info_id
        for row in rows.values()
        for c in row.choices
        if c.offering_academic_info_id is not None
    )
    board = await caps_service.read_paper(db, session, other_majors=in_rows)
    seats = await _read_seats(db, year, board, outcomes)
    unclear = await occupancy.unclear_major_occupants(db, academic_year=year) if open_session else []

    result = session_outcome(
        SessionFacts(
            run_blocker=None if state.usable else BLOCK_RUN_MISSING if run is None else BLOCK_RUN_OUTDATED,
            quota_table_locked=quota_table["status"] == QUOTA_TABLE_LOCKED,
            first_choices={
                pid: line.first_choice_academic_info_id for pid, line in board.lines.items() if not line.removed
            },
            paper=board.comparison,
            session_caps=board.caps.by_academic_info,
            accepted_majors=board.accepted,
            rows=rows,
            outcomes=outcomes,
            majors=seats.majors,
            groups=seats.groups,
            paths=seats.paths,
            group_of_major=seats.group_of_major,
            unclear_occupants=tuple((u.profile_id, u.cause) for u in unclear),
        )
    )
    # Em chưa rõ ngành có thể không nằm trong danh sách này: mã hồ sơ ghép từ năm của chính hồ sơ.
    people = await member_repo.read_profiles(db, [u.profile_id for u in unclear])
    outside = {pid: profile_code(p.academic_year, pid) for pid, p in people.items()}
    claimed = await _claimed_majors(db, list(people))
    listed = {pid: profile_code(year, pid) for pid in board.lines}
    return {
        "session_id": sid,
        "session_version": int(session.version),
        "status": session.status,
        "run": member_service.run_ref(run),
        "run_usable": state.usable,
        "totals": caps_service.totals_out(board.comparison),
        "admitted": result.admitted,
        "excluded": result.excluded,
        "undecided": result.undecided,
        "majors": _majors_out(board, seats, result),
        "other_on_paper": caps_service.other_on_paper_out(board.comparison.other),
        "groups": _groups_out(seats, result, open_session=open_session),
        "paths": _paths_out(board, seats, result, open_session=open_session),
        "blockers": [
            _blocker_out(b, board, seats, *((outside, claimed) if b.code == BLOCK_OCCUPANTS_MAJOR_UNCLEAR else (listed, {})))
            for b in (result.blockers if open_session else ())
        ],
        "proposal": None,
        "lock": None,
        "can_propose": False,
        "propose_blocked_text": STEP_NOT_AVAILABLE,
        "can_lock": False,
        "lock_blocked_text": STEP_NOT_AVAILABLE,
        "available_actions": review_service.session_actions(
            session.status, scope_kind=session.scope_kind, can_manage=can_manage, is_secretary=True
        ),
    }
