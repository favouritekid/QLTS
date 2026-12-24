"""Chờ tới khi một lượt chạy nền thật sự đứng đợi khoá, dùng chung cho các ca hai phiên.

Hỏi ``pg_blocking_pids`` của ĐÚNG phiên trong ca: đếm khoá chờ trên cả cụm thì một phiên
khác đang chờ việc của nó cũng làm ca thử thả khoá sớm. Lấy pid từ ``pg_locks`` vì
``pg_stat_activity`` đứng yên trong một giao dịch.
"""
import asyncio
from contextlib import asynccontextmanager
from typing import Optional

from sqlalchemy import text

from app.database import AsyncSessionLocal

_BI_PHIEN_NAY_CHAN = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted"
    " AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
)
_PHIEN_DANG_CHO = text("SELECT cardinality(pg_blocking_pids(CAST(:pid AS integer))) > 0")


@asynccontextmanager
async def mo_phien(so_phien: int):
    """``(phiên 1, …, phiên n, chạy)``; ``chạy(việc)`` cho một lượt chạy nền trên các phiên ấy.

    Ca đỏ giữa chừng thì huỷ lượt còn dở TRƯỚC khi đóng phiên: đóng một phiên đang chạy câu
    lệnh sẽ che mất lỗi thật, và để lại giao dịch mở làm bước dọn bảng của mọi ca sau bị kẹt."""
    phien, luot = [AsyncSessionLocal() for _ in range(so_phien)], []

    def chay(viec) -> asyncio.Task:
        luot.append(asyncio.create_task(viec))
        return luot[-1]

    try:
        yield (*phien, chay)
    finally:
        for viec in luot:
            viec.cancel()
        await asyncio.gather(*luot, return_exceptions=True)
        for p in phien:
            await p.close()


async def pid_cua(session) -> int:
    return await session.scalar(text("SELECT pg_backend_pid()"))


async def cho_bi_chan(giu, luot: asyncio.Task, pid: Optional[int] = None) -> None:
    """Đợi tới khi có phiên bị chính ``giu`` chặn; có ``pid`` thì đợi phiên ấy bị bất kỳ ai chặn."""
    cau, tham_so = (_BI_PHIEN_NAY_CHAN, {}) if pid is None else (_PHIEN_DANG_CHO, {"pid": pid})
    for _ in range(200):
        assert not luot.done(), f"lượt này phải đứng đợi khoá, nhưng đã xong: {luot}"
        if await giu.scalar(cau, tham_so):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("không thấy lượt nào đợi khoá")
