# tests/api/test_admin_audit_logs.py
"""
API tests for /api/admin/audit-logs endpoints.

Tests cover:
- List audit logs with filters
- Get entity audit history
- Get audit log summary statistics
- Authorization tests (admin only access)

Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-1 = A, Q-NK-2, 10-12-2026; kế hoạch 10-12 §6.2 + bản 2 11-12 S3 / S4) —
cuối tệp:
* K-NK-2 ×18 (THAY ca cũ ``test_list_audit_logs_manager_allowed``): 6 danh tính không phải Admin × 3 route ⇒ 403
  ``PERMISSION_DENIED``, thân không mang chuỗi mốc, 0 câu SQL chạm ``entity_audit_log`` trong request.
* K-NK-3: đối chứng Admin cùng hàng mốc — mốc tới được thân cả ba route, phép đếm câu SQL THẤY câu chạm bảng.
* K-NK-5 (tĩnh, AST): nơi đọc bảng trong ``app/`` ghim theo (tệp, hàm bao ngoài).
Tệp vào lát PR ``Tier 5n`` (WHOLE-FILE) cùng gói; trước gói chỉ nightly chạy.
"""
import ast
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import event, select

import app.database as csdl
from app import models
from app.database import AsyncSessionLocal
from app.services import audit_service
from tests.conftest import _create_user_and_role, _get_token_headers

try:
    from tests.fixtures.constants import (
        NON_EXISTENT_ID,
        AdminURLs,
        TestOrgData,
        TestUsers,
    )
except ImportError:
    pytest.fail("Could not import constants from tests.fixtures.constants.")

log = logging.getLogger(__name__)


# ============================================================================
# FIXTURES
# ============================================================================


@pytest_asyncio.fixture(scope="function")
async def seed_audit_logs(setup_test_database):
    """
    Create sample audit log entries for testing.
    Returns the created audit log IDs and data.
    """
    log.info("--- [FIXTURE] Seeding audit log entries ---")

    async with AsyncSessionLocal() as session:
        async with session.begin():
            # Create audit log entries
            log1 = models.EntityAuditLog(
                entity_type="Lead",
                entity_id=100,
                action="created",
                actor_user_id=None,
                field_name=None,
                old_value=None,
                new_value={"full_name": "Test Lead", "phone": "0901234567"},
                changes=None,
                reason=None,
                source="api",
                created_at=datetime(2024, 6, 1, 10, 0, 0, tzinfo=timezone.utc),
            )
            log2 = models.EntityAuditLog(
                entity_type="Lead",
                entity_id=100,
                action="updated",
                actor_user_id=None,
                field_name="status",
                old_value="new",
                new_value="contacted",
                changes={"status": {"old": "new", "new": "contacted"}},
                reason="Status update",
                source="api",
                created_at=datetime(2024, 6, 2, 10, 0, 0, tzinfo=timezone.utc),
            )
            log3 = models.EntityAuditLog(
                entity_type="Consultation",
                entity_id=200,
                action="created",
                actor_user_id=None,
                field_name=None,
                old_value=None,
                new_value={"notes": "First consultation"},
                changes=None,
                reason=None,
                source="api",
                created_at=datetime(2024, 6, 3, 10, 0, 0, tzinfo=timezone.utc),
            )
            log4 = models.EntityAuditLog(
                entity_type="Lead",
                entity_id=101,
                action="deleted",
                actor_user_id=None,
                field_name=None,
                old_value={"full_name": "Deleted Lead"},
                new_value=None,
                changes=None,
                reason="User requested deletion",
                source="api",
                created_at=datetime(2024, 6, 4, 10, 0, 0, tzinfo=timezone.utc),
            )
            session.add_all([log1, log2, log3, log4])
            await session.flush()

            log_ids = [log1.id, log2.id, log3.id, log4.id]

    log.info(f"--- [FIXTURE] Audit logs seeded (IDs: {log_ids}) ---")
    return {
        "log_ids": log_ids,
        "lead_100_count": 2,  # log1 and log2
        "consultation_count": 1,  # log3
        "total_count": 4,
    }


# ============================================================================
# TEST: List Audit Logs
# ============================================================================


class TestListAuditLogs:
    """Tests for GET /admin/audit-logs endpoint."""

    @pytest.mark.asyncio
    async def test_list_audit_logs_success(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test that admin can list all audit logs."""
        log.info("--- Running: test_list_audit_logs_success ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert "items" in data
        assert "total" in data
        assert "page" in data
        assert "page_size" in data
        assert "has_more" in data

        assert data["total"] == seed_audit_logs["total_count"]
        assert len(data["items"]) == seed_audit_logs["total_count"]
        log.info("✅ Admin can list all audit logs successfully")

    @pytest.mark.asyncio
    async def test_list_audit_logs_filter_by_entity_type(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test filtering audit logs by entity type."""
        log.info("--- Running: test_list_audit_logs_filter_by_entity_type ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"entity_type": "Lead"},
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        # Should return only Lead entries (log1, log2, log4)
        assert data["total"] == 3
        for item in data["items"]:
            assert item["entity_type"] == "Lead"
        log.info("✅ Filtering by entity_type works correctly")

    @pytest.mark.asyncio
    async def test_list_audit_logs_filter_by_action(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test filtering audit logs by action type."""
        log.info("--- Running: test_list_audit_logs_filter_by_action ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"action": "created"},
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        # Should return only "created" entries (log1, log3)
        assert data["total"] == 2
        for item in data["items"]:
            assert item["action"] == "created"
        log.info("✅ Filtering by action works correctly")

    @pytest.mark.asyncio
    async def test_list_audit_logs_filter_by_entity_id(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test filtering audit logs by entity ID."""
        log.info("--- Running: test_list_audit_logs_filter_by_entity_id ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"entity_type": "Lead", "entity_id": 100},
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        # Should return only Lead ID 100 entries (log1, log2)
        assert data["total"] == seed_audit_logs["lead_100_count"]
        for item in data["items"]:
            assert item["entity_type"] == "Lead"
            assert item["entity_id"] == 100
        log.info("✅ Filtering by entity_id works correctly")

    @pytest.mark.asyncio
    async def test_list_audit_logs_pagination(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test pagination works correctly."""
        log.info("--- Running: test_list_audit_logs_pagination ---")

        # Page 1 with page_size=2
        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"page": 1, "page_size": 2},
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert data["page"] == 1
        assert data["page_size"] == 2
        assert len(data["items"]) == 2
        assert data["total"] == seed_audit_logs["total_count"]
        assert data["has_more"] is True

        # Page 2 with page_size=2
        response2 = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"page": 2, "page_size": 2},
            headers=admin_token_headers,
        )

        assert response2.status_code == 200
        data2 = response2.json()

        assert data2["page"] == 2
        assert len(data2["items"]) == 2
        assert data2["has_more"] is False
        log.info("✅ Pagination works correctly")

    @pytest.mark.asyncio
    async def test_list_audit_logs_empty(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        setup_test_database,
    ):
        """Test listing audit logs when none exist."""
        log.info("--- Running: test_list_audit_logs_empty ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert data["total"] == 0
        assert len(data["items"]) == 0
        assert data["has_more"] is False
        log.info("✅ Empty list returns correctly")


# ============================================================================
# TEST: Get Entity Audit History
# ============================================================================


class TestGetEntityAuditHistory:
    """Tests for GET /admin/audit-logs/entity/{entity_type}/{entity_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_entity_history_success(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test getting audit history for a specific entity."""
        log.info("--- Running: test_get_entity_history_success ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS_ENTITY("Lead", 100),
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert data["total"] == seed_audit_logs["lead_100_count"]
        for item in data["items"]:
            assert item["entity_type"] == "Lead"
            assert item["entity_id"] == 100
        log.info("✅ Entity audit history retrieved successfully")

    @pytest.mark.asyncio
    async def test_get_entity_history_empty(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test getting audit history for entity with no logs."""
        log.info("--- Running: test_get_entity_history_empty ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS_ENTITY("Lead", NON_EXISTENT_ID),
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert data["total"] == 0
        assert len(data["items"]) == 0
        log.info("✅ Empty entity history returns correctly")

    @pytest.mark.asyncio
    async def test_get_entity_history_pagination(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test pagination in entity history."""
        log.info("--- Running: test_get_entity_history_pagination ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS_ENTITY("Lead", 100),
            params={"page": 1, "page_size": 1},
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert len(data["items"]) == 1
        assert data["total"] == seed_audit_logs["lead_100_count"]
        assert data["has_more"] is True
        log.info("✅ Entity history pagination works correctly")


# ============================================================================
# TEST: Get Audit Log Summary
# ============================================================================


class TestGetAuditSummary:
    """Tests for GET /admin/audit-logs/summary endpoint."""

    @pytest.mark.asyncio
    async def test_get_summary_success(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test getting audit log summary statistics."""
        log.info("--- Running: test_get_summary_success ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS_SUMMARY,
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert "total" in data
        assert "by_entity_type" in data
        assert "by_action" in data

        assert data["total"] == seed_audit_logs["total_count"]
        assert data["by_entity_type"]["Lead"] == 3
        assert data["by_entity_type"]["Consultation"] == seed_audit_logs["consultation_count"]
        assert data["by_action"]["created"] == 2
        assert data["by_action"]["updated"] == 1
        assert data["by_action"]["deleted"] == 1
        log.info("✅ Summary statistics retrieved successfully")

    @pytest.mark.asyncio
    async def test_get_summary_empty(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        setup_test_database,
    ):
        """Test getting summary when no audit logs exist."""
        log.info("--- Running: test_get_summary_empty ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS_SUMMARY,
            headers=admin_token_headers,
        )

        assert response.status_code == 200, f"Response: {response.text}"
        data = response.json()

        assert data["total"] == 0
        assert data["by_entity_type"] == {}
        assert data["by_action"] == {}
        log.info("✅ Empty summary returns correctly")


# ============================================================================
# AUTHORIZATION TESTS
# ============================================================================


class TestAuditLogsAuthorization:
    """Tests for authorization on audit logs endpoints."""

    @pytest.mark.asyncio
    async def test_list_audit_logs_unauthorized(
        self,
        client: AsyncClient,
    ):
        """Test that unauthenticated users cannot access audit logs."""
        log.info("--- Running: test_list_audit_logs_unauthorized ---")

        response = await client.get(AdminURLs.AUDIT_LOGS)

        assert response.status_code in [401, 403], f"Expected 401/403, got {response.status_code}"
        log.info("✅ Unauthorized access rejected as expected")

    @pytest.mark.asyncio
    async def test_get_entity_history_unauthorized(
        self,
        client: AsyncClient,
    ):
        """Test that unauthenticated users cannot get entity history."""
        log.info("--- Running: test_get_entity_history_unauthorized ---")

        response = await client.get(AdminURLs.AUDIT_LOGS_ENTITY("Lead", 1))

        assert response.status_code in [401, 403], f"Expected 401/403, got {response.status_code}"
        log.info("✅ Unauthorized access rejected as expected")

    @pytest.mark.asyncio
    async def test_get_summary_unauthorized(
        self,
        client: AsyncClient,
    ):
        """Test that unauthenticated users cannot get summary."""
        log.info("--- Running: test_get_summary_unauthorized ---")

        response = await client.get(AdminURLs.AUDIT_LOGS_SUMMARY)

        assert response.status_code in [401, 403], f"Expected 401/403, got {response.status_code}"
        log.info("✅ Unauthorized access rejected as expected")

    @pytest.mark.asyncio
    async def test_list_audit_logs_officer_forbidden(
        self,
        client: AsyncClient,
        officer_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test that officers cannot access audit logs (admin only)."""
        log.info("--- Running: test_list_audit_logs_officer_forbidden ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            headers=officer_token_headers,
        )

        # Officer should be forbidden from admin endpoints
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        log.info("✅ Officer access rejected as expected (admin only)")

    # Ca cũ ``test_list_audit_logs_manager_allowed`` (Quản lý đọc được danh sách — 200) đã GỠ cùng gói "Nhật ký thao tác chỉ
    # Quản trị viên": nó khoá thiết kế CŨ. Thay bằng K-NK-2 cuối tệp (Quản lý có / chưa gán đơn vị ⇒ 403 cả ba route).


# ============================================================================
# TEST: Audit Log Entry Structure
# ============================================================================


class TestAuditLogEntryStructure:
    """Tests for audit log entry response structure."""

    @pytest.mark.asyncio
    async def test_entry_has_all_fields(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test that audit log entries have all expected fields."""
        log.info("--- Running: test_entry_has_all_fields ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            headers=admin_token_headers,
        )

        assert response.status_code == 200
        data = response.json()

        assert len(data["items"]) > 0
        entry = data["items"][0]

        # Required fields
        assert "id" in entry
        assert "entity_type" in entry
        assert "entity_id" in entry
        assert "action" in entry
        assert "created_at" in entry

        # Optional fields (can be None)
        assert "actor" in entry
        assert "field_name" in entry
        assert "old_value" in entry
        assert "new_value" in entry
        assert "changes" in entry
        assert "reason" in entry
        assert "source" in entry
        log.info("✅ Audit log entry has all expected fields")

    @pytest.mark.asyncio
    async def test_entry_with_changes_field(
        self,
        client: AsyncClient,
        admin_token_headers: dict,
        seed_audit_logs: dict,
    ):
        """Test that audit log entries with changes are formatted correctly."""
        log.info("--- Running: test_entry_with_changes_field ---")

        response = await client.get(
            AdminURLs.AUDIT_LOGS,
            params={"action": "updated"},
            headers=admin_token_headers,
        )

        assert response.status_code == 200
        data = response.json()

        assert len(data["items"]) > 0
        entry = data["items"][0]

        assert entry["action"] == "updated"
        assert entry["changes"] is not None
        assert "status" in entry["changes"]
        assert entry["changes"]["status"]["old"] == "new"
        assert entry["changes"]["status"]["new"] == "contacted"
        log.info("✅ Audit log entry with changes formatted correctly")


# ============================================================================
# GÓI "NHẬT KÝ THAO TÁC CHỈ QUẢN TRỊ VIÊN" (owner Q-NK-1 = A, Q-NK-2, 10-12-2026)
# ============================================================================
# Kế hoạch ``KE-HOACH-NHAT-KY-THAY-DOI-2026-12-10.md`` §6.2 + bản 2 11-12 (S3: đếm câu SQL CHẠM ``entity_audit_log``, không đếm
# mọi câu — bước xác thực phiên vẫn chạy SQL và điều đó hợp lệ; S4: K-NK-5 ghim theo HÀM). Bất biến:
#   I2 — người không phải Admin nhận 403 ``PERMISSION_DENIED`` trên cả ba route; không câu SQL nào chạm bảng sổ trong request
#        ấy; thân phản hồi không mang giá trị trong sổ (K-NK-2; đối chứng K-NK-3);
#   I3 — Admin vẫn đọc được cả ba route (K-NK-3 + các ca Admin cũ phía trên);
#   I5 — ngoài các hàm đã biết, không mã nào trong ``app/`` đọc bảng (K-NK-5).
# Khoá cổng tĩnh theo tiền tố URL (K-NK-1) và bảng cấm menu (K-NK-4): ``tests/unit/test_menu_dong_bo_quyen_catalog.py``.

#: Bảng sổ — đúng tên ``__tablename__`` của ``EntityAuditLog``; câu SQL chứa tên này = câu CHẠM sổ.
BANG_SO = "entity_audit_log"
#: Chuỗi mốc gieo vào MỘT hàng sổ (giá trị giả, không dữ liệu thật). Thấy mốc ở thân phản hồi nào ⇒ hàng ấy đã bị đọc ra.
MOC_GIA_TRI_CU = "NK-MOC-777001"  # old_value
MOC_GIA_TRI_MOI = "NK-MOC-777002"  # new_value
MOC_THAY_DOI_CU = "NK-MOC-777003"  # changes.<trường>.old
MOC_THAY_DOI_MOI = "NK-MOC-777004"  # changes.<trường>.new
MOC_LY_DO = "NK-MOC-777005"  # reason
#: entity_type cũng là mốc ⇒ thân route THỐNG KÊ (đếm theo loại) mang mốc khi bị đọc — không thì phép "thân không mang mốc"
#: của route ấy xanh rỗng (thống kê không trả giá trị).
MOC_LOAI = "NK-MOC-777006"
MOI_MOC = (MOC_GIA_TRI_CU, MOC_GIA_TRI_MOI, MOC_THAY_DOI_CU, MOC_THAY_DOI_MOI, MOC_LY_DO, MOC_LOAI)
ID_THUC_THE_MOC = 777001

#: Sáu danh tính KHÔNG phải Admin (kế hoạch §6.2 K-NK-2): ``(dữ liệu người dùng, vai Casbin, có gán đơn vị)``. Tên đăng nhập /
#: thư điện tử giả (``@example.com``).
DANH_TINH_KHONG_ADMIN = {
    "quan_ly_co_don_vi": (TestUsers.MANAGER, "role:manager", True),
    "quan_ly_chua_gan_don_vi": (TestUsers.MANAGER, "role:manager", False),
    "can_bo": (TestUsers.OFFICER, "role:officer", True),
    "ke_toan": (
        {
            "username": "nk_ke_toan",
            "email": "nk_ke_toan@example.com",
            "password": "NkKeToanSo!2026a",
            "role": "accountant",
            "status": "active",
        },
        "role:accountant",
        True,
    ),
    "ctv": (
        {
            "username": "nk_ctv",
            "email": "nk_ctv@example.com",
            "password": "NkCtvSoNhatKy!2026a",
            "role": "collaborator",
            "status": "active",
        },
        "role:collaborator",
        False,
    ),
    "nguoi_dung": (TestUsers.REGULAR, "role:user", False),
}

#: Ba route đọc sổ (đường dựng từ hằng URL của bộ test, trỏ đúng hàng mốc ở route lịch sử theo thực thể).
BA_ROUTE_SO = {
    "danh_sach": lambda: AdminURLs.AUDIT_LOGS,
    "lich_su_thuc_the": lambda: AdminURLs.AUDIT_LOGS_ENTITY(MOC_LOAI, ID_THUC_THE_MOC),
    "thong_ke": lambda: AdminURLs.AUDIT_LOGS_SUMMARY,
}


@pytest_asyncio.fixture(scope="function")
async def hang_so_moc(setup_test_database):
    """MỘT hàng sổ mang chuỗi mốc ở ``old_value`` / ``new_value`` / ``changes`` / ``reason`` / ``entity_type``. Trả ``id``."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            hang = models.EntityAuditLog(
                entity_type=MOC_LOAI,
                entity_id=ID_THUC_THE_MOC,
                action="updated",
                actor_user_id=None,
                field_name="ghi_chu",
                old_value={"ghi_chu": MOC_GIA_TRI_CU},
                new_value={"ghi_chu": MOC_GIA_TRI_MOI},
                changes={"ghi_chu": {"old": MOC_THAY_DOI_CU, "new": MOC_THAY_DOI_MOI}},
                reason=MOC_LY_DO,
                source="api",
                created_at=datetime(2026, 12, 1, 3, 0, 0, tzinfo=timezone.utc),
            )
            session.add(hang)
            await session.flush()
            hang_id = hang.id
    return hang_id


async def _goi_va_dem_cau_cham_so(goi):
    """Chạy ``goi`` (MỘT request) và trả ``(phản hồi, [câu SQL chạm bảng sổ])`` — nghe ``before_cursor_execute`` trên engine
    của ỨNG DỤNG (khuôn ``tests/api/gd1b_lo_tro_giup.py``, ``test_council_decision_giay_va_vet_api.py`` C11). Chỉ đếm câu có tên
    bảng sổ: câu xác thực phiên (bảng ``user`` …) không tính (bản 2 S3)."""
    cau = []

    def nghe(conn, cursor, statement, parameters, context, executemany):
        if BANG_SO in statement.lower():
            cau.append(statement)

    event.listen(csdl.engine.sync_engine, "before_cursor_execute", nghe)
    try:
        r = await goi()
    finally:
        event.remove(csdl.engine.sync_engine, "before_cursor_execute", nghe)
    return r, cau


# ── K-NK-2 (I2) — 6 danh tính không phải Admin × 3 route: từ chối TRƯỚC mọi lần đọc sổ ──────────────────────────────────────
# Mỗi ca: 403 + ``error_code == PERMISSION_DENIED`` + thân không mang chuỗi mốc + 0 câu SQL chạm ``entity_audit_log``. Phép đếm
# câu bắt kiểu "đọc rồi mới trả đúng 403" (V-NK-4) mà phép so mã / thân không thấy. Xoá cookie NGAY sau đăng nhập: ``client``
# dùng chung một hũ cookie và ứng dụng lấy cookie ``access_token`` TRƯỚC tiêu đề (bẫy ghi ở ``test_menu_dong_bo_quyen_api.py``
# ``_dang_nhap``) — không xoá thì request đi bằng vai đăng nhập cuối, không phải vai của tiêu đề.
@pytest.mark.asyncio
@pytest.mark.parametrize("ten_route", list(BA_ROUTE_SO))
@pytest.mark.parametrize("danh_tinh", list(DANH_TINH_KHONG_ADMIN))
async def test_k_nk_2_khong_phai_admin_bi_tu_choi_truoc_moi_lan_doc_so(
    client: AsyncClient,
    seed_lead_dependencies: dict,
    hang_so_moc: int,
    danh_tinh: str,
    ten_route: str,
):
    du_lieu, vai_casbin, co_don_vi = DANH_TINH_KHONG_ADMIN[danh_tinh]
    nguoi = await _create_user_and_role(
        du_lieu, vai_casbin, unit_id=seed_lead_dependencies["unit_id"] if co_don_vi else None
    )
    h = await _get_token_headers(client, nguoi)
    client.cookies.clear()

    r, cau = await _goi_va_dem_cau_cham_so(lambda: client.get(BA_ROUTE_SO[ten_route](), headers=h))

    assert r.status_code == 403, (danh_tinh, ten_route, r.status_code, r.text)
    assert r.json().get("error_code") == "PERMISSION_DENIED", (danh_tinh, ten_route, r.text)
    lo = [m for m in MOI_MOC if m in r.text]
    assert lo == [], ("thân 403 mang chuỗi mốc của sổ", danh_tinh, ten_route, lo)
    assert cau == [], ("đã CHẠM bảng sổ trước khi từ chối", danh_tinh, ten_route, cau)


# ── K-NK-3 (I3 + đối chứng của K-NK-2) — Admin, cùng hàng mốc ─────────────────────────────────────────────────────────────
# Danh sách (lọc ``entity_id`` của hàng mốc) và lịch sử theo thực thể mang ĐỦ sáu mốc; thống kê 200, tổng ≥ 1, đếm đúng 1 hàng
# loại mốc; phép đếm câu THẤY ≥ 1 câu chạm bảng ở mỗi route. Đỏ ở đây = bộ nghe mù hoặc mốc không tới được thân ⇒ "0 câu" /
# "không mốc" của K-NK-2 vô nghĩa.
@pytest.mark.asyncio
async def test_k_nk_3_doi_chung_admin_doc_du_ba_route_va_phep_dem_thay_cau_cham_so(
    client: AsyncClient,
    admin_token_headers: dict,
    hang_so_moc: int,
):
    r_ds, cau_ds = await _goi_va_dem_cau_cham_so(
        lambda: client.get(AdminURLs.AUDIT_LOGS, params={"entity_id": ID_THUC_THE_MOC}, headers=admin_token_headers)
    )
    assert r_ds.status_code == 200, r_ds.text
    assert [i["id"] for i in r_ds.json()["items"]] == [hang_so_moc], r_ds.text
    assert [m for m in MOI_MOC if m not in r_ds.text] == [], ("danh sách thiếu mốc", r_ds.text)
    assert len(cau_ds) >= 1, "phép đo không hợp lệ: bộ nghe không thấy câu nào chạm bảng sổ (danh sách)"

    r_tt, cau_tt = await _goi_va_dem_cau_cham_so(
        lambda: client.get(BA_ROUTE_SO["lich_su_thuc_the"](), headers=admin_token_headers)
    )
    assert r_tt.status_code == 200, r_tt.text
    assert [m for m in MOI_MOC if m not in r_tt.text] == [], ("lịch sử theo thực thể thiếu mốc", r_tt.text)
    assert len(cau_tt) >= 1, "phép đo không hợp lệ: bộ nghe không thấy câu nào chạm bảng sổ (lịch sử theo thực thể)"

    r_tk, cau_tk = await _goi_va_dem_cau_cham_so(
        lambda: client.get(AdminURLs.AUDIT_LOGS_SUMMARY, headers=admin_token_headers)
    )
    assert r_tk.status_code == 200, r_tk.text
    tk = r_tk.json()
    assert tk["total"] >= 1 and tk["by_entity_type"].get(MOC_LOAI) == 1, r_tk.text
    assert len(cau_tk) >= 1, "phép đo không hợp lệ: bộ nghe không thấy câu nào chạm bảng sổ (thống kê)"


# ── K-NK-5 (I5) — nơi ĐỌC bảng sổ trong ``app/`` ghim theo (tệp, hàm bao ngoài) — bản 2 S4 ───────────────────────────────────
# Quét AST (KHÔNG quét theo dòng: lệnh nhiều dòng — V-NK-8). Một lần đọc =
#   (a) lời gọi có tên trong ``HAM_DOC_SO`` mà một đối số (kể cả lồng: ``func.count(models.EntityAuditLog.id)``) tham chiếu tên
#       ``EntityAuditLog`` (``EntityAuditLog`` / ``models.EntityAuditLog`` / ``models.EntityAuditLog.<cột>``); hoặc
#   (b) hằng chuỗi (kể cả mẩu của f-string) khớp ``FROM`` / ``JOIN`` + tên bảng (có thể kèm lược đồ / nháy kép).
# Nơi đọc = tên đủ của hàm / lớp bao ngoài (``Lop.ham``); ngoài mọi hàm ⇒ ``<module>``, và nếu nằm trong một phép gán ở mức
# module ⇒ ``<module>:<tên biến>`` (công cụ dòng lệnh ``audit_lead_fraud_signals`` khai SQL thô thành HẰNG mức module rồi hàm
# ``audit()`` chỉ chạy theo tên — đo lúc viết mã [ĐO-MÃ], bản 2 S4 ghi "hiện không có" lần đọc mức module là chưa đúng). Tập
# nơi đọc phải BẰNG tập kỳ vọng: nơi đọc MỚI — kể cả một hàm mới ngay trong tệp đã có (V-NK-12) — ⇒ đỏ cho tới khi phân loại;
# nơi kỳ vọng vắng (bộ quét mù / mã dời) ⇒ đỏ. Giới hạn: SQL dựng ĐỘNG từ tên bảng (vd ``user_deletion_policy.USER_REFERENCES``
# đếm hàng theo ``actor_user_id`` khi xoá người dùng) và quan hệ ORM trỏ tới lớp sổ không thuộc phép quét; mã ngoài ``app/``
# (``scripts/``, ``tests/``) cũng không.
GOC_APP = Path(__file__).resolve().parents[2] / "app"
TEN_LOP_SO = "EntityAuditLog"
#: Tên lời gọi biến một đối số tham chiếu lớp sổ thành lần ĐỌC (``select`` / ``Session.get`` / ``Query`` và các phép nối, chọn
#: cột của câu chọn). Hàm dựng hàng (``models.EntityAuditLog(...)``) và ``db.add`` là GHI — không thuộc tập.
HAM_DOC_SO = frozenset(
    {
        "select",
        "get",
        "get_one",
        "query",
        "select_from",
        "join",
        "outerjoin",
        "exists",
        "aliased",
        "returning",
        "with_only_columns",
        "add_columns",
    }
)
KHUON_SQL_DOC_SO = re.compile(r'(?i)\b(?:from|join)\s+(?:"?\w+"?\.)?"?entity_audit_log\b')
#: Nơi đọc kỳ vọng (tệp tính từ ``app/``, nơi đọc). Thêm một nơi = quyết định phân quyền: ghi lý do ở PR.
NOI_DOC_SO_KY_VONG = frozenset(
    {
        # Ba route ``/api/admin/audit-logs*`` — chỉ Admin (K-NK-1, K-NK-2).
        ("routers/admin/audit_logs.py", "list_audit_logs"),
        ("routers/admin/audit_logs.py", "get_entity_audit_history"),
        ("routers/admin/audit_logs.py", "get_audit_summary"),
        # ``GET /api/leads/{id}/audit-logs`` — lịch sử MỘT lead trong phạm vi IDOR (``get_lead_for_user``).
        ("routers/leads.py", "get_lead_audit_logs"),
        # ``GET /api/admin/kpi-planning/plans/{id}/history`` — chỉ dòng ``KpiPlan``, trong phạm vi IDOR
        # (``get_kpi_plan_with_deleted_for_user``): Quản trị, và Quản lý đúng đơn vị. Kế hoạch đơn vị kèm kế hoạch cán bộ
        # cùng đơn vị, cùng năm. Không trả địa chỉ mạng, trình duyệt.
        ("repositories/kpi_planning_repository.py", "KpiPlanningRepository.list_history"),
        # Công cụ dòng lệnh chỉ chạy từ shell máy chủ (SĐT đã che khi in) — bốn hằng SQL thô mức module.
        ("scripts/audit_lead_fraud_signals.py", "<module>:_V1_SQL"),
        ("scripts/audit_lead_fraud_signals.py", "<module>:_V2_FREQ_SQL"),
        ("scripts/audit_lead_fraud_signals.py", "<module>:_V2_FANIN_SQL"),
        ("scripts/audit_lead_fraud_signals.py", "<module>:_V3_SQL"),
        # Nạp lịch sử người phụ trách: chỉ ``scripts/backfill_lead_officer_history.py`` gọi, từ shell máy chủ. Trả ra mã em, mã
        # người, giờ và số đếm, không trả nội dung dòng nhật ký. Chỗ gọi được khoá ở ``test_kpi_history_backfill_script.py``.
        ("repositories/kpi_history_backfill_repository.py", "<module>:HISTORY_SQL"),
        ("repositories/kpi_history_backfill_repository.py", "<module>:APPSHEET_CHECK_SQL"),
        ("repositories/kpi_history_backfill_repository.py", "<module>:MARK_COUNTS_SQL"),
    }
)


def _tham_chieu_lop_so(nut: ast.AST) -> bool:
    for con in ast.walk(nut):
        if isinstance(con, ast.Name) and con.id == TEN_LOP_SO:
            return True
        if isinstance(con, ast.Attribute) and con.attr == TEN_LOP_SO:
            return True
    return False


def _ten_loi_goi(nut: ast.Call):
    if isinstance(nut.func, ast.Name):
        return nut.func.id
    if isinstance(nut.func, ast.Attribute):
        return nut.func.attr
    return None


class _QuetDocSo(ast.NodeVisitor):
    """Ghi tên nơi đọc (hàm / lớp bao ngoài, hoặc ``<module>[:biến]``) của MỖI lần đọc bảng sổ trong một cây AST."""

    def __init__(self):
        self.pham_vi: list = []
        self.bien_module = None
        self.noi_doc: list = []

    def _ten_noi(self) -> str:
        if self.pham_vi:
            return ".".join(self.pham_vi)
        return "<module>:%s" % self.bien_module if self.bien_module else "<module>"

    def _vao_pham_vi(self, nut):
        self.pham_vi.append(nut.name)
        self.generic_visit(nut)
        self.pham_vi.pop()

    visit_FunctionDef = _vao_pham_vi
    visit_AsyncFunctionDef = _vao_pham_vi
    visit_ClassDef = _vao_pham_vi

    def _gan_muc_module(self, nut, dich):
        if self.pham_vi:
            self.generic_visit(nut)
            return
        ten = sorted({c.id for d in dich for c in ast.walk(d) if isinstance(c, ast.Name)})
        self.bien_module = ",".join(ten) or None
        self.generic_visit(nut)
        self.bien_module = None

    def visit_Assign(self, nut):
        self._gan_muc_module(nut, nut.targets)

    def visit_AnnAssign(self, nut):
        self._gan_muc_module(nut, [nut.target])

    def visit_AugAssign(self, nut):
        self._gan_muc_module(nut, [nut.target])

    def visit_Call(self, nut):
        doi_so = list(nut.args) + [k.value for k in nut.keywords]
        if _ten_loi_goi(nut) in HAM_DOC_SO and any(_tham_chieu_lop_so(a) for a in doi_so):
            self.noi_doc.append(self._ten_noi())
        self.generic_visit(nut)

    def visit_Constant(self, nut):
        if isinstance(nut.value, str) and KHUON_SQL_DOC_SO.search(nut.value):
            self.noi_doc.append(self._ten_noi())


def _noi_doc_trong_nguon(nguon) -> list:
    q = _QuetDocSo()
    q.visit(ast.parse(nguon))
    return q.noi_doc


def _quet_noi_doc_so(goc: Path) -> dict:
    """``{(tệp tính từ goc, nơi đọc): số lần đọc}`` cho mọi ``.py`` dưới ``goc`` (đọc BYTE: ``ast`` tự xử lý BOM / khai mã)."""
    noi: dict = {}
    for tep in sorted(goc.rglob("*.py")):
        if "__pycache__" in tep.parts:
            continue
        for ten in _noi_doc_trong_nguon(tep.read_bytes()):
            khoa = (tep.relative_to(goc).as_posix(), ten)
            noi[khoa] = noi.get(khoa, 0) + 1
    return noi


#: Neo cho chính bộ quét: ba dạng đọc KHÔNG có mặt trong cây thật hôm nay (chọn nhiều dòng trong hàm, SQL thô trong phương thức
#: của lớp, SQL thô thành hằng mức module) phải được thấy, đúng tên nơi đọc. Dựng mã giả, không đọc tệp nào.
MAU_NEO_BO_QUET = """
async def doc_nhieu_dong(db):
    return await db.execute(
        select(
            models.EntityAuditLog.changes,
        )
    )


class KhoGia:
    def doc_tho(self):
        return text('SELECT 1 FROM public."entity_audit_log" a')


_SQL_GIA = text("select a.id from lead l join entity_audit_log a on true")
db.add(models.EntityAuditLog(entity_type="x", entity_id=1, action="created"))
"""


def test_k_nk_5_chi_cac_noi_da_biet_doc_so_nhat_ky_ghim_theo_ham():
    # Neo bộ quét (không mù với lệnh nhiều dòng / SQL thô; không nhầm GHI là đọc).
    assert sorted(_noi_doc_trong_nguon(MAU_NEO_BO_QUET)) == ["<module>:_SQL_GIA", "KhoGia.doc_tho", "doc_nhieu_dong"]
    so_tep = sum(1 for t in GOC_APP.rglob("*.py") if "__pycache__" not in t.parts)
    assert so_tep >= 100, "phép quét hỏng: chỉ thấy %d tệp .py dưới %s" % (so_tep, GOC_APP)

    thay = set(_quet_noi_doc_so(GOC_APP))
    assert thay == NOI_DOC_SO_KY_VONG, {
        "thua (nơi đọc sổ MỚI — phân loại trước khi gộp)": sorted(thay - NOI_DOC_SO_KY_VONG),
        "thieu (bộ quét mù hoặc nơi đọc đã dời)": sorted(NOI_DOC_SO_KY_VONG - thay),
    }
