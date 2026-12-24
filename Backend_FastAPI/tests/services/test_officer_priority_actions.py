# tests/services/test_officer_priority_actions.py
"""Việc ưu tiên của cán bộ và tác vụ tính lại giờ hẹn vừa qua, trên CSDL thật.

Ba phần:

- Chọn việc: chia 10 chỗ cho sáu nhóm, thứ tự và nhãn. "Bây giờ" được truyền vào nên
  kết quả không phụ thuộc giờ chạy test.
- Tác vụ mỗi phút: chạy qua đúng tác vụ Celery (phiên và engine riêng của nó), dữ
  liệu đã commit, ca khoá dùng hai phiên thật.
- Phép tìm hẹn còn sống: dòng do hệ thống tự ghi và ranh giới ngày giờ Việt Nam.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.celery_app import celery_app
from app.constants.admission_circular import VN_TZ
from app.database import AsyncSessionLocal, engine
from app.repositories.lead_repository import LeadRepository
from app.repositories.officer_repository import PriorityGroup
from app.services import lead_cache_service, lead_service, officer_service
from app.tasks import cache_tasks

pytestmark = pytest.mark.asyncio

PHONE = "0900000000"

# 10:00 sáng giờ Việt Nam.
NOW = datetime(2026, 3, 11, 3, 0, tzinfo=timezone.utc)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


@pytest_asyncio.fixture
async def statuses(db: AsyncSession, seeded_dependencies: dict) -> dict:
    """Mỗi khâu một trạng thái. Mã trạng thái cố ý không giống mã thật: phép chọn việc
    phải dựa vào ``phase`` / ``outcome_type`` / ``is_final``, không dựa vào mã."""
    rows = {
        "consultation": dict(phase="consultation"),
        "universal": dict(phase="universal", is_universal=True),
        "rejected": dict(phase="consultation", outcome_type="negative"),
        "admission": dict(phase="admission"),
        "fee": dict(phase="fee"),
        "enrolled": dict(phase="enrolled"),
        "unknown_phase": dict(phase="khau_la"),
        "final": dict(phase="consultation", is_final=True, outcome_type="negative"),
    }
    for key, extra in rows.items():
        db.add(models.ConsultationStatus(
            id=f"pa_{key}", name=key, color_code="#111111",
            stage_id=seeded_dependencies["stage_id"], **extra,
        ))
    await db.flush()
    return {key: f"pa_{key}" for key in rows} | {"none": None}


@pytest_asyncio.fixture
async def make_lead(db, seeded_dependencies, statuses, officer_user):
    async def _make(
        name: str,
        status: str = "consultation",
        *,
        contacted_ago: Optional[timedelta] = DAY,
        appointment: Optional[datetime] = None,
        assigned_ago: Optional[timedelta] = 10 * DAY,
        created_ago: timedelta = 10 * DAY,
        score: int = 10,
        urgency: int = 30,
        officer_id: Optional[int] = None,
        **extra,
    ) -> models.Lead:
        lead = models.Lead(
            full_name=name,
            phone=PHONE,
            source="website",
            status="contacted",
            unit_id=seeded_dependencies["unit_id"],
            pipeline_stage_id=seeded_dependencies["stage_id"],
            consultation_status_id=statuses[status],
            assigned_officer_id=officer_id or officer_user.id,
            assigned_at=NOW - assigned_ago if assigned_ago is not None else None,
            created_at=NOW - created_ago,
            last_consultation_at=(
                NOW - contacted_ago if contacted_ago is not None else None
            ),
            next_activity_at=appointment,
            lead_score=score,
            cached_urgency_score=urgency,
            **extra,
        )
        db.add(lead)
        await db.flush()
        return lead
    return _make


@pytest_asyncio.fixture
async def make_many(make_lead):
    """Thêm một loạt lead của MỘT nhóm, tên theo số thứ tự xếp trong nhóm."""
    async def _make(late=0, new=0, today=0, consulting=0, admission=0, fee=0):
        for i in range(late):
            await make_lead(f"tre-{i}", appointment=NOW - (i + 1) * HOUR)
        for i in range(new):
            await make_lead(
                f"moi-{i}", contacted_ago=None, assigned_ago=(new - i) * HOUR
            )
        for i in range(today):
            await make_lead(f"homnay-{i}", appointment=NOW + (i + 1) * HOUR)
        for i in range(consulting):
            await make_lead(f"tuvan-{i}", contacted_ago=(consulting - i) * DAY)
        for i in range(admission):
            await make_lead(f"hoso-{i}", "admission", score=90 - i)
        for i in range(fee):
            await make_lead(f"hocphi-{i}", "fee", score=90 - i)
    return _make


async def _actions(db, officer_user, now=NOW, **kwargs) -> list:
    actions = await officer_service._calculate_priority_actions(
        db, officer_user.id, now=now, **kwargs
    )
    for action in actions:
        schemas.officer.PriorityAction(**action)  # đúng khuôn trả về của API
    return actions


def _names(actions) -> list:
    return [a["lead_name"] for a in actions]


def _seq(prefix: str, count: int) -> list:
    return [f"{prefix}-{i}" for i in range(count)]


# =============================================================================
# CHỌN VIỆC
# =============================================================================

async def test_lead_tu_van_diem_thap_van_hien_khi_ho_so_diem_cao_dong(
    db, officer_user, make_lead, make_many
):
    """Trên 40 lead khâu hồ sơ điểm cao không che được một lead tư vấn điểm thấp."""
    await make_many(admission=45)
    await make_lead("tuvan-diem-thap", score=0)

    assert _names(await _actions(db, officer_user)) == (
        ["tuvan-diem-thap"] + _seq("hoso", 9)
    )


@pytest.mark.parametrize("co, ra", [
    # Ba ví dụ trong kế hoạch.
    (dict(late=1, new=20, today=3), dict(tre=1, moi=6, homnay=3)),
    (dict(late=8, new=20, today=3), dict(tre=4, moi=5, homnay=1)),
    (dict(late=8, admission=10), dict(tre=8, hoso=2)),
    # Không có hẹn hôm nay thì hẹn trễ lấy trọn 5 chỗ, và chỉ 5.
    (dict(late=8, new=20), dict(tre=5, moi=5)),
    # Không có hẹn trễ thì hẹn hôm nay lấy trọn 5 chỗ.
    (dict(new=20, today=8), dict(moi=5, homnay=5)),
    # Khâu tư vấn khác lấp sau lead mới, trước hẹn dư.
    (dict(late=8, new=2, consulting=9), dict(tre=5, moi=2, tuvan=3)),
    # Ít việc: hẹn dư được lấp, hẹn trễ trước rồi tới hẹn hôm nay.
    (dict(late=6, new=1, today=6), dict(tre=6, moi=1, homnay=3)),
    # Khâu hồ sơ rồi mới tới học phí.
    (dict(late=1, admission=4, fee=9), dict(tre=1, hoso=4, hocphi=5)),
])
async def test_chia_muoi_cho_cho_cac_nhom(db, officer_user, make_many, co, ra):
    await make_many(**co)

    expected = [name for prefix, count in ra.items() for name in _seq(prefix, count)]
    assert _names(await _actions(db, officer_user)) == expected


async def test_hen_vua_toi_gio_dung_dau_truoc_hen_tre_cu(
    db, officer_user, make_lead, make_many
):
    """5 hẹn trễ nhiều ngày và đủ lead mới để lấp: hẹn vừa tới giờ vẫn đứng đầu."""
    for i in range(5):
        await make_lead(f"tre-cu-{i}", appointment=NOW - (i + 3) * DAY)
    await make_many(new=10)
    await make_lead("vua-toi", appointment=NOW)

    actions = await _actions(db, officer_user)

    assert _names(actions)[:5] == ["vua-toi"] + _seq("tre-cu", 4)
    assert actions[0]["reason"] == "Hẹn lúc 10:00, vừa tới giờ"


async def test_mot_lead_khop_nhieu_nhom_chi_hien_mot_lan(db, officer_user, make_lead):
    """Lead vừa chưa ai liên hệ vừa có hẹn: thuộc nhóm đầu tiên khớp, không lặp."""
    await make_lead("moi-hen-tre", contacted_ago=None, appointment=NOW - HOUR, score=95)
    await make_lead("moi-hen-hom-nay", contacted_ago=None, appointment=NOW + HOUR)
    await make_lead("ho-so-hen-hom-nay", "admission", appointment=NOW + HOUR, score=95)

    actions = await _actions(db, officer_user)

    assert [(a["lead_name"], a["type"]) for a in actions] == [
        ("moi-hen-tre", "scheduled"),
        ("moi-hen-hom-nay", "new_lead"),
        ("ho-so-hen-hom-nay", "scheduled"),
    ]


@pytest.mark.parametrize("ly_do", ["can_bo_khac", "da_xoa", "da_ket_thuc"])
async def test_khong_lay_lead_ngoai_dien(
    db, officer_user, officer_user_2, make_lead, ly_do
):
    """Lead của cán bộ khác, đã xoá, hoặc đã kết thúc: kể cả hẹn trễ cũng không vào."""
    khac = {
        "can_bo_khac": dict(officer_id=officer_user_2.id),
        "da_xoa": dict(deleted_at=NOW),
        "da_ket_thuc": dict(status="final"),
    }[ly_do]
    await make_lead("cua-toi")
    await make_lead("ngoai-dien", appointment=NOW - HOUR, **khac)

    assert _names(await _actions(db, officer_user)) == ["cua-toi"]


async def test_moi_khau_deu_co_nhom_ke_ca_khau_la(db, officer_user, make_lead):
    """Chưa có trạng thái và trạng thái dùng chung là khâu tư vấn; học phí, nhập học và
    khâu lạ xuống cuối theo điểm chứ không biến mất."""
    await make_lead("khau-la", "unknown_phase", score=50)
    await make_lead("nhap-hoc", "enrolled", score=60)
    await make_lead("hoc-phi", "fee", score=55)
    await make_lead("ho-so", "admission", score=1)
    await make_lead("dung-chung", "universal", contacted_ago=2 * DAY)
    await make_lead("chua-trang-thai", "none", contacted_ago=DAY)

    assert _names(await _actions(db, officer_user)) == [
        "dung-chung", "chua-trang-thai", "ho-so", "nhap-hoc", "hoc-phi", "khau-la",
    ]


@pytest.mark.parametrize("limit", [0, -1])
async def test_xin_khong_viec_thi_tra_rong(limit):
    """Gọi thẳng phép chia chỗ: đi qua truy vấn thì ``LIMIT 0`` đã làm rỗng ứng viên, không
    chạm tới chốt này. Thiếu chốt, chỗ chừa cho hẹn hôm nay làm số hẹn trễ thành âm."""
    leads = {group: [] for group in PriorityGroup}
    leads[PriorityGroup.DUE_APPOINTMENT] = ["trễ 1", "trễ 2"]
    leads[PriorityGroup.TODAY_APPOINTMENT] = ["hôm nay"]
    assert officer_service._pick_priority_leads(leads, limit) == []


async def test_so_truy_van_khong_tang_theo_so_lead(db, officer_user, make_many):
    async def _count() -> int:
        seen = []

        def _record(conn, cursor, statement, *_):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", _record)
        try:
            await officer_service._calculate_priority_actions(db, officer_user.id, now=NOW)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _record)
        return len(seen)

    await make_many(late=1)
    it = await _count()
    await make_many(late=8, new=8, today=8, consulting=8, admission=8, fee=8)

    assert (it, await _count()) == (1, 1)


async def test_trang_tong_quan_tra_du_muoi_viec(db, officer_user, make_many):
    """Đi qua đúng hàm trang tổng quan gọi: không nơi nào giữa đường cắt còn 5."""
    await make_many(admission=12)

    stats = await officer_service.get_enhanced_dashboard_stats(db, officer_user.id)

    assert _names(stats["priority_actions"]) == _seq("hoso", 10)


# =============================================================================
# THỨ TỰ TRONG NHÓM VÀ NHÃN
# =============================================================================

async def test_lead_moi_cho_lau_nhat_truoc_tinh_tu_luc_duoc_giao(
    db, officer_user, make_lead
):
    """Tính từ lúc giao; thiếu giờ giao thì từ lúc tạo. Không tính từ lúc tạo khi đã có
    giờ giao: lead cũ vừa chuyển sang không phải lead cán bộ này bỏ quên."""
    await make_lead(
        "tao-lau-moi-giao", contacted_ago=None, created_ago=90 * DAY, assigned_ago=HOUR
    )
    await make_lead(
        "giao-lau", contacted_ago=None, created_ago=5 * DAY, assigned_ago=5 * DAY
    )
    await make_lead(
        "thieu-gio-giao", contacted_ago=None, created_ago=2 * DAY, assigned_ago=None
    )

    actions = await _actions(db, officer_user)

    assert _names(actions) == ["giao-lau", "thieu-gio-giao", "tao-lau-moi-giao"]
    assert {(a["type"], a["priority"], a["due_at"]) for a in actions} == {
        ("new_lead", "high", None)
    }
    assert actions[0]["reason"] == "Chưa ai liên hệ, giao từ 06/03/2026"
    assert actions[1]["reason"] == "Chưa ai liên hệ, giao từ 09/03/2026"


async def test_khau_tu_van_xep_theo_ngay_chua_lien_he_roi_toi_diem(
    db, officer_user, make_lead
):
    """Cùng "chưa liên hệ 5 ngày" thì điểm cao trước, dù lệch nhau vài giờ."""
    await make_lead("5-ngay-diem-thap", contacted_ago=5 * DAY + 9 * HOUR, score=20)
    await make_lead("5-ngay-diem-cao", contacted_ago=5 * DAY + HOUR, score=60)
    await make_lead("6-ngay", contacted_ago=6 * DAY, score=0)
    await make_lead("hom-qua", contacted_ago=DAY, score=99)

    assert _names(await _actions(db, officer_user)) == [
        "6-ngay", "5-ngay-diem-cao", "5-ngay-diem-thap", "hom-qua",
    ]


async def test_khau_ho_so_xep_theo_diem_roi_toi_lau_chua_lien_he(
    db, officer_user, make_lead
):
    await make_lead("diem-50-moi-goi", "admission", score=50, contacted_ago=HOUR)
    await make_lead("diem-50-lau", "admission", score=50, contacted_ago=9 * DAY)
    await make_lead("diem-80", "admission", score=80, contacted_ago=HOUR)

    assert _names(await _actions(db, officer_user)) == [
        "diem-80", "diem-50-lau", "diem-50-moi-goi",
    ]


async def test_lead_da_tu_choi_khong_che_lead_dang_quan_tam(
    db, officer_user, make_lead
):
    """10 lead đã từ chối, lâu chưa liên hệ hơn hẳn, vẫn đứng sau lead đang quan tâm và
    sau cả lead đã hẹn ngày khác."""
    for i in range(10):
        await make_lead(f"tu-choi-{i}", "rejected", contacted_ago=(30 - i) * DAY, score=99)
    await make_lead("hen-tuan-sau", contacted_ago=20 * DAY, appointment=NOW + 7 * DAY)
    await make_lead("dang-quan-tam", contacted_ago=HOUR)

    assert _names(await _actions(db, officer_user)) == (
        ["dang-quan-tam", "hen-tuan-sau"] + _seq("tu-choi", 8)
    )


async def test_lead_da_hen_ngay_khac_khong_bi_gan_qua_han(db, officer_user, make_lead):
    hen = datetime(2026, 3, 13, 7, 30, tzinfo=timezone.utc)
    await make_lead("khong-hen", contacted_ago=6 * DAY)
    await make_lead("da-hen", contacted_ago=9 * DAY, appointment=hen)

    khong_hen, da_hen = await _actions(db, officer_user)

    assert (khong_hen["type"], khong_hen["priority"], khong_hen["reason"]) == (
        "overdue", "urgent", "Chưa liên hệ 6 ngày"
    )
    assert khong_hen["due_at"] is None
    assert (da_hen["type"], da_hen["priority"], da_hen["reason"]) == (
        "follow_up", "medium", "Đã hẹn 13/03/2026 14:30"
    )
    assert da_hen["due_at"] == hen


@pytest.mark.parametrize("extra, nhan", [
    (dict(score=70, contacted_ago=2 * DAY),
     ("hot_lead", "urgent", "Lead điểm cao (70), cần liên hệ sớm")),
    (dict(score=70, contacted_ago=DAY),
     ("hot_lead", "high", "Lead điểm cao (70), cần liên hệ sớm")),
    (dict(contacted_ago=5 * DAY), ("overdue", "urgent", "Chưa liên hệ 5 ngày")),
    (dict(contacted_ago=3 * DAY), ("overdue", "high", "Chưa liên hệ 3 ngày")),
    (dict(urgency=70), ("follow_up", "high", "Độ khẩn cấp cao (70%)")),
    (dict(), ("follow_up", "medium", "Cần follow-up")),
    # Đã có người liên hệ thì không còn là "lead mới", dù tạo hôm nay.
    (dict(contacted_ago=MINUTE, created_ago=HOUR), ("follow_up", "medium", "Cần follow-up")),
])
async def test_nhan_cua_cac_nhom_con_lai(db, officer_user, make_lead, extra, nhan):
    """Khâu tư vấn, hồ sơ và học phí dùng chung một cách gắn nhãn."""
    for khau in ("consultation", "admission", "fee"):
        await make_lead(khau, khau, **extra)

    actions = await _actions(db, officer_user)

    assert [(a["type"], a["priority"], a["reason"]) for a in actions] == [nhan] * 3


@pytest.mark.parametrize("tre, cau", [
    (30 * timedelta(seconds=1), "Hẹn lúc 09:59, vừa tới giờ"),
    (25 * MINUTE, "Hẹn lúc 09:35, đã trễ 25 phút"),
    (2 * HOUR + 40 * MINUTE, "Hẹn lúc 07:20, đã trễ 2 giờ"),
    (11 * HOUR, "Hẹn lúc 10/03/2026 23:00, đã trễ 11 giờ"),
    (3 * DAY, "Hẹn lúc 08/03/2026 10:00, đã trễ 3 ngày"),
])
async def test_cau_ly_do_cua_hen_da_toi_gio(db, officer_user, make_lead, tre, cau):
    await make_lead("lead", "fee", appointment=NOW - tre)

    (action,) = await _actions(db, officer_user)

    assert action["reason"] == cau
    assert (action["type"], action["priority"]) == ("scheduled", "urgent")
    assert action["due_at"] == NOW - tre


@pytest.mark.parametrize("bay_gio, hen, hom_nay", [
    # 05:00 ngày 11 giờ Việt Nam vẫn là ngày 10 theo UTC.
    ("2026-03-10T22:00", "2026-03-11T16:59", "Hẹn lúc 23:59 hôm nay"),
    ("2026-03-10T22:00", "2026-03-11T17:00", None),
    # 10:00 ngày 11: 01:00 sáng ngày 12 giờ Việt Nam vẫn là ngày 11 theo UTC.
    ("2026-03-11T03:00", "2026-03-11T18:00", None),
])
async def test_hom_nay_la_ngay_theo_gio_viet_nam(
    db, officer_user, make_lead, bay_gio, hen, hom_nay
):
    bay_gio, hen = (
        datetime.fromisoformat(v).replace(tzinfo=timezone.utc) for v in (bay_gio, hen)
    )
    await make_lead("lead", contacted_ago=2 * DAY, appointment=hen)

    (action,) = await _actions(db, officer_user, now=bay_gio)

    if hom_nay:
        assert (action["type"], action["priority"]) == ("scheduled", "high")
        assert action["reason"] == hom_nay
    else:
        assert action["type"] == "follow_up"
        assert action["reason"].startswith("Đã hẹn 12/03/2026 ")
    assert action["due_at"] == hen


# =============================================================================
# TÁC VỤ MỖI PHÚT: GIỜ HẸN VỪA QUA
# =============================================================================

@pytest.fixture
def earlier_today() -> datetime:
    """Một mốc đã qua nhưng chắc chắn còn trong hôm nay giờ Việt Nam, chạy test giờ nào
    cũng đúng (kể cả vài giây sau nửa đêm)."""
    now = datetime.now(VN_TZ)
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (start_of_today + (now - start_of_today) / 2).astimezone(timezone.utc)


@pytest_asyncio.fixture
async def make_booked_lead(db, make_lead, statuses, officer_user):
    """Lead có giờ hẹn vừa qua mà cờ trễ chưa bật: đúng trạng thái tác vụ nhắc hẹn để
    lại. ``rows`` là (giờ ghi nhận, giờ hẹn, phương thức), theo thứ tự thời gian."""
    async def _make(name, due_at, rows, **extra) -> models.Lead:
        lead = await make_lead(name, appointment=due_at, **extra)
        for consulted_at, scheduled_at, method in rows:
            db.add(models.Consultation(
                lead_id=lead.id, officer_id=officer_user.id, method=method,
                consultation_date=consulted_at, scheduled_at=scheduled_at,
                consultation_status_id=statuses["consultation"],
            ))
        await db.flush()
        return lead
    return _make


def _run_task() -> dict:
    return cache_tasks.refresh_due_appointments_task.apply().get()


async def _state(lead_id: int) -> tuple:
    """(giờ hẹn, cờ trễ) đọc lại từ CSDL bằng một phiên mới."""
    async with AsyncSessionLocal() as session:
        row = await session.execute(
            select(models.Lead.next_activity_at, models.Lead.is_overdue)
            .where(models.Lead.id == lead_id)
        )
        return tuple(row.one())


async def _cho_toi_khi_bi_chan(session: AsyncSession, luot: asyncio.Task) -> None:
    """Chờ tới khi ``luot`` thật sự đứng đợi khoá. Hỏi ``pg_locks`` vì
    ``pg_stat_activity`` đứng yên trong một giao dịch."""
    for _ in range(100):
        assert not luot.done(), "lượt này phải đứng đợi khoá, không được chạy xong"
        if await session.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("không thấy lượt nào đợi khoá")


async def test_goi_som_hon_gio_hen_thi_khong_con_bao_tre(
    db, officer_user, make_booked_lead, earlier_today
):
    lead = await make_booked_lead("goi-som", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - MINUTE, None, "phone"),
    ])
    await db.commit()

    assert _run_task() == {"checked": 1, "updated": 1, "errors": 0}

    assert await _state(lead.id) == (None, False)
    await db.refresh(lead)
    (action,) = await _actions(db, officer_user, now=datetime.now(timezone.utc))
    assert action["type"] != "scheduled"


async def test_hen_chua_goi_thi_duoc_danh_dau_tre(db, make_booked_lead, earlier_today):
    lead = await make_booked_lead("chua-goi", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
    ])
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (earlier_today, True)
    # Mỗi lead chỉ bị tính lại một lần.
    assert _run_task()["checked"] == 0


async def test_co_hen_ke_tiep_thi_chuyen_sang_hen_do(db, make_booked_lead, earlier_today):
    ke_tiep = datetime.now(timezone.utc) + 2 * HOUR
    lead = await make_booked_lead("hen-tiep", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - MINUTE, ke_tiep, "phone"),
    ])
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (ke_tiep, False)


@pytest.mark.parametrize("cach_giu", ["dang_luu_tu_van", "khoa_dong"])
async def test_dong_dang_bi_khoa_thi_bo_qua_luot_sau_lam_tiep(
    db, officer_user, statuses, make_booked_lead, earlier_today, cach_giu
):
    """Phiên thứ hai giữ lead trong lúc tác vụ chạy. ``dang_luu_tu_van`` chỉ mới chèn
    dòng tư vấn, chưa đụng dòng lead: lượt chưa commit ấy tác vụ không nhìn thấy, nên
    tính lại lúc này là tính sai."""
    bi_giu, ranh = [
        await make_booked_lead(name, earlier_today, [
            (earlier_today - 2 * DAY, earlier_today, "phone"),
        ])
        for name in ("bi-giu", "ranh")
    ]
    await db.commit()

    async with AsyncSessionLocal() as other:
        if cach_giu == "khoa_dong":
            await other.execute(
                select(models.Lead.id).where(models.Lead.id == bi_giu.id).with_for_update()
            )
        else:
            other.add(models.Consultation(
                lead_id=bi_giu.id, officer_id=officer_user.id, method="phone",
                consultation_date=datetime.now(timezone.utc),
                consultation_status_id=statuses["consultation"],
            ))
            await other.flush()

        # Chạy ở luồng khác để bản KHÔNG bỏ qua dòng khoá thì ca này đỏ, chứ không treo.
        luot = asyncio.create_task(asyncio.to_thread(_run_task))
        xong, _ = await asyncio.wait({luot}, timeout=20)
        await other.rollback()
        result = await luot

    assert xong, "tác vụ phải bỏ qua dòng đang bị giữ, không được đứng chờ"
    assert result == {"checked": 1, "updated": 1, "errors": 0}
    assert await _state(ranh.id) == (earlier_today, True)
    assert await _state(bi_giu.id) == (earlier_today, False)

    assert _run_task()["updated"] == 1
    assert await _state(bi_giu.id) == (earlier_today, True)


async def test_mot_lead_loi_csdl_khong_lam_hong_ca_lo(
    db, make_booked_lead, earlier_today, monkeypatch
):
    """Lỗi CSDL làm hỏng giao dịch: thiếu điểm lưu thì mọi lead sau lead lỗi hỏng theo."""
    truoc, loi, sau = [
        await make_booked_lead(name, earlier_today, [
            (earlier_today - 2 * DAY, earlier_today, "phone"),
        ])
        for name in ("truoc", "loi", "sau")
    ]
    await db.commit()
    loi_id, that = loi.id, lead_cache_service.update_lead_cache

    async def _loi_mot_lead(session, lead_id, lead=None):
        if lead_id == loi_id:
            await session.execute(text("SELECT khong_co_cot_nay"))
        await that(session, lead_id, lead)

    monkeypatch.setattr(lead_cache_service, "update_lead_cache", _loi_mot_lead)

    assert _run_task() == {"checked": 3, "updated": 2, "errors": 1}
    assert [(await _state(lead.id))[1] for lead in (truoc, loi, sau)] == [True, False, True]


async def test_lead_hong_co_dinh_khong_chan_lead_khac_va_khong_vuot_tran(
    db, make_booked_lead, earlier_today, monkeypatch
):
    """Số lead hỏng cố định bằng đúng cỡ lô, và hẹn của chúng qua lâu nhất: xếp theo
    thứ tự cố định nào có chúng đứng đầu thì lead khác chờ mãi. Lead hỏng cũng giữ khoá
    tới cuối lượt nên phải tính vào trần."""
    monkeypatch.setattr(cache_tasks, "DUE_APPOINTMENT_BATCH_SIZE", 2)
    hong_1, hong_2, sau_1, sau_2, sau_3 = [
        await make_booked_lead(name, earlier_today - tuoi * DAY, [
            (earlier_today - 9 * DAY, earlier_today - tuoi * DAY, "phone"),
        ])
        for name, tuoi in (("h1", 5), ("h2", 4), ("s1", 3), ("s2", 2), ("s3", 1))
    ]
    await db.commit()
    hong, that = {hong_1.id, hong_2.id}, lead_cache_service.update_lead_cache

    async def _hong_co_dinh(session, lead_id, lead=None):
        if lead_id in hong:
            raise RuntimeError("hỏng có chủ ý")
        await that(session, lead_id, lead)

    monkeypatch.setattr(lead_cache_service, "update_lead_cache", _hong_co_dinh)

    # Mỗi lượt bốc ngẫu nhiên hai lead. Còn một lead lành thì xác suất trượt là 1/3 mỗi
    # lượt, nên cả 60 lượt mà chưa xong thì không phải do rủi.
    lam_duoc = 0
    for _ in range(60):
        ket_qua = _run_task()
        assert ket_qua["checked"] == 2 == ket_qua["updated"] + ket_qua["errors"]
        lam_duoc += ket_qua["updated"]
        if lam_duoc == 3:
            break
    assert [(await _state(lead.id))[1] for lead in (sau_1, sau_2, sau_3)] == [True] * 3
    assert [(await _state(lead.id))[1] for lead in (hong_1, hong_2)] == [False] * 2


async def test_xoa_luot_tu_van_tinh_tren_lead_doc_lai_sau_khi_co_khoa(
    db, make_booked_lead, earlier_today, admin_user
):
    """Cổng quyền nạp lead lúc giờ hẹn còn là A. Lượt xoá đứng đợi khoá, người giữ khoá
    chuyển lead sang hẹn B rồi mới nhả. Xoá đúng lượt mang hẹn B thì phép tính trả về A:
    trùng với bản cũ trong phiên, nên không đọc lại dưới khoá là không ghi xuống và lead
    giữ hẹn của lượt đã xoá."""
    hen_a, hen_b = earlier_today - DAY, earlier_today
    lead = await make_booked_lead("lead", hen_a, [
        (earlier_today - 4 * DAY, hen_a, "phone"),
        (earlier_today - 3 * DAY, hen_b, "phone"),
    ])
    luot_b = await db.scalar(
        select(models.Consultation.id).where(
            models.Consultation.lead_id == lead.id, models.Consultation.scheduled_at == hen_b
        )
    )
    await db.commit()

    async with AsyncSessionLocal() as giu, AsyncSessionLocal() as xoa:
        cu = await lead_service.get_lead_by_id_shallow(xoa, lead.id)
        assert (cu.next_activity_at, cu.is_overdue) == (hen_a, False)
        dang_giu = await LeadRepository(giu).get_by_id_for_update(lead.id)

        luot = asyncio.create_task(
            lead_service.delete_consultation(xoa, lead.id, luot_b, admin_user)
        )
        await _cho_toi_khi_bi_chan(giu, luot)
        await lead_cache_service.update_lead_cache(giu, lead.id, dang_giu)
        await giu.commit()
        assert await _state(lead.id) == (hen_b, True)

        await luot
        await xoa.commit()

    assert await _state(lead.id) == (hen_a, True)


async def test_luot_luu_cho_khoa_qua_gio_hen_thi_tinh_theo_gio_that(
    db, make_booked_lead, earlier_today
):
    """Lượt lưu mở giao dịch TRƯỚC giờ hẹn, chờ khoá lead tới SAU giờ hẹn mới được tính.
    ``now()`` của giao dịch ấy vẫn đứng ở trước giờ hẹn: tính bằng nó thì hẹn cũ đã gọi
    rồi vẫn là "hẹn tương lai", đè lên kết quả đúng mà tác vụ vừa ghi."""
    lead = await make_booked_lead("lead", None, [(earlier_today - 2 * DAY, None, "phone")])
    await db.commit()

    async with AsyncSessionLocal() as luot_luu:
        mo_luc = await luot_luu.scalar(select(func.now()))
        gio_hen = mo_luc + timedelta(seconds=1)
        # Hẹn này đã có lượt gọi sớm hơn giờ hẹn thay thế.
        db.add_all([
            models.Consultation(
                lead_id=lead.id, officer_id=lead.assigned_officer_id, method="phone",
                consultation_date=mo_luc - 2 * MINUTE, scheduled_at=gio_hen,
                consultation_status_id=lead.consultation_status_id,
            ),
            models.Consultation(
                lead_id=lead.id, officer_id=lead.assigned_officer_id, method="phone",
                consultation_date=mo_luc - MINUTE,
                consultation_status_id=lead.consultation_status_id,
            ),
        ])
        await db.commit()

        async with AsyncSessionLocal() as giu:
            await LeadRepository(giu).get_by_id_for_update(lead.id)
            luot = asyncio.create_task(LeadRepository(luot_luu).get_by_id_for_update(lead.id))
            await _cho_toi_khi_bi_chan(giu, luot)
            await giu.execute(text("SELECT pg_sleep(1.5)"))
            await giu.rollback()
            da_khoa = await luot
        assert await luot_luu.scalar(select(func.now())) == mo_luc < gio_hen

        await lead_cache_service.update_lead_cache(luot_luu, lead.id, da_khoa)
        await luot_luu.commit()

    assert await _state(lead.id) == (None, False)


# Chậm hẳn hai ngày để giờ hẹn dưới đây luôn là "chưa tới" với máy ứng dụng.
@pytest.mark.parametrize("lech", [-2 * DAY, 2 * HOUR])
async def test_dong_ho_may_ung_dung_lech_voi_csdl(
    db, make_booked_lead, earlier_today, monkeypatch, lech
):
    """Cờ trễ theo đồng hồ CSDL. Máy ứng dụng chạy chậm: hẹn đã qua vẫn được bật cờ nên
    không bị tính đi tính lại mỗi phút. Chạy nhanh: hẹn kế tiếp chưa tới giờ không bị
    báo trễ sớm rồi kẹt ở đó."""
    ke_tiep = datetime.now(timezone.utc) + HOUR
    chua_goi = await make_booked_lead("chua-goi", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
    ])
    hen_tiep = await make_booked_lead("hen-tiep", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - MINUTE, ke_tiep, "phone"),
    ])
    await db.commit()

    class DongHoLech(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + lech

    # Mô-đun này không dùng tới ``datetime``; đặt sẵn để ai lấy lại giờ máy thì ca này đỏ.
    monkeypatch.setattr(lead_cache_service, "datetime", DongHoLech, raising=False)

    assert _run_task()["updated"] == 2
    assert await _state(chua_goi.id) == (earlier_today, True)
    assert await _state(hen_tiep.id) == (ke_tiep, False)
    assert _run_task()["checked"] == 0


async def test_co_tre_ket_lai_thi_duoc_go(db, make_booked_lead, earlier_today):
    """Lượt lưu đọc lead trước khi tác vụ bật cờ rồi mới ghi thì cờ trễ kẹt lại cạnh một
    hẹn tương lai (hoặc không còn hẹn). Lượt phút sau phải gỡ, không đợi tới đêm."""
    tuong_lai = datetime.now(timezone.utc) + DAY
    hen_moi = await make_booked_lead("hen-moi", tuong_lai, [
        (earlier_today, tuong_lai, "phone"),
    ], is_overdue=True)
    het_hen = await make_booked_lead("het-hen", None, [
        (earlier_today, None, "phone"),
    ], is_overdue=True)
    await db.commit()

    assert _run_task()["updated"] == 2
    assert await _state(hen_moi.id) == (tuong_lai, False)
    assert await _state(het_hen.id) == (None, False)
    assert _run_task()["checked"] == 0


async def test_khong_dung_toi_lead_khong_can_tinh_lai(db, make_booked_lead, earlier_today):
    """Đã đánh dấu trễ, hẹn chưa tới, không hẹn, đã xoá: không đọc lại mỗi phút."""
    tuong_lai = datetime.now(timezone.utc) + DAY
    await make_booked_lead("da-tre", earlier_today, [], is_overdue=True)
    await make_booked_lead("chua-toi", tuong_lai, [])
    await make_booked_lead("khong-hen", None, [])
    await make_booked_lead("da-xoa", earlier_today, [], deleted_at=earlier_today)
    await db.commit()

    assert _run_task() == {"checked": 0, "updated": 0, "errors": 0}


async def test_moi_luot_co_tran_phan_du_de_luot_sau(
    db, make_booked_lead, earlier_today, monkeypatch
):
    monkeypatch.setattr(cache_tasks, "DUE_APPOINTMENT_BATCH_SIZE", 2)
    leads = [
        await make_booked_lead(f"lead-{i}", earlier_today, [
            (earlier_today - DAY, earlier_today, "phone"),
        ])
        for i in range(3)
    ]
    await db.commit()

    assert _run_task() == {"checked": 2, "updated": 2, "errors": 0}
    assert sorted([(await _state(lead.id))[1] for lead in leads]) == [False, True, True]
    assert _run_task() == {"checked": 1, "updated": 1, "errors": 0}
    assert [(await _state(lead.id))[1] for lead in leads] == [True] * 3


@pytest.mark.parametrize("cach_khoa", ["tac_vu_moi_phut", "mot_lead"])
async def test_khoa_dong_tra_ve_gia_tri_moi_khong_phai_ban_cu_trong_phien(
    db, make_booked_lead, earlier_today, cach_khoa
):
    """``mot_lead`` là hàm khoá chung của mọi đường sửa lead và ghi tư vấn."""
    lead = await make_booked_lead("lead", earlier_today, [])
    await db.commit()
    async with AsyncSessionLocal() as other:
        await other.execute(
            text("UPDATE lead SET lead_score = 88 WHERE id = :id"), {"id": lead.id}
        )
        await other.commit()

    repo = LeadRepository(db)
    if cach_khoa == "mot_lead":
        locked = await repo.get_by_id_for_update(lead.id)
    else:
        (locked,) = await repo.lock_leads_with_outdated_overdue_flag(10)

    assert locked is lead
    assert locked.lead_score == 88


async def test_tac_vu_chay_moi_phut_trong_beat_schedule():
    entries = [
        entry for entry in celery_app.conf.beat_schedule.values()
        if entry["task"] == cache_tasks.refresh_due_appointments_task.name
    ]

    assert len(entries) == 1, "tác vụ tính lại giờ hẹn phải có đúng một lịch chạy"
    assert entries[0]["schedule"] == 60.0
    # Lượt tồn quá một nhịp phải bị bỏ, không dồn hàng khi máy bận.
    assert entries[0]["options"] == {"queue": "default", "expires": 60}


# =============================================================================
# PHÉP TÌM HẸN CÒN SỐNG: DÒNG DO HỆ THỐNG TỰ GHI
# =============================================================================

async def test_dong_he_thong_khong_lam_mat_hen_hom_nay(db, make_booked_lead, earlier_today):
    """Hồ sơ được nộp sau lần gọi cuối: hẹn hôm nay vẫn phải báo khi tới giờ."""
    lead = await make_booked_lead("lead", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - MINUTE, None, "system"),
    ])
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (earlier_today, True)


async def test_luot_goi_lai_da_bi_xoa_thi_hen_hom_nay_con_song(
    db, make_booked_lead, earlier_today
):
    """Lượt gọi lại ghi nhầm rồi xoá: không tính là đã gọi, dù dòng hệ thống đứng sau."""
    lead = await make_booked_lead("lead", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - 2 * MINUTE, None, "phone"),
        (earlier_today - MINUTE, None, "system"),
    ])
    await db.execute(
        update(models.Consultation)
        .where(
            models.Consultation.lead_id == lead.id,
            models.Consultation.consultation_date == earlier_today - 2 * MINUTE,
        )
        .values(deleted_at=datetime.now(timezone.utc))
    )
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (earlier_today, True)


async def test_da_goi_lai_roi_moi_co_dong_he_thong_thi_hen_van_het(
    db, make_booked_lead, earlier_today
):
    """Dòng hệ thống không làm sống lại một hẹn mà người thật đã gọi."""
    lead = await make_booked_lead("lead", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
        (earlier_today - 2 * MINUTE, None, "phone"),
        (earlier_today - MINUTE, None, "system"),
    ])
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (None, False)


@pytest.mark.parametrize("luot_co_hen_ghi_sau, con_song", [(False, False), (True, True)])
async def test_hai_luot_goi_trung_gio_thi_luot_ghi_sau_la_moi_nhat(
    db, make_booked_lead, earlier_today, luot_co_hen_ghi_sau, con_song
):
    """Hai lượt người thật cùng thời điểm rồi tới dòng hệ thống: chỉ lượt ghi SAU được
    coi là lượt gọi mới nhất, hẹn của lượt ghi trước đã bị nó thay."""
    cung_luc = earlier_today - 2 * MINUTE
    rows = [(cung_luc, earlier_today, "phone"), (cung_luc, None, "phone")]
    lead = await make_booked_lead("lead", earlier_today, [])
    for consulted_at, scheduled_at, method in [
        *(rows[::-1] if luot_co_hen_ghi_sau else rows),
        (earlier_today - MINUTE, None, "system"),
    ]:
        db.add(models.Consultation(
            lead_id=lead.id, officer_id=lead.assigned_officer_id, method=method,
            consultation_date=consulted_at, scheduled_at=scheduled_at,
            consultation_status_id=lead.consultation_status_id,
        ))
        await db.flush()  # từng dòng một, để thứ tự id đúng thứ tự ghi
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == ((earlier_today, True) if con_song else (None, False))


async def test_hen_tuan_truoc_co_dong_he_thong_thi_khong_bao_tre(
    db, make_booked_lead, earlier_today
):
    """Lead đã sang khâu hồ sơ còn một hẹn cũ mà chỉ dòng hệ thống đứng sau. Nếu bỏ hẳn
    dòng hệ thống khỏi phép tìm, các hẹn ấy đồng loạt sống lại thành "quá hạn"."""
    tuan_truoc = earlier_today - 7 * DAY
    lead = await make_booked_lead("lead", tuan_truoc, [
        (tuan_truoc - DAY, tuan_truoc, "phone"),
        (tuan_truoc + HOUR, None, "system"),
    ], status="admission")
    await db.commit()

    assert _run_task()["updated"] == 1
    assert await _state(lead.id) == (None, False)


@pytest.mark.parametrize("bay_gio, hen, con_song", [
    # 08:00 ngày 11 giờ Việt Nam; hẹn 06:00 cùng ngày, theo UTC là ngày hôm trước.
    ("2026-03-11T01:00Z", "2026-03-10T23:00Z", True),
    # Đúng 0 giờ hôm nay còn thuộc hôm nay, một phút trước đó thì không.
    ("2026-03-11T01:00Z", "2026-03-10T17:00Z", True),
    ("2026-03-11T01:00Z", "2026-03-10T16:59Z", False),
    # 05:00 ngày 11; hẹn 20:00 hôm qua, theo UTC vẫn cùng ngày.
    ("2026-03-10T22:00Z", "2026-03-10T13:00Z", False),
])
async def test_hen_hom_nay_tinh_theo_ngay_viet_nam(
    db, make_booked_lead, bay_gio, hen, con_song
):
    hen = datetime.fromisoformat(hen)
    lead = await make_booked_lead("lead", hen, [
        (hen - 2 * DAY, hen, "phone"),
        (hen - MINUTE, None, "system"),
    ])

    assert await LeadRepository(db)._earliest_pending_scheduled(
        lead.id, datetime.fromisoformat(bay_gio)
    ) == (hen if con_song else None)


async def test_hen_cua_ngay_cu_duoc_don_luc_sang_ngay():
    """Hẹn chỉ còn sống nhờ luật "trong ngày" hết sống lúc 0 giờ mà cờ vẫn khớp, nên tác
    vụ mỗi phút không thấy; lượt tính lại toàn bộ phải chạy ngay sau 0 giờ Việt Nam."""
    (entry,) = [
        entry for entry in celery_app.conf.beat_schedule.values()
        if entry["task"] == cache_tasks.recalculate_lead_caches_task.name
    ]

    assert (entry["schedule"].hour, entry["schedule"].minute) == ({0}, {5})
    assert celery_app.conf.timezone == VN_TZ.key
    assert celery_app.conf.enable_utc is False


async def test_ca_lo_deu_hong_thi_ghi_muc_error(
    db, make_booked_lead, earlier_today, monkeypatch, caplog
):
    """Không lead nào làm được mà tác vụ vẫn báo thành công, nên dấu vết duy nhất là
    nhật ký."""
    await make_booked_lead("lead", earlier_today, [
        (earlier_today - 2 * DAY, earlier_today, "phone"),
    ])
    await db.commit()

    async def _hong(*_args, **_kwargs):
        raise RuntimeError("hỏng có chủ ý")

    monkeypatch.setattr(lead_cache_service, "update_lead_cache", _hong)
    with caplog.at_level(logging.INFO, logger="refresh_due_appointments_task"):
        assert _run_task() == {"checked": 1, "updated": 0, "errors": 1}
    assert [r for r in caplog.records if r.levelno == logging.ERROR and "made no progress" in r.getMessage()]


# =============================================================================
# LỊCH THÁNG CẠNH THẺ VIỆC ƯU TIÊN
# =============================================================================

async def test_lich_thang_theo_gio_viet_nam(db, officer_user, make_lead):
    """Cùng một hẹn thì lịch và thẻ việc phải ghi cùng một giờ; hẹn lúc sáng sớm không
    được rơi sang ngày hay tháng trước."""
    rang_sang = datetime(2026, 4, 1, 0, 30, tzinfo=VN_TZ)
    muoi_gio = datetime(2026, 4, 10, 10, 0, tzinfo=VN_TZ)
    await make_lead("rang-sang", appointment=rang_sang)
    await make_lead("muoi-gio", appointment=muoi_gio)
    await db.commit()
    ctx = SimpleNamespace(effective_officer_ids=[officer_user.id])
    # Đọc lại từ CSDL: cột trả về giờ UTC, còn đối tượng vừa tạo vẫn mang giờ Việt Nam.
    db.expire_all()

    thang_tu = await officer_service.get_upcoming_activities(db, ctx, month=4, year=2026)
    assert [(a["date"], a["time"], a["day"]) for a in thang_tu["activities"]] == [
        ("2026-04-01", "00:30", 1),
        ("2026-04-10", "10:00", 10),
    ]
    assert sorted(thang_tu["dates_with_activities"]) == [1, 10]

    thang_ba = await officer_service.get_upcoming_activities(db, ctx, month=3, year=2026)
    assert thang_ba["activities"] == []
