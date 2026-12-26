# app/schemas/kpi_planning.py
"""
KPI Planning Schemas

Request/Response models for KPI Planning CRUD + Preview endpoints.
Follows project conventions: BaseModel + ConfigDict(from_attributes=True).

Khoảng giá trị của chỉ tiêu nhập học do ``kpi_allocation`` kiểm, để người dùng nhận một
câu tiếng Việt kèm con số thay cho lỗi định dạng.
"""
from datetime import date, datetime
from typing import Annotated, Dict, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

#: Lý do của một thao tác ghi, giữ lại trong lịch sử kế hoạch.
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)
]
Month = Annotated[int, Field(ge=1, le=12)]


# =============================================================================
# REQUEST SCHEMAS
# =============================================================================

class KpiPlanCreate(BaseModel):
    """Lập kế hoạch đơn vị. Chỉ tiêu cán bộ giao ở ``/plans/{id}/allocations``."""

    # Gửi kèm ``officer_id`` mà lặng lẽ bỏ qua thì thành lập nhầm kế hoạch đơn vị.
    model_config = ConfigDict(extra="forbid")

    unit_id: int = Field(..., description="Organization unit ID")
    fiscal_year: int = Field(..., ge=2020, le=2100)
    annual_enrollment_target: int = Field(..., description="Annual enrollment target")
    sla_target: Optional[float] = Field(
        None, ge=0, le=100, description="Liên hệ đúng hạn (%). Để trống: theo danh mục."
    )
    response_time_target: Optional[float] = Field(
        None, ge=1, le=48, description="Số giờ phản hồi. Để trống: theo danh mục."
    )
    seasonal_weights: Optional[List[float]] = Field(
        None,
        description="12 floats summing to ~1.0. NULL = use defaults.",
        min_length=12,
        max_length=12,
    )


class KpiPlanUpdate(BaseModel):
    """Sửa kế hoạch đơn vị. Ô bỏ trống hoặc giống số cũ thì không đổi."""

    annual_enrollment_target: Optional[int] = None
    sla_target: Optional[float] = Field(None, ge=0, le=100)
    response_time_target: Optional[float] = Field(None, ge=1, le=48)
    seasonal_weights: Optional[List[float]] = Field(
        None, min_length=12, max_length=12,
    )
    reason: Reason


class KpiPlanDelete(BaseModel):
    reason: Reason


class KpiPlanCloneRequest(BaseModel):
    """Clone a plan to a new fiscal year."""
    fiscal_year: int = Field(..., ge=2020, le=2100)


class KpiPlanPreview(BaseModel):
    """Xem trước khi lập hoặc sửa kế hoạch đơn vị. Không ghi gì."""

    unit_id: int
    fiscal_year: int = Field(..., ge=2020, le=2100)
    annual_enrollment_target: int
    seasonal_weights: Optional[List[float]] = Field(
        None, min_length=12, max_length=12,
    )


# =============================================================================
# RESPONSE SCHEMAS
# =============================================================================

class KpiPlanMonthResponse(BaseModel):
    """Response schema for a single plan month (12 per plan)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    month: int

    # Distributable inputs
    enrollment_target: int
    working_days: int
    weight: float

    # Historical factors
    k_factor: float
    lead_forecast: Optional[int] = None
    close_forecast: Optional[int] = None

    # Derived KPI targets (nullable — NULL = not computable, UI shows "N/A")
    consultations_daily: Optional[int] = None
    conversion_rate: Optional[float] = None
    win_rate: Optional[float] = None
    consultation_effectiveness: Optional[float] = None

    # Override tracking
    overridden_fields: dict = Field(default_factory=dict)
    override_reason: Optional[str] = None
    overridden_by: Optional[int] = None
    overridden_at: Optional[datetime] = None

    # Actuals (filled by sync job)
    actual_enrollments: Optional[int] = None
    actual_consultations_avg: Optional[float] = None
    actual_conversion_rate: Optional[float] = None
    actual_win_rate: Optional[float] = None
    actual_consultation_effectiveness: Optional[float] = None
    actual_sla_compliance_rate: Optional[float] = None


class KpiPlanResponse(BaseModel):
    """Response schema for a KPI plan (with months)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    unit_id: int
    officer_id: Optional[int] = None
    fiscal_year: int
    annual_enrollment_target: int
    sla_target: float
    response_time_target: float
    seasonal_weights: Optional[List[float]] = None
    is_active: bool
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    months: List[KpiPlanMonthResponse] = Field(default_factory=list)


class KpiPlanListResponse(BaseModel):
    """Paginated list response for KPI plans."""
    items: List[KpiPlanResponse]
    total: int
    skip: int
    limit: int


class KpiPlanPreviewMonth(BaseModel):
    """Preview month — no ID, not persisted."""

    model_config = ConfigDict(from_attributes=True)

    month: int
    current_target: Optional[int] = Field(None, description="Số đang lưu; lập mới: null")
    enrollment_target: int
    working_days: int
    weight: float
    consultations_daily: Optional[int] = None
    conversion_rate: Optional[float] = None
    win_rate: Optional[float] = None
    consultation_effectiveness: Optional[float] = None


class KpiPlanPreviewResponse(BaseModel):
    """Preview response — dry-run, no DB records created."""

    annual_enrollment_target: int
    current_annual_target: Optional[int] = None
    allocated: int = Field(..., description="Số em đã giao cho cán bộ trong năm")
    from_month: int = Field(..., description="Các tháng trước tháng này không đổi")
    months: List[KpiPlanPreviewMonth]
    holiday_warning: Optional[str] = None


# =============================================================================
# CHỈ TIÊU CỦA CÁN BỘ
# =============================================================================


#: Chỉ tiêu năm của cán bộ mà người bấm đang thấy trên màn hình.
SeenTarget = Annotated[
    int,
    Field(
        description="Số người dùng thấy lúc mở hộp; chưa giao thì 0. Khác số thật nghĩa "
        "là có người vừa đổi trước, máy chủ trả 409.",
    ),
]


class OfficerAllocation(BaseModel):
    officer_id: int
    annual_target: int
    current_target: SeenTarget


class AllocateRequest(BaseModel):
    """Giao mới, sửa, giao tiếp, lưu cả loạt."""

    from_month: Optional[Month] = Field(None, description="Để trống: tháng đang mở")
    items: List[OfficerAllocation] = Field(..., min_length=1, max_length=500)
    expected_pool: Optional[int] = Field(
        None,
        description="Phần đem chia mà hộp Chia đều đang hiện, lấy ở `pool` của gợi ý. "
        "Khác số thật thì máy chủ trả 409. Giao cho từng người thì để trống.",
    )
    expected_remaining: Optional[int] = Field(
        None,
        description="Phần cả năm đơn vị chưa giao mà hộp Chia đều đang hiện, lấy ở "
        "`remaining` của gợi ý. Khác số thật thì máy chủ trả 409.",
    )
    reason: Reason


class ReleaseRequest(BaseModel):
    """Trả phần còn lại của một cán bộ về đơn vị."""

    from_month: Optional[Month] = Field(None, description="Để trống: tháng sau")
    current_target: SeenTarget
    expected_return: int = Field(
        ...,
        description="Số em sẽ trả mà hộp xác nhận đang hiện, lấy ở `returnable` của "
        "bảng chỉ tiêu. Khác số thật thì máy chủ trả 409.",
    )
    reason: Reason


class AllocationSummary(BaseModel):
    """Con số của đơn vị sau thao tác. Đơn vị chưa có kế hoạch thì ``null``."""

    unit_target: Optional[int] = None
    allocated: int
    remaining: Optional[int] = None


class AllocateResponse(AllocationSummary):
    changed: int = Field(..., description="Số cán bộ có chỉ tiêu bị đổi")


class ReleaseResponse(AllocationSummary):
    from_month: int
    returned: int
    kept: int


class SuggestedAllocation(BaseModel):
    officer_id: int
    officer_name: str
    chosen: bool
    current_target: int
    add: int
    annual_target: int


class AllocationSuggestionResponse(BaseModel):
    from_month: int
    pool: int = Field(..., description="Số em đem chia đều")
    remaining: int = Field(..., description="Số em đơn vị chưa giao trong cả năm")
    items: List[SuggestedAllocation]


class KpiPlanHistoryEntry(BaseModel):
    """Một lần thay đổi. ``officer_id`` trống nghĩa là đổi trên kế hoạch đơn vị."""

    id: int
    plan_id: int
    officer_id: Optional[int] = None
    officer_name: Optional[str] = None
    action: str
    changes: Dict[str, dict]
    reason: Optional[str] = None
    actor_name: Optional[str] = None
    created_at: datetime


class HolidayStatusResponse(BaseModel):
    """Holiday calendar completeness status for a given year (Phase A9)."""
    year: int
    total_holidays: int
    has_lunar_holidays: bool
    is_complete: bool
    warning: Optional[str] = None


# =============================================================================
# HOLIDAY CRUD SCHEMAS (spec §7)
# =============================================================================

class HolidayCreate(BaseModel):
    """Create a holiday entry."""
    date: str = Field(..., description="Date in YYYY-MM-DD format")
    name: str = Field(..., min_length=1, max_length=200)
    is_recurring: bool = Field(default=False, description="TRUE = repeats yearly")


class HolidayUpdate(BaseModel):
    """Update a holiday entry."""
    date: Optional[str] = Field(None, description="Date in YYYY-MM-DD format")
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    is_recurring: Optional[bool] = None


class HolidayResponse(BaseModel):
    """Holiday response."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: date
    name: str
    year: int
    is_recurring: bool
    created_by: Optional[int] = None
    created_at: datetime


class HolidayListResponse(BaseModel):
    """Paginated holiday list."""
    items: List[HolidayResponse]
    total: int


class HolidaySeedResponse(BaseModel):
    """Response for seed year action."""
    year: int
    seeded: int


class WorkingDaysOverrideRequest(BaseModel):
    """Override working days for a plan month (spec §7)."""
    working_days: int = Field(..., ge=0, le=31)
    reason: Reason


# =============================================================================
# OVERRIDE / RESET SCHEMAS (Phase B1)
# =============================================================================


def _reject_bool_in_overrides(data: dict) -> dict:
    """Reject bool values in overrides before Pydantic coerces True→1.0."""
    overrides = data.get("overrides")
    if isinstance(overrides, dict):
        for key, val in overrides.items():
            if isinstance(val, bool):
                raise ValueError(f"Override value cho '{key}' phải là số, không chấp nhận boolean")
    return data


class MonthOverrideRequest(BaseModel):
    """Override 1+ derived KPI fields for a single plan month (spec §5.1)."""
    overrides: Dict[str, float] = Field(
        ...,
        min_length=1,
        description='Map of field name to value, e.g. {"consultations_daily": 16, "win_rate": 40.0}',
    )
    reason: Reason

    _check_bools = model_validator(mode="before")(_reject_bool_in_overrides)


class MonthResetRequest(BaseModel):
    """Reset overrides for a plan month (spec §5.1)."""
    fields: Optional[List[str]] = Field(
        None,
        description="Fields to reset. None = reset ALL overrides and recalculate.",
    )

    @field_validator("fields")
    @classmethod
    def reject_empty_list(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is not None and len(v) == 0:
            raise ValueError("fields không được là list rỗng — dùng null để reset tất cả")
        return v


class BatchOverrideRequest(BaseModel):
    """Override same fields for multiple plan months (spec §7: PUT /months/batch-override)."""
    month_ids: List[int] = Field(..., min_length=1, max_length=12)
    overrides: Dict[str, float] = Field(..., min_length=1)
    reason: Reason

    _check_bools = model_validator(mode="before")(_reject_bool_in_overrides)


class MonthOverrideResponse(BaseModel):
    """Response after override/reset — returns updated month."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    month: int
    working_days: int
    consultations_daily: Optional[int] = None
    conversion_rate: Optional[float] = None
    win_rate: Optional[float] = None
    consultation_effectiveness: Optional[float] = None
    overridden_fields: dict = Field(default_factory=dict)
    override_reason: Optional[str] = None
    overridden_by: Optional[int] = None
    overridden_at: Optional[datetime] = None


class BatchOverrideResponse(BaseModel):
    """Response for batch override."""
    updated: int
    months: List[MonthOverrideResponse]
