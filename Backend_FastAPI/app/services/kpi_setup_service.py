# app/services/kpi_setup_service.py
"""
Bảng chỉ tiêu: đơn vị nào có kế hoạch, ai đang giữ bao nhiêu em, còn thiếu bước nào.

Chỉ đọc. "Đã giao" và "còn giao được" lấy ở ``kpi_allocation``, đúng hàm mà đường ghi
dùng để kiểm, nên bảng nói còn bao nhiêu thì máy chủ nhận bấy nhiêu.
"""
from collections import defaultdict
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.config_repository import DistributionRuleRepository
from app.repositories.kpi_planning_repository import KpiPlanningRepository
from app.repositories.kpi_repository import KpiRepository
from app.repositories.organization_repository import OrganizationRepository
from app.repositories.user_repository import UserRepository
from app.services import kpi_allocation as ka
from app.services.calendar_service import get_holiday_status
from app.utils import datetime_helpers


async def get_coverage_report(
    db: AsyncSession,
    fiscal_year: int,
    scope_unit_id: Optional[int] = None,
    *,
    is_admin: bool = False,
) -> Dict[str, Any]:
    """
    ``scope_unit_id=None`` là cả trường; quản lý chỉ thấy đơn vị của mình.

    ``is_admin`` chỉ để báo cho màn hình có hiện nút hay không; quyền ghi do
    ``deps.require_admin`` ở từng đường ghi giữ.
    """
    scope = None if scope_unit_id is None else [scope_unit_id]
    planning = KpiPlanningRepository(db)
    organization = OrganizationRepository(db)

    today = datetime_helpers.today_vn()
    open_month = ka.open_month(fiscal_year, today)
    books: Dict[int, ka.UnitYearPlans] = {}

    def book_of(unit_id: int) -> ka.UnitYearPlans:
        if unit_id not in books:
            books[unit_id] = ka.UnitYearPlans(unit_id, fiscal_year, open_month, None)
        return books[unit_id]

    unit_plans = await planning.list_unit_plans(fiscal_year, scope)
    officer_plans = await planning.list_allocated_plans(fiscal_year, scope)
    for plan in unit_plans:
        book_of(plan.unit_id).unit_plan = plan
    for plan in officer_plans:
        book_of(plan.unit_id).officer_plans[plan.officer_id] = plan

    staff: Dict[int, List[models.User]] = defaultdict(list)
    for officer in await UserRepository(db).list_active_officers(scope):
        staff[officer.unit_id].append(officer)
        book_of(officer.unit_id)

    distributing = await DistributionRuleRepository(db).list_active_unit_ids()
    if scope is not None:
        distributing &= set(scope)
    for unit_id in distributing:
        book_of(unit_id)

    achieved = await KpiRepository(db).count_enrollments_ytd_grouped(
        list(
            {plan.officer_id for plan in officer_plans}
            | {officer.id for officers in staff.values() for officer in officers}
        ),
        fiscal_year,
    )
    units = [
        _unit_row(
            unit,
            books[unit.id],
            staff[unit.id],
            achieved,
            is_distributing=unit.id in distributing,
        )
        for unit in await organization.list_by_ids(books)
    ]
    units.sort(key=lambda row: not row["is_distributing"])

    holidays = await get_holiday_status(db, fiscal_year)
    is_open = open_month <= ka.LAST_MONTH
    total_target = ka.combined_unit_target(
        unit_plans, await organization.get_parent_map()
    )
    total_achieved = sum(achieved.values())
    main_units = [row for row in units if row["is_distributing"]]
    main_officers = [
        officer
        for row in main_units
        for officer in row["officers"]
        if officer["standing"] == ka.STANDING_ACTIVE
    ]
    return {
        "fiscal_year": fiscal_year,
        "open_month": open_month if is_open else None,
        "default_release_month": (
            ka.default_release_month(fiscal_year, today) if is_open else None
        ),
        "can_allocate": is_admin and is_open,
        "holiday_status": {
            "total_holidays": holidays["total_holidays"],
            "is_complete": holidays["is_complete"],
        },
        "units": units,
        # Năm đã đóng thì không sửa được gì nữa, nhắc cũng vô ích.
        "warnings": _warnings(main_units, holidays, fiscal_year) if is_open else [],
        "summary": {
            "total_units": len(main_units),
            "units_with_plan": sum(row["plan_id"] is not None for row in main_units),
            "total_officers": len(main_officers),
            "officers_with_target": sum(
                officer["plan_id"] is not None for officer in main_officers
            ),
            "total_annual_target": total_target,
            "total_allocated": ka.allocated_total(officer_plans),
            "total_achieved_ytd": total_achieved,
            "progress_pct": ka.progress_pct(total_achieved, total_target),
        },
    }


def _unit_row(
    unit: models.OrganizationUnit,
    book: ka.UnitYearPlans,
    staff: List[models.User],
    achieved: Dict[int, int],
    *,
    is_distributing: bool,
) -> Dict[str, Any]:
    """
    Một đơn vị: mọi kế hoạch cán bộ đang chạy, cộng người đang làm mà chưa được giao.

    Người đã khoá, đã đổi vai, đã chuyển vẫn có dòng, vì họ vẫn giữ chỗ trong chỉ tiêu
    đơn vị cho tới khi có người bấm "Trả về đơn vị".
    """
    holders = [(plan.officer, plan) for plan in book.officer_plans.values()]
    waiting = [(user, None) for user in staff if user.id not in book.officer_plans]
    officers = [
        _officer_row(user, plan, book, achieved) for user, plan in holders + waiting
    ]
    officers.sort(
        key=lambda row: (
            row["standing"] != ka.STANDING_ACTIVE,
            row["officer_name"].casefold(),
            row["officer_id"],
        )
    )
    plan = book.unit_plan
    return {
        "unit_id": unit.id,
        "unit_name": unit.name,
        "is_distributing": is_distributing,
        "plan_id": plan.id if plan is not None else None,
        "annual_target": plan.annual_enrollment_target if plan is not None else None,
        "allocated_target": book.allocated,
        "remaining_target": book.remaining if plan is not None else None,
        "held_beyond_unit": book.held_beyond_unit() if plan is not None else 0,
        "officers": officers,
    }


def _officer_row(
    user: Optional[models.User],
    plan: Optional[models.KpiPlan],
    book: ka.UnitYearPlans,
    achieved: Dict[int, int],
) -> Dict[str, Any]:
    officer_id = plan.officer_id if plan is not None else user.id
    target = plan.annual_enrollment_target if plan is not None else None
    returnable = ka.returnable(plan, book.open_month) if plan is not None else {}
    return {
        "officer_id": officer_id,
        "officer_name": ka.display_name(user, officer_id),
        "standing": ka.officer_standing(user, book.unit_id),
        "plan_id": plan.id if plan is not None else None,
        "annual_target": target,
        "held_target": (
            ka.target_from(plan, book.open_month) if plan is not None else 0
        ),
        "is_holding": bool(returnable),
        "returnable": returnable,
        "achieved_ytd": achieved[officer_id],
        "progress_pct": ka.progress_pct(achieved[officer_id], target or 0),
    }


def _warnings(
    units: List[Dict[str, Any]], holidays: Dict[str, Any], fiscal_year: int
) -> List[Dict[str, Any]]:
    """Việc còn thiếu, theo đúng thứ tự phải làm."""
    found: List[Dict[str, Any]] = []

    def warn(
        code: str, hint: str, section: int, detail: str, unit_id: Optional[int] = None
    ) -> None:
        found.append(
            {
                "reason_code": code,
                "action_hint": hint,
                "section": section,
                "detail": detail,
                "entity_id": unit_id,
            }
        )

    if not holidays["is_complete"]:
        warn("missing_holiday", "seed_holidays", 0, holidays["warning"])
    for row in units:
        name, unit_id = row["unit_name"], row["unit_id"]
        if row["plan_id"] is None:
            warn(
                "missing_unit_plan",
                "create_plan",
                1,
                f"{name} chưa có kế hoạch năm {fiscal_year}.",
                unit_id,
            )
            continue
        waiting = sum(
            officer["plan_id"] is None
            for officer in row["officers"]
            if officer["standing"] == ka.STANDING_ACTIVE
        )
        if waiting:
            warn(
                "officer_no_target",
                "assign_target",
                2,
                f"{name} có {waiting} cán bộ chưa được giao chỉ tiêu.",
                unit_id,
            )
        remaining = row["remaining_target"]
        if remaining:
            warn(
                "unit_target_unbalanced",
                "review_targets",
                2,
                (
                    f"{name} còn {remaining} em chưa giao cho cán bộ."
                    if remaining > 0
                    else f"{name} đã giao vượt chỉ tiêu đơn vị {-remaining} em."
                ),
                unit_id,
            )
    return found
