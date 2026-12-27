# app/routers/admin/installment_plans.py
"""
Installment Plan Admin Router

Quản lý phương án trả góp (CRUD):
- GET: Danh sách tất cả plans (active + inactive)
- POST: Tạo plan mới
- PUT: Cập nhật plan
- DELETE: Soft/hard delete plan
"""
from typing import List

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select, exists
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, models
from app.core.deps import CasbinAuth
from app.core.rate_limits import limiter, RateLimits
from app.schemas import finance as finance_schemas
from app.models.finance import InstallmentPlan, Fee

log = structlog.get_logger(__name__)

router = APIRouter(tags=["Admin - Installment Plans"])


def _stored_schedule(plan: InstallmentPlan) -> List[finance_schemas.InstallmentScheduleItem]:
    return [finance_schemas.InstallmentScheduleItem(**item) for item in plan.schedule]


def _schedule_to_json(schedule: List[finance_schemas.InstallmentScheduleItem]) -> List[dict]:
    """JSONB không nhận ``Decimal``: ghi phần trăm dạng SỐ, như các phương án nạp sẵn."""
    return [{**item.model_dump(), "percent": float(item.percent)} for item in schedule]


def _check_schedule(schedule: List[finance_schemas.InstallmentScheduleItem], installment_count: int) -> None:
    """Luật của lịch trả góp, chỉ xét khi lịch THẬT SỰ được ghi. Đừng đưa vào schema: giao diện gửi kèm lịch cả khi chỉ
    đổi tên, phương án cũ có lịch sai luật sẽ không đổi được tên."""
    total = sum(item.percent for item in schedule)
    if len(schedule) != installment_count:
        problem = f"Số đợt là {installment_count} nhưng lịch trả góp có {len(schedule)} đợt"
    # Tỷ lệ lưu dạng số trong JSONB, nhiều chữ số quá thì bị làm tròn và lệch tiền từng đợt.
    elif any(item.percent != round(item.percent, 2) for item in schedule):
        problem = "Tỷ lệ mỗi đợt chỉ được tối đa hai chữ số lẻ"
    elif total != 100:
        problem = f"Tổng tỷ lệ các đợt phải đúng 100%, đang là {total}%"
    elif len({item.installment_no for item in schedule}) != installment_count:
        problem = "Số thứ tự đợt bị trùng"
    else:
        return
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)


def _build_plan_response(plan: InstallmentPlan) -> finance_schemas.InstallmentPlanResponse:
    """Build InstallmentPlanResponse from InstallmentPlan model."""
    return finance_schemas.InstallmentPlanResponse(
        id=plan.id,
        code=plan.code,
        name=plan.name,
        description=plan.description,
        installment_count=plan.installment_count,
        schedule=_stored_schedule(plan),
        penalty_type=plan.penalty_type,
        penalty_rate=plan.penalty_rate,
        grace_period_days=plan.grace_period_days,
        is_active=plan.is_active,
        created_at=plan.created_at,
        updated_at=plan.updated_at,
    )


# =============================================================================
# CRUD ENDPOINTS
# =============================================================================

@limiter.limit(RateLimits.ADMIN_READ)
@router.get(
    "/installment-plans",
    response_model=List[finance_schemas.InstallmentPlanResponse],
    summary="Lấy danh sách phương án trả góp (admin)",
)
async def list_installment_plans(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = CasbinAuth,
):
    """
    Lấy danh sách tất cả phương án trả góp (bao gồm inactive).
    Endpoint admin - trả ALL plans cho quản lý.
    """
    query = select(InstallmentPlan).order_by(InstallmentPlan.installment_count)
    result = await db.execute(query)
    plans = list(result.scalars().all())

    return [_build_plan_response(plan) for plan in plans]


@limiter.limit(RateLimits.ADMIN_WRITE)
@router.post(
    "/installment-plans",
    response_model=finance_schemas.InstallmentPlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo phương án trả góp mới",
)
async def create_installment_plan(
    request: Request,
    plan_data: finance_schemas.InstallmentPlanCreate,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = CasbinAuth,
):
    """Tạo phương án trả góp mới."""
    _check_schedule(plan_data.schedule, plan_data.installment_count)
    # Check duplicate code
    existing = await db.execute(
        select(InstallmentPlan).where(InstallmentPlan.code == plan_data.code)
    )
    if existing.scalars().first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Phương án với mã '{plan_data.code}' đã tồn tại"
        )

    plan = InstallmentPlan(
        code=plan_data.code,
        name=plan_data.name,
        description=plan_data.description,
        installment_count=plan_data.installment_count,
        schedule=_schedule_to_json(plan_data.schedule),
        penalty_type=plan_data.penalty_type,
        penalty_rate=plan_data.penalty_rate,
        grace_period_days=plan_data.grace_period_days,
        is_active=plan_data.is_active,
    )
    db.add(plan)
    await db.commit()
    await db.refresh(plan)

    log.info("installment_plan_created", plan_id=plan.id, code=plan.code, by=current_user.id)

    return _build_plan_response(plan)


@limiter.limit(RateLimits.ADMIN_WRITE)
@router.put(
    "/installment-plans/{plan_id}",
    response_model=finance_schemas.InstallmentPlanResponse,
    summary="Cập nhật phương án trả góp",
)
async def update_installment_plan(
    request: Request,
    plan_id: int,
    plan_data: finance_schemas.InstallmentPlanUpdate,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = CasbinAuth,
):
    """
    Cập nhật phương án trả góp.

    Nếu plan đang được tham chiếu bởi fee, không cho phép thay đổi
    installment_count và schedule; các trường khác vẫn đổi được.
    """
    result = await db.execute(
        select(InstallmentPlan).where(InstallmentPlan.id == plan_id)
    )
    plan = result.scalars().first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy phương án với ID {plan_id}"
        )

    # Giao diện luôn gửi kèm số đợt và lịch đóng, kể cả khi chỉ sửa tên ⇒ xét theo việc chúng có KHÁC thứ đang lưu
    # không, đừng xét theo việc chúng có mặt trong yêu cầu.
    stored_schedule = _stored_schedule(plan)
    new_count = plan.installment_count if plan_data.installment_count is None else plan_data.installment_count
    new_schedule = stored_schedule if plan_data.schedule is None else plan_data.schedule
    if new_count != plan.installment_count or new_schedule != stored_schedule:
        # Check if plan is in use by any fee
        fee_exists = await db.execute(
            select(exists().where(Fee.installment_plan_id == plan_id))
        )
        if fee_exists.scalar():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể thay đổi lịch trả góp của phương án đang được sử dụng"
            )

        _check_schedule(new_schedule, new_count)
        plan.installment_count = new_count
        plan.schedule = _schedule_to_json(new_schedule)

    # Apply partial update
    other_changes = plan_data.model_dump(exclude_unset=True, exclude={"installment_count", "schedule"})
    for field, value in other_changes.items():
        setattr(plan, field, value)

    await db.commit()
    await db.refresh(plan)

    log.info("installment_plan_updated", plan_id=plan.id, code=plan.code, by=current_user.id)

    return _build_plan_response(plan)


@limiter.limit(RateLimits.ADMIN_DELETE)
@router.delete(
    "/installment-plans/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Xóa phương án trả góp",
)
async def delete_installment_plan(
    request: Request,
    plan_id: int,
    hard_delete: bool = Query(False, description="Xóa vĩnh viễn (mặc định: soft delete)"),
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = CasbinAuth,
):
    """
    Xóa phương án trả góp.

    - **hard_delete=false** (mặc định): Soft delete - đánh dấu is_active=false
    - **hard_delete=true**: Xóa vĩnh viễn khỏi database
    """
    result = await db.execute(
        select(InstallmentPlan).where(InstallmentPlan.id == plan_id)
    )
    plan = result.scalars().first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy phương án với ID {plan_id}"
        )

    if hard_delete:
        await db.delete(plan)
        log.info("installment_plan_hard_deleted", plan_id=plan_id, code=plan.code, by=current_user.id)
    else:
        plan.is_active = False
        log.info("installment_plan_soft_deleted", plan_id=plan_id, code=plan.code, by=current_user.id)

    await db.commit()
