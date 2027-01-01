# tests/integration/test_s1_dem_cau_db.py
"""S1, S2 — số câu SQL KHÔNG tăng theo số em của danh sách: lượt chạy, bảng kiểm M1, lệnh thêm M5, bảng tổng của lần xét, số em trên giấy.

Dùng CHUNG nền, bộ gieo và bộ đếm của ca BT35 (``test_gd2b_bt35_toan_luot_db.py``): hồ sơ gieo theo chu kỳ mười một kiểu xen kẽ. Hai mẫu
11 và 44 em ⇒ mẫu nào cũng đủ cả mười một kiểu ⇒ **cùng số nguyện vọng tối đa** (bộ nạp đọc theo từng vị trí nguyện vọng, nên hai mẫu lệch
số nguyện vọng thì phép so vô nghĩa) — có một khẳng định riêng cho tiền đề ấy.
"""
from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import event, text

import app.database as csdl
from app.database import AsyncSessionLocal
from app.models.admission_review import REVIEW_SCOPE_KINDS
from app.services import admission_review_caps_service as caps_service
from app.services import admission_review_member_service as member_service
from app.services import admission_review_outcome_service as outcome_service
from app.services import admission_review_run_service as run_service
from app.services import admission_review_service as review_service
from tests.integration.test_gd2b_bt35_toan_luot_db import KIEU, NAM, _Dem, _gieo, _nen

pytestmark = pytest.mark.integration

NHO, LON = len(KIEU), 4 * len(KIEU)


@contextmanager
def _dem_cau():
    dem, dong_co = _Dem(), csdl.engine.sync_engine
    event.listen(dong_co, "before_cursor_execute", dem)
    try:
        yield dem
    finally:
        event.remove(dong_co, "before_cursor_execute", dem)


async def _lan_xet(d) -> int:
    """Lần xét theo danh sách nháp, có điểm sàn ngành ô tô, chưa có em (``version`` 2)."""
    async with AsyncSessionLocal() as db:
        out, _ = await review_service.create_session(
            db, academic_year=NAM, admission_round_id=d["vong"], actor_user_id=d["nguoi"], scope_kind="list"
        )
        await review_service.replace_floors(
            db, out["id"], version=1, floors=[(d["ai"]["oto_cd"], Decimal("10.00"))], actor_user_id=d["nguoi"]
        )
        await db.commit()
        return out["id"]


async def _them(d, sid: int, pids: list) -> _Dem:
    with _dem_cau() as dem:
        async with AsyncSessionLocal() as db:
            await member_service.add_members(db, sid, profile_ids=pids, version=2, actor_user_id=d["nguoi"])
            await db.commit()
    return dem


async def _chay(d, sid: int) -> _Dem:
    with _dem_cau() as dem:
        async with AsyncSessionLocal() as db:
            await run_service.run_evaluate(
                db, engine=csdl.engine, session_id=sid, session_version=3, actor_user_id=d["nguoi"]
            )
            await db.commit()
    return dem


@pytest_asyncio.fixture
async def hai_mau(setup_test_database):
    """``[(id lần xét, danh sách id hồ sơ, bộ đếm lúc thêm)]`` của mẫu nhỏ rồi mẫu lớn."""
    async with csdl.engine.begin() as conn:
        d = await _nen(conn)
    pids = sorted(await _gieo(d, 0, LON))
    out = []
    for co in (NHO, LON):
        sid = await _lan_xet(d)
        out.append((sid, pids[:co], await _them(d, sid, pids[:co])))
    return d, out


async def test_hai_mau_cung_so_nguyen_vong_toi_da(hai_mau):
    """Tiền đề của ba phép so dưới đây."""
    _, mau = hai_mau
    async with AsyncSessionLocal() as s:
        toi_da = [
            (
                await s.execute(
                    text(
                        "SELECT max(n) FROM (SELECT count(*) AS n FROM admission_profile_choice "
                        "WHERE admission_profile_id = ANY(:p) GROUP BY admission_profile_id) x"
                    ),
                    {"p": pids},
                )
            ).scalar_one()
            for _, pids, _ in mau
        ]
    assert toi_da == [2, 2]


async def test_so_cau_cua_luot_chay_khong_theo_so_em(hai_mau):
    d, mau = hai_mau
    dem = [await _chay(d, sid) for sid, _, _ in mau]
    async with AsyncSessionLocal() as s:
        so_dong = [
            (
                await s.execute(
                    text("SELECT count(*) FROM admission_review_row w JOIN admission_review_run r ON r.id = w.run_id "
                         "WHERE r.session_id = :s"),
                    {"s": sid},
                )
            ).scalar_one()
            for sid, _, _ in mau
        ]
    assert so_dong == [NHO, LON]  # tiền đề: hai lượt thật sự khác cỡ
    nho, lon = (sorted(len(v) for v in x.theo_ket_noi().values()) for x in dem)
    assert len(nho) == 2 and nho == lon, (nho, lon)  # so riêng từng kết nối: ảnh chụp và giao dịch chính


async def test_so_cau_cua_bang_kiem_khong_theo_so_em(hai_mau):
    d, mau = hai_mau
    dem = []
    for sid, pids, _ in mau:
        await _chay(d, sid)
        with _dem_cau() as bo:
            async with AsyncSessionLocal() as db:
                out = await member_service.list_members(
                    db, sid, scope_kinds=REVIEW_SCOPE_KINDS, can_manage=True, result=None, owner_group=None, q=None,
                    page=1, page_size=200,
                )
        assert out["total"] == len(pids)
        dem.append(len(bo.cau))
    assert dem[0] == dem[1], dem


async def _bang_tong(db, sid: int) -> dict:
    return await outcome_service.get_outcome(db, sid, scope_kinds=REVIEW_SCOPE_KINDS, can_manage=True)


@pytest.mark.parametrize("doc, so_cau", [(_bang_tong, 25), (caps_service.get_caps, 5)], ids=["bang_tong", "so_tren_giay"])
async def test_so_cau_cua_hai_the_moi_la_mot_so_co_dinh(hai_mau, doc, so_cau):
    """Ghim đúng con số: thêm một câu đọc thì phải biết là đã thêm."""
    d, mau = hai_mau
    dem = []
    for sid, pids, _ in mau:
        await _chay(d, sid)
        with _dem_cau() as bo:
            async with AsyncSessionLocal() as db:
                out = await doc(db, sid)
        assert out["totals"]["member_count"] == len(pids)
        dem.append(len(bo.cau))
    assert dem == [so_cau, so_cau]


async def test_so_cau_cua_lenh_them_khong_theo_so_em(hai_mau):
    _, ((_, _, nho), (_, _, lon)) = hai_mau
    assert len(nho.cau) == len(lon.cau), (len(nho.cau), len(lon.cau))
