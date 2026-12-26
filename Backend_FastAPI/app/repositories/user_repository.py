# app/repositories/user_repository.py
"""
✅ PHASE 2 - WEEK 1: User Repository

User-specific data access layer.
Handles all User CRUD operations, filtering, and statistics.

Benefits:
- Centralized user query logic
- Full-text search optimization
- Testable with repository mocks
- Separates SQL from business logic
"""

from typing import Any, Collection, Dict, List, Optional, Tuple

from sqlalchemy import false, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import models
from app.core.constants import UserRole
from app.repositories.base import BaseRepository
from app.utils.text_helpers import LIKE_ESCAPE_CHAR, escape_like_pattern


def email_in_use_query(folded_email: str, *, exclude_user_id: Optional[int]):
    """Câu đọc của :meth:`UserRepository.email_in_use_by_other` (tách ra để khoá biểu thức): tài khoản có email đã gập (cột qua
    ``sql_fold_email_case`` — CÙNG biểu thức với chỉ mục ``uq_user_email_ascii_fold``) bằng ``folded_email`` (đã gập ở Python bằng
    ``fold_email_case``), trừ ``exclude_user_id``."""
    from app.utils.email_case import sql_fold_email_case

    q = select(models.User.id).where(sql_fold_email_case(models.User.email) == folded_email)
    if exclude_user_id is not None:
        q = q.where(models.User.id != exclude_user_id)
    return q.limit(1)


def user_unit_scope_clause(scope_unit_ids: Optional[List[int]]):
    """MỘT biểu thức "tài khoản thuộc phạm vi người gọi" (gói B — ``deps.resolve_user_directory_scope``) cho MỌI câu đọc tài
    khoản theo phạm vi: danh sách / ``/list`` / ``/export*`` (``_apply_user_filters``) và số đếm ``/statistics`` (R61,
    ``ActivityRepository``). ``None`` ⇒ ``None`` (toàn trường, KHÔNG lọc); ``[]`` ⇒ ``false()`` (KHÔNG khớp ai — tuyệt đối không
    phải "không lọc"); danh sách ⇒ ``User.unit_id IN (…)``."""
    if scope_unit_ids is None:
        return None
    return models.User.unit_id.in_(scope_unit_ids) if scope_unit_ids else false()


#: Loại vi phạm chỉ mục duy nhất của bảng tài khoản mà :func:`user_unique_violation_kind` trả về.
USER_UNIQUE_KIND_EMAIL = "email"
USER_UNIQUE_KIND_USERNAME = "username"


def user_unique_violation_kind(exc: BaseException) -> Optional[str]:
    """MỘT nơi đọc "lỗi CSDL này là trùng gì của tài khoản" (R39 email, R46 username): ``23505`` trên ``uq_user_email_ascii_fold``
    (gập hoa thường ASCII) HOẶC ``ix_user_email`` (giá trị thô; hai chỉ mục cùng canh email, cái nào báo trước tuỳ CSDL) ⇒
    :data:`USER_UNIQUE_KIND_EMAIL`; ``23505`` trên ``ix_user_username`` ⇒ :data:`USER_UNIQUE_KIND_USERNAME`; còn lại (SQLSTATE khác,
    chỉ mục khác) ⇒ ``None`` — người gọi để lỗi ấy nổi lên như cũ. Đọc SQLSTATE + tên ràng buộc qua ``db_error_codes``, KHÔNG đọc
    thông điệp (nó mang giá trị email / tên đăng nhập trong ``DETAIL``)."""
    from app.models.user import (
        USER_EMAIL_FOLD_UNIQUE_INDEX,
        USER_EMAIL_RAW_UNIQUE_INDEX,
        USER_USERNAME_UNIQUE_INDEX,
    )
    from app.repositories.council_decision_repository import db_error_codes

    sqlstate, constraint = db_error_codes(exc)
    if sqlstate != "23505":
        return None
    if constraint in (USER_EMAIL_FOLD_UNIQUE_INDEX, USER_EMAIL_RAW_UNIQUE_INDEX):
        return USER_UNIQUE_KIND_EMAIL
    if constraint == USER_USERNAME_UNIQUE_INDEX:
        return USER_UNIQUE_KIND_USERNAME
    return None


def is_user_email_unique_violation(exc: BaseException) -> bool:
    """R39: lỗi CSDL này có phải vi phạm chỉ mục duy nhất trên email tài khoản không (vị từ hẹp của
    :func:`user_unique_violation_kind` — KHÔNG có bản đọc thứ hai)."""
    return user_unique_violation_kind(exc) == USER_UNIQUE_KIND_EMAIL


# Whitelist of columns clients are allowed to sort by. Anything else
# (e.g. ``password_hash``, ``totp_secret_encrypted``, ``backup_codes_hashed``,
# ``active_jti``, ``search_vector``) collapses to ``id`` so an attacker
# cannot turn ``ORDER BY`` into a timing oracle for sensitive bytes.
#
# Only real columns of ``models.User`` are listed here. Note: the User
# model does NOT define ``created_at`` / ``updated_at``; legacy callers
# that pass those names hit the fallback (sort by ``id``), which matches
# the prior behaviour from ``getattr(models.User, sort_by, models.User.id)``.
# Non-sensitive profile columns (#9) are included so legit sorts still work;
# only sensitive bytes (password_hash/totp/backup_codes/active_jti/...) are
# excluded → they collapse to id.
_ALLOWED_USER_SORT_FIELDS = frozenset({
    "id",
    "username",
    "email",
    "full_name",
    "role",
    "status",
    "unit_id",
    "max_capacity",
    "total_lead_score",
    "last_assigned_at",
    "phone_number",
    "company",
    "availability_status",
    "address",
    "avatar_url",
})


def _safe_user_sort_column(sort_by: str):
    """Return the User column for ``sort_by`` if whitelisted, else id.

    Centralises the guard so every call site of ``ORDER BY <user-supplied>``
    in this repository goes through the same allowlist.
    """
    field = sort_by if sort_by in _ALLOWED_USER_SORT_FIELDS else "id"
    return getattr(models.User, field)


class UserRepository(BaseRepository[models.User]):
    """Repository for User model operations."""

    def __init__(self, db: AsyncSession):
        """
        Initialize User repository.

        Args:
            db: SQLAlchemy async session
        """
        super().__init__(db, models.User)

    async def get_filtered(
        self,
        skip: int = 0,
        limit: int = 50,
        search: Optional[str] = None,
        role: Optional[str] = None,
        status: Optional[str] = None,
        unit_id: Optional[int] = None,
        sort_by: str = "created_at",
        order: str = "desc",
    ) -> Tuple[int, List[models.User]]:
        """
        Get filtered list of users with pagination.

        Uses full-text search (search_vector) for performance.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records to return
            search: Search term for username/email/full_name
            role: Filter by role
            status: Filter by status
            unit_id: Filter by organization unit
            sort_by: Column to sort by (default: created_at)
            order: Sort order (asc/desc)

        Returns:
            Tuple of (total_count, user_list)
        """
        # Build base queries
        base_query = select(models.User)
        count_query = select(func.count(models.User.id))

        # Apply filters
        filters = []

        if role:
            filters.append(models.User.role == role)

        if status:
            filters.append(models.User.status == status)

        if unit_id is not None:
            filters.append(models.User.unit_id == unit_id)

        # Full-text search using search_vector (optimized)
        if search:
            search_term = search.strip()
            # Escape % and _ wildcards so user input matches as a literal.
            # Without this, "a%" would expand to match-anything in ilike.
            like_pattern = f"%{escape_like_pattern(search_term)}%"
            # Use PostgreSQL full-text search if search_vector exists
            # Otherwise fallback to ILIKE (slower but works)
            filters.append(
                or_(
                    models.User.search_vector.op("@@")(
                        func.plainto_tsquery("english", search_term)
                    ),
                    models.User.username.ilike(like_pattern, escape=LIKE_ESCAPE_CHAR),
                    models.User.email.ilike(like_pattern, escape=LIKE_ESCAPE_CHAR),
                    models.User.full_name.ilike(like_pattern, escape=LIKE_ESCAPE_CHAR),
                )
            )

        # Apply filters to both queries
        if filters:
            base_query = base_query.where(*filters)
            count_query = count_query.where(*filters)

        # Execute count query
        total_count_result = await self.db.execute(count_query)
        total_count = total_count_result.scalar_one_or_none() or 0

        if total_count == 0:
            return 0, []

        # Apply sorting (sort_by passes through the whitelist guard)
        sort_column = _safe_user_sort_column(sort_by)

        if order.lower() == "desc":
            users_query = base_query.order_by(sort_column.desc())
        else:
            users_query = base_query.order_by(sort_column.asc())

        # Apply eager loading and pagination
        users_query = (
            users_query.options(
                selectinload(models.User.unit),
                selectinload(models.User.current_assignment),
            )
            .offset(skip)
            .limit(limit)
        )

        # Execute query
        result = await self.db.execute(users_query)
        users = list(result.scalars().all())

        return total_count, users

    async def _resolve_unit_hierarchy(self, unit_id: int) -> List[int]:
        """Resolve unit hierarchy using recursive CTE to get all descendant IDs."""
        cte_query = text("""
            WITH RECURSIVE unit_hierarchy AS (
                SELECT id FROM organization_unit WHERE id = :unit_id
                UNION ALL
                SELECT u.id FROM organization_unit u
                JOIN unit_hierarchy uh ON u.parent_id = uh.id
            )
            SELECT id FROM unit_hierarchy
        """)
        hierarchy_result = await self.db.execute(cte_query, {"unit_id": unit_id})
        return [row[0] for row in hierarchy_result.fetchall()]

    def _apply_user_filters(
        self,
        query,
        role: Optional[str] = None,
        status: Optional[str] = None,
        unit_id: Optional[int] = None,
        unit_ids: Optional[List[int]] = None,
        search: Optional[str] = None,
        scope_unit_ids: Optional[List[int]] = None,
    ):
        """Apply standard user filters to the query.

        Hai lớp lọc đơn vị, AND với nhau:
        - ``unit_id`` / ``unit_ids``: bộ lọc DO CLIENT CHỌN (một đơn vị, hoặc đơn vị + con khi ``include_children``).
        - ``scope_unit_ids``: PHẠM VI NGƯỜI GỌI do máy chủ phân giải (``deps.resolve_user_directory_scope``). ``None`` ⇒
          toàn trường; ``[]`` ⇒ KHÔNG khớp ai (gói B: bẫy cũ ``if unit_ids:`` coi ``[]`` là "không lọc" ⇒ Quản lý không có
          đơn vị quản lý thấy cả trường).
        Cả hai đều tách ``None`` (không lọc) khỏi ``[]`` (không khớp gì).
        """
        filters = []

        scope_clause = user_unit_scope_clause(scope_unit_ids)
        if scope_clause is not None:
            filters.append(scope_clause)

        if unit_ids is not None:
            filters.append(models.User.unit_id.in_(unit_ids) if unit_ids else false())
        elif unit_id is not None:
            filters.append(models.User.unit_id == unit_id)

        if role:
            values = [v.strip() for v in role.split(",") if v.strip()]
            if values:
                filters.append(models.User.role.in_(values))

        if status:
            values = [v.strip() for v in status.split(",") if v.strip()]
            if values:
                filters.append(models.User.status.in_(values))

        if search:
            search_term = search.strip().replace(' ', ' & ')
            filters.append(
                models.User.search_vector.op('@@')(
                    func.to_tsquery('simple', search_term)
                )
            )

        if filters:
            query = query.where(*filters)
        
        return query

    async def get_users_stream_query(
        self, params: Dict[str, Any], *, scope_unit_ids: Optional[List[int]]
    ):
        """
        Get query for streaming users (CSV export).

        ✅ SPRINT 7: Added for user_service migration.
        Gói B: ``scope_unit_ids`` (bắt buộc, không mặc định) = phạm vi người gọi — CÙNG bộ lọc với danh sách phân trang.
        """
        # Optimized eager loading for CSV (only unit is typically needed)
        query = select(self.model).options(
            selectinload(models.User.unit)
        )

        unit_id = None
        if "unit_id" in params and params["unit_id"]:
            try:
                unit_id = int(params["unit_id"])
            except ValueError:
                pass

        include_children = str(params.get("include_children", "")).lower() == "true"
        
        unit_ids = None
        if unit_id and include_children:
            unit_ids = await self._resolve_unit_hierarchy(unit_id)

        return self._apply_user_filters(
            query,
            role=params.get("role"),
            status=params.get("status"),
            unit_id=unit_id,
            unit_ids=unit_ids,
            search=params.get("search"),
            scope_unit_ids=scope_unit_ids,
        )

    async def search_with_hierarchy(
        self,
        skip: int = 0,
        limit: int = 100,
        role: Optional[str] = None,
        status: Optional[str] = None,
        unit_id: Optional[int] = None,
        include_children: bool = False,
        search: Optional[str] = None,
        sort_by: str = "id",
        order: str = "asc",
        *,
        scope_unit_ids: Optional[List[int]],
    ) -> Tuple[int, List[models.User]]:
        """
        Get users with hierarchical unit filtering and full-text search.

        ✅ SPRINT 2: Added for user_service migration.
        ✅ SPRINT 7: Refactored to use shared filter logic.
        Gói B: ``scope_unit_ids`` (bắt buộc, không mặc định — lối gọi mới quên tham số thì ĐỔ, không âm thầm thành toàn
        trường) = phạm vi người gọi; áp vào truy vấn TRƯỚC khi đếm và phân trang ⇒ ``total_count`` đếm cùng bộ lọc.
        """
        # Build base query with eager loading.
        # T-INFO-1 perf fix 2026-05-16 (QA Wave 6): dropped
        # `selectinload(User.sessions)` — list endpoint /api/admin/users
        # response shapes (UserAdminResponse, UserPickerSchema) do NOT
        # surface sessions data, but eager-load was fetching ~900 prod
        # rows per request, contributing ~1.4s of cold-path latency.
        # Detail endpoints (get_by_id, get_by_ids) still load sessions
        # vì admin profile + sessions tab cần.
        query = select(self.model).options(
            selectinload(models.User.unit),
        )
        
        unit_ids = None
        if unit_id is not None and include_children:
            unit_ids = await self._resolve_unit_hierarchy(unit_id)

        # Apply filters using helper
        query = self._apply_user_filters(
            query,
            role=role,
            status=status,
            unit_id=unit_id,
            unit_ids=unit_ids,
            search=search,
            scope_unit_ids=scope_unit_ids,
        )
        
        # Count query
        count_query = select(func.count()).select_from(query.alias())
        total_count_result = await self.db.execute(count_query)
        total_count = total_count_result.scalar_one()
        
        if total_count == 0:
            return 0, []
        
        # Apply sorting (sort_by passes through the whitelist guard)
        sort_column = _safe_user_sort_column(sort_by)
        if order.lower() == "desc":
            query = query.order_by(sort_column.desc())
        else:
            query = query.order_by(sort_column.asc())
        
        # Apply pagination
        query = query.offset(skip).limit(limit)
        
        # Execute
        result = await self.db.execute(query)
        users = list(result.scalars().all())
        
        return total_count, users

    async def get_by_username(self, username: str) -> Optional[models.User]:
        """
        Get user by username.

        Args:
            username: Username to search

        Returns:
            User instance or None
        """
        result = await self.db.execute(
            select(models.User).where(models.User.username == username)
        )
        return result.scalars().first()

    async def get_by_email(self, email: str) -> Optional[models.User]:
        """
        Get user by email address.

        Args:
            email: Email to search

        Returns:
            User instance or None
        """
        result = await self.db.execute(
            select(models.User).where(models.User.email == email)
        )
        return result.scalars().first()

    async def email_in_use_by_other(self, email: str, *, exclude_user_id: Optional[int]) -> bool:
        """R22 (Codex T8): có tài khoản KHÁC đang dùng email này không — KHÔNG phân biệt hoa thường theo MỘT quy tắc với nhánh
        "email không đổi" (R32 / W5 phụ: chỉ chữ ASCII, ``app/utils/email_case.py`` — Python ``fold_email_case`` cho vế tham số, SQL
        ``translate`` cùng bảng chữ cho cột). Không đổi dữ liệu đã lưu.

        R31 (Codex W5, owner 27-11): hàm này là cổng của MỌI đường TẠO / ĐỔI email tài khoản (``user_service.assert_email_free``,
        đăng ký công khai) nên nó LẤY KHOÁ trước khi đọc: ``pg_advisory_xact_lock(USER_EMAIL_NS, hashtext(khoá email))`` — khoá
        GIAO DỊCH, giữ tới commit / rollback của người gọi (router commit SAU khi ghi tài khoản). Không khoá thì hai giao dịch
        ``Alice@`` / ``alice@`` cùng đọc "chưa ai dùng" rồi cùng ghi (chỉ mục ``ix_user_email`` phân biệt hoa thường không chặn).
        Có khoá: người sau CHỜ người trước commit, rồi câu đọc (READ COMMITTED — ảnh chụp mới của câu) thấy dòng vừa ghi ⇒ True.
        Gọi lại trong cùng giao dịch (router rồi ``update_user``) chỉ chồng khoá đã giữ. Chỉ gọi trên đường GHI.

        R39 (owner 28-11): chỉ mục duy nhất ``uq_user_email_ascii_fold`` (model + migration ``emailfold20261128``) dựng trên CHÍNH
        biểu thức của câu đọc dưới đây (:func:`email_in_use_query` — ``app.utils.email_case.sql_fold_email_case``) ⇒ hai tài khoản chỉ
        khác hoa thường ASCII không còn tồn tại được; đường nào lọt khoá (script, SQL tay) thì CSDL từ chối (``23505``) và người ghi
        đổi thành 409 (:func:`is_user_email_unique_violation`). CỐ Ý không đổi ``get_by_email`` (đăng nhập / quên mật khẩu — tra cứu
        chính xác)."""
        from app.core.advisory_lock_keys import USER_EMAIL_NS
        from app.utils.email_case import fold_email_case

        key = fold_email_case(email)
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:ns AS integer), hashtext(CAST(:k AS text)))"),
            {"ns": USER_EMAIL_NS, "k": key},
        )
        return (await self.db.execute(email_in_use_query(key, exclude_user_id=exclude_user_id))).first() is not None

    async def get_by_active_jti(self, jti: str) -> Optional[models.User]:
        """
        Get user by active JWT ID (for token validation).

        Args:
            jti: JWT ID to search

        Returns:
            User instance or None
        """
        result = await self.db.execute(
            select(models.User).where(models.User.active_jti == jti)
        )
        return result.scalars().first()

    async def count_active_admins_for_update(self) -> int:
        """
        Count active admin users while holding row-level locks on each.

        Used as the safety guard against deleting the last active admin.
        The ``SELECT ... FOR UPDATE`` clause locks every active-admin row
        for the duration of the current transaction, so two concurrent
        delete-admin transactions serialize on the lock instead of both
        observing ``count == 2`` and ending up with zero admins.

        Concurrency contract:
            - Caller MUST be inside an open transaction; the row locks
              are released on commit/rollback.
            - The row holding the user being deleted is included in the
              lock set, which is correct: it prevents another transaction
              from racing on the same row.

        Returns:
            Number of users with role="admin" and status="active".
        """
        stmt = (
            select(models.User.id)
            .where(
                models.User.role == UserRole.ADMIN,
                models.User.status == "active",
            )
            .with_for_update()
        )
        result = await self.db.execute(stmt)
        return len(result.scalars().all())

    async def get_statistics(self) -> Dict[str, int]:
        """
        Get user statistics.

        Returns:
            Dictionary with user counts by status
        """
        # Total users
        total_result = await self.db.execute(
            select(func.count(models.User.id))
        )
        total_users = total_result.scalar_one_or_none() or 0

        # Active users
        active_result = await self.db.execute(
            select(func.count(models.User.id))
            .where(models.User.status == "active")
        )
        active_users = active_result.scalar_one_or_none() or 0

        # Pending users
        pending_result = await self.db.execute(
            select(func.count(models.User.id))
            .where(models.User.status == "pending")
        )
        pending_users = pending_result.scalar_one_or_none() or 0

        # Banned users
        banned_result = await self.db.execute(
            select(func.count(models.User.id))
            .where(models.User.status == "banned")
        )
        banned_users = banned_result.scalar_one_or_none() or 0

        return {
            "total_users": total_users,
            "active_users": active_users,
            "pending_users": pending_users,
            "banned_users": banned_users,
        }

    async def get_recent_statistics(self, days: int = 7) -> Dict[str, int]:
        """
        Get statistics for recent activity.

        Args:
            days: Number of days to look back

        Returns:
            Dictionary with recent user counts
        """
        from datetime import datetime, timedelta, timezone

        cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)

        # New users in last N days
        new_users_result = await self.db.execute(
            select(func.count(models.User.id))
            .where(models.User.id.isnot(None))
            .where(
                text("created_at >= :cutoff").bindparams(cutoff=cutoff_date)
            )
        )
        new_users = new_users_result.scalar_one_or_none() or 0

        return {
            f"new_users_last_{days}_days": new_users,
        }

    async def get_officers_by_availability(
        self,
        availability_status: str = "available",
        limit: int = 100
    ) -> List[models.User]:
        """
        Get officers (role=officer) by availability status.

        Args:
            availability_status: Filter by availability (available/busy/offline)
            limit: Maximum results

        Returns:
            List of officer users
        """
        result = await self.db.execute(
            select(models.User)
            .where(models.User.role == UserRole.OFFICER)
            .where(models.User.availability_status == availability_status)
            .where(models.User.status == "active")
            .order_by(models.User.last_assigned_at.asc().nullsfirst())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_officers_by_unit(
        self,
        unit_id: int,
        active_only: bool = True
    ) -> List[models.User]:
        """
        Get officers assigned to a specific unit.

        Args:
            unit_id: Organization unit ID
            active_only: Only return active users

        Returns:
            List of officer users
        """
        query = (
            select(models.User)
            .where(models.User.role == UserRole.OFFICER)
            .where(models.User.unit_id == unit_id)
        )

        if active_only:
            query = query.where(models.User.status == "active")

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def list_active_officers(
        self, unit_ids: Optional[Collection[int]] = None
    ) -> List[models.User]:
        """Cán bộ đang làm ở các đơn vị ấy. ``None``: mọi đơn vị."""
        query = select(models.User).where(
            models.User.role == UserRole.OFFICER,
            models.User.status == "active",
            models.User.unit_id.isnot(None),
        )
        if unit_ids is not None:
            query = query.where(models.User.unit_id.in_(list(unit_ids)))
        result = await self.db.execute(query.order_by(models.User.id))
        return list(result.scalars().all())

    async def count_by_role(self) -> Dict[str, int]:
        """
        Count users grouped by role.

        Returns:
            Dict mapping role to count
        """
        result = await self.db.execute(
            select(
                models.User.role,
                func.count(models.User.id).label("count")
            )
            .group_by(models.User.role)
        )
        return {row.role: row.count for row in result}

    async def count_by_unit(self) -> Dict[int, int]:
        """
        Count users grouped by unit.

        Returns:
            Dict mapping unit_id to count
        """
        result = await self.db.execute(
            select(
                models.User.unit_id,
                func.count(models.User.id).label("count")
            )
            .where(models.User.unit_id.isnot(None))
            .group_by(models.User.unit_id)
        )
        return {row.unit_id: row.count for row in result}

    async def update_availability(
        self,
        user_id: int,
        availability_status: str
    ) -> Optional[models.User]:
        """
        Update user availability status.

        Args:
            user_id: User ID
            availability_status: New availability status

        Returns:
            Updated user or None if not found
        """
        user = await self.get_by_id(user_id)
        if not user:
            return None

        user.availability_status = availability_status
        await self.db.flush()
        await self.db.refresh(user)
        return user

    async def increment_lead_score(
        self,
        user_id: int,
        score: int
    ) -> Optional[models.User]:
        """
        Increment user's total lead score.

        Args:
            user_id: User ID
            score: Score to add

        Returns:
            Updated user or None if not found
        """
        user = await self.get_by_id(user_id)
        if not user:
            return None

        user.total_lead_score += score
        await self.db.flush()
        await self.db.refresh(user)
        return user

    # =========================================================================
    # BULK METHODS (Sprint 4 Hotfix)
    # =========================================================================

    async def get_all(self) -> List[models.User]:
        """
        Get all users (for admin operations like casbin sync).
        
        ✅ SPRINT 4 HOTFIX: Added for sync_users_with_casbin refactoring.
        
        Returns:
            List of all users
        """
        query = select(models.User)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_by_ids(self, user_ids: List[int]) -> List[models.User]:
        """
        Get users by list of IDs.
        
        ✅ SPRINT 4 HOTFIX: Added for sync_users_with_casbin refactoring.
        
        Args:
            user_ids: List of user IDs
            
        Returns:
            List of users matching the IDs
        """
        if not user_ids:
            return []
        query = select(models.User).where(models.User.id.in_(user_ids))
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_by_db_role(self, role: str) -> List[models.User]:
        """
        Get users by database role field.
        
        ✅ SPRINT 6: Added for admin/roles.py migration.
        
        Args:
            role: Role name (e.g., 'admin', 'manager', 'officer', 'user')
            
        Returns:
            List of users with this role
        """
        query = select(models.User).where(models.User.role == role)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    # =========================================================================
    # PR-B lượt 4 (Codex lượt 3 điểm chặn 1): vai Casbin của người dùng đọc / ghi ở BẢNG ``casbin_rule``
    # =========================================================================
    # Enforcer trong bộ nhớ là bản RIÊNG của từng worker Gunicorn (``admin_v2_casbin.py``) — worker này có thể chưa thấy
    # thay đổi worker khác vừa ghi. Quyết vai CSDL phải dựa trên bảng ``casbin_rule`` (nguồn CHUNG), đọc trong giao dịch
    # của người gọi. Ghi qua các hàm dưới đây nằm TRONG giao dịch ấy (cùng commit / rollback với vai CSDL + thu hồi).

    async def grouping_roles(self, user_id: int) -> List[str]:
        """Các vai (cột ``v1``) của dòng ``g, user:<id>, <vai>`` trong ``casbin_rule``, id tăng. Đọc, không khoá."""
        rows = (
            await self.db.execute(
                text("SELECT v1 FROM casbin_rule WHERE ptype = 'g' AND v0 = :sub ORDER BY id"), {"sub": f"user:{user_id}"}
            )
        ).all()
        return [r[0] for r in rows]

    async def lock_grouping_rows(self, user_id: int) -> List[Tuple[int, str]]:
        """``(id, vai)`` các dòng ``g, user:<id>, <vai>`` hiện có, id tăng, KHOÁ ``FOR UPDATE`` tới hết giao dịch (lệnh xoá /
        sửa chính các dòng ấy của thao tác khác phải chờ; dòng CHÈN sau lần đọc này không bị chặn — và KHÔNG bị xoá: mọi
        lệnh xoá đi theo :meth:`delete_grouping_ids` trên đúng các id đã đọc — Codex lượt 4 PR-B, C2)."""
        rows = (
            await self.db.execute(
                text("SELECT id, v1 FROM casbin_rule WHERE ptype = 'g' AND v0 = :sub ORDER BY id FOR UPDATE"),
                {"sub": f"user:{user_id}"},
            )
        ).all()
        return [(r[0], r[1]) for r in rows]

    async def user_ids_with_grouping_role(self, role: str) -> List[int]:
        """Id người có dòng ``g, user:<id>, <role>`` trong ``casbin_rule`` (bỏ qua chủ thể không đúng dạng ``user:<số>``).
        Đọc, không khoá."""
        rows = (
            await self.db.execute(
                text("SELECT v0 FROM casbin_rule WHERE ptype = 'g' AND v1 = :role AND v0 LIKE 'user:%'"), {"role": role}
            )
        ).all()
        ids = set()
        for (v0,) in rows:
            try:
                ids.add(int(v0.split(":", 1)[1]))
            except (ValueError, IndexError):
                continue
        return sorted(ids)

    async def delete_grouping_ids(self, row_ids: List[int]) -> int:
        """Xoá ĐÚNG các dòng ``casbin_rule`` (``g``) theo id — những dòng đã đọc + khoá bằng :meth:`lock_grouping_rows` — trong
        giao dịch hiện hành. Không xoá theo cặp (người, vai): một dòng cùng cặp chèn + commit SAU lần đọc là thao tác đến
        sau, phải còn. Trả số dòng đã xoá."""
        if not row_ids:
            return 0
        r = await self.db.execute(
            text("DELETE FROM casbin_rule WHERE ptype = 'g' AND id = ANY(:ids)"), {"ids": list(row_ids)}
        )
        return r.rowcount or 0

    async def delete_subject_rules(self, user_ids: List[int]) -> List[Tuple[str, str, str]]:
        """Nợ 59 (gói B lượt 2): xoá MỌI dòng ``casbin_rule`` có chủ thể ``user:<id>`` (``g`` — vai; ``p`` — quyền trực tiếp,
        nếu có) của các tài khoản SẮP BỊ XOÁ, TRONG giao dịch hiện hành — cùng commit / cùng rollback với câu ``DELETE "user"``.
        Không đi qua enforcer: adapter của enforcer ghi bằng PHIÊN RIÊNG (``auto_save``), gỡ trước commit mà router lùi thì tài
        khoản còn nhưng mất vai. Người gọi nạp lại bộ nhớ enforcer SAU commit. Trả ``(ptype, v0, v1)`` các dòng đã xoá."""
        if not user_ids:
            return []
        rows = (
            await self.db.execute(
                text("DELETE FROM casbin_rule WHERE v0 = ANY(:subs) RETURNING ptype, v0, v1"),
                {"subs": [f"user:{int(u)}" for u in user_ids]},
            )
        ).all()
        return [(r[0], r[1], r[2]) for r in rows]

    async def add_grouping(self, user_id: int, role: str) -> None:
        """Chèn dòng ``g, user:<id>, <role>`` trong giao dịch hiện hành."""
        await self.db.execute(
            text("INSERT INTO casbin_rule (ptype, v0, v1) VALUES ('g', :sub, :role)"),
            {"sub": f"user:{user_id}", "role": role},
        )

    # =========================================================================
    # SPRINT 5: User Service Migration Methods
    # =========================================================================

    async def get_active_assignment_by_user(
        self,
        user_id: int
    ) -> Optional[models.UserUnitAssignment]:
        """
        Get the active unit assignment for a user.
        
        ✅ SPRINT 5: Added for user_service migration.
        
        Args:
            user_id: User ID
            
        Returns:
            Active UserUnitAssignment or None
        """
        query = select(models.UserUnitAssignment).where(
            models.UserUnitAssignment.user_id == user_id,
            models.UserUnitAssignment.is_active == True
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def get_user_for_delete(self, user_id: int) -> Optional[models.User]:
        """
        Get user with all relationships loaded for cascade delete.
        
        ✅ SPRINT 5: Added for user_service migration.
        Without eager loading, SQLAlchemy lazy-loads during cascade delete,
        which fails in async mode with "greenlet_spawn has not been called".
        
        Args:
            user_id: User ID
            
        Returns:
            User with sessions, unit_assignments, notification_preference loaded
        """
        query = (
            select(models.User)
            .where(models.User.id == user_id)
            .options(
                selectinload(models.User.sessions),
                selectinload(models.User.unit_assignments),
                selectinload(models.User.notification_preference),
            )
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def get_users_by_ids_for_delete(
        self,
        user_ids: List[int]
    ) -> List[models.User]:
        """
        Get users by IDs with relationships loaded for bulk delete.
        
        ✅ SPRINT 5: Added for user_service bulk actions migration.
        
        Args:
            user_ids: List of user IDs
            
        Returns:
            List of users with cascade-delete relationships loaded
        """
        query = (
            select(models.User)
            .where(models.User.id.in_(user_ids))
            .options(
                selectinload(models.User.sessions),
                selectinload(models.User.unit_assignments),
                selectinload(models.User.notification_preference),
            )
        )
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def count_consultations_by_officers(
        self,
        officer_ids: List[int]
    ) -> Dict[int, int]:
        """
        Count consultations grouped by officer ID.
        
        ✅ SPRINT 5: Added for user_service bulk delete validation.
        
        Args:
            officer_ids: List of officer (user) IDs
            
        Returns:
            Dict mapping officer_id to consultation count
        """
        from sqlalchemy import func as sql_func
        
        query = (
            select(
                models.Consultation.officer_id,
                sql_func.count(models.Consultation.id)
            )
            .where(
                models.Consultation.officer_id.in_(officer_ids),
                models.Consultation.deleted_at.is_(None),  # Exclude soft-deleted consultations
            )
            .group_by(models.Consultation.officer_id)
        )
        result = await self.db.execute(query)
        return {row[0]: row[1] for row in result.all()}

    # =========================================================================
    # PHASE 2: Auth Refactor - Pessimistic Lock Methods
    # =========================================================================

    async def get_by_username_for_update(
        self,
        username: str
    ) -> Optional[models.User]:
        """
        Get user by username with pessimistic lock.

        ✅ PHASE 2: Added for auth refactor - refresh token flow.

        Uses SELECT ... FOR UPDATE to prevent concurrent modifications
        during token refresh operations.

        Args:
            username: Username to search and lock

        Returns:
            Locked User instance or None if not found
        """
        result = await self.db.execute(
            select(models.User)
            .where(models.User.username == username)
            .with_for_update(nowait=False)
        )
        return result.scalar_one_or_none()

    async def get_managed_unit_ids(self, user_id: int) -> List[int]:
        """
        Get list of unit IDs that a user manages.
        
        ✅ SPRINT 7: Added for deps.py refactor.
        
        Args:
            user_id: ID of the user to check
            
        Returns:
            List of unit IDs where user is an active manager
        """
        stmt = select(models.UserUnitAssignment.unit_id).where(
            models.UserUnitAssignment.user_id == user_id,
            models.UserUnitAssignment.role == UserRole.MANAGER,
            models.UserUnitAssignment.is_active == True
        )
        result = await self.db.execute(stmt)
        return [row[0] for row in result.all()]


