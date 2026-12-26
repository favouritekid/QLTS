# tests/api/test_kpi_planning_api.py
"""
Kế hoạch chỉ tiêu qua HTTP: quyền, phạm vi, mã lỗi, và "đã trả lỗi thì chưa lưu gì".
"""
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app import models
from app.main import fastapi_app
from app.schemas.kpi_planning import KpiPlanResponse
from tests._kpi_cases import (
    NAM,
    chi_dung_token,
    dem_ke_hoach,
    doc,
    dung_dong_ho,
    dung_lich_nghi,
    giao,
    id_cua,
    lap,
    sua_can_bo,
    them_can_bo,
    vet,
)
from tests.conftest import AsyncSessionLocal

API = "/api/admin/kpi-planning"
LY_DO = {"reason": "Điều chỉnh theo họp"}


@pytest.fixture
async def don_vi(seed_lead_dependencies, monkeypatch) -> int:
    dung_dong_ho(monkeypatch, 7)
    await dung_lich_nghi(NAM)
    return seed_lead_dependencies["unit_id"]


def _than(unit_id: int, so: int, **o) -> dict:
    return {
        "unit_id": unit_id,
        "fiscal_year": NAM,
        "annual_enrollment_target": so,
        **o,
    }


def _dong(officer_id: int, so: int, dang_co: int = 0) -> dict:
    return {"officer_id": officer_id, "annual_target": so, "current_target": dang_co}


async def test_lap_ke_hoach_tra_ve_du_12_thang(client, admin_token_headers, don_vi):
    r = await client.post(
        f"{API}/plans", headers=admin_token_headers, json=_than(don_vi, 1200)
    )
    assert r.status_code == 201, r.text
    kh = r.json()
    assert [m["month"] for m in kh["months"]] == list(range(1, 13))
    assert (sum(m["enrollment_target"] for m in kh["months"]), kh["sla_target"]) == (
        1200,
        80.0,
    )

    lai = await client.post(
        f"{API}/plans", headers=admin_token_headers, json=_than(don_vi, 1200)
    )
    assert (lai.status_code, lai.json()["error_code"]) == (409, "KPI_UNIT_PLAN_EXISTS")
    assert lai.json()["detail"] == f"Đơn vị đã có kế hoạch năm {NAM}."
    assert await dem_ke_hoach() == 1


async def test_dung_than_tra_ve_hong_thi_khong_luu_gi(
    client, admin_token_headers, don_vi, monkeypatch
):
    def hong(*_a, **_k):
        raise RuntimeError("thân trả về hỏng")

    monkeypatch.setattr(KpiPlanResponse, "model_validate", hong)
    transport = ASGITransport(app=fastapi_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post(
            f"{API}/plans", headers=admin_token_headers, json=_than(don_vi, 100)
        )
    assert r.status_code == 500
    assert await dem_ke_hoach() == 0


async def test_gui_kem_can_bo_khi_lap_thi_bi_tu_choi(
    client, admin_token_headers, don_vi
):
    r = await client.post(
        f"{API}/plans",
        headers=admin_token_headers,
        json=_than(don_vi, 100, officer_id=5),
    )
    assert r.status_code == 422
    assert await dem_ke_hoach() == 0


@pytest.mark.parametrize("so", [1200, 1299, 1300])
@pytest.mark.parametrize("trong_so", [None, [0.083] * 12])
async def test_nut_dong_deu(client, admin_token_headers, don_vi, so, trong_so):
    than = _than(don_vi, so, seasonal_weights=trong_so)
    xem = await client.post(
        f"{API}/plans/preview", headers=admin_token_headers, json=than
    )
    luu = await client.post(f"{API}/plans", headers=admin_token_headers, json=than)
    assert (xem.status_code, luu.status_code) == (200, 201), xem.text + luu.text
    so_xem = [m["enrollment_target"] for m in xem.json()["months"]]
    assert so_xem == [m["enrollment_target"] for m in luu.json()["months"]]
    assert sum(so_xem) == so


async def test_chi_tieu_ngoai_khoang_bao_bang_tieng_viet(
    client, admin_token_headers, don_vi
):
    for so in (0, 10_001):
        r = await client.post(
            f"{API}/plans", headers=admin_token_headers, json=_than(don_vi, so)
        )
        assert (r.status_code, r.json()["error_code"]) == (400, "KPI_TARGET_INVALID")


async def test_sua_va_xoa_phai_co_ly_do(client, admin_token_headers, don_vi):
    pid = await lap(don_vi, 100)
    duong = f"{API}/plans/{pid}"
    for ly_do in ({}, {"reason": "   a   "}):
        sua = await client.put(
            duong,
            headers=admin_token_headers,
            json={"annual_enrollment_target": 150, **ly_do},
        )
        xoa = await client.request(
            "DELETE", duong, headers=admin_token_headers, json=ly_do
        )
        assert (sua.status_code, xoa.status_code) == (422, 422)
    assert (await doc(pid))["nam"] == 100

    sua = await client.put(
        duong,
        headers=admin_token_headers,
        json={"annual_enrollment_target": 150, **LY_DO},
    )
    assert (sua.status_code, sua.json()["annual_enrollment_target"]) == (200, 150)
    xoa = await client.request("DELETE", duong, headers=admin_token_headers, json=LY_DO)
    assert xoa.status_code == 204
    assert [(v.action, v.reason) for v in (await vet(pid))[1:]] == [
        ("updated", LY_DO["reason"]),
        ("deleted", LY_DO["reason"]),
    ]


async def test_giao_ca_loat_mot_dong_sai_thi_khong_dong_nao_luu(
    client, admin_token_headers, don_vi
):
    a, b, khoa = await them_can_bo(3, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 10})
    await sua_can_bo(khoa, status="banned")
    duong = f"{API}/plans/{pid}/allocations"
    for dong_sai, ma, http in (
        (_dong(khoa, 5), "KPI_OFFICER_NOT_ELIGIBLE", 400),
        (_dong(khoa, 0), "KPI_OFFICER_NOT_ELIGIBLE", 400),
        (_dong(b, 90), "KPI_ALLOCATION_EXCEEDS_UNIT", 400),
        (_dong(b, 20, dang_co=15), "KPI_ALLOCATION_STALE", 409),
    ):
        r = await client.post(
            duong,
            headers=admin_token_headers,
            json={"items": [_dong(a, 30, 10), dong_sai], **LY_DO},
        )
        assert (r.status_code, r.json()["error_code"]) == (http, ma), r.text
        assert (await doc(await id_cua(don_vi, a)))["nam"] == 10
        assert await dem_ke_hoach() == 2

    r = await client.post(
        duong,
        headers=admin_token_headers,
        json={"items": [_dong(a, 30, 10), _dong(b, 20)], "from_month": 9, **LY_DO},
    )
    assert (r.status_code, r.json()) == (
        200,
        {"unit_target": 100, "allocated": 50, "remaining": 50, "changed": 2},
    )
    assert (await doc(await id_cua(don_vi, b)))["giao"] == [9, 10, 11, 12]
    thieu = await client.post(
        duong,
        headers=admin_token_headers,
        json={"items": [{"officer_id": a, "annual_target": 1}], **LY_DO},
    )
    assert thieu.status_code == 422, "thiếu số đang thấy thì không so được"


async def test_goi_y_roi_tra_ve(client, admin_token_headers, don_vi):
    ids = await them_can_bo(3, don_vi)
    pid = await lap(don_vi, 100)
    duong = f"{API}/plans/{pid}/allocations/suggestion"
    goi_y = (await client.get(duong, headers=admin_token_headers)).json()
    assert sum(d["annual_target"] for d in goi_y["items"]) == goi_y["pool"]
    chon = await client.get(
        duong,
        headers=admin_token_headers,
        params={"from_month": 9, "officer_ids": ids[:2]},
    )
    assert [d["chosen"] for d in chon.json()["items"]] == [True, True, False]
    luu, *cu = [
        await client.post(
            f"{API}/plans/{pid}/allocations",
            headers=admin_token_headers,
            json={
                "items": [
                    _dong(d["officer_id"], d["annual_target"], d["current_target"])
                    for d in goi_y["items"]
                ],
                "expected_pool": goi_y["pool"] + lech_dem_chia,
                "expected_remaining": goi_y["remaining"] + lech_con_lai,
                **LY_DO,
            },
        )
        for lech_dem_chia, lech_con_lai in ((1, 0), (0, 1), (0, 0))
    ][::-1]
    for bang_cu in cu:
        assert bang_cu.status_code == 409, bang_cu.text
        assert bang_cu.json()["error_code"] == "KPI_ALLOCATION_STALE"
    assert (luu.status_code, luu.json()["allocated"]) == (200, goi_y["pool"])

    cb = await id_cua(don_vi, ids[0])
    cua_nguoi_ay = await doc(cb)
    nam, tu_thang_8 = cua_nguoi_ay["nam"], sum(cua_nguoi_ay["thang"][7:])
    ket_qua = []
    for than in (
        {"current_target": nam},
        {"expected_return": tu_thang_8},
        {"current_target": nam + 1, "expected_return": tu_thang_8},
        {"current_target": nam, "expected_return": tu_thang_8 + 1},
        {"current_target": nam, "expected_return": tu_thang_8},
    ):
        r = await client.post(
            f"{API}/plans/{cb}/release",
            headers=admin_token_headers,
            json={**than, **LY_DO},
        )
        ket_qua.append((r.status_code, r.json().get("error_code")))
    assert [ma for ma, _ in ket_qua[:2]] == [422] * 2, "thiếu số đang thấy thì không so"
    assert ket_qua[2:] == [(409, "KPI_ALLOCATION_STALE")] * 2 + [(200, None)]
    con_lai = nam - tu_thang_8
    ket_thuc = tuple(r.json()[o] for o in ("from_month", "returned", "kept"))
    assert ket_thuc == (8, tu_thang_8, con_lai)


async def test_ghi_de_thang_qua_http(
    client, admin_token_headers, manager_token_headers, don_vi
):
    chi_dung_token(client)
    pid = await lap(don_vi, 1200)
    thang = (await doc(pid))["hang_thang"]
    mot = f"{API}/months/{thang[7].id}"
    r = await client.put(
        f"{mot}/override",
        headers=manager_token_headers,
        json={"overrides": {"consultations_daily": 25}, **LY_DO},
    )
    assert (r.status_code, r.json()["consultations_daily"]) == (200, 25), r.text
    cong = {"working_days": 10, **LY_DO}
    cam = await client.put(
        f"{mot}/working-days", headers=manager_token_headers, json=cong
    )
    duoc = await client.put(
        f"{mot}/working-days", headers=admin_token_headers, json=cong
    )
    assert (cam.status_code, duoc.status_code) == (403, 200)
    assert duoc.json()["working_days"] == 10
    # Quản lý bỏ được mục tiêu, không bỏ được ngày công quản trị đã đặt.
    bo = await client.post(f"{mot}/reset", headers=manager_token_headers, json={})
    assert (bo.status_code, bo.json()["working_days"]) == (200, 10), bo.text
    assert list(bo.json()["overridden_fields"]) == ["working_days"]
    dich_danh = {"fields": ["win_rate", "working_days"]}
    cam = await client.post(
        f"{mot}/reset", headers=manager_token_headers, json=dich_danh
    )
    assert (cam.status_code, (await doc(pid))["cong"][7]) == (403, 10)
    bo = await client.post(f"{mot}/reset", headers=admin_token_headers, json={})
    assert (bo.status_code, bo.json()["overridden_fields"]) == (200, {})
    assert bo.json()["working_days"] == thang[7].working_days

    loat = {"overrides": {"win_rate": 40}, **LY_DO}
    thieu = await client.put(
        f"{API}/months/batch-override",
        headers=admin_token_headers,
        json={"month_ids": [thang[8].id, 999_999], **loat},
    )
    assert thieu.status_code == 404
    assert (await doc(pid))["hang_thang"][8].overridden_fields == {}
    du = await client.put(
        f"{API}/months/batch-override",
        headers=admin_token_headers,
        json={"month_ids": [thang[9].id, thang[8].id], **loat},
    )
    assert (du.status_code, du.json()["updated"]) == (200, 2)
    assert [m.win_rate for m in (await doc(pid))["hang_thang"][8:10]] == [40, 40]


async def test_quan_ly_dat_nhieu_thang_chi_trong_don_vi_minh(
    client, manager_token_headers, officer_token_headers, don_vi, seed_other_unit
):
    """Lẫn một tháng của đơn vị khác thì từ chối cả loạt, không ghi tháng nào."""
    chi_dung_token(client)
    minh = await lap(don_vi, 1200)
    khac = await lap(seed_other_unit["unit_id"], 1200)
    thang_minh = [m.id for m in (await doc(minh))["hang_thang"][8:10]]
    thang_khac = (await doc(khac))["hang_thang"][8].id

    async def dat(headers, month_ids) -> int:
        r = await client.put(
            f"{API}/months/batch-override",
            headers=headers,
            json={
                "month_ids": month_ids,
                "overrides": {"consultations_daily": 25},
                **LY_DO,
            },
        )
        return r.status_code

    async def da_dat(pid) -> list:
        return [m.month for m in (await doc(pid))["hang_thang"] if m.overridden_fields]

    assert await dat(manager_token_headers, [*thang_minh, thang_khac]) == 404
    assert await dat(manager_token_headers, [thang_khac]) == 404
    assert await dat(officer_token_headers, thang_minh) == 403
    assert (await da_dat(minh), await da_dat(khac)) == ([], [])

    assert await dat(manager_token_headers, thang_minh) == 200
    assert (await da_dat(minh), await da_dat(khac)) == ([9, 10], [])


async def test_quyen_cua_quan_ly_va_can_bo(
    client, manager_token_headers, officer_token_headers, don_vi, seed_other_unit
):
    """Quản lý xem đơn vị mình; mọi thao tác ghi chỉ tiêu là của quản trị."""
    chi_dung_token(client)
    khac = seed_other_unit["unit_id"]
    (a,) = await them_can_bo(1, don_vi)
    cua_minh, cua_khac = await lap(don_vi, 100), await lap(khac, 100)
    await giao(cua_minh, {a: 10})
    cb = await id_cua(don_vi, a)
    giao_lai = {"items": [_dong(a, 5, 10)], **LY_DO}
    ghi = [
        ("POST", "/plans", _than(don_vi, 5)),
        ("PUT", f"/plans/{cua_minh}", LY_DO),
        ("DELETE", f"/plans/{cua_minh}", LY_DO),
        ("POST", f"/plans/{cua_minh}/clone", {"fiscal_year": NAM + 1}),
        ("POST", f"/plans/{cua_minh}/regenerate", None),
        ("POST", f"/plans/{cua_minh}/allocations", giao_lai),
        ("GET", f"/plans/{cua_minh}/allocations/suggestion", None),
        (
            "POST",
            f"/plans/{cb}/release",
            {"current_target": 10, "expected_return": 10, **LY_DO},
        ),
    ]
    doc_duoc = [
        ("GET", f"/plans/{cua_minh}", None),
        ("GET", f"/plans/{cua_minh}/history", None),
        ("GET", f"/plans/{cb}/history", None),
        ("POST", "/plans/preview", _than(don_vi, 120)),
    ]
    ngoai = [
        ("GET", f"/plans/{cua_khac}", None),
        ("GET", f"/plans/{cua_khac}/history", None),
        ("POST", "/plans/preview", _than(khac, 120)),
    ]
    for ai, danh_sach, mong_doi in (
        (manager_token_headers, ghi, 403),
        (manager_token_headers, doc_duoc, 200),
        (manager_token_headers, ngoai, 404),
        (officer_token_headers, ghi + doc_duoc, 403),
    ):
        ket_qua = {}
        for cach, duong, than in danh_sach:
            r = await client.request(cach, API + duong, headers=ai, json=than)
            ket_qua[f"{cach} {duong}"] = r.status_code
        assert set(ket_qua.values()) == {mong_doi}, ket_qua
    assert ((await doc(cua_minh))["chay"], (await doc(cb))["nam"]) == (True, 10)


async def test_danh_sach_loc_rieng_ke_hoach_don_vi(client, admin_token_headers, don_vi):
    (a,) = await them_can_bo(1, don_vi)
    pid = await lap(don_vi, 100)
    await giao(pid, {a: 10})

    async def ma(**loc) -> set:
        r = await client.get(f"{API}/plans", headers=admin_token_headers, params=loc)
        assert r.status_code == 200, r.text
        assert r.json()["total"] == len(r.json()["items"])
        return {p["id"] for p in r.json()["items"]}

    assert await ma(fiscal_year=NAM) == {pid, await id_cua(don_vi, a)}
    assert await ma(fiscal_year=NAM, unit_plans_only=True) == {pid}


async def test_quan_ly_chua_gan_don_vi_khong_xem_truoc_duoc(client, don_vi):
    from tests.security.test_az_phan_quyen import _cookie, _tao_user

    h = await _cookie(client, await _tao_user("kpi_mgr_null", "manager", None))
    r = await client.post(f"{API}/plans/preview", headers=h, json=_than(don_vi, 5))
    assert r.status_code == 403


async def test_lich_su_mo_duoc_ke_hoach_da_xoa(client, admin_token_headers, don_vi):
    pid = await lap(don_vi, 100)
    await client.request(
        "DELETE", f"{API}/plans/{pid}", headers=admin_token_headers, json=LY_DO
    )
    mat = await client.get(f"{API}/plans/{pid}", headers=admin_token_headers)
    r = await client.get(f"{API}/plans/{pid}/history", headers=admin_token_headers)
    assert (mat.status_code, r.status_code) == (404, 200)
    xoa, lap_moi = r.json()
    assert (xoa["action"], xoa["reason"]) == ("deleted", LY_DO["reason"])
    assert xoa["actor_name"] and lap_moi["action"] == "created"
    async with AsyncSessionLocal() as s:
        assert await s.scalar(select(func.count(models.EntityAuditLog.id))) >= 2
    la = await client.get(f"{API}/plans/999999/history", headers=admin_token_headers)
    assert la.status_code == 404
