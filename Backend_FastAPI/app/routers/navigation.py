"""Menu đồng bộ quyền — lượt L1 (kế hoạch R128, owner duyệt phương án A).

``GET /api/me/navigation``: máy chủ trả các mục menu NGƯỜI GỌI được vào, tính bằng CHÍNH các cổng chặn request thật
(``deps.navigation_permissions`` — enforcer Casbin thật + mọi cổng trên cây dependency của API chính từng mục). Bản kê
``href`` → hàm xử lý API chính: ``app/core/navigation_catalog.py``.

Cổng của route này: CHỈ đăng nhập (``get_current_active_user`` — người bị khoá / chưa bật MFA bắt buộc bị chặn như mọi
endpoint khác), KHÔNG qua Casbin (R128 Q2: qua Casbin thì phải thêm dòng cho cả sáu vai = đổi quyền + migration).
Không nhận tham số người dùng: luôn là quyền của chính người gọi.

L1b (owner Q-L1b-5): phản hồi mang ``"contract": NAV_CONTRACT_VERSION`` (``app/core/navigation_contract.py``) — giao diện
đòi số ấy ở ``frontend/nav-contract.json``; cổng phát hành G2 / G3 / G4 so hai số.

Hợp đồng lỗi (fail-closed, K5): không tính được (không có enforcer, enforcer / cổng ném lỗi ngoài "từ chối") ⇒ **503**
(``ServiceUnavailableError``), KHÔNG trả danh sách một phần, KHÔNG trả "mọi mục". Chọn 503 thay vì danh sách rỗng để
giao diện phân biệt "không tải được ⇒ ẩn + nút Thử lại" (R128 Q3) với "bạn không được vào mục nào".
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .. import database, models
from ..core import deps
from ..core.navigation_catalog import NAV_CATALOG
from ..core.navigation_contract import NAV_CONTRACT_VERSION
from ..schemas.navigation import NavigationPermissions

router = APIRouter(prefix="/api/me", tags=["Navigation"])


@router.get("/navigation", response_model=NavigationPermissions)
async def get_my_navigation(
    request: Request,
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(deps.get_current_active_user),
) -> NavigationPermissions:
    hrefs = await deps.navigation_permissions(request, current_user, db, NAV_CATALOG)
    return NavigationPermissions(hrefs=hrefs, contract=NAV_CONTRACT_VERSION)
