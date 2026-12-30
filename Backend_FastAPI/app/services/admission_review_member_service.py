# app/services/admission_review_member_service.py
"""S1 "lần xét theo danh sách" — dịch vụ của M1–M7 (hợp đồng API S1 §4): bảng kiểm, chi tiết, tệp XLSX, xem trước danh sách dán, thêm,
bỏ, sửa Quyết định cũ. Dịch vụ thuần: không import FastAPI, ném lỗi miền (``admission_review_errors``), chỉ ``flush`` — router commit.

Đọc (M1–M3): kết quả từng em, số đếm, bộ lọc và dòng xuất đều do ``admission_review_member_view`` tính trên CÙNG một bảng
(:func:`_load_board`), trong MỘT ảnh chụp (``db`` của ba hàm ấy là :func:`admission_review_service.read_snapshot`). Số câu đọc cố định,
không theo số em.

Ghi (M5–M7) — thứ tự kiểm (hợp đồng §5): có lần xét (404) → đúng phạm vi → còn nháp → ``version`` (M7: giá trị đang thấy) → nội dung.
Thứ tự khoá: năm (chia sẻ) → dòng lần xét ``FOR UPDATE`` (:func:`admission_review_service._locked_session` — MỘT chỗ khoá với E4 / E5)
→ hồ sơ theo id tăng. Không khoá bảng tiền. Thêm / bỏ em tăng ``version``; sửa Quyết định cũ thì KHÔNG (không phải đầu vào của máy
xét — tăng thì sửa một lỗi gõ sẽ làm lượt kiểm và lựa chọn hết hiệu lực).

S1 không đề xuất, không khoá danh sách, không giữ chỗ, không đổi trạng thái hồ sơ.

Dữ liệu cá nhân: số CCCD chỉ đi qua :func:`preview_members` trong bộ nhớ — không vào log, vết, câu lỗi, phản hồi. Vết và log chỉ id, số
đếm, mã; lý do bỏ em nằm ở cột ``remove_reason``. Chữ của ô tìm (người dùng có thể dán nhầm số CCCD) chỉ đi trong THÂN của route tìm:
không lên URL, không vào log, không vào phản hồi, và không có mặt ở M3 — tệp tải về chỉ lọc theo kết quả và nhóm xử lý.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import models
from app.models.admission_review import (
    REVIEW_SCOPE_KINDS,
    REVIEW_SCOPE_LIST,
    REVIEW_SESSION_CANCELLED,
    REVIEW_SESSION_DRAFT,
)
from app.models.admission_review_member import REVIEW_MEMBER_LIMIT
from app.repositories import admission_review_member_repository as repo
from app.repositories import admission_review_repository as review_repo
from app.repositories import admission_review_selection_repository as selection_repo
from app.services import admission_review_decision_view as decision_view
from app.services import admission_review_errors as errors
from app.services import admission_review_member_export as member_export
from app.services import admission_review_member_view as view
from app.services import admission_review_reason_catalog as catalog
from app.services import admission_review_selection_service as selection_service
from app.services import admission_review_service as review_service
from app.services import council_candidate_service as candidate_service
from app.services.admission_review_answers import SelectionChain
from app.services.admission_review_majors import major_refs
from app.services.admission_review_outcome import OutcomeRow, ProfileOutcome, profile_outcome, row_from_columns
from app.services.admission_review_rules import input_outdated as rules_input_outdated
from app.services.admission_review_rules import rule_outdated as rules_rule_outdated
from app.utils.exceptions import ServiceError

log = structlog.get_logger(__name__)

AfterCommit = Optional[Callable[[], Awaitable[None]]]

AUDIT_ACTION_MEMBERS_ADDED = "members_added"
AUDIT_ACTION_MEMBER_REMOVED = "member_removed"
AUDIT_ACTION_OLD_DECISION_CHANGED = "old_decision_changed"
AUDIT_ACTION_MEMBERS_EXPORTED = "members_exported"

#: ``(câu cho người kiểm lại được, câu chỉ nêu sự thật)`` — vế sau cho Ban thư ký (chỉ xem) và khi danh sách không còn em nào để kiểm
#: (:func:`_stale_text`).
NOTICE_INPUT_OUTDATED = (
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Cần kiểm lại để cập nhật kết quả.",
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm.",
)
NOTICE_RULE_OUTDATED = (
    "Luật xét đã đổi sau lần kiểm. Cần kiểm lại để cập nhật kết quả.",
    "Luật xét đã đổi sau lần kiểm.",
)

#: Vì sao chưa chọn, chưa điều chỉnh được ở chi tiết một em khi lượt kiểm đã cũ: ``(câu cho người kiểm lại được, câu cho người phải chờ)``.
DECISION_BLOCKED_INPUT_OUTDATED = (
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Kiểm lại rồi mới chọn được.",
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Chờ Admin kiểm lại rồi mới chọn được.",
)
DECISION_BLOCKED_RULE_OUTDATED = (
    "Luật xét đã đổi sau lần kiểm. Kiểm lại rồi mới chọn được.",
    "Luật xét đã đổi sau lần kiểm. Chờ Admin kiểm lại rồi mới chọn được.",
)

EXPORT_BLOCKED_CANCELLED = "Lần xét đã huỷ, không tải được bảng kiểm."
EXPORT_BLOCKED_EMPTY = "Danh sách chưa có em nào."
EXPORT_BLOCKED_NOT_CHECKED = "Chưa kiểm hồ sơ lần nào. Kiểm xong mới tải được."
EXPORT_BLOCKED_INPUT_OUTDATED = (
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Cần kiểm lại mới tải được.",
    "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm nên chưa tải được.",
)
EXPORT_BLOCKED_RULE_OUTDATED = (
    "Luật xét đã đổi sau lần kiểm. Cần kiểm lại mới tải được.",
    "Luật xét đã đổi sau lần kiểm nên chưa tải được.",
)

# ── dòng của danh sách dán / danh sách thêm (hợp đồng §4 M4, M5) ────────────────────────────────────────────────────────
LINE_BAD_FORMAT = "bad_format"
LINE_DUPLICATE = "duplicate"
LINE_NOT_FOUND = "not_found"
LINE_WRONG_YEAR = "wrong_year"
LINE_MULTIPLE_PROFILES = "multiple_profiles"
LINE_ALREADY_MEMBER = "already_member"
LINE_IN_OTHER_DRAFT_LIST = "in_other_draft_list"
LINE_MESSAGES: Mapping[str, str] = {
    LINE_BAD_FORMAT: "Số CCCD không đúng dạng (phải đủ 9 hoặc 12 chữ số).",
    LINE_DUPLICATE: "Trùng với một dòng phía trên.",
    LINE_NOT_FOUND: "Không tìm thấy hồ sơ có số CCCD này.",
    LINE_WRONG_YEAR: "Có hồ sơ nhưng thuộc năm tuyển sinh khác.",
    LINE_MULTIPLE_PROFILES: "Số CCCD này khớp nhiều hồ sơ trong năm; Admin kiểm tra trước.",
    LINE_ALREADY_MEMBER: "Em đã có trong danh sách.",
    LINE_IN_OTHER_DRAFT_LIST: "Em đang ở một lần xét theo danh sách khác còn nháp.",
}
#: Mã lỗi từng dòng của ``council_candidate_service.codes_to_ids`` ⇒ mã của M4. ``khong_khop`` xét thêm "có hồ sơ ở năm khác".
_LINE_ERROR_BY_CODE_ERROR: Mapping[str, str] = {
    candidate_service.CODE_ERROR_NOT_STRING: LINE_BAD_FORMAT,
    candidate_service.CODE_ERROR_EMPTY: LINE_BAD_FORMAT,
    candidate_service.CODE_ERROR_ODD_CHARACTER: LINE_BAD_FORMAT,
    candidate_service.CODE_ERROR_BAD_FORMAT: LINE_BAD_FORMAT,
    candidate_service.CODE_ERROR_DUPLICATE: LINE_DUPLICATE,
    candidate_service.CODE_ERROR_NO_MATCH: LINE_NOT_FOUND,
    candidate_service.CODE_ERROR_MULTIPLE_PROFILES: LINE_MULTIPLE_PROFILES,
}


# ═══════════════════════════════════════════ cổng chung ═══════════════════════════════════════════
def _require_list_scope(session: Any) -> None:
    if session.scope_kind != REVIEW_SCOPE_LIST:
        raise errors.review_scope_not_list()


async def _list_session(
    db: AsyncSession, session_id: int, *, scope_kinds: Sequence[str]
) -> models.AdmissionReviewSession:
    """Lần xét theo danh sách mà người gọi thấy được (đọc, không khoá). Phạm vi người gọi không thấy ⇒ 404 như không có."""
    session = await review_service.session_or_404(db, session_id, scope_kinds=scope_kinds)
    _require_list_scope(session)
    return session


async def _locked_list_session(
    db: AsyncSession, session_id: int, action: str
) -> Tuple[int, models.AdmissionReviewSession]:
    """Khoá năm + dòng lần xét rồi kiểm phạm vi và trạng thái nháp — cổng chung của M5–M7."""
    year, session = await review_service._locked_session(db, session_id)
    _require_list_scope(session)
    review_service.require_session_action(session.status, action, session.scope_kind)
    return year, session


def _check_version(session: Any, version: int) -> None:
    if int(session.version) != int(version):
        raise errors.review_session_stale(int(session.version))


# ═══════════════════════════════════════════ M1 / M2 / M3 — bảng kiểm ═══════════════════════════════════════════
@dataclass(frozen=True)
class RunState:
    """Lượt kiểm XONG mới nhất của lần xét, đặt cạnh số liệu vào và bộ luật hiện tại."""

    run: Optional[Any]
    input_outdated: bool
    rule_outdated: bool

    @property
    def usable(self) -> bool:
        """Có lượt, và kết quả của nó còn đúng với danh sách, điểm sàn, số tối đa, bảng chỉ tiêu và luật hiện tại."""
        return self.run is not None and not self.input_outdated and not self.rule_outdated


def run_state(session: Any, run: Optional[Any], current: Any) -> RunState:
    """``current`` = số liệu vào hiện tại (``admission_review_service.session_inputs_of``); chưa có lượt nào thì không cần."""
    if run is None:
        return RunState(None, False, False)
    return RunState(
        run, rules_input_outdated(run.inputs, current), rules_rule_outdated(run.rule_version, session.scope_kind)
    )


@dataclass(frozen=True)
class MemberBoard:
    """Cả bảng kiểm của một lần xét: em đang có × dòng của lượt xong mới nhất."""

    session: Any
    state: RunState
    items: Tuple[Mapping[str, Any], ...]
    #: Người đang xem kiểm lại được không: có quyền chạy kiểm VÀ danh sách còn em (giao diện khoá nút khi danh sách rỗng).
    can_recheck: bool


def _allows(session: Any, action: str, can_manage: bool) -> bool:
    return action in review_service.session_actions(
        session.status, scope_kind=session.scope_kind, can_manage=can_manage, is_secretary=True
    )


async def _latest_done_run(db: AsyncSession, session_id: int) -> Optional[Any]:
    run_id = (await review_repo.latest_done_run_ids(db, [session_id])).get(int(session_id))
    return await review_repo.get_run(db, session_id, run_id) if run_id is not None else None


async def _inputs_and_other_drafts(db: AsyncSession, session: Any) -> Tuple[Any, FrozenSet[int]]:
    """Đầu vào hiện tại của lần xét + hồ sơ đang được xếp ở danh sách nháp khác, đều đọc LÚC XEM."""
    quota_table = await review_service.quota_table_state(db, int(session.academic_year))
    return await review_service.read_inputs_and_other_drafts(db, session, quota_table=quota_table)


async def _member_views(
    db: AsyncSession,
    session: Any,
    members: Sequence[Any],
    rows: Mapping[int, Any],
    *,
    elsewhere: FrozenSet[int],
    can_manage: bool,
    outcomes: Mapping[int, ProfileOutcome],
) -> Tuple[Mapping[str, Any], ...]:
    shown = [rows[int(m.profile_id)] for m in members if int(m.profile_id) in rows]
    names = await repo.document_type_names(db, view.document_codes(shown))
    can_remove = _allows(session, review_service.ACTION_EDIT_MEMBERS, can_manage)
    views = [
        view.member_view(
            m,
            rows.get(int(m.profile_id)),
            document_names=names,
            can_remove=can_remove,
            in_other_draft=int(m.profile_id) in elsewhere,
            session_status=str(session.status),
            outcome=outcomes.get(int(m.profile_id)),
        )
        for m in members
    ]
    unknown = sorted({c for v in views for c in v.unknown_codes})
    if unknown:
        log.warning("admission_review_unknown_reason_code", session_id=int(session.id), reason_codes=unknown)
    return tuple(v.item for v in views)


def outcome_row(row: Any) -> OutcomeRow:
    """Dòng kiểm đọc ở :func:`admission_review_member_repository.result_rows`, dưới dạng mà luật kết quả cuối đọc."""
    return row_from_columns(selection_repo.outcome_columns(row))


async def _load_board(db: AsyncSession, session: models.AdmissionReviewSession, *, can_manage: bool) -> MemberBoard:
    """Cột "Kết quả cuối" chỉ có khi lượt kiểm còn dùng được: trúng, loại tính trên một lượt đã cũ là con số không khoá được."""
    sid = int(session.id)
    members = await repo.list_members(db, sid)
    run = await _latest_done_run(db, sid)
    current, elsewhere = await _inputs_and_other_drafts(db, session) if run is not None else (None, frozenset())
    state = run_state(session, run, current)
    rows = await repo.result_rows(db, run.id) if run is not None else {}
    outcomes: Mapping[int, ProfileOutcome] = {}
    if state.usable:
        outcomes = await selection_service.read_profile_outcomes(
            db, session, {pid: outcome_row(row) for pid, row in rows.items()}, current=current
        )
    return MemberBoard(
        session=session,
        state=state,
        items=await _member_views(
            db, session, members, rows, elsewhere=elsewhere, can_manage=can_manage, outcomes=outcomes
        ),
        can_recheck=bool(members) and _allows(session, review_service.ACTION_RUN_EVALUATE, can_manage),
    )


def run_ref(run: Optional[Any]) -> Optional[Dict[str, Any]]:
    return None if run is None else {"id": int(run.id), "finished_at": run.finished_at}


def _stale_text(board: MemberBoard, input_texts: Tuple[str, str], rule_texts: Tuple[str, str]) -> Optional[str]:
    """Câu "kết quả đã cũ" (đầu vào trước, luật sau) đúng với người đọc: người không kiểm lại được thì chỉ nhận vế nêu sự thật."""
    if not board.state.input_outdated and not board.state.rule_outdated:
        return None
    act, fact = input_texts if board.state.input_outdated else rule_texts
    return act if board.can_recheck else fact


def board_notice(board: MemberBoard) -> Optional[str]:
    """Câu băng cảnh báo. Lần xét đã khoá (kết quả đứng yên) hoặc đã huỷ ⇒ không băng."""
    if board.session.status != REVIEW_SESSION_DRAFT:
        return None
    return _stale_text(board, NOTICE_INPUT_OUTDATED, NOTICE_RULE_OUTDATED)


def export_blocked_text(board: MemberBoard) -> Optional[str]:
    """Vì sao chưa tải được; ``None`` = tải được. MỘT nguồn cho ``can_export`` của M1 và cổng 409 của M3. Lần xét ĐANG KHOÁ vẫn tải được và
    không bị báo cũ: kết quả đã đứng yên, đòi kiểm lại là đòi việc không làm được."""
    if board.session.status == REVIEW_SESSION_CANCELLED:
        return EXPORT_BLOCKED_CANCELLED
    if not board.items:
        return EXPORT_BLOCKED_EMPTY
    if board.state.run is None:
        return EXPORT_BLOCKED_NOT_CHECKED
    if board.session.status != REVIEW_SESSION_DRAFT:
        return None
    return _stale_text(board, EXPORT_BLOCKED_INPUT_OUTDATED, EXPORT_BLOCKED_RULE_OUTDATED)


async def list_members(
    db: AsyncSession,
    session_id: int,
    *,
    scope_kinds: Sequence[str],
    can_manage: bool,
    result: Optional[str],
    owner_group: Optional[str],
    q: Optional[str],
    page: int,
    page_size: int,
) -> Dict[str, Any]:
    """M1 và route tìm — bảng kiểm theo danh sách. Số đếm trên CẢ danh sách; ``items`` theo bộ lọc, đúng thứ tự đã dán. ``q`` (họ tên
    hoặc mã hồ sơ) chỉ route tìm đưa vào; không ghi, không trả lại."""
    session = await _list_session(db, session_id, scope_kinds=scope_kinds)
    board = await _load_board(db, session, can_manage=can_manage)
    counts = view.result_counts(board.items)
    shown = view.filter_items(board.items, result=result, owner_group=owner_group, q=q)
    offset = review_service._offset(page, page_size)
    blocked = export_blocked_text(board)
    return {
        "session_id": int(session.id),
        "session_version": int(session.version),
        "run": run_ref(board.state.run),
        "input_outdated": board.state.input_outdated,
        "rule_outdated": board.state.rule_outdated,
        "notice": board_notice(board),
        "member_count": len(board.items),
        "member_limit": REVIEW_MEMBER_LIMIT,
        "removed_count": await repo.removed_profile_count(db, int(session.id)),
        "passed_total": (
            counts[catalog.RESULT_PASSED] + counts[catalog.RESULT_PASSED_WITH_WARNING]
            if board.state.usable
            else None
        ),
        "counts": counts,
        "owner_groups": view.owner_group_counts(board.items),
        "can_export": blocked is None,
        "export_blocked_text": blocked,
        **review_service._page(list(shown[offset : offset + page_size]), len(shown), page, page_size),
    }


def _decision_blocked_text(session: Any, state: RunState, *, can_recheck: bool) -> Optional[str]:
    """Vì sao lúc này không ai ghi được lựa chọn hay điều chỉnh nào cho em; ``None`` = ghi được. Cùng thứ tự với cổng ghi."""
    closed = view.closed_next_step(str(session.status))
    if closed is not None:
        return closed
    if not state.rule_outdated and not state.input_outdated:
        return None
    act, wait = DECISION_BLOCKED_RULE_OUTDATED if state.rule_outdated else DECISION_BLOCKED_INPUT_OUTDATED
    return act if can_recheck else wait


async def _member_decision(
    db: AsyncSession, session: Any, state: RunState, current: Any, row: OutcomeRow, *, can_manage: bool
) -> Tuple[Dict[str, Any], SelectionChain]:
    """Khối ``decision`` của em, kèm chuỗi lựa chọn đã đọc. Số câu đọc cố định, không theo số lần em được chọn lại."""
    history = await selection_repo.selection_history(db, int(session.id), row.profile_id)
    chains = await selection_service.read_chains(db, session, history, current=current)
    chain = chains.get(row.profile_id, SelectionChain())
    majors = major_refs(await review_repo.read_major_rows(db, decision_view.choice_major_ids(row)))
    decision = decision_view.member_decision(
        row,
        chain,
        run_id=int(state.run.id),
        results_current=state.usable,
        answer_views=selection_service.answer_views(history, chain),
        majors=majors,
        gate=decision_view.DecisionGate(
            can_answer=_allows(session, review_service.ACTION_SELECT, can_manage),
            can_adjust=_allows(session, review_service.ACTION_ADJUST, can_manage),
            blocked_text=_decision_blocked_text(
                session, state, can_recheck=_allows(session, review_service.ACTION_RUN_EVALUATE, can_manage)
            ),
            rule_outdated=state.rule_outdated,
        ),
    )
    return decision, chain


async def get_member_detail(
    db: AsyncSession, session_id: int, member_id: int, *, scope_kinds: Sequence[str], can_manage: bool
) -> Dict[str, Any]:
    """M2 — một em: mục của bảng kiểm + dòng kết quả đầy đủ (khuôn E9) + phần kết quả cuối (``decision``). Không thuộc lần xét, hoặc đã
    bỏ ⇒ 404 cùng thân. ``can_open_profile`` là câu hỏi về quyền ⇒ router thêm, hỏi ``deps.can_open_profile_page``."""
    session = await _list_session(db, session_id, scope_kinds=scope_kinds)
    member = await repo.get_member(db, int(session.id), member_id)
    if member is None:
        raise errors.review_member_not_found()
    run = await _latest_done_run(db, int(session.id))
    pid = int(member.profile_id)
    rows = await repo.result_rows(db, run.id, [pid]) if run is not None else {}
    current, elsewhere = await _inputs_and_other_drafts(db, session) if run is not None else (None, frozenset())
    state = run_state(session, run, current)
    row = rows.get(pid)
    decision, outcomes, people = None, {}, {}
    if row is not None:
        checked = outcome_row(row)
        decision, chain = await _member_decision(db, session, state, current, checked, can_manage=can_manage)
        outcomes = {pid: profile_outcome(checked, chain.answers)} if state.usable else {}
        people = await review_repo.read_profile_people(db, [pid])
    (item,) = await _member_views(
        db, session, [member], rows, elsewhere=elsewhere, can_manage=can_manage, outcomes=outcomes
    )
    return {
        "item": item,
        "run": run_ref(run),
        "input_outdated": state.input_outdated,
        "row": review_service.row_out(row, people.get(pid)) if row is not None else None,
        "decision": decision,
    }


async def export_members(
    db: AsyncSession,
    engine: AsyncEngine,
    session_id: int,
    *,
    scope_kinds: Sequence[str],
    can_manage: bool,
    result: Optional[str],
    owner_group: Optional[str],
    actor_user_id: int,
) -> Tuple[bytes, str]:
    """M3 — ``(nội dung XLSX, tên tệp)`` của bảng kiểm theo kết quả và nhóm xử lý (KHÔNG theo ô tìm). Bảng chưa kiểm / đã cũ / rỗng /
    lần xét đã huỷ ⇒ 409. Tải là một lần đọc dữ liệu cá nhân ⇒ ghi vết (router commit TRƯỚC khi trả tệp). Bảng đọc trong một ảnh chụp của
    ``engine``; ``db`` chỉ ghi vết."""
    async with review_service.read_snapshot(engine) as snapshot:
        session = await _list_session(snapshot, session_id, scope_kinds=scope_kinds)
        board = await _load_board(snapshot, session, can_manage=can_manage)
        rnd = (await review_repo.read_rounds(snapshot, [session.admission_round_id]))[int(session.admission_round_id)]
    blocked = export_blocked_text(board)
    if blocked is not None:
        raise errors.review_export_not_ready(blocked)
    items = view.filter_items(board.items, result=result, owner_group=owner_group)
    rows = view.export_rows(items, owner_group=owner_group)
    heading = [
        ("Lần xét số %d — năm %d — %s" % (session.seq_no, session.academic_year, rnd.round_name), None),
        ("Quyết định cũ", member_export.old_decision_text(review_service.old_decision_out(session))),
        ("Giờ kiểm", member_export.checked_at_text(board.state.run.id, board.state.run.finished_at)),
        ("Bộ lọc", member_export.filter_text(result=result, owner_group=owner_group)),
        (member_export.DISCLAIMER, None),
    ]
    content = await asyncio.to_thread(member_export.build_workbook, heading=heading, rows=rows)
    await review_service._audit(
        db,
        int(session.id),
        AUDIT_ACTION_MEMBERS_EXPORTED,
        actor_user_id,
        new_value={
            "run_id": int(board.state.run.id),
            "filters": {"result": result, "owner_group": owner_group},
            "member_count": len(items),
            "row_count": len(rows),
        },
    )
    log.info("admission_review_members_exported", session_id=int(session.id), run_id=int(board.state.run.id),
             member_count=len(items), row_count=len(rows), actor_id=actor_user_id)
    return content, member_export.export_filename(session.seq_no, session.academic_year)


# ═══════════════════════════════════════════ M4 — xem trước danh sách dán ═══════════════════════════════════════════
async def _classify_lines(
    db: AsyncSession, engine: AsyncEngine, session: models.AdmissionReviewSession, codes: Sequence[Any]
) -> Tuple[Dict[int, str], Dict[int, int]]:
    """``({số dòng: mã lỗi}, {số dòng: id hồ sơ})`` của danh sách dán — chưa xét "đã có trong danh sách". Luật dạng số, trùng, khớp
    hồ sơ dùng ĐÚNG ``council_candidate_service.codes_to_ids``. Lỗi CSDL không mang tham số (tham số là số CCCD)."""
    year = int(session.academic_year)
    pids, error_rows = await candidate_service.codes_to_ids(
        engine, codes, academic_year=year, all_units=True, only_unit_id=None, max_count=REVIEW_MEMBER_LIMIT
    )
    line_errors = {int(e["dong"]): _LINE_ERROR_BY_CODE_ERROR[e["ly_do"]] for e in error_rows}
    unmatched = {
        n: candidate_service.single_code_error(codes[n - 1])[0] for n, e in line_errors.items() if e == LINE_NOT_FOUND
    }
    try:
        for n in await repo.lines_in_other_year(db, unmatched, year):
            line_errors[n] = LINE_WRONG_YEAR
    except DBAPIError:
        raise ServiceError("Lỗi CSDL khi đối chiếu danh sách hồ sơ.") from None
    matched = [n for n in range(1, len(codes) + 1) if n not in line_errors]
    return line_errors, dict(zip(matched, pids, strict=True))


async def preview_members(
    db: AsyncSession, engine: AsyncEngine, session_id: int, *, codes: Sequence[Any]
) -> Dict[str, Any]:
    """M4 — đối chiếu danh sách số CCCD đã dán, KHÔNG ghi, không khoá. Phản hồi nêu số dòng, không lặp lại số CCCD. Kết quả chỉ để xem:
    M5 kiểm lại từng em dưới khoá."""
    session = await _list_session(db, session_id, scope_kinds=REVIEW_SCOPE_KINDS)  # M4 chỉ Admin
    review_service.require_session_action(session.status, review_service.ACTION_EDIT_MEMBERS, session.scope_kind)
    sid = int(session.id)
    line_errors, pid_by_line = await _classify_lines(db, engine, session, codes)
    members = set((await review_repo.active_member_ids(db, [sid])).get(sid, ()))
    elsewhere = set(await repo.profiles_in_other_draft_lists(db, sid, pid_by_line.values()))
    profiles = await repo.read_profiles(db, pid_by_line.values())
    rows: List[Dict[str, Any]] = []
    for n in range(1, len(codes) + 1):
        pid = pid_by_line.get(n)
        code = line_errors.get(n)
        status = "error" if code is not None else "ok"
        if pid is not None and pid in members:
            status, code = "error", LINE_ALREADY_MEMBER
        elif pid is not None and pid in elsewhere:
            status, code = "warning", LINE_IN_OTHER_DRAFT_LIST
        profile = profiles.get(pid) if pid is not None else None
        rows.append(
            {
                "line_no": n,
                "status": status,
                "error_code": code,
                "text": LINE_MESSAGES[code] if code is not None else None,
                "profile": (
                    {
                        "profile_id": int(profile.id),
                        "profile_code": view.profile_code(profile.academic_year, profile.id),
                        "full_name": profile.full_name or "",
                    }
                    if profile is not None
                    else None
                ),
            }
        )
    error_count = sum(r["status"] == "error" for r in rows)
    log.info("admission_review_members_previewed", session_id=sid, line_count=len(rows), error_count=error_count)
    return {
        "session_version": int(session.version),
        "member_count": len(members),
        "member_limit": REVIEW_MEMBER_LIMIT,
        "ok_count": len(rows) - error_count,
        "error_count": error_count,
        "can_confirm": bool(rows) and error_count == 0 and len(members) + len(rows) <= REVIEW_MEMBER_LIMIT,
        "rows": rows,
    }


# ═══════════════════════════════════════════ M5 — thêm ═══════════════════════════════════════════
def invalid_member_lines(
    profile_ids: Sequence[int], *, academic_year: int, profile_years: Mapping[int, Optional[int]], members: Sequence[int]
) -> List[Dict[str, Any]]:
    """Dòng sai của danh sách thêm (``line_no`` = vị trí trong ``profile_ids``, đếm từ 1); mỗi dòng MỘT lỗi, theo thứ tự: trùng dòng
    trên → không có hồ sơ → khác năm → đã có trong danh sách. Hàm thuần."""
    seen: set = set()
    current = set(members)
    out: List[Dict[str, Any]] = []
    for n, pid in enumerate(profile_ids, 1):
        if pid in seen:
            code = LINE_DUPLICATE
        elif pid not in profile_years:
            code = LINE_NOT_FOUND
        elif profile_years[pid] != int(academic_year):
            code = LINE_WRONG_YEAR
        elif pid in current:
            code = LINE_ALREADY_MEMBER
        else:
            code = None
        seen.add(pid)
        if code is not None:
            out.append({"line_no": n, "error_code": code, "text": LINE_MESSAGES[code]})
    return out


async def _bump_version(db: AsyncSession, session_id: int, old_version: int) -> int:
    new_version = int(old_version) + 1
    await review_repo.update_session(db, session_id, {"version": new_version})
    return new_version


async def add_members(
    db: AsyncSession, session_id: int, *, profile_ids: Sequence[int], version: int, actor_user_id: int
) -> Tuple[Dict[str, Any], AfterCommit]:
    """M5 — thêm CẢ LƯỢT hoặc không thêm em nào; ``version`` + 1. Kiểm lại từng em dưới khoá (không tin kết quả xem trước): khoá dòng
    lần xét rồi khoá hồ sơ theo id tăng ⇒ năm của hồ sơ đứng yên tới lúc commit; trần 1.000 đếm dưới khoá lần xét."""
    year, session = await _locked_list_session(db, session_id, review_service.ACTION_EDIT_MEMBERS)
    _check_version(session, version)
    sid = int(session.id)
    pids = [int(p) for p in profile_ids]
    members = (await review_repo.active_member_ids(db, [sid])).get(sid, [])
    invalid = invalid_member_lines(
        pids, academic_year=year, profile_years=await repo.lock_profile_years(db, pids), members=members
    )
    if invalid:
        raise errors.review_members_invalid(invalid)
    if len(members) + len(pids) > REVIEW_MEMBER_LIMIT:
        raise errors.review_member_limit(REVIEW_MEMBER_LIMIT, len(members))
    await repo.insert_members(
        db, session_id=sid, academic_year=year, profile_ids=pids, added_by_user_id=actor_user_id
    )
    old_version = int(session.version)  # chụp TRƯỚC ``update_session`` (câu UPDATE ORM ghi giá trị mới vào chính đối tượng này)
    new_version = await _bump_version(db, sid, old_version)
    await review_service._audit(
        db,
        sid,
        AUDIT_ACTION_MEMBERS_ADDED,
        actor_user_id,
        old_value={"version": old_version, "member_count": len(members)},
        new_value={"version": new_version, "member_count": len(members) + len(pids), "profile_ids": pids},
    )
    await db.refresh(session)
    out = await review_service.build_session_out(db, session, can_manage=True)
    log.info("admission_review_members_added", session_id=sid, version=new_version, added_count=len(pids),
             member_count=len(members) + len(pids), actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ M6 — bỏ ═══════════════════════════════════════════
async def remove_member(
    db: AsyncSession, session_id: int, member_id: int, *, reason: str, as_mistake: bool, version: int, actor_user_id: int
) -> Tuple[Dict[str, Any], AfterCommit]:
    """M6 — bỏ MỘT em (giữ dòng, điền ba cột bỏ và dấu "đưa nhầm"); ``version`` + 1. Em không thuộc lần xét, hoặc đã bỏ ⇒ 404. Lý do nằm ở
    cột ``remove_reason``; vết chỉ id, dấu và số đếm. ``as_mistake`` = em không có tên trên Quyết định cũ ⇒ không tính vào tổng số em."""
    _, session = await _locked_list_session(db, session_id, review_service.ACTION_EDIT_MEMBERS)
    _check_version(session, version)
    sid = int(session.id)
    member = await repo.get_member(db, sid, member_id)
    if member is None:
        raise errors.review_member_not_found()
    pid = int(member.profile_id)
    count = len((await review_repo.active_member_ids(db, [sid])).get(sid, []))
    removed = await repo.mark_removed(
        db, member_id, removed_by_user_id=actor_user_id, reason=reason, as_mistake=as_mistake
    )
    if removed != 1:
        raise errors.review_member_not_found()
    old_version = int(session.version)  # chụp TRƯỚC ``update_session``
    new_version = await _bump_version(db, sid, old_version)
    await review_service._audit(
        db,
        sid,
        AUDIT_ACTION_MEMBER_REMOVED,
        actor_user_id,
        old_value={"version": old_version, "member_count": count},
        new_value={
            "version": new_version,
            "member_count": count - 1,
            "member_id": int(member_id),
            "profile_id": pid,
            "as_mistake": bool(as_mistake),
        },
    )
    await db.refresh(session)
    out = await review_service.build_session_out(db, session, can_manage=True)
    log.info("admission_review_member_removed", session_id=sid, version=new_version, member_id=int(member_id),
             profile_id=pid, actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ M7 — Quyết định cũ ═══════════════════════════════════════════
async def set_old_decision(
    db: AsyncSession,
    session_id: int,
    *,
    number: Optional[str],
    signed_on: Optional[date],
    expected_number: Optional[str],
    expected_signed_on: Optional[date],
    actor_user_id: int,
) -> Tuple[Dict[str, Any], AfterCommit]:
    """M7 — gắn / sửa / gỡ số và ngày Quyết định cũ. KHÔNG tăng ``version``; chống ghi đè bằng giá trị người sửa đang thấy
    (``expected_*``). Gửi đúng giá trị đang lưu ⇒ không ghi gì."""
    _, session = await _locked_list_session(db, session_id, review_service.ACTION_EDIT_OLD_DECISION)
    stored = (session.old_decision_number, session.old_decision_date)
    if stored != (expected_number, expected_signed_on):
        raise errors.review_old_decision_changed()
    review_service.check_old_decision_pair(number, signed_on)
    sid = int(session.id)
    if stored != (number, signed_on):
        old_value = review_service.old_decision_audit(session)  # chụp TRƯỚC ``update_session``
        await review_repo.update_session(db, sid, {"old_decision_number": number, "old_decision_date": signed_on})
        await db.refresh(session)
        await review_service._audit(
            db,
            sid,
            AUDIT_ACTION_OLD_DECISION_CHANGED,
            actor_user_id,
            old_value={"old_decision": old_value},
            new_value={"old_decision": review_service.old_decision_audit(session)},
        )
        log.info("admission_review_old_decision_changed", session_id=sid, actor_id=actor_user_id)
    return await review_service.build_session_out(db, session, can_manage=True), None
