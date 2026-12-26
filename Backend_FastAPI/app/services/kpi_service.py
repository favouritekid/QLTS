# app/services/kpi_service.py
"""
Định mức KPI, ngưỡng gợi ý, và tiến độ năm.

Định mức và ngưỡng cùng nằm ở ``kpi_config``. Chỉ tiêu nhập học thì không: nó ở kế hoạch
(``kpi_planning_service``), nên mọi đường ghi ở đây từ chối mã nhập học.
"""
import math
from datetime import date
from typing import (
    Any,
    Awaitable,
    Callable,
    Collection,
    Dict,
    List,
    Mapping,
    Optional,
    Tuple,
)

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.kpi_planning_repository import KpiPlanningRepository
from app.repositories.kpi_repository import KpiRepository
from app.repositories.organization_repository import OrganizationRepository
from app.services import audit_service
from app.services import kpi_allocation as ka
from app.services.kpi_catalog import (
    ENROLLMENT_CODES,
    METRIC_CATALOG,
    stored_number,
)
from app.services.kpi_errors import KpiConflict, KpiRuleViolation
from app.services.kpi_resolver import OfficerYear
from app.services.recommendation_engine import (
    THRESHOLD_KPI_PREFIX,
    THRESHOLD_PERIOD,
    VALID_THRESHOLD_KEYS,
)
from app.utils import datetime_helpers
from app.utils.exceptions import ResourceNotFoundError

log = structlog.get_logger(__name__)

Callback = Callable[[], Awaitable[None]]

#: Loại thực thể trong ``entity_audit_log`` của định mức và ngưỡng.
AUDIT_ENTITY = "KpiConfig"
#: Trần kỹ thuật để số gõ nhầm không làm tràn cột.
MAX_CONFIG_VALUE = 10_000


# =============================================================================
# TIẾN ĐỘ NĂM
# =============================================================================


def _counted_until(period_end: date) -> date:
    """
    Ngày đếm tới: hết kỳ đang lọc, muộn nhất là hôm nay.

    Hỏi MỘT lần rồi dùng cho cả câu đếm lẫn nhãn, để con số đúng với ngày ghi cạnh nó.
    """
    return min(period_end, datetime_helpers.today_vn())


def _annual_progress(
    fiscal_year: int, as_of: date, target: int, achieved: int
) -> Dict[str, Any]:
    """
    Chỉ gồm chỉ tiêu, số đã đạt và ngày đếm tới.

    Không trả "còn lại", "cần đạt mỗi tháng", trạng thái và tiến độ kỳ vọng: số đã đạt
    đang đếm theo ngày sửa hồ sơ gần nhất, nên những số suy ra từ nó sẽ nói sai.
    """
    return {
        "kpi_code": "enrollments_annual",
        "fiscal_year": fiscal_year,
        "as_of": as_of,
        "annual_target": target,
        "achieved_ytd": achieved,
        "progress_pct": ka.progress_pct(achieved, target),
    }


async def officer_annual_progress(
    db: AsyncSession, officer: OfficerYear, period_end: date
) -> Optional[Dict[str, Any]]:
    """
    Tiến độ năm của một cán bộ. ``None``: chưa được giao chỉ tiêu.

    Năm là năm của ngày cuối kỳ, cùng năm đã nạp ``officer``. Kỳ kéo sang năm sau thì số
    đã đạt là 0 chứ không phải số của năm nay.
    """
    if officer.annual_enrollment is None:
        return None
    fiscal_year, as_of = period_end.year, _counted_until(period_end)
    achieved = await KpiRepository(db).count_enrollments_ytd(
        officer.officer_id, fiscal_year, as_of_date=as_of
    )
    return _annual_progress(fiscal_year, as_of, officer.annual_enrollment, achieved)


async def team_annual_progress(
    db: AsyncSession,
    *,
    officer_ids: Collection[int],
    unit_ids: Optional[Collection[int]],
    period_end: date,
) -> Optional[Dict[str, Any]]:
    """
    Tiến độ năm của một đội: chỉ tiêu là tổng kế hoạch ĐƠN VỊ, kèm phần đã giao.

    ``unit_ids=None`` là toàn trường. ``None`` trả về: chưa đơn vị nào có kế hoạch.
    """
    fiscal_year, as_of = period_end.year, _counted_until(period_end)
    planning = KpiPlanningRepository(db)
    unit_plans = await planning.list_unit_plans(fiscal_year, unit_ids)
    if not unit_plans:
        return None
    parents = await OrganizationRepository(db).get_parent_map()
    achieved = await KpiRepository(db).count_enrollments_ytd_batch(
        list(officer_ids), fiscal_year, as_of_date=as_of
    )
    progress = _annual_progress(
        fiscal_year, as_of, ka.combined_unit_target(unit_plans, parents), achieved
    )
    progress["allocated_target"] = ka.allocated_total(
        await planning.list_allocated_plans(fiscal_year, unit_ids)
    )
    return progress


# =============================================================================
# ĐỊNH MỨC
# =============================================================================


def _config_state(config: models.KpiConfig) -> Dict[str, Any]:
    return {
        "kpi_code": config.kpi_code,
        "unit_id": config.unit_id,
        "officer_id": config.officer_id,
        "target_value": float(config.target_value),
        "is_active": config.is_active,
    }


async def _audit_config(
    db: AsyncSession,
    config: models.KpiConfig,
    action: str,
    before: Dict[str, Any],
    *,
    reason: Optional[str],
    user: Optional[models.User],
) -> None:
    """Một dòng vết cho một định mức. Không có gì đổi thì không ghi."""
    changes = audit_service.detect_changes(before, _config_state(config))
    if changes:
        await audit_service.log_changes(
            db,
            AUDIT_ENTITY,
            config.id,
            action,
            changes,
            actor_user_id=user.id if user is not None else None,
            reason=reason,
        )


def _reject_enrollment_code(kpi_code: str) -> None:
    if kpi_code in ENROLLMENT_CODES:
        raise KpiRuleViolation(
            "KPI_ENROLLMENT_IN_PLAN",
            "Chỉ tiêu nhập học không đặt ở trang Cấu hình. Hãy lập kế hoạch đơn vị rồi "
            "giao cho cán bộ ở Bảng chỉ tiêu.",
        )


def _validate_value(kpi_code: str, value: float) -> None:
    metric = METRIC_CATALOG.get(kpi_code)
    limit = 100 if metric is not None and metric.unit == "percent" else MAX_CONFIG_VALUE
    if not math.isfinite(value) or not 0 <= value <= limit:
        raise KpiRuleViolation(
            "KPI_CONFIG_VALUE_INVALID", f"Định mức phải là số từ 0 tới {limit}."
        )


async def _own_config(repo: KpiRepository, config_id: int) -> models.KpiConfig:
    """Định mức do người đặt. Hàng bản cũ tự sinh từ kế hoạch thì coi như không có."""
    config = await repo.get_by_id(config_id)
    if config is None or config.source_plan_id is not None:
        raise ResourceNotFoundError(detail="Không tìm thấy định mức này.")
    _reject_enrollment_code(config.kpi_code)
    return config


async def _require_only_one(repo: KpiRepository, config: models.KpiConfig) -> None:
    if await repo.check_duplicate_exists(
        config.kpi_code,
        config.period_type,
        unit_id=config.unit_id,
        officer_id=config.officer_id,
        effective_year=config.effective_year,
        effective_month=config.effective_month,
        exclude_id=config.id,
    ):
        raise KpiConflict(
            "KPI_CONFIG_EXISTS",
            "Phạm vi này đang có một định mức khác cho cùng chỉ số. Hãy sửa định mức "
            "ấy thay vì thêm hoặc bật lại dòng này.",
        )


async def list_kpi_configs(
    db: AsyncSession,
    kpi_code: Optional[str] = None,
    unit_id: Optional[int] = None,
    is_active: bool = True,
    include_global: bool = False,
) -> List[models.KpiConfig]:
    """List KPI configurations with filters.
    include_global: when True + unit_id set, includes global configs (unit_id IS NULL).
    """
    return await KpiRepository(db).list_configs(
        kpi_code=kpi_code,
        unit_id=unit_id,
        is_active=is_active,
        include_global=include_global,
    )


async def create_kpi_config(
    db: AsyncSession,
    kpi_code: str,
    target_value: float,
    period_type: str = "daily",
    unit_id: Optional[int] = None,
    officer_id: Optional[int] = None,
    created_by: Optional[models.User] = None,
    reason: Optional[str] = None,
) -> Tuple[models.KpiConfig, Callback]:
    """Đặt định mức mới. Phạm vi ấy đã có định mức thì 409."""
    _reject_enrollment_code(kpi_code)
    _validate_value(kpi_code, target_value)
    config = models.KpiConfig(
        kpi_code=kpi_code,
        target_value=stored_number(target_value),
        period_type=period_type,
        unit_id=unit_id,
        officer_id=officer_id,
        is_active=True,
    )
    await _require_only_one(KpiRepository(db), config)
    db.add(config)
    await db.flush()
    await _audit_config(db, config, "created", {}, reason=reason, user=created_by)
    return config, _logger("KPI config created", config, created_by)


async def update_kpi_config(
    db: AsyncSession,
    config_id: int,
    target_value: Optional[float] = None,
    is_active: Optional[bool] = None,
    updated_by: Optional[models.User] = None,
    reason: Optional[str] = None,
) -> Tuple[models.KpiConfig, Callback]:
    """Sửa số, tắt hoặc bật lại. Bật lại khi phạm vi ấy đã có định mức mới thì 409."""
    repo = KpiRepository(db)
    config = await _own_config(repo, config_id)
    before = _config_state(config)
    if target_value is not None:
        _validate_value(config.kpi_code, target_value)
        config.target_value = stored_number(target_value)
    if is_active is not None:
        if is_active and not config.is_active:
            await _require_only_one(repo, config)
        config.is_active = is_active
    await db.flush()
    await _audit_config(db, config, "updated", before, reason=reason, user=updated_by)
    return config, _logger("KPI config updated", config, updated_by)


async def delete_kpi_config(
    db: AsyncSession,
    config_id: int,
    deleted_by: Optional[models.User] = None,
    reason: Optional[str] = None,
) -> Tuple[models.KpiConfig, Callback]:
    """Tắt một định mức (xoá mềm)."""
    config = await _own_config(KpiRepository(db), config_id)
    before = _config_state(config)
    config.is_active = False
    await db.flush()
    await _audit_config(db, config, "deleted", before, reason=reason, user=deleted_by)
    return config, _logger("KPI config deleted", config, deleted_by)


def _logger(
    message: str, config: models.KpiConfig, user: Optional[models.User]
) -> Callback:
    async def callback() -> None:
        log.info(
            message,
            config_id=config.id,
            kpi_code=config.kpi_code,
            user_id=user.id if user is not None else None,
        )

    return callback


# =============================================================================
# NGƯỠNG GỢI Ý
# =============================================================================


def _validate_thresholds(thresholds: Mapping[str, Any]) -> None:
    unknown = sorted(set(thresholds) - VALID_THRESHOLD_KEYS)
    if unknown:
        raise KpiRuleViolation(
            "KPI_THRESHOLD_INVALID", f"Không có ngưỡng tên {', '.join(unknown)}."
        )
    for key, value in thresholds.items():
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        # Hai ngưỡng khoảng cách là tỷ lệ so với mục tiêu, các ngưỡng khác là số đếm, số
        # giờ hoặc phần trăm.
        limit = 1 if key.startswith("consultations_gap") else MAX_CONFIG_VALUE
        if not is_number or not math.isfinite(value) or not 0 <= value <= limit:
            raise KpiRuleViolation(
                "KPI_THRESHOLD_INVALID", f"Ngưỡng {key} phải là số từ 0 tới {limit}."
            )


async def upsert_thresholds(
    db: AsyncSession,
    thresholds: Mapping[str, Any],
    *,
    unit_id: Optional[int] = None,
    officer_id: Optional[int] = None,
    reason: str,
    user: models.User,
) -> None:
    """Đặt các ngưỡng gợi ý cho một phạm vi; ngưỡng đã có thì sửa số."""
    _validate_thresholds(thresholds)
    repo = KpiRepository(db)
    for key, value in thresholds.items():
        kpi_code = f"{THRESHOLD_KPI_PREFIX}{key}"
        config = await repo.check_duplicate_exists(
            kpi_code, THRESHOLD_PERIOD, unit_id=unit_id, officer_id=officer_id
        )
        before = _config_state(config) if config is not None else {}
        if config is None:
            config = models.KpiConfig(
                kpi_code=kpi_code,
                period_type=THRESHOLD_PERIOD,
                unit_id=unit_id,
                officer_id=officer_id,
                is_active=True,
            )
            db.add(config)
        config.target_value = stored_number(value)
        await db.flush()
        await _audit_config(
            db,
            config,
            "updated" if before else "created",
            before,
            reason=reason,
            user=user,
        )
