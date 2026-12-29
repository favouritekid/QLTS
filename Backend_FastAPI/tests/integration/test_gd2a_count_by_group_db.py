# -*- coding: utf-8 -*-
"""GĐ2-A — ``quota_occupancy_service.count_by_group`` trên PostgreSQL thật (dữ liệu GIẢ trong một giao dịch, lùi khi ra;
fixture + hồ sơ giả của ``test_quota_occupancy_db.py``). Đặc tả GĐ2 bản 3 §6; ca biên B21.

Số kỳ vọng VIẾT TAY; ngoài ra khoá "Σ theo thành viên" bằng ĐÚNG các hàm đếm một ô đã có (một nguồn) và "MỘT câu SQL".

"Đã dùng" (``used``) = số EM KHÁC NHAU, không phải số lớn hơn của hai cách đếm (thiết kế S2 + S3 §14, §20). Ca 63, 76 hỏi CẢ HAI câu SQL
(``count_by_group`` và ``count_by_academic_infos``) trên cùng dữ liệu — sửa một câu mà quên câu kia là đỏ (:func:`_ba_so`). Biến thể phá mà
các ca ấy phải bắt: trả lại số lớn hơn; bỏ phần nguyện vọng thứ nhất; cho phần ấy nhận em đã có nguyện vọng trúng, em còn chờ xét, em đã có
Quyết định, mọi nguyện vọng, nguyện vọng ở năm khác hồ sơ, hoặc chỉ nhận trạng thái đã duyệt; cộng "đã dùng" của từng ngành thành "đã dùng"
của nhóm.
"""
import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as csdl
from app.services import quota_occupancy_service as qos
from tests.fixtures.hoi_dong_seed import ho_so, ma_gia
from tests.integration.test_quota_occupancy_db import _ghi_nhan, _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration


async def _nhom(c, ten, *o_list, nam=2026):
    """Bảng chỉ tiêu năm (nếu chưa có) + một nhóm mang các ô ``o_list`` (X / Y) làm thành viên."""
    await _x(c, "INSERT INTO admission_quota_table (academic_year) VALUES (:y) ON CONFLICT DO NOTHING", y=nam)
    g = (
        await _x(
            c,
            "INSERT INTO admission_quota_group (academic_year, code, name, ceiling) VALUES (:y, :ma, :ma, 100) "
            "RETURNING id",
            y=nam, ma=ten,
        )
    ).scalar_one()
    for o in o_list:
        await _x(
            c,
            "INSERT INTO admission_quota_group_member (group_id, offering_academic_info_id, academic_year) "
            "VALUES (:g, :ai, :y)",
            g=g, ai=c.info[o]["ai"], y=nam,
        )
    return g


async def _dem_nhom(c, g):
    async with AsyncSession(bind=c) as db:
        return await qos.count_by_group(db, group_id=g)


async def _hs_nv(c, status, *nv, o=None, trung=None, nam=2026):
    """Hồ sơ NHIỀU nguyện vọng. ``nv``: (thứ tự, ô) theo thứ tự CHÈN (id tăng dần); ``trung``: thứ tự của nguyện vọng ``admitted``, ``None`` ⇒
    chưa công bố, mọi nguyện vọng còn ``pending`` (nút Phê duyệt cũ để nguyên như vậy); ``o``: ô ghi trên khách, ``None`` ⇒ khách trống ngành."""
    c.info["so"] += 1
    pid = await ho_so(
        c, c.info["d"], cccd=ma_gia(80000 + c.info["so"]), status=status, nam=nam,
        nv=[(thu_tu, c.info[k]["nganh"], c.info[k]["lh"], "g1") for thu_tu, k in nv],
    )
    if trung is not None:
        await _x(
            c, "UPDATE admission_profile_choice SET decision = 'admitted' WHERE admission_profile_id = :p AND display_order = :t",
            p=pid, t=trung,
        )
    if o is not None:
        await _x(
            c, "UPDATE lead SET offering_id = :o WHERE id = (SELECT lead_id FROM admission_profile WHERE id = :p)",
            o=c.info[o]["off"], p=pid,
        )
    return pid


async def _ba_so(c, g, o):
    """(công bố, Phê duyệt cũ, đã dùng) của ô ``o``, ``g`` = nhóm chỉ gồm ô ấy. Câu đếm nhóm và câu đếm mọi ngành là HAI câu SQL ⇒ phải ra
    cùng bốn số (số thứ tư, đang giữ chỗ, ở đây luôn là 0: tệp này không có lần xét nào)."""
    hoc_vu = [c.info[k]["ai"] for k in ("X", "Y")]
    async with AsyncSession(bind=c) as db:
        nhom = await qos.count_by_group(db, group_id=g)
        nganh = (await qos.count_by_academic_infos(db, academic_info_ids=hoc_vu))[c.info[o]["ai"]]
    assert nhom == nganh, (nhom, nganh)
    return nhom["publish_count"], nhom["approved_count"], nhom["used"]


async def _sigma_mot_o(c, o_list, nam=2026):
    """Σ của ĐÚNG hai hàm đếm một ô đã có trên các thành viên."""
    async with AsyncSession(bind=c) as db:
        cong_bo = sum([await qos.count_by_academic_info(db, academic_info_id=c.info[o]["ai"]) for o in o_list])
        phe_duyet = sum(
            [await qos.count_by_offering_year(db, offering_id=c.info[o]["off"], academic_year=nam) for o in o_list]
        )
    return cong_bo, phe_duyet


async def test_nhom_khong_thanh_vien_bang_0(c):
    g = await _nhom(c, "RONG")
    assert await _dem_nhom(c, g) == {"publish_count": 0, "approved_count": 0, "used": 0, "held": 0}
    # Nhóm không có trong CSDL: cũng bốn số 0, không lỗi.
    assert await _dem_nhom(c, 987654321) == {"publish_count": 0, "approved_count": 0, "used": 0, "held": 0}


async def test_hai_cach_dem_lech_thi_dem_so_em_khac_nhau_va_bang_sigma_tung_o(c):
    """Nhóm chỉ có X. Hai em NV trúng ở X nhưng lead ở Y ⇒ công bố 2, Phê duyệt cũ 0. Một em lead X, NV trúng ở Y ⇒
    Phê duyệt cũ 1. Một em có QĐ hiệu lực chụp X ⇒ +1 cả hai cách. ⇒ công bố 3, Phê duyệt cũ 2, đã dùng 4 (bốn em khác nhau)."""
    g = await _nhom(c, "NX", "X")
    await _hs(c, "approved", o="Y", nv="X")
    await _hs(c, "confirmed", o="Y", nv="X")
    await _hs(c, "approved", o="X", nv="Y")
    p = await _hs(c, "submitted")
    await _ghi_nhan(c, [p], "X")
    dem = await _dem_nhom(c, g)
    assert dem == {"publish_count": 3, "approved_count": 2, "used": 4, "held": 0}
    assert (dem["publish_count"], dem["approved_count"]) == await _sigma_mot_o(c, ["X"])


async def test_nhom_hai_nganh_bang_sigma_tung_o_va_khong_dem_ho_so_rut(c):
    g = await _nhom(c, "NXY", "X", "Y")
    await _hs(c, "approved", o="X", nv="X")
    await _hs(c, "approved", o="Y", kieu_cu="Y")
    await _hs(c, "submitted", o="X", nv="X")  # không chiếm chỗ
    rut = await _hs(c, "withdrawn")
    cho = await _hs(c, "withdrawal_pending")
    await _ghi_nhan(c, [rut, cho], "Y")  # rút hẳn trả chỗ; chờ hoàn vẫn giữ
    dem = await _dem_nhom(c, g)
    assert dem == {"publish_count": 3, "approved_count": 3, "used": 3, "held": 0}
    assert (dem["publish_count"], dem["approved_count"]) == await _sigma_mot_o(c, ["X", "Y"])


async def test_63_hai_em_o_hai_cach_dem_khac_nhau_thi_dung_hai_cho(c):
    """X: một em CHỈ cách công bố thấy (NV trúng ở X, khách trống ngành), một em CHỈ cách Phê duyệt cũ thấy (khách ở X, hồ sơ kiểu cũ không
    có đường xét) ⇒ mỗi cách đếm 1 mà đã dùng 2. Y có một em của riêng nó ⇒ không lẫn số với X."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs(c, "admitted", nv="X")
    await _hs(c, "approved", o="X")
    await _hs(c, "confirmed", o="Y", kieu_cu="Y")
    assert await _ba_so(c, nx, "X") == (1, 1, 2)
    assert await _ba_so(c, ny, "Y") == (1, 1, 1)


async def test_63_sau_em_moi_em_chi_mot_nhanh_thay_thi_dung_sau_cho(c):
    """Sáu em ở X, mỗi em chỉ MỘT nhánh của "đã dùng" thấy ⇒ bỏ nhánh nào, ở câu nào, cũng thiếu đúng một em. Dòng bộ thiếu khoá là dữ liệu sửa
    tay (đường ghi chặn), dùng ở đây để tách hai nhánh theo Quyết định. Y không có ai."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs(c, "admitted", nv="X")  # công bố, nhiều nguyện vọng
    await _hs(c, "approved", kieu_cu="X")  # công bố, kiểu cũ
    await _ghi_nhan(c, [await _hs(c, "submitted")], "X", thieu="offering_id")  # Quyết định, còn khoá học vụ
    await _hs(c, "approved", o="X")  # Phê duyệt cũ
    await _ghi_nhan(c, [await _hs(c, "submitted")], "X", thieu="academic_info_id")  # Quyết định, còn khoá loại hình + năm
    await _hs_nv(c, "approved", (1, "X"))  # nguyện vọng thứ nhất
    assert await _ba_so(c, nx, "X") == (3, 2, 6)
    assert await _ba_so(c, ny, "Y") == (0, 0, 0)


@pytest.mark.parametrize("khach, y", [("Y", (0, 1, 1)), (None, (0, 0, 0))], ids=["khach_lech_nganh", "khach_trong_nganh"])
async def test_76_duyet_bang_nut_cu_thi_tinh_o_nguyen_vong_thu_nhat(c, khach, y):
    """Nút Phê duyệt cũ không ghi nguyện vọng nào thành trúng ⇒ hai cách đếm đều không thấy em ở X, nơi em xét nguyện vọng thứ nhất. Thứ
    nhất = ``display_order`` NHỎ NHẤT: ở đây là 2, và chèn SAU nguyện vọng ở Y ⇒ không phải "bằng 1", không phải id nhỏ nhất. Y chỉ tính em
    khi khách ghi Y; nguyện vọng thứ hai không chiếm chỗ nào."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs_nv(c, "approved", (3, "Y"), (2, "X"), o=khach)
    assert await _ba_so(c, nx, "X") == (0, 0, 1)
    assert await _ba_so(c, ny, "Y") == y


@pytest.mark.parametrize("status", ["approved", "overridden", "admitted", "confirmed", "enrolled"])
async def test_76_moi_trang_thai_chiem_cho_deu_tinh_o_nguyen_vong_thu_nhat(c, status):
    """Duyệt bằng nút cũ rồi đi tiếp (xác nhận nhập học, ghi danh, …) thì vẫn không nguyện vọng nào thành trúng ⇒ em giữ chỗ ở nguyện vọng thứ
    nhất suốt. Khách trống ngành ⇒ không cách đếm nào khác thấy em."""
    nx = await _nhom(c, "NX", "X")
    await _hs_nv(c, status, (1, "X"))
    assert await _ba_so(c, nx, "X") == (0, 0, 1)


async def test_76_nguyen_vong_thu_nhat_o_nam_khac_thi_khong_chiem_cho_cua_nam_ay(c):
    """Em năm 2026 đã duyệt bằng nút cũ, rồi học vụ của X bị dời sang 2027 (cổng dời năm không hỏi hồ sơ nào đang chọn ngành ấy) ⇒ chỉ tiêu
    2027 của X không tính em, ở cả hai câu đếm. Em năm 2027 chọn X thì tính."""
    await _hs_nv(c, "approved", (1, "X"))
    await _x(c, "UPDATE offering_academic_info SET academic_year = 2027 WHERE id = :i", i=c.info["X"]["ai"])
    nx = await _nhom(c, "NX", "X", nam=2027)
    assert await _ba_so(c, nx, "X") == (0, 0, 0)
    await _hs_nv(c, "approved", (1, "X"), nam=2027)
    assert await _ba_so(c, nx, "X") == (0, 0, 1)


async def test_76_trung_nguyen_vong_hai_thi_khong_chiem_cho_o_nguyen_vong_mot(c):
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs_nv(c, "admitted", (1, "X"), (2, "Y"), trung=2)
    assert await _ba_so(c, nx, "X") == (0, 0, 0)
    assert await _ba_so(c, ny, "Y") == (1, 0, 1)


@pytest.mark.parametrize("status", ["submitted", "resubmitted", "reviewing", "withdrawal_pending"])
async def test_76_em_con_cho_xet_thi_chua_chiem_cho(c, status):
    nx = await _nhom(c, "NX", "X")
    await _hs_nv(c, status, (1, "X"))
    assert await _ba_so(c, nx, "X") == (0, 0, 0)


async def test_76_em_da_co_quyet_dinh_thi_chi_tinh_theo_khoa_chup(c):
    """Em đã duyệt, nguyện vọng thứ nhất ở Y, Quyết định hiệu lực chụp X ⇒ một chỗ ở X, không chỗ nào ở Y (ảnh chụp thắng, như hai cách
    đếm cũ)."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    p = await _hs_nv(c, "approved", (1, "Y"))
    await _ghi_nhan(c, [p], "X")
    assert await _ba_so(c, nx, "X") == (1, 1, 1)
    assert await _ba_so(c, ny, "Y") == (0, 0, 0)


async def test_93_em_tinh_o_hai_nganh_cung_nhom_thi_nhom_chi_tinh_mot(c):
    """NV trúng ở X, khách ở Y, X và Y cùng nhóm: ngành X tính em, ngành Y tính em, nhóm tính MỘT — "đã dùng" của nhóm KHÔNG phải tổng "đã
    dùng" của các ngành."""
    g = await _nhom(c, "NXY", "X", "Y")
    await _hs(c, "approved", o="Y", nv="X")
    async with AsyncSession(bind=c) as db:
        nganh = await qos.count_by_academic_infos(db, academic_info_ids=[c.info["X"]["ai"], c.info["Y"]["ai"]])
    assert nganh == {
        c.info["X"]["ai"]: {"publish_count": 1, "approved_count": 0, "used": 1, "held": 0},
        c.info["Y"]["ai"]: {"publish_count": 0, "approved_count": 1, "used": 1, "held": 0},
    }
    assert await _dem_nhom(c, g) == {"publish_count": 1, "approved_count": 1, "used": 1, "held": 0}


async def test_mot_cau_sql(c):
    """F260: cả hai cách đếm trong MỘT câu ⇒ một ảnh chụp READ COMMITTED."""
    g = await _nhom(c, "N1CAU", "X", "Y")
    cau = []

    def _ghi(conn, cursor, statement, parameters, context, executemany):
        cau.append(statement)

    event.listen(csdl.engine.sync_engine, "before_cursor_execute", _ghi)
    try:
        await _dem_nhom(c, g)
    finally:
        event.remove(csdl.engine.sync_engine, "before_cursor_execute", _ghi)
    assert len(cau) == 1, cau
