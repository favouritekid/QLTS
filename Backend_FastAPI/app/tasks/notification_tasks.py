# app/tasks/notification_tasks.py
"""
Notification-related Celery tasks.

Handles broadcasting notifications via Socket.IO/Email and consultation reminders.
"""
import logging
from datetime import datetime, timedelta, timezone

from ..celery_app import celery_app
from ..config import settings
from .utils import task_db_session, run_async_task, validate_result


# ============================================================================
# Broadcast Notification Task
# ============================================================================
@celery_app.task(
    name="broadcast_notification_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=3,
    default_retry_delay=30,
)
def broadcast_notification_task(
    self,
    notification_ids: list,
    channels: list,
    event: str = "notification"
):
    """
    Celery task to broadcast notifications via Socket.IO and Email.

    Uses standardized error handling. Idempotent: checks if already sent.
    """
    task_name = "broadcast_notification_task"
    task_log = logging.getLogger(task_name)
    task_log.info(
        f"Broadcast task started: {len(notification_ids)} notifications, "
        f"channels={channels}, event={event}"
    )

    async def _run_broadcast():
        from sqlalchemy import select
        from .. import models
        from ..services.email_service import EmailService

        sent_count = 0
        email_count = 0
        failed_count = 0

        async with task_db_session() as session:
            result = await session.execute(
                select(models.Notification)
                .where(models.Notification.id.in_(notification_ids))
            )
            notifications = result.scalars().all()

            if not notifications:
                task_log.warning(f"No notifications found for IDs: {notification_ids}")
                return {"sent": 0, "email": 0, "failed": 0}

            for notification in notifications:
                try:
                    user = await session.get(models.User, notification.user_id)
                    if not user:
                        task_log.warning(f"User {notification.user_id} not found")
                        failed_count += 1
                        continue

                    # ✅ FIX Bug #5: Skip notifications for inactive users
                    if user.status != "active":
                        task_log.debug(f"User {notification.user_id} is inactive, skipping")
                        continue

                    notification_data = notification.data or {}
                    if notification_data.get("_broadcast_sent"):
                        task_log.debug(f"Notification {notification.id} already broadcast")
                        continue

                    if "browser" in channels:
                        sent_count += await _emit_socket_notification(notification)

                    if "email" in channels:
                        email_count += await _send_email_notification(
                            session, user, notification, notification_data
                        )

                    if notification.data is None:
                        notification.data = {}
                    notification.data["_broadcast_sent"] = True
                    notification.data["_broadcast_at"] = datetime.now(timezone.utc).isoformat()

                except Exception as e:
                    task_log.error(f"Failed to process notification {notification.id}: {e}")
                    failed_count += 1

            await session.commit()

        return {"sent": sent_count, "email": email_count, "failed": failed_count}

    # Run with standardized error handling
    result = run_async_task(
        async_func=_run_broadcast,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["sent", "email", "failed"]
    )

    task_log.info(
        f"Broadcast task completed: sent={result['sent']}, "
        f"email={result['email']}, failed={result['failed']}"
    )
    return result


async def _emit_socket_notification(notification) -> int:
    """Emit notification via Socket.IO. Returns 1 if success, 0 otherwise."""
    task_log = logging.getLogger("broadcast_notification_task")
    try:
        from ..socket_manager import sio

        room_name = f"user_room_{notification.user_id}"
        await sio.emit(
            "notification",
            {
                "id": notification.id,
                "type": notification.type,
                "title": notification.title,
                "message": notification.message,
                "link": notification.link,
                "data": notification.data,
                "created_at": notification.created_at.isoformat() if notification.created_at else None,
                "is_read": notification.is_read,
            },
            room=room_name
        )
        return 1
    except Exception as e:
        task_log.error(f"Socket emit failed for notification {notification.id}: {e}")
        return 0


async def _send_email_notification(session, user, notification, notification_data) -> int:
    """Send email notification based on user preferences. Returns 1 if sent, 0 otherwise."""
    task_log = logging.getLogger("broadcast_notification_task")
    try:
        from sqlalchemy import select
        from .. import models
        from ..services.email_service import EmailService

        pref_result = await session.execute(
            select(models.NotificationPreference)
            .where(models.NotificationPreference.user_id == user.id)
        )
        pref = pref_result.scalar_one_or_none()

        should_send_email = True
        if pref:
            if not pref.email_enabled:
                should_send_email = False
            if notification_data.get("group"):
                group_prefs = (pref.type_preferences or {}).get(notification_data["group"], {})
                if group_prefs.get("email") is False:
                    should_send_email = False

        if should_send_email and user.email:
            email_service = EmailService()
            if email_service.send_notification_email(
                user.email,
                user.full_name or user.username,
                notification
            ):
                return 1
    except Exception as e:
        task_log.error(f"Email failed for notification {notification.id}: {e}")
    return 0


# ============================================================================
# Consultation Reminder Task (Celery Beat)
# ============================================================================
@celery_app.task(
    name="check_consultation_reminders_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=60,
)
def check_consultation_reminders_task(self):
    """
    Celery Beat periodic task to check and send consultation reminders.

    Uses standardized error handling. Runs every minute.
    """
    import pytz
    
    task_name = "check_consultation_reminders_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting consultation reminder check...")

    async def _run_reminder_check() -> dict:
        from sqlalchemy import and_, select
        from sqlalchemy.orm import selectinload
        from ..core.events import SystemEvents
        from ..models.lead import Consultation, Lead
        from ..models.program_offering import ProgramOffering
        from ..repositories.lead_repository import (
            APPOINTMENT_REMINDER_LEAD,
            LeadRepository,
            open_appointment_condition,
        )
        from ..repositories.notification_delivery_repository import NotificationDeliveryRepository
        from ..repositories.notification_repository import NotificationRepository
        from ..services import notification_dispatcher
        from ..services.notification_payloads import EventPayload

        result = {"checked": 0, "sent": 0, "failed": 0}
        post_commit_callbacks = []

        async with task_db_session() as session:
            app_tz = pytz.timezone(settings.TIMEZONE)
            now = datetime.now(timezone.utc).astimezone(app_tz)
            # Giờ hẹn tính tới PHÚT: hẹn cũ còn lưu lẻ giây vào và ra khung nhắc cùng lúc với hẹn hiện cùng giờ.
            # Dời hai mốc của khung thay vì cắt giây ở cột, để câu truy vấn mỗi phút vẫn dùng được chỉ mục.
            next_minute = now.replace(second=0, microsecond=0) + timedelta(minutes=1)

            query = (
                select(Consultation, Lead)
                .join(Lead, Consultation.lead_id == Lead.id)
                .options(
                    # Eager-load the offering→program chain so payload builder
                    # can receive a pre-resolved major_name without touching
                    # ORM relationships itself (builder contract at
                    # notification_payloads.py:3).
                    selectinload(Lead.offering).selectinload(ProgramOffering.program),
                )
                .where(
                    and_(
                        Lead.deleted_at.is_(None),
                        Consultation.deleted_at.is_(None),
                        Consultation.scheduled_at.isnot(None),
                        # Grace 30 phút (KHÔNG phải từ `now`): bắt mốc VỪA trôi qua do
                        # beat trễ / jitter / hẹn đặt ở quá khứ gần — KHÔNG nới tới
                        # hàng giờ. Template là "lịch hẹn sắp tới" + minutes_until bị
                        # clamp về 0, nới rộng → gửi nhắc SAI cho hẹn đã qua lâu.
                        Consultation.scheduled_at >= next_minute - timedelta(minutes=30),
                        Consultation.scheduled_at < next_minute + APPOINTMENT_REMINDER_LEAD,
                        Consultation.reminder_sent == False,
                        # CÙNG luật với next_activity_at và nút Dời / Huỷ: đã nói chuyện được với
                        # khách hoặc đã có hẹn mới thì hẹn cũ không còn được nhắc, cả cho cán bộ
                        # lẫn cho khách.
                        open_appointment_condition(now),
                    )
                )
            )

            # Lead trước, lượt tư vấn sau: cùng chiều với sửa / xoá lượt tư vấn và xoá lead. Có khoá
            # rồi mới đọc lại, để hẹn vừa bị huỷ trong lúc chờ không còn được nhắc.
            due = (await session.execute(query)).all()
            locked_lead_ids = await LeadRepository(session).lock_leads_in_id_order(
                [lead.id for _, lead in due]
            )
            db_result = await session.execute(
                query.where(LeadRepository.id_in(locked_lead_ids))
                .execution_options(populate_existing=True)
            )
            consultations_with_leads = db_result.all()
            result["checked"] = len(consultations_with_leads)

            # Dedupe lead: 1 lead có thể có NHIỀU hẹn đáo hạn cùng lượt beat —
            # recompute next_activity_at + emit lead_updated 1 lần/lead SAU vòng lặp
            # (tránh N lần recompute + N event trùng).
            affected_lead_ids = set()

            for consultation, lead in consultations_with_leads:
                try:
                    scheduled = consultation.scheduled_at
                    if scheduled.tzinfo is None:
                        scheduled = app_tz.localize(scheduled)

                    time_diff = scheduled - now
                    minutes_until = max(0, int(time_diff.total_seconds() / 60))

                    # Resolve major_name pre-dispatch so the payload builder
                    # stays pure (does not touch ORM relationships).
                    major_name = None
                    if lead.offering is not None and lead.offering.program is not None:
                        major_name = lead.offering.program.name

                    payload = EventPayload.for_consultation_reminder(
                        consultation,
                        lead,
                        minutes_until=minutes_until,
                        major_name=major_name,
                    )
                    # Ghi lượt mới mà giữ hẹn thì lượt mới mang giờ cũ và chưa có dấu "đã nhắc". Bộ gửi
                    # xét TỪNG người theo khoá chống trùng: ai đã nhận tin cho giờ ấy thì thôi, ai chưa
                    # (lead vừa chuyển cán bộ, tin trước hỏng hẳn) vẫn được nhắc. Khoá nay theo giờ hẹn,
                    # còn tin gửi từ bản trước khoá theo MÃ LƯỢT, nên giờ này đã có tin thì dùng tiếp đúng
                    # khoá của tin ấy. Các lần nhắc cho một giờ hẹn cách nhau chưa tới một giờ: hai giờ là
                    # đủ để tìm.
                    dedupe_key = await NotificationRepository(session).get_reminder_dedupe_key(
                        lead.id, payload["scheduled_time_vn"], since=now - timedelta(hours=2)
                    )
                    _, notif_cb = await notification_dispatcher.dispatch(
                        db=session,
                        event=SystemEvents.CONSULTATION_REMINDER,
                        payload=payload,
                        dedupe_key=dedupe_key,
                        rooms=notification_dispatcher.rooms_for_lead(lead),
                    )
                    if notif_cb:
                        post_commit_callbacks.append(notif_cb)

                    consultation.reminder_sent = True
                    result["sent"] += 1
                    await session.flush()
                    affected_lead_ids.add(lead.id)

                except Exception as e:
                    task_log.error(f"Failed to send reminder for consultation #{consultation.id}: {e}")
                    result["failed"] += 1

            # Recompute next_activity_at 1 lần/lead (trong transaction, trước commit).
            from ..services.lead_service import update_lead_next_activity
            for lead_id in affected_lead_ids:
                await update_lead_next_activity(session, lead_id)

            # Việc CUỐI trước khi lưu: từ đây không gọi ra ngoài nữa, vì khoá lấy ở bước này giữ tới lúc lưu xong.
            await NotificationDeliveryRepository(session).withdraw_needless_replacements(
                SystemEvents.CONSULTATION_REMINDER
            )
            await session.commit()

            # Post-commit: emit lead_updated 1 lần/lead (dedupe) + notif callbacks.
            for lead_id in affected_lead_ids:
                await _emit_lead_updated(lead_id)
            for cb in post_commit_callbacks:
                await cb()

        return result

    # Run with standardized error handling
    result = run_async_task(
        async_func=_run_reminder_check,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["checked", "sent", "failed"]
    )

    task_log.info(
        f"Reminder check completed: checked={result['checked']}, "
        f"sent={result['sent']}, failed={result['failed']}"
    )
    return result


async def _emit_lead_updated(lead_id: int):
    """Emit lead_updated event to refresh frontend."""
    try:
        from ..socket_manager import sio
        await sio.emit("lead_updated", {
            "lead_id": lead_id,
            "updated_fields": ["next_activity_at"],
            "status_changed": False,
            "updated_by": "system",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as e:
        logging.getLogger("check_consultation_reminders_task").warning(
            f"Failed to emit lead_updated: {e}"
        )


# ============================================================================
# Cleanup Old Notifications Task
# ============================================================================
@celery_app.task(
    name="cleanup_old_notifications_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=3,
    default_retry_delay=60,
)
def cleanup_old_notifications_task(self):
    """
    Periodic task to clean up old notifications.
    Retention period defaults to 30 days if not configured.
    """
    task_name = "cleanup_old_notifications_task"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting notification cleanup task...")
    
    async def _run_cleanup():
        from sqlalchemy import delete
        from .. import models
        
        # Default 30 days retention
        retention_days = getattr(settings, "NOTIFICATION_RETENTION_DAYS", 30)
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=retention_days)
        
        async with task_db_session() as session:
            # Delete old notifications
            result = await session.execute(
                delete(models.Notification)
                .where(models.Notification.created_at < cutoff_date)
            )
            deleted_count = result.rowcount
            await session.commit()
            
        return {"deleted": deleted_count, "cutoff": cutoff_date.isoformat()}

    # Run with standardized error handling
    result = run_async_task(
        async_func=_run_cleanup,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["deleted", "cutoff"]
    )
    
    task_log.info(f"Cleanup completed: deleted {result.get('deleted')} notifications older than {result.get('cutoff')}")
    return result

