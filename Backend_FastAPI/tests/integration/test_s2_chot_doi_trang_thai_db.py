# -*- coding: utf-8 -*-
"""S2 — hai chốt ở chỗ đổi trạng thái hồ sơ (``admission_state_service.transition``), đo trên PostgreSQL thật; thiết kế S2 + S3 §14.

* KHOÁ Ô (``check_quota_locked_for_transition``): đổi trạng thái làm đổi số chỗ thì giao dịch phải đang giữ khoá của MỌI ô mà em chiếm hoặc
  trả (``profile_quota_cells``), kể cả ô của chỗ đang giữ và ô của nguyện vọng thứ nhất. Em VÀO trạng thái chiếm chỗ thì thêm dòng nhóm ngành
  của các ô ấy; em RA thì không (đường nào giữ dòng nào đo ở ``tests/api/test_s2_tran_nhom_api.py``).
* TRẦN NHÓM (``check_group_ceiling_for_transition``): em từ ngoài vào trạng thái chiếm chỗ mà nhóm của em hết chỗ thì bị chặn. Ở đây đo
  LUẬT: chuyển nào bị hỏi, hỏi nhóm nào, tính thế nào. Bốn nút thật (Phê duyệt, Phê duyệt hàng loạt, công bố, chuyển chờ), lời xin vượt và
  hai người bấm cùng lúc nằm ở ``tests/api/test_s2_tran_nhom_api.py``.
"""
import re

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as csdl
from app import models
from app.services import admission_state_service as state_service
from app.services import quota_occupancy_service as qos
from app.utils.exceptions import GroupCeilingExceeded, ServiceError
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, khoa_bang_chi_tieu
from tests.integration.test_gd2a_count_by_group_db import _hs_nv, _nhom
from tests.integration.test_quota_occupancy_db import _ghi_nhan, _hs, _x, c  # noqa: F401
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
async def _khoa_nhu_nut_that(db, p, *, nhom=True):
    """Khoá năm rồi khoá MỘT lần mọi ô, đúng thứ tự các nút thật. ``nhom=False``: như các nút trả chỗ, không khoá dòng nhóm."""
    nam = await qos.lock_years_of_profiles(db, [p])
    await qos.lock_quota_for_profiles(db, locked_years=nam, profile_ids=[p], lock_groups=nhom)


async def _loi_chot_khoa(c, p, cu, moi, *, da_khoa, nhom=True, roi=None):
    """Câu lỗi của chốt khoá ô khi hồ sơ chuyển ``cu`` → ``moi``, hoặc ``None``. ``da_khoa``, ``nhom``: giao dịch đã khoá như các nút thật.
    ``roi``: việc xảy ra giữa lúc khoá và lúc chuyển."""
    async with AsyncSession(bind=c) as db:
        if da_khoa:
            await _khoa_nhu_nut_that(db, p, nhom=nhom)
        if roi is not None:
            await roi()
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
    """Không đòi dòng nhóm, dù ô em trả thuộc một nhóm đang có hiệu lực."""
    await _nhom(c, "N", "X")
    p = await _giu_cho(c, "X", "withdrawal_pending")
    ra = await _loi_chot_khoa(c, p, "withdrawal_pending", "withdrawn", da_khoa=True, nhom=False)
    assert ra is None, ra


@pytest.mark.parametrize("cu,moi", [("approved", "draft"), ("admitted", "withdrawn")])
async def test_tra_cho_thi_khong_doi_khoa_dong_nhom_ma_van_doi_khoa_o(c, cu, moi):
    await _nhom(c, "N", "X")
    await _khoa_bang(c)
    p = await _hs(c, cu, o="X", nv="X")
    ra = [await _loi_chot_khoa(c, p, cu, moi, da_khoa=da_khoa, nhom=False) for da_khoa in (True, False)]
    assert ra == [None, qos.OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE], ra


@pytest.mark.parametrize("cu,moi", [("submitted", "approved"), ("result_published", "admitted"), ("waitlisted", "admitted")])
async def test_vao_ma_khoa_nhu_nut_tra_cho_thi_bi_chan(c, cu, moi):
    """Đường vào mà quên dòng nhóm thì hai em ở hai ngành cùng nhóm có thể cùng lấy chỗ cuối ⇒ lỗi hệ thống. Đối chứng: khoá đủ thì qua."""
    await _nhom(c, "N", "X")
    await _khoa_bang(c)
    p = await _hs(c, cu, o="X", nv="X")
    ra = [await _loi_chot_khoa(c, p, cu, moi, da_khoa=True, nhom=nhom) for nhom in (False, True)]
    assert ra == [qos.OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE, None], ra


async def test_rut_han_em_khong_co_cho_nao_thi_khong_doi_khoa(c):
    p = await _hs(c, "withdrawal_pending", o="X", nv="X")
    ra = await _loi_chot_khoa(c, p, "withdrawal_pending", "withdrawn", da_khoa=False)
    assert ra is None, ra


async def test_thieu_khoa_dong_nhom_thi_bi_chan_nhu_thieu_khoa_hoc_vu(c):
    """Đủ năm, học vụ, đường xét mà thiếu dòng nhóm: hai em ở hai ngành cùng nhóm có thể cùng lấy chỗ cuối ⇒ lỗi hệ thống. Dựng bằng cách khoá
    bảng chỉ tiêu SAU khi giao dịch khoá ô; ngoài thật thì khoá năm chặn chuyện ấy."""
    await _nhom(c, "N", "X")
    p = await _hs(c, "submitted", o="X")
    ra = await _loi_chot_khoa(c, p, "submitted", "approved", da_khoa=True, roi=lambda: _khoa_bang(c))
    assert ra == qos.OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE, ra


async def test_thu_tu_khoa_hoc_vu_roi_duong_xet_roi_nhom_moi_loai_mot_cau(c):
    """Mọi giao dịch khoá cùng một thứ tự, mỗi loại MỘT câu xếp theo id ⇒ hai giao dịch không chờ vòng nhau. Nhóm khoá SAU CÙNG."""
    for ten, o in (("N1", "X"), ("N2", "Y")):
        await _nhom(c, ten, o)
    await _khoa_bang(c)
    cau = []

    def ghi(_ket_noi, _con_tro, chu, *_):
        if "FOR UPDATE" in chu:
            cau.append(" ".join(chu.split()))

    event.listen(csdl.engine.sync_engine, "before_cursor_execute", ghi)
    try:
        async with AsyncSession(bind=c) as db:
            await qos.lock_quota_cells(db, *_o(c, "X", "Y"))
    finally:
        event.remove(csdl.engine.sync_engine, "before_cursor_execute", ghi)
    ra = [re.fullmatch(r"SELECT (\w+)\.id FROM \1 WHERE .* ORDER BY \1\.id FOR UPDATE", x) for x in cau]
    assert [m and m.group(1) for m in ra] == ["offering_academic_info", "admission_path", "admission_quota_group"], cau


# ═══════════════════════════════ chốt trần nhóm ═════════════════════════════════════════════
HET_CHO = "GROUP_CEILING_EXCEEDED"


async def _nhom_co_tran(c, ten, tran, *o_list):
    g = await _nhom(c, ten, *o_list)
    await _x(c, "UPDATE admission_quota_group SET ceiling = :t WHERE id = :g", t=tran, g=g)
    return g


async def _khoa_bang(c):
    await khoa_bang_chi_tieu(c, 2026, c.info["d"]["nguoi"])


async def _chuyen(c, p, moi):
    """Đổi trạng thái hồ sơ qua ``transition()``, giao dịch đã khoá như các nút thật. Trả (trạng thái sau đó, lỗi trần nhóm hoặc ``None``); lỗi
    khác thì nổi lên."""
    loi = None
    async with AsyncSession(bind=c, join_transaction_mode="create_savepoint") as db:
        await _khoa_nhu_nut_that(db, p)
        try:
            await state_service.transition(db, await db.get(models.AdmissionProfile, p), moi, skip_dispatch=True)
            await db.commit()
        except GroupCeilingExceeded as e:
            loi = e
    return (await _x(c, "SELECT status FROM admission_profile WHERE id = :p", p=p)).scalar_one(), loi


async def _ket_qua(c, p, moi):
    """(trạng thái sau khi thử chuyển, mã lỗi hoặc ``None``)."""
    sau, loi = await _chuyen(c, p, moi)
    return sau, loi.error_code if loi else None


@pytest.mark.parametrize(
    "cu,moi", [("submitted", "approved"), ("resubmitted", "approved"), ("result_published", "admitted"), ("waitlisted", "admitted")]
)
async def test_45_cho_cuoi_dang_duoc_giu_thi_moi_duong_vao_deu_bi_chan(c, cu, moi):
    """Bốn lối vào trạng thái chiếm chỗ. Công bố và chuyển chờ ghi nguyện vọng trúng TRƯỚC khi đổi trạng thái."""
    await _nhom_co_tran(c, "N", 1, "X")
    await _giu_cho(c, "X")
    p = await _hs_nv(c, cu, (1, "X"), o="X", trung=1 if moi == "admitted" else None)
    ra = await _ket_qua(c, p, moi)
    assert ra == (cu, HET_CHO), ra


async def test_45_loi_noi_ro_nhom_nao_tran_bao_nhieu_da_dung_bao_nhieu(c):
    g = await _nhom_co_tran(c, "Kỹ thuật", 2, "X", "Y")
    await _hs(c, "approved", o="Y")
    await _giu_cho(c, "X")
    _, loi = await _chuyen(c, await _hs(c, "submitted", o="X"), "approved")
    ra = loi and (loi.status_code, str(loi), loi.public_payload)
    mong = (
        400,
        "Nhóm ngành “Kỹ thuật” đã hết chỗ: trần 2 em, đã dùng 2 em (trong đó 1 em đang giữ chỗ). Hồ sơ giữ nguyên trạng thái.",
        {"group_id": g, "group_name": "Kỹ thuật", "ceiling": 2, "used": 2, "held": 1},
    )
    assert ra == mong, (ra, mong)


async def test_lap_vua_day_tran_thi_duoc_them_mot_em_nua_thi_khong(c):
    """Hai ngành cùng nhóm, trần 2, chưa ai chiếm chỗ. Em thứ ba bị chặn dù ngành của em chưa có ai."""
    await _nhom_co_tran(c, "N", 2, "X", "Y")
    await _khoa_bang(c)
    ra = [await _ket_qua(c, await _hs(c, "submitted", o=o), "approved") for o in ("X", "X", "Y")]
    assert ra == [("approved", None), ("approved", None), ("submitted", HET_CHO)], ra


async def test_63_hai_em_o_hai_cach_dem_khac_nhau_da_day_tran_hai(c):
    """Một em chỉ cách công bố thấy, một em chỉ cách Phê duyệt cũ thấy: mỗi cách đếm 1, mà nhóm đã dùng hai chỗ."""
    await _nhom_co_tran(c, "N", 2, "X")
    await _hs(c, "admitted", nv="X")
    await _hs(c, "approved", o="X")
    await _khoa_bang(c)
    ra = await _ket_qua(c, await _hs(c, "submitted", o="X"), "approved")
    assert ra == ("submitted", HET_CHO), ra


async def test_77_nguyen_vong_thu_nhat_thuoc_nhom_da_day_thi_bi_chan(c):
    """Ngành ở khách thuộc nhóm còn chỗ (nhóm ấy được hỏi trước), nguyện vọng thứ nhất thuộc nhóm đã đầy."""
    await _nhom_co_tran(c, "CON_CHO", 9, "Y")
    await _nhom_co_tran(c, "DA_DAY", 1, "X")
    await _hs(c, "approved", o="X")
    await _khoa_bang(c)
    ra = await _ket_qua(c, await _hs_nv(c, "submitted", (1, "X"), o="Y"), "approved")
    assert ra == ("submitted", HET_CHO), ra


async def test_nganh_o_khach_thuoc_nhom_da_day_thi_cung_bi_chan(c):
    """Chiều ngược của ca 77. "Đã dùng" tính em ở cả hai ngành nên nhóm kia có thể chặn sớm một chỗ: chấp nhận, để không bao giờ vượt trần."""
    await _nhom_co_tran(c, "CON_CHO", 9, "X")
    await _nhom_co_tran(c, "DA_DAY", 1, "Y")
    await _hs(c, "approved", o="Y")
    await _khoa_bang(c)
    ra = await _ket_qua(c, await _hs_nv(c, "submitted", (1, "X"), o="Y"), "approved")
    assert ra == ("submitted", HET_CHO), ra


async def test_47_bang_chi_tieu_con_nhap_thi_khong_chan(c):
    """Trần của bảng còn nháp chưa có hiệu lực."""
    await _nhom_co_tran(c, "N", 1, "X")
    await _hs(c, "approved", o="X")
    ra = await _ket_qua(c, await _hs(c, "submitted", o="X"), "approved")
    assert ra == ("approved", None), ra


async def test_47_em_da_co_quyet_dinh_hieu_luc_thi_khong_chan(c):
    """Em đã được tính một chỗ theo Quyết định: đổi trạng thái không thêm chỗ nào."""
    await _nhom_co_tran(c, "N", 1, "X")
    p = await _hs(c, "submitted", o="X")
    await _ghi_nhan(c, [p], "X")
    await _khoa_bang(c)
    ra = await _ket_qua(c, p, "approved")
    assert ra == ("approved", None), ra


async def test_47_hoan_tat_nhap_hoc_khi_nhom_da_day_thi_khong_chan(c):
    """Em đã chiếm chỗ từ trước: "đã xác nhận" sang "đã nhập học" không thêm chỗ nào."""
    await _nhom_co_tran(c, "N", 1, "X")
    p = await _hs(c, "confirmed", o="X")
    await _khoa_bang(c)
    ra = await _ket_qua(c, p, "enrolled")
    assert ra == ("enrolled", None), ra
