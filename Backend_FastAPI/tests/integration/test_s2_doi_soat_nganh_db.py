# -*- coding: utf-8 -*-
"""S2 — đối soát em chưa rõ ngành (``quota_occupancy_service.unclear_major_occupants``) trên PostgreSQL thật; thiết kế S2 + S3 §14.

Không biết chắc em ở ngành nào thì không biết nhóm nào đang thiếu một chỗ ⇒ đề xuất và khoá lần xét phải dừng, nêu đúng mã hồ sơ. Mỗi ca một
tình huống, kết quả mong VIẾT TAY; số đầu tên ca là số ca ở §19:

* 75 — em chiếm chỗ mà không ngành nào của năm đếm (``not_counted``);
* 85 — em có thể đã được đếm, nhưng các khoá còn đọc được nói hai ngành hoặc hai năm (``keys_conflict``); mỗi ca lệch đúng MỘT khoá;
* tính chất — dữ liệu phủ mọi kiểu hồ sơ, so với đếm tay TỪNG EM: em được đếm hợp em bị nêu = em chiếm chỗ.

Dòng bộ thiếu khoá hay lệch chuỗi là dữ liệu cũ hoặc sửa tay (đường ghi hiện nay chặn) ⇒ ca kiểm sửa thẳng hàng trong CSDL.
"""
import json
import random
from typing import Any, NamedTuple, Optional, Tuple

import pytest
from sqlalchemy import and_, union
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.services import quota_occupancy_service as qos
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa
from tests.integration.test_gd2a_count_by_group_db import _dem_nhom, _hs_nv, _nhom
from tests.integration.test_quota_occupancy_db import _ghi_nhan, _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration

KHONG_DEM, MAU_THUAN = "not_counted", "keys_conflict"
#: Mã của một hàng đã bị xoá. Mười chữ số, vẫn là mã hợp lệ của cột ``integer``: học vụ và đường xét của năm sau lấy mã ngay dưới nó, nên ca
#: nào dùng hai thứ ấy cũng đo luôn "khoá mười chữ số vẫn đọc được".
DA_XOA = 2_000_000_000
#: Chữ ghi ở ``applied_rules`` mà không dẫn tới hàng nào: rỗng, không phải số, lớn hơn mọi mã, dài hơn mọi kiểu số nguyên, số kèm khoảng
#: trắng Unicode (PostgreSQL không ép ra số được).
CHU_HONG = ("", "không rõ", "12345678901", "9" * 20, "\u20037", "7\u00a0")


async def _neu(c, nam=2026):
    """{mã hồ sơ: nguyên nhân} mà phép đối soát nêu ở năm ``nam``."""
    async with AsyncSession(bind=c) as db:
        ra = await qos.unclear_major_occupants(db, academic_year=nam)
    assert [e.profile_id for e in ra] == sorted({e.profile_id for e in ra}), "mỗi em một dòng, xếp theo mã hồ sơ: %s" % ra
    return dict(ra)


def _kiem(ra, mong):
    assert ra == mong, "đối soát nêu (ra, mong): %s" % ((ra, mong),)


async def _chep(c, bang, mau, hang):
    """Chép hàng ``mau`` của ``bang`` thành nhiều hàng, mỗi hàng đổi vài cột ({tên cột: giá trị}) ⇒ không phải kê lại các cột bắt buộc."""
    await _x(
        c,
        "INSERT INTO %s SELECT moi.* FROM %s goc CROSS JOIN jsonb_array_elements(CAST(:ds AS jsonb)) doi "
        "CROSS JOIN LATERAL jsonb_populate_record(goc, doi) moi WHERE goc.id = :mau" % (bang, bang),
        ds=json.dumps(hang), mau=mau,
    )


async def _x_nam_sau(c):
    """X của năm 2027: cùng loại hình với X (mỗi năm một học vụ), kèm một đường xét. Trả (học vụ, đường xét)."""
    ai, path = c.info["X"]["ai"], c.info["X"]["path"]
    await _chep(c, "offering_academic_info", ai, [{"id": DA_XOA - 1, "academic_year": 2027}])
    await _chep(c, "admission_path", path, [{"id": DA_XOA - 2, "academic_info_id": DA_XOA - 1, "criteria_id": None}])
    return DA_XOA - 1, DA_XOA - 2


async def _quyet_dinh(c, **khoa):
    """Em "Đã nộp" có Quyết định hiệu lực; dòng bộ mang đủ khoá của X, trừ những cột sửa tay ở ``khoa``."""
    p = await _hs(c, "submitted")
    _, (dong,) = await _ghi_nhan(c, [p], "X")
    if khoa:
        await _x(
            c,
            "UPDATE council_document_set_row SET %s WHERE id = (SELECT set_row_id FROM council_decision_row WHERE id = :dong)"
            % ", ".join("%s = :%s" % (k, k) for k in khoa),
            dong=dong, **khoa,
        )
    return p


async def _luat_cu(c, p, **khoa):
    """Hồ sơ kiểu cũ: những khoá ghi ở ``applied_rules``."""
    await _x(c, "UPDATE admission_profile SET applied_rules = CAST(:r AS jsonb) WHERE id = :p", r=json.dumps(khoa), p=p)


async def _doi_duong_nguyen_vong(c, p, duong):
    await _x(c, "UPDATE admission_profile_choice SET admission_path_id = :d WHERE admission_profile_id = :p", d=duong, p=p)


# ═══════════════════════════════ 75 — không ngành nào của năm đếm ═══════════════════════════
async def test_75_quyet_dinh_ma_dong_bo_khong_cho_ra_nganh_nao(c):
    """Dòng bộ chỉ còn đường xét. Không cách đếm nào theo đường xét ⇒ không ngành nào đếm em."""
    p = await _quyet_dinh(c, academic_info_id=None, offering_id=None)
    _kiem(await _neu(c), {p: KHONG_DEM})


async def test_75_da_duyet_ma_khong_co_nguyen_vong_nao(c):
    p = await _hs(c, "approved")
    await _x(c, "UPDATE admission_profile SET uses_choice_engine = true WHERE id = :p", p=p)
    _kiem(await _neu(c), {p: KHONG_DEM})


async def test_75_kieu_cu_mat_duong_xet_khach_trong_nganh(c):
    """Đường xét đã bị xoá, khách trống ngành. Hồ sơ còn ghi mã học vụ thì cũng vậy: không cách đếm nào đọc mã ấy."""
    p, con_ma = await _hs(c, "approved"), await _hs(c, "approved")
    await _luat_cu(c, p, admission_path_id=DA_XOA)
    await _luat_cu(c, con_ma, admission_path_id=DA_XOA, academic_info_id=c.info["X"]["ai"])
    _kiem(await _neu(c), {p: KHONG_DEM, con_ma: KHONG_DEM})


async def test_75_kieu_cu_ghi_duong_xet_khong_doc_duoc(c):
    """Nêu đúng từng em hỏng. Một hồ sơ hỏng không được làm hỏng câu hỏi hay câu đếm của cả năm: em lành vẫn được đếm, em hỏng mà khách có
    ngành thì đếm ở ngành ấy."""
    nx, x = await _nhom(c, "NX", "X"), c.info["X"]
    await _hs(c, "approved", kieu_cu="X")
    hong = [await _hs(c, "approved") for _ in CHU_HONG]
    con_nganh = [await _hs(c, "approved", o="X") for _ in CHU_HONG]
    for ds in (hong, con_nganh):
        for p, chu in zip(ds, CHU_HONG):
            await _luat_cu(c, p, admission_path_id=chu)
    _kiem(await _neu(c), {p: KHONG_DEM for p in hong})
    async with AsyncSession(bind=c) as db:
        ra = (
            (await _dem_nhom(c, nx))["used"],
            await qos.count_by_path(db, admission_path_id=x["path"]),
            await qos.count_by_academic_info(db, academic_info_id=x["ai"]),
            await qos.profile_quota_cells(db, hong),
            await qos.major_claims(db, hong),
        )
    assert ra == (1 + len(CHU_HONG), 1, 1, (set(), set()), {}), ra


@pytest.mark.parametrize("khuon", ["+%d", " %d ", "\t\r\n%d\v\f", "  +%d\n"], ids=["dau_cong", "khoang_trang", "moi_khoang_trang", "ca_hai"])
async def test_75_kieu_cu_ghi_so_kem_dau_cong_hay_khoang_trang_van_duoc_dem(c, khuon):
    """PostgreSQL vẫn ép các chữ này ra đúng số. Em chỉ còn khoá ấy (khách trống ngành): đọc không ra là em rơi khỏi số đã dùng."""
    nx, x = await _nhom(c, "NX", "X"), c.info["X"]
    p = await _hs(c, "approved")
    await _luat_cu(c, p, admission_path_id=khuon % x["path"])
    async with AsyncSession(bind=c) as db:
        ra = (
            (await _dem_nhom(c, nx))["used"],
            await qos.count_by_path(db, admission_path_id=x["path"]),
            await qos.count_by_academic_info(db, academic_info_id=x["ai"]),
        )
    assert (ra, await _neu(c)) == ((1, 1, 1), {})


async def test_75_da_rut_thi_khong_neu(c):
    p = await _quyet_dinh(c, academic_info_id=None, offering_id=None)
    await _x(c, "UPDATE admission_profile SET status = 'withdrawn' WHERE id = :p", p=p)
    _kiem(await _neu(c), {})


async def test_75_con_mot_nganh_dem_thi_khong_neu(c):
    """Kiểu cũ mất đường xét mà khách có ngành; Quyết định thiếu khoá học vụ mà còn loại hình: mỗi em vẫn được một ngành đếm."""
    await _luat_cu(c, await _hs(c, "approved", o="X"), admission_path_id=DA_XOA)
    await _quyet_dinh(c, academic_info_id=None)
    _kiem(await _neu(c), {})


# ═══════════════════════════════ 85 — các khoá nói khác nhau ════════════════════════════════
async def test_85_duong_xet_nganh_nay_loai_hinh_nganh_kia(c):
    """Dòng bộ thiếu học vụ, đường xét thuộc X, loại hình trỏ Y ⇒ em được đếm ở Y. Nhóm của X đã đầy mà số đếm không có em: chỉ hỏi "có
    ngành nào đếm em không" thì không ai biết nhóm ấy có thể đã vượt."""
    nx = await _nhom(c, "NX", "X")
    await _hs(c, "approved", o="X", nv="X")
    p = await _quyet_dinh(c, academic_info_id=None, offering_id=c.info["Y"]["off"])
    assert (await _dem_nhom(c, nx))["used"] == 1
    _kiem(await _neu(c), {p: MAU_THUAN})


async def test_85_hoc_vu_khac_loai_hinh(c):
    p = await _quyet_dinh(c, offering_id=c.info["Y"]["off"])
    _kiem(await _neu(c), {p: MAU_THUAN})


async def test_85_hoc_vu_khac_nam(c):
    """Học vụ cùng loại hình nhưng của năm sau: nêu ở CẢ HAI năm, vì chưa biết năm nào đúng."""
    ai27, _ = await _x_nam_sau(c)
    p = await _quyet_dinh(c, academic_info_id=ai27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


async def test_85_duong_xet_khac_nam(c):
    _, duong27 = await _x_nam_sau(c)
    p = await _quyet_dinh(c, admission_path_id=duong27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


async def test_85_chon_nganh_nam_khac_roi_cong_bo(c):
    """Em năm 2026 có nguyện vọng trúng ở học vụ 2027: cách công bố đếm em ở 2027. Ở 2026 em vừa không ngành nào đếm vừa lệch năm ⇒ ghi
    là khoá nói khác nhau."""
    _, duong27 = await _x_nam_sau(c)
    p = await _hs(c, "admitted", nv="X")
    await _doi_duong_nguyen_vong(c, p, duong27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


async def test_85_chon_nganh_nam_khac_roi_duyet_bang_nut_cu(c):
    _, duong27 = await _x_nam_sau(c)
    p = await _hs_nv(c, "approved", (1, "X"))
    await _doi_duong_nguyen_vong(c, p, duong27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


async def test_85_kieu_cu_tro_duong_xet_nam_khac(c):
    _, duong27 = await _x_nam_sau(c)
    p = await _hs(c, "approved", o="X")
    await _luat_cu(c, p, admission_path_id=duong27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


@pytest.mark.parametrize(
    "khoa",
    [{"admission_path_id": None}, {"admission_path_id": DA_XOA}, {"academic_info_id": None}, {"academic_info_id": DA_XOA}, {"offering_id": None}],
    ids=["trong_duong_xet", "duong_xet_da_xoa", "trong_hoc_vu", "hoc_vu_da_xoa", "trong_loai_hinh"],
)
async def test_85_mat_mot_khoa_ma_cac_khoa_con_lai_khop_thi_khong_neu(c, khoa):
    await _quyet_dinh(c, **khoa)
    _kiem(await _neu(c), {})


async def test_85_nganh_o_khach_lech_nguyen_vong_thi_khong_neu(c):
    """Em được tính ở cả hai ngành rồi, và chuyện ấy xảy ra thường: đã công bố, duyệt bằng nút cũ, hồ sơ kiểu cũ."""
    await _hs(c, "admitted", o="Y", nv="X")
    await _hs_nv(c, "approved", (1, "X"), o="Y")
    await _hs(c, "approved", o="Y", kieu_cu="X")
    _kiem(await _neu(c), {})


# Hồ sơ kiểu cũ còn mã học vụ ở ``applied_rules``: không cách đếm nào đọc nó, nên nó nói khác nơi đang đếm em thì phải nêu.
async def test_85_kieu_cu_ma_hoc_vu_khac_duong_xet(c):
    p = await _hs(c, "approved")
    await _luat_cu(c, p, admission_path_id=c.info["X"]["path"], academic_info_id=c.info["Y"]["ai"])
    _kiem(await _neu(c), {p: MAU_THUAN})


async def test_85_kieu_cu_mat_duong_xet_ma_hoc_vu_khac_nganh_o_khach(c):
    """Mất đường xét thì em chỉ còn được đếm ở ngành ghi trên khách (Y), trong khi mã học vụ nói X."""
    p = await _hs(c, "approved", o="Y")
    await _luat_cu(c, p, admission_path_id=DA_XOA, academic_info_id=c.info["X"]["ai"])
    _kiem(await _neu(c), {p: MAU_THUAN})


async def test_85_kieu_cu_ma_hoc_vu_khac_nam(c):
    ai27, _ = await _x_nam_sau(c)
    p = await _hs(c, "approved", o="X")
    await _luat_cu(c, p, admission_path_id=DA_XOA, academic_info_id=ai27)
    _kiem({nam: await _neu(c, nam) for nam in (2026, 2027)}, {2026: {p: MAU_THUAN}, 2027: {p: MAU_THUAN}})


async def test_85_kieu_cu_ma_hoc_vu_khop_hoac_khong_doc_duoc_thi_khong_neu(c):
    """Khớp đường xét (dù khách ghi ngành khác); mất đường xét mà khớp ngành ở khách; chữ không phải số; trỏ học vụ đã xoá."""
    x, mat = c.info["X"], {"admission_path_id": DA_XOA}
    await _luat_cu(c, await _hs(c, "approved", o="Y"), admission_path_id=x["path"], academic_info_id=x["ai"])
    await _luat_cu(c, await _hs(c, "approved", o="X"), **mat, academic_info_id=str(x["ai"]))
    for hong in (*CHU_HONG, DA_XOA):
        await _luat_cu(c, await _hs(c, "approved", o="X"), **mat, academic_info_id=hong)
    _kiem(await _neu(c), {})


# ═══════════════════════════════ câu báo: em đang ghi ngành nào ════════════════════════════
async def test_neu_moi_nganh_ma_mot_khoa_cua_em_tro_toi(c):
    """Mỗi em chỉ còn đúng một khoá nói ra một ngành, nên bỏ sót khoá nào là thấy ngay. Em có Quyết định thì chỉ nghe Quyết định."""
    x, y = c.info["X"], c.info["Y"]
    trong = {"admission_path_id": None, "academic_info_id": None, "offering_id": None}
    mong = {
        await _quyet_dinh(c, **{**trong, "academic_info_id": x["ai"]}): (x["ai"],),
        await _quyet_dinh(c, **{**trong, "admission_path_id": x["path"]}): (x["ai"],),
        await _quyet_dinh(c, **{**trong, "offering_id": x["off"]}): (x["ai"],),
        await _hs_nv(c, "submitted", (1, "X"), (2, "Y"), trung=2): (y["ai"],),
        await _hs_nv(c, "approved", (2, "Y"), (1, "X")): (x["ai"],),
        await _hs(c, "approved", o="Y"): (y["ai"],),
    }
    await _x(c, "UPDATE lead SET offering_id = :o WHERE id = (SELECT lead_id FROM admission_profile WHERE id = :p)", o=y["off"], p=min(mong))
    theo_duong, theo_ma, hai_nganh, khong_ghi, khong_hoi = [await _hs(c, "approved") for _ in range(5)]
    await _luat_cu(c, theo_duong, admission_path_id=x["path"])
    await _luat_cu(c, theo_ma, admission_path_id=DA_XOA, academic_info_id=y["ai"])
    await _luat_cu(c, hai_nganh, admission_path_id=x["path"], academic_info_id=y["ai"])
    await _luat_cu(c, khong_ghi, admission_path_id=DA_XOA, academic_info_id="không rõ")
    await _luat_cu(c, khong_hoi, admission_path_id=x["path"])
    mong.update({theo_duong: (x["ai"],), theo_ma: (y["ai"],), hai_nganh: tuple(sorted((x["ai"], y["ai"])))})
    async with AsyncSession(bind=c) as db:
        ra = await qos.major_claims(db, [*mong, khong_ghi, DA_XOA])
        assert await qos.major_claims(db, []) == {}
    assert ra == mong, "ngành đang ghi (ra, mong): %s" % ((ra, mong),)


# ═══════════════════════════════ tính chất: được đếm hợp bị nêu = chiếm chỗ ═════════════════
SO_NAM, CHIEM_CHO = 30, ("approved", "overridden", "admitted", "confirmed", "enrolled")
#: Loại hình không mở năm nào.
LA = 9
O = Tuple[int, int]  # một ô = (năm, loại hình 0–3)


class EmGia(NamedTuple):
    """Dữ kiện thô của một em. Ô ``"xoá"`` = khoá trỏ hàng đã xoá, ``None`` = khoá trống."""

    nam: int
    trang_thai: str
    khach: Optional[int]
    kieu_cu: bool = False
    nguyen_vong: Tuple[Tuple[O, str], ...] = ()  #: theo thứ tự nguyện vọng
    duong: Any = None  #: kiểu cũ: đường xét ghi ở ``applied_rules``
    hoc_vu: Any = None  #: kiểu cũ: mã học vụ ghi ở ``applied_rules``
    bo: Any = None  #: có Quyết định: (năm, đường xét, học vụ, loại hình) ở dòng bộ
    giu: Optional[O] = None  #: đang giữ chỗ: ô cuối


def _moi_kieu(nam, sau, k, khac):
    """Mọi kiểu hồ sơ gặp được, viết quanh ô ``x`` = (nam, k): {tên: các trường của ``EmGia``}. ``y``: ngành khác cùng năm; ``sau``: năm khác."""
    x, y, x_sau, y_sau = (nam, k), (nam, khac), (sau, k), (sau, khac)
    cho = {"trang_thai": "submitted"}
    cu = {"kieu_cu": True}
    return {
        "công bố": {"nguyen_vong": ((y, "rejected"), (x, "admitted"))},
        "duyệt nút cũ": {"nguyen_vong": ((x, "pending"), (y, "pending"))},
        "còn chờ xét": {"nguyen_vong": ((x, "pending"),), **cho},
        "không nguyện vọng": {},
        "công bố, năm khác": {"nguyen_vong": ((y_sau, "admitted"),)},
        "duyệt nút cũ, năm khác": {"nguyen_vong": ((y_sau, "pending"), (x, "pending"))},
        "duyệt nút cũ, nguyện vọng hai năm khác": {"nguyen_vong": ((x, "pending"), (y_sau, "pending"))},
        "kiểu cũ": {**cu, "duong": x},
        "kiểu cũ, năm khác": {**cu, "duong": y_sau},
        "kiểu cũ, đường đã xoá": {**cu, "duong": "xoá"},
        "kiểu cũ, trống đường": cu,
        "kiểu cũ, mã học vụ khớp": {**cu, "duong": x, "hoc_vu": x},
        "kiểu cũ, mã học vụ khác": {**cu, "duong": x, "hoc_vu": y},
        "kiểu cũ, mã học vụ năm khác": {**cu, "duong": x, "hoc_vu": x_sau},
        "kiểu cũ, mất đường còn mã": {**cu, "duong": "xoá", "hoc_vu": x},
        "kiểu cũ, mất đường, mã năm khác": {**cu, "hoc_vu": x_sau},
        "kiểu cũ, mã đã xoá": {**cu, "duong": x, "hoc_vu": "xoá"},
        "giữ chỗ": {"giu": x, "nguyen_vong": ((x, "pending"),), **cho},
        "giữ chỗ, đã công bố": {"giu": x, "nguyen_vong": ((x, "admitted"),)},
        "giữ chỗ, đã duyệt": {"giu": x, "nguyen_vong": ((x, "pending"),)},
        "giữ chỗ, có Quyết định": {"giu": x, "bo": (nam, x, x, k), **cho},
        "Quyết định": {"bo": (nam, x, x, k), **cho},
        "Quyết định, đang duyệt ở ngành khác": {"bo": (nam, x, x, k), "nguyen_vong": ((y, "admitted"),)},
        "chỉ còn đường": {"bo": (nam, x, None, None), **cho},
        "trống học vụ": {"bo": (nam, x, None, k), **cho},
        "trống loại hình": {"bo": (nam, x, x, None), **cho},
        "trống đường": {"bo": (nam, None, x, k), **cho},
        "đường đã xoá": {"bo": (nam, "xoá", x, k), **cho},
        "chỉ còn loại hình lạ": {"bo": (nam, None, None, LA), **cho},
        "lệch loại hình": {"bo": (nam, x, x, khac), **cho},
        "loại hình lạ": {"bo": (nam, x, x, LA), **cho},
        "học vụ năm khác": {"bo": (nam, x, y_sau, LA), **cho},
        "học vụ năm khác, cùng loại hình": {"bo": (nam, x, x_sau, k), **cho},
        "đường ngành khác, trống học vụ": {"bo": (nam, y, None, k), **cho},
        "đường ngành khác": {"bo": (nam, y, x, k), **cho},
        "đường năm khác, trống học vụ": {"bo": (nam, x_sau, None, k), **cho},
        "năm ở dòng bộ khác": {"bo": (sau, x, x, k), **cho},
    }


def _sinh():
    """Mỗi kiểu bốn em, khách ghi: đúng ngành, ngành khác, loại hình lạ, trống. Em có Quyết định hoặc đang giữ chỗ thêm một em đã rút và một
    em chờ hoàn để rút. Rải đều ra ``SO_NAM`` năm."""
    rng, ds = random.Random(20), []
    for ten in _moi_kieu(3000, 3001, 0, 1):
        for bien_the in ("đúng", "khác", "lạ", "trống", "withdrawn", "withdrawal_pending"):
            nam = 3000 + len(ds) % SO_NAM
            k, khac = rng.sample(range(4), 2)
            truong = _moi_kieu(nam, 3000 + (nam - 2999) % SO_NAM, k, khac)[ten]
            if bien_the.startswith("withdraw"):
                if not ({"bo", "giu"} & set(truong)):
                    continue
                truong = {**truong, "trang_thai": bien_the}
            khach = {"đúng": k, "khác": khac, "lạ": LA}.get(bien_the)
            ds.append(EmGia(**{"nam": nam, "trang_thai": rng.choice(CHIEM_CHO), "khach": khach, **truong}))
    return ds


def _tinh_tay(e: EmGia):
    """Viết ra giấy từng em, theo lời của §14: ``None`` nếu em không chiếm chỗ, không thì (năm chiếm chỗ, những ô đếm em, những khoá còn đọc
    được — mỗi khoá là (loại hình hoặc ``None``, năm))."""
    la_o = lambda o: isinstance(o, tuple)  # noqa: E731
    khoa = lambda *o: [(x[1], x[0]) for x in o if la_o(x)]  # noqa: E731
    if e.bo is not None:
        nam, duong, hoc_vu, loai = e.bo
        if e.trang_thai == "withdrawn":
            return None
        return nam, {o for o in (hoc_vu, (nam, loai)) if la_o(o) and o[1] in range(4)}, [(loai, nam), *khoa(hoc_vu, duong)]
    if e.giu is not None:
        return None if e.trang_thai == "withdrawn" else (e.giu[0], {e.giu}, khoa(e.giu))
    if e.trang_thai not in CHIEM_CHO:
        return None
    o_khach = {(e.nam, e.khach)} if e.khach in range(4) else set()
    if e.kieu_cu:
        # Mất đường xét thì ngành ở khách là nơi duy nhất còn đếm em ⇒ nó là lời khai phải so với mã học vụ còn ghi ở hồ sơ.
        khach = [(e.khach, e.nam)] if la_o(e.hoc_vu) and not la_o(e.duong) else []
        return e.nam, o_khach | ({e.duong} if la_o(e.duong) else set()), [(None, e.nam), *khoa(e.duong, e.hoc_vu), *khach]
    trung = [o for o, ket_qua in e.nguyen_vong if ket_qua == "admitted"]
    dem = trung or [o for o, _ in e.nguyen_vong[:1]]
    # Duyệt bằng nút cũ: học vụ của nguyện vọng thứ nhất ở năm khác thì không chiếm chỗ ở năm ấy.
    return e.nam, o_khach | {o for o in dem if trung or o[0] == e.nam}, [(None, e.nam), *khoa(*dem)]


def _ma_hoc_vu(o):
    return DA_XOA if o == "xoá" else None if o is None else 5_000_000 + 10 * (o[0] - 3000) + o[1]


def _ma_duong(o):
    return _ma_hoc_vu(o) if o in ("xoá", None) else _ma_hoc_vu(o) + 1_000_000


def _ma_loai_hinh(k):
    return None if k is None else 7_000_000 + k


async def _nap(c, ds):
    """Chép hàng mẫu (dựng bằng khung chung) thành dữ liệu của ``ds``; trả {mã hồ sơ: em} và {ô nhóm: mã nhóm}. Tắt trigger khi nạp: phép
    đếm chỉ đọc hàng, còn hàng hỏng khoá thì đường ghi không tạo ra được. Lùi cùng giao dịch của ca."""
    em = {8_000_000 + i: e for i, e in enumerate(ds)}
    x = c.info["X"]
    mau_nv, mau_qd, mau_giu = await _hs(c, "submitted", nv="X"), await _hs(c, "submitted"), await _hs(c, "submitted")
    _, (dong_qd,) = await _ghi_nhan(c, [mau_qd], "X")
    lx = await dung_lan_xet_da_khoa(c, [EmLanXet(mau_giu, x["ai"], x["off"], x["path"])], nam=2026, dot=c.info["d"]["vong"])

    async def mot(sql, **ts):
        return (await _x(c, sql, **ts)).scalar_one()

    khach = await mot("SELECT lead_id FROM admission_profile WHERE id = :p", p=mau_nv)
    dong_nv = await mot("SELECT id FROM admission_profile_choice WHERE admission_profile_id = :p", p=mau_nv)
    dong_bo = await mot("SELECT set_row_id FROM council_decision_row WHERE id = :r", r=dong_qd)
    dong_khoa = await mot("SELECT id FROM admission_review_row WHERE run_id = :r", r=lx.lock_run_id)
    await _x(c, "SET LOCAL session_replication_role = replica")
    moi_o = [(3000 + i, k) for i in range(SO_NAM) for k in range(4)]
    await _chep(c, "offering_academic_info", x["ai"], [
        {"id": _ma_hoc_vu(o), "academic_year": o[0], "offering_id": _ma_loai_hinh(o[1])} for o in moi_o])
    await _chep(c, "admission_path", x["path"], [
        {"id": _ma_duong(o), "academic_info_id": _ma_hoc_vu(o), "criteria_id": None} for o in moi_o])
    # Mỗi năm hai nhóm, mỗi nhóm hai ngành.
    nhom = {(nam, k // 2): 9_000_000 + 2 * nam + k // 2 for nam, k in moi_o}
    await _x(c, "INSERT INTO admission_quota_table (academic_year) SELECT 3000 + i FROM generate_series(0, :n) i", n=SO_NAM - 1)
    for (nam, i), gid in nhom.items():
        await _x(
            c, "INSERT INTO admission_quota_group (id, academic_year, code, name, ceiling) VALUES (:g, :y, :ma, :ma, 100)",
            g=gid, y=nam, ma="N%d" % i,
        )
        await _x(
            c, "INSERT INTO admission_quota_group_member (group_id, offering_academic_info_id, academic_year) VALUES (:g, :a, :y), (:g, :b, :y)",
            g=gid, y=nam, a=_ma_hoc_vu((nam, 2 * i)), b=_ma_hoc_vu((nam, 2 * i + 1)),
        )
    await _chep(c, "lead", khach, [{"id": p, "offering_id": _ma_loai_hinh(e.khach)} for p, e in em.items()])
    await _chep(c, "admission_profile", mau_nv, [
        {
            "id": p, "lead_id": p, "academic_year": e.nam, "status": e.trang_thai, "uses_choice_engine": not e.kieu_cu, "citizen_id": str(p),
            "applied_rules": {
                k: v for k, v in (("admission_path_id", _ma_duong(e.duong)), ("academic_info_id", _ma_hoc_vu(e.hoc_vu))) if v is not None
            },
        } for p, e in em.items()])
    nv = [
        {"admission_profile_id": p, "admission_path_id": _ma_duong(o), "display_order": 1 + p % 2 + i, "decision": ket_qua}
        for p, e in em.items() for i, (o, ket_qua) in enumerate(e.nguyen_vong)
    ]
    random.Random(21).shuffle(nv)  # mã dòng không theo thứ tự nguyện vọng
    await _chep(c, "admission_profile_choice", dong_nv, [{"id": 8_000_000 + i, **d} for i, d in enumerate(nv)])
    co_qd = {p: e.bo for p, e in em.items() if e.bo is not None}
    await _chep(c, "council_document_set_row", dong_bo, [
        {
            "id": p, "stt": p, "profile_id": p, "academic_year": nam, "admission_path_id": _ma_duong(duong), "academic_info_id": _ma_hoc_vu(hv),
            "offering_id": _ma_loai_hinh(loai),
        } for p, (nam, duong, hv, loai) in co_qd.items()])
    await _chep(c, "council_decision_row", dong_qd, [{"id": p, "stt": p, "profile_id": p, "set_row_id": p} for p in co_qd])
    giu = {p: e.giu for p, e in em.items() if e.giu is not None}
    nam_giu = sorted({o[0] for o in giu.values()})
    await _chep(c, "admission_review_session", lx.session_id, [{"id": nam, "academic_year": nam, "seq_no": 1, "lock_run_id": nam} for nam in nam_giu])
    await _chep(c, "admission_review_row", dong_khoa, [
        {
            "id": p, "run_id": o[0], "profile_id": p, "final_offering_academic_info_id": _ma_hoc_vu(o), "final_offering_id": _ma_loai_hinh(o[1]),
            "final_admission_path_id": _ma_duong(o),
        } for p, o in giu.items()])
    # Bảng vừa có thêm trăm hàng trong giao dịch này. Không thống kê lại thì máy chủ dữ liệu có thể vẫn tưởng bảng trống và chọn cách nối chậm.
    await _x(
        c, "ANALYZE offering_academic_info, admission_path, lead, admission_profile, admission_profile_choice, council_document_set_row, "
        "council_decision_row, admission_review_session, admission_review_row"
    )
    return em, nhom


async def _em_theo_o(db, moi_o):
    """{ô: những em mà bảy nhánh của "đã dùng" đếm ở ô ấy}, hỏi MỘT câu cho mọi ô."""
    oai = models.OfferingAcademicInfo
    nhanh = qos._seat_branches(
        lambda cot: cot == oai.id,
        lambda cot, nam: and_(cot == oai.offering_id, nam == oai.academic_year),
        lambda cot, nam: and_(cot == oai.id, nam == oai.academic_year),
    )
    ra, o_cua = {o: set() for o in moi_o}, {_ma_hoc_vu(o): o for o in moi_o}
    for p, hoc_vu in await db.execute(union(*[qos._profile_ids(q).add_columns(oai.id) for q in nhanh])):
        if hoc_vu in o_cua:
            ra[o_cua[hoc_vu]].add(p)
    return ra


async def test_tinh_chat_duoc_dem_hop_bi_neu_la_moi_em_chiem_cho(c):
    """So với đếm tay từng em: từng ngành, từng nhóm, từng năm. Rồi hai tính chất, trên số của MÁY: em chiếm chỗ nào cũng được đếm hoặc bị
    nêu; và ngành nào có một khoá của em dẫn tới thì hoặc ngành ấy đếm em, hoặc em bị nêu ở năm của ngành ấy."""
    em, nhom = await _nap(c, _sinh())
    tay = {p: t for p, t in ((p, _tinh_tay(e)) for p, e in em.items()) if t is not None}
    moi_o = [(3000 + i, k) for i in range(SO_NAM) for k in range(4)]
    dem_tay = {o: {p for p, (_, dem, _) in tay.items() if o in dem} for o in moi_o}
    neu_tay = {o[0]: {} for o in moi_o}
    for p, (nam, dem, khoa) in tay.items():
        if not any(o[0] == nam for o in dem):
            neu_tay[nam][p] = KHONG_DEM
        if len({n for _, n in khoa}) > 1 or len({k for k, _ in khoa if k is not None}) > 1:
            for _, n in khoa:
                neu_tay[n][p] = MAU_THUAN
    async with AsyncSession(bind=c) as db:
        dem = await _em_theo_o(db, moi_o)
        so = await qos.count_by_academic_infos(db, academic_info_ids=[_ma_hoc_vu(o) for o in moi_o])
        so_nhom = {g: (await qos.count_by_group(db, group_id=g))["used"] for g in nhom.values()}
    neu = {nam: await _neu(c, nam) for nam in neu_tay}
    lech = {o: (dem[o], dem_tay[o]) for o in moi_o if dem[o] != dem_tay[o]}
    assert not lech, "ngành đếm khác đếm tay {(năm, loại hình): (ra, mong)}: %s" % lech
    lech = {
        (nam, p): (neu[nam].get(p), neu_tay[nam].get(p))
        for nam in neu for p in {*neu[nam], *neu_tay[nam]} if neu[nam].get(p) != neu_tay[nam].get(p)
    }
    assert not lech, "đối soát khác đếm tay {(năm, hồ sơ): (ra, mong)}: %s" % lech
    assert {o: so[_ma_hoc_vu(o)]["used"] for o in moi_o} == {o: len(dem_tay[o]) for o in moi_o}
    assert so_nhom == {g: len(dem_tay[nam, 2 * i] | dem_tay[nam, 2 * i + 1]) for (nam, i), g in nhom.items()}
    # Dữ liệu phải đủ hai loại, không thì hai tính chất dưới đây đúng một cách rỗng.
    assert {KHONG_DEM, MAU_THUAN} == {ly_do for theo_nam in neu.values() for ly_do in theo_nam.values()} and len(tay) > 150
    for p, (nam, _, khoa) in tay.items():
        assert p in neu[nam] or any(p in dem[nam, k] for k in range(4)), "em %s chiếm chỗ mà không được đếm, không bị nêu: %s" % (p, em[p])
        for o in {(n, k) for _, n in khoa for k, _ in khoa if k in range(4)}:
            assert p in dem[o] or p in neu[o[0]], "ô %s không đếm em %s mà cũng không nêu: %s" % (o, p, em[p])
    assert set().union(*dem.values(), *neu.values()) == set(tay)
