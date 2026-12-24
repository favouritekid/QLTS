# app/services/batch_lock.py
"""Khoá trước các dòng mà một lô sẽ ghi, để các lô chồng nhau xếp hàng thay vì chờ vòng."""
from typing import Awaitable, Callable, Optional, TypeVar

import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ..repositories.council_decision_repository import db_error_codes
from .quota_occupancy_service import SQLSTATE_DEADLOCK

log = structlog.get_logger(__name__)
T = TypeVar("T")


async def lock_ahead(db: AsyncSession, lock: Callable[[], Awaitable[T]]) -> Optional[T]:
    """Chạy ``lock`` trong một điểm lưu; trả kết quả của nó, hoặc ``None`` khi bị PostgreSQL chọn huỷ vì chờ vòng.

    ``None`` nghĩa là không giữ thêm khoá nào và giao dịch vẫn dùng được: lô xét tiếp từng mục trong điểm lưu
    riêng của mục, để chỉ mục vướng hỏng. Khoá trước là để tránh chờ vòng; nó không được biến một mục vướng
    thành hỏng cả lô."""
    # Mở điểm lưu là đẩy các thay đổi còn treo xuống. Hỏng ở bước ấy thì cả giao dịch đã hỏng, không phải
    # "chưa giữ khoá nào": đẩy trước, để lỗi nổi lên nguyên vẹn.
    await db.flush()
    try:
        async with db.begin_nested():
            return await lock()
    except DBAPIError as e:
        if db_error_codes(e)[0] != SQLSTATE_DEADLOCK:
            raise
        log.warning("batch_lock_ahead_deadlock_victim")
        return None
