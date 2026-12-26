# app/routers/kpi_config.py
"""
KPI Configuration Admin API - Phase 5

CRUD endpoints for managing KPI configurations:
- List all KPI configs
- Create new config
- Update existing config
- Delete config
- Recommendation thresholds

Chỉ tiêu nhập học không đặt ở đây: nó nằm trong kế hoạch (``/api/admin/kpi-planning``).

Admin-only access.

ARCHITECTURE: Pattern A (Router → Service → Repository)
"""
from typing import Annotated, List, Optional
from datetime import datetime

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field, model_validator

from app.database import get_db
from app.core import deps
from app import models
from app.schemas.kpi_planning import Reason
from app.services import kpi_service
from app.services.recommendation_engine import get_recommendation_thresholds

router = APIRouter(prefix="/api/admin/kpi-config", tags=["Admin - KPI Configuration"])

# ============================================================================
# SECURITY GATEWAY DEPENDENCIES (Phase 6 Refactor)
# ============================================================================
# AUTH DECISION: Using static require_* instead of Casbin because:
# 1. Internal admin tool - NOT public-facing API
# 2. No need for dynamic policy changes
# 3. Simple role hierarchy: Admin can do everything, Manager can view
# 4. Performance: No DB lookup required
#
# Reference: AUTHORIZATION_DECISIONS.md Decision 4
# Review trigger: If KPI config needs to be accessed by other roles,
#                 migrate to CasbinAuth
# ============================================================================
AdminDep = Depends(deps.require_admin)
AdminOrManagerDep = Depends(deps.require_admin_or_manager)


# =============================================================================
# SCHEMAS
# =============================================================================

class KpiConfigBase(BaseModel):
    """Base schema for KPI configuration."""
    kpi_code: str = Field(..., description="KPI identifier, e.g., 'consultations_daily'")
    target_value: float = Field(..., ge=0, description="Target value (NUMERIC — supports both counts and percentages)")
    period_type: str = Field(default="daily", description="daily, monthly, annual")
    unit_id: Optional[int] = Field(None, description="Unit ID for unit-level config (None = global)")
    officer_id: Optional[int] = Field(None, description="Officer ID for officer-specific config")

    @model_validator(mode="after")
    def check_unit_id_required_for_officer(self) -> "KpiConfigBase":
        if self.officer_id is not None and self.unit_id is None:
            raise ValueError("unit_id is required when officer_id is set")
        return self


class KpiConfigCreate(KpiConfigBase):
    """Create KPI configuration — validates against catalog."""

    @model_validator(mode="after")
    def validate_kpi_code_and_period(self) -> "KpiConfigCreate":
        from app.services.kpi_catalog import METRIC_CATALOG, get_period_type

        # Skip threshold configs (kpi_code starts with "threshold_")
        if self.kpi_code.startswith("threshold_"):
            return self
        if self.kpi_code not in METRIC_CATALOG:
            raise ValueError(
                f"Unknown kpi_code '{self.kpi_code}'. "
                f"Valid codes: {', '.join(METRIC_CATALOG.keys())}"
            )
        # Auto-correct period_type to match catalog
        expected = get_period_type(self.kpi_code)
        if self.period_type != expected:
            self.period_type = expected
        return self


class KpiConfigUpdate(BaseModel):
    """Update KPI configuration."""
    target_value: Optional[float] = Field(None, ge=0)
    is_active: Optional[bool] = None
    reason: Reason


class KpiConfigDelete(BaseModel):
    reason: Reason


class KpiConfigResponse(KpiConfigBase):
    """KPI configuration response."""
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# =============================================================================
# KPI CONFIG ENDPOINTS (Pattern A: Router → Service → Repository)
# =============================================================================

@router.get(
    "/configs",
    response_model=List[KpiConfigResponse],
    summary="List all KPI configurations"
)
async def list_kpi_configs(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminOrManagerDep],  # ✅ Security Gateway
    kpi_code: Optional[str] = None,
    unit_id: Optional[int] = None,
    is_active: bool = True,
):
    """List KPI configurations with optional filters. Admin/Manager only.
    IDOR: Manager sees only their unit's configs + global configs."""
    # IDOR: Manager can only see their own unit scope + global (chưa gán đơn vị ⇒ 403 — gói B, owner 26-11 Q-B4)
    if current_user.role == "manager":
        return await kpi_service.list_kpi_configs(
            db, kpi_code=kpi_code, unit_id=deps.manager_unit_scope_or_deny(current_user),
            is_active=is_active, include_global=True,
        )
    return await kpi_service.list_kpi_configs(
        db, kpi_code=kpi_code, unit_id=unit_id, is_active=is_active
    )


@router.post(
    "/configs",
    response_model=KpiConfigResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create KPI configuration"
)
async def create_kpi_config(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminDep],  # ✅ Security Gateway
    data: KpiConfigCreate,
):
    """Create a new KPI configuration. Admin only."""
    config, callback = await kpi_service.create_kpi_config(
        db,
        kpi_code=data.kpi_code,
        target_value=data.target_value,
        period_type=data.period_type,
        unit_id=data.unit_id,
        officer_id=data.officer_id,
        created_by=current_user,
    )
    await db.commit()
    await db.refresh(config)
    await callback()
    return config


@router.put(
    "/configs/{config_id}",
    response_model=KpiConfigResponse,
    summary="Update KPI configuration"
)
async def update_kpi_config(
    config_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminDep],  # ✅ Security Gateway
    data: KpiConfigUpdate,
):
    """Update an existing KPI configuration. Admin only."""
    config, callback = await kpi_service.update_kpi_config(
        db,
        config_id=config_id,
        target_value=data.target_value,
        is_active=data.is_active,
        updated_by=current_user,
        reason=data.reason,
    )
    await db.commit()
    await db.refresh(config)
    await callback()
    return config


@router.delete(
    "/configs/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete KPI configuration"
)
async def delete_kpi_config(
    config_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminDep],  # ✅ Security Gateway
    data: KpiConfigDelete,
):
    """Delete a KPI configuration (soft delete). Admin only."""
    _, callback = await kpi_service.delete_kpi_config(
        db, config_id=config_id, deleted_by=current_user, reason=data.reason
    )
    await db.commit()
    await callback()


# =============================================================================
# RECOMMENDATION THRESHOLDS (Phase P3-2)
# =============================================================================

class ThresholdUpsertRequest(BaseModel):
    """Upsert recommendation thresholds for a scope."""
    thresholds: dict = Field(..., description="Map of threshold_key -> value")
    unit_id: Optional[int] = None
    officer_id: Optional[int] = None
    reason: Reason

    @model_validator(mode="after")
    def check_unit_id_required_for_officer(self) -> "ThresholdUpsertRequest":
        if self.officer_id is not None and self.unit_id is None:
            raise ValueError("unit_id is required when officer_id is set")
        return self


class ThresholdResponse(BaseModel):
    """Resolved thresholds with source info."""
    thresholds: dict
    scope: str  # "officer", "unit", "global", "default"


@router.get(
    "/thresholds",
    response_model=ThresholdResponse,
    summary="Get recommendation thresholds for scope",
)
async def get_thresholds(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminOrManagerDep],
    unit_id: Optional[int] = None,
    officer_id: Optional[int] = None,
):
    """
    Get resolved recommendation thresholds (officer -> unit -> global -> default).
    Manager: scoped to own unit (404 on mismatch).
    """
    from app.utils.exceptions import ResourceNotFoundError

    # IDOR: Manager can only see own unit
    if current_user.role == "manager":
        if not current_user.unit_id:
            raise ResourceNotFoundError(detail="Thresholds not found")
        if unit_id is not None and unit_id != current_user.unit_id:
            raise ResourceNotFoundError(detail="Thresholds not found")
        unit_id = current_user.unit_id

    thresholds = await get_recommendation_thresholds(
        db, officer_id=officer_id, unit_id=unit_id,
    )

    scope = "default"
    if officer_id:
        scope = "officer"
    elif unit_id:
        scope = "unit"

    return ThresholdResponse(thresholds=thresholds, scope=scope)


@router.put(
    "/thresholds",
    response_model=ThresholdResponse,
    summary="Upsert recommendation thresholds",
)
async def upsert_thresholds(
    data: ThresholdUpsertRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[models.User, AdminDep],
):
    """
    Upsert recommendation thresholds for a scope. Admin only.
    Creates/updates KpiConfig records with kpi_code = "threshold_{key}".
    """
    await kpi_service.upsert_thresholds(
        db,
        data.thresholds,
        unit_id=data.unit_id,
        officer_id=data.officer_id,
        reason=data.reason,
        user=current_user,
    )
    await db.commit()

    # Return resolved thresholds
    thresholds = await get_recommendation_thresholds(
        db, officer_id=data.officer_id, unit_id=data.unit_id,
    )
    scope = "officer" if data.officer_id else ("unit" if data.unit_id else "global")
    return ThresholdResponse(thresholds=thresholds, scope=scope)

