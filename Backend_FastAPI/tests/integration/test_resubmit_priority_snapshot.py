"""Nộp lại hồ sơ thì tính và LƯU LẠI khu vực ưu tiên (KV) — đi qua đường thật (HTTP cán bộ / liên kết thí sinh).

Số ca theo kế hoạch §6: 1, 2, 3, 4, 5, 6, 7, 13, 14, 15, 17, 18, 19, 20 (ca 8, 9, 10, 11, 12, 16 nằm ở
``test_magic_link_no_partial_commit.py``). Mọi phép đọc lại mở PHIÊN KHÁC.

Ca 7: hai nguyện vọng của một hồ sơ buộc cùng bậc + hệ đào tạo (``MULTI_NV_INCONSISTENT``) nên KV của hai ngành
không thể khác nhau trên đường thật; dấu phân biệt "lấy theo ngành nào" là ``path_bonus_rule`` trong ảnh chụp. Phần
"khác bậc ⇒ khác căn cứ KV" khoá ở ``tests/unit/test_priority_target_context_sources.py``.

Dữ liệu đều là GIẢ.
"""
from __future__ import annotations

import random
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app import models
from app.database import AsyncSessionLocal
from app.services import admission_service, priority_override_service, priority_service
from tests.api.test_major_change_reprice import (
    _fee,
    _path_count,
    _seed_choice_scores,
    _seed_profile_fee_invoice,
    _seed_two_majors,
)
from tests.fixtures.builders import (
    SUBMITTABLE_PERMANENT_ADDRESS,
    AdmissionRoundBuilder,
    _next_id,
    ensure_submittable_ward,
)

pytestmark = pytest.mark.asyncio

REFROZEN_ACTION = "priority_kv_refrozen"
BAT_KV = {"apply_area_bonus": True, "apply_object_bonus": False}
TAT_KV = {"apply_area_bonus": False, "apply_object_bonus": False}
#: Nộp LẦN ĐẦU của hồ sơ kiểu cũ: nhánh theo môn ném lỗi ngay khi chưa có điểm môn, trước cả bước chụp KV; nhánh theo điểm
#: trung bình thì gom lỗi rồi đi tiếp.
GPA_ONLY = {"method_type": "gpa_only"}
FAMILY = [{"relationship": "Cha", "full_name": "Người Thân", "phone": "0901234567"}]


# ============================================================================
# Dựng dữ liệu
# ============================================================================


async def _get_or_create(session, model, code: str, **fields):
    row = (await session.execute(select(model).where(model.code == code))).scalar_one_or_none()
    if row is None:
        row = model(code=code, **fields)
        session.add(row)
        await session.flush()
    return row


async def seed_chain(
    unit_id: int, *, degree_code: Optional[str] = "cao_dang", academic_year: int = 2026
) -> dict:
    """Chuỗi ngành → cấu hình (hồ sơ kiểu cũ) + đường xét. ``degree_code=None`` ⇒ ngành CHƯA gán trình độ."""
    n = _next_id()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            offering_type = await _get_or_create(
                s, models.ConfigOfferingType, "chinh_quy", name="Chính quy", is_active=True
            )
            level_id = None
            if degree_code is not None:
                level = await _get_or_create(
                    s,
                    models.ConfigDegreeLevel,
                    degree_code,
                    name=f"Bậc {degree_code}",
                    display_order={"cao_dang": 2, "trung_cap": 3}.get(degree_code, 1),
                    is_active=True,
                )
                level_id = level.id
            major = models.MajorProgram(
                id=n, name=f"Ngành KV {n}", code=f"KV{n}", degree_level="Cao đẳng",
                degree_level_id=level_id, unit_id=unit_id,
            )
            s.add(major)
            await s.flush()
            offering = models.ProgramOffering(
                offering_type=f"kv_{n}", program_id=major.id, offering_type_id=offering_type.id
            )
            s.add(offering)
            await s.flush()
            info = models.OfferingAcademicInfo(
                offering_id=offering.id, academic_year=academic_year, is_published=True
            )
            s.add(info)
            await s.flush()
            method = models.AdmissionMethod(code=f"kv_m_{n}", name="Phương thức KV", is_active=True)
            s.add(method)
            await s.flush()
            criteria = models.AdmissionCriteria(
                method_id=method.id, code=f"kv_c_{n}", name="Tiêu chí KV", min_gpa=0, is_active=True
            )
            s.add(criteria)
            await s.flush()
            config = models.OfferingAdmissionConfig(
                academic_info_id=info.id, criteria_id=criteria.id, is_active=True
            )
            s.add(config)
            round_id = await AdmissionRoundBuilder.get_or_create_default_round(s, academic_year=academic_year)
            path = models.AdmissionPath(
                academic_info_id=info.id, admission_method_id=method.id, admission_round_id=round_id,
                criteria_id=criteria.id, status="active",
            )
            s.add(path)
            await s.flush()
            return {"config_id": config.id, "path_id": path.id, "academic_info_id": info.id}


async def seed_school(kv: str, *, level: str = "THPT") -> int:
    n = _next_id()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            school = models.VnSchool(
                moet_school_code=f"K{n}", moet_province_code="001", name=f"Trường KV {n}",
                province="Hà Nội", district="Ba Đình", level=level,
            )
            s.add(school)
            await s.flush()
            s.add(models.VnSchoolKvAssignment(
                school_id=school.id, kv_code=kv, effective_from_year=2010,
                effective_to_year=None, source="manual_admin",
            ))
            return school.id


async def seed_commune(kv: str) -> str:
    code = f"X{_next_id()}"
    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(models.VnCommuneAreaMap(
                commune_code=code, province="Tỉnh Thử", district="Huyện Thử", ward="Xã Thử",
                area_code=kv, effective_from=date(2010, 1, 1),
            ))
    return code


def thpt_history(school_id: int) -> list:
    return [{
        "school_name": "THPT Thử", "school_id": school_id, "level": "THPT", "graduation_type": "THPT",
        "grade_to": 12, "year_from": 2020, "year_to": 2023,
    }]


def thcs_history(school_id: int) -> list:
    return [{
        "school_name": "THCS Thử", "school_id": school_id, "level": "THCS", "graduation_type": "THCS",
        "grade_to": 9, "year_from": 2018, "year_to": 2022,
    }]


def old_snapshot(kv: str, **extra) -> dict:
    return {
        "kv_resolved": kv, "rule_applied": "longest_duration", "pathway": "lich_su_thpt",
        "basis": "LICH_SU_THPT", "frozen_at_status": "submitted_T1", **extra,
    }


async def base_fields(**override) -> dict:
    """Cột hồ sơ đủ để qua mọi cổng nộp; ca nào cần hỏng thì ghi đè đúng cột đó."""
    await ensure_submittable_ward()
    fields = {
        "cultural_education_level": "graduated_thpt",
        "vocational_qualification": "none",
        "uses_choice_engine": False,
        "full_name": "Thí Sinh Thử",
        "phone": "0901234567",
        "family_info": FAMILY,
        "applied_rules": {},
        **SUBMITTABLE_PERMANENT_ADDRESS,
    }
    fields.update(override)
    return fields


async def make_profile(
    deps: dict, *, status: str = "revision_requested", gpa: Optional[float] = None, **fields
) -> dict:
    citizen_id = f"{random.randint(10**11, 10**12 - 1)}"
    async with AsyncSessionLocal() as s:
        async with s.begin():
            lead = models.Lead(
                full_name="Lead KV", phone=f"09{random.randint(10**7, 10**8 - 1)}",
                email=f"kv_{uuid.uuid4().hex[:10]}@test.com", source="walkin",
                unit_id=deps["unit_id"], pipeline_stage_id=deps["stage_id"], gpa=gpa,
            )
            s.add(lead)
            await s.flush()
            profile = models.AdmissionProfile(
                lead_id=lead.id, citizen_id=citizen_id, status=status, academic_year=2026, version=1,
                **(await base_fields(**fields)),
            )
            s.add(profile)
            await s.flush()
            return {"profile_id": profile.id, "last4": citizen_id[-4:]}


async def make_thcs_profile(deps: dict, *, broken: dict) -> dict:
    """Hồ sơ trung cấp sau THCS (KV1 theo trường), ảnh chụp cũ có vài ô bị ghi đè bằng ``broken``."""
    chain = await seed_chain(deps["unit_id"], degree_code="trung_cap")
    school = await seed_school("KV1", level="THCS")
    snapshot = old_snapshot(
        "KV2", rule_applied="commune_lookup", basis="THUONG_TRU", basis_reason="tc_chinh_quy_post_thcs_uses_commune",
    )
    return await make_profile(
        deps, cultural_education_level="graduated_thcs", offering_admission_config_id=chain["config_id"],
        academic_history=thcs_history(school), priority_resolution_snapshot={**snapshot, **broken},
    )


async def make_token(profile_id: int, action: str) -> str:
    value = secrets.token_urlsafe(32)
    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(models.AdmissionConfirmationToken(
                profile_id=profile_id, action_type=action, token=value,
                expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                confirmed_at=None, attempt_count=0,
            ))
    return value


async def patch_profile(profile_id: int, **values) -> None:
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.AdmissionProfile)
                .where(models.AdmissionProfile.id == profile_id)
                .values(**values)
            )


async def read_profile(profile_id: int) -> models.AdmissionProfile:
    async with AsyncSessionLocal() as s:
        return await s.get(models.AdmissionProfile, profile_id)


async def read_audit(profile_id: int) -> list:
    async with AsyncSessionLocal() as s:
        rows = await s.execute(
            select(models.EntityAuditLog).where(
                models.EntityAuditLog.entity_type == "AdmissionProfile",
                models.EntityAuditLog.entity_id == profile_id,
                models.EntityAuditLog.action == REFROZEN_ACTION,
            )
        )
        return list(rows.scalars().all())


async def officer_resubmit(client: AsyncClient, headers: dict, profile_id: int):
    profile = await read_profile(profile_id)
    return await client.post(
        f"/api/admissions/{profile_id}/resubmit",
        json={"version": profile.version, "notes": "nộp lại"}, headers=headers,
    )


async def officer_submit(client: AsyncClient, headers: dict, profile_id: int):
    return await client.post(f"/api/admissions/{profile_id}/submit", headers=headers)


async def candidate(client: AsyncClient, action: str, token: str, last4: str):
    return await client.post(f"/api/v2/admissions/magic-link/{action}/{token}", json={"cccd": last4})


async def admin_override_kv(profile_id: int, admin_id: int, kv: str) -> None:
    """Ấn định tay qua ĐÚNG service (sinh hàng sổ + vân tay đầu vào)."""
    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, admin_id)
        profile = (
            await s.execute(
                select(models.AdmissionProfile)
                .options(selectinload(models.AdmissionProfile.lead))
                .where(models.AdmissionProfile.id == profile_id)
            )
        ).scalar_one()
        await priority_override_service.override_kv(
            s, profile, kv_resolved=kv, reason="Đã đối chiếu học bạ bản gốc của thí sinh",
            evidence_file_id=None, actor=admin, expected_version=profile.version,
        )
        await s.commit()


async def assert_blocked(response, profile_id: int, *, snapshot_before) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION", response.text
    profile = await read_profile(profile_id)
    assert profile.status == "revision_requested"
    assert profile.priority_resolution_snapshot == snapshot_before
    assert await read_audit(profile_id) == []


# ============================================================================
# Ca 1, 2, 3, 17, 18 — chụp lại và nhật ký
# ============================================================================


async def test_ca01_doi_truong_roi_nop_lai_thi_kv_moi_va_mot_dong_nhat_ky(
    client, admin_token_headers, admin_user_in_db, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    new_school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(new_school),
        priority_resolution_snapshot=old_snapshot("KV1"),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.status == "resubmitted"
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2"
    assert profile.priority_resolution_snapshot["frozen_at_status"] == "resubmitted_T1"
    rows = await read_audit(ids["profile_id"])
    assert len(rows) == 1
    assert rows[0].changes["kv_resolved"] == {"old": "KV1", "new": "KV2"}
    assert rows[0].actor_user_id == admin_user_in_db["id"]


async def test_ca02_doi_ho_khau_lam_kv_giam_thi_luu_muc_thap(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV3")
    low_commune = await seed_commune("KV3")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
        area_resolution_basis="permanent_address_special",
        permanent_commune_code=low_commune,
        priority_resolution_snapshot=old_snapshot("KV1", basis="COMMUNE_SPECIAL", rule_applied="commune_lookup"),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["kv_resolved"] == "KV3"
    rows = await read_audit(ids["profile_id"])
    assert [r.changes["kv_resolved"] for r in rows] == [{"old": "KV1", "new": "KV3"}]


async def test_ca03_chua_tung_co_kv_thi_co_kv_va_nhat_ky_khong_nguoi_lam(
    client, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2-NT")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
    )
    token = await make_token(ids["profile_id"], "resubmit")

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2-NT"
    rows = await read_audit(ids["profile_id"])
    assert len(rows) == 1
    assert rows[0].changes["kv_resolved"] == {"old": None, "new": "KV2-NT"}
    assert rows[0].actor_user_id is None


async def test_ca17_ket_qua_xac_minh_minh_chung_uu_tien_con_nguyen(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    bucket = {"01": {"status": "verified", "note": "đã xem bản gốc"}}
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
        priority_resolution_snapshot=old_snapshot("KV1", ut_verified_bucket=bucket),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["kv_resolved"] == "KV2"
    assert snapshot["ut_verified_bucket"] == bucket


async def test_ca18_kv_va_luat_giu_nguyen_thi_khong_co_dong_nhat_ky(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV3")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
        priority_resolution_snapshot=old_snapshot("KV3"),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.priority_resolution_snapshot["frozen_at_status"] == "resubmitted_T1"
    assert await read_audit(ids["profile_id"]) == []


async def test_ca18_cung_kv_nhung_doi_luat_thi_dung_mot_dong_nhat_ky(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV3")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
        priority_resolution_snapshot=old_snapshot("KV3", rule_applied="commune_lookup", basis="COMMUNE_SPECIAL"),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    rows = await read_audit(ids["profile_id"])
    assert len(rows) == 1
    assert rows[0].changes["rule_applied"] == {"old": "commune_lookup", "new": "longest_duration"}


# ============================================================================
# Ca 4, 5, 6 — chặn / cho qua
# ============================================================================


async def test_ca04_qua_trinh_hoc_rong_thi_chan_trang_thai_va_anh_cu_nguyen(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    before = old_snapshot("KV1")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=[],
        priority_resolution_snapshot=before,
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before=before)


async def test_ca04_ho_so_bi_tu_choi_thi_cau_bao_chi_toi_admin(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    ids = await make_profile(
        seed_lead_dependencies, status="rejected",
        offering_admission_config_id=chain["config_id"], academic_history=[],
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert "Admin" in detail and "gia hạn đợt" in detail, response.text
    assert (await read_profile(ids["profile_id"])).status == "rejected"


async def test_ca05_kv_cho_xac_minh_thi_van_nop_duoc(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="trung_cap")
    history = thcs_history(0)
    history[0].pop("school_id")  # trường THCS chưa có trong danh mục
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        cultural_education_level="graduated_thcs",
        academic_history=history,
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.status == "resubmitted"
    assert profile.priority_resolution_snapshot["rule_applied"] == "kv_pending_verification"


async def test_ca06_an_dinh_tay_con_hieu_luc_thi_giu(
    client, admin_token_headers, admin_user_in_db, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV3")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
    )
    await admin_override_kv(ids["profile_id"], admin_user_in_db["id"], "KV1")

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["kv_resolved"] == "KV1"
    assert snapshot["rule_applied"] == "manual_override"
    assert snapshot["manual_override_by"] == admin_user_in_db["id"]


async def test_ca06_du_lieu_goc_da_doi_thi_an_dinh_tay_het_hieu_luc_va_chan(
    client, admin_token_headers, admin_user_in_db, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV3")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
    )
    await admin_override_kv(ids["profile_id"], admin_user_in_db["id"], "KV1")
    await patch_profile(ids["profile_id"], permanent_commune_code=await seed_commune("KV2"))
    before = (await read_profile(ids["profile_id"])).priority_resolution_snapshot

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before=before)


# ============================================================================
# Ca 7 — đang đổi ngành, nguyện vọng trúng tuyển là số 2
# ============================================================================


async def seed_major_change(
    deps: dict, *, status: str, priced_from_tag: str = "b", single_choice: bool = False, **fields
) -> dict:
    """NV1 = ngành CŨ (path A, KV tắt cộng), NV2 = ngành trúng tuyển (path B, KV bật cộng). ``applied_rules`` trỏ đường CŨ (A).

    Mặc định phí HK1 đã định giá theo ngành B ⇒ bước định giá lại đứng yên: ca dùng mặc định chỉ chứng minh việc CHỌN ngành.
    ``priced_from_tag="a"`` ⇒ bước ấy chạy thật: hồ sơ hai nguyện vọng (còn nguyện vọng "trúng tuyển") thì nó TỪ CHỐI,
    ``single_choice=True`` (chỉ một nguyện vọng B, chưa có kết quả) thì nó định giá lại sang B.

    ``submission_count``: A = 5 (đã gồm hồ sơ này), B = 0.
    """
    majors = await _seed_two_majors(deps, price_a=Decimal("6500000"), price_b=Decimal("9200000"))
    ids = await _seed_profile_fee_invoice(
        deps, majors, choice_tag="b", priced_from_tag=priced_from_tag, resolved_tag=priced_from_tag,
        price_a=Decimal("6500000"), paid=Decimal("3000000"),
    )
    school = await seed_school("KV2")
    columns = await base_fields(academic_history=thpt_history(school))
    columns.update(
        status=status,
        uses_choice_engine=True,
        applied_rules={"admission_path_id": majors["path_a"], "mandatory_docs": ["CU_DOC"]},
    )
    columns.update(fields)
    async with AsyncSessionLocal() as s:
        async with s.begin():
            offering_type = await _get_or_create(
                s, models.ConfigOfferingType, "chinh_quy", name="Chính quy", is_active=True
            )
            level = await _get_or_create(
                s, models.ConfigDegreeLevel, "cao_dang", name="Cao đẳng", display_order=2, is_active=True
            )
            await s.execute(
                update(models.MajorProgram)
                .where(models.MajorProgram.id == deps["major_program_id"])
                .values(degree_level_id=level.id)
            )
            infos = select(models.OfferingAcademicInfo.offering_id).where(
                models.OfferingAcademicInfo.id.in_([majors["ai_a"], majors["ai_b"]])
            )
            await s.execute(
                update(models.ProgramOffering)
                .where(models.ProgramOffering.id.in_(infos))
                .values(offering_type_id=offering_type.id)
            )
            for tag, rule, count in (("a", TAT_KV, 5), ("b", BAT_KV, 0)):
                await s.execute(
                    update(models.AdmissionPath)
                    .where(models.AdmissionPath.id == majors[f"path_{tag}"])
                    .values(bonus_rule_override=rule, submission_count=count)
                )
            if not single_choice:
                choice = (
                    await s.execute(
                        select(models.AdmissionProfileChoice).where(
                            models.AdmissionProfileChoice.admission_profile_id == ids["profile_id"]
                        )
                    )
                ).scalar_one()
                choice.display_order = 2
                choice.decision = "admitted"
                await s.flush()
                s.add(models.AdmissionProfileChoice(
                    admission_profile_id=ids["profile_id"], admission_path_id=majors["path_a"],
                    path_subject_group_config_id=majors["config_a"], display_order=1, decision="pending",
                ))
            profile = await s.get(models.AdmissionProfile, ids["profile_id"])
            for name, value in columns.items():
                setattr(profile, name, value)
            citizen_id = profile.citizen_id
    await _seed_choice_scores(ids["profile_id"], [majors["subject_id"]])
    return {**ids, "majors": majors, "last4": citizen_id[-4:]}


def rebuild_documents(monkeypatch) -> None:
    """Thay bước dựng lại bộ giấy bằng bản GHI thật vào ``applied_rules`` (cây cấu hình giấy ngoài phạm vi ca).

    Nhờ có ghi thật, ca lùi giao dịch nhìn thấy bộ giấy đã dựng lại có bị lưu dở hay không.
    """
    async def _fake(db, profile, *args, **kwargs):
        profile.applied_rules = {**(profile.applied_rules or {}), "mandatory_docs": [], "docs_rebuilt": True}
        await db.flush()

    monkeypatch.setattr(admission_service, "_reresolve_documents_snapshot", _fake)


async def test_ca07_nop_lai_khi_doi_nganh_lay_kv_theo_nganh_trung_tuyen(
    client, admin_token_headers, seed_lead_dependencies, monkeypatch
):
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(seed_lead_dependencies, status="revision_requested")

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["kv_resolved"] == "KV2"
    assert snapshot["path_bonus_rule"] == BAT_KV, "phải lấy ngữ cảnh ở NV2 (ngành trúng tuyển), không phải NV1"


async def test_ca07_nop_lan_dau_khi_doi_nganh_lay_kv_theo_nganh_trung_tuyen(
    client, admin_token_headers, seed_lead_dependencies, monkeypatch
):
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(seed_lead_dependencies, status="draft")

    response = await officer_submit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "submitted", response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["path_bonus_rule"] == BAT_KV
    assert await _path_count(ids["majors"]["path_b"]) == 1


async def test_ca07_dinh_gia_lai_that_di_cung_lan_chup_kv(
    client, admin_token_headers, seed_lead_dependencies, monkeypatch
):
    """Bước định giá lại học phí chạy THẬT sau khi chụp KV: cả hai cùng được lưu trong một lần nộp lại."""
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(
        seed_lead_dependencies, status="revision_requested", priced_from_tag="a", single_choice=True,
        priority_resolution_snapshot=old_snapshot("KV1"),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2"
    assert profile.priority_resolution_snapshot["path_bonus_rule"] == BAT_KV
    assert profile.major_change_requested is False
    fee = await _fee(ids["fee_id"])
    assert (fee.final_amount, fee.awaiting_accountant_confirmation) == (Decimal("9200000"), True)
    assert await _path_count(ids["majors"]["path_a"]) == 4
    assert await _path_count(ids["majors"]["path_b"]) == 1


# ============================================================================
# Ca 13 — không ra trình độ
# ============================================================================


async def test_ca13_khong_co_nguyen_vong_thi_chan_va_bao_them_nguyen_vong(
    client, admin_token_headers, seed_lead_dependencies
):
    school = await seed_school("KV2")
    before = old_snapshot("KV1")
    ids = await make_profile(
        seed_lead_dependencies, uses_choice_engine=True,
        academic_history=thpt_history(school), priority_resolution_snapshot=before,
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before=before)
    detail = response.json()["detail"]
    assert "thêm nguyện vọng" in detail, response.text
    assert "Admin" in detail and "ấn định khu vực" in detail, "phải chỉ lối ra khi không thêm được nguyện vọng"


async def test_ca13_nganh_thieu_trinh_do_thi_chan_va_bao_admin_cau_hinh(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code=None)
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before={})
    detail = response.json()["detail"]
    assert "Admin" in detail and "trình độ" in detail.lower(), response.text


async def test_ca13_co_an_dinh_tay_thi_qua_du_khong_co_nguyen_vong(
    client, admin_token_headers, admin_user_in_db, seed_lead_dependencies
):
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies, uses_choice_engine=True, academic_history=thpt_history(school),
    )
    await admin_override_kv(ids["profile_id"], admin_user_in_db["id"], "KV1")

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    assert (await read_profile(ids["profile_id"])).priority_resolution_snapshot["kv_resolved"] == "KV1"


# ============================================================================
# Ca 14 — lỗi hệ thống khi lấy ngữ cảnh / chụp: 500, không lưu gì
# ============================================================================


@pytest.mark.parametrize(
    "target",
    [
        "resolve_kv_honouring_manual_override",  # bên trong lần chụp
        "derive_target_level_and_type",  # bên trong lấy ngữ cảnh (chỉ nổi ra khi strict)
    ],
)
async def test_ca14_loi_la_thi_500_va_khong_luu_gi(
    client, admin_token_headers, seed_lead_dependencies, monkeypatch, target
):
    from app.main import fastapi_app

    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    before = old_snapshot("KV1")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"],
        academic_history=thpt_history(school),
        priority_resolution_snapshot=before,
    )

    def _boom_sync(*args, **kwargs):
        raise RuntimeError("lỗi lạ khi tính khu vực")

    async def _boom_async(*args, **kwargs):
        raise RuntimeError("lỗi lạ khi tính khu vực")

    monkeypatch.setattr(
        priority_service, target, _boom_sync if target == "derive_target_level_and_type" else _boom_async
    )

    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app, raise_app_exceptions=False), base_url="http://test"
    ) as raw_client:
        response = await officer_resubmit(raw_client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 500, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.status == "revision_requested"
    assert profile.priority_resolution_snapshot == before
    assert await read_audit(ids["profile_id"]) == []


async def test_ca14_luat_cong_diem_sai_kieu_khong_chan_ho_so_da_tinh_duoc_kv(
    client, admin_token_headers, seed_lead_dependencies
):
    """Luật cộng điểm chỉ là dấu vết trong ảnh chụp: JSON cũ sai kiểu thì để trống, không biến thành 500."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.AdmissionPath)
                .where(models.AdmissionPath.id == chain["path_id"])
                .values(bonus_rule_override=[1])
            )
    ids = await make_profile(
        seed_lead_dependencies, academic_history=thpt_history(school),
        applied_rules={"admission_path_id": chain["path_id"]},
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["kv_resolved"] == "KV2"
    assert "path_bonus_rule" not in snapshot


# ============================================================================
# Ca 15 — danh mục trả mã khu vực lạ
# ============================================================================


async def test_ca15_kv9_bi_chan_o_nop_lai(client, admin_token_headers, seed_lead_dependencies):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV9")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before={})


async def test_ca15_kv9_bi_chan_o_nop_lan_dau(client, admin_token_headers, seed_lead_dependencies):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV9")
    ids = await make_profile(
        seed_lead_dependencies, status="draft", applied_rules=GPA_ONLY,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )

    response = await officer_submit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "draft", response.text
    assert any("KV9" in error for error in response.json()["validation_errors"]), response.text
    assert (await read_profile(ids["profile_id"])).status == "draft"


async def test_ca15_ly_do_an_dinh_sai_kieu_thi_chan_khong_phai_500(
    client, admin_token_headers, admin_user_in_db, seed_lead_dependencies
):
    """Ảnh ấn định tay có ô lý do không phải chuỗi: không chứng minh được xuất xứ ⇒ 400 có mã, hồ sơ giữ nguyên."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )
    await admin_override_kv(ids["profile_id"], admin_user_in_db["id"], "KV1")
    broken = {
        **(await read_profile(ids["profile_id"])).priority_resolution_snapshot,
        "manual_override_reason": ["Đã đối chiếu học bạ bản gốc của thí sinh"],
    }
    await patch_profile(ids["profile_id"], priority_resolution_snapshot=broken)

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before=broken)
    assert "snapshot_reason_too_short" in response.json()["detail"], response.text


@pytest.mark.parametrize("field, value", [
    ("basis", ["THUONG_TRU"]), ("basis", {"a": 1}),
    ("basis_reason", ["tc_chinh_quy_post_thcs_uses_commune"]), ("basis_reason", {"a": 1}),
])
async def test_ca15_can_cu_anh_cu_sai_kieu_thi_van_nop_lai_duoc(
    client, admin_token_headers, seed_lead_dependencies, field, value
):
    """Trung cấp sau THCS là nhóm phải đối chiếu cặp căn cứ của ảnh CŨ (cờ L3 tắt): ô hỏng kiểu ⇒ tính theo luật mới, không 500."""
    ids = await make_thcs_profile(seed_lead_dependencies, broken={field: value})

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert (snapshot["kv_resolved"], snapshot["basis"]) == ("KV1", "LICH_SU_THCS")


@pytest.mark.parametrize("broken", [
    pytest.param({"kv_resolved": "KV1", "rule_applied": ["longest_duration"]}, id="o_luat_la_mang"),
    pytest.param(["longest_duration"], id="ca_anh_la_mang"),
    pytest.param("longest_duration", id="ca_anh_la_chuoi"),
])
async def test_ca15_buoc_chup_hong_ma_anh_cu_sai_kieu_thi_nop_lan_dau_van_tra_cau_bao(
    client, admin_token_headers, seed_lead_dependencies, monkeypatch, broken
):
    """Nộp lần đầu gom lỗi của bước chụp rồi đọc lại ảnh CŨ: ảnh ấy hỏng kiểu (một ô hay cả ảnh) cũng phải ra câu chặn."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies, status="draft", applied_rules=GPA_ONLY, priority_resolution_snapshot=broken,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )

    async def _boom(*args, **kwargs):
        raise RuntimeError("lỗi lạ khi tính khu vực")

    monkeypatch.setattr(priority_service, "resolve_kv_honouring_manual_override", _boom)

    response = await officer_submit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "draft", response.text
    errors = response.json()["validation_errors"]
    assert any("KV_RESOLUTION_FAILED" in error for error in errors), response.text
    assert any("KV_UNRESOLVED" in error for error in errors), response.text


# ============================================================================
# Ca 19, 20 — hồ sơ kiểu cũ lấy đường xét ở đâu
# ============================================================================


@pytest.mark.parametrize(
    "degree_code, culture, school_level, history_of, basis, kv",
    [
        ("cao_dang", "graduated_thpt", "THPT", thpt_history, "LICH_SU_THPT", "KV2"),
        ("trung_cap", "graduated_thcs", "THCS", thcs_history, "LICH_SU_THCS", "KV1"),
    ],
)
async def test_ca19_ho_so_kieu_cu_khong_cau_hinh_lay_duong_xet_o_luat_ap_dung(
    client, admin_token_headers, seed_lead_dependencies,
    degree_code, culture, school_level, history_of, basis, kv,
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code=degree_code)
    school = await seed_school(kv, level=school_level)
    ids = await make_profile(
        seed_lead_dependencies,
        cultural_education_level=culture,
        academic_history=history_of(school),
        applied_rules={"admission_path_id": chain["path_id"]},
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["target_level"] == degree_code
    assert snapshot["basis"] == basis
    assert snapshot["kv_resolved"] == kv


@pytest.mark.parametrize(
    "rules",
    [{}, {"admission_path_id": "khong-phai-so"}, {"admission_path_id": 2_000_000_000}],
    ids=["trong", "khong_phai_so", "duong_khong_ton_tai"],
)
async def test_ca19_o_duong_xet_hong_thi_chan(
    client, admin_token_headers, seed_lead_dependencies, rules
):
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies, academic_history=thpt_history(school), applied_rules=rules,
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before={})


async def test_ca20_ho_so_kieu_cu_co_cau_hinh_van_lay_theo_cau_hinh(
    client, admin_token_headers, seed_lead_dependencies
):
    by_config = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="cao_dang")
    other = await seed_chain(seed_lead_dependencies["unit_id"], degree_code="trung_cap")
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies,
        offering_admission_config_id=by_config["config_id"],
        academic_history=thpt_history(school),
        applied_rules={"admission_path_id": other["path_id"]},
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert snapshot["target_level"] == "cao_dang"


@pytest.mark.parametrize("wrong", ["khac_nam", "khac_nganh"])
async def test_ca19_duong_xet_khong_phai_cua_ho_so_thi_chan(
    client, admin_token_headers, seed_lead_dependencies, wrong
):
    chain = await seed_chain(
        seed_lead_dependencies["unit_id"], academic_year=2025 if wrong == "khac_nam" else 2026
    )
    school = await seed_school("KV2")
    rules = {"admission_path_id": chain["path_id"], "academic_info_id": chain["academic_info_id"]}
    if wrong == "khac_nganh":
        rules["academic_info_id"] += 1_000_000
    ids = await make_profile(
        seed_lead_dependencies, academic_history=thpt_history(school), applied_rules=rules,
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    await assert_blocked(response, ids["profile_id"], snapshot_before={})
    assert "đường xét tuyển" in response.json()["detail"], response.text


async def test_ca19_duong_xet_da_ngung_van_la_tham_chieu_dung(
    client, admin_token_headers, seed_lead_dependencies
):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.AdmissionPath)
                .where(models.AdmissionPath.id == chain["path_id"])
                .values(status="inactive")
            )
    ids = await make_profile(
        seed_lead_dependencies, academic_history=thpt_history(school),
        applied_rules={"admission_path_id": chain["path_id"], "academic_info_id": chain["academic_info_id"]},
    )

    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert (snapshot["target_level"], snapshot["kv_resolved"]) == ("cao_dang", "KV2")


async def _legacy_thcs_without_config(deps: dict, *, status: str) -> dict:
    """Hồ sơ kiểu cũ thiếu cấu hình, học xong THCS: CHỈ tính được KV khi đọc đường xét ở ``applied_rules``."""
    chain = await seed_chain(deps["unit_id"], degree_code="trung_cap")
    school = await seed_school("KV1", level="THCS")
    return await make_profile(
        deps, status=status, cultural_education_level="graduated_thcs",
        academic_history=thcs_history(school), applied_rules={"admission_path_id": chain["path_id"]},
    )


async def test_ca19_xem_truoc_ra_cung_khu_vuc_voi_nop_lai(
    client, admin_token_headers, seed_lead_dependencies
):
    ids = await _legacy_thcs_without_config(seed_lead_dependencies, status="revision_requested")

    preview = await client.post(
        f"/api/v2/admissions/{ids['profile_id']}/preview-priority-kv", json={}, headers=admin_token_headers
    )
    response = await officer_resubmit(client, admin_token_headers, ids["profile_id"])

    assert preview.status_code == 200, preview.text
    assert response.status_code == 200, response.text
    snapshot = (await read_profile(ids["profile_id"])).priority_resolution_snapshot
    assert preview.json()["kv_resolved"] == snapshot["kv_resolved"] == "KV1"


async def test_ca19_ho_so_nhap_thieu_cau_hinh_van_an_dinh_tay_duoc(
    client, admin_user_in_db, seed_lead_dependencies
):
    """Nộp lần đầu vẫn chặn hồ sơ thiếu cấu hình ⇒ cổng ấn định tay ở nháp không được coi là "máy tự tính được"."""
    ids = await _legacy_thcs_without_config(seed_lead_dependencies, status="draft")

    await admin_override_kv(ids["profile_id"], admin_user_in_db["id"], "KV2")

    profile = await read_profile(ids["profile_id"])
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2"
    assert profile.area_resolution_basis == "manual_override"
