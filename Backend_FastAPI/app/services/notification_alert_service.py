# app/services/notification_alert_service.py
"""
Phase D3: Automated alerting for notification delivery health.

5 check functions, Redis dedup to prevent alert storms. The fired alerts are
dispatched by the ``check_notification_alerts`` Celery task via the admin-only
``NOTIFICATION_HEALTH_ALERT`` event (browser + email, all_admins) — info-
severity alerts are logged but not dispatched.
"""
import structlog
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app import database
from app.config import settings
from app.core.events import SystemEvents
from app.core.log_redaction import loai_loi_an_toan
from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
from app.services.notification_circuit_breaker import get_all_breaker_states
from app.services.notification_failure_reason import UNKNOWN_REASON, classify_failure_reason

log = structlog.get_logger(__name__)

# Redis dedup key pattern
_ALERT_DEDUP_KEY = "notif:alert:dedup:{alert_type}"
_ALERT_DEDUP_TTL = 3600  # 1 hour

# Operational events the health checks must NOT measure — the health task
# itself dispatches NOTIFICATION_HEALTH_ALERT, so counting its own deliveries
# in the failure-rate / backlog windows would let a single fan-out re-trigger
# the failure_rate_high alert next cycle (self-feeding loop). We exclude ONLY
# the self-referential event — NOT system_alert, which (after Approach Y) is a
# real admin broadcast whose delivery failures we still want to surface.
_OPERATIONAL_ALERT_EVENTS = [SystemEvents.NOTIFICATION_HEALTH_ALERT.value]

_MAX_ALERT_CHANNELS = 3

# Kênh gửi ra ngoài được xét RIÊNG từng kênh: tính gộp thì tin tốt trên màn hình
# che mất một kênh đang chết hẳn.
_WATCHED_CHANNELS = ("email", "zalo", "zalo_bot")
_ALERT_CHANNEL_UNPAID = "channel_unpaid"
_ALERT_CHANNEL_SILENT = "channel_silent"
_CHANNEL_WINDOW = timedelta(hours=24)
# Cùng một kênh, cùng một loại: nhắc lại sớm hơn chỉ làm quản trị bỏ qua.
_CHANNEL_ALERT_REPEAT = timedelta(hours=24)
# Lượt quét gửi lại xoá hẹn thử trước khi tác vụ gửi chạy: phải đợi tin đứng yên
# rồi mới coi là hỏng hẳn, kẻo báo nhầm và chiếm luôn suất của cảnh báo thật.
_SETTLE_AFTER = timedelta(minutes=30)
_SILENT_MIN_FAILURES = 3
_ZALO_LABEL_PREFIXES = ("Zalo error", "Zalo callback error")


def _zalo_labels(codes) -> frozenset:
    """Cả hai dạng nhãn: Zalo từ chối ngay, hoặc nhận rồi mới báo hỏng."""
    return frozenset(f"{prefix} {code}" for prefix in _ZALO_LABEL_PREFIXES for code in codes)


# Zalo không trừ được tiền: hỏng mọi tin cho tới khi người nạp tiền, nên báo
# ngay từ tin đầu.
_ZALO_UNPAID_CODES = (-137, -115)
# Lỗi do phía người nhận (số sai, không dùng Zalo, từ chối nhận, chưa đồng ý,
# thiếu địa chỉ): không nói lên kênh hỏng nên không đếm.
_RECIPIENT_SIDE_REASONS = _zalo_labels((-108, -110, -118, -139, -140, -141, -230)) | {
    "consent_not_granted",
    "consent_revoked",
    "no_zalo_bot_link",
    "preference_disabled",
    "no_phone",
    "no_email",
    "user_not_found",
}
# Tên kênh cũng đi qua danh sách cho phép trước khi vào câu cảnh báo.
_KNOWN_CHANNELS = ("browser", "email", "sms", "zalo", "zalo_bot")


def _summarize_failures(rows) -> List[Dict]:
    """Quy đổi rồi mới đếm: mỗi kênh giữ MỘT lý do gặp nhiều nhất."""
    by_channel: Dict[str, Counter] = {}
    for channel, raw_reason, count in rows:
        name = channel if channel in _KNOWN_CHANNELS else "kênh khác"
        by_channel.setdefault(name, Counter())[classify_failure_reason(raw_reason)] += count

    summary = []
    for name, reasons in by_channel.items():
        # Bằng số tin thì ưu tiên lý do đọc được.
        top_reason, top_count = min(
            reasons.items(),
            key=lambda item: (-item[1], item[0] == UNKNOWN_REASON, item[0]),
        )
        summary.append({
            "channel": name,
            "failed": sum(reasons.values()),
            "top_reason": top_reason,
            "top_reason_count": top_count,
        })
    summary.sort(key=lambda item: (-item["failed"], item["channel"]))
    return summary[:_MAX_ALERT_CHANNELS]


async def _find_failure_reasons(
    db: AsyncSession, repo: NotificationDeliveryRepository, since: datetime
) -> List[Dict]:
    """Phần phụ của cảnh báo: hỏng thì trả rỗng, cảnh báo vẫn phải đi."""
    try:
        # Phiên này còn dùng để gửi cảnh báo, và khoá chống gửi trùng được đặt
        # ngay sau đây. Câu SQL hỏng mà không có điểm lưu sẽ hỏng cả giao dịch.
        async with db.begin_nested():
            rows = await repo.get_failure_reason_counts(
                since=since, exclude_events=_OPERATIONAL_ALERT_EVENTS
            )
        return _summarize_failures(rows)
    except Exception as e:
        log.warning("Failure reason lookup failed", error=loai_loi_an_toan(e))
        return []


async def check_failure_rate_alert(db: AsyncSession) -> Optional[Dict]:
    """Check if failure rate exceeds threshold in last 30 minutes."""
    repo = NotificationDeliveryRepository(db)
    since = datetime.now(timezone.utc) - timedelta(minutes=30)
    rate = await repo.get_failure_rate(
        exclude_events=_OPERATIONAL_ALERT_EVENTS, since=since
    )

    if rate is not None and rate > settings.ALERT_FAILURE_RATE_THRESHOLD:
        message = f"Notification failure rate is {rate:.1%} (threshold: {settings.ALERT_FAILURE_RATE_THRESHOLD:.0%})"
        details = {"failure_rate": rate, "threshold": settings.ALERT_FAILURE_RATE_THRESHOLD}
        failures = await _find_failure_reasons(db, repo, since)
        if failures:
            message += ". Tin hỏng theo kênh: " + "; ".join(
                f"{f['channel']} {f['failed']} tin "
                f"(nhiều nhất: {f['top_reason']}, {f['top_reason_count']} tin)"
                for f in failures
            )
            details["failures"] = failures
        return {
            "alert_type": "failure_rate_high",
            "severity": "warning",
            "message": message,
            "details": details,
        }
    return None


async def check_backlog_alert(db: AsyncSession) -> Optional[Dict]:
    """Check if queued backlog exceeds threshold."""
    repo = NotificationDeliveryRepository(db)
    backlog = await repo.get_queued_backlog_count(
        exclude_events=_OPERATIONAL_ALERT_EVENTS
    )

    if backlog > settings.ALERT_BACKLOG_THRESHOLD:
        return {
            "alert_type": "backlog_high",
            "severity": "warning",
            "message": f"Notification backlog: {backlog} queued (threshold: {settings.ALERT_BACKLOG_THRESHOLD})",
            "details": {"backlog_count": backlog, "threshold": settings.ALERT_BACKLOG_THRESHOLD},
        }
    return None


async def check_webhook_lag_alert(db: AsyncSession) -> Optional[Dict]:
    """Check for stale sent deliveries without webhook confirmation."""
    repo = NotificationDeliveryRepository(db)
    stale = await repo.get_stale_sent_count(lag_minutes=settings.ALERT_WEBHOOK_LAG_MINUTES)

    if stale > 0:
        return {
            "alert_type": "webhook_lag",
            "severity": "info",
            "message": f"{stale} deliveries sent >{settings.ALERT_WEBHOOK_LAG_MINUTES}min without webhook confirmation",
            "details": {"stale_count": stale, "lag_minutes": settings.ALERT_WEBHOOK_LAG_MINUTES},
        }
    return None


async def check_breaker_alert() -> Optional[Dict]:
    """Check if any circuit breaker is open."""
    states = get_all_breaker_states()
    open_channels = [s["channel"] for s in states if s["state"] == "open"]

    if open_channels:
        return {
            "alert_type": "breaker_open",
            "severity": "error",
            "message": f"Circuit breaker OPEN for channels: {', '.join(open_channels)}",
            "details": {"open_channels": open_channels},
        }
    return None


def _channel_dedupe_prefix(alert_type: str, channel: Optional[str]) -> str:
    return f"health:{alert_type}:{channel or 'all'}:"


def build_alert_dedupe_key(alert_type: str, channel: Optional[str], now: datetime) -> str:
    """Khoá chống trùng của MỘT cảnh báo. Thiếu khoá riêng thì khoá nghỉ của bộ
    gửi dùng chung cho mọi cảnh báo, cảnh báo thứ hai trong lượt bị nuốt."""
    return f"{_channel_dedupe_prefix(alert_type, channel)}{now:%Y%m%d%H%M}"


def _unpaid_alert(channel: str, rows, last_arrival: Optional[datetime]) -> Optional[Dict]:
    """``rows`` = ``(mã lý do, hỏng hẳn?, số tin, giờ hỏng)`` của một kênh Zalo."""
    found: Counter = Counter()
    latest: Optional[datetime] = None
    for code in _ZALO_UNPAID_CODES:
        labels = _zalo_labels((code,))
        for reason, _settled, count, failed_at in rows:
            if reason in labels:
                found[code] += count
                latest = failed_at if latest is None else max(latest, failed_at)
    # Có tin tới nơi SAU lần hỏng cuối nghĩa là đã trừ được tiền lại.
    if latest is None or (last_arrival is not None and latest <= last_arrival):
        return None
    codes = ", ".join(str(code) for code, _count in found.most_common())
    total = sum(found.values())
    return {
        "alert_type": _ALERT_CHANNEL_UNPAID,
        "channel": channel,
        "severity": "error",
        "message": (
            f"Zalo không trừ được tiền gửi tin (mã {codes}). Hãy kiểm tra số dư tài "
            f"khoản ZBS. 24 giờ qua có {total} tin hỏng vì lỗi này."
        ),
        "details": {"channel": channel, "failed": total},
    }


def _silent_alert(channel: str, rows, arrived: int) -> Optional[Dict]:
    """Cả kênh không gửi được tin nào; chỉ đếm tin hỏng hẳn, lỗi phía hệ thống."""
    reasons: Counter = Counter()
    for reason, settled, count, _failed_at in rows:
        if settled and reason not in _RECIPIENT_SIDE_REASONS:
            reasons[reason] += count
    total = sum(reasons.values())
    if arrived or total < _SILENT_MIN_FAILURES:
        return None
    top_reason, top_count = min(
        reasons.items(),
        key=lambda item: (-item[1], item[0] == UNKNOWN_REASON, item[0]),
    )
    return {
        "alert_type": _ALERT_CHANNEL_SILENT,
        "channel": channel,
        "severity": "error",
        "message": (
            f"Kênh {channel} không gửi được tin nào trong 24 giờ qua: {total} tin hỏng, "
            f"lý do gặp nhiều nhất: {top_reason} ({top_count} tin)."
        ),
        "details": {"channel": channel, "failed": total, "top_reason": top_reason},
    }


async def check_channel_delivery(db: AsyncSession) -> List[Dict]:
    """Cảnh báo theo từng kênh: hết tiền (Zalo), rồi tới không gửi được tin nào."""
    repo = NotificationDeliveryRepository(db)
    now = datetime.now(timezone.utc)
    alerts: List[Dict] = []
    # Phiên này còn dùng để gửi các cảnh báo khác: câu SQL hỏng mà không có điểm
    # lưu thì cả giao dịch hỏng theo.
    async with db.begin_nested():
        query = {
            "since": now - _CHANNEL_WINDOW,
            "channels": list(_WATCHED_CHANNELS),
            "exclude_events": _OPERATIONAL_ALERT_EVENTS,
        }
        failures = await repo.get_channel_failure_groups(
            settled_before=now - _SETTLE_AFTER, **query
        )
        arrivals = await repo.get_channel_arrivals(**query)

        by_channel: Dict[str, list] = {}
        for channel, raw_reason, settled, count, failed_at in failures:
            by_channel.setdefault(channel, []).append(
                (classify_failure_reason(raw_reason), settled, count, failed_at)
            )

        for channel in _WATCHED_CHANNELS:
            rows = by_channel.get(channel)
            if not rows:
                continue
            arrived, last_arrival = arrivals.get(channel, (0, None))
            alert = None
            if channel == "zalo":
                alert = _unpaid_alert(channel, rows, last_arrival)
            if alert is None:
                alert = _silent_alert(channel, rows, arrived)
            if alert is None:
                continue
            # Hỏi CSDL chứ không chỉ Redis: hạn 24 giờ phải sống qua lần khởi
            # động lại. Chuông trong phần mềm cũng ghi delivery nên không phụ
            # thuộc thư có đi được hay không.
            if await repo.exists_event_delivery_with_dedupe_prefix(
                event=SystemEvents.NOTIFICATION_HEALTH_ALERT.value,
                prefix=_channel_dedupe_prefix(alert["alert_type"], channel),
                since=now - _CHANNEL_ALERT_REPEAT,
            ):
                continue
            alerts.append(alert)
    return alerts


async def run_all_checks(db: AsyncSession) -> List[Dict]:
    """Run all alert checks and return fired alerts (after dedup).

    The 4 DB-touching checks must run SEQUENTIALLY on the shared session.
    SQLAlchemy AsyncSession is stateful and cannot be shared between
    concurrent tasks — running `asyncio.gather(check_a(db), check_b(db), ...)`
    on the same session raises `InvalidRequestError: This session is
    provisioning a new connection; concurrent operations are not permitted`
    (https://sqlalche.me/e/20/isce). See Issue #104.

    Sequential cost is ~30ms total (a few small COUNT queries on a small
    notification_delivery table); parallel execution would save ~20ms at
    the price of correctness, which is not worth the trade-off.

    Each check is wrapped in its own try/except so that a failure in one
    check doesn't block the others. The circuit breaker check does not
    touch the DB and runs after the DB checks.
    """
    alerts: List[Dict] = []

    # 1. Sequential DB checks on the shared session (safe).
    db_checks = [
        ("failure_rate", check_failure_rate_alert),
        ("backlog", check_backlog_alert),
        ("webhook_lag", check_webhook_lag_alert),
        ("channel_delivery", check_channel_delivery),
    ]
    for name, check_fn in db_checks:
        try:
            result = await check_fn(db)
        except Exception as e:
            log.error(
                "Alert check raised exception",
                check=name,
                error=str(e),
                exc_type=type(e).__name__,
            )
            continue
        if result is None:
            continue
        # Một phép kiểm trả một cảnh báo hoặc một danh sách (mỗi kênh một mục).
        for alert in result if isinstance(result, list) else [result]:
            channel = alert.get("channel")
            dedup_name = f"{alert['alert_type']}:{channel}" if channel else alert["alert_type"]
            # Atomic dedup: SET NX (set-if-not-exists)
            if not await _try_set_dedup(dedup_name):
                continue  # Already fired within dedup window
            alerts.append(alert)

    # 2. Circuit breaker check — no DB access, runs after DB checks.
    try:
        breaker_result = await check_breaker_alert()
    except Exception as e:
        log.error(
            "Alert check raised exception",
            check="breaker",
            error=str(e),
            exc_type=type(e).__name__,
        )
        breaker_result = None
    if breaker_result is not None:
        if await _try_set_dedup(breaker_result["alert_type"]):
            alerts.append(breaker_result)

    return alerts


async def _try_set_dedup(alert_type: str) -> bool:
    """
    Atomic dedup: SET key NX EX ttl. Returns True if set succeeded (not deduped).
    Uses Redis SET NX for race-condition safety.
    """
    try:
        redis = await database.get_redis()
        key = _ALERT_DEDUP_KEY.format(alert_type=alert_type)
        # SET NX returns True if key was set (not existing), False if already exists
        was_set = await redis.set(key, "1", ex=_ALERT_DEDUP_TTL, nx=True)
        return bool(was_set)
    except Exception:
        return True  # Redis down → allow alert through
