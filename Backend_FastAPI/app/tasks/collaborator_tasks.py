# app/tasks/collaborator_tasks.py
"""
Collaborator (CTV) Celery Tasks:
1. Attribution expiry: Clear referrer_id after 90 days, with 7-day warning
2. Weekly summary: Send weekly stats email to CTVs
"""
import logging
from datetime import datetime, timedelta, timezone

from ..celery_app import celery_app
from .utils import task_db_session, run_async_task

log = logging.getLogger(__name__)

# Attribution expiry config
ATTRIBUTION_EXPIRE_DAYS = 90
ATTRIBUTION_WARNING_DAYS = 7  # Start warning N days before expiry


# ============================================================================
# Task 5.1: Attribution Expiry
# ============================================================================

@celery_app.task(
    name="check_ctv_attribution_expiry_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def check_ctv_attribution_expiry_task(self):
    """
    Daily task: Check CTV lead attributions and expire them after 90 days.

    Schedule: 04:00 AM daily
    Logic:
    1. Day 83-89: Send warning notification (idempotent)
    2. Day 90+: Clear referrer_id, cancel pending commissions, log event
    """

    async def _run():
        from sqlalchemy import select, and_
        from app import models
        from app.models.collaborator import Collaborator, LeadClaim
        from app.services.notification_dispatcher import safe_dispatch
        from app.core.events import SystemEvents
        from app.services import commission_service

        now = datetime.now(timezone.utc)
        expire_cutoff = now - timedelta(days=ATTRIBUTION_EXPIRE_DAYS)
        warning_cutoff = now - timedelta(days=ATTRIBUTION_EXPIRE_DAYS - ATTRIBUTION_WARNING_DAYS)

        expired_count = 0
        warned_count = 0

        async with task_db_session() as db:
            # Query leads with approved claims that may be expiring
            result = await db.execute(
                select(
                    LeadClaim.id,
                    LeadClaim.collaborator_id,
                    LeadClaim.lead_id,
                    LeadClaim.reviewed_at,
                    models.Lead.referrer_id,
                    models.Lead.status,
                    Collaborator.user_id,
                )
                .join(models.Lead, LeadClaim.lead_id == models.Lead.id)
                .join(Collaborator, LeadClaim.collaborator_id == Collaborator.id)
                .where(
                    LeadClaim.status == "approved",
                    LeadClaim.reviewed_at.isnot(None),
                    LeadClaim.reviewed_at < warning_cutoff,
                    models.Lead.referrer_id.isnot(None),
                    models.Lead.deleted_at.is_(None),
                    models.Lead.status != "converted",  # Don't expire converted leads
                    Collaborator.deleted_at.is_(None),
                )
                # Thứ tự khoá chung của các lô ghi nhiều lead.
                .order_by(LeadClaim.lead_id)
            )
            rows = result.all()

            for row in rows:
                days_since_review = (now - row.reviewed_at).days

                if days_since_review >= ATTRIBUTION_EXPIRE_DAYS:
                    # EXPIRE: Clear referrer_id + cancel commissions
                    lead = await db.get(models.Lead, row.lead_id)
                    if lead and lead.referrer_id:
                        lead.referrer_id = None
                        await db.flush()

                        # Cancel pending commissions
                        await commission_service.cancel_commissions_for_lead(
                            db, row.lead_id,
                            reason="Attribution expired (90 days)",
                        )

                        # Update collaborator abuse tracking
                        collaborator = await db.get(Collaborator, row.collaborator_id)
                        if collaborator:
                            collaborator.expired_attribution_count = (
                                getattr(collaborator, "expired_attribution_count", 0) or 0
                            ) + 1
                            if collaborator.expired_attribution_count >= 5:
                                collaborator.is_flagged = True
                            await db.flush()

                        # Notify CTV
                        if row.user_id:
                            from app.services.notification_dispatcher import rooms_for_user
                            await safe_dispatch(
                                db=db,
                                event=SystemEvents.CTV_ATTRIBUTION_EXPIRED,
                                payload={
                                    "collaborator_id": row.collaborator_id,
                                    "lead_id": row.lead_id,
                                    "user_id": row.user_id,
                                    "actor_id": 0,
                                },
                                dedupe_key=f"ctv_attribution_expired:{row.lead_id}",
                                rooms=rooms_for_user(row.user_id),
                            )

                        expired_count += 1

                elif days_since_review >= (ATTRIBUTION_EXPIRE_DAYS - ATTRIBUTION_WARNING_DAYS):
                    # WARNING: Notify CTV about upcoming expiry
                    days_remaining = ATTRIBUTION_EXPIRE_DAYS - days_since_review
                    if row.user_id:
                        from app.services.notification_dispatcher import rooms_for_user
                        await safe_dispatch(
                            db=db,
                            event=SystemEvents.CTV_ATTRIBUTION_EXPIRING,
                            payload={
                                "collaborator_id": row.collaborator_id,
                                "lead_id": row.lead_id,
                                "days_remaining": days_remaining,
                                "user_id": row.user_id,
                                "actor_id": 0,
                            },
                            dedupe_key=f"ctv_attribution_expiring:{row.lead_id}:{days_remaining}",
                            rooms=rooms_for_user(row.user_id),
                        )
                    warned_count += 1

            await db.commit()

        return {
            "status": "success",
            "expired": expired_count,
            "warned": warned_count,
        }

    return run_async_task(_run, "check_ctv_attribution_expiry", log)


# ============================================================================
# Task 6.1: Weekly Summary (scheduled Monday 09:00)
# ============================================================================


def build_ctv_weekly_summary(
    collaborator_id: int,
    user_id,
    new_leads: int,
    commission_count: int,
    commission_total,
    now: datetime,
):
    """Payload + dedupe key of ONE ``ctv_weekly_summary`` (S9 bản 3, gói "Cán bộ và CTV").

    - Trải PHẲNG hai bộ đếm thật (``new_leads``, ``commissions``) + ``total_earnings`` + ``week`` lên payload: mẫu chữ của
      luật (seed: "Tuần này: ${new_leads} lead mới, ${commissions} hoa hồng.") đọc khoá PHẲNG, mà ``safe_substitute`` để
      nguyên ``${…}`` khi thiếu khoá. ``stats`` (dạng cũ) giữ lại cho nơi đọc cũ.
    - Khoá chống trùng mang NĂM ISO (``2026-W50``): chỉ số tuần thì tuần 1 năm sau đụng tuần 1 năm trước (NỢ-2 Codex).
    """
    iso = now.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    payload = {
        "collaborator_id": collaborator_id,
        "user_id": user_id,
        "new_leads": int(new_leads),
        "commissions": int(commission_count),
        "total_earnings": str(commission_total),
        "week": week,
        "stats": {
            "new_leads_this_week": int(new_leads),
            "commissions_this_week": int(commission_count),
            "commission_amount_this_week": str(commission_total),
        },
        "actor_id": 0,
    }
    return payload, f"ctv_weekly_summary:{collaborator_id}:{week}"


async def send_ctv_weekly_summaries(db, now: datetime) -> int:
    """Thân của ``send_ctv_weekly_summary_task`` trên MỘT phiên CSDL có sẵn — tách ra để test gọi THẬT (cùng truy vấn, cùng
    ``safe_dispatch``) mà không cần Celery. Trả số CTV đã gửi."""
    from sqlalchemy import select, func
    from app.models.collaborator import Collaborator
    from app.models.commission import CommissionRecord
    from app import models
    from app.core.events import SystemEvents
    from app.services.notification_dispatcher import rooms_for_user, safe_dispatch

    week_ago = now - timedelta(days=7)
    sent_count = 0

    # Get all active collaborators with user accounts
    result = await db.execute(
        select(Collaborator).where(
            Collaborator.status == "active",
            Collaborator.user_id.isnot(None),
            Collaborator.deleted_at.is_(None),
        )
    )
    collaborators = result.scalars().all()
    collab_ids = [c.id for c in collaborators]

    if not collab_ids:
        return 0

    # Batch query 1: leads per collaborator (1 query instead of N)
    leads_result = await db.execute(
        select(
            models.Lead.referrer_id,
            func.count(models.Lead.id).label("cnt"),
        ).where(
            models.Lead.referrer_id.in_(collab_ids),
            models.Lead.created_at >= week_ago,
            models.Lead.deleted_at.is_(None),
        ).group_by(models.Lead.referrer_id)
    )
    leads_by_collab = {row.referrer_id: row.cnt for row in leads_result.all()}

    # Batch query 2: commissions per collaborator (1 query instead of N)
    commission_result = await db.execute(
        select(
            CommissionRecord.collaborator_id,
            func.count(CommissionRecord.id).label("count"),
            func.coalesce(func.sum(CommissionRecord.amount), 0).label("total"),
        ).where(
            CommissionRecord.collaborator_id.in_(collab_ids),
            CommissionRecord.triggered_at >= week_ago,
        ).group_by(CommissionRecord.collaborator_id)
    )
    commissions_by_collab = {
        row.collaborator_id: {"count": row.count, "total": row.total}
        for row in commission_result.all()
    }

    # Read every attribute BEFORE the loop: a failed ``safe_dispatch`` rolls the session back and expires these rows.
    targets = [(c.id, c.user_id) for c in collaborators]
    for collab_id, collab_user_id in targets:
        comm_stats = commissions_by_collab.get(collab_id, {"count": 0, "total": 0})
        payload, dedupe_key = build_ctv_weekly_summary(
            collaborator_id=collab_id,
            user_id=collab_user_id,
            new_leads=leads_by_collab.get(collab_id, 0),
            commission_count=comm_stats["count"],
            commission_total=comm_stats["total"],
            now=now,
        )
        await safe_dispatch(
            db=db,
            event=SystemEvents.CTV_WEEKLY_SUMMARY,
            payload=payload,
            dedupe_key=dedupe_key,
            rooms=rooms_for_user(collab_user_id) if collab_user_id else ["role_admin"],
        )
        sent_count += 1

    await db.commit()
    return sent_count


@celery_app.task(
    name="send_ctv_weekly_summary_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=300,
)
def send_ctv_weekly_summary_task(self):
    """
    Weekly task: Send summary stats to all active CTVs.
    Schedule: Monday 09:00 AM
    """

    async def _run():
        now = datetime.now(timezone.utc)
        async with task_db_session() as db:
            sent_count = await send_ctv_weekly_summaries(db, now)
        return {"status": "success", "sent": sent_count}

    return run_async_task(_run, "send_ctv_weekly_summary", log)
