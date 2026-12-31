"""Chờ tới khi một lượt chạy nền thật sự đứng đợi khoá, dùng chung cho các ca hai phiên.

Hỏi ``pg_blocking_pids`` của ĐÚNG phiên trong ca: đếm khoá chờ trên cả cụm thì một phiên
khác đang chờ việc của nó cũng làm ca thử thả khoá sớm. Phải chờ ở ĐÚNG bảng nữa: chờ một
dòng thì phiên ấy giữ, hoặc xin, khoá ``tuple`` của bảng đó. Phiên đã giữ chung dòng ấy rồi mới
nâng mức thì KHÔNG có khoá ``tuple``, nên ca thử đỏ; đó là lỗi thật: phải xin đủ mức từ đầu.
Lấy pid từ ``pg_locks`` vì ``pg_stat_activity`` đứng yên trong một giao dịch.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Optional

from sqlalchemy import text

from app.database import AsyncSessionLocal

# Hai mức khoá thấp nhất mà một lượt ghi thật giữ, để truyền cho ``with_for_update``. Ca thử giữ sẵn
# ở mức cao hơn thì lượt đang thử xin khoá quá thấp cũng vẫn phải chờ, và ca thử không thấy gì.
DANG_GHI = {"key_share": True}  # một câu UPDATE thường
VUA_THEM_DONG_CON = {"read": True, "key_share": True}  # thêm tư vấn, giấy tờ, …: giữ chung dòng cha

_DANG_CHO = text(
    """
    SELECT cho.pid, bool_or(khoa.locktype = 'tuple' AND khoa.relation = CAST(:bang AS regclass))
    FROM (SELECT DISTINCT pid FROM pg_locks WHERE NOT granted) cho
    JOIN pg_locks khoa ON khoa.pid = cho.pid
    WHERE CASE WHEN CAST(:pid AS integer) IS NULL
               THEN pg_backend_pid() = ANY(pg_blocking_pids(cho.pid))
               ELSE cho.pid = :pid AND cardinality(pg_blocking_pids(cho.pid)) > 0 END
    GROUP BY cho.pid
    """
)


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


async def dang_cho(giu, bang, pid: Optional[int] = None) -> list:
    """``[(pid, có đang chờ ở một dòng của bang không)]`` của các phiên bị ``giu`` chặn, hoặc của ``pid``."""
    return (await giu.execute(_DANG_CHO, {"bang": f'"{bang.__tablename__}"', "pid": pid})).all()


async def cho_bi_chan(giu, luot: asyncio.Task, bang, pid: Optional[int] = None) -> None:
    """Đợi tới khi có phiên bị chính ``giu`` chặn ở một dòng của ``bang`` (lớp model).

    Có ``pid`` thì đợi phiên ấy bị bất kỳ ai chặn. Hai phiên cùng bị ``giu`` chặn mà không nói
    ``pid`` là không biết đang đợi phiên nào, nên đỏ ngay."""
    for _ in range(200):
        assert not luot.done(), f"lượt này phải đứng đợi khoá, nhưng đã xong: {luot}"
        thay = await dang_cho(giu, bang, pid)
        assert len(thay) < 2, f"nhiều phiên cùng bị chặn, phải nói rõ pid: {thay}"
        if thay and thay[0][1]:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"không thấy lượt nào đợi một dòng của {bang.__tablename__}: {thay}")


def chay_tien_trinh_khac(ham, *tham_so):
    """Gọi ``ham`` ở luồng riêng, như một tiến trình khác, đợi nó xong rồi trả kết quả. Quá 30 giây là nó đang bị khoá
    chặn: ca đỏ.

    Dành cho đồ giả của một hàm THƯỜNG (lệnh xếp hàng, gọi giữa một lượt chạy): ở đó không ``await`` được. ``ham`` phải
    mở phiên bằng ``task_db_session``, vì phiên của ca thử gắn với vòng sự kiện của ca."""
    luong = ThreadPoolExecutor(1)
    try:
        return luong.submit(ham, *tham_so).result(timeout=30)
    finally:
        luong.shutdown(wait=False)
