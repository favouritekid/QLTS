# tests/services/test_loss_reason_required.py
"""Kết quả từ chối phải kèm một lý do trong danh sách, kể cả khi chưa phải trạng thái cuối.

Luật nằm ở một hàm (``pipeline_service.ensure_loss_reason``); thứ hay đứt là chỗ nối vào ba đường
ghi: thêm lượt, sửa lượt, đổi trạng thái thẳng. Nên gọi cả ba qua HTTP thật rồi đọc lại CSDL.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app import models
from tests.fixtures.constants import AuthURLs, LeadsURLs
from tests.fixtures.users import get_auth_headers

pytestmark = pytest.mark.asyncio

CAU_BAO = "Vui lòng chọn lý do từ chối trước khi lưu."
CHUA_KET_THUC, KET_THUC = "sts04", "sts20"


@pytest_asyncio.fixture
async def dau(client, db, admin_user):
    """Quản trị: chọn được cả hai kết quả từ chối, nên lỗi chỉ có thể do thiếu lý do."""
    await db.commit()
    return await get_auth_headers(
        client, {"username": admin_user.username, "password": "AdminPass123!"}, AuthURLs.LOGIN
    )


@pytest_asyncio.fixture
async def lead(db, seeded_lead, seeded_dependencies):
    for ma, ket_thuc in ((CHUA_KET_THUC, False), (KET_THUC, True)):
        await db.merge(models.ConsultationStatus(
            id=ma, name=f"Từ chối {ma}", color_code="#FF0000", stage_id="stg02",
            phase="consultation", outcome_type="negative", is_final=ket_thuc, updates_pipeline=True,
        ))
    await db.flush()
    db.add_all([
        models.AllowedTransition(
            from_status_id=seeded_dependencies["initial_status_id"], to_status_id=ma
        ) for ma in (CHUA_KET_THUC, KET_THUC)
    ])
    await db.commit()
    return seeded_lead


async def _them_luot(db, lead, ket_qua: str, **cot) -> int:
    dong = models.Consultation(
        lead_id=lead.id, officer_id=lead.assigned_officer_id, method="phone", notes="ghi chú cũ",
        consultation_status_id=ket_qua, consultation_date=datetime.now(timezone.utc), **cot,
    )
    db.add(dong)
    await db.commit()
    return dong.id


async def _da_luu(db, lead) -> tuple:
    """Trạng thái của lead, mọi lượt tư vấn và số dòng lịch sử, đọc thẳng CSDL."""
    luot = await db.execute(
        select(models.Consultation.consultation_status_id, models.Consultation.loss_reason_code,
               models.Consultation.notes)
        .where(models.Consultation.lead_id == lead.id).order_by(models.Consultation.id)
    )
    cua_lead = await db.scalar(
        select(models.Lead.consultation_status_id).where(models.Lead.id == lead.id)
    )
    lich_su = await db.scalar(
        select(func.count()).select_from(models.LeadStatusHistory)
        .where(models.LeadStatusHistory.lead_id == lead.id)
    )
    return cua_lead, [tuple(dong) for dong in luot.all()], lich_su


async def _goi(client, dau, lead, duong: str, ket_qua: str, ly_do, ma_luot=None):
    du_lieu = {"loss_reason_code": ly_do} if ly_do is not None else {}
    with patch("app.routers.leads.safe_dispatch", AsyncMock()):
        if duong == "them":
            return await client.post(
                LeadsURLs.CONSULTATIONS(lead.id),
                json={"status_id": ket_qua, "method": "phone", **du_lieu}, headers=dau,
            )
        if duong == "sua":
            return await client.put(
                f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}",
                json={"status_id": ket_qua, "notes": "ghi chú mới", **du_lieu}, headers=dau,
            )
        return await client.patch(
            f"{LeadsURLs.LEAD_DETAIL(lead.id)}/status",
            json={"consultation_status_id": ket_qua, "version": lead.version, **du_lieu}, headers=dau,
        )


@pytest.mark.parametrize("duong", ["them", "sua", "doi_thang"])
async def test_tu_choi_thieu_ly_do_thi_khong_luu_gi_co_du_thi_luu(client, db, dau, lead, duong):
    ma_luot = await _them_luot(db, lead, "sts02")
    truoc = await _da_luu(db, lead)

    for ket_qua in (CHUA_KET_THUC, KET_THUC):
        for ly_do in (None, "", "MA_KHONG_CO"):
            tra_loi = await _goi(client, dau, lead, duong, ket_qua, ly_do, ma_luot)
            assert (tra_loi.status_code, tra_loi.json()["detail"]) == (400, CAU_BAO), (ket_qua, ly_do)
            assert await _da_luu(db, lead) == truoc, (ket_qua, ly_do)

    tra_loi = await _goi(client, dau, lead, duong, CHUA_KET_THUC, "PRICE_HIGH", ma_luot)
    assert tra_loi.is_success, tra_loi.text
    cua_lead, luot, lich_su = await _da_luu(db, lead)
    assert (cua_lead, lich_su) == (CHUA_KET_THUC, truoc[2] + 1)
    if duong != "doi_thang":  # đường này không ghi lượt tư vấn nào
        assert luot[-1][:2] == (CHUA_KET_THUC, "PRICE_HIGH")


async def test_bo_ly_do_dang_co_thi_khong_luu_gi(client, db, dau, lead):
    ma_luot = await _them_luot(db, lead, CHUA_KET_THUC, loss_reason_code="PRICE_HIGH")
    truoc = await _da_luu(db, lead)

    tra_loi = await client.put(
        f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}",
        json={"notes": "đã sửa", "loss_reason_code": None}, headers=dau,
    )

    assert (tra_loi.status_code, tra_loi.json()["detail"]) == (400, CAU_BAO)
    assert await _da_luu(db, lead) == truoc


@pytest.mark.parametrize("ly_do_cu", [None, "MA_CU", "PRICE_HIGH"])
@pytest.mark.parametrize("gui_ca_ket_qua", [False, True])
async def test_luot_tu_choi_cu_van_sua_duoc_phan_khac(
    client, db, dau, lead, ly_do_cu, gui_ca_ket_qua
):
    """Màn sửa gửi kèm lý do đang có; bản cũ của màn ấy gửi kèm cả kết quả đang có."""
    ma_luot = await _them_luot(db, lead, CHUA_KET_THUC, loss_reason_code=ly_do_cu)
    du_lieu = {"notes": "đã sửa", "loss_reason_code": ly_do_cu, "loss_reason_note": ""}
    if gui_ca_ket_qua:
        du_lieu["status_id"] = CHUA_KET_THUC

    tra_loi = await client.put(
        f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}", json=du_lieu, headers=dau
    )

    assert tra_loi.status_code == 200, tra_loi.text
    assert (await _da_luu(db, lead))[1] == [(CHUA_KET_THUC, ly_do_cu, "đã sửa")]


async def test_luot_trong_ket_qua_van_sua_duoc(client, db, dau, lead):
    """Dữ liệu nhập cũ có lượt không mang kết quả nào: không có gì để đòi lý do, và cũng không được vỡ."""
    ma_luot = await _them_luot(db, lead, None)
    hen = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    tra_loi = await client.put(
        f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}", headers=dau, json={
            "notes": "đã sửa", "loss_reason_code": "PRICE_HIGH",
            "scheduled_at": hen, "expected_scheduled_at": None,
        },
    )

    assert tra_loi.status_code == 200, tra_loi.text


async def test_luot_tu_choi_cu_thieu_ly_do_van_huy_duoc_hen(client, db, dau, lead):
    hen = datetime.now(timezone.utc) + timedelta(days=1)
    ma_luot = await _them_luot(db, lead, CHUA_KET_THUC, scheduled_at=hen)

    tra_loi = await client.put(
        f"{LeadsURLs.CONSULTATIONS(lead.id)}/{ma_luot}", json={"scheduled_at": None}, headers=dau
    )

    assert tra_loi.status_code == 200, tra_loi.text
    assert tra_loi.json()["scheduled_at"] is None
