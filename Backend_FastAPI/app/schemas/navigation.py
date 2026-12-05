"""Menu đồng bộ quyền — lượt L1 (kế hoạch R128): phản hồi của ``GET /api/me/navigation``."""

from typing import List

from pydantic import BaseModel, Field


class NavigationPermissions(BaseModel):
    """Các ``href`` menu mà NGƯỜI GỌI được vào (thứ tự = thứ tự bản kê máy chủ).

    Chỉ liệt kê mục ĐƯỢC vào — mục bị từ chối không xuất hiện (người dùng không biết menu của vai khác có gì).
    Mục không có trong danh sách ⇒ giao diện ẩn (fail-closed, R128 Q3)."""

    hrefs: List[str] = Field(
        ..., description="href menu được vào, theo thứ tự bản kê `navigation_catalog.NAV_CATALOG`"
    )
