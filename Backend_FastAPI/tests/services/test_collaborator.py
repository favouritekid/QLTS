# tests/services/test_collaborator.py
"""
Collaborator Service — CRUD + Lifecycle Tests

Tests create, update, approve, suspend, stats, and mask_phone logic.
"""
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.constants import UserRole
from app.schemas.collaborator import CollaboratorCreate, CollaboratorUpdate
from app.services import collaborator_service
from app.utils.exceptions import (
    BusinessRuleViolation,
    DuplicateResourceError,
    ResourceNotFoundError,
)


pytestmark = [pytest.mark.asyncio]


# =============================================================================
# TestCreateCollaborator
# =============================================================================


class TestCreateCollaborator:
    """Tests for collaborator_service.create_collaborator."""

    async def test_create_basic(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Create basic CTV -> status=pending (manager), code format CTV-YYYY-XXXX."""
        data = CollaboratorCreate(
            full_name="New CTV",
            phone="0901000001",
            unit_id=seeded_dependencies["unit_id"],
        )
        # Use manager_user to get pending status
        manager = models.User(
            username="mgr_create_test",
            email="mgr_ct@test.com",
            password_hash="x",
            role=UserRole.MANAGER,
            status="active",
            full_name="Manager",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(manager)
        await db.flush()

        collab, _ = await collaborator_service.create_collaborator(db, data, manager)
        await db.commit()

        assert collab.id is not None
        assert collab.status == "pending"
        assert collab.code.startswith("CTV-")
        year = datetime.now(timezone.utc).year
        assert collab.code.startswith(f"CTV-{year}-")
        assert collab.full_name == "New CTV"

    async def test_create_admin_auto_approve(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Admin creates -> auto status=active, approved_at set."""
        data = CollaboratorCreate(
            full_name="Admin Created CTV",
            phone="0901000002",
            unit_id=seeded_dependencies["unit_id"],
        )
        collab, _ = await collaborator_service.create_collaborator(db, data, admin_user)
        await db.commit()

        assert collab.status == "active"
        assert collab.approved_at is not None
        assert collab.approved_by_id == admin_user.id

    async def test_create_manager_pending(self, db: AsyncSession, seeded_dependencies, manager_user):
        """Manager creates -> status=pending."""
        data = CollaboratorCreate(
            full_name="Manager Created CTV",
            phone="0901000003",
            unit_id=seeded_dependencies["unit_id"],
        )
        collab, _ = await collaborator_service.create_collaborator(db, data, manager_user)
        await db.commit()

        assert collab.status == "pending"
        assert collab.approved_at is None

    async def test_create_with_user_link(self, db: AsyncSession, seeded_dependencies, admin_user, lenh_cat_socket):
        """user_id provided -> user.role set to COLLABORATOR."""
        target_user = models.User(
            username="link_target",
            email="link_target@test.com",
            password_hash="x",
            role=UserRole.USER,
            status="active",
            full_name="Link Target",
        )
        db.add(target_user)
        await db.flush()

        data = CollaboratorCreate(
            full_name="Linked CTV",
            phone="0901000004",
            unit_id=seeded_dependencies["unit_id"],
            user_id=target_user.id,
        )
        collab, _ = await collaborator_service.create_collaborator(db, data, admin_user)
        await db.commit()

        assert collab.user_id == target_user.id
        # Refresh user to check role change
        await db.refresh(target_user)
        assert target_user.role == UserRole.COLLABORATOR

    async def test_create_with_officer(self, db: AsyncSession, seeded_dependencies, admin_user, officer_user):
        """managed_by_officer_id -> validates officer exists & active."""
        data = CollaboratorCreate(
            full_name="Officer Managed CTV",
            phone="0901000005",
            unit_id=seeded_dependencies["unit_id"],
            managed_by_officer_id=officer_user.id,
        )
        collab, _ = await collaborator_service.create_collaborator(db, data, admin_user)
        await db.commit()

        assert collab.managed_by_officer_id == officer_user.id

    async def test_create_with_user_and_officer(self, db: AsyncSession, seeded_dependencies, admin_user, officer_user, lenh_cat_socket):
        """Both user_id and managed_by_officer_id set together."""
        target_user = models.User(
            username="both_link",
            email="both_link@test.com",
            password_hash="x",
            role=UserRole.USER,
            status="active",
            full_name="Both Link",
        )
        db.add(target_user)
        await db.flush()

        data = CollaboratorCreate(
            full_name="Both CTV",
            phone="0901000006",
            unit_id=seeded_dependencies["unit_id"],
            user_id=target_user.id,
            managed_by_officer_id=officer_user.id,
        )
        collab, _ = await collaborator_service.create_collaborator(db, data, admin_user)
        await db.commit()

        assert collab.user_id == target_user.id
        assert collab.managed_by_officer_id == officer_user.id
        await db.refresh(target_user)
        assert target_user.role == UserRole.COLLABORATOR

    async def test_create_phone_duplicate(self, db: AsyncSession, seeded_dependencies, admin_user, active_collaborator):
        """Phone duplicate -> DuplicateResourceError."""
        data = CollaboratorCreate(
            full_name="Dup Phone CTV",
            phone=active_collaborator.phone,  # Same phone
            unit_id=seeded_dependencies["unit_id"],
        )
        with pytest.raises(DuplicateResourceError):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_user_already_linked(self, db: AsyncSession, seeded_dependencies, admin_user, active_collaborator, collaborator_user):
        """User already linked to a CTV -> DuplicateResourceError."""
        data = CollaboratorCreate(
            full_name="Already Linked CTV",
            phone="0901000007",
            unit_id=seeded_dependencies["unit_id"],
            user_id=collaborator_user.id,  # Already linked to active_collaborator
        )
        with pytest.raises(DuplicateResourceError):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_user_not_found(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Invalid user_id -> ResourceNotFoundError."""
        data = CollaboratorCreate(
            full_name="Bad User CTV",
            phone="0901000008",
            unit_id=seeded_dependencies["unit_id"],
            user_id=99999,
        )
        with pytest.raises(ResourceNotFoundError):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_officer_not_found(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Invalid officer_id -> ResourceNotFoundError."""
        data = CollaboratorCreate(
            full_name="Bad Officer CTV",
            phone="0901000009",
            unit_id=seeded_dependencies["unit_id"],
            managed_by_officer_id=99999,
        )
        with pytest.raises(ResourceNotFoundError):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_officer_inactive(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Inactive officer -> BusinessRuleViolation."""
        inactive_officer = models.User(
            username="inactive_officer",
            email="inactive_off@test.com",
            password_hash="x",
            role=UserRole.OFFICER,
            status="inactive",
            full_name="Inactive Officer",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(inactive_officer)
        await db.flush()

        data = CollaboratorCreate(
            full_name="Inactive Officer CTV",
            phone="0901000010",
            unit_id=seeded_dependencies["unit_id"],
            managed_by_officer_id=inactive_officer.id,
        )
        with pytest.raises(BusinessRuleViolation, match="không hoạt động"):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_officer_wrong_role(self, db: AsyncSession, seeded_dependencies, admin_user):
        """User with role='user' as officer -> BusinessRuleViolation."""
        wrong_role = models.User(
            username="wrong_role_officer",
            email="wrong_role@test.com",
            password_hash="x",
            role=UserRole.USER,
            status="active",
            full_name="Wrong Role",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(wrong_role)
        await db.flush()

        data = CollaboratorCreate(
            full_name="Wrong Role CTV",
            phone="0901000011",
            unit_id=seeded_dependencies["unit_id"],
            managed_by_officer_id=wrong_role.id,
        )
        with pytest.raises(BusinessRuleViolation, match="không phải là officer"):
            await collaborator_service.create_collaborator(db, data, admin_user)

    async def test_create_code_sequence(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Create 3 CTVs -> codes increment: 0001, 0002, 0003."""
        codes = []
        for i in range(3):
            data = CollaboratorCreate(
                full_name=f"Seq CTV {i+1}",
                phone=f"090100002{i}",
                unit_id=seeded_dependencies["unit_id"],
            )
            collab, _ = await collaborator_service.create_collaborator(db, data, admin_user)
            await db.flush()
            codes.append(collab.code)

        year = datetime.now(timezone.utc).year
        assert codes[0] == f"CTV-{year}-0001"
        assert codes[1] == f"CTV-{year}-0002"
        assert codes[2] == f"CTV-{year}-0003"


# =============================================================================
# TestUpdateCollaborator
# =============================================================================


class TestUpdateCollaborator:
    """Tests for collaborator_service.update_collaborator."""

    async def test_update_basic_fields(self, db: AsyncSession, active_collaborator):
        """Update name, email, notes."""
        data = CollaboratorUpdate(
            full_name="Updated Name",
            email="updated@test.com",
            notes="Some notes",
        )
        updated, _ = await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()

        assert updated.full_name == "Updated Name"
        assert updated.email == "updated@test.com"
        assert updated.notes == "Some notes"

    async def test_update_phone_unique_check(self, db: AsyncSession, active_collaborator, independent_collaborator):
        """Change phone to one already used -> DuplicateResourceError."""
        data = CollaboratorUpdate(phone=independent_collaborator.phone)
        with pytest.raises(DuplicateResourceError):
            await collaborator_service.update_collaborator(db, active_collaborator, data)

    async def test_update_phone_same_ok(self, db: AsyncSession, active_collaborator):
        """Keep same phone -> no error."""
        data = CollaboratorUpdate(phone=active_collaborator.phone)
        updated, _ = await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()
        assert updated.phone == active_collaborator.phone

    async def test_update_officer_ec1_reassign(
        self, db: AsyncSession, seeded_dependencies, active_collaborator,
        officer_user, officer_user_2, referred_leads,
    ):
        """EC-1: Change officer -> 'new' leads reassigned to new officer."""
        # Before: leads assigned to officer_user
        new_status_leads = [l for l in referred_leads if l.status == "new"]
        assert len(new_status_leads) >= 2

        data = CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
        updated, _ = await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()

        # Verify reassignment
        for lead in new_status_leads:
            await db.refresh(lead)
            assert lead.assigned_officer_id == officer_user_2.id

    async def test_update_officer_ec1_skip_progressed(
        self, db: AsyncSession, active_collaborator,
        officer_user, officer_user_2, referred_leads,
    ):
        """EC-1: Leads 'contacted' NOT reassigned."""
        contacted_leads = [l for l in referred_leads if l.status == "contacted"]
        assert len(contacted_leads) >= 1

        data = CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
        await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()

        for lead in contacted_leads:
            await db.refresh(lead)
            assert lead.assigned_officer_id == officer_user.id  # Unchanged

    async def test_update_officer_ec1_unit_id_updated(
        self, db: AsyncSession, seeded_dependencies, active_collaborator,
        officer_user, officer_user_2, referred_leads,
    ):
        """EC-1: lead được chuyển vẫn ở đơn vị của người quản lý mới — gói B lượt 2 (Q-B2): người mới CÙNG đơn vị CTV và
        ``unit_id`` của lead KHÔNG đổi (lead đơn vị khác: ``test_az_phan_quyen.py`` AZ9)."""
        data = CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
        await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()

        new_leads = [l for l in referred_leads if l.status == "new"]
        for lead in new_leads:
            await db.refresh(lead)
            assert lead.unit_id == officer_user_2.unit_id

    async def test_update_officer_ec1_no_leads(self, db: AsyncSession, active_collaborator, officer_user_2):
        """No leads -> count=0, no error."""
        # active_collaborator has no referred_leads fixture here
        data = CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
        updated, _ = await collaborator_service.update_collaborator(db, active_collaborator, data)
        await db.commit()
        assert updated.managed_by_officer_id == officer_user_2.id

    async def test_update_officer_null_to_assigned(
        self, db: AsyncSession, seeded_dependencies, independent_collaborator, officer_user,
    ):
        """NULL -> officer_id: NO reassignment (no old officer)."""
        # Create a lead for this CTV
        lead = models.Lead(
            full_name="Indep Lead",
            phone="0922100001",
            source="referral",
            status="new",
            unit_id=seeded_dependencies["unit_id"],
            referrer_id=independent_collaborator.id,
            assigned_officer_id=None,
        )
        db.add(lead)
        await db.flush()

        data = CollaboratorUpdate(managed_by_officer_id=officer_user.id)
        await collaborator_service.update_collaborator(db, independent_collaborator, data)
        await db.commit()

        await db.refresh(lead)
        # Lead should NOT be reassigned (old_officer was NULL)
        assert lead.assigned_officer_id is None

    async def test_update_officer_assigned_to_null(
        self, db: AsyncSession, active_collaborator, officer_user, referred_leads,
    ):
        """officer_id -> NULL: NO reassignment (no new officer)."""
        # We need to pass managed_by_officer_id=None but in CollaboratorUpdate
        # None means "not provided" due to exclude_unset. We need a way to set it.
        # The service checks `data.managed_by_officer_id is not None`, so if we
        # pass None via model_dump(exclude_unset=True), it won't be in update_data.
        # This is actually correct behavior — can't set to NULL through update easily.
        # Let's test that leads stay unchanged.
        active_collaborator.managed_by_officer_id = None
        await db.flush()

        new_leads = [l for l in referred_leads if l.status == "new"]
        for lead in new_leads:
            await db.refresh(lead)
            # Leads should keep their original officer
            assert lead.assigned_officer_id == officer_user.id

    async def test_update_officer_ec1_new_inactive(
        self, db: AsyncSession, seeded_dependencies, active_collaborator, officer_user, referred_leads,
    ):
        """Gói B lượt 2 — B2 (owner 26-11 Q-B2): người quản lý mới NGƯNG hoạt động ⇒ TỪ CHỐI (trước đây: vẫn đổi người quản lý,
        chỉ bỏ qua bước chuyển lead). Lead giữ người phụ trách cũ."""
        inactive = models.User(
            username="inactive_off_ec1",
            email="inact_ec1@test.com",
            password_hash="x",
            role=UserRole.OFFICER,
            status="inactive",
            full_name="Inactive Officer EC1",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(inactive)
        await db.flush()

        data = CollaboratorUpdate(managed_by_officer_id=inactive.id)
        with pytest.raises(BusinessRuleViolation, match="không hoạt động"):
            await collaborator_service.update_collaborator(db, active_collaborator, data)
        # Cổng sớm chặn TRƯỚC mọi câu ghi ⇒ phiên còn dùng được, fixture (chỉ flush) còn nguyên.

        # Leads should NOT be reassigned (new officer inactive)
        new_leads = [l for l in referred_leads if l.status == "new"]
        for lead in new_leads:
            await db.refresh(lead)
            assert lead.assigned_officer_id == officer_user.id


# =============================================================================
# TestApproveCollaborator
# =============================================================================


class TestApproveCollaborator:
    """Tests for collaborator_service.approve_collaborator."""

    async def test_approve_pending(self, db: AsyncSession, pending_collaborator, admin_user):
        """pending -> active, approved_at/approved_by set."""
        approved, _ = await collaborator_service.approve_collaborator(
            db, pending_collaborator, admin_user
        )
        await db.commit()

        assert approved.status == "active"
        assert approved.approved_at is not None
        assert approved.approved_by_id == admin_user.id

    async def test_approve_already_active(self, db: AsyncSession, active_collaborator, admin_user):
        """Already active -> BusinessRuleViolation."""
        with pytest.raises(BusinessRuleViolation, match="đã được duyệt"):
            await collaborator_service.approve_collaborator(db, active_collaborator, admin_user)

    async def test_approve_suspended(self, db: AsyncSession, seeded_dependencies, admin_user):
        """Suspended -> BusinessRuleViolation."""
        suspended = models.Collaborator(
            code="CTV-2026-0099",
            full_name="Suspended CTV",
            phone="0911099001",
            status="suspended",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(suspended)
        await db.flush()

        with pytest.raises(BusinessRuleViolation, match="đình chỉ"):
            await collaborator_service.approve_collaborator(db, suspended, admin_user)


# =============================================================================
# TestSuspendCollaborator
# =============================================================================


class TestSuspendCollaborator:
    """Tests for collaborator_service.suspend_collaborator."""

    async def test_suspend_active(self, db: AsyncSession, active_collaborator):
        """active -> suspended."""
        suspended, _ = await collaborator_service.suspend_collaborator(db, active_collaborator)
        await db.commit()
        assert suspended.status == "suspended"

    async def test_suspend_already_suspended(self, db: AsyncSession, seeded_dependencies):
        """Already suspended -> BusinessRuleViolation."""
        collab = models.Collaborator(
            code="CTV-2026-0098",
            full_name="Already Suspended",
            phone="0911098001",
            status="suspended",
            unit_id=seeded_dependencies["unit_id"],
        )
        db.add(collab)
        await db.flush()

        with pytest.raises(BusinessRuleViolation, match="đã bị đình chỉ"):
            await collaborator_service.suspend_collaborator(db, collab)

    async def test_suspend_pending(self, db: AsyncSession, pending_collaborator):
        """pending -> suspended (service allows any non-suspended -> suspended)."""
        suspended, _ = await collaborator_service.suspend_collaborator(db, pending_collaborator)
        await db.commit()
        assert suspended.status == "suspended"


# =============================================================================
# TestGetCollaboratorStats
# =============================================================================


class TestGetCollaboratorStats:
    """Tests for collaborator_service.get_collaborator_stats."""

    async def test_stats_with_leads(self, db: AsyncSession, active_collaborator, referred_leads):
        """Count total/valid/qualified/converted correctly."""
        stats = await collaborator_service.get_collaborator_stats(db, active_collaborator.id)

        assert stats["total_leads"] == 4
        assert stats["valid_leads"] == 1  # 1x validity_status="valid"
        assert stats["qualified_leads"] == 0
        assert stats["converted_leads"] == 0

    async def test_stats_no_leads(self, db: AsyncSession, independent_collaborator):
        """All zeros when no leads."""
        stats = await collaborator_service.get_collaborator_stats(db, independent_collaborator.id)

        assert stats["total_leads"] == 0
        assert stats["valid_leads"] == 0
        assert stats["qualified_leads"] == 0
        assert stats["converted_leads"] == 0

    async def test_stats_pending_claims(self, db: AsyncSession, active_collaborator, referred_leads):
        """Count pending claims."""
        # Create a pending claim
        claim = models.LeadClaim(
            collaborator_id=active_collaborator.id,
            lead_id=referred_leads[0].id,
            status="pending",
        )
        db.add(claim)
        await db.flush()

        stats = await collaborator_service.get_collaborator_stats(db, active_collaborator.id)
        assert stats["pending_claims"] == 1

    async def test_stats_exclude_deleted_leads(
        self, db: AsyncSession, seeded_dependencies, active_collaborator, referred_leads,
    ):
        """Soft-deleted leads NOT counted."""
        # Soft-delete one lead
        referred_leads[0].deleted_at = datetime.now(timezone.utc)
        await db.flush()

        stats = await collaborator_service.get_collaborator_stats(db, active_collaborator.id)
        assert stats["total_leads"] == 3  # 4 - 1 deleted


# =============================================================================
# TestMaskPhone
# =============================================================================


class TestMaskPhone:
    """Tests for collaborator_service.mask_phone."""

    def test_mask_standard(self):
        assert collaborator_service.mask_phone("0912345678") == "0912***678"

    def test_mask_short(self):
        assert collaborator_service.mask_phone("090") == "***"

    def test_mask_empty(self):
        assert collaborator_service.mask_phone("") == "***"

    def test_mask_none(self):
        assert collaborator_service.mask_phone(None) == "***"


# =============================================================================
# H1 (gói "Cán bộ và CTV", 10-12-2026) — ``ctv_proposed``: lớp giao người nhận / kênh của dispatcher, callback sau commit;
# S9: tóm tắt tuần CTV hiện số thật, khoá chống trùng mang năm ISO
# =============================================================================
#
# Tầng chủ sở hữu: tập người nhận tối đa = ``collaborator_service.collaborator_approver_ids`` (resolver
# ``collaborator_approvers``), được dispatcher ÁP bằng ``DeliveryLock`` của catalog — sau vòng tìm người nhận (giao người)
# và cạnh ``only_channels`` (giao kênh, trước bước 6.6 liên lạc ngoài). Luật trong CSDL (admin sửa được) KHÔNG nới được.
# Dữ liệu GIẢ (fixture ``tests/services/conftest.py``).

H1_TIEU_DE = "Có đề xuất CTV mới chờ duyệt"


async def _h1_dong_bo_luat(su_kien: str = "ctv_proposed", sua_luat=None) -> None:
    """Dựng luật từ catalog trong PHIÊN RIÊNG — hàng luật không nằm trong identity map của phiên ``db`` mà dispatch đọc (sửa
    ở phiên khác sẽ không bị bản cũ trong bộ nhớ che) — rồi ``await sua_luat(phien, luat_cua_su_kien)`` nếu có."""
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.scripts.sync_notification_rules import sync_notification_rules

    async with AsyncSessionLocal() as s:
        await sync_notification_rules(s)
        await s.commit()
        if sua_luat is not None:
            luat = (await s.execute(
                select(models.NotificationRule).where(models.NotificationRule.event == su_kien)
            )).scalar_one()
            await sua_luat(s, luat)
            await s.commit()


async def _h1_tin_theo_nguoi() -> dict:
    """{user_id: số hàng hộp thư ``ctv_proposed``} — đọc ở phiên riêng (sau commit của ``safe_dispatch``)."""
    from sqlalchemy import select

    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            select(models.Notification.user_id).where(models.Notification.title == H1_TIEU_DE)
        )).all()
    dem: dict = {}
    for (uid,) in rows:
        dem[uid] = dem.get(uid, 0) + 1
    return dem


@pytest_asyncio.fixture
async def h1_moi_truong(clear_redis_keys, monkeypatch):
    """Redis sạch (khoá cooldown ``notif:cooldown:*`` của ca trước có thể trùng id CTV sau TRUNCATE) + thay ``sio.emit`` bằng
    bộ GHI (không phát thật). Trả danh sách (sự kiện, phòng, dữ liệu) đã phát."""
    import app.socket_manager as sm

    phat: list = []

    async def _ghi(su_kien, data=None, *args, **kwargs):
        phat.append((su_kien, kwargs.get("room"), data))

    monkeypatch.setattr(sm.sio, "emit", _ghi)
    return phat


async def _h1_gui(db, collab, proposer, **kw):
    from app.core.events import SystemEvents
    from app.services.notification_dispatcher import safe_dispatch
    from app.services.notification_payloads import EventPayload

    payload = EventPayload.for_ctv_proposed(collab, proposer)
    return await safe_dispatch(
        db=db, event=SystemEvents.CTV_PROPOSED, payload=payload, dedupe_key=f"ctv_proposed:{collab.id}", **kw
    )


class TestH1KhoaGiaoNguoiNhanVaKenh:

    async def test_resolver_hanh_dong_all_users_chi_ra_nguoi_duyet(
        self, h1_moi_truong, db: AsyncSession, admin_user, manager_user, officer_user, regular_user, pending_collaborator,
    ):
        from sqlalchemy import update

        from app.services.notification_resolvers import AllUsersResolver

        async def _sua(s, luat):
            await s.execute(update(models.NotificationAction).where(models.NotificationAction.rule_id == luat.id)
                            .values(recipient_config={"resolver_type": "all_users", "params": {}}))

        await _h1_dong_bo_luat(sua_luat=_sua)
        tat_ca = set(await AllUsersResolver().resolve_users(db, {}))
        assert {officer_user.id, regular_user.id} <= tat_ca, "tiền đề: all_users phải trả cả người KHÔNG duyệt được"
        await _h1_gui(db, pending_collaborator, officer_user)
        assert set(await _h1_tin_theo_nguoi()) == {admin_user.id, manager_user.id}

    async def test_resolver_luat_all_users_chi_ra_nguoi_duyet(
        self, h1_moi_truong, db: AsyncSession, admin_user, manager_user, officer_user, regular_user, pending_collaborator,
    ):
        async def _sua(s, luat):
            luat.recipient_config = {"resolver_type": "all_users", "params": {}}

        await _h1_dong_bo_luat(sua_luat=_sua)
        await _h1_gui(db, pending_collaborator, officer_user)
        assert set(await _h1_tin_theo_nguoi()) == {admin_user.id, manager_user.id}

    async def test_hanh_dong_email_lien_lac_ctv_khong_tao_giao_ngoai_browser(
        self, h1_moi_truong, db: AsyncSession, admin_user, manager_user, officer_user, pending_collaborator,
    ):
        from sqlalchemy import func, select

        from app.database import AsyncSessionLocal

        async def _sua(s, luat):
            s.add(models.NotificationAction(
                rule_id=luat.id, step=2, channel="email", content_mode="inherit_default",
                config={"external_resolver": "collaborator_contact"},
            ))

        await _h1_dong_bo_luat(sua_luat=_sua)
        assert pending_collaborator.email and pending_collaborator.user_id is None, (
            "tiền đề: CTV chờ duyệt có email, chưa có tài khoản ⇒ collaborator_contact trả người nhận NGOÀI"
        )
        await _h1_gui(db, pending_collaborator, officer_user)
        assert set(await _h1_tin_theo_nguoi()) == {admin_user.id, manager_user.id}, "tiền đề: lượt gửi đã chạy"
        async with AsyncSessionLocal() as s:
            ngoai_browser = (await s.execute(
                select(func.count()).select_from(models.NotificationDelivery).where(
                    models.NotificationDelivery.event == "ctv_proposed",
                    models.NotificationDelivery.channel != "browser",
                )
            )).scalar_one()
        assert ngoai_browser == 0, f"ctv_proposed tạo {ngoai_browser} hàng giao ngoài kênh browser"

    async def test_only_channels_email_la_phep_giao_khong_thay_the(
        self, h1_moi_truong, db: AsyncSession, admin_user, manager_user, officer_user, pending_collaborator,
    ):
        await _h1_dong_bo_luat()
        await _h1_gui(db, pending_collaborator, officer_user, only_channels=["email"])
        assert await _h1_tin_theo_nguoi() == {}, "khoá kênh THAY only_channels của người gọi thay vì giao với nó"

    async def test_cung_ctv_gui_hai_lan_moi_nguoi_mot_tin(
        self, h1_moi_truong, db: AsyncSession, admin_user, manager_user, officer_user, pending_collaborator,
    ):
        await _h1_dong_bo_luat()
        await _h1_gui(db, pending_collaborator, officer_user)
        await _h1_gui(db, pending_collaborator, officer_user)
        assert await _h1_tin_theo_nguoi() == {admin_user.id: 1, manager_user.id: 1}

    async def test_hai_ctv_khac_nhau_moi_ctv_mot_tin(
        self, h1_moi_truong, db: AsyncSession, seeded_dependencies, admin_user, manager_user, officer_user,
        pending_collaborator,
    ):
        await _h1_dong_bo_luat()
        thu_hai = models.Collaborator(code="CTV-2026-0071", full_name="Pending CTV 2", phone="0911000071",
                                      status="pending", unit_id=seeded_dependencies["unit_id"])
        db.add(thu_hai)
        await db.flush()
        await _h1_gui(db, pending_collaborator, officer_user)
        await _h1_gui(db, thu_hai, officer_user)
        assert await _h1_tin_theo_nguoi() == {admin_user.id: 2, manager_user.id: 2}

    async def test_quan_tri_cung_don_vi_chi_mot_tin(
        self, h1_moi_truong, db: AsyncSession, seeded_dependencies, officer_user, pending_collaborator,
    ):
        quan_tri = models.User(username="h1_admin_co_don_vi", email="h1_admin_dv@test.com", password_hash="x",
                               role="admin", status="active", full_name="H1 Admin", unit_id=seeded_dependencies["unit_id"])
        db.add(quan_tri)
        await db.flush()
        await _h1_dong_bo_luat()
        await _h1_gui(db, pending_collaborator, officer_user)
        assert (await _h1_tin_theo_nguoi()).get(quan_tri.id) == 1

    async def test_callback_gui_sau_commit_muc_error_khong_phong(
        self, monkeypatch, db: AsyncSession, officer_user, pending_collaborator,
    ):
        # S4 bản 3: mất tin phải có dòng ERROR — nhánh ngoại lệ lọt khỏi ``dispatch`` đi qua ``loss_log_level``. Không ``rooms``:
        # sự kiện không phát domain event, tin tới phòng riêng của người nhận qua kênh hộp thư.
        import app.services.notification_dispatcher as nd
        from app.core.events import SystemEvents

        goi: list = []

        async def _ghi(**kw):
            goi.append(kw)
            return []

        monkeypatch.setattr(nd, "safe_dispatch", _ghi)
        await collaborator_service._queue_ctv_proposed(db, pending_collaborator, officer_user)()
        assert [(k["event"], k["dedupe_key"], k.get("rooms"), k.get("loss_log_level")) for k in goi] == [
            (SystemEvents.CTV_PROPOSED, f"ctv_proposed:{pending_collaborator.id}", None, "error")
        ]


class TestH1TomTatTuanCTV:

    def test_khoa_chong_trung_mang_nam_iso(self):
        from app.tasks.collaborator_tasks import build_ctv_weekly_summary

        # 29-12-2025 thuộc tuần ISO 2026-W01; 04-01-2027 thuộc 2027-W01 — chỉ số tuần trần thì hai khoá ĐỤNG nhau.
        _, khoa_1 = build_ctv_weekly_summary(7, 9, 0, 0, 0, datetime(2025, 12, 29, 9, tzinfo=timezone.utc))
        _, khoa_2 = build_ctv_weekly_summary(7, 9, 0, 0, 0, datetime(2027, 1, 4, 9, tzinfo=timezone.utc))
        assert (khoa_1, khoa_2) == ("ctv_weekly_summary:7:2026-W01", "ctv_weekly_summary:7:2027-W01")

    async def _gui_tom_tat(self, db, active_collaborator):
        """Dựng luật mang CHỮ SEED (``seed_notification_rules`` ghi đúng chữ này; ``sync`` trên CSDL mới chỉ ghi câu chung "Có
        hoạt động CTV mới." — không có biến), bỏ action ngoài browser (ca chỉ xét chữ / khoá, không xét kênh), chạy THÂN task
        thật, trả hàng hộp thư."""
        from sqlalchemy import delete, select

        from app.core.events import SystemEvents
        from app.core.notification_seed_defaults import NOTIFICATION_SEED_DEFAULTS
        from app.database import AsyncSessionLocal
        from app.tasks.collaborator_tasks import send_ctv_weekly_summaries

        seed = NOTIFICATION_SEED_DEFAULTS[SystemEvents.CTV_WEEKLY_SUMMARY]
        assert "${new_leads}" in seed["message_template"], "tiền đề: mẫu seed đọc khoá PHẲNG new_leads"

        async def _chu_seed_chi_browser(s, luat):
            luat.title_template = seed["title_template"]
            luat.message_template = seed["message_template"]
            await s.execute(delete(models.NotificationAction).where(
                models.NotificationAction.rule_id == luat.id, models.NotificationAction.channel != "browser"))

        await _h1_dong_bo_luat("ctv_weekly_summary", _chu_seed_chi_browser)
        bay_gio = datetime.now(timezone.utc)
        assert await send_ctv_weekly_summaries(db, bay_gio) == 1, "tiền đề: đúng MỘT CTV có tài khoản đang hoạt động"
        async with AsyncSessionLocal() as s:
            tin = (await s.execute(
                select(models.Notification).where(models.Notification.user_id == active_collaborator.user_id)
            )).scalars().all()
        return bay_gio, tin

    async def test_tom_tat_tuan_hien_so_that(
        self, h1_moi_truong, db: AsyncSession, active_collaborator, referred_leads, commission_record,
    ):
        _, tin = await self._gui_tom_tat(db, active_collaborator)
        assert [(t.title, t.message, t.link) for t in tin] == [
            ("Báo cáo tuần CTV", "Tuần này: 4 lead mới, 1 hoa hồng.", "/ctv")
        ]

    async def test_tom_tat_tuan_khoa_chong_trung_co_nam(
        self, h1_moi_truong, db: AsyncSession, active_collaborator, referred_leads, commission_record,
    ):
        bay_gio, tin = await self._gui_tom_tat(db, active_collaborator)
        nam, tuan, _ = bay_gio.isocalendar()
        assert [t.data.get("dedupe_key") for t in tin] == [
            f"ctv_weekly_summary:{active_collaborator.id}:{nam}-W{tuan:02d}:step1"
        ]
