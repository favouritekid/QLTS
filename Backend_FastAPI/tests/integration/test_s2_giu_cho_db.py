# -*- coding: utf-8 -*-
"""S2, phần nền — "em đang giữ chỗ" có MỘT nghĩa (``HELD_SEAT_CONDITION``), đo trên PostgreSQL thật với lần xét khoá THẬT
(``tests/fixtures/lan_xet_da_khoa.py`` đi qua đúng các trigger).

Nghĩa: dòng ``admitted`` ở lượt khoá của lần xét đang ``locked``, em chưa có dòng Quyết định còn hiệu lực, hồ sơ chưa ``withdrawn``. Mỗi vế một
ca, và mỗi ca đọc bằng CẢ BA đường đang dùng: ``seat_held`` / ``no_seat_hold`` (bộ đếm), ``sessions_holding`` (chốt chặn), ``held_session_id`` của
tình trạng Quyết định (máy xét, cổng bộ văn bản, chốt đổi trạng thái). Ba đường ra khác nhau thì đỏ.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.models.council_document import HELD_SEAT_CONDITION, SQL_DECISION_STATE_COLUMNS
from app.services import quota_occupancy_service as qos
from app.services.council_decision_status_service import decision_state
from app.services.council_set_gate_service import decision_state_block_reason
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, mo_khoa
from tests.integration.test_quota_occupancy_db import _ghi_nhan, _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration


def _em(c, pid, o="X", **kw):
    k = c.info[o]
    return EmLanXet(pid, k["ai"], k["off"], k["path"], **kw)


async def _khoa(c, *em, nam=2026):
    return await dung_lan_xet_da_khoa(c, em, nam=nam, dot=c.info["d"]["vong"])


async def _giu(c, pid):
    """Id lần xét đang giữ chỗ cho em, hoặc ``None``; ba đường đọc phải nói một điều."""
    p = models.AdmissionProfile
    co, khong = (
        await c.execute(select(qos.seat_held(p.id), qos.no_seat_hold(p.id)).select_from(p).where(p.id == pid))
    ).one()
    async with AsyncSession(bind=c, join_transaction_mode="create_savepoint") as db:
        ds = (await qos.sessions_holding(db, [pid])).get(pid, ())
        tinh_trang = (await decision_state(db, [pid]))[pid]
    giu = tinh_trang.held_session_id
    assert co is (not khong) and co is bool(ds) and co is (giu is not None), (co, khong, ds, giu)
    assert giu == (ds[0].session_id if ds else None)
    # Đang giữ chỗ thì cổng dùng chung chặn, kèm đúng mã; thôi giữ thì mã ấy cũng mất.
    assert ("reserved_in_other_session" in decision_state_block_reason(tinh_trang)) is co
    assert tinh_trang.blocks_new_admission or not co
    return giu


async def test_khoa_thi_em_trung_giu_cho_mo_khoa_thi_tra(c):
    pid = await _hs(c, "submitted")
    assert await _giu(c, pid) is None
    lx = await _khoa(c, _em(c, pid))
    assert await _giu(c, pid) == lx.session_id
    await mo_khoa(c, lx)
    assert await _giu(c, pid) is None


async def test_em_bi_loai_o_lan_da_khoa_khong_giu_cho(c):
    trung, loai = await _hs(c, "submitted"), await _hs(c, "submitted")
    lx = await _khoa(c, _em(c, trung), _em(c, loai, outcome="excluded"))
    assert await _giu(c, trung) == lx.session_id
    assert await _giu(c, loai) is None


async def test_co_quyet_dinh_hieu_luc_thi_thoi_giu_huy_ghi_nhan_thi_giu_lai(c):
    pid = await _hs(c, "submitted")
    lx = await _khoa(c, _em(c, pid))
    qd, _dong = await _ghi_nhan(c, [pid])
    assert await _giu(c, pid) is None
    await _x(
        c,
        "UPDATE council_decision SET trang_thai = 'huy_ghi_nhan', huy_ghi_nhan_boi_id = 1, huy_ghi_nhan_luc = now(), ly_do_huy_ghi_nhan = 'thử' "
        "WHERE id = :d",
        d=qd,
    )
    assert await _giu(c, pid) == lx.session_id


@pytest.mark.parametrize("status,con_giu", [("withdrawal_pending", True), ("reviewing", True), ("withdrawn", False)])
async def test_rut_han_moi_tra_cho(c, status, con_giu):
    pid = await _hs(c, "submitted")
    lx = await _khoa(c, _em(c, pid))
    await _x(c, "UPDATE admission_profile SET status = :s WHERE id = :p", s=status, p=pid)
    assert await _giu(c, pid) == (lx.session_id if con_giu else None)


async def test_khoa_lan_nua_sau_khi_mo_thi_chi_luot_khoa_dang_dung_moi_tinh(c):
    """Dòng của lượt khoá CŨ còn nguyên trong CSDL (bất biến) nhưng không còn lần xét nào trỏ tới."""
    a, b = await _hs(c, "submitted"), await _hs(c, "submitted")
    await mo_khoa(c, await _khoa(c, _em(c, a)))
    moi = await _khoa(c, _em(c, b))
    assert (await _x(c, "SELECT count(*) FROM admission_review_row WHERE outcome = 'admitted' AND profile_id = :p", p=a)).scalar_one() == 1
    assert await _giu(c, a) is None
    assert await _giu(c, b) == moi.session_id


async def test_sessions_holding_nhieu_em_nhieu_lan_xet(c):
    a, b, k = await _hs(c, "submitted"), await _hs(c, "submitted"), await _hs(c, "submitted")
    lx1, lx2 = await _khoa(c, _em(c, a)), await _khoa(c, _em(c, b, "Y"))
    async with AsyncSession(bind=c, join_transaction_mode="create_savepoint") as db:
        assert await qos.sessions_holding(db, []) == {}
        assert await qos.sessions_holding(db, [k, b, a, a]) == {
            a: (qos.HeldSeat(lx1.session_id, lx1.seq_no, 2026),),
            b: (qos.HeldSeat(lx2.session_id, lx2.seq_no, 2026),),
        }


def test_trang_thai_tra_cho_mot_nguon():
    assert "status <> '%s'" % qos.RELEASED_STATUSES in HELD_SEAT_CONDITION


async def test_chi_muc_mot_phan_dung_duoc_cho_cau_hoi_theo_em(c):
    """Câu hỏi theo một em phải đi được bằng ``ix_admission_review_row_admitted_profile``: chữ ``outcome = 'admitted'`` là HẰNG trong câu,
    không phải tham số ⇒ PostgreSQL chứng minh được điều kiện của chỉ mục."""
    await _x(c, "SET LOCAL enable_seqscan = off")
    ke_hoach = "\n".join(
        r[0] for r in (await _x(c, "EXPLAIN SELECT %s FROM admission_profile p WHERE p.id = 1" % SQL_DECISION_STATE_COLUMNS)).all()
    )
    assert "ix_admission_review_row_admitted_profile" in ke_hoach, ke_hoach
