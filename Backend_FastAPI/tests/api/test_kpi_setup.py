# tests/api/test_kpi_setup.py
"""
Bảng chỉ tiêu (``GET /api/admin/kpi-setup/coverage``): ai được xem, và những con số
người quản trị dựa vào để giao. Bảng nói còn bao nhiêu thì máy chủ phải nhận bấy nhiêu.
"""
from datetime import datetime

import pytest
from sqlalchemy import event, select

from app import models
from tests._kpi_cases import (
    NAM,
    VN_TZ,
    chi_dung_token,
    dung_dong_ho,
    dung_lich_nghi,
    giao,
    id_cua,
    lap,
    nhap_hoc,
    sua_can_bo,
    them_can_bo,
    tra_ve,
)
from tests.conftest import (
    AsyncSessionLocal,
    _create_user_and_role,
    _get_token_headers,
    engine,
)

BANG = "/api/admin/kpi-setup/coverage"
KE_HOACH = "/api/admin/kpi-planning/plans"
DON_VI_KHAC = 300
NHIEU_CUOI_NAM = [0.02] * 6 + [0.05, 0.05, 0.08, 0.1, 0.2, 0.4]


@pytest.fixture
async def don_vi(seed_lead_dependencies, monkeypatch) -> int:
    """Một đơn vị nằm trong phân phối ngành, lịch nghỉ đã đủ, hôm nay là 15/7."""
    dung_dong_ho(monkeypatch, 7)
    await dung_lich_nghi(NAM)
    unit_id = seed_lead_dependencies["unit_id"]
    async with AsyncSessionLocal() as s:
        nganh = models.ProgramOffering(
            offering_type="Ngành thử",
            program_id=seed_lead_dependencies["major_program_id"],
            is_active=True,
        )
        s.add(nganh)
        await s.flush()
        s.add(
            models.OfferingDistributionConfig(
                offering_id=nganh.id,
                unit_id=unit_id,
                weight=1,
                priority=1,
                is_active=True,
            )
        )
        await s.commit()
    return unit_id


async def _them_don_vi(ma: int = DON_VI_KHAC, cha=None, ten="Phòng khác") -> int:
    async with AsyncSessionLocal() as s:
        s.add(models.OrganizationUnit(id=ma, name=ten, type="Faculty", parent_id=cha))
        await s.commit()
    return ma


async def _bang(client, headers, nam: int = NAM) -> dict:
    r = await client.get(BANG, params={"fiscal_year": nam}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _cua(bang: dict, unit_id: int) -> dict:
    return next(u for u in bang["units"] if u["unit_id"] == unit_id)


def _nguoi(don_vi: dict, officer_id: int) -> dict:
    return next(o for o in don_vi["officers"] if o["officer_id"] == officer_id)


def _so(don_vi: dict) -> tuple:
    return tuple(
        don_vi[o] for o in ("annual_target", "allocated_target", "remaining_target")
    )


def _nhac(bang: dict) -> list:
    return [w["reason_code"] for w in bang["warnings"]]


# ---------------------------------------------------------------- ai được xem


async def test_chua_dang_nhap_thi_401(client):
    r = await client.get(BANG, params={"fiscal_year": NAM})
    assert r.status_code == 401


async def test_can_bo_va_nguoi_dung_thuong_thi_403(
    client, regular_user_token_headers, officer_token_headers
):
    chi_dung_token(client)
    for headers in (regular_user_token_headers, officer_token_headers):
        r = await client.get(BANG, params={"fiscal_year": NAM}, headers=headers)
        assert r.status_code == 403


async def test_quan_ly_chua_gan_don_vi_thi_403(client, setup_test_database):
    nguoi = {
        "username": "ql_khong_don_vi",
        "email": "ql_khong_don_vi@example.com",
        "password": "KhongDonVi!123",
        "role": "manager",
        "status": "active",
    }
    await _create_user_and_role(nguoi, "role:manager", unit_id=None)
    headers = await _get_token_headers(client, nguoi)
    r = await client.get(BANG, params={"fiscal_year": NAM}, headers=headers)
    assert r.status_code == 403, r.text


@pytest.mark.parametrize("nam", [None, 1900])
async def test_nam_thieu_hoac_sai_thi_422(client, admin_token_headers, nam):
    loc = {} if nam is None else {"fiscal_year": nam}
    r = await client.get(BANG, params=loc, headers=admin_token_headers)
    assert r.status_code == 422


async def test_quan_ly_chi_thay_don_vi_minh(
    client, don_vi, manager_token_headers, admin_token_headers
):
    chi_dung_token(client)
    khac = await _them_don_vi()
    (a,), (b,) = await them_can_bo(1, don_vi), await them_can_bo(1, khac)
    await giao(await lap(don_vi, 100), {a: 40})
    await giao(await lap(khac, 500), {b: 300})

    cua_ql = await _bang(client, manager_token_headers)
    assert [u["unit_id"] for u in cua_ql["units"]] == [don_vi]
    assert cua_ql["can_allocate"] is False, "quản lý chỉ xem, màn hình không hiện nút"
    tong = cua_ql["summary"]
    assert (tong["total_annual_target"], tong["total_allocated"]) == (100, 40)

    tat_ca = await _bang(client, admin_token_headers)
    assert [u["unit_id"] for u in tat_ca["units"]] == [don_vi, khac]
    tong = tat_ca["summary"]
    assert (tong["total_annual_target"], tong["total_allocated"]) == (600, 340)


# ---------------------------------------------------------------- giao rồi xem lại


async def test_chua_lap_gi_thi_nhac_tung_buoc(client, don_vi, admin_token_headers):
    (a,) = await them_can_bo(1, don_vi)
    bang = await _bang(client, admin_token_headers)
    dv = _cua(bang, don_vi)
    assert (_so(dv), dv["plan_id"], dv["held_beyond_unit"]) == (
        (None, 0, None),
        None,
        0,
    )
    nguoi = _nguoi(dv, a)
    assert (nguoi["plan_id"], nguoi["annual_target"], nguoi["held_target"]) == (
        None,
        None,
        0,
    )
    assert _nhac(bang) == ["missing_unit_plan"]

    ke_hoach = await lap(don_vi, 100)
    bang = await _bang(client, admin_token_headers)
    assert _cua(bang, don_vi)["plan_id"] == ke_hoach
    assert _nhac(bang) == ["officer_no_target", "unit_target_unbalanced"]
    assert {w["entity_id"] for w in bang["warnings"]} == {don_vi}


async def test_chia_deu_theo_goi_y_thi_het_va_khong_con_nhac(
    client, don_vi, admin_token_headers, monkeypatch
):
    """100 em cho 3 người phải ra đúng 100, không phải 99 kèm cảnh báo lệch."""
    dung_dong_ho(monkeypatch, 1)
    nguoi = await them_can_bo(3, don_vi)
    ke_hoach = await lap(don_vi, 100)
    duong = f"{KE_HOACH}/{ke_hoach}/allocations"
    goi_y = await client.get(f"{duong}/suggestion", headers=admin_token_headers)
    assert goi_y.status_code == 200, goi_y.text
    dong = goi_y.json()["items"]
    assert {d["officer_id"] for d in dong} == set(nguoi)

    r = await client.post(
        duong,
        headers=admin_token_headers,
        json={
            "reason": "Chia đều đầu năm",
            "items": [
                {o: d[o] for o in ("officer_id", "annual_target", "current_target")}
                for d in dong
            ],
        },
    )
    assert r.status_code == 200, r.text
    bang = await _bang(client, admin_token_headers)
    dv = _cua(bang, don_vi)
    assert sorted(o["annual_target"] for o in dv["officers"]) == [33, 33, 34]
    assert (_so(dv), dv["held_beyond_unit"]) == ((100, 100, 0), 0)
    assert bang["warnings"] == []
    tong = bang["summary"]
    assert (tong["total_officers"], tong["officers_with_target"]) == (3, 3)


async def test_sua_va_tra_ve_thi_bang_doi_theo(client, don_vi, admin_token_headers):
    (a,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 100)

    async def xem():
        dv = _cua(await _bang(client, admin_token_headers), don_vi)
        nguoi = _nguoi(dv, a)
        return _so(dv), nguoi["annual_target"], nguoi["held_target"]

    await giao(ke_hoach, {a: 20})
    assert await xem() == ((100, 20, 80), 20, 20)
    await giao(ke_hoach, {a: 30})
    assert await xem() == ((100, 30, 70), 30, 30)
    await tra_ve(await id_cua(don_vi, a), 7)
    assert await xem() == ((100, 0, 100), None, 0)


async def test_bang_bao_truoc_tra_ve_tu_thang_nao_thi_duoc_bao_nhieu_em(
    client, don_vi, admin_token_headers
):
    """Hộp trả về hiện số em lấy ở bảng, máy chủ so lại đúng số ấy lúc bấm."""
    a, chua_giao = await them_can_bo(2, don_vi)
    await giao(await lap(don_vi, 100), {a: 30})
    cb = await id_cua(don_vi, a)
    await tra_ve(cb, 11)
    dv = _cua(await _bang(client, admin_token_headers), don_vi)
    assert _nguoi(dv, chua_giao)["returnable"] == {}
    nguoi = _nguoi(dv, a)
    assert list(nguoi["returnable"]) == ["7", "8", "9", "10"]
    assert nguoi["returnable"]["7"] == nguoi["annual_target"] == nguoi["held_target"]
    r = await client.post(
        f"{KE_HOACH}/{cb}/release",
        headers=admin_token_headers,
        json={
            "reason": "Nghỉ thai sản",
            "from_month": 9,
            "current_target": nguoi["annual_target"],
            "expected_return": nguoi["returnable"]["9"],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["returned"] == nguoi["returnable"]["9"] > 0


async def test_em_nhap_hoc_ra_giao_thua_tinh_vao_nam_moi(
    client, don_vi, admin_token_headers
):
    """3 giờ sáng ngày 1/1 giờ Việt Nam vẫn còn là năm cũ theo giờ quốc tế."""
    (a,) = await them_can_bo(1, don_vi)
    await nhap_hoc(don_vi, a, datetime(NAM, 1, 1, 3, tzinfo=VN_TZ))
    for nam, so in ((NAM, 1), (NAM - 1, 0)):
        bang = await _bang(client, admin_token_headers, nam)
        assert _nguoi(_cua(bang, don_vi), a)["achieved_ytd"] == so


async def test_nguoi_da_nghi_da_chuyen_van_co_dong_va_van_giu_cho(
    client, don_vi, admin_token_headers
):
    khac = await _them_don_vi()
    a, nghi, doi_vai, chuyen = await them_can_bo(4, don_vi)
    ke_hoach = await lap(don_vi, 200)
    await giao(ke_hoach, {a: 50, nghi: 40, doi_vai: 30, chuyen: 20})
    await sua_can_bo(nghi, status="inactive")
    await sua_can_bo(doi_vai, role="manager")
    await sua_can_bo(chuyen, unit_id=khac)

    bang = await _bang(client, admin_token_headers)
    dv = _cua(bang, don_vi)
    assert _so(dv) == (200, 140, 60)
    assert {
        o["officer_id"]: (o["standing"], o["held_target"]) for o in dv["officers"]
    } == {
        a: ("active", 50),
        nghi: ("locked", 40),
        doi_vai: ("role_changed", 30),
        chuyen: ("moved", 20),
    }
    assert dv["officers"][0]["officer_id"] == a

    # Ở đơn vị mới thì chưa giữ gì: không mang chỉ tiêu cũ sang.
    moi = _nguoi(_cua(bang, khac), chuyen)
    assert (moi["standing"], moi["annual_target"]) == ("active", None)
    # Người không còn làm ở đây thì không đếm là cán bộ đã có chỉ tiêu.
    tong = bang["summary"]
    assert (tong["total_officers"], tong["officers_with_target"]) == (1, 1)

    # Bảng nói còn 60 thì máy chủ nhận đúng 60, thêm một em là từ chối.
    (moi_vao,) = await them_can_bo(1, don_vi)
    for so, ma in ((61, 400), (60, 200)):
        r = await client.post(
            f"{KE_HOACH}/{ke_hoach}/allocations",
            headers=admin_token_headers,
            json={
                "reason": "Giao nốt",
                "items": [
                    {"officer_id": moi_vao, "annual_target": so, "current_target": 0}
                ],
            },
        )
        assert r.status_code == ma, r.text


async def test_giu_0_em_o_cac_thang_con_lai_van_phai_tra_ve_duoc(
    client, don_vi, admin_token_headers, monkeypatch
):
    """
    Chỉ tiêu nhỏ thì vài tháng cuối làm tròn ra 0 em mà vẫn đang giao. Bảng phải báo là
    còn trả về được, không thì người ấy kẹt: đơn vị mới không giao được cho họ.
    """
    dung_dong_ho(monkeypatch, 1)
    khac = await _them_don_vi()
    (a,) = await them_can_bo(1, don_vi)
    ke_hoach_moi = await lap(khac, 100)
    await giao(await lap(don_vi, 100), {a: 10})
    dung_dong_ho(monkeypatch, 11)
    await sua_can_bo(a, unit_id=khac)

    async def dong(o_don_vi) -> tuple:
        bang = await _bang(client, admin_token_headers)
        nguoi = _nguoi(_cua(bang, o_don_vi), a)
        return nguoi["held_target"], nguoi["is_holding"], nguoi["plan_id"]

    async def giao_o_don_vi_moi() -> int:
        dong_giao = {"officer_id": a, "annual_target": 5, "current_target": 0}
        r = await client.post(
            f"{KE_HOACH}/{ke_hoach_moi}/allocations",
            headers=admin_token_headers,
            json={"reason": "Nhận ở đơn vị mới", "items": [dong_giao]},
        )
        return r.status_code

    con_giu, dang_giao, ke_hoach_cu = await dong(don_vi)
    assert (con_giu, dang_giao) == (0, True)
    dv_cu = _cua(await _bang(client, admin_token_headers), don_vi)
    assert _nguoi(dv_cu, a)["returnable"] == {"11": 0, "12": 0}
    assert await dong(khac) == (0, False, None)
    assert await giao_o_don_vi_moi() == 400
    r = await client.post(
        f"{KE_HOACH}/{ke_hoach_cu}/release",
        headers=admin_token_headers,
        json={
            "reason": "Đã chuyển đơn vị",
            "from_month": 11,
            "current_target": 10,
            "expected_return": 0,
        },
    )
    assert (r.status_code, r.json()["returned"], r.json()["kept"]) == (200, 0, 10)
    assert await dong(don_vi) == (0, False, ke_hoach_cu)
    assert await giao_o_don_vi_moi() == 200


async def test_doi_trong_so_giua_nam_thi_chi_nhac(client, don_vi, admin_token_headers):
    """Đơn vị dồn chỉ tiêu về cuối năm trong khi cán bộ đã nhận theo cách chia cũ."""
    (a,) = await them_can_bo(1, don_vi)
    ke_hoach = await lap(don_vi, 100, seasonal_weights=NHIEU_CUOI_NAM)
    async with AsyncSessionLocal() as s:
        thang = (
            (
                await s.execute(
                    select(models.KpiPlanMonth)
                    .where(models.KpiPlanMonth.plan_id == ke_hoach)
                    .order_by(models.KpiPlanMonth.month)
                )
            )
            .scalars()
            .all()
        )
        con_lai = sum(m.enrollment_target for m in thang if m.month >= 7)
    await giao(ke_hoach, {a: 95})
    dv = _cua(await _bang(client, admin_token_headers), don_vi)
    assert (dv["allocated_target"], dv["remaining_target"]) == (95, 5)
    assert dv["held_beyond_unit"] == 95 - con_lai > 0


# ---------------------------------------------------------------- đơn vị khác, cha con


async def test_don_vi_ngoai_phan_phoi_nam_rieng_va_khong_bi_nhac(
    client, don_vi, admin_token_headers
):
    khac = await _them_don_vi(ten="A đứng trước theo tên")
    await them_can_bo(1, khac)
    bang = await _bang(client, admin_token_headers)
    assert [(u["unit_id"], u["is_distributing"]) for u in bang["units"]] == [
        (don_vi, True),
        (khac, False),
    ]
    assert {w["entity_id"] for w in bang["warnings"]} == {don_vi}
    tong = bang["summary"]
    assert (tong["total_units"], tong["total_officers"]) == (1, 0)


async def test_cha_va_con_cung_co_ke_hoach_thi_tong_chi_cong_cha(
    client, don_vi, admin_token_headers
):
    con = await _them_don_vi(cha=don_vi, ten="Tổ con")
    (o_con,) = await them_can_bo(1, con)
    await lap(don_vi, 1200)
    await giao(await lap(con, 400), {o_con: 45})
    tong = (await _bang(client, admin_token_headers))["summary"]
    assert (tong["total_annual_target"], tong["total_allocated"]) == (1200, 45)


# ---------------------------------------------------------------- năm và lịch nghỉ


async def test_thang_dang_mo_theo_nam(client, don_vi, admin_token_headers, monkeypatch):
    def moc(bang: dict) -> tuple:
        return bang["open_month"], bang["default_release_month"]

    assert moc(await _bang(client, admin_token_headers)) == (7, 8)
    assert moc(await _bang(client, admin_token_headers, NAM + 1)) == (1, 1)

    da_qua = await _bang(client, admin_token_headers, NAM - 1)
    assert (moc(da_qua), da_qua["warnings"]) == ((None, None), [])
    nam_nay = await _bang(client, admin_token_headers)
    assert (nam_nay["can_allocate"], da_qua["can_allocate"]) == (True, False)


async def test_lich_nghi_chua_du_thi_nhac_truoc_tien(
    client, don_vi, admin_token_headers
):
    bang = await _bang(client, admin_token_headers, NAM + 1)
    assert bang["holiday_status"] == {"total_holidays": 0, "is_complete": False}
    assert _nhac(bang)[0] == "missing_holiday"
    assert [w["section"] for w in bang["warnings"]] == [0, 1]


# ---------------------------------------------------------------- số câu truy vấn


async def test_them_nguoi_khong_lam_tang_so_cau_truy_van(
    client, don_vi, admin_token_headers
):
    ke_hoach = await lap(don_vi, 1200)

    async def dem_truy_van() -> int:
        so = []

        def _dem(*_a, **_k):
            so.append(1)

        await giao(ke_hoach, {o: 10 for o in await them_can_bo(4, don_vi)})
        await them_can_bo(2, don_vi)
        event.listen(engine.sync_engine, "before_cursor_execute", _dem)
        try:
            await _bang(client, admin_token_headers)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _dem)
        return len(so)

    await _bang(client, admin_token_headers)
    assert await dem_truy_van() == await dem_truy_van()
