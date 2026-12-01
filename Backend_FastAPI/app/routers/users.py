# app/routers/users.py
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .. import database, models, schemas
from ..core import deps
from ..schemas.user import UserAssignableUnits
from app.core.rate_limits import limiter, RateLimits

router = APIRouter(tags=["Users"])


@limiter.limit(RateLimits.DATA_READ)  # 1000/hour
@router.get("/me", response_model=schemas.User)
async def read_users_me(
    request: Request,
    # F133: get_current_active_user, except the MFA gate waits while a password
    # change is forced — the frontend must read the flag to show the form.
    current_user: models.User = Depends(deps.get_current_user_self_read)
):
    """
    Lấy thông tin của chính người dùng đang đăng nhập.

    Endpoint này được bảo vệ. Bạn phải cung cấp một Bearer Token hợp lệ.
    """
    return current_user


@router.get("/me/assignable-units", response_model=UserAssignableUnits)
@limiter.limit(RateLimits.DATA_READ)  # 1000/hour — thứ tự đúng: @router TRÊN @limiter (slowapi bọc hàm được phục vụ)
async def read_my_assignable_units(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(deps.get_current_active_user),
) -> UserAssignableUnits:
    """Gói B lượt 3 — R67 (owner 30-11): đơn vị CHÍNH người gọi được chọn ở ô chọn đơn vị (gắn tài khoản; tạo hồ sơ CTV).

    Chỉ trả dữ liệu của chính người gọi (đơn vị mình được phân công) ⇒ chỉ cần đăng nhập, không thêm quyền Casbin. Đọc ĐÚNG hai
    hàm mà cổng máy chủ dùng (``deps.user_admin_unit_choices`` — R60 / R65; ``deps.collaborator_unit_choices`` — tạo CTV) ⇒
    giao diện không tự suy tập đơn vị từ vai hay từ cây (cây của Quản lý kèm đơn vị con, cổng thì không). ``null`` = cả cây.
    """
    return UserAssignableUnits(
        user_unit_ids=await deps.user_admin_unit_choices(db, current_user),
        collaborator_unit_ids=deps.collaborator_unit_choices(current_user),
    )
