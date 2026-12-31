# app/tasks/delivery_tasks.py
"""
Phase C1+C2: Celery tasks for executing notification deliveries.

C1: execute_notification_delivery — worker for non-browser channels
C2: exponential backoff retry, permanent/transient error classification,
    dead-letter pipeline, sweep_retry_deliveries Beat task

Flow:
  1. Load delivery by ID
  2. Check idempotency (skip if not in queued/failed)
  3. Re-check scheduled_for of a queued delivery (re-enqueue if too early)
  4. Ask consent/preference, quota, breaker; only then lock the row, re-check 2, skip a failed one whose next_retry_at
     is still ahead
  5. Call channel.execute_delivery(delivery, db)
  6. On success: mark_sent
  7. On failure: classify error → transient (retry w/ backoff) or permanent (dead-letter)
"""
import logging
import traceback
from app.core.log_redaction import chu_loi_an_toan  # V6 vòng 5: lỗi CSDL ra ngoài log ⇒ tóm tắt
from app.core.log_redaction import loai_loi_an_toan  # Z1: kênh zalo ⇒ chỉ loại + mã số
from datetime import datetime, timedelta, timezone

from ..celery_app import celery_app
from .utils import task_db_session, run_async_task


# =============================================================================
# Error classification
# =============================================================================

PERMANENT_ERRORS = frozenset({
    "consent_revoked",
    "consent_not_granted",
    "preference_disabled",
    "user_not_found",
    "no_email",
    "no_phone",
    "invalid_phone",
    "channel_not_implemented",
    "execute_delivery_not_supported",
    # Zalo ZNS permanent errors
    "Zalo error -216",   # Template không tồn tại
    "Zalo error -230",   # SĐT không dùng Zalo
    "Zalo error -202",   # App không có quyền
    "Zalo error -204",   # OA bị khoá
    # v5 Step 13: Zalo Bot permanent errors — link missing / staff opted out
    "no_zalo_bot_link",
    "empty_text",
})
# -217 (template chưa duyệt) = TRANSIENT — template có thể được duyệt sau
# -210 (quota hết) = TRANSIENT — quota reset theo ngày
# All other errors = transient → retry

RETRY_BACKOFF_BASE = 60      # seconds
RETRY_BACKOFF_MAX = 3600     # cap at 1 hour

# Dấu ở phần đầu (header) của một việc trong hàng đợi: việc này xếp cho tin đang chờ gửi, chỉ để thử lần đầu kể từ lúc
# tạo tin hay lúc bấm "Gửi lại". Việc của lô tin tới giờ thử lại thì không mang. Đừng đổi thành tham số của hàm: lùi về
# bản trước thì worker cũ bỏ qua header lạ mà vẫn gửi, còn gặp tham số lạ thì việc ấy hỏng.
FIRST_ATTEMPT = "first_attempt"


def _is_permanent_error(error_reason: str) -> bool:
    """Check if error is permanent (no point retrying)."""
    if not error_reason:
        return False
    for pe in PERMANENT_ERRORS:
        if pe in error_reason:
            return True
    return False


def _safe_frames(exc: BaseException, limit: int = 5) -> str:
    """Z1: khung ngăn xếp KHÔNG chữ — ``tệp:dòng:hàm`` của ``limit`` khung cuối.
    Không đọc ``str(exc)``, không đọc dòng mã nguồn, không đi chuỗi cause/context."""
    try:
        frames = traceback.extract_tb(exc.__traceback__)[-limit:]
        return " <- ".join(
            "%s:%s:%s" % (f.filename.rsplit("/", 1)[-1], f.lineno, f.name)
            for f in reversed(frames)
        )
    except Exception:  # noqa: BLE001 — chẩn đoán phụ, không được làm hỏng task
        return "?"


def _calculate_next_retry(attempt_count: int) -> datetime:
    """Exponential backoff: 60s * 2^attempt, capped at 1 hour."""
    delay = min(RETRY_BACKOFF_BASE * (2 ** attempt_count), RETRY_BACKOFF_MAX)
    return datetime.now(timezone.utc) + timedelta(seconds=delay)


async def _close_first_attempt(session, delivery_id: int) -> bool:
    """Việc thử lần đầu (``FIRST_ATTEMPT``) thấy tin không còn phải gửi: nhà cung cấp vừa báo một lần gọi trước đã tới.
    Ghi là lần thử đầu đã dùng rồi trả ``True``: người gọi bỏ việc. ``False``: vừa có người bấm "Gửi lại", phải gửi.

    Không ghi thì bên ấy báo hỏng tiếp một lần gọi khác là việc còn lại của tin trong hàng đợi thấy "hỏng mà chưa ai thử"
    nên gửi, người nhận có hai tin. Lời báo hỏng ấy mà tới ngay lúc đang đợi dòng thì cũng bỏ việc. Xét và ghi trong cùng
    một lần giữ dòng, kẻo ghi "đã dùng" lên lần thử mà người vừa bấm "Gửi lại" xin thêm."""
    from app.models.notification_delivery import NotificationDelivery

    delivery = await session.get(
        NotificationDelivery, delivery_id, with_for_update=True, populate_existing=True
    )
    settled = not delivery or delivery.status != "queued"
    if delivery and settled:
        delivery.attempt_count = max(delivery.attempt_count, 1)
    await session.commit()
    return settled


async def _claim_for_sending(session, delivery_id: int, first_attempt: bool, can_send: bool):
    """Giữ dòng của tin rồi xét lại nó từ đầu. ``None``: lúc này không có gì để gửi. Người gọi giữ dòng ấy tới khi lưu
    xong kết quả gửi. ``first_attempt``: việc đang làm có mang dấu ``FIRST_ATTEMPT`` không. ``can_send`` sai (kênh đang
    đóng, người nhận không còn được nhận): người gọi chỉ hẹn lại hoặc bỏ hẳn tin.

    Một tin có thể nằm trong hàng đợi hai lần (lượt quét vừa xếp thì người vận hành bấm "Gửi lại"): hai worker cùng thấy
    "chờ gửi" là cùng gửi."""
    from app.core.event_catalog import allows_replacement
    from app.models.notification_delivery import NotificationDelivery
    from app.repositories.notification_delivery_repository import NotificationDeliveryRepository

    repo = NotificationDeliveryRepository(session)
    while True:
        delivery = await session.get(
            NotificationDelivery, delivery_id, with_for_update=True, populate_existing=True
        )
        if not delivery or delivery.status not in ("queued", "failed"):
            if first_attempt:
                await _close_first_attempt(session, delivery_id)
            return None
        # Tin nằm hai lần trong hàng đợi mà việc kia đã thử nó rồi thì việc này thừa. Tin đang ghi là hỏng cũng đừng gửi:
        # có khi nhà cung cấp vừa báo hỏng một lần gọi CŨ, còn lần của việc kia thì đã tới, gửi nữa là người nhận có hai
        # tin. Thử lại là phần của lượt quét. Chưa ai thử (họ báo một lần trước đã tới rồi lại báo hỏng) thì vẫn gửi.
        if first_attempt and delivery.status == "failed" and delivery.attempt_count:
            return None
        # Còn hẹn giờ thử lại ở phía trước thì đây là lần xếp hàng thừa: lần thử trước vừa hỏng tạm. Gửi ngay là chưa kịp
        # nghe nhà cung cấp báo lần ấy thật ra đã tới, người nhận có hai tin. Lượt quét thử lại sẽ xếp tin này vào đúng
        # giờ. Lịch của tin đang chờ gửi thì khác, nó chỉ để lượt quét nhìn thấy tin: không phải đợi.
        # Phải xét TRƯỚC khi làm tin sống lại: tin được tính là sắp tới mà lúc này chưa gửi thì tác vụ nhắc thôi tạo tin
        # thay, người nhận đợi oan tới giờ thử lại.
        now = datetime.now(timezone.utc)
        if delivery.status == "failed" and delivery.next_retry_at and delivery.next_retry_at > now:
            # Nhích lịch để lượt quét đang dở nhận ra tin chưa được thử: nó chỉ xoá đúng lịch nó đã đọc. Để nguyên thì
            # lúc đồng hồ máy vừa lùi, nó xoá lịch của tin vừa bị bỏ qua ở đây và không còn ai gửi tin ấy.
            delivery.next_retry_at += timedelta(microseconds=1)
            await session.commit()
            return None
        if not (
            delivery.status == "failed"
            and allows_replacement(delivery.event)
            and await repo.will_never_arrive(delivery_id)
        ):
            return delivery
        if not can_send:
            # Chưa gửi được thì tin vẫn là hỏng hẳn, và phải ghi ra: chỉ hẹn lại thôi thì giờ thử mới làm nó được tính
            # là sắp tới, người nhận lại đợi oan như trên. Tới lúc gửi được mới xét tiếp như dưới đây.
            delivery.dead_lettered_at = now
            return delivery
        # Tin đã tính là không bao giờ tới mà việc của nó còn trong hàng đợi: gửi như mọi tin hỏng khác, trừ khi người
        # nhận đã có tin thay. Lưu ngay: tác vụ nhắc phải thấy tin này lại sắp tới để khỏi tạo tin thay, và khoá của lần
        # nhắc không được giữ trong lúc gọi nhà cung cấp. Lưu là nhả cả dòng, bên khác có thể vừa đổi tin nên xét lại
        # từ đầu.
        if not await repo.revive_unless_replaced(delivery):
            return None
        await session.commit()


# =============================================================================
# Main delivery execution task
# =============================================================================

@celery_app.task(
    name="execute_notification_delivery",
    bind=True,
    max_retries=0,  # C2: manual retry management, no Celery autoretry
    acks_late=True,
)
def execute_notification_delivery(self, delivery_id: int):
    """
    Execute a single notification delivery.

    C2 changes:
    - No autoretry — retry managed via next_retry_at + sweep task
    - Exponential backoff: 60s, 120s, 240s, ... cap 1h
    - Permanent errors → dead-letter immediately
    - Transient errors → schedule retry if under max_retries
    """
    task_name = "execute_notification_delivery"
    task_log = logging.getLogger(task_name)
    task_log.info(f"Executing delivery {delivery_id}")
    # Đừng đọc ở ``request.headers``: bên xếp việc có bật Sentry thì chỗ ấy chỉ còn phần Sentry thêm vào.
    first_attempt = bool(self.request.get(FIRST_ATTEMPT))

    async def _run():
        from app.models.notification_delivery import NotificationDelivery
        from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
        from app.services.notification_channels import get_channel
        from app.services import notification_delivery_service

        async with task_db_session() as session:
            # 1. Load delivery. CHƯA giữ dòng: từ đây tới bước 4d còn gọi hàng đợi và Redis, bên ấy treo thì lâu bao
            # nhiêu cũng có thể. Giữ dòng lúc ấy là lượt quét thử lại đứng đợi, mà nó đang giữ dòng của các tin khác
            # trong lô: người bấm "Gửi lại" một tin chẳng liên quan phải đợi theo tới khi yêu cầu hết hạn.
            delivery = await session.get(NotificationDelivery, delivery_id)
            if not delivery:
                task_log.warning(f"Delivery {delivery_id} not found")
                return {"status": "not_found", "delivery_id": delivery_id}

            # 2. Idempotency: only process queued or failed (retry)
            if delivery.status not in ("queued", "failed") and (
                not first_attempt or delivery.attempt_count or await _close_first_attempt(session, delivery_id)
            ):
                task_log.info(
                    f"Delivery {delivery_id} status={delivery.status}, skipping"
                )
                return {"status": "skipped_idempotent", "delivery_id": delivery_id}

            # 3. Check scheduled_for: re-enqueue if too early. Tin đã hỏng một lần thì bước của nó tới giờ từ trước rồi,
            # bước 4d lo giờ thử lại của nó. Hỏi cả tin ấy thì lúc đồng hồ máy vừa lùi, nó cũng bị đặt lại giờ: hàng đợi
            # mà từ chối thì lượt quét xoá lịch của nó, không còn ai gửi nữa.
            now = datetime.now(timezone.utc)
            if delivery.status == "queued" and delivery.scheduled_for and delivery.scheduled_for > now:
                seconds_until = (delivery.scheduled_for - now).total_seconds()
                task_log.info(
                    f"Delivery {delivery_id} scheduled for {delivery.scheduled_for}, "
                    f"re-enqueueing in {seconds_until:.0f}s"
                )
                try:
                    execute_notification_delivery.apply_async(
                        args=[delivery_id],
                        countdown=seconds_until,
                        headers={FIRST_ATTEMPT: True},
                    )
                except Exception:
                    # Celery coi việc lỗi là việc đã xong nên tin không còn trong hàng đợi. Để nó cho lượt quét thử lại,
                    # kẻo tới lượt dọn tin kẹt quá 30 phút mới có người gửi.
                    await NotificationDeliveryRepository(session).schedule_unqueued([delivery_id])
                    await session.commit()
                    raise
                return {"status": "re_enqueued", "delivery_id": delivery_id}

            # 4. Re-check eligibility (consent/preference)
            # M10: Import from service (not local) to avoid import cycle
            from app.services.notification_delivery_service import check_delivery_eligibility
            skip_reason = await check_delivery_eligibility(session, delivery)

            # 4b. Check quota (D1) — external channels, fail fast
            quota_ok = True
            if not skip_reason and delivery.channel in ("zalo", "zalo_bot", "sms"):
                from app.services import notification_quota_service
                # v5 Step 13: zalo_bot quota is per-bot, not per-template
                # like ZNS, so it uses provider="zalo_bot" to keep the
                # quota row separate from ZNS.
                quota_provider = (
                    "zalo_zns" if delivery.channel == "zalo"
                    else "zalo_bot" if delivery.channel == "zalo_bot"
                    else "default"
                )
                quota_ok = await notification_quota_service.check_quota(
                    session, delivery.channel, provider=quota_provider
                )

            # 4c. Check circuit breaker (D2)
            from app.services import notification_circuit_breaker
            breaker_ok = True
            if not skip_reason and quota_ok:
                breaker_ok = await notification_circuit_breaker.check_channel_health(delivery.channel)

            # 4d. Giữ dòng tới khi gửi xong, rồi xét lại từ đầu.
            delivery = await _claim_for_sending(
                session, delivery_id, first_attempt, can_send=not skip_reason and quota_ok and breaker_ok
            )
            if delivery is None:
                task_log.info(f"Delivery {delivery_id} is settled or waits for its retry, skipping")
                return {"status": "skipped_idempotent", "delivery_id": delivery_id}
            now = datetime.now(timezone.utc)

            if skip_reason:
                if _is_permanent_error(skip_reason):
                    # Permanent: dead-letter
                    await notification_delivery_service.mark_dead_lettered(
                        session, [delivery_id], error_reason=skip_reason,
                    )
                else:
                    await notification_delivery_service.mark_delivery_ids_skipped(
                        session, [delivery_id], error_reason=skip_reason,
                    )
                await session.commit()
                task_log.info(f"Delivery {delivery_id} skipped: {skip_reason}")
                return {"status": "skipped", "reason": skip_reason, "delivery_id": delivery_id}

            if not quota_ok:
                max_retries = delivery.max_retries or 5
                next_count = (delivery.attempt_count or 0) + 1
                if next_count >= max_retries:
                    await notification_delivery_service.mark_dead_lettered(
                        session, [delivery_id],
                        error_reason=f"quota_exhausted_max_retries ({max_retries})",
                    )
                    await session.commit()
                    task_log.warning(
                        f"Delivery {delivery_id} dead-lettered — quota exhausted after {next_count} deferrals"
                    )
                    return {"status": "dead_lettered", "delivery_id": delivery_id}
                next_retry = _calculate_next_retry(delivery.attempt_count or 0)
                from app.services import notification_delivery_service as nds
                await nds.mark_for_retry(
                    session, delivery_id,
                    next_retry_at=next_retry,
                    error_reason="quota_exhausted",
                    increment_attempt=True,
                )
                await session.commit()
                task_log.warning(
                    f"Delivery {delivery_id} deferred — {delivery.channel} quota exhausted"
                )
                return {"status": "retry_scheduled", "delivery_id": delivery_id}

            if not breaker_ok:
                max_retries = delivery.max_retries or 5
                next_count = (delivery.attempt_count or 0) + 1
                if next_count >= max_retries:
                    await notification_delivery_service.mark_dead_lettered(
                        session, [delivery_id],
                        error_reason=f"circuit_breaker_open_max_retries ({max_retries})",
                    )
                    await session.commit()
                    task_log.warning(
                        f"Delivery {delivery_id} dead-lettered — breaker open after {next_count} deferrals"
                    )
                    return {"status": "dead_lettered", "delivery_id": delivery_id}
                next_retry = _calculate_next_retry(delivery.attempt_count or 0)
                from app.services import notification_delivery_service as nds2
                await nds2.mark_for_retry(
                    session, delivery_id,
                    next_retry_at=next_retry,
                    error_reason="circuit_breaker_open",
                    increment_attempt=True,
                )
                await session.commit()
                task_log.warning(
                    f"Delivery {delivery_id} deferred — {delivery.channel} breaker open"
                )
                return {"status": "retry_scheduled", "delivery_id": delivery_id}

            # 5. Get channel adapter
            channel = get_channel(delivery.channel)
            if channel is None:
                await notification_delivery_service.mark_dead_lettered(
                    session, [delivery_id],
                    error_reason="channel_not_implemented",
                )
                await session.commit()
                return {"status": "dead_lettered", "reason": "channel_not_implemented", "delivery_id": delivery_id}

            # Update attempt tracking
            delivery.attempt_count = (delivery.attempt_count or 0) + 1
            delivery.last_attempt_at = now
            # Lịch cũ xong việc ở đây; hỏng tạm thì bên dưới hẹn lại. Để sót lịch ở tin đã gửi được thì nhà cung cấp
            # báo hỏng về sau là lượt quét gửi nó thêm lần nữa.
            delivery.next_retry_at = None
            await session.flush()

            # 6. Execute (M4: try-finally for symmetric breaker recording)
            error_msg = None  # M3: explicit init instead of 'in dir()'
            try:
                result = await channel.execute_delivery(delivery, session)
            except NotImplementedError:
                await notification_delivery_service.mark_dead_lettered(
                    session, [delivery_id],
                    error_reason="execute_delivery_not_supported",
                )
                await session.commit()
                return {"status": "dead_lettered", "reason": "not_supported", "delivery_id": delivery_id}
            except Exception as e:
                # Unexpected exception — treat as transient
                if delivery.channel == "zalo":
                    # Z1 (lớp thứ hai cho kênh zalo): chữ ngoại lệ có thể mang chữ /
                    # token của Zalo ⇒ cột + log CHỈ loại + mã số, traceback chỉ còn
                    # khung (tệp:dòng:hàm), KHÔNG ``{e}`` / ``exc_info``.
                    error_msg = f"Unexpected error: {loai_loi_an_toan(e)}"  # cột error_reason
                    task_log.error(
                        "Delivery %s exception: %s frames=%s",
                        delivery_id, loai_loi_an_toan(e), _safe_frames(e),
                    )
                else:
                    error_msg = f"Unexpected error: {chu_loi_an_toan(e)}"  # cột error_reason
                    task_log.error(f"Delivery {delivery_id} exception: {e}", exc_info=True)
                result = None  # Will be handled in failure path below

            # 7. Process result
            if result and result.success:
                await notification_delivery_service.mark_delivery_ids_sent(
                    session, [delivery_id],
                )
                if result.provider_message_id:
                    delivery.provider_message_id = result.provider_message_id
                    await session.flush()

                # D1: Record send for quota tracking
                if delivery.channel in ("zalo", "zalo_bot", "sms"):
                    from app.services import notification_quota_service
                    quota_provider = (
                        "zalo_zns" if delivery.channel == "zalo"
                        else "zalo_bot" if delivery.channel == "zalo_bot"
                        else "default"
                    )
                    await notification_quota_service.record_send(
                        session, delivery.channel, provider=quota_provider
                    )

                # D2: Record success for circuit breaker
                try:
                    await notification_circuit_breaker.record_success(delivery.channel)
                except Exception as breaker_err:
                    task_log.warning(f"Breaker record_success failed: {breaker_err}")

                await session.commit()
                task_log.info(f"Delivery {delivery_id} sent via {delivery.channel}")
                return {"status": "sent", "delivery_id": delivery_id, "channel": delivery.channel}

            # --- Failure path ---
            # D2: Record failure for circuit breaker (M4: wrapped in try)
            try:
                await notification_circuit_breaker.record_failure(delivery.channel)
            except Exception as breaker_err:
                task_log.warning(f"Breaker record_failure failed: {breaker_err}")

            error_reason = ""
            if result:
                error_reason = result.error_message or "delivery_failed"
            else:
                error_reason = error_msg or "unknown_error"

            if _is_permanent_error(error_reason):
                # Permanent failure → dead-letter immediately
                await notification_delivery_service.mark_dead_lettered(
                    session, [delivery_id], error_reason=error_reason,
                )
                await session.commit()
                task_log.warning(f"Delivery {delivery_id} dead-lettered: {error_reason}")
                return {"status": "dead_lettered", "delivery_id": delivery_id}

            # Transient failure → retry with backoff or dead-letter if max exceeded
            max_retries = delivery.max_retries or 5
            if delivery.attempt_count >= max_retries:
                await notification_delivery_service.mark_dead_lettered(
                    session, [delivery_id],
                    error_reason=f"max_retries_exceeded ({max_retries}): {error_reason}",
                )
                await session.commit()
                task_log.warning(
                    f"Delivery {delivery_id} dead-lettered after {delivery.attempt_count} attempts"
                )
                return {"status": "dead_lettered", "delivery_id": delivery_id}

            # Schedule retry
            next_retry = _calculate_next_retry(delivery.attempt_count)
            await notification_delivery_service.mark_for_retry(
                session, delivery_id,
                next_retry_at=next_retry,
                error_reason=error_reason,
            )
            await session.commit()
            task_log.info(
                f"Delivery {delivery_id} failed, retry scheduled at {next_retry.isoformat()} "
                f"(attempt {delivery.attempt_count}/{max_retries})"
            )
            return {"status": "retry_scheduled", "delivery_id": delivery_id}

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["status", "delivery_id"],
    )
    return result


# =============================================================================
# Sweep task: pick up deliveries ready for retry
# =============================================================================

@celery_app.task(
    name="sweep_retry_deliveries",
    bind=True,
    max_retries=0,
)
def sweep_retry_deliveries(self):
    """
    Celery Beat task: find deliveries with next_retry_at <= now and enqueue them.

    Runs every 2 minutes. Uses distributed lock to prevent concurrent sweeps.
    """
    task_name = "sweep_retry_deliveries"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting retry sweep...")

    async def _run():
        from app.utils.redis_lock import acquire_redis_lock
        from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
        from app.services.notification_delivery_service import enqueue_deliveries

        async with task_db_session() as session:
            repo = NotificationDeliveryRepository(session)

            async with acquire_redis_lock("sweep_retry_deliveries", timeout=120) as acquired:
                if not acquired:
                    task_log.info("Sweep lock held by another worker, skipping")
                    return {"enqueued": 0, "skipped_lock": True}

                ready = await repo.find_ready_for_retry(limit=100)

                enqueued_ids = []
                for delivery in ready:
                    execute_notification_delivery.apply_async(args=[delivery.id])
                    enqueued_ids.append(delivery.id)

                # Mitigate duplicate re-enqueue: clear next_retry_at so the
                # next sweep won't re-discover these rows while they're in
                # the Celery queue. Not atomic with broker enqueue, but
                # sufficient for the 2-minute sweep interval.
                #
                # Chỉ xoá đúng lịch vừa xếp hàng: worker nhận tin ngay thì có thể đã hẹn giờ thử lại mới, hoặc bỏ qua vì
                # thấy còn sớm. Xoá lịch ấy là không còn ai gửi tin này. Xoá cả lô bằng một câu, sau khi xếp xong: đứt
                # giữa chừng thì tin nào cũng còn lịch.
                if enqueued_ids:
                    from sqlalchemy import tuple_, update as sa_update
                    from app.models.notification_delivery import NotificationDelivery
                    await session.execute(
                        sa_update(NotificationDelivery)
                        .where(
                            tuple_(NotificationDelivery.id, NotificationDelivery.next_retry_at)
                            .in_([(delivery.id, delivery.next_retry_at) for delivery in ready])
                        )
                        .values(next_retry_at=None)
                        .execution_options(synchronize_session=False)
                    )
                    await session.commit()

            # Tin chưa vào được hàng đợi thì xếp SAU, khi đã nhả khoá của lượt quét: hàng đợi treo ở đây bao lâu thì tin
            # tới giờ thử lại cũng vào hết rồi, và lượt quét kế tiếp vẫn chạy được. Đừng gộp chúng vào lô ở trên: lượt quét
            # sẽ phải đợi worker gửi xong một tin như thế, tay vẫn giữ dòng của các tin khác, và người bấm "Gửi lại" tin
            # khác ấy phải đợi theo tới khi yêu cầu hết hạn.
            unqueued = await repo.take_unqueued(limit=100, skip_ids=enqueued_ids)
            await session.commit()
            enqueued = len(enqueued_ids) + await enqueue_deliveries([(delivery_id, 0) for delivery_id in unqueued])

            if enqueued:
                task_log.info(f"Sweep enqueued {enqueued} deliveries for retry")
            return {"enqueued": enqueued}

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["enqueued"],
    )
    return result


# =============================================================================
# Reconciliation: stale delivery cleanup
# =============================================================================

@celery_app.task(
    name="reconcile_stale_deliveries",
    bind=True,
    max_retries=0,
)
def reconcile_stale_deliveries(self):
    """
    Celery Beat task: find and resolve stale deliveries.

    1. Queued stale (external channels, >30min): re-enqueue or dead-letter
    2. Sent stale (external channels, >60min, no webhook): mark as delivered (assume success)

    Runs every 15 minutes with distributed lock.
    """
    task_name = "reconcile_stale_deliveries"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting delivery reconciliation...")

    async def _run():
        from app.utils.redis_lock import acquire_redis_lock
        from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
        from app.services import notification_delivery_service

        async with acquire_redis_lock("reconcile_stale_deliveries", timeout=300) as acquired:
            if not acquired:
                return {"queued_resolved": 0, "sent_resolved": 0, "skipped_lock": True}

            async with task_db_session() as session:
                repo = NotificationDeliveryRepository(session)
                queued_resolved = 0
                sent_resolved = 0

                # 1. Queued stale: external channels stuck >30min
                stale_queued = await repo.find_stale_deliveries(
                    status="queued",
                    channels=["email", "zalo", "zalo_bot", "sms"],
                    max_age_minutes=30,
                    limit=50,
                )
                for delivery in stale_queued:
                    max_retries = delivery.max_retries or 5
                    if (delivery.attempt_count or 0) >= max_retries:
                        await notification_delivery_service.mark_dead_lettered(
                            session, [delivery.id],
                            error_reason="reconcile: queued_stale_max_retries",
                        )
                    else:
                        execute_notification_delivery.apply_async(args=[delivery.id], headers={FIRST_ATTEMPT: True})
                    queued_resolved += 1

                # 2. Sent stale: external channels sent >60min without webhook confirm
                #    Age by sent_at (not created_at) — delivery may have been
                #    created long before it was actually sent.
                #    v5 Step 13: zalo_bot does not webhook delivery confirmation
                #    (only command/text events), so its sent rows must also be
                #    aged-up here to avoid the "stuck sent forever" state.
                stale_sent = await repo.find_stale_deliveries(
                    status="sent",
                    channels=["zalo", "zalo_bot", "sms"],
                    max_age_minutes=60,
                    limit=50,
                    age_column="sent_at",
                )
                for delivery in stale_sent:
                    # Assume delivered if no negative callback after 60min
                    await notification_delivery_service.mark_delivery_ids_delivered(
                        session, [delivery.id],
                    )
                    sent_resolved += 1

                if queued_resolved or sent_resolved:
                    await session.commit()

                task_log.info(
                    f"Reconciliation done: {queued_resolved} queued, {sent_resolved} sent resolved"
                )
                return {"queued_resolved": queued_resolved, "sent_resolved": sent_resolved}

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["queued_resolved", "sent_resolved"],
    )
    return result


# =============================================================================
# Eligibility check (shared by execute task)
# =============================================================================

# _check_delivery_eligibility moved to notification_delivery_service.py (M10 fix)


# =============================================================================
# D1: Quota sync task
# =============================================================================

@celery_app.task(
    name="sync_notification_quotas",
    bind=True,
    max_retries=0,
)
def sync_notification_quotas(self):
    """
    Celery Beat task: ensure the current-period quota row exists for each
    configured channel — daily for ZNS ('zalo'), MONTHLY for 'zalo_bot'.

    Runs every 6 hours.
    """
    task_name = "sync_notification_quotas"
    task_log = logging.getLogger(task_name)
    task_log.info("Starting quota sync...")

    async def _run():
        from datetime import date as date_type
        from app.utils.redis_lock import acquire_redis_lock
        from app.repositories.notification_quota_repository import NotificationQuotaRepository
        from app.config import settings

        async with acquire_redis_lock("sync_notification_quotas", timeout=60) as acquired:
            if not acquired:
                return {"synced": 0, "skipped_lock": True}

            async with task_db_session() as session:
                repo = NotificationQuotaRepository(session)
                today = date_type.today()
                synced = 0

                # Ensure Zalo quota row exists for today
                zalo_quota = await repo.get_current_quota(
                    "zalo", "zalo_zns", "daily", today,
                )
                if zalo_quota is None and settings.ZALO_ENABLED:
                    await repo.upsert_quota(
                        channel="zalo",
                        provider="zalo_zns",
                        period="daily",
                        period_start=today,
                        quota_limit=settings.ZALO_DAILY_QUOTA_LIMIT,
                    )
                    synced += 1
                    await session.commit()

                # zalo_bot uses a MONTHLY quota — derive (period, period_start,
                # limit) from the shared resolver so this stays in lockstep with
                # check_quota/record_send (single source of truth). Skipped while
                # gated off to avoid empty rows for an unused channel.
                from app.services.notification_quota_service import (
                    get_channel_quota_config,
                )
                zb_cfg = get_channel_quota_config("zalo_bot")
                if zb_cfg is not None and settings.ZALO_BOT_ENABLED:
                    zb_period, zb_start, zb_limit = zb_cfg
                    zalo_bot_quota = await repo.get_current_quota(
                        "zalo_bot", "zalo_bot", zb_period, zb_start,
                    )
                    if zalo_bot_quota is None:
                        await repo.upsert_quota(
                            channel="zalo_bot",
                            provider="zalo_bot",
                            period=zb_period,
                            period_start=zb_start,
                            quota_limit=zb_limit,
                        )
                        synced += 1
                        await session.commit()

                task_log.info(f"Quota sync done: {synced} rows created")
                return {"synced": synced}

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["synced"],
    )
    return result


# =============================================================================
# D3: Alert check task
# =============================================================================

@celery_app.task(
    name="check_notification_alerts",
    bind=True,
    max_retries=0,
)
def check_notification_alerts(self):
    """
    Celery Beat task: run all notification alert checks.

    Runs every 5 minutes. Dispatches NOTIFICATION_HEALTH_ALERT (admin-only)
    for warning/error alerts; info-severity alerts are logged but not
    dispatched. Redis dedup prevents alert storms (same alert type + channel
    within 1h); channel alerts are also held for 24h by the delivery rows.
    """
    task_name = "check_notification_alerts"
    task_log = logging.getLogger(task_name)
    task_log.info("Running notification alert checks...")

    async def _run():
        from app.services.notification_alert_service import (
            build_alert_dedupe_key,
            run_all_checks,
        )

        async with task_db_session() as session:
            alerts = await run_all_checks(session)

            if not alerts:
                return {"fired": 0}

            from app.services.notification_dispatcher import safe_dispatch
            from app.core.events import SystemEvents

            # Notification health alerts target operators — scope to admin
            # room only (the others are end-user roles that don't action
            # pipeline health metrics). Dispatched via NOTIFICATION_HEALTH_ALERT
            # (admin-only, browser+email — never zalo_bot), NOT SYSTEM_ALERT,
            # so the health check never fans out to the all_users broadcast
            # audience (which flooded staff inboxes + self-fed the failure-rate
            # loop via zalo_bot dead-letters).
            _alert_rooms = ["role_admin"]
            dispatched_types: list[str] = []
            skipped_info = 0
            for alert in alerts:
                severity = alert.get("severity", "warning")
                alert_type = alert.get("alert_type", "")
                # F-info: info-severity alerts (e.g. webhook_lag) are
                # observational only — log and skip, do NOT email operators.
                # Done in the task loop (not run_all_checks) so the D3
                # dedup/aggregation tests stay green.
                if severity == "info":
                    skipped_info += 1
                    task_log.info(
                        f"Skipping info-severity alert (no dispatch): {alert_type}"
                    )
                    continue
                try:
                    notif_ids = await safe_dispatch(
                        db=session,
                        event=SystemEvents.NOTIFICATION_HEALTH_ALERT,
                        payload={
                            "severity": severity,
                            "message": alert["message"],
                            "alert_type": alert_type,
                        },
                        rooms=_alert_rooms,
                        dedupe_key=build_alert_dedupe_key(
                            alert_type,
                            alert.get("channel"),
                            datetime.now(timezone.utc),
                        ),
                        # Mức error chỉ bảo đảm có chuông trong phần mềm. Thư
                        # còn bị xét lại tuỳ chọn và giờ yên lặng ngay trước khi
                        # gửi nên có thể không tới. Mức warning theo tuỳ chọn
                        # của người vận hành ngay từ đầu.
                        skip_preference_check=(severity == "error"),
                    )
                except Exception as e:
                    task_log.error(f"Failed to dispatch alert: {e}")
                    continue
                # Count ONLY real deliveries. safe_dispatch returns [] when no
                # enabled rule exists (e.g. notification_health_alert not yet
                # synced into the DB), no recipient resolves, or a failure was
                # swallowed — counting those as "fired" would mask exactly the
                # fail-silent case the rollout gate watches for.
                if notif_ids:
                    dispatched_types.append(alert_type)
                else:
                    task_log.warning(
                        "Alert dispatch produced 0 notifications — rule synced? "
                        f"recipients resolved? alert_type={alert_type}"
                    )

            await session.commit()
            # Count what was ACTUALLY dispatched, not len(alerts) — info
            # alerts are skipped above and must not inflate the metric.
            task_log.info(
                f"Notification alerts dispatched: {len(dispatched_types)} "
                f"(info skipped: {skipped_info})"
            )
            return {
                "fired": len(dispatched_types),
                "skipped_info": skipped_info,
                "types": dispatched_types,
            }

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["fired"],
    )
    return result
