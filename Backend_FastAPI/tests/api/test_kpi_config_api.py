# tests/api/test_kpi_config_api.py
"""
Trang Cấu hình KPI: định mức và ngưỡng gợi ý. Chỉ tiêu nhập học KHÔNG đặt ở đây.
"""
import pytest
from sqlalchemy import func, select

from app import models
from tests._kpi_cases import them_can_bo, vet
from tests.conftest import AsyncSessionLocal

API = "/api/admin/kpi-config"
DINH_MUC = f"{API}/configs"
NGUONG = f"{API}/thresholds"
LY_DO = "Họp phòng tháng 7"
TU_VAN = "consultations_daily"


async def _them(*hang) -> list:
    async with AsyncSessionLocal() as s:
        s.add_all(hang)
        await s.commit()
        return [h.id for h in hang]


def _hang(ma: str, so, unit_id=None, officer_id=None, ky="monthly", **o):
    return models.KpiConfig(
        kpi_code=ma,
        target_value=so,
        period_type=ky,
        unit_id=unit_id,
        officer_id=officer_id,
        **{"is_active": True, **o},
    )


async def _doc(config_id: int) -> tuple:
    async with AsyncSessionLocal() as s:
        c = await s.get(models.KpiConfig, config_id)
        return float(c.target_value), c.is_active


async def _dem() -> int:
    async with AsyncSessionLocal() as s:
        return await s.scalar(select(func.count(models.KpiConfig.id)))


def _loi(r) -> tuple:
    return r.status_code, r.json().get("error_code")


@pytest.fixture
def goi(client, admin_token_headers):
    async def _goi(cach: str, duong: str, than=None, headers=None):
        return await client.request(
            cach, duong, json=than, headers=headers or admin_token_headers
        )

    return _goi


@pytest.fixture
def unit_id(seed_lead_dependencies) -> int:
    return seed_lead_dependencies["unit_id"]


# ---------------------------------------------------------------- mã nhập học


async def test_khong_dat_duoc_chi_tieu_nhap_hoc_o_day(goi, unit_id):
    for ma in ("enrollments_annual", "enrollments_monthly"):
        r = await goi(
            "POST",
            DINH_MUC,
            {"kpi_code": ma, "target_value": 90, "unit_id": unit_id},
        )
        assert _loi(r) == (400, "KPI_ENROLLMENT_IN_PLAN")
        assert "Bảng chỉ tiêu" in r.json()["detail"]
    assert await _dem() == 0


async def test_hang_nhap_hoc_ban_cu_thi_khong_sua_khong_xoa_duoc(goi, unit_id):
    (cu,) = await _them(_hang("enrollments_monthly", 48, unit_id))
    for cach, than in (
        ("PUT", {"target_value": 90, "reason": LY_DO}),
        ("PUT", {"is_active": False, "reason": LY_DO}),
        ("DELETE", {"reason": LY_DO}),
    ):
        r = await goi(cach, f"{DINH_MUC}/{cu}", than)
        assert _loi(r) == (400, "KPI_ENROLLMENT_IN_PLAN")
    assert await _doc(cu) == (48, True)


async def test_duong_chi_tieu_nam_ban_cu_da_go(goi):
    for cach, duong in (
        ("GET", "targets"),
        ("POST", "targets"),
        ("PUT", "targets/1"),
        ("DELETE", "targets/1"),
        ("POST", "targets/sync-ytd"),
    ):
        r = await goi(cach, f"{API}/{duong}", {})
        assert r.status_code in (404, 405), (cach, duong, r.text)


# ---------------------------------------------------------------- hàng tự sinh bản cũ


async def test_hang_tu_sinh_tu_ke_hoach_coi_nhu_khong_co(goi, unit_id):
    """Bản cũ sinh một hàng cho mỗi tháng. Có chúng thì vẫn đặt được định mức."""
    (ke_hoach,) = await _them(
        models.KpiPlan(
            unit_id=unit_id,
            fiscal_year=2030,
            annual_enrollment_target=100,
            is_active=True,
        )
    )
    tu_sinh = await _them(
        *(
            _hang(
                TU_VAN,
                77,
                unit_id,
                ky="daily",
                source_plan_id=ke_hoach,
                effective_year=2030,
                effective_month=thang,
            )
            for thang in (1, 2)
        )
    )
    for cach, than in (
        ("PUT", {"target_value": 90, "reason": LY_DO}),
        ("DELETE", {"reason": LY_DO}),
    ):
        r = await goi(cach, f"{DINH_MUC}/{tu_sinh[0]}", than)
        assert r.status_code == 404, r.text

    r = await goi(
        "POST", DINH_MUC, {"kpi_code": TU_VAN, "target_value": 30, "unit_id": unit_id}
    )
    assert r.status_code == 201, r.text
    assert "source_plan_id" not in r.json()
    danh_sach = (await goi("GET", f"{DINH_MUC}?unit_id={unit_id}")).json()
    assert [c["target_value"] for c in danh_sach] == [30]


# ---------------------------------------------------------------- không trùng


async def test_moi_pham_vi_chi_mot_dinh_muc(goi, unit_id):
    than = {"kpi_code": TU_VAN, "target_value": 30, "unit_id": unit_id}
    dau = await goi("POST", DINH_MUC, than)
    assert dau.status_code == 201, dau.text
    assert _loi(await goi("POST", DINH_MUC, than)) == (409, "KPI_CONFIG_EXISTS")
    # Phạm vi khác thì không vướng.
    truong = await goi("POST", DINH_MUC, {**than, "unit_id": None})
    assert truong.status_code == 201, truong.text

    cu = dau.json()["id"]
    r = await goi("DELETE", f"{DINH_MUC}/{cu}", {"reason": LY_DO})
    assert r.status_code == 204, r.text
    moi = await goi("POST", DINH_MUC, {**than, "target_value": 25})
    assert moi.status_code == 201, moi.text
    bat_lai = {"is_active": True, "reason": LY_DO}
    r = await goi("PUT", f"{DINH_MUC}/{cu}", bat_lai)
    assert _loi(r) == (409, "KPI_CONFIG_EXISTS")
    assert await _doc(cu) == (30, False)

    r = await goi("DELETE", f"{DINH_MUC}/{moi.json()['id']}", {"reason": LY_DO})
    assert r.status_code == 204, r.text
    assert (await goi("PUT", f"{DINH_MUC}/{cu}", bat_lai)).status_code == 200


# ---------------------------------------------------------------- lý do và vết


async def test_sua_xoa_phai_co_ly_do(goi, unit_id):
    (c,) = await _them(_hang(TU_VAN, 30, unit_id, ky="daily"))
    for ly_do in ({}, {"reason": ""}, {"reason": "     "}):
        for cach, duong, than in (
            ("PUT", f"{DINH_MUC}/{c}", {"target_value": 25}),
            ("DELETE", f"{DINH_MUC}/{c}", {}),
            ("PUT", NGUONG, {"thresholds": {"conversion_rate_low": 20}}),
        ):
            r = await goi(cach, duong, {**than, **ly_do})
            assert r.status_code == 422, (cach, duong, ly_do, r.text)
    assert (await _doc(c), await _dem(), await vet()) == ((30, True), 1, [])


async def test_moi_lan_doi_dinh_muc_co_mot_dong_vet(goi, unit_id, admin_user_in_db):
    r = await goi(
        "POST", DINH_MUC, {"kpi_code": TU_VAN, "target_value": 30, "unit_id": unit_id}
    )
    c = r.json()["id"]
    dong = f"{DINH_MUC}/{c}"
    await goi("PUT", dong, {"target_value": 25, "reason": LY_DO})
    await goi("PUT", dong, {"target_value": 25, "reason": "Bấm lưu lần nữa"})
    await goi("DELETE", dong, {"reason": "Thôi áp dụng"})

    cac_vet = await vet()
    assert [(v.action, v.reason) for v in cac_vet] == [
        ("created", None),
        ("updated", LY_DO),
        ("deleted", "Thôi áp dụng"),
    ]
    assert {(v.entity_type, v.entity_id, v.actor_user_id) for v in cac_vet} == {
        ("KpiConfig", c, admin_user_in_db["id"])
    }
    assert cac_vet[1].changes == {"target_value": {"old": 30, "new": 25}}
    assert cac_vet[2].changes == {"is_active": {"old": True, "new": False}}


async def test_vet_dinh_muc_dung_bang_so_da_luu(goi, unit_id):
    """Cột chỉ giữ hai số lẻ: vết và câu trả lời không được ghi số người dùng đã gửi."""
    than = {"kpi_code": "win_rate", "target_value": 82.551, "unit_id": unit_id}
    tao = (await goi("POST", DINH_MUC, than)).json()
    dong = f"{DINH_MUC}/{tao['id']}"
    sua = await goi("PUT", dong, {"target_value": 40.126, "reason": LY_DO})
    await goi("PUT", dong, {"target_value": 40.128, "reason": "Lưu ra vẫn số ấy"})
    assert (tao["target_value"], sua.json()["target_value"]) == (82.55, 40.13)
    assert [v.changes["target_value"] for v in await vet()] == [
        {"old": None, "new": 82.55},
        {"old": 82.55, "new": 40.13},
    ]


# ---------------------------------------------------------------- số hợp lệ


@pytest.mark.parametrize(
    "ma, so, ma_tra_ve",
    [
        ("conversion_rate", 100, 201),
        ("conversion_rate", 100.5, 400),
        (TU_VAN, 10_000, 201),
        (TU_VAN, 10_001, 400),
        (TU_VAN, -1, 422),
    ],
)
async def test_khoang_gia_tri_dinh_muc(goi, ma, so, ma_tra_ve):
    r = await goi("POST", DINH_MUC, {"kpi_code": ma, "target_value": so})
    assert r.status_code == ma_tra_ve, r.text
    if ma_tra_ve == 400:
        assert r.json()["error_code"] == "KPI_CONFIG_VALUE_INVALID"


# ---------------------------------------------------------------- ngưỡng gợi ý


async def test_nguong_dat_moi_roi_sua_deu_co_vet(goi, unit_id):
    than = {"unit_id": unit_id, "reason": LY_DO}
    for so in (20, 25):
        r = await goi(
            "PUT", NGUONG, {**than, "thresholds": {"conversion_rate_low": so}}
        )
        assert r.status_code == 200, r.text
        assert r.json()["thresholds"]["conversion_rate_low"] == so
    assert await _dem() == 1
    assert [(v.action, v.changes["target_value"]["new"]) for v in await vet()] == [
        ("created", 20),
        ("updated", 25),
    ]


@pytest.mark.parametrize(
    "nguong",
    [
        {"khong_co_nguong_nay": 1},
        {"conversion_rate_low": "nhiều"},
        {"conversion_rate_low": True},
        {"conversion_rate_low": -1},
        {"consultations_gap_critical": 1.5},
        # Một ngưỡng sai thì ngưỡng đúng đi kèm cũng không được lưu.
        {"conversion_rate_low": 20, "khong_co_nguong_nay": 1},
    ],
)
async def test_nguong_sai_thi_khong_luu_gi(goi, nguong):
    r = await goi("PUT", NGUONG, {"thresholds": nguong, "reason": LY_DO})
    assert _loi(r) == (400, "KPI_THRESHOLD_INVALID")
    assert (await _dem(), await vet()) == (0, [])


# ---------------------------------------------------------------- quyền


async def test_quan_ly_xem_duoc_dinh_muc_don_vi_minh_nhung_khong_sua_duoc(
    goi, unit_id, manager_token_headers
):
    (khac,) = await _them(
        models.OrganizationUnit(id=300, name="Phòng khác", type="Faculty")
    )
    (can_bo,) = await them_can_bo(1, unit_id)
    cua_minh, truong, cua_khac, rieng = await _them(
        _hang(TU_VAN, 30, unit_id, ky="daily"),
        _hang(TU_VAN, 12, ky="daily"),
        _hang(TU_VAN, 50, khac, ky="daily"),
        _hang(TU_VAN, 35, unit_id, can_bo, ky="daily"),
    )
    r = await goi("GET", DINH_MUC, headers=manager_token_headers)
    assert {c["id"] for c in r.json()} == {cua_minh, truong, rieng}

    for cach, duong, than in (
        ("POST", DINH_MUC, {"kpi_code": TU_VAN, "target_value": 1}),
        ("PUT", f"{DINH_MUC}/{cua_minh}", {"target_value": 1, "reason": LY_DO}),
        ("DELETE", f"{DINH_MUC}/{cua_minh}", {"reason": LY_DO}),
        ("PUT", NGUONG, {"thresholds": {"conversion_rate_low": 1}, "reason": LY_DO}),
    ):
        r = await goi(cach, duong, than, headers=manager_token_headers)
        assert r.status_code == 403, (cach, duong, r.text)
    assert (await _doc(cua_minh), await vet()) == ((30, True), [])
