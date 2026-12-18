"""GĐ1b — hàng đợi duyệt chéo hiện họ tên + ngày sinh học sinh, người tư vấn, người nhận giấy, tên loại giấy; lọc theo người tư
vấn (``GET /api/admissions/cross-review/queue``). Phạm vi dòng KHÔNG đổi — chỉ thêm thông tin cho dòng người xem vốn đã thấy.

Bố cục: hồ sơ thuộc đơn vị mặc định (lead của cán bộ phụ trách = người nhận giấy), cán bộ chéo ở đơn vị khác được Admin cấp
quyền (``can_bo_cheo``). Người tư vấn = ``lead.assigned_officer_id`` — các ca đổi nó bằng SQL sang cán bộ A / B / (NULL) để người
tư vấn KHÁC người nhận giấy. Mọi phép đọc phản hồi đi qua HTTP thật (Casbin thật).

Bất biến → ca (mỗi ca khoá MỘT bất biến, để biến thể phá riêng của nó chỉ làm đỏ ca ấy):

- dòng đủ trường, người nhận theo "có tệp ⇒ người tải": ``test_dong_hang_doi_…``;
- tên học sinh / cán bộ, chưa phân công: ``test_ten_hoc_sinh_…``, ``test_ten_can_bo_…``, ``test_lead_chua_phan_cong_…``;
- lọc TRƯỚC chia trang: ``test_loc_…_chia_trang_…``; ô chọn TRƯỚC lọc / SAU ``decide``: ``test_o_chon_…``;
- phạm vi: ``test_loc_theo_chinh_nguoi_xem_…``, ``test_khong_quyen_…``;
- không lộ email / tên đăng nhập có ``@``: ``test_ten_can_bo_username_co_a_…``, ``test_ten_can_bo_full_name_co_a_…``,
  ``test_ten_nguoi_duyet_…`` (cùng helper cho danh sách giấy của hồ sơ);
- ``applied_filter`` cùng nguồn với vòng lọc: ``test_applied_filter_…``, ``test_loc_a_khong_co_giay_cua_b_…``.

Phần "chia trang theo hồ sơ" (``page_by``; cuối tệp), mỗi ca khoá MỘT bất biến:

- trang theo hồ sơ cắt NGUYÊN nhóm giấy, hai tổng đúng: ``test_theo_ho_so_trang_cat_nguyen_nhom_…``; hồ sơ nhiều giấy hơn
  ``page_size`` vẫn đủ nhóm: ``test_theo_ho_so_mot_ho_so_nhieu_giay_…``;
- giấy bị ``decide`` loại không vào nhóm / không tính hồ sơ: ``test_theo_ho_so_giay_bi_decide_loai_…``;
- lọc người tư vấn TRƯỚC khi gom: ``test_theo_ho_so_loc_nguoi_tu_van_…``;
- không gửi ``page_by`` = chia theo giấy như trước: ``test_khong_gui_page_by_…``; trang vượt cuối: ``test_trang_vuot_cuoi_…``;
- thứ tự cổng với ``page_by`` lạ: ``test_page_by_la_…``; tập khoá cấp trang: ``test_tap_khoa_cap_trang_…``.
"""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import models
from app.database import AsyncSessionLocal
from tests.api.gd1b_cheo_tro_giup import (  # noqa: F401
    KHONG_TON_TAI,
    THAN_403,
    THAN_404,
    can_bo_cheo,
    cap,
    ho_so,
    mot,
    tao_nguoi,
)
from tests.api.gd1b_lo_tro_giup import ADMISSIONS, CROSS, dn, lo_config, lo_routers, sql  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TEN_HOC_SINH = "Học Sinh Thử Một"
TEN_HOC_SINH_LEAD = "Học Sinh Thử Trên Lead"
NGAY_SINH = date(2008, 3, 9)
TEN_TV = {"a": "Cán Bộ Tư Vấn A", "b": "Cán Bộ Tư Vấn B", "c": "Cán Bộ Tư Vấn C"}
TEN_NHAN_GIAY = "Cán Bộ Nhận Giấy"
TEN_NGUOI_TAI = "Cán Bộ Tải Tệp"
CHUA_PHAN_CONG = "Chưa phân công"


def _tai_khoan(user_id: int) -> str:
    return f"Tài khoản #{user_id}"


async def _dat_ten(user_id: int, *, full_name, username=None) -> None:
    """Đặt ``full_name`` (``None`` ⇒ NULL) và, nếu có, ``username`` của một người dùng bằng SQL — chèn thẳng CSDL để dựng cả
    những giá trị mà lược đồ tạo người dùng không cho (``username`` có ``@``, chỉ toàn dấu cách)."""
    if full_name is None:
        await sql('UPDATE "user" SET full_name = NULL WHERE id = :u', u=user_id)
    else:
        await sql('UPDATE "user" SET full_name = :t WHERE id = :u', t=full_name, u=user_id)
    if username is not None:
        await sql('UPDATE "user" SET username = :t WHERE id = :u', t=username, u=user_id)


async def _giao_tu_van(profile_id: int, user_id) -> None:
    """Đổi người tư vấn của lead của hồ sơ (``None`` ⇒ chưa phân công)."""
    lead_cua_ho_so = "(SELECT lead_id FROM admission_profile WHERE id = :p)"
    if user_id is None:
        await sql(f"UPDATE lead SET assigned_officer_id = NULL WHERE id = {lead_cua_ho_so}", p=profile_id)
    else:
        await sql(f"UPDATE lead SET assigned_officer_id = :u WHERE id = {lead_cua_ho_so}", u=user_id, p=profile_id)


async def _ho_so_tu_van(client, admin_h, officer, cfg, tien_to: str, tu_van_id):
    """Hồ sơ chờ xét có hai giấy A, B đã nhận bản giấy (người nhận = ``officer``), rồi giao cho người tư vấn ``tu_van_id``."""
    p = (await ho_so(client, admin_h, officer, cfg, tien_to=tien_to))[0]
    await _giao_tu_van(p["id"], tu_van_id)
    return p


def _giay_cua(*ho_so_cua_ban) -> set:
    """Tập ``document_row_id`` của hai giấy A, B của các hồ sơ."""
    return {p["docs"][k].id for p in ho_so_cua_ban for k in ("A", "B")}


def _tap_giay(phan_hoi: dict) -> set:
    """Tập ``document_row_id`` của các dòng trong một phản hồi hàng đợi."""
    return {x["document_row_id"] for x in phan_hoi["items"]}


@pytest_asyncio.fixture
async def tu_van(officer_user_in_db, lo_config):
    """Ba cán bộ tư vấn A, B, C (đơn vị của hồ sơ) + một người tải tệp, họ tên cố định; cán bộ phụ trách (người nhận bản giấy)
    cũng có họ tên."""
    unit = lo_config["unit_id"]
    x = {
        "a": await tao_nguoi("dc_ten_tu_van_a", "officer", unit),
        "b": await tao_nguoi("dc_ten_tu_van_b", "officer", unit),
        "c": await tao_nguoi("dc_ten_tu_van_c", "officer", unit),
        "tai": await tao_nguoi("dc_ten_nguoi_tai", "officer", unit),
    }
    for k in ("a", "b", "c"):
        await _dat_ten(x[k]["id"], full_name=TEN_TV[k])
    await _dat_ten(x["tai"]["id"], full_name=TEN_NGUOI_TAI)
    await _dat_ten(officer_user_in_db["id"], full_name=TEN_NHAN_GIAY)
    return x


@pytest_asyncio.fixture
async def kich_ban(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Bốn hồ sơ tạo XEN KẼ A1, B1, A2, U1 (A, B = người tư vấn; U = chưa phân công), mỗi hồ sơ hai giấy ⇒ tám giấy; cán bộ chéo
    được cấp quyền duyệt + từ chối ở đơn vị của hồ sơ. Xen kẽ để ranh giới trang của tập SAU lọc khác ranh giới trang của tập
    TRƯỚC lọc (biến thể "lọc sau chia trang" mới lộ ra). Hồ sơ tạo TRƯỚC khi Admin đăng nhập lại (``cap``)."""
    a1 = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dta1", tu_van["a"]["id"])
    b1 = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dtb1", tu_van["b"]["id"])
    a2 = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dta2", tu_van["a"]["id"])
    u1 = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dtu1", None)
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    return {"A": [a1, a2], "B": [b1], "U": [u1]}


async def _hang_doi(client, nguoi, **tham_so):
    h = await dn(client, nguoi)
    r = await client.get(f"{CROSS}/queue", headers=h, params=tham_so)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------------------------------- ca 1 — dòng đủ trường
async def test_dong_hang_doi_co_ten_hoc_sinh_ngay_sinh_tu_van_nguoi_nhan_va_ten_loai_giay(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Giấy A CÓ tệp ⇒ người nhận = người tải (``uploaded_by``); giấy B không tệp ⇒ người nhận = người nhận bản giấy
    (``paper_submitted_by``). Biến thể phá: người nhận lấy cố định ``paper_submitted_by`` ⇒ đỏ ở giấy A."""
    p = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt1", tu_van["a"]["id"])
    giay_a, giay_b = p["docs"]["A"], p["docs"]["B"]
    await sql(
        "UPDATE admission_profile SET full_name = :t, dob = :d WHERE id = :p", t=TEN_HOC_SINH, d=NGAY_SINH, p=p["id"]
    )
    await sql(
        "UPDATE profile_document SET file_path = :f, uploaded_by = :u WHERE id = :d",
        f="uploads/dc_ten/giay_a.pdf", u=tu_van["tai"]["id"], d=giay_a.id,
    )
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    r = await _hang_doi(client, can_bo_cheo)
    muc = {x["document_row_id"]: x for x in r["items"]}
    assert set(muc) == {giay_a.id, giay_b.id}
    ten_loai = {
        k: await mot("SELECT name FROM config_document_type WHERE code = :c", c=lo_config["codes"][k]) for k in ("A", "B")
    }
    assert all(ten_loai.values()) and ten_loai["A"] != ten_loai["B"]
    for giay, khoa in ((giay_a, "A"), (giay_b, "B")):
        m = muc[giay.id]
        assert m["profile_id"] == p["id"] and m["document_type_code"] == lo_config["codes"][khoa], m
        assert m["student_name"] == TEN_HOC_SINH and m["student_dob"] == "2008-03-09", m
        assert (m["counselor_id"], m["counselor_name"]) == (tu_van["a"]["id"], TEN_TV["a"]), m
        assert m["document_type_name"] == ten_loai[khoa], m
    assert (muc[giay_a.id]["receiver_id"], muc[giay_a.id]["receiver_name"]) == (tu_van["tai"]["id"], TEN_NGUOI_TAI)
    assert (muc[giay_b.id]["receiver_id"], muc[giay_b.id]["receiver_name"]) == (officer_user_in_db["id"], TEN_NHAN_GIAY)


# ---------------------------------------------------------------------------------------------------- ca 2 — tên
async def test_ten_hoc_sinh_lay_cua_ho_so_roi_moi_den_cua_lead(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Hồ sơ có ``full_name`` KHÁC lead ⇒ lấy của hồ sơ (gọn khoảng trắng); hồ sơ rỗng (chỉ dấu cách) ⇒ lấy của lead."""
    co_ten = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2a", tu_van["a"]["id"])
    rong = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2b", tu_van["a"]["id"])
    lead_cua = "(SELECT lead_id FROM admission_profile WHERE id = :p)"
    await sql(f"UPDATE lead SET full_name = :t WHERE id = {lead_cua}", t=TEN_HOC_SINH_LEAD, p=co_ten["id"])
    await sql("UPDATE admission_profile SET full_name = :t WHERE id = :p", t=f"  {TEN_HOC_SINH}  ", p=co_ten["id"])
    await sql(f"UPDATE lead SET full_name = :t WHERE id = {lead_cua}", t=TEN_HOC_SINH_LEAD, p=rong["id"])
    await sql("UPDATE admission_profile SET full_name = :t WHERE id = :p", t="   ", p=rong["id"])
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    r = await _hang_doi(client, can_bo_cheo)
    ten = {}
    for x in r["items"]:
        ten.setdefault(x["profile_id"], set()).add(x["student_name"])
    assert ten == {co_ten["id"]: {TEN_HOC_SINH}, rong["id"]: {TEN_HOC_SINH_LEAD}}


async def test_ten_can_bo_lay_full_name_roi_username_roi_tai_khoan_id_va_khong_lo_email(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Người tư vấn A: ``full_name`` NULL ⇒ ``username``. Người tư vấn B: ``full_name`` NULL + ``username`` chỉ dấu cách ⇒
    "Tài khoản #id". Người nhận giấy: ``full_name`` NULL ⇒ ``username``. Phản hồi không chứa email của ai."""
    pa = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2c", tu_van["a"]["id"])
    pb = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2d", tu_van["b"]["id"])
    await _dat_ten(tu_van["a"]["id"], full_name=None)
    await _dat_ten(tu_van["b"]["id"], full_name=None, username="   ")
    await _dat_ten(officer_user_in_db["id"], full_name=None)
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    resp = await client.get(f"{CROSS}/queue", headers=h)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    theo_ho_so = {x["profile_id"]: x for x in r["items"]}
    assert theo_ho_so[pa["id"]]["counselor_name"] == tu_van["a"]["username"]
    assert theo_ho_so[pb["id"]]["counselor_name"] == _tai_khoan(tu_van["b"]["id"])
    assert theo_ho_so[pa["id"]]["receiver_name"] == officer_user_in_db["username"]
    ten_trong_o_chon = {c["id"]: c["name"] for c in r["counselors"]}
    assert ten_trong_o_chon == {tu_van["a"]["id"]: tu_van["a"]["username"], tu_van["b"]["id"]: _tai_khoan(tu_van["b"]["id"])}
    for nguoi in (tu_van["a"], tu_van["b"], officer_user_in_db):
        assert nguoi["email"] not in resp.text, nguoi["email"]
    assert "@" not in resp.text


async def test_lead_chua_phan_cong_counselor_null_va_muc_chua_phan_cong_trong_o_chon(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    pa = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2e", tu_van["a"]["id"])
    pu = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt2f", None)
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    r = await _hang_doi(client, can_bo_cheo)
    cua_u = [x for x in r["items"] if x["profile_id"] == pu["id"]]
    cua_a = [x for x in r["items"] if x["profile_id"] == pa["id"]]
    assert len(cua_u) == 2 and all(x["counselor_id"] is None and x["counselor_name"] is None for x in cua_u), cua_u
    assert len(cua_a) == 2 and all(x["counselor_id"] == tu_van["a"]["id"] for x in cua_a), cua_a
    o_chon = {c["id"]: (c["name"], c["document_count"]) for c in r["counselors"]}
    assert o_chon == {tu_van["a"]["id"]: (TEN_TV["a"], 2), None: (CHUA_PHAN_CONG, 2)}, r["counselors"]


# ---------------------------------------------------------------------------------------------------- ca 3 — lọc + chia trang
async def test_loc_theo_nguoi_tu_van_chia_trang_tren_tap_da_loc(client, can_bo_cheo, tu_van, kich_ban):
    """Người tư vấn A có 4 giấy xen giữa giấy của B và U. ``page_size = 3``: trang 1 có ĐÚNG 3 giấy của A, trang 2 có 1, trang 3
    rỗng; ``total_count`` = 4. Biến thể phá: lọc SAU chia trang ⇒ trang 1 thiếu giấy (lẫn giấy của B) và/hoặc tổng lệch."""
    a = tu_van["a"]["id"]
    h = await dn(client, can_bo_cheo)
    trang = {}
    for so in (1, 2, 3):
        r = await client.get(f"{CROSS}/queue", headers=h, params={"counselor_id": a, "page": so, "page_size": 3})
        assert r.status_code == 200, r.text
        trang[so] = r.json()
    assert [t["total_count"] for t in trang.values()] == [4, 4, 4]
    assert [len(t["items"]) for t in trang.values()] == [3, 1, 0]
    cua_a = _giay_cua(*kich_ban["A"])
    da_thay = [x["document_row_id"] for t in trang.values() for x in t["items"]]
    assert len(da_thay) == len(set(da_thay)) and set(da_thay) == cua_a
    assert {x["counselor_id"] for t in trang.values() for x in t["items"]} == {a}


# ---------------------------------------------------------------------------------------------------- ca 4 — ô chọn
async def test_o_chon_khong_doi_khi_loc_va_tong_bang_tong_chua_loc(client, can_bo_cheo, tu_van, kich_ban):
    """``counselors`` tính TRƯỚC lọc ⇒ lọc theo A vẫn đủ mục A, B, Chưa phân công; Σ ``document_count`` = ``total_count`` KHÔNG
    lọc; mục xếp theo tên, "Chưa phân công" ở cuối. Biến thể phá: ``counselors`` tính SAU lọc ⇒ chỉ còn mục A."""
    a, b = tu_van["a"]["id"], tu_van["b"]["id"]
    h = await dn(client, can_bo_cheo)
    khong_loc = (await client.get(f"{CROSS}/queue", headers=h, params={"page_size": 100})).json()
    loc_a = (await client.get(f"{CROSS}/queue", headers=h, params={"counselor_id": a, "page_size": 100})).json()
    assert loc_a["counselors"] == khong_loc["counselors"]
    assert {c["id"]: (c["name"], c["document_count"]) for c in khong_loc["counselors"]} == {
        a: (TEN_TV["a"], 4), b: (TEN_TV["b"], 2), None: (CHUA_PHAN_CONG, 2),
    }
    assert [c["id"] for c in khong_loc["counselors"]] == [a, b, None]
    assert sum(c["document_count"] for c in khong_loc["counselors"]) == khong_loc["total_count"] == 8
    assert loc_a["total_count"] == 4


async def test_o_chon_khong_co_nguoi_chi_co_giay_bi_decide_loai(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Người tư vấn C chỉ có hồ sơ mà MỌI giấy do chính cán bộ chéo nhận (``decide`` chặn: người nhận = người xem) ⇒ không
    giấy nào vào hàng đợi ⇒ C không được có mục trong ô chọn, không góp vào tổng. Biến thể phá: ``counselors`` tính TRƯỚC
    ``decide`` (trên cả tập ứng viên) ⇒ C hiện ra."""
    pa = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt4a", tu_van["a"]["id"])
    pc = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt4c", tu_van["c"]["id"])
    await sql("UPDATE profile_document SET paper_submitted_by = :u WHERE profile_id = :p", u=can_bo_cheo["id"], p=pc["id"])
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    r = await _hang_doi(client, can_bo_cheo, page_size=100)
    assert {x["profile_id"] for x in r["items"]} == {pa["id"]}
    assert [c["id"] for c in r["counselors"]] == [tu_van["a"]["id"]]
    assert r["total_count"] == 2 == sum(c["document_count"] for c in r["counselors"])


# ---------------------------------------------------------------------------------------------------- ca 5 — phạm vi, id lạ, 422
async def test_loc_theo_chinh_nguoi_xem_rong_va_hang_do_chinh_minh_tu_van_khong_hien(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Phạm vi KHÔNG mở rộng: hồ sơ do chính cán bộ chéo tư vấn không hiện ở hàng đợi (có lọc hay không); lọc theo chính họ ⇒
    rỗng, ô chọn không có họ."""
    pa = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt5a", tu_van["a"]["id"])
    cua_toi = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt5b", can_bo_cheo["id"])
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    khong_loc = (await client.get(f"{CROSS}/queue", headers=h)).json()
    assert {x["profile_id"] for x in khong_loc["items"]} == {pa["id"]}
    assert cua_toi["id"] not in {x["profile_id"] for x in khong_loc["items"]}
    r = await client.get(f"{CROSS}/queue", headers=h, params={"counselor_id": can_bo_cheo["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [] and r.json()["total_count"] == 0
    assert can_bo_cheo["id"] not in {c["id"] for c in r.json()["counselors"]}


async def test_loc_theo_id_la_rong_200_khong_phan_biet_nguoi_khong_ton_tai(client, can_bo_cheo, tu_van, kich_ban):
    r = await _hang_doi(client, can_bo_cheo, counselor_id=KHONG_TON_TAI)
    assert r["items"] == [] and r["total_count"] == 0
    assert r["applied_filter"] == {"counselor_id": KHONG_TON_TAI, "unassigned": False}


async def test_gui_ca_counselor_id_va_unassigned_422_truoc_dich_vu(client, can_bo_cheo, tu_van, kich_ban):
    h = await dn(client, can_bo_cheo)
    r = await client.get(f"{CROSS}/queue", headers=h, params={"counselor_id": tu_van["a"]["id"], "unassigned": True})
    assert r.status_code == 422 and r.json()["error_code"] == "QUEUE_FILTER_CONFLICT", r.text


# ---------------------------------------------------------------------------------------------------- ca 6 — cổng quyền
async def test_khong_quyen_van_404_va_quan_ly_403_ke_ca_khi_gui_bo_loc(
    client, manager_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Cổng quyền chạy TRƯỚC thân hàm: cán bộ không có quyền chéo ⇒ 404 cùng thân, Quản lý ⇒ 403 — kể cả khi gửi bộ lọc hợp lệ
    hay xung đột (không lộ 422 cho người không có quyền)."""
    for tham_so in ({}, {"counselor_id": 1}, {"counselor_id": 1, "unassigned": True}):
        h = await dn(client, can_bo_cheo)  # chưa được cấp quyền nào
        r = await client.get(f"{CROSS}/queue", headers=h, params=tham_so)
        assert r.status_code == 404 and r.json() == THAN_404, (tham_so, r.status_code, r.text)
        h = await dn(client, manager_user_in_db)
        r = await client.get(f"{CROSS}/queue", headers=h, params=tham_so)
        assert r.status_code == 403 and r.json() == THAN_403, (tham_so, r.status_code, r.text)


# ---------------------------------------------------------------------------------------------------- ca 7, 9 — không lộ email
async def test_ten_can_bo_username_co_a_khong_lo_va_thanh_tai_khoan_id(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """Cán bộ có ``full_name`` NULL và ``username`` chứa ``@`` (chèn thẳng CSDL — lược đồ tạo không cho) ở CẢ HAI đường (người
    tư vấn + người nhận giấy) ⇒ "Tài khoản #id"; chuỗi ``username`` ấy không xuất hiện ở đâu trong phản hồi. Biến thể phá:
    bỏ chặn ``@`` ở ``username``."""
    p = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt7", tu_van["a"]["id"])
    ten_dang_nhap_tv, ten_dang_nhap_nhan = "tu.van.a@vidu.invalid", "nhan.giay@vidu.invalid"
    await _dat_ten(tu_van["a"]["id"], full_name=None, username=ten_dang_nhap_tv)
    await _dat_ten(officer_user_in_db["id"], full_name=None, username=ten_dang_nhap_nhan)
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    resp = await client.get(f"{CROSS}/queue", headers=h)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert {x["profile_id"] for x in r["items"]} == {p["id"]}
    for x in r["items"]:
        assert x["counselor_name"] == _tai_khoan(tu_van["a"]["id"]), x
        assert x["receiver_name"] == _tai_khoan(officer_user_in_db["id"]), x
    assert [c["name"] for c in r["counselors"]] == [_tai_khoan(tu_van["a"]["id"])]
    for chuoi in (ten_dang_nhap_tv, ten_dang_nhap_nhan):
        assert chuoi not in resp.text, chuoi


async def test_ten_can_bo_full_name_co_a_thi_dung_username_con_ca_hai_co_a_thi_tai_khoan_id(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, tu_van, lo_config, lo_routers
):
    """``full_name`` là chữ tự do (có thể là email gõ nhầm): có ``@`` ⇒ bỏ, dùng ``username`` thường; cả hai có ``@`` ⇒ "Tài
    khoản #id". Không chuỗi ``@`` nào trong phản hồi. Biến thể phá: chặn ``@`` chỉ ở ``username`` (bỏ ở ``full_name``)."""
    p = await _ho_so_tu_van(client, admin_token_headers, officer_user_in_db, lo_config, "dt9", tu_van["a"]["id"])
    await _dat_ten(tu_van["a"]["id"], full_name="tu.van.a@vidu.invalid")
    await _dat_ten(officer_user_in_db["id"], full_name="nhan.giay@vidu.invalid", username="nhan.giay.dn@vidu.invalid")
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    resp = await client.get(f"{CROSS}/queue", headers=h)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert {x["profile_id"] for x in r["items"]} == {p["id"]}
    for x in r["items"]:
        assert x["counselor_name"] == tu_van["a"]["username"], x
        assert x["receiver_name"] == _tai_khoan(officer_user_in_db["id"]), x
    assert "@" not in resp.text


# ---------------------------------------------------------------------------------------------------- ca 8 — applied_filter
async def test_applied_filter_nhac_dung_tham_so_o_ca_ba_dang(client, can_bo_cheo, tu_van, kich_ban):
    a = tu_van["a"]["id"]
    h = await dn(client, can_bo_cheo)
    for tham_so, mong_doi in (
        ({}, {"counselor_id": None, "unassigned": False}),
        ({"counselor_id": a}, {"counselor_id": a, "unassigned": False}),
        ({"unassigned": True}, {"counselor_id": None, "unassigned": True}),
    ):
        r = await client.get(f"{CROSS}/queue", headers=h, params=tham_so)
        assert r.status_code == 200, r.text
        assert r.json()["applied_filter"] == mong_doi, (tham_so, r.json()["applied_filter"])


# ---------------------------------------------------------------------------------------------------- ca 10 — dữ liệu đối chứng
async def test_loc_a_khong_co_giay_cua_b_va_chua_phan_cong_loc_chua_phan_cong_khong_co_giay_cua_a_b(
    client, can_bo_cheo, tu_van, kich_ban
):
    """Hàng có giấy của HAI người tư vấn (A, B) và một hồ sơ chưa phân công. Lọc A ⇒ ĐÚNG giấy của A (không B, không chưa phân
    công); lọc chưa phân công ⇒ ĐÚNG giấy của hồ sơ chưa phân công. Biến thể phá TINH VI: bỏ vòng lọc nhưng vẫn trả
    ``applied_filter`` theo tham số ⇒ phản hồi vẫn "xác nhận đã lọc" mà trả đủ tám giấy ⇒ ca này đỏ."""
    cua_a, cua_b, cua_u = _giay_cua(*kich_ban["A"]), _giay_cua(*kich_ban["B"]), _giay_cua(*kich_ban["U"])
    assert len(cua_a) == 4 and len(cua_b) == 2 and len(cua_u) == 2
    loc_a = await _hang_doi(client, can_bo_cheo, counselor_id=tu_van["a"]["id"], page_size=100)
    assert _tap_giay(loc_a) == cua_a
    assert not (_tap_giay(loc_a) & (cua_b | cua_u))
    assert loc_a["applied_filter"] == {"counselor_id": tu_van["a"]["id"], "unassigned": False}
    chua_phan_cong = await _hang_doi(client, can_bo_cheo, unassigned=True, page_size=100)
    assert _tap_giay(chua_phan_cong) == cua_u
    assert not (_tap_giay(chua_phan_cong) & (cua_a | cua_b))
    assert {x["counselor_id"] for x in chua_phan_cong["items"]} == {None}
    assert chua_phan_cong["applied_filter"] == {"counselor_id": None, "unassigned": True}


# ---------------------------------------------------------------------------------------------------- ca 11 — danh sách giấy
async def test_ten_nguoi_duyet_cua_danh_sach_giay_bo_ung_vien_co_a_va_id_khong_ten_vang_mat(
    lo_config, setup_test_database
):
    """``_resolve_verifier_names`` (danh sách giấy của hồ sơ) dùng CHUNG helper tên với hàng đợi chéo: ứng viên có ``@`` bị bỏ
    ở CẢ ``full_name`` lẫn ``username``; id không có tên an toàn hoặc không tồn tại ⇒ VẮNG MẶT trong bản đồ (giao diện tự hiện
    "User #id") — KHÔNG thành "Tài khoản #id" (chuỗi ấy là của riêng hàng đợi chéo)."""
    from app.services import admission_service

    unit = lo_config["unit_id"]
    nguoi = {k: await tao_nguoi(f"dc_ten_duyet_{k}", "officer", unit) for k in ("x", "y", "z", "w", "v")}
    await _dat_ten(nguoi["x"]["id"], full_name=None, username="x.duyet@vidu.invalid")
    await _dat_ten(nguoi["y"]["id"], full_name="y.duyet@vidu.invalid", username="dc_ten_duyet_y")
    await _dat_ten(nguoi["z"]["id"], full_name="z.duyet@vidu.invalid", username="z.duyet.dn@vidu.invalid")
    await _dat_ten(nguoi["w"]["id"], full_name="  Người Duyệt W  ", username="dc_ten_duyet_w")
    await _dat_ten(nguoi["v"]["id"], full_name=None, username="dc_ten_duyet_v")
    docs = [SimpleNamespace(verified_by=i) for i in [nguoi[k]["id"] for k in "xyzwv"] + [KHONG_TON_TAI, None]]
    async with AsyncSessionLocal() as s:
        ten = await admission_service._resolve_verifier_names(s, docs)
    assert ten == {
        nguoi["y"]["id"]: "dc_ten_duyet_y",
        nguoi["w"]["id"]: "Người Duyệt W",
        nguoi["v"]["id"]: "dc_ten_duyet_v",
    }


@pytest.mark.parametrize(
    ("full_name", "username", "mong_doi"),
    [
        ("Người Duyệt Thường", "dc_ten_nd1", "Người Duyệt Thường"),
        (None, "dc_ten_nd2", "dc_ten_nd2"),
        (None, "nd3.dn@vidu.invalid", None),
        ("nd4@vidu.invalid", "dc_ten_nd4", "dc_ten_nd4"),
    ],
    ids=["ten_thuong", "chi_username", "username_co_a_vang_mat", "full_name_co_a_dung_username"],
)
async def test_danh_sach_giay_cua_ho_so_hien_ten_nguoi_duyet_qua_http(
    full_name, username, mong_doi, client, admin_token_headers, admin_user_in_db, officer_user_in_db, lo_config, lo_routers
):
    """Nối dây (HTTP thật): ``GET /api/admissions/{id}`` → ``documents_checklist[].verified_by_name``. Người duyệt tên thường ⇒
    như trước; tên chỉ có ``@`` ⇒ ``None`` (giao diện tự hiện "User #id") — không thành "Tài khoản #id". Biến thể phá: helper
    trả "Tài khoản #id" cho id không có tên ⇒ ca ``username_co_a_vang_mat`` đỏ."""
    p = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dt11"))[0]
    nguoi_duyet = await tao_nguoi("dc_ten_nguoi_duyet", "officer", lo_config["unit_id"])
    await _dat_ten(nguoi_duyet["id"], full_name=full_name, username=username)
    giay_a = p["docs"]["A"]
    await sql(
        "UPDATE profile_document SET status = 'verified', verified_by = :v, verified_at = clock_timestamp(),"
        " verified_format = 'original' WHERE id = :d",
        v=nguoi_duyet["id"], d=giay_a.id,
    )
    h = await dn(client, admin_user_in_db)
    r = await client.get(f"{ADMISSIONS}/{p['id']}", headers=h)
    assert r.status_code == 200, r.text
    dong = [d for d in r.json()["documents_checklist"] if d["code"] == lo_config["codes"]["A"]]
    assert len(dong) == 1, dong
    assert dong[0]["status"] == "verified" and dong[0]["verified_by"] == nguoi_duyet["id"], dong[0]
    assert dong[0]["verified_by_name"] == mong_doi, dong[0]


# ---------------------------------------------------------------------------------------------------- chia trang theo hồ sơ
def _giay_theo_khoa(p: dict, khoa: str) -> set:
    """Tập ``document_row_id`` các giấy mang khoá ``khoa`` (mỗi ký tự một khoá của ``lo_config["codes"]``) của hồ sơ ``p``."""
    return {p["docs"][k].id for k in khoa}


async def _them_loai_giay(cfg: dict, so_loai: int) -> dict:
    """Thêm ``so_loai`` loại giấy bản giấy BẮT BUỘC (khoá E, F, G, …) vào nhóm giấy của đường xét ``cfg`` — chỉ dùng TRƯỚC khi tạo
    hồ sơ. Trả bản ``cfg`` có thêm các khoá ấy trong ``codes``."""
    nhan = f"{int(datetime.now().timestamp() * 1000)}"
    khoa_moi = [chr(ord("E") + i) for i in range(so_loai)]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            loai_dv = (
                await s.execute(
                    select(models.ProgramOffering.offering_type_id).where(models.ProgramOffering.id == cfg["offering_id"])
                )
            ).scalar_one()
            nhom = (
                await s.execute(
                    select(models.DocumentGroup).where(
                        models.DocumentGroup.offering_type_id == loai_dv,
                        models.DocumentGroup.admission_method_id == cfg["method_id"],
                    )
                )
            ).scalar_one()
            loai = {
                k: models.ConfigDocumentType(code=f"dh_{k.lower()}_{nhan}", name=f"DH_{k}_{nhan}", display_order=10 + i)
                for i, k in enumerate(khoa_moi)
            }
            s.add_all(loai.values())
            await s.flush()
            s.add_all(
                [
                    models.DocumentGroupItem(
                        group_id=nhom.id, document_type_id=dt.id, is_mandatory=True, requires_upload=False,
                        submission_format="photo", display_order=10 + i,
                    )
                    for i, dt in enumerate(loai.values())
                ]
            )
            await s.flush()
    return {**cfg, "codes": {**cfg["codes"], **{k: dt.code for k, dt in loai.items()}}}


@pytest_asyncio.fixture
async def ba_ho_so(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Ba hồ sơ chờ xét tạo theo thứ tự P1 (3 giấy A, B, D), P2 (2 giấy A, B), P3 (1 giấy A) ⇒ sáu giấy, ba hồ sơ; cán bộ chéo được
    cấp quyền duyệt + từ chối. ``giay`` = tập ``document_row_id`` của từng hồ sơ."""
    p1 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh1", giay_nhan="ABD"))[0]
    p2 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh2", giay_nhan="AB"))[0]
    p3 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh3", giay_nhan="A"))[0]
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    return {
        "P1": p1, "P2": p2, "P3": p3,
        "giay": {"P1": _giay_theo_khoa(p1, "ABD"), "P2": _giay_theo_khoa(p2, "AB"), "P3": _giay_theo_khoa(p3, "A")},
    }


async def test_theo_ho_so_trang_cat_nguyen_nhom_giay_cua_ho_so_va_hai_tong(client, can_bo_cheo, ba_ho_so):
    """``page_by=profile``, ``page_size=2`` (= hai HỒ SƠ một trang): trang 1 có ĐÚNG mọi giấy của P1 + P2 (năm dòng, P1 liền P2),
    trang 2 có ĐÚNG giấy của P3. ``total_profiles`` = 3, ``total_count`` = 6, ``page_by`` = "profile" ở cả hai trang. Biến thể
    phá: vẫn cắt theo GIẤY (hai giấy một trang) ⇒ trang 1 chỉ hai giấy của P1."""
    g = ba_ho_so["giay"]
    h = await dn(client, can_bo_cheo)
    trang = {}
    for so in (1, 2):
        r = await client.get(f"{CROSS}/queue", headers=h, params={"page_by": "profile", "page_size": 2, "page": so})
        assert r.status_code == 200, r.text
        trang[so] = r.json()
    assert _tap_giay(trang[1]) == g["P1"] | g["P2"]
    assert _tap_giay(trang[2]) == g["P3"]
    assert [x["profile_id"] for x in trang[1]["items"]] == [ba_ho_so["P1"]["id"]] * 3 + [ba_ho_so["P2"]["id"]] * 2
    assert len(trang[2]["items"]) == 1
    for t in trang.values():
        assert (t["total_profiles"], t["total_count"], t["page_by"], t["page_size"]) == (3, 6, "profile", 2), t
    assert (trang[1]["page"], trang[2]["page"]) == (1, 2)


async def test_theo_ho_so_mot_ho_so_nhieu_giay_hon_page_size_van_du_ca_nhom(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Một hồ sơ có BẢY giấy (A, B, D + bốn loại thêm), ``page_size=1`` (một hồ sơ một trang) ⇒ trang 1 có đủ bảy dòng của hồ sơ
    ấy, ``total_profiles`` = 1, ``total_count`` = 7. Biến thể phá: cắt theo giấy ⇒ chỉ một dòng."""
    cfg = await _them_loai_giay(lo_config, 4)
    p = (await ho_so(client, admin_token_headers, officer_user_in_db, cfg, tien_to="dh7", giay_nhan="ABDEFGH"))[0]
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    r = await _hang_doi(client, can_bo_cheo, page_by="profile", page_size=1)
    assert len(r["items"]) == 7, r["items"]
    assert _tap_giay(r) == _giay_theo_khoa(p, "ABDEFGH")
    assert {x["profile_id"] for x in r["items"]} == {p["id"]}
    assert (r["total_profiles"], r["total_count"]) == (1, 7)


async def test_theo_ho_so_giay_bi_decide_loai_khong_vao_va_ho_so_het_giay_khong_tinh(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """P1: giấy A do chính cán bộ chéo nhận (``decide`` chặn) còn giấy B; P2: MỌI giấy do cán bộ chéo nhận ⇒ cả hồ sơ biến mất; P3:
    hai giấy bình thường. Chỉ P1 (một giấy) và P3 (hai giấy) có nhóm: ``total_profiles`` = 2, ``total_count`` = 3; ``page_size=1``
    ⇒ các trang dài [1, 2, 0] (không trang rỗng xen giữa). Biến thể phá: gom nhóm trên tập TRƯỚC ``decide`` ⇒ P2 vẫn được đếm."""
    p1 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh3a"))[0]
    p2 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh3b"))[0]
    p3 = (await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="dh3c"))[0]
    await sql(
        "UPDATE profile_document SET paper_submitted_by = :u WHERE id = :d", u=can_bo_cheo["id"], d=p1["docs"]["A"].id
    )
    await sql("UPDATE profile_document SET paper_submitted_by = :u WHERE profile_id = :p", u=can_bo_cheo["id"], p=p2["id"])
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, reject=True)
    tat_ca = await _hang_doi(client, can_bo_cheo, page_by="profile", page_size=100)
    assert _tap_giay(tat_ca) == {p1["docs"]["B"].id} | _giay_theo_khoa(p3, "AB")
    assert {x["profile_id"] for x in tat_ca["items"]} == {p1["id"], p3["id"]}
    assert (tat_ca["total_profiles"], tat_ca["total_count"]) == (2, 3)
    dai = [
        len((await _hang_doi(client, can_bo_cheo, page_by="profile", page_size=1, page=so))["items"]) for so in (1, 2, 3)
    ]
    assert dai == [1, 2, 0]


async def test_theo_ho_so_loc_nguoi_tu_van_chia_tren_tap_da_loc_va_o_chon_khong_doi(client, can_bo_cheo, tu_van, kich_ban):
    """Bốn hồ sơ xen kẽ A1, B1, A2, U1 (hai giấy mỗi hồ sơ). Lọc người tư vấn A, ``page_size=1``: trang 1 = hai giấy của A1,
    trang 2 = hai giấy của A2, trang 3 rỗng; ``total_profiles`` = 2 (SAU lọc, không phải 4), ``total_count`` = 4; ô chọn
    ``counselors`` bằng khi không lọc. Biến thể phá: ``total_profiles`` đếm trên tập TRƯỚC lọc ⇒ 4."""
    a = tu_van["a"]["id"]
    h = await dn(client, can_bo_cheo)
    khong_loc = (await client.get(f"{CROSS}/queue", headers=h, params={"page_by": "profile", "page_size": 100})).json()
    assert (khong_loc["total_profiles"], khong_loc["total_count"]) == (4, 8)
    trang = {}
    for so in (1, 2, 3):
        r = await client.get(
            f"{CROSS}/queue", headers=h, params={"page_by": "profile", "page_size": 1, "page": so, "counselor_id": a}
        )
        assert r.status_code == 200, r.text
        trang[so] = r.json()
    a1, a2 = kich_ban["A"]
    assert _tap_giay(trang[1]) == _giay_cua(a1)
    assert _tap_giay(trang[2]) == _giay_cua(a2)
    assert trang[3]["items"] == []
    for t in trang.values():
        assert (t["total_profiles"], t["total_count"]) == (2, 4), t
        assert t["counselors"] == khong_loc["counselors"]
        assert t["applied_filter"] == {"counselor_id": a, "unassigned": False}


async def test_khong_gui_page_by_van_chia_theo_giay_nhu_truoc(client, can_bo_cheo, ba_ho_so):
    """Không gửi ``page_by`` (giao diện cũ) ⇒ ``page_by`` = "document", ``page_size=2`` ⇒ ĐÚNG hai giấy đầu theo thứ tự (hồ sơ, id)
    — hai giấy thấp nhất của P1; hai tổng vẫn đúng (3 hồ sơ, 6 giấy). Biến thể phá: phản hồi trả hằng "profile"."""
    r = await _hang_doi(client, can_bo_cheo, page_size=2)
    assert [x["document_row_id"] for x in r["items"]] == sorted(ba_ho_so["giay"]["P1"])[:2]
    assert (r["page_by"], r["page_size"], r["total_profiles"], r["total_count"]) == ("document", 2, 3, 6)


@pytest.mark.parametrize(
    ("page_by", "trang_vuot"), [("document", 4), ("profile", 3)], ids=["theo_giay", "theo_ho_so"]
)
async def test_trang_vuot_cuoi_rong_va_hai_tong_giu_nguyen(client, can_bo_cheo, ba_ho_so, page_by, trang_vuot):
    """Sáu giấy / ba hồ sơ, ``page_size=2``: theo giấy có 3 trang, theo hồ sơ có 2 trang. Trang ngay sau trang cuối ⇒ ``items`` rỗng
    nhưng ``total_count`` = 6 và ``total_profiles`` = 3 như trang 1. Biến thể phá: ``total_profiles`` đếm trên trang đang cắt ⇒ 0."""
    dau = await _hang_doi(client, can_bo_cheo, page_by=page_by, page_size=2, page=1)
    vuot = await _hang_doi(client, can_bo_cheo, page_by=page_by, page_size=2, page=trang_vuot)
    assert dau["items"] and vuot["items"] == []
    assert (dau["total_count"], dau["total_profiles"]) == (6, 3)
    assert (vuot["total_count"], vuot["total_profiles"]) == (6, 3)
    assert (vuot["page"], vuot["page_by"]) == (trang_vuot, page_by)


async def test_page_by_la_van_qua_cong_quyen_truoc_nguoi_co_quyen_422_khong_quyen_404_quan_ly_403(
    client, admin_user_in_db, manager_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Cổng quyền chạy TRƯỚC khi kiểm tham số của chính hàm ⇒ với ``page_by=abc``: cán bộ CHƯA có quyền chéo nhận 404 (thân GIỐNG ca
    cũ), Quản lý nhận 403 (thân GIỐNG ca cũ); chỉ cán bộ ĐÃ có quyền mới nhận 422. Giá trị hợp lệ ⇒ 200 cho cả hai chế độ."""
    h = await dn(client, can_bo_cheo)  # chưa được cấp quyền nào
    r = await client.get(f"{CROSS}/queue", headers=h, params={"page_by": "abc"})
    assert r.status_code == 404 and r.json() == THAN_404, (r.status_code, r.text)
    h = await dn(client, manager_user_in_db)
    r = await client.get(f"{CROSS}/queue", headers=h, params={"page_by": "abc"})
    assert r.status_code == 403 and r.json() == THAN_403, (r.status_code, r.text)
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    r = await client.get(f"{CROSS}/queue", headers=h, params={"page_by": "abc"})
    assert r.status_code == 422, (r.status_code, r.text)
    for hop_le in ("document", "profile"):
        r = await client.get(f"{CROSS}/queue", headers=h, params={"page_by": hop_le})
        assert r.status_code == 200, (hop_le, r.text)


async def test_tap_khoa_cap_trang_la_dung_tam_khoa_cua_phan_hoi_hang_doi(client, can_bo_cheo, ba_ho_so):
    """Phản hồi hàng đợi (có dữ liệu) có ĐÚNG tám khoá cấp trang — không thừa, không thiếu."""
    r = await _hang_doi(client, can_bo_cheo, page_by="profile", page_size=2)
    assert r["items"]
    assert set(r) == {
        "items", "page", "page_size", "total_count", "total_profiles", "page_by", "counselors", "applied_filter",
    }
