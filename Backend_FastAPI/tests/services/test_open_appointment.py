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
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from typing import List, NamedTuple, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update

from app import models, schemas
from app.constants.admission_circular import VN_TZ
from app.core.events import SystemEvents
from app.repositories.lead_repository import LeadRepository
from app.services import admission_service, lead_cache_service, lead_service, notification_dispatcher
from app.tasks import delivery_tasks, notification_tasks
from app.tasks.notification_tasks import check_consultation_reminders_task
from app.utils.exceptions import BadRequest, ConflictError, PermissionDeniedError
from tests._cho_khoa import mo_phien
from tests.fixtures.constants import AuthURLs, LeadsURLs
from tests.fixtures.users import get_auth_headers

pytestmark = pytest.mark.asyncio

DANH_MUC = Path(__file__).resolve().parents[2] / "scripts" / "data" / "consultation_status_v3.csv"
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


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


async def test_gui_mot_minh_ket_qua_da_huy_van_la_doi_ket_qua(db, tao_lead, dong_ho, admin_user):
    lead, ma = await tao_lead([A])

    await _sua(db, lead, ma["A"], admin_user, status_id="sts19")

    assert await _luot(db, ma["A"], "scheduled_at", "consultation_status_id") == (A.hen, "sts19")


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

HEN_LE = gio("14:30", 1) + timedelta(microseconds=654321)


@pytest.mark.parametrize("gui, doi", [
    (HEN_LE.replace(microsecond=0), False),  # hộp thoại sửa gửi lại giờ cũ, mất phần lẻ
    (HEN_LE.astimezone(timezone.utc).replace(tzinfo=None), False),  # giờ không múi: hiểu là UTC
    (HEN_LE + timedelta(seconds=18), True),
    ((HEN_LE + DAY).astimezone(timezone.utc).replace(tzinfo=None), True),
], ids=["mat_phan_le", "khong_mui_cung_gio", "lech_18_giay", "khong_mui_gio_khac"])
async def test_chi_gio_that_su_doi_moi_duoc_nhac_lai(db, tao_lead, dong_ho, officer_user, gui, doi):
    lead, ma = await tao_lead([A._replace(hen=HEN_LE)])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"]).values(reminder_sent=True)
    )

    await _sua(db, lead, ma["A"], officer_user, notes="chỉ sửa ghi chú", scheduled_at=gui)

    moi = lead_service._as_utc(gui) if doi else HEN_LE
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
        await lead_service.update_consultation(
            route, lead_id, ma["A"], schemas.ConsultationUpdate(scheduled_at=now + 2 * HOUR), nguoi
        )
        await route.commit()

    assert await _luot(db, ma["A"], "scheduled_at", "reminder_sent") == (now + 2 * HOUR, False)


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
], ids=["nut_doi", "nut_huy", "hop_sua_bo_gio"])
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


async def test_dat_gio_vao_luot_dang_khong_co_hen(db, tao_lead, dong_ho, officer_user):
    """Hộp Sửa của bản mới nói rõ màn hình đang thấy lượt này không có hẹn."""
    lead, ma = await tao_lead([A._replace(hen=None)])

    await _sua(
        db, lead, ma["A"], officer_user,
        notes="khách hẹn lại", scheduled_at=GIO_KHAC, expected_scheduled_at=None,
    )

    assert await _luot(db, ma["A"], "scheduled_at", "notes") == (GIO_KHAC, "khách hẹn lại")
    assert lead.next_activity_at == GIO_KHAC


async def _giu_hen(db, lead, nguoi, gio_giu):
    return await lead_service.add_consultation(db, lead.id, nguoi.id, schemas.ConsultationCreate(
        status_id="sts05", scheduled_at=gio_giu, keep_appointment=True,
    ))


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

    moi, *_ = await _giu_hen(db, lead, officer_user, A.hen)

    assert moi.id != ma["A"]
    assert await _con_hieu_luc(db, lead) == [moi.id]
    assert lead.next_activity_at == A.hen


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
    # Lead khác hẹn đúng giờ ấy và đã được nhắc: không phải là lead này đã được nhắc.
    _, lead_khac = await tao_lead([Luot("K", now - 2 * DAY, hen=now + 10 * MINUTE)])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == lead_khac["K"])
        .values(reminder_sent=True)
    )
    await db.commit()

    assert [tin["consultation_id"] for tin in await _chay_nhac()] == ([ma["A"]] if co_nhac else [])
    assert await _luot(db, ma["A"], "reminder_sent") is co_nhac
    assert await _chay_nhac() == []


@pytest_asyncio.fixture
async def bo_gui_that(db, monkeypatch):
    """Luật nhắc như bản chạy thật (chuông cho cán bộ, Zalo cho khách) và hàm chạy tác vụ nhắc với
    BỘ GỬI THẬT. Trả kênh của mọi tin nhắc đang nằm trong CSDL.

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
        (notification_dispatcher, "_notification_rate_limited", AsyncMock(return_value=False)),
        (notification_dispatcher, "_emit_domain_event", AsyncMock()),
        (notification_dispatcher, "_send_via_channel", AsyncMock(
            return_value=("browser", MagicMock(sent_count=1, failed_ids=[], success=True), None)
        )),
        (delivery_tasks.execute_notification_delivery, "apply_async", MagicMock()),
    ]:
        monkeypatch.setattr(noi, ten, thay)

    async def _nhac():
        check_consultation_reminders_task.run()
        ket_qua = await than.pop()()
        assert ket_qua["failed"] == 0
        return sorted(await db.scalars(
            select(models.NotificationDelivery.channel)
            .where(models.NotificationDelivery.event == su_kien)
        ))

    return _nhac


@pytest.mark.parametrize("giu", [True, False], ids=["giu_hen", "doi_gio_khac"])
async def test_giu_hen_ma_ban_cu_da_nhac_thi_khong_ai_nhan_tin_lan_hai(
    db, tao_lead, officer_user, bo_gui_that, giu
):
    """14:15 bản phần mềm cũ nhắc hẹn 14:30, lưu khoá theo MÃ LƯỢT. 14:20 cán bộ ghi lượt mới và giữ
    hẹn: khoá theo giờ hẹn không nhận ra tin cũ, chỉ còn dấu "đã nhắc" của lượt trước. Vế đối chứng
    đặt giờ khác thì được nhắc: đường gửi trong ca này thật sự tạo được tin."""
    now = datetime.now(timezone.utc)
    hen = now + 10 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=hen)])
    await db.execute(
        update(models.Consultation).where(models.Consultation.id == ma["A"]).values(reminder_sent=True)
    )
    khoa_cu = f"reminder:{lead.id}:{ma['A']}"
    chung = {"event": SystemEvents.CONSULTATION_REMINDER.value, "status": "delivered"}
    db.add_all([
        models.NotificationDelivery(
            channel="browser", recipient_kind="internal", user_id=officer_user.id,
            dedupe_key=f"{khoa_cu}:step1", **chung,
        ),
        models.NotificationDelivery(
            channel="zalo", recipient_kind="external", destination=lead.phone,
            dedupe_key=f"{khoa_cu}:step2", **chung,
        ),
    ])
    await lead_cache_service.update_lead_cache(db, lead.id, lead)
    await db.commit()

    if giu:
        moi, *_ = await _giu_hen(db, lead, officer_user, hen)
    else:
        moi, *_ = await lead_service.add_consultation(
            db, lead.id, officer_user.id,
            schemas.ConsultationCreate(status_id="sts05", scheduled_at=hen + 2 * MINUTE),
        )
    await db.commit()

    assert await _con_hieu_luc(db, lead, now) == [moi.id]
    assert await bo_gui_that() == (
        ["browser", "zalo"] if giu else ["browser", "browser", "zalo", "zalo"]
    )


async def test_moi_gio_hen_duoc_nhac_dung_mot_lan_du_doi_di_roi_dat_lai(
    db, tao_lead, officer_user, bo_gui_that
):
    """Trùng khoá là bộ gửi bỏ im lặng: khoá không đổi theo giờ hẹn thì giờ mới không ai được nhắc,
    còn đặt lại đúng giờ đã nhắc ở lượt mới mà ra khoá khác thì khách nhận hai tin cho một giờ."""
    now = datetime.now(timezone.utc)
    gio_dau, gio_sau = now + 5 * MINUTE, now + 12 * MINUTE
    lead, ma = await tao_lead([Luot("A", now - DAY, hen=gio_dau)])
    await db.commit()
    assert await bo_gui_that() == ["browser", "zalo"]

    await _sua(db, lead, ma["A"], officer_user, scheduled_at=gio_sau, expected_scheduled_at=gio_dau)
    await db.commit()
    assert await bo_gui_that() == ["browser", "browser", "zalo", "zalo"]

    moi, *_ = await lead_service.add_consultation(
        db, lead.id, officer_user.id,
        schemas.ConsultationCreate(status_id="sts05", scheduled_at=gio_dau),
    )
    await db.commit()
    assert await _con_hieu_luc(db, lead, now) == [moi.id]
    assert await bo_gui_that() == ["browser", "browser", "zalo", "zalo"]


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

    tra_loi, muc, phat = await _goi_put(
        client, officer_user, "OfficerPass123!", lead, ma["A"], {"scheduled_at": None}
    )

    assert (tra_loi["scheduled_at"], tra_loi["consultation_status_id"]) == (None, "sts05")
    assert not any(m["data"].get("is_active_appointment") for m in muc)
    assert set(phat) == {SystemEvents.LEAD_UPDATED}
    assert f"user_room_{officer_user.id}" in phat[SystemEvents.LEAD_UPDATED]["rooms"]
    assert phat[SystemEvents.LEAD_UPDATED]["payload"]["updated_fields"] == ["next_activity_at"]


async def test_giu_hen_vua_bi_huy_qua_http_thi_bi_tu_choi_va_khong_ghi_gi(
    client, db, tao_lead, officer_user
):
    now = datetime.now(timezone.utc)
    lead, _ = await tao_lead([Luot("A", now - DAY)])
    await db.commit()
    dau = await get_auth_headers(
        client, {"username": officer_user.username, "password": "OfficerPass123!"}, AuthURLs.LOGIN
    )

    tra_loi = await client.post(LeadsURLs.CONSULTATIONS(lead.id), headers=dau, json={
        "status_id": "sts05", "scheduled_at": (now + DAY).isoformat(), "keep_appointment": True,
    })

    assert tra_loi.status_code == 409, tra_loi.text
    assert tra_loi.json()["detail"] == lead_service._KEPT_APPOINTMENT_CHANGED_MESSAGE
    assert await _so_luot(db, lead) == 1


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
        {"status_id": "sts03", "scheduled_at": (now + 2 * DAY).isoformat()},
    )

    assert tra_loi["consultation_status"]["id"] == "sts03", "trả về kết quả MỚI, không phải bản cũ"
    assert [m["data"]["id"] for m in muc if m["data"].get("is_active_appointment")] == [ma["A"]]
    assert set(phat) == {SystemEvents.CONSULTATION_UPDATED, SystemEvents.LEAD_UPDATED}
    assert f"user_room_{officer_user.id}" in phat[SystemEvents.LEAD_UPDATED]["rooms"]
