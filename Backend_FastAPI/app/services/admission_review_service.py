# app/services/admission_review_service.py
"""GĐ2-B đợt 2 (L3a) — dịch vụ GHI của lần xét nháp: tạo (E1), lưu điểm sàn (E4), huỷ (E5); và phần ĐỌC dựng phản hồi của E2, E3,
E7, E8, E9 (hợp đồng API GĐ2-B bản 4 ``b877fba1…``; đặc tả bản 4 ``6247a1a8…`` §5, §6.8; kế hoạch triển khai 21-11 §1 đợt 2; biên
bản K1–K4 21-11 — K3: kiểm vai ở ``deps`` TRƯỚC, 404 ở dịch vụ SAU kiểm dạng / trùng).

Chạy kiểm hồ sơ (E6) ở ``admission_review_run_service.run_evaluate`` (L3b) — cổng "lần xét còn chạy được" đi qua CÙNG
:func:`require_session_action` của module này.

THỨ TỰ KHOÁ (đặc tả §6.8; thứ tự toàn hệ ở ``app.core.review_year_lock``: ngành → loại hình → NĂM → DÒNG LẦN XÉT → học vụ → bảng):

* E1 tạo: khoá năm (độc quyền) → đọc đợt + bảng chỉ tiêu → ``seq_no`` lớn nhất + 1 → chèn. Hai lệnh tạo cùng năm nối tiếp nhau;
  UNIQUE(năm, ``seq_no``) là lớp cuối.
* E4 lưu sàn: đọc năm của lần xét (KHÔNG khoá — năm không bao giờ đổi, trigger) → khoá năm (CHIA SẺ — quyết định owner 23-11) →
  dòng lần xét ``FOR UPDATE`` → kiểm ``draft`` + ``version`` → đọc năm / cờ xoá của học vụ (DƯỚI khoá năm, không khoá dòng) → xoá +
  chèn sàn → ``version`` + 1. Cùng khoá năm mà ``PATCH`` dời năm học vụ lấy ĐỘC QUYỀN (năm cũ + mới, tăng dần —
  ``organization_service.update_academic_info``) ⇒ hai việc nối tiếp: bên đến sau nhận lỗi NGHIỆP VỤ (``review_floor_bad_member`` /
  ``ACADEMIC_INFO_IN_REVIEW_FLOOR``), không bao giờ lỗi CSDL (P3). Hai E4 cùng lần xét nối tiếp ở dòng lần xét (409 STALE).
* E5 huỷ: khoá năm (CHIA SẺ) → dòng lần xét ``FOR UPDATE`` → kiểm → XOÁ MỌI SÀN (lần xét còn ``draft`` — trigger cho phép) →
  chuyển ``cancelled`` — MỘT giao dịch (P4). Phải chạy ``read committed`` (mặc định của ứng dụng; trigger ``QLC04`` chặn mức khác).
  E4 / E5 chia sẻ ⇒ không chặn người đọc chia sẻ cùng năm (ghi nhận Quyết định, F230); E1 giữ độc quyền (cấp ``seq_no``).

Không khoá bảng tiền / hồ sơ khi giữ khoá năm. Dịch vụ thuần: không import FastAPI; ném lỗi miền (``admission_review_errors``); chỉ
``flush`` — router commit. Hàm ghi trả ``(kết quả, callback sau commit)`` (không có việc sau commit ⇒ ``None``). Log chỉ id + số đếm
+ mã — không họ tên, CCCD, lý do huỷ (lý do nằm trong vết ``entity_audit_log``).
"""
from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import (
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

import structlog
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import models
from app.core.review_year_lock import lock_review_year, lock_review_years_shared
from app.models.admission_review import (
    REVIEW_RUN_DONE,
    REVIEW_RUN_KIND_EVALUATE,
    REVIEW_SCOPE_KINDS,
    REVIEW_SCOPE_LIST,
    REVIEW_SCOPE_YEAR,
    REVIEW_SESSION_CANCELLED,
    REVIEW_SESSION_DRAFT,
    REVIEW_TABS,
)
from app.repositories import admission_review_load_repository as load_repo
from app.repositories import admission_review_repository as review_repo
from app.repositories import admission_review_selection_repository as selection_repo
from app.repositories.council_candidate_repository import read_only_transaction
from app.services import admission_review_errors as errors
from app.services.admission_quota_table_service import quota_fingerprint_of
from app.services.admission_review_rules import (
    SEAT_LIMIT_CODES,
    SessionInputs,
    floors_snapshot,
    format_score,
    quota_table_changed,
    session_caps_snapshot,
)
from app.services.admission_review_rules import input_outdated as rules_input_outdated
from app.services.admission_review_rules import rule_outdated as rules_rule_outdated

log = structlog.get_logger(__name__)

#: Vết ``entity_audit_log`` của lần xét (``entity_id`` = id lần xét). Chỉ id + số + mã; lý do huỷ ở cột ``reason``.
AUDIT_ENTITY = "admission_review_session"
AUDIT_ACTION_CREATED = "created"
AUDIT_ACTION_FLOORS_REPLACED = "floors_replaced"
AUDIT_ACTION_CANCELLED = "cancelled"

# ── available_actions (hợp đồng §4.2) — MỘT nguồn cho cờ của phản hồi VÀ cổng ghi của mọi route ──────────────────────
ACTION_EDIT_FLOORS = "edit_floors"
ACTION_RUN_EVALUATE = "run_evaluate"
ACTION_CANCEL = "cancel"
#: S1 — chỉ lần xét theo danh sách.
ACTION_EDIT_MEMBERS = "edit_members"
ACTION_EDIT_OLD_DECISION = "edit_old_decision"
#: S2 — chỉ lần xét theo danh sách: nhập số em trên Quyết định cũ; cho một em vào hoặc loại ra.
ACTION_EDIT_CAPS = "edit_caps"
ACTION_ADJUST = "adjust"
#: S2 — việc của Ban thư ký ở cả hai phạm vi: ghi và bỏ lựa chọn.
ACTION_SELECT = "select"
#: Ba thao tác của bước đề xuất và khoá: có tên trong danh sách mã đóng, CHƯA trạng thái nào trả ra vì chưa có route nhận.
ACTION_PROPOSE = "propose"
ACTION_LOCK = "lock"
ACTION_UNLOCK = "unlock"
#: Thao tác của Admin trên lần xét NHÁP theo phạm vi, đúng thứ tự hợp đồng S1 §2. Phạm vi lạ ⇒ không có khoá ⇒ rỗng.
_DRAFT_ADMIN_ACTIONS: Mapping[str, Tuple[str, ...]] = {
    REVIEW_SCOPE_YEAR: (ACTION_EDIT_FLOORS, ACTION_RUN_EVALUATE, ACTION_CANCEL),
    REVIEW_SCOPE_LIST: (
        ACTION_EDIT_MEMBERS,
        ACTION_EDIT_OLD_DECISION,
        ACTION_EDIT_FLOORS,
        ACTION_RUN_EVALUATE,
        ACTION_CANCEL,
        ACTION_EDIT_CAPS,
        ACTION_ADJUST,
    ),
}
#: Thao tác của Ban thư ký trên lần xét NHÁP theo phạm vi.
_DRAFT_SECRETARY_ACTIONS: Mapping[str, Tuple[str, ...]] = {
    REVIEW_SCOPE_YEAR: (ACTION_SELECT,),
    REVIEW_SCOPE_LIST: (ACTION_SELECT,),
}


def session_actions(status: str, *, scope_kind: str, can_manage: bool, is_secretary: bool) -> List[str]:
    """Thao tác NGƯỜI GỌI làm được trên lần xét, theo trạng thái + phạm vi + vai: ``can_manage`` = Admin, ``is_secretary`` = Ban thư ký
    (Admin cũng là Ban thư ký). Nháp ⇒ hai bảng ở trên; đã huỷ hoặc đã khoá ⇒ không gì.
    MỘT nguồn (khuôn ``admission_quota_table_service.quota_table_actions``): cờ ``available_actions`` của mọi phản hồi VÀ cổng
    :func:`require_session_action` của mọi route ghi. Thêm trạng thái hay thao tác thì thêm VÀO ĐÂY để nút và cổng đổi cùng nhau. Trạng
    thái / phạm vi lạ ⇒ rỗng (fail-closed). Các tham số KHÔNG có giá trị mặc định: quên truyền phải lỗi ngay."""
    if status != REVIEW_SESSION_DRAFT:
        return []
    return [
        *(_DRAFT_ADMIN_ACTIONS.get(scope_kind, ()) if can_manage else ()),
        *(_DRAFT_SECRETARY_ACTIONS.get(scope_kind, ()) if is_secretary else ()),
    ]


def session_action_allowed(status: str, action: str, scope_kind: str) -> bool:
    """Lần xét ở ``status`` còn nhận ``action`` không, KHÔNG kể vai: quyền của người gọi đã kiểm ở ``deps``."""
    return action in session_actions(status, scope_kind=scope_kind, can_manage=True, is_secretary=True)


def require_session_action(status: str, action: str, scope_kind: str) -> None:
    """Cổng ghi: :func:`session_action_allowed` sai ⇒ 409 ``REVIEW_SESSION_NOT_DRAFT`` {``status``}."""
    if not session_action_allowed(status, action, scope_kind):
        raise errors.review_session_not_draft(status)


def floor_member_accepted(academic_info: Any, academic_year: int) -> bool:
    """Vị từ thành viên điểm sàn của E4: học vụ (có hàng) ĐÚNG năm của lần xét VÀ chưa xoá mềm. Sai ⇒ học vụ vào
    ``review_floor_bad_member``. MỘT nguồn cho E4 (:func:`replace_floors`) và cờ ``floor_accepted`` của E10 (phụ lục HĐ4 E10 —
    "E4 nhận được"; đính chính thiết kế giao diện 24-11 §3). Đọc ``academic_year`` + ``is_deleted`` — có ở hàng của
    ``review_repo.read_academic_info_years`` lẫn ``admission_review_rules.AcademicInfoFacts``."""
    return int(academic_info.academic_year) == int(academic_year) and not academic_info.is_deleted


def cap_member_accepted(academic_info: Any, academic_year: int, *, saved: bool) -> bool:
    """Số em trên giấy nhận học vụ (có hàng) ĐÚNG năm của lần xét, hoặc đang có số ở lần xét này (``saved``). Rộng hơn
    :func:`floor_member_accepted`: giấy đã ghi ngành ấy thì số phải còn để cộng đủ tổng, dù ngành nay đã xoá hay dời năm. Dời năm mà chưa
    từng lưu số thì từ chối: số ấy không của ngành nào trong năm."""
    return saved or int(academic_info.academic_year) == int(academic_year)


def round_accepts_new_session(admission_round: Any) -> bool:
    """E1 — đợt nhận lần xét mới ⇔ CHƯA lưu trữ (``archived_at`` trống). Đợt Ngừng (``is_active = false``) VẪN chọn được (owner G1
    24-11, ``QUYET-DINH-OWNER-GIAO-DIEN-GD2-B-CON-LAI-VA-THU-KY-2026-11-24.md`` §1; đính chính thiết kế giao diện §5 "G1 (c)")."""
    return admission_round.archived_at is None


# ── tiện ích ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _page(items: List[Dict[str, Any]], total: int, page: int, page_size: int) -> Dict[str, Any]:
    """Trang (hợp đồng §1.6): ``total_pages`` = trần(total / page_size); trang vượt cuối ⇒ ``items`` rỗng."""
    return {
        "items": items,
        "total": int(total),
        "page": int(page),
        "page_size": int(page_size),
        "total_pages": (int(total) + int(page_size) - 1) // int(page_size),
    }


def _offset(page: int, page_size: int) -> int:
    return (int(page) - 1) * int(page_size)


def _floors_json(floors: Iterable[Tuple[int, Decimal]]) -> List[Dict[str, Any]]:
    """Danh sách sàn cho vết (chỉ id học vụ + mức — không dữ liệu cá nhân), sắp id tăng."""
    return [
        {"offering_academic_info_id": int(oai), "floor_score": format_score(Decimal(score))}
        for oai, score in sorted(floors, key=lambda x: int(x[0]))
    ]


async def _audit(
    db: AsyncSession,
    session_id: int,
    action: str,
    actor_user_id: int,
    *,
    old_value: Any = None,
    new_value: Any = None,
    reason: Optional[str] = None,
) -> None:
    from app.services.audit_service import log_audit

    await log_audit(
        db,
        AUDIT_ENTITY,
        int(session_id),
        action,
        actor_user_id=actor_user_id,
        old_value=old_value,
        new_value=new_value,
        reason=reason,
        source="api",
    )


def old_decision_audit(session: Any) -> Optional[Dict[str, Any]]:
    """Quyết định cũ dạng JSON thuần cho vết (số + ngày ký — không dữ liệu cá nhân); chưa gắn ⇒ ``None``."""
    d = old_decision_out(session)
    return None if d is None else {"number": d["number"], "signed_on": d["signed_on"].isoformat()}


@asynccontextmanager
async def read_snapshot(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Phiên CHỈ ĐỌC trên MỘT ảnh chụp ``REPEATABLE READ`` (kết nối riêng, khuôn E6 / E10) — cho MỌI đường đọc trả cờ "đã cũ" của lượt
    hoặc cảnh báo "đang được xếp ở lần xét nháp khác". Hai thứ ấy ghép từ nhiều câu (lần xét, danh sách, điểm sàn, bảng chỉ tiêu, lượt):
    đọc rời thì một thao tác chen giữa ghép ra trạng thái chưa từng có — vd lần xét bị huỷ sau câu đọc lần xét, trước câu đọc điểm sàn:
    sàn đã xoá, lượt cũ chạy lúc chưa có sàn lại trông còn đúng và tải được tệp (Codex lần 4 W1)."""
    async with read_only_transaction(engine) as (conn, _):
        async with AsyncSession(bind=conn, expire_on_commit=False, autoflush=False) as db:
            yield db


async def quota_table_state(db: AsyncSession, academic_year: int) -> Dict[str, Any]:
    """Bảng chỉ tiêu năm HIỆN TẠI ``{status, version, quota_fingerprint}`` — MỘT câu đọc cho cả ba, nên phản hồi của phiên GHI (E1, E4–E6,
    M5–M7) cũng không ghép trạng thái của hai thời điểm. Dấu tính bằng ĐÚNG hàm băm của bảng chỉ tiêu
    (``admission_quota_table_service.quota_fingerprint_of`` — một nguồn với GET bảng và ``RunInputs.quota_table``). Lần xét luôn
    có bảng của năm (khoá ngoại RESTRICT) ⇒ thiếu bảng là dữ liệu hỏng ⇒ lỗi (500), không trả cấu trúc giả."""
    rows = await review_repo.read_quota_table_with_infos(db, academic_year)
    if not rows:
        raise RuntimeError("Năm %d của lần xét không có bảng chỉ tiêu (khoá ngoại bị vượt)." % int(academic_year))
    return {
        "status": rows[0].status,
        "version": int(rows[0].version),
        "quota_fingerprint": quota_fingerprint_of(
            (r.id, r.annual_admission_quota, r.is_deleted) for r in rows if r.id is not None
        ),
    }


async def read_session_inputs(
    db: Any, sessions: Sequence[Any], *, quota_tables: Mapping[int, Mapping[str, Any]]
) -> Dict[int, SessionInputs]:
    """Đầu vào HIỆN TẠI (danh sách em + điểm sàn + số tối đa + bảng chỉ tiêu) của từng lần xét — MỘT nguồn cho cờ ``input_outdated`` của
    lượt, số em, và cổng / lý do cũ của lựa chọn. ``quota_tables`` = ``{năm: quota_table_state}`` nơi gọi ĐÃ đọc; năm vắng mặt ⇒ ``None``
    (phép so coi là đã đổi). Lần xét toàn năm không đọc gì; có lần xét theo danh sách ⇒ ĐÚNG ba câu cho mọi lần xét (số câu không tăng
    theo số dòng của trang). Lần xét đã huỷ ⇒ ``floors`` là ``None``: huỷ xoá mọi sàn, nên bảng sàn trống không nói lên sàn lúc huỷ là gì."""
    out = {int(s.id): SessionInputs(s.scope_kind) for s in sessions}
    years = {int(s.id): int(s.academic_year) for s in sessions}
    ids = sorted(sid for sid, i in out.items() if i.scope_kind == REVIEW_SCOPE_LIST)
    if ids:
        members = await review_repo.active_member_ids(db, ids)
        floors = await review_repo.floors_by_session(db, ids)
        caps = await review_repo.caps_by_session(db, ids)
        released = {int(s.id) for s in sessions if s.status == REVIEW_SESSION_CANCELLED}
        for sid in ids:
            out[sid] = SessionInputs(
                REVIEW_SCOPE_LIST,
                tuple(members.get(sid, ())),
                None if sid in released else tuple(floors_snapshot(dict(floors.get(sid, ())))),
                quota_tables.get(years[sid]),
                tuple(session_caps_snapshot(caps.get(sid, review_repo.NO_SESSION_CAPS).by_academic_info)),
            )
    return out


async def session_inputs_of(
    db: Any, session: Any, *, quota_table: Optional[Mapping[str, Any]] = None
) -> SessionInputs:
    """:func:`read_session_inputs` của MỘT lần xét. ``quota_table`` = trạng thái bảng chỉ tiêu nơi gọi đã đọc trong cùng lượt; không
    đưa vào thì lần xét theo danh sách tự đọc, lần xét toàn năm không cần."""
    year = int(session.academic_year)
    if quota_table is None and session.scope_kind == REVIEW_SCOPE_LIST:
        quota_table = await quota_table_state(db, year)
    return (await read_session_inputs(db, [session], quota_tables={year: quota_table}))[int(session.id)]


async def read_inputs_and_other_drafts(
    db: Any, session: Any, *, quota_table: Mapping[str, Any]
) -> Tuple[SessionInputs, FrozenSet[int]]:
    """``(đầu vào hiện tại của lần xét, hồ sơ đang được xếp ở lần xét nháp KHÁC)`` — vế sau là cờ A19: hồ sơ ở tab ``auto`` của lượt xong
    mới nhất của mỗi lần xét nháp khác cùng năm, cùng phạm vi. MỘT nguồn cho bộ nạp của lượt chạy và cho bảng kiểm lúc xem.

    Theo danh sách: chỉ tính lượt CÒN DÙNG ĐƯỢC — cùng hai vị từ mà bảng kiểm của chính lần xét ấy dùng để thôi hiện kết quả
    (``input_outdated``, ``rule_outdated``). Nếu không, một em đã bị bỏ khỏi danh sách kia, hoặc đã hết chỗ sau khi giảm chỉ tiêu, vẫn bị
    báo "đang được xếp" ở đó. Hai lần xét đọc đầu vào trong MỘT lượt câu ⇒ số câu không phụ thuộc có danh sách nháp khác hay không.
    ``db`` phải là MỘT ảnh chụp (:func:`read_snapshot`, hoặc ảnh chụp của lượt chạy) — lượt nháp, danh sách và điểm sàn đọc ở ba câu.
    Toàn năm: như trước S1 (lượt toàn năm không có khái niệm đầu vào cũ)."""
    others = await load_repo.read_other_draft_latest_runs(db, session.id, session.academic_year, session.scope_kind)
    current = await read_session_inputs(
        db, [session, *others], quota_tables={int(session.academic_year): quota_table}
    )
    if session.scope_kind == REVIEW_SCOPE_LIST:
        others = [
            o
            for o in others
            if not rules_input_outdated(o.inputs, current[int(o.id)]) and not rules_rule_outdated(o.rule_version, o.scope_kind)
        ]
    placed = await load_repo.read_auto_profile_ids(db, [o.run_id for o in others])
    return current[int(session.id)], frozenset(placed)


def config_changed_since_run(
    inputs: Mapping[str, Any], *, session_version: int, quota_table: Mapping[str, Any], current: SessionInputs
) -> bool:
    """``RunOut.config_changed_since_run`` (hợp đồng §3.3) — tính LÚC GET: ``version`` lần xét, hoặc trạng thái / ``version`` / dấu
    chỉ tiêu của bảng chỉ tiêu HIỆN TẠI khác đầu vào đã chụp của run.

    Lần xét theo danh sách (bổ sung 1 §2): KHÔNG so ``version`` (thêm / bỏ em cũng tăng nó) — bằng ĐÚNG ``input_outdated``, vị từ đã
    gồm bảng chỉ tiêu (bổ sung 3 §1)."""
    if current.scope_kind == REVIEW_SCOPE_LIST:
        return rules_input_outdated(inputs, current)
    return inputs.get("session_version") != int(session_version) or quota_table_changed(inputs, quota_table)


def actor_name(names: Mapping[int, Optional[str]], user_id: Optional[int]) -> Optional[str]:
    """S3 — họ tên người thao tác lấy từ bảng tên ĐÃ ĐỌC cho cả phản hồi (``review_repo.read_user_full_names`` — MỘT nguồn cho mọi
    trường ``*_by_full_name``). Không có người (vd chưa huỷ) hoặc người chưa khai họ tên ⇒ ``None`` — không thay bằng tên đăng nhập."""
    return names.get(int(user_id)) if user_id is not None else None


def _run_flags(
    run: Any, *, session_version: int, quota_table: Mapping[str, Any], current: SessionInputs
) -> Dict[str, Any]:
    """Phạm vi + ba cờ tính LÚC GET của một lượt — MỘT nơi cho ``RunSummaryOut`` và ``RunOut``. ``current`` mang phạm vi của lần xét."""
    return {
        "scope_kind": current.scope_kind,
        "config_changed_since_run": config_changed_since_run(
            run.inputs, session_version=session_version, quota_table=quota_table, current=current
        ),
        # R20 (Codex S1): lượt tính theo bộ luật cũ ⇒ giao diện báo "chạy kiểm lại"; cổng ghi lựa chọn từ chối (một vị từ).
        "rule_outdated": rules_rule_outdated(run.rule_version, current.scope_kind),
        "input_outdated": rules_input_outdated(run.inputs, current),
    }


def run_summary_out(
    run: Any,
    *,
    session_version: int,
    quota_table: Mapping[str, Any],
    names: Mapping[int, Optional[str]],
    current: SessionInputs,
) -> Dict[str, Any]:
    """``RunSummaryOut`` (hợp đồng §3.4; S3 ``requested_by_full_name`` — phụ lục S3/S7)."""
    summary = run.summary if isinstance(run.summary, Mapping) else None
    return {
        "id": int(run.id),
        "kind": run.kind,
        "status": run.status,
        "rule_version": run.rule_version,
        "requested_by_user_id": int(run.requested_by_user_id),
        "requested_by_full_name": actor_name(names, run.requested_by_user_id),
        "requested_at": run.requested_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
        "tab_counts": dict(summary["tab_counts"]) if summary is not None else None,
        **_run_flags(run, session_version=session_version, quota_table=quota_table, current=current),
    }


def run_out(
    run: Any,
    *,
    session_version: int,
    quota_table: Mapping[str, Any],
    names: Mapping[int, Optional[str]],
    current: SessionInputs,
) -> Dict[str, Any]:
    """``RunOut`` (hợp đồng §3.3). ``inputs`` / ``summary`` / ``quota_view`` trả NGUYÊN GIÁ TRỊ đã ghi khi chạy (bất biến — mức sàn
    là ẢNH CHỤP ``inputs.floors``, KHÔNG đọc bảng sàn hiện tại: P4, BT45). ``requested_by_full_name`` (S3) đọc LÚC GET."""
    return {
        "id": int(run.id),
        "session_id": int(run.session_id),
        "kind": run.kind,
        "status": run.status,
        "rule_version": run.rule_version,
        "requested_by_user_id": int(run.requested_by_user_id),
        "requested_by_full_name": actor_name(names, run.requested_by_user_id),
        "requested_at": run.requested_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
        "error_code": run.error_code,
        "inputs": run.inputs,
        "summary": run.summary,
        "quota_view": run.quota_view,
        **_run_flags(run, session_version=session_version, quota_table=quota_table, current=current),
    }


def _round_out(rnd: Any) -> Dict[str, Any]:
    return {"id": int(rnd.id), "round_code": rnd.round_code, "round_name": rnd.round_name}


def old_decision_out(session: Any) -> Optional[Dict[str, Any]]:
    """Quyết định cũ gắn vào lần xét theo danh sách; chưa gắn (hoặc lần xét toàn năm) ⇒ ``None``."""
    if session.old_decision_number is None:
        return None
    return {"number": session.old_decision_number, "signed_on": session.old_decision_date}


def _scope_out(session: Any, current: SessionInputs) -> Dict[str, Any]:
    """Ba trường phạm vi dùng chung của ``SessionOut`` và ``SessionListItemOut`` (hợp đồng S1 §3.2, §3.3)."""
    return {
        "scope_kind": session.scope_kind,
        "old_decision": old_decision_out(session),
        "member_count": len(current.member_ids) if session.scope_kind == REVIEW_SCOPE_LIST else None,
    }


def _floor_out(r: Any, names: Mapping[int, Optional[str]]) -> Dict[str, Any]:
    return {
        "offering_academic_info_id": int(r.offering_academic_info_id),
        "floor_score": format_score(r.floor_score),
        "major_code": r.major_code,
        "major_name": r.major_name,
        "offering_type": r.offering_type,
        "annual_admission_quota": r.annual_admission_quota,
        "group_code": r.group_code,
        "is_deleted": bool(r.is_deleted),
        "updated_by_user_id": int(r.updated_by_user_id),
        "updated_by_full_name": actor_name(names, r.updated_by_user_id),
        "updated_at": r.updated_at,
    }


async def build_session_out(
    db: AsyncSession, session: models.AdmissionReviewSession, *, can_manage: bool
) -> Dict[str, Any]:
    """``SessionOut`` (hợp đồng §3.1; phạm vi: hợp đồng S1 §3.2). ``floors`` đọc THẲNG bảng sàn (không đặt ``[]`` theo trạng thái — lần
    xét đã huỷ có 0 dòng sàn do E5 xoá + trigger chặn huỷ khi còn sàn; đọc thẳng để một lỗi ở hai lớp ấy hiện ra chứ không bị che). Họ
    tên người thao tác (S3: người tạo, người huỷ, người lưu sàn, người chạy lượt mới nhất) đọc MỘT câu cho cả phản hồi.
    ``can_manage`` = người gọi là Admin: quyết ``available_actions`` và ``can_view_runs`` (E7–E9 chỉ Admin). Ai xem được lần xét cũng là
    Ban thư ký (``deps.require_review_viewer`` gọi thẳng cổng Ban thư ký), nên ``is_secretary`` luôn đúng ở đây."""
    sid, year = int(session.id), int(session.academic_year)
    rnd = (await review_repo.read_rounds(db, [session.admission_round_id]))[int(session.admission_round_id)]
    qt = await quota_table_state(db, year)
    floor_rows = await review_repo.list_floors_detail(db, sid)
    latest = (await review_repo.latest_runs(db, [sid])).get(sid)
    done_id = (await review_repo.latest_done_run_ids(db, [sid])).get(sid)
    current = await session_inputs_of(db, session, quota_table=qt)
    names = await review_repo.read_user_full_names(
        db,
        [
            session.created_by_user_id,
            session.cancelled_by_user_id,
            session.locked_by_user_id,
            session.unlocked_by_user_id,
        ]
        + [r.updated_by_user_id for r in floor_rows]
        + ([latest.requested_by_user_id] if latest is not None else []),
    )
    return {
        "id": sid,
        "academic_year": year,
        "admission_round": _round_out(rnd),
        "seq_no": int(session.seq_no),
        "status": session.status,
        "version": int(session.version),
        "created_by_user_id": int(session.created_by_user_id),
        "created_by_full_name": actor_name(names, session.created_by_user_id),
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "cancelled_by_user_id": session.cancelled_by_user_id,
        "cancelled_by_full_name": actor_name(names, session.cancelled_by_user_id),
        "cancelled_at": session.cancelled_at,
        "cancel_reason": session.cancel_reason,
        "locked_by_user_id": session.locked_by_user_id,
        "locked_by_full_name": actor_name(names, session.locked_by_user_id),
        "locked_at": session.locked_at,
        "unlocked_by_user_id": session.unlocked_by_user_id,
        "unlocked_by_full_name": actor_name(names, session.unlocked_by_user_id),
        "unlocked_at": session.unlocked_at,
        "unlock_reason": session.unlock_reason,
        "quota_table": qt,
        "floors": [_floor_out(r, names) for r in floor_rows],
        "latest_run": (
            run_summary_out(
                latest, session_version=int(session.version), quota_table=qt, names=names, current=current
            )
            if latest is not None
            else None
        ),
        "latest_done_run_id": done_id,
        "available_actions": session_actions(
            session.status, scope_kind=session.scope_kind, can_manage=can_manage, is_secretary=True
        ),
        **_scope_out(session, current),
        "can_view_runs": bool(can_manage),
        "has_selections": await selection_repo.has_answers(
            db, sid, profile_ids=current.member_ids if session.scope_kind == REVIEW_SCOPE_LIST else None
        ),
    }


async def session_or_404(
    db: AsyncSession, session_id: int, *, scope_kinds: Sequence[str]
) -> models.AdmissionReviewSession:
    """Lần xét mà NGƯỜI GỌI thấy được. Không có, hoặc phạm vi ngoài ``scope_kinds`` (Ban thư ký chỉ thấy lần xét theo danh sách) ⇒ CÙNG
    một 404 ``review_session_not_found`` — không lộ lần xét có tồn tại."""
    session = await review_repo.get_session(db, session_id)
    if session is None or session.scope_kind not in scope_kinds:
        raise errors.review_session_not_found()
    return session


async def _locked_session(db: AsyncSession, session_id: int) -> Tuple[int, models.AdmissionReviewSession]:
    """Thứ tự khoá E4 / E5 (đặc tả §6.8): năm của lần xét đọc KHÔNG khoá (không có ⇒ 404) → KHOÁ NĂM chế độ CHIA SẺ → dòng lần xét
    ``FOR UPDATE``. MỘT chỗ khoá cho E4, E5, và (S1) M5–M7 cùng lệnh ghi lựa chọn của lần xét theo danh sách.

    CHIA SẺ, không độc quyền (quyết định owner 23-11 ``QUYET-DINH-OWNER-GD2B-KHOA-NAM-E4-E5-CHIA-SE``): E4 / E5 KHÔNG đổi tập học vụ
    của năm; chúng cần (1) nối tiếp với ``PATCH`` dời năm học vụ — ``PATCH`` lấy bản ĐỘC QUYỀN năm cũ + mới, xung đột với chia sẻ ⇒
    vẫn nối tiếp (P3, P4); (2) năm / cờ xoá học vụ đứng yên khi E4 đọc — mọi đường đổi chúng đều lấy bản ĐỘC QUYỀN. Hai E4 / E5
    cùng lần xét nối tiếp ở KHOÁ DÒNG lần xét (người sau thấy ``version`` mới ⇒ 409 STALE). Bản độc quyền từng chặn mọi người đọc
    chia sẻ cùng năm (ghi nhận Quyết định; F230: Phê duyệt / Rút chờ, Công bố / Chuyển chờ / Trả về Nháp nhận 409 "thử lại") suốt lúc
    E4 / E5 giữ HOẶC xếp hàng chờ khoá. Không bao giờ nâng lên độc quyền trong cùng giao dịch (``app.core.review_year_lock``)."""
    year = await review_repo.read_session_year(db, session_id)
    if year is None:
        raise errors.review_session_not_found()
    await lock_review_years_shared(db, [int(year)])
    session = await review_repo.lock_session(db, session_id)
    if session is None:  # không xảy ra (trigger cấm xoá lần xét) — giữ fail-closed
        raise errors.review_session_not_found()
    return int(year), session


# ═══════════════════════════════════════════ E1 — tạo ═══════════════════════════════════════════
def check_old_decision_pair(number: Optional[str], signed_on: Optional[Any]) -> None:
    """Số và ngày Quyết định cũ: cùng có hoặc cùng trống ⇒ qua; thiếu một nửa ⇒ 400 ``old_decision_incomplete`` (E1 và M7 dùng chung;
    lớp cuối: CHECK của bảng)."""
    if (number is None) != (signed_on is None):
        raise errors.old_decision_incomplete()


async def create_session(
    db: AsyncSession,
    *,
    academic_year: int,
    admission_round_id: int,
    actor_user_id: int,
    scope_kind: str = REVIEW_SCOPE_YEAR,
    old_decision_number: Optional[str] = None,
    old_decision_date: Optional[Any] = None,
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """E1 — tạo lần xét ``draft`` / ``version`` 1. Lỗi (thứ tự): 400 ``old_decision_incomplete`` → 400 ``old_decision_scope_invalid``
    (Quyết định cũ chỉ đi với lần xét theo danh sách) → 400 ``review_round_invalid`` (đợt không có / khác năm) → 400
    ``review_round_archived`` (đợt đã lưu trữ — :func:`round_accepts_new_session`; phụ lục HĐ4 E10 §G1) → 409
    ``REVIEW_QUOTA_TABLE_MISSING`` (năm chưa có bảng chỉ tiêu). Đợt sai VÀ chưa có bảng ⇒ 400 trước (phụ lục K1–K4, điểm 4).
    Phạm vi chọn lúc tạo và không bao giờ đổi (trigger)."""
    check_old_decision_pair(old_decision_number, old_decision_date)
    if old_decision_number is not None and scope_kind != REVIEW_SCOPE_LIST:
        raise errors.old_decision_scope_invalid()
    year = int(academic_year)
    await lock_review_year(db, year)
    rnd = (await review_repo.read_rounds(db, [admission_round_id])).get(int(admission_round_id))
    if rnd is None or int(rnd.academic_year) != year:
        raise errors.review_round_invalid(admission_round_id)
    if not round_accepts_new_session(rnd):
        raise errors.review_round_archived(admission_round_id)
    if await review_repo.read_quota_table_state(db, year) is None:
        raise errors.review_quota_table_missing(year)
    seq_no = await review_repo.max_seq_no(db, year) + 1
    session = await review_repo.insert_session(
        db,
        academic_year=year,
        admission_round_id=int(admission_round_id),
        seq_no=seq_no,
        created_by_user_id=actor_user_id,
        scope_kind=scope_kind,
        old_decision_number=old_decision_number,
        old_decision_date=old_decision_date,
    )
    created = {"academic_year": year, "admission_round_id": int(admission_round_id), "seq_no": seq_no, "version": 1}
    if scope_kind == REVIEW_SCOPE_LIST:  # vết của lần xét toàn năm giữ nguyên bốn khoá cũ
        created.update(scope_kind=scope_kind, old_decision=old_decision_audit(session))
    await _audit(db, session.id, AUDIT_ACTION_CREATED, actor_user_id, new_value=created)
    out = await build_session_out(db, session, can_manage=True)
    log.info("admission_review_session_created", session_id=int(session.id), academic_year=year, seq_no=seq_no,
             actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ E2 / E3 — đọc lần xét ═══════════════════════════════════════════
async def list_sessions(
    db: AsyncSession,
    *,
    academic_year: Optional[int],
    status: Optional[str],
    page: int,
    page_size: int,
    scope_kind: Optional[str],
    scope_kinds: Sequence[str],
    can_manage: bool,
) -> Dict[str, Any]:
    """E2 — trang ``SessionListItemOut``, sắp năm GIẢM rồi ``seq_no`` GIẢM (repository). Chỉ các phạm vi người gọi thấy được
    (``scope_kinds``), giao với bộ lọc ``scope_kind`` nếu có. ``can_create`` = người gọi gọi được E1."""
    items, total = await review_repo.list_sessions(
        db,
        academic_year=academic_year,
        status=status,
        scope_kinds=[k for k in scope_kinds if scope_kind in (None, k)],
        offset=_offset(page, page_size),
        limit=page_size,
    )
    ids = [int(s.id) for s in items]
    counts = await review_repo.floor_counts(db, ids)
    latest = await review_repo.latest_runs(db, ids)
    rounds = await review_repo.read_rounds(db, [s.admission_round_id for s in items])
    states: Dict[int, Dict[str, Any]] = {}
    for year in sorted({int(s.academic_year) for s in items if int(s.id) in latest}):
        states[year] = await quota_table_state(db, year)
    names = await review_repo.read_user_full_names(
        db, [s.created_by_user_id for s in items] + [r.requested_by_user_id for r in latest.values()]
    )
    inputs = await read_session_inputs(db, items, quota_tables=states)
    out = []
    for s in items:
        sid = int(s.id)
        run = latest.get(sid)
        out.append(
            {
                "id": sid,
                "academic_year": int(s.academic_year),
                "admission_round": _round_out(rounds[int(s.admission_round_id)]),
                "seq_no": int(s.seq_no),
                "status": s.status,
                "version": int(s.version),
                "created_by_user_id": int(s.created_by_user_id),
                "created_by_full_name": actor_name(names, s.created_by_user_id),
                "created_at": s.created_at,
                "floor_count": counts.get(sid, 0),
                "latest_run": (
                    run_summary_out(
                        run,
                        session_version=int(s.version),
                        quota_table=states[int(s.academic_year)],
                        names=names,
                        current=inputs[sid],
                    )
                    if run is not None
                    else None
                ),
                **_scope_out(s, inputs[sid]),
            }
        )
    return {**_page(out, total, page, page_size), "can_create": bool(can_manage)}


async def get_session_out(
    db: AsyncSession, session_id: int, *, scope_kinds: Sequence[str], can_manage: bool
) -> Dict[str, Any]:
    """E3 — ``SessionOut``; không có, hoặc người gọi không thấy phạm vi ấy ⇒ 404 ``review_session_not_found``."""
    session = await session_or_404(db, session_id, scope_kinds=scope_kinds)
    return await build_session_out(db, session, can_manage=can_manage)


# ═══════════════════════════════════════════ E4 — thay toàn bộ điểm sàn ═══════════════════════════════════════════
async def replace_floors(
    db: AsyncSession,
    session_id: int,
    *,
    version: int,
    floors: Sequence[Tuple[int, Decimal]],
    actor_user_id: int,
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """E4 — thay TOÀN BỘ điểm sàn (mảng rỗng = xoá hết); ``version`` + 1. Lỗi đúng thứ tự hợp đồng §2 E4 (sau 422 của pydantic):
    400 ``review_floor_duplicate`` → 404 → (khoá năm, khoá dòng lần xét) → 409 ``REVIEW_SESSION_NOT_DRAFT`` → 409
    ``REVIEW_SESSION_STALE`` → 400 ``review_floor_bad_member`` (không có / đã xoá mềm / khác năm — đọc DƯỚI khoá năm, liệt kê đủ,
    tăng dần). Lỗi ⇒ không ghi gì (router không commit)."""
    pairs = [(int(oai), Decimal(score)) for oai, score in floors]
    trung = [oai for oai, n in Counter(oai for oai, _ in pairs).items() if n > 1]
    if trung:
        raise errors.review_floor_duplicate(trung)
    year, session = await _locked_session(db, session_id)
    require_session_action(session.status, ACTION_EDIT_FLOORS, session.scope_kind)
    if int(session.version) != int(version):
        raise errors.review_session_stale(int(session.version))
    gui = {oai for oai, _ in pairs}
    hop_le = {
        int(r.id)
        for r in await review_repo.read_academic_info_years(db, sorted(gui))
        if floor_member_accepted(r, year)
    }
    sai = gui - hop_le
    if sai:
        raise errors.review_floor_bad_member(sai, year)
    cu = await review_repo.delete_floors(db, session_id)
    moi = sorted(pairs)
    await review_repo.insert_floors(
        db, session_id=session_id, academic_year=year, floors=moi, updated_by_user_id=actor_user_id
    )
    # Giá trị CŨ chụp TRƯỚC ``update_session``: câu ``UPDATE`` ORM (``synchronize_session`` mặc định) GHI giá trị mới vào chính đối
    # tượng ``session`` trong identity map ⇒ đọc ``session.version`` SAU câu ấy là số MỚI — vết từng ghi ``old_value.version`` =
    # ``new_value.version`` (CI 23-11, ``test_e4_thay_toan_bo_san…``: 3 ≠ 2). Số trong CSDL vẫn đúng + 1 một lần.
    phien_ban_cu = int(session.version)
    phien_ban = phien_ban_cu + 1
    await review_repo.update_session(db, session_id, {"version": phien_ban})
    await _audit(
        db,
        session_id,
        AUDIT_ACTION_FLOORS_REPLACED,
        actor_user_id,
        old_value={"version": phien_ban_cu, "floors": _floors_json(cu)},
        new_value={"version": phien_ban, "floors": _floors_json(moi)},
    )
    await db.refresh(session)
    out = await build_session_out(db, session, can_manage=True)
    log.info("admission_review_floors_replaced", session_id=int(session_id), version=phien_ban, floor_count=len(moi),
             released_count=len(cu), actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ E5 — huỷ lần xét nháp ═══════════════════════════════════════════
async def cancel_session(
    db: AsyncSession, session_id: int, *, version: int, reason: str, actor_user_id: int
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """E5 — huỷ lần xét nháp, MỘT giao dịch (P4): khoá năm → dòng lần xét → kiểm ``draft`` + ``version`` → XOÁ MỌI SÀN (khi lần
    xét còn ``draft``) → ``cancelled`` (cuối, ``version`` + 1) → vết (lý do + danh sách sàn đã giải phóng). Run cũ không bị chạm
    (mức sàn đã dùng nằm trong ``inputs.floors`` của run). Lỗi: 404 → 409 ``REVIEW_SESSION_NOT_DRAFT`` → 409 ``REVIEW_SESSION_STALE``."""
    _, session = await _locked_session(db, session_id)
    require_session_action(session.status, ACTION_CANCEL, session.scope_kind)
    if int(session.version) != int(version):
        raise errors.review_session_stale(int(session.version))
    da_giai_phong = await review_repo.delete_floors(db, session_id)
    # Chụp TRƯỚC ``update_session`` (cùng lý do E4 ở trên): sau câu ``UPDATE`` ORM, ``session.version`` / ``session.status`` đã là
    # giá trị MỚI (``cancelled``) ⇒ vết sẽ ghi trạng thái cũ = ``cancelled``.
    cu = {"version": int(session.version), "status": session.status}
    phien_ban = cu["version"] + 1
    await review_repo.update_session(
        db,
        session_id,
        {
            "status": REVIEW_SESSION_CANCELLED,
            "version": phien_ban,
            "cancelled_by_user_id": int(actor_user_id),
            "cancelled_at": func.now(),
            "cancel_reason": reason,
        },
    )
    await _audit(
        db,
        session_id,
        AUDIT_ACTION_CANCELLED,
        actor_user_id,
        old_value=cu,
        new_value={"version": phien_ban, "status": REVIEW_SESSION_CANCELLED, "released_floors": _floors_json(da_giai_phong)},
        reason=reason,
    )
    await db.refresh(session)
    out = await build_session_out(db, session, can_manage=True)
    log.info("admission_review_session_cancelled", session_id=int(session_id), version=phien_ban,
             released_count=len(da_giai_phong), actor_id=actor_user_id)
    return out, None


# ═══════════════════════════════════════════ E6 (phản hồi) / E7 / E8 / E9 — đọc run ═══════════════════════════════════════════
async def _run_out_now(db: AsyncSession, session: models.AdmissionReviewSession, run: Any) -> Dict[str, Any]:
    """``RunOut`` với phần đọc LÚC GET (bảng chỉ tiêu hiện tại, họ tên người chạy — S3) — MỘT hàm cho E6 (phản hồi) và E8."""
    names = await review_repo.read_user_full_names(db, [run.requested_by_user_id])
    qt = await quota_table_state(db, session.academic_year)
    return run_out(
        run,
        session_version=int(session.version),
        quota_table=qt,
        names=names,
        current=await session_inputs_of(db, session, quota_table=qt),
    )


async def run_out_for(db: AsyncSession, session_id: int, run: Any) -> Dict[str, Any]:
    """``RunOut`` của một run vừa chạy (E6) — cùng hàm dựng với E8."""
    return await _run_out_now(db, await session_or_404(db, session_id, scope_kinds=REVIEW_SCOPE_KINDS), run)


async def list_runs(db: AsyncSession, session_id: int, *, page: int, page_size: int) -> Dict[str, Any]:
    """E7 — trang ``RunSummaryOut`` của một lần xét, sắp ``id`` GIẢM; lần xét không có ⇒ 404."""
    session = await session_or_404(db, session_id, scope_kinds=REVIEW_SCOPE_KINDS)  # E7–E9 chỉ Admin
    items, total = await review_repo.list_runs(db, session_id, offset=_offset(page, page_size), limit=page_size)
    if not items:
        return {**_page([], total, page, page_size), "scope_kind": session.scope_kind}
    qt = await quota_table_state(db, session.academic_year)
    names = await review_repo.read_user_full_names(db, [r.requested_by_user_id for r in items])
    current = await session_inputs_of(db, session, quota_table=qt)
    out = [
        run_summary_out(r, session_version=int(session.version), quota_table=qt, names=names, current=current) for r in items
    ]
    return {**_page(out, total, page, page_size), "scope_kind": session.scope_kind}


async def _run_or_404(db: AsyncSession, session_id: int, run_id: int) -> Tuple[models.AdmissionReviewSession, Any]:
    """Lần xét không có ⇒ 404 ``review_session_not_found``; run không có, thuộc lần xét khác, HOẶC không phải lượt kiểm ⇒ 404
    ``review_run_not_found`` — CÙNG thân (không lộ run có tồn tại ở lần xét khác)."""
    session = await session_or_404(db, session_id, scope_kinds=REVIEW_SCOPE_KINDS)  # E7–E9 chỉ Admin
    run = await review_repo.get_run(db, session_id, run_id)
    if run is None or run.kind != REVIEW_RUN_KIND_EVALUATE:
        raise errors.review_run_not_found()
    return session, run


async def get_run_out(db: AsyncSession, session_id: int, run_id: int) -> Dict[str, Any]:
    """E8 — ``RunOut``."""
    session, run = await _run_or_404(db, session_id, run_id)
    return await _run_out_now(db, session, run)


def _score_parts(row: Any) -> Optional[Dict[str, Any]]:
    parts = (row.subject_total, row.area_score, row.object_score, row.priority_total)
    if all(p is None for p in parts):
        return None
    return {
        "subject_total": format_score(row.subject_total),
        "area": format_score(row.area_score),
        "object": format_score(row.object_score),
        "priority_total": format_score(row.priority_total),
    }


def _considered_choice(row: Any) -> Optional[Dict[str, Any]]:
    if row.considered_choice_id is None:
        return None
    return {
        "choice_id": int(row.considered_choice_id),
        "display_order": int(row.considered_display_order),
        "offering_academic_info_id": int(row.considered_offering_academic_info_id),
        "offering_id": int(row.considered_offering_id),
        "admission_path_id": int(row.considered_admission_path_id),
        "major_code": row.considered_major_code,
        "major_name": row.considered_major_name,
        "offering_type": row.considered_offering_type,
    }


def seat_ties_out(ties: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Cột ``seat_ties`` của dòng ({giới hạn: {seats, tied}}) ⇒ mảng, thứ tự cố định theo ``SEAT_LIMIT_CODES``. Em không ở nhóm bằng điểm nào
    ⇒ rỗng. Dòng ghi trước khi có cột này mang ``{}``."""
    ties = ties or {}
    return [
        {"limit": limit, "seats": int(ties[limit]["seats"]), "tied": int(ties[limit]["tied"])}
        for limit in SEAT_LIMIT_CODES
        if limit in ties
    ]


def row_out(row: Any, person: Any) -> Dict[str, Any]:
    """``RowOut`` (hợp đồng §3.5). ``full_name`` / ``unit_id`` / ``unit_name`` (S7) từ ``person`` (đọc lúc GET, MỘT câu —
    ``review_repo.read_profile_people``); mọi trường khác từ dòng ĐÃ GHI của run (bất biến — điểm dạng chuỗi qua
    ``admission_review_rules.format_score``). Danh sách mã sắp tăng (hợp đồng §1.4)."""
    return {
        "profile_id": int(row.profile_id),
        "full_name": person.full_name if person is not None else None,
        "unit_id": person.unit_id if person is not None else None,
        "unit_name": person.unit_name if person is not None else None,
        "profile_status": row.profile_status,
        "tab": row.tab,
        "reason_codes": sorted(row.reason_codes or []),
        "flags": sorted(row.flags or []),
        "decision_hints": sorted(row.decision_hints or []),
        "document_gaps": row.document_gaps,
        "considered_choice": _considered_choice(row),
        "review_total": format_score(row.review_total),
        "score_parts": _score_parts(row),
        "floor_score": format_score(row.floor_score),
        "rank_in_major": row.rank_in_major,
        "within_seats": row.within_seats,
        "ethnic_priority_state": row.ethnic_priority_state,
        "per_choice": list(row.per_choice or []),
        "seat_ties": seat_ties_out(row.seat_ties),
        "prior_year_findings": list(row.prior_year_findings or []),
        "row_hash": row.row_hash,
    }


async def list_rows(
    db: AsyncSession,
    session_id: int,
    run_id: int,
    *,
    tab: Optional[str],
    offering_academic_info_id: Optional[int],
    reason_code: Optional[str],
    flag: Optional[str],
    page: int,
    page_size: int,
) -> Dict[str, Any]:
    """E9 — trang dòng kết quả (lọc kết hợp VÀ; thứ tự cố định — repository) + ``tab_counts`` của CẢ run (từ ``summary`` đã ghi).
    Run chưa xong ⇒ 409 ``REVIEW_RUN_NOT_DONE`` (chỉ có khi chạy nền — GĐ2-C)."""
    _, run = await _run_or_404(db, session_id, run_id)
    if run.status != REVIEW_RUN_DONE:
        raise errors.review_run_not_done(run.status)
    rows, total = await review_repo.list_rows(
        db,
        run_id,
        tab=tab,
        offering_academic_info_id=offering_academic_info_id,
        reason_code=reason_code,
        flag=flag,
        offset=_offset(page, page_size),
        limit=page_size,
    )
    people = await review_repo.read_profile_people(db, [r.profile_id for r in rows])
    out = _page([row_out(r, people.get(int(r.profile_id))) for r in rows], total, page, page_size)
    counts = {t: 0 for t in REVIEW_TABS}
    counts.update({str(k): int(v) for k, v in ((run.summary or {}).get("tab_counts") or {}).items()})
    out["tab_counts"] = counts
    return out


# ═══════════════════════════════ danh mục câu lý do (R2 nhóm 1, owner 26-11 — "một nguồn") ═══════════════════════════════
#: Câu dự phòng cho mã ``MISSING_GPA_OVERALL`` (bảng câu chữ 1.9, owner duyệt 26-11). Mã không còn sinh ra sau khi bỏ cổng điểm
#: TB (R1) nhưng dòng / ảnh chụp cũ có thể còn mang nó.
MISSING_GPA_OVERALL_SENTENCE = "Chưa có điểm trung bình chung"


def _sentence_case(text: str) -> str:
    """Viết hoa chữ cái ĐẦU (trình bày — bảng câu chữ nhóm 1: "mỗi câu thêm chữ hoa ở đầu"); phần còn lại giữ NGUYÊN văn."""
    return text[:1].upper() + text[1:]


def reason_catalog() -> Dict[str, str]:
    """``{mã: câu}`` cho màn Lần xét: câu lý do chặn của cổng Hội đồng (``council_set_gate_service.BLOCK_REASONS`` — MỘT nguồn,
    chính câu màn Hội đồng đang dùng; chỉ viết hoa chữ đầu, không sửa nghĩa) + ``MISSING_GPA_OVERALL``. Thứ tự: thứ tự của
    ``BLOCK_REASONS`` rồi mã dự phòng. Không đọc CSDL."""
    from app.services.admission_scoring_service import DisqualificationReason
    from app.services.council_set_gate_service import BLOCK_REASONS

    out = {code: _sentence_case(text) for code, text in BLOCK_REASONS.items()}
    out[DisqualificationReason.MISSING_GPA_OVERALL.value] = MISSING_GPA_OVERALL_SENTENCE
    return out
