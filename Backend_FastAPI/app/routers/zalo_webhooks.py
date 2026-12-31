# app/routers/zalo_webhooks.py
"""
Phase C1: Zalo webhook receiver.

Receives delivery status callbacks and other events from Zalo.
No auth required — requests are verified via HMAC-SHA256 signature.

Endpoint:
  POST /api/webhooks/zalo
"""
import re
import structlog
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from fastapi import Depends

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/webhooks", tags=["Webhooks"])


# ---------------------------------------------------------------------------
# Z1 / Codex lượt 2 (K2a, K4): giá trị lấy THẲNG từ JSON của webhook (được ghi
# log TRƯỚC khi kiểm chữ ký) KHÔNG vào log nguyên dạng. Mọi dòng log trong tệp
# này có ``event_name=`` đi qua ``_safe_event_label``; có ``msg_id=`` /
# ``tracking_id=`` / ``uid=`` / ``user_id=`` đi qua ``_safe_log_id``. Chỉ đổi LOG —
# giá trị dùng để rẽ nhánh / tra CSDL giữ nguyên.
# ---------------------------------------------------------------------------

#: Tên sự kiện mà router này RẼ NHÁNH (mọi phép so ``event_name`` bên dưới).
#: Ca tĩnh trong ``tests/integration/test_zalo_z1_khong_lo_bi_mat.py`` khoá tập này
#: bằng tập hằng đọc từ các phép so (CLAUDE.md §7 — hai bản chép phải bằng nhau).
_HANDLED_EVENT_NAMES = frozenset({
    "oa_send_text",
    "oa_send_template",
    "user_received_message",
    "user_follow_oa",
    "user_unfollow_oa",
    "user_feedback",
})
#: Tên sự kiện Zalo "BIẾT nhưng KHÔNG xử lý": router KHÔNG rẽ nhánh theo các tên này (không phép
#: so nào dùng tập này) — chỉ để log nhận ghi đúng tên thay vì ``unknown``. Nguồn: tài liệu webhook
#: chính thức của Zalo (developers.zalo.me/docs — Official Account Webhook + ZBS Template Message
#: Webhook), đọc 06-12-2026; bản kê: ``TEN-SU-KIEN-ZALO-TAI-LIEU-2026-12-06.md`` mục A + B, trừ tên
#: đã thuộc :data:`_HANDLED_EVENT_NAMES`. Viết cứng từng chuỗi, so khớp NGUYÊN chuỗi (không mẫu /
#: tiền tố / chuẩn hoá) ⇒ log chỉ nhận hằng trong mã, người gửi không tự chọn được chữ vào log.
#: ``follow`` / ``unfollow`` là tên THẬT theo tài liệu hiện hành (nhánh ``user_follow_oa`` /
#: ``user_unfollow_oa`` bên dưới là tên cũ — đổi nhánh là NỢ riêng, ngoài Z1).
#: Hai tập KHÔNG được giao nhau (ca test khoá).
_KNOWN_UNHANDLED_EVENT_NAMES = frozenset({
    # OA — tin nhắn người dùng gửi
    "user_send_text",
    "user_send_image",
    "user_send_link",
    "user_send_audio",
    "user_send_video",
    "user_send_sticker",
    "user_send_location",
    "user_send_business_card",
    "user_send_file",
    # OA — bấm "Nhắn tin", thả cảm xúc
    "user_click_chatnow",
    "user_reacted_message",
    "oa_reacted_message",
    # OA — OA gửi (``oa_send_text`` đã thuộc tập xử lý)
    "oa_send_image",
    "oa_send_gif",
    "oa_send_list",
    "oa_send_file",
    "oa_send_sticker",
    # OA — OA gửi người dùng ẩn danh
    "oa_send_anonymous_text",
    "oa_send_anonymous_image",
    "oa_send_anonymous_file",
    "oa_send_anonymous_sticker",
    # OA — người dùng ẩn danh gửi
    "anonymous_send_text",
    "anonymous_send_image",
    "anonymous_send_file",
    "anonymous_send_sticker",
    # OA — đã xem (``user_received_message`` đã thuộc tập xử lý)
    "user_seen_message",
    # Nhóm chat GMF
    "create_group",
    "user_join_group",
    "user_request_join_group",
    "accept_request_join_group",
    "reject_request_join_group",
    "add_group_admin",
    "remove_group_admin",
    "update_group_info",
    "user_out_group",
    "delete_group",
    # Nhóm chat GMF — OA gửi tin trong nhóm
    "oa_send_group_text",
    "oa_send_group_image",
    "oa_send_group_link",
    "oa_send_group_audio",
    "oa_send_group_location",
    "oa_send_group_video",
    "oa_send_group_business_card",
    "oa_send_group_sticker",
    "oa_send_group_gif",
    "oa_send_group_file",
    # Nhóm chat GMF — người dùng gửi tin trong nhóm
    "user_send_group_text",
    "user_send_group_image",
    "user_send_group_link",
    "user_send_group_audio",
    "user_send_group_video",
    "user_send_group_business_card",
    "user_send_group_sticker",
    "user_send_group_gif",
    "user_send_group_file",
    # Gọi thoại
    "oa_send_consent",
    "user_reply_consent",
    "user_call_oa",
    "oa_call_user",
    # Extension
    "extension_purchased",
    # Quản lý
    "user_submit_info",
    "follow",
    "unfollow",
    "add_user_to_tag",
    "remove_user_from_tag",
    "remove_tag",
    "widget_interaction_accepted",
    "widget_failed_to_sync_user_external_id",
    "user_withdraw",
    "update_user_info",
    # ZBS Template Message (``user_feedback`` / ``user_received_message`` đã thuộc tập xử lý)
    "change_template_status",
    "change_template_quality",
    "user_click_response_button",
    "change_oa_daily_quota",
    "event_journey_time_out",
    "event_journey_acknowledged",
})
#: Nhãn cố định cho mọi ``event_name`` ngoài HAI tập trên (chuỗi lạ, không phải ``str``, quá dài…).
UNKNOWN_EVENT_LABEL = "unknown"
#: Định danh CÓ mặt nhưng sai khuôn: ghi "có", KHÔNG ghi giá trị.
INVALID_ID_LABEL = "<invalid>"

#: ``msg_id`` của Zalo: chuỗi chữ-số (Zalo trả chuỗi hex; dữ liệu thử dùng ``_`` / ``-``),
#: dài tối đa bằng cột lưu nó ``notification_delivery.provider_message_id`` = ``String(128)``.
_MSG_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: ``tracking_id`` do CHÍNH hệ thống phát: ``delivery_<id>`` (``zalo_channel.py``:
#: ``f"delivery_{delivery.id}"``) và ``survey_<16 hex>`` (``admission_tasks.py``:
#: ``f"survey_{uuid.uuid4().hex[:16]}"``).
_TRACKING_ID_RE = re.compile(r"delivery_[1-9][0-9]{0,18}|survey_[0-9a-f]{16}")
#: UID Zalo (follower / sender / recipient / ``user_id``): chuỗi chữ số. Dạng hợp lệ VẪN
#: được ghi — NỢ dữ liệu cá nhân riêng, ngoài Z1.
_ZALO_UID_RE = re.compile(r"[0-9]{1,32}")


def _safe_event_label(value: Any) -> str:
    """``event_name`` cho LOG: tên thuộc :data:`_HANDLED_EVENT_NAMES` hoặc
    :data:`_KNOWN_UNHANDLED_EVENT_NAMES` (khớp NGUYÊN chuỗi, đúng kiểu ``str``) giữ nguyên, còn lại
    :data:`UNKNOWN_EVENT_LABEL`. KHÔNG dùng để rẽ nhánh."""
    if type(value) is str and (value in _HANDLED_EVENT_NAMES or value in _KNOWN_UNHANDLED_EVENT_NAMES):
        return value
    return UNKNOWN_EVENT_LABEL


def _safe_log_id(value: Any, pattern: "re.Pattern[str]") -> Optional[str]:
    """Định danh cho LOG: ``None`` ⇒ ``None`` (không có); ``str`` khớp TRỌN ``pattern`` ⇒ giữ
    nguyên; còn lại (chuỗi tự do, đối tượng lồng, số, ``bool``…) ⇒ :data:`INVALID_ID_LABEL`.
    KHÔNG dùng cho giá trị tra / ghi CSDL."""
    if value is None:
        return None
    if type(value) is str and pattern.fullmatch(value):
        return value
    return INVALID_ID_LABEL


@router.post("/zalo")
async def zalo_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Receive webhook events from Zalo.

    Verifies HMAC-SHA256 signature before processing.
    Returns 200 immediately to avoid Zalo retry storms.
    """
    from app.gateways.zalo import zalo_gateway
    from app.models.notification_delivery import NotificationDelivery

    # Parse body leniently.
    #
    # Zalo's generic OA webhook spec
    # (https://developers.zalo.me/docs/official-account/webhook/tong-quan)
    # does NOT define mandatory HMAC signature verification — it only
    # requires the endpoint to return HTTP 200 within 2 seconds. Signature
    # verification is therefore best-effort; we log but do not reject.
    try:
        body = await request.body()
        data = await request.json() if body else {}
    except Exception:
        log.warning("Zalo webhook invalid JSON body")
        # Still return 200 — Zalo will retry on non-2xx which amplifies failure.
        return {"status": "ok", "mode": "invalid_json"}

    event_name = data.get("event_name", "") if isinstance(data, dict) else ""
    signature = request.headers.get("X-ZEvent-Signature", "")
    # ZBS Template Message delivery callbacks carry ``X-ZEvent-Server: ZNS``;
    # chat events do not. Used below to disambiguate ``user_received_message``
    # (chat read receipt vs ZBS template delivery confirmation).
    zevent_server = request.headers.get("X-ZEvent-Server", "")

    if not event_name:
        log.info("Zalo webhook probe / heartbeat received", has_signature=bool(signature))
        return {"status": "ok", "mode": "probe"}

    # Record signature verification result for observability without blocking
    # the event. If the standard shifts back to strict signing, flip the
    # `if not sig_ok: return 401` gate in one place.
    sig_ok = False
    if signature:
        try:
            sig_ok = zalo_gateway.verify_webhook_signature(body, signature)
        except Exception as e:  # pragma: no cover — defensive
            # Z1 / Codex lượt 1 K4: chỉ tên lớp lỗi — ``str(e)`` có thể mang thân / chữ ký.
            log.warning("verify_webhook_signature raised", error_type=type(e).__name__)

    # Extract UID from common event shapes. Different event_name families put
    # the user identifier in different payload paths — capture the first hit.
    uid = None
    if isinstance(data, dict):
        uid = (
            (data.get("follower") or {}).get("id")              # follow / unfollow
            or (data.get("sender") or {}).get("id")             # user_send_text / image / etc
            or (data.get("recipient") or {}).get("id")          # oa_send_text / template callbacks
            or (data.get("user_id"))                            # fallback
        )
    # user_feedback carries applicant free-text (``message.note`` +
    # ``feedbacks``) — don't dump it into application logs. The DB row
    # is the audit record; the log just needs to say it happened.
    # Z1 / Codex lượt 1 K4: các họ sự kiện KHÁC cũng KHÔNG ghi ``raw_data`` nữa —
    # ``status`` / ``error`` của callback là chữ nhà cung cấp, được ghi TRƯỚC khi
    # kiểm chữ ký. Chỉ ghi trường đã chuẩn hoá: mã số (``normalize_zalo_code``) +
    # id sự kiện. Codex lượt 2 K4: id / ``uid`` qua ``_safe_log_id`` (dạng hợp lệ giữ
    # nguyên — UID vẫn là NỢ riêng dữ liệu cá nhân; dạng lạ ⇒ chỉ ghi "có").
    if event_name == "user_feedback":
        _message = data.get("message", {}) if isinstance(data, dict) else {}
        log.info(
            "Zalo webhook received",
            event_name=_safe_event_label(event_name),
            signature_present=bool(signature),
            signature_valid=sig_ok,
            uid=_safe_log_id(uid, _ZALO_UID_RE),
            tracking_id=_safe_log_id(_message.get("tracking_id"), _TRACKING_ID_RE),
            msg_id=_safe_log_id(_message.get("msg_id"), _MSG_ID_RE),
            # Z1 (cùng khuôn K4): ``rate`` ghi TRƯỚC khi kiểm chữ ký ⇒ chỉ số nguyên, còn lại None.
            rate=_rate if isinstance(_rate := _message.get("rate"), int) and not isinstance(_rate, bool) else None,
        )
    else:
        from app.gateways.zalo import normalize_zalo_code

        _msg = data.get("message") if isinstance(data, dict) else None
        log.info(
            "Zalo webhook received",
            event_name=_safe_event_label(event_name),
            signature_present=bool(signature),
            signature_valid=sig_ok,
            uid=_safe_log_id(uid, _ZALO_UID_RE),
            error_code=normalize_zalo_code(data.get("error", 0)) if isinstance(data, dict) else None,
            msg_id=_safe_log_id(
                (data.get("msg_id") if isinstance(data, dict) else None)
                or (_msg.get("msg_id") if isinstance(_msg, dict) else None),
                _MSG_ID_RE,
            ),
            tracking_id=_safe_log_id(
                data.get("tracking_id") if isinstance(data, dict) else None, _TRACKING_ID_RE
            ),
        )

    # 4. Handle delivery status events
    #
    # ZBS Template Message delivery confirmation arrives as
    # ``user_received_message`` with header ``X-ZEvent-Server: ZNS``
    # (per ZBS docs `webhook-gui-tin-qua-sdt/su-kien-nguoi-dung-nhan-tin-qua-sdt`).
    # The same event_name without the header is a chat read-receipt, which
    # we ignore. ``oa_send_text`` / ``oa_send_template`` are the chat-side
    # delivery hints retained for backward compatibility.
    is_zbs_delivery = (
        event_name == "user_received_message"
        and zevent_server == "ZNS"
    )
    if event_name in ("oa_send_text", "oa_send_template") or is_zbs_delivery:
        # PR1 Commit 4 (A08 Integrity / A10 fail-closed):
        # _handle_delivery_status mutates NotificationDelivery (status /
        # sent_at / error_reason) and commits — a durable write reachable from
        # this UNAUTHENTICATED public endpoint. Gate it on a valid signature
        # exactly like the user_feedback branch below; without this, anyone
        # could forge callbacks to flip any row's delivery status (lookup is
        # by msg_id or delivery_{id}). Every Zalo OA webhook event carries
        # X-ZEvent-Signature (sha256(appId+data+timeStamp+OAsecretKey)),
        # verified across chat + ZBS docs, so legit callbacks pass; only
        # forged/unsigned ones are dropped. Still 200-ack (no retry storm).
        if not sig_ok:
            log.warning(
                "Zalo delivery-status callback rejected: signature missing or "
                "invalid — 200-acked, NotificationDelivery NOT mutated",
                event_name=_safe_event_label(event_name),
                signature_present=bool(signature),
            )
        else:
            await _handle_delivery_status(db, data)

    # 5. Handle follow/unfollow events (future: update consent)
    elif event_name == "user_follow_oa":
        log.info(
            "Zalo user followed OA",
            user_id=_safe_log_id(data.get("follower", {}).get("id"), _ZALO_UID_RE),
        )

    elif event_name == "user_unfollow_oa":
        log.info(
            "Zalo user unfollowed OA",
            user_id=_safe_log_id(data.get("follower", {}).get("id"), _ZALO_UID_RE),
        )

    # 6. Handle rating-template feedback (Phase E — ZNS 426903 survey).
    #
    # Persistence is gated on a valid signature. Unlike the other
    # event_name branches (read-only log / status updates on rows we
    # already own), this branch is the only durable write path reachable
    # from an unauthenticated public endpoint: without the gate, anyone
    # could POST synthetic feedback and either plant rows with
    # profile_id=NULL or spray random tracking_ids to bloat the table.
    #
    # Still return 200 on sig-missing/invalid to avoid Zalo retry
    # storms — we just skip the write. Malformed payloads that pass
    # signature still 200-ack for the same reason.
    elif event_name == "user_feedback":
        if not sig_ok:
            log.warning(
                "Zalo user_feedback rejected: signature missing or invalid — 200-acked, not persisted",
                signature_present=bool(signature),
            )
        else:
            from app.services import admission_survey_service
            from app.utils.exceptions import ValidationError

            try:
                await admission_survey_service.record_feedback(
                    db, raw_payload=data
                )
                await db.commit()
            except ValidationError as e:
                # Z1 (cùng khuôn K4, quét cả tệp): chữ ``ValidationError`` nhúng giá trị
                # payload (``rate`` …) ⇒ chỉ tên lớp lỗi.
                log.warning(
                    "Zalo user_feedback malformed — 200-acked, not persisted",
                    error_type=type(e).__name__,
                )
            except Exception as e:
                # Z1 / Codex lượt 2 K2b: chỉ tên lớp lỗi — KHÔNG ``log.exception`` / ``exc_info``:
                # thông điệp + traceback ngoại lệ có thể nhúng giá trị payload.
                log.error(
                    "Zalo user_feedback handler failed unexpectedly",
                    error_type=type(e).__name__,
                )
                # Best-effort: swallow so Zalo doesn't retry on our own bug.

    # Always return 200 to acknowledge receipt
    return {"status": "ok"}


async def _handle_delivery_status(db: AsyncSession, data: dict):
    """
    Update delivery status based on Zalo callback.

    Lookup strategy:
    1. If msg_id present → query by provider_message_id
    2. If step 1 misses AND tracking_id is valid → fallback query by delivery ID
    3. If tracking_id only (no msg_id) → query by delivery ID directly
    """
    from app.models.notification_delivery import NotificationDelivery

    msg_id = data.get("msg_id") or data.get("message", {}).get("msg_id")
    tracking_id = data.get("tracking_id")
    status = data.get("status")
    error_code = data.get("error", 0)

    if not msg_id and not tracking_id:
        log.warning("Zalo delivery status callback without msg_id or tracking_id")
        return

    delivery = None

    # Cả hai lượt tìm đều giữ luôn dòng tin tới lúc lưu. Người bấm "Gửi lại", lượt quét và worker cũng đổi trạng thái và
    # lịch của nó: xét theo bản đọc từ trước là không thấy lịch họ vừa đặt nên để sót lại. Không giữ thì câu ghi ở dưới
    # cũng phải đợi họ, trừ khi lời báo không đổi gì so với bản đã đọc.
    # Step 1: try msg_id lookup
    if msg_id:
        result = await db.execute(
            select(NotificationDelivery)
            .where(NotificationDelivery.provider_message_id == msg_id)
            .with_for_update()
        )
        delivery = result.scalar_one_or_none()

    # Step 2: fallback to tracking_id if msg_id missed or absent
    if delivery is None and tracking_id and tracking_id.startswith("delivery_"):
        try:
            parsed_id = int(tracking_id.replace("delivery_", ""))
            result = await db.execute(
                select(NotificationDelivery)
                .where(NotificationDelivery.id == parsed_id)
                .with_for_update()
            )
            delivery = result.scalar_one_or_none()
            if delivery and msg_id:
                log.info(
                    "Webhook fallback: msg_id lookup missed, found via tracking_id",
                    msg_id=_safe_log_id(msg_id, _MSG_ID_RE),
                    tracking_id=_safe_log_id(tracking_id, _TRACKING_ID_RE),
                    delivery_id=delivery.id,
                )
        except ValueError:
            log.warning("Invalid tracking_id format", tracking_id=_safe_log_id(tracking_id, _TRACKING_ID_RE))

    if not delivery:
        log.warning(
            "Delivery not found for Zalo callback",
            msg_id=_safe_log_id(msg_id, _MSG_ID_RE),
            tracking_id=_safe_log_id(tracking_id, _TRACKING_ID_RE),
        )
        return

    # Update delivery status
    # C2-7: distinguish sent (API accepted) vs delivered (recipient received)
    if error_code == 0:
        if delivery.status == "sent":
            delivery.status = "delivered"
        else:
            if delivery.status == "queued":
                # Lịch của tin đang chờ gửi (vừa có người bấm "Gửi lại", hay hàng đợi từ chối) chỉ để lượt quét nhìn thấy
                # nó. Lần trước đã tới mà lịch ấy còn thì một lần gọi khác của tin báo hỏng về sau là lượt quét gửi thêm.
                delivery.next_retry_at = None
            delivery.status = "sent"
            delivery.sent_at = datetime.now(timezone.utc)
        # Persist msg_id (covers both direct hit and fallback paths)
        if msg_id:
            delivery.provider_message_id = msg_id
    else:
        # Z1 (nhánh anh em của cổng, Codex lượt 2 K2-ii): chữ ``status`` / mã thô của Zalo
        # KHÔNG vào cột — chỉ mã số chuẩn hoá + nhãn cố định (luật lối ra ở ``app/gateways/zalo.py``).
        from app.gateways.zalo import ZALO_LABEL_PROVIDER_ERROR, normalize_zalo_code

        if delivery.status == "queued":
            # Họ báo về một lần gọi trước (trước lần bấm "Gửi lại", hay của worker bị tắt lúc chưa kịp lưu), tin vẫn đang
            # chờ gửi. Đổi sang "hỏng" là hàng đợi mà từ chối nó thì không ai xếp lại nữa: việc ấy chỉ xét tin chờ gửi.
            # Để luôn lịch, vì bị từ chối đúng lúc dòng của nó đang bị giữ ở đây thì ``schedule_unqueued`` cũng bỏ qua nó.
            # Việc của nó đã ở trong hàng đợi thì lần xếp thêm của lượt quét là thừa, worker bỏ qua (``FIRST_ATTEMPT``).
            delivery.next_retry_at = datetime.now(timezone.utc)
        else:
            delivery.status = "failed"
        delivery.error_reason = (
            f"Zalo callback error {normalize_zalo_code(error_code)}: {ZALO_LABEL_PROVIDER_ERROR}"
        )

    await db.commit()

    log.info(
        "Delivery status updated via Zalo webhook",
        delivery_id=delivery.id,
        new_status=delivery.status,
        msg_id=_safe_log_id(msg_id, _MSG_ID_RE),
    )
