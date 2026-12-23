# app/tasks/cache_tasks.py
"""
Cache-related Celery tasks.

Handles cache recalculation and data synchronization tasks.
"""
import logging
from datetime import datetime, timezone

from ..celery_app import celery_app
from ..core.constants import UserRole
from .utils import task_db_session, run_async_task


# ============================================================================
# Lead Cache Recalculation Task (Nightly)
# ============================================================================
@celery_app.task(
    name="recalculate_lead_caches_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def recalculate_lead_caches_task(self):
    """
    Celery Beat nightly task to recalculate lead insight caches.
    
    Uses standardized error handling. Runs at 00:05 daily.
    """
    task_name = "recalculate_lead_caches_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting nightly lead cache recalculation...")

    async def _run_recalculation() -> dict:
        from sqlalchemy import select, func
        from .. import models
        from ..services.lead_cache_service import update_lead_cache

        result = {"total": 0, "updated": 0, "errors": 0}

        async with task_db_session() as session:
            count_result = await session.execute(
                select(func.count(models.Lead.id))
                .where(models.Lead.deleted_at.is_(None))
            )
            result["total"] = count_result.scalar() or 0
            
            if result["total"] == 0:
                task_log.info("No leads to recalculate")
                return result
            
            ids_result = await session.execute(
                select(models.Lead.id)
                .where(models.Lead.deleted_at.is_(None))
                .order_by(models.Lead.id)
            )
            lead_ids = [row[0] for row in ids_result.all()]
            
            batch_size = 100
            for i in range(0, len(lead_ids), batch_size):
                batch = lead_ids[i:i + batch_size]
                
                for lead_id in batch:
                    try:
                        await update_lead_cache(session, lead_id)
                        result["updated"] += 1
                    except Exception as e:
                        task_log.warning(f"Error updating lead {lead_id}: {e}")
                        result["errors"] += 1
                
                await session.commit()
                progress = min(i + batch_size, len(lead_ids))
                task_log.info(f"Progress: {progress}/{result['total']}")

        return result

    # Run with standardized error handling
    result = run_async_task(
        async_func=_run_recalculation,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["total", "updated", "errors"]
    )

    task_log.info(
        f"Nightly recalculation completed: total={result['total']}, "
        f"updated={result['updated']}, errors={result['errors']}"
    )
    return result


# ============================================================================
# Due Appointment Refresh Task (Every minute)
# ============================================================================

# Số lead tối đa mỗi lượt. Khoá dòng được giữ tới khi commit, nên trần này cũng là
# trần thời gian một cán bộ phải chờ khi lưu tư vấn; phần dư để lượt phút sau.
DUE_APPOINTMENT_BATCH_SIZE = 100


# Cố ý không ``autoretry_for``: beat gọi lại sau một phút với đúng phần việc còn lại,
# thử lại riêng chỉ sinh hai lượt chồng nhau.
@celery_app.task(name="refresh_due_appointments_task", bind=True)
def refresh_due_appointments_task(self):
    """
    Celery Beat task, mỗi phút: tính lại lead có giờ hẹn vừa qua.

    Gọi đúng ``update_lead_cache`` mà mọi đường ghi tư vấn đang dùng, nên kết quả là
    một trong ba: đánh dấu trễ thật, chuyển sang hẹn kế tiếp, hoặc bỏ hẹn đã được gọi
    sớm. Không phát tín hiệu tức thời; trang đang mở thấy ở lần tải kế tiếp.
    """
    task_name = "refresh_due_appointments_task"
    task_log = logging.getLogger(task_name)

    async def _run_refresh() -> dict:
        from sqlalchemy import func, select
        from ..core.log_redaction import loai_loi_an_toan
        from ..repositories.lead_repository import LeadRepository
        from ..services.lead_cache_service import update_lead_cache

        result = {"checked": 0, "updated": 0, "errors": 0}

        async with task_db_session() as session:
            # Cùng giao dịch với câu tìm lead ⇒ cùng một giá trị ``now()``.
            db_now = await session.scalar(select(func.now()))
            leads = await LeadRepository(session).lock_leads_with_outdated_overdue_flag(
                DUE_APPOINTMENT_BATCH_SIZE
            )
            result["checked"] = len(leads)

            # Lấy sẵn id: lùi về điểm lưu làm hết hạn thuộc tính của lead đang lỗi.
            for lead_id, lead in [(lead.id, lead) for lead in leads]:
                try:
                    # Điểm lưu cho TỪNG lead: lỗi CSDL làm hỏng cả giao dịch, chỉ
                    # try/except thì mọi lead sau đó và lệnh commit đều hỏng theo.
                    async with session.begin_nested():
                        await update_lead_cache(session, lead_id, lead)
                        # ``update_lead_cache`` so với giờ của máy ứng dụng, còn câu
                        # tìm lead so với giờ CSDL. Chốt cờ theo giờ CSDL để lead chắc
                        # chắn rời điều kiện tìm, và hẹn kế tiếp chưa tới giờ không bị
                        # bật cờ sớm rồi không ai xét lại.
                        lead.is_overdue = (
                            lead.next_activity_at is not None
                            and lead.next_activity_at < db_now
                        )
                    result["updated"] += 1
                except Exception as e:
                    # Không in chữ của lỗi: lỗi CSDL kèm nguyên tham số câu lệnh.
                    task_log.warning(
                        f"Error refreshing lead {lead_id}: {loai_loi_an_toan(e)}"
                    )
                    result["errors"] += 1

            await session.commit()

        return result

    result = run_async_task(
        async_func=_run_refresh,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["checked", "updated", "errors"]
    )

    # Cả lô đều hỏng thì các lead xếp sau không bao giờ tới lượt: phải thấy được.
    if result["errors"] and not result["updated"]:
        task_log.error(
            f"Due appointment refresh made no progress: errors={result['errors']}"
        )
    # Chạy mỗi phút: chỉ ghi nhật ký khi có việc.
    if result["checked"]:
        task_log.info(
            f"Due appointment refresh completed: checked={result['checked']}, "
            f"updated={result['updated']}, errors={result['errors']}"
        )
    return result


# ============================================================================
# KPI YTD Sync Task (Daily)
# ============================================================================
@celery_app.task(
    name="sync_kpi_ytd_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def sync_kpi_ytd_task(self):
    """
    Celery Beat daily task to sync KPI Year-to-Date progress for all officers.
    
    Uses standardized error handling. Runs at 01:00 daily.
    """
    task_name = "sync_kpi_ytd_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting KPI YTD sync...")

    async def _run_ytd_sync() -> dict:
        from sqlalchemy import select
        from .. import models
        from ..services import kpi_service

        result = {"officers": 0, "synced": 0, "errors": 0}
        fiscal_year = datetime.now(timezone.utc).year

        async with task_db_session() as session:
            officers_result = await session.execute(
                select(models.User.id)
                .where(
                    models.User.role == UserRole.OFFICER,
                    models.User.status == "active",
                )
            )
            officer_ids = [row[0] for row in officers_result.all()]
            result["officers"] = len(officer_ids)

            if result["officers"] == 0:
                task_log.info("No active officers to sync")
                return result

            task_log.info(f"Syncing YTD for {result['officers']} officers")

            for officer_id in officer_ids:
                try:
                    await kpi_service.sync_officer_ytd(session, officer_id, fiscal_year)
                    result["synced"] += 1
                except Exception as e:
                    task_log.warning(f"Error syncing officer {officer_id}: {e}")
                    result["errors"] += 1

            await session.commit()

        return result

    # Run with standardized error handling
    result = run_async_task(
        async_func=_run_ytd_sync,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["officers", "synced", "errors"]
    )

    task_log.info(
        f"KPI YTD sync completed: officers={result['officers']}, "
        f"synced={result['synced']}, errors={result['errors']}"
    )
    return result


# ============================================================================
# KPI Plan Monthly Sync Task (spec §6 Job 1 — Day 1 of month, 02:00 AM)
# ============================================================================
@celery_app.task(
    name="sync_kpi_plan_monthly_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def sync_kpi_plan_monthly_task(self):
    """
    Celery Beat monthly task — 4-step pipeline (Phase B5).

    Runs on day 1 of each month at 02:00 AM (VN timezone).
    For each active KpiPlan (current fiscal year):
      Step 1:   fill_month_actuals(prev_month, ALL plans)
                — populate 6 actual fields for last month (unit + officer)
      Step 1.5: rebalance_enrollment_targets(prev_month, OFFICER plans only)
                — redistribute remaining annual quota to future months based on YTD actuals
      Step 2:   recalibrate_factors(current_month, OFFICER plans only)
                — EMA + damping + derived KPI regen for future months
                — unit plans are immutable baseline, never recalibrated
      Step 3:   sync_plan_to_kpi_config(current_month, unit plans + orphan officer plans)
                — push 7 monthly KpiConfigs + annual KpiTarget per officer
                — unit plan sync resolves officer plan override internally

    Commit-per-plan isolation: 1 plan failure doesn't block others.
    January edge case: fills December actuals from previous year's plans.
    """
    task_name = "sync_kpi_plan_monthly_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting KPI plan monthly sync (B5 enhanced)...")

    async def _run_plan_sync() -> dict:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from ..models.config import KpiPlan
        from ..services import kpi_planning_service

        from zoneinfo import ZoneInfo
        VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
        now_local = datetime.now(VN_TZ)
        task_start_time = datetime.now(timezone.utc)
        fiscal_year = now_local.year
        current_month = now_local.month

        # Previous month for actuals fill
        if current_month == 1:
            prev_month = 12
            prev_fiscal_year = fiscal_year - 1
        else:
            prev_month = current_month - 1
            prev_fiscal_year = fiscal_year

        def _plan_modified_after(plan_obj, threshold):
            """Check if plan or any months modified after threshold."""
            if plan_obj.updated_at and plan_obj.updated_at > threshold:
                return True
            for m in (plan_obj.months or []):
                if m.updated_at and m.updated_at > threshold:
                    return True
            return False

        result = {
            "plans": 0, "synced": 0, "errors": 0,
            "total_officers": 0, "actuals_filled": 0,
        }

        # --- Discover plans ---
        # Current year plans (for steps 2-3)
        # Previous year plans too (for step 1 January edge case)
        years_to_query = {fiscal_year}
        if prev_fiscal_year != fiscal_year:
            years_to_query.add(prev_fiscal_year)

        async with task_db_session() as session:
            plans_result = await session.execute(
                select(KpiPlan)
                .options(selectinload(KpiPlan.months))
                .where(
                    KpiPlan.is_active == True,  # noqa: E712
                    KpiPlan.fiscal_year.in_(years_to_query),
                )
            )
            all_plans = list(plans_result.scalars().unique().all())

        current_year_plans = [p for p in all_plans if p.fiscal_year == fiscal_year]

        # Plans that need actuals filled (prev month — from prev fiscal year)
        plans_for_actuals = [p for p in all_plans if p.fiscal_year == prev_fiscal_year]

        # Step 2 (recalibrate + inline derived regen): ALL current-year plans
        plans_to_recalibrate = current_year_plans

        # Step 3 (sync to KpiConfig): unit plans + orphan officer plans only
        # (unit plan sync already resolves officer plans internally)
        unit_plans_current = [p for p in current_year_plans if p.officer_id is None]
        officer_plans_current = [p for p in current_year_plans if p.officer_id is not None]
        covered_unit_ids = {p.unit_id for p in unit_plans_current}
        orphan_officer_plans = [p for p in officer_plans_current if p.unit_id not in covered_unit_ids]
        plans_to_sync = unit_plans_current + orphan_officer_plans

        result["plans"] = len(set(
            p.id for p in plans_for_actuals + plans_to_recalibrate + plans_to_sync
        ))

        if result["plans"] == 0:
            task_log.info("No active plans found for years %s", years_to_query)
            return result

        task_log.info(
            "Plans discovered: %d actuals (year=%d, month=%d), "
            "%d recalibrate, %d sync (year=%d, month=%d)",
            len(plans_for_actuals), prev_fiscal_year, prev_month,
            len(plans_to_recalibrate), len(plans_to_sync),
            fiscal_year, current_month,
        )

        # --- Step 1: Fill actuals for previous month ---
        for plan in plans_for_actuals:
            try:
                async with task_db_session() as session:
                    await kpi_planning_service.fill_month_actuals(
                        session, plan.id, prev_month,
                    )
                    await session.commit()
                    result["actuals_filled"] += 1
                    task_log.info("Plan %d: actuals filled for month %d", plan.id, prev_month)
            except Exception as e:
                result["errors"] += 1
                task_log.warning("Plan %d: actuals fill failed for month %d: %s", plan.id, prev_month, e)

        # --- Step 1.5: Rebalance enrollment targets (OFFICER PLANS ONLY) ---
        officer_plans_for_rebalance = [p for p in plans_for_actuals if p.officer_id is not None]
        for plan in officer_plans_for_rebalance:
            try:
                async with task_db_session() as session:
                    fresh = (await session.execute(
                        select(KpiPlan)
                        .options(selectinload(KpiPlan.months))
                        .where(KpiPlan.id == plan.id)
                    )).scalar_one_or_none()
                    if fresh is None or not fresh.is_active:
                        continue
                    if _plan_modified_after(fresh, task_start_time):
                        task_log.info("Plan %d: skip rebalance — modified after task start", plan.id)
                        continue
                    await kpi_planning_service.rebalance_enrollment_targets(
                        session, plan.id, prev_month,
                    )
                    await session.commit()
                    task_log.info("Plan %d: rebalanced for month %d", plan.id, prev_month)
            except Exception as e:
                task_log.warning("Plan %d: rebalance failed: %s", plan.id, e)

        # --- Step 2: Recalibrate factors (OFFICER PLANS ONLY — unit plan is baseline) ---
        failed_plan_ids: set = set()
        officer_plans_to_recalibrate = [p for p in plans_to_recalibrate if p.officer_id is not None]
        for plan in officer_plans_to_recalibrate:
            try:
                async with task_db_session() as session:
                    fresh = (await session.execute(
                        select(KpiPlan)
                        .options(selectinload(KpiPlan.months))
                        .where(KpiPlan.id == plan.id)
                    )).scalar_one_or_none()
                    if fresh is None or not fresh.is_active:
                        continue
                    if _plan_modified_after(fresh, task_start_time):
                        task_log.info("Plan %d: skip recalibrate — modified after task start", plan.id)
                        continue
                    await kpi_planning_service.recalibrate_factors(
                        session, plan.id, current_month,
                    )
                    await session.commit()
                    task_log.info("Plan %d: recalibrated", plan.id)
            except Exception as e:
                failed_plan_ids.add(plan.id)
                result["errors"] += 1
                task_log.error("Plan %d: recalibrate/regenerate failed: %s", plan.id, e, exc_info=True)

        # --- Step 3: Sync to KpiConfig/KpiTarget (skip plans that failed step 2) ---
        for plan in plans_to_sync:
            if plan.id in failed_plan_ids:
                task_log.warning("Plan %d: skipping sync (step 2 failed)", plan.id)
                continue
            try:
                async with task_db_session() as session:
                    plan_result = await session.execute(
                        select(KpiPlan)
                        .options(selectinload(KpiPlan.months))
                        .where(KpiPlan.id == plan.id)
                    )
                    fresh_plan = plan_result.scalar_one_or_none()
                    if fresh_plan is None or not fresh_plan.is_active:
                        continue
                    if _plan_modified_after(fresh_plan, task_start_time):
                        task_log.info("Plan %d: skip sync — modified after task start", plan.id)
                        continue

                    target_officer = fresh_plan.officer_id
                    stats = await kpi_planning_service.sync_plan_to_kpi_config(
                        session, fresh_plan, current_month,
                        target_officer_id=target_officer,
                    )
                    await session.commit()

                    result["synced"] += 1
                    result["total_officers"] += stats.get("officers_synced", 0)
                    task_log.info(
                        "Plan %d: sync complete (%d officers, %d configs)",
                        plan.id, stats.get("officers_synced", 0),
                        stats.get("configs_upserted", 0),
                    )
            except Exception as e:
                result["errors"] += 1
                task_log.error("Plan %d: sync failed: %s", plan.id, e, exc_info=True)

        return result

    result = run_async_task(
        async_func=_run_plan_sync,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["plans", "synced", "errors"],
    )

    task_log.info(
        "KPI plan monthly sync completed: plans=%d, synced=%d, errors=%d, "
        "officers=%d, actuals_filled=%d",
        result["plans"], result["synced"], result["errors"],
        result.get("total_officers", 0), result.get("actuals_filled", 0),
    )
    return result


# ============================================================================
# KPI Plan Daily Actuals Sync (P4 — 03:15 AM daily)
# ============================================================================
@celery_app.task(
    name="sync_kpi_plan_actuals_daily_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def sync_kpi_plan_actuals_daily_task(self):
    """
    Celery Beat daily task — sync current month actuals for all active plans.

    Runs at 03:15 AM daily. For each active KpiPlan (current fiscal year):
      - Calls fill_month_actuals(plan_id, current_month, allow_current_month=True)
      - Commit-per-plan isolation (1 failure doesn't block others)
    """
    task_name = "sync_kpi_plan_actuals_daily_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting daily KPI plan actuals sync...")

    async def _run_daily_sync() -> dict:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from ..models.config import KpiPlan
        from ..services import kpi_planning_service

        from zoneinfo import ZoneInfo
        VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
        now_local = datetime.now(VN_TZ)
        fiscal_year = now_local.year
        current_month = now_local.month

        result = {"plans": 0, "synced": 0, "errors": 0}

        # Discover active plans for current fiscal year
        async with task_db_session() as session:
            plans_result = await session.execute(
                select(KpiPlan)
                .where(
                    KpiPlan.is_active == True,  # noqa: E712
                    KpiPlan.fiscal_year == fiscal_year,
                )
            )
            all_plans = list(plans_result.scalars().all())

        result["plans"] = len(all_plans)

        if result["plans"] == 0:
            task_log.info("No active plans found for year %d", fiscal_year)
            return result

        task_log.info(
            "Syncing actuals for %d plans (year=%d, month=%d)",
            len(all_plans), fiscal_year, current_month,
        )

        for plan in all_plans:
            try:
                async with task_db_session() as session:
                    await kpi_planning_service.fill_month_actuals(
                        session, plan.id, current_month,
                        allow_current_month=True,
                    )
                    await session.commit()
                    result["synced"] += 1
                    task_log.info("Plan %d: actuals synced for month %d", plan.id, current_month)
            except Exception as e:
                result["errors"] += 1
                task_log.warning("Plan %d: actuals sync failed for month %d: %s", plan.id, current_month, e)

        return result

    result = run_async_task(
        async_func=_run_daily_sync,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["plans", "synced", "errors"],
    )

    task_log.info(
        "Daily actuals sync completed: plans=%d, synced=%d, errors=%d",
        result["plans"], result["synced"], result["errors"],
    )
    return result


# ============================================================================
# Holiday Calendar Yearly Check (spec §7 — Nov 1st, Phase A9)
# ============================================================================
@celery_app.task(
    name="check_next_year_holidays_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=1,
    default_retry_delay=3600,
)
def check_next_year_holidays_task(self):
    """
    Celery Beat yearly task — check if holiday_calendar is seeded for next year.

    Runs on November 1st (2 months before new year) to give admin time to
    configure lunar holidays (Tết Nguyên Đán, Giỗ Tổ Hùng Vương).
    Logs warning if calendar is incomplete.
    """
    task_name = "check_next_year_holidays_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting next-year holiday calendar check...")

    async def _run_check() -> dict:
        from zoneinfo import ZoneInfo
        from ..services.calendar_service import get_holiday_status
        from ..services.notification_dispatcher import dispatch
        from ..core.events import SystemEvents

        VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
        next_year = datetime.now(VN_TZ).year + 1

        async with task_db_session() as session:
            status = await get_holiday_status(session, next_year)

            # Dispatch admin notification if calendar incomplete
            if not status["is_complete"]:
                try:
                    _, cb = await dispatch(
                        db=session,
                        event=SystemEvents.HOLIDAY_CALENDAR_INCOMPLETE,
                        payload={
                            "severity": "warning",
                            "year": next_year,
                            "message": status.get("warning", f"Lịch lễ năm {next_year} chưa đầy đủ"),
                            "action_url": f"/admin/kpi-planning/holidays/status/{next_year}",
                            "actor_id": 0,
                            "actor_name": "System",
                        },
                        dedupe_key=f"holiday_incomplete:{next_year}",
                        skip_preference_check=True,
                    )
                    await session.commit()
                    if cb:
                        await cb()
                except Exception as e:
                    task_log.warning("Failed to dispatch holiday notification: %s", e)

        return status

    result = run_async_task(
        async_func=_run_check,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["year", "total_holidays", "is_complete"],
    )

    if not result["is_complete"]:
        task_log.warning(
            "HOLIDAY CALENDAR INCOMPLETE for year %d: %s "
            "(total=%d, lunar=%s). Admin action required.",
            result["year"],
            result.get("warning", ""),
            result["total_holidays"],
            result["has_lunar_holidays"],
        )
    else:
        task_log.info(
            "Holiday calendar OK for year %d: %d holidays, lunar=%s",
            result["year"], result["total_holidays"], result["has_lunar_holidays"],
        )

    return result
