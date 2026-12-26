# tests/unit/test_dashboard_correctness.py
"""
Correctness pass tests for officer dashboard.

Validates:
1. Leaderboard drill-down officer_id support
2. Workload status and rank contracts
3. Officer scope resolution (IDOR)

Chỉ tiêu và tiến độ năm kiểm ở ``tests/api/test_kpi_officer_pages.py``.
"""
import pytest
from datetime import datetime, timezone

from app.utils.exceptions import BusinessRuleViolation, PermissionDeniedError, ResourceNotFoundError


# =============================================================================
# Leaderboard Drill-Down Contract
# =============================================================================


class TestLeaderboardDrillDown:
    """Verify leaderboard contract supports officer_id for drill-down."""

    def test_leaderboard_schema_has_current_user_rank(self):
        from app.schemas.officer import WeeklyLeaderboard, LeaderboardEntry

        lb = WeeklyLeaderboard(
            week_start="2026-03-09",
            week_end="2026-03-12",
            total_officers=5,
            current_user_rank=3,
            leaderboard=[
                LeaderboardEntry(
                    rank=1,
                    user_id=10,
                    username="officer1",
                    full_name="Officer One",
                    consultations=50,
                ),
            ],
        )
        assert lb.current_user_rank == 3
        assert lb.total_officers == 5

    def test_leaderboard_entry_is_current_user_flag(self):
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=2,
            user_id=42,
            username="drilled_officer",
            full_name="Drilled Officer",
            consultations=30,
            is_current_user=True,
        )
        assert entry.is_current_user is True


# =============================================================================
# WorkloadCard Status Contract
# =============================================================================


class TestWorkloadStatusContract:
    """Verify backend schema supports all 3 availability states."""

    def test_availability_update_accepts_offline(self):
        from app.schemas.officer import AvailabilityUpdate

        update = AvailabilityUpdate(availability_status="offline")
        assert update.availability_status == "offline"

    def test_availability_update_accepts_busy(self):
        from app.schemas.officer import AvailabilityUpdate

        update = AvailabilityUpdate(availability_status="busy")
        assert update.availability_status == "busy"

    def test_availability_update_accepts_available(self):
        from app.schemas.officer import AvailabilityUpdate

        update = AvailabilityUpdate(availability_status="available")
        assert update.availability_status == "available"


# =============================================================================
# Leaderboard: Optional current_user_rank Contract
# =============================================================================


class TestLeaderboardRankContract:
    """Verify WeeklyLeaderboard.current_user_rank is Optional[int]."""

    def test_current_user_rank_can_be_none(self):
        """Manager/admin not in leaderboard population → rank is None."""
        from app.schemas.officer import WeeklyLeaderboard, LeaderboardEntry

        lb = WeeklyLeaderboard(
            week_start="2026-03-09",
            week_end="2026-03-12",
            total_officers=5,
            current_user_rank=None,
            leaderboard=[
                LeaderboardEntry(
                    rank=1,
                    user_id=10,
                    username="officer1",
                    full_name="Officer One",
                    consultations=50,
                ),
            ],
        )
        assert lb.current_user_rank is None
        assert lb.total_officers == 5

    def test_current_user_rank_defaults_to_none(self):
        """Omitting current_user_rank → defaults to None."""
        from app.schemas.officer import WeeklyLeaderboard

        lb = WeeklyLeaderboard(
            week_start="2026-03-09",
            total_officers=3,
            leaderboard=[],
        )
        assert lb.current_user_rank is None

    def test_current_user_rank_set_when_officer_in_population(self):
        """Officer present in population → rank is int."""
        from app.schemas.officer import WeeklyLeaderboard, LeaderboardEntry

        lb = WeeklyLeaderboard(
            week_start="2026-03-09",
            week_end="2026-03-12",
            total_officers=5,
            current_user_rank=3,
            leaderboard=[
                LeaderboardEntry(
                    rank=1,
                    user_id=10,
                    username="officer1",
                    full_name="Officer One",
                    consultations=50,
                ),
            ],
        )
        assert lb.current_user_rank == 3

    def test_serialization_preserves_null_rank(self):
        """model_dump keeps current_user_rank=None (not stripped by response_model)."""
        from app.schemas.officer import WeeklyLeaderboard

        lb = WeeklyLeaderboard(
            week_start="2026-03-09",
            total_officers=5,
            current_user_rank=None,
            leaderboard=[],
        )
        data = lb.model_dump()
        assert "current_user_rank" in data
        assert data["current_user_rank"] is None
        assert data["total_officers"] == 5


# =============================================================================
# resolve_drill_down_officer_id IDOR Contract
# =============================================================================


class _FakeUser:
    """Minimal User stub for deps testing."""
    def __init__(self, id, role, unit_id=None, full_name=None):
        self.id = id
        self.role = role
        self.unit_id = unit_id
        self.full_name = full_name or f"User {id}"


class _FakeResult:
    """Stub for SQLAlchemy result from execute()."""
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def scalars(self):
        return self

    def all(self):
        return [r[0] if isinstance(r, tuple) else r for r in self._rows]

    def scalar(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    """Minimal AsyncSession stub that returns preset users by ID."""
    def __init__(self, users: dict):
        self._users = users  # {id: _FakeUser}

    async def get(self, model_class, pk):
        return self._users.get(pk)

    async def execute(self, query):
        return _FakeResult([])


class _FakeOrgRepo:
    """Stub for OrganizationRepository.get_descendant_unit_ids."""
    def __init__(self, descendants: list):
        self._descendants = descendants

    async def get_descendant_unit_ids(self, unit_id):
        return self._descendants


class TestResolveDrillDownOfficerId:
    """
    Behavioral tests for resolve_drill_down_officer_id.
    Calls the actual async function with mock db/user objects.
    """

    async def test_officer_self_ok(self):
        from app.core.deps import resolve_drill_down_officer_id
        user = _FakeUser(id=1, role="officer", unit_id=10)
        result = await resolve_drill_down_officer_id(officer_id=None, db=None, current_user=user)
        assert result == 1

    async def test_officer_explicit_self_ok(self):
        from app.core.deps import resolve_drill_down_officer_id
        user = _FakeUser(id=1, role="officer", unit_id=10)
        result = await resolve_drill_down_officer_id(officer_id=1, db=None, current_user=user)
        assert result == 1

    async def test_officer_other_404(self):
        from app.core.deps import resolve_drill_down_officer_id
        user = _FakeUser(id=1, role="officer", unit_id=10)
        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=2, db=_FakeDB({}), current_user=user)

    async def test_manager_descendant_officer_ok(self):
        """Manager can drill into officer in descendant unit."""
        from app.core.deps import resolve_drill_down_officer_id
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=11)  # child unit
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11, 12]),
        ):
            result = await resolve_drill_down_officer_id(officer_id=42, db=db, current_user=manager)
        assert result == 42

    async def test_manager_out_of_scope_officer_404(self):
        """Manager cannot drill into officer outside their unit hierarchy."""
        from app.core.deps import resolve_drill_down_officer_id
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=99)  # different tree
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11]),
        ):
            with pytest.raises(ResourceNotFoundError):
                await resolve_drill_down_officer_id(officer_id=42, db=db, current_user=manager)

    async def test_manager_target_non_officer_404(self):
        """Manager cannot drill into a user who is not an officer."""
        from app.core.deps import resolve_drill_down_officer_id

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="user", unit_id=10)  # not an officer
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=42, db=db, current_user=manager)

    async def test_manager_self_id_non_officer_404(self):
        """Manager passing own ID → 404 because manager is not an officer."""
        from app.core.deps import resolve_drill_down_officer_id

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        db = _FakeDB({100: manager})

        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=100, db=db, current_user=manager)

    async def test_admin_target_officer_ok(self):
        from app.core.deps import resolve_drill_down_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="officer", unit_id=10)
        db = _FakeDB({42: target})

        result = await resolve_drill_down_officer_id(officer_id=42, db=db, current_user=admin)
        assert result == 42

    async def test_admin_target_non_officer_404(self):
        from app.core.deps import resolve_drill_down_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="manager", unit_id=10)
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=42, db=db, current_user=admin)

    async def test_admin_self_id_non_officer_404(self):
        """Admin passing own ID → 404 because admin is not an officer."""
        from app.core.deps import resolve_drill_down_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        db = _FakeDB({1: admin})

        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=1, db=db, current_user=admin)

    async def test_admin_nonexistent_officer_404(self):
        from app.core.deps import resolve_drill_down_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        db = _FakeDB({})  # empty

        with pytest.raises(ResourceNotFoundError):
            await resolve_drill_down_officer_id(officer_id=999, db=db, current_user=admin)

    async def test_no_officer_id_returns_self_for_any_role(self):
        """officer_id=None always returns current_user.id (no validation)."""
        from app.core.deps import resolve_drill_down_officer_id

        for role in ("officer", "manager", "admin"):
            user = _FakeUser(id=50, role=role, unit_id=10)
            result = await resolve_drill_down_officer_id(officer_id=None, db=None, current_user=user)
            assert result == 50, f"Failed for role={role}"


class TestResolveKpiPlanOfficerId:
    """
    Behavioral tests for resolve_kpi_plan_officer_id.

    Key difference from resolve_drill_down_officer_id:
    - Manager/Admin WITHOUT officer_id → 400 (BusinessRuleViolation)
      instead of silently returning self.
    - Officer without officer_id → still returns self (viewing own plan).
    """

    # --- Officer ---

    async def test_officer_self_ok(self):
        """Officer with no officer_id → returns own id."""
        from app.core.deps import resolve_kpi_plan_officer_id

        user = _FakeUser(id=1, role="officer", unit_id=10)
        result = await resolve_kpi_plan_officer_id(officer_id=None, db=None, current_user=user)
        assert result == 1

    async def test_officer_explicit_self_ok(self):
        """Officer passing own id → returns own id."""
        from app.core.deps import resolve_kpi_plan_officer_id

        user = _FakeUser(id=1, role="officer", unit_id=10)
        result = await resolve_kpi_plan_officer_id(officer_id=1, db=None, current_user=user)
        assert result == 1

    async def test_officer_other_404(self):
        """Officer cannot view another officer's plan."""
        from app.core.deps import resolve_kpi_plan_officer_id

        user = _FakeUser(id=1, role="officer", unit_id=10)
        with pytest.raises(ResourceNotFoundError):
            await resolve_kpi_plan_officer_id(officer_id=2, db=_FakeDB({}), current_user=user)

    # --- Manager ---

    async def test_manager_valid_officer_in_scope_ok(self):
        """Manager + valid officer_id in descendant unit → returns officer_id."""
        from app.core.deps import resolve_kpi_plan_officer_id
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=11)
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11, 12]),
        ):
            result = await resolve_kpi_plan_officer_id(officer_id=42, db=db, current_user=manager)
        assert result == 42

    async def test_manager_out_of_scope_404(self):
        """Manager + officer_id outside unit hierarchy → 404."""
        from app.core.deps import resolve_kpi_plan_officer_id
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=99)
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11]),
        ):
            with pytest.raises(ResourceNotFoundError):
                await resolve_kpi_plan_officer_id(officer_id=42, db=db, current_user=manager)

    async def test_manager_non_officer_target_404(self):
        """Manager targeting a non-officer user → 404."""
        from app.core.deps import resolve_kpi_plan_officer_id

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="user", unit_id=10)
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await resolve_kpi_plan_officer_id(officer_id=42, db=db, current_user=manager)

    async def test_manager_without_officer_id_400(self):
        """Manager without officer_id → 400 BusinessRuleViolation (NOT implicit self)."""
        from app.core.deps import resolve_kpi_plan_officer_id

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        with pytest.raises(BusinessRuleViolation):
            await resolve_kpi_plan_officer_id(officer_id=None, db=None, current_user=manager)

    # --- Admin ---

    async def test_admin_valid_officer_ok(self):
        """Admin + valid officer_id → returns officer_id."""
        from app.core.deps import resolve_kpi_plan_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="officer", unit_id=10)
        db = _FakeDB({42: target})

        result = await resolve_kpi_plan_officer_id(officer_id=42, db=db, current_user=admin)
        assert result == 42

    async def test_admin_non_officer_target_404(self):
        """Admin targeting non-officer → 404."""
        from app.core.deps import resolve_kpi_plan_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="manager", unit_id=10)
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await resolve_kpi_plan_officer_id(officer_id=42, db=db, current_user=admin)

    async def test_admin_without_officer_id_400(self):
        """Admin without officer_id → 400 BusinessRuleViolation (NOT implicit self)."""
        from app.core.deps import resolve_kpi_plan_officer_id

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        with pytest.raises(BusinessRuleViolation):
            await resolve_kpi_plan_officer_id(officer_id=None, db=None, current_user=admin)

    # --- Fail-closed ---

    async def test_unknown_role_permission_denied(self):
        """Unsupported role → PermissionDeniedError."""
        from app.core.deps import resolve_kpi_plan_officer_id

        user = _FakeUser(id=1, role="user", unit_id=10)
        with pytest.raises(PermissionDeniedError):
            await resolve_kpi_plan_officer_id(officer_id=None, db=None, current_user=user)


class TestGetOfficerDashboardScopeIDOR:
    """
    Behavioral tests for get_officer_dashboard_scope officer_id validation.
    Verifies same security model as resolve_drill_down_officer_id.
    """

    async def test_manager_target_non_officer_404(self):
        """Manager drilling into non-officer user → 404."""
        from app.core.deps import get_officer_dashboard_scope

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="user", unit_id=10)
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await get_officer_dashboard_scope(
                scope="team", officer_id=42, unit_id=None,
                db=db, current_user=manager,
            )

    async def test_manager_target_descendant_officer_ok(self):
        """Manager can drill into officer in descendant unit."""
        from app.core.deps import get_officer_dashboard_scope
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=11)
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11]),
        ):
            result = await get_officer_dashboard_scope(
                scope="team", officer_id=42, unit_id=None,
                db=db, current_user=manager,
            )
        assert result.requested_officer_id == 42

    async def test_manager_out_of_scope_404(self):
        """Manager cannot drill into officer outside unit hierarchy."""
        from app.core.deps import get_officer_dashboard_scope
        import unittest.mock as mock

        manager = _FakeUser(id=100, role="manager", unit_id=10)
        target = _FakeUser(id=42, role="officer", unit_id=99)
        db = _FakeDB({42: target})

        with mock.patch(
            "app.repositories.organization_repository.OrganizationRepository",
            return_value=_FakeOrgRepo([10, 11]),
        ):
            with pytest.raises(ResourceNotFoundError):
                await get_officer_dashboard_scope(
                    scope="team", officer_id=42, unit_id=None,
                    db=db, current_user=manager,
                )

    async def test_admin_target_officer_ok(self):
        from app.core.deps import get_officer_dashboard_scope

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="officer", unit_id=10)
        db = _FakeDB({42: target})

        result = await get_officer_dashboard_scope(
            scope="personal", officer_id=42, unit_id=None,
            db=db, current_user=admin,
        )
        assert result.requested_officer_id == 42

    async def test_admin_target_non_officer_404(self):
        from app.core.deps import get_officer_dashboard_scope

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        target = _FakeUser(id=42, role="manager", unit_id=10)
        db = _FakeDB({42: target})

        with pytest.raises(ResourceNotFoundError):
            await get_officer_dashboard_scope(
                scope="personal", officer_id=42, unit_id=None,
                db=db, current_user=admin,
            )

    async def test_admin_no_officer_id_ok(self):
        """Admin without officer_id → no validation, returns scope."""
        from app.core.deps import get_officer_dashboard_scope

        admin = _FakeUser(id=1, role="admin", unit_id=None)
        db = _FakeDB({})

        result = await get_officer_dashboard_scope(
            scope="organization", officer_id=None, unit_id=None,
            db=db, current_user=admin,
        )
        assert result.requested_officer_id is None
        assert result.scope_kind == "organization"

    async def test_officer_other_id_404(self):
        """Officer trying to view another officer → 404."""
        from app.core.deps import get_officer_dashboard_scope

        officer = _FakeUser(id=1, role="officer", unit_id=10)
        db = _FakeDB({})

        with pytest.raises(ResourceNotFoundError):
            await get_officer_dashboard_scope(
                scope="personal", officer_id=2, unit_id=None,
                db=db, current_user=officer,
            )


# =============================================================================
# Leaderboard is_current_user vs is_focus_officer Contract
# =============================================================================


class TestLeaderboardHighlightSemantics:
    """
    Verify LeaderboardEntry separates current_user from focus_officer.

    is_current_user: True only for the actual logged-in user.
    is_focus_officer: True for the drill-down target.

    When officer views own leaderboard: both are True for the same entry.
    When manager drills into officer X: is_current_user is never True
    (manager isn't in leaderboard), is_focus_officer is True for officer X.
    """

    def test_schema_has_is_focus_officer_field(self):
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=1,
            user_id=10,
            username="officer1",
            full_name="Officer One",
            consultations=50,
            is_current_user=False,
            is_focus_officer=True,
        )
        assert entry.is_focus_officer is True
        assert entry.is_current_user is False

    def test_is_focus_officer_defaults_to_false(self):
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=1,
            user_id=10,
            username="officer1",
            full_name="Officer One",
            consultations=50,
        )
        assert entry.is_focus_officer is False

    def test_both_true_for_officer_viewing_own_leaderboard(self):
        """Officer viewing self: both flags True on their entry."""
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=3,
            user_id=42,
            username="self_officer",
            full_name="Self Officer",
            consultations=30,
            is_current_user=True,
            is_focus_officer=True,
        )
        assert entry.is_current_user is True
        assert entry.is_focus_officer is True

    def test_manager_drill_down_no_ban_badge(self):
        """Manager drills into officer X: is_current_user=False, is_focus_officer=True."""
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=2,
            user_id=99,
            username="drilled_officer",
            full_name="Drilled Officer",
            consultations=25,
            is_current_user=False,
            is_focus_officer=True,
        )
        # Frontend should render "Đang xem" label, NOT "Bạn"
        assert entry.is_current_user is False
        assert entry.is_focus_officer is True

    def test_serialization_preserves_both_flags(self):
        from app.schemas.officer import LeaderboardEntry

        entry = LeaderboardEntry(
            rank=1,
            user_id=10,
            username="a",
            full_name="A",
            consultations=50,
            is_current_user=False,
            is_focus_officer=True,
        )
        data = entry.model_dump()
        assert data["is_current_user"] is False
        assert data["is_focus_officer"] is True
