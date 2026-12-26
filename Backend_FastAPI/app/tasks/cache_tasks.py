# app/tasks/cache_tasks.py
"""
Cache-related Celery tasks.

Handles cache recalculation and data synchronization tasks.
"""
import logging
from datetime import datetime

from ..celery_app import celery_app
from ..utils import datetime_helpers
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

# Số lead tối đa mỗi lượt, kể cả lead tính lại bị hỏng. Khoá dòng được giữ tới khi
# commit, nên trần này cũng là trần thời gian một cán bộ phải chờ khi lưu tư vấn; phần
# dư để lượt phút sau.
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
        from ..core.log_redaction import loai_loi_an_toan
        from ..repositories.lead_repository import LeadRepository
        from ..services.lead_cache_service import update_lead_cache

        result = {"checked": 0, "updated": 0, "errors": 0}

        async with task_db_session() as session:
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

    # Không lead nào tính lại được: tác vụ vẫn báo thành công, nên phải thấy được ở đây.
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
# KPI: điền thực đạt của kế hoạch
# ============================================================================
async def _fill_plan_actuals(
    fiscal_year: int,
    month: int,
    task_log: logging.Logger,
    *,
    allow_current_month: bool = False,
) -> dict:
    """
    Điền thực đạt một tháng cho mọi kế hoạch đang chạy của năm ấy.

    Chỉ chạm các cột thực đạt; chỉ tiêu và mục tiêu do người đặt, tác vụ không sửa.
    Mỗi kế hoạch một giao dịch riêng: một kế hoạch lỗi không kéo theo các kế hoạch khác.
    """
    from sqlalchemy import select
    from ..models.config import KpiPlan
    from ..services import kpi_planning_service

    async with task_db_session() as session:
        rows = await session.execute(
            select(KpiPlan.id)
            .where(KpiPlan.is_active.is_(True), KpiPlan.fiscal_year == fiscal_year)
            .order_by(KpiPlan.id)
        )
        plan_ids = list(rows.scalars().all())

    result = {"plans": len(plan_ids), "synced": 0, "errors": 0}
    for plan_id in plan_ids:
        try:
            async with task_db_session() as session:
                await kpi_planning_service.fill_month_actuals(
                    session, plan_id, month, allow_current_month=allow_current_month
                )
                await session.commit()
            result["synced"] += 1
        except Exception as e:
            result["errors"] += 1
            task_log.warning(
                "Plan %d: actuals fill failed for %d/%d: %s",
                plan_id, month, fiscal_year, e,
            )
    return result


@celery_app.task(
    name="sync_kpi_plan_monthly_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def sync_kpi_plan_monthly_task(self):
    """
    Celery Beat, 02:00 ngày 1 hằng tháng: chốt thực đạt của tháng vừa xong.

    Tháng 1 thì chốt tháng 12 của kế hoạch năm trước.
    """
    task_name = "sync_kpi_plan_monthly_task"
    task_log = logging.getLogger(task_name)

    today = datetime_helpers.today_vn()
    fiscal_year, month = (
        (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    )
    result = run_async_task(
        async_func=lambda: _fill_plan_actuals(fiscal_year, month, task_log),
        task_name=task_name,
        task_log=task_log,
        validate_keys=["plans", "synced", "errors"],
    )
    task_log.info(
        "KPI actuals closed for %d/%d: plans=%d, synced=%d, errors=%d",
        month, fiscal_year, result["plans"], result["synced"], result["errors"],
    )
    return result


@celery_app.task(
    name="sync_kpi_plan_actuals_daily_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def sync_kpi_plan_actuals_daily_task(self):
    """Celery Beat, 03:15 mỗi ngày: cập nhật thực đạt của tháng đang chạy."""
    task_name = "sync_kpi_plan_actuals_daily_task"
    task_log = logging.getLogger(task_name)

    today = datetime_helpers.today_vn()
    result = run_async_task(
        async_func=lambda: _fill_plan_actuals(
            today.year, today.month, task_log, allow_current_month=True
        ),
        task_name=task_name,
        task_log=task_log,
        validate_keys=["plans", "synced", "errors"],
    )
    task_log.info(
        "KPI actuals refreshed for %d/%d: plans=%d, synced=%d, errors=%d",
        today.month, today.year, result["plans"], result["synced"], result["errors"],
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
