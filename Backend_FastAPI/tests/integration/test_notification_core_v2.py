# tests/integration/test_notification_core_v2.py
"""
Integration tests for Notification Core v2 — Tasks 1.1–1.6 acceptance coverage.

Covers:
- Per-channel preference filtering (Task 1.5)
  - Disabling email does not suppress browser
  - Disabling browser does not suppress email
  - zalo_enabled=false suppresses zalo channel
  - Mixed users with different channel preferences
- Metadata API canonical channels (Task 1.2)
  - /notification-rules/metadata returns canonical channels only
  - No "socket" in metadata response
- Event metadata defaults (Task 1.1/1.3)
  - All events default to "browser" not "socket"
- Deprecation warnings (Task 1.6)
  - create_notification() emits DeprecationWarning
  - execute_notification_workflow() emits DeprecationWarning
- Dispatcher contract
  - dispatch() returns (notification_ids, callback)
  - Inbox rows only created for browser-eligible users
  - Channel delivery uses per-channel recipient lists
"""
import warnings
import pytest
from datetime import time
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.events import SystemEvents
from app.core.event_catalog import EVENT_CATALOG  # Wave 2: replaces EVENT_METADATA_REGISTRY
from app.core.event_groups import NotificationChannel, DEFAULT_GROUP_CHANNELS
from app.services.notification_dispatcher import dispatch
from app.services.notification_preference_service import (
    filter_users_by_group,
    should_send_notification,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


# =============================================================================
# PER-CHANNEL PREFERENCE FILTERING (Task 1.5)
# =============================================================================

class TestPerChannelPreferenceFiltering:
    """
    Verify that disabling one channel does not suppress others.
    This was the core bug fixed in Task 1.5.
    """

    async def test_disable_email_keeps_browser(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """User disables email → still receives browser notifications."""
        user_id = officer_user_in_db["id"]

        pref = models.NotificationPreference(
            user_id=user_id,
            browser_enabled=True,
            email_enabled=False,
        )
        db.add(pref)
        await db.commit()

        browser_result = await filter_users_by_group(db, [user_id], "lead", "browser")
        email_result = await filter_users_by_group(db, [user_id], "lead", "email")

        assert browser_result == [user_id], "Browser should NOT be suppressed"
        assert email_result == [], "Email should be suppressed"

    async def test_disable_browser_keeps_email(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """User disables browser → still receives email notifications."""
        user_id = officer_user_in_db["id"]

        pref = models.NotificationPreference(
            user_id=user_id,
            browser_enabled=False,
            email_enabled=True,
        )
        db.add(pref)
        await db.commit()

        browser_result = await filter_users_by_group(db, [user_id], "lead", "browser")
        email_result = await filter_users_by_group(db, [user_id], "lead", "email")

        assert browser_result == [], "Browser should be suppressed"
        assert email_result == [user_id], "Email should NOT be suppressed"

    async def test_zalo_disabled_by_default(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """zalo_enabled defaults to False → user filtered out for zalo channel."""
        user_id = officer_user_in_db["id"]

        # Default preference (no zalo_enabled set → defaults False)
        pref = models.NotificationPreference(
            user_id=user_id,
            browser_enabled=True,
            email_enabled=True,
        )
        db.add(pref)
        await db.commit()

        zalo_result = await filter_users_by_group(db, [user_id], "lead", "zalo")

        assert zalo_result == [], "Zalo should be suppressed when zalo_enabled=False (default)"

    async def test_zalo_enabled_passes_filter(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """zalo_enabled=True + per-group zalo opt-in → user passes filter.

        v5 Finding 1: ``get_group_preference`` now falls back to
        ``DEFAULT_GROUP_CHANNELS`` (ZALO=False everywhere) instead of
        hardcoded True. Passing the filter now requires BOTH the global
        zalo_enabled toggle AND an explicit per-group opt-in — matching
        what the UI surfaces and preventing silent broadcasts.
        """
        user_id = officer_user_in_db["id"]

        pref = models.NotificationPreference(
            user_id=user_id,
            browser_enabled=True,
            email_enabled=True,
            zalo_enabled=True,
            type_preferences={"lead": {"zalo": True}},
        )
        db.add(pref)
        await db.commit()

        zalo_result = await filter_users_by_group(db, [user_id], "lead", "zalo")

        assert zalo_result == [user_id], "Zalo should pass when zalo_enabled=True + per-group opt-in"

    async def test_mixed_users_per_channel(
        self, db: AsyncSession, officer_user_in_db: dict, admin_user_in_db: dict
    ):
        """
        Two users with different preferences:
        - Officer: browser=True, email=False, zalo=False
        - Admin: browser=False, email=True, zalo=True (with per-group opt-in)

        Each channel should only include eligible users.

        v5 Finding 1: zalo now requires explicit per-group opt-in via
        ``type_preferences`` because ``DEFAULT_GROUP_CHANNELS[LEAD][ZALO]=False``.
        """
        officer_id = officer_user_in_db["id"]
        admin_id = admin_user_in_db["id"]

        p1 = models.NotificationPreference(
            user_id=officer_id,
            browser_enabled=True,
            email_enabled=False,
            zalo_enabled=False,
        )
        p2 = models.NotificationPreference(
            user_id=admin_id,
            browser_enabled=False,
            email_enabled=True,
            zalo_enabled=True,
            type_preferences={"lead": {"zalo": True}},
        )
        db.add_all([p1, p2])
        await db.commit()

        both_ids = [officer_id, admin_id]

        browser_result = await filter_users_by_group(db, both_ids, "lead", "browser")
        email_result = await filter_users_by_group(db, both_ids, "lead", "email")
        zalo_result = await filter_users_by_group(db, both_ids, "lead", "zalo")

        assert browser_result == [officer_id], "Only officer has browser enabled"
        assert email_result == [admin_id], "Only admin has email enabled"
        assert zalo_result == [admin_id], "Only admin has zalo enabled (with per-group opt-in)"

    async def test_should_send_notification_includes_allow_zalo(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """should_send_notification() must return allow_zalo flag."""
        user_id = officer_user_in_db["id"]

        pref = models.NotificationPreference(
            user_id=user_id,
            zalo_enabled=True,
        )
        db.add(pref)
        await db.commit()

        result = await should_send_notification(db, user_id, "info")

        assert "allow_zalo" in result, "Result must contain allow_zalo key"
        assert result["allow_zalo"] is True

    async def test_should_send_notification_zalo_default_false(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """allow_zalo must be False when zalo_enabled not set."""
        user_id = officer_user_in_db["id"]

        # No preference record → getattr defaults to False
        result = await should_send_notification(db, user_id, "info")

        assert result["allow_zalo"] is False


# =============================================================================
# DISPATCHER PER-CHANNEL INTEGRATION (Task 1.5)
# =============================================================================

class TestDispatcherPerChannelIntegration:
    """
    Integration tests: dispatch() creates inbox rows only for
    browser-eligible users, not for all recipients.
    """

    async def test_dispatch_email_only_user_creates_delivery_without_inbox_row(
        self,
        db: AsyncSession,
        admin_user: models.User,
        officer_user: models.User,
        seeded_dependencies: dict,
    ):
        """
        User with browser_enabled=False but email_enabled=True should still
        get an email delivery, but should NOT get an inbox Notification row.
        Dispatch should succeed and the email channel should have this user.
        """
        pref = models.NotificationPreference(
            user_id=officer_user.id,
            browser_enabled=False,
            email_enabled=True,
        )
        db.add(pref)
        await db.commit()

        lead = models.Lead(
            full_name="Email Only Test",
            phone="0909777888",
            source="test",
            unit_id=seeded_dependencies["unit_id"],
            consultation_status_id=seeded_dependencies["initial_status_id"],
            pipeline_stage_id=seeded_dependencies["stage_id"],
            assigned_officer_id=officer_user.id,
        )
        db.add(lead)
        await db.commit()
        await db.refresh(lead)

        with (
            patch(
                "app.services.notification_dispatcher.safe_redis_exists",
                AsyncMock(return_value=False),
            ),
            # Gói D D2 (R109): hạn mức theo người là MỘT script (``_notification_rate_limited``) — vá chính hàm ấy.
            patch(
                "app.services.notification_dispatcher._notification_rate_limited",
                AsyncMock(return_value=False),
            ),
            patch(
                "app.services.notification_dispatcher.safe_redis_set",
                AsyncMock(return_value=True),
            ),
        ):
            result, callback = await dispatch(
                db=db,
                event=SystemEvents.LEAD_ASSIGNED,
                payload={
                    "lead_id": lead.id,
                    "lead_name": lead.full_name,
                    "officer_id": officer_user.id,
                    "actor_id": admin_user.id,
                },
            )
        await db.commit()

        # Inbox Notification rows are browser-only.
        notif_stmt = select(models.Notification).where(
            models.Notification.user_id == officer_user.id
        )
        notif_result = await db.execute(notif_stmt)
        notifications = notif_result.scalars().all()

        email_delivery_stmt = select(models.NotificationDelivery).where(
            models.NotificationDelivery.user_id == officer_user.id,
            models.NotificationDelivery.channel == "email",
        )
        email_delivery_result = await db.execute(email_delivery_stmt)
        email_deliveries = email_delivery_result.scalars().all()

        browser_delivery_stmt = select(models.NotificationDelivery).where(
            models.NotificationDelivery.user_id == officer_user.id,
            models.NotificationDelivery.channel == "browser",
        )
        browser_delivery_result = await db.execute(browser_delivery_stmt)
        browser_deliveries = browser_delivery_result.scalars().all()

        assert len(notifications) == 0, (
            "Email-only user should not get browser inbox rows"
        )
        assert len(email_deliveries) >= 1, (
            "Email-only user should still get an email delivery row"
        )
        assert len(browser_deliveries) == 0, (
            "Email-only user should not get browser delivery rows"
        )
        assert result == [], "dispatch should return no inbox notification IDs"

    async def test_dispatch_no_notification_when_all_channels_disabled(
        self,
        db: AsyncSession,
        admin_user: models.User,
        officer_user: models.User,
        seeded_dependencies: dict,
    ):
        """
        User with ALL channels disabled should NOT get any Notification row.
        """
        pref = models.NotificationPreference(
            user_id=officer_user.id,
            browser_enabled=False,
            email_enabled=False,
            zalo_enabled=False,
        )
        db.add(pref)
        await db.commit()

        lead = models.Lead(
            full_name="All Off Test",
            phone="0909777999",
            source="test",
            unit_id=seeded_dependencies["unit_id"],
            consultation_status_id=seeded_dependencies["initial_status_id"],
            pipeline_stage_id=seeded_dependencies["stage_id"],
            assigned_officer_id=officer_user.id,
        )
        db.add(lead)
        await db.commit()
        await db.refresh(lead)

        result, callback = await dispatch(
            db=db,
            event=SystemEvents.LEAD_ASSIGNED,
            payload={
                "lead_id": lead.id,
                "lead_name": lead.full_name,
                "officer_id": officer_user.id,
                "actor_id": admin_user.id,
            },
        )
        await db.commit()

        stmt = select(models.Notification).where(
            models.Notification.user_id == officer_user.id
        )
        query_result = await db.execute(stmt)
        notifications = query_result.scalars().all()

        assert len(notifications) == 0, (
            "All-channels-disabled user should NOT get Notification row"
        )


# =============================================================================
# METADATA API — CANONICAL CHANNELS (Task 1.2)
# =============================================================================

class TestMetadataCanonicalChannels:
    """Verify metadata sources only use canonical channel values.

    All tests below are ``async def`` even though their bodies have no
    I/O — module-level ``pytestmark`` applies ``@pytest.mark.asyncio``
    to every test in this file, so a sync def emits the
    "marked with asyncio but is not async" PytestWarning. Adding the
    async keyword satisfies the marker without changing semantics.
    """

    async def test_event_metadata_defaults_are_browser_not_socket(self):
        """Every event's default_channels must use 'browser', never 'socket'."""
        for event, metadata in EVENT_CATALOG.items():
            for ch in metadata.default_channels:
                assert ch != "socket", (
                    f"Event {event.value} still has 'socket' in default_channels: "
                    f"{metadata.default_channels}"
                )
                assert ch in ("browser", "email", "zalo", "sms"), (
                    f"Event {event.value} has unknown channel '{ch}'"
                )

    async def test_registered_events_have_canonical_channels(self):
        """Every event in the catalog must use canonical channels only."""
        for event, metadata in EVENT_CATALOG.items():
            for ch in metadata.default_channels:
                assert ch in ("browser", "email", "zalo", "sms"), (
                    f"Event {event.value} has non-canonical channel '{ch}'"
                )

    async def test_notification_channel_enum_has_zalo(self):
        """NotificationChannel enum must include ZALO."""
        assert hasattr(NotificationChannel, "ZALO")
        assert NotificationChannel.ZALO.value == "zalo"

    async def test_default_group_channels_include_zalo(self):
        """Every event group must have ZALO in its default channel config."""
        for group, channels in DEFAULT_GROUP_CHANNELS.items():
            assert NotificationChannel.ZALO in channels, (
                f"Group {group.value} missing ZALO in DEFAULT_GROUP_CHANNELS"
            )
            # Zalo must default to False
            assert channels[NotificationChannel.ZALO] is False, (
                f"Group {group.value} has ZALO defaulting to True — must be False"
            )

    async def test_payment_verified_in_metadata(self):
        """PAYMENT_VERIFIED event must exist in the catalog."""
        assert SystemEvents.PAYMENT_VERIFIED in EVENT_CATALOG
        metadata = EVENT_CATALOG[SystemEvents.PAYMENT_VERIFIED]
        assert metadata.category == "finance"
        assert "browser" in metadata.default_channels

    @pytest.mark.asyncio
    async def test_metadata_api_exposes_only_wizard_safe_internal_resolvers(
        self, db: AsyncSession,
    ):
        """Metadata API should hide unsupported nested resolvers from the wizard."""
        from types import SimpleNamespace
        from app.routers.notification_rules import get_notification_metadata

        response = await get_notification_metadata.__wrapped__(
            request=None,
            current_admin=SimpleNamespace(id=1),
            db=db,
        )
        resolver_types = {item["value"] for item in response["resolver_types"]}

        assert "collaborator_user" in resolver_types
        assert "actor_excluded" not in resolver_types
        assert "composite" not in resolver_types


# =============================================================================
# SCHEMA VALIDATION — REJECT SOCKET ON WRITE (Task 1.2)
# =============================================================================

class TestSchemaRejectSocket:
    """Pydantic schemas must normalize or reject legacy 'socket' appropriately.

    Wave 4b (2026-04-21): the rule-level `channels` field was removed
    from NotificationRule(Create|Update) schemas, so the rule-level
    accept/normalize tests were dropped. Action-level + template-level
    rejection coverage retained — those are the surviving guard rails.
    """

    # ``async def`` is intentional even though the body has no I/O —
    # module-level ``pytestmark`` applies ``@pytest.mark.asyncio`` to
    # every test in this file, so a sync def emits the
    # "marked with asyncio but is not async" PytestWarning. Adding the
    # async keyword satisfies the marker without changing semantics.
    async def test_action_create_rejects_socket(self):
        """NotificationActionCreate must reject channel='socket'."""
        from app.schemas.notification import NotificationActionCreate
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="deprecated"):
            NotificationActionCreate(channel="socket")

    async def test_template_create_rejects_socket(self):
        """NotificationTemplateCreate must reject supported_channels with 'socket'."""
        from app.schemas.notification import NotificationTemplateCreate
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="deprecated"):
            NotificationTemplateCreate(
                name="Test",
                template_code="TPL_TEST",
                title_template="Test",
                message_template="Test",
                supported_channels=["socket"],
            )


# =============================================================================
# DEPRECATION WARNINGS (Task 1.6)
# =============================================================================

class TestDeprecationWarnings:
    """Verify deprecated functions emit warnings."""

    async def test_create_notification_emits_warning(
        self, db: AsyncSession, officer_user_in_db: dict
    ):
        """create_notification() must emit DeprecationWarning."""
        from app.services.notification_service import create_notification

        user_id = officer_user_in_db["id"]

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            await create_notification(
                db=db,
                user_id=user_id,
                title="Deprecation Test",
                message="Testing deprecation warning",
            )
            await db.commit()

            deprecation_warnings = [
                x for x in w if issubclass(x.category, DeprecationWarning)
            ]
            assert len(deprecation_warnings) >= 1, (
                "create_notification() must emit DeprecationWarning"
            )
            assert "deprecated" in str(deprecation_warnings[0].message).lower()


# =============================================================================
# NORMALIZER EDGE CASES (Task 1.1 supplement)
# =============================================================================

class TestNormalizerEdgeCases:
    """Additional edge cases for channel normalization not in unit tests.

    Wave 4b (2026-04-21): the rule-level `channels` dedup test was
    dropped together with the rule-level `channels` schema field. The
    template-level default check below remains relevant.
    """

    # See note in TestSchemaRejectSocket above — async def is intentional.
    async def test_template_default_is_browser(self):
        """Template schema default supported_channels is ['browser'] not ['socket']."""
        from app.schemas.notification import NotificationTemplateBase

        template = NotificationTemplateBase(
            name="Test",
            template_code="TPL_TEST",
            title_template="t",
            message_template="m",
        )
        assert template.supported_channels == ["browser"]


# =============================================================================
# DISPATCH BỎ QUA NGƯỜI VƯỢT HẠN MỨC THÔNG BÁO / GIỜ (gói P6, nợ D2-c — Codex K4)
# =============================================================================
#
# Trước gói này KHÔNG ca nào chứng minh ``dispatch()`` thật sự bỏ qua người vượt hạn mức: mọi ca dispatch vá chính
# ``_notification_rate_limited`` thành ``False`` (``test_condition_dispatch`` / ``test_per_action_dispatch`` / các ca ở trên),
# còn ``_notification_rate_limited`` chỉ được gọi TRỰC TIẾP ở ``test_auth_security_hardening`` (D2-10 / D2-10b). Xoá nhánh
# ``if await _notification_rate_limited(uid): continue`` ở ``dispatch`` thì cả hai nhóm vẫn xanh.
#
# Hai ca dưới đây KHÔNG vá hàm hạn mức: bộ đếm ``notif:rate:{uid}`` là khoá THẬT trên FakeRedis dùng chung (script cửa sổ cố
# định ``redis_fixed_window_incr_or_raise``), gài sẵn một giá trị rồi cho ``dispatch()`` thật chạy. Chỉ cooldown
# (``safe_redis_set``) được vá để ca không phụ thuộc đồng hồ. Hai ca đối xứng nhau — ca "đối chứng" đứng sát ngưỡng dưới
# (đếm == hạn mức, KHÔNG vượt, vì phép so là ``>``) và PHẢI gửi — nên ca "vượt" không thể xanh vì một bộ lọc khác.
class TestDispatchBoQuaNguoiVuotHanMucThongBao:
    @pytest.fixture
    def redis_breaker_sach(self):
        """Cầu dao Redis (singleton, sống qua các ca của cùng tiến trình) về CLOSED trước ca: một cầu dao đang MỞ làm script đếm
        ném ``RedisUnavailableError`` ⇒ ``_notification_rate_limited`` trả ``False`` (vẫn gửi, R109) ⇒ ca 'vượt' đỏ vì lý do sai.
        Cùng công thức ``_reset_redis_breaker`` ở ``tests/services/test_auth_security_hardening.py`` (không nhập tệp ấy: nó kéo
        theo cả mô-đun xác thực vào lát này)."""
        from app import database as db_module

        def _dong():
            breaker = db_module.redis_breaker
            breaker.close()
            breaker._state_storage.reset_counter()
            breaker._state_storage.opened_at = None

        _dong()
        yield
        _dong()

    @staticmethod
    async def _phat(db, admin_user, officer_user, seeded_dependencies, test_redis_client, *, dem_san: int):
        """Gài ``notif:rate:{officer}`` = ``dem_san`` rồi ``dispatch`` LEAD_ASSIGNED thật (người nhận chỉ bật email, để có hàng
        giao ``email`` mà không có hàng hộp thư). Trả ``(kết quả dispatch, các hàng giao email của cán bộ, bộ đếm sau)``."""
        db.add(models.NotificationPreference(user_id=officer_user.id, browser_enabled=False, email_enabled=True))
        await db.commit()
        lead = models.Lead(
            full_name="Han Muc Thong Bao",
            phone="0909111222",
            source="test",
            unit_id=seeded_dependencies["unit_id"],
            consultation_status_id=seeded_dependencies["initial_status_id"],
            pipeline_stage_id=seeded_dependencies["stage_id"],
            assigned_officer_id=officer_user.id,
        )
        db.add(lead)
        await db.commit()
        await db.refresh(lead)

        khoa = f"notif:rate:{officer_user.id}"
        await test_redis_client.set(khoa, str(dem_san), ex=3600)
        with (
            patch("app.services.notification_dispatcher.safe_redis_exists", AsyncMock(return_value=False)),
            patch("app.services.notification_dispatcher.safe_redis_set", AsyncMock(return_value=True)),
        ):
            ket_qua, _callback = await dispatch(
                db=db,
                event=SystemEvents.LEAD_ASSIGNED,
                payload={
                    "lead_id": lead.id,
                    "lead_name": lead.full_name,
                    "officer_id": officer_user.id,
                    "actor_id": admin_user.id,
                },
            )
        await db.commit()
        hang_email = (
            await db.execute(
                select(models.NotificationDelivery).where(
                    models.NotificationDelivery.user_id == officer_user.id,
                    models.NotificationDelivery.channel == "email",
                )
            )
        ).scalars().all()
        return ket_qua, hang_email, int(await test_redis_client.get(khoa))

    async def test_nguoi_vuot_han_muc_bi_dispatch_bo_qua(
        self, db, admin_user, officer_user, seeded_dependencies, clear_redis_keys, test_redis_client, redis_breaker_sach
    ):
        """Đã đủ hạn mức / giờ ⇒ lần này vượt (đếm ``hạn mức + 1``) ⇒ ``dispatch`` KHÔNG tạo hàng giao nào cho người ấy."""
        from app.config import settings

        han_muc = settings.NOTIFICATION_RATE_LIMIT_PER_HOUR
        ket_qua, hang_email, dem_sau = await self._phat(
            db, admin_user, officer_user, seeded_dependencies, test_redis_client, dem_san=han_muc
        )

        assert dem_sau == han_muc + 1, "tiền đề: bộ đếm THẬT đã chạy một lần (nếu không, ca này không đo hạn mức)"
        assert ket_qua == []
        assert hang_email == [], "người vượt hạn mức vẫn nhận thông báo — nhánh bỏ qua trong dispatch() đã mất"

    async def test_nguoi_sat_han_muc_van_nhan_doi_chung(
        self, db, admin_user, officer_user, seeded_dependencies, clear_redis_keys, test_redis_client, redis_breaker_sach
    ):
        """Đối chứng: đếm sau lần này == hạn mức (KHÔNG vượt, phép so là ``>``) ⇒ vẫn có hàng giao email. Ca này cũng đỏ nếu
        ``>`` bị đổi thành ``>=`` (lệch một đơn vị ở ngưỡng)."""
        from app.config import settings

        han_muc = settings.NOTIFICATION_RATE_LIMIT_PER_HOUR
        _ket_qua, hang_email, dem_sau = await self._phat(
            db, admin_user, officer_user, seeded_dependencies, test_redis_client, dem_san=han_muc - 1
        )

        assert dem_sau == han_muc, "tiền đề: bộ đếm THẬT đã chạy một lần"
        assert len(hang_email) >= 1, "người CHƯA vượt hạn mức mà không nhận thông báo — ca 'vượt' có thể xanh vì lý do khác"
