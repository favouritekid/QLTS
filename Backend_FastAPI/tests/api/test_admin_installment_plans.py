"""Thêm và sửa phương án trả góp ở trang quản trị (``POST`` / ``PUT /api/admin/installment-plans``).

Ba lỗi đã gặp:

* phần trăm là ``Decimal`` nên không ghi được vào cột JSONB: thêm hay sửa đều 500;
* giao diện LUÔN gửi kèm số đợt và lịch đóng, nên phương án đang có khoản thu dùng thì đổi TÊN cũng bị từ chối;
* tên và mô tả bị mã hoá ký tự ở cả lượt gửi lẫn lượt trả về, mỗi lần sửa thêm một lớp ``&amp;``.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import AsyncClient

from app import models
from app.database import AsyncSessionLocal
from app.models.finance import InstallmentPlan

pytestmark = pytest.mark.asyncio

URL = "/api/admin/installment-plans"
IN_USE = "Không thể thay đổi lịch trả góp của phương án đang được sử dụng"

TWO_TERMS = [
    {"installment_no": 1, "percent": 33.33, "due_days_offset": 0},
    {"installment_no": 2, "percent": 66.67, "due_days_offset": 90},
]
THREE_TERMS = [
    {"installment_no": 1, "percent": 40, "due_days_offset": 0},
    {"installment_no": 2, "percent": 30, "due_days_offset": 60},
    {"installment_no": 3, "percent": 30, "due_days_offset": 120},
]


def _new_plan(**changes) -> dict:
    """Thân yêu cầu như giao diện gửi khi THÊM."""
    return {
        "code": "HAI_DOT",
        "name": "Hai đợt",
        "description": None,
        "installment_count": 2,
        "schedule": TWO_TERMS,
        "penalty_type": "percentage",
        "penalty_rate": "0.5",
        "grace_period_days": 7,
        "is_active": True,
        **changes,
    }


def _edited(shown: dict, **changes) -> dict:
    """Thân yêu cầu như giao diện gửi khi SỬA: đủ mọi trường đang hiện trừ mã, phần trăm đổi từ chuỗi sang số."""
    kept = (
        "name", "description", "installment_count", "penalty_type", "penalty_rate", "grace_period_days", "is_active",
    )
    schedule = [{**item, "percent": float(item["percent"])} for item in shown["schedule"]]
    return {**{key: shown[key] for key in kept}, "schedule": schedule, **changes}


async def _saved(plan_id: int) -> InstallmentPlan:
    async with AsyncSessionLocal() as session:
        return await session.get(InstallmentPlan, plan_id)


async def _shown(client: AsyncClient, headers: dict, plan_id: int) -> dict:
    listed = await client.get(URL, headers=headers)
    assert listed.status_code == 200, listed.text
    return next(plan for plan in listed.json() if plan["id"] == plan_id)


@pytest_asyncio.fixture
async def unused_plan(client: AsyncClient, admin_token_headers: dict) -> dict:
    created = await client.post(URL, json=_new_plan(), headers=admin_token_headers)
    assert created.status_code == 201, created.text
    return created.json()


@pytest_asyncio.fixture
async def plan_in_use(seed_lead_dependencies: dict) -> int:
    """Phương án đang có một khoản thu dùng; lịch mang thêm ``description``, khoá mà trang quản trị không hiện."""
    async with AsyncSessionLocal() as session:
        plan = InstallmentPlan(
            code="DANG_DUNG",
            name="Đang dùng",
            installment_count=2,
            schedule=[{**item, "description": f"Kỳ {item['installment_no']}"} for item in TWO_TERMS],
        )
        lead = models.Lead(
            full_name="Học viên thử trả góp",
            phone="0901330077",
            source="test",
            unit_id=seed_lead_dependencies["unit_id"],
            consultation_status_id=seed_lead_dependencies["initial_status_id"],
        )
        session.add_all([plan, lead])
        await session.flush()
        profile = models.AdmissionProfile(lead_id=lead.id, status="submitted", academic_year=2026, applied_rules={})
        session.add(profile)
        await session.flush()
        session.add(
            models.Fee(
                admission_profile_id=profile.id,
                installment_plan_id=plan.id,
                fee_type="dormitory",
                academic_year=2026,
                base_amount=Decimal("1000000"),
                final_amount=Decimal("1000000"),
                status="invoiced",
            )
        )
        await session.commit()
        return plan.id


async def test_them_phuong_an_thi_luu_duoc_va_chia_dung_tien_tung_dot(unused_plan: dict):
    plan = await _saved(unused_plan["id"])
    assert plan.schedule == TWO_TERMS  # phần trăm là SỐ trong JSONB, như các phương án nạp sẵn
    assert [item["amount"] for item in plan.get_installment_schedule(Decimal("10000000"))] == [3_333_000, 6_667_000]


async def test_phuong_an_chua_ai_dung_thi_sua_duoc_so_dot_va_lich(
    client: AsyncClient, admin_token_headers: dict, unused_plan: dict
):
    edited = await client.put(
        f"{URL}/{unused_plan['id']}",
        json=_edited(unused_plan, installment_count=3, schedule=THREE_TERMS),
        headers=admin_token_headers,
    )
    assert edited.status_code == 200, edited.text
    plan = await _saved(unused_plan["id"])
    assert (plan.installment_count, plan.schedule) == (3, THREE_TERMS)


@pytest.mark.parametrize("only", [{"installment_count": 3}, {"schedule": THREE_TERMS}])
async def test_gui_rieng_so_dot_hoac_rieng_lich_ma_lech_nhau_thi_tu_choi(
    client: AsyncClient, admin_token_headers: dict, unused_plan: dict, only: dict
):
    refused = await client.put(f"{URL}/{unused_plan['id']}", json=only, headers=admin_token_headers)
    assert refused.status_code == 400, refused.text
    plan = await _saved(unused_plan["id"])
    assert (plan.installment_count, plan.schedule) == (2, TWO_TERMS)


@pytest.mark.parametrize(
    "percents",
    [
        pytest.param((33.33, 66.67), id="lịch đúng luật"),
        # Lịch cũ sai luật không ai sửa được nữa, nhưng không vì thế mà chặn việc đổi tên.
        pytest.param((33.333, 66.667), id="lịch cũ ba chữ số lẻ"),
        pytest.param((33.33, 66.66), id="lịch cũ tổng 99,99"),
    ],
)
async def test_phuong_an_dang_co_khoan_thu_thi_van_doi_duoc_ten(
    client: AsyncClient, admin_token_headers: dict, plan_in_use: int, percents: tuple
):
    async with AsyncSessionLocal() as session:
        plan = await session.get(InstallmentPlan, plan_in_use)
        plan.schedule = [{**term, "percent": percent} for term, percent in zip(plan.schedule, percents)]
        await session.commit()
    before = await _saved(plan_in_use)
    shown = await _shown(client, admin_token_headers, plan_in_use)
    renamed = await client.put(
        f"{URL}/{plan_in_use}", json=_edited(shown, name="Tên mới"), headers=admin_token_headers
    )
    assert renamed.status_code == 200, renamed.text
    after = await _saved(plan_in_use)
    assert after.name == "Tên mới"
    assert (after.installment_count, after.schedule) == (before.installment_count, before.schedule)


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"installment_count": 3, "schedule": THREE_TERMS}, id="thêm một đợt"),
        pytest.param({"schedule": [TWO_TERMS[0], {**TWO_TERMS[1], "due_days_offset": 91}]}, id="dời hạn một ngày"),
        pytest.param(
            {"schedule": [{**TWO_TERMS[0], "percent": 33.34}, {**TWO_TERMS[1], "percent": 66.66}]},
            id="lệch 0,01%",
        ),
        # Đợt đứng CUỐI nhận phần dư khi chia tiền ⇒ đổi thứ tự là đổi số tiền từng đợt.
        pytest.param({"schedule": TWO_TERMS[::-1]}, id="đảo thứ tự đợt"),
    ],
)
async def test_phuong_an_dang_co_khoan_thu_thi_khong_doi_duoc_lich(
    client: AsyncClient, admin_token_headers: dict, plan_in_use: int, changes: dict
):
    before = await _saved(plan_in_use)
    shown = await _shown(client, admin_token_headers, plan_in_use)
    refused = await client.put(
        f"{URL}/{plan_in_use}", json=_edited(shown, name="Tên mới", **changes), headers=admin_token_headers
    )
    assert (refused.status_code, refused.json().get("detail")) == (400, IN_USE)
    after = await _saved(plan_in_use)
    assert (after.name, after.installment_count, after.schedule) == (
        before.name, before.installment_count, before.schedule,
    )


async def test_phuong_an_dang_co_khoan_thu_thi_gui_rieng_so_dot_cung_bi_tu_choi(
    client: AsyncClient, admin_token_headers: dict, plan_in_use: int
):
    refused = await client.put(f"{URL}/{plan_in_use}", json={"installment_count": 1}, headers=admin_token_headers)
    assert (refused.status_code, refused.json().get("detail")) == (400, IN_USE)
    assert (await _saved(plan_in_use)).installment_count == 2


PRECISION = "Tỷ lệ mỗi đợt chỉ được tối đa hai chữ số lẻ"


@pytest.mark.parametrize(
    "changes, problem",
    [
        pytest.param([{"percent": 33.333}, {"percent": 66.667}], PRECISION, id="ba chữ số lẻ"),
        pytest.param(
            [{"percent": "51.4999999999999999"}, {"percent": "48.5000000000000001"}], PRECISION, id="mười sáu chữ số lẻ"
        ),
        pytest.param(
            [{}, {"percent": 66.66}], "Tổng tỷ lệ các đợt phải đúng 100%, đang là 99.99%", id="tổng 99,99"
        ),
        pytest.param([{"percent": 100}], "Số đợt là 2 nhưng lịch trả góp có 1 đợt", id="thiếu một đợt"),
        pytest.param([{}, {"installment_no": 1}], "Số thứ tự đợt bị trùng", id="hai đợt cùng số"),
    ],
)
async def test_lich_sai_luat_thi_tu_choi_ca_khi_them_lan_khi_sua(
    client: AsyncClient, admin_token_headers: dict, unused_plan: dict, changes: list, problem: str
):
    schedule = [{**term, **change} for term, change in zip(TWO_TERMS, changes)]
    created = await client.post(URL, json=_new_plan(code="SAI_LUAT", schedule=schedule), headers=admin_token_headers)
    edited = await client.put(
        f"{URL}/{unused_plan['id']}", json=_edited(unused_plan, schedule=schedule), headers=admin_token_headers
    )
    assert [(r.status_code, r.json()["detail"]) for r in (created, edited)] == [(400, problem)] * 2
    assert (await _saved(unused_plan["id"])).schedule == TWO_TERMS


async def test_ten_va_mo_ta_co_ky_tu_dac_biet_giu_nguyen_qua_nhieu_lan_sua(
    client: AsyncClient, admin_token_headers: dict
):
    name, description = 'Ngành A & B "đợt 1"', "Đóng < 50% trước, phần còn lại sau khi 'nhập học'"
    created = await client.post(
        URL, json=_new_plan(name=f"  {name} ", description=description), headers=admin_token_headers
    )
    shown = created.json()
    assert (shown["name"], shown["description"]) == (name, description)

    for _ in range(2):
        edited = await client.put(f"{URL}/{shown['id']}", json=_edited(shown), headers=admin_token_headers)
        shown = edited.json()
    assert (shown["name"], shown["description"]) == (name, description)
    plan = await _saved(shown["id"])
    assert (plan.name, plan.description) == (name, description)


async def test_ten_toan_khoang_trang_thi_tu_choi_va_danh_sach_van_mo_duoc(
    client: AsyncClient, admin_token_headers: dict, unused_plan: dict
):
    created = await client.post(URL, json=_new_plan(code="TRONG", name="   "), headers=admin_token_headers)
    edited = await client.put(f"{URL}/{unused_plan['id']}", json={"name": "   "}, headers=admin_token_headers)
    assert (created.status_code, edited.status_code) == (422, 422)
    assert (await _shown(client, admin_token_headers, unused_plan["id"]))["name"] == "Hai đợt"
