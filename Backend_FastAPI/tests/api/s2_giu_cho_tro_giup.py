# -*- coding: utf-8 -*-
"""Đồ dùng chung của các ca "hồ sơ đang giữ chỗ ở một lần xét đã khoá" (hồ sơ giả của ``tests/fixtures/hoi_dong_seed.py``).

Không có ca kiểm nào ở đây. Bên khoá lần xét dựng bằng ``tests/fixtures/lan_xet_da_khoa.py``, đi đúng các bước mà trigger đòi."""
from contextlib import contextmanager

from sqlalchemy import event, text

import app.database as csdl
from app import models
from app.database import AsyncSessionLocal
from tests.fixtures.lan_xet_da_khoa import EmLanXet, LanXetDaKhoa, dung_lan_xet_da_khoa

MA_LOI = "PROFILE_HELD_BY_REVIEW_SESSION"


async def em_cua(c, pid: int) -> EmLanXet:
    """Em trong danh sách, ba khoá ô lấy từ nguyện vọng đầu của hồ sơ."""
    cid, ai, off, path = (
        await c.execute(
            text(
                "SELECT n.id, h.id, h.offering_id, d.id FROM admission_profile_choice n "
                "JOIN admission_path d ON d.id = n.admission_path_id JOIN offering_academic_info h ON h.id = d.academic_info_id "
                "WHERE n.admission_profile_id = :p ORDER BY n.display_order, n.id LIMIT 1"
            ),
            {"p": pid},
        )
    ).one()
    return EmLanXet(pid, ai, off, path, choice_id=cid)


async def khoa_lan_xet(c, pids, *, nam: int = 2026) -> LanXetDaKhoa:
    """Một lần xét của năm ``nam`` đã khoá, nhận mọi hồ sơ trong ``pids``. Chạy trong giao dịch của ``c``, không commit."""
    dot = (
        await c.execute(text("SELECT min(id) FROM offering_admission_round WHERE academic_year = :y"), {"y": nam})
    ).scalar_one()
    return await dung_lan_xet_da_khoa(c, [await em_cua(c, p) for p in pids], nam=nam, dot=dot)


async def giu_cho(*pids: int, nam: int = 2026) -> LanXetDaKhoa:
    """Các hồ sơ này đang giữ chỗ ở một lần xét MỚI đã khoá (đã commit)."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            return await khoa_lan_xet(s, pids, nam=nam)


async def du_trang_thai_tu_van() -> None:
    """Hai trạng thái tư vấn mà duyệt và yêu cầu bổ sung đẩy khách sang; bộ hồ sơ giả chưa có, thiếu thì hai nút ấy báo 404."""
    async with AsyncSessionLocal() as s, s.begin():
        for ma, ten, giai_doan in (("sts09", "Du dieu kien", "stg04"), ("sts17", "Yeu cau bo sung", "stg03")):
            if await s.get(models.ConsultationStatus, ma) is None:
                s.add(models.ConsultationStatus(id=ma, name=ten, color_code="#888888", stage_id=giai_doan))


async def giu_dong(c, *pids: int) -> None:
    """Giữ dòng hồ sơ như bước khoá lần xét: một câu, theo id tăng dần."""
    await c.execute(
        text("SELECT id FROM admission_profile WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"), {"ids": sorted(pids)}
    )


def lan_xet(*lx: LanXetDaKhoa) -> list:
    """Khoá ``sessions`` mà lỗi giữ chỗ phải trả cho các lần xét này."""
    return [{"session_id": x.session_id, "seq_no": x.seq_no, "academic_year": x.academic_year} for x in lx]


def dung_loi_giu_cho(r, *lx: LanXetDaKhoa) -> None:
    """409 của phần giữ chỗ: ĐÚNG ba khoá, đúng các lần xét, câu lỗi nêu từng lần."""
    assert r.status_code == 409, r.text
    j = r.json()
    assert j.get("error_code") == MA_LOI, "mất mã lỗi giữ chỗ: %s" % r.text
    assert set(j) == {"detail", "error_code", "sessions"} and j["sessions"] == lan_xet(*lx), r.text
    for x in lx:
        assert "số %d năm %d" % (x.seq_no, x.academic_year) in j["detail"], r.text


@contextmanager
def dem_cau_sql():
    """Danh sách câu SQL đã gửi xuống CSDL trong khối lệnh (bỏ các câu mở, giữ điểm lùi)."""
    cau = []

    def ghi(conn, cursor, statement, parameters, context, executemany):
        if not statement.lstrip().upper().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
            cau.append(" ".join(statement.split()))

    event.listen(csdl.engine.sync_engine, "before_cursor_execute", ghi)
    try:
        yield cau
    finally:
        event.remove(csdl.engine.sync_engine, "before_cursor_execute", ghi)
