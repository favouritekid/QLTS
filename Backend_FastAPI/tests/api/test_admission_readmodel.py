"""Read-model (perf/admissions-list) — cached_completion/readiness đúng, lean
list đọc cột (không graph), stats AVG(cached_completion).

conftest truncate mọi bảng mỗi test → mỗi test tự kiểm soát dataset.
"""
import asyncio
import threading

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.orm import joinedload, selectinload

from app import models
from app.database import AsyncSessionLocal
from app.repositories.admission_repository import _choices_eager_load_options
from app.services import admission_service
from app.tasks.admission_tasks import refresh_admission_derived_task

pytestmark = pytest.mark.asyncio

_SEQ = iter(range(30000, 90000))


async def _make_profile(unit_id, *, status="submitted", reviewer_id=None) -> int:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            n = next(_SEQ)
            lead = models.Lead(
                full_name="ReadModel Test Lead",
                phone="0901112233",
                email=f"rm_{n}@test.com",
                source="website",
                unit_id=unit_id,
            )
            session.add(lead)
            await session.flush()
            profile = models.AdmissionProfile(
                lead_id=lead.id,
                status=status,
                citizen_id=f"0791{n:08d}",
                academic_year=2026,
                version=1,
                applied_rules={"min_gpa": 0, "mandatory_docs": []},
                assigned_reviewer_id=reviewer_id,
            )
            session.add(profile)
            await session.flush()
            return profile.id


async def _set_cached(pid: int, completion: int, readiness: str = "ineligible"):
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                update(models.AdmissionProfile)
                .where(models.AdmissionProfile.id == pid)
                .values(cached_completion=completion, cached_readiness=readiness)
            )


async def _set_status(pid: int, status: str):
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                update(models.AdmissionProfile).where(models.AdmissionProfile.id == pid).values(status=status)
            )


async def _derived(pid: int) -> tuple:
    async with AsyncSessionLocal() as session:
        profile = models.AdmissionProfile
        return (
            await session.execute(
                select(profile.updated_at, profile.cached_completion).where(profile.id == pid)
            )
        ).one()


def _find(payload, pid):
    return next(r for r in payload["profiles"] if r["id"] == pid)


class TestAdmissionReadModel:
    async def test_refresh_matches_live_and_persists(self, seed_lead_dependencies):
        """refresh_derived_fields ghi cột == đúng giá trị live (_compute_*).
        Đây là bất biến eventual-consistency: cached khớp detail-live cùng data.
        """
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id)
        async with AsyncSessionLocal() as session:
            stmt = (
                select(models.AdmissionProfile)
                .where(models.AdmissionProfile.id == pid)
                .options(
                    selectinload(models.AdmissionProfile.lead),
                    # joinedload(document_type) KHỚP eager của sweep task — validator
                    # đọc doc.document_type.code; thiếu nó + hồ sơ có giấy = Missing
                    # Greenlet. Test giữ đúng graph sweep để không cho cảm giác an
                    # toàn giả (dù fixture hiện không có ProfileDocument).
                    selectinload(models.AdmissionProfile.documents).joinedload(
                        models.ProfileDocument.document_type
                    ),
                    selectinload(models.AdmissionProfile.subject_scores),
                    *_choices_eager_load_options(),
                )
            )
            p = (await session.execute(stmt)).scalars().first()
            # _compute_completion_percent → _validate_scores (single-NV) đọc
            # profile.average_score (transient) nên PHẢI _calculate_and_update_
            # totals trước — đúng thứ tự mọi đường thật + refresh_derived_fields.
            admission_service._calculate_and_update_totals(p)
            live_c = admission_service._compute_completion_percent(p, p.documents)
            live_r = admission_service._compute_readiness_status(p, p.documents)
            comp, ready = admission_service.refresh_derived_fields(p, p.documents)
            assert comp == live_c
            assert ready == live_r
            assert p.cached_completion == live_c
            assert p.cached_readiness == live_r
            assert p.cached_derived_at is not None
            await session.commit()

    async def test_lean_list_reads_cached_no_graph(
        self, client: AsyncClient, admin_token_headers: dict, seed_lead_dependencies: dict
    ):
        """List NHẸ đọc completion/eligibility TỪ cột cached; KHÔNG serialize
        choices/documents_checklist; available_actions là list."""
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id)
        await _set_cached(pid, 73, "eligible")

        resp = await client.get("/api/admissions", headers=admin_token_headers)
        assert resp.status_code == 200, resp.text
        row = _find(resp.json(), pid)
        assert row["completion_percent"] == 73
        assert row["eligibility_status"] == "eligible"
        assert "choices" not in row
        assert "documents_checklist" not in row
        assert isinstance(row["available_actions"], list)

    async def test_stats_avg_from_cached_column(
        self, client: AsyncClient, admin_token_headers: dict, seed_lead_dependencies: dict
    ):
        """stats.avg_completion = AVG(cached_completion) SQL (không fetch-all)."""
        unit_id = seed_lead_dependencies["unit_id"]
        p1 = await _make_profile(unit_id)
        p2 = await _make_profile(unit_id)
        await _set_cached(p1, 40)
        await _set_cached(p2, 60)

        resp = await client.get(
            "/api/admissions/stats?academic_year=2026", headers=admin_token_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["avg_completion"] == 50.0

    async def test_lean_list_actions_reject_claim_for_submitted(
        self, client: AsyncClient, admin_token_headers: dict, seed_lead_dependencies: dict
    ):
        """_compute_list_actions: submitted + admin + chưa claim → reject+claim;
        approve chỉ khi không nợ giấy (hồ sơ này không có debt snapshot → approve
        có mặt); admin luôn có assign_officer (bulk-assign bar). unclaim KHÔNG lọt
        vào output list (không UI list nào đọc)."""
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id)
        await _set_cached(pid, 50, "ineligible")
        resp = await client.get("/api/admissions", headers=admin_token_headers)
        row = _find(resp.json(), pid)
        acts = set(row["available_actions"])
        assert "reject" in acts
        assert "claim" in acts  # chưa có reviewer
        assert "approve" in acts  # no document_debt snapshot → không gate
        # Regression guard: bulk "Phân công hàng loạt" cần assign_officer trên MỌI
        # hàng (FE canAssign = every('assign_officer')). Admin → luôn có.
        assert "assign_officer" in acts
        assert "unclaim" not in acts  # dead-data đã bỏ khỏi output list

    async def test_lean_list_actions_dropped_seat_collapses(
        self, client: AsyncClient, admin_token_headers: dict, seed_lead_dependencies: dict
    ):
        """Ghế thôi học (is_dropped=True, status vẫn 'enrolled') → list KHÔNG bày
        action nào (mirror detail-collapse), kể cả assign_officer."""
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id, status="enrolled")
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    update(models.AdmissionProfile)
                    .where(models.AdmissionProfile.id == pid)
                    .values(is_dropped=True, cached_completion=100, cached_readiness="eligible")
                )
        resp = await client.get("/api/admissions", headers=admin_token_headers)
        row = _find(resp.json(), pid)
        assert row["available_actions"] == []

    async def test_refresh_preserves_updated_at(self, seed_lead_dependencies):
        """refresh_derived_fields ghi cached_* NHƯNG KHÔNG bump `updated_at`
        (flag_modified) — sweep 5' không được giả làm 'sửa lần cuối' của mọi hồ sơ
        non-terminal (hỏng sort_by=updated_at / cột CSV / magic-link consumed_at)."""
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id)
        async with AsyncSessionLocal() as session:
            p0 = await session.get(models.AdmissionProfile, pid)
            orig_updated = p0.updated_at
        async with AsyncSessionLocal() as session:
            stmt = (
                select(models.AdmissionProfile)
                .where(models.AdmissionProfile.id == pid)
                .options(
                    selectinload(models.AdmissionProfile.lead),
                    selectinload(models.AdmissionProfile.documents).joinedload(
                        models.ProfileDocument.document_type
                    ),
                    selectinload(models.AdmissionProfile.subject_scores),
                    *_choices_eager_load_options(),
                )
            )
            p = (await session.execute(stmt)).scalars().first()
            admission_service.refresh_derived_fields(p, p.documents)
            assert p.cached_derived_at is not None
            await session.commit()
        async with AsyncSessionLocal() as session:
            p2 = await session.get(models.AdmissionProfile, pid)
            assert p2.cached_completion is not None  # cached ĐÃ ghi (row có UPDATE)
            assert p2.updated_at == orig_updated, (
                "refresh_derived_fields KHÔNG được bump updated_at "
                f"(gốc {orig_updated} → sau refresh {p2.updated_at})"
            )

    @pytest.mark.parametrize("broken", [False, True], ids=["tính được", "tính hỏng"])
    async def test_sweep_khong_ghi_de_ho_so_vua_co_nguoi_luu(self, seed_lead_dependencies, monkeypatch, broken):
        """Cán bộ lưu hồ sơ trong lúc tác vụ đang tính ⇒ `updated_at` không lùi, số tính từ dữ liệu cũ không được ghi;
        hồ sơ khác trong mẻ vẫn ghi, lượt sau tính lại hồ sơ ấy. Hồ sơ bị bỏ không được đếm là đã làm tươi hay hỏng."""
        unit_id = seed_lead_dependencies["unit_id"]
        edited, other = await _make_profile(unit_id), await _make_profile(unit_id)
        computing, saved = threading.Event(), threading.Event()
        compute = admission_service.refresh_derived_fields

        def wait_for_the_save(profile, documents):
            if profile.id == edited:
                computing.set()
                assert saved.wait(30)
                if broken:
                    raise RuntimeError("tính hỏng")
            return compute(profile, documents)

        monkeypatch.setattr(admission_service, "refresh_derived_fields", wait_for_the_save)
        sweep = asyncio.create_task(asyncio.to_thread(refresh_admission_derived_task.run))
        assert await asyncio.to_thread(computing.wait, 30)
        await _set_status(edited, "withdrawn")
        saved_at, _ = await _derived(edited)
        saved.set()

        result = await sweep
        assert await _derived(edited) == (saved_at, None)
        assert (await _derived(other)).cached_completion is not None
        assert (result["refreshed"], result["failed"], result["skipped"]) == (result["scanned"] - 1, 0, 1)

        result = await asyncio.to_thread(refresh_admission_derived_task.run)
        after = await _derived(edited)
        assert after.updated_at == saved_at and (after.cached_completion is None) == broken
        assert (result["failed"], result["skipped"]) == (int(broken), 0)

    async def test_sweep_khong_cho_ho_so_dang_bi_giu(self, seed_lead_dependencies):
        unit_id = seed_lead_dependencies["unit_id"]
        held, other = await _make_profile(unit_id), await _make_profile(unit_id)
        async with AsyncSessionLocal() as holder:
            await holder.execute(
                select(models.AdmissionProfile.id).where(models.AdmissionProfile.id == held).with_for_update()
            )
            result = await asyncio.wait_for(asyncio.to_thread(refresh_admission_derived_task.run), 30)
        assert (await _derived(held)).cached_completion is None
        assert (await _derived(other)).cached_completion is not None
        assert result["skipped"] == 1

    async def test_lean_list_actions_manager_same_unit(
        self, client: AsyncClient, manager_token_headers: dict, seed_lead_dependencies: dict
    ):
        """Manager CÙNG unit → hàng list có assign_officer (nhánh is_manager của
        `_list_action_flags` — bổ sung test admin vốn phủ nhánh is_admin)."""
        unit_id = seed_lead_dependencies["unit_id"]
        pid = await _make_profile(unit_id)  # lead trong unit của manager
        await _set_cached(pid, 50, "ineligible")
        resp = await client.get("/api/admissions", headers=manager_token_headers)
        assert resp.status_code == 200, resp.text
        row = _find(resp.json(), pid)
        assert "assign_officer" in set(row["available_actions"])
