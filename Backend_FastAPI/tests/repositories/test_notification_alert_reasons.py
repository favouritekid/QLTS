"""Cảnh báo tin hỏng nói rõ kênh và mã lỗi mà không lộ dữ liệu trong câu lỗi.

Phần quy đổi là hàm thuần; phần truy vấn và điểm lưu chạy trên CSDL thật.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.notification_delivery_repository import (
    NotificationDeliveryRepository,
)
from app.services import notification_alert_service as alerts
from app.services.notification_failure_reason import (
    EMAIL_REFUSED_REASON,
    UNKNOWN_REASON,
    classify_failure_reason,
)

FAKE_PHONE = "0900000000"


def _delivery(channel, reason, *, status="failed", event="lead_assigned", age_minutes=0):
    return models.NotificationDelivery(
        event=event,
        channel=channel,
        recipient_kind="internal",
        status=status,
        error_reason=reason,
        created_at=datetime.now(timezone.utc) - timedelta(minutes=age_minutes),
    )


@pytest.mark.unit
class TestQuyDoiLyDo:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Zalo error -216: provider_error", "Zalo error -216"),
            ("max_retries_exceeded (3): Zalo error -124: provider_error", "Zalo error -124"),
            ("Zalo callback error -201: provider_error", "Zalo callback error -201"),
            ("Zalo Bot error -998: transport", "Zalo Bot error -998"),
            ("Zalo Bot error no_zalo_bot_link: provider_error", "no_zalo_bot_link"),
            ("SMTPRecipientsRefused[smtp_code=550,554] delivery=7", "smtp_code=550"),
            ("Unexpected error: SMTPDataError[smtp_code=451]", "smtp_code=451"),
            ("Unexpected error: ValueError", "unexpected_error"),
            ("quota_exhausted", "quota_exhausted"),
            ("quota_exhausted_max_retries (5)", "quota_exhausted"),
            ("circuit_breaker_open_max_retries (5)", "circuit_breaker_open"),
            ("reconcile: queued_stale_max_retries", "queued_stale_max_retries"),
            ("max_retries_exceeded (5): delivery_failed", "delivery_failed"),
            ("no_zalo_bot_link", "no_zalo_bot_link"),
            ("empty_text", "empty_text"),
            ("consent_not_granted", "consent_not_granted"),
            ("channel_not_implemented", "channel_not_implemented"),
            ("execute_delivery_not_supported", "execute_delivery_not_supported"),
            ("EmailService.send_delivery_email returned False", EMAIL_REFUSED_REASON),
            (
                "max_retries_exceeded (5): EmailService.send_delivery_email returned False",
                EMAIL_REFUSED_REASON,
            ),
            ("User 12 has no email", "no_email"),
            ("User 12 not found", "user_not_found"),
            ("No valid phone number for Zalo delivery", "no_phone"),
        ],
    )
    def test_cau_loi_that_quy_ve_ma(self, raw, expected):
        assert classify_failure_reason(raw) == expected

    def test_so_lan_thu_khong_bi_doc_thanh_ma(self):
        assert classify_failure_reason("max_retries_exceeded (3)") == UNKNOWN_REASON
        assert classify_failure_reason("max_retries_exceeded (3): la lung") == UNKNOWN_REASON

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            "",
            "   ",
            12345,
            b"empty_text",
            "x" * 100_000,
            "dòng một\ndòng hai " + FAKE_PHONE,
            f"Zalo error {FAKE_PHONE}: provider_error",
            f"ValueError: smtp_code={FAKE_PHONE}",
            f"SMTPDataError[smtp_code={FAKE_PHONE}]",
            f"empty_text {FAKE_PHONE}",
            f"Zalo error {FAKE_PHONE}",
        ],
    )
    def test_dau_vao_la_thi_khong_ro_ly_do(self, raw):
        assert classify_failure_reason(raw) == UNKNOWN_REASON


@pytest.mark.asyncio
@pytest.mark.integration
class TestCanhBaoNoiRoLyDo:
    async def test_co_kenh_ma_va_dem_chung_hai_dang_cau(self, db: AsyncSession):
        rows = [
            _delivery("zalo", "Zalo error -124: provider_error"),
            _delivery(
                "zalo",
                "max_retries_exceeded (3): Zalo error -124: provider_error",
                status="dead_lettered",
            ),
            _delivery("zalo", "Zalo error -216: provider_error"),
            # Câu email mang mã tin nên mỗi hàng một chữ: phải quy đổi rồi mới đếm.
            _delivery("email", "SMTPDataError[smtp_code=550] delivery=1"),
            _delivery("email", "SMTPDataError[smtp_code=550] delivery=2"),
        ]
        # Những hàng phải bị bỏ ngoài: trạng thái khác, quá cũ, sự kiện tự tham chiếu.
        rows += [_delivery("zalo_bot", "empty_text", status="skipped") for _ in range(4)]
        rows += [_delivery("zalo_bot", "empty_text", age_minutes=45) for _ in range(4)]
        rows += [
            _delivery("zalo_bot", "empty_text", event="notification_health_alert")
            for _ in range(4)
        ]
        db.add_all(rows)
        await db.commit()

        result = await alerts.check_failure_rate_alert(db)

        assert result["message"].startswith("Notification failure rate is ")
        assert (
            "zalo 3 tin (nhiều nhất: Zalo error -124, 2 tin); "
            "email 2 tin (nhiều nhất: smtp_code=550, 2 tin)"
        ) in result["message"]
        assert "zalo_bot" not in result["message"]
        assert [f["channel"] for f in result["details"]["failures"]] == ["zalo", "email"]

    async def test_toi_da_ba_kenh(self, db: AsyncSession):
        rows = []
        for channel, count in (("zalo", 4), ("email", 3), ("zalo_bot", 2), ("browser", 1)):
            rows += [_delivery(channel, "delivery_failed") for _ in range(count)]
        db.add_all(rows)
        await db.commit()

        result = await alerts.check_failure_rate_alert(db)

        channels = [f["channel"] for f in result["details"]["failures"]]
        assert channels == ["zalo", "email", "zalo_bot"]
        assert "browser" not in result["message"]

    async def test_ty_le_va_ly_do_dung_chung_mot_moc_thoi_gian(self, db: AsyncSession):
        """Hai phép đọc mỗi phép tự lấy "30 phút trước" thì tin nằm sát mép vào tỷ lệ
        nhưng rơi khỏi lý do."""
        db.add(_delivery("zalo", "delivery_failed"))
        await db.commit()
        moc = []

        def _ghi_moc(ten):
            that = getattr(NotificationDeliveryRepository, ten)

            async def _goi(self, *args, **kwargs):
                moc.append(kwargs.get("since"))
                return await that(self, *args, **kwargs)
            return patch.object(NotificationDeliveryRepository, ten, _goi)

        with _ghi_moc("get_failure_rate"), _ghi_moc("get_failure_reason_counts"):
            result = await alerts.check_failure_rate_alert(db)

        assert result["details"]["failures"]
        assert len(moc) == 2 and moc[0] is not None
        assert moc[0] == moc[1]

    async def test_moc_thoi_gian_co_tac_dung_o_ca_hai_phep_doc(self, db: AsyncSession):
        db.add_all([
            _delivery("zalo", "delivery_failed", age_minutes=20),
            _delivery("email", None, status="sent", age_minutes=5),
        ])
        await db.commit()
        repo = NotificationDeliveryRepository(db)
        muoi_phut_truoc = datetime.now(timezone.utc) - timedelta(minutes=10)

        assert await repo.get_failure_rate(since=muoi_phut_truoc) == 0
        assert await repo.get_failure_reason_counts(since=muoi_phut_truoc) == []

    async def test_so_dien_thoai_trong_cau_loi_khong_lot_ra(self, db: AsyncSession):
        db.add_all([
            _delivery("zalo", f"Unexpected error: ValueError('{FAKE_PHONE}')"),
            _delivery("email", f"gui toi {FAKE_PHONE} hong"),
            _delivery("zalo_bot", f"Zalo Bot error -998: {FAKE_PHONE}"),
        ])
        await db.commit()

        result = await alerts.check_failure_rate_alert(db)

        assert result["details"]["failures"]
        assert FAKE_PHONE not in result["message"]
        assert FAKE_PHONE not in repr(result["details"])

    async def test_truy_van_ly_do_hong_thi_canh_bao_van_di_va_phien_con_dung_duoc(
        self, db: AsyncSession
    ):
        db.add_all([_delivery("zalo", "delivery_failed") for _ in range(3)])
        await db.commit()

        async def _sql_sai(self, **kwargs):
            await self.db.execute(text("SELECT cot_khong_co FROM notification_delivery"))

        with patch.object(
            NotificationDeliveryRepository, "get_failure_reason_counts", _sql_sai
        ), patch.object(alerts, "_try_set_dedup", AsyncMock(return_value=True)), patch.object(
            alerts, "check_breaker_alert", AsyncMock(return_value=None)
        ), patch.object(alerts, "log") as fake_log:
            fired = await alerts.run_all_checks(db)

        [alert] = [a for a in fired if a["alert_type"] == "failure_rate_high"]
        assert alert["message"] == (
            "Notification failure rate is 100.0% (threshold: "
            f"{alerts.settings.ALERT_FAILURE_RATE_THRESHOLD:.0%})"
        )
        assert "failures" not in alert["details"]
        # Nhật ký chỉ mang loại lỗi, không mang câu SQL hay chữ của CSDL.
        fake_log.warning.assert_called_once()
        assert "cot_khong_co" not in repr(fake_log.warning.call_args)

        # CÙNG phiên ấy phải còn ghi được thứ sẽ mang cảnh báo đi.
        db.add(_delivery("email", None, status="queued", event="sau_canh_bao"))
        await db.commit()
        written = await db.scalar(
            select(models.NotificationDelivery.status).where(
                models.NotificationDelivery.event == "sau_canh_bao"
            )
        )
        assert written == "queued"
