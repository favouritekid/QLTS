# tests/services/test_kpi_tasks.py
"""
Tác vụ KPI chạy đêm và chạy đầu tháng: chỉ điền thực đạt, không đụng chỉ tiêu.

Chỉ tiêu người đặt thế nào thì sáng hôm sau vẫn thế: không tháng nào đổi, không chỉ tiêu
đã trả về nào quay lại, không hàng định mức nào tự mọc ra.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from app import models
from app.celery_app import celery_app
from app.repositories.kpi_repository import KpiRepository
from app.services import kpi_planning_service as kps
from app.services.lead_cache_service import update_lead_cache
from app.services.kpi_resolver import load_officer_years
from app.tasks.cache_tasks import (
    recalculate_lead_caches_task,
    refresh_due_appointments_task,
    sync_kpi_plan_actuals_daily_task,
    sync_kpi_plan_monthly_task,
)
from tests._kpi_cases import (
    NAM,
    VN_TZ,
    doc,
    dung_dong_ho,
    dung_lich_nghi,
    giao,
    id_cua,
    lap,
    nhap_hoc,
    them_can_bo,
    tra_ve,
)
from tests.conftest import AsyncSessionLocal

SACH = {"errors": 0}


@pytest.fixture
async def don_vi(seed_lead_dependencies, monkeypatch) -> int:
    dung_dong_ho(monkeypatch, 7)
    await dung_lich_nghi(NAM, NAM + 1)
    return seed_lead_dependencies["unit_id"]


async def _dem(bang) -> int:
    async with AsyncSessionLocal() as s:
        return await s.scalar(select(func.count(bang.id)))


async def _thuc_dat(plan_id: int) -> dict:
    """Tháng nào đã có số thực đạt."""
    return {
        m.month: m.actual_enrollments
        for m in (await doc(plan_id))["hang_thang"]
        if m.actual_enrollments is not None
    }


async def _dang_thay(don_vi: int, *can_bo: int, nam: int = NAM) -> list:
    async with AsyncSessionLocal() as s:
        cac_nam = await load_officer_years(s, {o: don_vi for o in can_bo}, nam)
    return [cac_nam[o].annual_enrollment for o in can_bo]


async def test_tac_vu_dau_thang_chi_chot_thang_truoc(don_vi, monkeypatch):
    (a,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 1200)
    await giao(ke_hoach, {a: 60})
    cua_a = await id_cua(don_vi, a)
    await nhap_hoc(don_vi, a, datetime(NAM, 7, 20, 10, tzinfo=VN_TZ))
    truoc = [(await doc(p))["thang"] for p in (ke_hoach, cua_a)]

    dung_dong_ho(monkeypatch, 8, 1)
    assert sync_kpi_plan_monthly_task.run() == {"plans": 2, "synced": 2, **SACH}

    assert [await _thuc_dat(p) for p in (ke_hoach, cua_a)] == [{7: 1}, {7: 1}]
    assert [(await doc(p))["thang"] for p in (ke_hoach, cua_a)] == truoc
    assert await _dang_thay(don_vi, a) == [60]
    assert (await _dem(models.KpiConfig), await _dem(models.KpiTarget)) == (0, 0)


async def test_hai_gio_sang_1_thang_1_khong_dua_so_don_vi_cho_tung_nguoi(
    don_vi, monkeypatch
):
    """Kế hoạch năm mới đã lập từ trước Tết: từng cán bộ vẫn phải là "chưa giao"."""
    can_bo = await them_can_bo(3, don_vi)
    nam_nay, nam_sau = await lap(don_vi, 1200), await lap(don_vi, 900, NAM + 1)
    truoc = (await doc(nam_sau))["thang"]

    dung_dong_ho(monkeypatch, 1, 1, NAM + 1)
    assert sync_kpi_plan_monthly_task.run() == {"plans": 1, "synced": 1, **SACH}

    assert await _thuc_dat(nam_nay) == {12: 0}
    assert (await doc(nam_sau))["thang"] == truoc
    assert await _thuc_dat(nam_sau) == {}
    assert await _dem(models.KpiConfig) == 0
    assert await _dang_thay(don_vi, *can_bo, nam=NAM + 1) == [None] * 3


async def test_chi_tieu_da_tra_ve_khong_quay_lai(don_vi, monkeypatch):
    """Kể cả khi bản cũ để lại chỉ tiêu cấp đơn vị, nguồn của lần quay lại trước đây."""
    ca_nam, mot_phan = await them_can_bo(2, don_vi)
    ke_hoach = await lap(don_vi, 1200)
    async with AsyncSessionLocal() as s:
        s.add(
            models.KpiTarget(
                kpi_code="enrollments_annual",
                fiscal_year=NAM,
                annual_target=90,
                unit_id=don_vi,
                is_active=True,
            )
        )
        await s.commit()
    await giao(ke_hoach, {ca_nam: 20, mot_phan: 60})
    await tra_ve(await id_cua(don_vi, ca_nam), 7)
    con_lai = await id_cua(don_vi, mot_phan)
    await tra_ve(con_lai, 8)
    truoc = await doc(con_lai)
    assert 0 < truoc["nam"] < 60

    assert sync_kpi_plan_actuals_daily_task.run()["errors"] == 0
    dung_dong_ho(monkeypatch, 8, 1)
    assert sync_kpi_plan_monthly_task.run()["errors"] == 0
    dung_dong_ho(monkeypatch, 9, 1)
    assert sync_kpi_plan_monthly_task.run()["errors"] == 0

    assert await _dang_thay(don_vi, ca_nam, mot_phan) == [None, truoc["nam"]]
    assert (await doc(con_lai))["thang"] == truoc["thang"]
    assert await _dem(models.KpiTarget) == 1


async def test_tac_vu_dem_tinh_trung_binh_tren_ngay_cong_da_qua(don_vi, monkeypatch):
    (a,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 120)
    (lead_id,) = await nhap_hoc(don_vi, a, datetime(NAM, 1, 5, 10, tzinfo=VN_TZ))
    ngay = [d for d in range(1, 8) if datetime(NAM, 7, d).weekday() != 6][:4]
    async with AsyncSessionLocal() as s:
        s.add_all(
            models.Consultation(
                lead_id=lead_id,
                officer_id=a,
                method="phone",
                consultation_date=datetime(NAM, 7, d, 9, phut, tzinfo=VN_TZ),
            )
            for d in ngay
            for phut in range(10)
        )
        await s.commit()
    dung_dong_ho(monkeypatch, 7, ngay[-1] + 1)
    assert sync_kpi_plan_actuals_daily_task.run() == {"plans": 1, "synced": 1, **SACH}
    thang_7 = (await doc(ke_hoach))["hang_thang"][6]
    assert thang_7.actual_consultations_avg == Decimal("10.00")


THANG_7 = (datetime(NAM, 7, 1, tzinfo=VN_TZ), datetime(NAM, 8, 1, tzinfo=VN_TZ))


async def _mot_em_nhap_hoc_thang_7(don_vi: int) -> tuple:
    """Một em nhập học ngày 20/7, có một cuộc tư vấn mà số phụ của em chưa kể tới."""
    (a,) = await them_can_bo(1, don_vi)
    luc = datetime(NAM, 7, 20, 10, tzinfo=VN_TZ)
    (em,) = await nhap_hoc(don_vi, a, luc)
    async with AsyncSessionLocal() as s:
        s.add(
            models.Consultation(
                lead_id=em, officer_id=a, method="phone", consultation_date=luc
            )
        )
        await s.commit()
    return a, em, luc


async def _dem_thang_7(officer_id: int) -> int:
    async with AsyncSessionLocal() as s:
        return await KpiRepository(s).count_enrollments_in_period(officer_id, *THANG_7)


async def test_tac_vu_tinh_lai_so_phu_khong_doi_thang_nhap_hoc(don_vi):
    """
    Em nhập học tháng 7, đêm sau tác vụ tính lại số cuộc tư vấn và cờ trễ hẹn. Không ai sửa
    hồ sơ nên em vẫn phải nằm ở tháng 7.
    """
    a, em, luc = await _mot_em_nhap_hoc_thang_7(don_vi)
    async with AsyncSessionLocal() as s:
        dang_tu_van = models.Lead(
            full_name="Chưa nhập học",
            phone="0911000000",
            source="test",
            unit_id=don_vi,
            assigned_officer_id=a,
            lead_score=90,
            created_at=luc,
            updated_at=luc,
        )
        s.add(dang_tu_van)
        await s.commit()
        khac = dang_tu_van.id

    assert recalculate_lead_caches_task.run()["errors"] == 0

    async with AsyncSessionLocal() as s:
        lead, chua_nhap_hoc = await s.get(models.Lead, em), await s.get(models.Lead, khac)
        assert lead.consultation_count == 1, "tác vụ phải thật sự ghi lại em này"
        assert lead.updated_at == luc
        # Danh sách "lâu chưa ai động tới" cũng đọc cột này: em chưa nhập học giữ như cũ.
        assert chua_nhap_hoc.is_hot_lead and chua_nhap_hoc.updated_at != luc
    assert await _dem_thang_7(a) == 1


@pytest.mark.parametrize("da_ghi_xuong", [False, True])
async def test_sua_ho_so_that_thi_ngay_sua_van_doi(don_vi, da_ghi_xuong):
    """Cán bộ sửa hồ sơ rồi mới tính lại số phụ trong cùng lượt lưu, như mọi đường ghi."""
    a, em, luc = await _mot_em_nhap_hoc_thang_7(don_vi)
    async with AsyncSessionLocal() as s:
        lead = await s.get(models.Lead, em)
        lead.full_name = "Tên vừa sửa"
        if da_ghi_xuong:
            await s.flush()
        await update_lead_cache(s, em, lead)
        await s.commit()
    async with AsyncSessionLocal() as s:
        assert (await s.get(models.Lead, em)).updated_at != luc
    assert await _dem_thang_7(a) == 0


async def test_tac_vu_moi_phut_khong_doi_thang_nhap_hoc(don_vi):
    """
    Em nhập học tháng 7 còn một lịch hẹn cũ vừa qua giờ. Tác vụ mỗi phút bật cờ trễ cho em,
    và em vẫn phải nằm ở tháng 7.
    """
    (a,) = await them_can_bo(1, don_vi)
    luc = datetime(NAM, 7, 20, 10, tzinfo=VN_TZ)
    (em,) = await nhap_hoc(don_vi, a, luc)
    hen = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with AsyncSessionLocal() as s:
        # Lịch hẹn chỉ còn hiệu lực khi cuộc tư vấn ở trạng thái còn phải gọi lại.
        await s.merge(
            models.ConsultationStatus(
                id="sts01",
                name="Không nghe máy",
                color_code="#000000",
                stage_id="stg06",
                is_final=False,
            )
        )
        await s.flush()
        s.add(
            models.Consultation(
                lead_id=em,
                officer_id=a,
                method="phone",
                consultation_date=hen - timedelta(days=1),
                scheduled_at=hen,
                consultation_status_id="sts01",
            )
        )
        await s.execute(
            update(models.Lead)
            .where(models.Lead.id == em)
            .values(next_activity_at=hen, is_overdue=False, updated_at=luc)
        )
        await s.commit()

    ket_qua = refresh_due_appointments_task.run()
    assert ket_qua["checked"] == 1 and ket_qua["errors"] == 0

    async with AsyncSessionLocal() as s:
        lead = await s.get(models.Lead, em)
        assert lead.is_overdue, "tác vụ phải thật sự ghi lại em này"
        assert lead.updated_at == luc
    assert await _dem_thang_7(a) == 1


async def test_nguoi_vua_luu_xen_vao_thi_ngay_sua_cua_ho_con_nguyen(don_vi):
    """
    Tác vụ đêm không khoá lead. Nó đọc xong, cán bộ mới lưu, rồi nó mới ghi số phụ:
    ngày sửa phải là của lượt cán bộ vừa lưu, không phải ngày tác vụ đã đọc.
    """
    a, em, luc = await _mot_em_nhap_hoc_thang_7(don_vi)
    async with AsyncSessionLocal() as may, AsyncSessionLocal() as nguoi:
        lead = await may.get(models.Lead, em)
        (await nguoi.get(models.Lead, em)).full_name = "Tên vừa sửa"
        await nguoi.commit()
        vua_luu = (await nguoi.get(models.Lead, em)).updated_at
        await update_lead_cache(may, em, lead)
        # Nơi gọi còn đọc tiếp lead này để trả về cho màn hình.
        assert lead.updated_at == vua_luu
        await may.commit()
    async with AsyncSessionLocal() as s:
        lead = await s.get(models.Lead, em)
        assert lead.consultation_count == 1, "tác vụ phải thật sự ghi lại em này"
        assert (lead.updated_at, lead.full_name) == (vua_luu, "Tên vừa sửa")
        assert vua_luu != luc


async def test_mot_ke_hoach_loi_khong_keo_theo_ke_hoach_khac(don_vi, monkeypatch):
    can_bo = await them_can_bo(2, don_vi)
    ke_hoach = await lap(don_vi, 1200)
    await giao(ke_hoach, {o: 60 for o in can_bo})
    hong = await id_cua(don_vi, can_bo[0])
    that = kps.fill_month_actuals

    async def _fill(session, plan_id, month, **o):
        kq = await that(session, plan_id, month, **o)
        if plan_id == hong:
            await session.flush()
            raise RuntimeError("hỏng giữa chừng")
        return kq

    monkeypatch.setattr(kps, "fill_month_actuals", _fill)
    kq = sync_kpi_plan_actuals_daily_task.run()
    assert kq == {"plans": 3, "synced": 2, "errors": 1}
    assert await _thuc_dat(hong) == {}
    assert await _thuc_dat(await id_cua(don_vi, can_bo[1])) == {7: 0}


def test_tac_vu_chep_chi_tieu_da_go_han():
    lich = {m["task"] for m in celery_app.conf.beat_schedule.values()}
    kpi = {ten for ten in lich | set(celery_app.tasks) if "kpi" in ten}
    assert kpi == {"sync_kpi_plan_monthly_task", "sync_kpi_plan_actuals_daily_task"}
    assert kpi <= lich
