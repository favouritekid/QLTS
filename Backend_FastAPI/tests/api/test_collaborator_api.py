# tests/api/test_collaborator_api.py
"""
Collaborator API Tests — IDOR, Security, Validation, CTV Access

Tests the HTTP layer: IDOR protection (deps.py), Casbin enforcement,
request validation, and CTV self-service endpoints.
"""
import logging

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import insert

from app import models
from app.core.constants import UserRole
from tests._lead_status_test_ids import INITIAL_LEAD_STATUS_ID
from app.database import AsyncSessionLocal
from app.security import get_password_hash

try:
    from tests.fixtures.constants import AuthURLs, TestOrgData
except ImportError:
    logging.warning("Could not import constants from tests.fixtures.constants")

try:
    from casbin_async_sqlalchemy_adapter.adapter import CasbinRule
except ImportError:
    CasbinRule = None

from app.main import fastapi_app as app

log = logging.getLogger(__name__)


# =============================================================================
# URLs
# =============================================================================

COLLABORATORS_URL = "/api/collaborators"
CLAIMS_URL = f"{COLLABORATORS_URL}/claims"
CTV_URL = "/api/ctv"


# =============================================================================
# HELPERS
# =============================================================================

async def _create_user_with_role(
    user_data: dict, casbin_role: str, unit_id: int = None
) -> dict:
    """Create user in DB and assign Casbin role."""
    user_info = {}
    async with AsyncSessionLocal() as session:
        async with session.begin():
            user = models.User(
                username=user_data["username"],
                email=user_data["email"],
                password_hash=get_password_hash(user_data["password"]),
                role=user_data["role"],
                status=user_data["status"],
                full_name=user_data.get("full_name", user_data["username"]),
                unit_id=unit_id,
            )
            session.add(user)
            await session.flush()
            db_user_id = user.id

            if CasbinRule:
                casbin_policy = insert(CasbinRule).values(
                    ptype="g", v0=f"user:{db_user_id}", v1=casbin_role
                )
                await session.execute(casbin_policy)

            user_info = {
                "id": db_user_id,
                "username": user_data["username"],
                "email": user_data["email"],
                "password": user_data["password"],
            }

    if hasattr(app.state, "enforcer") and app.state.enforcer:
        try:
            await app.state.enforcer.load_policy()
        except Exception:
            pass

    return user_info


async def _get_auth_headers(client: AsyncClient, user_info: dict) -> dict:
    """Login and get auth headers + raw token.

    IMPORTANT: httpx stores cookies across requests. When multiple users login,
    the LAST cookie wins. To avoid cookie conflicts, we store the raw token
    and set it explicitly via Cookie header in requests.
    """
    res = await client.post(
        AuthURLs.LOGIN,
        data={"username": user_info["username"], "password": user_info["password"]},
    )
    assert res.status_code == 200, f"Login failed for {user_info['username']}: {res.text}"
    token = res.cookies.get("access_token")
    assert token, f"No access_token cookie for {user_info['username']}"
    # Use Cookie header instead of Authorization to match app's cookie-first priority
    return {"Cookie": f"access_token={token}"}


# =============================================================================
# FIXTURES
# =============================================================================


@pytest_asyncio.fixture(scope="function")
async def seed_collab_deps(setup_test_database):
    """Seed org unit and pipeline dependencies for collaborator tests."""
    unit_data = TestOrgData.UNIT_1
    async with AsyncSessionLocal() as session:
        async with session.begin():
            unit = models.OrganizationUnit(**unit_data)
            session.add(unit)

            # Minimal pipeline for lead creation
            stage = models.PipelineStage(id="CTV_STAGE", name="CTV Stage", order=10)
            session.add(stage)

            # ``code`` là ĐỊNH DANH CHUẨN mà ``StatusHelper.get_initial_status``
            # tra; thiếu nó thì đường CTV claim fail-closed 503 (trước bản vá nó
            # ghi lead với consultation_status_id=NULL rồi vẫn trả 201).
            from app.core.status_mapping import INITIAL_CONSULTATION_STATUS_CODE

            status = models.ConsultationStatus(
                id=INITIAL_LEAD_STATUS_ID,
                code=INITIAL_CONSULTATION_STATUS_CODE,
                name="New Lead (CTV Test)",
                color_code="#0000FF",
                stage_id="CTV_STAGE",
            )
            session.add(status)

    return {"unit_id": unit_data["id"]}


@pytest_asyncio.fixture(scope="function")
async def second_unit_data(seed_collab_deps):
    """Create a second unit for cross-unit IDOR tests."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            unit2 = models.OrganizationUnit(id=2001, name="Second Unit", type="department")
            session.add(unit2)
    return {"unit_id": 2001}


@pytest_asyncio.fixture(scope="function")
async def admin_api(client: AsyncClient, seed_collab_deps):
    """Admin user with token."""
    user_info = await _create_user_with_role(
        {"username": "api_admin", "email": "api_admin@t.com", "password": "AdminP@ss123!", "role": "admin", "status": "active"},
        "role:admin",
    )
    headers = await _get_auth_headers(client, user_info)
    return {**user_info, "headers": headers}


@pytest_asyncio.fixture(scope="function")
async def manager_api(client: AsyncClient, seed_collab_deps):
    """Manager user with token (in unit 1)."""
    user_info = await _create_user_with_role(
        {"username": "api_manager", "email": "api_mgr@t.com", "password": "MgrP@ss123!", "role": "manager", "status": "active"},
        "role:manager",
        unit_id=seed_collab_deps["unit_id"],
    )
    headers = await _get_auth_headers(client, user_info)
    return {**user_info, "headers": headers}


@pytest_asyncio.fixture(scope="function")
async def officer_api(client: AsyncClient, seed_collab_deps):
    """Officer user with token (in unit 1)."""
    user_info = await _create_user_with_role(
        {"username": "api_officer", "email": "api_off@t.com", "password": "OffP@ss123!", "role": "officer", "status": "active"},
        "role:officer",
        unit_id=seed_collab_deps["unit_id"],
    )
    headers = await _get_auth_headers(client, user_info)
    return {**user_info, "headers": headers}


@pytest_asyncio.fixture(scope="function")
async def ctv_api(client: AsyncClient, seed_collab_deps, officer_api):
    """CTV user with token and active collaborator record."""
    user_info = await _create_user_with_role(
        {"username": "api_ctv", "email": "api_ctv@t.com", "password": "CTVP@ss123!", "role": "collaborator", "status": "active"},
        "role:collaborator",
        unit_id=seed_collab_deps["unit_id"],
    )
    # Create Collaborator record linked to user
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0100",
                full_name="API CTV User",
                phone="0811000001",
                email="api_ctv@t.com",
                status="active",
                unit_id=seed_collab_deps["unit_id"],
                user_id=user_info["id"],
                managed_by_officer_id=officer_api["id"],
            )
            session.add(collab)
            await session.flush()
            collab_id = collab.id
    headers = await _get_auth_headers(client, user_info)
    return {**user_info, "headers": headers, "collaborator_id": collab_id}


@pytest_asyncio.fixture(scope="function")
async def collab_in_unit1(seed_collab_deps):
    """Create a collaborator in unit 1 for admin/manager tests."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0200",
                full_name="Unit1 CTV",
                phone="0811000200",
                status="active",
                unit_id=seed_collab_deps["unit_id"],
            )
            session.add(collab)
            await session.flush()
            return {"id": collab.id, "unit_id": seed_collab_deps["unit_id"]}


@pytest_asyncio.fixture(scope="function")
async def collab_in_unit2(second_unit_data):
    """Create a collaborator in unit 2 for IDOR tests."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0300",
                full_name="Unit2 CTV",
                phone="0811000300",
                status="active",
                unit_id=second_unit_data["unit_id"],
            )
            session.add(collab)
            await session.flush()
            return {"id": collab.id, "unit_id": second_unit_data["unit_id"]}


@pytest_asyncio.fixture(scope="function")
async def collab_managed_by_officer(seed_collab_deps, officer_api):
    """CTV managed by officer in unit 1."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0400",
                full_name="Officer Managed CTV",
                phone="0811000400",
                status="active",
                unit_id=seed_collab_deps["unit_id"],
                managed_by_officer_id=officer_api["id"],
            )
            session.add(collab)
            await session.flush()
            return {"id": collab.id, "unit_id": seed_collab_deps["unit_id"]}


# =============================================================================
# TestCollaboratorIDOR
# =============================================================================


@pytest.mark.asyncio
class TestCollaboratorIDOR:
    """IDOR protection via deps.py."""

    async def test_admin_get_any_collaborator(
        self, client: AsyncClient, admin_api, collab_in_unit2,
    ):
        """Admin can GET collaborator in any unit."""
        res = await client.get(
            f"{COLLABORATORS_URL}/{collab_in_unit2['id']}",
            headers=admin_api["headers"],
        )
        assert res.status_code == 200

    async def test_manager_get_own_unit_collaborator(
        self, client: AsyncClient, manager_api, collab_in_unit1,
    ):
        """Manager can GET collaborator in own unit."""
        res = await client.get(
            f"{COLLABORATORS_URL}/{collab_in_unit1['id']}",
            headers=manager_api["headers"],
        )
        assert res.status_code == 200

    async def test_manager_get_other_unit_collaborator(
        self, client: AsyncClient, manager_api, collab_in_unit2,
    ):
        """Manager cannot GET collaborator in other unit -> 404 (NOT 403)."""
        res = await client.get(
            f"{COLLABORATORS_URL}/{collab_in_unit2['id']}",
            headers=manager_api["headers"],
        )
        assert res.status_code == 404

    async def test_officer_get_unmanaged_collaborator(
        self, client: AsyncClient, officer_api, collab_in_unit1,
    ):
        """Officer cannot GET collaborator NOT managed by them -> 404 (IDOR)."""
        res = await client.get(
            f"{COLLABORATORS_URL}/{collab_in_unit1['id']}",
            headers=officer_api["headers"],
        )
        assert res.status_code == 404

    async def test_officer_get_managed_collaborator(
        self, client: AsyncClient, officer_api, collab_managed_by_officer,
    ):
        """Officer can GET collaborator managed by them -> 200."""
        res = await client.get(
            f"{COLLABORATORS_URL}/{collab_managed_by_officer['id']}",
            headers=officer_api["headers"],
        )
        assert res.status_code == 200


# =============================================================================
# TestCollaboratorListFiltering
# =============================================================================


@pytest.mark.asyncio
class TestCollaboratorListFiltering:
    """Manager forced unit filter."""

    async def test_manager_list_forced_unit(
        self, client: AsyncClient, manager_api, collab_in_unit1, collab_in_unit2,
    ):
        """Manager sees only own unit collaborators."""
        res = await client.get(COLLABORATORS_URL, headers=manager_api["headers"])
        assert res.status_code == 200
        data = res.json()
        for collab in data["collaborators"]:
            assert collab["unit_id"] == manager_api.get("unit_id", collab_in_unit1["unit_id"])

    async def test_manager_list_ignores_unit_param(
        self, client: AsyncClient, manager_api, collab_in_unit2,
    ):
        """Manager passes unit_id=other -> still forced to own unit."""
        res = await client.get(
            f"{COLLABORATORS_URL}?unit_id={collab_in_unit2['unit_id']}",
            headers=manager_api["headers"],
        )
        assert res.status_code == 200
        data = res.json()
        # Should NOT contain unit2 collaborators
        for collab in data["collaborators"]:
            assert collab["unit_id"] != collab_in_unit2["unit_id"]

    async def test_admin_list_all_units(
        self, client: AsyncClient, admin_api, collab_in_unit1, collab_in_unit2,
    ):
        """Admin sees collaborators from all units."""
        res = await client.get(COLLABORATORS_URL, headers=admin_api["headers"])
        assert res.status_code == 200
        data = res.json()
        assert data["total_count"] >= 2

    async def test_manager_claims_list_forced_unit(
        self, client: AsyncClient, manager_api,
    ):
        """Manager GET /claims -> only own unit (empty is OK for test)."""
        res = await client.get(CLAIMS_URL, headers=manager_api["headers"])
        assert res.status_code == 200


# =============================================================================
# TestOfficerCollaboratorList
# =============================================================================


@pytest.mark.asyncio
class TestOfficerCollaboratorList:
    """Officer list: forced managed_by_officer_id=self, hard-block inactive."""

    async def test_officer_list_default_excludes_inactive(
        self, client: AsyncClient, officer_api, seed_collab_deps,
    ):
        """Officer list without status param never returns inactive CTVs."""
        # Create an inactive CTV managed by officer
        async with AsyncSessionLocal() as session:
            async with session.begin():
                collab = models.Collaborator(
                    code="CTV-2026-0500",
                    full_name="Inactive CTV",
                    phone="0811000500",
                    status="inactive",
                    unit_id=seed_collab_deps["unit_id"],
                    managed_by_officer_id=officer_api["id"],
                )
                session.add(collab)

        res = await client.get(COLLABORATORS_URL, headers=officer_api["headers"])
        assert res.status_code == 200
        data = res.json()
        statuses = [c["status"] for c in data["collaborators"]]
        assert "inactive" not in statuses

    async def test_officer_list_sees_pending(
        self, client: AsyncClient, officer_api, seed_collab_deps,
    ):
        """Officer can see pending CTV they proposed."""
        async with AsyncSessionLocal() as session:
            async with session.begin():
                collab = models.Collaborator(
                    code="CTV-2026-0600",
                    full_name="Pending CTV",
                    phone="0811000600",
                    status="pending",
                    unit_id=seed_collab_deps["unit_id"],
                    managed_by_officer_id=officer_api["id"],
                )
                session.add(collab)

        res = await client.get(COLLABORATORS_URL, headers=officer_api["headers"])
        assert res.status_code == 200
        data = res.json()
        names = [c["full_name"] for c in data["collaborators"]]
        assert "Pending CTV" in names

    async def test_officer_list_status_inactive_empty(
        self, client: AsyncClient, officer_api, seed_collab_deps,
    ):
        """Officer querying status=inactive -> empty list."""
        # Create an inactive CTV managed by officer
        async with AsyncSessionLocal() as session:
            async with session.begin():
                collab = models.Collaborator(
                    code="CTV-2026-0700",
                    full_name="Inactive CTV 2",
                    phone="0811000700",
                    status="inactive",
                    unit_id=seed_collab_deps["unit_id"],
                    managed_by_officer_id=officer_api["id"],
                )
                session.add(collab)

        res = await client.get(
            f"{COLLABORATORS_URL}?status=inactive",
            headers=officer_api["headers"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["total_count"] == 0
        assert data["collaborators"] == []

    async def test_officer_list_forced_managed_by(
        self, client: AsyncClient, officer_api, collab_in_unit1,
    ):
        """Officer passes managed_by_officer_id=other -> overridden to self."""
        # collab_in_unit1 has no managed_by_officer_id -> officer should NOT see it
        res = await client.get(
            f"{COLLABORATORS_URL}?managed_by_officer_id=99999",
            headers=officer_api["headers"],
        )
        assert res.status_code == 200
        data = res.json()
        ids = [c["id"] for c in data["collaborators"]]
        assert collab_in_unit1["id"] not in ids


# =============================================================================
# TestOfficerCollaboratorCreate
# =============================================================================


@pytest.mark.asyncio
class TestOfficerCollaboratorCreate:
    """Officer POST /api/collaborators: auto-fill unit_id + managed_by_officer_id, always pending."""

    async def test_officer_create_collaborator_pending(
        self, client: AsyncClient, officer_api,
    ):
        """Officer creates CTV -> status=pending, unit/officer auto-filled."""
        res = await client.post(
            COLLABORATORS_URL,
            json={
                "full_name": "Officer Proposed CTV",
                "phone": "0811009999",
            },
            headers=officer_api["headers"],
        )
        assert res.status_code == 201
        data = res.json()
        assert data["status"] == "pending"
        assert data["managed_by_officer_id"] == officer_api["id"]
        assert data["unit_id"] is not None  # auto-filled from officer's unit

    async def test_officer_create_unit_id_overridden(
        self, client: AsyncClient, officer_api,
    ):
        """Officer passes unit_id -> backend overrides to officer's own unit."""
        res = await client.post(
            COLLABORATORS_URL,
            json={
                "full_name": "Override Unit CTV",
                "phone": "0811009998",
                "unit_id": 99999,  # should be overridden
            },
            headers=officer_api["headers"],
        )
        assert res.status_code == 201
        data = res.json()
        # unit_id should be officer's unit, not 99999
        assert data["unit_id"] != 99999


# =============================================================================
# TestCTVSelfService
# =============================================================================


@pytest.mark.asyncio
class TestCTVSelfService:
    """CTV self-service endpoint tests."""

    async def test_ctv_profile_returns_own(self, client: AsyncClient, ctv_api):
        """GET /api/ctv/profile returns own data."""
        res = await client.get(f"{CTV_URL}/profile", headers=ctv_api["headers"])
        assert res.status_code == 200
        data = res.json()
        assert data["id"] == ctv_api["collaborator_id"]

    async def test_ctv_leads_returns_only_referred(self, client: AsyncClient, ctv_api, seed_collab_deps):
        """GET /api/ctv/leads returns only leads referred by this CTV."""
        # Create a lead referred by this CTV
        async with AsyncSessionLocal() as session:
            async with session.begin():
                lead = models.Lead(
                    full_name="CTV Referred",
                    phone="0899000001",
                    source="referral",
                    status="new",
                    unit_id=seed_collab_deps["unit_id"],
                    referrer_id=ctv_api["collaborator_id"],
                    created_via="claim",
                )
                session.add(lead)

        res = await client.get(f"{CTV_URL}/leads", headers=ctv_api["headers"])
        assert res.status_code == 200
        data = res.json()
        assert data["total_count"] >= 1
        assert all("phone_masked" in l for l in data["leads"])

    async def test_ctv_leads_phone_masked(self, client: AsyncClient, ctv_api, seed_collab_deps):
        """Response phone is masked."""
        async with AsyncSessionLocal() as session:
            async with session.begin():
                lead = models.Lead(
                    full_name="Masked Phone",
                    phone="0912345678",
                    source="referral",
                    status="new",
                    unit_id=seed_collab_deps["unit_id"],
                    referrer_id=ctv_api["collaborator_id"],
                )
                session.add(lead)

        res = await client.get(f"{CTV_URL}/leads", headers=ctv_api["headers"])
        assert res.status_code == 200
        leads = res.json()["leads"]
        # Find the lead with masked phone
        masked = [l for l in leads if "0912" in l.get("phone_masked", "")]
        if masked:
            assert "***" in masked[0]["phone_masked"]

    async def test_ctv_claims_returns_only_own(self, client: AsyncClient, ctv_api):
        """GET /api/ctv/claims returns only own claims."""
        res = await client.get(f"{CTV_URL}/claims", headers=ctv_api["headers"])
        assert res.status_code == 200

    async def test_ctv_stats_returns_own(self, client: AsyncClient, ctv_api):
        """GET /api/ctv/stats returns stats."""
        res = await client.get(f"{CTV_URL}/stats", headers=ctv_api["headers"])
        assert res.status_code == 200
        data = res.json()
        assert "total_leads" in data
        assert "pending_claims" in data

    async def test_ctv_submit_lead(self, client: AsyncClient, ctv_api):
        """POST /api/ctv/leads/submit -> 201, creates lead + claim."""
        payload = {
            "lead_data": {
                "full_name": "API Submitted Lead",
                "phone": "0899000099",
            }
        }
        res = await client.post(
            f"{CTV_URL}/leads/submit", json=payload, headers=ctv_api["headers"],
        )
        assert res.status_code == 201
        data = res.json()
        assert data["collaborator_id"] == ctv_api["collaborator_id"]
        assert data["status"] == "pending"

    async def test_ctv_check_phone(self, client: AsyncClient, ctv_api):
        """GET /api/ctv/leads/check-phone -> PhoneCheckResponse."""
        res = await client.get(
            f"{CTV_URL}/leads/check-phone?phone=0899999999",
            headers=ctv_api["headers"],
        )
        assert res.status_code == 200
        data = res.json()
        assert "available" in data


# =============================================================================
# TestCTVAccessDenied
# =============================================================================


@pytest.mark.asyncio
class TestCTVAccessDenied:
    """CTV cannot access admin endpoints."""

    async def test_ctv_cannot_list_collaborators(self, client: AsyncClient, ctv_api):
        """GET /api/collaborators -> 403."""
        res = await client.get(COLLABORATORS_URL, headers=ctv_api["headers"])
        assert res.status_code == 403

    async def test_ctv_cannot_create_collaborator(self, client: AsyncClient, ctv_api, seed_collab_deps):
        """POST /api/collaborators -> 403."""
        payload = {
            "full_name": "Attempt CTV",
            "phone": "0899888777",
            "unit_id": seed_collab_deps["unit_id"],
        }
        res = await client.post(
            COLLABORATORS_URL, json=payload, headers=ctv_api["headers"],
        )
        assert res.status_code == 403

    async def test_ctv_cannot_review_claim(self, client: AsyncClient, ctv_api):
        """POST /api/collaborators/claims/{id}/review -> 403 or 404 (IDOR blocks before Casbin)."""
        res = await client.post(
            f"{CLAIMS_URL}/99999/review",
            json={"status": "approved"},
            headers=ctv_api["headers"],
        )
        # CTV role is blocked by either Casbin (403) or IDOR dep (404)
        assert res.status_code in (403, 404)


# =============================================================================
# TestNonCTVAccessDenied
# =============================================================================


@pytest.mark.asyncio
class TestNonCTVAccessDenied:
    """Non-CTV users cannot access CTV self-service endpoints."""

    async def test_admin_cannot_access_ctv_profile(self, client: AsyncClient, admin_api):
        """Admin -> GET /api/ctv/profile -> 403."""
        res = await client.get(f"{CTV_URL}/profile", headers=admin_api["headers"])
        assert res.status_code == 403

    async def test_officer_cannot_access_ctv_leads(self, client: AsyncClient, officer_api):
        """Officer -> GET /api/ctv/leads -> 403."""
        res = await client.get(f"{CTV_URL}/leads", headers=officer_api["headers"])
        assert res.status_code == 403


# =============================================================================
# TestRequestValidation
# =============================================================================


@pytest.mark.asyncio
class TestRequestValidation:
    """Schema validation at HTTP level."""

    async def test_create_missing_required_fields(self, client: AsyncClient, admin_api):
        """POST body missing full_name -> 422."""
        res = await client.post(
            COLLABORATORS_URL,
            json={"phone": "0899111222"},  # Missing full_name and unit_id
            headers=admin_api["headers"],
        )
        assert res.status_code == 422

    async def test_create_invalid_email(self, client: AsyncClient, admin_api, seed_collab_deps):
        """email = 'not-an-email' -> 422."""
        res = await client.post(
            COLLABORATORS_URL,
            json={"full_name": "Bad Email", "phone": "0899111333", "email": "not-an-email", "unit_id": seed_collab_deps["unit_id"]},
            headers=admin_api["headers"],
        )
        assert res.status_code == 422

    async def test_submit_lead_empty_phone(self, client: AsyncClient, ctv_api):
        """lead_data.phone = '' -> 422."""
        res = await client.post(
            f"{CTV_URL}/leads/submit",
            json={"lead_data": {"full_name": "Empty Phone", "phone": ""}},
            headers=ctv_api["headers"],
        )
        assert res.status_code == 422

    async def test_review_reject_missing_reason(self, client: AsyncClient, admin_api, ctv_api, seed_collab_deps):
        """Reject without rejection_reason — check if service/schema allows it."""
        # First create a claim
        submit_res = await client.post(
            f"{CTV_URL}/leads/submit",
            json={"lead_data": {"full_name": "Review Test", "phone": "0899222333"}},
            headers=ctv_api["headers"],
        )
        assert submit_res.status_code == 201
        claim_id = submit_res.json()["id"]

        # Try to reject without reason (schema allows None for rejection_reason)
        res = await client.post(
            f"{CLAIMS_URL}/{claim_id}/review",
            json={"status": "rejected"},
            headers=admin_api["headers"],
        )
        # Schema allows None for rejection_reason, so this should succeed
        assert res.status_code == 200


# =============================================================================
# TestClaimReviewIDOR
# =============================================================================


@pytest.mark.asyncio
class TestClaimReviewIDOR:
    """IDOR protection for claim review."""

    async def test_admin_review_claim(self, client: AsyncClient, admin_api, ctv_api):
        """Admin can review any claim."""
        # Submit a claim
        res = await client.post(
            f"{CTV_URL}/leads/submit",
            json={"lead_data": {"full_name": "Admin Review", "phone": "0899333001"}},
            headers=ctv_api["headers"],
        )
        assert res.status_code == 201
        claim_id = res.json()["id"]

        # Admin approves
        review_res = await client.post(
            f"{CLAIMS_URL}/{claim_id}/review",
            json={"status": "approved"},
            headers=admin_api["headers"],
        )
        assert review_res.status_code == 200

    async def test_manager_review_own_unit_claim(
        self, client: AsyncClient, manager_api, ctv_api,
    ):
        """Manager can review claim in own unit."""
        res = await client.post(
            f"{CTV_URL}/leads/submit",
            json={"lead_data": {"full_name": "Mgr Review", "phone": "0899333002"}},
            headers=ctv_api["headers"],
        )
        assert res.status_code == 201
        claim_id = res.json()["id"]

        review_res = await client.post(
            f"{CLAIMS_URL}/{claim_id}/review",
            json={"status": "approved"},
            headers=manager_api["headers"],
        )
        assert review_res.status_code == 200


# ═══════════════════════ R25 (owner 27-11, anh em T8) — duyệt CTV tự tạo tài khoản: email trùng KHÔNG phân biệt hoa thường ═══════════════════════
@pytest.mark.asyncio
async def test_r25_duyet_ctv_email_trung_tai_khoan_khac_hoa_thuong_bi_409_khong_tao_tai_khoan(
    client: AsyncClient, admin_api, seed_collab_deps
):
    """CTV tự đăng ký (chưa có tài khoản) mang email của một tài khoản CÓ SẴN, chỉ khác hoa thường ⇒ duyệt bị 409
    ``DUPLICATE_RESOURCE`` + câu 3.2; CTV vẫn ``pending``, không gắn tài khoản, không có tài khoản mang SĐT của CTV.
    Trước: không kiểm ⇒ tạo tài khoản thứ hai cùng một hộp thư."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0925",
                full_name="R25 CTV Trung Email",
                phone="0811000925",
                email=admin_api["email"].upper(),
                status="pending",
                unit_id=seed_collab_deps["unit_id"],
            )
            session.add(collab)
            await session.flush()
            collab_id = collab.id

    res = await client.post(f"{COLLABORATORS_URL}/{collab_id}/approve", headers=admin_api["headers"])
    assert res.status_code == 409, res.text
    assert res.json()["detail"] == "Email này đã được dùng cho một tài khoản khác."
    assert res.json()["error_code"] == "DUPLICATE_RESOURCE"

    from sqlalchemy import select

    async with AsyncSessionLocal() as session:
        c = await session.get(models.Collaborator, collab_id)
        assert (c.status, c.user_id) == ("pending", None)
        assert (await session.execute(select(models.User.id).where(models.User.username == "0811000925"))).first() is None



# ═══════════════════════ R39 (owner 28-11, Codex Y1) — duyệt CTV: đường đua lọt cổng kiểm trùng ⇒ 409, không 500 ═══════════════════════
@pytest.mark.asyncio
async def test_r39_duyet_ctv_duong_dua_email_thi_409_khong_500(client: AsyncClient, admin_api, seed_collab_deps):
    """CTV chờ duyệt mang ``frank.r39@…``; trong lúc duyệt, một phiên khác (không qua khoá tư vấn — như script / SQL tay) đang ghi
    tài khoản ``Frank.R39@…``, CHƯA commit. Cổng kiểm trùng đọc "chưa ai dùng", câu tạo tài khoản CHỜ chỉ mục (hỏi
    ``pg_blocking_pids`` từ phiên khác); phiên kia commit ⇒ chỉ mục ``uq_user_email_ascii_fold`` từ chối ⇒ 409 ``DUPLICATE_RESOURCE``
    + câu 3.2 (thiếu phần đổi lỗi: 500). CTV vẫn ``pending``, không gắn tài khoản."""
    import asyncio

    from sqlalchemy import select, text

    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0939",
                full_name="R39 CTV Duong Dua",
                phone="0811000939",
                email="frank.r39@example.com",
                status="pending",
                unit_id=seed_collab_deps["unit_id"],
            )
            session.add(collab)
            await session.flush()
            collab_id = collab.id

    a = AsyncSessionLocal()
    viec = None
    try:
        pa = (await a.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        a.add(models.User(username="r39_ctv_nguoi_kia", email="Frank.R39@example.com", password_hash="x", role="user"))
        await a.flush()
        viec = asyncio.ensure_future(client.post(f"{COLLABORATORS_URL}/{collab_id}/approve", headers=admin_api["headers"]))
        bi_chan = False
        for _ in range(300):
            await asyncio.sleep(0.05)
            if viec.done():
                break
            async with AsyncSessionLocal() as s:
                n = (
                    await s.execute(
                        text("SELECT count(*) FROM pg_stat_activity WHERE pid <> :p AND :p = ANY(pg_blocking_pids(pid))"),
                        {"p": pa},
                    )
                ).scalar_one()
            if n:
                bi_chan = True
                break
        assert bi_chan, "lần duyệt KHÔNG chờ ở câu tạo tài khoản (bị chặn sớm hoặc không chạm chỉ mục)"
        await a.commit()
    except BaseException:
        await a.rollback()
        if viec is not None:
            viec.cancel()
        raise
    finally:
        await a.close()
    res = await asyncio.wait_for(viec, 20)
    assert res.status_code == 409, res.text
    assert (res.json()["detail"], res.json()["error_code"]) == (
        "Email này đã được dùng cho một tài khoản khác.",
        "DUPLICATE_RESOURCE",
    )
    async with AsyncSessionLocal() as session:
        c = await session.get(models.Collaborator, collab_id)
        assert (c.status, c.user_id) == ("pending", None)
        assert (await session.execute(select(models.User.id).where(models.User.username == "0811000939"))).first() is None



# ═══════════════════════ R46 (owner 28-11) — duyệt CTV: đường đua trùng TÊN ĐĂNG NHẬP (= SĐT) ⇒ 409, không 500 ═══════════════════════
@pytest.mark.asyncio
async def test_r46_duyet_ctv_duong_dua_ten_dang_nhap_thi_409_khong_500(client: AsyncClient, admin_api, seed_collab_deps):
    """CTV chờ duyệt mang SĐT ``0811000946`` (sẽ là tên đăng nhập); trong lúc duyệt, một phiên khác (không qua khoá tư vấn — như script /
    SQL tay) đang ghi tài khoản CÓ ``username = 0811000946`` (email khác), CHƯA commit. Cổng kiểm trùng đọc "chưa ai dùng", câu tạo
    tài khoản CHỜ chỉ mục (hỏi ``pg_blocking_pids`` từ phiên khác); phiên kia commit ⇒ chỉ mục ``ix_user_username`` từ chối ⇒ 409
    ``DUPLICATE_RESOURCE`` + CÙNG câu cổng kiểm trùng (``Số điện thoại … đã được sử dụng làm tên đăng nhập …``) — thiếu phần đổi lỗi: 500.
    CTV vẫn ``pending``, không gắn tài khoản; chỉ còn tài khoản của phiên kia."""
    import asyncio

    from sqlalchemy import select, text

    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab = models.Collaborator(
                code="CTV-2026-0946",
                full_name="R46 CTV Duong Dua Ten",
                phone="0811000946",
                email="r46.ctv@example.com",
                status="pending",
                unit_id=seed_collab_deps["unit_id"],
            )
            session.add(collab)
            await session.flush()
            collab_id = collab.id

    a = AsyncSessionLocal()
    viec = None
    try:
        pa = (await a.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        a.add(models.User(username="0811000946", email="r46.nguoi.kia@example.com", password_hash="x", role="user"))
        await a.flush()
        viec = asyncio.ensure_future(client.post(f"{COLLABORATORS_URL}/{collab_id}/approve", headers=admin_api["headers"]))
        bi_chan = False
        for _ in range(300):
            await asyncio.sleep(0.05)
            if viec.done():
                break
            async with AsyncSessionLocal() as s:
                n = (
                    await s.execute(
                        text("SELECT count(*) FROM pg_stat_activity WHERE pid <> :p AND :p = ANY(pg_blocking_pids(pid))"),
                        {"p": pa},
                    )
                ).scalar_one()
            if n:
                bi_chan = True
                break
        assert bi_chan, "lần duyệt KHÔNG chờ ở câu tạo tài khoản (bị chặn sớm hoặc không chạm chỉ mục)"
        await a.commit()
    except BaseException:
        await a.rollback()
        if viec is not None:
            viec.cancel()
        raise
    finally:
        await a.close()
    res = await asyncio.wait_for(viec, 20)
    assert res.status_code == 409, res.text
    assert (res.json()["detail"], res.json()["error_code"]) == (
        "Số điện thoại 0811000946 đã được sử dụng làm tên đăng nhập của tài khoản khác",
        "DUPLICATE_RESOURCE",
    )
    async with AsyncSessionLocal() as session:
        c = await session.get(models.Collaborator, collab_id)
        assert (c.status, c.user_id) == ("pending", None)
        assert (
            await session.execute(select(models.User.email).where(models.User.username == "0811000946"))
        ).scalars().all() == ["r46.nguoi.kia@example.com"]


# =============================================================================
# H1 (gói "Cán bộ và CTV", 10-12-2026) — BÁO NGƯỜI DUYỆT KHI CÓ CTV CHỜ DUYỆT (``ctv_proposed``), REQUEST THẬT
# =============================================================================
#
# Owner 10-12: chỉ trong phần mềm; chỉ đề xuất MỚI; hai nguồn = Cán bộ đề xuất + tự đăng ký công khai; Quản lý / Quản trị tạo
# thì KHÔNG báo. Người nhận = người duyệt được CTV (chủ sở hữu ``collaborator_service.collaborator_approver_ids``). Gửi SAU
# COMMIT bằng ``safe_dispatch`` (S4 bản 3): tin hỏng không làm hỏng việc tạo, mất tin có log ERROR không PII.
# Dữ liệu GIẢ: SĐT ``081100900x``, email ``@example.com`` (``EmailStr`` từ chối tên miền dành riêng ``.invalid``).

H1_TIEU_DE = "Có đề xuất CTV mới chờ duyệt"
H1_NHAN_TU_DANG_KY = "Tự đăng ký trên trang công khai"
REGISTER_URL = "/api/ctv-register"


async def _h1_dong_bo_luat() -> None:
    """Dựng luật từ catalog (test không chạy sync khi khởi động) — phiên riêng."""
    from app.scripts.sync_notification_rules import sync_notification_rules

    async with AsyncSessionLocal() as s:
        await sync_notification_rules(s)
        await s.commit()


async def _h1_tin() -> list:
    """Mọi hàng hộp thư ``ctv_proposed`` (tiêu đề chỉ sự kiện này dùng), đọc ở phiên riêng."""
    from sqlalchemy import select

    async with AsyncSessionLocal() as s:
        return list((await s.execute(
            select(models.Notification).where(models.Notification.title == H1_TIEU_DE).order_by(models.Notification.user_id)
        )).scalars().all())


async def _h1_ctv_theo_sdt(phone: str):
    from sqlalchemy import select

    async with AsyncSessionLocal() as s:
        return (await s.execute(select(models.Collaborator).where(models.Collaborator.phone == phone))).scalar_one_or_none()


@pytest_asyncio.fixture
async def h1_api(clear_redis_keys, client: AsyncClient, seed_collab_deps, monkeypatch):
    """Redis sạch TRƯỚC lifespan (khai trước ``client``) + luật đã dựng + ``sio.emit`` thay bằng bộ GHI (sự kiện, phòng, dữ
    liệu). Khai fixture này ĐẦU TIÊN trong chữ ký ca."""
    import app.socket_manager as sm

    await _h1_dong_bo_luat()
    phat: list = []

    async def _ghi(su_kien, data=None, *args, **kwargs):
        phat.append((su_kien, kwargs.get("room"), data))

    monkeypatch.setattr(sm.sio, "emit", _ghi)
    return {"phat": phat, "unit_id": seed_collab_deps["unit_id"]}


async def _h1_can_bo_de_xuat(client: AsyncClient, officer_api, full_name: str, phone: str):
    return await client.post(
        COLLABORATORS_URL, json={"full_name": full_name, "phone": phone}, headers=officer_api["headers"],
    )


@pytest.mark.asyncio
class TestH1BaoNguoiDuyetCTV:

    async def test_can_bo_de_xuat_bao_dung_nguoi_duyet(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, second_unit_data,
    ):
        quan_ly_khac = await _create_user_with_role(
            {"username": "h1_mgr_khac", "email": "h1_mgr_khac@example.invalid", "password": "MgrP@ss123!",
             "role": "manager", "status": "active"},
            "role:manager", unit_id=second_unit_data["unit_id"],
        )
        res = await _h1_can_bo_de_xuat(client, officer_api, "Nguyễn Văn Đề Xuất", "0811009001")
        assert res.status_code == 201, res.text
        nguoi_nhan = [t.user_id for t in await _h1_tin()]
        assert sorted(nguoi_nhan) == sorted([admin_api["id"], manager_api["id"]]), (
            f"người nhận {nguoi_nhan} — mong đợi Quản trị + Quản lý cùng đơn vị (không Cán bộ đề xuất, không Quản lý "
            f"đơn vị khác #{quan_ly_khac['id']})"
        )

    async def test_can_bo_de_xuat_chu_tin(self, h1_api, client: AsyncClient, admin_api, officer_api):
        res = await _h1_can_bo_de_xuat(client, officer_api, "Nguyễn Văn Đề Xuất", "0811009001")
        assert res.status_code == 201, res.text
        ctv = await _h1_ctv_theo_sdt("0811009001")
        assert [(t.title, t.message, t.link) for t in await _h1_tin()] == [(
            H1_TIEU_DE, f"api_officer — CTV Nguyễn Văn Đề Xuất (mã {ctv.code}) đang chờ duyệt.", "/admin/collaborators",
        )]

    async def test_can_bo_de_xuat_du_lieu_tin_khong_mang_lien_lac(self, h1_api, client: AsyncClient, admin_api, officer_api):
        from app.services.notification_payloads import CTV_PROPOSED_PAYLOAD_KEYS

        res = await client.post(
            COLLABORATORS_URL,
            json={"full_name": "Nguyễn Văn Đề Xuất", "phone": "0811009001", "email": "de.xuat.h1@example.com",
                  "id_card_number": "000000009001"},
            headers=officer_api["headers"],
        )
        assert res.status_code == 201, res.text
        tin = await _h1_tin()
        assert len(tin) == 1, "tiền đề: có đúng một tin (Quản trị)"
        assert set(tin[0].data) - {"event", "group", "dedupe_key"} == CTV_PROPOSED_PAYLOAD_KEYS, sorted(tin[0].data)
        lo = [v for v in ("0811009001", "de.xuat.h1@example.com", "000000009001")
              if v in repr(tin[0].data) or v in tin[0].message]
        assert lo == [], f"tin ctv_proposed mang liên lạc / giấy tờ của CTV: {lo}"

    async def test_tu_dang_ky_cong_khai_bao_nguoi_duyet_khong_system(
        self, h1_api, client: AsyncClient, admin_api, manager_api,
    ):
        res = await client.post(
            REGISTER_URL,
            json={"full_name": "Lê Thị Tự Đăng Ký", "phone": "0811009002", "unit_id": h1_api["unit_id"]},
            headers={"X-Real-IP": "198.51.100.91"},  # thùng giới hạn 5/giờ RIÊNG của ca này
        )
        assert res.status_code == 201, res.text
        tin = await _h1_tin()
        assert sorted(t.user_id for t in tin) == sorted([admin_api["id"], manager_api["id"]]), [t.user_id for t in tin]
        assert {t.message for t in tin} == {
            f"{H1_NHAN_TU_DANG_KY} — CTV Lê Thị Tự Đăng Ký (mã {res.json()['code']}) đang chờ duyệt."
        }

    async def test_quan_ly_tao_khong_bao(self, h1_api, client: AsyncClient, admin_api, manager_api):
        res = await client.post(
            COLLABORATORS_URL,
            json={"full_name": "Quản Lý Tạo", "phone": "0811009003", "unit_id": h1_api["unit_id"]},
            headers=manager_api["headers"],
        )
        assert res.status_code == 201, res.text
        assert res.json()["status"] == "pending", "tiền đề: CTV do Quản lý tạo vẫn chờ duyệt"
        assert await _h1_tin() == [], "Quản lý tạo CTV mà vẫn báo người duyệt (owner câu 3 = B)"

    async def test_quan_tri_tao_khong_bao(self, h1_api, client: AsyncClient, admin_api, manager_api):
        res = await client.post(
            COLLABORATORS_URL,
            json={"full_name": "Quản Trị Tạo", "phone": "0811009004", "unit_id": h1_api["unit_id"]},
            headers=admin_api["headers"],
        )
        assert res.status_code == 201, res.text
        assert await _h1_tin() == []

    async def test_trung_sdt_409_khong_bao(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, collab_in_unit1,
    ):
        res = await _h1_can_bo_de_xuat(client, officer_api, "Trùng Số", "0811000200")
        assert res.status_code == 409, res.text
        assert await _h1_tin() == []

    async def test_loi_csdl_pha_doc_van_201_ctv_con_khong_tin_co_log_error(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch,
    ):
        # S4 bản 3: lỗi CSDL THẬT (câu SQL sai — cột không tồn tại) ở pha ĐỌC của dispatch, trong chính phiên dispatch.
        import structlog
        from sqlalchemy import text

        from app.services import collaborator_service

        monkeypatch.setattr(
            collaborator_service, "collaborator_approver_sql_condition",
            lambda user, unit_id: text("h1_cot_khong_ton_tai = 1"),
        )
        with structlog.testing.capture_logs() as dong:
            res = await _h1_can_bo_de_xuat(client, officer_api, "Nguyễn Văn Lỗi Đọc", "0811009005")
        assert res.status_code == 201, res.text
        assert await _h1_ctv_theo_sdt("0811009005") is not None, "CTV đã commit phải còn"
        assert await _h1_tin() == []
        loi = [d for d in dong if d.get("log_level") == "error" and d.get("event") == "Collaborator approver lookup failed (fail-closed)"]
        assert loi, f"mất tin mà không có dòng ERROR: {[(d.get('log_level'), d.get('event')) for d in dong][-15:]}"
        lo = [v for v in ("Nguyễn Văn Lỗi Đọc", "0811009005") if v in repr(dong)]
        assert lo == [], f"log mang PII: {lo}"

    @pytest.mark.parametrize("nguon", ["can_bo", "tu_dang_ky"])
    async def test_dispatch_no_sau_commit_van_201_ctv_con_log_error(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch, nguon,
    ):
        # S4 bản 3, nhánh NGOẠI LỆ của ``safe_dispatch``: mất tin = đúng một dòng ERROR, không PII, việc tạo vẫn 201.
        # Lượt 2 (sửa chú thích cũ): ca này thay CẢ ``dispatch`` nên sau commit chưa câu SQL nào chạy ⇒ ``rollback`` của
        # ``safe_dispatch`` không có giao dịch để cuộn ⇒ KHÔNG đối tượng nào hết hạn. Đường "rollback làm ``collab`` hết hạn"
        # do ca ``test_loi_csdl_that_trong_dispatch_rollback_phien_van_201`` canh (lỗi CSDL thật, giao dịch đang mở).
        import structlog

        import app.services.notification_dispatcher as nd

        async def _no(*args, **kwargs):
            raise RuntimeError("h1 dispatch nổ")

        monkeypatch.setattr(nd, "dispatch", _no)
        ten, sdt = "Nguyễn Văn Nổ Sau Commit", "0811009008"
        with structlog.testing.capture_logs() as dong:
            if nguon == "can_bo":
                res = await _h1_can_bo_de_xuat(client, officer_api, ten, sdt)
            else:
                res = await client.post(
                    REGISTER_URL, json={"full_name": ten, "phone": sdt, "unit_id": h1_api["unit_id"]},
                    headers={"X-Real-IP": "198.51.100.92"},
                )
        assert res.status_code == 201, res.text
        assert res.json()["status"] == "pending"
        assert await _h1_ctv_theo_sdt(sdt) is not None, "CTV đã commit phải còn"
        assert await _h1_tin() == []
        mat = [d.get("log_level") for d in dong if d.get("event") == "Notification dispatch failed (non-critical)"]
        assert mat == ["error"], f"mất tin phải có ĐÚNG một dòng ERROR: {mat}"
        lo = [v for v in (ten, sdt) if v in repr(dong)]
        assert lo == [], f"log mang PII: {lo}"

    @pytest.mark.parametrize("nguon", ["can_bo", "tu_dang_ky"])
    async def test_loi_csdl_that_trong_dispatch_rollback_phien_van_201(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch, nguon,
    ):
        # Lượt 2 (việc 3) — S4 bản 3 đòi lỗi CSDL THẬT. Lỗi do PostgreSQL báo, trên CHÍNH phiên của request, nổ RA KHỎI
        # ``dispatch`` khi phiên ĐANG có giao dịch ⇒ nhánh ngoại lệ của ``safe_dispatch`` ``rollback`` một giao dịch thật ⇒
        # SQLAlchemy cho MỌI đối tượng của phiên hết hạn (bất kể ``expire_on_commit=False``). Router đọc id / trường phản hồi
        # SAU callback thì phải nạp lười trên phiên async ⇒ 500 cho một CTV đã commit. Ở production đường này mở khi bước
        # nạp luật gặp lỗi CSDL (hết ``statement_timeout``, mất kết nối…): ``dispatch`` chỉ bắt ``NotificationConfigError``.
        import structlog
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError

        import app.services.notification_dispatcher as nd

        bat: dict = {}

        async def _nap_luat_loi_csdl(db, event):
            try:
                await db.execute(text("SELECT h1_cot_khong_ton_tai"))
            except Exception as e:
                bat["loi"] = e
                bat["co_giao_dich"] = db.in_transaction()
                raise
            raise AssertionError("câu SQL sai mà CSDL không báo lỗi")

        monkeypatch.setattr(nd, "get_rule_for_event", _nap_luat_loi_csdl)
        ten, sdt = "Nguyễn Văn Lỗi Trong Dispatch", "0811009009"
        with structlog.testing.capture_logs() as dong:
            if nguon == "can_bo":
                res = await _h1_can_bo_de_xuat(client, officer_api, ten, sdt)
            else:
                res = await client.post(
                    REGISTER_URL, json={"full_name": ten, "phone": sdt, "unit_id": h1_api["unit_id"]},
                    headers={"X-Real-IP": "198.51.100.93"},
                )
        assert isinstance(bat.get("loi"), DBAPIError) and bat.get("co_giao_dich") is True, (
            f"tiền đề: lỗi phải do CSDL báo, khi phiên request đang có giao dịch — {bat!r}"
        )
        assert res.status_code == 201, res.text
        assert res.json()["status"] == "pending"
        assert await _h1_ctv_theo_sdt(sdt) is not None, "CTV đã commit phải còn"
        assert await _h1_tin() == []
        mat = [(d.get("log_level"), d.get("error_type")) for d in dong
               if d.get("event") == "Notification dispatch failed (non-critical)"]
        assert mat == [("error", type(bat["loi"]).__name__)], f"mất tin phải có ĐÚNG một dòng ERROR mang loại lỗi CSDL: {mat}"
        lo = [v for v in (ten, sdt) if v in repr(dong)]
        assert lo == [], f"log mang PII: {lo}"

    @pytest.mark.parametrize("nguon", ["can_bo", "tu_dang_ky"])
    async def test_loi_ngoai_csdl_trong_dispatch_log_khong_mang_chu_loi(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch, nguon,
    ):
        # Lượt 3 (Codex H-3 / H-7), request THẬT: ngoại lệ NGOÀI CSDL ném trong ``dispatch`` (bước nạp luật) mang họ tên GIẢ
        # trong chữ của nó. Dòng mất tin giữ ``event_type`` + ``error_type`` nhưng KHÔNG mang chữ ngoại lệ. Lớp che log của
        # production không cứu được ca này: với ngoại lệ ngoài CSDL nó chỉ chạy regex, regex không nhận ra họ tên.
        import structlog

        import app.services.notification_dispatcher as nd

        chu_gia = "F3H1 Nguoi Gia 777001"
        da_nem: list = []

        async def _nap_luat_no(db, event):
            da_nem.append(getattr(event, "value", event))
            raise RuntimeError(f"không dựng được tin cho {chu_gia}")

        monkeypatch.setattr(nd, "get_rule_for_event", _nap_luat_no)
        ten, sdt = "Nguyễn Văn Ngoại Lệ Có Tên", "0811009010"
        with structlog.testing.capture_logs() as dong:
            if nguon == "can_bo":
                res = await _h1_can_bo_de_xuat(client, officer_api, ten, sdt)
            else:
                res = await client.post(
                    REGISTER_URL, json={"full_name": ten, "phone": sdt, "unit_id": h1_api["unit_id"]},
                    headers={"X-Real-IP": "198.51.100.94"},
                )
        assert res.status_code == 201, res.text
        assert da_nem == ["ctv_proposed"], f"tiền đề: ngoại lệ phải nổ trong dispatch của ctv_proposed — {da_nem}"
        mat = [(d.get("log_level"), d.get("event_type"), d.get("error_type")) for d in dong
               if d.get("event") == "Notification dispatch failed (non-critical)"]
        assert mat == [("error", "ctv_proposed", "RuntimeError")], (
            f"tiền đề: đúng một dòng ERROR mất tin mang event_type + error_type — {mat}"
        )
        lo = [d.get("event") for d in dong if any(v in repr(d) for v in (chu_gia, "Nguoi Gia", ten, sdt))]
        assert lo == [], f"chữ của ngoại lệ ngoài CSDL / PII lọt vào log ở các dòng: {lo}"

    async def test_phat_toan_cuc_tin_chi_vao_phong_rieng_nguoi_duyet(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch,
    ):
        from app.config import settings

        monkeypatch.setattr(settings, "SOCKET_SCOPED_EMIT", False)
        res = await _h1_can_bo_de_xuat(client, officer_api, "Nguyễn Văn Phòng Riêng", "0811009006")
        assert res.status_code == 201, res.text
        co_ten = {(su_kien, phong) for su_kien, phong, data in h1_api["phat"] if "Nguyễn Văn Phòng Riêng" in repr(data)}
        assert co_ten == {
            ("notification", f"user_room_{admin_api['id']}"), ("notification", f"user_room_{manager_api['id']}"),
        }, co_ten

    async def test_phat_toan_cuc_luat_tat_khong_phat_ctv_proposed(
        self, h1_api, client: AsyncClient, admin_api, manager_api, officer_api, monkeypatch,
    ):
        # Nhánh THOÁT SỚM (không luật bật) vẫn gọi ``_emit_domain_event`` — cờ catalog phải chặn trước nhánh legacy.
        from sqlalchemy import update

        from app.config import settings

        async with AsyncSessionLocal() as s:
            await s.execute(update(models.NotificationRule).where(models.NotificationRule.event == "ctv_proposed")
                            .values(enabled=False))
            await s.commit()
        monkeypatch.setattr(settings, "SOCKET_SCOPED_EMIT", False)
        res = await _h1_can_bo_de_xuat(client, officer_api, "Nguyễn Văn Luật Tắt", "0811009007")
        assert res.status_code == 201, res.text
        assert await _h1_tin() == [], "tiền đề: luật tắt ⇒ không có tin"
        assert [p for p in h1_api["phat"] if p[0] == "ctv_proposed"] == []
