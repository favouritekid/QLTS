# -*- coding: utf-8 -*-
"""S2 "Ban thư ký quyết từng em, Admin điều chỉnh" qua REQUEST THẬT: bảng tổng của lần xét (``GET …/outcome``), khối "kết quả cuối" của từng em,
bỏ một câu trả lời, Admin cho vào / loại ra, và mỗi điều vướng gỡ được thật bằng đúng cách đã ghi.

Luật (ai trúng, vướng gì, chọn được gì) có ca thuần ở ``test_s2_ket_qua_tung_em`` và ``test_s2_ket_qua_lan_xet``; chữ của câu báo ở
``test_s2_cau_chu_ket_qua``. Ở đây đo chỗ NỐI: đủ số liệu, đúng quyền, đúng lúc thành cũ, ghi đủ vết. Số em trên giấy: tệp
``test_s2_so_tren_giay_api``.
"""
from __future__ import annotations

import json
from functools import partial

import pytest
import pytest_asyncio

import app.database as csdl
from app.config import settings
from app.services import admission_review_outcome as luat
from app.services import admission_review_selection_service as lua_chon
from tests.api.gd1b_cheo_tro_giup import THAN_403, THAN_404, tao_nguoi
from tests.api.gd1b_lo_tro_giup import dn
from tests.api.gd2b_lan_xet_tro_giup import NAM, NAM_KHAC, P, nen_lan_xet, sql
from tests.api.gd2c_thu_ky_tro_giup import gan, thu_hoi
from tests.api.s1_tro_giup import chay, lan_xet_san, loi, theo_ho_so, them_ok, vet
from tests.api.s2_tro_giup import (
    BANG,
    CHO,
    CHO_BO_SUNG,
    GIU,
    KHONG_CONG_DT,
    LOAI,
    LY_DO,
    QUYET_DINH_CU,
    XET_KE,
    bo_chon,
    bo_dieu_chinh,
    bo_em,
    chon,
    dat_chi_tieu,
    dem,
    dieu_chinh,
    dung,
    duoi_san,
    em,
    em_chua_ro_dan_toc,
    em_sach,
    ket_qua,
    khoa_bang,
    kiem_lai,
    luu_so,
    ma_em,
    ngung_loai_hinh,
    nguyen_vong,
    nop_hoc_phi,
    ok,
    phien_ban,
    so_lua_chon,
    sua_dau,
    vuong,
)
from tests.fixtures.lan_xet_da_khoa import chep_luot_kiem, khoa_tu_luot_kiem, mo_khoa

pytestmark = pytest.mark.integration

SACH, DAN_TOC = em_sach, em_chua_ro_dan_toc
DUOI_SAN, DUOI_SAN_DAN_TOC = partial(em_sach, **duoi_san()), partial(em_chua_ro_dan_toc, **duoi_san())
THIEU_HOC_PHI, LECH_HOC_PHI = partial(em_sach, du_giay_hoc_phi=False), partial(em_sach, nganh_hoc_phi="duoc_cd")
HAI_NGUYEN_VONG = partial(em_sach, nv=(("oto_cd", "cq", "g1"), ("duoc_cd", "cq", "g1")))
NGUYEN_VONG_MOT_DUOI_SAN = partial(em_sach, nv=(("duoc_cd", "cq", "g1"), ("oto_cd", "cq", "g1")), nganh_hoc_phi="duoc_cd")


@pytest_asyncio.fixture
async def d(setup_test_database):
    """Danh mục giả, chưa có hồ sơ nào."""
    async with csdl.engine.begin() as conn:
        return await nen_lan_xet(conn)


async def gieo(d, *cac_em) -> list:
    """Mỗi hàm dựng một hồ sơ giả; trả id theo đúng thứ tự."""
    async with csdl.engine.begin() as conn:
        return [await ham(conn, d, 71_001 + i) for i, ham in enumerate(cac_em)]


async def tranh_cho(client, h, d, *cac_em, **them_vao) -> tuple:
    """Ngành chỉ còn một chỗ cho hai em bằng điểm ⇒ em nào cũng có câu về chỗ."""
    pids = await gieo(d, *(cac_em or (SACH, SACH)))
    await dat_chi_tieu(d, 1)
    return (await dung(client, h, d, pids, **them_vao), *pids)


# ═══════════════════════════════════════════ quyền, đóng băng ═══════════════════════════════════════════
@pytest_asyncio.fixture
async def du_viec(client, admin_user_in_db, d):
    """Một lần xét có đủ thứ để bấm cả bảy đường: em đã có câu trả lời, em Admin đã cho vào, em đã bỏ khỏi danh sách."""
    h = await dn(client, admin_user_in_db)
    sid, da_chon, da_cho_vao, da_bo = await tranh_cho(client, h, d, SACH, SACH, SACH)
    await bo_em(client, h, sid, da_bo)
    await kiem_lai(client, h, sid)
    ok(await chon(client, h, sid, da_chon, CHO))
    ok(await dieu_chinh(client, h, sid, da_cho_vao, "admin_add"))
    return {"d": d, "sid": sid, "da_chon": da_chon, "da_cho_vao": da_cho_vao, "da_bo": da_bo}


async def bay_duong(client, h, viec) -> dict:
    """``{tên: (phương thức, đường, thân)}``, thân HỢP LỆ lúc này: bị chặn thì chỉ có thể vì quyền hoặc đóng băng."""
    sid, a, b = viec["sid"], viec["da_chon"], viec["da_cho_vao"]
    khoi_a, khoi_b = [(await em(client, h, sid, p))["decision"] for p in (a, b)]
    goc = f"{P}/{sid}"
    return {
        "xem_ket_qua": ("GET", goc + "/outcome", None),
        "bo_chon": ("POST", f"{goc}/selections/{a}/clear", {"question": "seat", "supersedes_id": khoi_a["last_selection_id"]}),
        "xem_so": ("GET", goc + "/caps", None),
        "luu_so": ("PUT", goc + "/caps", {
            "version": await phien_ban(sid), "caps": [],
            "paper_only": [{"major_label": "Ngành cũ", "max_admissions": 1, "offering_academic_info_id": None}],
        }),
        "dieu_chinh": ("PUT", f"{goc}/adjustments/{b}", {
            "kind": "admin_remove", "choice_id": None, "note": LY_DO, "based_on_run_id": khoi_b["based_on_run_id"],
            "based_on_row_hash": khoi_b["row_hash"], "supersedes_id": khoi_b["last_selection_id"],
        }),
        "bo_dieu_chinh": ("POST", f"{goc}/adjustments/{b}/clear", {"supersedes_id": khoi_b["last_selection_id"]}),
        "sua_dau": ("POST", f"{goc}/members/{await ma_em(sid, viec['da_bo'])}/removal-mark", {
            "as_mistake": True, "reason": LY_DO, "version": await phien_ban(sid),
        }),
    }


CUA_BAN_THU_KY = {"xem_ket_qua", "bo_chon"}


async def trang_thai(viec) -> tuple:
    """Mọi thứ mà năm đường ghi có thể làm đổi."""
    sid = viec["sid"]
    so = (await sql("SELECT count(*) FROM admission_review_session_cap WHERE session_id = :s", s=sid)).scalar_one()
    dau = (await sql("SELECT count(*) FROM admission_review_session_member WHERE session_id = :s AND removed_as_mistake", s=sid)).scalar_one()
    return await phien_ban(sid), await so_lua_chon(sid), so, dau


async def goi(client, h, duong: tuple):
    phuong_thuc, url, than = duong
    return await client.request(phuong_thuc, url, headers=h, **({} if than is None else {"json": than}))


@pytest.mark.parametrize("vai", ["officer", "manager", "accountant"])
async def test_chua_duoc_gan_thi_khong_duong_nao_mo_va_khong_ghi_gi(client, admin_user_in_db, du_viec, vai):
    """Đường của Ban thư ký ⇒ 404 như không có lần xét; đường của Admin ⇒ 403."""
    duong = await bay_duong(client, await dn(client, admin_user_in_db), du_viec)
    truoc = await trang_thai(du_viec)
    h = await dn(client, await tao_nguoi("s2_chua_gan_" + vai, vai, du_viec["d"]["u1"]))
    for ten, dg in duong.items():
        r = await goi(client, h, dg)
        mong = (404, THAN_404) if ten in CUA_BAN_THU_KY else (403, THAN_403)
        assert (r.status_code, r.json()) == mong, (ten, r.text)
    assert await trang_thai(du_viec) == truoc


async def ban_thu_ky(client, admin, d, vai: str = "officer") -> dict:
    """Người được Admin gán làm Ban thư ký; trả người ấy kèm ``grant_id``."""
    nguoi = await tao_nguoi("s2_thu_ky", vai, d["u1"])
    return {**nguoi, "grant_id": (await gan(client, admin, nguoi["id"]))["id"]}


async def test_ban_thu_ky_chi_mo_duoc_hai_duong_cua_minh(client, admin_user_in_db, du_viec):
    duong = await bay_duong(client, await dn(client, admin_user_in_db), du_viec)
    h = await dn(client, await ban_thu_ky(client, admin_user_in_db, du_viec["d"]))
    ma = {ten: (await goi(client, h, dg)).status_code for ten, dg in duong.items()}
    assert ma == {ten: 200 if ten in CUA_BAN_THU_KY else 403 for ten in duong}


async def test_thu_hoi_quyen_giua_hai_lan_bam_thi_lan_sau_404_khong_ghi(client, admin_user_in_db, d):
    h = await dn(client, admin_user_in_db)
    sid, a, _ = await tranh_cho(client, h, d)
    nguoi = await ban_thu_ky(client, admin_user_in_db, d)
    h = await dn(client, nguoi)
    ok(await chon(client, h, sid, a, CHO))
    cuoi = (await em(client, h, sid, a))["decision"]["last_selection_id"]
    await thu_hoi(client, admin_user_in_db, nguoi["grant_id"])
    h = await dn(client, nguoi)
    r = await client.post(f"{P}/{sid}/selections/{a}/clear", headers=h, json={"question": "seat", "supersedes_id": cuoi})
    assert (r.status_code, r.json()) == (404, THAN_404) and await so_lua_chon(sid) == 1


async def test_dong_bang_thi_nam_duong_ghi_503_hai_duong_doc_van_mo(client, admin_user_in_db, du_viec, monkeypatch):
    h = await dn(client, admin_user_in_db)
    duong = await bay_duong(client, h, du_viec)
    truoc = await trang_thai(du_viec)
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", True)
    ma = {ten: (await goi(client, h, dg)).status_code for ten, dg in duong.items()}
    assert ma == {ten: 200 if dg[0] == "GET" else 503 for ten, dg in duong.items()}
    assert await trang_thai(du_viec) == truoc


async def test_bay_than_yeu_cau_o_ba_ca_chan_deu_hop_le(client, admin_user_in_db, du_viec):
    """Đối chứng của ba ca chặn ở trên: cũng các thân ấy, Admin, không đóng băng ⇒ 200, và lần bấm có thật đổi dữ liệu."""
    h = await dn(client, admin_user_in_db)
    truoc = await trang_thai(du_viec)
    for ten in ("xem_ket_qua", "xem_so", "bo_chon", "dieu_chinh", "bo_dieu_chinh", "luu_so", "sua_dau"):
        ok(await goi(client, h, (await bay_duong(client, h, du_viec))[ten]))
    assert [sau - cu for cu, sau in zip(truoc, await trang_thai(du_viec), strict=True)] == [2, 3, 1, 1]


async def test_lan_xet_toan_nam_chi_bo_lua_chon_la_goi_duoc(client, admin_user_in_db, d):
    """Năm đường còn lại nói về danh sách em: 409, không phải 500 hay một bảng rỗng."""
    h = await dn(client, admin_user_in_db)
    a, _ = await gieo(d, SACH, SACH)
    await dat_chi_tieu(d, 1)
    sid = await lan_xet_san(client, h, d, scope_kind="year")
    luot = (await chay(client, h, sid, 2)).json()["id"]
    bam = (await sql("SELECT row_hash FROM admission_review_row WHERE run_id = :r AND profile_id = :p", r=luot, p=a)).scalar_one()
    dung_dong = {"based_on_run_id": luot, "based_on_row_hash": bam, "supersedes_id": None}
    duong = {
        "xem_ket_qua": ("GET", "/outcome", None),
        "xem_so": ("GET", "/caps", None),
        "luu_so": ("PUT", "/caps", {"version": 2, "caps": [], "paper_only": []}),
        "dieu_chinh": ("PUT", f"/adjustments/{a}", {"kind": "admin_remove", "choice_id": None, "note": LY_DO, **dung_dong}),
        "bo_dieu_chinh": ("POST", f"/adjustments/{a}/clear", {"supersedes_id": 1}),
        "sua_dau": ("POST", "/members/1/removal-mark", {"as_mistake": True, "reason": LY_DO, "version": 2}),
    }
    for phuong_thuc, duoi, than in duong.values():
        r = await goi(client, h, (phuong_thuc, f"{P}/{sid}{duoi}", than))
        loi(r, 409, "REVIEW_SCOPE_NOT_LIST", "review_scope_not_list")
    chon_xong = ok(await client.put(f"{P}/{sid}/selections/{a}", headers=h, json={"kind": CHO, "note": None, **dung_dong}))
    bo = ok(await client.post(f"{P}/{sid}/selections/{a}/clear", headers=h, json={"question": "seat", "supersedes_id": chon_xong["id"]}))
    assert (bo["kind"], bo["question"]) == ("clear_seat", "seat")


async def test_ban_thu_ky_hoi_ket_qua_lan_xet_toan_nam_thi_404_nhu_khong_co(client, admin_user_in_db, d):
    """404, không phải 409: câu 409 sẽ lộ rằng lần xét ấy có thật."""
    sid = await lan_xet_san(client, await dn(client, admin_user_in_db), d, scope_kind="year")
    h = await dn(client, await ban_thu_ky(client, admin_user_in_db, d))
    that, khong_co = [await client.get(f"{P}/{i}/outcome", headers=h) for i in (sid, 2_147_480_000)]
    assert that.status_code == khong_co.status_code == 404 and that.json() == khong_co.json(), that.text


async def test_phan_hoi_co_du_lieu_cua_em_thi_khong_duoc_luu_lai_o_trinh_duyet(client, admin_user_in_db, du_viec):
    """Không kể đường sửa dấu: nó trả bản ghi của lần xét, không nói gì về em nào."""
    h = await dn(client, admin_user_in_db)
    for ten in ("xem_ket_qua", "xem_so", "bo_chon", "dieu_chinh", "bo_dieu_chinh", "luu_so"):
        r = await goi(client, h, (await bay_duong(client, h, du_viec))[ten])
        assert (r.status_code, r.headers.get("cache-control")) == (200, "no-store"), (ten, r.text)


# ═══════════════════════════════════════════ bảng tổng của lần xét ═══════════════════════════════════════════
async def test_chua_kiem_thi_khong_em_nao_co_ket_qua(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, await gieo(d, SACH, SACH, DUOI_SAN), kiem=False)
    kq = await ket_qua(client, h, sid)
    assert (kq["run"], kq["run_usable"], dem(kq)) == (None, False, (0, 0, 3))
    assert vuong(kq) == {"run_missing": [], "quota_table_not_locked": []}


async def test_kiem_xong_thi_dem_du_tung_em_tung_nganh_tung_nhom_tung_duong_xet(client, admin_token_headers, d):
    h = admin_token_headers
    pids = await gieo(d, SACH, SACH, DAN_TOC, THIEU_HOC_PHI, DUOI_SAN)
    kq = await ket_qua(client, h, await dung(client, h, d, pids))
    assert (kq["run_usable"], dem(kq)) == (True, (2, 0, 3))
    khoa = ("admitted", "excluded", "undecided", "in_list", "used", "seats_left", "annual_admission_quota")
    assert {n["offering_academic_info_id"]: tuple(n[k] for k in khoa) for n in kq["majors"]} == {
        d["ai"]["oto_cd"]: (2, 0, 2, 4, 0, 500, 500), d["ai"]["duoc_cd"]: (0, 0, 1, 1, 0, 500, 500),
    }
    assert {g["group_id"]: (g["ceiling"], g["used"], g["held"], g["admitted"], g["would_exceed"]) for g in kq["groups"]} == {
        d["nhom"]["oto_cd"]: (1000, 0, 0, 2, False), d["nhom"]["duoc_cd"]: (1000, 0, 0, 0, False),
    }
    assert [(p["admission_path_id"], p["admitted"], p["would_exceed"]) for p in kq["paths"]] == [(d["duong"]["oto_cd"], 2, False)]


async def test_nhom_da_vuot_tran_tu_truoc_thi_bang_va_danh_sach_dieu_vuong_noi_mot(client, admin_token_headers, d):
    """Trần nhóm Dược hạ xuống dưới số đã dùng, em Dược của lần này lại bị loại: dòng của nhóm báo vượt thì danh sách điều vướng cũng phải
    nêu, nếu không người bấm thấy "vượt" mà không ai chặn."""
    h = admin_token_headers
    nhom = d["nhom"]["duoc_cd"]
    _, thap = pids = await gieo(d, SACH, DUOI_SAN)
    await _duyet_kieu_cu(d, "duoc_cd", "duoc_cd")
    await sql("UPDATE admission_quota_group SET ceiling = 0 WHERE id = :g", g=nhom)
    sid = await dung(client, h, d, pids)
    ok(await chon(client, h, sid, thap, LOAI, ly_do=LY_DO))
    kq = await ket_qua(client, h, sid)
    assert {g["group_id"]: (g["used"], g["admitted"], g["would_exceed"]) for g in kq["groups"]} == {
        d["nhom"]["oto_cd"]: (0, 1, False), nhom: (1, 0, True),
    }
    assert [(b["group_id"], b["blocks_lock"]) for b in kq["blockers"] if b["code"] == "group_ceiling_exceeded"] == [(nhom, True)]


async def test_dieu_vuong_neu_dung_em_kem_ma_ho_so(client, admin_token_headers, d):
    h = admin_token_headers
    _, dan_toc, thieu, thap = pids = await gieo(d, SACH, DAN_TOC, THIEU_HOC_PHI, DUOI_SAN)
    kq = await ket_qua(client, h, await dung(client, h, d, pids))
    assert vuong(kq) == {
        "profile_ineligible": [thieu], "answer_missing:ethnic": [dan_toc], "quota_table_not_locked": [], "below_floor": [thap],
    }
    assert {p["profile_id"]: p["profile_code"] for b in kq["blockers"] for p in b["profiles"]} == {
        p: "HS-%d-%05d" % (NAM, p) for p in (dan_toc, thieu, thap)
    }


async def _them_mot_em(client, h, d, sid):
    async with csdl.engine.begin() as conn:
        moi = await em_sach(conn, d, 71_900)
    await them_ok(client, h, sid, [moi], await phien_ban(sid))


async def _giam_chi_tieu(client, h, d, sid):
    await dat_chi_tieu(d, 3)


async def _doi_diem_san(client, h, d, sid):
    ok(await client.put(f"{P}/{sid}/floors", headers=h, json={"version": await phien_ban(sid), "floors": [
        {"offering_academic_info_id": d["ai"]["oto_cd"], "floor_score": "13.00"},
    ]}))


@pytest.mark.parametrize("viec", [_them_mot_em, _giam_chi_tieu, _doi_diem_san], ids=["them_em", "giam_chi_tieu", "doi_diem_san"])
async def test_so_lieu_vao_doi_thi_khong_con_ai_trung_toi_khi_kiem_lai(client, admin_token_headers, d, viec):
    """Số trúng của một lượt đã cũ trông y như số thật mà không khoá được. Bảng tổng, danh sách em và chi tiết em phải cùng một câu trả lời."""
    h = admin_token_headers
    a, b = await gieo(d, SACH, SACH)
    sid = await dung(client, h, d, [a, b])
    assert dem(await ket_qua(client, h, sid)) == (2, 0, 0)
    await viec(client, h, d, sid)
    kq = await ket_qua(client, h, sid)
    assert (kq["run_usable"], kq["admitted"], "run_outdated" in vuong(kq)) == (False, 0, True)
    assert {x["outcome"] for x in (await theo_ho_so(client, h, sid)).values()} == {None}
    khoi = (await em(client, h, sid, a))["decision"]
    nut = [(o["enabled"], o["blocked_text"]) for q in khoi["questions"] for o in q["options"]]
    nut += [(khoi["adjustment"]["can_add"], khoi["adjustment"]["add_blocked_text"])]
    nut += [(khoi["adjustment"]["can_remove"], khoi["adjustment"]["remove_blocked_text"])]
    vi_sao = "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Kiểm lại rồi mới chọn được."
    assert (khoi["outcome"], khoi["can_answer"], khoi["can_adjust"], set(nut)) == (None, True, True, {(False, vi_sao)})
    await kiem_lai(client, h, sid)
    assert (await ket_qua(client, h, sid))["admitted"] >= 2


async def test_luot_kiem_da_cu_thi_ban_thu_ky_duoc_bao_cho_admin_kiem_lai(client, admin_user_in_db, d):
    """Ban thư ký không có quyền chạy kiểm: câu ở nút đang tắt và câu từ chối đều không được bảo họ tự kiểm."""
    h = await dn(client, admin_user_in_db)
    sid, a, _ = await tranh_cho(client, h, d)
    await _doi_diem_san(client, h, d, sid)
    tk = await dn(client, await ban_thu_ky(client, admin_user_in_db, d))
    khoi = (await em(client, tk, sid, a))["decision"]
    nut = {(o["enabled"], o["blocked_text"]) for q in khoi["questions"] for o in q["options"]}
    da_doi = "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm"
    assert (khoi["can_answer"], nut) == (True, {(False, da_doi + ". Chờ Admin kiểm lại rồi mới chọn được.")})
    than = loi(await chon(client, tk, sid, a, CHO), 409, "RUN_INPUT_OUTDATED")
    assert than["detail"] == da_doi + " nên chưa ghi được."


async def test_ket_qua_o_danh_sach_chi_tiet_va_bang_tong_la_mot(client, admin_token_headers, d):
    """Ba nơi đọc cùng một luật: không để danh sách báo trúng mà bảng tổng không đếm."""
    h = admin_token_headers
    pids = await gieo(d, SACH, DAN_TOC, DUOI_SAN, SACH, THIEU_HOC_PHI)
    sach, dan_toc, thap, bo_ra, _ = pids
    sid = await dung(client, h, d, pids)
    ok(await chon(client, h, sid, dan_toc, KHONG_CONG_DT))
    ok(await dieu_chinh(client, h, sid, thap, "admin_add"))
    ok(await dieu_chinh(client, h, sid, bo_ra, "admin_remove"))
    ds = await theo_ho_so(client, h, sid)
    danh_sach = {p: (x["outcome"], x["outcome_label"], x["decision_source"]) for p, x in ds.items()}
    assert danh_sach == {
        sach: ("admitted", "Trúng", "machine"), dan_toc: ("admitted", "Trúng", "secretary"), thap: ("admitted", "Trúng", "admin"),
        bo_ra: ("excluded", "Loại", "admin"), pids[4]: (None, "Chưa có kết quả", None),
    }
    chi_tiet = {p: (await em(client, h, sid, p))["decision"] for p in pids}
    assert {p: (k["outcome"], k["decision_source"]) for p, k in chi_tiet.items()} == {p: (o, s) for p, (o, _, s) in danh_sach.items()}
    assert dem(await ket_qua(client, h, sid)) == (3, 1, 1)


async def test_lan_xet_da_huy_thi_khong_con_dieu_vuong_khong_con_nut(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, await gieo(d, SACH, DAN_TOC))
    ok(await client.post(f"{P}/{sid}/cancel", headers=h, json={"version": 3, "reason": LY_DO}))
    kq = await ket_qua(client, h, sid)
    assert (kq["status"], kq["blockers"], kq["available_actions"]) == ("cancelled", [], [])


async def test_buoc_de_xuat_va_khoa_chua_mo_thi_noi_ro(client, admin_token_headers, d):
    h = admin_token_headers
    kq = await ket_qua(client, h, await dung(client, h, d, await gieo(d, SACH)))
    assert (kq["can_propose"], kq["can_lock"], kq["proposal"], kq["lock"]) == (False, False, None, None)
    assert kq["propose_blocked_text"] == kq["lock_blocked_text"] == "Phần mềm chưa mở bước đề xuất và khoá lần xét."


# ═══════════════════════════════════════════ chọn, bỏ lựa chọn ═══════════════════════════════════════════
async def test_nut_sang_thi_bam_duoc_nut_tat_thi_may_chu_tu_choi_dung_cau_ay(client, admin_token_headers, d):
    """Màn và cổng ghi hỏi cùng một luật: đi hết mọi nút của năm kiểu em, kể cả hai nút của Admin."""
    h = admin_token_headers
    pids = await gieo(d, SACH, HAI_NGUYEN_VONG, DAN_TOC, THIEU_HOC_PHI, DUOI_SAN)
    await dat_chi_tieu(d, 1)
    sid = await dung(client, h, d, pids)
    da_bam = {True: 0, False: 0}
    for pid in pids:
        khoi = (await em(client, h, sid, pid))["decision"]
        nut = [(o["enabled"], o["blocked_text"], q["question"], o["kind"]) for q in khoi["questions"] for o in q["options"]]
        dc = khoi["adjustment"]
        nut += [(dc["can_add"], dc["add_blocked_text"], "admin", "admin_add"), (dc["can_remove"], dc["remove_blocked_text"], "admin", "admin_remove")]
        for bam_duoc, vi_sao, cau, loai in nut:
            cua_admin = cau == "admin"
            r = await (dieu_chinh(client, h, sid, pid, loai) if cua_admin else chon(client, h, sid, pid, loai, ly_do=LY_DO))
            da_bam[bam_duoc] += 1
            if bam_duoc:
                ok(r)
                ok(await (bo_dieu_chinh(client, h, sid, pid) if cua_admin else bo_chon(client, h, sid, pid, cau)))
            else:
                assert loi(r, 400, "VALIDATION_ERROR")["detail"] == vi_sao, (pid, loai)
    assert da_bam == {True: 20, False: 3}


async def test_bo_lua_chon_thi_em_ve_dung_de_xuat_cua_may_va_lich_su_con_nguoi_con_gio(client, admin_user_in_db, d):
    h = await dn(client, admin_user_in_db)
    sid, a, _ = await tranh_cho(client, h, d)
    truoc = (await em(client, h, sid, a))["decision"]
    ok(await chon(client, h, sid, a, CHO))
    assert (await em(client, h, sid, a))["decision"]["outcome"] == "admitted"
    ok(await bo_chon(client, h, sid, a, "seat"))
    sau = (await em(client, h, sid, a))["decision"]
    assert {k: v for k, v in sau.items() if k != "last_selection_id"} == {k: v for k, v in truoc.items() if k != "last_selection_id"}
    su = ok(await client.get(f"{P}/{sid}/selections/{a}", headers=h))["items"]
    assert [(x["kind"], x["decided_by_user_id"], x["decided_at"] is not None) for x in su] == [
        ("clear_seat", admin_user_in_db["id"], True), (CHO, admin_user_in_db["id"], True),
    ]


async def _co_lua_chon(client, h, sid: int) -> bool:
    return ok(await client.get(f"{P}/{sid}", headers=h))["has_selections"]


async def test_co_lua_chon_hay_chua_doc_thang_o_ban_ghi_lan_xet(client, admin_token_headers, d):
    """Màn nhắc "sửa danh sách thì phải chọn lại" theo cờ này, không tải cả danh sách lựa chọn về. Câu đã cũ vẫn tính; bỏ hết, hoặc em ấy đã
    ra khỏi danh sách, thì thôi."""
    h = admin_token_headers
    sid, a, b = await tranh_cho(client, h, d)
    assert await _co_lua_chon(client, h, sid) is False
    ok(await chon(client, h, sid, a, CHO))
    assert await _co_lua_chon(client, h, sid) is True
    await _giam_chi_tieu(client, h, d, sid)
    assert await _co_lua_chon(client, h, sid) is True
    await dat_chi_tieu(d, 1)
    await kiem_lai(client, h, sid)
    ok(await bo_chon(client, h, sid, a, "seat"))
    assert await _co_lua_chon(client, h, sid) is False
    ok(await dieu_chinh(client, h, sid, b, "admin_remove"))
    assert await _co_lua_chon(client, h, sid) is True
    assert (await bo_em(client, h, sid, b))["has_selections"] is False


async def test_lan_xet_toan_nam_cung_bao_co_lua_chon(client, admin_token_headers, d):
    h = admin_token_headers
    a, _ = await gieo(d, SACH, SACH)
    await dat_chi_tieu(d, 1)
    sid = await lan_xet_san(client, h, d, scope_kind="year")
    luot = (await chay(client, h, sid, 2)).json()["id"]
    assert await _co_lua_chon(client, h, sid) is False
    bam = (await sql("SELECT row_hash FROM admission_review_row WHERE run_id = :r AND profile_id = :p", r=luot, p=a)).scalar_one()
    than = {"kind": CHO, "note": None, "based_on_run_id": luot, "based_on_row_hash": bam, "supersedes_id": None}
    ok(await client.put(f"{P}/{sid}/selections/{a}", headers=h, json=than))
    assert await _co_lua_chon(client, h, sid) is True


async def test_luot_kiem_cua_ban_phan_mem_cu_van_cho_doc_cau_da_tra_loi(client, admin_token_headers, d):
    """Đổi bản phần mềm giữa lúc đang xét: màn chi tiết vẫn nêu câu đã trả lời và điều chỉnh đang có, chỉ là không nút nào bấm được."""
    h = admin_token_headers
    sid, a, _ = await tranh_cho(client, h, d)
    da_chon = ok(await chon(client, h, sid, a, CHO))
    vao = ok(await dieu_chinh(client, h, sid, a, "admin_add"))
    async with csdl.engine.begin() as conn:
        moi_nhat = await chep_luot_kiem(conn, da_chon["based_on_run_id"], luat="gd2c-list-2")
    luot = ok(await client.get(f"{P}/{sid}", headers=h))["latest_run"]
    assert (luot["id"], luot["rule_outdated"], luot["tab_counts"]["needs_decision"]) == (moi_nhat, True, 2)
    khoi = (await em(client, h, sid, a))["decision"]
    assert (khoi["rule_outdated"], khoi["outcome"], khoi["adjustment"]["current"]["id"]) == (True, None, vao["id"])
    assert [(q["question"], q["answer"]["id"], q["options"], q["can_clear"]) for q in khoi["questions"]] == [("seat", da_chon["id"], [], False)]


# ═══════════════════════════════════════════ lỗi 422 không lặp lại lý do đã gõ ═══════════════════════════════════════════
HO_TEN_GIA = "Nguyễn Thị Giả Danh"
LY_DO_DAI = "x" * 501

THAN_HONG = {
    "chon_so_dong_sai": ("PUT", "/selections/1", {
        "kind": CHO, "based_on_row_hash": "a" * 64, "supersedes_id": None, "based_on_run_id": 0, "note": HO_TEN_GIA}),
    "chon_ly_do_qua_dai": ("PUT", "/selections/1", {
        "kind": CHO, "based_on_row_hash": "a" * 64, "supersedes_id": None, "note": HO_TEN_GIA + LY_DO_DAI}),
    # Phép kiểm cả thân đưa NGUYÊN thân, kèm lý do, vào lỗi.
    "dieu_chinh_thieu_nguyen_vong": ("PUT", "/adjustments/1", {
        "kind": "admin_add", "choice_id": None, "note": HO_TEN_GIA, "based_on_run_id": 1, "based_on_row_hash": "a" * 64, "supersedes_id": None}),
    "bo_em_ly_do_qua_dai": ("POST", "/members/1/remove", {"reason": HO_TEN_GIA + LY_DO_DAI, "version": 1}),
    "sua_dau_ly_do_qua_dai": ("POST", "/members/1/removal-mark", {"as_mistake": True, "reason": HO_TEN_GIA + LY_DO_DAI, "version": 1}),
    "huy_ly_do_qua_dai": ("POST", "/cancel", {"reason": HO_TEN_GIA + LY_DO_DAI * 5, "version": 1}),
    "huy_khoa_la": ("POST", "/cancel", {"reason": "Lý do giả", "version": 1, "ghi_chu": HO_TEN_GIA}),
    # Route không có ô lý do mà màn gửi thừa lý do đã gõ.
    "bo_lua_chon_kem_ly_do": ("POST", "/selections/1/clear", {"question": "seat", "supersedes_id": 1, "note": HO_TEN_GIA}),
    "bo_dieu_chinh_kem_ly_do": ("POST", "/adjustments/1/clear", {"supersedes_id": 1, "note": HO_TEN_GIA}),
    "them_em_kem_ly_do": ("POST", "/members", {"version": 1, "profile_ids": [1], "note": HO_TEN_GIA}),
}


@pytest.mark.parametrize("ten", THAN_HONG)
async def test_loi_422_khong_lap_lai_ly_do_da_go(client, admin_token_headers, d, ten):
    """Lý do tự gõ có thể ghi họ tên một em. Máy chủ từ chối thân thì chỉ nói trường nào sai, không gửi trả lại chữ đã gõ."""
    phuong_thuc, duoi, than = THAN_HONG[ten]
    r = await goi(client, admin_token_headers, (phuong_thuc, f"{P}/1{duoi}", than))
    assert r.status_code == 422, r.text
    assert HO_TEN_GIA not in json.dumps(r.json(), ensure_ascii=False)


async def test_bo_cau_chua_ai_tra_loi_thi_409_khong_ghi(client, admin_token_headers, d):
    """Em có câu trả lời ở câu khác nên ``supersedes_id`` đúng: chỉ có thể bị chặn vì không có gì để bỏ."""
    h = admin_token_headers
    await ngung_loai_hinh(d)
    sid, a, _ = await tranh_cho(client, h, d)
    ok(await chon(client, h, sid, a, GIU))
    loi(await bo_chon(client, h, sid, a, "seat"), 409, "SELECTION_CHANGED")
    assert await so_lua_chon(sid) == 1


async def test_bo_hai_lan_lien_thi_lan_sau_409(client, admin_token_headers, d):
    h = admin_token_headers
    sid, a, _ = await tranh_cho(client, h, d)
    cuoi = ok(await chon(client, h, sid, a, CHO))["id"]
    ok(await bo_chon(client, h, sid, a, "seat"))
    than = loi(await bo_chon(client, h, sid, a, "seat", supersedes_id=cuoi), 409, "SELECTION_CHANGED")
    assert than["current_selection_id"] == cuoi + 1


async def _huy(client, h, sid):
    ok(await client.post(f"{P}/{sid}/cancel", headers=h, json={"version": await phien_ban(sid), "reason": LY_DO}))


async def _khoa(client, h, sid):
    luot = (await sql("SELECT max(id) FROM admission_review_run WHERE session_id = :s", s=sid)).scalar_one()
    co_cho = await sql("SELECT profile_id FROM admission_review_row WHERE run_id = :r AND considered_choice_id IS NOT NULL", r=luot)
    async with csdl.engine.begin() as conn:
        return await khoa_tu_luot_kiem(conn, luot, nhan=co_cho.scalars().all())


@pytest.mark.parametrize("dong, trang_thai_moi", [(_huy, "cancelled"), (_khoa, "locked")], ids=["da_huy", "da_khoa"])
async def test_lan_xet_khong_con_nhap_thi_nam_duong_ghi_409_khong_ghi(client, admin_user_in_db, d, dong, trang_thai_moi):
    h = await dn(client, admin_user_in_db)
    await khoa_bang(client, h)
    cho, thap, bo = await gieo(d, DAN_TOC, DUOI_SAN, SACH)
    sid = await dung(client, h, d, [cho, thap, bo])
    await bo_em(client, h, sid, bo)
    await kiem_lai(client, h, sid)
    ok(await chon(client, h, sid, cho, KHONG_CONG_DT))
    ok(await dieu_chinh(client, h, sid, thap, "admin_add"))
    viec = {"sid": sid, "da_chon": cho, "da_cho_vao": thap, "da_bo": bo}
    duong = await bay_duong(client, h, viec)
    duong["bo_chon"][2]["question"] = "ethnic"
    await dong(client, h, sid)
    truoc = await trang_thai(viec)
    for ten, dg in duong.items():
        if dg[0] != "GET":
            if "version" in dg[2]:
                dg[2]["version"] = await phien_ban(sid)
            assert loi(await goi(client, h, dg), 409, "REVIEW_SESSION_NOT_DRAFT")["status"] == trang_thai_moi, ten
    assert await trang_thai(viec) == truoc


# ═══════════════════════════════════════════ Admin điều chỉnh ═══════════════════════════════════════════
KHONG_CHO_VAO = [
    ("thieu_hoc_phi_va_giay", THIEU_HOC_PHI, "adjustment_hard_limit", ["mandatory_document_missing", "thieu_hoc_phi_hk1"]),
    ("lech_nganh_hoc_phi", LECH_HOC_PHI, "adjustment_hard_limit", ["tuition_major_mismatch"]),
    ("khong_can", SACH, "adjustment_not_needed", None),
]


@pytest.mark.parametrize("ten, kieu, ly_do, ma", KHONG_CHO_VAO, ids=[k[0] for k in KHONG_CHO_VAO])
async def test_admin_cung_khong_cho_vao_duoc_khi_vuong_gioi_han_cung(client, admin_token_headers, d, ten, kieu, ly_do, ma):
    h = admin_token_headers
    (a,) = await gieo(d, kieu)
    sid = await dung(client, h, d, [a])
    than = loi(await dieu_chinh(client, h, sid, a, "admin_add"), 400, "VALIDATION_ERROR", ly_do)
    assert than.get("codes") == ma and await so_lua_chon(sid) == 0


async def test_cho_vao_phai_dung_nguyen_vong_may_dang_xet(client, admin_token_headers, d):
    """Dưới sàn ở nguyện vọng một, máy đã xếp em ở nguyện vọng hai. Khoản học phí ghi ngành của nguyện vọng một, nên chỉ còn vướng đúng một
    điều."""
    h = admin_token_headers
    (a,) = await gieo(d, NGUYEN_VONG_MOT_DUOI_SAN)
    sid = await dung(client, h, d, [a])
    than = loi(await dieu_chinh(client, h, sid, a, "admin_add", nv=await nguyen_vong(a, 1)), 400, "VALIDATION_ERROR", "adjustment_hard_limit")
    assert (than["codes"], than["detail"]) == (
        ["other_choice_placed"], "Không cho em này vào được, kể cả Admin: em đang được xếp ở nguyện vọng khác.",
    )
    assert await so_lua_chon(sid) == 0


async def test_cho_vao_ghi_dung_nguyen_vong_da_chon(client, admin_token_headers, d):
    h = admin_token_headers
    sid, a, _ = await tranh_cho(client, h, d, HAI_NGUYEN_VONG, SACH)
    dong = ok(await dieu_chinh(client, h, sid, a, "admin_add", nv=await nguyen_vong(a, 1)))
    assert (dong["kind"], dong["question"], dong["choice_id"], dong["note"]) == ("admin_add", "admin", await nguyen_vong(a, 1), LY_DO)


async def test_admin_loai_ra_thang_moi_cau_tra_loi_bo_dieu_chinh_thi_cau_cu_song_lai(client, admin_token_headers, d):
    h = admin_token_headers
    sid, a, _ = await tranh_cho(client, h, d)
    ok(await chon(client, h, sid, a, CHO))
    ok(await dieu_chinh(client, h, sid, a, "admin_remove"))
    khoi = (await em(client, h, sid, a))["decision"]
    assert (khoi["outcome"], khoi["decision_source"]) == ("excluded", "admin")
    ok(await bo_dieu_chinh(client, h, sid, a))
    khoi = (await em(client, h, sid, a))["decision"]
    assert (khoi["outcome"], khoi["decision_source"]) == ("admitted", "secretary")


async def test_admin_da_cho_vao_thi_ban_thu_ky_loai_khong_duoc_bo_dieu_chinh_xong_moi_duoc(client, admin_token_headers, d):
    h = admin_token_headers
    (a,) = await gieo(d, DUOI_SAN)
    sid = await dung(client, h, d, [a])
    ok(await dieu_chinh(client, h, sid, a, "admin_add"))
    than = loi(await chon(client, h, sid, a, LOAI, ly_do=LY_DO), 400, "VALIDATION_ERROR")
    assert than["detail"] == "Admin đã cho em này vào, nên chưa loại được — Admin bỏ điều chỉnh trước rồi chọn lại."
    ok(await bo_dieu_chinh(client, h, sid, a))
    ok(await chon(client, h, sid, a, LOAI, ly_do=LY_DO))
    assert dem(await ket_qua(client, h, sid)) == (0, 1, 0)


async def test_ban_thu_ky_tra_loi_truoc_thi_admin_cho_vao_xong_la_het_vuong(client, admin_token_headers, d):
    h = admin_token_headers
    (a,) = await gieo(d, DUOI_SAN_DAN_TOC)
    sid = await dung(client, h, d, [a])
    assert vuong(await ket_qua(client, h, sid))["below_floor_answers_open"] == [a]
    ok(await chon(client, h, sid, a, KHONG_CONG_DT))
    ok(await dieu_chinh(client, h, sid, a, "admin_add"))
    kq = await ket_qua(client, h, sid)
    assert (dem(kq), vuong(kq)) == ((1, 0, 0), {"quota_table_not_locked": []})


async def test_dieu_chinh_dua_tren_man_da_cu_thi_409(client, admin_token_headers, d):
    h = admin_token_headers
    (a,) = await gieo(d, DUOI_SAN)
    sid = await dung(client, h, d, [a])
    luot_cu = (await em(client, h, sid, a))["decision"]["based_on_run_id"]
    await kiem_lai(client, h, sid)
    loi(await dieu_chinh(client, h, sid, a, "admin_add", based_on_run_id=luot_cu), 409, "SELECTION_STALE")
    loi(await dieu_chinh(client, h, sid, a, "admin_add", based_on_row_hash="0" * 64), 409, "SELECTION_STALE")
    loi(await dieu_chinh(client, h, sid, a, "admin_add", supersedes_id=99), 409, "SELECTION_CHANGED")
    assert await so_lua_chon(sid) == 0


async def test_so_lieu_vao_da_doi_thi_khong_dieu_chinh_duoc_toi_khi_kiem_lai(client, admin_token_headers, d):
    h = admin_token_headers
    (a,) = await gieo(d, DUOI_SAN)
    sid = await dung(client, h, d, [a])
    await dat_chi_tieu(d, 7, "duoc_cd")
    than = loi(await dieu_chinh(client, h, sid, a, "admin_add"), 409, "RUN_INPUT_OUTDATED")
    assert than["detail"] and await so_lua_chon(sid) == 0
    await kiem_lai(client, h, sid)
    ok(await dieu_chinh(client, h, sid, a, "admin_add"))


async def test_bon_viec_deu_de_lai_vet_co_nguoi_co_ly_do_khong_co_ten_hoc_sinh(client, admin_user_in_db, d):
    h = await dn(client, admin_user_in_db)
    sid, a, _ = await tranh_cho(client, h, d)
    cho = ok(await chon(client, h, sid, a, CHO, ly_do="Lý do giả cho trúng"))
    bo = ok(await bo_chon(client, h, sid, a, "seat"))
    vao = ok(await dieu_chinh(client, h, sid, a, "admin_add"))
    bo_vao = ok(await bo_dieu_chinh(client, h, sid, a))
    dong = {v: (await vet(sid, v))[0] for v in ("selection_recorded", "selection_cleared", "adjustment_recorded", "adjustment_cleared")}
    assert {v: x["actor_user_id"] for v, x in dong.items()} == dict.fromkeys(dong, admin_user_in_db["id"])
    assert [x["reason"] for x in dong.values()] == ["Lý do giả cho trúng", None, LY_DO, None]
    assert [x["new_value"]["selection_id"] for x in dong.values()] == [cho["id"], bo["id"], vao["id"], bo_vao["id"]]
    nv = await nguyen_vong(a)
    assert [x["old_value"] for x in dong.values()] == [
        None, {"selection_id": cho["id"], "kind": CHO, "choice_id": nv}, None, {"selection_id": vao["id"], "kind": "admin_add", "choice_id": nv},
    ]
    assert set(dong["adjustment_recorded"]["new_value"]) == {
        "selection_id", "profile_id", "question", "kind", "choice_id", "based_on_run_id", "supersedes_id",
    }


# ═══════════════════════════════════════════ mỗi điều vướng gỡ được thật ═══════════════════════════════════════════
#: ``(điều vướng, cách gỡ, hàm)``. Hàm dựng đúng ca vướng ấy rồi trả ``(id lần xét, việc gỡ)``; việc gỡ đi qua đường ghi thật.
LOI_RA = []


def loi_ra(vuong_gi: str, cach: str):
    def ghi(ham):
        LOI_RA.append((vuong_gi, cach, ham))
        return ham

    return ghi


class Ban:
    """Một người Admin ngồi trước màn, với dữ liệu giả của ca."""

    def __init__(self, client, h, d):
        self.client, self.h, self.d = client, h, d

    def viec(self, ham, *a, **k):
        """Việc sẽ làm lúc gỡ; phản hồi của đường ghi (nếu có) phải là 200."""

        async def lam():
            r = await ham(self.client, self.h, *a, **k)
            if hasattr(r, "status_code"):
                ok(r)

        return lam

    async def dung(self, *cac_em, **kw):
        pids = await gieo(self.d, *cac_em)
        return (await dung(self.client, self.h, self.d, pids, **kw), *pids)

    async def tranh_cho(self, *cac_em):
        return await tranh_cho(self.client, self.h, self.d, *cac_em)

    async def lam(self, ham, *a, **k):
        await self.viec(ham, *a, **k)()


def lan_luot(*viec):
    async def lam():
        for v in viec:
            await v()

    return lam


@loi_ra("run_missing", "kiem_ho_so")
async def _(b):
    sid, _a = await b.dung(SACH, kiem=False)
    return sid, b.viec(kiem_lai, sid)


@loi_ra("run_outdated", "kiem_lai")
async def _(b):
    sid, _a = await b.dung(SACH)
    await _them_mot_em(b.client, b.h, b.d, sid)
    return sid, b.viec(kiem_lai, sid)


@loi_ra("run_outdated", "co_em_doi_nam_thi_bo_em_ay_roi_kiem_lai")
async def _(b):
    sid, _a, doi_nam = await b.dung(SACH, SACH)
    await sql("UPDATE admission_profile SET academic_year = :n WHERE id = :p", n=NAM_KHAC, p=doi_nam)
    await _giam_chi_tieu(b.client, b.h, b.d, sid)
    than = loi(await chay(b.client, b.h, sid, await phien_ban(sid)), 409, "REVIEW_MEMBER_YEAR_CHANGED")
    assert than["profile_codes"] == ["HS-%d-%05d" % (NAM, doi_nam)] and than["profile_codes"][0] in than["detail"]
    return sid, lan_luot(b.viec(bo_em, sid, doi_nam), b.viec(kiem_lai, sid))


@loi_ra("quota_table_not_locked", "khoa_bang")
async def _(b):
    sid, _a = await b.dung(SACH)
    return sid, b.viec(khoa_bang)


@loi_ra("profile_ineligible", "xu_ly_ho_so_roi_kiem_lai")
async def _(b):
    sid, a = await b.dung(THIEU_HOC_PHI)
    return sid, lan_luot(partial(nop_hoc_phi, b.d, a), b.viec(kiem_lai, sid))


@loi_ra("profile_ineligible", "ban_thu_ky_loai")
async def _(b):
    sid, a = await b.dung(THIEU_HOC_PHI)
    return sid, b.viec(chon, sid, a, LOAI, ly_do=LY_DO)


@loi_ra("answer_missing:seat", "cho_trung")
async def _(b):
    sid, a, c = await b.tranh_cho()
    return sid, lan_luot(b.viec(chon, sid, a, CHO), b.viec(chon, sid, c, CHO))


@loi_ra("answer_missing:seat", "nhom_het_cho_thi_loai")
async def _(b):
    """Nhóm hết chỗ thì "Cho trúng" không nhận: còn lối "Loại"."""
    await sql("UPDATE admission_quota_group SET ceiling = 0 WHERE id = :g", g=b.d["nhom"]["oto_cd"])
    sid, a, c = await b.tranh_cho()
    loi(await chon(b.client, b.h, sid, a, CHO), 400, "VALIDATION_ERROR")
    return sid, lan_luot(b.viec(chon, sid, a, LOAI, ly_do=LY_DO), b.viec(chon, sid, c, LOAI, ly_do=LY_DO))


@loi_ra("answer_missing:ethnic", "xet_khong_cong_diem")
async def _(b):
    sid, a = await b.dung(DAN_TOC)
    return sid, b.viec(chon, sid, a, KHONG_CONG_DT)


@loi_ra("answer_missing:inactive", "van_giu")
async def _(b):
    await ngung_loai_hinh(b.d)
    sid, a = await b.dung(SACH)
    return sid, b.viec(chon, sid, a, GIU)


async def _cau_da_cu(b, loai: str) -> tuple:
    """Câu trả lời đã ghi, rồi dòng của em đổi (loại hình ngừng tuyển) và kiểm lại ⇒ câu ấy thành cũ."""
    sid, a, c = await b.tranh_cho()
    for p in (a, c):
        await b.lam(chon, sid, p, loai, ly_do=LY_DO)
    await ngung_loai_hinh(b.d)
    await dat_chi_tieu(b.d, 1)
    await b.lam(kiem_lai, sid)
    return sid, a, c


@loi_ra("answer_stale:seat", "chon_lai")
async def _(b):
    sid, a, c = await _cau_da_cu(b, CHO)
    return sid, lan_luot(b.viec(chon, sid, a, CHO), b.viec(chon, sid, c, CHO))


@loi_ra("answer_stale:exclude", "bo_lua_chon_cu")
async def _(b):
    sid, a, c = await _cau_da_cu(b, LOAI)
    return sid, lan_luot(b.viec(bo_chon, sid, a, "exclude"), b.viec(bo_chon, sid, c, "exclude"))


@loi_ra("waiting_supplement:ethnic", "chon_cau_khac")
async def _(b):
    sid, a = await b.dung(DAN_TOC)
    await b.lam(chon, sid, a, CHO_BO_SUNG, ly_do=LY_DO)
    return sid, b.viec(chon, sid, a, KHONG_CONG_DT)


@loi_ra("waiting_supplement:ethnic", "bo_sung_xong_thi_kiem_lai_roi_bo_cau_cu")
async def _(b):
    sid, a = await b.dung(DAN_TOC)
    await b.lam(chon, sid, a, CHO_BO_SUNG, ly_do=LY_DO)
    bo_sung = partial(sql, "UPDATE admission_profile SET permanent_commune_code = 'GX1' WHERE id = :p", p=a)
    return sid, lan_luot(bo_sung, b.viec(kiem_lai, sid), b.viec(bo_chon, sid, a, "ethnic"))


@loi_ra("next_choice_unavailable:seat", "chon_cau_khac")
async def _(b):
    sid, a, _c = await b.tranh_cho(HAI_NGUYEN_VONG, SACH)
    await b.lam(chon, sid, a, XET_KE)
    return sid, b.viec(chon, sid, a, CHO)


@loi_ra("tuition_major_mismatch", "khoan_hoc_phi_dung_nganh_roi_kiem_lai")
async def _(b):
    sid, a = await b.dung(LECH_HOC_PHI)
    doi_nganh = partial(sql, "UPDATE fee SET resolved_major_id = :m WHERE admission_profile_id = :p", m=b.d["mp"]["oto_cd"], p=a)
    return sid, lan_luot(doi_nganh, b.viec(kiem_lai, sid))


@loi_ra("tuition_major_mismatch", "ban_thu_ky_loai")
async def _(b):
    sid, a = await b.dung(LECH_HOC_PHI)
    return sid, b.viec(chon, sid, a, LOAI, ly_do=LY_DO)


@loi_ra("session_cap_missing", "nhap_so")
async def _(b):
    sid, _a = await b.dung(SACH, **QUYET_DINH_CU)
    return sid, lan_luot(b.viec(luu_so, sid, hoc_vu={b.d["ai"]["oto_cd"]: 1}), b.viec(kiem_lai, sid))


@loi_ra("session_cap_total_mismatch", "sua_so")
async def _(b):
    sid, _a = await b.dung(SACH, kiem=False, **QUYET_DINH_CU)
    await b.lam(luu_so, sid, hoc_vu={b.d["ai"]["oto_cd"]: 2})
    return sid, b.viec(luu_so, sid, hoc_vu={b.d["ai"]["oto_cd"]: 1})


@loi_ra("session_cap_total_mismatch", "sua_dau_dua_nham")
async def _(b):
    sid, _a, nham = await b.dung(SACH, SACH, kiem=False, **QUYET_DINH_CU)
    await b.lam(luu_so, sid, hoc_vu={b.d["ai"]["oto_cd"]: 1})
    await bo_em(b.client, b.h, sid, nham)
    return sid, b.viec(sua_dau, sid, await ma_em(sid, nham), True)


@loi_ra("group_ceiling_exceeded", "loai_bot_mot_em")
async def _(b):
    await sql("UPDATE admission_quota_group SET ceiling = 1 WHERE id = :g", g=b.d["nhom"]["oto_cd"])
    sid, a, _c = await b.dung(SACH, SACH)
    return sid, b.viec(chon, sid, a, LOAI, ly_do=LY_DO)


async def _nhom_day_vi_em_admin_cho_vao(b):
    """Nhóm có một chỗ đã dùng hết, Admin vẫn cho em vào."""
    await sql("UPDATE admission_quota_group SET ceiling = 1 WHERE id = :g", g=b.d["nhom"]["oto_cd"])
    await dat_chi_tieu(b.d, 1)
    await _duyet_kieu_cu(b.d, "oto_cd", "oto_cd")
    sid, a = await b.dung(SACH)
    await b.lam(dieu_chinh, sid, a, "admin_add")
    return sid, a


@loi_ra("group_ceiling_exceeded", "admin_bo_dieu_chinh")
async def _(b):
    sid, a = await _nhom_day_vi_em_admin_cho_vao(b)
    return sid, b.viec(bo_dieu_chinh, sid, a)


@loi_ra("group_ceiling_exceeded", "admin_loai_ra")
async def _(b):
    sid, a = await _nhom_day_vi_em_admin_cho_vao(b)
    return sid, b.viec(dieu_chinh, sid, a, "admin_remove")


@loi_ra("nobody_admitted", "admin_bo_dieu_chinh")
async def _(b):
    sid, a = await b.dung(SACH)
    await b.lam(dieu_chinh, sid, a, "admin_remove")
    return sid, b.viec(bo_dieu_chinh, sid, a)


@loi_ra("below_floor", "admin_cho_vao")
async def _(b):
    sid, a = await b.dung(DUOI_SAN)
    return sid, b.viec(dieu_chinh, sid, a, "admin_add")


@loi_ra("below_floor", "admin_loai_ra")
async def _(b):
    sid, a = await b.dung(DUOI_SAN)
    return sid, b.viec(dieu_chinh, sid, a, "admin_remove")


@loi_ra("below_floor", "ban_thu_ky_loai")
async def _(b):
    sid, a = await b.dung(DUOI_SAN)
    return sid, b.viec(chon, sid, a, LOAI, ly_do=LY_DO)


async def _dieu_chinh_da_cu(b) -> tuple:
    sid, a = await b.dung(DUOI_SAN)
    await b.lam(dieu_chinh, sid, a, "admin_add")
    await ngung_loai_hinh(b.d, "duoc_cd")
    await dat_chi_tieu(b.d, 400, "duoc_cd")
    await b.lam(kiem_lai, sid)
    return sid, a


@loi_ra("adjustment_stale", "dieu_chinh_lai")
async def _(b):
    sid, a = await _dieu_chinh_da_cu(b)
    return sid, b.viec(dieu_chinh, sid, a, "admin_add")


@loi_ra("adjustment_stale", "bo_dieu_chinh")
async def _(b):
    sid, a = await _dieu_chinh_da_cu(b)
    return sid, b.viec(bo_dieu_chinh, sid, a)


@loi_ra("adjustment_hard_limit", "bo_dieu_chinh")
async def _(b):
    """Cổng ghi không cho tạo ra cảnh này. Bỏ cổng ấy đi một lần để đo lớp canh thứ hai: dòng lọt được vào CSDL thì em vẫn không trúng."""
    sid, a = await b.dung(LECH_HOC_PHI)
    with pytest.MonkeyPatch.context() as bo_cong:
        bo_cong.setattr(lua_chon, "adjustment_refusal", lambda *_: None)
        await b.lam(dieu_chinh, sid, a, "admin_add")
    return sid, b.viec(bo_dieu_chinh, sid, a)


async def _duyet_kieu_cu(d, *khoa) -> int:
    """Em NGOÀI lần xét, hồ sơ kiểu cũ đã được duyệt, khách trống ngành. ``khoa``: học vụ mà đường xét, rồi học vụ mà mã học vụ của hồ sơ
    trỏ tới; ``None`` = trỏ hàng đã xoá."""
    async with csdl.engine.begin() as conn:
        pid = await SACH(conn, d, 71_900)
    duong, hoc_vu = khoa
    await sql(
        "UPDATE admission_profile SET status = 'approved', uses_choice_engine = false, applied_rules = jsonb_build_object("
        "'admission_path_id', COALESCE((SELECT min(id) FROM admission_path WHERE academic_info_id = CAST(:d AS int)), 987654321), "
        "'academic_info_id', COALESCE(CAST(:h AS int), 987654321)) WHERE id = :p",
        d=d["ai"][duong] if duong else None, h=d["ai"][hoc_vu] if hoc_vu else None, p=pid,
    )
    await sql("UPDATE lead SET offering_id = NULL WHERE id = (SELECT lead_id FROM admission_profile WHERE id = :p)", p=pid)
    return pid


async def _tra_ve_nhap(client, h, pid: int):
    return await client.post(f"/api/v2/admissions/{pid}/admin-rollback", headers=h, json={"reason": "Lý do giả để trả về nháp"})


@loi_ra("occupants_major_unclear:not_counted", "tra_ve_nhap")
async def _(b):
    sid, _a = await b.dung(SACH)
    return sid, b.viec(_tra_ve_nhap, await _duyet_kieu_cu(b.d, None, None))


@loi_ra("occupants_major_unclear:keys_conflict", "tra_ve_nhap")
async def _(b):
    sid, _a = await b.dung(SACH)
    return sid, b.viec(_tra_ve_nhap, await _duyet_kieu_cu(b.d, "oto_cd", "duoc_cd"))


async def test_em_chua_ro_nganh_o_ngoai_danh_sach_thi_noi_ma_ho_so_va_nganh_dang_ghi(client, admin_token_headers, d):
    """Người xử lý chỉ thấy một mã hồ sơ không nằm trong danh sách, nên câu báo phải nói luôn hồ sơ ấy đang ghi ngành nào."""
    h = admin_token_headers
    sid = await dung(client, h, d, await gieo(d, SACH))
    pid = await _duyet_kieu_cu(d, "oto_cd", "duoc_cd")
    (muc,) = [b for b in (await ket_qua(client, h, sid))["blockers"] if b["code"] == "occupants_major_unclear"]
    ten = await sql(
        "SELECT mp.name, mp.degree_level, mp.code FROM offering_academic_info oai JOIN program_offering po ON po.id = oai.offering_id "
        "JOIN major_program mp ON mp.id = po.program_id WHERE oai.id IN (:a, :b) ORDER BY mp.code",
        a=d["ai"]["oto_cd"], b=d["ai"]["duoc_cd"],
    )
    ghi = "; ".join("%s (%s), mã %s, năm %d" % (*r, NAM) for r in ten)
    assert (muc["cause"], muc["profiles"]) == ("keys_conflict", [
        {"profile_id": pid, "profile_code": "HS-%d-%05d" % (NAM, pid), "note": "Đang ghi ngành %s." % ghi},
    ])


async def test_nhom_vuot_tran_vi_em_admin_cho_vao_thi_nguoi_go_la_admin_chu_khong_phai_ban_thu_ky(client, admin_user_in_db, d):
    h = await dn(client, admin_user_in_db)
    sid, a = await _nhom_day_vi_em_admin_cho_vao(Ban(client, h, d))
    (muc,) = [x for x in (await ket_qua(client, h, sid))["blockers"] if x["code"] == "group_ceiling_exceeded"]
    assert (muc["owner_group_label"], muc["next_step"]) == ("Admin", luat.NEXT_STEP_GROUP_OVER_BY_ADMIN)
    tk = await dn(client, await ban_thu_ky(client, admin_user_in_db, d))
    loi(await chon(client, tk, sid, a, LOAI, ly_do=LY_DO), 400, "VALIDATION_ERROR", "admin_add_in_force")


async def _nang_tran(client, h, nhom: int, tran: int):
    """Admin lưu Bảng chỉ tiêu năm như đang thấy, chỉ đổi trần của một nhóm."""
    man = ok(await client.get(BANG, headers=h))
    cot = ("offering_academic_info_id", "annual_admission_quota")
    return await client.put(BANG, headers=h, json={"version": man["version"], "quota_fingerprint": man["quota_fingerprint"], "groups": [
        {"code": g["code"], "name": g["name"], "ceiling": tran if g["id"] == nhom else g["ceiling"],
         "members": [{k: m[k] for k in cot} for m in g["members"]]}
        for g in man["groups"]
    ]})


async def test_nhom_da_vuot_tran_tu_truoc_thi_go_duoc_bang_dung_cac_buoc_cau_dan_neu(client, admin_token_headers, d):
    """Bảng đang khoá và năm còn một lần xét khác đang khoá: việc của Admin, đủ các bước theo đúng thứ tự là mở khoá lần xét kia, mở khoá
    bảng, nâng trần."""
    h = admin_token_headers
    nhom = d["nhom"]["oto_cd"]
    await sql("UPDATE admission_quota_group SET ceiling = 0 WHERE id = :g", g=nhom)
    await _duyet_kieu_cu(d, "oto_cd", "oto_cd")
    a, b = await gieo(d, SACH, SACH)
    await khoa_bang(client, h)
    kia = await _khoa(client, h, await dung(client, h, d, [a]))
    sid = await dung(client, h, d, [b])
    (muc,) = [x for x in (await ket_qua(client, h, sid))["blockers"] if x["code"] == "group_ceiling_exceeded"]
    assert (muc["owner_group_label"], muc["next_step"]) == ("Admin", luat.NEXT_STEP_GROUP_ALREADY_OVER)
    async with csdl.engine.begin() as conn:
        await mo_khoa(conn, kia)
    dang_xem = ok(await client.get(BANG, headers=h))["version"]
    ok(await client.post(BANG + "/unlock", headers=h, json={"version": dang_xem, "reason": LY_DO}))
    ok(await _nang_tran(client, h, nhom, 5))
    await khoa_bang(client, h)
    await kiem_lai(client, h, sid)
    sau = vuong(await ket_qua(client, h, sid))
    assert sau == {}, sau


@pytest.mark.parametrize("ma, ham", [(v, h) for v, _c, h in LOI_RA], ids=["%s-%s" % (v, c) for v, c, _h in LOI_RA])
async def test_dieu_vuong_go_duoc_bang_dung_cach_da_ghi(client, admin_token_headers, d, ma, ham):
    b = Ban(client, admin_token_headers, d)
    sid, go = await ham(b)
    truoc = vuong(await ket_qua(client, b.h, sid))
    assert ma in truoc, truoc
    await go()
    sau = vuong(await ket_qua(client, b.h, sid))
    assert ma not in sau, sau


def test_moi_ma_chan_deu_co_loi_ra_chay_that():
    assert {v.split(":")[0] for v, _c, _h in LOI_RA} == luat.BLOCKS_LOCK | luat.BLOCKS_PROPOSAL
    assert {v for v, _c, _h in LOI_RA if v.startswith("answer_missing")} == {
        "answer_missing:seat", "answer_missing:ethnic", "answer_missing:inactive",
    }
