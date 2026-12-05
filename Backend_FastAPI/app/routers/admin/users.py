# app/routers/admin/users.py
"""
User Management Admin Router

Handles all user-related administrative operations including:
- User CRUD (create, read, update, delete)
- User export (Excel, CSV streaming)
- Bulk user operations
- Casbin synchronization (uses user_service from PHASE 1)
- Lead management (uses lead_service from PHASE 1)
- User analytics and activity logs

PHASE 2A: Extracted from monolithic admin.py (line count: ~500)
Dependencies: user_service, lead_service, activity_service (from PHASE 1)

Breaking API Changes:
- POST /api/admin/users → POST /api/admin/users (no change)
- GET /api/admin/users → GET /api/admin/users (no change)
- GET /api/admin/sync/status → GET /api/admin/users/sync/status
- POST /api/admin/sync/users → POST /api/admin/users/sync
- POST /api/admin/leads/* → POST /api/admin/users/leads/*
- GET /api/admin/activity-logs → GET /api/admin/users/activity-logs
- GET /api/admin/statistics/users → GET /api/admin/users/statistics
"""
from app.core.rate_limits import limiter, RateLimits  # ✅ Rate limiting

import io
from typing import List, Optional
from datetime import datetime, timezone

import pandas as pd
import structlog
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status as http_status,
)
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from app.utils.email_change import resolve_email_change

from sqlalchemy.ext.asyncio import AsyncSession

from app import database, models, schemas
from app.config import settings
from app.core import deps
from app.core.log_redaction import loai_loi_an_toan  # R46: loại lỗi, không chữ (không lộ email trong DETAIL / tham số)
from app.core.deps import CasbinAuth  # Phase 2.2
from app.middleware.exception_handlers import model_validation_422_response  # B0: 422 Admin tạo — một nguồn
from app.database import get_db
from app.services import activity_service, lead_service, user_service
from app.tasks import process_automatic_lead_assignment_task
from app.utils.exceptions import (
    DuplicateResourceError,
    PermissionDeniedError,
)

log = structlog.get_logger(__name__)


def _request_meta(request: Request):
    """IP / User-Agent cho nhật ký tự thu hồi quyền duyệt chéo (GĐ1b PR-B Q4) — cùng khuôn ``document_cross_review``."""
    from app.core.client_ip import get_client_ip
    from app.services.document_transition import RequestMeta

    return RequestMeta(get_client_ip(request), request.headers.get("user-agent"))


# Router definition
router = APIRouter(prefix="/users", tags=["Admin - Users"])



# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


async def log_admin_activity(
    db: AsyncSession,
    request: Request,
    action: str,
    resource_type: str,
    actor_id: Optional[int] = None,
    target_user_id: Optional[int] = None,
    resource_id: Optional[int] = None,
    description: Optional[str] = None,
    changes: Optional[dict] = None,
) -> models.UserActivityLog:
    """Trích IP/UA từ request rồi uỷ quyền cho ``activity_service``.

    Trả về **một** ``UserActivityLog``, KHÔNG phải tuple. Caller vẫn phải
    ``db.commit()`` — hàm này chỉ ``flush``.

    ⚠️ Đừng khôi phục kiểu ``Tuple[UserActivityLog, Callable]``. Contract một
    đối tượng là contract của ``activity_service.log_activity`` và đã có test
    service khoá nó; bọc lại thành tuple ở đây là dựng một callback no-op chỉ
    để chiều caller — hai nguồn chuẩn cho cùng một câu hỏi.
    """
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    return await activity_service.log_activity(
        db=db,
        action=action,
        resource_type=resource_type,
        actor_id=actor_id,
        target_user_id=target_user_id,
        resource_id=resource_id,
        description=description,
        changes=changes,
        ip_address=ip_address,
        user_agent=user_agent,
    )


# ============================================================================
# USER CRUD OPERATIONS
# ============================================================================


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post(
    "",
    status_code=http_status.HTTP_201_CREATED,
    response_model=schemas.UserAdminResponse,
)
async def create_new_user(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    username: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(...),
    role: str = Form("user"),
    status: str = Form("active"),
    unit_id: Optional[int] = Form(None),
    avatar: Optional[UploadFile] = File(None),
):
    """(Admin only) Tạo một người dùng mới, có hỗ trợ upload avatar.

    Gói B lượt 2 — R60 (owner 29-11): đơn vị của tài khoản mới do ``deps.resolve_new_user_unit`` quyết (CÙNG phạm vi với danh
    sách tài khoản) — Quản lý BẮT chọn trong số đơn vị mình quản lý (đúng một đơn vị ⇒ tự điền); Quản trị không đổi.
    """
    # Form() bypasses FastAPI's body validation, so we construct
    # AdminUserCreate manually. Surface pydantic field errors as the
    # 422 contract the rest of the admin/* tests expect — without this
    # the inline error bubbles to the generic 500 handler.
    try:
        user_in = schemas.AdminUserCreate(
            username=username,
            email=email,
            password=password,
            confirm_password=password,
            full_name=full_name,
            role=role,
            status=status,
        )
    except ValidationError as exc:
        # B0 (05-12-2026): CÙNG bộ chuẩn hoá với handler 422 chung (tầng chủ sở hữu:
        # ``middleware/exception_handlers.py``) — giữ hình dạng ``{detail, errors: [{field, message}]}``,
        # ``message`` là câu cố định theo ``type`` (``msg`` của validator có thể mang giá trị).
        from fastapi.responses import JSONResponse  # BIEN THE: bo nhanh Admin (tra msg tho nhu truoc B0)
        return JSONResponse(status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": "Validation Error", "errors": [{"field": ".".join(str(loc) for loc in err.get("loc", [])), "message": err.get("msg", "")} for err in exc.errors()]})

    # ✅ SECURITY: Prevent privilege escalation — F154 (owner 25-11 Q-A13): MỘT hàm cấp vai ``constants.role_outranks``
    # cho tạo / đặt mật khẩu / sửa / xoá, qua cổng ``deps.require_assignable_role``. Thay bảng tuyến tính viết tay cũ
    # (admin 4 > manager 3 > accountant 2 > officer 1 > user 0): theo cây kế thừa, Quản lý KHÔNG tạo được Kế toán (tách
    # nhiệm vụ); Quản trị tạo được mọi vai (trước đây không tạo thẳng được Quản trị — vẫn nâng được qua PUT). Vai lạ đã bị
    # ``AdminUserCreate.role`` (Literal) chặn ở 422 phía trên.
    deps.require_assignable_role(current_admin, user_in.role)
    # R60: SAU cổng cấp vai (vai không gán được vẫn nhận đúng câu của cổng ấy), TRƯỚC mọi tra cứu trùng tên / email.
    user_in = user_in.model_copy(
        update={"unit_id": await deps.resolve_new_user_unit(db, current_admin, unit_id)}
    )

    if await user_service.get_user_by_username(db, user_in.username):
        # R46: CÙNG câu với đường đua (``user_service.account_conflict_as_duplicate``) — một hằng, không chép chữ.
        raise DuplicateResourceError(detail=user_service.USERNAME_TAKEN_DETAIL)
    # R25 (owner 27-11, anh em T8): TẠO tài khoản dùng CÙNG cổng kiểm trùng không phân biệt hoa thường + câu 3.2 (409
    # ``DUPLICATE_RESOURCE`` như trước — chỉ đổi câu và cách so).
    await user_service.assert_email_free(db, user_in.email, exclude_user_id=None)

    # ✅ REFACTORED (Issue #3): Read avatar file content in router layer
    avatar_content = None
    avatar_filename = None
    if avatar and avatar.filename:
        # Validate file size before reading (DoS protection)
        avatar.file.seek(0, 2)  # Seek to end
        file_size = avatar.file.tell()
        avatar.file.seek(0)  # Reset to beginning

        if file_size > settings.MAX_AVATAR_CONTENT_LENGTH:
            raise HTTPException(
                status_code=http_status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size cannot exceed {settings.MAX_AVATAR_SIZE_MB}MB."
            )

        avatar_content = await avatar.read()
        avatar_filename = avatar.filename

    # ✅ ATOMIC FIX (v17): Pass enforcer to service for atomic DB + Casbin transaction
    enforcer = request.app.state.enforcer
    created_user, callback = await user_service.create_user_by_admin(
        db=db,
        user_in=user_in,
        enforcer=enforcer,
        avatar_content=avatar_content,  # ✅ REFACTORED: Pass bytes instead of UploadFile
        avatar_filename=avatar_filename,  # ✅ REFACTORED: Pass filename
    )
    # Casbin sync now happens inside create_user_by_admin atomically

    # ✅ TRANSACTION PATTERN: Commit and execute callback
    await db.commit()
    await callback()

    # Best-effort audit log — business change already committed above
    try:
        await log_admin_activity(
            db=db,
            request=request,
            action="create_user",
            resource_type="user",
            actor_id=current_admin.id,
            target_user_id=created_user.id,
            resource_id=created_user.id,
            description=f"Admin created new user: {created_user.username}",
        )
        await db.commit()
    except Exception as exc:
        # R46 (3): không ``exc_info`` — lỗi CSDL khi ghi nhật ký in lại tham số (mô tả có tên đăng nhập) và có thể cả hàng.
        log.error("Failed to persist audit log for create_user", user_id=created_user.id, error=loai_loi_an_toan(exc))

    return created_user




@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("")
async def get_all_users(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    scope: deps.UserDirectoryScope = Depends(deps.get_user_directory_scope),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=500),
):
    """List users với phân trang, filter, search.

    Dạng trả về + phạm vi do MỘT dependency quyết (``deps.get_user_directory_scope`` — gói B, owner 26-11 Q-B1):
    - Quản trị: ``UsersPage`` (UserAdminResponse, đủ email / SĐT / MFA…), toàn trường.
    - Quản lý: ``UsersPage``, CHỈ tài khoản thuộc đơn vị được phân công quản lý (``UserUnitAssignment``); không có đơn vị
      quản lý ⇒ danh sách rỗng.
    - Vai khác (Cán bộ / Kế toán … — ô chọn cán bộ): ``UsersPagePicker`` (UserPickerSchema, không PII), toàn trường như
      trước (E2E F3 2026-05-16).

    Phạm vi lọc NGAY trong truy vấn; ``total_count`` đếm cùng bộ lọc.

    response_model removed (Union[UsersPage, UsersPagePicker] would lose
    OpenAPI clarity); FastAPI auto-serializes Pydantic instance returned.
    """
    skip = (page - 1) * page_size
    query_params = dict(request.query_params)
    total, users = await user_service.get_users(
        db, params=query_params, skip=skip, limit=page_size, scope_unit_ids=scope.unit_ids
    )

    if scope.full_shape:
        return schemas.UsersPage(
            total_count=total,
            users=[schemas.UserAdminResponse.model_validate(u) for u in users],
        )
    return schemas.UsersPagePicker(
        total_count=total,
        users=[schemas.UserPickerSchema.model_validate(u) for u in users],
    )








# === KẾT THÚC HÀM CẬP NHẬT ===





@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/list", response_model=List[schemas.UserAdminResponse])
async def list_users(
    request: Request,
    unit_id: Optional[int] = Query(None, description="Filter by organization unit ID"),
    include_children: bool = Query(False, description="Include users from child units (hierarchical filter)"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    scope: deps.UserDirectoryScope = Depends(deps.get_user_admin_directory_scope),
):
    """
    (Admin only) List all users with optional filtering.

    Gói B (R59): vai khác Quản trị tới được đây (tính năng "Quản lý Users") ⇒ chỉ tài khoản thuộc đơn vị được phân công
    quản lý — ``deps.get_user_admin_directory_scope``, CÙNG luật với ``GET /api/admin/users``.

    Filters:
    - unit_id: Show only users belonging to specific organizational unit
    - include_children: If True, include users from all child units of the selected unit
    - is_active: Show only active or inactive users

    **Hierarchical Filter Behavior:**
    - When selecting a **child unit**: Shows only users from that unit
    - When selecting a **parent unit** with `include_children=true`:
      Shows users from parent AND all descendant units
    """
    return await user_service.list_users(
        db=db,
        unit_id=unit_id,
        include_children=include_children,
        is_active=is_active,
        skip=skip,
        limit=limit,
        scope_unit_ids=scope.unit_ids,
    )


# =============================================================================
# OFFERING ACADEMIC INFO (LEVEL 3) - ADMIN ENDPOINTS
# =============================================================================



@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/{user_id}/password")
async def admin_set_user_password(
    request: Request,
    user_id: int,
    password_data: schemas.AdminSetPasswordSchema,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """(Admin only) Admin đặt lại mật khẩu cho người dùng.

    F154 (owner 25-11):
    - Cổng: phạm vi đơn vị + người đích phải có vai THẤP hơn + KHÔNG tự đặt cho chính mình (tự đổi qua trang cá nhân) —
      ``deps.verify_user_management_permission``, chạy TRƯỚC mọi ghi.
    - Service bật buộc-đổi-mật-khẩu, thu hồi mọi phiên + cắt socket trước commit (lỗi ⇒ 503, không đổi gì).
    - Nhật ký thao tác ghi CÙNG giao dịch, trước commit (Q-A8): nhật ký lỗi ⇒ mật khẩu cũng không đổi. Không ghi mật khẩu
      hay hash.
    """
    target = await deps.verify_user_management_permission(
        target_user_id=user_id,
        db=db,
        current_user=current_admin,
        admin_may_target_self=False,
    )
    target_username = target.username
    actor_id = current_admin.id
    user, post_commit = await user_service.set_password_by_admin(
        db, user_id, password_data.new_password, actor_id=actor_id
    )
    await log_admin_activity(
        db=db,
        request=request,
        action="admin_set_password",
        resource_type="user",
        actor_id=actor_id,
        target_user_id=user_id,
        resource_id=user_id,
        # [ĐX] câu hiển thị ở trang nhật ký hoạt động.
        description=(
            f"Quản trị đặt lại mật khẩu cho tài khoản {target_username}: "
            "thu hồi mọi phiên cũ, buộc đổi mật khẩu ở lần đăng nhập kế"
        ),
        changes={"password_reset_required": True},
    )
    await db.commit()
    await post_commit()
    return None




# ============================================================================
# USER EXPORT OPERATIONS
# ============================================================================


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/export")
async def export_all_users(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    scope: deps.UserDirectoryScope = Depends(deps.get_user_admin_directory_scope),
):
    """
    (Admin only) Export tất cả người dùng ra CSV (không phân trang).

    Gói B (R59): phạm vi người gọi từ ``deps.get_user_admin_directory_scope`` (Quản trị toàn trường; vai khác chỉ đơn vị
    được phân công quản lý, rỗng ⇒ không ai).

    Endpoint này trả về toàn bộ danh sách users phù hợp với các filter (role, status, search)
    mà không có giới hạn phân trang. Được sử dụng khi Admin nhấn nút "Export CSV"
    để đảm bảo export toàn bộ users, không chỉ trang hiện tại.

    ✅ Sử dụng eager loading (selectinload) để tránh N+1 queries.
    🔒 SECURITY: Excludes password_hash from export to prevent credential leakage
    """
    query_params = dict(request.query_params)
    # Gọi get_users với skip=0 và limit rất lớn để lấy tất cả
    # Hoặc có thể gọi với skip=0, limit=None nếu service hỗ trợ
    total, users = await user_service.get_users(
        db, params=query_params, skip=0, limit=10000,  # Giới hạn tạm 10k users
        scope_unit_ids=scope.unit_ids,
    )

    # 🔒 SECURITY FIX: Remove password_hash from export
    # Convert SQLAlchemy models to dicts and exclude sensitive fields
    safe_users = []
    for user in users:
        user_dict = {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "status": user.status,
            "phone_number": user.phone_number,
            "avatar_url": user.avatar_url,
            "unit_id": user.unit_id,
            "skills": user.skills,
            "availability_status": user.availability_status,
            "max_capacity": user.max_capacity,
            "total_lead_score": user.total_lead_score,
            "current_assignment_id": user.current_assignment_id,
            # Explicitly EXCLUDE: password_hash, active_jti, search_vector
        }
        safe_users.append(user_dict)

    return safe_users


# ✅ FIX: Move /users/export-csv BEFORE /users/{user_id} to prevent route conflict
# FastAPI matches routes in order, so specific paths must come before path parameters


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/export/csv")
async def stream_export_users_csv(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    scope: deps.UserDirectoryScope = Depends(deps.get_user_admin_directory_scope),
):
    """
    (Admin only) Stream export users ra file CSV.
    Endpoint này sử dụng StreamingResponse để xử lý lượng dữ liệu lớn
    mà không tốn bộ nhớ server.

    Gói B (R59): luồng CSV lọc CÙNG phạm vi người gọi (``deps.get_user_admin_directory_scope``) ngay trong truy vấn stream.

    ✅ SECURITY FIX: Uses CSV sanitization to prevent CSV injection attacks
    ✅ PERFORMANCE FIX: Uses full-text search to prevent Search DoS attacks
    """
    # Lấy các query params (filters) từ request
    query_params = dict(request.query_params)
    log.info("CSV export stream requested by admin", admin_id=current_admin.id, filters=query_params)

    # 1. Gọi service (là một async generator)
    csv_streamer = user_service.stream_users_csv(db, query_params, scope_unit_ids=scope.unit_ids)

    # 2. Đặt tên file và headers
    filename = f"users_export_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{filename}\"",
        "Content-Type": "text/csv; charset=utf-8",
    }

    # 3. Trả về StreamingResponse
    return StreamingResponse(
        csv_streamer,
        headers=headers,
        media_type="text/csv"
    )




# ============================================================================
# USER BULK OPERATIONS
# ============================================================================


@limiter.limit(RateLimits.ADMIN_BULK)  # 10/hour - Bulk operation
@router.post("/bulk")
async def bulk_user_action(
    action_data: schemas.BulkActionSchema,
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """(Admin only) Thực hiện hành động hàng loạt (xóa, đổi trạng thái) trên nhiều người dùng."""
    enforcer = request.app.state.enforcer

    # F154 (rà Codex 25-11 CHẶN A2): TỪNG người đích qua CÙNG cổng phạm vi + cấp vai như PUT / DELETE; một người không đạt ⇒
    # từ chối CẢ lệnh, trước mọi ghi / thu hồi phiên.
    await deps.verify_users_management_permission(action_data.user_ids, db, current_admin)

    # Perform bulk action
    # F154: thu hồi phiên + cắt socket (khoá hàng loạt, xoá hàng loạt) nằm TRONG service qua cơ chế chung
    # ``user_service.revoke_all_access_before_commit``, TRƯỚC mọi thao tác Casbin bên dưới; lỗi ⇒ 503, không commit.
    message, bulk_callback = await user_service.perform_bulk_action(
        db,
        action=action_data.action,
        user_ids=action_data.user_ids,
        admin_user=current_admin,
        new_status=action_data.status,
        request_meta=_request_meta(request),
        enforcer=enforcer,
    )

    # Nợ 59 (gói B lượt 2): dòng Casbin (``g`` / ``p``) của người bị xoá được gỡ TRONG giao dịch ở
    # ``user_service.perform_bulk_action`` (cùng commit / rollback với câu ``DELETE "user"``); bộ nhớ enforcer nạp lại trong
    # ``bulk_callback`` SAU commit. Khối dọn bằng enforcer cũ ở đây đã bỏ: adapter ghi PHIÊN RIÊNG, chạy TRƯỚC commit ⇒ router
    # lùi (nhật ký / commit hỏng) thì tài khoản còn mà mất vai; lỗi còn bị nuốt bằng ``print``.

    # Log activity for bulk action
    action_desc = f"Bulk {action_data.action}"
    if action_data.action == "change_status" and action_data.status:
        action_desc += f" to {action_data.status}"
    action_desc += f" for {len(action_data.user_ids)} users"

    # ``log_admin_activity`` trả về MỘT ``UserActivityLog``, được stage trong
    # CHÍNH giao dịch này và commit bên dưới. Đừng unpack nó.
    #
    # Chỗ này từng là callsite DUY NHẤT được vá sau khi PR #251 bỏ tuple
    # ``(log, callback)``; mười sáu đường còn lại trong ``roles.py`` /
    # ``users.py`` / ``profile.py`` giữ nguyên ``_, cb = …`` cho tới đợt này —
    # đúng hình mẫu "vá một nhánh thì còn bốn nhánh". Ẩn được lâu KHÔNG phải
    # vì thiếu test HTTP — nightly đã đỏ 8 ca vì đúng lỗi này — mà vì cả 8 ca
    # đều nằm ngoài PR gate, nên mọi PR vẫn xanh.
    await log_admin_activity(
        db=db,
        request=request,
        action=f"bulk_{action_data.action}",
        resource_type="user",
        actor_id=current_admin.id,
        description=action_desc,
        changes={"user_ids": action_data.user_ids, "status": action_data.status} if action_data.status else {"user_ids": action_data.user_ids},
    )
    await db.commit()
    await bulk_callback()

    return {"detail": message}


# ← PHASE 3: Detection endpoint - check DB/Casbin sync status


# ============================================================================
# CASBIN SYNC OPERATIONS
# ============================================================================


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/sync/status")
async def get_sync_status(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth
):
    """
    (Admin only) Kiểm tra tình trạng đồng bộ giữa DB (user.role) và Casbin (grouping policies).
    Trả về số lượng user đã sync, chưa sync, và chi tiết các user bị lệch.
    """
    # Gói B lượt 2 — Codex lượt 1 K1 (CHẶN): công cụ quản trị TOÀN TRƯỜNG ⇒ CHỈ Quản trị thật. Casbin một mình không đủ: tính
    # năng "Quản lý Users" / mẫu ``user_manager`` cấp wildcard ``/api/admin/users/*`` cho vai khác. Cổng nằm TRONG thân (không
    # ``Depends``) để bí danh ``/api/admin/sync*`` (gọi thẳng hàm này) cũng đi qua.
    await deps.require_admin(current_admin)
    enforcer = request.app.state.enforcer

    # Get all users via service
    users = await user_service.get_all_users(db)

    mismatched_users = []
    synced_count = 0

    for user in users:
        casbin_role = await user_service.get_highest_priority_role_from_casbin(
            enforcer, user.id
        )

        if user.role != casbin_role:
            casbin_roles = await enforcer.get_roles_for_user(f"user:{user.id}")
            mismatched_users.append({
                "user_id": user.id,
                "username": user.username,
                "db_role": user.role,
                "casbin_role": casbin_role,
                "all_casbin_roles": casbin_roles
            })
        else:
            synced_count += 1

    log.info(
        "Sync status check completed",
        admin_id=current_admin.id,
        total=len(users),
        synced=synced_count,
        out_of_sync=len(mismatched_users)
    )

    return {
        "total_users": len(users),
        "synced_count": synced_count,
        "out_of_sync_count": len(mismatched_users),
        "mismatched_users": mismatched_users
    }


# ← PHASE 4: Remediation endpoint - manually sync DB to match Casbin


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/sync")
async def sync_users(
    request: Request,
    sync_request: schemas.SyncUsersRequest,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """
    (Admin only) Đồng bộ role từ Casbin về DB cho tất cả users hoặc một nhóm users cụ thể.
    Casbin được coi là source of truth (nguồn chân lý).

    - `user_ids`: **BẮT BUỘC** có mặt trong body.
        * `null`            -> đồng bộ TOÀN BỘ user
        * `[id, ...]`       -> đồng bộ đúng các id ấy (mọi id > 0)
        * thiếu khoá / `[]` / khoá lạ -> **422**
      Mảng rỗng KHÔNG còn nghĩa là "tất cả": gộp hai thứ đó lại
      từng khiến một lỗi gõ phím mở rộng phạm vi ghi ra mọi user.

    REFACTORED: Business logic extracted to user_service.sync_users_to_casbin()
    Router now only handles HTTP concerns (request/response, DI, admin activity logging)

    Gói B lượt 2 (Codex lượt 1 K1, anh em §6): CHỈ Quản trị — đồng bộ GHI vai CSDL của MỌI tài khoản theo Casbin. Cổng gói A
    (``verify_users_sync_permission`` — phạm vi + cấp vai) giữ nguyên làm lớp phòng thủ thêm.
    """
    # Gói B lượt 2 — Codex lượt 1 K1 (CHẶN): công cụ quản trị TOÀN TRƯỜNG ⇒ CHỈ Quản trị thật. Casbin một mình không đủ: tính
    # năng "Quản lý Users" / mẫu ``user_manager`` cấp wildcard ``/api/admin/users/*`` cho vai khác. Cổng nằm TRONG thân (không
    # ``Depends``) để bí danh ``/api/admin/sync*`` (gọi thẳng hàm này) cũng đi qua.
    await deps.require_admin(current_admin)
    # Extract Casbin enforcer from app state (HTTP-specific)
    enforcer = request.app.state.enforcer
    user_ids = sync_request.user_ids

    # F154 (rà Codex 25-11 CHẶN A2): đồng bộ ĐỔI vai CSDL ⇒ từng người đích qua cùng cổng phạm vi + cấp vai; đồng bộ TOÀN
    # BỘ (``user_ids`` null) chỉ Quản trị; vai SẮP CÓ (từ Casbin) phải gán được như PUT. Một người không đạt ⇒ từ chối cả
    # lệnh, trước mọi ghi.
    await deps.verify_users_sync_permission(user_ids, db, current_admin)

    # Call service layer with injected dependencies (DI pattern)
    result = await user_service.sync_users_to_casbin(
        db=db,
        enforcer=enforcer,
        user_ids=user_ids,
        actor_id=current_admin.id,
        request_meta=_request_meta(request),
    )

    # Commit transaction (router responsibility)
    await db.commit()

    # Best-effort audit log — business change already committed above
    try:
        await log_admin_activity(
            db=db,
            request=request,
            action="sync_users",
            resource_type="user",
            actor_id=current_admin.id,
            resource_id=None,
            changes={
                "synced_count": result["synced_count"],
                "failed_count": result["failed_count"],
                # `or "all"` sẽ nói dối khi `user_ids == []`. Sau khi
                # tầng HTTP chặn `[]`, ca ấy không tới được đây — nhưng
                # audit log không nên phụ thuộc vào việc đó.
                "user_ids": "all" if user_ids is None else user_ids
            }
        )
        await db.commit()
    except Exception:
        log.error("Failed to persist audit log for sync_users", exc_info=True)

    log.info(
        "User sync completed",
        admin_id=current_admin.id,
        synced=result["synced_count"],
        failed=result["failed_count"]
    )

    return result


# ===============================================================
# ORGANIZATION & MAJOR MANAGEMENT ROUTES
# ===============================================================




# ============================================================================
# LEAD MANAGEMENT OPERATIONS
# ============================================================================


@limiter.limit(RateLimits.ADMIN_BULK)  # 10/hour - Bulk operation
@router.post("/leads/bulk-assign")
async def bulk_assign_leads(
    request: Request,
    assignment_data: schemas.BulkAssignLeadsSchema,  # Sử dụng schema mới
    current_admin: models.User = CasbinAuth,  # Yêu cầu quyền admin (qua Casbin)
):
    """
    (Admin only) Kích hoạt tác vụ phân công tự động cho một danh sách các Lead ID.
    Các tác vụ sẽ được xử lý dưới nền bởi Celery worker.
    """
    # Gói B lượt 2 — Codex lượt 1 K1 (CHẶN): công cụ quản trị TOÀN TRƯỜNG ⇒ CHỈ Quản trị thật. Casbin một mình không đủ: tính
    # năng "Quản lý Users" / mẫu ``user_manager`` cấp wildcard ``/api/admin/users/*`` cho vai khác. Cổng nằm TRONG thân (không
    # ``Depends``) để bí danh ``/api/admin/sync*`` (gọi thẳng hàm này) cũng đi qua.
    await deps.require_admin(current_admin)
    lead_ids = assignment_data.lead_ids
    dispatched_count = 0
    failed_ids = []

    log.info(
        "Received bulk assign request",
        admin_id=current_admin.id,
        lead_count=len(lead_ids),
    )

    for lead_id in lead_ids:
        try:
            # Gọi task Celery cho từng lead_id
            process_automatic_lead_assignment_task.delay(lead_id)
            dispatched_count += 1
            log.debug("Dispatched assignment task", lead_id=lead_id)
        except Exception as e:
            failed_ids.append(lead_id)
            log.error(
                "Failed to dispatch assignment task for lead",
                lead_id=lead_id,
                error=str(e),
                exc_info=True,  # Log traceback nếu có lỗi khi gọi .delay()
            )

    success_rate = (dispatched_count / len(lead_ids)) * 100 if lead_ids else 100
    message = f"Successfully dispatched {dispatched_count}/{len(lead_ids)} ({success_rate:.1f}%) assignment tasks."

    if failed_ids:
        log.warning(
            "Some tasks failed to dispatch",
            failed_count=len(failed_ids),
            failed_ids=failed_ids,
        )
        message += f" Failed to dispatch for {len(failed_ids)} leads."
        # Bạn có thể cân nhắc trả về status code khác nếu có lỗi, ví dụ 207 Multi-Status
        # Hoặc vẫn trả về 202 nhưng kèm thông tin lỗi chi tiết hơn trong body
        # return {"detail": message, "failed_ids": failed_ids}

    log.info(
        "Finished processing bulk assign request",
        dispatched=dispatched_count,
        failed=len(failed_ids),
    )
    return {"detail": message}




@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/leads/import")
async def import_leads_from_file(
    request: Request,
    file: UploadFile = File(
        ..., description="CSV or Excel file containing lead data (.csv, .xlsx)"
    ),
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """
    (Admin only) Import leads từ file CSV hoặc Excel.
    File cần có các cột: 'full_name', 'phone', 'source', 'unit_id'.
    Tùy chọn: 'email', 'offering_id', 'phone2', 'education_level', 'gpa', 'location'.
    Cột 'email' để trống hoặc vắng mặt đều hợp lệ, nhưng nếu có thì phải đúng tên
    'email' — tên khác sẽ bị từ chối chứ không nhập âm thầm với email rỗng.
    Endpoint sẽ tạo leads trong DB nhưng **không** tự động phân công.
    Trả về kết quả import bao gồm ID các lead đã tạo và danh sách lỗi.

    REFACTORED: Business logic extracted to lead_service.import_leads_from_file_content()
    Router now only handles HTTP concerns (file reading, exception conversion)
    """
    # Gói B lượt 2 — Codex lượt 1 K1 (CHẶN): công cụ quản trị TOÀN TRƯỜNG ⇒ CHỈ Quản trị thật. Casbin một mình không đủ: tính
    # năng "Quản lý Users" / mẫu ``user_manager`` cấp wildcard ``/api/admin/users/*`` cho vai khác. Cổng nằm TRONG thân (không
    # ``Depends``) để bí danh ``/api/admin/sync*`` (gọi thẳng hàm này) cũng đi qua.
    await deps.require_admin(current_admin)
    log.info(
        "Received lead import request",
        admin_id=current_admin.id,
        filename=file.filename,
    )

    # Read file content (HTTP-specific operation)
    try:
        content = await file.read()
    except Exception as e:
        log.error(
            "Failed to read uploaded file",
            filename=file.filename,
            error=str(e),
            exc_info=True,
        )
        # KHÔNG ghép `{e}`: ngoại lệ của `UploadFile.read()` có thể mang đường dẫn
        # tệp tạm hoặc chi tiết I/O nội bộ. Chi tiết đã vào log ngay trên với
        # `exc_info=True`. Dùng chung câu với endpoint officer để hai đường nhập
        # không trôi khác nhau lần nữa.
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=lead_service.LOI_KHONG_DOC_DUOC_TEP_TAI_LEN,
        )
    finally:
        await file.close()

    # Call service layer with file content (DI pattern)
    try:
        result, callback = await lead_service.import_leads_from_file_content(
            file_content=content,
            filename=file.filename or "unknown",
            db=db,
        )
        await db.commit()
        await callback()
        return result

    except ValueError as e:
        # Service raises ValueError for validation errors
        # Router converts to HTTPException (HTTP concern)
        log.warning(
            "Lead import validation failed",
            admin_id=current_admin.id,
            filename=file.filename,
            error=str(e),
        )
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


# ===============================================================
# ACTIVITY LOGS & STATISTICS ROUTES
# ===============================================================




# ============================================================================
# ANALYTICS & MONITORING
# ============================================================================


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/statistics")
async def get_user_statistics(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    scope: deps.UserDirectoryScope = Depends(deps.get_user_admin_directory_scope),
):
    """Thống kê tổng quan về users cho dashboard.

    Gói B lượt 2 — R61 (owner 29-11): phạm vi do CÙNG dependency với ``/list`` / ``/export*`` quyết
    (``deps.resolve_user_directory_scope``): Quản trị toàn trường; vai khác (Quản lý có tính năng "Quản lý Users"…) chỉ đếm
    tài khoản thuộc đơn vị được phân công quản lý — khớp danh sách; không có đơn vị quản lý ⇒ mọi số = 0.
    """
    return await activity_service.get_user_statistics(db, scope_unit_ids=scope.unit_ids)


# =============================================================================
# ADVANCED CASBIN PERMISSION TOOLS
# =============================================================================
# NOTE: activity-logs endpoint moved to top-level admin router (admin/__init__.py)
# to support all resource types (users, casbin_policy, leads, etc.)
# Available at: /api/admin/activity-logs
# =============================================================================

# ============================================================================
# GENERIC USER CRUD OPERATIONS (/{user_id})
# ============================================================================
# ⚠️ IMPORTANT: These routes MUST be declared LAST to avoid conflicts with
# specific routes like /export, /statistics, /activity-logs, etc.
# FastAPI matches routes in declaration order, so:
#   - /users/export would match GET /users/{user_id} if /{user_id} comes first
#   - Moving /{user_id} routes to the end ensures specific routes match first
# ============================================================================

@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/{user_id}", response_model=schemas.UserAdminResponse)
async def get_user_details(
    request: Request,
    user_id: int,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """
    (Admin/Manager) Get user details.

    **Security:**
    - ✓ Role: Admin or Manager (Casbin)
    - ✓ Ownership: Manager limited to users in managed units
    - ✓ IDOR Protection: Enabled

    Admin: Can view all users
    Manager: Can view users in managed units only
    """
    # Verify ownership — route XEM: chỉ phạm vi đơn vị, không xét cấp vai (F154: mặc định của cổng là xét cấp).
    db_user = await deps.verify_user_management_permission(
        target_user_id=user_id,
        db=db,
        current_user=current_admin,
        require_outrank=False,
    )
    return db_user




@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.put("/{user_id}", response_model=schemas.UserAdminResponse)
async def update_existing_user(
    request: Request,  # Required for rate limiter (must be first)
    user_id: int,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
    full_name: Optional[str] = Form(None),
    email: Optional[str] = Form(None),  # <-- Sửa lại thành Optional[str]
    phone_number: Optional[str] = Form(None),
    role: Optional[str] = Form(None),
    status: Optional[str] = Form(None),
    avatar: Optional[UploadFile] = File(None),
    skills: Optional[str] = Form(None),  # Nhận JSON string từ form-data
    max_capacity: Optional[int] = Form(None),
    # Officer lead-assignment weight. ge/le validate ở REQUEST layer ⇒ 0/101/
    # non-int trả 422 chuẩn (khác pattern silent-drop của max_capacity >= 0 bên dưới).
    assignment_weight: Optional[int] = Form(None, ge=1, le=100),
    unit_id: Optional[int] = Form(None),  # Organizational unit assignment
):
    """
    (Admin/Manager) Update user information.

    **Security:**
    - ✓ Role: Admin or Manager (Casbin)
    - ✓ Ownership: Manager limited to users in managed units
    - ✓ IDOR Protection: Enabled

    Admin: Can update all users
    Manager: Can update users in managed units only
    """
    # Verify ownership first — F154 (owner 25-11 Q-A11): + người đích phải có vai THẤP hơn (Quản trị: mọi người, kể cả
    # chính mình như cũ; Quản lý tự sửa mình ⇒ 403 — chặn tự nâng vai).
    db_user = await deps.verify_user_management_permission(
        target_user_id=user_id,
        db=db,
        current_user=current_admin,
    )

    # Xây dựng dict chỉ chứa các trường được cung cấp.
    # Convention với Form-data:
    #   - field không gửi (None) → skip (giữ giá trị cũ)
    #   - field gửi rỗng "" → clear (set NULL) cho nullable column
    #   - field gửi value → set sau khi strip()
    # Áp dụng cho `full_name`/`phone_number` (nullable). `role`/`status`
    # vẫn skip empty vì model nullable=False.
    update_dict = {}
    if full_name is not None:
        stripped = full_name.strip()
        update_dict["full_name"] = stripped if stripped else None
    if phone_number is not None:
        stripped = phone_number.strip()
        update_dict["phone_number"] = stripped if stripped else None
    if role is not None and role.strip():
        update_dict["role"] = role.strip()
    # F154 (owner 25-11 Q-A11): vai MỚI cũng phải thấp hơn vai người thao tác (cổng ở deps — MỘT nguồn cấp vai).
    deps.require_assignable_role(current_admin, update_dict.get("role"))
    if status is not None and status.strip():
        update_dict["status"] = status.strip()
    if max_capacity is not None and max_capacity >= 0:
        update_dict["max_capacity"] = max_capacity
    # Range đã được FastAPI/Form validate (ge=1, le=100) — chỉ cần kiểm None để
    # phân biệt "không gửi" (giữ nguyên) với "gửi giá trị" (cập nhật).
    if assignment_weight is not None:
        update_dict["assignment_weight"] = assignment_weight

    # Đơn vị: ``> 0`` ⇒ chuyển sang đơn vị ấy; ``≤ 0`` ⇒ bỏ trống. Gói B lượt 3 — R65 (owner 30-11, Codex rà lại K5 chặn 1):
    # ``deps.resolve_user_unit_change`` quyết — CÙNG tập đơn vị với tạo tài khoản (R60): người không phải Quản trị chỉ chuyển
    # sang đơn vị mình được phân công quản lý (ngoài ⇒ 404 như R60), không được bỏ trống (400); Quản trị như cũ (đơn vị phải
    # tồn tại). Cổng phạm vi người đích ở trên chỉ xét đơn vị HIỆN TẠI của người ấy — không đủ cho đơn vị ĐÍCH.
    if unit_id is not None:
        update_dict["unit_id"] = await deps.resolve_user_unit_change(db, current_admin, unit_id)

    if skills is not None:
        try:
            # Chuyển đổi chuỗi JSON 'skills' từ Form thành đối tượng Python (list)
            import json

            update_dict["skills"] = json.loads(skills)
            if not isinstance(update_dict["skills"], list):
                raise ValueError("Skills must be a JSON list of strings")
        except (json.JSONDecodeError, ValueError) as e:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f'Invalid format for skills. Must be a JSON string of a list (e.g., \'["skill1", "skill2"]\'): {e}',
            )
    # R3 (owner 26-11): chỉ kiểm dạng / trùng khi email THỰC SỰ đổi — MỘT nguồn với ``profile.py``
    # (``app/utils/email_change.py``). Email cũ sai dạng không còn chặn lưu các ô khác (khoá, đổi vai…).
    new_email = await resolve_email_change(db, email, db_user.email, user_id=db_user.id)
    if new_email is not None:
        update_dict["email"] = new_email

    # Track changes for activity log
    changes = {}
    if update_dict:
        for key, new_value in update_dict.items():
            old_value = getattr(db_user, key, None)
            if old_value != new_value:
                changes[key] = {"old": str(old_value), "new": str(new_value)}

    # Tạo schema UserUpdate CHỈ với các dữ liệu đã được xác thực
    user_in = schemas.UserUpdate(**update_dict)

    # ← PHASE 1: Lấy enforcer từ app state để sync Casbin khi role thay đổi
    enforcer = request.app.state.enforcer

    # ✅ REFACTORED (Issue #3): Read avatar file content in router layer
    avatar_content = None
    avatar_filename = None
    if avatar and avatar.filename:
        # Validate file size before reading (DoS protection)
        avatar.file.seek(0, 2)  # Seek to end
        file_size = avatar.file.tell()
        avatar.file.seek(0)  # Reset to beginning

        if file_size > settings.MAX_AVATAR_CONTENT_LENGTH:
            raise HTTPException(
                status_code=http_status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size cannot exceed {settings.MAX_AVATAR_SIZE_MB}MB."
            )

        avatar_content = await avatar.read()
        avatar_filename = avatar.filename

    # Truyền avatar và enforcer vào hàm service
    # PR-B lượt 3 (Codex lượt 2 điểm chặn 6): chuyển trạng thái THỰC TẾ (đọc dưới khoá dòng người) — quyết ngắt truy cập
    # bên dưới. ``changes`` (nhật ký / thông báo) vẫn tính từ bản nạp đầu yêu cầu — phần ấy tách việc riêng.
    status_transition: dict = {}
    assignment_change: dict = {}  # F154: vai / đơn vị có THỰC SỰ đổi (đọc dưới khoá trong update_user)
    updated_user, callback = await user_service.update_user(
        db, db_user, user_in, enforcer=enforcer,
        avatar_content=avatar_content,  # ✅ REFACTORED: Pass bytes instead of UploadFile
        avatar_filename=avatar_filename,  # ✅ REFACTORED: Pass filename
        assigned_by_user_id=current_admin.id,  # ✅ PHASE 2: Track who made the assignment
        request_meta=_request_meta(request),  # GĐ1b PR-B Q4: nhật ký tự thu hồi quyền duyệt chéo
        status_transition_out=status_transition,
        assignment_change_out=assignment_change,
    )

    # W8-F.1 fix 2026-05-16: capture ALL needed attrs in plain Python vars
    # BEFORE commit. `expire_on_commit=True` default expires attrs after
    # commit; subsequent lazy access triggers connection ping path which
    # fails in async middleware greenlet → MissingGreenlet 500. Plain-var
    # capture decouples downstream notification/audit code from ORM state.
    # Capture BOTH target user + current admin (both are ORM-tracked).
    _updated_user_id = updated_user.id
    _updated_username = updated_user.username
    _updated_role = updated_user.role
    _updated_unit_id = updated_user.unit_id
    _current_admin_id = current_admin.id

    # === Thu hồi truy cập: khoá tài khoản (có từ trước) + đổi vai / đơn vị (F154, owner 25-11 Q-A10) ===
    # MỘT cơ chế ``user_service.revoke_all_access_before_commit`` (cũng là cơ chế của đặt mật khẩu bởi Quản trị): flush
    # (khoá dòng người) → thu hồi mọi phiên chế độ nghiêm → cắt socket mọi worker, chờ ACK — TRƯỚC commit. Lỗi ⇒
    # ``SessionRevocationUnavailable`` (503) ⇒ không commit ⇒ trạng thái / vai / đơn vị giữ nguyên (fail-closed).
    # Quyết bằng giá trị đọc DƯỚI khoá trong ``update_user`` (``status_transition`` / ``assignment_change``).
    revoke_reason = user_service.access_revocation_reason(status_transition, assignment_change)
    if revoke_reason:
        await user_service.revoke_all_access_before_commit(db, [db_user], reason=revoke_reason)

    # ✅ TRANSACTION PATTERN: Commit and execute callback
    await db.commit()
    await callback()

    # Best-effort audit log — business change already committed above.
    # W8-F.1 fix 2026-05-16: use captured plain-var IDs everywhere
    # downstream so ORM session state (expired by commits + rollback)
    # never triggers lazy load in middleware async context.
    try:
        await log_admin_activity(
            db=db,
            request=request,
            action="update_user",
            resource_type="user",
            actor_id=_current_admin_id,
            target_user_id=_updated_user_id,
            resource_id=_updated_user_id,
            description=f"Admin updated user: {_updated_username}",
            changes=changes if changes else None,
        )
        await db.commit()
    except Exception as exc:
        await db.rollback()
        # R46 (3): không ``exc_info`` — ``changes`` của nhật ký mang email cũ / mới; lỗi CSDL in lại tham số ấy.
        log.error("Failed to persist audit log for update_user", user_id=_updated_user_id, error=loai_loi_an_toan(exc))

    # ✅ NOTIFICATION 2.0: Dispatch USER_ROLE_CHANGED if role or unit changed
    if "role" in changes or "unit_id" in changes:
        from app.services.notification_dispatcher import safe_dispatch, rooms_for_user
        from app.core.events import SystemEvents

        old_unit_str = changes.get("unit_id", {}).get("old") if "unit_id" in changes else None
        old_unit_id = None
        if old_unit_str and old_unit_str != "None":
            try:
                old_unit_id = int(old_unit_str)
            except (ValueError, TypeError):
                pass

        await safe_dispatch(
            db=db,
            event=SystemEvents.USER_ROLE_CHANGED,
            payload={
                "user_id": _updated_user_id,
                "old_role": changes.get("role", {}).get("old", _updated_role),
                "new_role": changes.get("role", {}).get("new", _updated_role),
                "old_unit_id": old_unit_id,
                "new_unit_id": _updated_unit_id,
                "actor_id": _current_admin_id,
            },
            dedupe_key=f"user_role_changed:{_updated_user_id}:{_updated_role}:{_updated_unit_id}",
            rooms=rooms_for_user(_updated_user_id),
        )

    # Dispatch USER_DEACTIVATED notification if status changed to inactive
    if "status" in changes and changes["status"]["new"] == "inactive":
        from app.services.notification_dispatcher import safe_dispatch, rooms_for_user
        from app.core.events import SystemEvents
        await safe_dispatch(
            db=db,
            event=SystemEvents.USER_DEACTIVATED,
            payload={
                "user_id": _updated_user_id,
                "username": _updated_username,
                "old_status": changes["status"]["old"],
                "reason": "Account deactivated by administrator",
                "actor_id": _current_admin_id,
            },
            dedupe_key=f"user_deactivated:{_updated_user_id}",
            skip_preference_check=True,  # Critical notification
            rooms=rooms_for_user(_updated_user_id),
        )

    # Send notification to user if admin updated their info
    if _current_admin_id != _updated_user_id and changes:
        log.info(
            "Admin updated user info, dispatching notification",
            admin_id=_current_admin_id,
            target_user_id=_updated_user_id,
            changes=list(changes.keys()),
        )
        change_description = ", ".join([f"{key}" for key in changes.keys()])
        from app.services.notification_dispatcher import safe_dispatch, rooms_for_user
        from app.core.events import SystemEvents

        await safe_dispatch(
            db=db,
            event=SystemEvents.USER_PROFILE_UPDATED,
            payload={
                "user_id": _updated_user_id,
                "updated_fields": change_description,
                "actor_id": _current_admin_id,
            },
            dedupe_key=f"user_profile_updated:{_updated_user_id}",
            rooms=rooms_for_user(_updated_user_id),
        )
    else:
        log.debug(
            "Skipping notification",
            admin_id=_current_admin_id,
            target_user_id=_updated_user_id,
            same_user=_current_admin_id == _updated_user_id,
            has_changes=bool(changes),
        )

    # W8-F.1 fix: refresh ORM instance so FastAPI response serialization
    # (UserAdminResponse `from_attributes=True`) doesn't hit lazy load
    # on expired attrs in response middleware → MissingGreenlet.
    await db.refresh(updated_user)
    return updated_user



# === KẾT THÚC HÀM CẬP NHẬT ===


@limiter.limit(RateLimits.ADMIN_DELETE)  # 50/hour
@router.delete("/{user_id}")
async def delete_existing_user(
    user_id: int,
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.User = CasbinAuth,
):
    """
    (Admin/Manager) Delete a user.

    **Security:**
    - ✓ Role: Admin or Manager (Casbin)
    - ✓ Ownership: Manager limited to users in managed units
    - ✓ IDOR Protection: Enabled

    **Business Rules:**
    - Cannot delete yourself (returns 403)
    - Cannot delete the last active admin (returns 400 BusinessRuleViolation).
      Guard is enforced atomically in `user_service.delete_user()` via
      `SELECT ... FOR UPDATE` on the active-admin row set.

    Admin: Can delete all users (except self)
    Manager: Can delete users in managed units only (except self)
    """
    # Safety check: Cannot delete self
    if user_id == current_admin.id:
        raise PermissionDeniedError(detail="You cannot delete your own account")

    # Verify ownership — F154 (owner 25-11 Q-A11): + người bị xoá phải có vai THẤP hơn người thao tác (mặc định của cổng).
    db_user = await deps.verify_user_management_permission(
        target_user_id=user_id,
        db=db,
        current_user=current_admin,
    )
    username = db_user.username if db_user else f"User#{user_id}"
    actor_id = current_admin.id

    # GĐ1b §4.3 / §4.5 mục 4 / §9 (F1, 20-11): khoá + kiểm K4 TRƯỚC (``delete_user`` → ``assert_user_deletable`` khoá
    # người bị xoá ∪ admin đang hoạt động ``FOR UPDATE ORDER BY id``), ghi nhật ký SAU khi đạt — như đường xoá hàng loạt.
    # Ghi nhật ký TRƯỚC (bản cũ) làm câu INSERT giữ ``FOR KEY SHARE`` trên dòng người bị xoá + dòng Admin bấm (khoá
    # ngoại) TRƯỚC khoá K4 ⇒ hai lệnh xoá trùng (bấm đúp / hai tab) hoặc hai Admin xoá hai Admin khác nhau bế tắc
    # ``40P01`` ⇒ 500; lệnh kia commit trước thì INSERT gặp ``23503`` ⇒ 500 thay vì 404. Đo:
    # ``tests/api/test_gd1b_xoa_tai_khoan_hai_phien.py``.
    # Nợ 59 (gói B lượt 2): service gỡ dòng Casbin của người bị xoá TRONG giao dịch này; callback (sau commit) nạp lại bộ nhớ
    # enforcer + phát sự kiện xoá (trước đây callback bị bỏ đi).
    _, delete_callback = await user_service.delete_user(
        db, user_id, actor_id=actor_id, enforcer=getattr(request.app.state, "enforcer", None)
    )

    # ``target_user_id=None``: dòng người bị xoá đã DELETE trong CHÍNH giao dịch này mà khoá ngoại
    # ``user_activity_log.target_user_id`` (ON DELETE SET NULL) không deferrable ⇒ ghi id ấy là ``23503``. Dữ liệu lưu
    # Y HỆT bản cũ: bản cũ ghi id rồi lệnh xoá gán NULL cột này; id người bị xoá vẫn ở ``resource_id`` + ``description``.
    await log_admin_activity(
        db=db,
        request=request,
        action="delete_user",
        resource_type="user",
        actor_id=actor_id,
        target_user_id=None,
        resource_id=user_id,
        description=f"Admin deleted user: {username}",
    )

    await db.commit()
    await delete_callback()

    return None

