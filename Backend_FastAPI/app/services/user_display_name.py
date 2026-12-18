"""Tên hiển thị của cán bộ — MỘT nguồn cho mọi nơi cần "tên người" của một bảng id (danh sách giấy của hồ sơ, hàng đợi
duyệt chéo).

Thứ tự ``full_name`` → ``username``; KHÔNG bao giờ dùng email. Hai cột đều là chuỗi tự do (cột CSDL không có ràng buộc dạng;
lược đồ tạo / sửa người dùng chỉ ``html.escape`` ``full_name`` và chỉ khuôn tên đăng nhập ở lúc TẠO) ⇒ mỗi ứng viên được xét
RIÊNG: ứng viên chứa ``@`` (có thể là email gõ nhầm vào ô tên) hoặc rỗng sau ``strip()`` bị BỎ, xét ứng viên kế. Không ứng
viên nào dùng được ⇒ id KHÔNG có trong kết quả — người gọi tự quyết câu thay thế ("User #id" của danh sách giấy, "Tài khoản
#id" của hàng đợi chéo).
"""

from __future__ import annotations

from typing import Dict, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models


def usable_display_name(full_name: Optional[str], username: Optional[str]) -> Optional[str]:
    """Ứng viên đầu tiên (``full_name`` rồi ``username``) khác rỗng sau ``strip()`` và KHÔNG chứa ``@``; không có ⇒ ``None``."""
    for candidate in (full_name, username):
        text = (candidate or "").strip()
        if text and "@" not in text:
            return text
    return None


async def resolve_display_names(db: AsyncSession, user_ids: Iterable[Optional[int]]) -> Dict[int, str]:
    """``{id người dùng: tên hiển thị}`` cho các id đã cho — MỘT câu ``SELECT``, chi phí theo số id khác nhau. Chỉ trả id có
    tên dùng được (:func:`usable_display_name`); id không tồn tại hoặc không có tên an toàn ⇒ vắng mặt. ``None`` trong
    ``user_ids`` bị bỏ qua."""
    ids = {int(i) for i in user_ids if i is not None}
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(models.User.id, models.User.full_name, models.User.username).where(models.User.id.in_(ids))
        )
    ).all()
    out: Dict[int, str] = {}
    for user_id, full_name, username in rows:
        display = usable_display_name(full_name, username)
        if display is not None:
            out[user_id] = display
    return out
