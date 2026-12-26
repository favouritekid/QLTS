# app/repositories/notification_delivery_repository.py
"""
Repository for NotificationDelivery — per-channel delivery tracking.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select, func, and_, or_, update, exists, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification_delivery import NotificationDelivery
from app.repositories.base import BaseRepository


def _build_scope_condition(
    allowed_user_ids: list[int],
    allowed_unit_ids: list[int] | None = None,
    officer_id: int | None = None,
):
    """Build scope filter: internal rows by user_id + external rows by source ownership.

    External deliveries (user_id=NULL, recipient_kind='external') are included
    based on source ownership. Supported source_types:
    - 'lead': scope via Lead.unit_id / Lead.assigned_officer_id
    - 'admission_profile': scope via AdmissionProfile.lead_id → Lead ownership
    - 'collaborator': scope via Collaborator.unit_id
    Unknown source_types are denied (not included in results).
    """
    internal_cond = NotificationDelivery.user_id.in_(allowed_user_ids)

    from app.models.lead import Lead
    from app.models.admission import AdmissionProfile
    from app.models.collaborator import Collaborator

    external_base = and_(
        NotificationDelivery.user_id.is_(None),
        NotificationDelivery.recipient_kind == "external",
        NotificationDelivery.source_id.isnot(None),
    )

    def _lead_scope(scope_filter):
        return and_(
            external_base,
            NotificationDelivery.source_type == "lead",
            exists(select(Lead.id).where(Lead.id == NotificationDelivery.source_id, scope_filter)),
        )

    def _admission_scope(scope_filter):
        return and_(
            external_base,
            NotificationDelivery.source_type == "admission_profile",
            exists(
                select(AdmissionProfile.id).where(
                    AdmissionProfile.id == NotificationDelivery.source_id,
                    exists(select(Lead.id).where(Lead.id == AdmissionProfile.lead_id, scope_filter)),
                )
            ),
        )

    def _collaborator_scope_unit(unit_ids):
        return and_(
            external_base,
            NotificationDelivery.source_type == "collaborator",
            exists(
                select(Collaborator.id).where(
                    Collaborator.id == NotificationDelivery.source_id,
                    Collaborator.unit_id.in_(unit_ids),
                )
            ),
        )

    def _collaborator_scope_officer(oid):
        # Gói B lượt 4 — R70 (owner 30-11): người quản lý CTV chỉ thấy thông báo nguồn CTV khi còn qua vị từ B2 — bản SQL
        # ``collaborator_managed_by_sql`` (khoá bằng nhau với bản Python ``collaborator_managed_by``). Nhập muộn như các nơi
        # khác của tầng repository nhập tầng dịch vụ.
        from app.services.collaborator_service import collaborator_managed_by_sql

        return and_(
            external_base,
            NotificationDelivery.source_type == "collaborator",
            exists(
                select(Collaborator.id).where(
                    Collaborator.id == NotificationDelivery.source_id,
                    collaborator_managed_by_sql(oid),
                )
            ),
        )

    if officer_id is not None:
        officer_filter = Lead.assigned_officer_id == officer_id
        return or_(
            internal_cond,
            _lead_scope(officer_filter),
            _admission_scope(officer_filter),
            _collaborator_scope_officer(officer_id),
        )

    if allowed_unit_ids:
        unit_filter = Lead.unit_id.in_(allowed_unit_ids)
        return or_(
            internal_cond,
            _lead_scope(unit_filter),
            _admission_scope(unit_filter),
            _collaborator_scope_unit(allowed_unit_ids),
        )

    return internal_cond


class NotificationDeliveryRepository(BaseRepository[NotificationDelivery]):

    def __init__(self, db: AsyncSession):
        super().__init__(db, NotificationDelivery)

    async def get_filtered(
        self, skip: int = 0, limit: int = 100, **filters
    ) -> Tuple[int, List[NotificationDelivery]]:
        """Required by BaseRepository. Delegates to list_deliveries."""
        records, total = await self.list_deliveries(skip=skip, limit=limit, **filters)
        return total, records

    async def create_delivery(self, **kwargs) -> NotificationDelivery:
        """Create a single delivery record."""
        delivery = NotificationDelivery(**kwargs)
        self.db.add(delivery)
        await self.db.flush()
        await self.db.refresh(delivery)
        return delivery

    async def bulk_create_deliveries(
        self, deliveries_data: List[Dict[str, Any]]
    ) -> List[int]:
        """Chèn hàng loạt delivery. Trả về danh sách ID.

        HÀNG RÀO GIAO DỊCH (2026-09-02). Đây là tầng canonical: BỐN đường
        ghi delivery đều đi qua đây — vòng lặp action của ``dispatch``,
        nhánh fallback nội bộ, ``prepare_external_deliveries`` cho người
        nhận ngoài, và ``dispatch_bundle``. Đặt hàng rào ở từng chỗ gọi
        thì chắc chắn sót một, nên nó nằm ở đây.

        ``begin_nested()`` làm hai việc, và việc thứ hai dễ bị bỏ sót:

        1. Một INSERT hỏng chỉ cuộn về savepoint của CHÍNH NÓ. Trước đây
           ``flush()`` hỏng cuộn về savepoint của NGƯỜI GỌI, xoá luôn hàng
           ``notification`` cha vừa tạo và đầu độc phiên
           (``PendingRollbackError`` ở thao tác kế tiếp).

        2. ``add_all`` gắn các đối tượng vào phiên; nếu chúng còn treo ở
           trạng thái pending sau khi hỏng thì lần ``flush()`` SAU sẽ thử lại,
           mang theo ``notification_id`` trỏ vào hàng cha đã bị cuộn — đúng
           ``notification_delivery_notification_id_fkey``, triệu chứng tầng
           hai của sự cố gốc. Vì ``add_all`` nằm BÊN TRONG savepoint,
           ``ROLLBACK TO SAVEPOINT`` của SQLAlchemy tự gỡ chúng ra
           (``_restore_snapshot``), nên không cần ``expunge`` tay.

           Đã đo, không suy: một đột biến gỡ vòng ``expunge`` mà giữ nguyên
           savepoint KHÔNG làm đỏ ca nào trong 7 ca hồi quy — tức vòng ấy là
           thừa. Đột biến gỡ chính ``begin_nested()`` thì làm đỏ ngay ca
           sống-sót-phiên.

        Ngoại lệ vẫn được NÉM RA: tầng này chỉ bảo đảm "lỗi của tôi không
        làm hỏng giao dịch của bạn". Quyết định dừng hay đi tiếp là của
        người gọi.
        """
        if not deliveries_data:
            return []

        objects = [NotificationDelivery(**d) for d in deliveries_data]
        async with self.db.begin_nested():
            self.db.add_all(objects)
            await self.db.flush()
        return [obj.id for obj in objects]

    async def update_status(
        self,
        delivery_id: int,
        status: str,
        error_reason: str | None = None,
        sent_at: datetime | None = None,
    ) -> Optional[NotificationDelivery]:
        """Update delivery status."""
        delivery = await self.get_by_id(delivery_id)
        if not delivery:
            return None

        delivery.status = status
        if error_reason is not None:
            delivery.error_reason = error_reason
        if sent_at is not None:
            delivery.sent_at = sent_at
        elif status == "sent" and delivery.sent_at is None:
            delivery.sent_at = datetime.now(timezone.utc)

        await self.db.flush()
        return delivery

    async def bulk_update_status(
        self,
        delivery_ids: List[int],
        status: str,
        error_reason: str | None = None,
        sent_at: datetime | None = None,
    ) -> int:
        """
        Bulk update status for a list of delivery IDs.

        Uses a single UPDATE statement for efficiency and correctness —
        scoped to exact IDs, not re-queried by event/channel.
        """
        if not delivery_ids:
            return 0

        values: Dict[str, Any] = {"status": status}
        if error_reason is not None:
            values["error_reason"] = error_reason
        if sent_at is not None:
            values["sent_at"] = sent_at
        elif status == "sent":
            values["sent_at"] = datetime.now(timezone.utc)

        stmt = (
            update(NotificationDelivery)
            .where(NotificationDelivery.id.in_(delivery_ids))
            .values(**values)
        )
        result = await self.db.execute(stmt)
        return result.rowcount

    async def find_stale_deliveries(
        self,
        status: str,
        channels: list[str],
        max_age_minutes: int,
        limit: int = 100,
        age_column: str = "created_at",
    ) -> List[NotificationDelivery]:
        """
        Find stale deliveries: status matches, channel in list, older than max_age_minutes.

        Args:
            age_column: Which timestamp column to age against.
                - "created_at" (default): for queued deliveries stuck without execution.
                - "sent_at": for sent deliveries awaiting webhook confirmation.

        Used by reconciliation sweep for:
        - queued deliveries stuck without execution (age by created_at)
        - sent deliveries without webhook confirmation (age by sent_at)
        """
        from datetime import datetime, timezone, timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)
        col = getattr(NotificationDelivery, age_column)
        result = await self.db.execute(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.status == status,
                NotificationDelivery.channel.in_(channels),
                col.isnot(None),
                col < cutoff,
            )
            .order_by(col.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def find_ready_for_retry(self, limit: int = 100) -> List[NotificationDelivery]:
        """
        Find deliveries ready for retry: status IN (queued, failed) AND next_retry_at <= now.

        Used by sweep_retry_deliveries Beat task.
        """
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        result = await self.db.execute(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.status.in_(["queued", "failed"]),
                NotificationDelivery.next_retry_at.isnot(None),
                NotificationDelivery.next_retry_at <= now,
            )
            .order_by(NotificationDelivery.next_retry_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_by_notification_id(
        self, notification_id: int
    ) -> List[NotificationDelivery]:
        """Get all delivery records for a notification."""
        result = await self.db.execute(
            select(NotificationDelivery)
            .where(NotificationDelivery.notification_id == notification_id)
            .order_by(NotificationDelivery.created_at.desc())
        )
        return list(result.scalars().all())

    async def list_deliveries(
        self,
        event: str | None = None,
        channel: str | None = None,
        status: str | None = None,
        user_id: int | None = None,
        source_type: str | None = None,
        source_id: int | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        skip: int = 0,
        limit: int = 50,
        allowed_user_ids: list[int] | None = None,
        allowed_unit_ids: list[int] | None = None,
        officer_id: int | None = None,
    ) -> Tuple[List[NotificationDelivery], int]:
        """List deliveries with filters. Returns (records, total_count)."""
        conditions = []

        if event:
            conditions.append(NotificationDelivery.event == event)
        if channel:
            conditions.append(NotificationDelivery.channel == channel)
        if status:
            conditions.append(NotificationDelivery.status == status)
        if user_id is not None:
            conditions.append(NotificationDelivery.user_id == user_id)
        if source_type:
            conditions.append(NotificationDelivery.source_type == source_type)
        if source_id is not None:
            conditions.append(NotificationDelivery.source_id == source_id)
        if date_from:
            conditions.append(NotificationDelivery.created_at >= date_from)
        if date_to:
            conditions.append(NotificationDelivery.created_at <= date_to)
        if allowed_user_ids is not None:
            conditions.append(_build_scope_condition(allowed_user_ids, allowed_unit_ids, officer_id))

        where = and_(*conditions) if conditions else True

        # Count
        count_q = select(func.count()).select_from(NotificationDelivery).where(where)
        total = (await self.db.execute(count_q)).scalar() or 0

        # Query
        query = (
            select(NotificationDelivery)
            .where(where)
            .order_by(NotificationDelivery.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        result = await self.db.execute(query)
        records = list(result.scalars().all())

        return records, total

    async def get_aggregate_stats(
        self,
        date_from: "datetime | None" = None,
        date_to: "datetime | None" = None,
        event: str | None = None,
        channel: str | None = None,
        allowed_user_ids: list[int] | None = None,
        allowed_unit_ids: list[int] | None = None,
        officer_id: int | None = None,
    ) -> dict:
        """
        Aggregate delivery stats: counts by status and channel.

        Returns dict compatible with DeliveryStatsResponse schema.
        """
        conditions = []
        if date_from:
            conditions.append(NotificationDelivery.created_at >= date_from)
        if date_to:
            conditions.append(NotificationDelivery.created_at <= date_to)
        if event:
            conditions.append(NotificationDelivery.event == event)
        if channel:
            conditions.append(NotificationDelivery.channel == channel)
        if allowed_user_ids is not None:
            conditions.append(_build_scope_condition(allowed_user_ids, allowed_unit_ids, officer_id))

        where = and_(*conditions) if conditions else True

        # Count by status
        status_q = (
            select(NotificationDelivery.status, func.count())
            .where(where)
            .group_by(NotificationDelivery.status)
        )
        status_rows = (await self.db.execute(status_q)).all()
        by_status = {row[0]: row[1] for row in status_rows}

        # Count by channel
        channel_q = (
            select(NotificationDelivery.channel, func.count())
            .where(where)
            .group_by(NotificationDelivery.channel)
        )
        channel_rows = (await self.db.execute(channel_q)).all()
        by_channel = {row[0]: row[1] for row in channel_rows}

        total = sum(by_status.values())
        sent = by_status.get("sent", 0) + by_status.get("delivered", 0) + by_status.get("read", 0)
        success_rate = round((sent / total * 100), 1) if total > 0 else 0.0

        return {
            "total": total,
            "by_status": by_status,
            "by_channel": by_channel,
            "success_rate": success_rate,
        }

    async def get_failure_summary(
        self,
        date_from: "datetime | None" = None,
        date_to: "datetime | None" = None,
        channel: str | None = None,
        limit: int = 20,
        allowed_user_ids: list[int] | None = None,
        allowed_unit_ids: list[int] | None = None,
        officer_id: int | None = None,
    ) -> dict:
        """
        Failure analytics: grouped by error_reason.

        Returns dict compatible with DeliveryFailureSummary schema.
        """
        conditions = [
            NotificationDelivery.status.in_(["failed", "dead_lettered"]),
        ]
        if date_from:
            conditions.append(NotificationDelivery.created_at >= date_from)
        if date_to:
            conditions.append(NotificationDelivery.created_at <= date_to)
        if channel:
            conditions.append(NotificationDelivery.channel == channel)
        if allowed_user_ids is not None:
            conditions.append(_build_scope_condition(allowed_user_ids, allowed_unit_ids, officer_id))

        where = and_(*conditions)

        # Total failures
        total_q = select(func.count()).select_from(NotificationDelivery).where(where)
        total_failures = (await self.db.execute(total_q)).scalar() or 0

        # Group by reason
        reason_q = (
            select(
                NotificationDelivery.error_reason,
                func.count().label("count"),
                func.max(NotificationDelivery.created_at).label("latest_at"),
            )
            .where(where)
            .group_by(NotificationDelivery.error_reason)
            .order_by(func.count().desc())
            .limit(limit)
        )
        reason_rows = (await self.db.execute(reason_q)).all()

        by_reason = [
            {
                "error_reason": row[0] or "unknown",
                "count": row[1],
                "latest_at": row[2],
            }
            for row in reason_rows
        ]

        return {
            "total_failures": total_failures,
            "by_reason": by_reason,
        }

    # --- D3: Alerting helper methods ---

    async def get_failure_rate(
        self,
        minutes: int = 30,
        exclude_events: list[str] | None = None,
        since: datetime | None = None,
    ) -> float | None:
        """Get failure rate for last N minutes. None if no deliveries.

        ``exclude_events`` removes the listed event names from BOTH the
        numerator (failures) and denominator (total) — used to keep the
        operational ``notification_health_alert`` event from measuring its
        own fan-out (self-reference loop). Default ``None`` preserves the
        original behaviour exactly. Predicate is supported by the
        ``ix_delivery_event_created`` index on ``(event, created_at)``.

        ``since`` thay cho ``minutes`` khi người gọi cần nhiều phép đọc cùng một mốc.
        """
        if since is None:
            since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        where = [NotificationDelivery.created_at >= since]
        if exclude_events:
            where.append(NotificationDelivery.event.notin_(exclude_events))
        total_q = select(func.count()).select_from(NotificationDelivery).where(*where)
        total = (await self.db.execute(total_q)).scalar() or 0
        if total == 0:
            return None
        fail_q = (
            select(func.count()).select_from(NotificationDelivery)
            .where(*where, NotificationDelivery.status.in_(["failed", "dead_lettered"]))
        )
        failures = (await self.db.execute(fail_q)).scalar() or 0
        return failures / total

    async def get_failure_reason_counts(
        self,
        since: datetime,
        exclude_events: list[str] | None = None,
    ) -> List[Tuple[str, Optional[str], int]]:
        """``(channel, error_reason, số tin)`` của các tin hỏng từ mốc ``since``.

        Cùng danh sách loại trừ và trạng thái hỏng với ``get_failure_rate``; người gọi
        đưa CÙNG một mốc cho cả hai để không tin nào vào tỷ lệ mà rơi khỏi lý do.
        ``error_reason`` là chữ THÔ: người gọi phải quy đổi qua danh sách cho phép trước
        khi đưa ra ngoài.
        """
        where = [
            NotificationDelivery.created_at >= since,
            NotificationDelivery.status.in_(["failed", "dead_lettered"]),
        ]
        if exclude_events:
            where.append(NotificationDelivery.event.notin_(exclude_events))
        q = (
            select(
                NotificationDelivery.channel,
                NotificationDelivery.error_reason,
                func.count(),
            )
            .where(*where)
            .group_by(NotificationDelivery.channel, NotificationDelivery.error_reason)
        )
        return [tuple(row) for row in (await self.db.execute(q)).all()]

    async def get_queued_backlog_count(
        self, exclude_events: list[str] | None = None
    ) -> int:
        """Count deliveries currently in queued status.

        ``exclude_events`` optionally excludes operational events (same
        rationale as ``get_failure_rate``). Default ``None`` = original
        behaviour.
        """
        where = [NotificationDelivery.status == "queued"]
        if exclude_events:
            where.append(NotificationDelivery.event.notin_(exclude_events))
        q = select(func.count()).select_from(NotificationDelivery).where(*where)
        return (await self.db.execute(q)).scalar() or 0

    async def get_stale_sent_count(self, lag_minutes: int = 60) -> int:
        """Count deliveries sent > lag_minutes ago without webhook confirmation.

        2026-05-23: ``zalo`` re-included after ZBS Template Message webhook
        handler shipped (commit ``d357c029`` — ``user_received_message``
        events with ``X-ZEvent-Server: ZNS`` now route to
        ``_handle_delivery_status`` and transition ``sent → delivered``
        within ~3-10s of provider acknowledgement). A ``sent`` zalo row
        older than ``lag_minutes`` is therefore a meaningful alert
        condition: either the webhook delivery silently failed or the
        provider never confirmed. Pairs with the reconcile task as a
        defence-in-depth observability signal. See outstanding-debt P3-9.

        ``sms`` retained for when a future SMS channel implementation
        lands; currently produces no rows.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=lag_minutes)
        q = (
            select(func.count()).select_from(NotificationDelivery)
            .where(
                NotificationDelivery.status == "sent",
                NotificationDelivery.channel.in_(["sms", "zalo"]),
                NotificationDelivery.sent_at <= cutoff,
            )
        )
        return (await self.db.execute(q)).scalar() or 0

    # --- D5: Dashboard analytics ---

    # Status constants for analytics queries
    _SUCCESS_STATUSES = ("sent", "delivered", "read")
    _FAILURE_STATUSES = ("failed", "dead_lettered")

    async def get_time_series(
        self,
        interval: str = "hour",
        date_from: "datetime | None" = None,
        date_to: "datetime | None" = None,
        channel: str | None = None,
        allowed_user_ids: list[int] | None = None,
        allowed_unit_ids: list[int] | None = None,
        officer_id: int | None = None,
    ) -> list[dict]:
        """Delivery counts bucketed by hour/day. Max 30-day range."""
        from sqlalchemy import case

        if interval not in ("hour", "day"):
            interval = "hour"
        if not date_from:
            date_from = datetime.now(timezone.utc) - timedelta(days=7)
        if not date_to:
            date_to = datetime.now(timezone.utc)
        if (date_to - date_from).days > 30:
            date_from = date_to - timedelta(days=30)

        trunc = func.date_trunc(interval, NotificationDelivery.created_at)
        conds = [
            NotificationDelivery.created_at >= date_from,
            NotificationDelivery.created_at <= date_to,
        ]
        if channel:
            conds.append(NotificationDelivery.channel == channel)
        if allowed_user_ids is not None:
            conds.append(_build_scope_condition(allowed_user_ids, allowed_unit_ids, officer_id))

        q = (
            select(
                trunc.label("bucket"),
                func.count().label("total"),
                func.count(case((NotificationDelivery.status.in_(self._SUCCESS_STATUSES), 1))).label("sent"),
                func.count(case((NotificationDelivery.status.in_(self._FAILURE_STATUSES), 1))).label("failed"),
                func.count(case((NotificationDelivery.status == "queued", 1))).label("queued"),
            )
            .where(and_(*conds))
            .group_by(trunc)
            .order_by(trunc)
        )
        rows = (await self.db.execute(q)).all()
        return [
            {"bucket": r[0], "total": r[1], "sent": r[2], "failed": r[3], "queued": r[4]}
            for r in rows
        ]

    async def get_top_events(
        self,
        limit: int = 10,
        date_from: "datetime | None" = None,
        date_to: "datetime | None" = None,
        allowed_user_ids: list[int] | None = None,
        allowed_unit_ids: list[int] | None = None,
        officer_id: int | None = None,
    ) -> list[dict]:
        """Top events by volume with failure rates."""
        from sqlalchemy import case

        if not date_from:
            date_from = datetime.now(timezone.utc) - timedelta(days=7)
        conds = [NotificationDelivery.created_at >= date_from]
        if date_to:
            conds.append(NotificationDelivery.created_at <= date_to)
        if allowed_user_ids is not None:
            conds.append(_build_scope_condition(allowed_user_ids, allowed_unit_ids, officer_id))

        q = (
            select(
                NotificationDelivery.event,
                func.count().label("total"),
                func.count(case((NotificationDelivery.status.in_(self._FAILURE_STATUSES), 1))).label("failed"),
            )
            .where(and_(*conds))
            .group_by(NotificationDelivery.event)
            .order_by(func.count().desc())
            .limit(limit)
        )
        rows = (await self.db.execute(q)).all()
        return [
            {
                "event": r[0],
                "total": r[1],
                "failed": r[2],
                # Returned as ratio (0–1) to match the convention used by
                # `get_failure_rate` and the frontend `TopEventsTable` /
                # `AlertBanner` consumers, which apply ×100 themselves. The
                # earlier `* 100` here caused a "5000.0%" double-percent display.
                "fail_rate": round(r[2] / r[1], 4) if r[1] > 0 else 0.0,
            }
            for r in rows
        ]

    async def get_processing_latency_stats(
        self,
        date_from: "datetime | None" = None,
        date_to: "datetime | None" = None,
    ) -> dict:
        """P50/P95 processing latency (created_at → sent_at). PostgreSQL only."""
        from sqlalchemy import extract

        if not date_from:
            date_from = datetime.now(timezone.utc) - timedelta(days=1)
        conds = [
            NotificationDelivery.status.in_(self._SUCCESS_STATUSES),
            NotificationDelivery.sent_at.isnot(None),
            NotificationDelivery.created_at >= date_from,
        ]
        if date_to:
            conds.append(NotificationDelivery.created_at <= date_to)

        lat = extract("epoch", NotificationDelivery.sent_at - NotificationDelivery.created_at)
        q = select(
            func.percentile_cont(0.5).within_group(lat),
            func.percentile_cont(0.95).within_group(lat),
            func.count(),
        ).where(and_(*conds))

        r = (await self.db.execute(q)).first()
        if not r or r[2] == 0:
            return {"p50_seconds": None, "p95_seconds": None, "sample_count": 0}
        return {
            "p50_seconds": round(float(r[0]), 2) if r[0] else None,
            "p95_seconds": round(float(r[1]), 2) if r[1] else None,
            "sample_count": r[2],
        }

    # --- Cảnh báo theo từng kênh gửi ---

    async def get_channel_failure_groups(
        self,
        since: datetime,
        channels: List[str],
        exclude_events: list[str] | None = None,
    ) -> List[Tuple[str, Optional[str], bool, int, datetime]]:
        """``(channel, error_reason, hỏng hẳn?, số tin, giờ hỏng muộn nhất)`` của
        tin CHƯA tới nơi tạo từ mốc ``since``, kể cả tin còn chờ thử lại.

        Hỏng hẳn = sẽ không ai gửi lại nữa: đã thôi thử (``dead_lettered``), hoặc
        nhà cung cấp NHẬN ở lần thử cuối (``sent_at`` không cũ hơn lần thử ấy) rồi
        mới báo hỏng. Đừng xét theo ``next_retry_at`` trống: lượt quét xoá nó lúc
        đưa tin vào hàng đợi, và hàng đợi chậm bao lâu thì tin vẫn là đang chờ.

        Giờ hỏng: tin đã có ``sent_at`` (nhà cung cấp nhận rồi mới báo hỏng) lấy
        ``updated_at``; còn lại lấy lần thử cuối. ``error_reason`` là chữ THÔ.
        """
        model = NotificationDelivery
        where = [
            model.created_at >= since,
            model.channel.in_(channels),
            model.status.in_([*self._FAILURE_STATUSES, "queued"]),
        ]
        if exclude_events:
            where.append(model.event.notin_(exclude_events))
        failed_after_accepted = and_(
            model.status == "failed", model.sent_at >= model.last_attempt_at
        )
        # Qua truy vấn con: gộp thẳng theo biểu thức có tham số thì PostgreSQL
        # coi cột chọn và cột gộp là hai biểu thức khác nhau.
        rows = (
            select(
                model.channel.label("channel"),
                model.error_reason.label("error_reason"),
                # CASE chứ không để biểu thức trần: ``sent_at`` trống cho ra NULL.
                case(
                    (or_(model.status == "dead_lettered", failed_after_accepted), True),
                    else_=False,
                ).label("settled"),
                case(
                    (model.sent_at.isnot(None), model.updated_at),
                    else_=func.coalesce(model.last_attempt_at, model.created_at),
                ).label("failed_at"),
            )
            .where(*where)
            .subquery()
        )
        q = select(
            rows.c.channel,
            rows.c.error_reason,
            rows.c.settled,
            func.count(),
            func.max(rows.c.failed_at),
        ).group_by(rows.c.channel, rows.c.error_reason, rows.c.settled)
        return [tuple(row) for row in (await self.db.execute(q)).all()]

    async def get_channel_arrivals(
        self,
        since: datetime,
        channels: List[str],
        exclude_events: list[str] | None = None,
    ) -> Dict[str, Tuple[int, Optional[datetime]]]:
        """``channel → (số tin tới nơi, sent_at muộn nhất)`` của tin tạo từ ``since``."""
        where = [
            NotificationDelivery.created_at >= since,
            NotificationDelivery.channel.in_(channels),
            NotificationDelivery.status.in_(self._SUCCESS_STATUSES),
        ]
        if exclude_events:
            where.append(NotificationDelivery.event.notin_(exclude_events))
        q = (
            select(
                NotificationDelivery.channel,
                func.count(),
                func.max(NotificationDelivery.sent_at),
            )
            .where(*where)
            .group_by(NotificationDelivery.channel)
        )
        return {row[0]: (row[1], row[2]) for row in (await self.db.execute(q)).all()}

    async def exists_event_delivery_with_dedupe_prefix(
        self, event: str, prefix: str, since: datetime
    ) -> bool:
        """Có delivery của ``event`` tạo từ ``since`` mang khoá bắt đầu bằng ``prefix``."""
        q = (
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.event == event,
                NotificationDelivery.created_at >= since,
                NotificationDelivery.dedupe_key.startswith(prefix, autoescape=True),
            )
            .limit(1)
        )
        return (await self.db.execute(q)).scalar_one_or_none() is not None

    # -----------------------------------------------------------------
    # Dedup helpers (used by dispatcher to avoid inline SQL)
    # -----------------------------------------------------------------

    async def find_existing_user_ids_by_dedupe(
        self,
        user_ids: List[int],
        dedupe_key: str,
        channel: str,
    ) -> set:
        """Return set of user_ids that already have a delivery with same dedupe_key+channel."""
        if not user_ids or not dedupe_key:
            return set()
        result = await self.db.execute(
            select(NotificationDelivery.user_id).where(
                and_(
                    NotificationDelivery.user_id.in_(user_ids),
                    NotificationDelivery.dedupe_key == dedupe_key,
                    NotificationDelivery.channel == channel,
                )
            )
        )
        return {row[0] for row in result.fetchall()}

    async def exists_external_delivery(
        self,
        dedupe_key: str,
        channel: str,
        destination: str,
    ) -> bool:
        """Check if an external delivery with same dedupe_key+channel+destination exists."""
        result = await self.db.execute(
            select(NotificationDelivery.id)
            .where(
                NotificationDelivery.dedupe_key == dedupe_key,
                NotificationDelivery.channel == channel,
                NotificationDelivery.destination == destination,
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None
