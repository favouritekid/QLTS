# app/services/kpi_history_service.py
"""Canh sổ người phụ trách: phép kiểm mỗi đêm và phép đối soát.

Hai đường dùng CHUNG một phép hỏi (:func:`_find_problem`) và cùng một thứ tự khoá (``kpi_history_repository``). Khác nhau ở quyền:

* kiểm đêm chỉ được MỞ khoảng ngừng ghi, không bao giờ tự nhận bộ ghi mới là đúng;
* đối soát là cách DUY NHẤT đóng khoảng, vì chỉ nó khoá ``lead``, kiểm lại định nghĩa bộ ghi và chụp lại mọi em trước khi đóng.

Dịch vụ chỉ ``flush``; tác vụ Celery và script mới ``commit``.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.kpi_history import KpiHistoryControl, KpiHistoryGap
from app.repositories import kpi_history_repository as repo
from app.repositories.kpi_history_repository import AssignmentInGap
from app.utils.datetime_helpers import format_vn_datetime
from app.utils.exceptions import BusinessRuleViolation

log = structlog.get_logger(__name__)

#: Dấu hiệu bộ ghi khác lần đạt gần nhất: từng bị tắt, thay, hoặc xoá rồi tạo lại.
REASON_WRITER_CHANGED = "writer_changed"
#: Có em mà dòng cuối trong sổ khác người hoặc đơn vị hiện tại.
REASON_LEAD_MISMATCH = "lead_mismatch"
#: Có dòng không nối được với dòng đứng trước.
REASON_CHAIN_BROKEN = "chain_broken"
#: Sổ hiện khớp nhưng khoảng ngừng ghi cũ chưa ai đối soát.
REASON_GAP_STILL_OPEN = "gap_still_open"

#: Khoảng ngừng ghi bắt đầu trước lần kiểm đạt gần nhất ngần này: việc đụng bộ ghi có thể xảy ra ngay sau lượt đọc của lần kiểm ấy.
GAP_LOOKBACK = timedelta(days=1)
CLOSED_BY_MAX_LENGTH = KpiHistoryGap.__table__.c.closed_by.type.length


@dataclass(frozen=True)
class LedgerProblem:
    reason: str
    lead_count: int = 0


@dataclass(frozen=True)
class ReconcileTask:
    """Việc phải đối soát: có khoảng đang mở, hoặc có lỗi chưa ai mở khoảng, hoặc cả hai."""

    trigger_mark: Optional[str]
    gap: Optional[KpiHistoryGap]
    from_at: datetime
    reason: str
    #: Giờ đóng khoảng, cũng là giờ của lượt chụp lại.
    to_at: datetime


@dataclass(frozen=True)
class NightlyCheckResult:
    ok: bool
    reason: Optional[str] = None
    lead_count: int = 0


@dataclass(frozen=True)
class ReconcileResult:
    #: Có khoảng để đóng. Chạy thử thì là "sẽ đóng".
    closed: bool
    gap_id: Optional[int] = None
    reason: Optional[str] = None
    from_at: Optional[datetime] = None
    to_at: Optional[datetime] = None
    snapshot_rows: int = 0
    paid_lead_ids: List[int] = field(default_factory=list)
    assignments: List[AssignmentInGap] = field(default_factory=list)


async def _find_problem(db: AsyncSession, control: KpiHistoryControl) -> Optional[LedgerProblem]:
    """Sổ có lỗi gì không. Dấu hiệu bộ ghi hỏi trước: nó đổi thì hai câu sau không còn nói lên điều gì."""
    if await repo.read_trigger_mark(db) != control.trigger_mark:
        return LedgerProblem(REASON_WRITER_CHANGED)
    mismatched = await repo.count_leads_not_matching_last_row(db)
    if mismatched:
        return LedgerProblem(REASON_LEAD_MISMATCH, mismatched)
    broken = await repo.count_leads_with_broken_chain(db)
    if broken:
        return LedgerProblem(REASON_CHAIN_BROKEN, broken)
    return None


def _gap_start(control: KpiHistoryControl) -> datetime:
    return control.last_ok_at - GAP_LOOKBACK


async def run_nightly_check(db: AsyncSession) -> NightlyCheckResult:
    """Đạt thì dời ``last_ok_at``; không đạt thì giữ khoảng ngừng ghi mở và ``last_ok_at`` đứng yên, nên đêm sau vẫn đỏ."""
    control = await repo.lock_history_control(db)
    problem = await _find_problem(db, control)
    if problem is not None:
        if await repo.get_open_gap(db) is None:
            await repo.insert_open_gap(
                db, from_at=_gap_start(control), detected_at=await repo.clock_now(db), reason=problem.reason
            )
        return NightlyCheckResult(ok=False, reason=problem.reason, lead_count=problem.lead_count)
    if await repo.get_open_gap(db) is not None:
        return NightlyCheckResult(ok=False, reason=REASON_GAP_STILL_OPEN)
    control.last_ok_at = await repo.clock_now(db)
    await db.flush()
    return NightlyCheckResult(ok=True)


async def _closing_time(db: AsyncSession, from_at: datetime) -> datetime:
    """Giờ CSDL lúc này, đòi phải SAU mọi mốc đã có trong sổ; không thì ném lỗi.

    Đồng hồ vừa bị chỉnh lùi thì chờ nó đuổi kịp, KHÔNG lấy một giờ ở tương lai: chuỗi xếp theo giờ, nên dòng chụp mang giờ tương lai đè lên
    mọi lần giao, của mọi em, từ nay tới giờ ấy. Lấy thẳng giờ lúc này thì dòng chụp lại nằm trước lần giao nó phải khép. Trong lúc chờ,
    kiểm đêm vẫn đỏ và khoảng ngừng ghi chưa đóng, nên không ai đọc nhầm.
    """
    newest = await repo.newest_row_time(db)
    now = await repo.clock_now(db)
    latest = from_at if newest is None else max(from_at, newest)
    if latest >= now:
        raise BusinessRuleViolation(
            f"Đồng hồ CSDL đang chậm {math.ceil((latest - now).total_seconds())} giây so với mốc muộn nhất của sổ "
            f"({format_vn_datetime(latest)} +07:00): đồng hồ vừa bị chỉnh lùi, hoặc sổ có dòng mang giờ sai. Chưa đóng khoảng nào. Qua mốc ấy "
            "thì chạy lại; mốc ấy còn xa thì báo quản trị."
        )
    return now


async def _find_reconcile_task(db: AsyncSession, control: KpiHistoryControl) -> Optional[ReconcileTask]:
    """``None`` khi sổ không lỗi và không có khoảng nào mở. Chỉ đọc. Bộ ghi chưa về đúng nguyên bản, hay đồng hồ đang lùi, thì ném lỗi."""
    # Đọc dấu TRƯỚC khi kiểm và lưu đúng dấu ấy: hàm bị thay sau lượt kiểm thì kiểm đêm thấy dấu khác, không nhận nó làm chuẩn.
    mark = await repo.read_trigger_mark(db)
    faults = await repo.find_writer_faults(db)
    if faults:
        raise BusinessRuleViolation("Bộ ghi sổ người phụ trách chưa đúng nguyên bản: " + "; ".join(faults) + ".")
    problem = await _find_problem(db, control)
    gap = await repo.get_open_gap(db)
    if gap is None and problem is None:
        return None
    from_at, reason = (gap.from_at, gap.reason) if gap is not None else (_gap_start(control), problem.reason)
    return ReconcileTask(mark, gap, from_at, reason, await _closing_time(db, from_at))


async def reconcile(db: AsyncSession, *, closed_by: str, apply: bool) -> ReconcileResult:
    """Đóng khoảng ngừng ghi. Từ ``to_at`` trở đi sổ đáng tin nhờ lượt chụp lại; khoảng đã đóng vẫn nằm đó để câu tính đọc.

    Sổ không có lỗi và không có khoảng mở thì không ghi gì. Bộ ghi chưa về đúng nguyên bản, hay đồng hồ đang lùi (:func:`_closing_time`), thì ném lỗi, không đóng.

    Hai chế độ đi CHUNG lượt hỏi đầu, nên chạy thử nói không có gì để làm thì ghi thật cũng dừng ở đó, chưa khoá bảng nào. Có việc thì
    ``apply=True`` mới khoá và hỏi lại dưới khoá; ``apply=False`` trả về những gì sẽ ghi nếu ghi ngay lúc ấy, không chạy câu ghi nào và không
    khoá ``lead``. Ghi rồi hoàn tác không thay được: dãy số của hai bảng vẫn tiến, và người đang lưu em phải chờ.

    Đồng hồ lùi trong lúc đang ghi thì câu cuối cùng ném lỗi. Lùi SAU khi đã ghi xong thì không ai chặn được: lần giao kế tiếp nằm trước dòng
    chụp, kiểm đêm đỏ và mở khoảng mới.
    """
    closed_by = closed_by.strip()
    if not closed_by:
        raise BusinessRuleViolation("Phải ghi tên người đối soát.")
    if len(closed_by) > CLOSED_BY_MAX_LENGTH:
        raise BusinessRuleViolation(f"Tên người đối soát dài {len(closed_by)} ký tự, sổ chỉ chứa được {CLOSED_BY_MAX_LENGTH}.")
    control = await repo.lock_history_control(db)
    task = await _find_reconcile_task(db, control)
    if task is not None and apply:
        await repo.lock_leads(db, still_to_read=repo.PAYMENT_TABLES)
        task = await _find_reconcile_task(db, control)
    if task is None:
        return ReconcileResult(closed=False)

    gap, from_at, to_at, reason = task.gap, task.from_at, task.to_at, task.reason
    if apply:
        if gap is None:
            gap = await repo.insert_open_gap(db, from_at=from_at, detected_at=to_at, reason=reason)
        snapshot_rows = await repo.insert_snapshot_of_every_lead(db, to_at)
        gap.to_at = to_at
        gap.closed_by = closed_by
        control.trigger_mark = task.trigger_mark
        control.last_ok_at = to_at
        await db.flush()
        log.info("lead_officer_history.reconciled", gap_id=gap.id, reason=reason, snapshot_rows=snapshot_rows)
    else:
        snapshot_rows = await repo.count_leads(db)
    result = ReconcileResult(
        closed=True,
        gap_id=gap.id if gap is not None else None,
        reason=reason,
        from_at=from_at,
        to_at=to_at,
        snapshot_rows=snapshot_rows,
        paid_lead_ids=await repo.list_leads_paid_between(db, from_at, to_at),
        assignments=await repo.list_assignments_between(db, from_at, to_at),
    )
    if apply:
        # Câu cuối cùng trước khi nơi gọi commit: dòng muộn nhất của sổ lúc này là chính các dòng vừa chụp ở ``to_at``.
        await _closing_time(db, to_at)
    return result
