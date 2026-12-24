# app/routers/kpi_planning.py
"""
Kế hoạch chỉ tiêu nhập học (quản trị; quản lý xem và ghi đè mục tiêu tháng của đơn vị mình).

Kế hoạch ĐƠN VỊ: lập, sửa, nhân bản, xoá, tính lại, xem trước.
Chỉ tiêu CÁN BỘ: giao (``allocations``), gợi ý chia đều, trả về đơn vị (``release``).

ARCHITECTURE: Pattern A (Router → Service → Repository)
IDOR: mọi truy cập theo id đi qua dependency ở ``deps.py`` (404 khi ngoài phạm vi).

Mỗi đường ghi dựng xong thân trả về rồi mới ``commit``: dựng hỏng thì không có gì được
lưu, thay vì trả 500 trong khi dữ liệu đã vào.
"""
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import deps
from app.database import get_db
from app.models import User
from app.models.config import KpiPlan, KpiPlanMonth
from app.repositories.kpi_planning_repository import KpiPlanningRepository
from app.schemas.kpi_planning import (
    AllocateRequest,
    AllocateResponse,
    AllocationSuggestionResponse,
    BatchOverrideRequest,
    BatchOverrideResponse,
    HolidayCreate,
    HolidayListResponse,
    HolidayResponse,
    HolidaySeedResponse,
    HolidayStatusResponse,
    HolidayUpdate,
    KpiPlanCloneRequest,
    KpiPlanCreate,
    KpiPlanDelete,
    KpiPlanHistoryEntry,
    KpiPlanListResponse,
    KpiPlanPreview,
    KpiPlanPreviewResponse,
    KpiPlanResponse,
    KpiPlanUpdate,
    MonthOverrideRequest,
    MonthOverrideResponse,
    MonthResetRequest,
    ReleaseRequest,
    ReleaseResponse,
    WorkingDaysOverrideRequest,
)
from app.services import kpi_planning_service
from app.services.calendar_service import get_holiday_status
from app.services.kpi_allocation import AllocationItem
from app.utils.exceptions import ResourceNotFoundError

router = APIRouter(
    prefix="/api/admin/kpi-planning",
    tags=["Admin - KPI Planning"],
)

# =============================================================================
# SECURITY GATEWAY DEPENDENCIES
# =============================================================================
AdminDep = Depends(deps.require_admin)
AdminOrManagerDep = Depends(deps.require_admin_or_manager)


async def _save(db: AsyncSession, callback: Any) -> None:
    await db.commit()
    if callback:
        await callback()


# =============================================================================
# KẾ HOẠCH ĐƠN VỊ
# =============================================================================

@router.post(
    "/plans",
    response_model=KpiPlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a unit KPI plan",
)
async def create_plan(
    data: KpiPlanCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Lập kế hoạch đơn vị, chia chỉ tiêu ra đủ 12 tháng. Chỉ quản trị."""
    plan, callback = await kpi_planning_service.create_plan(
        db,
        unit_id=data.unit_id,
        fiscal_year=data.fiscal_year,
        annual_target=data.annual_enrollment_target,
        sla_target=data.sla_target,
        response_time_target=data.response_time_target,
        seasonal_weights=data.seasonal_weights,
        created_by=current_user.id,
    )
    response = KpiPlanResponse.model_validate(plan)
    await _save(db, callback)
    return response


@router.get(
    "/plans",
    response_model=KpiPlanListResponse,
    summary="List KPI plans",
)
async def list_plans(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
    fiscal_year: Optional[int] = Query(None, ge=2020, le=2100),
    unit_id: Optional[int] = Query(None),
    officer_id: Optional[int] = Query(None),
    unit_plans_only: bool = Query(
        False, description="Chỉ kế hoạch đơn vị, bỏ kế hoạch của từng cán bộ"
    ),
    is_active: Optional[bool] = Query(True),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    """
    List KPI plans with pagination and filters.

    IDOR: Manager sees only their own unit's plans (scope_unit_id forced).
    Admin sees all.
    """
    repo = KpiPlanningRepository(db)

    # IDOR: Manager scope forced at query layer. Gói B (owner 26-11 Q-B4): chưa gán đơn vị ⇒ 403, và Quản lý KHÔNG còn
    # nhánh rơi về ``unit_id`` do client gửi (trước đây ``scope_unit_id=None`` ⇒ repository dùng ``unit_id`` của client ⇒
    # Quản lý không đơn vị chọn được đơn vị bất kỳ). Bộ lọc ``unit_id`` của client chỉ còn ý nghĩa với Quản trị.
    scope_unit_id = None
    if current_user.role == "manager":
        scope_unit_id = deps.manager_unit_scope_or_deny(current_user)
        unit_id = None

    plans, total = await repo.list_plans(
        fiscal_year=fiscal_year,
        unit_id=unit_id,
        officer_id=officer_id,
        unit_plans_only=unit_plans_only,
        is_active=is_active,
        scope_unit_id=scope_unit_id,
        skip=skip,
        limit=limit,
    )

    return KpiPlanListResponse(items=plans, total=total, skip=skip, limit=limit)


@router.get(
    "/plans/{plan_id}",
    response_model=KpiPlanResponse,
    summary="Get KPI plan detail with 12 months",
)
async def get_plan(
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
):
    """
    Get a single KPI plan with all 12 monthly breakdowns.

    IDOR enforced by get_kpi_plan_for_user dependency.
    """
    return plan


@router.put(
    "/plans/{plan_id}",
    response_model=KpiPlanResponse,
    summary="Update a unit KPI plan",
)
async def update_plan(
    data: KpiPlanUpdate,
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """
    Sửa kế hoạch đơn vị, kèm lý do. Chỉ tiêu và tỷ trọng chia lại từ tháng đang mở.

    Chỉ quản trị.
    """
    plan, callback = await kpi_planning_service.update_plan(
        db,
        plan,
        annual_target=data.annual_enrollment_target,
        sla_target=data.sla_target,
        response_time_target=data.response_time_target,
        seasonal_weights=data.seasonal_weights,
        reason=data.reason,
        user_id=current_user.id,
    )
    response = KpiPlanResponse.model_validate(plan)
    await _save(db, callback)
    return response


@router.delete(
    "/plans/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft-delete a unit KPI plan",
)
async def delete_plan(
    data: KpiPlanDelete,
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Xoá mềm kế hoạch đơn vị, kèm lý do. Còn kế hoạch cán bộ thì 400. Chỉ quản trị."""
    _, callback = await kpi_planning_service.delete_plan(
        db, plan, reason=data.reason, user_id=current_user.id
    )
    await _save(db, callback)


@router.post(
    "/plans/{plan_id}/clone",
    response_model=KpiPlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Clone a unit KPI plan to a new fiscal year",
)
async def clone_plan(
    data: KpiPlanCloneRequest,
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Chép kế hoạch đơn vị sang năm đang chạy hoặc năm sau. Chỉ quản trị."""
    new_plan, callback = await kpi_planning_service.clone_plan(
        db, plan, fiscal_year=data.fiscal_year, created_by=current_user.id
    )
    response = KpiPlanResponse.model_validate(new_plan)
    await _save(db, callback)
    return response


@router.post(
    "/plans/{plan_id}/regenerate",
    response_model=KpiPlanResponse,
    summary="Recount working days and estimates",
)
async def regenerate_plan(
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """
    Đếm lại ngày công và số ước tính từ tháng đang mở, chừa các ô đã ghi đè.

    Không chạm chỉ tiêu. Kế hoạch đơn vị thì tính lại cho cả cán bộ. Chỉ quản trị.
    """
    plan, callback = await kpi_planning_service.regenerate_plan(
        db, plan, user_id=current_user.id
    )
    response = KpiPlanResponse.model_validate(plan)
    await _save(db, callback)
    return response


@router.post(
    "/plans/preview",
    response_model=KpiPlanPreviewResponse,
    summary="Preview a unit KPI plan (dry-run)",
)
async def preview_plan(
    data: KpiPlanPreview,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
):
    """
    Xem trước số sẽ lưu, cạnh số đang lưu. Không ghi gì.

    Quản lý chỉ xem được đơn vị mình (404).
    """
    if current_user.role == "manager":
        if data.unit_id != deps.manager_unit_scope_or_deny(current_user):
            raise ResourceNotFoundError(detail="Không tìm thấy đơn vị.")
    return await kpi_planning_service.preview_plan(
        db,
        unit_id=data.unit_id,
        fiscal_year=data.fiscal_year,
        annual_target=data.annual_enrollment_target,
        seasonal_weights=data.seasonal_weights,
    )


# =============================================================================
# CHỈ TIÊU CỦA CÁN BỘ
# =============================================================================

@router.post(
    "/plans/{plan_id}/allocations",
    response_model=AllocateResponse,
    summary="Allocate enrollment targets to officers",
)
async def allocate_officers(
    data: AllocateRequest,
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
) -> Dict[str, Any]:
    """
    Giao mới, sửa, giao tiếp, lưu cả loạt chỉ tiêu cán bộ của một kế hoạch đơn vị.

    Cả loạt được hoặc cả loạt không. Chỉ quản trị.
    """
    result, callback = await kpi_planning_service.allocate_officers(
        db,
        plan,
        items=[
            AllocationItem(
                officer_id=item.officer_id,
                annual_target=item.annual_target,
                seen_target=item.current_target,
            )
            for item in data.items
        ],
        from_month=data.from_month,
        reason=data.reason,
        user_id=current_user.id,
    )
    await _save(db, callback)
    return result


@router.get(
    "/plans/{plan_id}/allocations/suggestion",
    response_model=AllocationSuggestionResponse,
    summary="Suggest an even split of the remaining target",
)
async def suggest_allocations(
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
    from_month: Optional[int] = Query(None, ge=1, le=12),
    officer_ids: Optional[List[int]] = Query(
        None, description="Các cán bộ được chọn. Để trống: máy chọn người chưa được giao."
    ),
) -> Dict[str, Any]:
    """Gợi ý chia đều phần các tháng còn lại. Không ghi gì. Chỉ quản trị."""
    return await kpi_planning_service.suggest_allocations(
        db, plan, from_month=from_month, officer_ids=officer_ids
    )


@router.post(
    "/plans/{plan_id}/release",
    response_model=ReleaseResponse,
    summary="Return an officer's remaining target to the unit",
)
async def release_officer(
    data: ReleaseRequest,
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
) -> Dict[str, Any]:
    """Trả phần còn lại của một cán bộ về đơn vị (id là kế hoạch cán bộ). Chỉ quản trị."""
    result, callback = await kpi_planning_service.release_officer(
        db,
        plan,
        from_month=data.from_month,
        reason=data.reason,
        user_id=current_user.id,
    )
    await _save(db, callback)
    return result


@router.get(
    "/plans/{plan_id}/history",
    response_model=List[KpiPlanHistoryEntry],
    summary="Change history of a KPI plan",
)
async def get_plan_history(
    plan: Annotated[KpiPlan, Depends(deps.get_kpi_plan_with_deleted_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(100, ge=1, le=500),
) -> List[Dict[str, Any]]:
    """
    Ai đã đổi gì, lúc nào, vì sao. Mở được cả kế hoạch đã xoá.

    Kế hoạch đơn vị thì kèm lịch sử của mọi cán bộ trong đơn vị năm ấy.
    """
    return await kpi_planning_service.list_plan_history(db, plan, limit=limit)


# =============================================================================
# HOLIDAY STATUS (Phase A9)
# =============================================================================

@router.get(
    "/holidays/status/{year}",
    response_model=HolidayStatusResponse,
    summary="Check holiday calendar completeness for a year",
)
async def holiday_status(
    year: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
):
    """
    Check if holiday_calendar is sufficiently seeded for the given year.

    Returns total holidays, whether lunar holidays are present, and a warning
    message if the calendar is incomplete. Used by Admin Dashboard to show
    a banner when holidays need to be configured for the next year.
    """
    return await get_holiday_status(db, year)


# =============================================================================
# GHI ĐÈ MỤC TIÊU THÁNG
# =============================================================================

@router.put(
    "/months/{month_id}/override",
    response_model=MonthOverrideResponse,
    summary="Override KPI targets of a plan month",
)
async def override_month(
    data: MonthOverrideRequest,
    month: Annotated[KpiPlanMonth, Depends(deps.get_kpi_plan_month_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
):
    """
    Đặt mục tiêu cho một tháng, từ tháng đang mở. Các ô ghi đè trước đó giữ nguyên.

    Trên kế hoạch ĐƠN VỊ, số nhập vào là mức cho MỖI cán bộ.
    """
    months, callback = await kpi_planning_service.override_months(
        db,
        [month],
        overrides=data.overrides,
        reason=data.reason,
        user_id=current_user.id,
    )
    response = MonthOverrideResponse.model_validate(months[0])
    await _save(db, callback)
    return response


@router.post(
    "/months/{month_id}/reset",
    response_model=MonthOverrideResponse,
    summary="Clear overrides of a plan month",
)
async def reset_month(
    data: MonthResetRequest,
    month: Annotated[KpiPlanMonth, Depends(deps.get_kpi_plan_month_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
):
    """
    Bỏ ghi đè. ``fields=null`` là bỏ hết, kể cả ngày công (trả về lịch).
    """
    month, callback = await kpi_planning_service.reset_month_override(
        db, month, fields=data.fields, user_id=current_user.id
    )
    response = MonthOverrideResponse.model_validate(month)
    await _save(db, callback)
    return response


@router.put(
    "/months/batch-override",
    response_model=BatchOverrideResponse,
    summary="Override same fields for multiple plan months",
)
async def batch_override_months(
    data: BatchOverrideRequest,
    months: Annotated[
        List[KpiPlanMonth], Depends(deps.get_kpi_plan_months_for_user)
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
):
    """Đặt cùng một mức cho nhiều tháng; cả loạt được hoặc cả loạt không."""
    months, callback = await kpi_planning_service.override_months(
        db,
        months,
        overrides=data.overrides,
        reason=data.reason,
        user_id=current_user.id,
    )
    response = BatchOverrideResponse(
        updated=len(months),
        months=[MonthOverrideResponse.model_validate(m) for m in months],
    )
    await _save(db, callback)
    return response


@router.put(
    "/months/{month_id}/working-days",
    response_model=MonthOverrideResponse,
    summary="Override working days for a plan month",
)
async def override_working_days(
    data: WorkingDaysOverrideRequest,
    month: Annotated[KpiPlanMonth, Depends(deps.get_kpi_plan_month_for_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Đặt số ngày công của một tháng, tính lại số ước tính. Chỉ quản trị."""
    month, callback = await kpi_planning_service.override_working_days(
        db,
        month,
        working_days=data.working_days,
        reason=data.reason,
        user_id=current_user.id,
    )
    response = MonthOverrideResponse.model_validate(month)
    await _save(db, callback)
    return response


# =============================================================================
# HOLIDAY CRUD (spec §7)
# =============================================================================

@router.get(
    "/holidays",
    response_model=HolidayListResponse,
    summary="List holidays",
)
async def list_holidays(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
    year: Optional[int] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    """List holidays with optional year filter. Admin/Manager."""
    from sqlalchemy import select, func
    from app.models.config import HolidayCalendar

    query = select(HolidayCalendar)
    count_query = select(func.count(HolidayCalendar.id))
    if year is not None:
        query = query.where(HolidayCalendar.year == year)
        count_query = count_query.where(HolidayCalendar.year == year)

    total = (await db.execute(count_query)).scalar_one()
    result = await db.execute(
        query.order_by(HolidayCalendar.date).offset(skip).limit(limit)
    )
    items = list(result.scalars().all())
    return HolidayListResponse(items=items, total=total)


@router.post(
    "/holidays",
    response_model=HolidayResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create holiday",
)
async def create_holiday(
    data: HolidayCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Create a new holiday entry. Admin only."""
    from datetime import date as date_cls
    from sqlalchemy.exc import IntegrityError
    from fastapi import HTTPException
    from app.models.config import HolidayCalendar

    try:
        parsed_date = date_cls.fromisoformat(data.date)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Ngày không hợp lệ: {data.date}. Dùng YYYY-MM-DD.")

    holiday = HolidayCalendar(
        date=parsed_date,
        name=data.name,
        year=parsed_date.year,
        is_recurring=data.is_recurring,
        created_by=current_user.id,
    )
    db.add(holiday)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Ngày lễ {data.date} đã tồn tại")
    await db.refresh(holiday)
    return holiday


@router.put(
    "/holidays/{holiday_id}",
    response_model=HolidayResponse,
    summary="Update holiday",
)
async def update_holiday(
    holiday_id: int,
    data: HolidayUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Update an existing holiday. Admin only."""
    from datetime import date as date_cls
    from app.models.config import HolidayCalendar
    from app.utils.exceptions import ResourceNotFoundError

    holiday = await db.get(HolidayCalendar, holiday_id)
    if not holiday:
        raise ResourceNotFoundError(detail="Holiday not found")

    if data.date is not None:
        try:
            parsed_date = date_cls.fromisoformat(data.date)
        except ValueError:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail=f"Ngày không hợp lệ: {data.date}")
        holiday.date = parsed_date
        holiday.year = parsed_date.year
    if data.name is not None:
        holiday.name = data.name
    if data.is_recurring is not None:
        holiday.is_recurring = data.is_recurring

    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            from fastapi import HTTPException
            raise HTTPException(status_code=409, detail=f"Ngày lễ {data.date} đã tồn tại")
        raise
    await db.refresh(holiday)
    return holiday


@router.delete(
    "/holidays/{holiday_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete holiday",
)
async def delete_holiday(
    holiday_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """Delete a holiday entry. Admin only."""
    from app.models.config import HolidayCalendar
    from app.utils.exceptions import ResourceNotFoundError

    holiday = await db.get(HolidayCalendar, holiday_id)
    if not holiday:
        raise ResourceNotFoundError(detail="Holiday not found")

    await db.delete(holiday)
    await db.commit()


@router.post(
    "/holidays/seed/{year}",
    response_model=HolidaySeedResponse,
    summary="Seed recurring holidays for a new year",
)
async def seed_holidays(
    year: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminDep],
):
    """
    Copy recurring holidays (is_recurring=TRUE) to create entries for the given year.
    Skips dates that already exist. Admin only.
    """
    from datetime import date as date_cls
    from sqlalchemy import select
    from app.models.config import HolidayCalendar

    # Find all recurring holidays
    result = await db.execute(
        select(HolidayCalendar).where(HolidayCalendar.is_recurring == True)  # noqa: E712
    )
    recurring = result.scalars().all()

    seeded = 0
    seen_dates = set()
    for h in recurring:
        try:
            new_date = date_cls(year, h.date.month, h.date.day)
        except ValueError:
            continue  # e.g. Feb 29 in non-leap year

        if new_date in seen_dates:
            continue
        seen_dates.add(new_date)

        # Check if already exists
        existing = await db.execute(
            select(HolidayCalendar.id).where(HolidayCalendar.date == new_date)
        )
        if existing.scalar_one_or_none() is not None:
            continue

        db.add(HolidayCalendar(
            date=new_date,
            name=h.name,
            year=year,
            is_recurring=True,
            created_by=current_user.id,
        ))
        seeded += 1

    await db.commit()
    return HolidaySeedResponse(year=year, seeded=seeded)


# =============================================================================
# FAIRNESS ANALYTICS (Phase P2-1)
# =============================================================================

@router.get(
    "/fairness",
    summary="Assignment fairness analytics",
)
async def fairness_analytics(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, AdminOrManagerDep],
    unit_id: Optional[int] = Query(None),
    date_from: Optional[str] = Query(None, description="ISO date YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="ISO date YYYY-MM-DD"),
):
    """
    Analyze assignment_decision_log for fairness metrics.
    Admin sees all units. Manager sees only own unit (IDOR: 404 on mismatch).
    """
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo
    from fastapi import HTTPException
    from app.services.fairness_service import get_fairness_analytics
    from app.utils.exceptions import ResourceNotFoundError

    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

    # IDOR: Manager must have unit_id and can only see own unit
    effective_unit = unit_id
    if current_user.role == "manager":
        if not current_user.unit_id:
            raise ResourceNotFoundError(detail="Fairness analytics not found")
        if unit_id is not None and unit_id != current_user.unit_id:
            raise ResourceNotFoundError(detail="Fairness analytics not found")  # 404, not 403
        effective_unit = current_user.unit_id

    # Parse dates with error handling
    parsed_from = None
    parsed_to = None
    try:
        if date_from:
            parsed_from = dt.fromisoformat(date_from).replace(tzinfo=VN_TZ)
        if date_to:
            parsed_to = dt.fromisoformat(date_to).replace(tzinfo=VN_TZ)
    except ValueError:
        raise HTTPException(status_code=400, detail="date_from/date_to phải đúng format YYYY-MM-DD")

    return await get_fairness_analytics(
        db, unit_id=effective_unit, date_from=parsed_from, date_to=parsed_to,
    )
