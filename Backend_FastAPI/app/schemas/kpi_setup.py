# app/schemas/kpi_setup.py
"""Bảng chỉ tiêu: dữ liệu trả về của ``GET /api/admin/kpi-setup/coverage``."""
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel


class HolidayStatusCoverage(BaseModel):
    total_holidays: int
    is_complete: bool


class OfficerCoverage(BaseModel):
    officer_id: int
    officer_name: str
    # Tình trạng so với đơn vị của dòng này; khác ``active`` thì chỉ trả về được.
    standing: Literal["active", "locked", "role_changed", "moved"]
    plan_id: Optional[int] = None  # None = chưa giao chỉ tiêu
    annual_target: Optional[int] = None
    held_target: int  # phần còn giữ từ tháng đang mở trở đi
    is_holding: bool  # còn tháng đang giao để trả về, kể cả khi các tháng ấy là 0 em
    returnable: Dict[int, int]  # trả về từ tháng nào thì đơn vị nhận lại bao nhiêu em
    achieved_ytd: int
    progress_pct: float


class UnitCoverage(BaseModel):
    unit_id: int
    unit_name: str
    is_distributing: bool  # False = nằm ở nhóm "Đơn vị khác", không sinh cảnh báo
    plan_id: Optional[int] = None
    annual_target: Optional[int] = None
    allocated_target: int  # đã giao cho cán bộ, kể cả người đã nghỉ hoặc đã chuyển
    remaining_target: Optional[int] = None  # còn giao được trong năm
    held_beyond_unit: int  # cán bộ giữ nhiều hơn phần đơn vị đặt cho các tháng còn lại
    officers: List[OfficerCoverage]


class CoverageWarning(BaseModel):
    # missing_holiday, missing_unit_plan, officer_no_target, unit_target_unbalanced
    reason_code: str
    action_hint: str  # seed_holidays, create_plan, assign_target, review_targets
    section: int  # 0-2
    detail: str
    entity_id: Optional[int] = None


class CoverageSummary(BaseModel):
    """Đếm đơn vị, cán bộ thì chỉ tính nhóm phân phối; cộng chỉ tiêu thì tính tất cả."""

    total_units: int
    units_with_plan: int
    total_officers: int
    officers_with_target: int
    total_annual_target: int
    total_allocated: int
    total_achieved_ytd: int
    progress_pct: float


class CoverageReport(BaseModel):
    fiscal_year: int
    open_month: Optional[int] = None  # tháng sớm nhất còn sửa được; None = năm đã đóng
    default_release_month: Optional[int] = None
    can_allocate: bool  # người đang xem được lập, giao, sửa, trả về trong năm này
    holiday_status: HolidayStatusCoverage
    units: List[UnitCoverage]
    warnings: List[CoverageWarning]
    summary: CoverageSummary
