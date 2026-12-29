# app/services/admission_review_selection_service.py
"""GĐ2-C C2 — lựa chọn của Ban thư ký và điều chỉnh của Admin cho từng hồ sơ trong một lần xét NHÁP.

Nguồn: QĐB:12, QĐB:18; ĐT3 §3, §4 bước 3a, §11, T9, T16; thiết kế GĐ2-C 22-11 §2.2, §3.1, §4, §6 hàng C2; owner C2 22-11 (Ban
thư ký xem TOÀN TRƯỜNG — không lọc đơn vị), C5 22-11 (cờ "đang ngừng": ĐÚNG hai lựa chọn "Vẫn giữ" / "Loại khỏi lần này"), C6
22-11 ("Loại khỏi lần này" và "Chờ bổ sung" BẮT BUỘC lý do).

Luật (dịch vụ là lớp kiểm trước, trả lỗi rõ; bất biến CSDL ở trigger + CHECK):

* **Bốn đường ghi**: chọn (:func:`record_selection`), bỏ lựa chọn (:func:`clear_selection`), Admin điều chỉnh
  (:func:`record_adjustment`), bỏ điều chỉnh (:func:`clear_adjustment`). Cả bốn đi qua MỘT cổng (:func:`_open_target`) và MỘT chỗ chèn
  (:func:`_append`): mọi lần ghi của một em nối vào cùng một chuỗi, nên thiếu một phép kiểm ở một đường là hỏng cả ba đường kia. Hai đường
  "bỏ" không gửi lượt và mã băm (không dựa vào kết quả nào để quyết), nhưng vẫn qua cổng luật và cổng số liệu vào: dòng của chúng cũng
  ghi lượt mà nó dựa vào, và một dòng dựa vào lượt theo luật cũ sẽ bị đọc thành "ghi ở bản phần mềm trước", làm mọi câu trả lời đứng
  trước thành cũ.
* **Ghi** — một giao dịch, thứ tự khoá (thiết kế §3.1 "ghi lựa chọn"): [cổng ``deps.require_review_secretary`` /
  ``require_review_admin`` đã giữ dòng ``user`` của người bấm ``FOR SHARE`` + quyền gán ``FOR SHARE``] → [S1, chỉ lần xét
  theo danh sách: khoá năm CHIA SẺ] → dòng lần xét ``FOR UPDATE`` → hồ sơ ``FOR UPDATE`` → đọc lượt ``evaluate`` mới nhất + dòng của
  hồ sơ + chuỗi lựa chọn của em → chèn (:func:`_lock_session_for_selection`). Khoá ngoại ``decided_by_user_id`` lấy ``FOR KEY SHARE``
  trên dòng người bấm — cổng đã giữ ``FOR SHARE`` (mạnh hơn) ngay từ đầu, trước mọi khoá khác ⇒ không khoá thêm dòng ``user`` nào (cùng
  chiều K4 "người → các dòng khác"; không cần ``lock_users_in_id_order``). KHÔNG đọc / khoá dòng tiền nào.
* So ``based_on_row_hash`` với ``row_hash`` của dòng (lượt ``evaluate`` ĐÃ XONG mới nhất, hồ sơ) dưới khoá dòng lần xét — lượt
  chạy ghi kết quả cũng khoá dòng ấy ⇒ hai việc nối tiếp. Lệch ⇒ 409 ``SELECTION_STALE`` (ĐT3 T9), không ghi gì.
* S1 — lần xét THEO DANH SÁCH: ``based_on_run_id`` (lượt người bấm đang xem) BẮT BUỘC (400 ``based_on_run_id_required``); khác lượt mới
  nhất ⇒ 409 ``SELECTION_STALE``; danh sách / điểm sàn / số tối đa / bảng chỉ tiêu hiện tại khác đầu vào của lượt mới nhất ⇒ 409
  ``RUN_INPUT_OUTDATED``. Ba thứ đầu đứng yên nhờ khoá dòng lần xét, bảng chỉ tiêu đứng yên nhờ khoá năm ⇒ điều vừa kiểm còn
  đúng tới lúc commit. Tất cả đứng TRƯỚC phép so mã băm: bỏ em A, thêm em B, hay giảm chỉ tiêu ngành, thì dòng của em X giữ nguyên
  mã băm nhưng thứ hạng và số chỗ đã khác — hai thứ ấy không nằm trong mã băm. Lựa chọn đã ghi cũng thành cũ (``input_outdated``) khi
  lượt nó DỰA VÀO khác số liệu vào hiện tại, kể cả sau khi đã chạy lại. Lần xét toàn năm: ``based_on_run_id`` tuỳ chọn, không có lý do
  cũ này.
* ``supersedes_id`` gửi lên = dòng CUỐI chuỗi của em mà người bấm đã thấy (``null`` = em chưa có lựa chọn nào), bất kể câu hỏi nào. Khác
  dòng cuối hiện tại ⇒ 409 ``SELECTION_CHANGED``: hai Thư ký cùng bấm một em, kể cả trả lời hai câu khác nhau, thì người sau phải tải lại.
* Lý do bắt buộc với ``exclude_this_session`` / ``defer_supplement`` (owner C6) ⇒ 400 ``selection_reason_required``.
* S2 — mỗi loại trả lời đúng MỘT câu hỏi; mọi lựa chọn của một em nối thành một chuỗi, trả lời câu này không thay câu kia. Tệp này
  không giữ luật nào về việc ấy: dòng nào đang là câu trả lời, đã cũ vì sao ở ``admission_review_answers.read_answers``; loại nào ghi được
  lúc này, ghi kèm nguyện vọng nào ở ``admission_review_outcome`` (``answer_refusal``, ``answer_choice_id`` — cùng hàm với danh sách nút
  trên màn). Từ chối ⇒ 400 với mã của hàm ấy.
* Admin điều chỉnh: chỉ lần xét theo danh sách (409 ``REVIEW_SCOPE_NOT_LIST``). "Cho vào" chạm giới hạn cứng ⇒ 400
  ``adjustment_hard_limit`` kèm mã; em không có gì phải vượt ⇒ 400 ``adjustment_not_needed``. Bỏ lựa chọn hay bỏ điều chỉnh mà câu hỏi ấy
  chưa có câu trả lời ⇒ 409 ``SELECTION_CHANGED``: người bấm đang nhìn màn cũ.
* Lần xét không có ⇒ 404 ``review_session_not_found``; không ``draft`` ⇒ 409 ``REVIEW_SESSION_NOT_DRAFT`` (cùng mã GĐ2-B, câu
  riêng cho lựa chọn); hồ sơ không có trong lượt ``evaluate`` xong mới nhất (hoặc chưa có lượt xong, hoặc hồ sơ không còn) ⇒ 404
  ``selection_row_not_found``.
* Mỗi lần ghi kèm một vết ``entity_audit_log`` của lần xét: id, mã, câu trả lời trước của cùng câu hỏi; lý do ở cột ``reason``.

Dịch vụ thuần: không import FastAPI, ném lỗi miền, chỉ ``flush`` (router commit). Log chỉ id + loại — không họ tên, không lý do.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.models.admission_review import REVIEW_SCOPE_LIST
from app.models.admission_review_selection import (
    SELECTION_ADMIN_ADD,
    SELECTION_CLEAR_KIND_BY_QUESTION,
    SELECTION_KINDS_REASON_REQUIRED,
    SELECTION_QUESTION_ADMIN,
    SELECTION_QUESTION_BY_KIND,
    SELECTION_QUESTIONS,
)
from app.repositories import admission_review_repository as review_repo
from app.repositories import admission_review_selection_repository as repo
from app.services import admission_review_errors as review_errors
from app.services import admission_review_service as review_service
from app.services.admission_review_answers import (
    STALE_REASON_INPUT_OUTDATED,
    STALE_REASON_SESSION_CANCELLED,
    ReadSelection,
    SelectionChain,
    SelectionLine,
    read_answers,
)
from app.services.admission_review_outcome import (
    OutcomeRow,
    ProfileOutcome,
    adjustment_refusal,
    answer_choice_id,
    answer_refusal,
    profile_outcome,
    row_from_columns,
)
from app.services.admission_review_outcome_text import adjustment_refusal_text, answer_blocked_text
from app.services.admission_review_rules import SessionInputs, current_rule_version
from app.services.admission_review_rules import input_outdated as rules_input_outdated
from app.services.admission_review_rules import rule_outdated as rules_rule_outdated
from app.services.admission_review_service import ACTION_ADJUST, ACTION_SELECT, session_inputs_of
from app.utils.exceptions import ConflictError, ResourceNotFoundError, ValidationError

log = structlog.get_logger(__name__)

# ── Mã lý do (``reason_code``) — khuôn hợp đồng API GĐ2-B §1.3; mã từ chối theo luật ở ``admission_review_outcome`` ─────────
REASON_REQUIRED = "selection_reason_required"
ROW_NOT_FOUND = "selection_row_not_found"
SELECTION_STALE = "selection_stale"
SELECTION_CHANGED = "selection_changed"
#: R20 (owner 26-11, Codex S1): lượt ``evaluate`` mới nhất tính theo bộ luật KHÁC bộ luật hiện hành ⇒ không ghi lựa chọn.
RUN_RULE_OUTDATED = "selection_run_rule_outdated"

# ── vết ``entity_audit_log`` của lần xét (``admission_review_service.AUDIT_ENTITY``) ─────────
AUDIT_ACTION_SELECTION_RECORDED = "selection_recorded"
AUDIT_ACTION_SELECTION_CLEARED = "selection_cleared"
AUDIT_ACTION_ADJUSTMENT_RECORDED = "adjustment_recorded"
AUDIT_ACTION_ADJUSTMENT_CLEARED = "adjustment_cleared"

#: Câu báo (tiếng Việt, không dữ liệu cá nhân). Câu MỚI — chờ owner duyệt (bàn giao C2 §câu chữ).
MESSAGES: Dict[str, str] = {
    REASON_REQUIRED: "Lựa chọn \"Loại khỏi lần này\" và \"Chờ bổ sung\" phải ghi lý do.",
    ROW_NOT_FOUND: "Hồ sơ không có trong lượt kiểm hồ sơ mới nhất của lần xét này — tải lại kết quả.",
    SELECTION_STALE: "Kết quả của hồ sơ này đã đổi sau khi bạn mở (có lượt kiểm hồ sơ mới) — tải lại rồi chọn lại.",
    SELECTION_CHANGED: "Lựa chọn của hồ sơ này vừa được người khác đổi — tải lại rồi chọn lại.",
    # R20 — owner duyệt nguyên văn 27-11 (R24).
    RUN_RULE_OUTDATED: "Kết quả của lần xét này được tính theo luật xét cũ — chạy kiểm hồ sơ lại rồi mới chọn.",
}
#: Câu 409 lần xét không còn nháp — CÙNG mã GĐ2-B (``REVIEW_SESSION_NOT_DRAFT``), câu riêng cho lựa chọn và cho điều chỉnh.
MESSAGE_SESSION_NOT_DRAFT = "Lần xét không còn ở trạng thái nháp — không ghi lựa chọn được nữa."
MESSAGE_SESSION_NOT_DRAFT_ADJUST = "Lần xét không còn ở trạng thái nháp — không điều chỉnh được nữa."
_NOT_DRAFT_MESSAGE_BY_ACTION: Mapping[str, str] = {
    ACTION_SELECT: MESSAGE_SESSION_NOT_DRAFT,
    ACTION_ADJUST: MESSAGE_SESSION_NOT_DRAFT_ADJUST,
}


class SelectionValidationError(ValidationError):
    """400 — ``error_code = "VALIDATION_ERROR"`` + ``reason_code``. ``detail``: câu nói đúng ca của em, do
    ``admission_review_outcome_text`` viết — cùng câu với nút tắt trên màn; không đưa thì lấy ở :data:`MESSAGES`."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None, *, detail: Optional[str] = None):
        super().__init__(
            detail=detail or MESSAGES[reason_code], public_payload={"reason_code": reason_code, **(payload or {})}
        )
        self.reason_code = reason_code


class SelectionNotFound(ResourceNotFoundError):
    """404 — ``error_code = "RESOURCE_NOT_FOUND"`` + ``reason_code``."""

    def __init__(self, reason_code: str = ROW_NOT_FOUND):
        super().__init__(detail=MESSAGES[reason_code], public_payload={"reason_code": reason_code})
        self.reason_code = reason_code


class SelectionConflict(ConflictError):
    """409 — ``error_code = reason_code`` viết hoa; payload chỉ id / mã băm / mã."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(detail=MESSAGES[reason_code], public_payload={"reason_code": reason_code, **(payload or {})})
        self.reason_code = reason_code
        self.error_code = reason_code.upper()


def normalize_note(note: Optional[str]) -> Optional[str]:
    """Lý do: bỏ khoảng trắng hai đầu; trắng ⇒ ``None`` (CHECK CSDL cấm lý do trắng)."""
    note = (note or "").strip()
    return note or None


@dataclass(frozen=True)
class SessionStaleness:
    """S1 — căn cứ "đầu vào đã đổi" của MỘT lần xét, đọc một lần cho cả danh sách lựa chọn: danh sách + điểm sàn + bảng chỉ tiêu HIỆN
    TẠI và ``inputs`` của các lượt mà lựa chọn dựa vào. Mọi đường đọc (phản hồi sau ghi, danh sách, lịch sử) hỏi qua đây."""

    current: SessionInputs
    run_inputs: Mapping[int, Mapping[str, Any]]

    @property
    def scope_kind(self) -> str:
        return self.current.scope_kind

    def input_outdated(self, based_on_run_id: Optional[int]) -> bool:
        """Lượt ``based_on_run_id`` có tính trên danh sách / điểm sàn / bảng chỉ tiêu khác bây giờ không. Toàn năm ⇒ luôn ``False``;
        theo danh sách mà không đọc được ``inputs`` của lượt ⇒ ``True`` (fail-closed)."""
        inputs = self.run_inputs.get(int(based_on_run_id)) if based_on_run_id is not None else None
        return rules_input_outdated(inputs or {}, self.current)

    def input_reason(self, based_on_run_id: Optional[int]) -> Optional[str]:
        """Lý do cũ theo đầu vào của MỘT lựa chọn; ``None`` = không cũ. Lần xét đã huỷ ⇒ nói đúng điều ấy: sàn đã giải phóng nên không còn
        biết đầu vào có đổi hay không — báo "đã đổi" là sai khi chẳng gì đổi, báo "còn đúng" là sai khi nó đã cũ từ trước lúc huỷ."""
        if not self.input_outdated(based_on_run_id):
            return None
        return STALE_REASON_SESSION_CANCELLED if self.current.floors is None else STALE_REASON_INPUT_OUTDATED


async def _staleness(
    db: AsyncSession, session: Any, run_ids: Iterable[Optional[int]], *, current: Optional[SessionInputs] = None
) -> SessionStaleness:
    """Toàn năm: không đọc gì thêm. Theo danh sách: số câu cố định, không theo số lựa chọn. ``current``: xem :func:`read_chains`."""
    if current is None:
        current = await session_inputs_of(db, session)
    if current.scope_kind != REVIEW_SCOPE_LIST:
        return SessionStaleness(current, {})
    return SessionStaleness(current, await repo.run_inputs(db, [r for r in run_ids if r is not None]))


def _line(sel: models.AdmissionReviewSelection, based_on_rule_version: Optional[str]) -> SelectionLine:
    return SelectionLine(
        id=sel.id,
        kind=sel.kind,
        choice_id=sel.choice_id,
        based_on_run_id=sel.based_on_run_id,
        based_on_row_hash=sel.based_on_row_hash,
        based_on_rule_version=based_on_rule_version,
        supersedes_id=sel.supersedes_id,
    )


def _based_on_runs(rows: Sequence[Any]) -> Set[int]:
    return {r.AdmissionReviewSelection.based_on_run_id for r in rows}


def _chains(rows: Sequence[Any], staleness: SessionStaleness) -> Dict[int, SelectionChain]:
    """Lý do cũ theo số liệu vào chỉ phụ thuộc lượt mà lựa chọn dựa vào ⇒ tính một lần cho mỗi lượt, không tính lại theo từng dòng."""
    input_reasons = {run_id: staleness.input_reason(run_id) for run_id in _based_on_runs(rows)}
    by_profile: Dict[int, List[Any]] = {}
    for r in rows:
        by_profile.setdefault(r.AdmissionReviewSelection.profile_id, []).append(r)
    return {
        profile_id: read_answers(
            [_line(r.AdmissionReviewSelection, r.based_on_run_rule_version) for r in own],
            scope_kind=staleness.scope_kind,
            current_row_hash=own[0].row_hash,
            latest_run_rule_version=own[0].latest_run_rule_version,
            input_reason_of=input_reasons.__getitem__,
        )
        for profile_id, own in by_profile.items()
    }


async def read_chains(
    db: AsyncSession,
    session: models.AdmissionReviewSession,
    rows: Sequence[Any],
    *,
    current: Optional[SessionInputs] = None,
) -> Dict[int, SelectionChain]:
    """``{hồ sơ: chuỗi đã đọc theo từng câu hỏi}`` từ các hàng của ``repo.session_selections`` hoặc ``repo.selection_history`` (cùng hình,
    phải đủ MỌI dòng của mỗi em). Em chưa có lựa chọn nào thì vắng. MỘT chỗ cho mọi nơi cần biết em đang có câu trả lời gì; số câu đọc
    thêm cố định, không theo số em. ``current`` = số liệu vào hiện tại của lần xét mà nơi gọi đã đọc trong cùng ảnh chụp."""
    return _chains(rows, await _staleness(db, session, _based_on_runs(rows), current=current))


async def read_profile_outcomes(
    db: AsyncSession,
    session: models.AdmissionReviewSession,
    rows: Mapping[int, OutcomeRow],
    *,
    current: Optional[SessionInputs] = None,
) -> Dict[int, ProfileOutcome]:
    """{hồ sơ: kết quả cuối} của các em có dòng ở lượt kiểm mới nhất (``rows``). Chỉ gọi khi lượt ấy còn dùng được. Số câu đọc cố định, không
    theo số em. MỘT chỗ cho cột "Kết quả cuối" của danh sách em và cho bảng tổng của cả lần xét. ``current``: xem :func:`read_chains`."""
    chains = await read_chains(db, session, await repo.session_selections(db, int(session.id)), current=current)
    return {pid: profile_outcome(row, chains[pid].answers if pid in chains else {}) for pid, row in rows.items()}


def _view(sel: models.AdmissionReviewSelection, read: ReadSelection, username: Any, full_name: Any) -> Dict[str, Any]:
    return {
        "id": sel.id,
        "session_id": sel.session_id,
        "profile_id": sel.profile_id,
        "question": read.question,
        "kind": sel.kind,
        "choice_id": sel.choice_id,
        "based_on_run_id": sel.based_on_run_id,
        "based_on_row_hash": sel.based_on_row_hash,
        "decided_by_user_id": sel.decided_by_user_id,
        "decided_by_username": username,
        "decided_by_full_name": full_name,
        "decided_at": sel.decided_at,
        "note": sel.note,
        "supersedes_id": sel.supersedes_id,
        # R40 / Y4: ``stale_reasons`` nói nguyên nhân; ``is_stale`` = có ít nhất một lý do (giữ cho người gọi cũ).
        "is_stale": read.is_stale,
        "stale_reasons": list(read.stale_reasons),
    }


# ---------------------------------------------------------------------------------------------------------------------
# Ghi
# ---------------------------------------------------------------------------------------------------------------------
async def _lock_session_for_selection(db: AsyncSession, session_id: int) -> models.AdmissionReviewSession:
    """Khoá dòng lần xét ``FOR UPDATE``. Theo danh sách thì lấy khoá năm CHIA SẺ trước (``_locked_session`` — MỘT chỗ khoá với E4 / E5,
    M5–M7): mọi lệnh đổi bảng chỉ tiêu lấy khoá ấy ĐỘC QUYỀN, nên không commit được giữa lúc kiểm lượt còn đúng và lúc chèn. Toàn năm: chỉ
    dòng lần xét, như trước. Đọc phạm vi không khoá được vì trigger ``admission_review_session_scope_guard`` cấm đổi.

    Câu đọc ấy chưa thấy lần xét ⇒ 404 NGAY, không thử khoá: lần xét vừa được tạo xen giữa hai câu thì phạm vi của nó chưa ai đọc, khoá
    dòng lúc ấy có thể trúng một lần xét theo danh sách mà thiếu khoá năm."""
    seen = await review_repo.get_session(db, session_id)
    if seen is None:
        raise review_errors.review_session_not_found()
    if seen.scope_kind == REVIEW_SCOPE_LIST:
        return (await review_service._locked_session(db, session_id))[1]
    session = await review_repo.lock_session(db, session_id)
    if session is None:
        raise review_errors.review_session_not_found()
    return session


@dataclass(frozen=True)
class _Seen:
    """Kết quả mà người bấm đang nhìn lúc quyết: lượt kiểm và mã băm dòng của em."""

    run_id: Optional[int]
    row_hash: str


@dataclass(frozen=True)
class _Target:
    """Mọi thứ của MỘT em mà một lần ghi cần, đọc dưới khoá dòng lần xét và khoá dòng hồ sơ."""

    session: models.AdmissionReviewSession
    run_id: int
    run_rule: Optional[str]
    row: OutcomeRow
    chain: SelectionChain
    staleness: SessionStaleness


async def _open_target(
    db: AsyncSession,
    *,
    session_id: int,
    profile_id: int,
    action: str,
    supersedes_id: Optional[int],
    seen: Optional[_Seen],
    list_only: bool = False,
) -> _Target:
    """Khoá rồi kiểm mọi điều kiện CHUNG của một lần ghi vào chuỗi của em; lỗi ⇒ chưa ghi gì. ``action``: thao tác theo
    ``admission_review_service.session_actions``. ``seen``: ``None`` ở hai đường "bỏ" (không dựa vào kết quả nào)."""
    # Khoá: [năm, chỉ theo danh sách] → lần xét FOR UPDATE → hồ sơ FOR UPDATE.
    session = await _lock_session_for_selection(db, session_id)
    is_list = session.scope_kind == REVIEW_SCOPE_LIST
    if list_only and not is_list:
        raise review_errors.review_scope_not_list()
    if not review_service.session_action_allowed(session.status, action, session.scope_kind):
        raise review_errors.ReviewConflict(
            review_errors.REVIEW_SESSION_NOT_DRAFT,
            {"status": str(session.status)},
            detail=_NOT_DRAFT_MESSAGE_BY_ACTION[action],
        )
    if is_list and seen is not None and seen.run_id is None:
        raise review_errors.based_on_run_id_required()
    if not await repo.lock_profile(db, profile_id):
        raise SelectionNotFound()

    run_id, run_rule = await repo.latest_done_evaluate_run_id(db, session_id), None
    if run_id is not None:
        # R20 (Codex S1): kết quả theo bộ luật cũ không dùng được — TRƯỚC mọi so mã băm (mã băm khớp dòng cũ vẫn là kết quả cũ).
        run_rule = await repo.run_rule_version(db, run_id)
        if rules_rule_outdated(run_rule, session.scope_kind):
            raise SelectionConflict(
                RUN_RULE_OUTDATED,
                {
                    "latest_run_id": int(run_id),
                    "run_rule_version": run_rule,
                    "current_rule_version": current_rule_version(session.scope_kind),
                },
            )
        # S1 — lượt người bấm đang xem không còn là lượt mới nhất ⇒ thứ hạng / số chỗ có thể đã khác dù mã băm dòng trùng.
        if seen is not None and seen.run_id is not None and int(seen.run_id) != int(run_id):
            raise SelectionConflict(SELECTION_STALE, {"latest_run_id": int(run_id)})
    # Trọn chuỗi của em đọc TRƯỚC, để số liệu vào của mọi lượt cần tới (lượt mới nhất, và các lượt mà lựa chọn cũ dựa vào) đọc một lần.
    history = await repo.selection_history(db, session_id, profile_id)
    staleness = await _staleness(db, session, [run_id, *_based_on_runs(history)])
    if is_list and run_id is not None and staleness.input_outdated(run_id):
        raise review_errors.run_input_outdated()
    row = await repo.get_row(db, run_id, profile_id) if run_id is not None else None
    if row is None:
        raise SelectionNotFound()
    if seen is not None and seen.row_hash != row.row_hash:
        raise SelectionConflict(SELECTION_STALE, {"latest_run_id": int(run_id), "current_row_hash": row.row_hash})
    last = await repo.effective_selection(db, session_id, profile_id)
    last_id = last.id if last is not None else None
    if supersedes_id != last_id:
        raise SelectionConflict(SELECTION_CHANGED, {"current_selection_id": last_id})
    return _Target(
        session=session,
        run_id=int(run_id),
        run_rule=run_rule,
        row=row_from_columns(row._mapping),
        chain=_chains(history, staleness).get(profile_id, SelectionChain()),
        staleness=staleness,
    )


async def _append(
    db: AsyncSession,
    target: _Target,
    *,
    kind: str,
    choice_id: Optional[int],
    note: Optional[str],
    actor_id: int,
    audit_action: str,
) -> Dict[str, Any]:
    """Nối MỘT dòng vào cuối chuỗi của em, ghi vết, trả bản xem của dòng ấy."""
    session, row, chain = target.session, target.row, target.chain
    sel = await repo.insert_selection(
        db,
        {
            "session_id": session.id,
            "academic_year": session.academic_year,
            "profile_id": row.profile_id,
            "kind": kind,
            "choice_id": choice_id,
            "based_on_run_id": target.run_id,
            "based_on_row_hash": row.row_hash,
            "decided_by_user_id": actor_id,
            "decided_at": await repo.db_clock(db),
            "note": note,
            "supersedes_id": chain.last_selection_id,
        },
    )
    question = SELECTION_QUESTION_BY_KIND[kind]
    before = chain.answers.get(question)
    await review_service._audit(
        db,
        session.id,
        audit_action,
        actor_id,
        old_value=None if before is None else {"selection_id": before.id, "kind": before.kind, "choice_id": before.choice_id},
        new_value={
            "selection_id": sel.id,
            "profile_id": row.profile_id,
            "question": question,
            "kind": kind,
            "choice_id": choice_id,
            "based_on_run_id": target.run_id,
            "supersedes_id": chain.last_selection_id,
        },
        reason=note,
    )
    log.info(
        "review_selection_recorded",
        selection_id=sel.id,
        session_id=session.id,
        profile_id=row.profile_id,
        kind=kind,
        supersedes_id=chain.last_selection_id,
    )
    person = await repo.user_summary(db, actor_id)
    # Đọc lại dòng vừa ghi bằng chính hàm của hai đường đọc. Dòng mới nối cuối chuỗi nên không bao giờ đứng trước mốc; lượt dựa vào là lượt
    # mới nhất, đã qua cổng luật và cổng số liệu vào ở trên.
    written = read_answers(
        [*(read.line for read in chain.lines), _line(sel, target.run_rule)],
        scope_kind=session.scope_kind,
        current_row_hash=row.row_hash,
        latest_run_rule_version=target.run_rule,
        input_reason_of=target.staleness.input_reason,
    )
    return _view(sel, written.lines[-1], person[0] if person else None, person[1] if person else None)


async def record_selection(
    db: AsyncSession,
    *,
    session_id: int,
    profile_id: int,
    kind: str,
    based_on_row_hash: str,
    supersedes_id: Optional[int],
    note: Optional[str],
    actor_id: int,
    based_on_run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Ban thư ký ghi MỘT lựa chọn mới cho (lần xét, hồ sơ). Trả bản xem của dòng vừa chèn. Không ghi gì khi lỗi. ``based_on_run_id``: xem
    mục S1 ở đầu tệp (theo danh sách thì bắt buộc; toàn năm không gửi thì như trước)."""
    note = normalize_note(note)
    if kind in SELECTION_KINDS_REASON_REQUIRED and note is None:
        raise SelectionValidationError(REASON_REQUIRED, {"kind": kind})
    target = await _open_target(
        db,
        session_id=session_id,
        profile_id=profile_id,
        action=ACTION_SELECT,
        supersedes_id=supersedes_id,
        seen=_Seen(based_on_run_id, based_on_row_hash),
    )
    refusal = answer_refusal(kind, target.row, target.chain.answers)
    if refusal is not None:
        raise SelectionValidationError(
            refusal, {"kind": kind}, detail=answer_blocked_text(kind, target.row, target.chain.answers)
        )
    return await _append(
        db,
        target,
        kind=kind,
        choice_id=answer_choice_id(kind, target.row, target.chain.answers),
        note=note,
        actor_id=actor_id,
        audit_action=AUDIT_ACTION_SELECTION_RECORDED,
    )


async def _clear(
    db: AsyncSession, target: _Target, *, question: str, actor_id: int, audit_action: str
) -> Dict[str, Any]:
    """Bỏ câu trả lời đang có của ``question``, kể cả câu đã cũ. Chưa có ⇒ 409: không có gì để bỏ, người bấm đang nhìn màn cũ."""
    if question not in target.chain.answers:
        raise SelectionConflict(SELECTION_CHANGED, {"current_selection_id": target.chain.last_selection_id})
    return await _append(
        db,
        target,
        kind=SELECTION_CLEAR_KIND_BY_QUESTION[question],
        choice_id=target.row.considered_choice_id,
        note=None,
        actor_id=actor_id,
        audit_action=audit_action,
    )


async def clear_selection(
    db: AsyncSession, *, session_id: int, profile_id: int, question: str, supersedes_id: int, actor_id: int
) -> Dict[str, Any]:
    """Ban thư ký bỏ câu trả lời của MỘT câu hỏi ⇒ câu ấy trở về "chưa trả lời". Không nhận ``question = admin`` (khuôn thân đã chặn)."""
    target = await _open_target(
        db, session_id=session_id, profile_id=profile_id, action=ACTION_SELECT, supersedes_id=supersedes_id, seen=None
    )
    return await _clear(db, target, question=question, actor_id=actor_id, audit_action=AUDIT_ACTION_SELECTION_CLEARED)


async def record_adjustment(
    db: AsyncSession,
    *,
    session_id: int,
    profile_id: int,
    kind: str,
    choice_id: Optional[int],
    note: str,
    based_on_run_id: int,
    based_on_row_hash: str,
    supersedes_id: Optional[int],
    actor_id: int,
) -> Dict[str, Any]:
    """Admin cho em vào (``admin_add``, vào nguyện vọng ``choice_id``) hoặc loại ra (``admin_remove``). Lý do bắt buộc."""
    target = await _open_target(
        db,
        session_id=session_id,
        profile_id=profile_id,
        action=ACTION_ADJUST,
        supersedes_id=supersedes_id,
        seen=_Seen(based_on_run_id, based_on_row_hash),
        list_only=True,
    )
    refusal = adjustment_refusal(kind, choice_id, target.row, target.chain.answers)
    if refusal is not None:
        payload: Dict[str, Any] = {"kind": kind, **({"codes": list(refusal.codes)} if refusal.codes else {})}
        raise SelectionValidationError(refusal.code, payload, detail=adjustment_refusal_text(refusal))
    return await _append(
        db,
        target,
        kind=kind,
        # "Loại ra" nói về cả em, không về một nguyện vọng; CSDL đòi cột này bằng nguyện vọng máy xếp của dòng (không có thì để trống).
        choice_id=choice_id if kind == SELECTION_ADMIN_ADD else target.row.considered_choice_id,
        note=normalize_note(note),
        actor_id=actor_id,
        audit_action=AUDIT_ACTION_ADJUSTMENT_RECORDED,
    )


async def clear_adjustment(
    db: AsyncSession, *, session_id: int, profile_id: int, supersedes_id: int, actor_id: int
) -> Dict[str, Any]:
    """Admin bỏ điều chỉnh đang có, kể cả điều chỉnh đã cũ ⇒ em trở về kết quả theo máy và Ban thư ký."""
    target = await _open_target(
        db,
        session_id=session_id,
        profile_id=profile_id,
        action=ACTION_ADJUST,
        supersedes_id=supersedes_id,
        seen=None,
        list_only=True,
    )
    return await _clear(
        db, target, question=SELECTION_QUESTION_ADMIN, actor_id=actor_id, audit_action=AUDIT_ACTION_ADJUSTMENT_CLEARED
    )


# ---------------------------------------------------------------------------------------------------------------------
# Đọc
# ---------------------------------------------------------------------------------------------------------------------
async def _require_session(db: AsyncSession, session_id: int) -> models.AdmissionReviewSession:
    session = await review_repo.get_session(db, session_id)
    if session is None:
        raise review_errors.review_session_not_found()
    return session


def _views(rows: Sequence[Any], reads: Iterable[ReadSelection]) -> List[Dict[str, Any]]:
    """Bản xem của các dòng ``reads``, giữ thứ tự; ``rows`` là các hàng mà chuỗi đã đọc từ đó."""
    by_id = {r.AdmissionReviewSelection.id: r for r in rows}
    return [_view(by_id[read.id].AdmissionReviewSelection, read, by_id[read.id].username, by_id[read.id].full_name) for read in reads]


def answer_views(rows: Sequence[Any], chain: SelectionChain) -> Dict[str, Dict[str, Any]]:
    """{câu hỏi: bản xem của câu trả lời đang có}, kể cả câu đã cũ. ``rows``: các hàng mà ``chain`` đã đọc từ đó."""
    return dict(zip(chain.answers, _views(rows, chain.answers.values()), strict=True))


async def list_selections(db: AsyncSession, *, session_id: int) -> Dict[str, Any]:
    """Câu trả lời ĐANG CÓ của từng câu hỏi, mọi hồ sơ trong lần xét (Ban thư ký xem toàn trường — không lọc đơn vị) + lượt mới nhất. Câu
    đã cũ vẫn có mặt, kèm lý do; câu đã bỏ lựa chọn hoặc chưa ai trả lời thì vắng. Sắp theo hồ sơ, rồi theo thứ tự câu hỏi."""
    session = await _require_session(db, session_id)
    latest = await repo.latest_done_evaluate_run_id(db, session_id)
    rows = await repo.session_selections(db, session_id)
    chains = await read_chains(db, session, rows)
    answers = [
        chains[profile_id].answers[question]
        for profile_id in sorted(chains)
        for question in SELECTION_QUESTIONS
        if question in chains[profile_id].answers
    ]
    return {"session_id": session_id, "latest_run_id": latest, "items": _views(rows, answers)}


async def selection_history(db: AsyncSession, *, session_id: int, profile_id: int) -> Dict[str, Any]:
    """Mọi lựa chọn của một hồ sơ trong lần xét, mới trước, gồm cả những lần bỏ lựa chọn. ``effective_selection_id`` = dòng CUỐI chuỗi, mọi
    loại (``None`` = chưa có) — giá trị phải gửi lại ở ``supersedes_id``. ``current_answers`` = câu trả lời đang có của từng câu hỏi."""
    session = await _require_session(db, session_id)
    rows = await repo.selection_history(db, session_id, profile_id)
    chain = (await read_chains(db, session, rows)).get(profile_id, SelectionChain())
    return {
        "session_id": session_id,
        "profile_id": profile_id,
        "effective_selection_id": chain.last_selection_id,
        "current_answers": [
            {"question": question, "selection_id": chain.answers[question].id}
            for question in SELECTION_QUESTIONS
            if question in chain.answers
        ],
        "items": _views(rows, reversed(chain.lines)),
    }
