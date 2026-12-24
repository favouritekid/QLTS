# tests/services/test_lead_lock_order.py
"""Thứ tự khoá của các đường giao lead.

Mọi đường đi lead → cán bộ, và đường nào giữ NHIỀU lead thì khoá hết theo id tăng trước
khi chạm dòng cán bộ. Sai một trong hai thì hai lệnh giao chồng nhau đứng chờ vòng, và
PostgreSQL huỷ một bên. Mỗi ca chạy đúng hàm nghiệp vụ trên nhiều phiên CSDL thật.
"""
import asyncio

import pytest
from sqlalchemy import select, text

from app import models
from app.database import AsyncSessionLocal
from app.schemas.collaborator import CollaboratorUpdate
from app.services import admission_service, collaborator_service, lead_service

pytestmark = pytest.mark.asyncio


async def _cho_so_luot_bi_chan(session, so_luot: int) -> None:
    for _ in range(200):
        dang_cho = await session.scalar(
            text("SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted")
        )
        if dang_cho == so_luot:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"phải có đúng {so_luot} lượt đứng đợi khoá, đang có {dang_cho}")


async def _doi_quan_ly_ctv(phien, collaborator_id: int, officer_id: int) -> None:
    await collaborator_service.update_collaborator(
        phien,
        await phien.get(models.Collaborator, collaborator_id),
        CollaboratorUpdate(managed_by_officer_id=officer_id),
    )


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

    async with AsyncSessionLocal() as chan, AsyncSessionLocal() as lo, AsyncSessionLocal() as kia:
        await chan.execute(
            select(models.User.id).where(models.User.id == x_id).with_for_update(key_share=True)
        )
        luot_lo = asyncio.create_task(
            lead_service.bulk_assign_leads(lo, [lead_a, lead_b], x_id, admin_user)
        )
        await _cho_so_luot_bi_chan(chan, 1)
        luot_kia = asyncio.create_task(
            lead_service.assign_lead_manually(kia, lead_b, x_id, admin_user)
            if lenh_kia == "giao_rieng"
            else _doi_quan_ly_ctv(kia, collaborator_id, x_id)
        )
        await _cho_so_luot_bi_chan(chan, 2)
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


@pytest.mark.parametrize("duong", ["lo_giao_lead", "lo_giao_ho_so", "doi_quan_ly_ctv"])
async def test_giu_nhieu_lead_thi_khoa_theo_id_tang(
    db, referred_leads, active_collaborator, officer_user_2, admin_user, duong
):
    """Lead nhỏ nhất đang bị giữ thì lượt này phải đứng chờ ở đó khi CHƯA giữ lead nào
    lớn hơn."""
    lead_nho, lead_lon = referred_leads[0], referred_leads[1]
    nho, lon, officer_id = lead_nho.id, lead_lon.id, officer_user_2.id
    assert nho < lon
    # Hồ sơ của lead lớn tạo trước ⇒ thứ tự id hồ sơ ngược thứ tự id lead.
    ho_so = [
        models.AdmissionProfile(
            lead_id=lead_id, status="submitted", citizen_id=f"01234500000{so}",
            academic_year=2026, version=1, applied_rules={},
        )
        for so, lead_id in enumerate((lon, nho))
    ]
    for profile in ho_so:
        db.add(profile)
        await db.flush()
    assert ho_so[0].id < ho_so[1].id
    # Ghi lại lead nhỏ qua một cột có chỉ mục ⇒ bản ghi của nó nằm sau lead lớn trên đĩa,
    # nên câu khoá không xếp thứ tự sẽ gặp lead lớn trước.
    lead_nho.phone2 = "0922999001"
    await db.commit()

    async with AsyncSessionLocal() as giu, AsyncSessionLocal() as phien, AsyncSessionLocal() as thu:
        await giu.execute(select(models.Lead.id).where(models.Lead.id == nho).with_for_update())
        luot = asyncio.create_task({
            "lo_giao_lead": lambda: lead_service.bulk_assign_leads(
                phien, [lon, nho], officer_id, admin_user
            ),
            "lo_giao_ho_so": lambda: admission_service.bulk_assign(
                phien, [profile.id for profile in ho_so], officer_id, admin_user
            ),
            "doi_quan_ly_ctv": lambda: _doi_quan_ly_ctv(
                phien, active_collaborator.id, officer_id
            ),
        }[duong]())
        await _cho_so_luot_bi_chan(giu, 1)
        con_trong = await thu.scalar(
            select(models.Lead.id).where(models.Lead.id == lon).with_for_update(skip_locked=True)
        )
        await thu.rollback()
        await giu.rollback()
        await luot
        await phien.commit()

    assert con_trong == lon, "đã giữ lead lớn trong lúc chờ lead nhỏ"
    nguoi_giu = await db.scalars(
        select(models.Lead.assigned_officer_id).where(models.Lead.id.in_([nho, lon]))
    )
    assert nguoi_giu.all() == [officer_id, officer_id]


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

    async with AsyncSessionLocal() as giu, AsyncSessionLocal() as phien:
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
