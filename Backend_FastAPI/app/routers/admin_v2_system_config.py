# app/routers/admin_v2_system_config.py
"""Admin v2 — system_config CRUD endpoints (#184 Wave 1 PR-1D /
phase1_13).

Closes B4 P0 blocker — exposes the runtime config table to admin
via HTTP. Mirrors the T0-5 admin_v2_casbin pattern: ``/api/v2/admin``
prefix, ``Depends(require_admin)``, ``ADMIN_WRITE`` rate limit on
write, structlog audit.

Endpoints
---------
* ``GET /api/v2/admin/system-config`` — list all config rows.
* ``GET /api/v2/admin/system-config/menu-access`` — API quyền của mục menu.
* ``GET /api/v2/admin/system-config/{key}`` — single row.
* ``PATCH /api/v2/admin/system-config/{key}`` — mutate.

Gói "Tham số hệ thống chỉ Admin đọc" (owner Q-SC-1 = C, 10-12-2026): CẢ BỐN route dùng ``Depends(require_admin)``. Cổng
chạy TRƯỚC thân hàm ⇒ với phiên hợp lệ, người không phải Admin nhận CÙNG 403 ``PERMISSION_DENIED`` trước mọi lần đọc
``system_config`` (``list_all`` / ``get_by_key``), bất kể khoá có hay không, năm hiện hành đúng / vắng / hỏng. Tầng chủ sở
hữu của bất biến: ``deps.require_admin`` qua ``Depends`` ở đây; khoá tĩnh B4b
(``tests/unit/test_menu_dong_bo_quyen_catalog.py``) canh mọi route dưới tiền tố này. Mã NỘI BỘ của máy chủ vẫn đọc bảng qua
``SystemConfigService`` (không đi qua route) — đúng thiết kế.

Giới hạn (NỢ N4, có điều kiện): PATCH ghi giá trị THẬT vào nhật ký hoạt động (``changes.value_set``) và
``GET /api/admin/activity-logs`` trả lại nguyên ``changes`` cho vai nào có quyền nhật ký (mẫu kiểm toán, gói "Xem Báo cáo")
— đo 10-12: chỉ Admin. Khoá nhạy cảm (bí mật, token) KHÔNG được lưu ở ``system_config``; dùng biến môi trường / bí mật mã hoá.
"""
from datetime import datetime, timezone

import structlog
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, models
from app.core.deps import get_current_active_user, require_admin
from app.core.rate_limits import RateLimits, limiter
from app.schemas.navigation import MenuItemAccess
from app.schemas.system_config import (
    SystemConfigListResponse,
    SystemConfigResponse,
    SystemConfigUpdate,
)
from app.services import activity_service
from app.services.system_config_service import SystemConfigService


log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/v2/admin/system-config",
    tags=["Admin v2 - System Config"],
)


@router.get("", response_model=SystemConfigListResponse)
async def list_system_config(
    db: AsyncSession = Depends(database.get_db),
    _user: models.User = Depends(require_admin),
):
    """List all config rows ordered by key — chỉ Admin.

    Không còn trang nào ngoài chính trang "Tham số hệ thống" gọi đường này (kế hoạch 10-12 §2.1): "Bảng chỉ tiêu năm" lấy năm
    qua API quyền riêng (``GET /api/admission-config/quota-table-access``); đường này chưa bao giờ phục vụ luồng ẩn danh.
    """
    service = SystemConfigService(db)
    rows = await service.list_all()
    return SystemConfigListResponse(
        total=len(rows),
        items=[SystemConfigResponse.model_validate(r) for r in rows],
    )


# Menu một nguồn L3a (C3, owner Q-L3-1 09-12): API QUYỀN của mục "Tham số hệ thống" — CHỈ Admin, CÙNG cổng với hai API đọc
# dữ liệu (gói "chỉ Admin đọc", 10-12). Khai TRƯỚC ``/{key}`` (Starlette khớp theo thứ tự khai — ca K-L3a-9); hệ quả: một
# khoá cấu hình tên đúng ``menu-access`` không đọc được qua ``GET /{key}`` (khoá thật dùng gạch dưới).
@router.get("/menu-access", response_model=MenuItemAccess)
@limiter.limit(RateLimits.ADMIN_READ)
async def get_system_config_menu_access(
    request: Request,
    _user: models.User = Depends(require_admin),
) -> MenuItemAccess:
    return MenuItemAccess(academic_year=None)


@router.get("/export", response_model=SystemConfigListResponse)
async def export_system_config(
    db: AsyncSession = Depends(database.get_db),
    _user: models.User = Depends(get_current_active_user),
):
    rows = await SystemConfigService(db).list_all()
    return SystemConfigListResponse(
        total=len(rows),
        items=[SystemConfigResponse.model_validate(r) for r in rows],
    )


@router.get("/{key}", response_model=SystemConfigResponse)
async def get_system_config(
    key: str,
    db: AsyncSession = Depends(database.get_db),
    _user: models.User = Depends(require_admin),
):
    """Fetch a single config row by key — chỉ Admin. 404 when key absent (chỉ Admin thấy được 404: cổng chạy trước
    ``get_by_key`` nên người không phải Admin nhận 403 dù khoá có hay vắng — không lộ khoá nào tồn tại)."""
    service = SystemConfigService(db)
    row = await service.get_by_key(key)
    return SystemConfigResponse.model_validate(row)


@limiter.limit(RateLimits.ADMIN_WRITE)
@router.patch("/{key}", response_model=SystemConfigResponse)
async def patch_system_config(
    request: Request,
    key: str,
    payload: SystemConfigUpdate,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = Depends(require_admin),
):
    """Admin-only update.

    Lớp phụ (phòng thủ chiều sâu): dịch vụ ném ``BusinessRuleViolation`` nếu người không phải Admin lọt tới đây — bộ xử lý
    lỗi chung trả **400** (không phải 403). Bình thường không xảy ra: ``Depends(require_admin)`` đã trả 403 trước khi
    dịch vụ chạy.
    """
    service = SystemConfigService(db)
    row, post_commit = await service.update(key, payload, current_admin)

    # Audit row — admin-write changelog beyond the system_config
    # row's own ``updated_at`` / ``updated_by_user_id`` columns.
    await activity_service.log_activity(
        db=db,
        action="system_config_update",
        resource_type="system_config",
        actor_id=current_admin.id,
        description=f"system_config updated: key='{key}'",
        changes={
            "key": key,
            "value_set": payload.value,
            "description_set": payload.description,
        },
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )

    await db.commit()
    if post_commit:
        await post_commit()

    log.info(
        "system_config_updated",
        actor_id=current_admin.id,
        key=key,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )

    return SystemConfigResponse.model_validate(row)
