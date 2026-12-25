# tests/api/test_kpi_officer_pages.py
"""
Chỉ tiêu trên trang cán bộ và trang đội, gọi qua HTTP như trình duyệt.

Mọi con số trên các trang này phải là số người dùng đã đặt; chưa đặt thì trống.
"""
from datetime import datetime

import pytest
from sqlalchemy import event, select, update

from app import models
from app.repositories.kpi_repository import KpiRepository
from app.services import kpi_planning_service as kps
from app.services import kpi_service
from app.services.kpi_resolver import load_officer_years
from app.utils import datetime_helpers
from tests._kpi_cases import (
    NAM,
    VN_TZ,
    chi_dung_token,
    dung_dong_ho,
    dung_lich_nghi,
    giao,
    id_cua,
    lap,
    lay,
    nhap_hoc,
    them_can_bo,
    tra_ve,
)
from tests.conftest import AsyncSessionLocal, _get_token_headers, engine

TRANG = "/api/officer/dashboard"
BANG_THANG = "/api/officer/my-kpi-plan"
GOI_Y = "/api/officer/recommendations"
KY_LOC = {"start_date": f"{NAM}-07-01", "end_date": f"{NAM}-07-15"}
SUY_RA = (
    "remaining",
    "months_left",
    "monthly_target",
    "status",
    "on_track",
    "surplus",
    "expected_progress_pct",
)


@pytest.fixture
async def don_vi(seed_lead_dependencies, monkeypatch) -> int:
    dung_dong_ho(monkeypatch, 7)
    await dung_lich_nghi(NAM)
    return seed_lead_dependencies["unit_id"]


async def _mo(client, headers, duong: str = TRANG, **loc) -> dict:
    loc = {**({"fiscal_year": NAM} if duong == BANG_THANG else KY_LOC), **loc}
    r = await client.get(duong, headers=headers, params=loc)
    assert r.status_code == 200, r.text
    return r.json()


async def _them(*hang) -> None:
    async with AsyncSessionLocal() as s:
        s.add_all(hang)
        await s.commit()


async def _don_vi_con(cha: int, ma: int = 100) -> int:
    await _them(
        models.OrganizationUnit(id=ma, name="Tổ thử", type="Department", parent_id=cha)
    )
    return ma


def _dinh_muc(so, unit_id=None, officer_id=None, ma="consultations_daily", **o):
    ky = "daily" if ma in ("consultations_daily", "response_time_hours") else "monthly"
    return models.KpiConfig(
        kpi_code=ma,
        target_value=so,
        period_type=ky,
        unit_id=unit_id,
        officer_id=officer_id,
        is_active=True,
        **o,
    )


async def _ghi_de_thang_7(client, headers, plan_id: int, **o) -> None:
    async with AsyncSessionLocal() as s:
        from app.repositories.kpi_planning_repository import KpiPlanningRepository

        plan = await KpiPlanningRepository(s).get_plan_by_id(plan_id, with_months=True)
        month_id = next(m.id for m in plan.months if m.month == 7)
    r = await client.put(
        f"/api/admin/kpi-planning/months/{month_id}/override",
        headers=headers,
        json={"overrides": o, "reason": "Họp phòng"},
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- chưa giao cho ai


@pytest.mark.parametrize("co_ke_hoach", [False, True])
async def test_chua_giao_cho_ai_thi_moi_trang_van_mo_duoc(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
    admin_token_headers,
    co_ke_hoach,
):
    """Tình trạng của mọi cán bộ vào đúng ngày đưa bản này lên."""
    chi_dung_token(client)
    if co_ke_hoach:
        await lap(don_vi, 1200)

    toi = await _mo(client, officer_token_headers)
    assert toi["annual_progress"] is None
    muc_tieu = toi["kpis"]["metric_targets"]
    assert (muc_tieu["enrollments_monthly"], muc_tieu["enrollments_annual"]) == (
        None,
        None,
    )
    assert toi["kpis"]["consultations_target"] == 10

    doi = await _mo(client, manager_token_headers, scope="unit")
    truong = await _mo(client, admin_token_headers, scope="organization")
    loc_don_vi = await _mo(
        client, admin_token_headers, scope="organization", unit_id=don_vi
    )
    for trang in (doi, truong, loc_don_vi):
        nam = trang["annual_progress"]
        if co_ke_hoach:
            assert (nam["annual_target"], nam["allocated_target"]) == (1200, 0)
        else:
            assert nam is None

    goi_y = await client.get(GOI_Y, headers=officer_token_headers, params=KY_LOC)
    assert goi_y.status_code == 200, goi_y.text


async def test_khong_ai_dang_lam_thi_trang_doi_van_mo_duoc(
    client, don_vi, admin_token_headers
):
    await lap(don_vi, 1200)
    trang = await _mo(client, admin_token_headers, scope="organization")
    assert trang["annual_progress"] is None


async def test_bang_thang_cua_nguoi_chua_duoc_giao(
    client, don_vi, officer_user_in_db, officer_token_headers
):
    """Không lấy tạm kế hoạch đơn vị: 1.200 em không phải việc của một người."""
    trong = await _mo(client, officer_token_headers, BANG_THANG)
    assert (trong["annual_target"], len(trong["months"])) == (None, 12)
    assert {m["working_days"] for m in trong["months"]} == {None}

    await lap(don_vi, 1200)
    await nhap_hoc(
        don_vi, officer_user_in_db["id"], datetime(NAM, 3, 4, 9, tzinfo=VN_TZ)
    )
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert (bang["annual_target"], bang["achieved_ytd"], bang["progress_pct"]) == (
        None,
        1,
        0,
    )
    assert {m["enrollment_target"] for m in bang["months"]} == {None}
    assert {m["consultations_daily"] for m in bang["months"]} == {10}
    assert all(m["working_days"] > 0 for m in bang["months"])


# ---------------------------------------------------------------- một nguồn số


async def test_the_va_bang_thang_cung_mot_so(
    client, don_vi, officer_user_in_db, officer_token_headers, admin_token_headers
):
    """Định mức phòng là 30: thẻ và bảng theo tháng cùng ghi 30, tháng nào cũng vậy."""
    chi_dung_token(client)
    await _them(_dinh_muc(30, don_vi), _dinh_muc(15, ma="conversion_rate"))
    ke_hoach = await lap(don_vi, 1200)
    await giao(ke_hoach, {officer_user_in_db["id"]: 60})

    trang = await _mo(client, officer_token_headers)
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert trang["kpis"]["consultations_target"] == 30
    assert {m["consultations_daily"] for m in bang["months"]} == {30}
    thang_7 = bang["months"][6]
    assert thang_7["consultations_monthly_total"] == 30 * thang_7["working_days"]
    assert (
        trang["kpis"]["metric_targets"]["enrollments_monthly"]
        == thang_7["enrollment_target"]
        > 0
    )
    assert trang["annual_progress"]["annual_target"] == bang["annual_target"] == 60
    assert [m["enrollment_target"] for m in bang["months"][:6]] == [None] * 6

    # Quản lý ghi đè tháng 7 trên kế hoạch ĐƠN VỊ: cán bộ thấy đúng số ấy.
    await _ghi_de_thang_7(
        client,
        admin_token_headers,
        ke_hoach,
        consultations_daily=25,
        conversion_rate=20,
        win_rate=40,
    )
    kpis = (await _mo(client, officer_token_headers))["kpis"]
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert kpis["consultations_target"] == 25
    thang = {
        m["month"]: (m["consultations_daily"], m["conversion_rate"], m["win_rate"])
        for m in bang["months"]
    }
    assert (thang[7], thang[8]) == ((25, 20, 40), (30, 15, 33))
    assert kpis["metric_targets"]["win_rate"] == 40


async def test_so_cua_may_o_ban_cu_khong_con_hien(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
):
    """
    Bản cũ để lại: chỉ tiêu năm kiểu cũ ở ba cấp, hàng tháng tự sinh từ kế hoạch, và
    hàng mang mã nhập học ở trang Cấu hình. Không hàng nào được đổi số trên màn hình.
    """
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    ke_hoach = await lap(don_vi, 1200)
    thang_7 = {"effective_year": NAM, "effective_month": 7}
    await _them(
        *(
            models.KpiTarget(
                kpi_code="enrollments_annual",
                fiscal_year=NAM,
                annual_target=so,
                unit_id=u,
                officer_id=o,
                is_active=True,
            )
            for so, u, o in ((90, don_vi, None), (91, don_vi, toi), (92, None, None))
        ),
        _dinh_muc(77, don_vi, toi, source_plan_id=ke_hoach, **thang_7),
        _dinh_muc(48, don_vi, toi, ma="enrollments_monthly", **thang_7),
        _dinh_muc(49, don_vi, ma="enrollments_monthly"),
    )

    toi_thay = await _mo(client, officer_token_headers)
    assert toi_thay["annual_progress"] is None
    assert toi_thay["kpis"]["metric_targets"]["enrollments_monthly"] is None
    assert toi_thay["kpis"]["consultations_target"] == 10
    doi = await _mo(client, manager_token_headers, scope="unit")
    assert doi["annual_progress"]["annual_target"] == 1200


async def test_hai_dinh_muc_lo_trung_thi_lay_hang_moi_nhat(
    client, don_vi, officer_user_in_db, officer_token_headers
):
    """Cơ sở dữ liệu chưa chặn được hai hàng cùng đơn vị; đọc thì không được đổ lỗi."""
    await _them(_dinh_muc(18, don_vi))
    await _them(_dinh_muc(24, don_vi))
    trang = await _mo(client, officer_token_headers)
    assert trang["kpis"]["consultations_target"] == 24


async def test_doi_muc_lien_he_cua_don_vi_thi_ai_cung_thay(
    client, don_vi, officer_user_in_db, admin_token_headers
):
    """Đã giao hay chưa cũng đọc cùng một nguồn, không đọc bản chép lúc giao."""
    (chua_giao,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 1200)
    await giao(ke_hoach, {officer_user_in_db["id"]: 60})
    r = await client.put(
        f"/api/admin/kpi-planning/plans/{ke_hoach}",
        headers=admin_token_headers,
        json={"sla_target": 90, "response_time_target": 4, "reason": "Họp phòng"},
    )
    assert r.status_code == 200, r.text
    for ai in (officer_user_in_db["id"], chua_giao):
        kpis = (
            await _mo(client, admin_token_headers, scope="personal", officer_id=ai)
        )["kpis"]
        assert (
            kpis["metric_targets"]["sla_compliance_rate"],
            kpis["avg_response_time_target"],
        ) == (90, 4)


async def test_khong_tra_so_suy_ra_tu_thuc_dat(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
):
    chi_dung_token(client)
    ke_hoach = await lap(don_vi, 1200)
    await giao(ke_hoach, {officer_user_in_db["id"]: 60})
    for trang in (
        await _mo(client, officer_token_headers),
        await _mo(client, manager_token_headers, scope="unit"),
    ):
        nam = trang["annual_progress"]
        assert (nam["achieved_ytd"], nam["progress_pct"]) == (0, 0)
        assert [nam[o] for o in SUY_RA] == [None] * len(SUY_RA)


async def test_so_em_da_nhap_hoc_o_the_bang_thang_va_trang_doi(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
):
    """
    Cả năm thì thẻ và bảng theo tháng là một số, đếm ngay. Từng tháng thì chờ tác vụ đêm
    điền, chưa điền thì trống.
    """
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    (dong_nghiep,) = await them_can_bo(1, don_vi)
    await giao(await lap(don_vi, 100), {toi: 40, dong_nghiep: 20})
    await nhap_hoc(don_vi, toi, *(datetime(NAM, 7, d, 9, tzinfo=VN_TZ) for d in (3, 9)))
    await nhap_hoc(don_vi, dong_nghiep, datetime(NAM, 7, 4, 9, tzinfo=VN_TZ))

    def nam(trang):
        o = trang["annual_progress"]
        return o["annual_target"], o["achieved_ytd"], o["progress_pct"]

    assert nam(await _mo(client, officer_token_headers)) == (40, 2, 5)
    assert nam(await _mo(client, manager_token_headers, scope="unit")) == (100, 3, 3)
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert {m["enrollment_actual"] for m in bang["months"]} == {None}
    dau_bang = (bang["annual_target"], bang["achieved_ytd"], bang["progress_pct"])
    assert dau_bang == (40, 2, 5)

    async with AsyncSessionLocal() as s:
        await kps.fill_month_actuals(
            s, await id_cua(don_vi, toi), 7, allow_current_month=True
        )
        await s.commit()
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    da_dien = {
        m["month"]: (m["enrollment_actual"], m["consultations_actual_avg"])
        for m in bang["months"]
        if m["enrollment_actual"] is not None
    }
    assert da_dien == {7: (2, 0)}


async def test_so_da_nhap_hoc_di_kem_ngay_dem_toi(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
    monkeypatch,
):
    """
    Thẻ năm đếm tới ngày cuối của kỳ đang lọc, bảng theo tháng đếm tới hôm nay. Hai số
    có thể khác nhau, nên số nào cũng phải nói nó tính tới ngày nào, và đếm đúng tới hết
    ngày ấy theo giờ Việt Nam: 3 giờ sáng 1/7 không thuộc số "tính tới 30/6".
    """
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    await giao(await lap(don_vi, 100), {toi: 40})
    moc = ((6, 20, 9), (7, 1, 3), (7, 10, 9), (7, 15, 23), (7, 16, 1))
    await nhap_hoc(don_vi, toi, *(datetime(NAM, *luc, tzinfo=VN_TZ) for luc in moc))

    async def the_nam(headers, dau: str, cuoi: str, **loc) -> tuple:
        ky = {"start_date": f"{NAM}-{dau}", "end_date": f"{NAM}-{cuoi}"}
        nam = (await _mo(client, headers, **ky, **loc))["annual_progress"]
        return nam["achieved_ytd"], nam["as_of"]

    for headers, loc in (
        (officer_token_headers, {}),
        (manager_token_headers, {"scope": "unit"}),
    ):
        ky_da_qua = await the_nam(headers, "06-01", "06-30", **loc)
        assert ky_da_qua == (1, f"{NAM}-06-30")
        # Kỳ kết thúc ở ngày chưa tới thì cũng chỉ đếm tới hôm nay.
        assert await the_nam(headers, "07-01", "07-31", **loc) == (4, f"{NAM}-07-15")

    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert (bang["achieved_ytd"], bang["as_of"]) == (4, f"{NAM}-07-15")
    nam_cu = await _mo(client, officer_token_headers, BANG_THANG, fiscal_year=NAM - 1)
    assert nam_cu["as_of"] == f"{NAM - 1}-12-31"

    # Đang đếm thì qua nửa đêm: ngày ghi cạnh con số vẫn là ngày đã đếm tới.
    for ham in ("count_enrollments_ytd", "count_enrollments_ytd_batch"):
        _dem_qua_nua_dem(monkeypatch, ham)
    dung_dong_ho(monkeypatch, 7)
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert (bang["achieved_ytd"], bang["as_of"]) == (4, f"{NAM}-07-15")
    for headers, loc in (
        (officer_token_headers, {}),
        (manager_token_headers, {"scope": "unit"}),
    ):
        dung_dong_ho(monkeypatch, 7)
        assert await the_nam(headers, "07-01", "07-31", **loc) == (4, f"{NAM}-07-15")


async def test_ky_loc_keo_sang_nam_sau_thi_chi_tieu_va_so_dat_cung_mot_nam(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
    monkeypatch,
):
    """
    Cuối tháng 12 xem kỳ kéo tới hết tháng 1: thẻ nói về năm của ngày cuối kỳ. Năm ấy
    chưa bắt đầu thì đã đạt là 0, không ghép chỉ tiêu năm sau với số em của năm nay.
    """
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    await dung_lich_nghi(NAM + 1)
    await giao(await lap(don_vi, 100), {toi: 40})
    dung_dong_ho(monkeypatch, 12, 25)
    await giao(await lap(don_vi, 90, NAM + 1), {toi: 50})
    await nhap_hoc(don_vi, toi, datetime(NAM, 12, 10, 9, tzinfo=VN_TZ))
    ky = {"start_date": f"{NAM}-12-01", "end_date": f"{NAM + 1}-01-31"}

    async def the_nam(headers, **loc) -> tuple:
        nam = (await _mo(client, headers, **ky, **loc))["annual_progress"]
        o = ("fiscal_year", "annual_target", "achieved_ytd", "as_of")
        return tuple(nam[ten] for ten in o)

    ca_nhan = await the_nam(officer_token_headers)
    ca_doi = await the_nam(manager_token_headers, scope="unit")
    assert ca_nhan == (NAM + 1, 50, 0, f"{NAM}-12-25")
    assert ca_doi == (NAM + 1, 90, 0, f"{NAM}-12-25")


def _dem_qua_nua_dem(monkeypatch, ham: str) -> None:
    dem_that = getattr(KpiRepository, ham)

    async def dem_cham(self, *o, **k):
        dung_dong_ho(monkeypatch, 7, 16)
        return await dem_that(self, *o, **k)

    monkeypatch.setattr(KpiRepository, ham, dem_cham)


async def test_em_nhap_hoc_ra_giao_thua_chi_tinh_vao_nam_moi(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
):
    """3 giờ sáng 1/1 giờ Việt Nam vẫn là ngày cuối năm cũ theo giờ quốc tế."""
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    await giao(await lap(don_vi, 100), {toi: 40})
    await nhap_hoc(don_vi, toi, datetime(NAM, 1, 1, 3, tzinfo=VN_TZ))
    so = {}
    for nam in (NAM, NAM - 1):
        bang = await _mo(client, officer_token_headers, BANG_THANG, fiscal_year=nam)
        so[nam] = bang["achieved_ytd"]
    assert so == {NAM: 1, NAM - 1: 0}
    ky = {"start_date": f"{NAM}-01-01", "end_date": f"{NAM}-01-31"}
    for headers, loc in (
        (officer_token_headers, {}),
        (manager_token_headers, {"scope": "unit"}),
    ):
        the_nam = (await _mo(client, headers, **ky, **loc))["annual_progress"]
        assert the_nam["achieved_ytd"] == 1, loc


# ---------------------------------------------------------------- trang đội


async def test_doi_chi_mot_nguoi_van_la_trang_doi(
    client, don_vi, officer_user_in_db, manager_token_headers, admin_token_headers
):
    """Rẽ trang theo điều người xem CHỌN, không theo số cán bộ tình cờ đang có."""
    chi_dung_token(client)
    toi = officer_user_in_db["id"]
    await giao(await lap(don_vi, 1200), {toi: 60})

    doi = await _mo(client, manager_token_headers, scope="unit")
    assert (
        doi["annual_progress"]["annual_target"],
        doi["annual_progress"]["allocated_target"],
    ) == (1200, 60)
    chon = await _mo(client, manager_token_headers, scope="unit", officer_id=toi)
    assert (
        chon["annual_progress"]["annual_target"],
        chon["annual_progress"]["allocated_target"],
    ) == (60, None)


async def test_chi_tieu_doi_la_tong_ke_hoach_don_vi(
    client, don_vi, officer_user_in_db, manager_token_headers, admin_token_headers
):
    chi_dung_token(client)
    con = await _don_vi_con(don_vi)
    await _them(
        models.OrganizationUnit(id=300, name="Phòng khác", type="Faculty"),
    )
    (o_con,) = await them_can_bo(1, con)
    ke_hoach = await lap(don_vi, 1200)
    ke_hoach_con = await lap(con, 400)
    await lap(300, 50)
    await giao(ke_hoach, {officer_user_in_db["id"]: 60})
    await giao(ke_hoach_con, {o_con: 45})

    async def so(headers, **loc):
        nam = (await _mo(client, headers, **loc))["annual_progress"]
        return nam["annual_target"], nam["allocated_target"]

    # Phần của đơn vị con đã nằm trong đơn vị cha.
    assert await so(manager_token_headers, scope="unit") == (1200, 105)
    assert await so(admin_token_headers, scope="organization", unit_id=con) == (400, 45)
    assert await so(admin_token_headers, scope="organization") == (1250, 105)


async def test_nguoi_da_nghi_van_giu_cho_trong_phan_da_giao(
    client, don_vi, officer_user_in_db, manager_token_headers
):
    (nghi,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 120)
    await giao(ke_hoach, {officer_user_in_db["id"]: 60, nghi: 60})
    await tra_ve(await id_cua(don_vi, nghi), 8)
    con_giu = await id_cua(don_vi, nghi)
    async with AsyncSessionLocal() as s:
        (await s.get(models.User, nghi)).status = "inactive"
        await s.commit()
        giu = (await s.get(models.KpiPlan, con_giu)).annual_enrollment_target
    assert 0 < giu < 60
    doi = await _mo(client, manager_token_headers, scope="unit")
    assert doi["annual_progress"]["allocated_target"] == 60 + giu


async def test_muc_tieu_tu_van_cua_doi_la_tong_tung_nguoi(
    client, don_vi, officer_user_in_db, manager_token_headers
):
    con = await _don_vi_con(don_vi)
    (rieng,) = await them_can_bo(1, don_vi)
    await them_can_bo(1, con)
    await _them(_dinh_muc(20, don_vi), _dinh_muc(35, don_vi, rieng), _dinh_muc(12, con))
    doi = await _mo(client, manager_token_headers, scope="unit")
    assert doi["kpis"]["consultations_target"] == 20 + 35 + 12


async def test_dem_nguoi_khong_lam_tang_so_cau_truy_van(don_vi):
    ke_hoach = await lap(don_vi, 1200)
    da_co: list = []

    async def dem_truy_van() -> int:
        moi = await them_can_bo(3, don_vi)
        await giao(ke_hoach, {o: 10 for o in moi})
        da_co.extend(moi)
        so = []

        def _dem(*_a, **_k):
            so.append(1)

        async with AsyncSessionLocal() as s:
            event.listen(engine.sync_engine, "before_cursor_execute", _dem)
            try:
                nam = await load_officer_years(s, {o: don_vi for o in da_co}, NAM)
                await kpi_service.team_annual_progress(
                    s,
                    officer_ids=da_co,
                    unit_ids=[don_vi],
                    period_end=datetime_helpers.today_vn(),
                )
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", _dem)
        assert len(nam) == len(da_co)
        return len(so)

    assert await dem_truy_van() == await dem_truy_van()


# ---------------------------------------------------------------- chuyển đơn vị


async def test_chuyen_don_vi_giua_nam_thi_so_cong_lai(
    client, don_vi, officer_user_in_db, officer_token_headers
):
    toi = officer_user_in_db["id"]
    await _them(models.OrganizationUnit(id=300, name="Phòng khác", type="Faculty"))
    ke_hoach, ke_hoach_moi = await lap(don_vi, 1200), await lap(300, 500)
    await giao(ke_hoach, {toi: 60})
    await tra_ve(await id_cua(don_vi, toi), 8)
    async with AsyncSessionLocal() as s:
        (await s.get(models.User, toi)).unit_id = 300
        cu = (
            await s.get(models.KpiPlan, await id_cua(don_vi, toi))
        ).annual_enrollment_target
        await s.commit()
    await giao(ke_hoach_moi, {toi: 40}, 8)

    trang = await _mo(client, officer_token_headers)
    bang = await _mo(client, officer_token_headers, BANG_THANG)
    assert trang["annual_progress"]["annual_target"] == cu + 40
    assert bang["annual_target"] == cu + 40
    so = [m["enrollment_target"] for m in bang["months"]]
    assert (so[:6], so[6]) == ([None] * 6, cu)
    assert sum(so[7:]) == 40


async def test_nguoi_da_chuyen_don_vi_thi_ai_xem_cung_ra_mot_bo_so(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    manager_token_headers,
    admin_token_headers,
    manager_other_unit_user_in_db,
    seed_other_unit,
):
    """
    Chỉ tiêu của một người là tổng các kế hoạch của người ấy ở MỌI đơn vị, ai xem cũng
    vậy: Quản lý đơn vị mới thấy cả phần giao ở đơn vị cũ. Trang của cán bộ đi theo đơn vị
    đang công tác, còn kế hoạch thì chỉ Quản lý của đơn vị lập ra nó mở được.
    """
    chi_dung_token(client)
    toi, moi = officer_user_in_db["id"], seed_other_unit["unit_id"]
    await giao(await lap(don_vi, 1200), {toi: 60})
    ke_hoach_cu = await id_cua(don_vi, toi)
    await _ghi_de_thang_7(
        client,
        admin_token_headers,
        ke_hoach_cu,
        consultations_daily=25,
    )
    await tra_ve(ke_hoach_cu, 8)
    async with AsyncSessionLocal() as s:
        (await s.get(models.User, toi)).unit_id = moi
        await s.commit()
    await giao(await lap(moi, 500), {toi: 40}, 8)
    quan_ly_moi = await _get_token_headers(client, manager_other_unit_user_in_db)
    chi_dung_token(client)

    cua_toi = await _mo(client, officer_token_headers, BANG_THANG)
    assert cua_toi["months"][6]["consultations_daily"] == 25
    assert cua_toi["months"][6]["enrollment_target"] > 0
    ho_xem = await _mo(client, quan_ly_moi, BANG_THANG, officer_id=toi)
    assert ho_xem == cua_toi
    for duong, loc in (
        (BANG_THANG, {"officer_id": toi}),
        (TRANG, {**KY_LOC, "scope": "unit", "officer_id": toi}),
    ):
        r = await client.get(duong, headers=manager_token_headers, params=loc)
        assert r.status_code == 404, r.text
    r = await client.get(
        f"/api/admin/kpi-planning/plans/{ke_hoach_cu}", headers=quan_ly_moi
    )
    assert r.status_code == 404


async def test_ban_cu_giao_chong_thang_thi_thuc_dat_cung_cong_ca_hai(
    client, don_vi, officer_user_in_db, officer_token_headers
):
    toi = officer_user_in_db["id"]
    await _them(models.OrganizationUnit(id=300, name="Phòng khác", type="Faculty"))
    await giao(await lap(don_vi, 1200), {toi: 60})
    cu, moi = await id_cua(don_vi, toi), await lap(300, 40)
    async with AsyncSessionLocal() as s:
        # Kế hoạch 12 tháng đã giao ở nơi khác: đường giao bây giờ không cho, bản cũ thì có.
        (await s.get(models.KpiPlan, moi)).officer_id = toi
        for ke_hoach, so_em, tu_van in ((cu, 2, 4.5), (moi, 3, 1.5)):
            await s.execute(
                update(models.KpiPlanMonth)
                .where(
                    models.KpiPlanMonth.plan_id == ke_hoach,
                    models.KpiPlanMonth.month == 7,
                )
                .values(actual_enrollments=so_em, actual_consultations_avg=tu_van)
            )
        await s.commit()
        theo_ke_hoach = (
            await s.execute(
                select(models.KpiPlanMonth.enrollment_target).where(
                    models.KpiPlanMonth.plan_id.in_((cu, moi)),
                    models.KpiPlanMonth.month == 7,
                )
            )
        ).scalars()
        chi_tieu = sum(theo_ke_hoach)
    thang_7 = (await _mo(client, officer_token_headers, BANG_THANG))["months"][6]
    assert thang_7["enrollment_target"] == chi_tieu
    assert (thang_7["enrollment_actual"], thang_7["consultations_actual_avg"]) == (5, 6)


@pytest.mark.parametrize(
    "don_vi_cu_con_giao, ngay_cu, luot_moi_ngay, ngay_cong",
    [(True, 5, 10, 15), (False, None, 15, 10)],
)
async def test_hai_ke_hoach_trong_thang_thi_chia_cho_ngay_cong_cua_nguoi(
    client,
    don_vi,
    officer_user_in_db,
    officer_token_headers,
    monkeypatch,
    don_vi_cu_con_giao,
    ngay_cu,
    luot_moi_ngay,
    ngay_cong,
):
    """
    Trong tháng 7 người ấy tư vấn 50 lượt ở đơn vị cũ, 100 lượt ở đơn vị mới. Ngày công
    đặt tay 5 và 10 ngày thì là 150 lượt trong 15 ngày; cộng hai số trung bình ra 20
    lượt mỗi ngày là sai. Đơn vị cũ đã trả tháng 7 thì ngày công theo đơn vị mới.
    """
    toi = officer_user_in_db["id"]
    await _them(models.OrganizationUnit(id=300, name="Phòng khác", type="Faculty"))
    await giao(await lap(don_vi, 1200), {toi: 60})
    cu, moi = await id_cua(don_vi, toi), await lap(300, 40)
    async with AsyncSessionLocal() as s:
        (await s.get(models.KpiPlan, moi)).officer_id = toi
        for unit_id, so_luot in ((don_vi, 50), (300, 100)):
            lead = models.Lead(
                full_name="Thí sinh thử",
                phone=f"09000003{so_luot:02d}",
                source="test",
                unit_id=unit_id,
                assigned_officer_id=toi,
            )
            s.add(lead)
            await s.flush()
            s.add_all(
                models.Consultation(
                    lead_id=lead.id,
                    officer_id=toi,
                    method="phone",
                    consultation_date=datetime(NAM, 7, 2, 9, 0, i % 60, tzinfo=VN_TZ),
                )
                for i in range(so_luot)
            )
        await s.commit()
    for ke_hoach, so in ((cu, ngay_cu), (moi, 10)):
        async with AsyncSessionLocal() as s:
            plan = await lay(s, ke_hoach)
            thang_7 = plan.months[6]
            if so is not None:
                await kps.override_working_days(
                    s, thang_7, working_days=so, reason="Theo lịch làm", user_id=None
                )
            elif not don_vi_cu_con_giao:
                thang_7.weight, thang_7.enrollment_target = 0, 0
            await s.commit()

    dung_dong_ho(monkeypatch, 8, 1)
    for ke_hoach in (cu, moi):
        async with AsyncSessionLocal() as s:
            await kps.fill_month_actuals(s, ke_hoach, 7)
            await s.commit()
    thang_7 = (await _mo(client, officer_token_headers, BANG_THANG))["months"][6]
    assert (thang_7["consultations_actual_avg"], thang_7["working_days"]) == (
        luot_moi_ngay,
        ngay_cong,
    )
    assert thang_7["consultations_monthly_total"] == 10 * ngay_cong
