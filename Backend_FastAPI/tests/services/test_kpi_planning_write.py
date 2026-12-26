# tests/services/test_kpi_planning_write.py
"""
Thao tác ghi kế hoạch chỉ tiêu, chạy trên CSDL thật.

Phép chia đã có ``tests/unit/test_kpi_allocation.py``. Ở đây kiểm phần nối với CSDL:
khoá, nạp lại, ngày công, vết, và hai người thao tác cùng lúc.
"""
import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

import pytest
from sqlalchemy import delete, event, select, update
from sqlalchemy.util import await_only

from app import models
from app.database import engine
from app.repositories.kpi_planning_repository import KpiPlanningRepository
from app.services import kpi_allocation as ka
from app.services import kpi_planning_service as kps
from app.services.calendar_service import (
    count_working_days,
    read_year_calendar,
)
from app.services.kpi_errors import KpiConflict, KpiRuleViolation
from app.utils.exceptions import ResourceNotFoundError
from tests._kpi_cases import (
    LY_DO,
    NAM,
    dem_ke_hoach,
    doc,
    dung_dong_ho,
    dung_lich_nghi,
    giao,
    id_cua,
    lap,
    lay,
    sua_can_bo,
    them_can_bo,
    tra_ve,
    vet,
)
from tests.conftest import AsyncSessionLocal

TRONG_SO_MOI = [0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.1, 0.2, 0.2, 0.1, 0.05, 0.05]
#: Sáu tháng cuối năm chiếm 0,686: đơn vị 1.200 em thì từ tháng 7 còn 823.
MUA_CUOI_NAM = [0.02, 0.03, 0.044, 0.06, 0.07, 0.09, 0.2, 0.2, 0.14, 0.08, 0.04, 0.026]


@pytest.fixture
async def don_vi(seed_lead_dependencies, monkeypatch) -> int:
    """Một đơn vị, lịch nghỉ đủ, hôm nay là 15 tháng 7."""
    dung_dong_ho(monkeypatch, 7)
    await dung_lich_nghi(NAM)
    return seed_lead_dependencies["unit_id"]


async def _bi_chan(viec, ma: str, loai=KpiRuleViolation):
    with pytest.raises(loai) as loi:
        await viec
    assert loi.value.error_code == ma, loi.value.detail
    return loi.value.detail


async def _sua(plan_id: int, **o):
    async with AsyncSessionLocal() as s:
        plan, _ = await kps.update_plan(
            s, await lay(s, plan_id), reason=LY_DO, user_id=None, **o
        )
        await s.commit()
        return plan


# ---------------------------------------------------------------- lập kế hoạch đơn vị


async def test_lap_giua_nam_van_chia_du_12_thang(don_vi):
    pid = await lap(don_vi, 1200)
    kh = await doc(pid)
    assert (sum(kh["thang"]), kh["giao"]) == (1200, list(range(1, 13)))
    assert (kh["sla"], kh["gio"]) == (80.0, 2.0)
    assert kh["cong"][1] == 24 - 7, "tháng 2 có 8 ngày lễ, một ngày rơi vào chủ nhật"
    assert all(n and n > 0 for n in kh["tu_van"])
    (dong,) = await vet(pid)
    assert dong.action == "created"
    assert dong.changes["annual_enrollment_target"] == {"old": None, "new": 1200}


async def test_lap_ke_hoach_giu_dung_so_nguoi_dung_nhap(don_vi):
    pid = await lap(
        don_vi,
        500,
        sla_target=72.5,
        response_time_target=4,
        seasonal_weights=TRONG_SO_MOI,
    )
    kh = await doc(pid)
    assert (kh["sla"], kh["gio"], kh["trong_so"]) == (72.5, 4.0, TRONG_SO_MOI)


async def test_lich_nghi_chua_du_thi_khong_lap_duoc(
    seed_lead_dependencies, monkeypatch
):
    dung_dong_ho(monkeypatch, 7)
    unit = seed_lead_dependencies["unit_id"]
    await _bi_chan(lap(unit, 100), "KPI_HOLIDAYS_INCOMPLETE")
    assert await dem_ke_hoach() == 0


@pytest.mark.parametrize("viec", ["lap", "sua"])
async def test_vua_bo_sung_ngay_le_giua_chung_thi_khong_luu_thua_ngay_cong(
    don_vi, viec
):
    """
    Lịch nghỉ còn thiếu một ngày. Quản trị bổ sung đúng lúc thao tác vừa đọc lịch xong:
    phép kiểm "lịch đã đủ" và số ngày công phải lấy từ cùng một lần đọc, nên vẫn bị chặn.
    """
    pid = await lap(don_vi, 100) if viec == "sua" else None
    truoc = await doc(pid) if pid else None
    async with AsyncSessionLocal() as s:
        await s.execute(
            delete(models.HolidayCalendar).where(
                models.HolidayCalendar.name == "Quốc khánh"
            )
        )
        await s.commit()
    da_them = []

    async def _bo_sung():
        async with AsyncSessionLocal() as s:
            s.add(
                models.HolidayCalendar(
                    date=date(NAM, 9, 2),
                    name="Quốc khánh",
                    year=NAM,
                    is_recurring=False,
                )
            )
            await s.commit()

    def _nghe(_conn, _cursor, cau, *_):
        if "FROM holiday_calendar" in cau and not da_them:
            da_them.append(True)
            await_only(_bo_sung())

    event.listen(engine.sync_engine, "after_cursor_execute", _nghe)
    try:
        await _bi_chan(
            _sua(pid, annual_target=200) if pid else lap(don_vi, 100),
            "KPI_HOLIDAYS_INCOMPLETE",
        )
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", _nghe)
    assert da_them, "ca này không còn chen được vào giữa: xem lại cách nghe câu đọc"
    if pid:
        assert (await doc(pid))["cong"] == truoc["cong"]
        await _sua(pid, annual_target=200)
        assert (await doc(pid))["cong"][8] == truoc["cong"][8] - 1
    else:
        assert await dem_ke_hoach() == 0


async def test_dem_ngay_cong_ca_nam_bang_dem_tung_thang(setup_test_database):
    """Hai đường đếm phải ra một số, kể cả lễ lặp lại hằng năm và lễ rơi vào Chủ nhật."""
    chu_nhat = date(NAM, 6, 1)
    assert chu_nhat.weekday() == 6
    async with AsyncSessionLocal() as s:
        s.add_all(
            models.HolidayCalendar(date=d, name=ten, year=d.year, is_recurring=lap_lai)
            for d, ten, lap_lai in (
                (date(2020, 4, 30), "Lặp lại, chỉ khai ở năm khác", True),
                (date(2020, 1, 1), "Lặp lại, năm nay cũng khai", True),
                (date(2020, 2, 29), "Lặp lại, năm nay không có ngày ấy", True),
                (date(NAM, 1, 1), "Trùng ngày với lễ lặp lại", False),
                (date(NAM, 1, 31), "Ngày cuối tháng", False),
                (chu_nhat, "Rơi vào Chủ nhật", False),
                (date(NAM - 1, 12, 31), "Của năm trước", False),
                (date(NAM + 1, 1, 2), "Của năm sau", False),
                (date(NAM, 12, 31), "Ngày cuối năm", False),
            )
        )
        await s.flush()
        ca_nam = (await read_year_calendar(s, NAM)).working_days
        tung_thang = {t: await count_working_days(s, NAM, t) for t in range(1, 13)}
        toi_truoc = [
            await count_working_days(s, NAM, 1, before=date(NAM, 1, d)) for d in (2, 31)
        ]
    # Không kể lễ: 27, 24, 26, 26, 27, 25, 27, 26, 26, 27, 25, 27.
    assert list(ca_nam.values()) == [25, 24, 26, 25, 27, 25, 27, 26, 26, 27, 25, 26]
    assert ca_nam == tung_thang
    assert toi_truoc == [0, 25]


async def test_don_vi_da_co_ke_hoach_hoac_khong_ton_tai(don_vi):
    await lap(don_vi, 100)
    await _bi_chan(lap(don_vi, 200), "KPI_UNIT_PLAN_EXISTS", KpiConflict)
    with pytest.raises(ResourceNotFoundError):
        await lap(999_999, 100)
    assert await dem_ke_hoach() == 1


async def _xem_truoc(don_vi, annual_target) -> None:
    async with AsyncSessionLocal() as s:
        await kps.preview_plan(
            s, unit_id=don_vi, fiscal_year=NAM, annual_target=annual_target
        )


async def test_lap_lai_don_vi_thap_hon_phan_can_bo_dang_giu(don_vi):
    """Kế hoạch đơn vị bị xoá từ trước bản này mà cán bộ vẫn còn chỉ tiêu."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 60})
    async with AsyncSessionLocal() as s:
        await s.execute(
            update(models.KpiPlan)
            .where(models.KpiPlan.id == pid)
            .values(is_active=False)
        )
        await s.commit()
    cau = await _bi_chan(lap(don_vi, 59), "KPI_TARGET_BELOW_ALLOCATED")
    assert "60 em" in cau
    assert await _bi_chan(_xem_truoc(don_vi, 59), "KPI_TARGET_BELOW_ALLOCATED") == cau
    await _xem_truoc(don_vi, 60)
    assert sum((await doc(await lap(don_vi, 60)))["thang"]) == 60


async def test_nam_da_qua_khong_ghi_duoc_gi(don_vi, monkeypatch):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    truoc = [await doc(pid), await doc(cb)]
    so_vet = len(await vet())
    dung_dong_ho(monkeypatch, 1, nam=NAM + 1)

    ai = {"reason": LY_DO, "user_id": None}
    for viec in (
        lambda s, dv, _: kps.update_plan(s, dv, annual_target=200, **ai),
        lambda s, dv, _: kps.update_plan(s, dv, sla_target=50, **ai),
        lambda s, dv, _: kps.delete_plan(s, dv, **ai),
        lambda s, dv, _: kps.regenerate_plan(s, dv, user_id=None),
        lambda s, dv, _: kps.allocate_officers(
            s, dv, items=[ka.AllocationItem(a, 70)], **ai
        ),
        lambda s, _, rieng: kps.release_officer(s, rieng, **ai),
        lambda s, dv, _: kps.suggest_allocations(s, dv),
        lambda s, *_: kps.preview_plan(
            s, unit_id=don_vi, fiscal_year=NAM, annual_target=200
        ),
        lambda s, dv, _: kps.override_months(
            s, [dv.months[11]], overrides={"win_rate": 1}, **ai
        ),
        lambda s, dv, _: kps.override_working_days(
            s, dv.months[11], working_days=1, **ai
        ),
        lambda s, dv, _: kps.reset_month_override(s, dv.months[11], user_id=None),
        lambda s, *_: kps.create_plan(
            s, unit_id=don_vi, fiscal_year=NAM, annual_target=5
        ),
    ):
        async with AsyncSessionLocal() as s:
            dv, rieng = await lay(s, pid), await lay(s, cb)
            await _bi_chan(viec(s, dv, rieng), "KPI_YEAR_CLOSED")
    for cu, moi in zip(truoc, [await doc(pid), await doc(cb)]):
        assert {k: v for k, v in moi.items() if k != "hang_thang"} == {
            k: v for k, v in cu.items() if k != "hang_thang"
        }
    assert len(await vet()) == so_vet


# ---------------------------------------------------------------- sửa kế hoạch đơn vị


async def test_chi_sua_lien_he_dung_han_thi_khong_cham_chi_tieu(don_vi):
    """Giao diện luôn gửi đủ bốn ô, kể cả ô không đổi."""
    pid = await lap(don_vi, 24)
    truoc = await doc(pid)
    await _sua(
        pid,
        annual_target=24,
        sla_target=90,
        response_time_target=2,
        seasonal_weights=[ka.DEFAULT_ENROLLMENT_WEIGHTS[m] for m in range(1, 13)],
    )
    sau = await doc(pid)
    assert (sau["thang"], sau["nam"], sau["sla"]) == (truoc["thang"], 24, 90.0)
    assert set((await vet(pid))[-1].changes) == {"sla_target"}


async def test_nang_chi_tieu_don_vi_giu_thang_da_qua(don_vi):
    pid = await lap(don_vi, 60)
    truoc = await doc(pid)
    await _sua(pid, annual_target=72)
    sau = await doc(pid)
    assert sau["thang"][:6] == truoc["thang"][:6]
    assert (sum(sau["thang"]), sau["nam"]) == (72, 72)
    dong = (await vet(pid))[-1]
    assert (dong.action, dong.reason, dong.actor_user_id) == ("updated", LY_DO, None)


async def test_ha_don_vi_duoi_phan_da_giao(don_vi):
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 50, b: 30})
    await sua_can_bo(a, status="banned")
    cau = await _bi_chan(_sua(pid, annual_target=79), "KPI_TARGET_BELOW_ALLOCATED")
    assert "80 em" in cau, "người đã khoá vẫn giữ chỗ tới khi có người trả về"
    await _sua(pid, annual_target=80)
    assert (await doc(pid))["nam"] == 80


async def test_doi_ty_trong_chia_lai_ca_can_bo(don_vi):
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 300})
    await giao(pid, {b: 100}, 8)
    cu = {
        i: await doc(i) for i in (pid, await id_cua(don_vi, a), await id_cua(don_vi, b))
    }
    await _sua(pid, seasonal_weights=TRONG_SO_MOI)
    for i, truoc in cu.items():
        sau = await doc(i)
        assert (sau["nam"], sum(sau["thang"])) == (truoc["nam"], truoc["nam"])
        assert sau["thang"][:6] == truoc["thang"][:6]
        assert sau["giao"] == truoc["giao"]
        assert sau["thang"] != truoc["thang"]
        assert (await vet(i))[-1].reason == LY_DO


async def test_doi_ty_trong_ma_so_em_y_nguyen_van_co_vet_cua_tung_nguoi(don_vi):
    """Trọng số từng tháng của cán bộ đã bị ghi lại, dù làm tròn ra đúng số em cũ."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 12})
    cb = await id_cua(don_vi, a)
    truoc = await doc(cb)
    nhe = [ka.DEFAULT_ENROLLMENT_WEIGHTS[m] for m in range(1, 13)]
    nhe[6], nhe[7] = nhe[6] + 0.001, nhe[7] - 0.001
    await _sua(pid, seasonal_weights=nhe)

    sau = await doc(cb)
    assert sau["thang"] == truoc["thang"], "ca này cần số em không đổi"
    trong_so = [[m.weight for m in kh["hang_thang"]] for kh in (truoc, sau)]
    assert trong_so[0] != trong_so[1]
    dong = (await vet(cb))[-1]
    assert (dong.action, dong.reason, list(dong.changes)) == (
        "updated",
        LY_DO,
        ["seasonal_weights"],
    )
    assert dong.changes["seasonal_weights"] == {"old": None, "new": nhe}


async def test_doi_ty_trong_giu_muc_tieu_da_ghi_de_cua_can_bo(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 300})
    cb = await id_cua(don_vi, a)
    async with AsyncSessionLocal() as s:
        rieng = await lay(s, cb)
        await kps.override_months(
            s,
            [rieng.months[8]],
            overrides={"consultations_daily": 33},
            reason=LY_DO,
            user_id=None,
        )
        await s.commit()
    await _sua(pid, seasonal_weights=TRONG_SO_MOI)
    assert (await doc(cb))["tu_van"][8] == 33


async def test_xoa_ke_hoach_don_vi(don_vi, monkeypatch):
    dung_dong_ho(monkeypatch, 1)
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 40})

    async def xoa():
        async with AsyncSessionLocal() as s:
            await kps.delete_plan(
                s, await lay(s, pid), reason="Lập nhầm năm", user_id=None
            )
            await s.commit()

    await _bi_chan(xoa(), "KPI_UNIT_PLAN_HAS_OFFICERS")
    await tra_ve(await id_cua(don_vi, a), 1)
    await xoa()
    assert not (await doc(pid))["chay"]
    dong = (await vet(pid))[-1]
    assert (dong.action, dong.reason) == ("deleted", "Lập nhầm năm")
    assert dong.changes == {"is_active": {"old": True, "new": False}}
    assert await lap(don_vi, 70) != pid, "xoá rồi thì lập lại được"


async def test_nhan_ban_sang_nam_sau(don_vi):
    await dung_lich_nghi(NAM + 1)
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(
        don_vi,
        500,
        sla_target=70,
        response_time_target=3,
        seasonal_weights=TRONG_SO_MOI,
    )
    await giao(pid, {a: 100})

    async def chep(nguon: int, nam: int):
        async with AsyncSessionLocal() as s:
            plan, _ = await kps.clone_plan(
                s, await lay(s, nguon), fiscal_year=nam, created_by=None
            )
            await s.commit()
            return plan.id

    moi = await doc(await chep(pid, NAM + 1))
    assert (moi["nam"], sum(moi["thang"]), moi["sla"], moi["gio"], moi["trong_so"]) == (
        500,
        500,
        70.0,
        3.0,
        TRONG_SO_MOI,
    )
    assert await dem_ke_hoach(fiscal_year=NAM + 1) == 1, "không chép chỉ tiêu cán bộ"
    await _bi_chan(chep(pid, NAM + 1), "KPI_UNIT_PLAN_EXISTS", KpiConflict)
    await _bi_chan(chep(pid, NAM + 2), "KPI_CLONE_YEAR_INVALID")
    await _bi_chan(chep(pid, NAM - 1), "KPI_CLONE_YEAR_INVALID")
    await _bi_chan(chep(await id_cua(don_vi, a), NAM + 1), "KPI_UNIT_PLAN_ONLY")


async def test_tinh_lai_chi_dem_ngay_cong_va_uoc_tinh(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 300})
    cb = await id_cua(don_vi, a)
    async with AsyncSessionLocal() as s:
        plan = await lay(s, pid)
        await kps.override_working_days(
            s, plan.months[9], working_days=20, reason=LY_DO, user_id=None
        )
        s.add_all(
            models.HolidayCalendar(
                date=d, name="Nghỉ thêm", year=NAM, is_recurring=False
            )
            for d in (date(NAM, 3, 5), date(NAM, 9, 5), date(NAM, 10, 6))
        )
        await s.commit()
    truoc = {i: await doc(i) for i in (pid, cb)}
    async with AsyncSessionLocal() as s:
        await kps.regenerate_plan(s, await lay(s, pid), user_id=None)
        await s.commit()
    for i in (pid, cb):
        sau = await doc(i)
        assert sau["thang"] == truoc[i]["thang"]
        assert sau["cong"][2] == truoc[i]["cong"][2], "tháng 3 đã qua"
        assert sau["cong"][8] == truoc[i]["cong"][8] - 1
        assert (await vet(i))[-1].action == "recalculated"
    assert (await doc(pid))["cong"][9] == 20, "ngày công ghi đè đứng yên"
    assert (await doc(cb))["cong"][9] == truoc[cb]["cong"][9] - 1


# ---------------------------------------------------------------- xem trước


@pytest.mark.parametrize(
    "so_moi, trong_so", [(72, None), (60, TRONG_SO_MOI), (72, TRONG_SO_MOI)]
)
async def test_xem_truoc_khi_sua_dung_so_se_luu(don_vi, so_moi, trong_so):
    pid = await lap(don_vi, 60)
    truoc = await doc(pid)
    async with AsyncSessionLocal() as s:
        xem = await kps.preview_plan(
            s,
            unit_id=don_vi,
            fiscal_year=NAM,
            annual_target=so_moi,
            seasonal_weights=trong_so,
        )
        assert not s.dirty and not s.new, "xem trước không được đổi hàng nào"
    assert (await doc(pid))["thang"] == truoc["thang"]
    await _sua(pid, annual_target=so_moi, seasonal_weights=trong_so)
    luu = await doc(pid)
    assert [m.enrollment_target for m in xem["months"]] == luu["thang"]
    assert [m.consultations_daily for m in xem["months"]] == luu["tu_van"]
    assert [m.current_target for m in xem["months"]] == truoc["thang"]
    assert (xem["current_annual_target"], xem["from_month"]) == (60, 7)


async def test_xem_truoc_khi_lap_moi(don_vi):
    async with AsyncSessionLocal() as s:
        xem = await kps.preview_plan(
            s,
            unit_id=don_vi,
            fiscal_year=NAM,
            annual_target=1300,
            seasonal_weights=[0.083] * 12,
        )
    assert await dem_ke_hoach() == 0
    luu = await doc(await lap(don_vi, 1300, seasonal_weights=[0.083] * 12))
    assert [m.enrollment_target for m in xem["months"]] == luu["thang"]
    assert [m.working_days for m in xem["months"]] == luu["cong"]
    assert (sum(luu["thang"]), xem["current_annual_target"], xem["from_month"]) == (
        1300,
        None,
        1,
    )
    assert {m.current_target for m in xem["months"]} == {None}


async def test_xem_truoc_tu_choi_dung_cau_se_gap_khi_luu(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 80})

    assert await _bi_chan(
        _xem_truoc(don_vi, 50), "KPI_TARGET_BELOW_ALLOCATED"
    ) == await _bi_chan(_sua(pid, annual_target=50), "KPI_TARGET_BELOW_ALLOCATED")


# ---------------------------------------------------------------- chỉ tiêu cán bộ


async def test_giao_giua_nam(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    kq = await giao(pid, {a: 60})
    assert kq == {"unit_target": 1200, "allocated": 60, "remaining": 1140, "changed": 1}
    cb = await id_cua(don_vi, a)
    kh = await doc(cb)
    assert (kh["nam"], sum(kh["thang"]), kh["giao"]) == (60, 60, list(range(7, 13)))
    assert kh["thang"][:6] == [0] * 6
    assert kh["tu_van"][:6] == [None] * 6 and all(kh["tu_van"][6:])
    assert kh["cong"] == (await doc(pid))["cong"]
    (dong,) = await vet(cb)
    assert (dong.action, dong.reason) == ("allocated", LY_DO)
    assert dong.changes["monthly_targets"]["new"][:7] == [None] * 6 + [kh["thang"][6]]


async def test_sua_chi_tieu_can_bo_thang_7(don_vi, monkeypatch):
    dung_dong_ho(monkeypatch, 1)
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    truoc = await doc(cb)
    dung_dong_ho(monkeypatch, 7)
    await giao(pid, {a: 72})
    sau = await doc(cb)
    assert sau["thang"][:6] == truoc["thang"][:6]
    assert (sum(sau["thang"]), sau["nam"]) == (72, 72)
    so_vet = len(await vet())
    assert (await giao(pid, {a: 72}))["changed"] == 0
    assert len(await vet()) == so_vet, "giao lại đúng số cũ thì không có gì để ghi vết"


async def test_nguoi_khong_nhan_duoc_chi_tieu(don_vi, seed_other_unit):
    khoa, doi_vai, don_vi_khac = await them_can_bo(3, don_vi)
    await sua_can_bo(khoa, status="banned")
    await sua_can_bo(doi_vai, role="manager")
    await sua_can_bo(don_vi_khac, unit_id=seed_other_unit["unit_id"])
    pid = await lap(don_vi, 100)
    for ai in (khoa, doi_vai, don_vi_khac, 999_999):
        await _bi_chan(giao(pid, {ai: 10}), "KPI_OFFICER_NOT_ELIGIBLE")
    assert await dem_ke_hoach() == 1


async def test_tong_giao_vuot_don_vi(don_vi):
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 70})
    await sua_can_bo(a, status="banned")
    await _bi_chan(giao(pid, {b: 31}), "KPI_ALLOCATION_EXCEEDS_UNIT")
    assert (await giao(pid, {b: 30}))["remaining"] == 0


async def test_tra_ve_giua_nam_roi_giao_lai(don_vi, monkeypatch):
    dung_dong_ho(monkeypatch, 1)
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 120})
    cb = await id_cua(don_vi, a)
    truoc = await doc(cb)
    dung_dong_ho(monkeypatch, 7)

    kq = await tra_ve(cb)
    sau = await doc(cb)
    giu = sum(truoc["thang"][:7])
    assert kq == {
        "unit_target": 1200,
        "allocated": giu,
        "remaining": 1200 - giu,
        "from_month": 8,
        "returned": 120 - giu,
        "kept": giu,
    }
    assert sau["thang"] == truoc["thang"][:7] + [0] * 5
    assert (sau["nam"], sau["giao"], sau["chay"]) == (giu, list(range(1, 8)), True)
    assert sau["tu_van"][7:] == [None] * 5
    assert (await vet(cb))[-1].action == "released"
    await _bi_chan(tra_ve(cb), "KPI_NOTHING_TO_RELEASE")

    await giao(pid, {a: 100}, 9)
    lai = await doc(cb)
    assert lai["thang"][:7] == truoc["thang"][:7]
    assert (sum(lai["thang"]), lai["giao"]) == (100, [*range(1, 8), *range(9, 13)])


@pytest.mark.parametrize("hanh_dong", ["updated", "released"])
async def test_bo_so_con_sot_o_thang_khong_giao_thi_vet_ghi_lai(don_vi, hanh_dong):
    """Bản cũ có thể để sót số ở tháng không giao. Số ấy bị bỏ thì vẫn phải đọc lại được."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    async with AsyncSessionLocal() as s:
        thang_12 = (await lay(s, cb)).months[11]
        thang_12.weight, thang_12.enrollment_target = 0, 5
        await s.commit()

    if hanh_dong == "updated":
        await _sua(pid, seasonal_weights=TRONG_SO_MOI)
    else:
        await tra_ve(cb, 9)
    assert (await doc(cb))["thang"][11] == 0
    dong = (await vet(cb))[-1]
    sot = dong.changes["leftover_targets"]
    assert (dong.action, sot["old"][11], sot["new"]) == (hanh_dong, 5, None)
    assert "leftover_targets" not in (await vet(cb))[0].changes


async def test_giao_lai_dung_so_cu_de_mo_mot_thang_thi_van_co_vet(don_vi):
    """
    Tháng 12 không giao mà còn sót số. Giao lại đúng chỉ tiêu cũ từ tháng 12 thì con số
    ở tháng ấy y nguyên, nhưng nó vừa từ không giao thành có giao.
    """
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 100})
    cb = await id_cua(don_vi, a)
    async with AsyncSessionLocal() as s:
        (await lay(s, cb)).months[11].weight = 0
        await s.commit()
    truoc = await doc(cb)
    await giao(pid, {a: 100}, 12)
    sau = await doc(cb)
    so = truoc["thang"][11]
    assert (sau["thang"], sau["nam"], so > 0) == (truoc["thang"], 100, True)
    assert (12 in truoc["giao"], 12 in sau["giao"]) == (False, True)
    dong = (await vet(cb))[-1]
    thang = dong.changes["monthly_targets"]
    assert (dong.action, thang["old"][11], thang["new"][11]) == ("allocated", None, so)


async def test_tra_het_thi_xoa_mem_va_giao_lai_duoc(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 20})
    cu = await id_cua(don_vi, a)
    kq = await tra_ve(cu, 7, dang_thay=20, se_tra=20)
    assert (kq["kept"], kq["returned"], kq["remaining"]) == (0, 20, 100)
    assert (await doc(cu))["chay"] is False
    await giao(pid, {a: 35})
    assert await id_cua(don_vi, a) != cu
    assert await dem_ke_hoach(officer_id=a) == 2


async def test_chuyen_don_vi_phai_tra_ve_truoc(don_vi, seed_other_unit):
    khac = seed_other_unit["unit_id"]
    (a,) = await them_can_bo(1, don_vi)
    cu, moi = await lap(don_vi, 100), await lap(khac, 100)
    await giao(cu, {a: 40})
    await sua_can_bo(a, unit_id=khac)
    cau = await _bi_chan(giao(moi, {a: 30}), "KPI_OFFICER_HELD_ELSEWHERE")
    assert "Trả về đơn vị" in cau
    await tra_ve(await id_cua(don_vi, a))
    await _bi_chan(giao(moi, {a: 30}, 7), "KPI_OFFICER_HELD_ELSEWHERE")
    await giao(moi, {a: 30}, 8)
    o_cu, o_moi = await doc(await id_cua(don_vi, a)), await doc(await id_cua(khac, a))
    assert (o_cu["giao"], o_moi["giao"]) == ([7], list(range(8, 13)))


async def test_chia_deu_giua_nam_luu_ngay_duoc(don_vi, seed_other_unit):
    ids = await them_can_bo(6, don_vi)
    (khoa,) = await them_can_bo(1, don_vi, status="banned")
    pid = await lap(don_vi, 1200, seasonal_weights=MUA_CUOI_NAM)
    async with AsyncSessionLocal() as s:
        goi_y = await kps.suggest_allocations(s, await lay(s, pid))
    so = {d["officer_id"]: d["annual_target"] for d in goi_y["items"]}
    assert (goi_y["pool"], sum(so.values()), sorted(so)) == (823, 823, ids)
    assert set(so.values()) == {137, 138} and khoa not in so
    assert (await giao(pid, so))["allocated"] == 823

    await tra_ve(await id_cua(don_vi, ids[0]))
    async with AsyncSessionLocal() as s:
        lai = await kps.suggest_allocations(
            s, await lay(s, pid), from_month=8, officer_ids=ids[1:3]
        )
    chon = {d["officer_id"]: d["annual_target"] for d in lai["items"] if d["chosen"]}
    assert sorted(chon) == ids[1:3]
    assert sum(d["add"] for d in lai["items"]) == lai["pool"] > 0
    await giao(pid, chon, 8)


async def test_chia_deu_chua_nguoi_con_giu_o_don_vi_khac(don_vi, seed_other_unit):
    khac = seed_other_unit["unit_id"]
    a, b, c = await them_can_bo(3, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 10})
    await sua_can_bo(a, unit_id=khac)
    await sua_can_bo(c, status="banned")
    moi = await lap(khac, 60)

    async def chia(ke_hoach, chon=None):
        async with AsyncSessionLocal() as s:
            goi_y = await kps.suggest_allocations(
                s, await lay(s, ke_hoach), officer_ids=chon
            )
        return [d["officer_id"] for d in goi_y["items"]]

    assert (await chia(moi), await chia(pid)) == ([], [b])
    # Đang chọn mà có người vừa hết nhận được: nói rõ là ai, vì sao, để biết mà bỏ ra.
    cau = await _bi_chan(chia(moi, [a]), "KPI_OFFICER_HELD_ELSEWHERE")
    assert cau.startswith("Cán bộ 1 còn chỉ tiêu ở ")
    cau = await _bi_chan(chia(pid, [b, c]), "KPI_OFFICER_NOT_ELIGIBLE")
    assert cau == "Không giao được cho Cán bộ 3: tài khoản đã khoá."
    await _bi_chan(chia(pid, [999_999]), "KPI_OFFICER_NOT_ELIGIBLE")


async def test_ke_hoach_can_bo_khong_di_duong_cua_don_vi(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 20})
    cb = await id_cua(don_vi, a)
    for viec in (
        _sua(cb, annual_target=30),
        giao(cb, {a: 30}),
    ):
        await _bi_chan(viec, "KPI_UNIT_PLAN_ONLY")
    await _bi_chan(tra_ve(pid), "KPI_OFFICER_PLAN_ONLY")


async def test_luu_chia_deu_theo_phan_dem_chia_da_cu_thi_bi_tu_choi(don_vi):
    """
    Chia từ tháng 9 mà tỷ trọng vừa đổi: chỉ tiêu năm từng người và phần đơn vị còn giao
    đều y nguyên, chỉ phần đem chia đổi. Không đối chiếu số ấy thì bảng cũ vẫn lưu được.
    """
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 1200)

    async def goi_y():
        async with AsyncSessionLocal() as s:
            return await kps.suggest_allocations(s, await lay(s, pid), from_month=9)

    async def luu(cu):
        async with AsyncSessionLocal() as s:
            await kps.allocate_officers(
                s,
                await lay(s, pid),
                items=[
                    ka.AllocationItem(d["officer_id"], d["annual_target"], 0)
                    for d in cu["items"]
                ],
                from_month=cu["from_month"],
                seen_pool=cu["pool"],
                reason=LY_DO,
                user_id=None,
            )
            await s.commit()

    cu = await goi_y()
    await _sua(pid, seasonal_weights=TRONG_SO_MOI)
    moi = await goi_y()
    assert (cu["remaining"], cu["pool"] != moi["pool"]) == (moi["remaining"], True)
    cau = await _bi_chan(luu(cu), "KPI_ALLOCATION_STALE", KpiConflict)
    assert f"từ {cu['pool']} thành {moi['pool']} em" in cau
    assert await dem_ke_hoach(unit_id=don_vi, officer_id=a) == 0
    await luu(moi)
    assert sum([(await doc(await id_cua(don_vi, o)))["nam"] for o in (a, b)]) == moi["pool"]


async def test_luu_chia_deu_khi_phan_con_giao_vua_doi_thi_bi_tu_choi(don_vi):
    """
    Người khác vừa nâng chỉ tiêu đơn vị rồi chỉnh tỷ trọng, phần đem chia ra đúng số cũ.
    Hộp đang báo "sau khi lưu còn chừng này em chưa giao" theo số cũ nên phải dừng lại.
    """
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)

    async def goi_y():
        async with AsyncSessionLocal() as s:
            return await kps.suggest_allocations(s, await lay(s, pid), from_month=9)

    async def luu(cu):
        async with AsyncSessionLocal() as s:
            await kps.allocate_officers(
                s,
                await lay(s, pid),
                items=[ka.AllocationItem(a, cu["pool"], 0)],
                from_month=9,
                seen_pool=cu["pool"],
                seen_remaining=cu["remaining"],
                reason=LY_DO,
                user_id=None,
            )
            await s.commit()

    cu = await goi_y()
    # Bốn tháng cuối giữ đúng số em cũ, phần nâng thêm dồn hết vào tháng 7 và 8.
    cuoi = cu["pool"] / 120
    dau = [m / 120 for m in (await doc(pid))["thang"][:6]]
    giua = (1 - cuoi - sum(dau)) / 2
    await _sua(
        pid,
        annual_target=120,
        seasonal_weights=dau + [giua] * 2 + [cuoi / 4] * 4,
    )
    moi = await goi_y()
    assert moi["pool"] == cu["pool"], "dữ liệu mẫu phải giữ nguyên phần đem chia"
    assert (cu["remaining"], moi["remaining"]) == (100, 120)
    cau = await _bi_chan(luu(cu), "KPI_ALLOCATION_STALE", KpiConflict)
    assert "từ 100 thành 120 em" in cau
    assert await dem_ke_hoach(unit_id=don_vi, officer_id=a) == 0
    await luu(moi)
    assert (await doc(await id_cua(don_vi, a)))["nam"] == moi["pool"]


# ---------------------------------------------------------------- hai người cùng lúc


async def _nguoi_sau_phai_cho(s1, viec, trong_luc_cho=None, bo: bool = False):
    """
    Người 1 đã khoá, chưa lưu. Người 2 phải chờ, và chỉ xong sau khi người 1 lưu (hoặc
    ``bo`` thao tác của mình).
    """
    cho = asyncio.create_task(viec)
    await asyncio.sleep(0.8)
    assert not cho.done(), "người sau không chờ khoá: đang đọc số cũ"
    if trong_luc_cho is not None:
        trong_luc_cho()
    await (s1.rollback() if bo else s1.commit())
    return await asyncio.wait_for(asyncio.gather(cho, return_exceptions=True), 20)


async def test_ha_don_vi_va_giao_can_bo_cung_luc(don_vi):
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 120)
    await giao(pid, {a: 60})
    async with AsyncSessionLocal() as s1:
        await kps.update_plan(
            s1, await lay(s1, pid), annual_target=60, reason=LY_DO, user_id=None
        )
        (kq,) = await _nguoi_sau_phai_cho(s1, giao(pid, {b: 60}))
    assert isinstance(kq, KpiRuleViolation), kq
    assert kq.error_code == "KPI_ALLOCATION_EXCEEDS_UNIT"
    assert ((await doc(pid))["nam"], await dem_ke_hoach(officer_id=b)) == (60, 0)


async def test_hai_nguoi_cung_giao_mot_can_bo(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 120)

    async def nguoi_hai():
        async with AsyncSessionLocal() as s:
            await kps.allocate_officers(
                s,
                await lay(s, pid),
                items=[ka.AllocationItem(a, 60, seen_target=0)],
                reason=LY_DO,
                user_id=None,
            )
            await s.commit()

    async with AsyncSessionLocal() as s1:
        await kps.allocate_officers(
            s1,
            await lay(s1, pid),
            items=[ka.AllocationItem(a, 50, seen_target=0)],
            reason=LY_DO,
            user_id=None,
        )
        (kq,) = await _nguoi_sau_phai_cho(s1, nguoi_hai())
    assert isinstance(kq, KpiConflict), kq
    assert kq.error_code == "KPI_ALLOCATION_STALE"
    assert (await doc(await id_cua(don_vi, a)))["nam"] == 50


async def test_tra_ve_theo_so_da_cu_thi_bi_tu_choi(don_vi):
    """
    Mở hộp trả về lúc cán bộ giữ 40 em. Người khác trả bớt rồi giao tiếp thành 70 trên
    CHÍNH kế hoạch ấy: xác nhận hộp cũ không được cuốn luôn phần vừa giao.
    """
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 120)
    await giao(pid, {a: 40})
    cb = await id_cua(don_vi, a)
    await tra_ve(cb, 9)
    await giao(pid, {a: 70}, 9)
    assert await id_cua(don_vi, a) == cb
    truoc = await doc(cb)
    cau = await _bi_chan(
        tra_ve(cb, 9, dang_thay=40), "KPI_ALLOCATION_STALE", KpiConflict
    )
    assert "Cán bộ 1" in cau and "40" in cau and "70" in cau
    assert (await doc(cb))["thang"] == truoc["thang"]
    assert (await tra_ve(cb, 9, dang_thay=70))["returned"] > 0


async def test_doi_ty_trong_lam_doi_phan_tra_ve_thi_bi_tu_choi(don_vi):
    """
    Hộp trả về hiện số em từ tháng 8. Người khác vừa đổi tỷ trọng của đơn vị: chỉ tiêu
    năm y nguyên mà phần từ tháng 8 đã khác, xác nhận theo số cũ thì phải dừng lại.
    """
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 100})
    cb = await id_cua(don_vi, a)
    dang_thay = sum((await doc(cb))["thang"][7:])
    await _sua(pid, seasonal_weights=TRONG_SO_MOI)
    truoc = await doc(cb)
    moi = sum(truoc["thang"][7:])
    assert truoc["nam"] == 100 and moi != dang_thay
    cau = await _bi_chan(
        tra_ve(cb, 8, dang_thay=100, se_tra=dang_thay),
        "KPI_ALLOCATION_STALE",
        KpiConflict,
    )
    assert "tháng 8 của Cán bộ 1" in cau and f"từ {dang_thay} thành {moi} em" in cau
    assert (await doc(cb))["thang"] == truoc["thang"]
    assert (await tra_ve(cb, 8, dang_thay=100, se_tra=moi))["returned"] == moi


async def test_co_khoa_roi_thi_nap_lai_ca_12_thang(don_vi):
    """Router đọc kế hoạch TRƯỚC khi có khoá; phép kiểm phải chạy trên số vừa lưu."""
    pid = await lap(don_vi, 120)
    async with AsyncSessionLocal() as s2:
        cu = await lay(s2, pid)
        assert sum(m.enrollment_target for m in cu.months) == 120
        await s2.commit()
        await _sua(pid, annual_target=300)
        plan, _ = await kps.update_plan(
            s2, cu, sla_target=61, reason=LY_DO, user_id=None
        )
        assert plan.annual_enrollment_target == 300
        assert sum(m.enrollment_target for m in plan.months) == 300
        await s2.commit()
    kh = await doc(pid)
    assert (kh["nam"], sum(kh["thang"]), kh["sla"]) == (300, 300, 61.0)


async def test_ke_hoach_vua_bi_xoa_thi_bao_tai_lai(don_vi):
    pid = await lap(don_vi, 120)
    async with AsyncSessionLocal() as s2:
        cu = await lay(s2, pid)
        await s2.commit()
        async with AsyncSessionLocal() as s1:
            await kps.delete_plan(s1, await lay(s1, pid), reason=LY_DO, user_id=None)
            await s1.commit()
        await _bi_chan(
            kps.update_plan(s2, cu, annual_target=130, reason=LY_DO, user_id=None),
            "KPI_PLAN_STALE",
            KpiConflict,
        )


async def test_hai_nguoi_cung_lap_ke_hoach_mot_don_vi(don_vi):
    async with AsyncSessionLocal() as s1:
        await kps.create_plan(s1, unit_id=don_vi, fiscal_year=NAM, annual_target=100)
        (kq,) = await _nguoi_sau_phai_cho(s1, lap(don_vi, 200))
    assert isinstance(kq, KpiConflict), kq
    assert kq.error_code == "KPI_UNIT_PLAN_EXISTS"
    assert await dem_ke_hoach() == 1


async def test_dang_giao_thi_chuyen_don_vi_phai_cho(don_vi, seed_other_unit):
    khac = seed_other_unit["unit_id"]
    (a,) = await them_can_bo(1, don_vi)
    cu, moi = await lap(don_vi, 100), await lap(khac, 100)
    async with AsyncSessionLocal() as s1:
        await kps.allocate_officers(
            s1,
            await lay(s1, cu),
            items=[ka.AllocationItem(a, 40)],
            reason=LY_DO,
            user_id=None,
        )
        (kq,) = await _nguoi_sau_phai_cho(s1, sua_can_bo(a, unit_id=khac))
    assert kq is None
    await _bi_chan(giao(moi, {a: 30}), "KPI_OFFICER_HELD_ELSEWHERE")


# ---------------------------------------------------------------- chờ khoá qua nửa đêm


@pytest.fixture
def het_thang_7(don_vi, monkeypatch):
    """Đang là 31/7. Gọi hàm trả về thì đồng hồ sang 0 giờ ngày 1/8."""
    dung_dong_ho(monkeypatch, 7, 31)
    return lambda: dung_dong_ho(monkeypatch, 8, 1)


async def test_cho_khoa_don_vi_sau_qua_nua_dem_thi_khong_ghi_vao_thang_vua_dong(
    don_vi, seed_other_unit, het_thang_7
):
    """Tháng 7 của đơn vị khoá trước lúc duyệt còn mở, tới lúc ghi thì đã đóng."""
    dau, sau = [await lap(u, 100) for u in sorted((don_vi, seed_other_unit["unit_id"]))]

    async def dat_ca_hai():
        async with AsyncSessionLocal() as s:
            truoc, kia = await lay(s, dau), await lay(s, sau)
            await kps.override_months(
                s,
                [truoc.months[6], kia.months[7]],
                overrides={"consultations_daily": 25},
                reason=LY_DO,
                user_id=None,
            )
            await s.commit()

    async with AsyncSessionLocal() as s1:
        await kps.update_plan(
            s1, await lay(s1, sau), sla_target=70, reason=LY_DO, user_id=None
        )
        (kq,) = await _nguoi_sau_phai_cho(s1, dat_ca_hai(), het_thang_7)
    assert isinstance(kq, KpiRuleViolation), kq
    assert kq.error_code == "KPI_MONTH_CLOSED"
    for kh in (await doc(dau), await doc(sau)):
        assert not any(m.overridden_fields for m in kh["hang_thang"])


@pytest.mark.parametrize("tu_thang", [None, 7])
async def test_cho_tai_khoan_qua_nua_dem_thi_khong_giao_vao_thang_vua_dong(
    don_vi, het_thang_7, tu_thang
):
    """Tài khoản cán bộ đang được sửa ở chỗ khác nên lượt giao phải chờ."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    async with AsyncSessionLocal() as s1:
        (await s1.get(models.User, a)).full_name = "Tên mới"
        await s1.flush()
        (kq,) = await _nguoi_sau_phai_cho(s1, giao(pid, {a: 40}, tu_thang), het_thang_7)
    await _khong_giao_vao_thang_7(kq, tu_thang, don_vi, a)


async def _khong_giao_vao_thang_7(kq, tu_thang, don_vi, a) -> None:
    """Không chọn tháng thì giao từ tháng 8; chọn đúng tháng 7 thì bị từ chối."""
    if tu_thang is None:
        assert not isinstance(kq, Exception), kq
        assert kq["allocated"] == 40, kq
        assert (await doc(await id_cua(don_vi, a)))["giao"] == list(range(8, 13))
    else:
        assert isinstance(kq, KpiRuleViolation), kq
        assert kq.error_code == "KPI_MONTH_CLOSED"
        assert await dem_ke_hoach(officer_id=a) == 0


async def _keo_qua_nua_dem(viec, sang_ngay, moc: str) -> None:
    """
    Chạy ``viec(s)`` sao cho đúng một câu CSDL kéo qua nửa đêm. ``moc`` là câu nào:

    - ``doc_cuoi``: câu ĐỌC cuối cùng trước câu ghi đầu tiên;
    - ``cau_cuoi``: câu cuối cùng của cả thao tác, tức là lúc đang ghi hoặc lưu vết.

    Chạy thử một lượt rồi bỏ để biết có mấy câu, nên câu nào được thêm vào sau này cũng
    bị canh.
    """

    async def chay(goi_o_cau_thu: Optional[int], luu: bool) -> int:
        dem = {"doc": 0, "ghi": 0}

        def _nghe(_conn, _cursor, cau, *_):
            loai = "doc" if cau.lstrip().upper().startswith("SELECT") else "ghi"
            if moc == "cau_cuoi" or not dem["ghi"]:
                dem[loai] += 1
                if moc == "doc_cuoi" and loai == "ghi":
                    return
                if goi_o_cau_thu == _so_cau(dem):
                    sang_ngay()

        event.listen(engine.sync_engine, "before_cursor_execute", _nghe)
        try:
            async with AsyncSessionLocal() as s:
                await viec(s)
                await (s.commit() if luu else s.rollback())
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _nghe)
        return _so_cau(dem)

    def _so_cau(dem) -> int:
        return dem["doc"] + (dem["ghi"] if moc == "cau_cuoi" else 0)

    await chay(await chay(None, luu=False), luu=True)


def _giao_cho(a: int, tu_thang: Optional[int]):
    async def viec(s, pid, cb):
        await kps.allocate_officers(
            s,
            await lay(s, pid),
            items=[ka.AllocationItem(a, 70)],
            from_month=tu_thang,
            reason=LY_DO,
            user_id=None,
        )

    return viec


async def _sua_don_vi(s, pid, cb):
    await kps.update_plan(
        s, await lay(s, pid), annual_target=300, reason=LY_DO, user_id=None
    )


async def _tinh_lai(s, pid, cb):
    await kps.regenerate_plan(s, await lay(s, pid), user_id=None)


async def _tra_tu_thang_7(s, pid, cb):
    await kps.release_officer(
        s, await lay(s, cb), from_month=7, reason=LY_DO, user_id=None
    )


async def _bo_so_dat_tay_thang_7(s, pid, cb):
    plan = await lay(s, pid)
    await kps.reset_month_override(s, plan.months[6], user_id=None)


async def _dat_tay_thang_7(s, pid, cb):
    plan = await lay(s, pid)
    await kps.override_months(
        s,
        [plan.months[6]],
        overrides={"consultations_daily": 31},
        reason=LY_DO,
        user_id=None,
    )


async def _dat_tay_nhieu_thang(s, pid, cb):
    """Tháng 7 đứng SAU một dòng khác, ở một kế hoạch khác."""
    don_vi, can_bo = await lay(s, pid), await lay(s, cb)
    await kps.override_months(
        s,
        [don_vi.months[8], can_bo.months[6]],
        overrides={"consultations_daily": 31},
        reason=LY_DO,
        user_id=None,
    )


async def _sua_ngay_cong_thang_7(s, pid, cb):
    plan = await lay(s, pid)
    await kps.override_working_days(
        s, plan.months[6], working_days=9, reason=LY_DO, user_id=None
    )


THAO_TAC_THANG_7 = [
    ("sua_don_vi", False),
    ("tinh_lai", False),
    ("giao", False),
    ("giao_tu_thang_7", True),
    ("tra_tu_thang_7", True),
    ("bo_so_dat_tay_thang_7", True),
    ("dat_tay_thang_7", True),
    ("dat_tay_nhieu_thang", True),
    ("sua_ngay_cong_thang_7", True),
]


@pytest.mark.parametrize(
    "moc, ten, bi_chan",
    [("doc_cuoi", ten, bi_chan) for ten, bi_chan in THAO_TAC_THANG_7]
    # Đã quyết là ghi vào tháng 7 và đang ghi dở: thao tác nào cũng phải bỏ cả lượt.
    + [("cau_cuoi", ten, True) for ten, _ in THAO_TAC_THANG_7],
)
async def test_cau_csdl_cuoi_qua_nua_dem_thi_thang_vua_dong_dung_yen(
    don_vi, het_thang_7, moc, ten, bi_chan
):
    """
    Khoá xong hết rồi, một câu CSDL mới chạy qua nửa đêm: tháng 7 của đơn vị và của cán bộ
    phải y nguyên, thao tác nào nhắm đúng tháng 7 thì bị từ chối.
    """
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    await _cong(pid, 7, 10)
    async with AsyncSessionLocal() as s:
        # Lịch nghỉ vừa sửa: đếm lại tháng 7 hay tháng 8 đều ra số khác số đang lưu.
        s.add_all(
            models.HolidayCalendar(
                date=date(NAM, t, 8), name="Nghỉ thêm", year=NAM, is_recurring=False
            )
            for t in (7, 8)
        )
        await s.commit()
    viec = {
        "sua_don_vi": _sua_don_vi,
        "tinh_lai": _tinh_lai,
        "giao": _giao_cho(a, None),
        "giao_tu_thang_7": _giao_cho(a, 7),
        "tra_tu_thang_7": _tra_tu_thang_7,
        "bo_so_dat_tay_thang_7": _bo_so_dat_tay_thang_7,
        "dat_tay_thang_7": _dat_tay_thang_7,
        "dat_tay_nhieu_thang": _dat_tay_nhieu_thang,
        "sua_ngay_cong_thang_7": _sua_ngay_cong_thang_7,
    }[ten]

    async def trang_thai():
        return [
            kps._month_state(kh["hang_thang"]) | {"em": kh["thang"], "giao": kh["giao"]}
            for kh in (await doc(pid), await doc(cb))
        ]

    def thang_7(tat_ca):
        return [
            (kh["em"][6], 7 in kh["giao"])
            + tuple(v for k, v in kh.items() if k.startswith("month_7."))
            for kh in tat_ca
        ]

    truoc = await trang_thai()
    (kq,) = await asyncio.gather(
        _keo_qua_nua_dem(lambda s: viec(s, pid, cb), het_thang_7, moc),
        return_exceptions=True,
    )
    sau = await trang_thai()
    assert thang_7(sau) == thang_7(truoc), "tháng 7 đã đóng mà vẫn bị ghi"
    if bi_chan:
        assert isinstance(kq, KpiRuleViolation), kq
        assert kq.error_code == "KPI_MONTH_CLOSED"
        assert sau == truoc
    else:
        assert kq is None, kq
        assert sau != truoc, "thao tác phải có tác dụng từ tháng 8"


async def _sua_muc_cap_nam(s, pid):
    await kps.update_plan(
        s,
        await lay(s, pid),
        sla_target=71,
        response_time_target=3,
        reason=LY_DO,
        user_id=None,
    )


async def test_sua_muc_cap_nam_qua_dau_thang_thi_van_luu(don_vi, het_thang_7):
    """Mục tiêu liên hệ và số giờ phản hồi là của cả năm: tháng 7 vừa đóng không liên quan."""
    pid = await lap(don_vi, 200)
    truoc = await doc(pid)
    await _keo_qua_nua_dem(
        lambda s: _sua_muc_cap_nam(s, pid), het_thang_7, "cau_cuoi"
    )
    sau = await doc(pid)
    assert (sau["sla"], sau["gio"]) == (71, 3)
    assert kps._month_state(sau["hang_thang"]) == kps._month_state(truoc["hang_thang"])


async def _lap_nam_nay(s, don_vi):
    await kps.create_plan(s, unit_id=don_vi, fiscal_year=NAM, annual_target=100)


async def _xoa_don_vi(s, pid):
    await kps.delete_plan(s, await lay(s, pid), reason=LY_DO, user_id=None)


@pytest.mark.parametrize("viec", [_lap_nam_nay, _sua_muc_cap_nam, _xoa_don_vi])
async def test_cau_csdl_cuoi_qua_giao_thua_thi_nam_vua_dong_dung_yen(
    don_vi, monkeypatch, viec
):
    """Thao tác cấp năm đang lưu dở thì sang năm mới: bỏ cả lượt, vết cũng không có."""
    dung_dong_ho(monkeypatch, 12, 31)
    lap_moi = viec is _lap_nam_nay
    ma = don_vi if lap_moi else await lap(don_vi, 200)
    truoc, vet_truoc = await dem_ke_hoach(), len(await vet())
    (kq,) = await asyncio.gather(
        _keo_qua_nua_dem(
            lambda s: viec(s, ma),
            lambda: dung_dong_ho(monkeypatch, 1, 1, NAM + 1),
            "cau_cuoi",
        ),
        return_exceptions=True,
    )
    assert isinstance(kq, KpiRuleViolation), kq
    assert kq.error_code == "KPI_YEAR_CLOSED"
    assert (await dem_ke_hoach(), len(await vet())) == (truoc, vet_truoc)
    if not lap_moi:
        ke_hoach = await doc(ma)
        assert ke_hoach["chay"] and ke_hoach["sla"] != 71


async def test_cho_nguoi_lap_truoc_qua_nam_moi_thi_khong_lap_cho_nam_cu(
    don_vi, monkeypatch
):
    """Người lập trước bỏ ngang sau giao thừa, lượt lập của mình mới được chạy tiếp."""
    dung_dong_ho(monkeypatch, 12, 31)
    async with AsyncSessionLocal() as s1:
        await kps.create_plan(s1, unit_id=don_vi, fiscal_year=NAM, annual_target=100)
        (kq,) = await _nguoi_sau_phai_cho(
            s1,
            lap(don_vi, 200),
            lambda: dung_dong_ho(monkeypatch, 1, 1, NAM + 1),
            bo=True,
        )
    assert isinstance(kq, KpiRuleViolation), kq
    assert kq.error_code == "KPI_YEAR_CLOSED"
    assert await dem_ke_hoach() == 0


# ---------------------------------------------------------------- ghi đè tháng


async def _ghi_de(plan_id: int, thang, overrides, nguoi: Optional[int] = None):
    async with AsyncSessionLocal() as s:
        plan = await lay(s, plan_id)
        await kps.override_months(
            s,
            [plan.months[t - 1] for t in thang],
            overrides=overrides,
            reason=LY_DO,
            user_id=nguoi,
        )
        await s.commit()


async def _bo_ghi_de(plan_id: int, thang: int, fields=None):
    async with AsyncSessionLocal() as s:
        plan = await lay(s, plan_id)
        await kps.reset_month_override(
            s, plan.months[thang - 1], fields=fields, user_id=None
        )
        await s.commit()


async def _cong(plan_id: int, thang: int, so: int):
    async with AsyncSessionLocal() as s:
        plan = await lay(s, plan_id)
        await kps.override_working_days(
            s, plan.months[thang - 1], working_days=so, reason=LY_DO, user_id=None
        )
        await s.commit()


async def test_vet_va_cau_tra_loi_dung_bang_so_da_luu(don_vi):
    """Gửi nhiều số lẻ hơn cột chứa được: vết phải là số đã lưu, không phải số đã gửi."""
    pid = await lap(don_vi, 120, sla_target=72.556, response_time_target=1.255)
    assert (await vet(pid))[-1].changes["sla_target"]["new"] == 72.56
    plan = await _sua(pid, sla_target=81.237, response_time_target=2.344)
    kh = await doc(pid)
    assert (kh["sla"], kh["gio"]) == (81.24, 2.34)
    assert (float(plan.sla_target), float(plan.response_time_target)) == (81.24, 2.34)
    vua_sua = (await vet(pid))[-1].changes
    assert vua_sua["sla_target"] == {"old": 72.56, "new": 81.24}
    assert vua_sua["response_time_target"] == {"old": 1.26, "new": 2.34}

    await _ghi_de(pid, [9], {"win_rate": 82.551})
    assert (await doc(pid))["hang_thang"][8].win_rate == Decimal("82.55")
    o = (await vet(pid))[-1].changes["month_9.win_rate"]
    assert o["new"] == {"value": 82.55, "overridden": True}


async def test_ghi_de_muc_tieu_thang(don_vi, admin_user_in_db):
    pid = await lap(don_vi, 1200)
    truoc = (await doc(pid))["hang_thang"][7]
    await _ghi_de(pid, [8], {"consultations_daily": 25}, admin_user_in_db["id"])
    await _ghi_de(pid, [8], {"conversion_rate": 20.5}, admin_user_in_db["id"])
    thang = (await doc(pid))["hang_thang"][7]
    assert (thang.consultations_daily, thang.conversion_rate) == (25, Decimal("20.50"))
    assert set(thang.overridden_fields) == {"consultations_daily", "conversion_rate"}
    assert thang.win_rate == truoc.win_rate
    assert (thang.override_reason, thang.overridden_by) == (
        LY_DO,
        admin_user_in_db["id"],
    )
    dong = (await vet(pid))[-1]
    assert dong.action == "month_overridden"
    assert list(dong.changes) == ["month_8.conversion_rate"]


async def test_dat_lai_dung_so_cu_voi_ly_do_moi_thi_van_co_vet(don_vi, admin_user_in_db):
    """Lý do, người đặt và giờ của lần trước bị thay, nên vết phải giữ được cả hai lần."""
    pid = await lap(don_vi, 1200)

    async def dat(ham, ly_do, **o):
        async with AsyncSessionLocal() as s:
            plan = await lay(s, pid)
            muc = plan.months[7]
            if ham is kps.override_months:
                muc = [muc]
            await ham(s, muc, reason=ly_do, user_id=admin_user_in_db["id"], **o)
            await s.commit()

    for ham, ten, gia_tri, o in (
        (
            kps.override_months,
            "conversion_rate",
            20.5,
            {"overrides": {"conversion_rate": 20.5}},
        ),
        (kps.override_working_days, "working_days", 10, {"working_days": 10}),
    ):
        await dat(ham, "Lý do thứ nhất", **o)
        await dat(ham, "Lý do thứ hai", **o)
        thang = (await doc(pid))["hang_thang"][7]
        assert thang.override_reason == "Lý do thứ hai"
        mot, hai = (await vet(pid))[-2:]
        assert [d.reason for d in (mot, hai)] == ["Lý do thứ nhất", "Lý do thứ hai"]
        assert hai.actor_user_id == admin_user_in_db["id"]
        nhu_cu = {"value": gia_tri, "overridden": True}
        assert hai.changes == {f"month_8.{ten}": {"old": nhu_cu, "new": nhu_cu}}


async def test_thang_khong_ghi_de_duoc(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60}, 9)
    cb = await id_cua(don_vi, a)
    for viec in (
        _ghi_de(pid, [6], {"win_rate": 1}),
        _cong(pid, 6, 5),
        _bo_ghi_de(pid, 6),
    ):
        await _bi_chan(viec, "KPI_MONTH_CLOSED")
    for viec in (_ghi_de(cb, [8], {"win_rate": 1}), _cong(cb, 8, 5), _bo_ghi_de(cb, 8)):
        await _bi_chan(viec, "KPI_MONTH_NOT_ALLOCATED")
    await _bi_chan(_ghi_de(cb, [9, 8], {"win_rate": 1}), "KPI_MONTH_NOT_ALLOCATED")
    assert (await doc(cb))["hang_thang"][8].overridden_fields == {}


@pytest.mark.parametrize(
    "sai",
    [
        {"enrollment_target": 5},
        {"consultations_daily": 2.5},
        {"consultations_daily": -1},
        {"consultations_daily": float("nan")},
        {"consultations_daily": 1e12},
        {"win_rate": 100.5},
        {"conversion_rate": float("nan")},
    ],
)
async def test_gia_tri_ghi_de_sai(don_vi, sai):
    pid = await lap(don_vi, 100)
    await _bi_chan(_ghi_de(pid, [8], sai), "KPI_OVERRIDE_INVALID")


async def test_bo_ghi_de_ngay_cong_thi_tra_ve_lich(don_vi):
    pid = await lap(don_vi, 1200)
    lich = await doc(pid)
    await _cong(pid, 8, 10)
    ghi = await doc(pid)
    assert (ghi["cong"][7], ghi["tu_van"][7] > lich["tu_van"][7]) == (10, True)
    await _bo_ghi_de(pid, 8)
    sau = await doc(pid)
    assert (sau["cong"], sau["tu_van"]) == (lich["cong"], lich["tu_van"])
    assert sau["hang_thang"][7].overridden_by is None


async def test_bo_mot_o_thi_giu_o_kia(don_vi):
    pid = await lap(don_vi, 1200)
    lich = await doc(pid)
    await _ghi_de(pid, [8], {"consultations_daily": 25})
    await _cong(pid, 8, 10)
    await _bo_ghi_de(pid, 8, ["working_days"])
    sau = await doc(pid)
    assert (sau["cong"][7], sau["tu_van"][7]) == (lich["cong"][7], 25)
    assert sau["hang_thang"][7].override_reason == LY_DO
    await _bi_chan(_bo_ghi_de(pid, 8, ["la"]), "KPI_OVERRIDE_INVALID")


async def test_tra_ve_thi_bo_luon_ghi_de_cua_thang_ay(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    await _ghi_de(cb, [9], {"consultations_daily": 25})
    await tra_ve(cb)
    thang = (await doc(cb))["hang_thang"][8]
    assert (thang.overridden_fields, thang.consultations_daily) == ({}, None)


async def test_tra_ve_thi_vet_ke_cac_so_dat_tay_bi_bo(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    lich = (await doc(cb))["cong"][10]
    await _ghi_de(cb, [8, 10], {"consultations_daily": 30})
    await _cong(cb, 11, 10)
    await tra_ve(cb, 9)
    dong = (await vet(cb))[-1]
    assert (dong.action, dong.reason) == ("released", LY_DO)
    assert {k: v for k, v in dong.changes.items() if k.startswith("month_")} == {
        "month_10.consultations_daily": {
            "old": {"value": 30, "overridden": True},
            "new": {"value": None, "overridden": False},
        },
        "month_11.working_days": {
            "old": {"value": 10, "overridden": True},
            "new": {"value": lich, "overridden": False},
        },
    }
    assert "monthly_targets" in dong.changes


# ---------------------------------------------------------------- lịch sử


async def test_lich_su_don_vi_kem_ca_can_bo_da_tra_het(don_vi, admin_user_in_db):
    toi = admin_user_in_db["id"]
    a, b = await them_can_bo(2, don_vi)
    pid = await lap(don_vi, 100, created_by=toi)
    await giao(pid, {a: 20, b: 30}, nguoi=toi)
    cu = await id_cua(don_vi, a)
    await tra_ve(cu, 7, nguoi=toi)
    async with AsyncSessionLocal() as s:
        ca = await kps.list_plan_history(s, await lay(s, pid), limit=50)
        rieng = await kps.list_plan_history(
            s, await s.get(models.KpiPlan, cu), limit=50
        )
        mot = await kps.list_plan_history(s, await lay(s, pid), limit=1)
    assert [(d["action"], d["officer_id"]) for d in ca] == [
        ("released", a),
        ("allocated", b),
        ("allocated", a),
        ("created", None),
    ]
    assert [d["action"] for d in rieng] == ["released", "allocated"]
    assert len(mot) == 1
    assert ca[0]["officer_name"] == "Cán bộ 1" and ca[0]["reason"] == LY_DO
    assert {d["actor_name"] for d in ca} != {None}


@pytest.mark.parametrize("ngoai", ["loai_khac", "don_vi_khac", "nam_khac"])
async def test_lich_su_khong_lay_dong_ngoai_ke_hoach(don_vi, seed_other_unit, ngoai):
    """Sổ nhật ký dùng chung cho mọi loại dữ liệu, mã số hai loại có thể trùng."""
    await dung_lich_nghi(NAM + 1)
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 20})
    cb = await id_cua(don_vi, a)
    if ngoai == "loai_khac":
        async with AsyncSessionLocal() as s:
            s.add_all(
                models.EntityAuditLog(
                    entity_type="Lead", entity_id=i, action="assigned"
                )
                for i in (pid, cb)
            )
            await s.commit()
    elif ngoai == "don_vi_khac":
        await lap(seed_other_unit["unit_id"], 100)
    else:
        await lap(don_vi, 100, nam=NAM + 1)
    async with AsyncSessionLocal() as s:
        assert len((await s.scalars(select(models.EntityAuditLog.id))).all()) > 2
        ca = await kps.list_plan_history(s, await lay(s, pid), limit=50)
        rieng = await kps.list_plan_history(
            s, await s.get(models.KpiPlan, cb), limit=50
        )
    assert [(d["action"], d["plan_id"]) for d in ca] == [
        ("allocated", cb),
        ("created", pid),
    ]
    assert [(d["action"], d["plan_id"]) for d in rieng] == [("allocated", cb)]


# ---------------------------------------------------------------- điền thực đạt


async def _tu_van(unit_id: int, officer_id: int, ngay, moi_ngay: int = 10) -> None:
    async with AsyncSessionLocal() as s:
        lead = models.Lead(
            full_name="Thí sinh thử",
            phone="0900000001",
            source="test",
            unit_id=unit_id,
            assigned_officer_id=officer_id,
        )
        s.add(lead)
        await s.flush()
        s.add_all(
            models.Consultation(
                lead_id=lead.id,
                officer_id=officer_id,
                method="phone",
                consultation_date=datetime(NAM, 7, d, 9, k, tzinfo=kps.VN_TZ),
            )
            for d in ngay
            for k in range(moi_ngay)
        )
        await s.commit()


async def _dien(plan_id: int, thang: int = 7) -> models.KpiPlanMonth:
    async with AsyncSessionLocal() as s:
        await kps.fill_month_actuals(s, plan_id, thang, allow_current_month=True)
        await s.commit()
    return (await doc(plan_id))["hang_thang"][thang - 1]


async def test_trung_binh_tu_van_chia_cho_ngay_cong_da_qua(don_vi, monkeypatch):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    ngay = [d for d in range(1, 9) if date(NAM, 7, d).weekday() != 6][:5]
    await _tu_van(don_vi, a, ngay)

    dung_dong_ho(monkeypatch, 7, 1)
    assert (await _dien(pid)).actual_consultations_avg is None, "chưa có ngày công nào"
    dung_dong_ho(monkeypatch, 7, ngay[4])
    thang = await _dien(pid)
    assert thang.actual_consultations_avg == Decimal("10.00"), "hôm nay chưa trọn ngày"
    await _cong(pid, 7, 2)
    assert (await _dien(pid)).actual_consultations_avg == Decimal("20.00")
    dung_dong_ho(monkeypatch, 8, 1)
    assert (await _dien(pid)).actual_consultations_avg == Decimal("25.00")

    # Làm cả chủ nhật, nhiều hơn lịch: tháng đang chạy chỉ chia cho những ngày đã qua,
    # xong tháng thì chia cho đúng số đã đặt.
    dung_dong_ho(monkeypatch, 7, ngay[4])
    await _cong(pid, 7, 30)
    assert (await _dien(pid)).actual_consultations_avg == Decimal("10.00")
    dung_dong_ho(monkeypatch, 8, 1)
    assert (await _dien(pid)).actual_consultations_avg == Decimal("1.67")


async def test_tac_vu_dem_cho_nguoi_dang_sua_roi_moi_doc_ngay_cong(don_vi, monkeypatch):
    """Đọc trước khi khoá thì trung bình chia cho số ngày công vừa bị thay."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    ngay = [d for d in range(1, 9) if date(NAM, 7, d).weekday() != 6][:5]
    await _tu_van(don_vi, a, ngay)
    dung_dong_ho(monkeypatch, 7, ngay[4])
    async with AsyncSessionLocal() as s1:
        plan = await lay(s1, pid)
        await kps.override_working_days(
            s1, plan.months[6], working_days=2, reason=LY_DO, user_id=None
        )
        (thang,) = await _nguoi_sau_phai_cho(s1, _dien(pid))
    assert thang.actual_consultations_avg == Decimal("20.00")
    assert thang.working_days == 2


async def test_dung_han_tinh_theo_gio_cua_don_vi(don_vi, monkeypatch):
    """Nâng số giờ phản hồi của đơn vị thì cán bộ đã giao được tính theo số mới."""
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200, response_time_target=2)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    luc = datetime(NAM, 7, 2, 8, tzinfo=kps.VN_TZ)
    async with AsyncSessionLocal() as s:
        lead = models.Lead(
            full_name="Thí sinh thử",
            phone="0900000001",
            source="test",
            unit_id=don_vi,
            assigned_officer_id=a,
            assigned_at=luc,
        )
        s.add(lead)
        await s.flush()
        s.add(
            models.Consultation(
                lead_id=lead.id,
                officer_id=a,
                method="phone",
                consultation_date=luc + timedelta(hours=3),
            )
        )
        await s.commit()
    assert (await _dien(cb)).actual_sla_compliance_rate == Decimal("0.00")
    await _sua(pid, response_time_target=4)
    assert (await doc(cb))["gio"] == 2.0, "bản chép ở kế hoạch cán bộ không ai đọc"
    assert (await _dien(cb)).actual_sla_compliance_rate == Decimal("100.00")


async def test_dien_thuc_dat_khong_doi_chi_tieu(don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 1200)
    await giao(pid, {a: 60})
    cb = await id_cua(don_vi, a)
    truoc = [(await doc(i))["thang"] for i in (pid, cb)]
    for i in (pid, cb):
        for thang in (6, 7):
            await _dien(i, thang)
    assert [(await doc(i))["thang"] for i in (pid, cb)] == truoc
    async with AsyncSessionLocal() as s:
        assert (await s.scalar(select(models.KpiConfig.id).limit(1))) is None
