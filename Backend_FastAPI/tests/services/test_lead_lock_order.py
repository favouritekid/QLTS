# tests/services/test_lead_lock_order.py
"""Thứ tự khoá của các đường ghi NHIỀU lead, và của hai chiều ghi giữa lead với hồ sơ.

Hồ sơ → lead → cán bộ, và nhiều lead thì theo id lead tăng. Khác thứ tự thì hai lô chồng
nhau đứng chờ vòng, và PostgreSQL huỷ một bên. Mỗi ca chạy đúng hàm nghiệp vụ trên nhiều
phiên CSDL thật.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import models
from app.core.admission_event_mapping import validate_projection
from app.repositories.lead_repository import LeadRepository
from app.schemas.collaborator import CollaboratorUpdate
from app.schemas.lead import LeadUpdate
from app.services import admission_service, collaborator_service, lead_profile_sync, lead_service
from app.services.batch_lock import lock_ahead
from app.services.quota_occupancy_service import CONFLICT_MESSAGE
from app.tasks.collaborator_tasks import check_ctv_attribution_expiry_task
from app.tasks.notification_tasks import check_consultation_reminders_task
from app.utils.exceptions import BusinessRuleViolation, ConflictError, ValidationError
from tests._cho_khoa import DANG_GHI, VUA_THEM_DONG_CON, cho_bi_chan, dang_cho, mo_phien, pid_cua

pytestmark = pytest.mark.asyncio

QUA_THAM_SO = 33_000  # một câu SQL chỉ mang được 32.767 tham số
# Thời gian chờ trước khi PostgreSQL xét vòng (ms). Bên ngắn là bên bị huỷ, và phải còn đang
# chờ lúc vòng hình thành.
BI_HUY, CON_LAI = 3000, 30000


@pytest_asyncio.fixture
async def hai_ho_so_nguoc(db, seeded_dependencies, referred_leads):
    """``(lead nhỏ, lead lớn, [hồ sơ])``: hồ sơ của lead LỚN có id nhỏ hơn.

    Lead nhỏ được ghi lại qua một cột có chỉ mục nên nằm sau lead lớn trên đĩa: câu khoá
    không xếp thứ tự sẽ gặp lead lớn trước."""
    lead_nho, lead_lon = referred_leads[0], referred_leads[1]
    nho, lon = lead_nho.id, lead_lon.id
    assert nho < lon
    ho_so = []
    for so, lead_id in enumerate((lon, nho)):
        profile = models.AdmissionProfile(
            lead_id=lead_id, status="submitted", citizen_id=f"01234500000{so}",
            academic_year=2026, version=1, applied_rules={},
        )
        db.add(profile)
        await db.flush()
        ho_so.append(profile.id)
    assert ho_so[0] < ho_so[1]

    # Lô duyệt / từ chối chỉ ghi lead khi trạng thái đích có thật.
    duyet, tu_choi = validate_projection("profile_approved"), validate_projection("profile_rejected")
    db.add(models.PipelineStage(id=duyet.pipeline_stage_id, name="Kết quả hồ sơ", order=40))
    await db.flush()
    for trang_thai in (duyet, tu_choi):
        db.add(models.ConsultationStatus(
            id=trang_thai.consultation_status_id, name=trang_thai.consultation_name,
            color_code="#000000", stage_id=trang_thai.pipeline_stage_id,
        ))
    lead_nho.phone2 = "0922999001"
    await db.flush()
    return nho, lon, ho_so


async def _doi_quan_ly_ctv(phien, collaborator_id: int, officer_id: int) -> None:
    await collaborator_service.update_collaborator(
        phien,
        await phien.get(models.Collaborator, collaborator_id),
        CollaboratorUpdate(managed_by_officer_id=officer_id),
    )


def _lo_xet(lenh: str, phien, ho_so, nguoi_xet):
    muc = [{"profile_id": ma, "version": 1} for ma in ho_so]
    if lenh == "lo_duyet":
        return admission_service.bulk_approve(phien, muc, nguoi_xet)
    return admission_service.bulk_reject(phien, muc, nguoi_xet, "Thiếu giấy tờ bắt buộc")


async def test_phep_cho_khoa_nhan_dung_phien_dung_bang(db, hai_ho_so_nguoc):
    """Phép chờ dùng chung mà nhận nhầm phiên hoặc nhầm bảng thì các ca dưới đây thả khoá sai
    lúc và vẫn xanh."""
    nho, _, ho_so = hai_ho_so_nguoc
    xin_lead = select(models.Lead.id).where(models.Lead.id == nho).with_for_update()
    xin_ho_so = (
        select(models.AdmissionProfile.id)
        .where(models.AdmissionProfile.id == ho_so[0]).with_for_update()
    )
    await db.commit()

    async with mo_phien(3) as (giu, mot, hai, chay):
        await giu.execute(xin_lead)
        await giu.execute(xin_ho_so)
        pid_mot, pid_hai = await pid_cua(mot), await pid_cua(hai)
        luot_mot = chay(mot.execute(xin_lead))
        await cho_bi_chan(giu, luot_mot, models.Lead)
        assert await dang_cho(giu, models.AdmissionProfile) == [(pid_mot, False)]
        luot_hai = chay(hai.execute(xin_ho_so))
        await cho_bi_chan(giu, luot_hai, models.AdmissionProfile, pid_hai)
        with pytest.raises(AssertionError, match="phải nói rõ pid"):
            await cho_bi_chan(giu, luot_hai, models.AdmissionProfile)


@pytest.mark.parametrize("lenh_kia", ["giao_rieng", "doi_quan_ly_ctv"])
async def test_lo_giao_va_lenh_khac_cho_cung_can_bo_khong_cho_vong(
    db, seeded_lead, referred_leads, active_collaborator, officer_user_2, admin_user, lenh_kia
):
    """Lô [A, B] và một lệnh chỉ chạm B cùng dồn về cán bộ X. Lô xếp hàng ở dòng X trước, khi
    đã giữ cả A lẫn B, nên lệnh kia phải chờ ở B. Lô mới giữ A thì lệnh kia kịp giữ B rồi xếp
    sau ở X, và X vừa nhả là hai bên chờ nhau."""
    lead_a, lead_b, x_id = seeded_lead.id, referred_leads[0].id, officer_user_2.id
    collaborator_id = active_collaborator.id
    await db.commit()

    async with mo_phien(3) as (chan, lo, kia, chay):
        await chan.execute(
            select(models.User.id).where(models.User.id == x_id).with_for_update(key_share=True)
        )
        luot_lo = chay(
            lead_service.bulk_assign_leads(lo, [lead_a, lead_b], x_id, admin_user)
        )
        await cho_bi_chan(chan, luot_lo, models.User)
        pid_kia = await pid_cua(kia)
        luot_kia = chay(
            lead_service.assign_lead_manually(kia, lead_b, x_id, admin_user)
            if lenh_kia == "giao_rieng"
            else _doi_quan_ly_ctv(kia, collaborator_id, x_id)
        )
        await cho_bi_chan(chan, luot_kia, models.Lead, pid_kia)
        await chan.rollback()

        ket_qua, _ = await luot_lo
        await lo.commit()
        await luot_kia
        await kia.commit()

    assert ket_qua["errors"] == []
    nguoi_giu = await db.scalars(
        select(models.Lead.assigned_officer_id).where(models.Lead.id.in_([lead_a, lead_b]))
    )
    assert nguoi_giu.all() == [x_id, x_id]


@pytest.mark.parametrize("lenh", ["lo_duyet", "lo_tu_choi"])
async def test_lo_giao_ho_so_chong_lo_xet_khong_cho_vong(
    db, hai_ho_so_nguoc, officer_user_2, admin_user, lenh
):
    """Lô giao xếp hàng ở lead nhỏ trước. Lô xét đi theo id hồ sơ: nếu lúc ấy nó đã giữ lead
    lớn rồi mới xếp sau, lead nhỏ vừa nhả là hai lô chờ nhau."""
    nho, lon, ho_so = hai_ho_so_nguoc
    officer_id = officer_user_2.id
    await db.commit()

    async with mo_phien(3) as (giu, giao, xet, chay):
        await giu.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
        luot_giao = chay(
            admission_service.bulk_assign(giao, ho_so, officer_id, admin_user)
        )
        await cho_bi_chan(giu, luot_giao, models.Lead)
        pid_xet = await pid_cua(xet)
        luot_xet = chay(_lo_xet(lenh, xet, ho_so, admin_user))
        await cho_bi_chan(giu, luot_xet, models.Lead, pid_xet)
        await giu.rollback()

        giao_xong = await luot_giao
        await giao.commit()
        xet_xong, _ = await luot_xet
        await xet.commit()

    assert (giao_xong["success_count"], giao_xong["errors"]) == (2, None)
    assert (xet_xong["success_count"], xet_xong["errors"]) == (2, None)


@pytest.mark.parametrize("duong", [
    "lo_giao_lead", "lo_giao_ho_so", "doi_quan_ly_ctv", "lo_duyet", "lo_tu_choi", "doi_giai_doan",
])
async def test_giu_nhieu_lead_thi_khoa_theo_id_tang(
    db, hai_ho_so_nguoc, seeded_dependencies, active_collaborator, officer_user_2, admin_user, duong
):
    """Lead nhỏ nhất đang bị giữ thì lượt này phải đứng chờ ở đó khi CHƯA giữ lead nào
    lớn hơn. Kể cả khi người giữ chỉ vừa thêm một lượt tư vấn: khoá trước ở mức thấp hơn mức dùng
    cho từng lead thì đi lọt, rồi nâng khoá giữa chừng."""
    nho, lon, ho_so = hai_ho_so_nguoc
    officer_id, giai_doan = officer_user_2.id, "stg02"
    await db.commit()

    async with mo_phien(3) as (giu, phien, thu, chay):
        await giu.execute(_xin_lead(nho, **VUA_THEM_DONG_CON))
        luot = chay({
            "lo_giao_lead": lambda: lead_service.bulk_assign_leads(
                phien, [lon, nho], officer_id, admin_user
            ),
            "lo_giao_ho_so": lambda: admission_service.bulk_assign(
                phien, ho_so, officer_id, admin_user
            ),
            "doi_quan_ly_ctv": lambda: _doi_quan_ly_ctv(
                phien, active_collaborator.id, officer_id
            ),
            "lo_duyet": lambda: _lo_xet("lo_duyet", phien, ho_so, admin_user),
            "lo_tu_choi": lambda: _lo_xet("lo_tu_choi", phien, ho_so, admin_user),
            "doi_giai_doan": lambda: lead_service.bulk_update_pipeline_stage(
                phien, [lon, nho], giai_doan, admin_user
            ),
        }[duong]())
        await cho_bi_chan(giu, luot, models.Lead)
        con_trong = await thu.scalar(
            select(models.Lead.id).where(models.Lead.id == lon).with_for_update(skip_locked=True)
        )
        await thu.rollback()
        await giu.rollback()
        await luot
        await phien.commit()

    assert con_trong == lon, "đã giữ lead lớn trong lúc chờ lead nhỏ"
    cot, muon = {
        "lo_duyet": (models.AdmissionProfile.status, "approved"),
        "lo_tu_choi": (models.AdmissionProfile.status, "rejected"),
        "doi_giai_doan": (models.Lead.pipeline_stage_id, giai_doan),
    }.get(duong, (models.Lead.assigned_officer_id, officer_id))
    da_ghi = await db.scalars(
        select(cot)
        .join_from(models.Lead, models.AdmissionProfile)
        .where(models.Lead.id.in_([nho, lon]))
    )
    assert da_ghi.all() == [muon, muon]


@pytest.mark.parametrize("lenh", ["lo_duyet", "lo_tu_choi"])
async def test_lo_xet_khoa_het_ho_so_truoc_khi_cham_lead(db, hai_ho_so_nguoc, admin_user, lenh):
    """Duyệt một hồ sơ giữ hồ sơ rồi mới xin lead: lô giữ sẵn lead mà còn phải chờ hồ sơ thì
    hai bên chờ nhau."""
    nho, lon, ho_so = hai_ho_so_nguoc
    await db.commit()

    async with mo_phien(3) as (giu, phien, thu, chay):
        await giu.execute(_xin_ho_so(ho_so[1], **VUA_THEM_DONG_CON))
        luot = chay(_lo_xet(lenh, phien, ho_so, admin_user))
        await cho_bi_chan(giu, luot, models.AdmissionProfile)
        con_trong = await thu.scalars(
            select(models.Lead.id).where(models.Lead.id.in_([nho, lon]))
            .order_by(models.Lead.id).with_for_update(skip_locked=True)
        )
        assert con_trong.all() == [nho, lon], "đã giữ lead trong lúc còn chờ hồ sơ"
        await thu.rollback()
        await giu.rollback()
        ket_qua, _ = await luot
        await phien.commit()
    assert (ket_qua["success_count"], ket_qua["errors"]) == (2, None)


async def _dat_tran(phien, ms: int) -> None:
    await phien.execute(text(f"SET LOCAL deadlock_timeout = '{ms}ms'"))


@pytest.mark.parametrize("lenh", ["lo_duyet", "lo_tu_choi"])
async def test_lo_xet_vuong_vong_o_buoc_khoa_truoc_chi_hong_muc_ay(
    db, hai_ho_so_nguoc, admin_user, lenh
):
    """Phiên kia giữ lead của một em rồi xin hồ sơ của em khác trong lô. Lô bị chọn huỷ thì chỉ
    mất em vướng, em kia vẫn được xét."""
    nho, _, ho_so = hai_ho_so_nguoc
    await db.commit()

    async with mo_phien(2) as (kia, lo, chay):
        await _dat_tran(kia, CON_LAI)
        await _dat_tran(lo, BI_HUY)
        await kia.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
        luot_lo = chay(_lo_xet(lenh, lo, ho_so, admin_user))
        await cho_bi_chan(kia, luot_lo, models.Lead)
        luot_kia = chay(kia.execute(
            select(models.AdmissionProfile.id)
            .where(models.AdmissionProfile.id == ho_so[0]).with_for_update()
        ))
        ket_qua, _ = await asyncio.wait_for(luot_lo, 60)
        await lo.commit()
        await luot_kia
        await kia.rollback()

    assert (ket_qua["success_count"], ket_qua["errors"]) == (1, {ho_so[1]: CONFLICT_MESSAGE})
    trang_thai = await db.scalars(
        select(models.AdmissionProfile.status)
        .where(models.AdmissionProfile.id.in_(ho_so)).order_by(models.AdmissionProfile.id)
    )
    assert trang_thai.all() == ["approved" if lenh == "lo_duyet" else "rejected", "submitted"]


async def test_khoa_truoc_chi_bo_qua_loi_cho_vong(db):
    with pytest.raises(DBAPIError):
        await lock_ahead(db, lambda: db.execute(text("SELECT 1 / 0")))
    assert await db.scalar(text("SELECT 1")) == 1


async def test_khoa_truoc_vuong_vong_khi_day_thay_doi_thi_bao_loi(db, hai_ho_so_nguoc):
    """Bị chọn huỷ lúc đẩy thay đổi còn treo xuống là cả giao dịch đã hỏng. Trả "không giữ được
    khoá nào" thì nơi gọi làm tiếp trên một giao dịch chết."""
    nho, lon, _ = hai_ho_so_nguoc
    await db.commit()

    async with mo_phien(2) as (kia, phien, chay):
        await _dat_tran(kia, CON_LAI)
        await _dat_tran(phien, BI_HUY)
        sua_do = await phien.get(models.Lead, nho)
        await phien.execute(select(models.Lead.id).where(models.Lead.id == lon).with_for_update())
        sua_do.location = "nơi khác"
        await kia.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
        luot = chay(lock_ahead(phien, lambda: phien.execute(text("SELECT 1"))))
        await cho_bi_chan(kia, luot, models.Lead)
        luot_kia = chay(kia.execute(
            select(models.Lead.id).where(models.Lead.id == lon).with_for_update()
        ))
        with pytest.raises(DBAPIError):
            await asyncio.wait_for(luot, 60)
        await phien.rollback()
        await luot_kia
        await kia.rollback()


@pytest.mark.parametrize("lenh, vuong_gi", [
    ("lo_duyet", "phien_ban"), ("lo_duyet", "trang_thai"), ("lo_duyet", "don_vi"),
    ("lo_duyet", "le_phi"),
    ("lo_tu_choi", "phien_ban"), ("lo_tu_choi", "trang_thai"), ("lo_tu_choi", "don_vi"),
])
async def test_lo_xet_khong_cho_lead_cua_muc_se_bi_tu_choi(
    db, hai_ho_so_nguoc, admin_user, manager_user, lenh, vuong_gi
):
    """Mục sai phiên bản, sai trạng thái, chưa nộp lệ phí, hoặc của lead vừa sang đơn vị khác thì
    không ghi lead nào. Lead ấy đang bị giữ cũng không được làm cả lô đứng chờ."""
    nho, _, ho_so = hai_ho_so_nguoc
    muc_hong = await db.get(models.AdmissionProfile, ho_so[1])
    nguoi_xet, xem_duoc = admin_user, set(ho_so)
    if vuong_gi == "phien_ban":
        muc_hong.version = 2
    elif vuong_gi == "trang_thai":
        muc_hong.status = "withdrawn"
    elif vuong_gi == "le_phi":
        muc_hong.applied_rules = {"requires_application_fee": True, "fee_status": "pending"}
    else:
        don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
        db.add(don_vi_khac)
        await db.flush()
        (await db.get(models.Lead, nho)).unit_id = don_vi_khac.id
        nguoi_xet = manager_user
    await db.commit()

    # Lead đổi đơn vị SAU lần lọc quyền đầu lô: giữ nguyên kết quả lần lọc ấy.
    loc = AsyncMock(return_value=xem_duoc)
    with patch("app.services.admission_service._visible_profile_ids_for_bulk", loc):
        async with mo_phien(2) as (giu, phien, chay):
            await giu.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
            ket_qua, _ = await asyncio.wait_for(chay(_lo_xet(lenh, phien, ho_so, nguoi_xet)), 20)
            await phien.commit()

    assert (ket_qua["success_count"], list(ket_qua["errors"])) == (1, [ho_so[1]])


async def _sua_lead(phien, lead_id: int, nguoi_sua, **truong):
    return await lead_service.update_lead(phien, lead_id, LeadUpdate(**truong), nguoi_sua)


async def _sua_lead_roi_luu(phien, *doi_so, **truong) -> None:
    await _sua_lead(phien, *doi_so, **truong)
    await phien.commit()


async def _them_ho_so_nam_truoc(phien, lead_id: int, **cot) -> int:
    """Hồ sơ thứ hai của cùng một lead: mỗi năm học một hồ sơ."""
    ho_so = models.AdmissionProfile(**{
        "lead_id": lead_id, "status": "draft", "citizen_id": "012345000009",
        "academic_year": 2025, "version": 1, "applied_rules": {}, **cot,
    })
    phien.add(ho_so)
    await phien.flush()
    return ho_so.id


@pytest_asyncio.fixture
async def hai_ho_so_nhap(db, hai_ho_so_nguoc):
    """``(lead, hồ sơ năm nay, hồ sơ năm trước)``: cùng một lead, cả hai còn sửa được."""
    nho, _, ho_so = hai_ho_so_nguoc
    (await db.get(models.AdmissionProfile, ho_so[1])).status = "draft"
    (await db.get(models.Lead, nho)).email = LEAD_GOC["email"]
    nam_truoc = await _them_ho_so_nam_truoc(db, nho)
    await db.commit()
    return nho, ho_so[1], nam_truoc


async def _sua_ho_so_roi_luu(phien, ma: int, nguoi_sua, **truong) -> None:
    await admission_service.update_profile(phien, ma, truong, nguoi_sua)
    await phien.commit()


def _xin_ho_so(ma: int, **kieu):
    return (
        select(models.AdmissionProfile.id).where(models.AdmissionProfile.id == ma)
        .with_for_update(**kieu)
    )


def _xin_lead(ma: int, **kieu):
    return select(models.Lead.id).where(models.Lead.id == ma).with_for_update(**kieu)


@pytest.mark.parametrize("truong, trong_luc_cho", [
    ("full_name", "khong_doi"), ("phone", "khong_doi"), ("email", "khong_doi"),
    ("full_name", "duoc_duyet"),
])
async def test_sua_lead_giu_ho_so_truoc_lead(
    db, hai_ho_so_nguoc, admin_user, truong, trong_luc_cho
):
    """Mọi đường xét hồ sơ và ghi tiền giữ hồ sơ rồi mới xin lead. Sửa lead mà đổi bất kỳ trường
    nào được ghi sang hồ sơ cũng phải đi cùng chiều; và hồ sơ vừa được duyệt trong lúc chờ thì
    không bị đổi nữa."""
    nho, _, ho_so = hai_ho_so_nguoc
    ma_ho_so = ho_so[1]
    moi = {"full_name": "Họ Tên Mới", "phone": "0987654321", "email": "moi@example.com"}[truong]
    await db.commit()

    async with mo_phien(2) as (xet, sua, chay):
        await xet.execute(_xin_ho_so(ma_ho_so, **DANG_GHI))
        luot = chay(_sua_lead(sua, nho, admin_user, **{truong: moi}))
        await cho_bi_chan(xet, luot, models.AdmissionProfile)
        con_trong = await xet.scalar(_xin_lead(nho, skip_locked=True))
        if trong_luc_cho == "duoc_duyet":
            await xet.execute(
                text("UPDATE admission_profile SET status = 'approved' WHERE id = :ma"), {"ma": ma_ho_so}
            )
        await xet.commit()
        if trong_luc_cho == "duoc_duyet":
            with pytest.raises(BusinessRuleViolation):
                await asyncio.wait_for(luot, 20)
            await sua.rollback()
        else:
            await asyncio.wait_for(luot, 20)
            await sua.commit()

    assert con_trong == nho, "đã giữ lead trong lúc chờ hồ sơ"
    gia_tri = (await db.execute(
        select(getattr(models.Lead, truong), getattr(models.AdmissionProfile, truong))
        .join_from(models.Lead, models.AdmissionProfile)
        .where(models.AdmissionProfile.id == ma_ho_so)
    )).one()
    doi_ca_hai = trong_luc_cho == "khong_doi"
    assert [g == moi for g in gia_tri] == [doi_ca_hai] * 2


@pytest.mark.parametrize("kieu", ["khong_kem_phien_ban", "phien_ban_vua_toi", "phien_ban_khong_tang"])
async def test_ba_luot_sua_cung_lead_khong_cho_vong(db, hai_ho_so_nguoc, admin_user, kieu):
    """Lúc lượt giữa được gửi thì nó chưa phải ghi gì sang hồ sơ: gửi lại đúng tên đang lưu, hoặc
    kèm số phiên bản chưa có. Lượt đầu lưu xong thì nó lại phải ghi, và số phiên bản không báo
    được điều ấy. Nó giữ lead rồi mới xin hồ sơ, còn lượt cuối giữ hồ sơ và chờ lead, là hai bên
    chờ vòng."""
    nho, _, ho_so = hai_ho_so_nguoc
    ten_cu, phien_ban = (await db.execute(
        select(models.Lead.full_name, models.Lead.version).where(models.Lead.id == nho)
    )).one()
    gui_giua = {
        "khong_kem_phien_ban": {"full_name": ten_cu},
        "phien_ban_vua_toi": {"full_name": "Tên Gửi Giữa", "version": phien_ban + 1},
        "phien_ban_khong_tang": {"full_name": ten_cu, "version": phien_ban},
    }[kieu]
    await db.commit()

    async with mo_phien(3) as (dau, giua, cuoi, chay):
        if kieu == "phien_ban_khong_tang":
            await dau.execute(
                text("UPDATE lead SET full_name = 'Tên Đổi Trước' WHERE id = :ma"), {"ma": nho}
            )
        else:
            await _sua_lead(dau, nho, admin_user, full_name="Tên Đổi Trước")
        luot = []
        for phien, truong in ((giua, gui_giua), (cuoi, {"full_name": "Tên Đổi Sau"})):
            pid = await pid_cua(phien)
            luot.append(chay(_sua_lead_roi_luu(phien, nho, admin_user, **truong)))
            for _ in range(200):
                if await dang_cho(dau, models.Lead, pid):
                    break
                await asyncio.sleep(0.05)
            else:
                raise AssertionError(f"lượt gửi {truong} phải đứng đợi: {luot[-1]}")
        await dau.commit()
        ket_qua = await asyncio.wait_for(asyncio.gather(*luot, return_exceptions=True), 60)

    # Lượt cuối có thể lưu trước lượt giữa; khi ấy lượt giữa bị báo là bản cũ, không phải lỗi khoá.
    assert ket_qua[1] is None and (ket_qua[0] is None or isinstance(ket_qua[0], ConflictError)), ket_qua
    ten_lead, ten_ho_so = (await db.execute(
        select(models.Lead.full_name, models.AdmissionProfile.full_name)
        .join_from(models.Lead, models.AdmissionProfile)
        .where(models.AdmissionProfile.id == ho_so[1])
    )).one()
    assert ten_lead == ten_ho_so and ten_lead in (gui_giua["full_name"], "Tên Đổi Sau")


@pytest.mark.parametrize("ly_do", [
    "khong_gui_ho_ten", "khong_doi_ho_ten", "khong_doi_va_khong_kem_phien_ban", "form_cu",
    "ho_so_da_rut",
])
async def test_sua_lead_khong_ghi_sang_ho_so_thi_khong_cho_ho_so(
    db, hai_ho_so_nguoc, admin_user, ly_do
):
    """Không ghi gì sang hồ sơ thì không phải chờ người đang xét hồ sơ: không gửi họ tên, gửi lại
    nguyên họ tên đang lưu, gửi từ bản cũ (bị từ chối ngay), hoặc hồ sơ đã rút. Riêng đổi HỌ TÊN thì
    giữ mọi hồ sơ bất kể trạng thái để hỏi "có đang giữ chỗ không", nên ca hồ sơ đã rút đổi số điện thoại."""
    nho, _, ho_so = hai_ho_so_nguoc
    ten_cu, phien_ban = (await db.execute(
        select(models.Lead.full_name, models.Lead.version).where(models.Lead.id == nho)
    )).one()
    truong = {"full_name": "Họ Tên Mới", "location": "Nơi ở mới"}
    if ly_do == "khong_gui_ho_ten":
        del truong["full_name"]
    elif ly_do == "khong_doi_ho_ten":
        truong.update(full_name=ten_cu, version=phien_ban)
    elif ly_do == "khong_doi_va_khong_kem_phien_ban":
        truong["full_name"] = ten_cu
    elif ly_do == "form_cu":
        truong["version"] = phien_ban + 1
    else:
        truong = {"phone": "0987654321", "location": "Nơi ở mới"}
        (await db.get(models.AdmissionProfile, ho_so[1])).status = "withdrawn"
    await db.commit()

    async with mo_phien(2) as (xet, sua, chay):
        await xet.execute(_xin_ho_so(ho_so[1]))
        luot = chay(_sua_lead(sua, nho, admin_user, **truong))
        if ly_do == "form_cu":
            with pytest.raises(ConflictError):
                await asyncio.wait_for(luot, 20)
            await sua.rollback()
        else:
            await asyncio.wait_for(luot, 20)
            await sua.commit()

    noi_o = await db.scalar(select(models.Lead.location).where(models.Lead.id == nho))
    assert (noi_o == "Nơi ở mới") == (ly_do != "form_cu")


@pytest.mark.parametrize("sua_o", ["lead", "ho_so"])
async def test_ghi_ho_ten_sang_ben_kia_khong_chan_viec_them_dong_con(
    db, hai_ho_so_nguoc, admin_user, sua_o
):
    """Giữ bên kia ở mức vừa đủ để ghi họ tên: thêm giấy tờ cho hồ sơ, tương tác cho lead vẫn chạy."""
    nho, _, ho_so = hai_ho_so_nguoc
    (await db.get(models.AdmissionProfile, ho_so[1])).status = "draft"
    await db.commit()

    async with mo_phien(2) as (sua, them, _):
        if sua_o == "lead":
            await _sua_lead(sua, nho, admin_user, full_name="Họ Tên Mới")
            ben_kia, xin = ho_so[1], _xin_ho_so
        else:
            await admission_service.update_profile(sua, ho_so[1], {"full_name": "Họ Tên Mới"}, admin_user)
            ben_kia, xin = nho, _xin_lead
        giu_duoc = await them.scalar(xin(ben_kia, read=True, key_share=True, skip_locked=True))
    assert giu_duoc == ben_kia


async def test_sua_lead_giu_nhieu_ho_so_theo_id_tang(db, hai_ho_so_nguoc, admin_user):
    """Lô xét giữ hồ sơ theo id tăng; lead có hai hồ sơ mà lượt sửa giữ ngược lại thì hai bên
    chờ vòng ngay ở hồ sơ. Hồ sơ nhỏ được ghi lại nên nằm sau trên đĩa."""
    nho, _, ho_so = hai_ho_so_nguoc
    ma_nho = ho_so[1]
    ma_lon = await _them_ho_so_nam_truoc(db, nho)
    assert ma_nho < ma_lon
    await db.execute(
        text("UPDATE admission_profile SET citizen_id = '012345000008' WHERE id = :ma"), {"ma": ma_nho}
    )
    await db.commit()

    async with mo_phien(3) as (xet, sua, thu, chay):
        await xet.execute(_xin_ho_so(ma_nho, **DANG_GHI))
        luot = chay(_sua_lead_roi_luu(sua, nho, admin_user, full_name="Họ Tên Mới"))
        await cho_bi_chan(xet, luot, models.AdmissionProfile)
        con_trong = await thu.scalar(_xin_ho_so(ma_lon, skip_locked=True))
        await thu.rollback()
        await xet.rollback()
        await asyncio.wait_for(luot, 20)

    assert con_trong == ma_lon, "đã giữ hồ sơ lớn trong lúc chờ hồ sơ nhỏ"
    ten = await db.scalars(
        select(models.AdmissionProfile.full_name).where(models.AdmissionProfile.lead_id == nho)
    )
    assert ten.all() == ["Họ Tên Mới"] * 2


async def test_lead_co_them_ho_so_trong_luc_cho_thi_nha_lead_roi_moi_cho_tiep(
    db, hai_ho_so_nguoc, admin_user
):
    """Đang chờ hồ sơ năm nay thì lead có thêm hồ sơ năm khác, và hồ sơ ấy cũng đang được xét.
    Lượt sửa phải ghi cả hai, và lần chờ thứ hai cũng không được giữ lead."""
    nho, _, ho_so = hai_ho_so_nguoc
    await db.commit()

    async with mo_phien(4) as (xet, xet_moi, sua, thu, chay):
        await xet.execute(_xin_ho_so(ho_so[1], **DANG_GHI))
        luot = chay(_sua_lead_roi_luu(sua, nho, admin_user, full_name="Họ Tên Mới"))
        await cho_bi_chan(xet, luot, models.AdmissionProfile)
        ma_moi = await _them_ho_so_nam_truoc(xet_moi, nho)
        await xet_moi.commit()
        await xet_moi.execute(_xin_ho_so(ma_moi, **DANG_GHI))
        await xet.commit()
        await cho_bi_chan(xet_moi, luot, models.AdmissionProfile)
        con_trong = await thu.scalar(_xin_lead(nho, skip_locked=True))
        await thu.rollback()
        await xet_moi.commit()
        await asyncio.wait_for(luot, 20)

    assert con_trong == nho, "đã giữ lead trong lúc chờ hồ sơ mới có"
    ten = await db.scalars(
        select(models.AdmissionProfile.full_name).where(models.AdmissionProfile.lead_id == nho)
    )
    assert ten.all() == ["Họ Tên Mới"] * 2


async def test_ho_so_ve_nhap_sau_khi_da_giu_lead_thi_khong_ghi_vao_no(
    db, hai_ho_so_nguoc, admin_user
):
    """Hồ sơ bị từ chối được trả về nháp lúc lượt sửa đã giữ lead, rồi có người xét ngay. Lượt sửa
    chưa giữ hồ sơ ấy nên không được ghi vào: ghi là giữ lead mà đứng chờ hồ sơ. Đổi số điện thoại, vì đổi
    họ tên thì lượt sửa giữ mọi hồ sơ từ đầu, không ai trả về nháp chen vào được."""
    nho, _, ho_so = hai_ho_so_nguoc
    ma_ve_nhap = await _them_ho_so_nam_truoc(db, nho, status="rejected", phone="0911222333")
    await db.commit()
    kiem_that = lead_profile_sync.check_lead_identity_update_allowed

    async with mo_phien(2) as (kia, sua, chay):
        async def tra_ve_nhap_roi_moi_kiem(**kw):
            await kia.execute(
                text("UPDATE admission_profile SET status = 'draft' WHERE id = :ma"), {"ma": ma_ve_nhap}
            )
            await kia.commit()
            await kia.execute(_xin_ho_so(ma_ve_nhap))
            return await kiem_that(**kw)

        with patch(
            "app.services.lead_profile_sync.check_lead_identity_update_allowed", tra_ve_nhap_roi_moi_kiem
        ):
            await asyncio.wait_for(
                chay(_sua_lead_roi_luu(sua, nho, admin_user, phone="0987654321")), 20
            )

    so = dict((await db.execute(
        select(models.AdmissionProfile.id, models.AdmissionProfile.phone)
        .where(models.AdmissionProfile.lead_id == nho)
    )).tuples().all())
    assert so == {ho_so[1]: "0987654321", ma_ve_nhap: "0911222333"}


async def test_sua_lead_ghi_sang_ho_so_theo_gia_tri_doc_duoi_khoa(db, hai_ho_so_nguoc, admin_user):
    """Phiên còn giữ hồ sơ nạp từ trước khi khoá, và một lượt đổi tên khác lưu xong ở giữa: so với
    bản nạp sẵn thì "không đổi gì", bỏ ghi, và hồ sơ mang tên khác lead."""
    nho, _, ho_so = hai_ho_so_nguoc
    ten_cu = await db.scalar(select(models.Lead.full_name).where(models.Lead.id == nho))
    (await db.get(models.AdmissionProfile, ho_so[1])).full_name = ten_cu
    await db.commit()

    async with mo_phien(2) as (kia, sua, _):
        nap_san = await sua.get(models.AdmissionProfile, ho_so[1])
        await _sua_lead_roi_luu(kia, nho, admin_user, full_name="Tên Đổi Trước")
        await _sua_lead_roi_luu(sua, nho, admin_user, full_name=ten_cu)
        assert nap_san.full_name == ten_cu

    ten = (await db.execute(
        select(models.Lead.full_name, models.AdmissionProfile.full_name)
        .join_from(models.Lead, models.AdmissionProfile)
        .where(models.AdmissionProfile.id == ho_so[1])
    )).one()
    assert tuple(ten) == (ten_cu, ten_cu)


@pytest.mark.parametrize("trong_luc_cho, gui, loi", [
    ("ho_so_khac_duoc_duyet", {"phone": "0987654321"}, None),
    ("lead_ngung_tu_van", {"phone": "0987654321"}, BusinessRuleViolation),
    ("so_ay_thanh_so_phu", {"phone": "0987654321"}, ValidationError),
    ("lead_sang_don_vi_khac", {"email": "trung@example.com"}, None),
])
async def test_sua_ho_so_xet_luat_theo_lead_doc_khi_da_giu(
    db, hai_ho_so_nguoc, admin_user, trong_luc_cho, gui, loi
):
    """Trong lúc đợi lead: hồ sơ khác của lead được duyệt, lead ngừng tư vấn, hoặc số sắp ghi vừa
    thành số phụ, thì không được đổi số nữa; lead sang đơn vị khác thì thư trùng ở đơn vị cũ
    không còn là trùng. Xét theo lead đọc từ trước khi đợi thì cả bốn đều sai."""
    nho, lon, ho_so = hai_ho_so_nguoc
    ma_nam_truoc = await _them_ho_so_nam_truoc(db, nho)
    db.add(models.ConsultationStatus(
        id="NGUNG_TU_VAN", name="Ngừng tư vấn", color_code="#000000", is_final=True, phase="consultation",
    ))
    (await db.get(models.Lead, lon)).email = "trung@example.com"
    don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
    db.add(don_vi_khac)
    await db.flush()
    lenh, ma = {
        "ho_so_khac_duoc_duyet": ("admission_profile SET status = 'approved'", ho_so[1]),
        "lead_ngung_tu_van": ("lead SET consultation_status_id = 'NGUNG_TU_VAN'", nho),
        "so_ay_thanh_so_phu": ("lead SET phone2 = '0987654321'", nho),
        "lead_sang_don_vi_khac": (f"lead SET unit_id = {don_vi_khac.id}", nho),
    }[trong_luc_cho]
    [(truong, moi)] = gui.items()
    cot = select(getattr(models.Lead, truong)).where(models.Lead.id == nho)
    cu = await db.scalar(cot)
    await db.commit()

    async with mo_phien(2) as (kia, sua, chay):
        await kia.execute(_xin_lead(nho, **DANG_GHI))
        await kia.execute(text(f"UPDATE {lenh} WHERE id = :ma"), {"ma": ma})
        luot = chay(_sua_ho_so_roi_luu(sua, ma_nam_truoc, admin_user, **gui))
        await cho_bi_chan(kia, luot, models.Lead)
        await kia.commit()
        if loi:
            with pytest.raises(loi):
                await asyncio.wait_for(luot, 20)
        else:
            await asyncio.wait_for(luot, 20)

    assert await db.scalar(cot) == (moi if trong_luc_cho == "lead_sang_don_vi_khac" else cu)


LEAD_GOC = {"full_name": "Referred Lead 1", "phone": "0922000001", "email": "goc@example.com"}


@pytest.mark.parametrize("gui_truoc, gui_sau, cac_lan_ghi", [
    pytest.param(
        {"full_name": "Tên Trước"}, {"full_name": "Tên Sau"},
        [{"full_name": "Tên Trước"}, {"full_name": "Tên Sau"}], id="khac_ten",
    ),
    pytest.param(
        {"full_name": "Tên Mới"}, {"full_name": "Tên Mới"}, [{"full_name": "Tên Mới"}], id="cung_ten",
    ),
    pytest.param(
        {"phone": "0987654321"}, {"phone": "+84 987 654 321"}, [{"phone": "0987654321"}], id="cung_so",
    ),
    pytest.param(
        {"email": "moi@example.com"}, {"email": "Moi@Example.com"}, [{"email": "moi@example.com"}],
        id="cung_thu",
    ),
    pytest.param(
        {"phone": "0987654321"}, {**LEAD_GOC, "full_name": "Tên Sau"},
        [{"phone": "0987654321"}, {"full_name": "Tên Sau"}], id="gui_kem_so_cu",
    ),
    pytest.param(
        {"email": "moi@example.com"}, {**LEAD_GOC, "full_name": "Tên Sau"},
        [{"email": "moi@example.com"}, {"full_name": "Tên Sau"}], id="gui_kem_thu_cu",
    ),
    pytest.param(
        {"full_name": "Tên Trước"}, {**LEAD_GOC, "email": "moi@example.com"},
        [{"full_name": "Tên Trước"}, {"email": "moi@example.com"}], id="gui_kem_ten_cu",
    ),
    pytest.param(
        {"phone": "0987654321"}, {"full_name": "Tên Sau", "phone": "0987654321"},
        [{"phone": "0987654321"}, {"full_name": "Tên Sau"}], id="trung_mot_phan",
    ),
])
async def test_hai_ho_so_khac_nam_cung_sua_thi_chi_ghi_phan_lead_con_khac(
    db, hai_ho_so_nhap, admin_user, gui_truoc, gui_sau, cac_lan_ghi
):
    """Form sửa lead dựa vào số phiên bản để biết mình đã cũ: hai lượt ghi mà ra cùng một số thì
    form mở ở giữa đè mất lượt sau, còn không ghi gì mà vẫn tăng số thì form ấy bị từ chối oan.
    Trường gửi kèm đúng như lead đang có thì không được đè giá trị người khác vừa lưu."""
    lead_id, nam_nay, nam_truoc = hai_ho_so_nhap
    phien_ban = await db.scalar(select(models.Lead.version).where(models.Lead.id == lead_id))
    bang_so = select(models.LeadPhoneIdentity.id, models.LeadPhoneIdentity.phone_normalized).where(
        models.LeadPhoneIdentity.lead_id == lead_id
    )
    await db.commit()

    async with mo_phien(2) as (truoc, sau, chay):
        await admission_service.update_profile(truoc, nam_nay, gui_truoc, admin_user)
        luot = chay(admission_service.update_profile(sau, nam_truoc, gui_sau, admin_user))
        await cho_bi_chan(truoc, luot, models.Lead)
        await truoc.commit()
        await asyncio.wait_for(luot, 20)
        so_luot_truoc_ghi = (await truoc.execute(bang_so)).all()
        await sau.commit()

    da_luu, nhat_ky = {**LEAD_GOC, "version": phien_ban}, []
    for ghi in cac_lan_ghi:
        nhat_ky.append({t: {"old": da_luu[t], "new": moi} for t, moi in ghi.items()})
        da_luu.update(ghi, version=da_luu["version"] + 1)
    lead = (await db.execute(
        select(models.Lead.full_name, models.Lead.phone, models.Lead.email, models.Lead.version)
        .where(models.Lead.id == lead_id)
    )).one()
    assert lead._asdict() == da_luu
    assert nhat_ky == (await db.scalars(
        select(models.EntityAuditLog.changes)
        .where(models.EntityAuditLog.entity_type == "Lead", models.EntityAuditLog.entity_id == lead_id)
        .order_by(models.EntityAuditLog.id)
    )).all()
    assert (await db.execute(bang_so)).all() == so_luot_truoc_ghi


@pytest.mark.parametrize("ghi", ["sua_ho_so", "sua_lead"])
async def test_hai_luot_cung_dung_cho_lead_thi_khong_cho_vong(db, hai_ho_so_nhap, admin_user, ghi):
    """Hai lượt cùng đứng chờ lead rồi được thả một lúc. Giữ lead ở mức mà nhiều bên cùng giữ được
    thì cả hai cùng qua, rồi chờ nhau lúc ghi. Đổi nơi ở của lead không đụng tới hồ sơ, nên hai lượt
    sửa lead gặp nhau ở chính lead chứ không xếp hàng từ khoá hồ sơ."""
    lead_id, *ho_so = hai_ho_so_nhap

    def mot_luot(phien, ma):
        if ghi == "sua_lead":
            return _sua_lead_roi_luu(phien, lead_id, admin_user, location=f"Nơi ở {ma}")
        return _sua_ho_so_roi_luu(phien, ma, admin_user, full_name=f"Tên Ở Hồ Sơ {ma}")

    phien_ban = await db.scalar(select(models.Lead.version).where(models.Lead.id == lead_id))
    await db.commit()

    async with mo_phien(3) as (giu, mot, hai, chay):
        await giu.execute(_xin_lead(lead_id, **DANG_GHI))
        luot = []
        for phien, ma in zip((mot, hai), ho_so):
            pid = await pid_cua(phien)
            luot.append(chay(mot_luot(phien, ma)))
            await cho_bi_chan(giu, luot[-1], models.Lead, pid)
        await giu.rollback()
        await asyncio.wait_for(asyncio.gather(*luot), 60)

    assert phien_ban + 2 == await db.scalar(
        select(models.Lead.version).where(models.Lead.id == lead_id)
    )


async def test_sua_ho_so_gui_kem_dinh_danh_khong_doi_thi_khong_cho_lead(db, hai_ho_so_nhap, admin_user):
    """Form hồ sơ luôn gửi kèm họ tên, số và thư. Không đổi trường nào trong đó thì không có gì để
    ghi xuống lead, nên không được đứng đợi người đang giữ lead."""
    lead_id, nam_nay, _ = hai_ho_so_nhap
    await db.commit()

    async with mo_phien(2) as (giu, sua, chay):
        await giu.execute(_xin_lead(lead_id))
        await asyncio.wait_for(chay(
            _sua_ho_so_roi_luu(sua, nam_nay, admin_user, place_of_birth="Nơi khác", **LEAD_GOC)
        ), 20)
    da_luu = await db.scalar(
        select(models.AdmissionProfile.place_of_birth).where(models.AdmissionProfile.id == nam_nay)
    )
    assert da_luu == "Nơi khác"


async def test_sua_so_dien_thoai_o_ho_so_giu_lead_truoc_bang_so(db, hai_ho_so_nguoc, admin_user):
    """Sửa lead giữ lead rồi mới ghi bảng số điện thoại. Sửa hồ sơ cũng đẩy số xuống lead, nên
    phải đi cùng chiều."""
    nho, _, ho_so = hai_ho_so_nguoc
    (await db.get(models.AdmissionProfile, ho_so[1])).status = "draft"
    so = models.LeadPhoneIdentity(lead_id=nho, phone_normalized="0922000001", slot="phone")
    db.add(so)
    await db.flush()
    ma_so = so.id
    await db.commit()

    async with mo_phien(3) as (giu, sua, thu, chay):
        await giu.execute(_xin_lead(nho, **DANG_GHI))
        luot = chay(admission_service.update_profile(
            sua, ho_so[1], {"phone": "0987654321"}, admin_user
        ))
        await cho_bi_chan(giu, luot, models.Lead)
        con_trong = await thu.scalar(
            select(models.LeadPhoneIdentity.id).where(models.LeadPhoneIdentity.id == ma_so)
            .with_for_update(skip_locked=True)
        )
        await thu.rollback()
        await giu.rollback()
        await asyncio.wait_for(luot, 20)
        await sua.commit()

    assert con_trong == ma_so, "đã ghi bảng số điện thoại trong lúc chờ lead"
    dang_dung = await db.scalars(
        select(models.LeadPhoneIdentity.phone_normalized).where(models.LeadPhoneIdentity.lead_id == nho)
    )
    assert dang_dung.all() == ["0987654321"]


@pytest.mark.parametrize("lenh", ["lo_giao_lead", "lo_giao_ho_so"])
async def test_lo_giao_vuong_vong_o_buoc_khoa_truoc(
    db, hai_ho_so_nguoc, officer_user_2, admin_user, lenh
):
    """Lô giao lead có điểm lưu cho từng lead nên giao tiếp được; lô giao hồ sơ thì không, nên
    báo thử lại và không ghi gì. Không lô nào được trả lỗi hệ thống."""
    nho, lon, ho_so = hai_ho_so_nguoc
    officer_id = officer_user_2.id
    cu = await db.scalar(select(models.Lead.assigned_officer_id).where(models.Lead.id == nho))
    assert cu != officer_id
    await db.commit()

    async with mo_phien(2) as (kia, lo, chay):
        await _dat_tran(kia, CON_LAI)
        await _dat_tran(lo, BI_HUY)
        await kia.execute(select(models.Lead.id).where(models.Lead.id == lon).with_for_update())
        luot_lo = chay(
            lead_service.bulk_assign_leads(lo, [lon, nho], officer_id, admin_user)
            if lenh == "lo_giao_lead"
            else admission_service.bulk_assign(lo, ho_so, officer_id, admin_user)
        )
        await cho_bi_chan(kia, luot_lo, models.Lead)
        await asyncio.wait_for(chay(kia.execute(
            select(models.Lead.id).where(models.Lead.id == nho).with_for_update()
        )), 60)
        await kia.rollback()
        if lenh == "lo_giao_lead":
            ket_qua, _ = await asyncio.wait_for(luot_lo, 60)
            assert ket_qua["errors"] == []
            await lo.commit()
        else:
            with pytest.raises(ConflictError):
                await asyncio.wait_for(luot_lo, 60)
            await lo.rollback()

    nguoi_giu = await db.scalars(
        select(models.Lead.assigned_officer_id).where(models.Lead.id.in_([nho, lon]))
    )
    assert nguoi_giu.all() == [officer_id if lenh == "lo_giao_lead" else cu] * 2


@pytest.mark.parametrize("luc_cho", ["huy_hen", "luot_khac_da_nhac", "doi_gio", "giao_nguoi_khac"])
async def test_nhac_hen_khoa_lead_truoc_luot_tu_van(
    db, seeded_lead, seeded_dependencies, officer_user, officer_user_2, luc_cho
):
    """Tác vụ nhắc hẹn đi cùng chiều với sửa / xoá lượt tư vấn và xoá lead. Trong lúc tác vụ
    đứng chờ mà hẹn bị huỷ, bị dời, hoặc lượt quét trước đã nhắc rồi thì không nhắc nữa; lead
    đổi người thì nhắc người mới. Câu đọc lại phải mang được mọi id đã khoá: vượt số tham số
    của một câu là cả lượt quét không nhắc ai."""
    hen = models.Consultation(
        lead_id=seeded_lead.id, officer_id=officer_user.id, method="phone", notes="hẹn gọi lại",
        consultation_status_id=seeded_dependencies["initial_status_id"],
        scheduled_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db.add(hen)
    await db.flush()
    lead_id, hen_id, nguoi_moi = seeded_lead.id, hen.id, officer_user_2.id
    await db.commit()

    gui = AsyncMock(return_value=([], AsyncMock()))
    khoa_that = LeadRepository.lock_leads_in_id_order

    async def khoa_rat_nhieu(repo, lead_ids, **kw):
        return await khoa_that(repo, lead_ids, **kw) + list(range(10**8, 10**8 + QUA_THAM_SO))

    with (
        patch("app.services.notification_dispatcher.dispatch", gui),
        patch("app.tasks.notification_tasks._emit_lead_updated", AsyncMock()),
        patch.object(LeadRepository, "lock_leads_in_id_order", khoa_rat_nhieu),
    ):
        async with mo_phien(2) as (giu, thu, chay):
            await giu.execute(
                select(models.Lead.id).where(models.Lead.id == lead_id).with_for_update()
            )
            luot = chay(asyncio.to_thread(check_consultation_reminders_task.run))
            await cho_bi_chan(giu, luot, models.Lead)
            con_trong = await thu.scalar(
                select(models.Consultation.id)
                .where(models.Consultation.id == hen_id).with_for_update(skip_locked=True)
            )
            await thu.rollback()
            doi_hen = {
                "huy_hen": "deleted_at = now()",
                "luot_khac_da_nhac": "reminder_sent = true",
                "doi_gio": "scheduled_at = scheduled_at + interval '1 day'",
            }.get(luc_cho)
            if doi_hen:
                await giu.execute(
                    text(f"UPDATE consultation SET {doi_hen} WHERE id = :ma"), {"ma": hen_id}
                )
            else:
                await giu.execute(
                    text("UPDATE lead SET assigned_officer_id = :nguoi WHERE id = :ma"),
                    {"nguoi": nguoi_moi, "ma": lead_id},
                )
            await giu.commit()
            ket_qua = await asyncio.wait_for(luot, 60)

    assert con_trong == hen_id, "đã giữ lượt tư vấn trong lúc chờ lead"
    assert ket_qua["failed"] == 0
    da_nhac = [goi.kwargs["payload"]["officer_id"] for goi in gui.await_args_list]
    assert da_nhac == ([] if doi_hen else [nguoi_moi])


async def test_nhac_hen_khong_dong_toi_lead_chua_giu(
    db, referred_leads, seeded_dependencies, officer_user
):
    """Hẹn của lead khác được dời vào khung giờ nhắc đúng lúc tác vụ đứng chờ: tác vụ chưa giữ
    lead ấy nên để lượt quét sau nhắc."""
    da_giu, lead_khac = referred_leads[0].id, referred_leads[1].id
    bay_gio = datetime.now(timezone.utc)
    hen = [
        models.Consultation(
            lead_id=lead_id, officer_id=officer_user.id, method="phone", notes="hẹn gọi lại",
            consultation_status_id=seeded_dependencies["initial_status_id"], scheduled_at=luc,
        )
        for lead_id, luc in (
            (da_giu, bay_gio + timedelta(minutes=5)), (lead_khac, bay_gio + timedelta(days=1)),
        )
    ]
    db.add_all(hen)
    await db.flush()
    ma_hen = [h.id for h in hen]
    await db.commit()

    with (
        patch("app.services.notification_dispatcher.dispatch", AsyncMock(return_value=([], AsyncMock()))),
        patch("app.tasks.notification_tasks._emit_lead_updated", AsyncMock()),
    ):
        async with mo_phien(1) as (giu, chay):
            await giu.execute(
                select(models.Lead.id).where(models.Lead.id == da_giu).with_for_update()
            )
            luot = chay(asyncio.to_thread(check_consultation_reminders_task.run))
            await cho_bi_chan(giu, luot, models.Lead)
            await giu.execute(
                text("UPDATE consultation SET scheduled_at = :luc WHERE id = :ma"),
                {"luc": bay_gio + timedelta(minutes=5), "ma": ma_hen[1]},
            )
            await giu.commit()
            await asyncio.wait_for(luot, 60)

    da_nhac = (await db.execute(
        select(models.Consultation.reminder_sent)
        .where(models.Consultation.id.in_(ma_hen)).order_by(models.Consultation.id)
    )).scalars().all()
    assert da_nhac == [True, False]


async def test_het_han_ctv_ghi_lead_theo_id_tang(db, referred_leads, active_collaborator):
    nho, lon = referred_leads[0].id, referred_leads[1].id
    for lead_id in (lon, nho):
        db.add(models.LeadClaim(
            collaborator_id=active_collaborator.id, lead_id=lead_id, status="approved",
            reviewed_at=datetime.now(timezone.utc) - timedelta(days=100),
        ))
        await db.flush()
    await db.commit()

    with patch("app.services.notification_dispatcher.safe_dispatch", AsyncMock()):
        async with mo_phien(2) as (giu, thu, chay):
            await giu.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
            luot = chay(asyncio.to_thread(check_ctv_attribution_expiry_task.run))
            await cho_bi_chan(giu, luot, models.Lead)
            con_trong = await thu.scalar(
                select(models.Lead.id).where(models.Lead.id == lon).with_for_update(skip_locked=True)
            )
            await thu.rollback()
            await giu.rollback()
            await asyncio.wait_for(luot, 60)

    assert con_trong == lon, "đã giữ lead lớn trong lúc chờ lead nhỏ"
    con_ctv = await db.scalar(
        select(func.count()).select_from(models.Lead)
        .where(models.Lead.id.in_([nho, lon]), models.Lead.referrer_id.is_not(None))
    )
    assert con_ctv == 0


async def test_xoa_lead_khoa_lead_truoc_luot_tu_van(db, seeded_lead, officer_user, admin_user):
    """Sửa / xoá lượt tư vấn giữ lead rồi mới chạm lượt tư vấn; xoá lead phải đi cùng chiều."""
    luot_tu_van = models.Consultation(
        lead_id=seeded_lead.id, officer_id=officer_user.id, method="phone", notes="gọi lần đầu"
    )
    db.add(luot_tu_van)
    await db.flush()
    lead_id, tu_van_id = seeded_lead.id, luot_tu_van.id
    await db.commit()

    async with mo_phien(3) as (giu, phien, thu, chay):
        await giu.execute(select(models.Lead.id).where(models.Lead.id == lead_id).with_for_update())
        luot = chay(lead_service.delete_lead(phien, lead_id, admin_user))
        await cho_bi_chan(giu, luot, models.Lead)
        con_trong = await thu.scalar(
            select(models.Consultation.id)
            .where(models.Consultation.id == tu_van_id)
            .with_for_update(skip_locked=True)
        )
        await thu.rollback()
        await giu.rollback()
        await luot
        await phien.commit()

    assert con_trong == tu_van_id, "đã giữ lượt tư vấn trong lúc chờ lead"
    assert await db.scalar(
        select(func.count()).select_from(models.Consultation)
        .where(models.Consultation.id == tu_van_id, models.Consultation.deleted_at.is_not(None))
    ) == 1


async def test_so_lead_vuot_so_tham_so_cua_mot_cau(
    db, seeded_dependencies, referred_leads, active_collaborator, officer_user, officer_user_2
):
    """Danh sách id do người dùng gửi, và số lead của một cộng tác viên, đều không có trần."""
    mau = referred_leads[0]
    cot = ", ".join(
        f'"{c.name}"' for c in models.Lead.__table__.columns if c.name not in ("id", "phone", "email")
    )
    await db.execute(
        text(
            f"INSERT INTO lead (phone, {cot}) SELECT '08' || lpad(g::text, 8, '0'), {cot}"
            " FROM lead, generate_series(1, :so) g WHERE id = :mau"
        ),
        {"so": QUA_THAM_SO, "mau": mau.id},
    )
    tat_ca = (await db.scalars(select(models.Lead.id).order_by(models.Lead.id))).all()
    assert len(tat_ca) > QUA_THAM_SO

    repo = LeadRepository(db)
    assert await repo.lock_leads_in_id_order(tat_ca[::-1]) == tat_ca
    da_chuyen = await repo.reassign_unprocessed_leads(
        referrer_id=active_collaborator.id, from_officer_id=officer_user.id,
        to_officer_id=officer_user_2.id, only_unit_id=seeded_dependencies["unit_id"],
        only_statuses={"new"},
    )
    assert da_chuyen == QUA_THAM_SO + 3


@pytest.mark.parametrize("vai", ["admin", "manager"])
async def test_id_ngoai_cot_so_nguyen_chi_hong_muc_ay(
    db, seeded_lead, officer_user_2, admin_user, manager_user, vai
):
    lead_id, qua_lon = seeded_lead.id, 2**31
    ket_qua, _ = await lead_service.bulk_assign_leads(
        db, [qua_lon, lead_id], officer_user_2.id, admin_user if vai == "admin" else manager_user
    )
    assert ket_qua["assigned_lead_ids"] == [lead_id]
    assert [loi["lead_id"] for loi in ket_qua["errors"]] == [qua_lon]


async def test_quan_ly_giao_lo_khong_khoa_lead_ngoai_pham_vi(
    db, referred_leads, officer_user_2, manager_user
):
    """Lead của đơn vị khác bị từ chối riêng, và lượt giao không đứng chờ khoá của nó."""
    don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
    db.add(don_vi_khac)
    await db.flush()
    trong, ngoai = referred_leads[0].id, referred_leads[1].id
    referred_leads[1].unit_id = don_vi_khac.id
    await db.commit()

    async with mo_phien(2) as (giu, phien, _):
        await giu.execute(select(models.Lead.id).where(models.Lead.id == ngoai).with_for_update())
        ket_qua, _ = await asyncio.wait_for(
            lead_service.bulk_assign_leads(phien, [ngoai, trong], officer_user_2.id, manager_user),
            timeout=20,
        )
        await phien.commit()
        await giu.rollback()

    assert ket_qua["assigned_lead_ids"] == [trong]
    assert [loi["lead_id"] for loi in ket_qua["errors"]] == [ngoai]
    assert "không thuộc đơn vị" in ket_qua["errors"][0]["error"]


@pytest.mark.parametrize("buoc_khoa_truoc", ["giu_duoc", "bi_huy"])
async def test_lead_chuyen_don_vi_trong_luc_lo_giao_dang_cho(
    db, referred_leads, officer_user_2, manager_user, buoc_khoa_truoc
):
    """Lead ra khỏi phạm vi đúng lúc lô đứng chờ nó: báo như mọi lead ngoài phạm vi, không nói
    lead đang ở đơn vị nào."""
    don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
    db.add(don_vi_khac)
    await db.flush()
    o_lai, chuyen_di, sang = referred_leads[0].id, referred_leads[1].id, don_vi_khac.id
    await db.commit()

    async def khoa_truoc(phien, khoa):
        return await lock_ahead(phien, khoa) if buoc_khoa_truoc == "giu_duoc" else None

    with patch("app.services.lead_service.lock_ahead", khoa_truoc):
        async with mo_phien(2) as (giu, phien, chay):
            await giu.execute(
                text("UPDATE lead SET unit_id = :sang WHERE id = :ma"), {"sang": sang, "ma": chuyen_di}
            )
            luot = chay(lead_service.bulk_assign_leads(
                phien, [chuyen_di, o_lai], officer_user_2.id, manager_user
            ))
            await cho_bi_chan(giu, luot, models.Lead)
            await giu.commit()
            ket_qua, _ = await asyncio.wait_for(luot, 20)
            await phien.commit()

    assert ket_qua["assigned_lead_ids"] == [o_lai]
    assert ket_qua["errors"] == [
        {"lead_id": chuyen_di, "error": "Lead không thuộc đơn vị của bạn."}
    ]


@pytest.mark.parametrize("buoc_khoa_truoc", ["giu_duoc", "bi_huy"])
async def test_lead_chuyen_den_sau_khi_lo_giao_bat_dau_van_bi_tu_choi(
    db, referred_leads, officer_user_2, manager_user, buoc_khoa_truoc
):
    """Phạm vi chốt ở đầu lô: lead lúc bấm còn ở đơn vị khác thì không được giao, dù nó vừa
    chuyển đến trước khi lô kịp khoá."""
    don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
    db.add(don_vi_khac)
    await db.flush()
    o_lai, chuyen_den, ve = referred_leads[0].id, referred_leads[1].id, manager_user.unit_id
    referred_leads[1].unit_id = don_vi_khac.id
    await db.commit()

    async with mo_phien(2) as (kia, phien, _):
        async def khoa_truoc(phien_lo, khoa):
            await kia.execute(
                text("UPDATE lead SET unit_id = :ve WHERE id = :ma"), {"ve": ve, "ma": chuyen_den}
            )
            await kia.commit()
            return await lock_ahead(phien_lo, khoa) if buoc_khoa_truoc == "giu_duoc" else None

        with patch("app.services.lead_service.lock_ahead", khoa_truoc):
            ket_qua, _ = await lead_service.bulk_assign_leads(
                phien, [chuyen_den, o_lai], officer_user_2.id, manager_user
            )
        await phien.commit()

    assert ket_qua["assigned_lead_ids"] == [o_lai]
    assert ket_qua["errors"] == [
        {"lead_id": chuyen_den, "error": "Lead không thuộc đơn vị của bạn."}
    ]


@pytest.mark.parametrize("buoc_khoa_truoc", ["giu_duoc", "bi_huy"])
async def test_lead_roi_don_vi_roi_ve_lai_trong_luc_lo_giao_chay_thi_van_duoc_giao(
    db, referred_leads, officer_user_2, manager_user, buoc_khoa_truoc
):
    """Lead vừa rời đơn vị, và lượt đưa nó về lại chưa lưu: lô phải đợi lượt ấy rồi mới xét. Xét
    theo đơn vị nhìn thấy khi chưa giữ được lead thì từ chối nhầm."""
    don_vi_khac = models.OrganizationUnit(name="Đơn vị khác", type="department")
    db.add(don_vi_khac)
    await db.flush()
    lead_id, nha, khac = referred_leads[0].id, manager_user.unit_id, don_vi_khac.id
    officer_id = officer_user_2.id
    await db.commit()

    async with mo_phien(2) as (kia, phien, chay):
        dang_ve = asyncio.Event()

        async def khoa_truoc(phien_lo, khoa):
            doi_don_vi = text("UPDATE lead SET unit_id = :don_vi WHERE id = :ma")
            await kia.execute(doi_don_vi, {"don_vi": khac, "ma": lead_id})
            await kia.commit()
            await kia.execute(doi_don_vi, {"don_vi": nha, "ma": lead_id})
            dang_ve.set()
            return await lock_ahead(phien_lo, khoa) if buoc_khoa_truoc == "giu_duoc" else None

        with patch("app.services.lead_service.lock_ahead", khoa_truoc):
            luot = chay(lead_service.bulk_assign_leads(phien, [lead_id], officer_id, manager_user))
            await asyncio.wait_for(dang_ve.wait(), 20)
            await cho_bi_chan(kia, luot, models.Lead)
            await kia.commit()
            ket_qua, _ = await asyncio.wait_for(luot, 20)
        await phien.commit()

    assert (ket_qua["assigned_lead_ids"], ket_qua["errors"]) == ([lead_id], [])
    assert officer_id == await db.scalar(
        select(models.Lead.assigned_officer_id).where(models.Lead.id == lead_id)
    )


async def test_lo_giao_tu_khoa_tung_lead_ma_vuong_vong_thi_chi_hong_lead_ay(
    db, referred_leads, officer_user_2, admin_user
):
    """Bước khoá trước đã bị huỷ, nên từng lead tự khoá. Vướng vòng lần nữa thì chỉ lead ấy hỏng,
    lead đã giao trước nó vẫn được lưu."""
    nho, lon = referred_leads[0].id, referred_leads[1].id
    officer_id = officer_user_2.id
    await db.commit()

    with patch("app.services.lead_service.lock_ahead", AsyncMock(return_value=None)):
        async with mo_phien(2) as (kia, lo, chay):
            await _dat_tran(kia, CON_LAI)
            await _dat_tran(lo, BI_HUY)
            await kia.execute(select(models.Lead.id).where(models.Lead.id == lon).with_for_update())
            luot_lo = chay(lead_service.bulk_assign_leads(lo, [nho, lon], officer_id, admin_user))
            await cho_bi_chan(kia, luot_lo, models.Lead)
            luot_kia = chay(kia.execute(
                select(models.Lead.id).where(models.Lead.id == nho).with_for_update()
            ))
            ket_qua, _ = await asyncio.wait_for(luot_lo, 60)
            await lo.commit()
            await luot_kia
            await kia.rollback()

    assert ket_qua["assigned_lead_ids"] == [nho]
    assert [loi["lead_id"] for loi in ket_qua["errors"]] == [lon]
    nguoi_giu = await db.scalars(
        select(models.Lead.id).where(models.Lead.assigned_officer_id == officer_id)
    )
    assert nguoi_giu.all() == [nho]
