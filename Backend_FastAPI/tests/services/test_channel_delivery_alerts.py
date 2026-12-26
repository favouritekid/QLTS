"""Một kênh gửi tin hỏng thì quản trị được báo riêng cho kênh ấy.

Phép đọc chạy trên CSDL thật. Ca chạy trọn tác vụ cảnh báo dùng bộ gửi thật và
Redis THẬT (không tới được thì ĐỎ, không bỏ qua): khoá nghỉ của bộ gửi là thứ
nuốt cảnh báo thứ hai, giả bộ gửi thì không thấy được.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import database as db_mod
from app import models
from app.repositories.notification_delivery_repository import (
    NotificationDeliveryRepository,
)
from app.services import notification_alert_service as alerts
from app.tasks import delivery_tasks
from tests._cho_khoa import chay_tien_trinh_khac
from tests.fixtures.redis import _original_from_url_async

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

UNPAID = "Zalo error -137: provider_error"
UNPAID_OTHER = "Zalo error -115: provider_error"
SYSTEM_FAULT = "Zalo error -124: provider_error"
HEALTH = "notification_health_alert"


def _ago(**kwargs) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kwargs)


def _row(channel, status="failed", reason=None, *, age=60, **extra):
    """Một delivery đã qua tác vụ gửi; ``age`` phút là tuổi của lúc tạo, lần thử và lần đổi cuối."""
    moment = _ago(minutes=age)
    values = {
        "event": "lead_assigned",
        "channel": channel,
        "recipient_kind": "external",
        "status": status,
        "error_reason": reason,
        "created_at": moment,
        "updated_at": moment,
        "last_attempt_at": moment,
        "sent_at": moment if status in ("sent", "delivered", "read") else None,
    }
    values.update(extra)
    return models.NotificationDelivery(**values)


def _refused_after_accepted(channel, reason, *, age=60):
    """Nhà cung cấp nhận tin ở lần thử cuối, vài phút sau mới báo hỏng."""
    return _row(
        channel, "failed", reason, age=age,
        sent_at=_ago(minutes=age) + timedelta(seconds=1), updated_at=_ago(minutes=age - 5),
    )


async def _seed(db: AsyncSession, *rows):
    db.add_all(rows)
    await db.commit()


async def _fired(db: AsyncSession):
    return [(a["alert_type"], a["channel"]) for a in await alerts.check_channel_delivery(db)]


class TestKhongTruDuocTien:
    async def test_mot_tin_con_cho_thu_lai_da_bao(self, db: AsyncSession):
        await _seed(db, _row("zalo", reason=UNPAID, age=1, next_retry_at=_ago(minutes=-5)))

        [alert] = await alerts.check_channel_delivery(db)

        assert (alert["alert_type"], alert["channel"]) == ("channel_unpaid", "zalo")
        assert alert["severity"] == "error"
        assert alert["message"] == (
            "Zalo không trừ được tiền gửi tin (mã -137). Hãy kiểm tra số dư tài khoản ZBS. "
            "24 giờ qua có 1 tin hỏng vì lỗi này."
        )

    async def test_zalo_nhan_roi_moi_bao_hong_tinh_gio_luc_bao(self, db: AsyncSession):
        """Gửi đi trước một tin tới nơi, nhưng Zalo báo hỏng SAU tin ấy."""
        await _seed(
            db,
            _row(
                "zalo",
                reason="Zalo callback error -115: provider_error",
                age=120,
                sent_at=_ago(minutes=120),
                updated_at=_ago(minutes=10),
            ),
            _row("zalo", "delivered", age=60),
        )

        [alert] = await alerts.check_channel_delivery(db)

        assert alert["alert_type"] == "channel_unpaid"
        assert "(mã -115)" in alert["message"]

    async def test_co_tin_toi_sau_lan_hong_thi_thoi(self, db: AsyncSession):
        await _seed(
            db,
            _row("zalo", reason=UNPAID, age=120),
            _row("zalo", "delivered", age=60),
        )

        assert await _fired(db) == []

    @pytest.mark.parametrize("som, muon", [(UNPAID, UNPAID_OTHER), (UNPAID_OTHER, UNPAID)])
    async def test_hai_ma_loi_thi_tinh_theo_lan_hong_muon_nhat(self, db: AsyncSession, som, muon):
        await _seed(
            db,
            _row("zalo", reason=som, age=120),
            _row("zalo", "delivered", age=60),
            _row("zalo", reason=muon, age=10),
        )

        assert await _fired(db) == [("channel_unpaid", "zalo")]

    async def test_hong_vi_het_tien_ma_gui_lai_da_toi_thi_khong_tinh(self, db: AsyncSession):
        """Tin gửi lại được vẫn mang lý do hỏng cũ, và Zalo báo "đã tới" muộn hơn giờ gửi."""
        await _seed(db, _row("zalo", "delivered", UNPAID, age=10, updated_at=_ago(minutes=5)))

        assert await _fired(db) == []

    async def test_ma_dai_hon_khong_bi_nhan_nham(self, db: AsyncSession):
        await _seed(db, _row("zalo", reason="Zalo error -1370: provider_error", age=1))

        assert await _fired(db) == []

    async def test_dang_thoa_het_tien_thi_khong_xet_dieu_kien_sau(self, db: AsyncSession):
        await _seed(db, *[
            _row("zalo", "dead_lettered", f"max_retries_exceeded (5): {UNPAID}")
            for _ in range(3)
        ])

        assert await _fired(db) == [("channel_unpaid", "zalo")]


class TestKhongGuiDuocTinNao:
    async def test_ba_tin_hong_han_khong_tin_nao_toi(self, db: AsyncSession):
        await _seed(
            db,
            _row("zalo", "dead_lettered", SYSTEM_FAULT),
            _refused_after_accepted("zalo", SYSTEM_FAULT),
            _row("zalo", "dead_lettered", "quota_exhausted_max_retries (5)"),
        )

        [alert] = await alerts.check_channel_delivery(db)

        assert (alert["alert_type"], alert["channel"]) == ("channel_silent", "zalo")
        assert alert["severity"] == "error"
        assert alert["message"] == (
            "Kênh zalo không gửi được tin nào trong 24 giờ qua: 3 tin hỏng, "
            "lý do gặp nhiều nhất: Zalo error -124 (2 tin)."
        )

    async def test_hai_ly_do_bang_nhau_thi_neu_ly_do_biet_ro(self, db: AsyncSession):
        await _seed(db, *[
            _row("zalo", "dead_lettered", reason)
            for reason in ("câu lỗi lạ", SYSTEM_FAULT) for _ in range(2)
        ])

        [alert] = await alerts.check_channel_delivery(db)

        assert alert["message"].endswith("lý do gặp nhiều nhất: Zalo error -124 (2 tin).")

    @pytest.mark.parametrize(
        "reason",
        [
            "Zalo error -108: provider_error",
            "Zalo callback error -110: provider_error",
            "Zalo error -118: provider_error",
            "Zalo callback error -139: provider_error",
            "Zalo error -140: provider_error",
            "Zalo callback error -141: provider_error",
            "Zalo error -230: provider_error",
            "consent_not_granted",
            "consent_revoked",
            "no_zalo_bot_link",
            "preference_disabled",
            "No valid phone number for Zalo delivery",
            "User 7 has no email",
            "User 7 not found",
        ],
    )
    async def test_loi_phia_nguoi_nhan_khong_dem(self, db: AsyncSession, reason):
        await _seed(db, *[_row("zalo", "dead_lettered", reason) for _ in range(3)])

        assert await _fired(db) == []

    async def test_co_mot_tin_toi_thi_khong_bao(self, db: AsyncSession):
        await _seed(
            db,
            *[_row("email", "dead_lettered", "delivery_failed") for _ in range(3)],
            _row("email", "sent"),
        )

        assert await _fired(db) == []

    async def test_tin_toi_tu_hom_truoc_khong_che_kenh_dang_hong(self, db: AsyncSession):
        await _seed(
            db,
            _row("email", "delivered", age=25 * 60),
            *[_row("email", "dead_lettered", "delivery_failed") for _ in range(3)],
        )

        assert await _fired(db) == [("channel_silent", "email")]

    async def test_tin_con_cho_thu_lai_chua_phai_hong_han(self, db: AsyncSession):
        await _seed(
            db,
            _row("email", "dead_lettered", "delivery_failed"),
            _row("email", "dead_lettered", "delivery_failed"),
            _row("email", "failed", "delivery_failed", next_retry_at=_ago(minutes=-5)),
        )

        assert await _fired(db) == []

    @pytest.mark.parametrize("accepted_before", [False, True])
    async def test_tin_da_dua_vao_hang_doi_gui_lai_khong_bao_du_hang_doi_cham_may_gio(
        self, db: AsyncSession, monkeypatch, accepted_before
    ):
        """Chạy lượt quét THẬT: nó xoá hẹn thử lại khi tin vẫn mang ``failed``, và tin đứng yên như
        thế cho tới khi tác vụ gửi tới lượt. Báo lúc ấy là báo nhầm và chiếm suất 24 giờ.

        ``accepted_before``: nhà cung cấp từng nhận rồi báo hỏng, quản trị cho gửi lại, lần này gặp
        lỗi tạm; dấu "đã nhận" của lần trước không có nghĩa là tin đã thôi gửi."""
        await _seed(db, *[
            _row(
                "email", "failed", "delivery_failed", next_retry_at=_ago(minutes=1),
                created_at=_ago(minutes=100),
                sent_at=_ago(minutes=90) if accepted_before else None,
            )
            for _ in range(3)
        ])
        monkeypatch.setattr(
            delivery_tasks.execute_notification_delivery, "apply_async", MagicMock()
        )

        result = await _run_task(delivery_tasks.sweep_retry_deliveries, monkeypatch)
        await db.execute(update(models.NotificationDelivery).values(updated_at=_ago(hours=5)))
        await db.commit()

        assert result == {"enqueued": 3}
        assert await _fired(db) == []

    async def test_vua_bam_gui_lai_ma_lan_truoc_duoc_bao_da_toi_roi_bao_hong_la_hong_han(self, db: AsyncSession):
        """Bấm "Gửi lại" là xoá giờ thử cuối. Chưa kịp gửi thì nhà cung cấp báo lần trước đã tới nên worker thôi, rồi họ
        lại báo hỏng: chưa chắc còn ai gửi nữa."""
        await _seed(db, *[
            _row("email", "failed", "delivery_failed", last_attempt_at=None, sent_at=_ago(minutes=90)) for _ in range(3)
        ])

        assert await _fired(db) == [("channel_silent", "email")]

    async def test_worker_hen_lan_thu_ke_ngay_luc_xep_hang_thi_luot_quet_khong_xoa_hen_ay(
        self, db: AsyncSession, monkeypatch
    ):
        """Worker gửi lại, hỏng tiếp và hẹn lần sau ngay lúc lượt quét còn đang xếp hàng. Xoá luôn hẹn
        mới thì tin kẹt mãi: không ai gửi lại, mà cảnh báo kênh vẫn coi là còn chờ."""
        fast, slow = [
            _row("email", "failed", "delivery_failed", next_retry_at=_ago(minutes=1))
            for _ in range(2)
        ]
        await _seed(db, fast, slow)
        delivery = models.NotificationDelivery
        next_try = _ago(minutes=-2)

        async def _fail_again():
            async with delivery_tasks.task_db_session() as worker:
                await worker.execute(
                    update(delivery).where(delivery.id == fast.id).values(next_retry_at=next_try)
                )
                await worker.commit()

        def _enqueue(args):
            if args == [fast.id]:
                chay_tien_trinh_khac(asyncio.run, _fail_again())

        monkeypatch.setattr(
            delivery_tasks.execute_notification_delivery, "apply_async", _enqueue
        )

        assert await _run_task(delivery_tasks.sweep_retry_deliveries, monkeypatch) == {"enqueued": 2}

        left = dict((await db.execute(select(delivery.id, delivery.next_retry_at))).tuples().all())
        assert left == {fast.id: next_try, slow.id: None}

    async def test_moi_luot_quet_chi_xoa_hen_cua_tin_vua_xep_hang(
        self, db: AsyncSession, monkeypatch
    ):
        """Mỗi lượt lấy nhiều nhất 100 tin. Xoá luôn hẹn của tin chưa tới lượt thì không ai gửi lại nó."""
        await _seed(db, *[
            _row("email", "failed", "delivery_failed", next_retry_at=_ago(minutes=1))
            for _ in range(101)
        ])
        monkeypatch.setattr(
            delivery_tasks.execute_notification_delivery, "apply_async", MagicMock()
        )

        result = await _run_task(delivery_tasks.sweep_retry_deliveries, monkeypatch)

        assert result == {"enqueued": 100}
        delivery = models.NotificationDelivery
        assert await db.scalar(
            select(func.count(delivery.id)).where(delivery.next_retry_at.isnot(None))
        ) == 1

    async def test_tin_tot_o_kenh_khac_khong_che_kenh_hong(self, db: AsyncSession):
        await _seed(
            db,
            *[_row("browser", "sent") for _ in range(1000)],
            _row("email", "sent"),
            _row("zalo_bot", "sent"),
            *[_row("zalo", "dead_lettered", SYSTEM_FAULT) for _ in range(3)],
        )

        assert await _fired(db) == [("channel_silent", "zalo")]

    async def test_tin_canh_bao_tu_hong_khong_tinh(self, db: AsyncSession):
        await _seed(db, *[
            _row("email", "dead_lettered", "delivery_failed", event=HEALTH)
            for _ in range(3)
        ])

        assert await _fired(db) == []

    async def test_tin_canh_bao_tu_toi_noi_khong_che_kenh_hong(self, db: AsyncSession):
        await _seed(
            db,
            _row("email", "sent", event=HEALTH),
            *[_row("email", "dead_lettered", "delivery_failed") for _ in range(3)],
        )

        assert await _fired(db) == [("channel_silent", "email")]

    @pytest.mark.parametrize(
        "hours, fired", [(23, [("channel_silent", "email")]), (25, [])], ids=["chua_toi", "da_qua"]
    )
    async def test_chi_tinh_tin_tao_trong_24_gio(self, db: AsyncSession, hours, fired):
        await _seed(
            db,
            *[_row("email", "dead_lettered", "delivery_failed", age=hours * 60) for _ in range(3)],
        )

        assert await _fired(db) == fired

    async def test_ba_cau_hoi_24_gio_cat_cung_mot_cho_va_chi_tra_loi_dung_dieu_duoc_hoi(self, db: AsyncSession):
        """Tin hỏng, tin tới và cảnh báo đã gửi cùng tạo đúng ở mốc thì đều còn tính, qua mốc một chút thì đều thôi. Lệch
        nhau là một phút nào đó tin hỏng còn đếm mà tin tới thì không: báo oan, hoặc báo lại điều vừa báo."""
        moc = _ago(hours=24)
        await _seed(
            db,
            *[_row(kenh, "dead_lettered", "delivery_failed", created_at=moc) for kenh in ("email", "sms")],
            *[_row(kenh, "delivered", created_at=moc) for kenh in ("email", "sms")],
            _row("browser", "delivered", event=HEALTH, dedupe_key="health:mot_kieu:1", created_at=moc),
            _row("browser", "delivered", dedupe_key="health:su_kien_khac:1", created_at=moc),
        )
        repo = NotificationDeliveryRepository(db)

        async def _tra_loi(since, prefix="health:mot_kieu:"):
            cua_email = {"since": since, "channels": ["email"]}
            return (
                [(kenh, so_tin) for kenh, _, _, so_tin, _ in await repo.get_channel_failure_groups(**cua_email)],
                {kenh: so_tin for kenh, (so_tin, _) in (await repo.get_channel_arrivals(**cua_email)).items()},
                await repo.exists_event_delivery_with_dedupe_prefix(event=HEALTH, prefix=prefix, since=since),
            )

        assert await _tra_loi(moc) == ([("email", 1)], {"email": 1}, True)
        assert await _tra_loi(moc + timedelta(microseconds=1)) == ([], {}, False)
        for khong_phai_no in ("health:su_kien_khac:", "health:mot%kieu:", "health:mo__kieu:"):
            assert (await _tra_loi(moc, khong_phai_no))[2] is False, khong_phai_no


class TestChongLapVaAnToanPhien:
    async def test_hai_kenh_cung_hong_thi_moi_kenh_mot_canh_bao_va_giu_mot_gio(
        self, db: AsyncSession, test_redis_client
    ):
        await test_redis_client.flushdb()
        await _seed(
            db,
            *[_row("email", "dead_lettered", "delivery_failed") for _ in range(3)],
            *[_row("zalo_bot", "dead_lettered", "delivery_failed") for _ in range(3)],
        )

        first = await alerts.run_all_checks(db)
        second = await alerts.run_all_checks(db)

        assert [a["channel"] for a in first if a.get("channel")] == ["email", "zalo_bot"]
        assert [a for a in second if a.get("channel")] == []

    async def test_cau_sql_kenh_hong_thi_canh_bao_cu_van_di(
        self, db: AsyncSession, test_redis_client
    ):
        await test_redis_client.flushdb()
        await _seed(db, *[_row("email", reason="delivery_failed", age=1) for _ in range(3)])

        async def _bad_sql(self, **kwargs):
            await self.db.execute(text("SELECT cot_khong_co FROM notification_delivery"))

        with patch.object(
            NotificationDeliveryRepository, "get_channel_failure_groups", _bad_sql
        ):
            fired = await alerts.run_all_checks(db)

        assert "failure_rate_high" in [a["alert_type"] for a in fired]
        # Khoá nghỉ của cảnh báo cũ giữ nguyên tên, không thì vừa lên bản mới là báo lại.
        khoa = alerts._ALERT_DEDUP_KEY.format(alert_type="failure_rate_high")
        assert await test_redis_client.exists(khoa)
        # CÙNG phiên ấy phải còn ghi được thứ sẽ mang cảnh báo đi.
        await _seed(db, _row("email", "queued", event="sau_canh_bao"))


# ---------------------------------------------------------------------------
# Trọn tác vụ: bộ gửi thật, Redis thật
# ---------------------------------------------------------------------------


async def _run_task(task, monkeypatch):
    """Chạy thân một tác vụ Celery trên chính vòng sự kiện của ca."""
    captured = []

    def _capture(async_func, **kwargs):
        captured.append(async_func)
        return {}

    monkeypatch.setattr(delivery_tasks, "run_async_task", _capture)
    task.run()
    [body] = captured
    return await body()


async def _clear_notification_keys(client):
    async for key in client.scan_iter("notif:*"):
        await client.delete(key)


@pytest_asyncio.fixture
async def real_redis(monkeypatch):
    client = _original_from_url_async(
        os.getenv("REDIS_URL") or "redis://localhost:6379/0", decode_responses=True
    )
    assert "fakeredis" not in type(client).__module__
    try:
        assert await client.ping() is True
    except Exception as exc:
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}).")
    monkeypatch.setattr(db_mod, "redis_client", client)
    await _clear_notification_keys(client)
    try:
        yield client
    finally:
        await _clear_notification_keys(client)
        await client.aclose()


@pytest_asyncio.fixture
async def health_rule(db: AsyncSession, admin_user: models.User, monkeypatch):
    rule = models.NotificationRule(
        event=HEALTH,
        title_template="[${severity}] Cảnh báo sức khỏe thông báo",
        message_template="${message}",
        notification_type="warning",
        recipient_config={"resolver_type": "all_admins", "params": {}},
        enabled=True,
    )
    db.add(rule)
    await db.flush()
    for step, channel in enumerate(("browser", "email"), start=1):
        db.add(models.NotificationAction(
            rule_id=rule.id, step=step, channel=channel, content_mode="inherit_default",
        ))
    await db.commit()
    monkeypatch.setattr(
        delivery_tasks.execute_notification_delivery, "apply_async", MagicMock()
    )
    return admin_user.id


async def _inbox(db: AsyncSession, user_id: int):
    rows = await db.execute(
        select(models.Notification.message).where(models.Notification.user_id == user_id)
    )
    return sorted(rows.scalars().all())


class TestTronTacVu:
    async def test_nhieu_canh_bao_cung_luot_quan_tri_nhan_du(
        self, db: AsyncSession, real_redis, health_rule, monkeypatch
    ):
        await _seed(
            db,
            _row("zalo", reason=UNPAID, age=40),
            *[_row("email", "dead_lettered", "delivery_failed", age=40) for _ in range(3)],
        )

        result = await _run_task(delivery_tasks.check_notification_alerts, monkeypatch)

        assert result["types"] == ["channel_silent", "channel_unpaid"]
        messages = await _inbox(db, health_rule)
        assert len(messages) == 2
        assert messages[0].startswith("Kênh email không gửi được tin nào")
        assert messages[1].startswith("Zalo không trừ được tiền")

    async def test_kenh_nay_da_bao_thi_kenh_khac_hong_cung_kieu_van_duoc_bao(
        self, db: AsyncSession, real_redis, health_rule, monkeypatch
    ):
        for channel in ("email", "zalo_bot"):
            await _seed(
                db, *[_row(channel, "dead_lettered", "delivery_failed", age=40) for _ in range(3)]
            )
            await _run_task(delivery_tasks.check_notification_alerts, monkeypatch)

        email, zalo_bot = await _inbox(db, health_rule)
        assert email.startswith("Kênh email không gửi được tin nào")
        assert zalo_bot.startswith("Kênh zalo_bot không gửi được tin nào")

    async def test_mat_redis_van_khong_bao_lai_trong_24_gio(
        self, db: AsyncSession, real_redis, health_rule, monkeypatch
    ):
        await _seed(db, _row("zalo", reason=UNPAID, age=40))
        first = await _run_task(delivery_tasks.check_notification_alerts, monkeypatch)
        assert first["types"] == ["channel_unpaid"]

        await _clear_notification_keys(real_redis)
        assert await _fired(db) == []

        # Suất của kênh này không chặn kênh khác.
        await _seed(
            db,
            *[_row("email", "dead_lettered", "delivery_failed") for _ in range(3)],
        )
        assert await _fired(db) == [("channel_silent", "email")]

        # Quá 24 giờ thì nhắc lại, sớm hơn thì chưa.
        for hours, repeats in ((23, False), (25, True)):
            await db.execute(
                update(models.NotificationDelivery)
                .where(models.NotificationDelivery.event == HEALTH)
                .values(created_at=_ago(hours=hours))
            )
            await db.commit()
            assert (("channel_unpaid", "zalo") in await _fired(db)) is repeats, hours
