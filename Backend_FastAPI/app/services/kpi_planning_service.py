# app/services/kpi_planning_service.py
"""
Kế hoạch chỉ tiêu nhập học: lập, giao cho cán bộ, trả về đơn vị, ghi đè, điền thực đạt.

Mọi thao tác GHI đi theo một khuôn:

1. Khoá hàng kế hoạch đơn vị rồi mới đọc (``_lock_unit_year``). Đọc trước khoá sau thì
   hai người thao tác cùng lúc sẽ giao vượt chỉ tiêu đơn vị.
2. ``kpi_allocation`` kiểm luật và đổi chỉ tiêu trên các hàng vừa nạp.
3. ``_refresh_months`` đếm lại ngày công và số ước tính của các tháng bị đổi.
4. Mỗi kế hoạch bị đổi có một dòng vết, trong cùng giao dịch.

Dịch vụ chỉ ``flush``; router ``commit``. Ném lỗi thì router bỏ cả giao dịch.
"""
import math
from datetime import datetime, time, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.constants import SYSTEM_CONSULTATION_METHOD
from app.models.config import KpiPlan, KpiPlanMonth
from app.repositories.kpi_planning_repository import (
    AUDIT_ENTITY,
    KpiPlanningRepository,
)
from app.repositories.user_repository import UserRepository
from app.services import audit_service
from app.services import kpi_allocation as ka
from app.services.calendar_service import count_working_days, get_holiday_status
from app.services.kpi_allocation import DEFAULT_ENROLLMENT_WEIGHTS
from app.services.kpi_catalog import get_default, get_sync_mapping
from app.services.kpi_errors import KpiConflict, KpiRuleViolation
from app.utils import datetime_helpers
from app.utils.exceptions import BusinessRuleViolation, ResourceNotFoundError

log = structlog.get_logger(__name__)

Callback = Optional[Callable]

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

DEFAULT_K_FACTOR = 7.0
DEFAULT_CONSULTATION_EFFECTIVENESS_FLOOR = 50.0

#: Mục tiêu tháng người dùng ghi đè được; không ghi đè thì ô ấy là số ước tính.
OVERRIDABLE_FIELDS = frozenset(
    {
        "consultations_daily",
        "conversion_rate",
        "win_rate",
        "consultation_effectiveness",
    }
)
WORKING_DAYS = "working_days"
#: Trần kỹ thuật của số lượt mỗi ngày, để số gõ nhầm không làm tràn cột.
MAX_CONSULTATIONS_DAILY = 10_000


# =============================================================================
# SỐ ƯỚC TÍNH VÀ NGÀY CÔNG
# =============================================================================


def compute_derived_kpis(
    m_t: int,
    wd_t: int,
    k_t: float,
    l_t: Optional[int],
    c_t: Optional[int],
) -> Dict[str, Any]:
    """
    Suy ngược bốn chỉ số của một tháng từ chỉ tiêu nhập học.

    Đây là số ƯỚC TÍNH, chỉ hiện ở màn hình lập kế hoạch; mục tiêu của cán bộ không lấy
    từ đây. Không tính được thì ``None``.
    """
    if wd_t == 0:
        return dict.fromkeys(OVERRIDABLE_FIELDS)

    floor = Decimal(str(DEFAULT_CONSULTATION_EFFECTIVENESS_FLOOR))
    if m_t == 0:
        return {
            "consultations_daily": 0,
            "conversion_rate": None,
            "win_rate": None,
            "consultation_effectiveness": floor,
        }

    leads = l_t if l_t is not None else 6 * m_t
    closed = c_t if c_t is not None else 3 * m_t
    return {
        "consultations_daily": math.ceil(m_t * k_t / wd_t),
        "conversion_rate": (
            Decimal(str(round(m_t / leads * 100, 2))) if leads > 0 else None
        ),
        "win_rate": Decimal(str(round(m_t / closed * 100, 2))) if closed > 0 else None,
        "consultation_effectiveness": floor,
    }


def _refresh_month(month: Any, calendar_days: Optional[int] = None) -> None:
    """
    Số ước tính của một tháng, chừa các ô người dùng ghi đè.

    ``calendar_days`` là ngày công theo lịch; ``None`` thì giữ ngày công đang có. Tháng
    không giao thì không có ghi đè và không có ước tính.
    """
    if not ka.is_allocated(month):
        _clear_override(month)
        for name in OVERRIDABLE_FIELDS:
            setattr(month, name, None)
    overridden = month.overridden_fields or {}
    if calendar_days is not None and WORKING_DAYS not in overridden:
        month.working_days = calendar_days
    if not ka.is_allocated(month):
        return
    estimates = compute_derived_kpis(
        month.enrollment_target,
        month.working_days,
        float(month.k_factor),
        month.lead_forecast,
        month.close_forecast,
    )
    for name, value in estimates.items():
        if name not in overridden:
            setattr(month, name, value)


async def _calendar_days(
    db: AsyncSession, fiscal_year: int, from_month: int
) -> Dict[int, int]:
    return {
        month: await count_working_days(db, fiscal_year, month)
        for month in range(from_month, ka.LAST_MONTH + 1)
    }


async def _refresh_months(
    db: AsyncSession, plans: Sequence[KpiPlan], from_month: int
) -> None:
    """Đếm lại ngày công và số ước tính từ ``from_month``. KHÔNG chạm chỉ tiêu."""
    if not plans:
        return
    days = await _calendar_days(db, plans[0].fiscal_year, from_month)
    for plan in plans:
        for month in plan.months:
            if month.month >= from_month:
                _refresh_month(month, days[month.month])


# =============================================================================
# KHOÁ, NẠP, LƯU VẾT
# =============================================================================


async def _unit_year(
    db: AsyncSession, unit_id: int, fiscal_year: int, *, lock: bool = False
) -> ka.UnitYearPlans:
    repo = KpiPlanningRepository(db)
    unit_plan = await repo.get_unit_plan(unit_id, fiscal_year, lock=lock)
    officer_plans = await repo.list_officer_plans(unit_id, fiscal_year, lock=lock)
    return ka.UnitYearPlans(
        unit_id=unit_id,
        fiscal_year=fiscal_year,
        open_month=ka.open_month(fiscal_year, datetime_helpers.today_vn()),
        unit_plan=unit_plan,
        officer_plans={plan.officer_id: plan for plan in officer_plans},
    )


async def _lock_unit_year(
    db: AsyncSession, unit_id: int, fiscal_year: int
) -> ka.UnitYearPlans:
    """
    Khoá hàng kế hoạch đơn vị, nạp lại nó, rồi mới đọc kế hoạch cán bộ.

    Lệnh ĐẦU TIÊN của mọi thao tác ghi, nên hai thao tác bất kỳ trong cùng đơn vị, cùng
    năm luôn nối đuôi nhau. Đơn vị chưa có kế hoạch thì khoá các hàng của cán bộ.
    """
    return await _unit_year(db, unit_id, fiscal_year, lock=True)


async def _lock_plan(db: AsyncSession, plan: KpiPlan) -> ka.UnitYearPlans:
    """Như ``_lock_unit_year``, và chắc rằng kế hoạch đang mở vẫn còn chạy."""
    book = await _lock_unit_year(db, plan.unit_id, plan.fiscal_year)
    running = [book.unit_plan, *book.officer_plans.values()]
    if not any(p is not None and p.id == plan.id for p in running):
        raise KpiConflict(
            "KPI_PLAN_STALE",
            "Kế hoạch này vừa bị xoá hoặc vừa trả hết về đơn vị. Tải lại trang.",
        )
    return book


def _require_unit_plan(plan: KpiPlan) -> None:
    if plan.officer_id is not None:
        raise KpiRuleViolation(
            "KPI_UNIT_PLAN_ONLY",
            "Thao tác này chỉ dùng cho kế hoạch đơn vị. "
            "Chỉ tiêu của cán bộ sửa ở Bảng chỉ tiêu.",
        )


def _plan_state(plan: KpiPlan) -> Dict[str, Any]:
    """Phần của kế hoạch mà vết phải kể lại được. Tháng không giao ghi ``None``."""
    return {
        "annual_enrollment_target": plan.annual_enrollment_target,
        "monthly_targets": [
            month.enrollment_target if ka.is_allocated(month) else None
            for month in plan.months
        ],
        "seasonal_weights": plan.seasonal_weights,
        "sla_target": float(plan.sla_target),
        "response_time_target": float(plan.response_time_target),
        "is_active": plan.is_active,
    }


def _month_state(months: Iterable[KpiPlanMonth]) -> Dict[str, Any]:
    """Ngày công, bốn mục tiêu và cờ ghi đè của từng tháng."""
    state: Dict[str, Any] = {}
    for month in months:
        overridden = month.overridden_fields or {}
        for name in sorted(OVERRIDABLE_FIELDS | {WORKING_DAYS}):
            value = getattr(month, name)
            state[f"month_{month.month}.{name}"] = {
                "value": float(value) if value is not None else None,
                "overridden": name in overridden,
            }
    return state


async def _audit(
    db: AsyncSession,
    plan: KpiPlan,
    action: str,
    before: Dict[str, Any],
    after: Dict[str, Any],
    *,
    user_id: Optional[int],
    reason: Optional[str],
) -> None:
    """Một dòng vết cho một kế hoạch. Không có gì đổi thì không ghi."""
    changes = audit_service.detect_changes(before, after)
    if changes:
        await audit_service.log_changes(
            db,
            AUDIT_ENTITY,
            plan.id,
            action,
            changes,
            actor_user_id=user_id,
            reason=reason,
        )


# =============================================================================
# KẾ HOẠCH ĐƠN VỊ
# =============================================================================


async def _require_holidays(db: AsyncSession, fiscal_year: int) -> None:
    """Thiếu ngày lễ thì ngày công sai, nên chặn trước khi lập hoặc chia lại."""
    status = await get_holiday_status(db, fiscal_year)
    if not status["is_complete"]:
        raise KpiRuleViolation(
            "KPI_HOLIDAYS_INCOMPLETE",
            f"{status['warning']}. Bổ sung lịch nghỉ rồi làm lại.",
        )


def _blank_plan(unit_id: int, fiscal_year: int, **fields: Any) -> KpiPlan:
    """Kế hoạch mới với đủ 12 tháng, chưa tháng nào được giao."""
    return KpiPlan(
        unit_id=unit_id,
        fiscal_year=fiscal_year,
        annual_enrollment_target=0,
        is_active=True,
        months=[
            KpiPlanMonth(
                month=month,
                enrollment_target=0,
                weight=ka.NOT_ALLOCATED,
                working_days=0,
                k_factor=Decimal(str(DEFAULT_K_FACTOR)),
                overridden_fields={},
            )
            for month in range(1, ka.LAST_MONTH + 1)
        ],
        **fields,
    )


async def _insert_unit_plan(
    db: AsyncSession,
    *,
    unit_id: int,
    fiscal_year: int,
    annual_target: int,
    sla_target: Any,
    response_time_target: Any,
    seasonal_weights: Optional[List[float]],
    created_by: Optional[int],
    action: str,
    reason: Optional[str],
) -> KpiPlan:
    """Lập mới và nhân bản đi chung đường này. Luôn chia đủ 12 tháng, kể cả giữa năm."""
    ka.validate_annual_target(annual_target)
    book = await _lock_unit_year(db, unit_id, fiscal_year)
    ka.require_open_year(fiscal_year, book.open_month)
    if book.unit_plan is not None:
        raise KpiConflict(
            "KPI_UNIT_PLAN_EXISTS", f"Đơn vị đã có kế hoạch năm {fiscal_year}."
        )
    if annual_target < book.allocated:
        raise KpiRuleViolation(
            "KPI_TARGET_BELOW_ALLOCATED",
            f"Cán bộ của đơn vị đang giữ {book.allocated} em trong năm {fiscal_year}, "
            "nên chỉ tiêu đơn vị không thể thấp hơn số ấy.",
        )
    await _require_holidays(db, fiscal_year)

    plan = _blank_plan(
        unit_id,
        fiscal_year,
        sla_target=Decimal(str(sla_target)),
        response_time_target=Decimal(str(response_time_target)),
        seasonal_weights=seasonal_weights,
        created_by=created_by,
    )
    ka.assign(plan, annual_target, 1, ka.plan_weights(plan))
    await _refresh_months(db, [plan], 1)
    db.add(plan)
    try:
        await db.flush()
    except IntegrityError as exc:
        # Chưa có hàng nào để khoá, nên hai người cùng lập thì chỉ mục duy nhất phân xử.
        raise KpiConflict(
            "KPI_UNIT_PLAN_EXISTS", f"Đơn vị vừa có kế hoạch năm {fiscal_year}."
        ) from exc
    await _audit(
        db, plan, action, {}, _plan_state(plan), user_id=created_by, reason=reason
    )
    return plan


async def create_plan(
    db: AsyncSession,
    *,
    unit_id: int,
    fiscal_year: int,
    annual_target: int,
    sla_target: Optional[float] = None,
    response_time_target: Optional[float] = None,
    seasonal_weights: Optional[List[float]] = None,
    created_by: Optional[int] = None,
) -> Tuple[KpiPlan, Callback]:
    """
    Lập kế hoạch đơn vị. Chỉ tiêu của cán bộ giao bằng ``allocate_officers``.

    Không nhập mục tiêu liên hệ đúng hạn và số giờ phản hồi thì lấy ở danh mục.
    """
    if seasonal_weights is not None:
        seasonal_weights = ka.stored_weights(ka.validated_weights(seasonal_weights))
    if sla_target is None:
        sla_target = get_default("sla_compliance_rate")
    if response_time_target is None:
        response_time_target = get_default("response_time_hours")
    if await db.get(models.OrganizationUnit, unit_id) is None:
        raise ResourceNotFoundError(detail="Không tìm thấy đơn vị.")
    plan = await _insert_unit_plan(
        db,
        unit_id=unit_id,
        fiscal_year=fiscal_year,
        annual_target=annual_target,
        sla_target=sla_target,
        response_time_target=response_time_target,
        seasonal_weights=seasonal_weights,
        created_by=created_by,
        action="created",
        reason=None,
    )
    return plan, None


async def clone_plan(
    db: AsyncSession, plan: KpiPlan, *, fiscal_year: int, created_by: int
) -> Tuple[KpiPlan, Callback]:
    """Chép kế hoạch đơn vị sang năm đang chạy hoặc năm sau."""
    _require_unit_plan(plan)
    this_year = datetime_helpers.today_vn().year
    if fiscal_year not in (this_year, this_year + 1):
        raise KpiRuleViolation(
            "KPI_CLONE_YEAR_INVALID",
            f"Chỉ nhân bản được sang năm {this_year} hoặc {this_year + 1}.",
        )
    new_plan = await _insert_unit_plan(
        db,
        unit_id=plan.unit_id,
        fiscal_year=fiscal_year,
        annual_target=plan.annual_enrollment_target,
        sla_target=plan.sla_target,
        response_time_target=plan.response_time_target,
        seasonal_weights=plan.seasonal_weights,
        created_by=created_by,
        action="cloned",
        reason=f"Nhân bản từ kế hoạch năm {plan.fiscal_year}",
    )
    return new_plan, None


async def update_plan(
    db: AsyncSession,
    plan: KpiPlan,
    *,
    annual_target: Optional[int] = None,
    sla_target: Optional[float] = None,
    response_time_target: Optional[float] = None,
    seasonal_weights: Optional[List[float]] = None,
    reason: str,
    user_id: int,
) -> Tuple[KpiPlan, Callback]:
    """
    Sửa kế hoạch đơn vị. Chỉ tiêu và tỷ trọng chia lại từ tháng đang mở.

    Giao diện luôn gửi đủ các ô. Ô nào giống số cũ thì không đổi gì, nên sửa riêng mục
    tiêu liên hệ không chạm tới chỉ tiêu.
    """
    _require_unit_plan(plan)
    book = await _lock_plan(db, plan)
    ka.require_open_year(plan.fiscal_year, book.open_month)
    plans = [plan, *book.officer_plans.values()]
    before = {p.id: _plan_state(p) for p in plans}

    if sla_target is not None:
        plan.sla_target = Decimal(str(sla_target))
    if response_time_target is not None:
        plan.response_time_target = Decimal(str(response_time_target))
    changed = book.change_unit(annual_target, seasonal_weights)
    if changed:
        await _require_holidays(db, plan.fiscal_year)
        await _refresh_months(db, changed, book.open_month)
    await db.flush()
    for p in plans:
        await _audit(
            db,
            p,
            "updated",
            before[p.id],
            _plan_state(p),
            user_id=user_id,
            reason=reason,
        )
    return plan, None


async def delete_plan(
    db: AsyncSession, plan: KpiPlan, *, reason: str, user_id: int
) -> Tuple[None, Callback]:
    """Xoá mềm kế hoạch đơn vị. Còn kế hoạch cán bộ thì từ chối."""
    _require_unit_plan(plan)
    book = await _lock_plan(db, plan)
    book.check_unit_deletable()
    before = _plan_state(plan)
    plan.is_active = False
    await db.flush()
    await _audit(
        db, plan, "deleted", before, _plan_state(plan), user_id=user_id, reason=reason
    )
    return None, None


async def regenerate_plan(
    db: AsyncSession, plan: KpiPlan, *, user_id: int
) -> Tuple[KpiPlan, Callback]:
    """
    "Tính lại" sau khi sửa lịch nghỉ: ngày công và số ước tính từ tháng đang mở.

    KHÔNG chạm chỉ tiêu nào. Kế hoạch đơn vị thì tính lại cho cả cán bộ của đơn vị, vì
    lịch nghỉ là của chung.
    """
    book = await _lock_plan(db, plan)
    ka.require_open_year(plan.fiscal_year, book.open_month)
    plans = [plan]
    if plan.officer_id is None:
        plans += book.officer_plans.values()
    before = {p.id: _month_state(p.months) for p in plans}
    await _refresh_months(db, plans, book.open_month)
    await db.flush()
    for p in plans:
        await _audit(
            db,
            p,
            "recalculated",
            before[p.id],
            _month_state(p.months),
            user_id=user_id,
            reason=None,
        )
    return plan, None


async def preview_plan(
    db: AsyncSession,
    *,
    unit_id: int,
    fiscal_year: int,
    annual_target: int,
    seasonal_weights: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    Xem trước: đúng các hàm của lúc lưu, chạy trên bản chép trong bộ nhớ.

    Đơn vị đã có kế hoạch năm ấy thì đây là xem trước khi SỬA, trả cả số đang lưu. Số bị
    từ chối lúc lưu thì ở đây cũng bị từ chối, cùng một câu.
    """
    ka.validate_annual_target(annual_target)
    book = await _unit_year(db, unit_id, fiscal_year)
    ka.require_open_year(fiscal_year, book.open_month)
    saved = book.unit_plan
    trial = book.copy()
    if saved is not None:
        from_month = book.open_month
        trial.change_unit(annual_target, seasonal_weights)
        stored_months = saved.months
    else:
        from_month = 1
        if seasonal_weights is not None:
            seasonal_weights = ka.stored_weights(ka.validated_weights(seasonal_weights))
        trial.unit_plan = ka.PlanDraft(seasonal_weights=seasonal_weights)
        ka.assign(trial.unit_plan, annual_target, 1, trial.weights)
        stored_months = _blank_plan(unit_id, fiscal_year).months

    days = await _calendar_days(db, fiscal_year, from_month)
    drafts = {month.month: month for month in trial.unit_plan.months}
    months = []
    for stored in stored_months:
        draft = drafts[stored.month]
        # Bản chép rời khỏi phiên CSDL: đổi gì trên nó cũng không được ghi xuống.
        row = SimpleNamespace(
            **{c.key: getattr(stored, c.key) for c in KpiPlanMonth.__table__.columns}
        )
        row.enrollment_target, row.weight = draft.enrollment_target, draft.weight
        if row.month >= from_month:
            _refresh_month(row, days[row.month])
        row.current_target = stored.enrollment_target if saved is not None else None
        months.append(row)

    holidays = await get_holiday_status(db, fiscal_year)
    return {
        "annual_enrollment_target": annual_target,
        "current_annual_target": (
            saved.annual_enrollment_target if saved is not None else None
        ),
        "allocated": book.allocated,
        "from_month": from_month,
        "months": months,
        "holiday_warning": holidays["warning"],
    }


# =============================================================================
# CHỈ TIÊU CỦA CÁN BỘ
# =============================================================================


async def _plans_elsewhere(
    db: AsyncSession, officer_ids: Sequence[int], unit_id: int, fiscal_year: int
) -> Dict[int, List[Tuple[str, KpiPlan]]]:
    """Kế hoạch đang chạy của những người ấy ở đơn vị KHÁC, kèm tên đơn vị."""
    found: Dict[int, List[Tuple[str, KpiPlan]]] = {}
    plans = await KpiPlanningRepository(db).list_plans_of_officers(
        officer_ids, fiscal_year
    )
    for plan in plans:
        if plan.unit_id != unit_id:
            found.setdefault(plan.officer_id, []).append((plan.unit.name, plan))
    return found


def _allocation_summary(book: ka.UnitYearPlans) -> Dict[str, Any]:
    """Con số của đơn vị sau khi giao hoặc trả về."""
    has_unit_plan = book.unit_plan is not None
    return {
        "unit_target": (
            book.unit_plan.annual_enrollment_target if has_unit_plan else None
        ),
        "allocated": book.allocated,
        "remaining": book.remaining if has_unit_plan else None,
    }


async def allocate_officers(
    db: AsyncSession,
    plan: KpiPlan,
    *,
    items: Sequence[ka.AllocationItem],
    from_month: Optional[int] = None,
    reason: str,
    user_id: int,
) -> Tuple[Dict[str, Any], Callback]:
    """
    MỘT đường cho giao mới, sửa, giao tiếp và lưu cả loạt, cả loạt trong một giao dịch.

    ``from_month=None`` là từ tháng đang mở.
    """
    _require_unit_plan(plan)
    book = await _lock_plan(db, plan)
    if from_month is None:
        from_month = book.open_month
    officer_ids = [item.officer_id for item in items]
    # Khoá cả tài khoản: chuyển đơn vị cùng lúc thì hai đơn vị có thể cùng giao một người.
    users = await KpiPlanningRepository(db).lock_users(officer_ids)
    elsewhere = await _plans_elsewhere(db, officer_ids, plan.unit_id, plan.fiscal_year)
    before = {
        officer_id: _plan_state(officer_plan)
        for officer_id, officer_plan in book.officer_plans.items()
    }

    changed = book.allocate(
        items,
        from_month,
        users=users,
        plans_elsewhere=elsewhere,
        new_plan=lambda officer_id: _blank_plan(
            plan.unit_id, plan.fiscal_year, officer_id=officer_id, created_by=user_id
        ),
    )
    for p in changed:
        # Chép cho đủ cột bắt buộc; không nơi nào đọc các ô này ở kế hoạch cán bộ.
        p.seasonal_weights = plan.seasonal_weights
        p.sla_target = plan.sla_target
        p.response_time_target = plan.response_time_target
    created = [p for p in changed if p.officer_id not in before]
    await _refresh_months(db, created, 1)
    await _refresh_months(
        db, [p for p in changed if p.officer_id in before], from_month
    )
    db.add_all(created)
    await db.flush()
    for p in changed:
        await _audit(
            db,
            p,
            "allocated",
            before.get(p.officer_id, {}),
            _plan_state(p),
            user_id=user_id,
            reason=reason,
        )
    return {**_allocation_summary(book), "changed": len(changed)}, None


async def release_officer(
    db: AsyncSession,
    plan: KpiPlan,
    *,
    from_month: Optional[int] = None,
    reason: str,
    user_id: int,
) -> Tuple[Dict[str, Any], Callback]:
    """
    Trả phần còn lại của một cán bộ về đơn vị. ``from_month=None`` là từ tháng sau.

    Không còn giữ em nào thì kế hoạch ấy bị xoá mềm.
    """
    if plan.officer_id is None:
        raise KpiRuleViolation(
            "KPI_OFFICER_PLAN_ONLY", "Chỉ trả về được chỉ tiêu đã giao cho cán bộ."
        )
    book = await _lock_plan(db, plan)
    if from_month is None:
        from_month = ka.default_release_month(
            plan.fiscal_year, datetime_helpers.today_vn()
        )
    before = _plan_state(plan)
    returned = book.release(plan.officer_id, from_month)
    plan.is_active = plan.officer_id in book.officer_plans
    await _refresh_months(db, [plan], from_month)
    await db.flush()
    await _audit(
        db, plan, "released", before, _plan_state(plan), user_id=user_id, reason=reason
    )
    return {
        **_allocation_summary(book),
        "from_month": from_month,
        "returned": returned,
        "kept": plan.annual_enrollment_target,
    }, None


async def suggest_allocations(
    db: AsyncSession,
    plan: KpiPlan,
    *,
    from_month: Optional[int] = None,
    officer_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Gợi ý chia đều. Chỉ đọc; người giao sửa rồi lưu bằng ``allocate_officers``."""
    _require_unit_plan(plan)
    book = await _unit_year(db, plan.unit_id, plan.fiscal_year)
    if from_month is None:
        from_month = book.open_month
    officers = await UserRepository(db).get_officers_by_unit(plan.unit_id)
    elsewhere = await _plans_elsewhere(
        db, [o.id for o in officers], plan.unit_id, plan.fiscal_year
    )
    names = {
        o.id: ka.display_name(o, o.id)
        for o in sorted(officers, key=lambda o: o.id)
        if book.can_receive(o, elsewhere.get(o.id, ()), from_month)
    }
    shares = book.suggest_even_shares(from_month, list(names), officer_ids)
    return {
        "from_month": from_month,
        "pool": book.pool_to_share(from_month),
        "remaining": book.remaining,
        "items": [
            {
                "officer_id": share.officer_id,
                "officer_name": names[share.officer_id],
                "chosen": share.chosen,
                "current_target": share.current,
                "add": share.add,
                "annual_target": share.total,
            }
            for share in shares
        ],
    }


# =============================================================================
# GHI ĐÈ TỪNG THÁNG
# =============================================================================


def _clear_override(month: Any) -> None:
    month.overridden_fields = {}
    month.override_reason = None
    month.overridden_by = None
    month.overridden_at = None


def _checked_overrides(overrides: Mapping[str, float]) -> Dict[str, Any]:
    """Tên ô và khoảng giá trị: lượt mỗi ngày là số nguyên, ba tỷ lệ là phần trăm."""
    checked: Dict[str, Any] = {}
    for name, value in overrides.items():
        if name not in OVERRIDABLE_FIELDS:
            raise KpiRuleViolation(
                "KPI_OVERRIDE_INVALID", f"Không ghi đè được ô “{name}”."
            )
        if name == "consultations_daily":
            if not 0 <= value <= MAX_CONSULTATIONS_DAILY or value != int(value):
                raise KpiRuleViolation(
                    "KPI_OVERRIDE_INVALID",
                    "Số lượt tư vấn mỗi ngày phải là số nguyên từ 0 tới "
                    f"{MAX_CONSULTATIONS_DAILY}.",
                )
            checked[name] = int(value)
        else:
            if not 0 <= value <= 100:
                raise KpiRuleViolation(
                    "KPI_OVERRIDE_INVALID", "Tỷ lệ phải từ 0 tới 100%."
                )
            checked[name] = Decimal(str(value))
    return checked


async def _lock_months(
    db: AsyncSession, months: Sequence[KpiPlanMonth]
) -> Dict[int, KpiPlan]:
    """
    Khoá như mọi thao tác ghi, rồi chắc rằng tháng nào cũng còn mở và đang được giao.

    Nhiều đơn vị thì khoá theo một thứ tự cố định, để hai loạt cùng lúc không chờ chéo.

    Trả về ``{mã kế hoạch: kế hoạch}``: nạp lại có khoá làm mất ``month.plan``, sau hàm
    này phải lấy kế hoạch từ đây.
    """
    plans = {month.plan_id: month.plan for month in months}
    for plan in sorted(
        plans.values(), key=lambda p: (p.unit_id, p.fiscal_year, p.id)
    ):
        book = await _lock_plan(db, plan)
        for month in months:
            if month.plan_id != plan.id:
                continue
            ka.require_open_month(plan.fiscal_year, month.month, book.open_month)
            if not ka.is_allocated(month):
                raise KpiRuleViolation(
                    "KPI_MONTH_NOT_ALLOCATED",
                    f"Tháng {month.month} không giao chỉ tiêu cho cán bộ này, "
                    "nên không đặt mục tiêu cho tháng ấy được.",
                )
    return plans


async def _write_overrides(
    db: AsyncSession,
    plan: KpiPlan,
    month: KpiPlanMonth,
    values: Mapping[str, Any],
    *,
    reason: str,
    user_id: int,
) -> None:
    before = _month_state([month])
    for name, value in values.items():
        setattr(month, name, value)
    month.overridden_fields = {
        **(month.overridden_fields or {}),
        **dict.fromkeys(values, True),
    }
    month.override_reason = reason
    month.overridden_by = user_id
    month.overridden_at = datetime.now(timezone.utc)
    _refresh_month(month)
    await db.flush()
    await _audit(
        db,
        plan,
        "month_overridden",
        before,
        _month_state([month]),
        user_id=user_id,
        reason=reason,
    )


async def override_months(
    db: AsyncSession,
    months: Sequence[KpiPlanMonth],
    *,
    overrides: Mapping[str, float],
    reason: str,
    user_id: int,
) -> Tuple[List[KpiPlanMonth], Callback]:
    """
    Đặt cùng một mức cho một hoặc nhiều tháng, cả loạt trong một giao dịch.

    Ghi đè trên kế hoạch ĐƠN VỊ là mức cho MỖI cán bộ của đơn vị.
    """
    values = _checked_overrides(overrides)
    plans = await _lock_months(db, months)
    for month in months:
        await _write_overrides(
            db, plans[month.plan_id], month, values, reason=reason, user_id=user_id
        )
    return list(months), None


async def override_working_days(
    db: AsyncSession,
    month: KpiPlanMonth,
    *,
    working_days: int,
    reason: str,
    user_id: int,
) -> Tuple[KpiPlanMonth, Callback]:
    plan = (await _lock_months(db, [month]))[month.plan_id]
    await _write_overrides(
        db, plan, month, {WORKING_DAYS: working_days}, reason=reason, user_id=user_id
    )
    return month, None


async def reset_month_override(
    db: AsyncSession,
    month: KpiPlanMonth,
    *,
    fields: Optional[Sequence[str]] = None,
    user_id: int,
) -> Tuple[KpiPlanMonth, Callback]:
    """
    Bỏ ghi đè: ngày công trả về lịch, mục tiêu trả về số ước tính.

    ``fields=None`` là bỏ hết, kể cả ngày công.
    """
    known = OVERRIDABLE_FIELDS | {WORKING_DAYS}
    names = known if fields is None else set(fields)
    if not names <= known:
        raise KpiRuleViolation(
            "KPI_OVERRIDE_INVALID",
            f"Không có ô ghi đè nào tên “{', '.join(sorted(names - known))}”.",
        )
    plan = (await _lock_months(db, [month]))[month.plan_id]
    before = _month_state([month])
    kept = {k: v for k, v in (month.overridden_fields or {}).items() if k not in names}
    if kept:
        month.overridden_fields = kept
    else:
        _clear_override(month)
    _refresh_month(
        month, await count_working_days(db, plan.fiscal_year, month.month)
    )
    await db.flush()
    await _audit(
        db,
        plan,
        "month_override_cleared",
        before,
        _month_state([month]),
        user_id=user_id,
        reason=None,
    )
    return month, None


# =============================================================================
# LỊCH SỬ
# =============================================================================


async def list_plan_history(
    db: AsyncSession, plan: KpiPlan, *, limit: int
) -> List[Dict[str, Any]]:
    """
    Ai đã đổi gì, lúc nào, vì sao. Mới nhất đứng trước.

    Kế hoạch đơn vị thì kèm cả vết của mọi kế hoạch cán bộ cùng đơn vị, cùng năm, kể cả
    kế hoạch đã trả hết về đơn vị.
    """
    rows = await KpiPlanningRepository(db).list_history(plan, limit=limit)
    return [
        {
            "id": entry.id,
            "plan_id": owner.id,
            "officer_id": owner.officer_id,
            "officer_name": (
                ka.display_name(owner.officer, owner.officer_id)
                if owner.officer_id is not None
                else None
            ),
            "action": entry.action,
            "changes": entry.changes or {},
            "reason": entry.reason,
            "actor_name": (
                ka.display_name(entry.actor, entry.actor_user_id)
                if entry.actor is not None
                else None
            ),
            "created_at": entry.created_at,
        }
        for entry, owner in rows
    ]


# =============================================================================
# ĐIỀN SỐ THỰC ĐẠT
# =============================================================================


async def fill_month_actuals(
    db: AsyncSession,
    plan_id: int,
    month: int,
    allow_current_month: bool = False,
) -> Tuple[KpiPlan, Callback]:
    """
    Fill actual performance fields for a completed month.

    Populates 6 actual fields on KpiPlanMonth:
      - actual_enrollments
      - actual_consultations_avg  (daily avg = total / working days already over)
      - actual_conversion_rate    (enrollments / new_leads * 100)
      - actual_win_rate           (enrollments / closed_leads * 100)
      - actual_consultation_effectiveness (enrollments / consulted_closed * 100)
      - actual_sla_compliance_rate (% leads with first response within SLA)

    Only fills completed months. Scoped to plan's unit/officer. Does NOT commit.
    """
    from sqlalchemy import select, func, literal_column
    from app.models.lead import Consultation, Lead
    from app.models.pipeline import ConsultationStatus, PipelineStage

    if not (1 <= month <= 12):
        raise BusinessRuleViolation(f"month phải trong 1..12, nhận {month}")

    repo = KpiPlanningRepository(db)
    plan = await repo.get_plan_by_id(plan_id, with_months=True)
    if plan is None:
        raise ResourceNotFoundError("KpiPlan", plan_id)

    # Guard: only fill completed months (not current or future)
    # P4: allow_current_month=True lets the daily sync task fill the current month
    today = datetime_helpers.today_vn()
    if plan.fiscal_year == today.year and month >= today.month:
        if not (allow_current_month and month == today.month):
            raise BusinessRuleViolation(
                f"Chỉ fill actuals cho tháng đã kết thúc. Tháng {month}/{plan.fiscal_year} chưa kết thúc."
            )
    if plan.fiscal_year > today.year:
        raise BusinessRuleViolation(
            f"Chỉ fill actuals cho tháng đã kết thúc. Năm {plan.fiscal_year} chưa bắt đầu."
        )

    pm = next((m for m in plan.months if m.month == month), None)
    if pm is None:
        raise ResourceNotFoundError("KpiPlanMonth", f"plan={plan_id}, month={month}")

    year = plan.fiscal_year
    month_start = datetime(year, month, 1, tzinfo=VN_TZ)
    month_end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=VN_TZ)

    officer_id = plan.officer_id
    unit_id = plan.unit_id

    def _lead_scope():
        f = [Lead.deleted_at.is_(None), Lead.unit_id == unit_id]
        if officer_id is not None:
            f.append(Lead.assigned_officer_id == officer_id)
        return f

    # --- 1. actual_enrollments ---
    enroll_count = (await db.execute(
        select(func.count(Lead.id))
        .join(PipelineStage, Lead.pipeline_stage_id == PipelineStage.id)
        .join(ConsultationStatus, Lead.consultation_status_id == ConsultationStatus.id)
        .where(
            *_lead_scope(),
            Lead.updated_at >= month_start, Lead.updated_at < month_end,
            PipelineStage.is_final_stage == True,  # noqa: E712
            ConsultationStatus.counts_for_funnel == True,  # noqa: E712
            ConsultationStatus.outcome_type == "positive",
        )
    )).scalar_one()
    pm.actual_enrollments = enroll_count

    # --- 2. actual_consultations_avg (human consultations / working days) ---
    # Tháng đang chạy: chỉ tính tới hết hôm qua, cả số lượt lẫn số ngày công.
    counted_until = min(month_end.date(), today)
    # Always join Lead to enforce unit scope (officer may have transferred units)
    consult_q = (
        select(func.count(Consultation.id))
        .join(Lead, Consultation.lead_id == Lead.id)
        .where(
            Consultation.deleted_at.is_(None),
            Consultation.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD),
            Consultation.consultation_date >= month_start,
            Consultation.consultation_date
            < datetime.combine(counted_until, time.min, tzinfo=VN_TZ),
            Lead.unit_id == unit_id,
        )
    )
    if officer_id is not None:
        consult_q = consult_q.where(Consultation.officer_id == officer_id)
    consult_count = (await db.execute(consult_q)).scalar_one()

    wd = await count_working_days(db, year, month, before=counted_until)
    if WORKING_DAYS in (pm.overridden_fields or {}):
        wd = min(wd, pm.working_days)
    pm.actual_consultations_avg = Decimal(str(round(consult_count / wd, 2))) if wd > 0 else None

    # --- 3. actual_conversion_rate (enrollments / new leads * 100) ---
    new_leads = (await db.execute(
        select(func.count(Lead.id)).where(
            *_lead_scope(),
            Lead.created_at >= month_start, Lead.created_at < month_end,
        )
    )).scalar_one()
    pm.actual_conversion_rate = Decimal(str(round(enroll_count / new_leads * 100, 2))) if new_leads > 0 else None

    # --- 4. actual_win_rate (enrollments / closed leads * 100) ---
    closed_leads = (await db.execute(
        select(func.count(Lead.id))
        .join(PipelineStage, Lead.pipeline_stage_id == PipelineStage.id)
        .where(
            *_lead_scope(),
            Lead.updated_at >= month_start, Lead.updated_at < month_end,
            PipelineStage.is_final_stage == True,  # noqa: E712
        )
    )).scalar_one()
    pm.actual_win_rate = Decimal(str(round(enroll_count / closed_leads * 100, 2))) if closed_leads > 0 else None

    # --- 5. actual_consultation_effectiveness (enrollments / consulted-then-closed * 100) ---
    consulted_closed = (await db.execute(
        select(func.count(func.distinct(Lead.id)))
        .join(PipelineStage, Lead.pipeline_stage_id == PipelineStage.id)
        .join(Consultation, Consultation.lead_id == Lead.id)
        .where(
            *_lead_scope(),
            Lead.updated_at >= month_start, Lead.updated_at < month_end,
            PipelineStage.is_final_stage == True,  # noqa: E712
            Consultation.deleted_at.is_(None),
            Consultation.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD),
        )
    )).scalar_one()
    pm.actual_consultation_effectiveness = (
        Decimal(str(round(enroll_count / consulted_closed * 100, 2))) if consulted_closed > 0 else None
    )

    # --- 6. actual_sla_compliance_rate (% leads with first response within SLA) ---
    assigned_in_month = (await db.execute(
        select(func.count(Lead.id)).where(
            *_lead_scope(),
            Lead.assigned_at >= month_start, Lead.assigned_at < month_end,
            Lead.assigned_officer_id.isnot(None),
        )
    )).scalar_one()

    if assigned_in_month > 0:
        # Số giờ phản hồi là của cả đơn vị; bản chép trên kế hoạch cán bộ có thể đã cũ.
        unit_plan = await repo.get_unit_plan(unit_id, year)
        # Keep float precision: 1.5h → 1 hour 30 min, not 1h
        response_seconds = int(
            float((unit_plan or plan).response_time_target) * 3600
        )
        sla_met = (await db.execute(
            select(func.count(func.distinct(Lead.id)))
            .join(Consultation, Consultation.lead_id == Lead.id)
            .where(
                *_lead_scope(),
                Lead.assigned_at >= month_start, Lead.assigned_at < month_end,
                Lead.assigned_officer_id.isnot(None),
                Consultation.deleted_at.is_(None),
                Consultation.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD),
                # First consultation must be AFTER assignment AND within SLA window
                Consultation.consultation_date >= Lead.assigned_at,
                Consultation.consultation_date <= Lead.assigned_at + func.make_interval(
                    0, 0, 0, 0, 0, 0, literal_column(str(response_seconds))
                ),
            )
        )).scalar_one()
        pm.actual_sla_compliance_rate = Decimal(str(round(sla_met / assigned_in_month * 100, 2)))
    else:
        pm.actual_sla_compliance_rate = None

    await db.flush()

    log.info(
        "fill_month_actuals completed",
        plan_id=plan_id, month=month,
        enrollments=enroll_count,
        consult_avg=str(pm.actual_consultations_avg),
        conv_rate=str(pm.actual_conversion_rate),
        win_rate=str(pm.actual_win_rate),
    )
    return plan, None


# =============================================================================
# ĐỒNG BỘ CŨ: tác vụ ngày 1 hằng tháng còn gọi, gỡ cùng tác vụ ấy
# =============================================================================

KPI_SYNC_MAPPING = get_sync_mapping()


def distribute_by_largest_remainder(
    annual_target: int,
    weights: List[float],
) -> List[int]:
    """
    Distribute annual_target across N buckets using Largest Remainder Method.

    Guarantees: sum(result) == annual_target exactly.
    Handles both diff > 0 (weights sum < 1) and diff < 0 (weights sum > 1).
    """
    exact = [annual_target * w for w in weights]
    floored = [math.floor(x) for x in exact]

    diff = annual_target - sum(floored)

    n = len(weights)
    remainders = [(i, exact[i] - floored[i]) for i in range(n)]
    remainders.sort(key=lambda x: x[1], reverse=True)

    if diff > 0:
        for i in range(diff):
            floored[remainders[i][0]] += 1
    elif diff < 0:
        for i in range(abs(diff)):
            floored[remainders[-(i + 1)][0]] -= 1

    return floored


async def sync_plan_to_kpi_config(
    db: AsyncSession,
    plan: KpiPlan,
    month: int,
    target_officer_id: Optional[int] = None,
) -> Dict[str, int]:
    """
    Push KPI plan targets into KpiConfig (7 monthly KPIs) + KpiTarget (1 annual KPI)
    for active officers in the plan's unit.

    Args:
        plan: KpiPlan (with months eager-loaded)
        month: Target month (1-12)
        target_officer_id: If set, sync only this officer (for orphan officer plans).
                           If None, sync all active officers in unit.

    Resolution order per officer:
      1. Officer plan (if exists) → use officer plan's month data
      2. Unit plan (fallback) → use this plan's month data

    Idempotent: upserts by unique scope (officer_id, kpi_code, period_type,
    effective_year, effective_month). Running twice produces the same result.

    NULL derived KPI → COALESCE to 0 (spec §8.3: prevents DEFAULT_KPIS fallback).
    Does NOT commit — caller (Celery task) commits.

    Returns: {"officers_synced": N, "configs_upserted": N}
    """
    from sqlalchemy import select
    from app.models.config import KpiConfig, KpiTarget
    from app.models.user import User
    from app.repositories.kpi_planning_repository import KpiPlanningRepository

    repo = KpiPlanningRepository(db)
    stats = {"officers_synced": 0, "configs_upserted": 0}

    # --- Find the target plan month ---
    plan_month = None
    if plan.months:
        plan_month = next((m for m in plan.months if m.month == month), None)
    if plan_month is None:
        log.warning("sync_plan_to_kpi_config: month not found", plan_id=plan.id, month=month)
        return stats

    # --- Get officers to sync ---
    if target_officer_id is not None:
        # Orphan officer plan: verify officer is active + belongs to this unit
        row = (await db.execute(
            select(User.id, User.unit_id)
            .where(
                User.id == target_officer_id,
                User.unit_id == plan.unit_id,
                User.role == "officer",
                User.status == "active",
            )
        )).one_or_none()
        officers = [row] if row is not None else []
    else:
        # Unit plan: sync all active officers in unit
        result = await db.execute(
            select(User.id, User.unit_id)
            .where(
                User.unit_id == plan.unit_id,
                User.role == "officer",
                User.status == "active",
            )
        )
        officers = result.all()

    if not officers:
        log.info("sync: no officers to sync", unit_id=plan.unit_id)
        return stats

    for officer_id, officer_unit_id in officers:
        # --- Resolve effective plan: officer plan > unit plan ---
        effective_plan = plan
        effective_month_data = plan_month

        officer_plan = await repo.get_active_plan_by_scope(
            unit_id=plan.unit_id,
            fiscal_year=plan.fiscal_year,
            officer_id=officer_id,
            with_months=True,
        )
        if officer_plan is not None:
            effective_plan = officer_plan
            opm = next((m for m in officer_plan.months if m.month == month), None)
            if opm is not None:
                effective_month_data = opm

        # --- Upsert 7 KPI monthly → KpiConfig ---
        for mapping in KPI_SYNC_MAPPING:
            kpi_code = mapping["kpi_code"]
            period_type = mapping["period_type"]

            # Read value from correct source
            if mapping["source"] == "month":
                raw_value = getattr(effective_month_data, mapping["field"])
            else:  # "plan"
                raw_value = getattr(effective_plan, mapping["field"])

            # COALESCE NULL → 0 (spec §8.3)
            target_value = float(raw_value) if raw_value is not None else 0.0

            # Upsert: find existing monthly record for this exact scope
            existing = await _find_monthly_kpi_config(
                db, kpi_code=kpi_code, period_type=period_type,
                officer_id=officer_id, unit_id=plan.unit_id,
                effective_year=plan.fiscal_year, effective_month=month,
            )

            if existing is not None:
                existing.target_value = target_value
                existing.source_plan_id = effective_plan.id
            else:
                db.add(KpiConfig(
                    kpi_code=kpi_code,
                    target_value=target_value,
                    period_type=period_type,
                    officer_id=officer_id,
                    unit_id=plan.unit_id,
                    effective_month=month,
                    effective_year=plan.fiscal_year,
                    source_plan_id=effective_plan.id,
                    is_active=True,
                ))
            stats["configs_upserted"] += 1

        # --- Upsert enrollments_annual → KpiTarget ---
        # V1 fix: only create/update KpiTarget when officer has own plan
        if officer_plan is not None:
            # Officer has own plan → use officer plan target (source of truth)
            annual_target_value = officer_plan.annual_enrollment_target
        else:
            # Officer has NO plan → skip KpiTarget upsert entirely
            # (sync only pushes KpiConfig monthly, not KpiTarget for plan-less officers)
            annual_target_value = None

        if annual_target_value is not None:
            existing_target = await _find_annual_kpi_target(
                db, officer_id=officer_id, unit_id=plan.unit_id,
                fiscal_year=plan.fiscal_year,
            )
            if existing_target is not None:
                existing_target.annual_target = annual_target_value
            else:
                db.add(KpiTarget(
                    kpi_code="enrollments_annual",
                    annual_target=annual_target_value,
                    fiscal_year=plan.fiscal_year,
                    officer_id=officer_id,
                    unit_id=plan.unit_id,
                    is_active=True,
                    achieved_ytd=0,
                ))
            stats["configs_upserted"] += 1
        # else: skip — officer has no plan, target managed by admin or assign_officer_quota

        stats["officers_synced"] += 1

    await db.flush()

    log.info(
        "sync_plan_to_kpi_config completed",
        plan_id=plan.id, month=month,
        officers=stats["officers_synced"],
        upserted=stats["configs_upserted"],
    )
    return stats


async def _find_monthly_kpi_config(
    db: AsyncSession,
    kpi_code: str,
    period_type: str,
    officer_id: int,
    unit_id: int,
    effective_year: int,
    effective_month: int,
):
    """Find existing active monthly KpiConfig record (for upsert)."""
    from sqlalchemy import select
    from app.models.config import KpiConfig

    result = await db.execute(
        select(KpiConfig).where(
            KpiConfig.kpi_code == kpi_code,
            KpiConfig.period_type == period_type,
            KpiConfig.officer_id == officer_id,
            KpiConfig.unit_id == unit_id,
            KpiConfig.effective_year == effective_year,
            KpiConfig.effective_month == effective_month,
            KpiConfig.is_active == True,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def _find_annual_kpi_target(
    db: AsyncSession,
    officer_id: int,
    unit_id: int,
    fiscal_year: int,
):
    """Find existing active annual KpiTarget record (for upsert)."""
    from sqlalchemy import select
    from app.models.config import KpiTarget

    result = await db.execute(
        select(KpiTarget).where(
            KpiTarget.kpi_code == "enrollments_annual",
            KpiTarget.officer_id == officer_id,
            KpiTarget.unit_id == unit_id,
            KpiTarget.fiscal_year == fiscal_year,
            KpiTarget.is_active == True,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


def _clamp(value: float, lo: float, hi: float) -> float:
    """Clamp value to [lo, hi]."""
    return max(lo, min(hi, value))


async def recalibrate_factors(
    db: AsyncSession,
    plan_id: int,
    up_to_month: int,
) -> Tuple[KpiPlan, Callback]:
    """
    Auto-calibration: use actual data from recent months to update k_t, L_t, C_t
    for future months. Then regenerate derived KPIs for those months.

    Damping (spec §2.3):
      - First calibration (no actuals exist): ±30%
      - Subsequent calibrations: ±15%

    Only updates months > up_to_month (future). Does NOT commit.

    Args:
        plan_id: KPI plan ID
        up_to_month: Current month (inclusive). Months after this are recalibrated.

    Returns: (KpiPlan, callback)
    """
    if not (1 <= up_to_month <= 12):
        raise BusinessRuleViolation(f"up_to_month phải trong 1..12, nhận {up_to_month}")

    from sqlalchemy import select, exists
    from app.services.historical_metrics_service import (
        get_historical_k_factor,
        get_historical_lead_count,
        get_historical_close_count,
    )
    from app.repositories.kpi_planning_repository import KpiPlanningRepository

    repo = KpiPlanningRepository(db)
    plan = await repo.get_plan_by_id(plan_id, with_months=True)
    if plan is None:
        raise ResourceNotFoundError("KpiPlan", plan_id)

    # --- Detect is_first_calibration (spec §2.3) ---
    # Check if ANY plan month in this scope has actual_enrollments filled
    has_actuals = (await db.execute(
        select(
            exists().where(
                KpiPlanMonth.plan_id == plan.id,
                KpiPlanMonth.actual_enrollments.isnot(None),
            )
        )
    )).scalar()
    is_first_calibration = not has_actuals

    # Damping bounds
    if is_first_calibration:
        damping_lo, damping_hi = 0.70, 1.30  # ±30%
    else:
        damping_lo, damping_hi = 0.85, 1.15  # ±15%

    # --- Get historical factors ---
    officer_id = plan.officer_id
    unit_id = plan.unit_id

    new_k = await get_historical_k_factor(
        db, officer_id=officer_id, unit_id=unit_id,
        reference_year=plan.fiscal_year, reference_month=up_to_month,
    )

    calibrated_count = 0

    # --- Update future months ---
    months_by_num = {m.month: m for m in plan.months}
    for month_num in range(up_to_month + 1, 13):
        pm = months_by_num.get(month_num)
        if pm is None:
            continue

        overridden = pm.overridden_fields or {}

        # k_factor: always update (not in OVERRIDABLE_FIELDS, it's an input factor)
        current_k = float(pm.k_factor)
        if current_k > 0:
            damped_k = _clamp(new_k, current_k * damping_lo, current_k * damping_hi)
        else:
            damped_k = new_k  # current=0 → pass-through (no meaningful bounds)
        pm.k_factor = Decimal(str(round(damped_k, 2)))

        # L_t: lead_forecast
        m_t = pm.enrollment_target
        new_l = await get_historical_lead_count(
            db, officer_id=officer_id, unit_id=unit_id,
            reference_year=plan.fiscal_year, reference_month=up_to_month,
            default_m_t=m_t,
        )
        if new_l is not None:
            current_l = pm.lead_forecast if pm.lead_forecast is not None else 6 * m_t
            if current_l > 0:
                damped_l = _clamp(new_l, current_l * damping_lo, current_l * damping_hi)
            else:
                damped_l = new_l
            pm.lead_forecast = max(1, round(damped_l))

        # C_t: close_forecast
        new_c = await get_historical_close_count(
            db, officer_id=officer_id, unit_id=unit_id,
            reference_year=plan.fiscal_year, reference_month=up_to_month,
            default_m_t=m_t,
        )
        if new_c is not None:
            current_c = pm.close_forecast if pm.close_forecast is not None else 3 * m_t
            if current_c > 0:
                damped_c = _clamp(new_c, current_c * damping_lo, current_c * damping_hi)
            else:
                damped_c = new_c
            pm.close_forecast = max(1, round(damped_c))

        # Regenerate derived KPIs for this month (respects overridden_fields)
        derived = compute_derived_kpis(
            m_t, pm.working_days, float(pm.k_factor),
            pm.lead_forecast, pm.close_forecast,
        )
        for field, value in derived.items():
            if field not in overridden:
                setattr(pm, field, value)

        calibrated_count += 1

    await db.flush()

    log.info(
        "recalibrate_factors completed",
        plan_id=plan_id, up_to_month=up_to_month,
        is_first=is_first_calibration,
        damping=f"{damping_lo:.0%}/{damping_hi:.0%}",
        months_calibrated=calibrated_count,
    )
    return plan, None


# =============================================================================
# REBALANCE ENROLLMENT TARGETS — monthly shortfall redistribution (V3)
# =============================================================================

async def rebalance_enrollment_targets(
    db: AsyncSession,
    plan_id: int,
    up_to_month: int,
) -> Tuple[KpiPlan, Callback]:
    """
    Rebalance enrollment targets for future months based on actual performance.

    Algorithm:
      1. achieved_ytd = sum(actual_enrollments for months <= up_to_month)
      2. remaining = annual_target - achieved_ytd
      3. If remaining <= 0: set all future months target = 0
      4. If remaining > 0: redistribute via Largest Remainder with re-normalized weights
      5. Regenerate derived KPIs for affected months (respects overridden_fields)

    Only applies to officer plans (unit plans are never rebalanced).
    Does NOT commit.
    """
    if not (1 <= up_to_month <= 12):
        raise BusinessRuleViolation(f"up_to_month phải trong 1..12, nhận {up_to_month}")

    from app.repositories.kpi_planning_repository import KpiPlanningRepository

    repo = KpiPlanningRepository(db)
    plan = await repo.get_plan_by_id(plan_id, with_months=True)
    if plan is None:
        raise ResourceNotFoundError("KpiPlan", plan_id)

    # Hard-guard — chỉ officer plans
    if plan.officer_id is None:
        raise BusinessRuleViolation(
            f"Rebalance chỉ áp dụng cho officer plans. "
            f"Plan {plan_id} là unit plan (officer_id=NULL)."
        )

    months_by_num = {m.month: m for m in plan.months}

    # 1. Sum actuals for completed months
    achieved_ytd = 0
    for m_num in range(1, up_to_month + 1):
        pm = months_by_num.get(m_num)
        if pm is not None and pm.actual_enrollments is not None:
            achieved_ytd += pm.actual_enrollments

    # 2. Calculate remaining
    remaining = plan.annual_enrollment_target - achieved_ytd

    # 3. Get future months and their weights
    future_months = [m_num for m_num in range(up_to_month + 1, 13)]
    if not future_months:
        return plan, None  # No future months to rebalance

    weights_list: List[float]
    if plan.seasonal_weights:
        weights_list = plan.seasonal_weights
    else:
        weights_list = [DEFAULT_ENROLLMENT_WEIGHTS[m] for m in range(1, 13)]

    future_weights = [weights_list[m - 1] for m in future_months]
    total_fw = sum(future_weights)

    if remaining <= 0:
        # Exceeded target — set all future months to 0
        for m_num in future_months:
            pm = months_by_num.get(m_num)
            if pm is not None:
                pm.enrollment_target = 0
                overridden = pm.overridden_fields or {}
                derived = compute_derived_kpis(
                    0, pm.working_days, float(pm.k_factor),
                    pm.lead_forecast, pm.close_forecast,
                )
                for field, value in derived.items():
                    if field not in overridden:
                        setattr(pm, field, value)
    elif total_fw > 0:
        # Redistribute remaining via Largest Remainder
        normalized = [w / total_fw for w in future_weights]
        future_targets = distribute_by_largest_remainder(max(0, remaining), normalized)

        for idx, m_num in enumerate(future_months):
            pm = months_by_num.get(m_num)
            if pm is not None:
                pm.enrollment_target = future_targets[idx]
                overridden = pm.overridden_fields or {}
                derived = compute_derived_kpis(
                    future_targets[idx], pm.working_days, float(pm.k_factor),
                    pm.lead_forecast, pm.close_forecast,
                )
                for field, value in derived.items():
                    if field not in overridden:
                        setattr(pm, field, value)

    await db.flush()

    log.info(
        "rebalance_enrollment_targets completed",
        plan_id=plan_id, up_to_month=up_to_month,
        achieved_ytd=achieved_ytd, remaining=remaining,
        future_months=len(future_months),
    )
    return plan, None
