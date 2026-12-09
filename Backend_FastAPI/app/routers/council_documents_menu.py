"""Menu một nguồn — lượt L3a (C6): API QUYỀN của mục "Văn bản Hội đồng".

``GET /api/admission-config/council-documents/menu-access`` — 200 ``{"academic_year": null}`` ⇔ người gọi qua cổng
``deps.require_council_documents_menu_access`` (Casbin ``GET`` trên route ``/quyen`` thật + cờ ``xem_danh_sach_bo`` do CHÍNH
hàm tính cờ của ``/quyen``: phép chứng minh văn phạm F237 + cổng phạm vi văn bản Hội đồng). Không quyền ⇒ 403 của cổng.

Đặt ở module RIÊNG (không ở ``council_documents.py``): module ấy giữ hợp đồng "mỗi route (trừ ``/quyen``) đúng một cờ"
(``tests/api/test_council_documents_quyen_api.py::test_moi_route_cua_module_co_dung_mot_co``, kế hoạch K-L3a-7: test cũ
KHÔNG sửa). Chỉ ``GET`` — cần gạt đóng băng tuyển sinh chỉ chặn route ghi. KHÔNG ``CasbinAuth`` trên đường mới (không dòng
Casbin mới, không migration).
"""

from fastapi import APIRouter, Depends, Request

from .. import models
from ..core import deps
from ..core.rate_limits import RateLimits, limiter
from ..schemas.navigation import MenuItemAccess
from .council_documents import ROUTER_PREFIX

router = APIRouter(prefix=ROUTER_PREFIX, tags=["Văn bản Hội đồng tuyển sinh"])


@router.get(
    "/menu-access",
    response_model=MenuItemAccess,
    summary="Quyền vào mục menu Văn bản Hội đồng: 200 khi qua cổng; không quyền ⇒ 403",
)
@limiter.limit(RateLimits.DATA_READ)
async def get_council_documents_menu_access(
    request: Request,
    _user: models.User = Depends(deps.require_council_documents_menu_access),
) -> MenuItemAccess:
    return MenuItemAccess(academic_year=None)
