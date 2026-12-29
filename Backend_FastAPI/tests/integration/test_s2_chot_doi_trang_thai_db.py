# -*- coding: utf-8 -*-
"""S2 — chốt ở chỗ đổi trạng thái hồ sơ (``admission_state_service.transition``), đo trên PostgreSQL thật; thiết kế S2 + S3 §14.

KHOÁ Ô (``check_quota_locked_for_transition``): đổi trạng thái làm đổi số chỗ thì giao dịch phải đang giữ khoá của MỌI ô mà em chiếm hoặc
trả (``profile_quota_cells``), kể cả ô của chỗ đang giữ và ô của nguyện vọng thứ nhất.
"""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.services import quota_occupancy_service as qos
from app.utils.exceptions import ServiceError
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa
from tests.integration.test_gd2a_count_by_group_db import _hs_nv
from tests.integration.test_quota_occupancy_db import _hs, _x, c  # noqa: F401
from tests.integration.test_s2_doi_soat_nganh_db import _doi_duong_nguyen_vong, _x_nam_sau

pytestmark = pytest.mark.integration


async def _giu_cho(c, o="X", status="submitted"):
    """Em đang giữ chỗ ở ô ``o`` tại một lần xét đã khoá của năm 2026; khách trống ngành, hồ sơ không nguyện vọng nào."""
    p, k = await _hs(c, "submitted"), c.info[o]
    await dung_lan_xet_da_khoa(c, [EmLanXet(p, k["ai"], k["off"], k["path"])], nam=2026, dot=c.info["d"]["vong"])
    await _x(c, "UPDATE admission_profile SET status = :s WHERE id = :p", s=status, p=p)
    return p


# ═══════════════════════════════ ô và năm phải khoá ═════════════════════════════════════════
async def _o_phai_khoa(c, p):
    async with AsyncSession(bind=c) as db:
        return await qos.profile_quota_cells(db, [p])


def _o(c, *ten):
    return {c.info[t]["ai"] for t in ten}, {c.info[t]["path"] for t in ten}


async def test_o_phai_khoa_co_o_cuoi_cua_cho_dang_giu(c):
    """Chỗ ấy chỉ đọc được ở dòng khoá: hồ sơ không còn dữ liệu nào trỏ tới X."""
    p = await _giu_cho(c, "X")
    ra, mong = await _o_phai_khoa(c, p), _o(c, "X")
    assert ra == mong, (ra, mong)


async def test_nam_phai_khoa_co_nam_cua_lan_xet_dang_giu_cho(c):
    p = await _giu_cho(c, "X")
    await _x(c, "UPDATE admission_profile SET academic_year = 2027 WHERE id = :p", p=p)
    async with AsyncSession(bind=c) as db:
        nam = await qos.lock_years_of_profiles(db, [p])
    assert nam == {2026, 2027}, nam


async def test_o_phai_khoa_co_nguyen_vong_thu_nhat_khi_chua_nguyen_vong_nao_trung(c):
    """Nút Phê duyệt cũ không ghi nguyện vọng nào thành trúng, mà "đã dùng" tính em ở nguyện vọng thứ nhất."""
    p = await _hs_nv(c, "submitted", (2, "Y"), (1, "X"))
    ra, mong = await _o_phai_khoa(c, p), _o(c, "X")
    assert ra == mong, (ra, mong)


async def test_da_trung_nguyen_vong_hai_thi_khong_lay_o_nguyen_vong_thu_nhat(c):
    p = await _hs_nv(c, "submitted", (1, "X"), (2, "Y"), trung=2)
    ra, mong = await _o_phai_khoa(c, p), _o(c, "Y")
    assert ra == mong, (ra, mong)


async def test_nguyen_vong_thu_nhat_o_nam_khac_thi_khong_co_o_nao(c):
    """Em năm 2026 không chiếm chỗ của năm 2027 (như phép đếm); giao dịch cũng không giữ khoá năm 2027."""
    _, duong27 = await _x_nam_sau(c)
    p = await _hs_nv(c, "submitted", (1, "X"))
    await _doi_duong_nguyen_vong(c, p, duong27)
    ra = await _o_phai_khoa(c, p)
    assert ra == (set(), set()), ra


# ═══════════════════════════════ chốt khoá ô ════════════════════════════════════════════════
async def _loi_chot_khoa(c, p, cu, moi, *, da_khoa):
    """Câu lỗi của chốt khoá ô khi hồ sơ chuyển ``cu`` → ``moi``, hoặc ``None``. ``da_khoa``: giao dịch đã khoá như các đường thật."""
    async with AsyncSession(bind=c) as db:
        if da_khoa:
            nam = await qos.lock_years_of_profiles(db, [p])
            await qos.lock_quota_for_profiles(db, locked_years=nam, profile_ids=[p])
        try:
            await qos.check_quota_locked_for_transition(db, await db.get(models.AdmissionProfile, p), cu, moi)
        except ServiceError as loi:
            return loi.detail
    return None


async def test_rut_han_em_dang_giu_cho_ma_chua_khoa_o_thi_bi_chan(c):
    """Chờ hoàn để rút → đã rút không vượt ranh giới "trạng thái chiếm chỗ", nhưng TRẢ chỗ đang giữ ⇒ đòi khoá, như em có Quyết định."""
    p = await _giu_cho(c, "X", "withdrawal_pending")
    ra = await _loi_chot_khoa(c, p, "withdrawal_pending", "withdrawn", da_khoa=False)
    assert ra == qos.OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE, ra


async def test_rut_han_em_dang_giu_cho_da_khoa_du_o_thi_qua(c):
    p = await _giu_cho(c, "X", "withdrawal_pending")
    ra = await _loi_chot_khoa(c, p, "withdrawal_pending", "withdrawn", da_khoa=True)
    assert ra is None, ra


async def test_rut_han_em_khong_co_cho_nao_thi_khong_doi_khoa(c):
    p = await _hs(c, "withdrawal_pending", o="X", nv="X")
    ra = await _loi_chot_khoa(c, p, "withdrawal_pending", "withdrawn", da_khoa=False)
    assert ra is None, ra
