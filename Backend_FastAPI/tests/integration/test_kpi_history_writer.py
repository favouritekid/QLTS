# -*- coding: utf-8 -*-
"""Bộ ghi sổ người phụ trách: mọi đường đổi người đều có dòng, gọi qua ĐÚNG hàm của ứng dụng.

Bảy đường đầu là các đường KHÔNG ghi ``assignment_log``: không có trigger thì không còn dấu vết nào. SQL thẳng và phiên tắt trigger bằng
``session_replication_role`` cũng phải có dòng.
"""
import asyncio
import importlib.util
import io
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app import models
from app.database import AsyncSessionLocal
from app.repositories import kpi_history_repository as repo
from app.repositories.lead_repository import LeadRepository
from app.schemas.collaborator import CollaboratorCreate, CollaboratorUpdate, LeadClaimCreate, LeadClaimData
from app.services import admission_service, collaborator_service, lead_service
from tests.services.conftest import (  # noqa: F401 - fixture dùng theo tên
    active_collaborator,
    admin_user,
    collaborator_user,
    db,
    officer_user,
    officer_user_2,
    referred_leads,
    seeded_dependencies,
    seeded_lead,
)
from tests.services.test_phase3_create_profile_inherits_multi_nv import seed_round_path_lead  # noqa: F401

# ruff: noqa: F811

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

H = models.LeadOfficerHistory


async def _moc(db) -> tuple:
    """Lưu mọi thứ đã dựng, trả về (dòng cuối của sổ, số dòng nhật ký chia em) ngay trước việc đang thử."""
    await db.commit()
    return (
        await db.scalar(select(func.coalesce(func.max(H.id), 0))),
        await db.scalar(select(func.count()).select_from(models.AssignmentLog)),
    )


async def _dong_moi(db, moc) -> list:
    """Các dòng sinh ra sau mốc: (em, người, đơn vị, người trước, đơn vị trước, nguồn)."""
    return [
        tuple(r)
        for r in await db.execute(
            select(H.lead_id, H.officer_id, H.unit_id, H.prev_officer_id, H.prev_unit_id, H.source)
            .where(H.id > moc[0])
            .order_by(H.id)
        )
    ]


async def _khong_them_nhat_ky_chia_em(db, moc) -> None:
    assert await db.scalar(select(func.count()).select_from(models.AssignmentLog)) == moc[1]


# ── bảy đường không ghi ``assignment_log`` ───────────────────────────────────────────────────────────────────────────────────────


async def test_can_bo_tao_ho_so_nhan_luon_em_trong_nguoi(seed_round_path_lead, officer_user_in_db):
    async with AsyncSessionLocal() as s:
        moc = await _moc(s)
        em = await s.get(models.Lead, seed_round_path_lead["lead_id"])
        assert em.assigned_officer_id is None, "tiền đề"
        don_vi = em.unit_id
        await admission_service.create_profile(
            db=s,
            lead_id=em.id,
            admission_method_id=seed_round_path_lead["admission_method_id"],
            admission_round_id=seed_round_path_lead["round_id"],
            current_user=await s.get(models.User, officer_user_in_db["id"]),
            academic_year=seed_round_path_lead["academic_year"],
        )
        await s.commit()
        await s.refresh(em)
        dong = await _dong_moi(s, moc)
        assert em.assigned_officer_id == officer_user_in_db["id"], "tiền đề: đường này có đổi người"
        assert dong == [(em.id, officer_user_in_db["id"], em.unit_id, None, don_vi, "trigger")]
        await _khong_them_nhat_ky_chia_em(s, moc)


async def test_giao_ho_so_theo_lo(db, seeded_lead, officer_user, officer_user_2, admin_user):
    ho_so = models.AdmissionProfile(
        lead_id=seeded_lead.id, status="submitted", citizen_id="012345000001", academic_year=2026, version=1, applied_rules={}
    )
    db.add(ho_so)
    moc = await _moc(db)
    ket_qua = await admission_service.bulk_assign(db, [ho_so.id], officer_user_2.id, admin_user)
    await db.commit()
    assert ket_qua["success_count"] == 1, ket_qua
    dv = seeded_lead.unit_id
    assert await _dong_moi(db, moc) == [(seeded_lead.id, officer_user_2.id, dv, officer_user.id, dv, "trigger")]
    await _khong_them_nhat_ky_chia_em(db, moc)


async def test_hoan_tac_trang_thai(db, seeded_lead, officer_user, officer_user_2, admin_user):
    em = seeded_lead
    db.add(models.LeadStatusHistory(
        lead_id=em.id, changed_by_user_id=admin_user.id, old_status="contacted", new_status=em.status,
        old_consultation_status_id=em.consultation_status_id, new_consultation_status_id=em.consultation_status_id,
        old_pipeline_stage_id=em.pipeline_stage_id, new_pipeline_stage_id=em.pipeline_stage_id,
        old_assigned_officer_id=officer_user_2.id, new_assigned_officer_id=officer_user.id,
    ))
    moc = await _moc(db)
    await lead_service.revert_last_status(db, em.id, admin_user, reason="thử")
    await db.commit()
    dv = em.unit_id
    assert await _dong_moi(db, moc) == [(em.id, officer_user_2.id, dv, officer_user.id, dv, "trigger")]
    await _khong_them_nhat_ky_chia_em(db, moc)


async def test_cong_tac_vien_gui_em_moi(db, active_collaborator, officer_user):
    moc = await _moc(db)
    (em, _), _ = await collaborator_service.submit_lead_claim(
        db, active_collaborator, LeadClaimCreate(lead_data=LeadClaimData(full_name="Em thử", phone="0988100777"))
    )
    await db.commit()
    assert await _dong_moi(db, moc) == [(em.id, officer_user.id, em.unit_id, None, None, "trigger")]
    await _khong_them_nhat_ky_chia_em(db, moc)


async def test_can_bo_tu_nhap_tep_thi_em_ve_minh_co_dong(db, officer_user):
    """Đường ``auto_assign_officer_id``: người được gán ngay lúc chèn, không qua nhật ký chia em."""
    moc = await _moc(db)
    tep = "full_name,phone,source\nEm nhập tệp,0988100888,website\n".encode()
    ket_qua, sau_commit = await lead_service.import_leads_from_file_content(
        tep, "em.csv", db, default_unit_id=officer_user.unit_id, auto_assign_officer_id=officer_user.id
    )
    await db.commit()
    await sau_commit()
    assert ket_qua.successful_imports == 1, ket_qua.errors
    (ma,) = ket_qua.created_lead_ids
    assert await _dong_moi(db, moc) == [(ma, officer_user.id, officer_user.unit_id, None, None, "trigger")]
    await _khong_them_nhat_ky_chia_em(db, moc)


async def test_xoa_can_bo_thi_em_ve_trong_nguoi(db, seeded_lead, officer_user):
    moc = await _moc(db)
    assert await LeadRepository(db).unassign_leads_from_officers([officer_user.id]) == 1
    await db.commit()
    dv = seeded_lead.unit_id
    assert await _dong_moi(db, moc) == [(seeded_lead.id, None, dv, officer_user.id, dv, "trigger")]
    await _khong_them_nhat_ky_chia_em(db, moc)


async def test_doi_nguoi_quan_ly_cong_tac_vien_thi_moi_em_chuyen_co_mot_dong(
    db, active_collaborator, officer_user, officer_user_2, referred_leads
):
    moc = await _moc(db)
    await collaborator_service.update_collaborator(
        db, active_collaborator, CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
    )
    await db.commit()
    da_chuyen = []
    for em in referred_leads:
        await db.refresh(em)
        if em.assigned_officer_id == officer_user_2.id:
            da_chuyen.append((em.id, officer_user_2.id, em.unit_id, officer_user.id, em.unit_id, "trigger"))
    assert 0 < len(da_chuyen) < len(referred_leads), "tiền đề: có em chuyển, có em ở lại"
    assert sorted(await _dong_moi(db, moc)) == sorted(da_chuyen)
    await _khong_them_nhat_ky_chia_em(db, moc)


# ── ngoài ứng dụng, và hình dạng một dòng ────────────────────────────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def em(db, seeded_lead):
    return seeded_lead


async def test_sql_thang_cung_co_dong(db, em, officer_user, officer_user_2):
    moc = await _moc(db)
    await db.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": officer_user_2.id, "em": em.id})
    await db.commit()
    dv = em.unit_id
    assert await _dong_moi(db, moc) == [(em.id, officer_user_2.id, dv, officer_user.id, dv, "trigger")]


async def test_phien_search_path_rong_thi_cau_sua_em_van_ghi_duoc_so(db, em, officer_user, officer_user_2):
    """Tệp ``pg_dump`` mở đầu bằng ``search_path`` rỗng: bộ ghi phải tự nêu lược đồ của sổ."""
    moc = await _moc(db)
    await db.execute(text("SELECT set_config('search_path', '', true)"))
    await db.execute(
        text("UPDATE public.lead SET assigned_officer_id = :b WHERE id = :em"), {"b": officer_user_2.id, "em": em.id}
    )
    await db.commit()
    dv = em.unit_id
    assert await _dong_moi(db, moc) == [(em.id, officer_user_2.id, dv, officer_user.id, dv, "trigger")]


async def test_phien_search_path_rong_thi_copy_nap_lai_em_van_ghi_duoc_so(db, officer_user):
    """Cứu em bị xoá nhầm bằng ``COPY public.lead``, như một tệp ``pg_dump --data-only``."""
    moi = models.Lead(
        full_name="Em cứu lại", phone="0909000002", source="website", unit_id=officer_user.unit_id, status="new",
        assigned_officer_id=officer_user.id,
    )
    db.add(moi)
    moc = await _moc(db)
    ma, dv = moi.id, moi.unit_id
    await db.execute(text("SELECT set_config('search_path', '', true)"))  # mở giao dịch: hai lượt COPY nằm trong đó
    tho = (await (await db.connection()).get_raw_connection()).driver_connection
    tep = io.BytesIO()
    await tho.copy_from_query("SELECT * FROM public.lead WHERE id = $1", ma, output=tep)
    await db.execute(text("DELETE FROM public.lead WHERE id = :em"), {"em": ma})
    tep.seek(0)
    await tho.copy_to_table("lead", source=tep, schema_name="public")
    await db.commit()
    assert await _dong_moi(db, moc) == [(ma, officer_user.id, dv, None, None, "trigger")]


async def test_phien_tat_trigger_bang_vai_tro_ban_sao_van_co_dong(db, em, officer_user, officer_user_2):
    """``session_replication_role = 'replica'`` tắt trigger ở mức thường; các script nạp dữ liệu có dùng nó."""
    moc = await _moc(db)
    await db.execute(text("SET LOCAL session_replication_role = 'replica'"))
    await db.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": officer_user_2.id, "em": em.id})
    await db.commit()
    dv = em.unit_id
    assert await _dong_moi(db, moc) == [(em.id, officer_user_2.id, dv, officer_user.id, dv, "trigger")]


async def test_doi_roi_doi_lai_trong_mot_giao_dich_co_du_hai_dong_cung_so_giao_dich(db, em, officer_user, officer_user_2):
    moc = await _moc(db)
    for nguoi in (officer_user_2.id, officer_user.id):
        await db.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": nguoi, "em": em.id})
    so_giao_dich = await db.scalar(text("SELECT txid_current()"))
    await db.commit()
    dv, a, b = em.unit_id, officer_user.id, officer_user_2.id
    assert await _dong_moi(db, moc) == [(em.id, b, dv, a, dv, "trigger"), (em.id, a, dv, b, dv, "trigger")]
    dong = (await db.execute(select(H.txid, H.effective_at).where(H.id > moc[0]).order_by(H.id))).all()
    assert [d.txid for d in dong] == [so_giao_dich] * 2
    assert dong[0].effective_at < dong[1].effective_at, "giờ thật của từng câu, không phải giờ mở giao dịch"
    assert (await repo.count_leads_not_matching_last_row(db), await repo.count_leads_with_broken_chain(db)) == (0, 0)


async def test_chi_doi_don_vi_cung_co_dong(db, em, officer_user):
    db.add(models.OrganizationUnit(id=1002, name="Đơn vị khác", type="department"))
    moc, dv = await _moc(db), em.unit_id
    await db.execute(text("UPDATE lead SET unit_id = 1002 WHERE id = :em"), {"em": em.id})
    await db.commit()
    assert await _dong_moi(db, moc) == [(em.id, officer_user.id, 1002, officer_user.id, dv, "trigger")]


async def test_luu_em_ma_khong_doi_nguoi_thi_khong_co_dong(db, em, officer_user):
    moc = await _moc(db)
    await db.execute(
        text("UPDATE lead SET assigned_officer_id = :a, lead_score = lead_score + 1, updated_at = :gio WHERE id = :em"),
        {"a": officer_user.id, "gio": datetime.now(timezone.utc), "em": em.id},
    )
    await db.commit()
    assert await _dong_moi(db, moc) == []


async def test_em_moi_khong_co_nguoi_van_co_dong_mo_dau(db, seeded_dependencies):
    moc = await _moc(db)
    moi = models.Lead(full_name="Em mới", phone="0909000001", source="website", unit_id=seeded_dependencies["unit_id"], status="new")
    db.add(moi)
    await db.commit()
    assert await _dong_moi(db, moc) == [(moi.id, None, moi.unit_id, None, None, "trigger")]


async def test_viec_bi_hoan_tac_thi_khong_con_dong(db, em, officer_user_2):
    moc = await _moc(db)
    await db.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": officer_user_2.id, "em": em.id})
    assert len(await _dong_moi(db, moc)) == 1
    await db.rollback()
    assert await _dong_moi(db, moc) == []


async def test_xoa_han_em_thi_so_cua_em_di_theo(db, seeded_dependencies):
    moi = models.Lead(full_name="Em mới", phone="0909000001", source="website", unit_id=seeded_dependencies["unit_id"], status="new")
    db.add(moi)
    await db.commit()
    ma = moi.id
    assert await db.scalar(select(func.count()).select_from(H).where(H.lead_id == ma)) == 1
    await db.execute(text("DELETE FROM lead WHERE id = :em"), {"em": ma})
    await db.commit()
    assert await db.scalar(select(func.count()).select_from(H).where(H.lead_id == ma)) == 0


# ── mốc sửa cộng tác viên, qua đúng hai hàm nghiệp vụ ────────────────────────────────────────────────────────────────────────────


def _cau_moc_sua_cong_tac_vien() -> str:
    """Đúng câu mà migration chạy ở mốc T0."""
    tep = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "kpihist20261227_lead_officer_history.py"
    spec = importlib.util.spec_from_file_location("_kpihist_mig_moc", tep)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.REFERRER_EDIT_UNTIL_SQL


@pytest.mark.parametrize("doi_ngay", [False, True])
async def test_doi_nguoi_quan_ly_ngay_sau_khi_tao_cong_tac_vien_thi_moc_phai_thay(
    db, seeded_dependencies, officer_user, officer_user_2, admin_user, doi_ngay
):
    """Giờ tạo và giờ sửa của một cộng tác viên chưa ai đụng chỉ lệch vài phần triệu giây. Người bấm sửa ngay sau khi tạo cũng phải bị
    thấy là "có sửa", nếu không phần nạp lịch sử tin người quản lý hiện tại là người quản lý từ đầu."""
    ctv, _ = await collaborator_service.create_collaborator(
        db,
        CollaboratorCreate(
            full_name="Người thử", phone="0911000009", unit_id=seeded_dependencies["unit_id"], managed_by_officer_id=officer_user.id
        ),
        admin_user,
    )
    await db.commit()
    if doi_ngay:
        await asyncio.sleep(0.05)
        await collaborator_service.update_collaborator(db, ctv, CollaboratorUpdate(managed_by_officer_id=officer_user_2.id))
        await db.commit()
    else:
        # Cộng tác viên chưa ai đụng: hai giờ cách nhau vài phần triệu giây. Đặt hẳn vào dữ liệu để máy chậm không làm ca đỏ.
        await db.execute(
            text("UPDATE collaborator SET updated_at = created_at + interval '5 microseconds' WHERE id = :id"), {"id": ctv.id}
        )
        await db.commit()
    await db.refresh(ctv)
    moc = await db.scalar(text(_cau_moc_sua_cong_tac_vien()))
    assert moc == (ctv.updated_at if doi_ngay else None)
