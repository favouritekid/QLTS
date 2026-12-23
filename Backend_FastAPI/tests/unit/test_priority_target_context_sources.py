"""``derive_profile_target_context`` lấy đường xét ở đâu, ``strict`` làm gì, và chỉ bốn mã KV được coi là đã phân giải.

Số ca theo kế hoạch §6: 7 (khác bậc ⇒ khác ngữ cảnh), 14 (``strict``), 15 (mã lạ), 19, 20.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import models
from app.config import settings
from app.database import AsyncSessionLocal
from app.services import priority_service
from app.services.admission_service import _kv_unresolved_error_message, _resubmit_target_gap_message
from app.services.priority_service import (
    decide_manual_override_provenance,
    derive_profile_target_context,
    kv_l3_keeps_legacy_rule,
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


@pytest.mark.parametrize("value", [["longest_duration"], {"rule": "longest_duration"}, 1, True])
async def test_ca15_cau_bao_loi_cua_anh_chup_sai_kieu_luat_khong_no(value):
    """Câu báo tra ``rule_applied`` thêm một lần sau vị từ chung: ảnh hỏng phải ra câu chặn, không ra ``TypeError``."""
    message = _kv_unresolved_error_message({"rule_applied": value, "kv_resolved": "KV1"}, 1)
    assert message is not None and "KV_UNRESOLVED" in message


@pytest.mark.parametrize("value", [["KV1"], "KV1", 1, True])
async def test_ca15_anh_chup_khong_phai_doi_tuong_thi_nhu_chua_co_anh(value):
    message = _kv_unresolved_error_message(value, 1)
    assert message is not None and "no_snapshot_present" in message


@pytest.mark.parametrize("value", [["THUONG_TRU"], {"a": "THUONG_TRU"}, 1, None])
async def test_ca15_cap_can_cu_sai_kieu_thi_khong_phai_ho_so_giu_luat_cu(monkeypatch, value):
    """Cờ L3 tắt thì cặp căn cứ của ảnh CŨ được tra trong một tập: ô sai kiểu phải ra "không khớp", không ra ``TypeError``."""
    monkeypatch.setattr(settings, "KV_L3_APPLY_TO_EXISTING_ENABLED", False)
    reason = "tc_chinh_quy_post_thcs_uses_commune"
    assert kv_l3_keeps_legacy_rule({"basis": "THUONG_TRU", "basis_reason": reason})
    assert not kv_l3_keeps_legacy_rule({"basis": value, "basis_reason": reason})
    assert not kv_l3_keeps_legacy_rule({"basis": "THUONG_TRU", "basis_reason": value})


def _claim(**extra) -> SimpleNamespace:
    return SimpleNamespace(priority_resolution_snapshot={
        "kv_resolved": "KV1", "manual_override_by": 7, "manual_override_at": "2026-12-01T00:00:00+00:00",
        "manual_override_reason": "Đã đối chiếu học bạ bản gốc của thí sinh", **extra,
    })


@pytest.mark.parametrize("value", [["Đã đối chiếu học bạ bản gốc của thí sinh"], {"ly_do": "x"}, 10**30, True])
async def test_ca15_ly_do_an_dinh_sai_kieu_la_khong_khai_ly_do(value):
    claim = _claim(manual_override_reason=value)
    assert manual_override_claim_refusal(claim) == "snapshot_reason_too_short"
    assert decide_manual_override_provenance(claim, None) == (False, "snapshot_reason_too_short", {})


async def test_ca15_vai_tro_trong_so_sai_kieu_thi_khong_cong_nhan():
    row = SimpleNamespace(
        id=1, actor_id=7, new_value={"kv_resolved": "KV1"}, audit_metadata={"actor_role": ["admin"]}, created_at=None,
    )
    assert decide_manual_override_provenance(_claim(), row) == (False, "actor_role_not_allowed", {})


# --- Ca 13 (câu báo) -------------------------------------------------------


async def test_ca13_cau_bao_ho_so_bi_tu_choi_khong_chi_vao_loi_da_khoa():
    """Hồ sơ bị từ chối không thêm được nguyện vọng và không ấn định tay được: chỉ còn lối nhờ Admin trả về nháp."""
    gap = TargetLevelConfigGap("x", gap_kind="admission_path_missing")
    message = _resubmit_target_gap_message(SimpleNamespace(uses_choice_engine=True, status="rejected"), gap)
    assert "về nháp" in message and "ấn định" not in message
    for limit in ("Quyết định đang hiệu lực", "hồ sơ hệ cũ", "gia hạn đợt", "đã có học phí"):
        assert limit in message, limit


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
