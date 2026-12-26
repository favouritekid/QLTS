# app/services/kpi_planning_service.py
"""
Kế hoạch chỉ tiêu nhập học: lập, giao cho cán bộ, trả về đơn vị, ghi đè, điền thực đạt.

Mọi thao tác GHI đi theo một khuôn:

1. Khoá hàng kế hoạch đơn vị rồi mới đọc (``_lock_unit_year``). Đọc trước khoá sau thì
   hai người thao tác cùng lúc sẽ giao vượt chỉ tiêu đơn vị. Khoá và đọc HẾT rồi mới xem
   đồng hồ (``_open_month``): câu hỏi CSDL nào cũng có thể chờ qua nửa đêm. Lịch nghỉ
   cũng đọc ở bước này, nên từ lúc xem đồng hồ tới lúc ghi không còn câu đọc nào. Ghi và
   lưu vết cũng có thể phải chờ, nên xong hết thì xem đồng hồ lần nữa
   (``_require_still_open``).
2. ``kpi_allocation`` kiểm luật và đổi chỉ tiêu trên các hàng vừa nạp.
3. ``_refresh_months`` đếm lại ngày công và số ước tính của các tháng bị đổi.
4. Mỗi kế hoạch bị đổi có một dòng vết, trong cùng giao dịch.

Dịch vụ chỉ ``flush``; router ``commit``. Ném lỗi thì router bỏ cả giao dịch.
"""
import math
from dataclasses import dataclass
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
from app.services.calendar_service import count_working_days, read_year_calendar
from app.services.kpi_catalog import get_default, stored_number
from app.services.kpi_errors import KpiConflict, KpiRuleViolation
from app.services.kpi_resolver import WORKING_DAYS, days_worked, load_officer_years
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


def _refresh_months(
    plans: Iterable[KpiPlan], from_month: int, calendar_days: Mapping[int, int]
) -> None:
    """Đếm lại ngày công và số ước tính từ ``from_month``. KHÔNG chạm chỉ tiêu."""
    for plan in plans:
        for month in plan.months:
            if month.month >= from_month:
                _refresh_month(month, calendar_days[month.month])


# =============================================================================
# KHOÁ, NẠP, LƯU VẾT
# =============================================================================


def _open_month(fiscal_year: int) -> int:
    """Tháng đang mở NGAY LÚC NÀY. Thao tác ghi hỏi sau câu hỏi CSDL cuối cùng."""
    return ka.open_month(fiscal_year, datetime_helpers.today_vn())


def _require_still_open(fiscal_year: int, month: Optional[int] = None) -> None:
    """
    Gọi sau câu CSDL CUỐI CÙNG, với tháng sớm nhất vừa ghi.

    Sang tháng mới trong lúc đang ghi thì tháng ấy đã đóng: ném lỗi để bỏ cả lượt. Thao
    tác không ghi tháng nào thì để trống ``month``, chỉ cần năm ấy chưa đóng.
    """
    opened = _open_month(fiscal_year)
    if month is None:
        ka.require_open_year(fiscal_year, opened)
    else:
        ka.require_open_month(fiscal_year, month, opened)


@dataclass(kw_only=True)
class _YearBook(ka.UnitYearPlans):
    """Kế hoạch một năm của một đơn vị, kèm lịch nghỉ của năm ấy."""

    #: Ngày công theo lịch của từng tháng.
    calendar_days: Mapping[int, int]
    #: Lịch nghỉ còn thiếu gì; đủ thì ``None``.
    holiday_warning: Optional[str]


async def _unit_year(
    db: AsyncSession, unit_id: int, fiscal_year: int, *, lock: bool = False
) -> _YearBook:
    """Đọc hết những gì một thao tác cần, rồi mới hỏi tháng nào đang mở."""
    repo = KpiPlanningRepository(db)
    unit_plan = await repo.get_unit_plan(unit_id, fiscal_year, lock=lock)
    officer_plans = await repo.list_officer_plans(unit_id, fiscal_year, lock=lock)
    calendar = await read_year_calendar(db, fiscal_year)
    return _YearBook(
        unit_id=unit_id,
        fiscal_year=fiscal_year,
        open_month=_open_month(fiscal_year),
        unit_plan=unit_plan,
        officer_plans={plan.officer_id: plan for plan in officer_plans},
        officer_names={
            plan.officer_id: ka.display_name(plan.officer, plan.officer_id)
            for plan in officer_plans
        },
        calendar_days=calendar.working_days,
        holiday_warning=calendar.warning,
    )


async def _lock_unit_year(
    db: AsyncSession, unit_id: int, fiscal_year: int
) -> _YearBook:
    """
    Khoá hàng kế hoạch đơn vị, nạp lại nó, rồi mới đọc kế hoạch cán bộ.

    Lệnh ĐẦU TIÊN của mọi thao tác ghi, nên hai thao tác bất kỳ trong cùng đơn vị, cùng
    năm luôn nối đuôi nhau. Đơn vị chưa có kế hoạch thì khoá các hàng của cán bộ.
    """
    return await _unit_year(db, unit_id, fiscal_year, lock=True)


async def _lock_plan(db: AsyncSession, plan: KpiPlan) -> _YearBook:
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
    """
    Phần của kế hoạch mà vết phải kể lại được.

    Tháng không giao ghi ``None`` ở ``monthly_targets``. Số mà bản cũ để sót ở tháng ấy
    nằm riêng ở ``leftover_targets``: lần chia lại hay trả về sắp bỏ nó, nên vết phải
    giữ. Ghi chung một chỗ thì tháng vừa mở giao với đúng số ấy trông như không đổi gì.
    """
    leftover = [
        None if ka.is_allocated(month) else month.enrollment_target or None
        for month in plan.months
    ]
    return {
        "annual_enrollment_target": plan.annual_enrollment_target,
        "monthly_targets": [
            month.enrollment_target if ka.is_allocated(month) else None
            for month in plan.months
        ],
        "leftover_targets": leftover if any(leftover) else None,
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
    restated: Iterable[str] = (),
) -> None:
    """
    Một dòng vết cho một kế hoạch. Không có gì đổi thì không ghi.

    ``restated`` là những ô người dùng vừa đặt: đặt lại đúng số cũ cũng phải có vết, vì
    lý do, người đặt và giờ của lần trước bị thay.
    """
    changes = audit_service.detect_changes(before, after)
    for name in restated:
        changes.setdefault(name, {"old": before[name], "new": after[name]})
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


def _require_holidays(book: _YearBook) -> None:
    """Thiếu ngày lễ thì ngày công sai, nên chặn trước khi lập hoặc chia lại."""
    if book.holiday_warning is not None:
        raise KpiRuleViolation(
            "KPI_HOLIDAYS_INCOMPLETE",
            f"{book.holiday_warning}. Bổ sung lịch nghỉ rồi làm lại.",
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


def _require_covers_allocated(book: ka.UnitYearPlans, annual_target: int) -> None:
    """Đơn vị chưa có kế hoạch mà cán bộ đã giữ chỉ tiêu: số mới phải đủ cho họ."""
    if annual_target < book.allocated:
        raise KpiRuleViolation(
            "KPI_TARGET_BELOW_ALLOCATED",
            f"Cán bộ của đơn vị đang giữ {book.allocated} em trong năm "
            f"{book.fiscal_year}, nên chỉ tiêu đơn vị không thể thấp hơn số ấy.",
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
    _require_covers_allocated(book, annual_target)
    _require_holidays(book)

    plan = _blank_plan(
        unit_id,
        fiscal_year,
        sla_target=stored_number(sla_target),
        response_time_target=stored_number(response_time_target),
        seasonal_weights=seasonal_weights,
        created_by=created_by,
    )
    ka.assign(plan, annual_target, 1, ka.plan_weights(plan))
    _refresh_months([plan], 1, book.calendar_days)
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
    # Lập kế hoạch luôn chia đủ 12 tháng, nên chỉ cần năm ấy chưa đóng.
    _require_still_open(fiscal_year)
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
        plan.sla_target = stored_number(sla_target)
    if response_time_target is not None:
        plan.response_time_target = stored_number(response_time_target)
    changed = book.change_unit(annual_target, seasonal_weights)
    if changed:
        for p in changed:
            # Số em làm tròn có thể y nguyên, nên vết của cán bộ phải có tỷ trọng mới.
            p.seasonal_weights = plan.seasonal_weights
        _require_holidays(book)
        _refresh_months(changed, book.open_month, book.calendar_days)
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
    _require_still_open(plan.fiscal_year, book.open_month if changed else None)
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
    _require_still_open(plan.fiscal_year)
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
    _refresh_months(plans, book.open_month, book.calendar_days)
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
    _require_still_open(plan.fiscal_year, book.open_month)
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
        _require_covers_allocated(book, annual_target)
        from_month = 1
        if seasonal_weights is not None:
            seasonal_weights = ka.stored_weights(ka.validated_weights(seasonal_weights))
        trial.unit_plan = ka.PlanDraft(seasonal_weights=seasonal_weights)
        ka.assign(trial.unit_plan, annual_target, 1, trial.weights)
        stored_months = _blank_plan(unit_id, fiscal_year).months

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
            _refresh_month(row, book.calendar_days[row.month])
        row.current_target = stored.enrollment_target if saved is not None else None
        months.append(row)

    return {
        "annual_enrollment_target": annual_target,
        "current_annual_target": (
            saved.annual_enrollment_target if saved is not None else None
        ),
        "allocated": book.allocated,
        "from_month": from_month,
        "months": months,
        "holiday_warning": book.holiday_warning,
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
    seen_pool: Optional[int] = None,
    seen_remaining: Optional[int] = None,
    reason: str,
    user_id: int,
) -> Tuple[Dict[str, Any], Callback]:
    """
    MỘT đường cho giao mới, sửa, giao tiếp và lưu cả loạt, cả loạt trong một giao dịch.

    ``from_month=None`` là từ tháng đang mở. ``seen_pool`` và ``seen_remaining`` là phần
    đem chia đều và phần đơn vị chưa giao mà người bấm đang thấy; khác số thật thì từ chối.
    """
    _require_unit_plan(plan)
    book = await _lock_plan(db, plan)
    officer_ids = [item.officer_id for item in items]
    # Khoá cả tài khoản: chuyển đơn vị cùng lúc thì hai đơn vị có thể cùng giao một người.
    users = await KpiPlanningRepository(db).lock_users(officer_ids)
    elsewhere = await _plans_elsewhere(db, officer_ids, plan.unit_id, plan.fiscal_year)
    # Từ đây tới lúc quyết không còn câu hỏi CSDL nào.
    book.open_month = _open_month(plan.fiscal_year)
    if from_month is None:
        from_month = book.open_month
    before = {
        officer_id: _plan_state(officer_plan)
        for officer_id, officer_plan in book.officer_plans.items()
    }

    changed = book.allocate(
        items,
        from_month,
        seen_pool=seen_pool,
        seen_remaining=seen_remaining,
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
    for p in changed:
        first = from_month if p.officer_id in before else 1
        _refresh_months([p], first, book.calendar_days)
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
    _require_still_open(plan.fiscal_year, from_month)
    return {**_allocation_summary(book), "changed": len(changed)}, None


async def release_officer(
    db: AsyncSession,
    plan: KpiPlan,
    *,
    from_month: Optional[int] = None,
    seen_target: Optional[int] = None,
    seen_return: Optional[int] = None,
    reason: str,
    user_id: int,
) -> Tuple[Dict[str, Any], Callback]:
    """
    Trả phần còn lại của một cán bộ về đơn vị. ``from_month=None`` là từ tháng sau.

    ``seen_target`` và ``seen_return`` là chỉ tiêu năm và số em sẽ trả mà người bấm đang
    thấy; khác số thật thì từ chối. Không còn giữ em nào thì kế hoạch ấy bị xoá mềm.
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
    before, months_before = _plan_state(plan), _month_state(plan.months)
    returned = book.release(plan.officer_id, from_month, seen_target, seen_return)
    plan.is_active = plan.officer_id in book.officer_plans
    _refresh_months([plan], from_month, book.calendar_days)
    await db.flush()
    after, months_after = _plan_state(plan), _month_state(plan.months)
    # Tháng trả về mất luôn số đặt tay. Số máy ước tính cũng mất, nhưng không cần kể.
    for name, old in months_before.items():
        if old["overridden"] and not months_after[name]["overridden"]:
            before[name], after[name] = old, months_after[name]
    await _audit(db, plan, "released", before, after, user_id=user_id, reason=reason)
    _require_still_open(plan.fiscal_year, from_month)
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
    """
    Gợi ý chia đều. Chỉ đọc; người giao sửa rồi lưu bằng ``allocate_officers``.

    ``officer_ids`` là những người đang được chọn. Có người không còn nhận được thì từ
    chối như lúc giao, nêu đúng tên và lý do để người giao biết bỏ ai ra.
    """
    _require_unit_plan(plan)
    book = await _unit_year(db, plan.unit_id, plan.fiscal_year)
    if from_month is None:
        from_month = book.open_month
    user_repo = UserRepository(db)
    users: Dict[int, Any] = dict.fromkeys(officer_ids or ())
    users.update(
        (user.id, user)
        for user in [
            *await user_repo.get_by_ids(list(users)),
            *await user_repo.get_officers_by_unit(plan.unit_id),
        ]
    )
    elsewhere = await _plans_elsewhere(db, list(users), plan.unit_id, plan.fiscal_year)
    names = {}
    for officer_id, user in sorted(users.items()):
        refusal = book.refusal(
            officer_id, user, elsewhere.get(officer_id, ()), from_month
        )
        if refusal is None:
            names[officer_id] = ka.display_name(user, officer_id)
        elif officer_ids and officer_id in officer_ids:
            raise refusal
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
            checked[name] = stored_number(value)
    return checked


async def _lock_months(
    db: AsyncSession, months: Sequence[KpiPlanMonth]
) -> Dict[int, Tuple[KpiPlan, _YearBook]]:
    """
    Khoá như mọi thao tác ghi, rồi chắc rằng tháng nào cũng còn mở và đang được giao.

    Nhiều đơn vị thì khoá theo một thứ tự cố định, để hai loạt cùng lúc không chờ chéo;
    khoá đủ mọi kế hoạch rồi mới kiểm.

    Trả về ``{mã kế hoạch: (kế hoạch, sổ của đơn vị)}``: nạp lại có khoá làm mất
    ``month.plan``, sau hàm này phải lấy kế hoạch từ đây.
    """
    plans = {month.plan_id: month.plan for month in months}
    locked = {}
    for plan in sorted(
        plans.values(), key=lambda p: (p.unit_id, p.fiscal_year, p.id)
    ):
        locked[plan.id] = plan, await _lock_plan(db, plan)
    for month in months:
        year = plans[month.plan_id].fiscal_year
        ka.require_open_month(year, month.month, _open_month(year))
        if not ka.is_allocated(month):
            raise KpiRuleViolation(
                "KPI_MONTH_NOT_ALLOCATED",
                f"Tháng {month.month} không giao chỉ tiêu cho cán bộ này, "
                "nên không đặt mục tiêu cho tháng ấy được.",
            )
    return locked


async def _write_overrides(
    db: AsyncSession,
    months: Sequence[KpiPlanMonth],
    values: Mapping[str, Any],
    *,
    reason: str,
    user_id: int,
) -> None:
    locked = await _lock_months(db, months)
    before = [_month_state([month]) for month in months]
    for month in months:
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
    for month, old in zip(months, before):
        await _audit(
            db,
            locked[month.plan_id][0],
            "month_overridden",
            old,
            _month_state([month]),
            user_id=user_id,
            reason=reason,
            restated=[f"month_{month.month}.{name}" for name in values],
        )
    for month in months:
        _require_still_open(locked[month.plan_id][0].fiscal_year, month.month)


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
    await _write_overrides(db, months, values, reason=reason, user_id=user_id)
    return list(months), None


async def override_working_days(
    db: AsyncSession,
    month: KpiPlanMonth,
    *,
    working_days: int,
    reason: str,
    user_id: int,
) -> Tuple[KpiPlanMonth, Callback]:
    await _write_overrides(
        db, [month], {WORKING_DAYS: working_days}, reason=reason, user_id=user_id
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
    plan, book = (await _lock_months(db, [month]))[month.plan_id]
    before = _month_state([month])
    kept = {k: v for k, v in (month.overridden_fields or {}).items() if k not in names}
    if kept:
        month.overridden_fields = kept
    else:
        _clear_override(month)
    _refresh_month(month, book.calendar_days[month.month])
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
    _require_still_open(plan.fiscal_year, month.month)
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

    plan = await KpiPlanningRepository(db).get_plan_by_id(plan_id)
    if plan is None:
        raise ResourceNotFoundError("KpiPlan", plan_id)
    # Quản trị có thể đang đổi ngày công: khoá rồi mới đọc, như mọi thao tác ghi.
    await _lock_plan(db, plan)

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

    # Ngày công và giờ phản hồi của cán bộ: cùng số với trang cán bộ. Bản chép ở riêng
    # kế hoạch này không đủ: người ấy có thể còn kế hoạch ở đơn vị khác.
    officer_year = None
    if officer_id is not None:
        years = await load_officer_years(db, {officer_id: unit_id}, year)
        officer_year = years[officer_id]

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

    wd = days_worked(
        [pm] if officer_year is None else officer_year.allocated_rows(month),
        await count_working_days(db, year, month, before=counted_until),
        month_is_over=counted_until == month_end.date(),
    )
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
        if officer_year is None:
            response_hours = float(plan.response_time_target)
        else:
            response_hours = officer_year.target("response_time_hours", month)
        # Keep float precision: 1.5h → 1 hour 30 min, not 1h
        response_seconds = int(response_hours * 3600)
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
