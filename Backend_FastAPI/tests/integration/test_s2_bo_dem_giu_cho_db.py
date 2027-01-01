# -*- coding: utf-8 -*-
"""S2 — bộ đếm chỗ tính thêm PHẦN C "em đang giữ chỗ" (``quota_occupancy_service``), đo trên PostgreSQL thật với lần xét khoá THẬT
(``tests/fixtures/lan_xet_da_khoa.py`` đi qua đúng các trigger). Số kỳ vọng VIẾT TAY.

Ba phần không chồng nhau: có Quyết định hiệu lực ⇒ B; không thì đang giữ chỗ ⇒ C; không thì đang ở trạng thái chiếm chỗ ⇒ A. Số đầu tên ca
là số ca ở thiết kế S2 + S3 §19:

* 5 — mỗi em đúng MỘT lần. Đo trên hai số đối chiếu, KHÔNG đo trên "đã dùng": số ấy đếm em khác nhau nên đếm đôi vẫn ra 1;
* 6 — sáu hàm đếm cho cùng số khi có chỗ đang giữ, theo ô CUỐI đã chụp ở dòng khoá, không theo giá trị hiện tại của hồ sơ;
* 7 — rút hẳn thì trả chỗ, chờ hoàn để rút thì vẫn giữ;
* 63 — "đã dùng" có nhánh thứ bảy, ở cả câu đếm nhóm lẫn câu đếm mọi ngành;
* 93 — hai câu ấy trả thêm ``held``: trong số "đã dùng", bao nhiêu em mới chỉ đang giữ chỗ.
"""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import quota_occupancy_service as qos
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, mo_khoa
from tests.integration.test_gd2a_count_by_group_db import _nhom
from tests.integration.test_quota_occupancy_db import _dem, _deu, _ghi_nhan, _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration


async def _khoa(c, *em, nam=2026):
    """Một lần xét của năm ``nam`` đã khoá, mỗi em ``(hồ sơ, ô)`` trúng ở ô ấy. Khoá xong thì bảng chỉ tiêu của năm cũng khoá ⇒ dựng nhóm trước."""
    ds = [EmLanXet(pid, c.info[o]["ai"], c.info[o]["off"], c.info[o]["path"]) for pid, o in em]
    return await dung_lan_xet_da_khoa(c, ds, nam=nam, dot=c.info["d"]["vong"])


async def _hai_cau(c, o, nhom):
    """Số của ô ``o`` ở câu đếm nhóm (``nhom`` = nhóm chỉ gồm ô ấy) và ở câu đếm mọi ngành."""
    async with AsyncSession(bind=c) as db:
        theo_nhom = await qos.count_by_group(db, group_id=nhom)
        moi_nganh = await qos.count_by_academic_infos(db, academic_info_ids=[c.info["X"]["ai"], c.info["Y"]["ai"]])
    return {"nhom": theo_nhom, "moi_nganh": moi_nganh[c.info[o]["ai"]]}


def _kiem(ra, mong):
    """Hàm đếm nào lệch thì nêu đích danh kèm (số ra, số mong)."""
    lech = {k: (ra.get(k), mong.get(k)) for k in {**ra, **mong} if ra.get(k) != mong.get(k)}
    assert not lech, "hàm đếm lệch (ra, mong): %s" % lech


async def _kiem_sau_ham(c, o, nhom, n, giu):
    """Cả SÁU hàm đếm cùng thấy ``n`` em ở ô ``o``; hai câu đếm đủ khoá nói thêm ``giu`` em trong số ấy đang giữ chỗ."""
    khuon = {"publish_count": n, "approved_count": n, "used": n, "held": giu}
    _kiem({**await _dem(c, o), **await _hai_cau(c, o, nhom)}, {**_deu(n), "nhom": khuon, "moi_nganh": khuon})


async def test_5_moi_em_dung_mot_lan_trong_ba_phan(c):
    """Hai em ở X mà mọi khoá hiện tại cũng ở X. Em thứ nhất đang giữ chỗ VÀ ở trạng thái chiếm chỗ ⇒ chỉ ở C. Em thứ hai đang giữ chỗ rồi có
    Quyết định hiệu lực ⇒ chỉ ở B. Thiếu một vế loại trừ thì một em thành hai chỗ."""
    nx = await _nhom(c, "NX", "X")
    a_va_c = await _hs(c, "submitted", o="X", nv="X")
    b_va_c = await _hs(c, "submitted", o="X", nv="X")
    await _khoa(c, (a_va_c, "X"), (b_va_c, "X"))
    await _x(c, "UPDATE admission_profile SET status = 'approved' WHERE id = :p", p=a_va_c)
    await _kiem_sau_ham(c, "X", nx, 2, giu=2)
    await _ghi_nhan(c, [b_va_c], "X")
    await _kiem_sau_ham(c, "X", nx, 2, giu=1)


async def test_6_sau_ham_dem_cung_so_khi_co_cho_dang_giu(c):
    """X: một em đã duyệt (A), một em có Quyết định (B), hai em đang giữ chỗ (C) ⇒ bốn chỗ ở cả sáu hàm. Y: một em đang giữ chỗ."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs(c, "approved", o="X", nv="X")
    await _ghi_nhan(c, [await _hs(c, "submitted")], "X")
    lx = await _khoa(c, *[(await _hs(c, "submitted"), o) for o in ("X", "X", "Y")])
    await _kiem_sau_ham(c, "X", nx, 4, giu=2)
    await _kiem_sau_ham(c, "Y", ny, 1, giu=1)
    await mo_khoa(c, lx)
    await _kiem_sau_ham(c, "X", nx, 2, giu=0)
    await _kiem_sau_ham(c, "Y", ny, 0, giu=0)


async def test_6_cho_dang_giu_tinh_theo_o_cuoi_da_chup(c):
    """Khách, đường xét kiểu cũ đều trỏ Y, năm của hồ sơ bị dời sau khi khoá: chỗ đang giữ vẫn ở X, năm 2026, là ô đã chụp."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    p = await _hs(c, "submitted", o="Y", kieu_cu="Y")
    await _khoa(c, (p, "X"))
    await _x(c, "UPDATE admission_profile SET academic_year = 2027 WHERE id = :p", p=p)
    await _kiem_sau_ham(c, "X", nx, 1, giu=1)
    await _kiem_sau_ham(c, "Y", ny, 0, giu=0)
    async with AsyncSession(bind=c) as db:
        assert await qos.count_by_offering_year(db, offering_id=c.info["X"]["off"], academic_year=2027) == 0


async def test_6_loai_mot_em_thi_loai_ca_o_phan_c(c):
    """``exclude_profile_id``: ba hàm nhận nó đều bỏ em đang giữ chỗ khỏi số đếm (ma trận không có tham số ấy)."""
    p, khac = await _hs(c, "submitted"), await _hs(c, "submitted")
    await _khoa(c, (p, "X"), (khac, "X"))
    _kiem(await _dem(c, "X"), _deu(2))
    _kiem(await _dem(c, "X", ex=p), {**_deu(1), "ma_tran": 2})


@pytest.mark.parametrize("status, con_giu", [("withdrawal_pending", 1), ("withdrawn", 0)])
async def test_7_cho_hoan_de_rut_van_giu_rut_han_thi_tra_cho(c, status, con_giu):
    nx = await _nhom(c, "NX", "X")
    p = await _hs(c, "submitted")
    await _khoa(c, (p, "X"))
    await _x(c, "UPDATE admission_profile SET status = :s WHERE id = :p", s=status, p=p)
    await _kiem_sau_ham(c, "X", nx, con_giu, giu=con_giu)


async def test_63_em_dang_giu_cho_vao_da_dung_o_ca_hai_cau(c):
    """X: một em CHỈ cách công bố thấy, một em CHỈ cách Phê duyệt cũ thấy, một em đang giữ chỗ (cả hai cách thấy) ⇒ mỗi cách đếm 2 mà đã
    dùng 3. Y có một em đang giữ chỗ của riêng nó ⇒ hai ngành không lẫn số."""
    nx, ny = await _nhom(c, "NX", "X"), await _nhom(c, "NY", "Y")
    await _hs(c, "admitted", nv="X")
    await _hs(c, "approved", o="X")
    await _khoa(c, (await _hs(c, "submitted"), "X"), (await _hs(c, "submitted"), "Y"))
    x = {"publish_count": 2, "approved_count": 2, "used": 3, "held": 1}
    y = {"publish_count": 1, "approved_count": 1, "used": 1, "held": 1}
    _kiem(await _hai_cau(c, "X", nx), {"nhom": x, "moi_nganh": x})
    _kiem(await _hai_cau(c, "Y", ny), {"nhom": y, "moi_nganh": y})


async def test_63_hai_nganh_cung_nhom_thi_nhom_cong_du_cho_dang_giu(c):
    """Nhóm gồm cả X và Y: hai số đối chiếu cộng theo từng ngành, "đã dùng" đếm em khác nhau (em có nguyện vọng trúng ở X, khách ở Y tính một)."""
    g = await _nhom(c, "NXY", "X", "Y")
    await _hs(c, "approved", o="Y", nv="X")
    await _khoa(c, *[(await _hs(c, "submitted"), o) for o in ("X", "Y", "Y")])
    async with AsyncSession(bind=c) as db:
        nhom = await qos.count_by_group(db, group_id=g)
    _kiem(nhom, {"publish_count": 4, "approved_count": 4, "used": 4, "held": 3})
