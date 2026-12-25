"""Phase 3 close-out 2026-05-14 — anchor tests for the new-profile
multi-NV inheritance + the submit guard for empty multi-NV choices.

Behavior under test
-------------------
``admission_service.create_profile()`` now sets
``new_profile.uses_choice_engine`` to whatever
``admission_path.admission_round.allow_multi_nv`` is at the moment of
creation. Before this PR, the column always defaulted to ``false`` at
the DB layer because no service path wrote the ``True`` branch — so
even after Phase 3 schema landed, every new profile booted into legacy
single-NV mode regardless of round configuration.

``admission_service.submit_and_evaluate()`` now blocks submission of a
multi-NV profile that carries zero ``AdmissionProfileChoice`` rows.
Without that guard the profile would transition straight into
``reviewing`` and a later ``publish-result`` call would iterate over
an empty ``profile.choices`` list — ``evaluate_cascade()`` silently
returns ``CascadeResult(final_status='rejected')``, the candidate is
auto-rejected with no human review, and no observable error fires.

Non-tautological anchors (memory ``pattern-change-impact-audit``):
asserts the EXACT persisted flag value + the EXACT exception class +
the EXACT message keyword. A regression that drops the inheritance
read flips Anchor 1 to ``False``; a regression that flips the round
flag default to ``True`` flips Anchor 2; a regression that strips
the empty-choices guard surfaces on Anchor 3 with a ``ResourceNotFoundError``
or no exception at all.
"""
from __future__ import annotations

import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from app import models
from app.database import AsyncSessionLocal
from app.repositories import AdmissionRepository
from app.services import admission_service
from app.utils.exceptions import (
    BadRequest, BusinessRuleViolation, ConflictError, ResourceNotFoundError,
)
from tests._cho_khoa import cho_bi_chan, mo_phien, pid_cua


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------
# Fixture: minimal admission chain seeded with a round + path + lead +
# active user (for IDOR check inside create_profile). All knobs live on
# the round so each test toggles ``allow_multi_nv`` independently.
# ---------------------------------------------------------------------


@pytest_asyncio.fixture
async def seed_round_path_lead(admin_user_in_db, seed_lead_dependencies):
    """Build the dependency chain create_profile / submit_and_evaluate need.

    Depends on ``seed_lead_dependencies`` to ensure the conftest-seeded
    OrganizationUnit + MajorProgram + ConsultationStatus rows exist —
    pulling them via ``select().scalar_one()`` without the dependency
    raises ``NoResultFound`` in a fresh test DB (conftest seeds these
    inside the fixture, not at schema init time).
    """
    suffix = uuid.uuid4().hex[:8]
    unit_id = seed_lead_dependencies["unit_id"]
    program_id = seed_lead_dependencies["major_program_id"]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            # Offering chain
            offering_type_config = models.ConfigOfferingType(
                code=f"p3_inh_{suffix}",
                name=f"P3 inherit anchor {suffix}",
                is_active=True,
            )
            s.add(offering_type_config)
            await s.flush()

            offering = models.ProgramOffering(
                offering_type=f"p3_inh_{suffix}",
                program_id=program_id,
                offering_type_id=offering_type_config.id,
            )
            s.add(offering)
            await s.flush()

            academic_info = models.OfferingAcademicInfo(
                offering_id=offering.id,
                academic_year=2026,
                is_published=True,
            )
            s.add(academic_info)
            await s.flush()

            method = models.AdmissionMethod(
                code=f"p3_method_{suffix}",
                name="P3 inherit method",
                is_active=True,
            )
            s.add(method)
            await s.flush()

            criteria = models.AdmissionCriteria(
                method_id=method.id,
                code=f"p3_crit_{suffix}",
                name="P3 inherit criteria",
                min_gpa=0,
                is_active=True,
            )
            s.add(criteria)
            await s.flush()

            # Round: default allow_multi_nv=False; individual tests flip.
            round_obj = models.OfferingAdmissionRound(
                academic_year=2026,
                round_code=f"P3I_{suffix}",
                round_name=f"P3 inherit {suffix}",
                is_active=True,
                allow_multi_nv=False,
            )
            s.add(round_obj)
            await s.flush()

            path = models.AdmissionPath(
                academic_info_id=academic_info.id,
                admission_method_id=method.id,
                admission_round_id=round_obj.id,
                criteria_id=criteria.id,
                status="active",
            )
            s.add(path)
            await s.flush()

            # Lead
            lead = models.Lead(
                full_name=f"P3 inherit lead {suffix}",
                phone=f"090{random.randint(1000000, 9999999)}",
                email=f"p3_inh_{suffix}@test.com",
                source="website",
                unit_id=unit_id,
                offering_id=offering.id,
            )
            s.add(lead)
            await s.flush()

            # Consultation (create_profile precondition — service rejects
            # leads with no_consultation / consultation_missing_status).
            # ``sts06`` ("Dong y tu van") is seeded by conftest and is
            # non-universal so it passes the universal-status gate.
            consult = models.Consultation(
                lead_id=lead.id,
                method="phone",
                notes="P3 inherit setup",
                officer_id=admin_user_in_db["id"],
                consultation_status_id="sts06",
            )
            s.add(consult)

            return {
                "lead_id": lead.id,
                "round_id": round_obj.id,
                "admission_method_id": method.id,
                "academic_year": 2026,
                "admin_user_id": admin_user_in_db["id"],
            }


async def _set_round_flag(round_id: int, allow_multi_nv: bool) -> None:
    """Flip the round flag in a fresh session so create_profile reads the
    persisted value, not whatever the fixture session held in memory."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            r = await s.get(models.OfferingAdmissionRound, round_id)
            r.allow_multi_nv = allow_multi_nv


# ---------------------------------------------------------------------
# Anchor 1 — Round allow_multi_nv=True → new profile uses_choice_engine=True
# ---------------------------------------------------------------------


async def test_create_profile_inherits_multi_nv_true_when_round_enabled(
    seed_round_path_lead,
) -> None:
    """Round-level multi-NV flag must propagate into the new profile so the
    Phase 3 engine becomes active for that profile from creation time."""
    await _set_round_flag(seed_round_path_lead["round_id"], allow_multi_nv=True)

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed_round_path_lead["admin_user_id"])
        profile = await admission_service.create_profile(
            db=s,
            lead_id=seed_round_path_lead["lead_id"],
            admission_method_id=seed_round_path_lead["admission_method_id"],
            admission_round_id=seed_round_path_lead["round_id"],
            current_user=admin,
            academic_year=seed_round_path_lead["academic_year"],
        )
        await s.commit()

        # Re-fetch from a fresh session so we exercise the persisted column,
        # not the in-memory ORM instance.
    async with AsyncSessionLocal() as s2:
        persisted = await s2.get(models.AdmissionProfile, profile.id)
        assert persisted.uses_choice_engine is True, (
            "Profile should inherit uses_choice_engine=True when round "
            f"allow_multi_nv=True; got {persisted.uses_choice_engine!r}"
        )


@pytest.mark.parametrize("nguoi_tao", ["can_bo", "quan_ly", "quan_tri_vien"])
async def test_create_profile_dat_ngay_giao_khi_nhan_lead_chua_co_nguoi(
    seed_round_path_lead, officer_user_in_db, manager_user_in_db, nguoi_tao
) -> None:
    """Cán bộ tạo hồ sơ thì nhận luôn lead chưa ai phụ trách ⇒ ngày giao là lúc này. Quản lý
    hay quản trị viên tạo thì lead vẫn chưa có người, nên cũng chưa có ngày giao."""
    is_officer = nguoi_tao == "can_bo"
    creator_id = {
        "can_bo": officer_user_in_db["id"],
        "quan_ly": manager_user_in_db["id"],
        "quan_tri_vien": seed_round_path_lead["admin_user_id"],
    }[nguoi_tao]
    async with AsyncSessionLocal() as s:
        lead = await s.get(models.Lead, seed_round_path_lead["lead_id"])
        assert lead.assigned_officer_id is None and lead.assigned_at is None
        creator = await s.get(models.User, creator_id)
        await admission_service.create_profile(
            db=s,
            lead_id=lead.id,
            admission_method_id=seed_round_path_lead["admission_method_id"],
            admission_round_id=seed_round_path_lead["round_id"],
            current_user=creator,
            academic_year=seed_round_path_lead["academic_year"],
        )
        await s.commit()

    async with AsyncSessionLocal() as s2:
        lead = await s2.get(models.Lead, seed_round_path_lead["lead_id"])
        if not is_officer:
            assert (lead.assigned_officer_id, lead.assigned_at) == (None, None)
            return
        assert lead.assigned_officer_id == creator_id
        assert lead.assigned_at is not None
        assert abs(datetime.now(timezone.utc) - lead.assigned_at) < timedelta(minutes=5)


async def _tao_ho_so_roi_luu(phien, seed: dict, ma_nguoi_tao: int) -> int:
    ho_so = await admission_service.create_profile(
        db=phien,
        lead_id=seed["lead_id"],
        admission_method_id=seed["admission_method_id"],
        admission_round_id=seed["round_id"],
        current_user=await phien.get(models.User, ma_nguoi_tao),
        academic_year=seed["academic_year"],
    )
    await phien.commit()
    return ho_so.id


@pytest.mark.parametrize("vua_doi", ["giao_nguoi_khac", "sang_don_vi_khac"])
async def test_create_profile_khong_gianh_lead_dang_duoc_chuyen(
    seed_round_path_lead, officer_user_in_db, vua_doi
) -> None:
    """Lượt chuyển lead đã ghi mà CHƯA commit lúc cán bộ bấm tạo hồ sơ. Lượt tạo phải đứng
    chờ rồi thấy kết quả; chỉ đọc lại mà không khoá thì vẫn thấy lead chưa ai phụ trách,
    và ghi đè người vừa nhận."""
    lead_id = seed_round_path_lead["lead_id"]
    async with mo_phien(2) as (s, chuyen, chay):
        lead = await s.get(models.Lead, lead_id)
        assert lead.assigned_officer_id is None

        dang_chuyen = await chuyen.get(models.Lead, lead_id)
        if vua_doi == "giao_nguoi_khac":
            dang_chuyen.assigned_officer_id = seed_round_path_lead["admin_user_id"]
            dang_chuyen.assigned_at = datetime(2026, 3, 2, tzinfo=timezone.utc)
        else:
            don_vi_khac = models.OrganizationUnit(id=2001, name="Đơn vị khác", type="department")
            chuyen.add(don_vi_khac)
            await chuyen.flush()
            dang_chuyen.unit_id = don_vi_khac.id
        await chuyen.flush()
        mong_doi = (
            dang_chuyen.assigned_officer_id, dang_chuyen.assigned_at, dang_chuyen.unit_id
        )

        luot = chay(_tao_ho_so_roi_luu(s, seed_round_path_lead, officer_user_in_db["id"]))
        await cho_bi_chan(chuyen, luot, models.Lead)
        await chuyen.commit()
        with pytest.raises(ResourceNotFoundError):
            await luot

    async with AsyncSessionLocal() as s3:
        lead = await s3.get(models.Lead, lead_id)
        assert (lead.assigned_officer_id, lead.assigned_at, lead.unit_id) == mong_doi


@pytest.mark.parametrize("nguoi_sau, loi", [
    ("can_bo_khac", ResourceNotFoundError), ("quan_tri_vien", ConflictError),
])
async def test_create_profile_hai_nguoi_cung_tao_thi_nguoi_sau_bi_tu_choi(
    seed_round_path_lead, officer_user_in_db, nguoi_sau, loi
) -> None:
    """Hai người cùng đứng đợi một lead chưa ai phụ trách, rồi được thả một lúc: người sau phải
    thấy lead đã có người, đã có hồ sơ. Giữ lead ở mức mà cả hai cùng giữ được, hoặc chèn hồ sơ
    rồi mới đợi lead, thì hai bên chờ vòng và một người nhận lỗi hệ thống."""
    lead_id, nguoi_truoc = seed_round_path_lead["lead_id"], officer_user_in_db["id"]
    async with AsyncSessionLocal() as s:
        mot = await s.get(models.User, nguoi_truoc)
        can_bo_khac = models.User(
            username="can_bo_hai", email="can_bo_hai@test.com", password_hash=mot.password_hash,
            full_name="Cán bộ hai", role=mot.role, status=mot.status, unit_id=mot.unit_id,
        )
        s.add(can_bo_khac)
        await s.commit()
        ma_nguoi_sau = {
            "can_bo_khac": can_bo_khac.id, "quan_tri_vien": seed_round_path_lead["admin_user_id"],
        }[nguoi_sau]

    async with mo_phien(3) as (giu, *phien, chay):
        await giu.execute(select(models.Lead.id).where(models.Lead.id == lead_id).with_for_update())
        luot = []
        for p, ma in zip(phien, (nguoi_truoc, ma_nguoi_sau)):
            pid = await pid_cua(p)
            luot.append(chay(_tao_ho_so_roi_luu(p, seed_round_path_lead, ma)))
            await cho_bi_chan(giu, luot[-1], models.Lead, pid)
        await giu.rollback()
        ket_qua = await asyncio.wait_for(asyncio.gather(*luot, return_exceptions=True), 60)

    assert [type(kq) for kq in ket_qua] == [int, loi], ket_qua
    async with AsyncSessionLocal() as s:
        lead = await s.get(models.Lead, lead_id)
        assert lead.assigned_officer_id == nguoi_truoc


@pytest.mark.parametrize("vua_doi, loi", [
    ({"full_name": "Tên Vừa Sửa", "phone": "0987654321", "email": "vua_sua@test.com"}, None),
    ({"consultation_status_id": "NGUNG_TU_VAN"}, BusinessRuleViolation),
    ({"deleted_at": datetime(2026, 3, 2, tzinfo=timezone.utc)}, ResourceNotFoundError),
], ids=["ten_so_thu", "ngung_tu_van", "da_xoa"])
async def test_create_profile_theo_lead_doc_khi_da_giu(seed_round_path_lead, vua_doi, loi) -> None:
    """Lượt khác đã sửa lead mà CHƯA commit lúc quản trị viên bấm tạo hồ sơ. Đọc lead trước khi
    giữ thì hồ sơ mới mang họ tên và số cũ, và lead vừa ngừng tư vấn hay vừa bị xoá vẫn có thêm
    hồ sơ."""
    lead_id = seed_round_path_lead["lead_id"]
    async with AsyncSessionLocal() as s:
        s.add(models.ConsultationStatus(
            id="NGUNG_TU_VAN", name="Ngừng tư vấn", color_code="#000000", is_final=True,
            phase="consultation",
        ))
        await s.commit()

    async with mo_phien(2) as (sua, tao, chay):
        cu = await tao.get(models.Lead, lead_id)  # bản cũ nằm sẵn trong phiên
        assert not {(t, getattr(cu, t)) for t in vua_doi} & set(vua_doi.items())
        await sua.execute(update(models.Lead).where(models.Lead.id == lead_id).values(**vua_doi))
        luot = chay(_tao_ho_so_roi_luu(tao, seed_round_path_lead, seed_round_path_lead["admin_user_id"]))
        await cho_bi_chan(sua, luot, models.Lead)
        await sua.commit()
        if loi:
            with pytest.raises(loi):
                await luot
            return
        ma_ho_so = await luot

    async with AsyncSessionLocal() as s:
        ho_so = await s.get(models.AdmissionProfile, ma_ho_so)
        assert {t: getattr(ho_so, t) for t in vua_doi} == vua_doi


async def test_create_profile_cho_lead_da_co_ho_so_nam_truoc(seed_round_path_lead) -> None:
    """Hồ sơ cũ tự nạp kèm chính lead ấy. Đọc đè cả chùm quan hệ trong một câu thì lần nạp kèm
    xoá mất ngành của lead, và lượt tạo hồ sơ năm mới đổ lỗi hệ thống."""
    lead_id = seed_round_path_lead["lead_id"]
    async with AsyncSessionLocal() as s:
        s.add(models.AdmissionProfile(
            lead_id=lead_id, academic_year=2025, status="approved", citizen_id="012345000000",
            applied_rules={},
        ))
        await s.commit()
    async with AsyncSessionLocal() as s:
        await _tao_ho_so_roi_luu(s, seed_round_path_lead, seed_round_path_lead["admin_user_id"])
    async with AsyncSessionLocal() as s:
        cac_nam = await s.scalars(
            select(models.AdmissionProfile.academic_year)
            .where(models.AdmissionProfile.lead_id == lead_id)
            .order_by(models.AdmissionProfile.academic_year)
        )
        assert cac_nam.all() == [2025, seed_round_path_lead["academic_year"]]


@pytest.mark.parametrize("la_quan_ly, vua_ve", [
    pytest.param(False, False, id="o_ngoai"),
    pytest.param(False, True, id="vua_ve_don_vi"),
    pytest.param(True, False, id="quan_ly"),
])
async def test_create_profile_lead_ngoai_don_vi_thi_tu_choi_ngay(
    seed_round_path_lead, officer_user_in_db, manager_user_in_db, la_quan_ly, vua_ve
) -> None:
    """Người ngoài đơn vị nhận 404 ngay: không đứng đợi người đang giữ lead, cũng không giữ nó.
    Lead về đơn vị ngay sau câu khoá cũng vậy: chưa giữ được lead thì không được đi tiếp."""
    lead_id = seed_round_path_lead["lead_id"]
    nguoi_tao = manager_user_in_db if la_quan_ly else officer_user_in_db
    sua_lead = update(models.Lead).where(models.Lead.id == lead_id)
    doc_that = AdmissionRepository.get_lead_with_offering

    async with mo_phien(2) as (giu, tao, chay):
        don_vi = await giu.scalar(select(models.Lead.unit_id).where(models.Lead.id == lead_id))
        giu.add(models.OrganizationUnit(id=2001, name="Đơn vị khác", type="department"))
        await giu.flush()
        await giu.execute(sua_lead.values(unit_id=2001))
        await giu.commit()
        await giu.execute(select(models.Lead.id).where(models.Lead.id == lead_id).with_for_update())

        async def doc(repo, ma):
            if vua_ve:
                await giu.execute(sua_lead.values(unit_id=don_vi))
                await giu.commit()
            return await doc_that(repo, ma)

        with (
            patch.object(AdmissionRepository, "get_lead_with_offering", doc),
            pytest.raises(ResourceNotFoundError),
        ):
            await asyncio.wait_for(
                chay(_tao_ho_so_roi_luu(tao, seed_round_path_lead, nguoi_tao["id"])), 20
            )


# ---------------------------------------------------------------------
# Anchor 2 — Round allow_multi_nv=False → new profile uses_choice_engine=False
# ---------------------------------------------------------------------


async def test_create_profile_inherits_multi_nv_false_when_round_legacy(
    seed_round_path_lead,
) -> None:
    """Legacy backward-compat: when the round has NOT been flipped, new
    profiles must stay on legacy single-NV mode (the existing 10 prod
    legacy profiles + future profiles in unconverted rounds rely on this)."""
    # Round seeded with allow_multi_nv=False by the fixture; assert again
    # explicitly to harden the test against future fixture drift.
    await _set_round_flag(seed_round_path_lead["round_id"], allow_multi_nv=False)

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed_round_path_lead["admin_user_id"])
        profile = await admission_service.create_profile(
            db=s,
            lead_id=seed_round_path_lead["lead_id"],
            admission_method_id=seed_round_path_lead["admission_method_id"],
            admission_round_id=seed_round_path_lead["round_id"],
            current_user=admin,
            academic_year=seed_round_path_lead["academic_year"],
        )
        await s.commit()

    async with AsyncSessionLocal() as s2:
        persisted = await s2.get(models.AdmissionProfile, profile.id)
        assert persisted.uses_choice_engine is False, (
            "Profile should default to legacy single-NV when round "
            f"allow_multi_nv=False; got {persisted.uses_choice_engine!r}"
        )


# ---------------------------------------------------------------------
# Anchor 3 — Submit guard: multi-NV profile w/ zero choices → BadRequest
# ---------------------------------------------------------------------


async def test_submit_blocked_when_multi_nv_profile_has_no_choices(
    seed_round_path_lead,
) -> None:
    """Without this guard ``evaluate_cascade`` would later iterate an empty
    list and auto-reject the candidate. Anchor catches a regression that
    drops the count(choices) check from ``submit_and_evaluate``."""
    await _set_round_flag(seed_round_path_lead["round_id"], allow_multi_nv=True)

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed_round_path_lead["admin_user_id"])
        profile = await admission_service.create_profile(
            db=s,
            lead_id=seed_round_path_lead["lead_id"],
            admission_method_id=seed_round_path_lead["admission_method_id"],
            admission_round_id=seed_round_path_lead["round_id"],
            current_user=admin,
            academic_year=seed_round_path_lead["academic_year"],
        )
        await s.commit()
        # Sanity: the new profile is multi-NV per Anchor 1's contract.
        assert profile.uses_choice_engine is True

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed_round_path_lead["admin_user_id"])
        with pytest.raises(BadRequest) as exc_info:
            await admission_service.submit_and_evaluate(
                db=s,
                profile_id=profile.id,
                current_user=admin,
            )

    # Message anchor: future readers should see WHY the submit was rejected.
    assert "nguyện vọng" in str(exc_info.value).lower(), (
        f"Submit guard message should mention 'nguyện vọng'; "
        f"got: {exc_info.value!s}"
    )


# ---------------------------------------------------------------------
# Anchor 4 — 3-col lookup binds to the EXACT round among two sharing
# (offering, year, method). Round contract hardening (plan v4 Section A /
# Blocker-2): the core bug was the 2-col ``.first()`` picking an arbitrary
# round (DOT_1 vs DOT_2). This is the durable CI proof of the fix
# (smoke E2E covered it manually; this keeps it regression-locked).
# ---------------------------------------------------------------------


@pytest_asyncio.fixture
async def seed_two_round_two_lead(admin_user_in_db, seed_lead_dependencies):
    """One offering+method with TWO active paths in TWO rounds (DOT_1
    allow_multi_nv=False, DOT_2 allow_multi_nv=True) + two leads. The two
    paths share (academic_info, method) and differ only by round — exactly
    the prod shape that broke the 2-col ``.first()`` lookup."""
    suffix = uuid.uuid4().hex[:8]
    unit_id = seed_lead_dependencies["unit_id"]
    program_id = seed_lead_dependencies["major_program_id"]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            ot = models.ConfigOfferingType(
                code=f"p3_2r_{suffix}", name=f"2round {suffix}", is_active=True
            )
            s.add(ot)
            await s.flush()
            offering = models.ProgramOffering(
                offering_type=f"p3_2r_{suffix}",
                program_id=program_id,
                offering_type_id=ot.id,
            )
            s.add(offering)
            await s.flush()
            ai = models.OfferingAcademicInfo(
                offering_id=offering.id, academic_year=2026, is_published=True
            )
            s.add(ai)
            await s.flush()
            method = models.AdmissionMethod(
                code=f"p3_2r_m_{suffix}", name="2round method", is_active=True
            )
            s.add(method)
            await s.flush()
            # ADM-003: AdmissionPath.criteria_id is UNIQUE → one criteria per path.
            crit1 = models.AdmissionCriteria(
                method_id=method.id, code=f"p3_2r_c1_{suffix}",
                name="c1", min_gpa=0, is_active=True,
            )
            crit2 = models.AdmissionCriteria(
                method_id=method.id, code=f"p3_2r_c2_{suffix}",
                name="c2", min_gpa=0, is_active=True,
            )
            s.add_all([crit1, crit2])
            await s.flush()
            r1 = models.OfferingAdmissionRound(
                academic_year=2026, round_code=f"D1_{suffix}",
                round_name=f"Dot 1 {suffix}", is_active=True, allow_multi_nv=False,
            )
            r2 = models.OfferingAdmissionRound(
                academic_year=2026, round_code=f"D2_{suffix}",
                round_name=f"Dot 2 {suffix}", is_active=True, allow_multi_nv=True,
            )
            s.add_all([r1, r2])
            await s.flush()
            p1 = models.AdmissionPath(
                academic_info_id=ai.id, admission_method_id=method.id,
                admission_round_id=r1.id, criteria_id=crit1.id, status="active",
            )
            p2 = models.AdmissionPath(
                academic_info_id=ai.id, admission_method_id=method.id,
                admission_round_id=r2.id, criteria_id=crit2.id, status="active",
            )
            s.add_all([p1, p2])
            await s.flush()
            leads = []
            for tag in ("A", "B"):
                lead = models.Lead(
                    full_name=f"2round {tag} {suffix}",
                    phone=f"090{random.randint(1000000, 9999999)}",
                    email=f"p3_2r_{tag}_{suffix}@test.com",
                    source="website", unit_id=unit_id, offering_id=offering.id,
                )
                s.add(lead)
                await s.flush()
                s.add(models.Consultation(
                    lead_id=lead.id, method="phone", notes="2round setup",
                    officer_id=admin_user_in_db["id"], consultation_status_id="sts06",
                ))
                leads.append(lead.id)
            return {
                "lead_a_id": leads[0],
                "lead_b_id": leads[1],
                "round_dot1_id": r1.id,
                "round_dot2_id": r2.id,
                "admission_method_id": method.id,
                "academic_year": 2026,
                "admin_user_id": admin_user_in_db["id"],
            }


async def test_create_profile_3col_binds_to_exact_round_among_two(
    seed_two_round_two_lead,
) -> None:
    """ANCHOR (plan v4 Blocker-2): with two active paths sharing (offering,
    year, method) but different rounds, create_profile binds each profile to
    the round its caller passed — NOT an arbitrary ``.first()``.

    lead_A + DOT_1 → applied_rules.admission_round_id == DOT_1 + uses_choice_
    engine False; lead_B + DOT_2 → DOT_2 + True. A regression reverting to the
    2-col lookup would bind BOTH to the same (arbitrary) round → the distinct-
    round assert (or one engine assert) fails. Re-fetched in a fresh session
    so the assertion exercises the persisted column, not the in-memory object.
    """
    seed = seed_two_round_two_lead

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed["admin_user_id"])
        prof_a = await admission_service.create_profile(
            db=s,
            lead_id=seed["lead_a_id"],
            admission_method_id=seed["admission_method_id"],
            admission_round_id=seed["round_dot1_id"],
            current_user=admin,
            academic_year=2026,
        )
        pid_a = prof_a.id
        await s.commit()

    async with AsyncSessionLocal() as s:
        admin = await s.get(models.User, seed["admin_user_id"])
        prof_b = await admission_service.create_profile(
            db=s,
            lead_id=seed["lead_b_id"],
            admission_method_id=seed["admission_method_id"],
            admission_round_id=seed["round_dot2_id"],
            current_user=admin,
            academic_year=2026,
        )
        pid_b = prof_b.id
        await s.commit()

    async with AsyncSessionLocal() as s:
        pa = await s.get(models.AdmissionProfile, pid_a)
        pb = await s.get(models.AdmissionProfile, pid_b)
        assert pa.applied_rules["admission_round_id"] == seed["round_dot1_id"], (
            f"lead_A bound to {pa.applied_rules.get('admission_round_id')}, "
            f"expected DOT_1 {seed['round_dot1_id']}"
        )
        assert pb.applied_rules["admission_round_id"] == seed["round_dot2_id"], (
            f"lead_B bound to {pb.applied_rules.get('admission_round_id')}, "
            f"expected DOT_2 {seed['round_dot2_id']}"
        )
        assert pa.applied_rules["admission_round_id"] != pb.applied_rules["admission_round_id"], (
            "two profiles must bind to DISTINCT rounds — 3-col disambiguation "
            "(2-col .first() regression would collapse them to one round)"
        )
        assert pa.uses_choice_engine is False, (
            f"DOT_1 allow_multi_nv=False → uses_choice_engine False, got "
            f"{pa.uses_choice_engine!r}"
        )
        assert pb.uses_choice_engine is True, (
            f"DOT_2 allow_multi_nv=True → uses_choice_engine True, got "
            f"{pb.uses_choice_engine!r}"
        )
