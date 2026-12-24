# app/repositories/kpi_repository.py
"""
KpiRepository - Data access for KPI configuration

- Định mức do người đặt (``kpi_config``): đọc theo lô, liệt kê, kiểm trùng
- Đếm nhập học của cán bộ
"""

from typing import Collection, Dict, List, Mapping, Optional

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.base import BaseRepository
from app.services.kpi_catalog import ENROLLMENT_CODES


class KpiRepository(BaseRepository[models.KpiConfig]):
    """
    Repository for KPI configuration data access.
    """
    
    def __init__(self, db: AsyncSession):
        super().__init__(db, models.KpiConfig)
    
    # =========================================================================
    # ĐỊNH MỨC DO NGƯỜI ĐẶT
    # =========================================================================

    @staticmethod
    def _norm_filters() -> list:
        """
        Hàng nào của ``kpi_config`` là định mức do người đặt.

        Bỏ hàng bản cũ tự sinh từ kế hoạch (``source_plan_id``) và hàng mang mã nhập học:
        chỉ tiêu nhập học chỉ nằm ở ``kpi_plan``.
        """
        return [
            models.KpiConfig.source_plan_id.is_(None),
            models.KpiConfig.kpi_code.notin_(ENROLLMENT_CODES),
        ]

    async def list_norms(
        self,
        periods: Mapping[str, str],
        *,
        officer_ids: Collection[int] = (),
        unit_ids: Collection[int] = (),
        fiscal_year: Optional[int] = None,
    ) -> List[models.KpiConfig]:
        """
        Định mức đang dùng của những cán bộ, đơn vị ấy và của toàn trường.

        ``periods`` là ``{mã: loại kỳ}``. Hàng cũ đứng trước, nên hai hàng lỡ trùng nhau
        thì nơi đọc lấy hàng sau, là hàng mới nhất.
        """
        config = models.KpiConfig
        result = await self.db.execute(
            select(config)
            .where(
                *self._norm_filters(),
                config.is_active.is_(True),
                tuple_(config.kpi_code, config.period_type).in_(list(periods.items())),
                or_(
                    config.officer_id.in_(list(officer_ids)),
                    and_(
                        config.officer_id.is_(None),
                        or_(
                            config.unit_id.is_(None),
                            config.unit_id.in_(list(unit_ids)),
                        ),
                    ),
                ),
                or_(
                    config.effective_year.is_(None),
                    config.effective_year == fiscal_year,
                ),
            )
            .order_by(config.id)
        )
        return list(result.scalars().all())

    async def get_filtered(self, skip: int = 0, limit: int = 100, **filters):
        """Get filtered KPI configs."""
        query = select(models.KpiConfig).where(models.KpiConfig.is_active == True)
        if filters.get("kpi_code"):
            query = query.where(models.KpiConfig.kpi_code == filters["kpi_code"])
        
        result = await self.db.execute(query.offset(skip).limit(limit))
        configs = list(result.scalars().all())
        
        count_result = await self.db.execute(
            select(func.count(models.KpiConfig.id)).where(models.KpiConfig.is_active == True)
        )
        total = count_result.scalar() or 0
        
        return total, configs
    
    # =========================================================================
    # Admin CRUD Operations (for kpi_config router)
    # =========================================================================
    
    async def list_configs(
        self,
        kpi_code: Optional[str] = None,
        unit_id: Optional[int] = None,
        is_active: Optional[bool] = True,
        include_global: bool = False,
    ) -> List[models.KpiConfig]:
        """
        List all KPI configs with filters.
        include_global: when True + unit_id set, also returns global configs (unit_id IS NULL).
        Used by admin router (IDOR: manager sees unit + global).
        """
        query = select(models.KpiConfig).where(*self._norm_filters())

        if kpi_code:
            query = query.where(models.KpiConfig.kpi_code == kpi_code)
        if unit_id is not None:
            if include_global:
                # Manager scope: unit's configs + "true global" (unit=NULL AND officer=NULL)
                query = query.where(
                    or_(
                        models.KpiConfig.unit_id == unit_id,
                        and_(
                            models.KpiConfig.unit_id.is_(None),
                            models.KpiConfig.officer_id.is_(None),
                        ),
                    )
                )
            else:
                query = query.where(models.KpiConfig.unit_id == unit_id)
        if is_active is not None:
            query = query.where(models.KpiConfig.is_active == is_active)
        
        query = query.order_by(
            models.KpiConfig.kpi_code,
            models.KpiConfig.unit_id,
            models.KpiConfig.officer_id
        )
        
        result = await self.db.execute(query)
        return list(result.scalars().all())
    
    async def check_duplicate_exists(
        self,
        kpi_code: str,
        period_type: str,
        unit_id: Optional[int] = None,
        officer_id: Optional[int] = None,
        effective_year: Optional[int] = None,
        effective_month: Optional[int] = None,
        exclude_id: Optional[int] = None,
    ) -> Optional[models.KpiConfig]:
        """
        Định mức đang dùng ở đúng phạm vi và đúng tháng ấy; nhiều hàng thì hàng mới nhất.

        ``exclude_id``: bỏ qua chính hàng đang sửa.
        """
        config = models.KpiConfig
        query = select(config).where(
            *self._norm_filters(),
            config.kpi_code == kpi_code,
            config.period_type == period_type,
            config.unit_id.is_not_distinct_from(unit_id),
            config.officer_id.is_not_distinct_from(officer_id),
            config.effective_year.is_not_distinct_from(effective_year),
            config.effective_month.is_not_distinct_from(effective_month),
            config.is_active.is_(True),
        )
        if exclude_id is not None:
            query = query.where(config.id != exclude_id)
        result = await self.db.execute(query.order_by(config.id.desc()).limit(1))
        return result.scalar_one_or_none()

    # =========================================================================
    # CÁN BỘ VÀ SỐ NHẬP HỌC
    # =========================================================================

    async def get_unit_ids(
        self, officer_ids: Collection[int]
    ) -> Dict[int, Optional[int]]:
        """Đơn vị đang công tác của từng cán bộ."""
        result = await self.db.execute(
            select(models.User.id, models.User.unit_id).where(
                models.User.id.in_(officer_ids)
            )
        )
        return {officer_id: unit_id for officer_id, unit_id in result.all()}

    async def count_enrollments_ytd(
        self,
        officer_id: int,
        fiscal_year: int,
        as_of_date=None,
    ) -> int:
        """
        Count leads with final pipeline stage + positive outcome for enrollment KPI.

        Uses (defense-in-depth):
        - PipelineStage.is_final_stage == True
        - ConsultationStatus.counts_for_funnel == True
        - ConsultationStatus.outcome_type == "positive"  (excludes DROPPED_OUT)

        Args:
            officer_id: Officer ID
            fiscal_year: Fiscal year
            as_of_date: Optional date upper bound for historical periods (R0.5)

        Returns:
            Count of qualifying enrollments
        """
        from datetime import datetime, timezone, timedelta

        start = datetime(fiscal_year, 1, 1, tzinfo=timezone.utc)
        end = datetime(fiscal_year + 1, 1, 1, tzinfo=timezone.utc)

        # R0.5: When as_of_date provided, cap upper bound
        if as_of_date is not None:
            as_of_end = datetime(as_of_date.year, as_of_date.month, as_of_date.day, tzinfo=timezone.utc) + timedelta(days=1)
            end = min(end, as_of_end)

        result = await self.db.execute(
            select(func.count(models.Lead.id))
            .join(models.PipelineStage, models.Lead.pipeline_stage_id == models.PipelineStage.id)
            .join(models.ConsultationStatus, models.Lead.consultation_status_id == models.ConsultationStatus.id)
            .where(
                models.Lead.assigned_officer_id == officer_id,
                models.PipelineStage.is_final_stage == True,
                models.ConsultationStatus.counts_for_funnel == True,
                models.ConsultationStatus.outcome_type == "positive",
                models.Lead.deleted_at.is_(None),
                models.Lead.updated_at >= start,
                models.Lead.updated_at < end,
            )
        )
        return result.scalar() or 0

    async def count_enrollments_in_period(
        self,
        officer_id: int,
        start_date,
        end_date,
    ) -> int:
        """
        Count enrollments for an officer within a date range.

        Same triple-check join as count_enrollments_ytd but with arbitrary date range.
        Used by officer dashboard for enrollments_monthly metric.
        """
        result = await self.db.execute(
            select(func.count(models.Lead.id))
            .join(models.PipelineStage, models.Lead.pipeline_stage_id == models.PipelineStage.id)
            .join(models.ConsultationStatus, models.Lead.consultation_status_id == models.ConsultationStatus.id)
            .where(
                models.Lead.assigned_officer_id == officer_id,
                models.PipelineStage.is_final_stage == True,
                models.ConsultationStatus.counts_for_funnel == True,
                models.ConsultationStatus.outcome_type == "positive",
                models.Lead.deleted_at.is_(None),
                models.Lead.updated_at >= start_date,
                models.Lead.updated_at < end_date,
            )
        )
        return result.scalar() or 0

    async def count_enrollments_in_period_batch(
        self,
        officer_ids: List[int],
        start_date,
        end_date,
    ) -> int:
        """
        Count enrollments for multiple officers within a date range.

        Same semantics as count_enrollments_in_period() but for batch aggregation.
        Uses updated_at (event-based: when enrollment happened) not created_at.
        """
        result = await self.db.execute(
            select(func.count(models.Lead.id))
            .join(models.PipelineStage, models.Lead.pipeline_stage_id == models.PipelineStage.id)
            .join(models.ConsultationStatus, models.Lead.consultation_status_id == models.ConsultationStatus.id)
            .where(
                models.Lead.assigned_officer_id.in_(officer_ids),
                models.PipelineStage.is_final_stage == True,
                models.ConsultationStatus.counts_for_funnel == True,
                models.ConsultationStatus.outcome_type == "positive",
                models.Lead.deleted_at.is_(None),
                models.Lead.updated_at >= start_date,
                models.Lead.updated_at < end_date,
            )
        )
        return result.scalar() or 0

    async def count_enrollments_ytd_batch(
        self,
        officer_ids: List[int],
        fiscal_year: int,
        as_of_date=None,
    ) -> int:
        """
        Count enrollments for multiple officers in a fiscal year.

        Same semantics as count_enrollments_ytd() but for batch aggregation.
        Uses updated_at (event-based: when enrollment happened) not created_at.

        Args:
            as_of_date: Optional date upper bound for historical periods (R0.5)
        """
        from datetime import datetime, timezone, timedelta

        start = datetime(fiscal_year, 1, 1, tzinfo=timezone.utc)
        end = datetime(fiscal_year + 1, 1, 1, tzinfo=timezone.utc)

        # R0.5: When as_of_date provided, cap upper bound
        if as_of_date is not None:
            as_of_end = datetime(as_of_date.year, as_of_date.month, as_of_date.day, tzinfo=timezone.utc) + timedelta(days=1)
            end = min(end, as_of_end)

        result = await self.db.execute(
            select(func.count(models.Lead.id))
            .join(models.PipelineStage, models.Lead.pipeline_stage_id == models.PipelineStage.id)
            .join(models.ConsultationStatus, models.Lead.consultation_status_id == models.ConsultationStatus.id)
            .where(
                models.Lead.assigned_officer_id.in_(officer_ids),
                models.PipelineStage.is_final_stage == True,
                models.ConsultationStatus.counts_for_funnel == True,
                models.ConsultationStatus.outcome_type == "positive",
                models.Lead.deleted_at.is_(None),
                models.Lead.updated_at >= start,
                models.Lead.updated_at < end,
            )
        )
        return result.scalar() or 0

    async def count_enrollments_ytd_grouped(
        self,
        officer_ids: List[int],
        fiscal_year: int,
    ) -> Dict[int, int]:
        """
        Count enrollments per officer, returning {officer_id: count}.

        Same triple-check join as count_enrollments_ytd but with GROUP BY.
        Returns dict with entry for each officer_id in input (0 if no enrollments).
        """
        from datetime import datetime, timezone

        if not officer_ids:
            return {}

        start = datetime(fiscal_year, 1, 1, tzinfo=timezone.utc)
        end = datetime(fiscal_year + 1, 1, 1, tzinfo=timezone.utc)

        result = await self.db.execute(
            select(
                models.Lead.assigned_officer_id,
                func.count(models.Lead.id),
            )
            .join(models.PipelineStage, models.Lead.pipeline_stage_id == models.PipelineStage.id)
            .join(models.ConsultationStatus, models.Lead.consultation_status_id == models.ConsultationStatus.id)
            .where(
                models.Lead.assigned_officer_id.in_(officer_ids),
                models.PipelineStage.is_final_stage == True,
                models.ConsultationStatus.counts_for_funnel == True,
                models.ConsultationStatus.outcome_type == "positive",
                models.Lead.deleted_at.is_(None),
                models.Lead.updated_at >= start,
                models.Lead.updated_at < end,
            )
            .group_by(models.Lead.assigned_officer_id)
        )
        rows = result.all()
        counts = {oid: cnt for oid, cnt in rows}
        # Ensure every officer_id in input has an entry
        return {oid: counts.get(oid, 0) for oid in officer_ids}
