"""``derive_profile_target_context`` lấy đường xét ở đâu, ``strict`` làm gì, và chỉ bốn mã KV được coi là đã phân giải.

Số ca theo kế hoạch §6: 7 (khác bậc ⇒ khác ngữ cảnh), 14 (``strict``), 15 (mã lạ), 19, 20.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import models
from app.database import AsyncSessionLocal
from app.services import priority_service
from app.services.priority_service import (
    derive_profile_target_context,
    kv_snapshot_resolved,
    manual_override_claim_refusal,
)
from app.utils.exceptions import TargetLevelConfigGap
from tests.integration.test_resubmit_priority_snapshot import make_profile, seed_chain

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


async def _derive(profile_id: int, **kwargs) -> dict:
    async with AsyncSessionLocal() as s:
        profile = (
            await s.execute(select(models.AdmissionProfile).where(models.AdmissionProfile.id == profile_id))
        ).scalar_one()
        return await derive_profile_target_context(profile, s, **kwargs)


# --- Ca 15 -----------------------------------------------------------------


async def test_ca15_chi_bon_ma_khu_vuc_duoc_coi_la_da_phan_giai():
    assert priority_service.PRIORITY_KV_CODES == {"KV1", "KV2-NT", "KV2", "KV3"}
    assert not hasattr(priority_service, "_MANUAL_OVERRIDE_KV_CODES"), "không để lại hai tập"
    for code in ("KV1", "KV2-NT", "KV2", "KV3"):
        assert kv_snapshot_resolved({"rule_applied": "longest_duration", "kv_resolved": code})
    for code in ("KV4", "KV9", "KV1-NT", None):
        assert not kv_snapshot_resolved({"rule_applied": "longest_duration", "kv_resolved": code})


@pytest.mark.parametrize("value", [["KV1"], {"kv": "KV1"}, 1, True])
async def test_ca15_anh_chup_sai_kieu_la_chua_phan_giai_khong_phai_loi_500(value):
    assert not kv_snapshot_resolved({"rule_applied": "longest_duration", "kv_resolved": value})
    assert not kv_snapshot_resolved({"rule_applied": value, "kv_resolved": "KV1"})
    claim = SimpleNamespace(priority_resolution_snapshot={"kv_resolved": value})
    assert manual_override_claim_refusal(claim) == "snapshot_kv_invalid"


# --- Ca 19, 20 -------------------------------------------------------------


async def test_ca19_ho_so_kieu_cu_khong_cau_hinh_lay_duong_xet_o_luat_ap_dung(seed_lead_dependencies):
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="trung_cap")
    ids = await make_profile(seed_lead_dependencies, applied_rules={"admission_path_id": chain["path_id"]})

    ctx = await _derive(ids["profile_id"], use_applied_rules_path=True)

    assert (ctx["target_level"], ctx["admission_type"]) == ("trung_cap", "chinh_quy")
    assert (await _derive(ids["profile_id"]))["target_level"] is None, "nguồn này phải được nơi gọi bật"


@pytest.mark.parametrize(
    "rules", [{}, {"admission_path_id": None}, {"admission_path_id": "abc"}, {"admission_path_id": 2_000_000_000}]
)
async def test_ca19_o_duong_xet_hong_thi_khong_ra_trinh_do(seed_lead_dependencies, rules):
    ids = await make_profile(seed_lead_dependencies, applied_rules=rules)

    ctx = await _derive(ids["profile_id"], use_applied_rules_path=True)

    assert ctx["target_level"] is None


async def test_ca20_co_cau_hinh_thi_cau_hinh_thang_luat_ap_dung(seed_lead_dependencies):
    by_config = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="cao_dang")
    other = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="trung_cap")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=by_config["config_id"],
        applied_rules={"admission_path_id": other["path_id"]},
    )

    assert (await _derive(ids["profile_id"], use_applied_rules_path=True))["target_level"] == "cao_dang"


# --- Ca 7 ------------------------------------------------------------------


async def test_ca07_truyen_duong_xet_thi_thay_cho_nguon_mac_dinh(seed_lead_dependencies):
    default = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="cao_dang")
    chosen = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="trung_cap")
    ids = await make_profile(seed_lead_dependencies, offering_admission_config_id=default["config_id"])

    ctx = await _derive(ids["profile_id"], admission_path_id=chosen["path_id"])

    assert ctx["target_level"] == "trung_cap"


# --- Ca 14 (strict) --------------------------------------------------------


async def test_ca14_thieu_cau_hinh_strict_nem_con_khong_strict_thi_tra_trong(seed_lead_dependencies):
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code=None)
    ids = await make_profile(seed_lead_dependencies, offering_admission_config_id=chain["config_id"])

    assert (await _derive(ids["profile_id"]))["target_level"] is None
    with pytest.raises(TargetLevelConfigGap):
        await _derive(ids["profile_id"], strict=True)


async def test_ca14_loi_la_strict_noi_nguyen_con_khong_strict_thi_nuot(monkeypatch):
    """Lỗi ở chính phép đọc CSDL (nhánh ngoài cùng): không cần dữ liệu."""

    class _BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("mất kết nối")

    profile = SimpleNamespace(
        id=1, uses_choice_engine=True, offering_admission_config_id=None, applied_rules={}
    )

    ctx = await derive_profile_target_context(profile, _BrokenSession())
    assert ctx["target_level"] is None
    with pytest.raises(RuntimeError):
        await derive_profile_target_context(profile, _BrokenSession(), strict=True)


async def test_ca14_dau_vet_dieu_kien_hong_khong_chan_viec_suy_trinh_do(seed_lead_dependencies, monkeypatch):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    ids = await make_profile(seed_lead_dependencies, offering_admission_config_id=chain["config_id"])

    def _boom(*args, **kwargs):
        raise RuntimeError("lỗi lạ khi kiểm điều kiện")

    monkeypatch.setattr(priority_service, "validate_eligibility", _boom)

    ctx = await _derive(ids["profile_id"], strict=True)

    assert ctx["target_level"] == "cao_dang"
    assert ctx["eligibility"] is None
