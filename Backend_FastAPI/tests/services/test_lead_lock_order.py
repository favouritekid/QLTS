# tests/services/test_lead_lock_order.py
"""Thứ tự khoá của các đường ghi NHIỀU lead.

Hồ sơ → lead → cán bộ, và nhiều lead thì theo id lead tăng. Khác thứ tự thì hai lô chồng
nhau đứng chờ vòng, và PostgreSQL huỷ một bên. Mỗi ca chạy đúng hàm nghiệp vụ trên nhiều
phiên CSDL thật.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app import models
from app.core.admission_event_mapping import validate_projection
from app.repositories.lead_repository import LeadRepository
from app.schemas.collaborator import CollaboratorUpdate
from app.services import admission_service, collaborator_service, lead_service
from tests._cho_khoa import cho_bi_chan, mo_phien, pid_cua

pytestmark = pytest.mark.asyncio

QUA_THAM_SO = 33_000  # một câu SQL chỉ mang được 32.767 tham số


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


@pytest.mark.parametrize("lenh_kia", ["giao_rieng", "doi_quan_ly_ctv"])
async def test_lo_giao_va_lenh_khac_cho_cung_can_bo_khong_cho_vong(
    db, seeded_lead, referred_leads, active_collaborator, officer_user_2, admin_user, lenh_kia
):
    """Lô [A, B] và một lệnh chỉ chạm B cùng dồn về cán bộ X. Lô xếp hàng ở dòng X trước:
    nếu lúc ấy nó mới giữ A thì lệnh kia đã kịp giữ B rồi xếp sau, X vừa nhả là hai bên
    chờ nhau."""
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
        await cho_bi_chan(chan, luot_lo)
        pid_kia = await pid_cua(kia)
        luot_kia = chay(
            lead_service.assign_lead_manually(kia, lead_b, x_id, admin_user)
            if lenh_kia == "giao_rieng"
            else _doi_quan_ly_ctv(kia, collaborator_id, x_id)
        )
        await cho_bi_chan(chan, luot_kia, pid_kia)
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
        await cho_bi_chan(giu, luot_giao)
        pid_xet = await pid_cua(xet)
        luot_xet = chay(_lo_xet(lenh, xet, ho_so, admin_user))
        await cho_bi_chan(giu, luot_xet, pid_xet)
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
    lớn hơn."""
    nho, lon, ho_so = hai_ho_so_nguoc
    officer_id, giai_doan = officer_user_2.id, "stg02"
    await db.commit()

    async with mo_phien(3) as (giu, phien, thu, chay):
        await giu.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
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
        await cho_bi_chan(giu, luot)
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
        await giu.execute(
            select(models.AdmissionProfile.id)
            .where(models.AdmissionProfile.id == ho_so[1]).with_for_update()
        )
        luot = chay(_lo_xet(lenh, phien, ho_so, admin_user))
        await cho_bi_chan(giu, luot)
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
        await cho_bi_chan(giu, luot)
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


async def test_id_ngoai_cot_so_nguyen_chi_hong_muc_ay(db, seeded_lead, officer_user_2, admin_user):
    lead_id, qua_lon = seeded_lead.id, 2**31
    ket_qua, _ = await lead_service.bulk_assign_leads(
        db, [qua_lon, lead_id], officer_user_2.id, admin_user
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
