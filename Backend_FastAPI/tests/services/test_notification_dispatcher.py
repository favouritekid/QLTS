# tests/services/test_notification_dispatcher.py
"""
Integration tests for notification dispatcher.

Verifies the full dispatch pipeline:
Resolver -> Preference Filter -> Template Rendering -> DB Persistence -> Side Effects
"""
import pytest
import json
from unittest.mock import AsyncMock, MagicMock
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.events import SystemEvents
from app.services.notification_dispatcher import dispatch


@pytest.mark.asyncio
@pytest.mark.integration
class TestNotificationDispatcher:
    """Integration tests for notification dispatcher using real database."""

    async def test_dispatch_end_to_end_success(
        self, 
        db: AsyncSession, 
        officer_user_in_db: dict,
        mocker
    ):
        """
        Test successful end-to-end dispatch.
        """
        # Arrange
        user_id = officer_user_in_db["id"]
        # Use UNIT_CREATED for success test
        event = SystemEvents.SYSTEM_ALERT
        
        # 1. Seed reusable template
        # FIX: Use ${} for string.Template compatibility
        template = models.NotificationTemplate(
            template_code="TPL_SUCCESS",
            name="Success Template",
            title_template="Unit Created: ${unit_name}",
            message_template="New unit ${unit_name} created.",
            template_type="system"
        )
        db.add(template)
        await db.commit()
        await db.refresh(template)
        
        # 2. Seed rule
        rule = models.NotificationRule(
            event=event.value,
            template_id=template.id,
            title_template=template.title_template,
            message_template=template.message_template,
            recipient_config={"resolver_type": "specific_users", "params": {}},
            enabled=True
        )
        db.add(rule)
        await db.flush()
        await db.refresh(rule)
        # Wave 4b: rules need at least one action for dispatch — the
        # legacy synthesize-from-`channels` fallback was removed with
        # the compat column.
        db.add(models.NotificationAction(
            rule_id=rule.id, step=1, channel="browser",
            content_mode="inherit_default",
        ))
        await db.commit()
        
        # 3. Mocks for NOTIFICATION 2.0 side effects
        mock_domain_emit = mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event", 
            new_callable=AsyncMock
        )
        # Mock _send_via_channel which returns (channel_name, result, error)
        # result should be an object with sent_count, failed_ids, etc.
        mock_result = MagicMock()
        mock_result.sent_count = 1
        mock_result.failed_ids = []
        mock_result.success = True
        
        mock_channel_send = mocker.patch(
            "app.services.notification_dispatcher._send_via_channel", 
            new_callable=AsyncMock,
            return_value=("browser", mock_result, None)
        )
        
        # Act
        payload = {"user_id": user_id, "unit_name": "Test Unit"}
        notification_ids, callback = await dispatch(db, event, payload)
        
        # Manually trigger the callback (as a real router would after commit)
        if callback:
            await callback()
        
        # Assert
        assert len(notification_ids) == 1
        
        # Verify persistence and rendering
        notification = await db.get(models.Notification, notification_ids[0])
        assert notification is not None
        assert notification.title == "Unit Created: Test Unit"
        assert "New unit Test Unit created." in notification.message
        
        # Verify side effects
        mock_domain_emit.assert_called_once()
        mock_channel_send.assert_called_once()

    async def test_dispatch_suppresses_when_is_self_action_condition_set(
        self,
        db: AsyncSession,
        officer_user_in_db: dict,
        clear_redis_keys,
        mocker,
    ):
        """v5: Admin can add condition ``is_self_action eq false`` on a
        rule so the officer who self-assigns a lead doesn't get spammed.

        The dispatcher injects ``is_self_action`` automatically when the
        payload carries both ``actor_id`` and ``officer_id``. Condition
        eval runs against this derived field and blocks the dispatch.
        """
        user_id = officer_user_in_db["id"]
        event = SystemEvents.SYSTEM_ALERT  # any user-class event with a rule

        rule = models.NotificationRule(
            event=event.value,
            title_template="Lead assigned",
            message_template="Should not arrive on self-assign",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            condition={"field": "is_self_action", "operator": "eq", "value": False},
            enabled=True,
        )
        db.add(rule)
        await db.flush()
        db.add(models.NotificationAction(
            rule_id=rule.id, step=1, channel="browser",
            content_mode="inherit_default",
        ))
        await db.commit()

        mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event",
            new_callable=AsyncMock,
        )
        send_mock = mocker.patch(
            "app.services.notification_dispatcher._send_via_channel",
            new_callable=AsyncMock,
            return_value=("browser", MagicMock(sent_count=0, failed_ids=[], success=True), None),
        )

        # actor == officer → dispatcher injects is_self_action=True →
        # condition (is_self_action eq false) is NOT met → rule does
        # not activate → no notification rows + no channel send.
        payload = {"user_id": user_id, "actor_id": user_id, "officer_id": user_id}
        notification_ids, callback = await dispatch(
            db, event, payload, dedupe_key="test_self_action_suppress",
        )
        if callback:
            await callback()

        assert notification_ids == [], (
            "Self-assign with is_self_action condition should block all notifications"
        )
        send_mock.assert_not_called()

    async def test_dispatch_passes_when_actor_differs_from_officer(
        self,
        db: AsyncSession,
        officer_user_in_db: dict,
        admin_user_in_db: dict,
        clear_redis_keys,
        mocker,
    ):
        """Different actor → ``is_self_action=False`` → condition met → notify."""
        user_id = officer_user_in_db["id"]
        actor_id = admin_user_in_db["id"]
        event = SystemEvents.SYSTEM_ALERT

        rule = models.NotificationRule(
            event=event.value,
            title_template="Lead assigned",
            message_template="Notify when actor differs",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            condition={"field": "is_self_action", "operator": "eq", "value": False},
            enabled=True,
        )
        db.add(rule)
        await db.flush()
        db.add(models.NotificationAction(
            rule_id=rule.id, step=1, channel="browser",
            content_mode="inherit_default",
        ))
        await db.commit()

        mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event",
            new_callable=AsyncMock,
        )
        mocker.patch(
            "app.services.notification_dispatcher._send_via_channel",
            new_callable=AsyncMock,
            return_value=("browser", MagicMock(sent_count=1, failed_ids=[], success=True), None),
        )

        payload = {"user_id": user_id, "actor_id": actor_id, "officer_id": user_id}
        notification_ids, callback = await dispatch(
            db, event, payload, dedupe_key="test_self_action_pass",
        )
        if callback:
            await callback()

        assert len(notification_ids) == 1, (
            "Recipient should still receive the notification when actor != officer"
        )

    async def test_dispatch_deduplication(
        self, 
        db: AsyncSession, 
        officer_user_in_db: dict,
        mocker
    ):
        """Should not create duplicate notifications if dedupe_key matches existing data."""
        # Arrange
        user_id = officer_user_in_db["id"]
        # Use UNIT_UPDATED for dedupe test
        event = SystemEvents.SYSTEM_ALERT
        dedupe_key = "unique_dedupe_123"
        
        # Seed Rule
        rule = models.NotificationRule(
            event=event.value,
            title_template="Dedupe Title",
            message_template="Dedupe Message",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            enabled=True
        )
        db.add(rule)
        
        # Create existing notification with SAME dedupe_key in 'data' JSON
        existing_notif = models.Notification(
            user_id=user_id,
            title="Earlier",
            message="Earlier",
            data={"dedupe_key": f"{dedupe_key}:step1"}
        )
        db.add(existing_notif)
        await db.commit()
        
        # Act
        payload = {"user_id": user_id, "dedupe_key": dedupe_key}
        # Pass dedupe_key to dispatch
        notification_ids, _ = await dispatch(db, event, payload, dedupe_key=dedupe_key)
        
        # Assert
        # Should be empty since it was deduplicated
        assert len(notification_ids) == 0

    async def test_dispatch_disabled_rule(
        self,
        db: AsyncSession,
        officer_user_in_db: dict
    ):
        """Should skip processing if rule is disabled (user-class event)."""
        # Arrange
        user_id = officer_user_in_db["id"]
        # PR1: Use a user-class event (not broadcast_only) to actually test disabled behavior
        event = SystemEvents.SYSTEM_ALERT

        rule = models.NotificationRule(
            event=event.value,
            title_template="Title",
            message_template="Message",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            enabled=False  # DISABLED
        )
        db.add(rule)
        await db.commit()

        # Act
        notification_ids, _ = await dispatch(db, event, {"user_id": user_id})

        # Assert — disabled rule means no DB rule loaded → fail-closed → empty
        assert len(notification_ids) == 0

    async def test_dispatch_disabled_database_rule_suppresses_registry_fallback(
        self,
        db: AsyncSession,
        officer_user_in_db: dict,
        mocker,
    ):
        """
        If a DB rule exists but is disabled, dispatch() must NOT create
        notifications — fail-closed behavior (no fallback, no registry).
        """
        user_id = officer_user_in_db["id"]
        event = SystemEvents.SYSTEM_ALERT

        # PR1: Disable any pre-existing enabled rules for this event (from sync/seed)
        from sqlalchemy import update
        await db.execute(
            update(models.NotificationRule)
            .where(models.NotificationRule.event == event.value)
            .values(enabled=False)
        )
        await db.commit()

        # Ensure a disabled rule exists
        from sqlalchemy import select as sa_select
        existing = await db.execute(
            sa_select(models.NotificationRule)
            .where(models.NotificationRule.event == event.value)
        )
        if not existing.scalar_one_or_none():
            rule = models.NotificationRule(
                event=event.value,
                title_template="Disabled",
                message_template="Disabled",
                recipient_config={"resolver_type": "specific_users", "params": {}},
                enabled=False,
            )
            db.add(rule)
            await db.commit()

        # Invalidate rule cache so disabled state is seen
        from app.services.notification_rule_loader import invalidate_rule_cache
        await invalidate_rule_cache(event.value)

        mock_domain_emit = mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event",
            new_callable=AsyncMock,
        )

        notification_ids, callback = await dispatch(
            db,
            event,
            {"user_id": user_id, "severity": "warning", "message": "Disabled rule should not dispatch"},
        )
        await db.commit()
        if callback:
            await callback()

        result = await db.execute(
            select(models.Notification).where(models.Notification.user_id == user_id)
        )

        assert notification_ids == []
        assert result.scalars().all() == []
        mock_domain_emit.assert_called_once()

    async def test_dispatch_preference_filtering(
        self, 
        db: AsyncSession, 
        officer_user_in_db: dict,
        mocker
    ):
        """Should respect user preferences during dispatch."""
        # Arrange
        user_id = officer_user_in_db["id"]
        # Use PROGRAM_CREATED for preference test
        event = SystemEvents.SYSTEM_ALERT
        
        # Disable browser notifications globally for this user
        pref = models.NotificationPreference(
            user_id=user_id,
            browser_enabled=False
        )
        db.add(pref)
        
        # Rule with browser channel
        rule = models.NotificationRule(
            event=event.value,
            title_template="Title",
            message_template="Message",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            enabled=True
        )
        db.add(rule)
        await db.commit()
        
        # Act
        notification_ids, _ = await dispatch(db, event, {"user_id": user_id})

        # Assert
        # Should be empty because preference filtered out the only channel
        assert len(notification_ids) == 0

    # =====================================================================
    # Phase 2 PR-B: only_channels filter (suspicious-login risk-gate)
    # =====================================================================

    async def _seed_browser_email_rule(self, db, event):
        """Seed an enabled rule with BOTH a browser and an email action."""
        rule = models.NotificationRule(
            event=event.value,
            title_template="T",
            message_template="M",
            recipient_config={"resolver_type": "specific_users", "params": {}},
            enabled=True,
        )
        db.add(rule)
        await db.flush()
        await db.refresh(rule)
        db.add(models.NotificationAction(
            rule_id=rule.id, step=1, channel="browser",
            content_mode="inherit_default",
        ))
        db.add(models.NotificationAction(
            rule_id=rule.id, step=2, channel="email",
            content_mode="inherit_default",
        ))
        await db.commit()
        from app.services.notification_rule_loader import invalidate_rule_cache
        await invalidate_rule_cache(event.value)

    async def _delivery_channels(self, db, event):
        result = await db.execute(
            select(models.NotificationDelivery.channel)
            .where(models.NotificationDelivery.event == event.value)
        )
        return set(result.scalars().all())

    async def test_only_channels_browser_filters_out_email(
        self, db: AsyncSession, officer_user_in_db: dict, clear_redis_keys, mocker
    ):
        """only_channels=['browser'] drops the email action entirely — only
        a browser delivery row is created, and the email worker is never
        enqueued."""
        user_id = officer_user_in_db["id"]
        event = SystemEvents.SYSTEM_ALERT
        await self._seed_browser_email_rule(db, event)

        mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event",
            new_callable=AsyncMock,
        )
        mocker.patch(
            "app.services.notification_dispatcher._send_via_channel",
            new_callable=AsyncMock,
            return_value=("browser", MagicMock(sent_count=1, failed_ids=[], success=True), None),
        )
        enqueue = mocker.patch(
            "app.tasks.delivery_tasks.execute_notification_delivery.apply_async"
        )

        ids, cb = await dispatch(
            db, event,
            {"user_id": user_id, "severity": "warning", "message": "x"},
            only_channels=["browser"],
        )
        if cb:
            await cb()
        await db.commit()

        channels = await self._delivery_channels(db, event)
        assert channels == {"browser"}, (
            f"only_channels=['browser'] must drop email; got delivery channels {channels}"
        )
        enqueue.assert_not_called()  # email action filtered → no worker enqueue

    async def test_default_none_dispatches_all_channels(
        self, db: AsyncSession, officer_user_in_db: dict, clear_redis_keys, mocker
    ):
        """Regression: without only_channels, BOTH browser and email actions
        produce delivery rows (default behaviour unchanged)."""
        user_id = officer_user_in_db["id"]
        event = SystemEvents.SYSTEM_ALERT
        await self._seed_browser_email_rule(db, event)

        mocker.patch(
            "app.services.notification_dispatcher._emit_domain_event",
            new_callable=AsyncMock,
        )
        mocker.patch(
            "app.services.notification_dispatcher._send_via_channel",
            new_callable=AsyncMock,
            return_value=("browser", MagicMock(sent_count=1, failed_ids=[], success=True), None),
        )
        mocker.patch(
            "app.tasks.delivery_tasks.execute_notification_delivery.apply_async"
        )

        ids, cb = await dispatch(
            db, event,
            {"user_id": user_id, "severity": "warning", "message": "x"},
        )
        if cb:
            await cb()
        await db.commit()

        channels = await self._delivery_channels(db, event)
        assert {"browser", "email"} <= channels, (
            f"default (only_channels=None) must dispatch all channels; got {channels}"
        )

    async def test_only_channels_typo_raises_value_error(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """A typo'd channel raises ValueError up front — it must NOT silently
        filter everything out (which would swallow the notification)."""
        with pytest.raises(ValueError):
            await dispatch(
                db, SystemEvents.SYSTEM_ALERT,
                {"user_id": officer_user_in_db["id"]},
                only_channels=["brower"],  # typo
            )

    async def test_only_channels_empty_raises_value_error(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """An empty list is rejected (deliberate raise, not no-op) so an
        accidental [] can't silently drop a security notification."""
        with pytest.raises(ValueError):
            await dispatch(
                db, SystemEvents.SYSTEM_ALERT,
                {"user_id": officer_user_in_db["id"]},
                only_channels=[],
            )


# =============================================================================
# H1 (gói "Cán bộ và CTV", 10-12-2026) — cờ catalog ở dispatcher: ``domain_emit=False`` chặn MỌI domain emit; khoá người
# nhận hỏng ⇒ tập rỗng + ERROR; ``safe_dispatch`` mất tin ghi đúng mức (S4 bản 3)
# =============================================================================


async def _h1_bo_ghi_socket(monkeypatch) -> list:
    import app.socket_manager as sm

    phat: list = []

    async def _ghi(*args, **kwargs):
        phat.append((args, kwargs))

    monkeypatch.setattr(sm.sio, "emit", _ghi)
    return phat


@pytest.mark.asyncio
class TestH1CoCatalogODispatcher:

    @pytest.mark.parametrize("scoped", [True, False], ids=["phat_theo_phong", "phat_toan_cuc"])
    async def test_domain_emit_false_khong_phat_o_ca_hai_che_do(self, monkeypatch, scoped):
        from app.config import settings
        from app.services.notification_dispatcher import _emit_domain_event

        phat = await _h1_bo_ghi_socket(monkeypatch)
        monkeypatch.setattr(settings, "SOCKET_SCOPED_EMIT", scoped)
        await _emit_domain_event(
            SystemEvents.CTV_PROPOSED, {"collaborator_id": 1, "collaborator_name": "Thử"}, rooms=["user_room_1", "unit_1"],
        )
        assert phat == [], f"ctv_proposed vẫn phát domain event: {phat}"

    async def test_doi_chung_su_kien_khac_van_phat(self, monkeypatch):
        from app.config import settings
        from app.services.notification_dispatcher import _emit_domain_event

        phat = await _h1_bo_ghi_socket(monkeypatch)
        monkeypatch.setattr(settings, "SOCKET_SCOPED_EMIT", True)
        await _emit_domain_event(SystemEvents.LEAD_CREATED, {"lead_id": 1}, rooms=["user_room_1"])
        assert len(phat) == 1, "tiền đề: bộ ghi bắt được lời phát của sự kiện không mang cờ"

    async def test_khoa_nguoi_nhan_khong_dang_ky_la_tap_rong(self):
        from app.services.notification_dispatcher import _resolve_recipient_guard

        assert await _resolve_recipient_guard(
            None, "h1_resolver_khong_ton_tai", {"unit_id": 1}, SystemEvents.CTV_PROPOSED
        ) == frozenset()

    async def test_khoa_nguoi_nhan_nem_loi_la_tap_rong(self, monkeypatch):
        from app.services import notification_resolvers
        from app.services.notification_dispatcher import _resolve_recipient_guard

        class _Hong(notification_resolvers.BaseResolver):
            async def resolve_users(self, db, payload):
                raise RuntimeError("h1 hỏng")

        monkeypatch.setitem(notification_resolvers.RESOLVER_REGISTRY, "h1_resolver_hong", _Hong())
        assert await _resolve_recipient_guard(
            None, "h1_resolver_hong", {"unit_id": 1}, SystemEvents.CTV_PROPOSED
        ) == frozenset()

    async def test_khoa_nguoi_nhan_hong_ghi_log_error(self):
        import structlog

        from app.services.notification_dispatcher import _resolve_recipient_guard

        with structlog.testing.capture_logs() as dong:
            await _resolve_recipient_guard(None, "h1_resolver_khong_ton_tai", {"unit_id": 1}, SystemEvents.CTV_PROPOSED)
        assert [d.get("log_level") for d in dong if d.get("guard") == "h1_resolver_khong_ton_tai"] == ["error"]

    @pytest.mark.parametrize("muc", ["warning", "error"])
    async def test_safe_dispatch_mat_tin_ghi_dung_muc(self, monkeypatch, muc):
        import structlog

        import app.services.notification_dispatcher as nd

        async def _hong(*args, **kwargs):
            raise RuntimeError("h1 dispatch hỏng")

        monkeypatch.setattr(nd, "dispatch", _hong)
        with structlog.testing.capture_logs() as dong:
            ids = await nd.safe_dispatch(db=AsyncMock(), event=SystemEvents.CTV_PROPOSED, payload={}, loss_log_level=muc)
        assert ids == []
        assert [d.get("log_level") for d in dong if d.get("event") == "Notification dispatch failed (non-critical)"] == [muc]

    async def test_safe_dispatch_mat_tin_ngoai_csdl_khong_ghi_chu_loi(self, monkeypatch):
        # Lượt 3 (Codex H-3 / H-7): ngoại lệ NGOÀI CSDL ném TRONG ``dispatch`` thật (bước nạp luật) mang họ tên GIẢ trong chữ
        # của nó. Dòng mất tin của ``safe_dispatch`` giữ ``event_type`` / ``dedupe_key`` / ``error_type`` nhưng KHÔNG được mang
        # chữ ngoại lệ — ``chu_loi_an_toan`` (bản lượt 2) giữ nguyên chữ loại lỗi này nên họ tên lọt vào log.
        import structlog

        import app.services.notification_dispatcher as nd

        chu_gia = "F3H1 Nguoi Gia 777001"
        da_nem: list = []

        async def _nap_luat_no(db, event):
            da_nem.append(event)
            raise RuntimeError(f"không dựng được tin cho {chu_gia}")

        monkeypatch.setattr(nd, "get_rule_for_event", _nap_luat_no)
        with structlog.testing.capture_logs() as dong:
            ids = await nd.safe_dispatch(
                db=AsyncMock(), event=SystemEvents.CTV_PROPOSED, payload={"collaborator_id": 42, "unit_id": 1},
                dedupe_key="ctv_proposed:42", loss_log_level="error",
            )
        assert ids == [] and da_nem == [SystemEvents.CTV_PROPOSED], "tiền đề: ngoại lệ phải nổ trong dispatch thật"
        mat = [(d.get("log_level"), d.get("event_type"), d.get("dedupe_key"), d.get("error_type")) for d in dong
               if d.get("event") == "Notification dispatch failed (non-critical)"]
        assert mat == [("error", "ctv_proposed", "ctv_proposed:42", "RuntimeError")], (
            f"tiền đề: đúng một dòng mất tin mang event_type / dedupe_key / error_type — {mat}"
        )
        lo = [d.get("event") for d in dong if chu_gia in repr(d) or "Nguoi Gia" in repr(d)]
        assert lo == [], f"chữ của ngoại lệ ngoài CSDL (họ tên giả) lọt vào log ở các dòng: {lo}"

    async def test_safe_dispatch_tu_choi_muc_log_la(self):
        from app.services.notification_dispatcher import safe_dispatch

        with pytest.raises(ValueError):
            await safe_dispatch(db=AsyncMock(), event=SystemEvents.CTV_PROPOSED, payload={}, loss_log_level="info")
