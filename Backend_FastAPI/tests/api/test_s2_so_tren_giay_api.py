# -*- coding: utf-8 -*-
"""S2 — số em từng ngành trên Quyết định cũ (``GET`` / ``PUT …/caps``) và dấu "đưa nhầm" của em đã bỏ (``POST …/removal-mark``), qua REQUEST
THẬT.

Phép so: N = M + K. N = mọi số trên giấy, nhập theo học vụ lẫn theo tên; M = số em đang trong danh sách; K = số em đã bỏ mà lần bỏ GẦN NHẤT
không đánh dấu đưa nhầm. Luật đếm có ca thuần ở ``test_s2_ket_qua_lan_xet``; ở đây đo chỗ nối: đọc đủ hai loại dòng, đúng lần bỏ, số đổi thì
cái gì thành cũ, và cổng ghi từ chối đúng.
"""
from __future__ import annotations

import json

import pytest
import pytest_asyncio

import app.database as csdl
from tests.api.gd2b_lan_xet_tro_giup import NAM, NAM_KHAC, P, lan_xet, nen_lan_xet, san, sql
from tests.api.s1_tro_giup import lan_xet_san, loi, them_ok, vet
from tests.api.s2_tro_giup import (
    CHO,
    KHONG_CONG_DT,
    LOAI,
    LY_DO,
    QUYET_DINH_CU,
    bo_em,
    chon,
    dem,
    dung,
    duoi_san,
    em,
    em_chua_ro_dan_toc,
    em_sach,
    ket_qua,
    kiem_lai,
    luu_so,
    ma_em,
    nhu_man,
    ok,
    phien_ban,
    so_giay,
    sua_dau,
    vuong,
)

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def d(setup_test_database):
    """Danh mục giả và ba hồ sơ: hai em ngành ô tô, một em ngành Dược (dưới điểm sàn)."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["em"] = [
            await em_sach(conn, d, 72_001), await em_chua_ro_dan_toc(conn, d, 72_002), await em_sach(conn, d, 72_003, **duoi_san()),
        ]
    d["oto"], d["duoc"] = d["ai"]["oto_cd"], d["ai"]["duoc_cd"]
    return d


async def _so_trong_csdl(sid: int) -> list:
    return [
        tuple(r)
        for r in (
            await sql(
                "SELECT offering_academic_info_id, major_label, max_admissions FROM admission_review_session_cap WHERE session_id = :s "
                "ORDER BY offering_academic_info_id NULLS LAST, major_label",
                s=sid,
            )
        ).all()
    ]


async def _xoa_hoc_vu(ai: int, xoa: bool = True) -> None:
    await sql("UPDATE offering_academic_info SET is_deleted = :x WHERE id = :i", x=xoa, i=ai)


# ═══════════════════════════════════════════ nhập, đọc ═══════════════════════════════════════════
async def test_san_mot_dong_cho_moi_nganh_cua_em_nganh_khac_thi_them_tay(client, admin_token_headers, d):
    h = admin_token_headers
    kq = await so_giay(client, h, await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU))
    assert {r["offering_academic_info_id"]: (r["max_admissions"], r["in_list"], r["differs"]) for r in kq["rows"]} == {
        d["oto"]: (None, 2, True), d["duoc"]: (None, 1, True),
    }
    khac = {r["offering_academic_info_id"] for r in kq["other_majors"]}
    ca_nam = (await sql("SELECT id FROM offering_academic_info WHERE academic_year = :y AND NOT is_deleted", y=NAM)).scalars().all()
    assert khac == set(ca_nam) - {d["oto"], d["duoc"]} and d["ai"]["oto_lt"] in khac


async def test_luu_thi_thay_toan_bo_tang_phien_ban_va_de_lai_vet_so_cu_so_moi(client, admin_user_in_db, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2, d["duoc"]: 9}, theo_ten=[("Ngành cũ", 4)]))
    out = ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 3}, theo_ten=[("  Ngành   mới ", 0)]))
    assert await _so_trong_csdl(sid) == [(d["oto"], None, 3), (None, "Ngành mới", 0)]
    assert (out["session_version"], out["totals"]["paper_total"]) == (5, 3)
    assert out == await so_giay(client, h, sid)
    dong = (await vet(sid, "caps_replaced"))[-1]
    assert (dong["actor_user_id"], dong["old_value"], dong["new_value"]) == (
        admin_user_in_db["id"],
        {"version": 4, "caps": [{"offering_academic_info_id": d["oto"], "max_admissions": 2},
                                {"offering_academic_info_id": d["duoc"], "max_admissions": 9}],
         "paper_only": [{"major_label": "Ngành cũ", "max_admissions": 4}]},
        {"version": 5, "caps": [{"offering_academic_info_id": d["oto"], "max_admissions": 3}],
         "paper_only": [{"major_label": "Ngành mới", "max_admissions": 0}]},
    )


async def test_gui_hai_danh_sach_rong_thi_xoa_het_so(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}, theo_ten=[("Ngành cũ", 4)]))
    assert ok(await luu_so(client, h, sid))["totals"]["paper_total"] == 0 and await _so_trong_csdl(sid) == []


async def test_luu_duoc_1000_dong_mot_lan(client, admin_token_headers, d):
    """Khuôn dữ liệu nhận tới 1000 dòng: dịch vụ và CSDL không được chặn sớm hơn."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    out = ok(await luu_so(client, h, sid, theo_ten=[(f"Ngành {i:04d}", 1) for i in range(1000)]))
    assert (len(out["paper_only"]), len(await _so_trong_csdl(sid))) == (1000, 1000)


async def _hoc_vu_nam_khac(d) -> int:
    await sql("UPDATE offering_academic_info SET academic_year = :n WHERE id = :i", n=NAM_KHAC, i=d["ai"]["oto_lt"])
    return d["ai"]["oto_lt"]


async def _hoc_vu_khong_co(d) -> int:
    return 2_147_480_000


@pytest.mark.parametrize("hoc_vu", [_hoc_vu_nam_khac, _hoc_vu_khong_co], ids=["nam_khac", "khong_co"])
async def test_hoc_vu_khac_nam_hoac_khong_co_ma_chua_luu_so_thi_400_neu_dung_ma_khong_ghi_gi(client, admin_token_headers, d, hoc_vu):
    """Số đang lưu của ngành khác còn nguyên. Bỏ dòng ấy, hoặc ghi nó theo tên, là lưu được."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    sai = await hoc_vu(d)
    than = loi(await luu_so(client, h, sid, hoc_vu={d["oto"]: 1, sai: 1}), 400, "VALIDATION_ERROR", "review_cap_bad_member")
    assert (than["offering_academic_info_ids"], than["detail"]) == ([sai], "Có ngành không thuộc năm %d." % NAM)
    assert (await _so_trong_csdl(sid), (await lan_xet(sid))[1]) == ([(d["oto"], None, 2)], 4)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 1}, theo_ten=[("Ô tô liên thông", 1)]))
    assert await _so_trong_csdl(sid) == [(d["oto"], None, 1), (None, "Ô tô liên thông", 1)]


async def test_hoc_vu_da_xoa_ma_dung_nam_thi_van_luu_duoc_theo_hoc_vu(client, admin_token_headers, d):
    """Ngành bị xoá đúng lúc đang gõ số mà chưa ai lưu: từ chối là bắt người nhập gõ lại số theo tên, và số không về lại được ngành khi
    ngành được khôi phục."""
    h = admin_token_headers
    sid, nganh = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU), d["ai"]["oto_lt"]
    await _xoa_hoc_vu(nganh)
    out = ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2, nganh: 4}))
    assert [(p["offering_academic_info_id"], p["max_admissions"], p["from_removed_major"]) for p in out["paper_only"]] == [(nganh, 4, True)]
    assert await _so_trong_csdl(sid) == [(ai, None, n) for ai, n in sorted({d["oto"]: 2, nganh: 4}.items())]
    await _xoa_hoc_vu(nganh, xoa=False)
    sau = await so_giay(client, h, sid)
    assert ({r["offering_academic_info_id"]: r["max_admissions"] for r in sau["rows"]}[nganh], sau["paper_only"]) == (4, [])


async def test_mot_nganh_gui_hai_dong_thi_400_khong_doan(client, admin_token_headers, d):
    """Hai dòng một học vụ; hai tên chỉ khác chữ hoa: cộng dồn hay lấy dòng sau đều là đoán. Lỗi chỉ ra dòng nào, không gửi trả lại chữ
    người dùng đã gõ."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    dong = {"offering_academic_info_id": d["oto"], "max_admissions": 1}
    r = await client.put(f"{P}/{sid}/caps", headers=h, json={"version": 3, "caps": [dong, dong], "paper_only": []})
    assert loi(r, 400, "VALIDATION_ERROR", "review_cap_duplicate")["offering_academic_info_ids"] == [d["oto"]]
    than = loi(
        await luu_so(client, h, sid, theo_ten=[("Ngành cũ", 3), ("Đông y", 1), ("đông Y", 2)]), 400, "VALIDATION_ERROR", "review_cap_duplicate"
    )
    assert (than["paper_only_rows"], "đông y" in json.dumps(than, ensure_ascii=False).casefold()) == ([1, 2], False)
    assert await _so_trong_csdl(sid) == []


async def test_nguoi_khac_vua_sua_thi_409_khong_ghi_de(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    than = loi(await luu_so(client, h, sid, hoc_vu={d["oto"]: 7}, version=3), 409, "REVIEW_SESSION_STALE", "review_session_stale")
    assert than["current_version"] == 4 and await _so_trong_csdl(sid) == [(d["oto"], None, 2)]


async def test_huy_lan_xet_thi_so_tren_giay_van_con(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}, theo_ten=[("Ngành cũ", 1)]))
    ok(await client.post(f"{P}/{sid}/cancel", headers=h, json={"version": 4, "reason": LY_DO}))
    kq = await so_giay(client, h, sid)
    assert (kq["totals"]["paper_total"], kq["available_actions"]) == (3, [])
    assert await _so_trong_csdl(sid) == [(d["oto"], None, 2), (None, "Ngành cũ", 1)]


# ═══════════════════════════════════════════ N = M + K ═══════════════════════════════════════════
class _Man:
    """Lần xét đang lập từ một Quyết định cũ, hai em ngành ô tô."""

    def __init__(self, client, h, d, sid):
        self.client, self.h, self.d, self.sid = client, h, d, sid
        self.a, self.b = d["em"][:2]

    async def so(self, oto: int, theo_ten=()):
        ok(await luu_so(self.client, self.h, self.sid, hoc_vu={self.d["oto"]: oto}, theo_ten=theo_ten))

    async def bo(self, pid: int, **kw) -> int:
        await bo_em(self.client, self.h, self.sid, pid, **kw)
        return await ma_em(self.sid, pid)

    async def them(self, pid: int):
        await them_ok(self.client, self.h, self.sid, [pid], await phien_ban(self.sid))

    async def sua(self, mid: int, dua_nham: bool):
        ok(await sua_dau(self.client, self.h, self.sid, mid, dua_nham))


async def _du(m):
    await m.so(2)


async def _tong_lech(m):
    await m.so(3)


async def _co_dong_theo_ten(m):
    await m.so(1, [("Ngành cũ", 1)])
    await m.bo(m.b)


async def _bo_co_ly_do(m):
    await m.so(2)
    await m.bo(m.b)


async def _dua_nham(m):
    await m.so(1)
    await m.bo(m.b, dua_nham=True)


async def _bo_roi_dua_lai_roi_bo(m):
    """Lần đầu là đưa nhầm, lần sau thì không: chỉ lần bỏ gần nhất nói lên tình trạng của em."""
    await m.so(2)
    await m.bo(m.b, dua_nham=True)
    await m.them(m.b)
    await m.bo(m.b, dua_nham=False)


async def _bo_roi_dua_lai(m):
    await m.so(2)
    await m.bo(m.b, dua_nham=False)
    await m.them(m.b)


async def _sua_thanh_dua_nham(m):
    await m.so(1)
    await m.sua(await m.bo(m.b, dua_nham=False), True)


async def _sua_thanh_co_ly_do(m):
    await m.so(2)
    await m.sua(await m.bo(m.b, dua_nham=True), False)


#: việc → (N, M, K, số em đưa nhầm)
N_M_K = [
    (_du, (2, 2, 0, 0)), (_tong_lech, (3, 2, 0, 0)), (_co_dong_theo_ten, (2, 1, 1, 0)), (_bo_co_ly_do, (2, 1, 1, 0)),
    (_dua_nham, (1, 1, 0, 1)), (_bo_roi_dua_lai_roi_bo, (2, 1, 1, 0)), (_bo_roi_dua_lai, (2, 2, 0, 0)),
    (_sua_thanh_dua_nham, (1, 1, 0, 1)), (_sua_thanh_co_ly_do, (2, 1, 1, 0)),
]


@pytest.mark.parametrize("viec, mong", N_M_K, ids=[v.__name__.strip("_") for v, _ in N_M_K])
async def test_n_bang_m_cong_k(client, admin_token_headers, d, viec, mong):
    """Thẻ "Số em theo Quyết định" và bảng tổng của lần xét phải ra cùng bộ số, và điều vướng có mặt đúng khi tổng lệch."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"][:2], kiem=False, **QUYET_DINH_CU)
    await viec(_Man(client, h, d, sid))
    kq = await ket_qua(client, h, sid)
    so = kq["totals"]
    assert (so["paper_total"], so["member_count"], so["removed_counted"], so["removed_as_mistake"]) == mong
    assert so["matches"] is (mong[0] == mong[1] + mong[2]) and (await so_giay(client, h, sid))["totals"] == so
    assert ("session_cap_total_mismatch" in vuong(kq)) is not so["matches"]


async def test_tong_du_ma_mot_nganh_chua_nhap_so_van_vuong(client, admin_token_headers, d):
    """Nhập cả ba em vào ngành ô tô: tổng vẫn đúng, nên phải đòi từng ngành."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 3}))
    await kiem_lai(client, h, sid)
    kq = await ket_qua(client, h, sid)
    thieu = [b["major"]["offering_academic_info_id"] for b in kq["blockers"] if b["code"] == "session_cap_missing"]
    assert (kq["totals"]["matches"], thieu) == (True, [d["duoc"]])


async def test_khong_co_quyet_dinh_cu_thi_khong_so_khong_vuong(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"])
    kq = await ket_qua(client, h, sid)
    assert (kq["totals"]["compared"], kq["totals"]["matches"]) == (False, None)
    assert not [ma for ma in vuong(kq) if ma.startswith("session_cap")]
    assert (await so_giay(client, h, sid))["has_old_decision"] is False


# ═══════════════════════════════════════════ số đổi thì cái gì thành cũ ═══════════════════════════════════════════
async def _da_kiem_da_chon(client, h, d) -> int:
    sid = await dung(client, h, d, d["em"][:2], **QUYET_DINH_CU)
    ok(await chon(client, h, sid, d["em"][1], KHONG_CONG_DT))
    return sid


async def _ly_do_cu(client, h, sid: int) -> list:
    (cau,) = ok(await client.get(f"{P}/{sid}/selections", headers=h))["items"]
    return cau["stale_reasons"]


async def test_doi_so_theo_hoc_vu_thi_luot_kiem_va_lua_chon_thanh_cu(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await _da_kiem_da_chon(client, h, d)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    assert ((await ket_qua(client, h, sid))["run_usable"], await _ly_do_cu(client, h, sid)) == (False, ["input_outdated"])


async def test_chi_doi_so_theo_ten_thi_luot_kiem_va_lua_chon_con_moi(client, admin_token_headers, d):
    """Dòng theo tên không giới hạn chỗ của ngành nào, nên không được bắt kiểm lại."""
    h = admin_token_headers
    sid = await _da_kiem_da_chon(client, h, d)
    ok(await luu_so(client, h, sid, theo_ten=[("Ngành cũ", 2)]))
    kq = await ket_qua(client, h, sid)
    assert (kq["run_usable"], dem(kq), kq["totals"]["matches"]) == (True, (2, 0, 0), True)
    assert await _ly_do_cu(client, h, sid) == []


async def test_luu_so_khong_dung_diem_san(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    truoc = await san(sid)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    assert len(truoc) == 2 and await san(sid) == truoc


async def test_luu_diem_san_khong_dung_so_tren_giay(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}, theo_ten=[("Ngành cũ", 1)]))
    ok(await client.put(f"{P}/{sid}/floors", headers=h, json={"version": 4, "floors": []}))
    assert await _so_trong_csdl(sid) == [(d["oto"], None, 2), (None, "Ngành cũ", 1)]


# ═══════════════════════════════════════════ ngành trên giấy không còn trong phần mềm ═══════════════════════════════════════════
async def test_nganh_da_xoa_thi_nhap_theo_ten_la_du_khong_doi_so_theo_hoc_vu(client, admin_token_headers, d):
    """Đòi số theo học vụ ở ngành mà cổng lưu từ chối là kẹt hẳn, kể cả khi em ấy đã bị loại."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    await _xoa_hoc_vu(d["duoc"])
    out = ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}, theo_ten=[("Dược cũ", 1)]))
    assert d["duoc"] not in {r["offering_academic_info_id"] for r in out["rows"] + out["other_majors"]}
    assert out["other_on_paper"] == {"paper_total": 1, "in_list": 1, "removed_counted": 0, "differs": False}
    await kiem_lai(client, h, sid)
    ok(await chon(client, h, sid, d["em"][2], LOAI, ly_do=LY_DO))
    ma = vuong(await ket_qua(client, h, sid))
    assert not [x for x in ma if x.startswith("session_cap")], ma


async def test_hoc_vu_bi_xoa_sau_khi_da_nhap_thi_hien_theo_ten_ma_so_van_la_cua_hoc_vu_ay(client, admin_token_headers, d):
    """Người khác mở màn ra sửa ngành khác rồi lưu: số của ngành đã xoá phải còn nguyên học vụ gốc. Mất dấu ấy thì người đang soạn số của
    chính ngành ấy không nối lại được, và một ngành thành hai số. Khôi phục ngành thì số về lại ô của ngành."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2, d["duoc"]: 1}))
    await _xoa_hoc_vu(d["duoc"])
    man = await so_giay(client, h, sid)
    assert man["paper_only"] == [
        {"major_label": "Dược (Cao đẳng)", "max_admissions": 1, "from_removed_major": True, "offering_academic_info_id": d["duoc"]}
    ]
    assert (man["totals"]["paper_total"], man["totals"]["matches"], man["other_on_paper"]["differs"]) == (3, True, False)
    gui = nhu_man(man)
    gui["hoc_vu"][d["oto"]] = 5
    luu = ok(await luu_so(client, h, sid, **gui))
    assert (luu["paper_only"], luu["totals"]["paper_total"]) == (man["paper_only"], 6)
    con = {d["oto"]: 5, d["duoc"]: 1}
    assert await _so_trong_csdl(sid) == [(ai, None, n) for ai, n in sorted(con.items())]
    vet_moi = (await vet(sid, "caps_replaced"))[-1]["new_value"]
    assert ({c["offering_academic_info_id"]: c["max_admissions"] for c in vet_moi["caps"]}, vet_moi["paper_only"]) == (con, [])
    await _xoa_hoc_vu(d["duoc"], xoa=False)
    sau = await so_giay(client, h, sid)
    assert (sau["paper_only"], {r["offering_academic_info_id"]: r["max_admissions"] for r in sau["rows"]}) == ([], con)


async def test_dong_ghi_theo_ten_kem_hoc_vu_thi_422_khong_ghi(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    dong = {"major_label": "Dược cũ", "max_admissions": 2, "offering_academic_info_id": d["duoc"]}
    r = await client.put(f"{P}/{sid}/caps", headers=h, json={"version": 3, "caps": [], "paper_only": [dong]})
    assert r.status_code == 422, r.text
    assert (await _so_trong_csdl(sid), (await lan_xet(sid))[1]) == ([], 3)


async def test_hoc_vu_dang_luu_so_ma_doi_sang_nam_khac_thi_luu_lai_van_theo_hoc_vu(client, admin_token_headers, d):
    """Người sửa ngành khác không đụng tới dòng ấy: từ chối nó là khoá cả màn. Bỏ dòng ấy rồi thì lần xét thôi lưu số của ngành, gửi lại là
    400 như ngành khác năm bất kỳ."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["ai"]["oto_lt"]: 4}))
    await _hoc_vu_nam_khac(d)
    man = await so_giay(client, h, sid)
    assert [(p["from_removed_major"], p["offering_academic_info_id"]) for p in man["paper_only"]] == [(True, d["ai"]["oto_lt"])]
    ok(await luu_so(client, h, sid, **nhu_man(man)))
    assert await _so_trong_csdl(sid) == [(d["ai"]["oto_lt"], None, 4)]
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    loi(await luu_so(client, h, sid, **nhu_man(man)), 400, "VALIDATION_ERROR", "review_cap_bad_member")
    assert await _so_trong_csdl(sid) == [(d["oto"], None, 2)]


async def test_ten_dien_san_trung_ten_da_ghi_tay_thi_man_van_luu_lai_duoc(client, admin_token_headers, d):
    """Một dòng ghi theo tên trùng tên một ngành đã xoá: hai số riêng, mỗi số về đúng chỗ của nó."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2, d["duoc"]: 1}, theo_ten=[("dược (cao đẳng)", 4)]))
    await _xoa_hoc_vu(d["duoc"])
    man = await so_giay(client, h, sid)
    assert [(p["major_label"], p["offering_academic_info_id"]) for p in man["paper_only"]] == [
        ("dược (cao đẳng)", None), ("Dược (Cao đẳng) (2)", d["duoc"]),
    ]
    luu = ok(await luu_so(client, h, sid, **nhu_man(man)))
    assert (luu["totals"]["paper_total"], luu["paper_only"]) == (7, man["paper_only"])


async def test_hang_nganh_khac_phan_biet_chua_nhap_voi_da_nhap_so_0(client, admin_token_headers, d):
    """Hai màn (số trên giấy, bảng tổng) đọc cùng một số. Chưa nhập ⇒ ``null``, và câu báo lệch không nói "trên Quyết định 0 em"."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"], kiem=False, **QUYET_DINH_CU)
    await _xoa_hoc_vu(d["duoc"])
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}))
    for theo_ten, so, cau in (
        ([], None, "Các ngành khác trên giấy: chưa nhập số trên Quyết định, danh sách có 1 em, đã bỏ có lý do 0 em."),
        ([("Dược cũ", 0)], 0, "Các ngành khác trên giấy: trên Quyết định 0 em, danh sách có 1 em, đã bỏ có lý do 0 em."),
    ):
        ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 2}, theo_ten=theo_ten))
        kq = await ket_qua(client, h, sid)
        assert [x["other_on_paper"]["paper_total"] for x in (kq, await so_giay(client, h, sid))] == [so, so]
        assert [b["text"] for b in kq["blockers"] if b["code"] == "session_cap_differs"] == [cau]


# ═══════════════════════════════════════════ dấu "đưa nhầm" ═══════════════════════════════════════════
async def test_sua_dau_cua_em_da_sang_nam_khac_van_duoc_va_ket_qua_cua_em_khac_con_nguyen(
    client, admin_user_in_db, admin_token_headers, d
):
    """Giấy ghi một em. Em thứ hai đưa nhầm, bỏ mà quên đánh dấu, rồi hồ sơ sang năm khác: không sửa được dấu thì tổng lệch mãi."""
    h = admin_token_headers
    nham, dung_em = d["em"][:2]
    sid = await dung(client, h, d, [dung_em, nham], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 1}))
    await bo_em(client, h, sid, nham)
    mid = await ma_em(sid, nham)
    await kiem_lai(client, h, sid)
    ok(await chon(client, h, sid, dung_em, KHONG_CONG_DT))
    await sql("UPDATE admission_profile SET academic_year = :n WHERE id = :p", n=NAM_KHAC, p=nham)
    assert (await ket_qua(client, h, sid))["totals"]["matches"] is False
    out = ok(await sua_dau(client, h, sid, mid, True))
    assert out["version"] == 6 == await phien_ban(sid)
    kq = await ket_qua(client, h, sid)
    assert (kq["totals"]["matches"], kq["run_usable"], dem(kq)) == (True, True, (1, 0, 0))
    assert (await _ly_do_cu(client, h, sid), (await em(client, h, sid, dung_em))["decision"]["outcome"]) == ([], "admitted")
    (dong,) = await vet(sid, "member_mark_corrected")
    ai = {"member_id": mid, "profile_id": nham}
    assert (dong["actor_user_id"], dong["reason"], dong["old_value"], dong["new_value"]) == (
        admin_user_in_db["id"], "Lý do giả sửa dấu", {"version": 5, **ai, "as_mistake": False}, {"version": 6, **ai, "as_mistake": True},
    )


async def _sai_phien_ban(client, h, d, sid):
    return await ma_em(sid, d["em"][1]), {"version": 1}, (409, "REVIEW_SESSION_STALE", "review_session_stale")


async def _dong_cua_lan_xet_khac(client, h, d, sid):
    khac = await dung(client, h, d, [d["em"][1]], kiem=False)
    await bo_em(client, h, khac, d["em"][1])
    return await ma_em(khac, d["em"][1]), {}, (404, "RESOURCE_NOT_FOUND", "review_member_not_found")


async def _khong_phai_lan_bo_gan_nhat(client, h, d, sid):
    cu = await ma_em(sid, d["em"][1])
    await them_ok(client, h, sid, [d["em"][1]], await phien_ban(sid))
    await bo_em(client, h, sid, d["em"][1])
    return cu, {}, (409, "MEMBER_MARK_NOT_LATEST", "member_mark_not_latest")


async def _em_dang_trong_danh_sach(client, h, d, sid):
    return await ma_em(sid, d["em"][0]), {}, (409, "MEMBER_MARK_NOT_LATEST", "member_mark_not_latest")


async def _da_dua_lai_sau_khi_bo(client, h, d, sid):
    cu = await ma_em(sid, d["em"][1])
    await them_ok(client, h, sid, [d["em"][1]], await phien_ban(sid))
    return cu, {}, (409, "MEMBER_MARK_NOT_LATEST", "member_mark_not_latest")


async def _trung_dau_dang_co(client, h, d, sid):
    return await ma_em(sid, d["em"][1]), {"as_mistake": False}, (400, "VALIDATION_ERROR", "member_mark_unchanged")


async def _thieu_ly_do(client, h, d, sid):
    return await ma_em(sid, d["em"][1]), {"reason": "   "}, (422, "VALIDATION_ERROR", None)


TU_CHOI_SUA_DAU = [
    _sai_phien_ban, _dong_cua_lan_xet_khac, _khong_phai_lan_bo_gan_nhat, _em_dang_trong_danh_sach, _da_dua_lai_sau_khi_bo,
    _trung_dau_dang_co, _thieu_ly_do,
]


@pytest.mark.parametrize("ca", TU_CHOI_SUA_DAU, ids=[c.__name__.strip("_") for c in TU_CHOI_SUA_DAU])
async def test_tu_choi_sua_dau_khong_ghi(client, admin_token_headers, d, ca):
    """Không phải Admin, và lần xét đã huỷ hoặc đã khoá: ở ``test_s2_ket_qua_api``."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"][:2], kiem=False)
    await bo_em(client, h, sid, d["em"][1])
    mid, doi, mong = await ca(client, h, d, sid)
    truoc = (await sql("SELECT id, removed_as_mistake FROM admission_review_session_member ORDER BY id")).all(), await phien_ban(sid)
    loi(await sua_dau(client, h, sid, mid, True, **doi), *mong)
    assert ((await sql("SELECT id, removed_as_mistake FROM admission_review_session_member ORDER BY id")).all(), await phien_ban(sid)) == truoc


async def test_moi_em_da_bo_mot_dong_em_da_dua_lai_thi_khong_con(client, admin_token_headers, d):
    h = admin_token_headers
    a, b, c = d["em"]
    sid = await dung(client, h, d, d["em"], kiem=False)
    await bo_em(client, h, sid, a, dua_nham=True)
    await them_ok(client, h, sid, [a], await phien_ban(sid))
    await bo_em(client, h, sid, b)
    await them_ok(client, h, sid, [b], await phien_ban(sid))
    await bo_em(client, h, sid, b, dua_nham=True)
    await bo_em(client, h, sid, c)
    dong = (await so_giay(client, h, sid))["removed_members"]
    assert [(x["profile_id"], x["member_id"], x["removed_as_mistake"], x["can_correct_mark"]) for x in dong] == [
        (c, await ma_em(sid, c), False, True), (b, await ma_em(sid, b), True, True),
    ]


# ═══════════════════════════════════════════ số tối đa giới hạn chỗ ═══════════════════════════════════════════
async def test_so_tren_giay_it_hon_so_em_dat_thi_may_hoi_tung_em(client, admin_token_headers, d):
    """Hai em cùng điểm mà giấy ghi một: máy không tự chọn em nào."""
    h = admin_token_headers
    sid = await dung(client, h, d, d["em"][:2], kiem=False, **QUYET_DINH_CU)
    ok(await luu_so(client, h, sid, hoc_vu={d["oto"]: 1}))
    await kiem_lai(client, h, sid)
    a = d["em"][0]
    khoi = (await em(client, h, sid, a))["decision"]
    assert khoi["seat_ties"] == [{"limit": "session_cap", "seats": 1, "tied": 2}]
    cho = next(o for q in khoi["questions"] if q["question"] == "seat" for o in q["options"] if o["kind"] == CHO)
    assert (cho["label"], cho["enabled"]) == ("Cho trúng", True)


async def test_lan_xet_toan_nam_khong_nhap_so_duoc(client, admin_token_headers, d):
    h = admin_token_headers
    sid = await lan_xet_san(client, h, d, scope_kind="year")
    loi(await luu_so(client, h, sid, hoc_vu={d["oto"]: 1}), 409, "REVIEW_SCOPE_NOT_LIST", "review_scope_not_list")
    assert await _so_trong_csdl(sid) == []
