# app/services/system_config_service.py
"""System Config Service (#184 Wave 1 PR-1D / phase1_13).

Admin-only mutation layer over the ``system_config`` key/value
store. Closes B4 P0 blocker.

Governance per Q10 — admin-only on PATCH. The service raises
``BusinessRuleViolation`` (not ``HTTPException``) on guard fail per
MASTER_ARCHITECTURE service-isolation rule; bộ xử lý lỗi chung trả
**400** cho lỗi này. Cổng thật của HTTP là ``require_admin`` ở router.

Đường đọc của DỊCH VỤ (``get_value`` / ``get_by_key`` / ``list_all``)
không xét vai — dành cho MÃ NỘI BỘ của máy chủ (chuyển trạng thái tư
vấn, số nguyện vọng tối đa, VietQR, vị từ "Bảng chỉ tiêu năm"…). Đọc
qua HTTP (``/api/v2/admin/system-config``) chỉ Admin (gói 10-12-2026,
cổng ở router). Sensitive keys should NOT be stored in
``system_config``; use encrypted secrets / env vars for those.
"""
from datetime import datetime, timezone
from typing import Any, Tuple

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.academic_year import ACADEMIC_YEAR_MAX, ACADEMIC_YEAR_MIN
from app.core.constants import UserRole
from app.models import User
from app.models.system_config import SystemConfig
from app.schemas.system_config import SystemConfigUpdate
from app.utils.exceptions import (
    BusinessRuleViolation,
    QuotaTableCurrentYearUnavailable,
    ResourceNotFoundError,
)

log = structlog.get_logger(__name__)

#: Khoá cấu hình "năm tuyển sinh hiện hành" (Admin đặt).
CURRENT_INTAKE_YEAR_KEY = "current_intake_year"


# Type alias for the no-op post-commit callback the service
# returns. Mirrors the convention from admission_path_service.
async def _noop_callback() -> None:
    pass


class SystemConfigService:
    """Read + admin-mutate runtime config rows."""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------
    # READ PATH — mã nội bộ (không xét vai); HTTP chỉ Admin ở router
    # ------------------------------------------------------------

    async def list_all(self) -> list[SystemConfig]:
        """List all config rows ordered by key."""
        query = select(SystemConfig).order_by(SystemConfig.key)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_by_key(self, key: str) -> SystemConfig:
        """Fetch a single config row by key.

        Raises:
            ResourceNotFoundError: key doesn't exist (404 to caller).
        """
        query = select(SystemConfig).where(SystemConfig.key == key)
        result = await self.db.execute(query)
        row = result.scalars().first()
        if row is None:
            raise ResourceNotFoundError(
                f"system_config key '{key}' không tồn tại"
            )
        return row

    async def get_value(self, key: str, default: Any = None) -> Any:
        """Convenience accessor — returns ``value`` or ``default``
        when key is absent. Used by service callers that want a
        fallback instead of a 404.
        """
        try:
            row = await self.get_by_key(key)
        except ResourceNotFoundError:
            return default
        return row.value

    # ------------------------------------------------------------
    # MUTATE PATH — admin only
    # ------------------------------------------------------------

    async def update(
        self,
        key: str,
        data: SystemConfigUpdate,
        user: User,
    ) -> Tuple[SystemConfig, Any]:
        """PATCH a single config row.

        Q10 governance — only admin can mutate. Manager / officer /
        accountant / user submitting this call get
        ``BusinessRuleViolation`` (bộ xử lý lỗi chung trả 400; router
        đã chặn 403 bằng ``require_admin`` trước khi tới đây).

        Returns ``(row, post_commit_callback)`` per service contract.
        Caller (router) commits the txn + awaits the callback.
        """
        if user.role != UserRole.ADMIN:
            raise BusinessRuleViolation(
                f"Chỉ admin được sửa system_config (key='{key}'). "
                "Manager / officer / accountant / user phải liên hệ admin."
            )

        row = await self.get_by_key(key)

        # exclude_unset semantic — only the explicitly-set keys
        # flow through. ``value`` is REQUIRED in the schema so it's
        # always present; ``description`` may be omitted to leave
        # unchanged.
        update_data = data.model_dump(exclude_unset=True)

        if "value" in update_data:
            row.value = update_data["value"]
        if "description" in update_data:
            row.description = update_data["description"]

        # Audit trail — onupdate=now() handles ``updated_at``
        # automatically; service writes the actor explicitly.
        row.updated_by_user_id = user.id
        # Belt-and-suspenders: SQLA onupdate fires on flush, but
        # explicit timestamp ensures the value is set even when
        # the caller's session config skips onupdate hooks.
        row.updated_at = datetime.now(timezone.utc)

        await self.db.flush()
        return row, _noop_callback


async def read_current_intake_year_strict(db: AsyncSession) -> int:
    """Năm tuyển sinh hiện hành, đọc CHẶT (menu L1b — kế hoạch bản 3 §2.5; owner Q-L1b-2).

    Đọc bằng ``get_by_key`` mỗi lần gọi (không đệm, không giá trị mặc định). Chỉ nhận ``type(v) is int`` trong
    ``[ACADEMIC_YEAR_MIN, ACADEMIC_YEAR_MAX]`` — so ``type`` chứ không ``isinstance`` vì ``isinstance(True, int)`` đúng.
    Mọi giá trị khác (dòng vắng, ``null``, chuỗi, số thực, ``true`` / ``false``, mảng, ngoài biên) ⇒
    ``QuotaTableCurrentYearUnavailable`` (404) + log WARNING ``quota_table_current_year_invalid`` mang ``reason`` và
    TÊN kiểu — không mang giá trị.
    """
    try:
        row = await SystemConfigService(db).get_by_key(CURRENT_INTAKE_YEAR_KEY)
    except ResourceNotFoundError:
        log.warning("quota_table_current_year_invalid", reason="missing", value_type=None)
        raise QuotaTableCurrentYearUnavailable()
    value = row.value
    if type(value) is not int:
        log.warning("quota_table_current_year_invalid", reason="wrong_type", value_type=type(value).__name__)
        raise QuotaTableCurrentYearUnavailable()
    if not ACADEMIC_YEAR_MIN <= value <= ACADEMIC_YEAR_MAX:
        log.warning("quota_table_current_year_invalid", reason="out_of_range", value_type="int")
        raise QuotaTableCurrentYearUnavailable()
    return value
