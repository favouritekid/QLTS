"""Menu đồng bộ quyền — lượt L1 (kế hoạch R128): phản hồi của ``GET /api/me/navigation``."""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class NavigationPermissions(BaseModel):
    """Các ``href`` menu mà NGƯỜI GỌI được vào (thứ tự = thứ tự bản kê máy chủ).

    Chỉ liệt kê mục ĐƯỢC vào — mục bị từ chối không xuất hiện (người dùng không biết menu của vai khác có gì).
    Mục không có trong danh sách ⇒ giao diện ẩn (fail-closed, R128 Q3)."""

    hrefs: List[str] = Field(
        ..., description="href menu được vào, theo thứ tự bản kê `navigation_catalog.NAV_CATALOG`"
    )
    contract: int = Field(
        ...,
        description="Phiên bản hợp đồng menu máy chủ đáp ứng (`navigation_contract.NAV_CONTRACT_VERSION`; L1b: 2; L3a: 3)",
    )


class MenuItemAccess(BaseModel):
    """Lượt L1b — thân 200 của hai API quyền ``GET /api/admission-config/quota-table-access`` và
    ``GET /api/v2/admin/priority-config/access`` (L3a thêm bốn: ``…/system-config/menu-access``,
    ``/api/organization-units/menu-access``, ``/api/collaborators/menu-access``,
    ``/api/admission-config/council-documents/menu-access`` — cả bốn ``academic_year`` = ``null``): ĐÚNG MỘT khoá, không dữ liệu nghiệp vụ, không cờ "allowed" (không có quyền
    ⇒ không bao giờ 200 — mã lỗi của chính cổng).

    * bảng chỉ tiêu năm: ``academic_year`` = năm máy chủ đã xét (cùng vị từ với menu — trang mở đúng năm ấy);
    * cấu hình ưu tiên: ``academic_year`` = ``null`` (API của trang không theo năm)."""

    model_config = ConfigDict(extra="forbid")

    academic_year: Optional[int] = Field(..., description="Năm đã xét (bảng chỉ tiêu) hoặc null (cấu hình ưu tiên)")
