# tests/services/test_open_appointment.py
"""Hẹn còn hiệu lực: MỘT luật, ba nơi dùng (giờ hẹn của lead, tác vụ nhắc, nút Dời / Huỷ và cổng
máy chủ của nó). Chạy trên CSDL thật.

- Bảng ca: mỗi dòng là một lịch sử liên hệ, "bây giờ" đặt sẵn, hỏi cả giờ hẹn của lead lẫn cờ trên
  dòng thời gian. Hai nơi trả lời khác nhau là ca đỏ.
- Tác vụ nhắc chạy bằng đúng tác vụ Celery (phiên và engine riêng), giờ thật. Ca "không nhận tin lần
  hai" chạy cả bộ gửi thật, đếm tin nằm trong CSDL.
- Dời / Huỷ / Sửa qua ``update_consultation``, giữ hẹn qua ``add_consultation``; các ca cuối qua HTTP
  thật.
"""
import asyncio
import csv
import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, nullcontext, suppress
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from itertools import count
from pathlib import Path
from typing import List, NamedTuple, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import sentry_sdk
from celery.app.task import Context
from kombu import Connection
from sentry_sdk.transport import Transport
from sqlalchemy import delete, event, func, select, text, update

from app import models, schemas
from app.config import settings
from app.constants.admission_circular import VN_TZ
from app.core.event_catalog import EVENT_CATALOG
from app.core.events import SystemEvents
from app.core.sentry_init import init_sentry
from app.database import RedisUnavailableError
from app.repositories.lead_repository import LeadRepository
from app.repositories.notification_delivery_repository import NotificationDeliveryRepository
from app.repositories.notification_repository import NotificationRepository
from app.routers import zalo_webhooks
from app.services import (
    admission_service, lead_cache_service, lead_service, notification_channels, notification_circuit_breaker,
    notification_delivery_service, notification_dispatcher, notification_quota_service,
)
from app.services.notification_channels.base import ChannelResult
from app.services.notification_delivery_service import enqueue_deliveries, replay_delivery
from app.services.notification_payloads import EventPayload
from app.services.notification_recipients import EXTERNAL_RESOLVER_REGISTRY, ResolvedRecipient
from app.tasks import delivery_tasks, notification_tasks
from app.tasks.notification_tasks import check_consultation_reminders_task
from app.utils.exceptions import BadRequest, ConflictError, PermissionDeniedError
from tests._cho_khoa import chay_tien_trinh_khac, cho_bi_chan, dang_cho, mo_phien, pid_cua
from tests.fixtures.constants import AuthURLs, LeadsURLs
from tests.fixtures.goc_repo import goc_repo_co
from tests.fixtures.users import get_auth_headers

pytestmark = pytest.mark.asyncio

DANH_MUC = Path(__file__).resolve().parents[2] / "scripts" / "data" / "consultation_status_v3.csv"
SECOND, MINUTE, HOUR, DAY = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


def gio(hhmm: str, ngay: int = 0) -> datetime:
    """Giờ Việt Nam của ngày D (11-03-2026) cộng ``ngay``."""
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 3, 11, h, m, tzinfo=VN_TZ) + ngay * DAY


NOW = gio("10:30")


class Luot(NamedTuple):
    """Một lượt liên hệ, theo thứ tự GHI vào hệ thống (id tăng dần)."""

    ten: str
    luc: datetime
    ket_qua: Optional[str] = "sts05"
    hen: Optional[datetime] = None
    method: Optional[str] = "phone"
    da_xoa: bool = False


def goi_hut(luc: datetime, hen: Optional[datetime] = None, ten: str = "H", **kw) -> Luot:
    return Luot(ten, luc, "sts01", hen, **kw)


def noi_chuyen(luc: datetime, hen: Optional[datetime] = None, ten: str = "N", **kw) -> Luot:
    return Luot(ten, luc, "sts03", hen, **kw)


def he_thong(luc: datetime, ket_qua: str = "sts07") -> Luot:
    return Luot("S", luc, ket_qua, method="system")


@pytest_asyncio.fixture
async def danh_muc(db, seeded_dependencies):
    """Danh mục trạng thái CHUẨN: luật dựa vào mã và cờ ``is_final`` thật."""
    db.add_all([
        models.PipelineStage(id=f"stg0{so}", name=f"Khâu {so}", order=100 + so) for so in range(3, 8)
    ])
    await db.flush()
    with open(DANH_MUC, encoding="utf-8", newline="") as tep:
        for dong in csv.DictReader(tep):
            await db.merge(models.ConsultationStatus(
                id=dong["id"], name=dong["name"], color_code=dong["color_code"], phase=dong["phase"],
                stage_id=None if dong["stage_id"] == "NULL" else dong["stage_id"],
                outcome_type=dong["outcome_type"], status_type=dong["status_type"],
                **{co: dong[co] == "true" for co in ("is_final", "is_universal", "updates_pipeline")},
            ))
    await db.flush()


@pytest_asyncio.fixture
async def tao_lead(db, danh_muc, seeded_dependencies, officer_user):
    so = count(1)

    async def _tao(luot: List[Luot], nguoi_ghi: Optional[int] = None):
        """Trả ``(lead, {tên lượt: id})``. Lead của ``officer_user``, mọi lượt do cán bộ ấy ghi."""
        thu = next(so)
        lead = models.Lead(
            full_name=f"Lead {thu}", phone=f"09000000{thu:02d}", source="Website",
            unit_id=seeded_dependencies["unit_id"], status="contacted",
            consultation_status_id="sts05", pipeline_stage_id="stg02",
            assigned_officer_id=officer_user.id, assigned_at=NOW,
        )
        db.add(lead)
        await db.flush()
        ma = {}
        for mot in luot:
            dong = models.Consultation(
                lead_id=lead.id, officer_id=nguoi_ghi or officer_user.id, method=mot.method,
                consultation_date=mot.luc, scheduled_at=mot.hen, consultation_status_id=mot.ket_qua,
                deleted_at=mot.luc if mot.da_xoa else None,
            )
            db.add(dong)
            await db.flush()  # từng dòng một, để id theo đúng thứ tự ghi
            ma[mot.ten] = dong.id
        return lead, ma

    return _tao


@pytest.fixture
def dong_ho(monkeypatch):
    """Đặt giờ CSDL mà luật hẹn dùng, để ca không phụ thuộc giờ chạy."""
    def _dat(now: datetime) -> None:
        monkeypatch.setattr(LeadRepository, "get_db_clock", AsyncMock(return_value=now))

    _dat(NOW)
    return _dat


async def _con_hieu_luc(db, lead, now=NOW) -> list:
    return [hen.id for hen in await LeadRepository(db).get_open_appointments(lead.id, now)]


async def _luot(db, ma_luot: int, *cot):
    """Đọc thẳng CSDL, không qua đối tượng đang nằm trong phiên."""
    dong = await db.execute(
        select(*[getattr(models.Consultation, ten) for ten in cot])
        .where(models.Consultation.id == ma_luot)
    )
    gia_tri = tuple(dong.one())
    return gia_tri[0] if len(cot) == 1 else gia_tri


async def _gio_hen_cua_lead(db, lead) -> tuple:
    dong = await db.execute(
        select(models.Lead.next_activity_at, models.Lead.is_overdue).where(models.Lead.id == lead.id)
    )
    return tuple(dong.one())


async def _nhat_ky(db, lead) -> list:
    """Lịch sử mà tab lịch sử của lead đọc: ``[(giờ cũ, giờ mới, lý do)]``."""
    dong = await db.execute(
        select(models.EntityAuditLog.changes, models.EntityAuditLog.reason)
        .where(models.EntityAuditLog.entity_type == "Lead", models.EntityAuditLog.entity_id == lead.id)
        .order_by(models.EntityAuditLog.id)
    )
    return [
        (*(gio_hen and datetime.fromisoformat(gio_hen) for gio_hen in (
            thay["scheduled_at"]["old"], thay["scheduled_at"]["new"])), ly_do)
        for thay, ly_do in dong.all()
    ]


async def _sua(db, lead, ma_luot, nguoi, **du_lieu):
    return await lead_service.update_consultation(
        db, lead.id, ma_luot, schemas.ConsultationUpdate(**du_lieu), nguoi
    )


async def _so_luot(db, lead) -> int:
    return await db.scalar(
        select(func.count()).select_from(models.Consultation).where(models.Consultation.lead_id == lead.id)
    )


async def _co_tren_dong_thoi_gian(db, lead, nguoi) -> dict:
    await db.flush()
    db.expunge_all()  # đọc từ CSDL, không dùng bản đang nằm trong phiên
    return {
        muc["data"]["id"]: muc["data"]
        for muc in await lead_service.get_lead_timeline(db, lead.id, nguoi)
        if muc["type"] == "consultation"
    }


# =============================================================================
# BẢNG CA LỊCH SỬ
# =============================================================================

A = Luot("A", gio("09:00"), hen=gio("14:30"))
A_XA = Luot("A", gio("09:00"), hen=gio("14:30", 14))
A_MOT = Luot("A", gio("09:00"), hen=gio("14:30", 2))
A_HOM_QUA = Luot("A", gio("09:00", -1), hen=gio("14:30", -1))
A_LE_GIAY = A._replace(hen=A.hen + 50 * SECOND)  # hẹn lưu từ trước khi giờ hẹn được cắt tới phút

BANG_CA = [
    ("chi_co_hen", [A], NOW, "A", False),
    ("da_noi_chuyen_som", [A, noi_chuyen(gio("10:00"))], NOW, None, False),
    ("goi_som_khong_gap", [A, goi_hut(gio("10:00"))], NOW, "A", False),
    ("nhan_tin_khong_tra_loi", [A, Luot("H", gio("10:00"), "sts15")], NOW, "A", False),
    ("goi_hut_dat_gio_moi", [A, goi_hut(gio("10:00"), gio("09:00", 1))], NOW, "H", False),
    # Từ 15 phút trước giờ hẹn trở đi là đã gọi đúng hẹn, dù không gặp.
    ("goi_hut_truoc_16_phut", [A, goi_hut(gio("14:14"))], gio("14:40"), "A", True),
    ("goi_hut_truoc_15_phut", [A, goi_hut(gio("14:15"))], gio("14:40"), None, False),
    ("goi_hut_sau_gio_hen", [A, goi_hut(gio("14:32"))], gio("14:40"), None, False),
    # Mốc ấy tính tới phút: hẹn lưu 14:30:50 cũng hiện là 14:30 nên xử y như hẹn 14:30.
    ("goi_hut_14_14_59", [A, goi_hut(gio("14:15") - SECOND)], gio("14:40"), "A", True),
    ("goi_hut_14_14_59_hen_le_giay", [A_LE_GIAY, goi_hut(gio("14:15") - SECOND)], gio("14:40"), "A", True),
    ("goi_hut_14_15_00_hen_le_giay", [A_LE_GIAY, goi_hut(gio("14:15"))], gio("14:40"), None, False),
    ("goi_hut_14_15_30_hen_le_giay", [A_LE_GIAY, goi_hut(gio("14:15") + 30 * SECOND)], gio("14:40"), None, False),
    ("dong_he_thong_sau", [A, he_thong(gio("10:00"))], NOW, "A", False),
    ("goi_hut_roi_qua_gio", [A, goi_hut(gio("10:00"))], gio("15:00"), "A", True),
    ("goi_hut_roi_sang_ngay", [A, goi_hut(gio("10:00"))], gio("00:10", 1), None, False),
    ("khong_goi_lai_sang_ngay", [A], gio("08:00", 1), "A", True),
    ("hom_qua_co_dong_he_thong", [A_HOM_QUA, he_thong(gio("16:00", -1))], NOW, None, False),
    ("hen_xa_da_noi_chuyen", [A_XA, noi_chuyen(gio("10:00"))], NOW, None, False),
    ("hen_xa_goi_hut", [A_XA, goi_hut(gio("10:00"))], NOW, "A", False),
    ("luot_moi_dat_hen_xa_hon", [
        Luot("A", gio("09:00"), hen=gio("14:30", 1)), noi_chuyen(gio("10:00"), gio("14:30", 14)),
    ], NOW, "N", False),
    ("luot_dat_gio_moi_bi_xoa", [
        A, goi_hut(gio("10:00"), gio("16:00"), da_xoa=True),
    ], NOW, "A", False),
    ("trung_gio_ghi_luot_ghi_sau_thang", [A, noi_chuyen(A.luc)], NOW, None, False),
    ("trung_gio_ghi_hen_ghi_sau", [noi_chuyen(A.luc), A], NOW, "A", False),
    # Hẹn từ hôm qua về trước cũng xếp "sau" theo (giờ ghi, id): còn cả hai thì lead và nút theo hẹn
    # này mà tác vụ lại nhắc hẹn kia.
    ("trung_gio_ghi_hen_hom_qua_va_hen_hom_nay", [
        A_HOM_QUA, Luot("B", A_HOM_QUA.luc, hen=gio("14:30")),
    ], NOW, "B", False),
    ("trung_gio_ghi_hen_hom_nay_ghi_truoc", [
        Luot("B", A_HOM_QUA.luc, hen=gio("14:30")), A_HOM_QUA,
    ], NOW, "A", True),
    ("trung_gio_ghi_hom_qua_goi_hut_ghi_sau", [A_HOM_QUA, goi_hut(A_HOM_QUA.luc)], NOW, None, False),
    ("luot_sau_ket_qua_trong", [A, Luot("N", gio("10:00"), None)], NOW, None, False),
    ("luot_sau_bao_da_huy", [A, Luot("N", gio("10:00"), "sts19")], NOW, None, False),
    ("hen_o_ket_qua_ket_thuc", [A._replace(ket_qua="sts20")], NOW, None, False),
    ("hen_o_ket_qua_da_huy", [A._replace(ket_qua="sts19")], NOW, None, False),
    ("luot_ghi_lui_ngay", [A, noi_chuyen(gio("08:00"))], NOW, "A", False),
    ("hen_bi_xoa", [A._replace(da_xoa=True)], NOW, None, False),
    # Cột ``method`` trống là lượt của người thật.
    ("luot_sau_method_trong", [A, noi_chuyen(gio("10:00"), method=None)], NOW, None, False),
    *[(f"he_thong_bao_{ma}", [A_MOT, he_thong(gio("10:00"), ma)], NOW, None, False)
      for ma in ("sts08", "sts11", "sts12")],
    *[(f"he_thong_ghi_{ma}", [A_MOT, he_thong(gio("10:00"), ma)], NOW, "A", False)
      for ma in ("sts07", "sts16", "sts18", "sts20")],
    ("dat_hen_sau_khi_rut_ho_so", [
        A_MOT, he_thong(gio("10:00"), "sts08"), noi_chuyen(gio("10:20"), gio("09:00", 5)),
    ], NOW, "N", False),
    ("hom_qua_luot_goi_lai_bi_xoa", [
        A_HOM_QUA, noi_chuyen(gio("16:00", -1), da_xoa=True),
    ], NOW, "A", True),
    # 05:00 ngày D, hẹn 20:00 hôm qua: theo UTC vẫn cùng ngày nên dễ bị tính là "hôm nay".
    ("ngay_theo_gio_viet_nam", [
        A_HOM_QUA._replace(hen=gio("20:00", -1)), he_thong(gio("21:00", -1)),
    ], gio("05:00"), None, False),
]


async def test_bang_ca_lich_su(db, tao_lead, dong_ho, officer_user):
    """Ba nơi cùng trả lời đúng cho từng lịch sử. Gộp một ca vì mỗi ca dựng lại CSDL hơn hai giây;
    ca nào sai thì in tên ca ấy."""
    sai = []
    for ten, luot, now, con_lai, tre in BANG_CA:
        lead, ma = await tao_lead(luot)
        dong_ho(now)
        dang_hen = [ma[con_lai]] if con_lai else []
        gio_hen = next((mot.hen for mot in luot if mot.ten == con_lai), None)

        hieu_luc = await _con_hieu_luc(db, lead, now)
        await lead_cache_service.update_lead_cache(db, lead.id, lead)
        cua_lead = (lead.next_activity_at, lead.is_overdue)
        muc = await _co_tren_dong_thoi_gian(db, lead, officer_user)
        to_noi = [i for i, co in muc.items() if co["is_active_appointment"]]
        # Lượt của chính mình: hẹn còn hiệu lực là dời / huỷ được, kể cả khi sau nó còn lượt gọi hụt.
        doi_duoc = [i for i, co in muc.items() if co["can_reschedule"]]

        for noi, thuc_te, mong_doi in [
            ("danh sách hẹn", hieu_luc, dang_hen),
            ("giờ hẹn của lead", cua_lead, (gio_hen, tre)),
            ("cờ tô nổi", to_noi, dang_hen),
            ("nút dời", doi_duoc, dang_hen),
        ]:
            if thuc_te != mong_doi:
                sai.append(f"[{ten}] {noi}: {thuc_te}, phải là {mong_doi}")
    assert not sai, "\n".join(sai)


# =============================================================================
# KHÁCH RỜI LUỒNG: GIỜ HẸN LƯU TRÊN LEAD MẤT NGAY
# =============================================================================
# Bảng ca trên tự gọi hàm tính lại nên không thấy được nơi ghi mốc hồ sơ quên gọi nó. Quên thì nút Huỷ
# đã mất mà khung nhắc vẫn bật lên giục gọi, không ai gỡ được tới khi qua giờ hẹn.

async def test_moc_ho_so_bao_khach_roi_luong_thi_lead_het_hen_ngay(
    db, tao_lead, dong_ho, officer_user
):
    sai = []
    for su_kien in ("profile_enrolled", "profile_withdrawn", "student_dropped"):
        for hen, tre in ((A_MOT, False), (A_HOM_QUA, True)):
            lead, _ = await tao_lead([hen])
            await lead_cache_service.update_lead_cache(db, lead.id, lead)
            assert await _gio_hen_cua_lead(db, lead) == (hen.hen, tre)

            await admission_service._create_admission_milestone_consultation(
                db=db, lead=lead, event=su_kien, actor=officer_user,
                profile_id=1, student_code="SV1", reason="khách đổi ý",
            )

            con_lai = await _gio_hen_cua_lead(db, lead)
            if con_lai != (None, False):
                sai.append(f"[{su_kien}, hẹn trễ: {tre}] còn {con_lai}")
    assert not sai, "\n".join(sai)


async def test_rut_ho_so_thi_lead_het_hen_ngay(db, tao_lead, dong_ho, admin_user):
    lead, _ = await tao_lead([A_MOT])
    await lead_cache_service.update_lead_cache(db, lead.id, lead)
    ho_so = models.AdmissionProfile(
        lead_id=lead.id, status="submitted", citizen_id="200000000001", academic_year=2026,
        version=1, applied_rules={"min_gpa": 0, "mandatory_docs": []},
    )
    db.add(ho_so)
    await db.flush()

    await admission_service.withdraw_profile(
        db=db, profile_id=ho_so.id, actor=admin_user,
        data={"reason": "Khách đổi ý, không học nữa", "version": 1},
    )

    assert await _gio_hen_cua_lead(db, lead) == (None, False)


# =============================================================================
# HUỶ
# =============================================================================

@pytest.mark.parametrize("cach_huy", [
    {"scheduled_at": None}, {"status_id": "sts19", "scheduled_at": None},
], ids=["nut_huy", "tab_chua_tai_lai"])
async def test_huy_chi_bo_gio_con_ket_qua_va_ly_do_giu_nguyen(
    db, tao_lead, dong_ho, officer_user, cach_huy
):
    """Bấm lần hai (người khác vừa huỷ, tab cũ chưa tải lại) cũng không đổi gì thêm."""
    lead, ma = await tao_lead([A._replace(ket_qua="sts04")])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"])
        .values(loss_reason_code="PRICE_HIGH", loss_reason_note="chê học phí")
    )

    for _ in range(2):
        await _sua(db, lead, ma["A"], officer_user, **cach_huy)
        assert await _luot(
            db, ma["A"], "scheduled_at", "consultation_status_id", "loss_reason_code", "loss_reason_note"
        ) == (None, "sts04", "PRICE_HIGH", "chê học phí")

    assert (lead.next_activity_at, lead.is_overdue) == (None, False)
    assert await _nhat_ky(db, lead) == [(A.hen, None, f"Huỷ lịch hẹn (lượt tư vấn #{ma['A']})")]


@pytest.mark.parametrize("cach_huy", [
    {"scheduled_at": None}, {"status_id": "sts19", "scheduled_at": None},
], ids=["nut_huy", "tab_chua_tai_lai"])
@pytest.mark.parametrize("gio_cu", [A.hen, None], ids=["con_gio", "nguoi_khac_vua_bo_gio"])
async def test_quan_ly_huy_hen_da_bi_hen_khac_thay_thi_duoc_bao_tai_lai(
    db, tao_lead, dong_ho, manager_user, gio_cu, cach_huy
):
    """Quản lý mở sẵn hộp Huỷ của hẹn A thì cán bộ đặt hẹn B. Báo "đã huỷ" là sai: hộp ấy vừa hứa
    khách không còn hẹn nào, mà khách vẫn được nhắc theo B."""
    lead, ma = await tao_lead([
        A._replace(hen=gio_cu), goi_hut(gio("10:00"), gio("16:00", 1), ten="B"),
    ])

    with pytest.raises(PermissionDeniedError) as loi:
        await _sua(db, lead, ma["A"], manager_user, **cach_huy)

    assert loi.value.detail == lead_service._STALE_APPOINTMENT_MESSAGE
    assert [await _luot(db, ma[ten], "scheduled_at") for ten in "AB"] == [gio_cu, gio("16:00", 1)]
    assert await _nhat_ky(db, lead) == []


@pytest.mark.parametrize("gui, con_lai", [
    ({"status_id": "sts19"}, (A.hen, "sts19")),
    ({"status_id": "sts19", "scheduled_at": gio("14:30", 1)}, (gio("14:30", 1), "sts19")),
    ({"status_id": "sts03", "scheduled_at": None}, (None, "sts03")),
    ({"status_id": "sts20", "loss_reason_code": "PRICE_HIGH", "scheduled_at": gio("14:30", 1)},
     (gio("14:30", 1), "sts20")),
], ids=["chi_ket_qua_da_huy", "da_huy_kem_gio_khac", "ket_qua_khac_kem_bo_gio", "tu_choi_kem_gio_khac"])
async def test_khong_dung_kieu_huy_cua_tab_cu_thi_van_la_doi_ket_qua(
    db, tao_lead, dong_ho, admin_user, gui, con_lai
):
    """Tab cũ huỷ hẹn bằng cách gửi ĐÚNG "Đã hủy lịch hẹn" kèm bỏ giờ. Thiếu một vế mà cũng hiểu là huỷ
    thì mất kết quả hoặc mất giờ người dùng vừa chọn."""
    lead, ma = await tao_lead([A])

    await _sua(db, lead, ma["A"], admin_user, **gui)

    assert await _luot(db, ma["A"], "scheduled_at", "consultation_status_id") == con_lai


async def test_huy_hen_moi_khong_lam_hen_cu_song_lai(db, tao_lead, dong_ho, officer_user):
    """Ba hẹn nối nhau qua hai lần gọi hụt: bỏ hẹn cuối thì hẹn giữa sống lại, bỏ hẹn giữa thì hẹn
    đầu sống lại. Phải bỏ hết, không thì khách bị nhắc đúng cái hẹn cán bộ tưởng đã huỷ."""
    lead, ma = await tao_lead([
        Luot("A", gio("08:00"), hen=gio("15:00", 3)),
        goi_hut(gio("09:00"), gio("14:30", 1), ten="B"),
        goi_hut(gio("10:00"), gio("16:00", 1), ten="C"),
    ])

    await _sua(db, lead, ma["C"], officer_user, scheduled_at=None)

    assert [await _luot(db, ma[ten], "scheduled_at") for ten in "ABC"] == [None] * 3
    assert await _con_hieu_luc(db, lead) == []
    assert lead.next_activity_at is None
    cu = "Bỏ lịch hẹn cũ khi huỷ lịch hẹn mới hơn"
    assert await _nhat_ky(db, lead) == [
        (gio("16:00", 1), None, f"Huỷ lịch hẹn (lượt tư vấn #{ma['C']})"),
        (gio("14:30", 1), None, f"{cu} (lượt tư vấn #{ma['B']})"),
        (gio("15:00", 3), None, f"{cu} (lượt tư vấn #{ma['A']})"),
    ]


async def test_huy_hen_bo_ca_hen_cu_hon_ma_ghi_bu_sau(db, tao_lead, dong_ho, officer_user):
    """Cũ hơn là theo ngày ghi: lượt 09:00 ghi bù sau lượt 10:00 mang mã lớn hơn mà vẫn đứng trước."""
    lead, ma = await tao_lead([
        goi_hut(gio("10:00"), gio("16:00", 1), ten="C"),
        goi_hut(gio("09:00"), gio("14:30", 1), ten="B"),
    ])

    await _sua(db, lead, ma["C"], officer_user, scheduled_at=None)

    assert [await _luot(db, ma[ten], "scheduled_at") for ten in "CB"] == [None, None]
    assert await _con_hieu_luc(db, lead) == []


async def test_huy_hen_bo_ca_hen_cu_ma_nguoi_khac_vua_dat_gio(db, tao_lead, dong_ho, officer_user):
    """Lượt cũ đã nằm trong phiên từ lúc còn trống giờ. Không đọc lại thì "bỏ giờ" bị coi là không đổi gì,
    hẹn còn nguyên và vòng lặp bỏ hẹn không bao giờ dừng."""
    lead, ma = await tao_lead([
        A._replace(hen=None), goi_hut(gio("10:00"), gio("16:00", 1), ten="B"),
    ])
    luot_cu = await db.get(models.Consultation, ma["A"])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"])
        .values(scheduled_at=gio("14:30", 2)).execution_options(synchronize_session=False)
    )
    assert luot_cu.scheduled_at is None

    await _sua(db, lead, ma["B"], officer_user, scheduled_at=None)

    assert [await _luot(db, ma[ten], "scheduled_at") for ten in "AB"] == [None, None]


async def test_bo_hen_cu_song_lai_thi_khong_dung_toi_hen_ghi_sau(db, tao_lead, officer_user):
    """Cổng sửa đã từ chối huỷ hẹn bị hẹn sau thay. Cổng ấy có hở thì hẹn ghi sau cũng không được mất theo."""
    lead, ma = await tao_lead([
        A._replace(hen=None), goi_hut(gio("10:00"), gio("16:00", 1), ten="B"),
    ])

    await lead_service._drop_revived_appointments(
        db, LeadRepository(db), lead, await db.get(models.Consultation, ma["A"]), NOW, officer_user
    )

    assert await _con_hieu_luc(db, lead) == [ma["B"]]


async def test_sua_luot_bo_gio_dat_nham_thi_hen_cu_song_lai(db, tao_lead, dong_ho, officer_user):
    """Hộp thoại Sửa luôn gửi kèm ghi chú: đó là sửa chỗ đặt nhầm, không phải huỷ hẹn."""
    lead, ma = await tao_lead([
        Luot("A", gio("09:00"), hen=gio("14:30", 5)), goi_hut(gio("10:00"), gio("14:30", 1)),
    ])

    await _sua(db, lead, ma["H"], officer_user, notes="đặt nhầm ngày", scheduled_at=None)

    assert await _con_hieu_luc(db, lead) == [ma["A"]]
    assert lead.next_activity_at == gio("14:30", 5)
    assert [ly_do for *_, ly_do in await _nhat_ky(db, lead)] == [
        f"Bỏ giờ hẹn khi sửa lượt tư vấn (lượt tư vấn #{ma['H']})"
    ]


# =============================================================================
# DỜI, ĐẶT GIỜ
# =============================================================================

async def test_hai_phia_cung_mot_luat_so_gio_hen():
    """Giao diện đọc đúng tệp mẫu này (``src/lib/leads/appointment-clock.test.ts``). Hai phía so giờ khác
    nhau thì màn hình nói một đằng, máy chủ ghi một nẻo."""
    tep = "frontend/src/test/fixtures/cung-gio-hen.json"
    for ca in json.loads((goc_repo_co(tep) / tep).read_text(encoding="utf-8")):
        a, b = (gio_hen and datetime.fromisoformat(gio_hen) for gio_hen in (ca["a"], ca["b"]))
        assert lead_service._is_same_appointment_time(a, b) is ca["same"], ca["case"]
        assert lead_service._is_same_appointment_time(b, a) is ca["same"], ca["case"]


# "30 phút nữa" lưu giờ lẻ giây, màn hình hiện 14:30. Đặt sát ranh phút: 0,25 giây sau đã là 14:31.
HEN_LE = gio("14:30", 1) + timedelta(seconds=59, milliseconds=750)


@pytest.mark.parametrize("gui, doi", [
    (HEN_LE.replace(microsecond=0), False),  # hộp thoại sửa gửi lại giờ cũ, mất phần lẻ
    (gio("14:30", 1), False),  # chọn lại đúng giờ đang hiện: ô chọn giờ luôn trả giây 00
    (HEN_LE.replace(second=5), False),  # cùng phút, giây khác
    (HEN_LE.astimezone(timezone.utc).replace(tzinfo=None), False),  # giờ không múi: hiểu là UTC
    (gio("14:31", 1), True),
    (gio("14:31", 1) + timedelta(seconds=5), True),
    ((HEN_LE + DAY).astimezone(timezone.utc).replace(tzinfo=None), True),
], ids=["mat_phan_le", "chon_lai_gio_dang_hien", "cung_phut_giay_khac", "khong_mui_cung_gio",
        "sang_phut_ke_tiep", "sang_phut_ke_tiep_le_giay", "khong_mui_gio_khac"])
async def test_chi_gio_that_su_doi_moi_duoc_nhac_lai(db, tao_lead, dong_ho, officer_user, gui, doi):
    lead, ma = await tao_lead([A._replace(hen=HEN_LE)])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"]).values(reminder_sent=True)
    )

    await _sua(db, lead, ma["A"], officer_user, notes="chỉ sửa ghi chú", scheduled_at=gui)

    moi = lead_service._as_utc(gui).replace(second=0, microsecond=0) if doi else HEN_LE
    assert await _luot(db, ma["A"], "scheduled_at", "reminder_sent", "notes") == (
        moi, not doi, "chỉ sửa ghi chú"
    )
    assert await _nhat_ky(db, lead) == (
        [(HEN_LE, moi, f"Dời lịch hẹn (lượt tư vấn #{ma['A']})")] if doi else []
    )


async def test_mo_doi_roi_bam_luu_ma_khong_doi_gio(db, tao_lead, dong_ho, officer_user):
    """Hẹn đứng trước một lượt gọi hụt: vẫn là quản lý lịch hẹn, không được báo lỗi oan."""
    lead, ma = await tao_lead([A, goi_hut(gio("10:00"))])

    await _sua(db, lead, ma["A"], officer_user, scheduled_at=A.hen, expected_scheduled_at=A.hen)

    assert await _con_hieu_luc(db, lead) == [ma["A"]]
    assert await _nhat_ky(db, lead) == []


@pytest.mark.parametrize("luot_sau", [
    noi_chuyen(gio("10:00")), goi_hut(gio("10:00"), gio("16:00")), he_thong(gio("10:00"), "sts08"),
], ids=["da_noi_chuyen", "da_co_hen_khac", "khach_rut_ho_so"])
async def test_dat_gio_o_luot_ma_sau_no_da_co_luot_khac_thi_bao_loi(
    db, tao_lead, dong_ho, admin_user, luot_sau
):
    """Giờ đặt ở đó không bao giờ được nhắc; lưu im lặng là người đặt tưởng đã có hẹn."""
    lead, ma = await tao_lead([A._replace(hen=None), luot_sau])

    with pytest.raises(BadRequest) as loi:
        await _sua(
            db, lead, ma["A"], admin_user,
            notes="đặt lại", scheduled_at=gio("14:30", 1), expected_scheduled_at=None,
        )

    assert loi.value.detail == lead_service._APPOINTMENT_NOT_REMINDED_MESSAGE
    assert await _luot(db, ma["A"], "scheduled_at", "notes") == (None, None)
    assert await _nhat_ky(db, lead) == []


async def test_doi_hen_ve_sat_cuoc_goi_hut_vua_roi_thi_bao_loi(db, tao_lead, dong_ho, officer_user):
    """Gọi hụt lúc 10:28 rồi dời hẹn về 10:40: cuộc ấy nằm trong 15 phút trước giờ mới nên tính là đã gọi
    đúng hẹn, giờ mới không bao giờ được nhắc."""
    lead, ma = await tao_lead([A, goi_hut(gio("10:28"))])

    with pytest.raises(BadRequest) as loi:
        await _sua(
            db, lead, ma["A"], officer_user, scheduled_at=gio("10:40"), expected_scheduled_at=A.hen
        )

    assert loi.value.detail == lead_service._APPOINTMENT_NOT_REMINDED_MESSAGE
    assert await _con_hieu_luc(db, lead) == [ma["A"]]
    assert await _nhat_ky(db, lead) == []


async def test_hai_luot_trung_gio_ghi_thi_huy_hen_dang_thay_la_het_nhac(
    db, tao_lead, dong_ho, admin_user
):
    """Dữ liệu nhập: lượt A có hẹn hôm qua, đặt thêm hẹn ở lượt B ghi cùng lúc. Chỉ B còn, và huỷ nó
    xong thì không còn hẹn nào để nhắc."""
    cung_luc = gio("09:00", -1)
    lead, ma = await tao_lead([Luot("A", cung_luc, hen=gio("14:30", -1)), Luot("B", cung_luc)])

    await _sua(
        db, lead, ma["B"], admin_user, scheduled_at=gio("14:30", 1), expected_scheduled_at=None
    )
    assert await _con_hieu_luc(db, lead) == [ma["B"]]
    assert lead.next_activity_at == gio("14:30", 1)

    await _sua(db, lead, ma["B"], admin_user, scheduled_at=None)
    assert await _con_hieu_luc(db, lead) == []
    assert lead.next_activity_at is None
    assert [ly_do for *_, ly_do in await _nhat_ky(db, lead)] == [
        f"Đặt lịch hẹn (lượt tư vấn #{ma['B']})", f"Huỷ lịch hẹn (lượt tư vấn #{ma['B']})",
    ]


async def test_doi_hen_dung_luc_tac_vu_vua_nhac(db, tao_lead, officer_user):
    """Route nạp lượt tư vấn trước khi giữ khoá lead. Tác vụ nhắc bật dấu "đã nhắc" xen vào giữa:
    không đọc lại dưới khoá thì tắt dấu bị coi là không đổi và hẹn đã dời không ai nhắc."""
    now = datetime.now(timezone.utc)
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=now + 5 * MINUTE)])
    lead_id, nguoi_id = lead.id, officer_user.id
    await db.commit()

    async with mo_phien(2) as (route, tac_vu, _):
        nguoi = await route.get(models.User, nguoi_id)
        da_nap = await LeadRepository(route).get_consultation_with_status_stage(ma["A"])
        assert da_nap.reminder_sent is False
        await tac_vu.execute(
            update(models.Consultation).where(models.Consultation.id == ma["A"])
            .values(reminder_sent=True)
        )
        await tac_vu.commit()
        gio_moi = (now + 2 * HOUR).replace(second=0, microsecond=0)
        await lead_service.update_consultation(
            route, lead_id, ma["A"], schemas.ConsultationUpdate(scheduled_at=gio_moi), nguoi
        )
        await route.commit()

    assert await _luot(db, ma["A"], "scheduled_at", "reminder_sent") == (gio_moi, False)


# =============================================================================
# NGƯỜI KHÁC ĐỔI HẸN TRƯỚC KHI MÌNH BẤM LƯU
# =============================================================================

GIO_KHAC = gio("16:00", 1)


@pytest.mark.parametrize("gui", [
    {"scheduled_at": GIO_KHAC},
    {"scheduled_at": GIO_KHAC, "expected_scheduled_at": A.hen},
    {"notes": "sửa", "scheduled_at": A.hen},
    {"notes": "sửa", "scheduled_at": GIO_KHAC, "expected_scheduled_at": A.hen},
], ids=["nut_doi_tab_cu", "nut_doi", "hop_sua_tab_cu", "hop_sua"])
async def test_quan_ly_vua_huy_thi_can_bo_bam_luu_khong_dat_lai_hen(
    db, tao_lead, dong_ho, officer_user, manager_user, gui
):
    """Kết quả tư vấn giữ nguyên sau khi huỷ, nên chỉ cần có giờ trở lại là khách bị nhắc."""
    lead, ma = await tao_lead([A])
    await _sua(db, lead, ma["A"], manager_user, scheduled_at=None, expected_scheduled_at=A.hen)

    with pytest.raises(ConflictError) as loi:
        await _sua(db, lead, ma["A"], officer_user, **gui)

    assert loi.value.detail == lead_service._STALE_APPOINTMENT_MESSAGE
    assert await _luot(db, ma["A"], "scheduled_at", "notes") == (None, None)
    assert await _con_hieu_luc(db, lead) == []
    assert len(await _nhat_ky(db, lead)) == 1


@pytest.mark.parametrize("gui", [
    {"scheduled_at": gio("15:00", 2)}, {"scheduled_at": None}, {"notes": "sửa", "scheduled_at": None},
    {"notes": "sửa", "scheduled_at": A.hen},
], ids=["nut_doi", "nut_huy", "hop_sua_bo_gio", "hop_sua_chon_dung_gio_dang_thay"])
async def test_quan_ly_vua_doi_thi_can_bo_khong_ghi_de_gio_moi(
    db, tao_lead, dong_ho, officer_user, manager_user, gui
):
    lead, ma = await tao_lead([A])
    await _sua(
        db, lead, ma["A"], manager_user, scheduled_at=GIO_KHAC, expected_scheduled_at=A.hen
    )

    with pytest.raises(ConflictError) as loi:
        await _sua(db, lead, ma["A"], officer_user, expected_scheduled_at=A.hen, **gui)

    assert loi.value.detail == lead_service._STALE_APPOINTMENT_MESSAGE
    assert await _luot(db, ma["A"], "scheduled_at", "notes") == (GIO_KHAC, None)


@pytest.mark.parametrize("gio_moi", [GIO_KHAC, None], ids=["cung_doi_sang_mot_gio", "cung_huy"])
async def test_hai_nguoi_cung_mot_y_thi_nguoi_sau_khong_bi_bao_loi(
    db, tao_lead, dong_ho, officer_user, manager_user, gio_moi
):
    lead, ma = await tao_lead([A])

    for nguoi in (manager_user, officer_user):
        await _sua(db, lead, ma["A"], nguoi, scheduled_at=gio_moi, expected_scheduled_at=A.hen)

    assert await _luot(db, ma["A"], "scheduled_at") == gio_moi
    assert len(await _nhat_ky(db, lead)) == 1


@pytest.mark.parametrize("dang_thay", [
    HEN_LE.replace(microsecond=0), gio("14:30", 1), HEN_LE.astimezone(timezone.utc).replace(tzinfo=None),
], ids=["mat_phan_le", "chi_toi_phut", "khong_mui"])
async def test_cung_mot_gio_ma_viet_khac_thi_van_giu_va_doi_duoc(
    db, tao_lead, dong_ho, officer_user, dang_thay
):
    """Giờ gửi lên chỉ khác cách viết thì không phải hẹn đã đổi. Giữ hẹn thì lượt mới chép giờ ĐANG
    LƯU, không chép bản viết khác."""
    lead, _ = await tao_lead([A._replace(hen=HEN_LE)])

    moi = await _giu_hen(db, lead, officer_user, dang_thay)
    assert await _luot(db, moi.id, "scheduled_at") == HEN_LE

    await _sua(
        db, lead, moi.id, officer_user, scheduled_at=GIO_KHAC, expected_scheduled_at=dang_thay
    )
    assert await _luot(db, moi.id, "scheduled_at") == GIO_KHAC


async def test_dat_gio_vao_luot_dang_khong_co_hen(db, tao_lead, dong_ho, officer_user, manager_user):
    """Hộp Sửa của bản mới nói rõ màn hình đang thấy lượt này không có hẹn. Người thứ hai cũng đang
    thấy trống thì không được đè giờ người thứ nhất vừa đặt."""
    lead, ma = await tao_lead([A._replace(hen=None)])
    # Hẹn trước ở chính lượt này đã nhắc rồi mới bị huỷ: huỷ để nguyên dấu "đã nhắc".
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"]).values(reminder_sent=True)
    )

    await _sua(
        db, lead, ma["A"], officer_user,
        notes="khách hẹn lại", scheduled_at=GIO_KHAC, expected_scheduled_at=None,
    )
    assert lead.next_activity_at == GIO_KHAC
    assert await _luot(db, ma["A"], "reminder_sent") is False

    with pytest.raises(ConflictError):
        await _sua(
            db, lead, ma["A"], manager_user,
            notes="quản lý gọi", scheduled_at=gio("15:00", 2), expected_scheduled_at=None,
        )

    assert await _luot(db, ma["A"], "scheduled_at", "notes") == (GIO_KHAC, "khách hẹn lại")


async def _dat_hen(db, lead, nguoi, gio_hen, **them):
    """Ghi lượt mới có đặt giờ hẹn, trả lượt ấy."""
    moi, *_ = await lead_service.add_consultation(db, lead.id, nguoi.id, schemas.ConsultationCreate(
        status_id="sts05", scheduled_at=gio_hen, **them,
    ))
    return moi


async def _giu_hen(db, lead, nguoi, gio_giu):
    return await _dat_hen(db, lead, nguoi, gio_giu, keep_appointment=True)


def _gio_dang_hien(hen: datetime) -> datetime:
    """Giờ mà ô chọn giờ trả về khi chọn đúng phút màn hình đang hiện."""
    return hen.replace(second=0, microsecond=0)


@pytest.mark.parametrize("nguoi_khac", [None, "doi", "huy"], ids=["khong_ai_doi", "vua_doi", "vua_huy"])
async def test_giu_gio_hen_chi_ghi_khi_hen_con_dung_gio_ay(
    db, tao_lead, dong_ho, officer_user, manager_user, nguoi_khac
):
    """"Giữ giờ hẹn này" chép giờ đang thấy vào lượt mới. Người khác vừa huỷ hoặc dời mà vẫn ghi thì
    lượt mới đặt lại đúng cái hẹn ấy."""
    lead, ma = await tao_lead([A])
    await lead_cache_service.update_lead_cache(db, lead.id, lead)
    if nguoi_khac:
        await _sua(
            db, lead, ma["A"], manager_user, expected_scheduled_at=A.hen,
            scheduled_at=GIO_KHAC if nguoi_khac == "doi" else None,
        )
        con_lai, phien_ban = lead.next_activity_at, lead.version

        with pytest.raises(ConflictError) as loi:
            await _giu_hen(db, lead, officer_user, A.hen)

        assert loi.value.detail == lead_service._KEPT_APPOINTMENT_CHANGED_MESSAGE
        assert await _so_luot(db, lead) == 1
        await db.refresh(lead)
        assert (lead.next_activity_at, lead.version) == (con_lai, phien_ban)
        return

    moi = await _giu_hen(db, lead, officer_user, A.hen)

    assert moi.id != ma["A"]
    assert await _con_hieu_luc(db, lead) == [moi.id]
    assert lead.next_activity_at == A.hen


@pytest.mark.parametrize("luot_sau, con_duoc_nhac", [
    (noi_chuyen(gio("10:00")), False), (goi_hut(gio("10:00"), gio("16:00")), False),
    (he_thong(gio("10:00"), "sts08"), False), (goi_hut(gio("10:00")), True),
], ids=["da_noi_chuyen", "da_co_hen_khac", "khach_rut_ho_so", "chi_goi_hut"])
async def test_ghi_bu_luot_cu_kem_gio_hen_thi_chi_nhan_gio_con_duoc_nhac(
    db, tao_lead, dong_ho, admin_user, luot_sau, con_duoc_nhac
):
    """Cùng luật với đặt giờ ở hộp Sửa: giờ sẽ không ai được nhắc thì báo lỗi, không ghi lượt nào."""
    lead, _ = await tao_lead([luot_sau])
    await lead_cache_service.update_lead_cache(db, lead.id, lead)
    hen_dang_co, gio_moi = lead.next_activity_at, gio("14:30", 1)
    ghi_bu = _dat_hen(db, lead, admin_user, gio_moi, consultation_date=gio("09:00"))

    if con_duoc_nhac:
        moi = await ghi_bu
        assert await _con_hieu_luc(db, lead) == [moi.id]
        assert lead.next_activity_at == gio_moi
        return

    with pytest.raises(BadRequest) as loi:
        await ghi_bu

    assert loi.value.detail == lead_service._APPOINTMENT_NOT_REMINDED_MESSAGE
    await db.refresh(lead)
    assert (await _so_luot(db, lead), lead.next_activity_at) == (1, hen_dang_co)


async def test_ghi_bu_ma_chon_giu_hen_thi_hen_o_nguyen_luot_dang_giu(db, tao_lead, dong_ho, officer_user):
    """Lượt ghi bù đứng trước lượt đặt hẹn nên không giữ thay được, nhưng hẹn ấy vẫn còn: không phải lỗi."""
    lead, ma = await tao_lead([A])

    await _dat_hen(db, lead, officer_user, A.hen, consultation_date=gio("08:00"), keep_appointment=True)

    assert await _con_hieu_luc(db, lead) == [ma["A"]]
    assert lead.next_activity_at == A.hen


@pytest.mark.parametrize("luot, now, mong_doi", [
    ([A, noi_chuyen(gio("10:00"))], NOW, (None, False)),
    ([A], NOW, (A.hen, False)),
    ([A], gio("15:00"), (A.hen, True)),
], ids=["hen_da_het", "hen_con", "hen_da_tre"])
async def test_chi_tiet_lead_tra_gio_hen_theo_luat_du_gio_luu_san_da_cu(
    db, tao_lead, dong_ho, officer_user, luot, now, mong_doi
):
    lead, _ = await tao_lead(luot)
    dong_ho(now)
    lead.next_activity_at, lead.is_overdue = gio("08:00"), not mong_doi[1]
    await db.flush()

    await lead_service._populate_lead_detail_fields(db, lead, officer_user)

    assert (lead.next_activity_at, lead.is_overdue) == mong_doi
    assert not db.is_modified(lead), "chỉ xem mà lead bị tính là vừa sửa"


# =============================================================================
# QUYỀN
# =============================================================================

@pytest.mark.parametrize("gio_moi", [gio("15:00", 3), None], ids=["doi", "huy"])
async def test_can_bo_doi_va_huy_hen_dung_truoc_luot_goi_hut(
    db, tao_lead, dong_ho, officer_user, gio_moi
):
    """Đặt hẹn từ ba hôm trước, vừa gọi sớm không gặp: hẹn vẫn là của mình, quá 24 giờ vẫn dời được."""
    lead, ma = await tao_lead([A_MOT, goi_hut(gio("10:00"))])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"])
        .values(created_at=NOW - 3 * DAY)
    )

    await _sua(
        db, lead, ma["A"], officer_user, scheduled_at=gio_moi, expected_scheduled_at=A_MOT.hen
    )

    assert await _luot(db, ma["A"], "scheduled_at") == gio_moi
    assert lead.next_activity_at == gio_moi


async def test_doi_hen_vua_bi_huy_o_luot_qua_24_gio_thi_noi_man_hinh_da_cu(
    db, tao_lead, dong_ho, officer_user, manager_user
):
    """Hẹn của mình thì quá 24 giờ vẫn dời được, nên nút Dời có mặt lúc tải trang. Hẹn mất giữa chừng
    mà nói "ngoài giờ không được chỉnh sửa" là nói sai lý do."""
    lead, ma = await tao_lead([A_MOT])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"])
        .values(created_at=NOW - 3 * DAY)
    )
    await _sua(db, lead, ma["A"], manager_user, scheduled_at=None, expected_scheduled_at=A_MOT.hen)

    with pytest.raises(PermissionDeniedError) as loi:
        await _sua(
            db, lead, ma["A"], officer_user, scheduled_at=GIO_KHAC, expected_scheduled_at=A_MOT.hen
        )

    assert loi.value.detail == lead_service._STALE_APPOINTMENT_MESSAGE
    assert await _luot(db, ma["A"], "scheduled_at") is None


async def test_hen_do_nguoi_khac_ghi_thi_khong_doi_duoc(
    db, tao_lead, dong_ho, officer_user, officer_user_2
):
    lead, ma = await tao_lead([A], nguoi_ghi=officer_user_2.id)

    muc = await _co_tren_dong_thoi_gian(db, lead, officer_user)
    assert (muc[ma["A"]]["is_active_appointment"], muc[ma["A"]]["can_reschedule"]) == (True, False)
    with pytest.raises(PermissionDeniedError) as loi:
        await _sua(db, lead, ma["A"], officer_user, scheduled_at=None)

    assert loi.value.detail == lead_service._UPDATE_BLOCKER_MESSAGES["not_author"]
    assert await _luot(db, ma["A"], "scheduled_at") == A.hen


async def test_luot_cu_khong_co_hen_con_hieu_luc_van_bi_chan(db, tao_lead, dong_ho, officer_user):
    """Nới cho hẹn còn hiệu lực, không nới cho lượt cũ nói chung. Người bấm Dời ở tab cũ được báo
    vì sao; sửa nội dung và xoá giữ nguyên câu cũ."""
    lead, ma = await tao_lead([A, noi_chuyen(gio("10:00"))])

    for du_lieu, cau in [
        ({"scheduled_at": gio("15:00", 1)}, lead_service._STALE_APPOINTMENT_MESSAGE),
        ({"scheduled_at": None}, lead_service._STALE_APPOINTMENT_MESSAGE),
        ({"notes": "sửa"}, lead_service._UPDATE_BLOCKER_MESSAGES["not_latest"]),
    ]:
        with pytest.raises(PermissionDeniedError) as loi:
            await _sua(db, lead, ma["A"], officer_user, **du_lieu)
        assert loi.value.detail == cau
    with pytest.raises(PermissionDeniedError):
        await lead_service.delete_consultation(db, lead.id, ma["A"], officer_user)

    assert await _luot(db, ma["A"], "scheduled_at", "notes", "deleted_at") == (A.hen, None, None)


async def test_sua_noi_dung_cua_luot_dang_giu_hen_van_doi_luot_moi_nhat(
    db, tao_lead, dong_ho, officer_user
):
    lead, ma = await tao_lead([A, goi_hut(gio("10:00"))])

    with pytest.raises(PermissionDeniedError) as loi:
        await _sua(db, lead, ma["A"], officer_user, notes="sửa", scheduled_at=gio("15:00", 1))

    assert loi.value.detail == lead_service._UPDATE_BLOCKER_MESSAGES["not_latest"]


# =============================================================================
# TÁC VỤ NHẮC (GIỜ THẬT)
# =============================================================================

async def _chay_nhac() -> list:
    """Chạy đúng tác vụ Celery, trả nội dung các tin nó gửi đi."""
    gui = AsyncMock(return_value=([], AsyncMock()))
    with (
        patch("app.services.notification_dispatcher.dispatch", gui),
        patch("app.tasks.notification_tasks._emit_lead_updated", AsyncMock()),
    ):
        ket_qua = await asyncio.to_thread(check_consultation_reminders_task.run)
    assert ket_qua["failed"] == 0
    return [goi.kwargs["payload"] for goi in gui.await_args_list]


@pytest.mark.parametrize("ket_qua, method, truoc, hen_sau, co_nhac", [
    (None, None, None, None, True),
    ("sts03", "phone", 10 * MINUTE, None, False),
    ("sts01", "phone", HOUR, None, True),
    ("sts01", "phone", HOUR, DAY, False),
    ("sts07", "system", HOUR, None, True),
    ("sts11", "system", HOUR, None, False),
], ids=["chua_ai_goi", "da_noi_chuyen", "goi_som_khong_gap", "goi_hut_dat_gio_khac",
        "vua_nop_ho_so", "da_nhap_hoc"])
async def test_tac_vu_nhac_theo_cung_luat(db, tao_lead, ket_qua, method, truoc, hen_sau, co_nhac):
    now = datetime.now(timezone.utc)
    luot = [Luot("A", now - 2 * DAY, hen=now + 10 * MINUTE)]
    if truoc:
        luot.append(Luot("sau", now - truoc, ket_qua, hen_sau and now + hen_sau, method))
    _, ma = await tao_lead(luot)
    await db.commit()

    assert [tin["consultation_id"] for tin in await _chay_nhac()] == ([ma["A"]] if co_nhac else [])
    assert await _luot(db, ma["A"], "reminder_sent") is co_nhac
    assert await _chay_nhac() == []


@pytest.mark.parametrize("con_phut, co_nhac", [(20, False), (13, True), (-10, True), (-45, False)])
async def test_chi_nhac_hen_trong_khung_quanh_gio_hen(db, tao_lead, con_phut, co_nhac):
    """Báo trước 15 phút. Khung rộng hơn thì khách bị nhắc sớm, mà lượt đã mang dấu "đã nhắc" nên sát giờ
    không ai được nhắc nữa."""
    now = datetime.now(timezone.utc)
    _, ma = await tao_lead([Luot("A", now - 2 * DAY, hen=now + con_phut * MINUTE)])
    await db.commit()

    assert [tin["consultation_id"] for tin in await _chay_nhac()] == ([ma["A"]] if co_nhac else [])


@pytest.mark.parametrize("luc, co_nhac", [
    (gio("14:15") - SECOND, False), (gio("14:15"), True), (gio("15:00") - SECOND, True), (gio("15:00"), False),
], ids=["con_hon_15_phut", "con_dung_15_phut", "chua_tre_30_phut", "tre_dung_30_phut"])
async def test_hen_cu_le_giay_vao_va_ra_khung_nhac_cung_luc_voi_hen_hien_cung_gio(
    db, tao_lead, dong_ho, monkeypatch, luc, co_nhac
):
    """Hẹn 14:30 và hẹn cũ còn lưu 14:30:50 hiện ra y hệt nhau: cùng được nhắc từ 14:15 tới hết 14:59."""
    class DongHoDung(datetime):
        @classmethod
        def now(cls, tz=None):
            return luc.astimezone(tz)

    monkeypatch.setattr(notification_tasks, "datetime", DongHoDung)
    dong_ho(luc)
    hai_hen = [
        (await tao_lead([Luot("A", gio("09:00"), hen=gio("14:30") + le * SECOND)]))[1]["A"] for le in (0, 50)
    ]
    await db.commit()

    assert sorted(tin["consultation_id"] for tin in await _chay_nhac()) == (hai_hen if co_nhac else [])


KHACH = "khách"


@pytest.fixture
def suat_da_dung(monkeypatch) -> Counter:
    """Hạn mức mỗi giờ đếm như thật, nhưng trong bộ nhớ: ``{id cán bộ: số suất đã trừ}``."""
    da_dung = Counter()

    async def _tru(khoa, _cua_so, _nhan):
        nguoi = int(khoa.rsplit(":", 1)[1])
        da_dung[nguoi] += 1
        return MagicMock(count=da_dung[nguoi])

    async def _tra_lai(khoa, _nhan):
        da_dung[int(khoa.rsplit(":", 1)[1])] -= 1

    monkeypatch.setattr(notification_dispatcher, "redis_fixed_window_incr_or_raise", _tru)
    monkeypatch.setattr(notification_dispatcher, "redis_fixed_window_refund_or_raise", _tra_lai)
    return da_dung


THU_LAN_DAU = {delivery_tasks.FIRST_ATTEMPT: True}  # header của việc xếp cho tin đang chờ gửi


class Viec(int):
    """Mã tin của một việc trong hàng đợi, kèm header mà bên xếp gắn cho việc ấy."""

    header = None


def _viec(args, headers=None, **_) -> Viec:
    viec = Viec(args[0])
    viec.header = headers
    return viec


@pytest.fixture
def hang_doi(monkeypatch) -> list:
    """Mã các tin đã đưa vào hàng đợi mà worker chưa gửi."""
    dang_cho_gui = []
    monkeypatch.setattr(
        delivery_tasks.execute_notification_delivery, "apply_async",
        lambda args, **them: dang_cho_gui.append(_viec(args, **them)),
    )
    return dang_cho_gui


@pytest.fixture
def worker_gui(hang_doi, monkeypatch):
    """Cho worker THẬT gửi mọi tin trong hàng đợi; nhà cung cấp giả nhận tin, hoặc trả lỗi ``hong``. Hàm trả
    số tin nhà cung cấp đã nhận từ đầu ca ở từng kênh."""
    da_giao = Counter()
    for ten, thay in [
        ("check_channel_health", AsyncMock(return_value=True)),
        ("record_success", AsyncMock()), ("record_failure", AsyncMock()),
    ]:
        monkeypatch.setattr(notification_circuit_breaker, ten, thay)

    def _gui(hong: str = "") -> Counter:
        async def _nhan(tin, _phien):
            da_giao[tin.channel] += not hong
            return ChannelResult(success=not hong, sent_count=0, failed_ids=[], error_message=hong)

        monkeypatch.setattr(
            notification_channels, "get_channel", lambda _: MagicMock(execute_delivery=_nhan)
        )
        tac_vu = delivery_tasks.execute_notification_delivery
        while hang_doi:
            viec = hang_doi.pop(0)
            # Đúng cách worker thật nạp header của việc. ``push_request`` thì trộn thêm nên thấy cả thứ worker không thấy.
            tac_vu.request_stack.push(Context(getattr(viec, "header", None) or {}))
            try:
                tac_vu.run(int(viec))
            finally:
                tac_vu.request_stack.pop()
        return +da_giao

    return _gui


@pytest_asyncio.fixture
async def bo_gui_that(db, monkeypatch, suat_da_dung, hang_doi):
    """Luật nhắc như bản chạy thật (chuông cho cán bộ, Zalo cho khách) và hàm chạy tác vụ nhắc với
    BỘ GỬI THẬT. Hàm ấy trả số tin nhắc mỗi người đã nhận từ đầu ca: ``{id cán bộ hoặc KHACH: số tin}``.
    ``ban_truoc``: khoá chống trùng theo MÃ LƯỢT như bản phần mềm trước, phần còn lại của bộ gửi y nguyên.

    Hạn nghỉ ở Redis coi như không có: nó hết sau vài phút nên không được che lỗi của khoá."""
    su_kien = SystemEvents.CONSULTATION_REMINDER.value
    await db.execute(delete(models.NotificationRule).where(models.NotificationRule.event == su_kien))
    luat = models.NotificationRule(
        event=su_kien, title_template="Nhắc hẹn", message_template="Sắp tới giờ hẹn ${lead_name}",
        recipient_config={"resolver_type": "lead_owner", "params": {}}, enabled=True,
    )
    db.add(luat)
    await db.flush()
    db.add_all([
        models.NotificationAction(rule_id=luat.id, step=1, channel="browser"),
        models.NotificationAction(rule_id=luat.id, step=2, channel="zalo", config={
            "external_resolver": "lead_contact", "zalo_template_id": "ZNS_TEST",
        }),
    ])
    await db.commit()

    than = []
    ket_qua_gia = {"checked": 0, "sent": 0, "failed": 0}
    for noi, ten, thay in [
        (notification_tasks, "run_async_task", lambda async_func, **_: than.append(async_func) or ket_qua_gia),
        (notification_tasks, "_emit_lead_updated", AsyncMock()),
        (notification_dispatcher, "safe_redis_exists", AsyncMock(return_value=False)),
        (notification_dispatcher, "safe_redis_set", AsyncMock(return_value=True)),
        (notification_dispatcher, "_emit_domain_event", AsyncMock()),
        (notification_dispatcher, "_send_via_channel", AsyncMock(
            return_value=("browser", MagicMock(sent_count=1, failed_ids=[], success=True), None)
        )),
    ]:
        monkeypatch.setattr(noi, ten, thay)

    def khoa_theo_luot(_, tin):
        return f"reminder:{tin['lead_id']}:{tin['consultation_id']}"

    khoa_that = notification_dispatcher.render_dedup_key

    async def _nhac(ban_truoc: bool = False) -> Counter:
        check_consultation_reminders_task.run()
        with patch.object(
            notification_dispatcher, "render_dedup_key", khoa_theo_luot if ban_truoc else khoa_that
        ):
            ket_qua = await than.pop()()
        assert ket_qua["failed"] == 0
        nguoi_nhan = await db.scalars(
            select(models.NotificationDelivery.user_id)
            .where(models.NotificationDelivery.event == su_kien)
        )
        return Counter(KHACH if ma is None else ma for ma in nguoi_nhan)

    return _nhac


NHAC_XONG_ROI = {  # việc xảy ra sau khi bản trước đã nhắc → ai còn phải được nhắc
    "giu_hen": [],
    "xoa_luot_cu_roi_dat_lai": [],
    "luot_moi_tu_chon_gio_dang_hien": [],
    "doi_di_roi_doi_ve": [],
    "lead_vua_chuyen_roi_giu_hen": ["can_bo_moi"],
    "dat_gio_khac": ["can_bo", KHACH],
    "doi_sang_gio_khac": ["can_bo", KHACH],
    "ban_truoc_da_doi_sang_gio_khac": ["can_bo", KHACH],
}


@pytest.mark.parametrize("cach, nhan_them", NHAC_XONG_ROI.items(), ids=list(NHAC_XONG_ROI))
async def test_gio_hen_ban_truoc_da_nhac_thi_chi_nguoi_chua_nhan_duoc_nhac(
    db, tao_lead, officer_user, officer_user_2, bo_gui_that, cach, nhan_them
):
    """14:15 bản phần mềm trước nhắc hẹn 14:30, khoá theo MÃ LƯỢT; 14:20 đổi phiên bản, khoá theo giờ
    hẹn. Ai đã nhận tin cho 14:30 thì không nhận lần hai, dù hẹn nay nằm ở lượt khác; ai chưa nhận tin
    cho ĐÚNG giờ đang hẹn thì phải được nhắc, kể cả khi lượt đã mang dấu "đã nhắc" cho một giờ khác."""
    now = datetime.now(timezone.utc)
    hen, gio_khac = (now + 10 * MINUTE).replace(second=42), now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    da_nhan = await bo_gui_that(ban_truoc=True)
    assert da_nhan == {officer_user.id: 1, KHACH: 1}

    luot_a = update(models.Consultation).where(models.Consultation.id == ma["A"])
    gio_dat_o_luot_moi = {
        "xoa_luot_cu_roi_dat_lai": hen,
        "luot_moi_tu_chon_gio_dang_hien": _gio_dang_hien(hen),
        "dat_gio_khac": gio_khac,
    }
    if cach == "giu_hen":
        await _giu_hen(db, lead, officer_user, hen)
    elif cach == "lead_vua_chuyen_roi_giu_hen":
        lead.assigned_officer_id = officer_user_2.id
        await db.commit()
        await _giu_hen(db, lead, officer_user_2, hen)
    elif cach == "ban_truoc_da_doi_sang_gio_khac":
        # Bản trước dời hẹn mà không gỡ dấu "đã nhắc".
        await db.execute(luot_a.values(scheduled_at=gio_khac))
        await _giu_hen(db, lead, officer_user, gio_khac)
    elif cach in gio_dat_o_luot_moi:
        if cach == "xoa_luot_cu_roi_dat_lai":
            await db.execute(luot_a.values(deleted_at=now))
        await _dat_hen(db, lead, officer_user, gio_dat_o_luot_moi[cach])
    else:
        await _sua(
            db, lead, ma["A"], officer_user, scheduled_at=gio_khac, expected_scheduled_at=hen
        )
        if cach == "doi_di_roi_doi_ve":
            await _sua(
                db, lead, ma["A"], officer_user, scheduled_at=hen, expected_scheduled_at=gio_khac
            )
    await db.commit()

    ma_nguoi = {"can_bo": officer_user.id, "can_bo_moi": officer_user_2.id, KHACH: KHACH}
    assert await bo_gui_that() == da_nhan + Counter(ma_nguoi[ten] for ten in nhan_them)


async def test_hai_lead_hen_dung_mot_gio_thi_ca_hai_duoc_nhac(
    db, tao_lead, officer_user, bo_gui_that
):
    """Khoá của tin đã gửi phải tìm theo CẢ lead: chỉ theo giờ thì nhắc xong lead này là cán bộ không
    được nhắc lead kia."""
    hen = datetime.now(timezone.utc) + 10 * MINUTE
    for so_lead in (1, 2):
        await tao_lead([Luot("A", hen - DAY, hen=hen)])
        await db.commit()
        assert await bo_gui_that() == {officer_user.id: so_lead, KHACH: so_lead}


@pytest.mark.parametrize("tin_kia, tim_thay", [
    ({}, "reminder:7:khoá sau"),
    ({"lead_id": 8}, "reminder:7:khoá đầu"),
    ({"scheduled_time_vn": "11/03/2026 14:31"}, "reminder:7:khoá đầu"),
    ({"event": "consultation_updated"}, "reminder:7:khoá đầu"),
], ids=["hai_tin_thi_lay_tin_sau", "lead_khac", "gio_khac", "su_kien_khac"])
async def test_tim_khoa_cua_tin_nhac_da_gui_cho_dung_gio_hen(db, officer_user, tin_kia, tim_thay):
    """Tin sau cùng mà đúng lead, đúng giờ hẹn, đúng sự kiện nhắc; bỏ đuôi bước gửi, bộ gửi tự nối lại."""
    dung = {
        "event": SystemEvents.CONSULTATION_REMINDER.value, "lead_id": 7,
        "scheduled_time_vn": "11/03/2026 14:30",
    }
    for noi_dung in (
        {**dung, "dedupe_key": "reminder:7:khoá đầu:step1"},
        {**dung, "dedupe_key": "reminder:7:khoá sau:step1", **tin_kia},
    ):
        db.add(models.Notification(
            user_id=officer_user.id, title="Nhắc hẹn", message="Sắp tới giờ hẹn", data=noi_dung,
        ))
        await db.flush()
    now = await db.scalar(select(func.now()))
    kho = NotificationRepository(db)

    assert await kho.get_reminder_dedupe_key(7, dung["scheduled_time_vn"], now - HOUR) == tim_thay
    assert await kho.get_reminder_dedupe_key(7, dung["scheduled_time_vn"], now + HOUR) is None


async def test_luot_truoc_mang_dau_da_nhac_ma_chua_ai_nhan_tin_thi_luot_giu_hen_duoc_nhac(
    db, tao_lead, officer_user, bo_gui_that
):
    """Luật nhắc đang tắt thì không tin nào được tạo mà lượt vẫn mang dấu "đã nhắc". Bật lại rồi ghi
    lượt giữ hẹn: dấu ấy mà chặn thì không ai được nhắc cho giờ hẹn này."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=hen)])
    luat = update(models.NotificationRule).where(
        models.NotificationRule.event == SystemEvents.CONSULTATION_REMINDER.value
    )
    await db.execute(luat.values(enabled=False))
    await db.commit()
    assert await bo_gui_that() == {}
    assert await _luot(db, ma["A"], "reminder_sent") is True

    await db.execute(luat.values(enabled=True))
    await _giu_hen(db, lead, officer_user, hen)
    await db.commit()

    assert await bo_gui_that() == {officer_user.id: 1, KHACH: 1}


@pytest.mark.parametrize("doi_can_bo", [False, True], ids=["cung_can_bo", "lead_vua_chuyen"])
async def test_giu_hen_da_nhac_thi_chi_nguoi_chua_nhan_moi_duoc_nhac(
    db, tao_lead, officer_user, officer_user_2, bo_gui_that, doi_can_bo
):
    """Nhắc xong mới ghi lượt giữ hẹn. Ai đã nhận thì thôi, khách cũng vậy; lead vừa chuyển sang
    người khác thì người ấy chưa nhận gì nên phải được nhắc, cả chuông lẫn thông báo nổi trên màn hình."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    assert await bo_gui_that() == {officer_user.id: 1, KHACH: 1}

    nguoi = officer_user_2 if doi_can_bo else officer_user
    lead.assigned_officer_id = nguoi.id
    await db.commit()
    await _giu_hen(db, lead, nguoi, hen)
    await db.commit()

    assert await bo_gui_that() == {officer_user.id: 1, nguoi.id: 1, KHACH: 1}
    assert _man_hinh_da_bao() == [officer_user.id] + [nguoi.id] * doi_can_bo


@pytest.mark.parametrize("ghi_lai", [
    lambda db, lead, nguoi, hen: _giu_hen(db, lead, nguoi, hen),
    lambda db, lead, nguoi, hen: _dat_hen(db, lead, nguoi, _gio_dang_hien(hen)),
], ids=["giu_hen", "tu_chon_gio_dang_hien"])
async def test_can_bo_da_xoa_chuong_ma_ghi_luot_cung_gio_thi_khach_khong_nhan_tin_lan_hai(
    db, tao_lead, officer_user, bo_gui_that, ghi_lai
):
    """Chuông xoá rồi thì không còn tìm ra khoá của tin đã gửi: khoá theo giờ hẹn phải tự ra đúng như
    lần trước, không phụ thuộc hẹn đang nằm ở lượt nào hay giờ lưu lẻ mấy giây."""
    now = datetime.now(timezone.utc)
    hen = (now + 10 * MINUTE).replace(second=42)
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    assert await bo_gui_that() == {officer_user.id: 1, KHACH: 1}

    await db.execute(delete(models.Notification).where(models.Notification.user_id == officer_user.id))
    await ghi_lai(db, lead, officer_user, hen)
    await db.commit()

    assert (await bo_gui_that())[KHACH] == 1


@pytest.mark.parametrize("nhac_truoc_day, con_toi_hen, con_tim_thay", [
    (5 * MINUTE, 10 * MINUTE, True), (43 * MINUTE, -28 * MINUTE, True), (90 * MINUTE, 10 * MINUTE, True),
    (150 * MINUTE, 10 * MINUTE, False),
], ids=["vua_doi_phien_ban", "xa_nhat_co_the", "dong_ho_may_vua_nhay_len", "qua_hai_gio"])
async def test_ban_truoc_nhac_tu_lau_roi_moi_giu_hen_thi_khong_ai_nhan_tin_lan_hai(
    db, tao_lead, officer_user, bo_gui_that, nhac_truoc_day, con_toi_hen, con_tim_thay
):
    """14:15 bản trước nhắc hẹn 14:30, khoá theo mã lượt. Lượt giữ hẹn ghi lúc 14:20, hay tận 14:58 khi
    hẹn đã trễ gần hết 30 phút còn được nhắc, đều phải tìm lại được khoá ấy. Tìm ngược hai giờ là để dư cho lúc
    đồng hồ máy nhảy."""
    now = datetime.now(timezone.utc)
    hen = now + con_toi_hen
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    da_nhan = await bo_gui_that(ban_truoc=True)
    assert da_nhan == {officer_user.id: 1, KHACH: 1}

    await db.execute(update(models.Notification).values(created_at=now - nhac_truoc_day))
    moi = await _giu_hen(db, lead, officer_user, hen)
    await db.commit()

    assert await bo_gui_that() == (da_nhan if con_tim_thay else da_nhan + da_nhan)
    assert await _luot(db, moi.id, "reminder_sent") is True, "tác vụ chưa xét tới lượt giữ hẹn"


# =============================================================================
# TIN TRƯỚC HỎNG HẲN
# =============================================================================

@pytest.fixture
def con_han_nghi(bo_gui_that, monkeypatch):
    """Hạn nghỉ ở Redis chạy như thật và chưa hết: đặt lúc tạo tin, không biết tin ấy sau đó hỏng."""
    da_dat = set()

    async def _dat(khoa, _gia_tri, ex=None, nx=False):
        if nx and khoa in da_dat:
            return False
        da_dat.add(khoa)
        return True

    monkeypatch.setattr(notification_dispatcher, "safe_redis_set", _dat)
    monkeypatch.setattr(
        notification_dispatcher, "safe_redis_exists", AsyncMock(side_effect=da_dat.__contains__)
    )


def _man_hinh_da_bao() -> list:
    """Cán bộ được màn hình hiện thông báo nổi kèm tiếng, mỗi lần một phần tử."""
    return [
        goi.args[1]["officer_id"] for goi in notification_dispatcher._emit_domain_event.await_args_list
    ]


async def _tin_nhac(db, kenh: str) -> int:
    return await db.scalar(
        select(func.count()).select_from(models.NotificationDelivery).where(
            models.NotificationDelivery.event == SystemEvents.CONSULTATION_REMINDER.value,
            models.NotificationDelivery.channel == kenh,
        )
    )


async def _nhac_roi_giu_hen(db, tao_lead, nguoi, nhac, kenh: str, **tin_truoc) -> list:
    """Nhắc một lần, tin ở ``kenh`` ra sao thì theo ``tin_truoc``, rồi ghi lượt giữ hẹn và nhắc lần nữa.
    Trả số tin ở kênh ấy, số chuông của cán bộ và số lần màn hình báo, mỗi thứ ``[sau lần đầu, sau lần
    hai]``."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    dem = []
    for lan in (1, 2):
        await nhac()
        dem.append((
            await _tin_nhac(db, kenh), await _tin_nhac(db, "browser"), len(_man_hinh_da_bao())
        ))
        if lan == 1:
            await db.execute(
                update(models.NotificationDelivery)
                .where(models.NotificationDelivery.channel == kenh).values(**tin_truoc)
            )
            await _giu_hen(db, lead, nguoi, hen)
            await db.commit()
    return [list(cot) for cot in zip(*dem)]


def _truoc(phut: float) -> datetime:
    return datetime.now(timezone.utc) - phut * MINUTE


TIN_ZALO_TRUOC = {  # tin trước ra sao → có gửi lại cho khách không
    "mau_tin_khong_ton_tai": (lambda: {"status": "dead_lettered", "last_attempt_at": _truoc(3)}, True),
    "luc_ay_khach_chua_dong_y": (lambda: {"status": "skipped"}, True),
    "zalo_nhan_roi_moi_bao_hong": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3), "sent_at": _truoc(2)}, True),
    "thoi_thu_roi_zalo_moi_bao_hong": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3), "dead_lettered_at": _truoc(2)}, True),
    "cho_thu_lai_roi_zalo_moi_bao_da_nhan_ma_hong": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3), "sent_at": _truoc(2),
                 "next_retry_at": _truoc(-1)}, True),
    "hong_tam_cho_thu_lai": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3), "next_retry_at": _truoc(-1)}, False),
    "hong_tam_dang_xep_hang_thu_lai": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3)}, False),
    "gui_lai_bang_tay_roi_hong_tam": (
        lambda: {"status": "failed", "last_attempt_at": _truoc(3), "sent_at": _truoc(9)}, False),
    # Bấm "Gửi lại" là xoá giờ thử cuối. Chưa kịp thử thì Zalo báo lần trước đã tới, có khi lại báo hỏng. Worker muốn gửi
    # tin ấy nữa thì xoá giờ nhận trước.
    "vua_gui_lai_thi_zalo_bao_lan_truoc_da_toi": (
        lambda: {"status": "sent", "last_attempt_at": None, "sent_at": _truoc(1)}, False),
    "vua_gui_lai_thi_zalo_bao_da_toi_roi_bao_hong": (
        lambda: {"status": "failed", "last_attempt_at": None, "sent_at": _truoc(1)}, True),
    "nhu_tren_ma_worker_sap_gui": (
        lambda: {"status": "failed", "last_attempt_at": None, "sent_at": None}, False),
    "dang_xep_hang": (lambda: {"status": "queued"}, False),
    "da_gui": (lambda: {"status": "sent", "last_attempt_at": _truoc(3), "sent_at": _truoc(3)}, False),
    "da_toi_noi": (
        lambda: {"status": "delivered", "last_attempt_at": _truoc(3), "sent_at": _truoc(3)}, False),
    "da_doc": (lambda: {"status": "read", "last_attempt_at": _truoc(3), "sent_at": _truoc(3)}, False),
    "thoi_thu_roi_zalo_moi_bao_da_toi": (
        lambda: {"status": "sent", "last_attempt_at": _truoc(3), "dead_lettered_at": _truoc(2),
                 "sent_at": _truoc(1)}, False),
    "da_toi_so_cu_roi_khach_doi_so": (
        lambda: {"status": "delivered", "destination": "84911111111",
                 "last_attempt_at": _truoc(3), "sent_at": _truoc(3)}, True),
}


@pytest.mark.parametrize("tin_truoc, gui_lai", TIN_ZALO_TRUOC.values(), ids=list(TIN_ZALO_TRUOC))
async def test_giu_hen_thi_khach_chi_duoc_gui_lai_khi_tin_truoc_khong_bao_gio_toi(
    db, tao_lead, officer_user, bo_gui_that, con_han_nghi, tin_truoc, gui_lai
):
    """Mẫu tin Zalo sai nên tin bị bỏ hẳn; sửa mẫu xong, cán bộ ghi lượt mới giữ 14:30. Tính tin hỏng ấy
    là đã gửi thì khách không bao giờ được nhắc; còn đang chờ thử lại mà gửi thêm thì khách nhận hai tin.
    Cán bộ đã có chuông cho giờ này rồi nên không nghe lần hai, màn hình cũng không báo lại."""
    zalo, chuong, man_hinh = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, "zalo", **tin_truoc()
    )

    assert zalo == [1, 2 if gui_lai else 1]
    assert (chuong, man_hinh) == ([1, 1], [1, 1])


async def test_luat_khong_gui_cho_khach_thi_giu_hen_man_hinh_cung_khong_bao_lai(
    db, tao_lead, officer_user, bo_gui_that, con_han_nghi
):
    """Không còn ai để gửi thì bộ gửi kết thúc sớm, mà nhánh ấy vẫn phát sự kiện ra màn hình."""
    await db.execute(delete(models.NotificationAction).where(models.NotificationAction.channel == "zalo"))

    _, chuong, man_hinh = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, "browser", status="sent"
    )

    assert (chuong, man_hinh) == ([1, 1], [1, 1])


async def test_khong_con_ai_de_gui_thi_man_hinh_van_duoc_bao(db, tao_lead, officer_user, bo_gui_that):
    """Cán bộ tắt chuông, luật không gửi cho khách. Màn hình vẫn phải nhận sự kiện để tải lại danh sách hẹn."""
    now = datetime.now(timezone.utc)
    await tao_lead([Luot("A", now - DAY, hen=now + 10 * MINUTE)])
    db.add(models.NotificationPreference(user_id=officer_user.id, browser_enabled=False, type_preferences={}))
    await db.execute(delete(models.NotificationAction).where(models.NotificationAction.channel == "zalo"))
    await db.commit()

    assert await bo_gui_that() == {}
    assert len(_man_hinh_da_bao()) == 1


@pytest_asyncio.fixture(params=["zalo_cho_khach", "email_cho_can_bo", "khach_la_tai_khoan_noi_bo"])
async def duong_gui(request, db, officer_user, bo_gui_that, monkeypatch) -> str:
    """Ba đường tạo tin của bộ gửi ngoài chuông, mỗi đường có phép chống trùng riêng. Trả kênh phải đếm."""
    if request.param == "email_cho_can_bo":
        luat = await db.scalar(select(models.NotificationRule.id).where(
            models.NotificationRule.event == SystemEvents.CONSULTATION_REMINDER.value
        ))
        db.add(models.NotificationAction(rule_id=luat, step=3, channel="email"))
        await db.commit()
        return "email"
    if request.param == "khach_la_tai_khoan_noi_bo":
        monkeypatch.setitem(EXTERNAL_RESOLVER_REGISTRY, "lead_contact", AsyncMock(
            return_value=ResolvedRecipient(recipient_kind="internal", user_id=officer_user.id)
        ))
    return "zalo"


@pytest.mark.parametrize("trang_thai, gui_lai", [("dead_lettered", True), ("sent", False)])
async def test_duong_gui_nao_cung_gui_lai_dung_khi_tin_truoc_hong_han(
    db, tao_lead, officer_user, bo_gui_that, con_han_nghi, duong_gui, trang_thai, gui_lai
):
    tin, chuong, _ = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, duong_gui, status=trang_thai
    )

    assert tin == [1, 2 if gui_lai else 1]
    assert chuong == [1, 1]


async def test_duong_gui_nao_cung_nhac_theo_gio_moi_khi_hen_doi_gio(
    db, tao_lead, officer_user, bo_gui_that, duong_gui
):
    now = datetime.now(timezone.utc)
    gio_dau, gio_sau = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    await db.commit()
    await bo_gui_that()

    await _sua(db, lead, ma["A"], officer_user, scheduled_at=gio_sau, expected_scheduled_at=gio_dau)
    await db.commit()
    await bo_gui_that()

    assert await _tin_nhac(db, duong_gui) == 2


async def test_su_kien_khong_bat_co_gui_lai_thi_tin_hong_van_tinh_la_da_co(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, monkeypatch
):
    """Sự kiện quét định kỳ phát cùng khoá ở mọi lượt: gửi lại thì kênh hỏng bao lâu là đẻ thêm tin
    hỏng bấy lâu. Còn màn hình thì vẫn được báo mỗi lượt: sự kiện khác dựa vào đó để tải lại dữ liệu."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(EVENT_CATALOG[su_kien], resend_undelivered=False))

    tin, chuong, man_hinh = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, duong_gui, status="dead_lettered"
    )

    assert (tin, chuong, man_hinh) == ([1, 1], [1, 1], [1, 2])


async def test_su_kien_khong_bat_co_gui_lai_thi_han_nghi_van_chan_tin_lap(
    db, tao_lead, officer_user, bo_gui_that, con_han_nghi, duong_gui, suat_da_dung, monkeypatch
):
    """Sự kiện không có khoá chống trùng thì hạn nghỉ là thứ duy nhất chặn tin lặp. Bị hạn nghỉ chặn thì không
    mất suất."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(
        EVENT_CATALOG[su_kien], resend_undelivered=False, dedup_key_template=None
    ))

    tin, chuong, _ = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, duong_gui, status="sent"
    )

    assert (tin, chuong) == ([1, 1], [1, 1])
    assert suat_da_dung == {officer_user.id: 1 + (duong_gui == "email")}


@pytest.mark.parametrize("khoa", ["viec-7", None], ids=["co_khoa", "khong_co_khoa"])
async def test_ten_han_nghi_khong_doi_giua_hai_ban_phan_mem(
    db, tao_lead, bo_gui_that, duong_gui, monkeypatch, khoa
):
    """Lúc đổi phiên bản, bản cũ và bản mới dùng chung Redis: tên khác nhau là bản mới không thấy hạn nghỉ bản cũ
    vừa đặt, người nhận có hai tin. Hạn nghỉ mà không tự hết thì từ lần sau không ai nhận được gì nữa."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(
        EVENT_CATALOG[su_kien], resend_undelivered=False, dedup_key_template=None
    ))
    lead, ma = await tao_lead([A])
    noi_dung = EventPayload.for_consultation_reminder(
        await db.get(models.Consultation, ma["A"]), lead, minutes_until=10
    )

    await notification_dispatcher.dispatch(db=db, event=su_kien, payload=noi_dung, dedupe_key=khoa)

    duoi, het_sau = f":{khoa}:step" if khoa else ":", settings.NOTIFICATION_COOLDOWN_SECONDS
    tin = (await db.scalars(select(models.NotificationDelivery))).all()
    assert {duong_gui, "browser"} <= {t.channel for t in tin}
    assert {
        (goi.args[0], goi.kwargs.get("ex")) for goi in notification_dispatcher.safe_redis_set.await_args_list
    } == {
        (f"notif:cooldown:{su_kien.value}:{t.destination or t.user_id}:{t.channel}{duoi}{t.action_step}", het_sau)
        for t in tin
    }


async def test_hai_viec_khac_nhau_thi_han_nghi_viec_nay_khong_chan_viec_kia(
    db, tao_lead, bo_gui_that, con_han_nghi, duong_gui, monkeypatch
):
    """Hạn nghỉ tính chung cho cả sự kiện thì hai khách cùng có việc trong một phút, người nhận chỉ biết một."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(EVENT_CATALOG[su_kien], resend_undelivered=False))
    lead, ma = await tao_lead([A])
    noi_dung = EventPayload.for_consultation_reminder(
        await db.get(models.Consultation, ma["A"]), lead, minutes_until=10
    )
    for viec in ("viec-7", "viec-8"):
        await notification_dispatcher.dispatch(db=db, event=su_kien, payload=noi_dung, dedupe_key=viec)
        await db.commit()

    assert (await _tin_nhac(db, "browser"), await _tin_nhac(db, duong_gui)) == (2, 2)


async def test_hai_luot_cung_khoa_chay_chong_thi_luot_sau_thay_tin_luot_truoc_vua_luu(
    db, tao_lead, bo_gui_that, duong_gui, suat_da_dung, monkeypatch
):
    """Lượt trước chạy quá hạn giữ chỗ nên sổ chờ giao lại việc ấy cho lượt sau. Lượt trước vừa lưu xong thì hạn nghỉ
    của nó mất (hết hạn, hay Redis khởi động lại), lượt sau đặt được hạn nghỉ. Nó mà hỏi "ai đã có tin" từ trước lúc
    ấy thì không thấy tin vừa lưu: ai cũng nhận hai tin.

    Suất hạn mức thì trừ ngay khi lấy được hạn nghỉ, như mọi sự kiện không gửi lại: chỉ nhắc hẹn mới trừ sau."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(EVENT_CATALOG[su_kien], resend_undelivered=False))
    lead, ma = await tao_lead([A])
    noi_dung = EventPayload.for_consultation_reminder(
        await db.get(models.Consultation, ma["A"]), lead, minutes_until=10
    )
    await db.commit()
    luot_truoc_con_dang_chay, suat_cua_luot_truoc = [True], Counter()

    async def _phat() -> None:
        async with mo_phien(1) as (phien, _):
            await notification_dispatcher.dispatch(db=phien, event=su_kien, payload=noi_dung, dedupe_key="viec-7")
            await phien.commit()

    async def _dat_han_nghi(*_, **__) -> bool:
        if luot_truoc_con_dang_chay:
            luot_truoc_con_dang_chay.clear()
            await _phat()
            suat_cua_luot_truoc.update(suat_da_dung)
        return True

    monkeypatch.setattr(notification_dispatcher, "safe_redis_set", _dat_han_nghi)

    await _phat()

    assert (await _tin_nhac(db, "browser"), await _tin_nhac(db, duong_gui)) == (1, 1)
    assert await db.scalar(select(func.count()).select_from(models.Notification)) == 1
    assert suat_da_dung == suat_cua_luot_truoc + suat_cua_luot_truoc != Counter()


async def test_su_kien_khong_co_khoa_chong_trung_thi_csdl_khong_chan_tin_nao(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, monkeypatch
):
    """Hết hạn nghỉ thì phát lại là gửi lại. Coi "không có khoá" là một khoá chung thì từ lần phát thứ hai trở
    đi không ai nhận được gì nữa."""
    su_kien = SystemEvents.CONSULTATION_REMINDER
    monkeypatch.setitem(EVENT_CATALOG, su_kien, replace(
        EVENT_CATALOG[su_kien], resend_undelivered=False, dedup_key_template=None
    ))

    tin, chuong, _ = await _nhac_roi_giu_hen(
        db, tao_lead, officer_user, bo_gui_that, duong_gui, status="sent"
    )

    assert (tin, chuong) == ([1, 2], [1, 2])


async def test_moi_gio_hen_duoc_nhac_dung_mot_lan_du_doi_di_roi_dat_lai(
    db, tao_lead, officer_user, bo_gui_that
):
    """Trùng khoá là bộ gửi bỏ im lặng: khoá không đổi theo giờ hẹn thì giờ mới không ai được nhắc,
    còn đặt lại đúng giờ đã nhắc ở lượt mới mà ra khoá khác thì khách nhận hai tin cho một giờ."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_sau = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    await db.commit()
    assert await bo_gui_that() == {officer_user.id: 1, KHACH: 1}

    await _sua(db, lead, ma["A"], officer_user, scheduled_at=gio_sau, expected_scheduled_at=gio_dau)
    await db.commit()
    assert await bo_gui_that() == {officer_user.id: 2, KHACH: 2}

    moi = await _dat_hen(db, lead, officer_user, gio_dau)
    await db.commit()
    assert await _con_hieu_luc(db, lead, now) == [moi.id]
    assert await bo_gui_that() == {officer_user.id: 2, KHACH: 2}


async def _doi_roi_tra_ve(db, lead, ma_luot, nguoi, gio_dau: datetime, gio_khac: datetime) -> None:
    for cu, moi in [(gio_dau, gio_khac), (gio_khac, gio_dau)]:
        await _sua(db, lead, ma_luot, nguoi, scheduled_at=moi, expected_scheduled_at=cu)
    await db.commit()


async def test_nguoi_da_nhan_tin_thi_luot_nhac_sau_khong_tru_suat_cua_ho(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, suat_da_dung, monkeypatch
):
    """Hạn mức mỗi giờ đếm chung mọi thông báo của một người. Dời hẹn rồi trả về đúng giờ đã nhắc thì lượt
    nhắc sau không gửi gì cho ai; trừ suất ở lượt ấy là tin của lead khác bị bỏ, không một lời báo."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_khac = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    await db.commit()
    mot_lead = await bo_gui_that()
    monkeypatch.setattr(settings, "NOTIFICATION_RATE_LIMIT_PER_HOUR", 2 * suat_da_dung[officer_user.id])

    await _doi_roi_tra_ve(db, lead, ma["A"], officer_user, gio_dau, gio_khac)
    assert await bo_gui_that() == mot_lead
    assert await _luot(db, ma["A"], "reminder_sent") is True, "tác vụ chưa xét lại hẹn này"

    await tao_lead([Luot("A", now - DAY, hen=gio_khac)])
    await db.commit()
    assert await bo_gui_that() == mot_lead + mot_lead


async def test_can_bo_het_suat_trong_gio_thi_chi_con_khach_duoc_nhac(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, monkeypatch
):
    """Hết suất thì cán bộ không có chuông; màn hình là thứ duy nhất còn báo cho họ, im nốt là lỡ hẹn."""
    so_tin_can_bo = 1 + (duong_gui == "email")
    monkeypatch.setattr(settings, "NOTIFICATION_RATE_LIMIT_PER_HOUR", so_tin_can_bo)
    now = datetime.now(timezone.utc)
    da_nhan = []
    for _ in range(2):
        await tao_lead([Luot("A", now - DAY, hen=now + 5 * MINUTE)])
        await db.commit()
        da_nhan.append(await bo_gui_that())

    lead_dau, hai_lead = da_nhan
    assert lead_dau - (hai_lead - lead_dau) == {officer_user.id: so_tin_can_bo}
    assert _man_hinh_da_bao() == [officer_user.id] * 2


async def test_ghi_chuong_hong_o_lan_dau_thi_giu_hen_la_duoc_nhac_ngay(
    db, tao_lead, officer_user, bo_gui_that, con_han_nghi, monkeypatch
):
    """Ghi chuông hỏng thì cả lượt nhắc bị bỏ mà lượt tư vấn vẫn mang dấu "đã nhắc"; chỉ màn hình được báo. Hạn
    nghỉ đặt ở lần hỏng ấy mà còn hiệu lực thì cán bộ giữ hẹn trong năm phút sau đó không nghe gì."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    with monkeypatch.context() as dang_hong:
        dang_hong.setattr(
            notification_dispatcher, "_bulk_create_notifications", AsyncMock(side_effect=RuntimeError("hỏng"))
        )
        assert await bo_gui_that() == {}
    assert len(_man_hinh_da_bao()) == 1

    await _giu_hen(db, lead, officer_user, hen)
    await db.commit()

    assert await bo_gui_that() == {officer_user.id: 1, KHACH: 1}


async def _tin_ngoai_chuong(db) -> dict:
    """``{mã tin: kênh}``."""
    dong = await db.execute(
        select(models.NotificationDelivery.id, models.NotificationDelivery.channel)
        .where(models.NotificationDelivery.channel != "browser")
    )
    return dict(dong.tuples().all())


async def test_redis_hong_luc_nhac_thi_moi_tin_van_vao_hang_doi(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, hang_doi, monkeypatch
):
    """Tin nằm ngoài hàng đợi thì chỉ còn lượt dọn tin kẹt quá 30 phút nhặt lên: khách nhận lời nhắc khi giờ hẹn
    đã qua."""
    for ten, loi in [
        ("safe_redis_set", ConnectionError("Redis hỏng")),
        ("redis_fixed_window_incr_or_raise", RedisUnavailableError("Redis hỏng")),
    ]:
        monkeypatch.setattr(notification_dispatcher, ten, AsyncMock(side_effect=loi))
    now = datetime.now(timezone.utc)
    await tao_lead([Luot("A", now - DAY, hen=now + 10 * MINUTE)])
    await db.commit()

    da_nhac = await bo_gui_that()

    assert da_nhac[officer_user.id] >= 1 and await _tin_nhac(db, duong_gui) == 1
    assert sorted(hang_doi) == sorted(await _tin_ngoai_chuong(db))


async def _quet_thu_lai(monkeypatch) -> dict:
    """Lượt quét hai phút một lần, chạy thật: đưa tin tới giờ thử lại vào hàng đợi. Trả kết quả của tác vụ."""
    than = []
    with monkeypatch.context() as mp:
        mp.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
        delivery_tasks.sweep_retry_deliveries.run()
    return await than.pop()()


async def _don_tin_ket(monkeypatch) -> dict:
    """Lượt dọn 15 phút một lần, chạy thật: xếp lại các tin chờ gửi đã quá 30 phút."""
    than = []
    with monkeypatch.context() as mp:
        mp.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
        delivery_tasks.reconcile_stale_deliveries.run()
    return await than.pop()()


async def test_hang_doi_mat_sau_khi_da_luu_tin_thi_luot_quet_thu_lai_gui_bu(
    db, tao_lead, bo_gui_that, duong_gui, worker_gui, monkeypatch
):
    """Redis mất đúng lúc tác vụ nhắc đang chạy: tin đã lưu, lượt hẹn đã mang dấu "đã nhắc" nên không ai nhắc
    lại. Bỏ mặc thì chỉ còn lượt dọn tin kẹt quá 30 phút: khách nhận lời nhắc khi giờ hẹn đã qua."""
    now = datetime.now(timezone.utc)
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=now + 10 * MINUTE)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    with monkeypatch.context() as dang_hong:
        dang_hong.setattr(
            delivery_tasks.execute_notification_delivery, "apply_async",
            MagicMock(side_effect=ConnectionError("Redis hỏng")),
        )
        await bo_gui_that()
    assert worker_gui() == {}

    await _quet_thu_lai(monkeypatch)

    da_luu = Counter((await _tin_ngoai_chuong(db)).values())
    assert da_luu[duong_gui] == 1 and worker_gui() == da_luu


def _tin_cho_thu_lai(nguoi, **them) -> models.NotificationDelivery:
    """Tin của một sự kiện bất kỳ, hỏng tạm một lần và vừa tới giờ thử lại."""
    return _tin_hong(**{
        "event": SystemEvents.LEAD_ASSIGNED.value, "recipient_kind": "internal", "user_id": nguoi.id,
        "dedupe_key": None, "status": "failed", "attempt_count": int(them.get("status") != "queued"),
        "next_retry_at": _truoc(0.5), **them,
    })


async def _con_lich_thu_lai(db) -> list:
    return sorted(await db.scalars(
        select(models.NotificationDelivery.id).where(models.NotificationDelivery.next_retry_at.isnot(None))
    ))


@pytest.mark.parametrize("co_do_tre", [False, True], ids=["buoc_gui_ngay", "buoc_co_do_tre"])
async def test_dong_ho_lui_ngay_luc_worker_nhan_tin_thi_tin_van_duoc_gui_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch, co_do_tre
):
    """Lượt quét thấy tin đã tới giờ thử lại và xếp hàng. Worker nhận ngay, đúng lúc đồng hồ máy vừa lùi nên thấy còn
    sớm và bỏ qua; lượt quét rồi cũng xoá lịch của tin ấy thì không còn ai gửi nó nữa. Bước có độ trễ cũng vậy: giờ của
    bước tới từ trước rồi, coi như chưa tới rồi đặt lại giờ mà hàng đợi từ chối là mất tin."""
    db.add(_tin_cho_thu_lai(officer_user, scheduled_for=_truoc(5) if co_do_tre else None))
    await db.commit()

    def _xep(args, countdown=0, **them):
        if countdown:
            raise ConnectionError("Redis hỏng")
        hang_doi.append(_viec(args, **them))
        with monkeypatch.context() as dang_lui:
            dang_lui.setattr(
                delivery_tasks, "datetime", MagicMock(now=lambda mui_gio: datetime.now(mui_gio) - HOUR)
            )
            with suppress(ConnectionError):
                assert chay_tien_trinh_khac(worker_gui) == {}

    with monkeypatch.context() as luot_dau:
        luot_dau.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)
        await _quet_thu_lai(monkeypatch)
    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"email": 1}


async def test_dong_ho_lui_sau_khi_luot_quet_xoa_lich_thi_worker_van_gui_tin_co_do_tre(
    db, officer_user, hang_doi, worker_gui, monkeypatch
):
    """Như ca trên mà worker nhận tin sau khi lượt quét đã xoá lịch: đặt lại giờ rồi bị hàng đợi từ chối thì tin vừa
    không ở hàng đợi, vừa không còn lịch."""
    tin = _tin_cho_thu_lai(officer_user, scheduled_for=_truoc(5), next_retry_at=None)
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    tu_choi = MagicMock(side_effect=ConnectionError("Redis hỏng"))
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", tu_choi)
    monkeypatch.setattr(delivery_tasks, "datetime", MagicMock(now=lambda mui_gio: datetime.now(mui_gio) - HOUR))

    assert worker_gui() == {"email": 1}


@pytest.mark.parametrize("bam_gui_lai", [False, True], ids=["dong_ho_nhay_toi", "co_nguoi_bam_gui_lai"])
async def test_tin_worker_vua_thu_thi_luot_quet_dang_chay_khong_xep_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch, bam_gui_lai
):
    """Lượt quét vừa xếp tin đầu thì worker thử ngay, hết giờ chờ, hẹn lại sau bốn phút; rồi đồng hồ máy nhảy tới năm
    phút, hay có người bấm Gửi lại. Lượt ấy mà xếp tin đầu lần nữa là gửi khi chưa kịp nghe nhà cung cấp báo lần trước
    thật ra đã tới: người nhận có hai tin, tin thì mất oan một lượt thử."""
    dau, sau = hai_tin = [_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()
    da_xep, da_thu = [], []

    async def _lai_toi_gio():
        async with delivery_tasks.task_db_session() as phien_khac:
            da_thu.append(await phien_khac.scalar(select(models.NotificationDelivery.attempt_count)
                                                  .where(models.NotificationDelivery.id == dau.id)))
            if bam_gui_lai:
                assert (await replay_delivery(phien_khac, dau.id))[0] is True
            else:
                await phien_khac.execute(
                    update(models.NotificationDelivery).where(models.NotificationDelivery.id == dau.id)
                    .values(next_retry_at=models.NotificationDelivery.next_retry_at - 5 * MINUTE)
                )
            await phien_khac.commit()

    def _xep(args, **them):
        da_xep.append(args[0])
        if da_xep == [dau.id]:
            hang_doi.append(_viec(args, **them))
            assert chay_tien_trinh_khac(worker_gui, "hết giờ chờ") == {}
            chay_tien_trinh_khac(asyncio.run, _lai_toi_gio())

    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)

    await _quet_thu_lai(monkeypatch)

    assert da_xep == [dau.id, sau.id]
    assert await _con_lich_thu_lai(db) == [dau.id]
    assert da_thu == [2]  # worker đã thử thật, không phải bỏ qua


async def test_hang_doi_mat_giua_luot_quet_thi_tin_da_xep_cung_con_lich(db, officer_user, monkeypatch):
    """Hàng đợi nhận tin đầu rồi hỏng: tin ấy mất theo, tin sau thì báo lỗi. Xoá lịch từng tin ngay lúc xếp xong là
    không còn ai gửi tin đầu, vì lượt dọn tin kẹt chỉ nhặt tin đang chờ gửi, không nhặt tin đã hỏng một lần."""
    hai_tin = [_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()
    monkeypatch.setattr(
        delivery_tasks.execute_notification_delivery, "apply_async",
        MagicMock(side_effect=[None, ConnectionError("Redis hỏng")]),
    )

    with pytest.raises(ConnectionError):
        await _quet_thu_lai(monkeypatch)

    assert await _con_lich_thu_lai(db) == [tin.id for tin in hai_tin]


async def test_luot_quet_dang_xep_hang_thi_bam_gui_lai_van_duoc(db, officer_user, monkeypatch):
    """Hàng đợi treo thì lượt quét đứng lại ở tin đang xếp, có khi rất lâu rồi báo lỗi. Lúc ấy chưa ai gửi gì cả: bấm
    Gửi lại đúng tin ấy, hay một tin khác trong lô, thì phải được ngay."""
    hai_tin = [_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()
    duoc = []

    async def _gui_lai(ma):
        async with delivery_tasks.task_db_session() as nguoi_van_hanh:
            duoc.append((await replay_delivery(nguoi_van_hanh, ma))[0])
            await nguoi_van_hanh.commit()

    def _xep(args):
        if not duoc:
            for tin in hai_tin:
                chay_tien_trinh_khac(asyncio.run, _gui_lai(tin.id))

    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)

    await _quet_thu_lai(monkeypatch)

    assert duoc == [True, True]


WORKER_GOI_RA_NGOAI = {  # worker đứng lại ở đâu → (lệnh ấy, trạng thái của tin nó đang xét, nó có giữ dòng tin không)
    "dat_lai_gio_o_hang_doi": (None, "queued", False),
    "hoi_han_muc": ((notification_quota_service, "check_quota"), "failed", False),
    "hoi_cau_dao": ((notification_circuit_breaker, "check_channel_health"), "failed", False),
    "dang_gui_tin_moi": ((notification_circuit_breaker, "record_success"), "queued", True),
}


@pytest.mark.parametrize("cho_hoi, trang_thai, giu_dong", WORKER_GOI_RA_NGOAI.values(), ids=list(WORKER_GOI_RA_NGOAI))
async def test_worker_treo_luc_goi_ra_ngoai_thi_bam_gui_lai_van_duoc_ngay(
    db, officer_user, hang_doi, worker_gui, monkeypatch, cho_hoi, trang_thai, giu_dong
):
    """Hàng đợi hay Redis treo đúng lúc worker gọi tới. Lượt quét thử lại mà đứng đợi dòng của tin worker đang xét, tay
    vẫn giữ dòng của tin khác trong lô, thì bấm Gửi lại tin nào cũng đợi tới khi yêu cầu hết hạn. Nên chưa gửi thì
    worker chưa được giữ dòng; còn tin MỚI (lần xếp hàng đầu tiên báo lỗi) thì kể cả lúc worker đang gửi nó, lượt quét
    cũng không được đợi."""
    tin_khac, dang_xet = hai_tin = [
        _tin_cho_thu_lai(officer_user, next_retry_at=_truoc(2)),
        _tin_cho_thu_lai(
            officer_user, next_retry_at=_truoc(1), channel="zalo_bot", status=trang_thai,
            scheduled_for=None if cho_hoi else _truoc(-10),
        ),
    ]
    db.add_all(hai_tin)
    await db.commit()
    dang_treo, di_tiep, treo_kip = threading.Event(), threading.Event(), []

    def _treo() -> bool:
        dang_treo.set()
        return di_tiep.wait(30)

    def _xep(args, countdown=0, **them):
        if countdown:
            _treo()
        elif args == [dang_xet.id]:
            hang_doi.append(_viec(args, **them))
            luong.submit(worker_gui)
            treo_kip.append(dang_treo.wait(10))  # lượt quét còn giữ dòng này thì worker không tới được chỗ treo

    if cho_hoi:
        monkeypatch.setattr(*cho_hoi, AsyncMock(side_effect=lambda *_, **__: _treo()))
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)
    duoc = []
    async with mo_phien(1) as (nguoi_van_hanh, chay):
        with ThreadPoolExecutor(1) as luong:
            try:
                luot = chay(_quet_thu_lai(monkeypatch))
                await asyncio.wait({luot}, timeout=3)  # phải đợi worker thì lượt quét đứng lại ở đây
                con_ranh = await nguoi_van_hanh.scalar(
                    select(models.NotificationDelivery.id).where(models.NotificationDelivery.id == dang_xet.id)
                    .with_for_update(skip_locked=True)
                )
                await nguoi_van_hanh.commit()
                for tin in hai_tin:
                    bam = replay_delivery(nguoi_van_hanh, tin.id)
                    duoc.append((await asyncio.wait_for(bam, timeout=5))[0])
                    await nguoi_van_hanh.commit()
            finally:
                di_tiep.set()
        await luot

    assert treo_kip == [True]
    assert (con_ranh is None) == giu_dong
    assert duoc == [True, trang_thai == "failed"]  # tin còn đang chờ gửi thì chưa có gì để gửi lại
    hang_doi.extend(tin.id for tin, xep in zip(hai_tin, duoc) if xep)
    assert worker_gui() == {"email": 1, **({"zalo_bot": 1} if cho_hoi else {})}


async def test_luot_quet_dang_doi_worker_thi_tin_khac_trong_lo_van_con_lich(db, officer_user, hang_doi, monkeypatch):
    """Tin vừa vào hàng đợi là worker nhận, giữ dòng ấy tới khi nhà cung cấp trả lời, có khi hàng chục giây; lượt
    quét phải đợi mới xét được lịch của nó. Lượt quét đứt giữa lúc ấy, hàng đợi lại đánh rơi một tin khác vừa xếp: tin
    kia mà mất lịch rồi thì không còn ai gửi."""
    con_lai, dang_gui = hai_tin = [_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()

    async with mo_phien(2) as (worker, phien_khac, chay):
        await worker.get(models.NotificationDelivery, dang_gui.id, with_for_update=True)
        luot = chay(_quet_thu_lai(monkeypatch))
        await cho_bi_chan(worker, luot, models.NotificationDelivery)
        assert await _con_lich_thu_lai(phien_khac) == [con_lai.id, dang_gui.id]
        await worker.execute(
            update(models.NotificationDelivery).where(models.NotificationDelivery.id == dang_gui.id)
            .values(next_retry_at=_truoc(-2))
        )
        await worker.commit()
        await luot

    assert hang_doi == [con_lai.id, dang_gui.id]
    assert await _con_lich_thu_lai(db) == [dang_gui.id]


async def test_luot_quet_dang_doi_worker_thi_bam_gui_lai_tin_khac_van_duoc(db, officer_user, hang_doi, monkeypatch):
    """Lượt quét đợi worker gửi xong một tin thì giữ luôn dòng của tin khác trong lô. Bấm Gửi lại tin ấy có khi phải
    đợi theo, nhưng rồi phải được: chẳng ai đang gửi nó cả."""
    con_lai, dang_gui = hai_tin = [_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()

    async with mo_phien(3) as (worker, nguoi_van_hanh, hoi, chay):
        await worker.get(models.NotificationDelivery, dang_gui.id, with_for_update=True)
        luot = chay(_quet_thu_lai(monkeypatch))
        await cho_bi_chan(worker, luot, models.NotificationDelivery)
        pid = await pid_cua(nguoi_van_hanh)
        bam = chay(replay_delivery(nguoi_van_hanh, con_lai.id))
        while not bam.done() and not await dang_cho(hoi, models.NotificationDelivery, pid):
            await asyncio.sleep(0.05)
        await worker.rollback()
        await luot

        assert (await bam)[0] is True


async def test_tin_moi_dang_o_tay_worker_thi_luot_quet_de_no_lai_luot_sau(db, officer_user, hang_doi, monkeypatch):
    """Lần xếp hàng đầu báo lỗi mà thật ra tin đã vào: worker đang gửi nó, có khi hàng chục giây. Lượt quét không đứng
    đợi, tin khác vẫn được xếp. Worker chết giữa chừng thì lượt sau xếp lại."""
    cho_thu_lai, dang_gui = hai_tin = [_tin_cho_thu_lai(officer_user, status=t) for t in ("failed", "queued")]
    db.add_all(hai_tin)
    await db.commit()

    async with mo_phien(1) as (worker, _):
        await worker.get(models.NotificationDelivery, dang_gui.id, with_for_update=True)
        await asyncio.wait_for(_quet_thu_lai(monkeypatch), timeout=5)
        assert hang_doi == [cho_thu_lai.id]
    await _quet_thu_lai(monkeypatch)

    assert hang_doi == [cho_thu_lai.id, dang_gui.id]


async def test_hang_doi_lai_mat_luc_xep_tin_moi_thi_chi_tin_chua_vao_con_lich(db, officer_user, monkeypatch):
    """Redis chập chờn: lượt quét xếp được tin đầu, tới tin sau lại báo lỗi. Tin sau phải còn lịch cho lượt kế; tin đầu
    thì không, kẻo hàng đợi chậm là cứ hai phút lại có thêm một bản của nó."""
    hai_tin = [_tin_cho_thu_lai(officer_user, status="queued", next_retry_at=_truoc(p)) for p in (2, 1)]
    db.add_all(hai_tin)
    await db.commit()
    monkeypatch.setattr(
        delivery_tasks.execute_notification_delivery, "apply_async",
        MagicMock(side_effect=[None, ConnectionError("Redis hỏng")]),
    )

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 1}

    assert await _con_lich_thu_lai(db) == [hai_tin[1].id]


async def test_worker_vua_gui_xong_dung_luc_luot_quet_lay_tin_moi_thi_khong_dong_nao_bi_giu(
    db, officer_user, hang_doi, monkeypatch
):
    """PostgreSQL giữ dòng rồi mới xét lại điều kiện: worker vừa gửi xong một tin thì câu lấy tin mới không trả nó ra mà
    dòng ấy vẫn bị giữ. Lượt quét phải buông nó trước khi xếp các tin khác, kẻo hàng đợi treo là người bấm Gửi lại phải
    đợi theo."""
    vua_gui, tin_moi = hai_tin = [
        _tin_cho_thu_lai(officer_user, next_retry_at=None), _tin_cho_thu_lai(officer_user, status="queued"),
    ]
    db.add_all(hai_tin)
    await db.commit()
    lay_that = NotificationDeliveryRepository.take_unqueued

    async def _lay_va_giu(repo, **them):
        await repo.db.get(models.NotificationDelivery, vua_gui.id, with_for_update=True)
        return await lay_that(repo, **them)

    async def _gui_lai(ma) -> bool:
        async with delivery_tasks.task_db_session() as nguoi_van_hanh:
            return (await asyncio.wait_for(replay_delivery(nguoi_van_hanh, ma), timeout=5))[0]

    def _xep(args, **them):
        hang_doi.append(_viec(args, **them))
        assert chay_tien_trinh_khac(asyncio.run, _gui_lai(vua_gui.id)) is True

    monkeypatch.setattr(NotificationDeliveryRepository, "take_unqueued", _lay_va_giu)
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 1}
    assert hang_doi == [tin_moi.id]


async def test_khong_co_tin_nao_de_xep_thi_luot_quet_khong_ghi_gi_vao_bang_tin(db, officer_user, hang_doi, monkeypatch):
    """Phần lớn lượt quét không có gì để làm. Câu sửa của một lô rỗng chẳng khớp dòng nào mà vẫn xin khoá ghi của cả bảng:
    ai đang tạo chỉ mục cho bảng tin là lượt quét đứng đợi theo."""
    db.add(_tin_cho_thu_lai(officer_user, next_retry_at=_truoc(-5)))
    await db.commit()

    async with mo_phien(1) as (dang_tao_chi_muc, _):
        await dang_tao_chi_muc.execute(text("LOCK TABLE notification_delivery IN SHARE MODE"))
        assert await asyncio.wait_for(_quet_thu_lai(monkeypatch), timeout=5) == {"enqueued": 0}


async def test_luot_quet_truoc_con_giu_khoa_thi_luot_nay_thoi(db, officer_user, hang_doi, monkeypatch):
    """Hai lượt quét cùng đọc một lô tin tới giờ thử lại thì mỗi tin vào hàng đợi hai lần. Lượt trước chết giữa chừng thì
    khoá của nó tự hết sau hai phút, đúng một nhịp quét."""
    db.add_all([_tin_cho_thu_lai(officer_user), _tin_cho_thu_lai(officer_user, status="queued")])
    await db.commit()
    da_xin = []

    @asynccontextmanager
    async def _dang_bi_giu(khoa, timeout):
        da_xin.append((khoa, timeout))
        yield False

    monkeypatch.setattr("app.utils.redis_lock.acquire_redis_lock", _dang_bi_giu)

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 0, "skipped_lock": True}
    assert hang_doi == []
    assert da_xin == [("sweep_retry_deliveries", 120)]


async def test_csdl_hong_luc_doc_tin_cho_thu_lai_thi_tin_moi_con_cho_luot_sau(db, officer_user, hang_doi, monkeypatch):
    """Tin mới đã gỡ lịch, đã lưu mà chưa xếp thì chỉ còn lượt dọn tin kẹt quá 30 phút nhặt lên: giữa hai việc ấy không
    được có câu nào khác có thể hỏng."""
    tin = _tin_cho_thu_lai(officer_user, status="queued")
    db.add(tin)
    await db.commit()
    with monkeypatch.context() as dang_hong:
        dang_hong.setattr(
            NotificationDeliveryRepository, "find_ready_for_retry", AsyncMock(side_effect=ConnectionError("CSDL đứt"))
        )
        with pytest.raises(ConnectionError):
            await _quet_thu_lai(monkeypatch)

    await _quet_thu_lai(monkeypatch)

    assert hang_doi == [tin.id]


async def test_tin_chua_toi_gio_thu_lai_thi_luot_quet_de_yen(db, officer_user, hang_doi, monkeypatch):
    """Vừa hết giờ chờ, hẹn hai phút nữa thử lại. Xếp ngay rồi xoá lịch là worker gửi luôn, khi nhà cung cấp còn có thể
    báo lần trước thật ra đã tới: người nhận có hai tin."""
    tin = _tin_cho_thu_lai(officer_user, next_retry_at=_truoc(-2))
    db.add(tin)
    await db.commit()

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 0}

    assert hang_doi == [] and await _con_lich_thu_lai(db) == [tin.id]


async def test_tin_da_nam_trong_hang_doi_thi_luot_quet_khong_xep_them(db, officer_user, hang_doi, monkeypatch):
    """Tin đã vào hàng đợi thì không mang lịch. Lượt quét nhặt cả chúng thì cứ hai phút mỗi tin lại thêm một việc thừa,
    tin của bước có độ trễ một ngày thêm hơn bảy trăm việc."""
    _, chua_vao = hai_tin = [
        _tin_cho_thu_lai(officer_user, status="queued", next_retry_at=lich) for lich in (None, _truoc(1))
    ]
    db.add_all(hai_tin)
    await db.commit()

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 1}

    assert hang_doi == [chua_vao.id]


async def test_nhieu_tin_moi_thi_tin_cho_thu_lai_khong_phai_lui_luot(db, officer_user, hang_doi, monkeypatch):
    """Hàng đợi hỏng đúng lúc báo cho cả trăm người. Để chung một lô thì chúng chiếm hết chỗ của lượt quét, tin chờ thử
    lại của sự kiện khác phải lùi mấy lượt."""
    cho_thu_lai, *_ = cac_tin = [
        _tin_cho_thu_lai(officer_user),
        *(_tin_cho_thu_lai(officer_user, status="queued", next_retry_at=_truoc(1)) for _ in range(100)),
    ]
    db.add_all(cac_tin)
    await db.commit()

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 101}

    assert cho_thu_lai.id in hang_doi


async def test_hang_doi_treo_giua_lo_tin_cho_gui_thi_tin_toi_gio_thu_lai_khong_phai_doi(
    db, officer_user, monkeypatch
):
    """Hàng đợi nhận một tin chờ gửi rồi treo ở tin sau, có khi mấy phút. Tin đã tới giờ thử lại phải vào hàng đợi từ
    trước đó rồi; tin tới giờ trong lúc treo thì lượt quét kế tiếp vẫn xếp được, không phải đợi lượt đang treo."""
    toi_gio, toi_gio_sau, *cho_gui = cac_tin = [
        _tin_cho_thu_lai(officer_user, next_retry_at=_truoc(1)),
        _tin_cho_thu_lai(officer_user, next_retry_at=_truoc(-1)),
        *(_tin_cho_thu_lai(officer_user, status="queued", next_retry_at=_truoc(p)) for p in (3, 2)),
    ]
    db.add_all(cac_tin)
    await db.commit()
    da_xep, luc_treo = [], []

    async def _mot_phut_sau():
        async with delivery_tasks.task_db_session() as phien_khac:
            luc_treo.append(([*da_xep], await _con_lich_thu_lai(phien_khac)))
            await phien_khac.execute(
                update(models.NotificationDelivery).where(models.NotificationDelivery.id == toi_gio_sau.id)
                .values(next_retry_at=_truoc(0))
            )
            await phien_khac.commit()
        await _quet_thu_lai(monkeypatch)

    def _xep(args, **_):
        if args == [cho_gui[1].id] and not luc_treo:
            chay_tien_trinh_khac(asyncio.run, _mot_phut_sau())
        da_xep.append(args[0])

    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)

    await _quet_thu_lai(monkeypatch)

    assert luc_treo == [([toi_gio.id, cho_gui[0].id], [toi_gio_sau.id])]
    assert da_xep == [toi_gio.id, cho_gui[0].id, toi_gio_sau.id, cho_gui[1].id]
    assert await _con_lich_thu_lai(db) == []


@pytest.mark.parametrize("trang_thai", ["failed", "queued"])
async def test_moi_luot_quet_chi_xep_mot_tram_tin_toi_gio_truoc(
    db, officer_user, hang_doi, monkeypatch, trang_thai
):
    """Kênh hỏng lâu thì cả trăm tin cùng chờ. Lấy theo mã tin thì tin cũ chen trước tin nhắc hẹn vừa ghi mà đã tới giờ
    từ trước, khách nhận lời nhắc khi giờ hẹn đã qua."""
    toi_gio_sau_cung, *con_lai = cac_tin = [
        _tin_cho_thu_lai(officer_user, status=trang_thai, next_retry_at=_truoc(100 + i)) for i in range(101)
    ]
    db.add_all(cac_tin)
    await db.commit()

    assert await _quet_thu_lai(monkeypatch) == {"enqueued": 100}

    assert hang_doi == [tin.id for tin in reversed(con_lai)]
    assert await _con_lich_thu_lai(db) == [toi_gio_sau_cung.id]


@pytest.mark.parametrize("trang_thai", ["failed", "queued"])
async def test_tin_chung_lich_voi_tin_vua_xep_ma_ngoai_lo_thi_con_lich(
    db, officer_user, hang_doi, monkeypatch, trang_thai
):
    """Hàng đợi hỏng lúc vừa lưu cả loạt tin thì mọi tin trong loạt mang chung một lịch. Xoá lịch theo giờ mà không theo
    đúng tin là tin chưa được xếp cũng mất lịch: không còn ai gửi nó nữa."""
    chung = _truoc(1)
    db.add_all([_tin_cho_thu_lai(officer_user, status=trang_thai, next_retry_at=chung) for _ in range(101)])
    await db.commit()

    await _quet_thu_lai(monkeypatch)

    [ngoai_lo] = await _con_lich_thu_lai(db)
    assert len(hang_doi) == 100 and ngoai_lo not in hang_doi


@pytest.mark.parametrize("trang_thai, con_thieu, da_giao", [
    ("failed", timedelta(0), {"email": 1}), ("failed", timedelta(microseconds=1), {}), ("queued", HOUR, {"email": 1}),
], ids=["vua_dung_gio", "con_som", "tin_cho_gui_khong_phai_doi"])
async def test_worker_chi_bo_qua_tin_chua_toi_gio_thu_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch, trang_thai, con_thieu, da_giao
):
    """Tin chờ gửi cũng có khi mang lịch, để lượt quét nhìn thấy nó. Vừa bấm "Gửi lại" mà đồng hồ máy lùi thì lịch ấy
    nằm ở phía trước: worker đợi theo là người bấm phải chờ tới lượt quét sau."""
    bay_gio = datetime.now(timezone.utc)
    tin = _tin_cho_thu_lai(officer_user, status=trang_thai, next_retry_at=bay_gio + con_thieu)
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    monkeypatch.setattr(delivery_tasks, "datetime", MagicMock(now=lambda _: bay_gio))

    assert worker_gui() == da_giao


async def test_worker_gui_duoc_thi_lich_thu_lai_cu_khong_con(db, officer_user, hang_doi, worker_gui, monkeypatch):
    """Hàng đợi nhận tin mà báo lỗi nên tin mang sẵn lịch cho lượt quét. Worker gửi xong mà lịch ấy còn thì Zalo báo
    hỏng về sau là tin bị gửi lần nữa, chỉ riêng tin này."""
    tin = _tin_cho_thu_lai(officer_user, channel="zalo_bot", status="queued")
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    assert worker_gui() == {"zalo_bot": 1}

    await _zalo_bao(tin.id, -123)
    await _quet_thu_lai(monkeypatch)

    assert await _cac_tin(db, "zalo_bot") == [(tin.id, "failed")]
    assert hang_doi == []


async def _zalo_bao(ma: int, *cac_ma_loi: int) -> None:
    """Zalo lần lượt báo về các lần gọi của một tin. Mỗi lời báo mở phiên riêng như máy chủ thật: phiên đã nạp sẵn tin thì
    webhook xét theo bản cũ trong bộ nhớ."""
    for ma_loi in cac_ma_loi:
        async with mo_phien(1) as (phien, _):
            await zalo_webhooks._handle_delivery_status(phien, {"tracking_id": f"delivery_{ma}", "error": ma_loi})


async def _bam_gui_lai_roi_luu(phien, ma: int) -> bool:
    """Trả lời của "Gửi lại", đã lưu. Được thì máy chủ web xếp tin vào hàng đợi."""
    duoc = (await replay_delivery(phien, ma))[0]
    await phien.commit()
    return duoc


async def _hang_doi_tu_choi_roi_luu(phien, ma: int) -> bool:
    await NotificationDeliveryRepository(phien).schedule_unqueued([ma])
    await phien.commit()
    return False


AI_DAT_LICH = {  # → (trạng thái của tin trước đó, việc ấy)
    "nguoi_bam_gui_lai": ("failed", _bam_gui_lai_roi_luu),
    "hang_doi_tu_choi": ("queued", _hang_doi_tu_choi_roi_luu),
}


@pytest.mark.parametrize("tra_theo", ["msg_id", "tracking_id"])
@pytest.mark.parametrize("chen_giua", [False, True], ids=["truoc_khi_zalo_bao", "luc_may_chu_doc_roi_ma_chua_ghi"])
@pytest.mark.parametrize("trang_thai, dat_lich", AI_DAT_LICH.values(), ids=list(AI_DAT_LICH))
async def test_zalo_bao_da_toi_thi_lich_vua_dat_cho_luot_quet_khong_con(
    db, hang_doi, worker_gui, monkeypatch, trang_thai, dat_lich, chen_giua, tra_theo
):
    """Tin vừa mang lịch cho lượt quét thì Zalo báo một lần gửi trước đã tới. Lịch ấy mà còn thì về sau Zalo báo hỏng một
    lần gọi khác là lượt quét tự gửi thêm, chẳng ai bấm nữa. Đặt lịch chen đúng vào lúc máy chủ đã đọc tin mà chưa ghi thì
    cũng không được sót: ghi theo bản đã đọc là không thấy lịch để xoá."""
    tin = _tin_hong(
        event=SystemEvents.LEAD_ASSIGNED.value, channel="zalo", recipient_kind="external", destination="84900000001",
        dedupe_key=None, status=trang_thai, provider_message_id="ma-cua-zalo",
    )
    db.add(tin)
    await db.commit()
    tra = {"msg_id": "ma-cua-zalo"} if tra_theo == "msg_id" else {"tracking_id": f"delivery_{tin.id}"}

    async with mo_phien(3) as (bao_toi, ben_kia, bao_hong, chay):
        async def _dat_lich():
            if await dat_lich(ben_kia, tin.id):
                hang_doi.append(tin.id)

        luu, dang_dat = bao_toi.commit, []

        async def _chen_roi_luu():
            dang_dat.append(chay(_dat_lich()))
            while not dang_dat[0].done() and not await dang_cho(bao_toi, models.NotificationDelivery):
                await asyncio.sleep(0.05)
            await luu()

        if chen_giua:
            monkeypatch.setattr(bao_toi, "commit", _chen_roi_luu)
        else:
            await _dat_lich()
        await zalo_webhooks._handle_delivery_status(bao_toi, {**tra, "error": 0})
        await asyncio.gather(*dang_dat)
        assert worker_gui() == {}

        await zalo_webhooks._handle_delivery_status(bao_hong, {**tra, "error": -123})
    await _quet_thu_lai(monkeypatch)

    assert await _cac_tin(db, "zalo") == [(tin.id, "failed")]
    assert worker_gui() == {}


@pytest.mark.parametrize("trang_thai, dat_lich", AI_DAT_LICH.values(), ids=list(AI_DAT_LICH))
async def test_zalo_bao_hong_roi_moi_bao_da_toi_thi_lich_vua_dat_cung_khong_con(
    db, hang_doi, worker_gui, monkeypatch, trang_thai, dat_lich
):
    """Như ca trên mà Zalo báo hỏng một lần trước nữa đã. Tin vẫn đang chờ gửi, vẫn mang lịch: lời báo sau phải gỡ được."""
    tin = _tin_hong(
        event=SystemEvents.LEAD_ASSIGNED.value, channel="zalo", recipient_kind="external", destination="84900000001",
        dedupe_key=None, status=trang_thai,
    )
    db.add(tin)
    await db.commit()
    await dat_lich(db, tin.id)
    await _zalo_bao(tin.id, -123, 0, -123)

    await _quet_thu_lai(monkeypatch)

    assert await _cac_tin(db, "zalo") == [(tin.id, "failed")]
    assert worker_gui() == {}


@pytest.mark.parametrize("bi_tu_choi", ["truoc", "giua", "sau"])
async def test_hang_doi_tu_choi_tin_vua_bam_gui_lai_quanh_luc_zalo_bao_hong_lan_truoc_thi_tin_van_duoc_gui(
    db, hang_doi, worker_gui, monkeypatch, bi_tu_choi
):
    """Lượt quét vừa gỡ lịch của tin, chưa kịp xếp. Lúc Zalo đang báo dở thì dòng của nó bị giữ nên bước để lại lịch bỏ qua
    nó; Zalo báo xong mà tin thành "hỏng" thì bước ấy cũng bỏ qua. Không ai để lịch thì người bấm được trả lời "sẽ gửi" mà
    khách phải đợi tới lượt dọn tin kẹt, hoặc chẳng bao giờ có."""
    tin = _tin_hong(channel="zalo", recipient_kind="external", destination="84900000001", status="queued")
    db.add(tin)
    await db.commit()

    async with mo_phien(2) as (bao_hong, luot_quet, _):
        luu = bao_hong.commit

        async def _bi_tu_choi_roi_luu():
            await _hang_doi_tu_choi_roi_luu(luot_quet, tin.id)
            await luu()

        if bi_tu_choi == "giua":
            monkeypatch.setattr(bao_hong, "commit", _bi_tu_choi_roi_luu)
        elif bi_tu_choi == "truoc":
            await _hang_doi_tu_choi_roi_luu(luot_quet, tin.id)
        await zalo_webhooks._handle_delivery_status(bao_hong, {"tracking_id": f"delivery_{tin.id}", "error": -123})
        if bi_tu_choi == "sau":
            await _hang_doi_tu_choi_roi_luu(luot_quet, tin.id)
    assert await _cac_tin(db, "zalo") == [(tin.id, "queued")]

    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"zalo": 1}


@pytest.mark.parametrize("trang_thai, dang_cho_thu_lai", [
    ("failed", True), ("failed", False), ("dead_lettered", False), ("sent", False), ("delivered", False),
], ids=["cho_thu_lai", "da_vao_hang_doi", "da_thoi_thu", "da_gui", "da_nhan"])
async def test_zalo_bao_hong_thi_tin_khong_dang_cho_gui_giu_nguyen_lich(db, trang_thai, dang_cho_thu_lai):
    """Chỉ tin vừa bấm "Gửi lại" mới cần để lịch cho lượt quét. Tin khác mà cũng có thì nó tự được gửi thêm, hoặc được thử lại
    khi chưa nghỉ đủ."""
    lich = _truoc(-5) if dang_cho_thu_lai else None
    tin = _tin_hong(
        channel="zalo", recipient_kind="external", destination="84900000001", status=trang_thai, attempt_count=1,
        last_attempt_at=_truoc(3), next_retry_at=lich,
    )
    db.add(tin)
    await db.commit()

    await _zalo_bao(tin.id, -123)

    await db.refresh(tin)
    assert (tin.status, tin.next_retry_at) == ("failed", lich)


@pytest.mark.parametrize("su_kien", [
    SystemEvents.LEAD_ASSIGNED.value, SystemEvents.CONSULTATION_REMINDER.value,
], ids=["khong_co_tin_thay", "co_the_co_tin_thay"])
async def test_tin_dang_cho_thu_lai_ma_zalo_bao_da_toi_roi_bao_hong_thi_van_duoc_thu_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch, su_kien
):
    """Khác hai ca trên: lịch này của chính lần thử hỏng, không ai bấm gì. Bỏ nó lúc Zalo báo "đã tới" thì tới lúc Zalo
    báo hỏng, người nhận chưa có tin mà cũng không còn ai gửi. Nhắc hẹn thì worker còn hỏi đã có tin thay chưa: chưa có
    thì vẫn gửi."""
    tin = _tin_cho_thu_lai(officer_user, channel="zalo_bot", event=su_kien, last_attempt_at=_truoc(3))
    db.add(tin)
    await db.commit()
    await _zalo_bao(tin.id, 0, -123)

    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"zalo_bot": 1}


def _zalo_bao_luc_worker_hoi_kenh(monkeypatch, ma: int, loi: int = 0) -> None:
    """Worker đã đọc tin, đang hỏi cầu dao thì Zalo báo về một lần gọi trước; ``loi`` 0 là đã tới. Chỉ ở lần hỏi đầu tiên."""
    chua_bao = [True]

    async def _bao():
        async with delivery_tasks.task_db_session() as phien:
            await zalo_webhooks._handle_delivery_status(phien, {"tracking_id": f"delivery_{ma}", "error": loi})

    def _hoi_kenh(_kenh) -> bool:
        if chua_bao:
            chua_bao.pop()
            chay_tien_trinh_khac(asyncio.run, _bao())
        return True

    monkeypatch.setattr(notification_circuit_breaker, "check_channel_health", AsyncMock(side_effect=_hoi_kenh))


@pytest.mark.parametrize("bo_viec_thu_lai", ["", "luc_doc", "luc_giu_dong"], ids=["khong_co", "luc_doc", "luc_giu_dong"])
async def test_vua_bam_gui_lai_ma_zalo_bao_lan_truoc_da_toi_roi_bao_hong_thi_worker_van_gui(
    db, hang_doi, worker_gui, monkeypatch, bo_viec_thu_lai
):
    """Worker chưa kịp nhận việc thì hai lời báo về hai lần gọi trước tới liền nhau. Tin lại ghi là hỏng mà từ lúc bấm chưa
    ai thử lần nào, lịch cũng đã bỏ: worker mà thôi nữa thì người bấm được trả lời "sẽ gửi" còn chẳng ai gửi. Có việc THỬ LẠI
    còn sót từ trước lúc bấm vừa bị bỏ giữa hai lời báo thì cũng vậy: việc ấy không phải lần thử của người bấm."""
    tin = _tin_hong(
        channel="zalo", recipient_kind="external", destination="84900000001", status="failed",
        last_attempt_at=_truoc(3), sent_at=_truoc(2),
    )
    db.add(tin)
    await db.commit()
    assert await _bam_gui_lai_roi_luu(db, tin.id)
    await enqueue_deliveries([(tin.id, 0)])
    viec_cua_nguoi_bam = hang_doi.pop()
    if bo_viec_thu_lai == "luc_giu_dong":
        _zalo_bao_luc_worker_hoi_kenh(monkeypatch, tin.id)
    else:
        await _zalo_bao(tin.id, 0)
    if bo_viec_thu_lai:
        hang_doi.append(_viec([tin.id]))
        assert worker_gui() == {}
    await _zalo_bao(tin.id, -123)
    hang_doi.append(viec_cua_nguoi_bam)

    assert worker_gui() == {"zalo": 1}


@pytest.mark.parametrize("viec_sau_cua", [
    "luot_quet", "nguoi_bam", "nguoi_bam_luc_viec_thu_lai_con_sot", "luot_don_tin_ket",
])
async def test_tin_nam_hai_lan_trong_hang_doi_ma_zalo_bao_hong_lan_goi_cu_thi_khach_chi_nhan_mot_tin(
    db, hang_doi, worker_gui, monkeypatch, viec_sau_cua
):
    """Lần gọi trước hết giờ chờ mà thật ra Zalo đã nhận, có người bấm "Gửi lại". Việc đầu gửi được thì Zalo mới báo hỏng
    lần gọi trước ấy: tin ghi là hỏng, nhưng khách có tin rồi. Việc thứ hai mà gửi nữa thì họ nhận hai tin, chẳng ai bấm
    thêm lần nào."""
    tin = _tin_hong(
        event=SystemEvents.LEAD_ASSIGNED.value, channel="zalo", recipient_kind="external", destination="84900000001",
        dedupe_key=None, status="failed", attempt_count=1, last_attempt_at=_truoc(3), next_retry_at=_truoc(1),
        created_at=_truoc(31),
    )
    db.add(tin)
    await db.commit()
    if viec_sau_cua == "nguoi_bam_luc_viec_thu_lai_con_sot":
        await _quet_thu_lai(monkeypatch)
    assert await _bam_gui_lai_roi_luu(db, tin.id)
    await enqueue_deliveries([(tin.id, 0)])
    if viec_sau_cua == "luot_don_tin_ket":
        await _don_tin_ket(monkeypatch)
    elif viec_sau_cua != "nguoi_bam_luc_viec_thu_lai_con_sot":
        await _quet_thu_lai(monkeypatch)
    if viec_sau_cua == "nguoi_bam":
        hang_doi.reverse()
    viec_dau, viec_sau = hang_doi

    hang_doi[:] = [viec_dau]
    assert worker_gui() == {"zalo": 1}
    await _zalo_bao(tin.id, -123)
    hang_doi[:] = [viec_sau]

    assert worker_gui() == {"zalo": 1}
    assert await _cac_tin(db, "zalo") == [(tin.id, "failed")]
    assert await _con_lich_thu_lai(db) == []


@pytest.mark.parametrize("bao_toi_luc", ["viec_dau_chua_toi_luot", "viec_dau_dang_hoi_kenh"])
async def test_viec_dau_bi_bo_vi_zalo_vua_bao_da_toi_thi_viec_xep_them_cung_khong_gui(
    db, hang_doi, worker_gui, monkeypatch, bao_toi_luc
):
    """Hai lần gọi trước đều hết giờ chờ, có người bấm "Gửi lại", lượt quét xếp thêm một việc. Zalo báo một lần đã tới nên
    việc đầu thôi, rồi báo hỏng lần kia. Việc còn lại mà thấy "hỏng, chưa ai thử" rồi gửi thì khách có hai tin."""
    tin = _tin_hong(
        event=SystemEvents.LEAD_ASSIGNED.value, channel="zalo", recipient_kind="external", destination="84900000001",
        dedupe_key=None, status="failed", attempt_count=2, last_attempt_at=_truoc(3),
    )
    db.add(tin)
    await db.commit()
    assert await _bam_gui_lai_roi_luu(db, tin.id)
    await enqueue_deliveries([(tin.id, 0)])
    await _quet_thu_lai(monkeypatch)
    viec_dau, viec_xep_them = hang_doi
    if bao_toi_luc == "viec_dau_chua_toi_luot":
        await _zalo_bao(tin.id, 0)
        # Nó phải thôi NGAY. Còn đi hỏi kênh thì lời báo hỏng chen vào đúng lúc ấy, nó thấy "hỏng, chưa ai thử" nên gửi.
        _zalo_bao_luc_worker_hoi_kenh(monkeypatch, tin.id, -123)
    else:
        _zalo_bao_luc_worker_hoi_kenh(monkeypatch, tin.id)
    hang_doi[:] = [viec_dau]
    assert worker_gui() == {}
    assert await _cac_tin(db, "zalo") == [(tin.id, "sent")]
    await _zalo_bao(tin.id, -123)
    hang_doi[:] = [viec_xep_them]

    assert worker_gui() == {}
    await db.refresh(tin)
    assert (tin.status, tin.attempt_count) == ("failed", 1)


async def test_viec_thua_cua_tin_da_gui_thi_worker_thoi_ngay_khong_doi_ai(db, hang_doi, worker_gui):
    """Phần lớn việc thừa gặp tin đã gửi xong. Dòng của tin đang ở tay người khác thì worker cũng không việc gì phải đợi."""
    tin = _tin_hong(
        channel="zalo", recipient_kind="external", destination="84900000001", status="sent", attempt_count=1,
        last_attempt_at=_truoc(3), sent_at=_truoc(3),
    )
    db.add(tin)
    await db.commit()
    hang_doi.append(_viec([tin.id], THU_LAN_DAU))

    async with mo_phien(1) as (ben_khac, _):
        await ben_khac.get(models.NotificationDelivery, tin.id, with_for_update=True)
        assert chay_tien_trinh_khac(worker_gui) == {}


@pytest.fixture
def may_chu_web_bat_sentry():
    """Sentry thật, bật bằng đúng hàm của phần mềm, chỉ không gửi đi đâu; đang ở trong một yêu cầu của trang web."""
    class _KhongGui(Transport):
        def capture_envelope(self, envelope):
            pass

    assert init_sentry("https://khoa@sentry.invalid/1", "test", 1.0, transport=_KhongGui)
    try:
        with sentry_sdk.start_transaction(op="http.server"):
            yield
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)


@pytest.mark.parametrize("co_sentry", [False, True], ids=["khong_sentry", "may_chu_web_bat_sentry"])
async def test_worker_nhan_viec_tu_hang_doi_that_thi_van_doc_duoc_dau_thu_lan_dau(
    db, officer_user, hang_doi, worker_gui, monkeypatch, request, co_sentry
):
    """Sentry chèn header của nó vào mọi việc mà máy chủ web xếp. Dấu mà mất theo thì tin vừa ghi là hỏng lại được gửi nữa."""
    if co_sentry:
        request.getfixturevalue("may_chu_web_bat_sentry")
    tin = _tin_cho_thu_lai(officer_user, next_retry_at=None)
    db.add(tin)
    await db.commit()
    tac_vu = delivery_tasks.execute_notification_delivery

    with Connection("memory://") as hang_that:
        monkeypatch.setattr(tac_vu, "apply_async", partial(
            tac_vu.__class__.apply_async, tac_vu, connection=hang_that, ignore_result=True,
        ))
        assert await enqueue_deliveries([(tin.id, 0)]) == 1
        viec = hang_that.default_channel.basic_get(tac_vu.app.amqp.router.route({}, tac_vu.name)["queue"].name)
    assert ("sentry-trace" in viec.headers) is co_sentry
    hang_doi.append(_viec(viec.payload[0], viec.headers))

    assert worker_gui() == {}


async def test_tin_dang_cho_gui_thi_luon_duoc_gui_du_da_tung_duoc_thu(db, officer_user, hang_doi, worker_gui, monkeypatch):
    """Người trực đổi thẳng tin hỏng thành chờ gửi trong cơ sở dữ liệu thì số lần đã thử còn nguyên. Coi việc của nó là thừa
    thì lượt dọn cứ xếp, worker cứ bỏ."""
    db.add(_tin_cho_thu_lai(officer_user, status="queued", attempt_count=2, next_retry_at=None, created_at=_truoc(31)))
    await db.commit()

    await _don_tin_ket(monkeypatch)

    assert worker_gui() == {"email": 1}


@pytest.mark.parametrize("tra_theo, ma_loi, trang_thai", [
    ("msg_id", 0, "sent"), ("msg_id", -123, "sent"), ("tracking_id", 0, "delivered"), ("tracking_id", -123, "failed"),
])
async def test_zalo_bao_ve_lan_truoc_dung_luc_worker_dang_gui_lai_thi_doi_worker_luu_roi_moi_xet(
    db, worker_gui, monkeypatch, tra_theo, ma_loi, trang_thai
):
    """Xét theo bản đọc trước lúc worker lưu thì lời báo về mã tin CŨ ghi đè lên kết quả của lần vừa gửi, hay để lại lịch
    trên tin đã gửi xong. Lời báo mang mã của mình thì không nói là lần nào: ghi như khi nó tới sau lúc worker lưu xong."""
    tin = _tin_hong(
        channel="zalo", recipient_kind="external", destination="84900000001", dedupe_key=None, status="queued",
        provider_message_id="ma-lan-truoc",
    )
    db.add(tin)
    await db.commit()
    tra = {"msg_id": "ma-lan-truoc"} if tra_theo == "msg_id" else {"tracking_id": f"delivery_{tin.id}"}
    than = []
    monkeypatch.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
    delivery_tasks.execute_notification_delivery.run(tin.id)

    async with mo_phien(1) as (bao_ve, chay):
        dang_bao = []

        async def _nhan(_tin, phien):
            dang_bao.append(chay(zalo_webhooks._handle_delivery_status(bao_ve, {**tra, "error": ma_loi})))
            await cho_bi_chan(phien, dang_bao[0], models.NotificationDelivery)
            return ChannelResult(success=True, sent_count=0, failed_ids=[], provider_message_id="ma-lan-nay")

        monkeypatch.setattr(notification_channels, "get_channel", lambda _: MagicMock(execute_delivery=_nhan))
        assert (await than.pop()())["status"] == "sent"
        await dang_bao[0]

    assert await _cac_tin(db, "zalo") == [(tin.id, trang_thai)]
    assert await _con_lich_thu_lai(db) == []


async def test_hang_doi_mat_giua_chung_thi_chi_tin_chua_vao_moi_cho_luot_quet(db, officer_user, monkeypatch):
    """Tin thứ hai báo lỗi mà thật ra đã vào, worker gửi xong rồi: đặt giờ thử lại cho nó là gửi nó lần nữa. Tin thứ ba
    đang chờ thử lại thì lịch là giờ nghỉ của nó: kéo về bây giờ là gửi sớm."""
    da_vao, da_gui_xong, hong_tam, dung_sau = cac_tin = [
        _tin_hong(recipient_kind="internal", user_id=officer_user.id, dedupe_key=None, status=trang_thai)
        for trang_thai in ("queued", "sent", "failed", "queued")
    ]
    hong_tam.next_retry_at = gio_thu_lai = _truoc(-1)
    db.add_all(cac_tin)
    await db.commit()
    xep = MagicMock(side_effect=[None, ConnectionError("Redis hỏng"), None])
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", xep)

    assert await enqueue_deliveries([(tin.id, 60 * so) for so, tin in enumerate(cac_tin)]) == 1

    assert [goi.kwargs for goi in xep.call_args_list] == [
        {"args": [da_vao.id], "countdown": 0, "headers": THU_LAN_DAU},
        {"args": [da_gui_xong.id], "countdown": 60, "headers": THU_LAN_DAU},
    ]
    assert await _con_lich_thu_lai(db) == [hong_tam.id, dung_sau.id]
    await db.refresh(hong_tam)
    assert hong_tam.next_retry_at == gio_thu_lai


async def test_mot_tin_dang_duoc_gui_thi_tin_khac_van_duoc_hen_lai(db, officer_user, monkeypatch):
    """Lệnh xếp hàng báo lỗi mà tin thứ nhất thật ra đã vào: worker đang giữ dòng ấy, chờ nhà cung cấp trả lời.
    Đứng chờ nó tới hết giờ thì tin bên cạnh cũng không được hẹn."""
    dang_gui, con_lai = cac_tin = [
        _tin_hong(recipient_kind="internal", user_id=officer_user.id, dedupe_key=None, status="queued")
        for _ in range(2)
    ]
    db.add_all(cac_tin)
    await db.commit()
    monkeypatch.setattr(
        delivery_tasks.execute_notification_delivery, "apply_async",
        MagicMock(side_effect=ConnectionError("Redis hỏng")),
    )

    async with mo_phien(1) as (worker, _):
        await worker.get(models.NotificationDelivery, dang_gui.id, with_for_update=True)
        xep = enqueue_deliveries([(tin.id, 0) for tin in cac_tin])
        assert await asyncio.wait_for(xep, timeout=5) == 0

    assert await _con_lich_thu_lai(db) == [con_lai.id]


@pytest.mark.parametrize("con_phut, da_giao, xep_lai", [
    (10, {}, [600]), (0, {"email": 1}, []), (-1, {"email": 1}, []),
], ids=["chua_toi_gio", "vua_dung_gio", "da_toi_gio"])
async def test_tin_co_do_tre_thi_worker_giu_toi_dung_gio(
    db, officer_user, hang_doi, worker_gui, monkeypatch, con_phut, da_giao, xep_lai
):
    """Lượt quét thử lại xếp tin mà không kèm thời gian chờ: chỉ còn worker giữ tin tới giờ của bước ấy."""
    bay_gio = datetime.now(timezone.utc)
    tin = _tin_hong(
        recipient_kind="internal", user_id=officer_user.id, status="queued",
        scheduled_for=bay_gio + con_phut * MINUTE,
    )
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    xep = MagicMock()
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", xep)
    monkeypatch.setattr(delivery_tasks, "datetime", MagicMock(now=lambda _: bay_gio))

    assert worker_gui() == da_giao
    assert [goi.kwargs for goi in xep.call_args_list] == [
        {"args": [tin.id], "countdown": cho, "headers": THU_LAN_DAU} for cho in xep_lai
    ]


async def test_hang_doi_khong_nhan_viec_dat_lai_gio_thi_tin_van_co_nguoi_gui(
    db, officer_user, hang_doi, worker_gui, monkeypatch
):
    """Lượt quét xếp tin của một bước có độ trễ. Worker nhận ngay, thấy chưa tới giờ, xếp lại thì hàng đợi hỏng: Celery
    coi việc lỗi là việc đã xong nên tin không còn trong hàng đợi. Không để lại lịch thì tới lượt dọn tin kẹt quá 30
    phút mới có người gửi."""
    tin = _tin_hong(
        recipient_kind="internal", user_id=officer_user.id, status="queued",
        next_retry_at=_truoc(1), scheduled_for=_truoc(-10),
    )
    db.add(tin)
    await db.commit()
    loi_cua_worker = []

    def _xep(args, countdown=0, **them):
        if countdown:
            raise ConnectionError("Redis hỏng")
        hang_doi.append(_viec(args, **them))
        if not loi_cua_worker:
            with pytest.raises(ConnectionError) as loi:
                chay_tien_trinh_khac(worker_gui)
            loi_cua_worker.append(loi)

    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _xep)

    await _quet_thu_lai(monkeypatch)
    assert loi_cua_worker and hang_doi == []

    await _quet_thu_lai(monkeypatch)
    assert hang_doi == [tin.id]


async def test_khach_rut_dong_y_luc_tin_con_cho_gui_thi_worker_thoi(
    db, tao_lead, bo_gui_that, worker_gui, monkeypatch
):
    """Tin không gửi nữa thì cũng đừng hỏi cổng của kênh: cầu dao ngắt đã đủ lâu mà bị hỏi là mở ra cho tin đi thử."""
    now = datetime.now(timezone.utc)
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=now + 10 * MINUTE)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    await bo_gui_that()
    await db.execute(update(models.NotificationConsent).values(consent_status="revoked"))
    await db.commit()
    hoi = AsyncMock(return_value=True)
    for lenh_hoi, _ in CONG_CUA_KENH.values():
        monkeypatch.setattr(*lenh_hoi, hoi)

    assert worker_gui() == {}
    assert [trang_thai for _, trang_thai in await _cac_tin(db, "zalo")] == ["dead_lettered"]
    hoi.assert_not_awaited()


async def test_buoc_co_do_tre_thi_worker_nhan_tin_dung_do_tre_ay(db, tao_lead, bo_gui_that, duong_gui, monkeypatch):
    """Mỗi bước của luật có độ trễ riêng: tin của bước nào mang đúng độ trễ của bước ấy."""
    await db.execute(
        update(models.NotificationAction)
        .where(models.NotificationAction.channel == duong_gui).values(delay_minutes=2)
    )
    now = datetime.now(timezone.utc)
    await tao_lead([Luot("A", now - DAY, hen=now + 10 * MINUTE)])
    await db.commit()
    xep = MagicMock()
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", xep)

    await bo_gui_that()

    do_tre = {goi.kwargs["args"][0]: goi.kwargs["countdown"] for goi in xep.call_args_list}
    assert do_tre == {ma: 120 if kenh == duong_gui else 0 for ma, kenh in (await _tin_ngoai_chuong(db)).items()}
    assert 120 in do_tre.values()


async def test_hang_doi_mat_ma_csdl_cung_hong_thi_khong_nem_loi(monkeypatch):
    """Việc lưu đã xong. Ném lỗi ở đây là tin nhắc của các lead đứng sau trong cùng lượt không ai xếp hàng."""
    hong = MagicMock(side_effect=ConnectionError("hỏng"))
    monkeypatch.setattr(delivery_tasks.execute_notification_delivery, "apply_async", hong)
    monkeypatch.setattr("app.database.AsyncSessionLocal", hong)

    assert await enqueue_deliveries([(1, 0)]) == 0
    assert hong.call_count == 2


async def test_luat_doi_kenh_o_cung_buoc_thi_kenh_moi_van_gui(
    db, tao_lead, officer_user, bo_gui_that, duong_gui
):
    """Quản trị sửa luật: bước ấy đổi sang tin SMS. Khoá chống trùng chỉ mang số bước, nên không xét kênh thì
    tin của kênh cũ chặn luôn kênh mới, cùng một người nhận."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.commit()
    await bo_gui_that()

    await db.execute(
        update(models.NotificationAction)
        .where(models.NotificationAction.channel == duong_gui).values(channel="sms")
    )
    await _giu_hen(db, lead, officer_user, hen)
    await db.commit()
    await bo_gui_that()

    assert (await _tin_nhac(db, duong_gui), await _tin_nhac(db, "sms")) == (1, 1)


# =============================================================================
# GỬI LẠI BẰNG TAY
# =============================================================================

async def _cac_tin(db, kenh: str) -> list:
    """``[(mã tin, trạng thái)]`` của các tin nhắc ở ``kenh``, theo thứ tự tạo."""
    dong = await db.execute(
        select(models.NotificationDelivery.id, models.NotificationDelivery.status)
        .where(models.NotificationDelivery.channel == kenh).order_by(models.NotificationDelivery.id)
    )
    return [tuple(tin) for tin in dong]


async def test_da_co_tin_thay_thi_gui_lai_tin_hong_bi_tu_choi(
    client, db, tao_lead, admin_user, officer_user, bo_gui_that, duong_gui, worker_gui
):
    """Mẫu tin sai nên tin cho 14:30 hỏng hẳn. Sửa mẫu xong, cán bộ dời rồi trả hẹn về 14:30 nên tác vụ gửi tin
    thay; sau đó người vận hành bấm gửi lại tin hỏng. Worker xét từng tin một, không biết hai tin là một."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_khac = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    await bo_gui_that()
    assert worker_gui(hong="Zalo error -216") == {}

    await _doi_roi_tra_ve(db, lead, ma["A"], officer_user, gio_dau, gio_khac)
    await bo_gui_that()
    da_giao = worker_gui()
    assert da_giao[duong_gui] == 1

    (tin_hong, _), _ = hai_tin = await _cac_tin(db, duong_gui)
    assert [trang_thai for _, trang_thai in hai_tin] == ["dead_lettered", "sent"]
    dau = await get_auth_headers(
        client, {"username": admin_user.username, "password": "AdminPass123!"}, AuthURLs.LOGIN
    )
    tra_loi = await client.post(f"/api/notification-deliveries/{tin_hong}/replay", headers=dau)

    assert tra_loi.status_code == 400, tra_loi.text
    assert tra_loi.json()["detail"] == (
        "Người nhận đã có tin khác thay cho tin này. Gửi lại nữa thì họ nhận hai tin."
    )
    assert await _cac_tin(db, duong_gui) == hai_tin
    assert worker_gui() == da_giao


@pytest.mark.parametrize("loi, tra_loi_cho_nguoi_bam", [
    (None, "Delivery replayed and enqueued"),
    (ConnectionError("Redis hỏng"), "Delivery replayed but enqueue deferred to sweep"),
], ids=["hang_doi_song", "hang_doi_mat"])
async def test_gui_lai_thi_xep_hang_ngay_khong_xep_duoc_thi_luot_quet_gui(
    client, db, admin_user, officer_user, hang_doi, worker_gui, monkeypatch, loi, tra_loi_cho_nguoi_bam
):
    """Hàng đợi nhận rồi mà lượt quét chạy trước khi worker tới thì tin nằm hai lần trong hàng đợi: người nhận vẫn chỉ
    có một tin."""
    tin = _tin_hong(recipient_kind="internal", user_id=officer_user.id)
    db.add(tin)
    await db.commit()
    dau = await get_auth_headers(
        client, {"username": admin_user.username, "password": "AdminPass123!"}, AuthURLs.LOGIN
    )
    xep = MagicMock(side_effect=loi or (lambda **viec: hang_doi.append(_viec(**viec))))
    with monkeypatch.context() as luc_bam:
        luc_bam.setattr(delivery_tasks.execute_notification_delivery, "apply_async", xep)
        tra_loi = await client.post(f"/api/notification-deliveries/{tin.id}/replay", headers=dau)
    assert (tra_loi.status_code, tra_loi.json().get("message")) == (200, tra_loi_cho_nguoi_bam), tra_loi.text
    xep.assert_called_once_with(args=[tin.id], countdown=0, headers=THU_LAN_DAU)

    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"email": 1}


@pytest.mark.parametrize("trang_thai", ["failed", "dead_lettered", "skipped"])
async def test_gui_lai_vua_luu_ma_khong_ai_xep_hang_thi_luot_quet_gui(
    db, officer_user, worker_gui, monkeypatch, trang_thai
):
    """Máy chủ web tắt ngay sau khi lưu; hoặc hàng đợi hỏng đúng lúc dòng của tin đang bị giữ (người thứ hai cùng bấm,
    lượt quét, ai đó xoá chuông) nên bước để lại lịch bỏ qua nó. Lịch phải có từ lúc lưu, không thì tin nằm chờ tới lượt
    dọn tin kẹt quá 30 phút."""
    tin = _tin_hong(recipient_kind="internal", user_id=officer_user.id, status=trang_thai)
    db.add(tin)
    await db.commit()
    assert (await replay_delivery(db, tin.id))[0] is True
    await db.commit()

    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"email": 1}


async def test_hai_tin_deu_hong_thi_chi_mot_tin_duoc_gui_lai(
    db, tao_lead, officer_user, bo_gui_that, duong_gui
):
    now = datetime.now(timezone.utc)
    gio_dau, gio_khac = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    for _ in range(2):
        await bo_gui_that()
        await db.execute(update(models.NotificationDelivery).values(status="dead_lettered"))
        await _doi_roi_tra_ve(db, lead, ma["A"], officer_user, gio_dau, gio_khac)
    (tin_truoc, _), (tin_sau, _) = await _cac_tin(db, duong_gui)

    assert (await replay_delivery(db, tin_sau))[0] is True
    assert (await replay_delivery(db, tin_truoc))[0] is False
    assert await _cac_tin(db, duong_gui) == [(tin_truoc, "dead_lettered"), (tin_sau, "queued")]


def _tin_hong(**them) -> models.NotificationDelivery:
    return models.NotificationDelivery(**{
        "event": SystemEvents.CONSULTATION_REMINDER.value, "channel": "email", "status": "dead_lettered",
        "dedupe_key": "reminder:7:11/03/2026 14:30:step2", **them,
    })


@pytest.mark.parametrize("cot", ["sent_at", "dead_lettered_at"])
async def test_tin_da_duoc_lam_song_lai_thi_khong_con_tinh_la_hong_han(db, cot):
    """Worker làm tin sống lại, lưu, rồi xét lại từ đầu. Tin vẫn còn bị tính là hỏng hẳn thì nó xét đi xét lại mãi, các tin
    khác nằm chờ."""
    tin = _tin_hong(status="failed", last_attempt_at=_truoc(2), **{cot: _truoc(1)})
    db.add(tin)
    await db.flush()
    kho = NotificationDeliveryRepository(db)
    assert await kho.will_never_arrive(tin.id) is True

    assert await kho.revive_unless_replaced(tin) is True
    await db.flush()

    assert await kho.will_never_arrive(tin.id) is False


@pytest.mark.parametrize("khac, van_chan", [
    ({}, True),
    ({"dedupe_key": "reminder:7:11/03/2026 14:45:step2"}, False),
    ({"channel": "zalo"}, False),
    ({"destination": "84911111111"}, False),
    ({"status": "skipped"}, False),
    ({"event": SystemEvents.LEAD_ASSIGNED.value}, False),
], ids=["cung_tin", "gio_hen_khac", "kenh_khac", "noi_nhan_khac", "tin_kia_cung_hong", "su_kien_khac"])
async def test_chi_tin_con_song_cua_dung_nguoi_dung_kenh_dung_gio_moi_chan_gui_lai(db, khac, van_chan):
    khach = {"recipient_kind": "external", "destination": "84900000001"}
    tin_hong = _tin_hong(**khach)
    db.add_all([tin_hong, _tin_hong(**{**khach, "status": "delivered", **khac})])
    await db.flush()

    assert (await replay_delivery(db, tin_hong.id))[0] is not van_chan


@pytest.mark.parametrize("khac", [
    {"event": SystemEvents.LEAD_ASSIGNED.value}, {"event": "su_kien_da_go_khoi_phan_mem"}, {"dedupe_key": None},
], ids=["khong_bat_co", "khong_con_trong_danh_muc", "tin_cu_khong_co_khoa"])
async def test_su_kien_khong_co_tin_thay_thi_gui_lai_khong_bi_chan(db, khac):
    """Ở sự kiện ấy, hai tin cùng khoá không phải là tin này thay tin kia: chặn là người vận hành hết cách gửi.
    Tin nhắc hẹn tạo từ hồi chưa có khoá cũng vậy: hai tin cùng KHÔNG có khoá thì chẳng liên quan gì nhau."""
    khach = {"recipient_kind": "external", "destination": "84900000001", **khac}
    tin_hong = _tin_hong(**khach)
    db.add_all([tin_hong, _tin_hong(**khach, status="delivered")])
    await db.flush()

    assert (await replay_delivery(db, tin_hong.id))[0] is True


async def test_gui_lai_tin_dang_cho_thu_lai_thi_worker_gui_ngay(db, officer_user, hang_doi, worker_gui):
    """Người vận hành không muốn đợi tới giờ thử lại."""
    tin = _tin_hong(
        recipient_kind="internal", user_id=officer_user.id, status="failed",
        next_retry_at=datetime.now(timezone.utc) + HOUR,
    )
    db.add(tin)
    await db.commit()

    assert (await replay_delivery(db, tin.id))[0] is True
    await db.commit()
    await enqueue_deliveries([(tin.id, 0)])

    assert worker_gui() == {"email": 1}


async def test_gui_lai_ma_hong_tam_sau_khi_dong_ho_lui_thi_van_duoc_thu_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch
):
    """Zalo nhận tin rồi báo hỏng, người vận hành bấm gửi lại. Đồng hồ máy vừa lùi quá giờ Zalo nhận lần trước mà lần
    này lại hỏng tạm: lấy giờ cũ ấy ra so thì tin như đã có kết quả cuối cùng, worker không thử lại nữa."""
    tin = _tin_hong(
        channel="zalo_bot", recipient_kind="internal", user_id=officer_user.id, status="failed",
        last_attempt_at=_truoc(3), sent_at=_truoc(2),
    )
    db.add(tin)
    await db.commit()
    assert (await replay_delivery(db, tin.id))[0] is True
    await db.commit()
    await _quet_thu_lai(monkeypatch)
    assert hang_doi == [tin.id]
    with monkeypatch.context() as dong_ho_lui:
        for noi in (delivery_tasks, notification_delivery_service):
            dong_ho_lui.setattr(noi, "datetime", MagicMock(now=lambda mui_gio: datetime.now(mui_gio) - HOUR))
        assert worker_gui(hong="timeout") == {}

    await _quet_thu_lai(monkeypatch)

    assert worker_gui() == {"zalo_bot": 1}


async def test_gui_lai_tin_cua_su_kien_khac_thi_gio_nhan_lan_truoc_con_nguyen(db, officer_user):
    """Chỉ tin nhắc hẹn mới bị hỏi "còn tới không" lúc worker gửi; loại khác giữ y như trước."""
    gio_nhan = _truoc(2)
    tin = _tin_cho_thu_lai(officer_user, sent_at=gio_nhan)
    db.add(tin)
    await db.commit()

    assert (await replay_delivery(db, tin.id))[0] is True
    assert tin.sent_at == gio_nhan


async def test_tin_cua_can_bo_khac_khong_chan_gui_lai(db, officer_user, officer_user_2):
    """Tin cho cán bộ không mang nơi nhận: so nhầm cột là tin của mọi cán bộ thành một. Tin hỏng tạm vẫn đang
    được thử lại, nhưng nó không phải là "tin khác" của chính nó."""
    tin_hong = _tin_hong(recipient_kind="internal", user_id=officer_user.id, status="failed")
    db.add_all([
        tin_hong, _tin_hong(recipient_kind="internal", user_id=officer_user_2.id, status="delivered"),
    ])
    await db.flush()

    assert (await replay_delivery(db, tin_hong.id))[0] is True


@pytest.mark.parametrize("cho_khach", [True, False], ids=["khach", "can_bo"])
@pytest.mark.parametrize("gui_lai_truoc", [True, False], ids=["gui_lai_truoc", "tin_thay_truoc"])
async def test_tao_tin_thay_va_gui_lai_cung_luc_thi_chi_mot_ben_duoc(
    db, officer_user, officer_user_2, cho_khach, gui_lai_truoc
):
    """Tác vụ nhắc đã tạo tin thay mà chưa lưu, người vận hành thì cho gửi lại chính tin hỏng: hai bên cùng thấy "chưa
    có tin nào khác" rồi cùng lưu là người nhận được giao cả hai. Tin cho người khác, tin của sự kiện khác thì không
    liên quan."""
    nguoi_nhan, nguoi_khac = (
        [{"recipient_kind": "external", "destination": so} for so in ("84900000001", "84900000002")] if cho_khach
        else [{"recipient_kind": "internal", "user_id": nguoi.id} for nguoi in (officer_user, officer_user_2)]
    )
    viec_khac = {**nguoi_nhan, "event": SystemEvents.LEAD_ASSIGNED.value}
    tin_hong, viec_khac_da_toi = _tin_hong(**nguoi_nhan), _tin_hong(**viec_khac, status="delivered")
    db.add_all([tin_hong, viec_khac_da_toi])
    await db.commit()

    async with mo_phien(2) as (tac_vu, nguoi_van_hanh, chay):
        tin_moi = [_tin_hong(**nguoi, status="queued") for nguoi in (nguoi_nhan, nguoi_khac, viec_khac)]
        tac_vu.add_all(tin_moi)
        await tac_vu.flush()
        tin_thay, *khong_lien_quan = [tin.id for tin in tin_moi]

        async def _chot_tin_thay() -> bool:
            await NotificationDeliveryRepository(tac_vu).withdraw_needless_replacements(tin_hong.event)
            return bool(await tac_vu.scalar(select(func.count()).where(models.NotificationDelivery.id == tin_thay)))

        async def _gui_lai() -> bool:
            return (await replay_delivery(nguoi_van_hanh, tin_hong.id))[0]

        hai_ben = [(nguoi_van_hanh, _gui_lai), (tac_vu, _chot_tin_thay)]
        (truoc, ben_truoc), (sau, ben_sau) = hai_ben if gui_lai_truoc else reversed(hai_ben)
        assert await ben_truoc() is True
        luot = chay(ben_sau())
        while not await dang_cho(truoc, models.NotificationDelivery):
            assert not luot.done(), "bên sau phải đợi bên trước lưu xong"
            await asyncio.sleep(0.05)
        await truoc.commit()
        assert await luot is False
        await sau.commit()

    con_song = [tin_hong.id] if gui_lai_truoc else [tin_thay]
    da_xong = [viec_khac_da_toi.id] if gui_lai_truoc else [tin_hong.id, viec_khac_da_toi.id]
    assert dict(await _cac_tin(db, "email")) == {
        **dict.fromkeys(con_song + khong_lien_quan, "queued"),
        **{ma: "delivered" if ma == viec_khac_da_toi.id else "dead_lettered" for ma in da_xong},
    }


@pytest.mark.parametrize("worker_truoc", [True, False], ids=["worker_truoc", "tin_thay_truoc"])
async def test_worker_nhan_viec_cua_tin_hong_han_luc_tac_vu_nhac_vua_tao_tin_thay_thi_chi_mot_tin(
    db, officer_user, worker_gui, monkeypatch, worker_truoc
):
    """Như ca trên mà bên gửi lại là worker, nhận nốt việc còn trong hàng đợi. Worker được gửi thì tác vụ nhắc phải thấy
    ngay, không phải đợi nhà cung cấp trả lời: đứng đợi là mọi lời nhắc khác của lượt ấy đứng theo."""
    nguoi_nhan = {"recipient_kind": "internal", "user_id": officer_user.id}
    tin_hong = _tin_hong(**nguoi_nhan, status="failed", last_attempt_at=_truoc(2), sent_at=_truoc(1))
    db.add(tin_hong)
    await db.commit()
    than, da_giao = [], []
    monkeypatch.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
    delivery_tasks.execute_notification_delivery.run(tin_hong.id)

    async with mo_phien(1) as (tac_vu, chay):
        tin_thay = _tin_hong(**nguoi_nhan, status="queued")
        tac_vu.add(tin_thay)
        await tac_vu.flush()
        chot_tin_thay = NotificationDeliveryRepository(tac_vu).withdraw_needless_replacements

        async def _nhan(tin, _phien):
            da_giao.append(tin.id)
            await asyncio.wait_for(chot_tin_thay(tin_hong.event), timeout=5)
            await tac_vu.commit()
            return ChannelResult(success=True, sent_count=0, failed_ids=[])

        monkeypatch.setattr(notification_channels, "get_channel", lambda _: MagicMock(execute_delivery=_nhan))
        if worker_truoc:
            await than.pop()()
            con_lai = [(tin_hong.id, "sent")]
        else:
            await chot_tin_thay(tin_hong.event)
            luot = chay(than.pop()())
            while not await dang_cho(tac_vu, models.NotificationDelivery):
                assert not luot.done(), "worker phải đợi tác vụ nhắc lưu xong"
                await asyncio.sleep(0.05)
            await tac_vu.commit()
            await luot
            con_lai = [(tin_hong.id, "failed"), (tin_thay.id, "queued")]

    assert await _cac_tin(db, "email") == con_lai
    assert da_giao == ([tin_hong.id] if worker_truoc else [])


async def test_chong_trung_hong_ma_tao_hai_tin_giong_nhau_thi_chot_lai_con_dung_mot(db):
    """Câu hỏi "đã có tin chưa" hỏng thì bộ gửi vẫn tạo tin. Bỏ cả hai vì "đã có tin kia" là khách không được nhắc."""
    async with delivery_tasks.task_db_session() as tac_vu:
        tac_vu.add_all([
            _tin_hong(recipient_kind="external", destination="84900000001", status="queued") for _ in range(2)
        ])
        await tac_vu.flush()
        await NotificationDeliveryRepository(tac_vu).withdraw_needless_replacements(
            SystemEvents.CONSULTATION_REMINDER.value
        )
        await tac_vu.commit()

    assert await _tin_nhac(db, "email") == 1


SAP_LUU = (lead_service, "update_lead_next_activity")
TAC_VU_NHAC_DANG = {  # đường gửi → tác vụ đang làm gì, sau khi đã xét xong người nhận ở đường ấy
    "zalo_cho_khach-dat_han_nghi_o_redis": ("zalo_cho_khach", (notification_dispatcher, "safe_redis_set")),
    "email_cho_can_bo-tru_suat_o_redis": (
        "email_cho_can_bo", (notification_dispatcher, "redis_fixed_window_incr_or_raise")),
    "zalo_cho_khach-sap_luu": ("zalo_cho_khach", SAP_LUU),
    "email_cho_can_bo-sap_luu": ("email_cho_can_bo", SAP_LUU),
    "khach_la_tai_khoan_noi_bo-sap_luu": ("khach_la_tai_khoan_noi_bo", SAP_LUU),
}


@pytest.mark.parametrize(
    "duong_gui, dang_lam", TAC_VU_NHAC_DANG.values(), ids=list(TAC_VU_NHAC_DANG), indirect=["duong_gui"]
)
async def test_bam_gui_lai_luc_tac_vu_nhac_dang_tao_tin_thay_thi_duoc_ngay_va_chi_mot_tin(
    db, tao_lead, officer_user, bo_gui_that, duong_gui, suat_da_dung, hang_doi, worker_gui, monkeypatch, dang_lam
):
    """Tác vụ nhắc xét xong hẹn này còn hỏi Redis cho các hẹn khác. Redis treo thì người bấm Gửi lại không được đợi
    theo, mà tin thay vừa tạo cũng không được tới cùng với tin họ vừa cho gửi lại. Tin thay bị bỏ thì đừng xếp hàng nữa:
    hàng đợi báo lỗi ở nó là các tin sau phải đợi lượt quét. Suất trong giờ nó đã trừ của cán bộ cũng phải trả lại, kẻo
    thông báo kế tiếp của họ bị bỏ, không một lời báo."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_khac = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    await bo_gui_that()
    assert worker_gui(hong="Zalo error -216") == {}
    [(tin_hong, _)] = await _cac_tin(db, duong_gui)
    await _doi_roi_tra_ve(db, lead, ma["A"], officer_user, gio_dau, gio_khac)
    duoc, that, suat_truoc_do = [], getattr(*dang_lam), suat_da_dung.copy()

    async def _gui_lai():
        async with delivery_tasks.task_db_session() as nguoi_van_hanh:
            duoc.append((await replay_delivery(nguoi_van_hanh, tin_hong))[0])
            await nguoi_van_hanh.commit()

    async def _bam_roi_lam_tiep(*tham_so, **them):
        if not duoc:
            chay_tien_trinh_khac(asyncio.run, _gui_lai())
        return await that(*tham_so, **them)

    monkeypatch.setattr(*dang_lam, _bam_roi_lam_tiep)
    await bo_gui_that()

    assert duoc == [True]
    assert await _cac_tin(db, duong_gui) == [(tin_hong, "queued")]
    assert set(hang_doi) <= set(await _tin_ngoai_chuong(db))
    assert suat_da_dung == suat_truoc_do
    hang_doi.append(tin_hong)
    assert worker_gui() == Counter(set((await _tin_ngoai_chuong(db)).values()))


async def test_chot_tin_thay_thi_giu_khoa_theo_thu_tu():
    """Hai giao dịch cùng chốt nhiều tin mà giữ khoá ngược chiều nhau là đứng đợi lẫn nhau."""
    khoa_dau, khoa_sau = ("reminder:7:11/03/2026 14:30:step2", "reminder:8:11/03/2026 14:30:step2")
    khach = {"recipient_kind": "external", "destination": "84900000001", "status": "queued"}

    async with mo_phien(3) as (dang_giu, tac_vu, hoi, chay):
        await NotificationDeliveryRepository(dang_giu).lock_message(khoa_dau, "email")
        tac_vu.add_all([_tin_hong(**khach, dedupe_key=khoa) for khoa in (khoa_sau, khoa_dau)])
        await tac_vu.flush()
        luot = chay(NotificationDeliveryRepository(tac_vu).withdraw_needless_replacements(
            SystemEvents.CONSULTATION_REMINDER.value
        ))
        while not await dang_cho(dang_giu, models.NotificationDelivery):
            assert not luot.done(), "phải đợi khoá đầu"
            await asyncio.sleep(0.05)
        await asyncio.wait_for(NotificationDeliveryRepository(hoi).lock_message(khoa_sau, "email"), timeout=5)


async def test_can_bo_xoa_chuong_cu_thi_chuong_moi_van_co_dong_giao(db, tao_lead, officer_user, bo_gui_that):
    """Chuông cũ đã xoá nên cán bộ được báo lại, mà dòng giao của chuông ấy thì còn. Chuông không phải thứ gửi lại được:
    đừng coi dòng giao cũ là "đã có tin khác" rồi bỏ dòng của chuông mới."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_khac = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    await db.commit()
    await bo_gui_that()
    await db.execute(delete(models.Notification))
    await _doi_roi_tra_ve(db, lead, ma["A"], officer_user, gio_dau, gio_khac)

    await bo_gui_that()

    assert await _tin_nhac(db, "browser") == 2


async def test_gui_lai_dung_luc_worker_dang_gui_chinh_tin_ay_thi_doi_roi_xet_lai(db, officer_user):
    """Người bấm nhìn thấy "thất bại" từ trước, còn worker đang gửi lại chính tin ấy. Đợi nó xong mà không xét lại thì
    "chờ gửi" ghi đè lên một tin vừa gửi xong: người nhận có tin lần nữa."""
    tin = _tin_hong(recipient_kind="internal", user_id=officer_user.id, status="failed", dedupe_key=None)
    db.add(tin)
    await db.commit()

    async with mo_phien(2) as (worker, nguoi_van_hanh, chay):
        # Cổng quyền của trang đã nạp bản ghi vào cùng phiên và router còn GIỮ nó: không giữ thì Python dọn mất,
        # lần đọc sau luôn mới và ca này không canh được gì.
        dang_thay = await nguoi_van_hanh.get(models.NotificationDelivery, tin.id)
        assert dang_thay.status == "failed"
        await worker.execute(
            update(models.NotificationDelivery).where(models.NotificationDelivery.id == tin.id).values(status="sent")
        )
        bam = chay(replay_delivery(nguoi_van_hanh, tin.id))
        await cho_bi_chan(worker, bam, models.NotificationDelivery)
        await worker.commit()
        assert await bam == (
            False, "Tin này đã được gửi hoặc đang chờ gửi. Tải lại danh sách để xem trạng thái mới."
        )


@pytest.mark.parametrize("trang_thai, cau_tra_loi", [
    ("queued", "Tin này đã được gửi hoặc đang chờ gửi. Tải lại danh sách để xem trạng thái mới."),
    ("failed", "Khách chưa đồng ý nhận tin qua kênh này."),
], ids=["tin_dang_gui_lan_dau", "khach_khong_con_dong_y"])
async def test_khong_gui_lai_duoc_thi_nguoi_bam_duoc_tra_loi_ngay(db, trang_thai, cau_tra_loi):
    """Worker giữ dòng ấy suốt lúc gọi nhà cung cấp, có khi hàng chục giây. Tin chưa hỏng lần nào, hoặc khách không
    còn đồng ý nhận, thì đợi xong cũng chỉ để nghe đúng câu này."""
    tin = _tin_hong(
        recipient_kind="external", destination="84900000001", source_type="lead", source_id=7, status=trang_thai,
    )
    db.add(tin)
    await db.commit()

    async with mo_phien(2) as (worker, nguoi_van_hanh, _):
        await worker.get(models.NotificationDelivery, tin.id, with_for_update=True)
        assert await asyncio.wait_for(replay_delivery(nguoi_van_hanh, tin.id), timeout=5) == (False, cau_tra_loi)


@pytest.mark.parametrize("loi, ket_qua_dau", [
    ("", "sent"), ("hết giờ chờ", "retry_scheduled"),
], ids=["lan_dau_toi", "lan_dau_hong_tam"])
async def test_mot_tin_nam_trong_hang_doi_hai_lan_thi_chi_mot_worker_gui(
    db, officer_user, worker_gui, monkeypatch, loi, ket_qua_dau
):
    """Lượt quét vừa xếp tin vào hàng đợi thì người vận hành bấm gửi lại chính tin ấy, và hai worker nhận hai
    lần xếp cùng lúc. Bên sau tới đúng lúc bên trước đang chờ nhà cung cấp trả lời; trả lời quá hạn chờ thì chưa chắc
    là chưa tới, nên bên sau cũng không được gửi thêm."""
    tin = _tin_hong(recipient_kind="internal", user_id=officer_user.id, status="queued")
    db.add(tin)
    await db.commit()
    da_giao, than = [], []

    async def _nhan(tin_dang_gui, phien):
        da_giao.append(tin_dang_gui.id)
        if len(da_giao) == 1:
            ben_kia = next(luot for luot in hai_luot if luot is not asyncio.current_task())
            await cho_bi_chan(phien, ben_kia, models.NotificationDelivery)
        return ChannelResult(success=not loi, sent_count=0, failed_ids=[], error_message=loi)

    monkeypatch.setattr(notification_channels, "get_channel", lambda _: MagicMock(execute_delivery=_nhan))
    monkeypatch.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
    for _ in range(2):
        delivery_tasks.execute_notification_delivery.run(tin.id)
    hai_luot = [asyncio.create_task(viec()) for viec in than]

    ket_qua = await asyncio.gather(*hai_luot)

    assert da_giao == [tin.id]
    assert sorted(kq["status"] for kq in ket_qua) == [ket_qua_dau, "skipped_idempotent"]


def _da_doi(**gia_tri):
    async def _doi(phien, tin) -> None:
        await phien.execute(
            update(models.NotificationDelivery).where(models.NotificationDelivery.id == tin.id).values(**gia_tri)
        )
    return _doi


async def _bam_gui_lai(phien, tin) -> None:
    assert (await replay_delivery(phien, tin.id))[0] is True


async def _xoa_tin(phien, tin) -> None:
    await phien.execute(delete(models.NotificationDelivery).where(models.NotificationDelivery.id == tin.id))


_nhan_roi_bao_hong = _da_doi(last_attempt_at=func.now(), sent_at=func.now())


async def _nhan_roi_bao_hong_va_co_tin_thay(phien, tin) -> None:
    await _nhan_roi_bao_hong(phien, tin)
    phien.add(_tin_hong(recipient_kind="internal", user_id=tin.user_id, status="queued"))


TIN_DOI_LUC_WORKER_CHUA_GIU_DONG = {  # chuyện xảy ra → worker còn được gửi không
    "worker_khac_gui_xong": (_da_doi(status="sent"), False),
    "worker_khac_gui_hong_tam": (_da_doi(attempt_count=1, next_retry_at=func.now() + 2 * MINUTE), False),
    "nha_cung_cap_nhan_roi_bao_hong": (_nhan_roi_bao_hong, True),
    "nhan_roi_bao_hong_va_co_tin_thay": (_nhan_roi_bao_hong_va_co_tin_thay, False),
    "nguoi_van_hanh_bam_gui_lai": (_bam_gui_lai, True),
    "tin_da_xoa": (_xoa_tin, False),
}


@pytest.mark.parametrize("vua_lam_song_lai", [False, True], ids=["luc_hoi_ben_ngoai", "vua_luu_tin_song_lai"])
@pytest.mark.parametrize(
    "chuyen_xay_ra, con_gui", TIN_DOI_LUC_WORKER_CHUA_GIU_DONG.values(), ids=list(TIN_DOI_LUC_WORKER_CHUA_GIU_DONG)
)
async def test_tin_doi_luc_worker_chua_giu_dong_thi_xet_lai_roi_moi_gui(
    db, officer_user, hang_doi, worker_gui, monkeypatch, chuyen_xay_ra, con_gui, vua_lam_song_lai
):
    """Worker chưa giữ dòng lúc hỏi hạn mức và cầu dao, bên ấy chậm thì nhiều giây. Tin đã tính là hỏng hẳn mà nó giành
    gửi tiếp thì còn một thoáng nữa: lưu "tin sống lại" là nhả dòng. Gửi theo cái đã đọc từ trước là người nhận có hai
    tin."""
    tin = _tin_hong(
        recipient_kind="internal", user_id=officer_user.id, status="failed",
        sent_at=_truoc(1) if vua_lam_song_lai else None,
    )
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    lam_song_lai, da_chen = NotificationDeliveryRepository.revive_unless_replaced, []

    async def _viec():
        async with delivery_tasks.task_db_session() as ben_khac:
            await chuyen_xay_ra(ben_khac, tin)
            await ben_khac.commit()

    def _chen(_noi) -> bool:
        da_chen.append(True)
        chay_tien_trinh_khac(asyncio.run, _viec())
        return True

    async def _lam_song_lai_roi_chen(kho, tin_hong) -> bool:
        duoc = await lam_song_lai(kho, tin_hong)
        if not da_chen:
            event.listen(kho.db.sync_session, "after_commit", _chen, once=True)
        return duoc

    if vua_lam_song_lai:
        monkeypatch.setattr(NotificationDeliveryRepository, "revive_unless_replaced", _lam_song_lai_roi_chen)
    else:
        monkeypatch.setattr(notification_circuit_breaker, "check_channel_health", AsyncMock(side_effect=_chen))

    assert worker_gui() == ({"email": 1} if con_gui else {})
    assert da_chen == [True]


@pytest.mark.parametrize("tin_luc_dau, ben_khac_lam, ket_qua", [
    ({"dead_lettered_at": _truoc(1), "error_reason": "consent_revoked"}, _bam_gui_lai, ([1], 1)),
    ({"status": "sent", "sent_at": _truoc(1)}, _da_doi(status="failed"), ([], 1)),
    ({"status": "sent", "sent_at": _truoc(1)}, _xoa_tin, ([], None)),
], ids=["nguoi_van_hanh_bam_gui_lai", "zalo_bao_hong_lan_khac", "tin_da_xoa"])
async def test_viec_dau_thay_tin_da_xong_ma_ben_khac_dang_doi_tin_ay_thi_chi_gui_khi_ho_bam_gui_lai(
    db, worker_gui, monkeypatch, tin_luc_dau, ben_khac_lam, ket_qua
):
    """Tin đã xong thì việc còn sót của nó thôi, và ghi là lần thử đầu đã dùng. Nhưng đúng lúc ấy có người đang bấm "Gửi
    lại", chưa lưu xong: ghi theo trạng thái cũ là mất lần thử họ vừa xin, không còn ai gửi. Bên ấy là Zalo, báo hỏng một
    lần gọi khác, thì vẫn thôi: lần trước đã tới nên khách có tin rồi."""
    tin = _tin_hong(
        channel="zalo", recipient_kind="external", destination="84900000001", dedupe_key=None, attempt_count=0, **tin_luc_dau,
    )
    db.add(tin)
    await db.commit()
    da_giao, than, tac_vu = [], [], delivery_tasks.execute_notification_delivery

    async def _nhan(tin_dang_gui, _phien):
        da_giao.append(tin_dang_gui.attempt_count)
        return ChannelResult(success=True, sent_count=0, failed_ids=[])

    monkeypatch.setattr(notification_channels, "get_channel", lambda _: MagicMock(execute_delivery=_nhan))
    monkeypatch.setattr(delivery_tasks, "run_async_task", lambda async_func, **_: than.append(async_func))
    tac_vu.request_stack.push(Context(THU_LAN_DAU))
    try:
        tac_vu.run(tin.id)
    finally:
        tac_vu.request_stack.pop()

    async with mo_phien(1) as (ben_khac, chay):
        await ben_khac_lam(ben_khac, tin)
        luot = chay(than[0]())
        await cho_bi_chan(ben_khac, luot, models.NotificationDelivery)
        await ben_khac.commit()
        await luot

    so_lan = select(models.NotificationDelivery.attempt_count).where(models.NotificationDelivery.id == tin.id)
    assert (da_giao, await db.scalar(so_lan)) == ket_qua


CONG_CUA_KENH = {  # cổng → (lệnh hỏi, lý do ghi vào tin bị hoãn)
    "han_muc": ((notification_quota_service, "check_quota"), "quota_exhausted"),
    "cau_dao": ((notification_circuit_breaker, "check_channel_health"), "circuit_breaker_open"),
}


@pytest.mark.parametrize("kenh, cac_cong, da_thu, toi_da, cho_giay", [
    ("zalo", ["han_muc"], 0, 2, 60),
    ("sms", ["han_muc"], 1, 5, 120),
    ("zalo_bot", ["han_muc"], 1, 2, None),
    ("zalo_bot", ["han_muc", "cau_dao"], 0, 2, 60),
    ("email", ["cau_dao"], 1, 5, 120),
    ("email", ["cau_dao"], 1, 2, None),
    ("sms", ["han_muc"], 1, 0, 120),
    ("sms", ["han_muc"], 4, 0, None),
    ("email", ["cau_dao"], 1, 0, 120),
    ("email", ["cau_dao"], 4, 0, None),
], ids=[
    "zalo_het_han_muc", "sms_lai_het_han_muc", "zalo_bot_het_han_muc_het_luot",
    "zalo_bot_ngat", "email_lai_ngat", "email_ngat_het_luot",
    "han_muc_khong_ghi_so_luot", "han_muc_khong_ghi_so_luot_ma_het_luot",
    "ngat_khong_ghi_so_luot", "ngat_khong_ghi_so_luot_ma_het_luot",
])
async def test_cong_cua_kenh_dong_thi_hoan_tin_va_het_luot_thu_moi_bo_han(
    db, hang_doi, worker_gui, monkeypatch, kenh, cac_cong, da_thu, toi_da, cho_giay
):
    """Worker hỏi lần lượt ``cac_cong``, cổng cuối báo đóng nên nhà cung cấp không được nhận tin. Mỗi lần hoãn lâu gấp
    đôi lần trước, hết lượt thử mới bỏ hẳn; tin ghi số lượt là 0 thì theo mức chung, năm lượt. Cổng nào không cần hỏi
    thì đừng hỏi."""
    da_hoi = []
    for cong, (lenh_hoi, _) in CONG_CUA_KENH.items():
        async def _hoi(*_, cong=cong, **__) -> bool:
            da_hoi.append(cong)
            return cong != cac_cong[-1]
        monkeypatch.setattr(*lenh_hoi, _hoi)
    tin = _tin_hong(
        recipient_kind="external", destination="84900000001", channel=kenh, status="queued",
        attempt_count=da_thu, max_retries=toi_da,
    )
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)
    truoc = datetime.now(timezone.utc)

    assert worker_gui() == {}

    sau, ly_do = datetime.now(timezone.utc), CONG_CUA_KENH[cac_cong[-1]][1]
    assert da_hoi == cac_cong
    await db.refresh(tin)
    if cho_giay:
        assert (tin.status, tin.attempt_count, tin.error_reason) == ("failed", da_thu + 1, ly_do)
        assert truoc <= tin.next_retry_at - timedelta(seconds=cho_giay) <= sau
    else:
        assert (tin.status, tin.next_retry_at) == ("dead_lettered", None)
        assert tin.error_reason == f"{ly_do}_max_retries ({toi_da or 5})"


KENH_DANG_KHONG_GUI_DUOC = {
    "nha_cung_cap_loi_tam": None,
    "kenh_dang_ngat": CONG_CUA_KENH["cau_dao"][0],
    "kenh_het_han_muc": CONG_CUA_KENH["han_muc"][0],
}


@pytest.mark.parametrize("da_thu, nhich", [(0, 0), (1, 1)], ids=["viec_thu_lan_dau", "viec_thu_lai"])
@pytest.mark.parametrize("cong_chan", KENH_DANG_KHONG_GUI_DUOC.values(), ids=list(KENH_DANG_KHONG_GUI_DUOC))
async def test_hang_doi_da_nhan_ma_bao_loi_thi_lan_xep_thua_cho_dung_gio_thu_lai(
    db, officer_user, hang_doi, worker_gui, monkeypatch, cong_chan, da_thu, nhich
):
    """Hàng đợi nhận tin rồi mới mất kết nối: bên xếp nghe báo lỗi nên lượt quét xếp chính tin ấy lần nữa. Lần đầu
    chưa gửi được và đã hẹn giờ thử lại. Lần xếp thừa mà gửi ngay là chưa kịp nghe nhà cung cấp báo lần đầu thật ra
    đã tới: người nhận có hai tin. Bị chặn tiếp thì cũng mất oan một lượt thử."""
    tin = _tin_cho_thu_lai(officer_user, channel="zalo_bot", status="failed" if da_thu else "queued")
    db.add(tin)
    await db.commit()

    def _nhan_roi_mat_ket_noi(args, **them):
        hang_doi.append(_viec(args, **them))
        raise ConnectionError("Redis hỏng")

    with monkeypatch.context() as luc_xep:
        luc_xep.setattr(delivery_tasks.execute_notification_delivery, "apply_async", _nhan_roi_mat_ket_noi)
        with pytest.raises(ConnectionError) if da_thu else nullcontext():
            await (_quet_thu_lai(monkeypatch) if da_thu else enqueue_deliveries([(tin.id, 0)]))
    await _quet_thu_lai(monkeypatch)
    lan_dau, lan_thua = hang_doi
    assert lan_dau == lan_thua == tin.id

    async def _da_thu() -> tuple:
        return (await db.execute(select(
            models.NotificationDelivery.status, models.NotificationDelivery.attempt_count,
            models.NotificationDelivery.next_retry_at,
        ).where(models.NotificationDelivery.id == tin.id))).one()

    hang_doi[:] = [lan_dau]
    with monkeypatch.context() as luc_chan:
        if cong_chan:
            luc_chan.setattr(*cong_chan, AsyncMock(return_value=False))
        assert worker_gui(hong="" if cong_chan else "hết giờ chờ") == {}
    da_hen = await _da_thu()
    assert da_hen[:2] == ("failed", da_thu + 1) and da_hen[2] > datetime.now(timezone.utc)

    hang_doi[:] = [lan_thua]
    assert worker_gui() == {}
    van_the = await _da_thu()
    assert van_the[:2] == da_hen[:2]
    # Việc thử lại thì nhích lịch, ĐÚNG một nấc nhỏ nhất: lượt quét đọc ngay sau giờ hẹn là phải thấy tin đã tới giờ.
    assert van_the[2] - da_hen[2] == timedelta(microseconds=nhich)

    await db.execute(update(models.NotificationDelivery).values(next_retry_at=_truoc(1)))
    await db.commit()
    await _quet_thu_lai(monkeypatch)
    assert worker_gui() == {"zalo_bot": 1}


@pytest.mark.parametrize("trang_thai_tin_kia", ["queued", "dead_lettered"], ids=["da_co_tin_thay", "chua_co_tin_thay"])
@pytest.mark.parametrize("su_kien, cot, lech, hong_han", [
    (SystemEvents.CONSULTATION_REMINDER.value, None, 0, False),
    (SystemEvents.CONSULTATION_REMINDER.value, "next_retry_at", 30, False),
    (SystemEvents.CONSULTATION_REMINDER.value, "sent_at", 1, True),
    (SystemEvents.CONSULTATION_REMINDER.value, "dead_lettered_at", 1, True),
    (SystemEvents.CONSULTATION_REMINDER.value, "sent_at", -1, False),
    (SystemEvents.LEAD_ASSIGNED.value, "sent_at", 1, False),
    ("su_kien_da_go_khoi_phan_mem", "sent_at", 1, False),
], ids=[
    "cho_thu_lai", "toi_gio_ma_luot_quet_chua_kip_xoa_hen",
    "da_nhan_roi_bao_hong", "thoi_thu_roi_bao_hong", "da_nhan_o_lan_thu_truoc",
    "su_kien_khong_co_tin_thay", "su_kien_khong_con_trong_danh_muc",
])
async def test_viec_con_sot_cua_tin_hong_thi_van_gui_tru_khi_nguoi_nhan_da_co_tin_thay(
    db, officer_user, hang_doi, worker_gui, su_kien, cot, lech, hong_han, trang_thai_tin_kia
):
    """Việc thử lại còn sót trong hàng đợi của một tin mà nhà cung cấp vừa báo hỏng. Bỏ nốt việc ấy thì người nhận không có
    tin nào. Nhưng từ lúc ấy tác vụ nhắc được phép tạo tin thay: đã có tin thay mà vẫn gửi là họ nhận hai tin. Tin còn chờ
    thử lại, hay sự kiện không tạo tin thay, thì tin kia không thay cho nó: cứ gửi."""
    nguoi_nhan = {"event": su_kien, "recipient_kind": "internal", "user_id": officer_user.id}
    lan_thu_cuoi = datetime.now(timezone.utc) - MINUTE
    tin = _tin_hong(
        **nguoi_nhan, status="failed", last_attempt_at=lan_thu_cuoi,
        **({cot: lan_thu_cuoi + timedelta(seconds=lech)} if cot else {}),
    )
    db.add_all([_tin_hong(**nguoi_nhan, status=trang_thai_tin_kia), tin])
    await db.commit()
    hang_doi.append(tin.id)

    assert worker_gui() == ({} if hong_han and trang_thai_tin_kia == "queued" else {"email": 1})


@pytest.mark.parametrize("cong_chan", [
    None, CONG_CUA_KENH["cau_dao"][0], CONG_CUA_KENH["han_muc"][0],
], ids=["chua_toi_gio_thu_lai", "kenh_dang_ngat", "kenh_het_han_muc"])
async def test_viec_con_sot_cua_tin_zalo_bao_hong_ma_chua_gui_duoc_thi_khach_van_co_tin_thay_ngay(
    db, tao_lead, officer_user, bo_gui_that, hang_doi, worker_gui, monkeypatch, cong_chan
):
    """Zalo trả lời chậm nên tin hẹn giờ thử lại, rồi Zalo báo đã nhận mà hỏng. Việc thử lại còn sót của tin tới lúc chưa
    tới giờ ấy, hay lúc kênh đang đóng, thì chưa gửi gì: tính luôn là tin sắp tới thì lượt nhắc sau không tạo tin thay,
    khách phải đợi tới giờ thử lại, có khi đã quá giờ hẹn. Có tin thay rồi thì tới giờ ấy cũng đừng gửi tin cũ nữa."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=hen)])
    db.add(models.NotificationConsent(channel="zalo", source_type="lead", source_id=lead.id))
    await db.commit()
    await bo_gui_that()
    await db.execute(update(models.NotificationDelivery).where(models.NotificationDelivery.channel == "zalo").values(
        status="failed", attempt_count=1, last_attempt_at=_truoc(3), sent_at=_truoc(2),
        next_retry_at=None if cong_chan else _truoc(-2),
    ))
    hang_doi[:] = map(int, hang_doi)  # việc của lượt quét thử lại thì không mang dấu
    await _giu_hen(db, lead, officer_user, hen)
    await db.commit()
    with monkeypatch.context() as luc_chan:
        if cong_chan:
            luc_chan.setattr(*cong_chan, AsyncMock(return_value=False))
        assert worker_gui() == {}

    await bo_gui_that()

    assert worker_gui() == {"zalo": 1}
    await _toi_gio_thu_lai(db, monkeypatch)
    assert worker_gui() == {"zalo": 1}
    assert [trang_thai for _, trang_thai in await _cac_tin(db, "zalo")] == ["failed", "sent"]


async def _toi_gio_thu_lai(db, monkeypatch) -> None:
    """Mọi lịch thử lại đều tới giờ, lượt quét chạy."""
    await db.execute(update(models.NotificationDelivery).values(next_retry_at=_truoc(1)).where(
        models.NotificationDelivery.next_retry_at.isnot(None)
    ))
    await db.commit()
    await _quet_thu_lai(monkeypatch)


@pytest.mark.parametrize("trang_thai_tin_kia, duoc_gui", [("queued", False), ("dead_lettered", True)],
                         ids=["da_co_tin_thay", "chua_co_tin_thay"])
@pytest.mark.parametrize("vua_bam_gui_lai", [False, True], ids=["da_thu", "vua_bam_gui_lai"])
@pytest.mark.parametrize("cong", CONG_CUA_KENH.values(), ids=list(CONG_CUA_KENH))
async def test_tin_hong_han_gap_kenh_dong_thi_toi_luc_gui_duoc_moi_xet_da_co_tin_thay_chua(
    db, officer_user, hang_doi, worker_gui, monkeypatch, cong, vua_bam_gui_lai, trang_thai_tin_kia, duoc_gui
):
    """Kênh đóng thì chỉ hẹn lại, tin vẫn là hỏng hẳn. Kênh mở mà cứ thế gửi thì người nhận đã có tin thay nhận hai tin; bỏ
    luôn từ lúc kênh đóng thì người chưa có không nhận được tin nào."""
    nguoi_nhan = {"channel": "zalo_bot", "recipient_kind": "internal", "user_id": officer_user.id}
    tin = _tin_hong(
        **nguoi_nhan, status="failed", sent_at=_truoc(1), attempt_count=int(not vua_bam_gui_lai),
        last_attempt_at=None if vua_bam_gui_lai else _truoc(2),
    )
    db.add_all([_tin_hong(**nguoi_nhan, status=trang_thai_tin_kia), tin])
    await db.commit()
    hang_doi.append(tin.id)
    with monkeypatch.context() as luc_dong:
        luc_dong.setattr(*cong[0], AsyncMock(return_value=False))
        assert worker_gui() == {}
    assert await _con_lich_thu_lai(db) == [tin.id]

    await _toi_gio_thu_lai(db, monkeypatch)

    assert worker_gui() == ({"zalo_bot": 1} if duoc_gui else {})


async def test_khach_rut_dong_y_thi_tin_hong_han_cung_bi_bo_kem_dung_ly_do(db, hang_doi, worker_gui):
    """Không được gửi nữa thì khỏi hỏi đã có tin thay chưa: có rồi mà để yên tin cũ thì trang quản trị vẫn ghi nó hỏng vì
    Zalo, trong khi lý do thật là khách không nhận tin."""
    khach = {
        "channel": "zalo", "recipient_kind": "external", "destination": "84900000001", "source_type": "lead", "source_id": 7,
    }
    tin = _tin_hong(**khach, status="failed", attempt_count=1, last_attempt_at=_truoc(2), sent_at=_truoc(1))
    db.add_all([_tin_hong(**khach, status="sent"), tin])
    await db.commit()
    hang_doi.append(tin.id)

    assert worker_gui() == {}

    await db.refresh(tin)
    assert (tin.status, tin.error_reason) == ("dead_lettered", "consent_revoked")


async def test_tin_dang_cho_gui_thi_worker_khong_hoi_no_da_hong_han_chua(
    db, officer_user, hang_doi, worker_gui, monkeypatch
):
    """Chỉ tin đã hỏng mới có thể có tin thay. Hỏi cả tin đang chờ thì câu hỏi ấy lỗi là lời nhắc không được gửi."""
    monkeypatch.setattr(NotificationDeliveryRepository, "will_never_arrive", AsyncMock(side_effect=OSError))
    tin = _tin_hong(status="queued", recipient_kind="internal", user_id=officer_user.id)
    db.add(tin)
    await db.commit()
    hang_doi.append(tin.id)

    assert worker_gui() == {"email": 1}


# =============================================================================
# ROUTE
# =============================================================================

async def _goi_put(client, nguoi, mat_khau, lead, ma_luot, du_lieu):
    dau = await get_auth_headers(
        client, {"username": nguoi.username, "password": mat_khau}, AuthURLs.LOGIN
    )
    phat = AsyncMock()
    with patch("app.routers.leads.safe_dispatch", phat):
        tra_loi = await client.put(
            f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}", json=du_lieu, headers=dau
        )
    assert tra_loi.status_code == 200, tra_loi.text
    dong_thoi_gian = await client.get(LeadsURLs.TIMELINE(lead.id), headers=dau)
    assert dong_thoi_gian.status_code == 200, dong_thoi_gian.text
    return tra_loi.json(), dong_thoi_gian.json(), {
        goi.kwargs["event"]: goi.kwargs for goi in phat.await_args_list
    }


async def test_huy_qua_http_thi_man_cua_can_bo_phu_trach_tu_lam_moi(
    client, db, tao_lead, officer_user
):
    """Huỷ kiểu mới không đổi kết quả nên không sự kiện nào khác được phát."""
    now = datetime.now(timezone.utc)
    lead, ma = await tao_lead([
        Luot("A", now - DAY, hen=now + DAY), goi_hut(now - HOUR),
    ])
    await db.commit()

    *_, phat = await _goi_put(
        client, officer_user, "OfficerPass123!", lead, ma["H"], {"notes": "chỉ sửa ghi chú"}
    )
    assert phat == {}, "giờ hẹn không đổi thì không ai phải tải lại"

    tra_loi, muc, phat = await _goi_put(
        client, officer_user, "OfficerPass123!", lead, ma["A"], {"scheduled_at": None}
    )

    assert (
        tra_loi["scheduled_at"], tra_loi["is_active_appointment"], tra_loi["consultation_status_id"]
    ) == (None, False, "sts05")
    assert not any(m["data"].get("is_active_appointment") for m in muc)
    assert set(phat) == {SystemEvents.LEAD_UPDATED}
    assert f"user_room_{officer_user.id}" in phat[SystemEvents.LEAD_UPDATED]["rooms"]
    noi_dung = phat[SystemEvents.LEAD_UPDATED]["payload"]
    assert (noi_dung["updated_fields"], noi_dung["status_changed"]) == (["next_activity_at"], False)


async def test_huy_o_luot_khong_co_that_thi_bao_khong_tim_thay(client, db, tao_lead, officer_user):
    lead, _ = await tao_lead([A])
    await db.commit()
    dau = await get_auth_headers(
        client, {"username": officer_user.username, "password": "OfficerPass123!"}, AuthURLs.LOGIN
    )

    tra_loi = await client.put(
        f"{LeadsURLs.CONSULTATIONS(lead.id)}/999999", json={"scheduled_at": None}, headers=dau
    )

    assert tra_loi.status_code == 404, tra_loi.text


async def test_giu_hen_da_het_qua_http_thi_bi_tu_choi_va_lead_khong_con_moi_giu_gio_ay(
    client, db, tao_lead, officer_user
):
    """Hẹn đã hết mà giờ lưu sẵn trên lead chưa được tính lại. Nhận giữ thì hẹn sống lại; chỉ từ chối
    mà lead vẫn trả giờ ấy thì form lại mời giữ đúng nó, bấm mãi không lưu được."""
    now = datetime.now(timezone.utc)
    lead, _ = await tao_lead([Luot("A", now - DAY, hen=now + DAY), noi_chuyen(now - HOUR)])
    lead.next_activity_at = now + DAY
    await db.commit()
    dau = await get_auth_headers(
        client, {"username": officer_user.username, "password": "OfficerPass123!"}, AuthURLs.LOGIN
    )

    tra_loi = await client.post(LeadsURLs.CONSULTATIONS(lead.id), headers=dau, json={
        "status_id": "sts05", "scheduled_at": (now + DAY).isoformat(), "keep_appointment": True,
    })

    assert tra_loi.status_code == 409, tra_loi.text
    assert tra_loi.json()["detail"] == lead_service._KEPT_APPOINTMENT_CHANGED_MESSAGE
    assert await _so_luot(db, lead) == 2
    chi_tiet = await client.get(LeadsURLs.LEAD_DETAIL(lead.id), headers=dau)
    assert chi_tiet.status_code == 200, chi_tiet.text
    assert chi_tiet.json()["next_activity_at"] is None


async def test_doi_ca_ket_qua_lan_gio_o_luot_khong_moi_nhat_cung_bao_lam_moi(
    client, db, tao_lead, admin_user, officer_user
):
    """Lượt không phải mới nhất nên trạng thái lead đứng yên; tin về lượt tư vấn chỉ tới quản trị."""
    now = datetime.now(timezone.utc)
    lead, ma = await tao_lead([
        Luot("A", now - DAY, hen=now + DAY), goi_hut(now - HOUR),
    ])
    await db.commit()

    tra_loi, muc, phat = await _goi_put(
        client, admin_user, "AdminPass123!", lead, ma["A"],
        {"status_id": "sts03", "scheduled_at": (now + 2 * DAY).replace(second=59).isoformat()},
    )

    assert tra_loi["consultation_status"]["id"] == "sts03", "trả về kết quả MỚI, không phải bản cũ"
    assert datetime.fromisoformat(tra_loi["scheduled_at"]) == (now + 2 * DAY).replace(second=0, microsecond=0)
    assert [m["data"]["id"] for m in muc if m["data"].get("is_active_appointment")] == [ma["A"]]
    assert set(phat) == {SystemEvents.CONSULTATION_UPDATED, SystemEvents.LEAD_UPDATED}
    assert f"user_room_{officer_user.id}" in phat[SystemEvents.LEAD_UPDATED]["rooms"]
