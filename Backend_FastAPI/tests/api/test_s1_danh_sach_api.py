# tests/api/test_s1_danh_sach_api.py
"""S1 "lần xét theo danh sách" qua REQUEST THẬT (router → deps → dịch vụ → bộ nạp → máy xét → CSDL): tạo lần xét, dán / thêm / bỏ em,
chạy kiểm, bảng kiểm, tệp XLSX, Quyết định cũ. Nguồn: ``HOP-DONG-API-S1`` §2–§7, bổ sung 1, thiết kế bản 4 §5.9.

Mục của §5.9 kiểm ở tệp này: 1 (phần lượt toàn năm), 2, 3, 4, 8, 12 (đếm = lọc = tệp trên dữ liệu thật), 13; và hai ca của bổ sung 1.
Tệp khác: 6 + lựa chọn ⇒ ``test_s1_lua_chon_api.py``; 7 ⇒ ``test_s1_cho_rut_api.py``; 5 ⇒ ``test_s1_hai_phien_api.py``; 9 ⇒
``tests/integration/test_s1_rang_buoc_db.py``; 10 ⇒ ``test_s1_quyen_api.py``; 11 ⇒ ``tests/integration/test_s1_dem_cau_db.py``.

Kết quả mong đợi gõ TAY theo hợp đồng. Dữ liệu GIẢ. Mỗi ca kiểm MỘT bất biến.
"""
from __future__ import annotations

import io
import json

import pytest
import pytest_asyncio
from openpyxl import load_workbook
from sqlalchemy import text

import app.database as csdl
from app.database import AsyncSessionLocal
from tests.api.gd2b_lan_xet_tro_giup import (
    NAM,
    NAM_KHAC,
    P,
    ho_so_xet,
    khong_du_lieu_ca_nhan,
    lan_xet,
    nen_lan_xet,
    so_run,
    sql,
)
from tests.api.s1_tro_giup import (
    bang,
    bo,
    bo_ok,
    chay,
    chay_ok,
    chi_tiet,
    dong_luot,
    json_cua,
    lan_xet_san,
    loi,
    luu_san,
    ma_canh_bao,
    ma_muc,
    tao,
    them,
    them_ok,
    theo_ho_so,
    tim,
    vet,
)
from tests.fixtures.hoi_dong_seed import ho_so, ma_gia
from tests.integration.test_gd2b_bt35_toan_luot_db import QUY_TAC_GIAY

pytestmark = pytest.mark.integration

QD = {"old_decision_number": "15/QĐ-GIA", "old_decision_date": "2026-09-01"}


@pytest_asyncio.fixture
async def nen(setup_test_database):
    """Danh mục + sáu hồ sơ đã nộp năm 2026 (x, y, z đạt; lech cần quyết; duoi_san không đạt; thieu chưa đủ), một hồ sơ năm 2027 và một
    bản nháp trống trơn."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["hs"] = {
            "x": await ho_so_xet(conn, d, 41_001, full_name="Trò Giả Ánh"),
            "y": await ho_so_xet(conn, d, 41_002, full_name="Trò Giả Bình"),
            "z": await ho_so_xet(conn, d, 41_003, full_name="Trò Giả Cúc"),
            "lech": await ho_so_xet(conn, d, 41_004, nganh_hoc_phi="duoc_cd", full_name="Trò Giả Dung"),
            "duoi_san": await ho_so_xet(
                conn, d, 41_005, nv=(("duoc_cd", "cq", "g1"),), nganh_hoc_phi="duoc_cd", full_name="Trò Giả Én"
            ),
            "thieu": await ho_so_xet(conn, d, 41_006, du_giay_hoc_phi=False, full_name="=Trò Giả Giang"),
            "nam_khac": await ho_so(conn, d, cccd=ma_gia(41_007), nam=NAM_KHAC, status="submitted"),
            "nhap": await ho_so(conn, d, cccd=ma_gia(41_008), status="draft", uses_choice_engine=True),
        }
    await sql(
        "UPDATE admission_profile SET applied_rules = CAST(:a AS jsonb) WHERE id = :p",
        a=json.dumps(QUY_TAC_GIAY), p=d["hs"]["nhap"],
    )
    return d


async def _so_thanh_vien(sid: int) -> int:
    return (
        await sql("SELECT count(*) FROM admission_review_session_member WHERE session_id = :s", s=sid)
    ).scalar_one()



# ═══════════════════════════════════════════ E1 / E2 / E3 ═══════════════════════════════════════════
async def test_tao_khong_gui_pham_vi_thi_ra_lan_xet_toan_nam(client, admin_token_headers, nen):
    """Mục 1: giao diện cũ không gửi trường mới ⇒ đúng lần xét toàn năm, chỉ có thao tác của lần xét toàn năm."""
    out = await tao(client, admin_token_headers, nen, scope_kind=None)
    assert (out["scope_kind"], out["old_decision"], out["member_count"]) == ("year", None, None)
    assert out["available_actions"] == ["edit_floors", "run_evaluate", "cancel", "select"]


async def test_tao_theo_danh_sach_kem_quyet_dinh_cu(client, admin_token_headers, nen):
    out = await tao(client, admin_token_headers, nen, **QD)
    assert (out["scope_kind"], out["member_count"], out["version"]) == ("list", 0, 1)
    assert out["old_decision"] == {"number": "15/QĐ-GIA", "signed_on": "2026-09-01"}
    assert out["available_actions"] == [
        "edit_members", "edit_old_decision", "edit_floors", "run_evaluate", "cancel", "edit_caps", "adjust", "select",
    ]
    assert out["can_view_runs"] is True


@pytest.mark.parametrize("mot_nua", [{"old_decision_number": "15/QĐ-GIA"}, {"old_decision_date": "2026-09-01"}])
async def test_tao_quyet_dinh_cu_thieu_mot_nua_400(client, admin_token_headers, nen, mot_nua):
    r = await client.post(P, headers=admin_token_headers, json={
        "academic_year": NAM, "admission_round_id": nen["vong"], "scope_kind": "list", **mot_nua})
    loi(r, 400, "VALIDATION_ERROR", "old_decision_incomplete")


async def test_tao_quyet_dinh_cu_o_lan_xet_toan_nam_400(client, admin_token_headers, nen):
    r = await client.post(P, headers=admin_token_headers, json={
        "academic_year": NAM, "admission_round_id": nen["vong"], "scope_kind": "year", **QD})
    loi(r, 400, "VALIDATION_ERROR", "old_decision_scope_invalid")


async def test_danh_sach_lan_xet_loc_theo_pham_vi_va_admin_tao_duoc(client, admin_token_headers, nen):
    """E2: lọc ``scope_kind``; ``can_create`` của Admin (bổ sung 1 §1)."""
    h = admin_token_headers
    nam, ds = (await tao(client, h, nen, scope_kind="year"))["id"], (await tao(client, h, nen))["id"]
    for loc, ky_vong in (({}, [ds, nam]), ({"scope_kind": "list"}, [ds]), ({"scope_kind": "year"}, [nam])):
        than = (await client.get(P, headers=h, params=loc)).json()
        assert ([x["id"] for x in than["items"]], than["total"], than["can_create"]) == (ky_vong, len(ky_vong), True), loc


# ═══════════════════════════════════════════ M4 — xem trước ═══════════════════════════════════════════
async def _xem_truoc(client, h, sid, codes) -> dict:
    r = await client.post(f"{P}/{sid}/members/preview", headers=h, json={"codes": codes})
    assert r.status_code == 200, r.text
    assert r.headers.get("cache-control") == "no-store"
    return r.json()


async def test_xem_truoc_bao_dung_ma_tung_dong(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    khac = (await tao(client, h, nen))["id"]
    await them_ok(client, h, khac, [hs["y"]], 1)
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["z"]], 1)
    codes = [
        ma_gia(41_001), " %s " % ma_gia(41_001), "12", None, ma_gia(49_999), ma_gia(41_007), ma_gia(41_003), ma_gia(41_002),
    ]
    out = await _xem_truoc(client, h, sid, codes)
    assert [(r["line_no"], r["status"], r["error_code"]) for r in out["rows"]] == [
        (1, "ok", None), (2, "error", "duplicate"), (3, "error", "bad_format"), (4, "error", "bad_format"),
        (5, "error", "not_found"), (6, "error", "wrong_year"), (7, "error", "already_member"),
        (8, "warning", "in_other_draft_list"),
    ]
    assert (out["ok_count"], out["error_count"], out["can_confirm"]) == (2, 6, False)
    assert (out["session_version"], out["member_count"], out["member_limit"]) == (2, 1, 1000)
    assert out["rows"][0]["profile"] == {
        "profile_id": hs["x"], "profile_code": "HS-2026-%05d" % hs["x"], "full_name": "Trò Giả Ánh"}


async def test_xem_truoc_khong_ghi_gi(client, admin_token_headers, nen):
    h = admin_token_headers
    sid = (await tao(client, h, nen))["id"]
    out = await _xem_truoc(client, h, sid, [ma_gia(41_001), ma_gia(41_002)])
    assert out["can_confirm"] is True
    assert (await _so_thanh_vien(sid), (await lan_xet(sid))[1]) == (0, 1)


async def test_xem_truoc_dong_canh_bao_van_xac_nhan_duoc(client, admin_token_headers, nen):
    """Em đang ở danh sách nháp khác: chỉ cảnh báo, không chặn."""
    h, hs = admin_token_headers, nen["hs"]
    await them_ok(client, h, (await tao(client, h, nen))["id"], [hs["y"]], 1)
    sid = (await tao(client, h, nen))["id"]
    out = await _xem_truoc(client, h, sid, [ma_gia(41_002)])
    assert (out["rows"][0]["status"], out["can_confirm"]) == ("warning", True)


# ═══════════════════════════════════════════ M5 — thêm ═══════════════════════════════════════════
async def test_them_em_tang_version_giu_thu_tu_dan_ghi_vet_khong_ma(client, admin_token_headers, admin_user_in_db, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    out = await them_ok(client, h, sid, [hs["z"], hs["x"], hs["y"]], 1)
    assert (out["version"], out["member_count"]) == (2, 3)
    assert [x["profile_id"] for x in (await bang(client, h, sid))["items"]] == [hs["z"], hs["x"], hs["y"]]
    (v,) = await vet(sid, "members_added")
    assert v["actor_user_id"] == admin_user_in_db["id"]
    assert v["new_value"] == {"version": 2, "member_count": 3, "profile_ids": [hs["z"], hs["x"], hs["y"]]}


async def test_them_co_em_khac_nam_thi_tu_choi_ca_luot(client, admin_token_headers, nen):
    """Mục 4, vế thứ nhất: một em sai ⇒ không em nào vào, ``version`` không đổi."""
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    than = loi(await them(client, h, sid, [hs["x"], hs["nam_khac"]], 1), 400, "VALIDATION_ERROR", "review_members_invalid")
    assert [(r["line_no"], r["error_code"]) for r in than["rows"]] == [(2, "wrong_year")]
    assert (await _so_thanh_vien(sid), (await lan_xet(sid))[1]) == (0, 1)


async def test_them_em_da_co_hoac_khong_ton_tai_400(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"]], 1)
    r = await them(client, h, sid, [hs["y"], hs["x"], 2_147_480_000, hs["y"]], 2)
    than = loi(r, 400, "VALIDATION_ERROR", "review_members_invalid")
    assert [(x["line_no"], x["error_code"]) for x in than["rows"]] == [
        (2, "already_member"), (3, "not_found"), (4, "duplicate")]


async def test_them_sai_version_409(client, admin_token_headers, nen):
    h = admin_token_headers
    sid = (await tao(client, h, nen))["id"]
    than = loi(await them(client, h, sid, [nen["hs"]["x"]], 7), 409, "REVIEW_SESSION_STALE", "review_session_stale")
    assert than["current_version"] == 1 and await _so_thanh_vien(sid) == 0


async def test_them_vuot_tran_1000_em_409(client, admin_token_headers, nen, monkeypatch):
    """Trần đếm số em ĐANG CÓ + số em thêm. Trần hạ xuống 2 cho ca này (dựng 1.000 hồ sơ giả thì quá chậm); con số 1.000 ghim ở
    ``test_s1_hop_dong_api.py`` và ở ca xem trước."""
    from app.services import admission_review_member_service as dv

    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"]], 1)
    monkeypatch.setattr(dv, "REVIEW_MEMBER_LIMIT", 2)
    than = loi(await them(client, h, sid, [hs["y"], hs["z"]], 2), 409, "REVIEW_MEMBER_LIMIT", "review_member_limit")
    assert (than["limit"], than["member_count"]) == (2, 1)
    assert await _so_thanh_vien(sid) == 1


async def test_thao_tac_danh_sach_tren_lan_xet_toan_nam_409(client, admin_token_headers, nen):
    h = admin_token_headers
    sid = (await tao(client, h, nen, scope_kind="year"))["id"]
    loi(await them(client, h, sid, [nen["hs"]["x"]], 1), 409, "REVIEW_SCOPE_NOT_LIST", "review_scope_not_list")
    r = await client.get(f"{P}/{sid}/members", headers=h)
    loi(r, 409, "REVIEW_SCOPE_NOT_LIST", "review_scope_not_list")


async def _huy(client, h, sid: int, phien_ban: int) -> None:
    r = await client.post(f"{P}/{sid}/cancel", headers=h, json={"version": phien_ban, "reason": "Lý do giả huỷ"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text


async def test_lan_xet_da_huy_thi_khong_them_duoc(client, admin_token_headers, nen):
    h = admin_token_headers
    sid = (await tao(client, h, nen))["id"]
    r = await client.post(f"{P}/{sid}/cancel", headers=h, json={"version": 1, "reason": "Lý do giả huỷ"})
    assert r.status_code == 200, r.text
    loi(await them(client, h, sid, [nen["hs"]["x"]], 2), 409, "REVIEW_SESSION_NOT_DRAFT", "review_session_not_draft")


# ═══════════════════════════════════════════ M6 — bỏ ═══════════════════════════════════════════
async def test_bo_em_giu_dong_ghi_ly_do_va_vet(client, admin_token_headers, admin_user_in_db, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"], hs["y"]], 1)
    mid = (await theo_ho_so(client, h, sid))[hs["x"]]["member_id"]
    out = await bo_ok(client, h, sid, hs["x"], 2)
    assert (out["version"], out["member_count"]) == (3, 1)
    dong = (
        await sql(
            "SELECT removed_by_user_id, remove_reason, removed_at IS NOT NULL FROM admission_review_session_member WHERE id = :m",
            m=mid,
        )
    ).one()
    assert tuple(dong) == (admin_user_in_db["id"], "Lý do giả bỏ em", True)
    (v,) = await vet(sid, "member_removed")
    assert v["new_value"] == {"version": 3, "member_count": 1, "member_id": mid, "profile_id": hs["x"], "as_mistake": False}
    assert (await bang(client, h, sid))["removed_count"] == 1


async def test_bo_em_da_bo_roi_404(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"]], 1)
    mid = (await theo_ho_so(client, h, sid))[hs["x"]]["member_id"]
    await bo_ok(client, h, sid, hs["x"], 2)
    r = await client.post(f"{P}/{sid}/members/{mid}/remove", headers=h, json={"reason": "Lần hai", "version": 3})
    loi(r, 404, "RESOURCE_NOT_FOUND", "review_member_not_found")


async def test_bo_em_cua_lan_xet_khac_404_khong_dung_toi(client, admin_token_headers, nen):
    """``member_id`` của lần xét khác: 404 và em ấy vẫn còn ở danh sách của mình."""
    h, hs = admin_token_headers, nen["hs"]
    a, b = (await tao(client, h, nen))["id"], (await tao(client, h, nen))["id"]
    await them_ok(client, h, a, [hs["x"]], 1)
    mid = (await theo_ho_so(client, h, a))[hs["x"]]["member_id"]
    r = await client.post(f"{P}/{b}/members/{mid}/remove", headers=h, json={"reason": "Lý do giả", "version": 1})
    loi(r, 404, "RESOURCE_NOT_FOUND", "review_member_not_found")
    assert list(await theo_ho_so(client, h, a)) == [hs["x"]]


async def test_bo_roi_dua_lai_thi_tao_dong_moi(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"]], 1)
    await bo_ok(client, h, sid, hs["x"], 2)
    await them_ok(client, h, sid, [hs["x"]], 3)
    than = await bang(client, h, sid)
    assert (than["member_count"], than["removed_count"], await _so_thanh_vien(sid)) == (1, 0, 2)


# ═══════════════════════════════════════════ chạy kiểm ═══════════════════════════════════════════
async def test_danh_sach_rong_khong_chay_duoc_khong_co_luot(client, admin_token_headers, nen):
    """Mục 3, vế thứ nhất."""
    h = admin_token_headers
    sid = await lan_xet_san(client, h, nen)
    loi(await chay(client, h, sid, 2), 409, "REVIEW_LIST_EMPTY", "review_list_empty")
    assert await so_run(sid) == 0


@pytest.mark.parametrize("pham_vi", ["list", "year"])
async def test_trang_luot_noi_ro_pham_vi_ke_ca_khi_chua_co_luot_nao(client, admin_token_headers, nen, pham_vi):
    """Bổ sung 6 §2: khoá ở cấp TRANG để giao diện phân biệt được máy chủ có S1 dù một lượt mất hết khoá S1."""
    h = admin_token_headers
    sid = await lan_xet_san(client, h, nen, scope_kind=pham_vi)
    if pham_vi == "list":
        await them_ok(client, h, sid, [nen["hs"]["x"]], 2)
    for so_luot in (0, 1):
        trang = (await client.get(f"{P}/{sid}/runs", headers=h)).json()
        assert (trang["total"], trang["scope_kind"], trang["supports_list_scope"]) == (so_luot, pham_vi, True)
        if so_luot == 0:
            await chay_ok(client, h, sid, 3 if pham_vi == "list" else 2)


async def test_em_ngoai_danh_sach_khong_co_dong(client, admin_token_headers, nen):
    """Mục 3, vế thứ hai: năm 2026 có sáu hồ sơ đã nộp; danh sách hai em ⇒ lượt đúng hai dòng."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["y"], hs["x"]], 2)
    run = await chay_ok(client, h, sid, 3)
    assert set(await dong_luot(client, h, sid, run["id"])) == {hs["x"], hs["y"]}
    assert (run["summary"]["rows_total"], run["rule_version"]) == (2, "gd2c-list-3")
    assert (run["inputs"]["scope_kind"], run["inputs"]["member_count"]) == ("list", 2)


async def test_em_doi_nam_sau_khi_them_thi_khong_chay_duoc(client, admin_token_headers, nen):
    """Mục 4, vế thứ hai."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"], hs["y"]], 2)
    await sql("UPDATE admission_profile SET academic_year = :n WHERE id = :p", n=NAM_KHAC, p=hs["x"])
    than = loi(await chay(client, h, sid, 3), 409, "REVIEW_MEMBER_YEAR_CHANGED", "review_member_year_changed")
    assert than["count"] == 1 and await so_run(sid) == 0


async def test_luot_toan_nam_van_bo_qua_nhap_va_giu_khuon_dau_vao(client, admin_token_headers, nen):
    """Mục 1: lượt toàn năm vẫn đúng sáu hồ sơ đã nộp, đúng nhãn luật, ``inputs`` lưu trong CSDL đúng sáu khoá cũ."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen, scope_kind="year")
    run = await chay_ok(client, h, sid, 2)
    assert set(await dong_luot(client, h, sid, run["id"])) == {
        hs[k] for k in ("x", "y", "z", "lech", "duoi_san", "thieu")}
    assert (run["rule_version"], run["input_outdated"]) == ("gd2b-4", False)
    luu = (await sql("SELECT inputs FROM admission_review_run WHERE id = :r", r=run["id"])).scalar_one()
    assert set(json_cua(luu)) == {"academic_year", "session_version", "floors", "quota_table", "fee_gate_mode", "snapshot_at"}


async def test_em_dat_o_danh_sach_khong_doi_dong_cua_em_o_luot_toan_nam(client, admin_token_headers, nen):
    """Mục 2: so NGUYÊN dòng (mọi trường, gồm ``row_hash`` và cờ) của lượt toàn năm trước và sau khi một lần xét theo danh sách cho em
    ấy đạt."""
    h, x = admin_token_headers, nen["hs"]["x"]
    nam = await lan_xet_san(client, h, nen, scope_kind="year")
    truoc = (await dong_luot(client, h, nam, (await chay_ok(client, h, nam, 2))["id"]))[x]
    ds = await lan_xet_san(client, h, nen)
    await them_ok(client, h, ds, [x], 2)
    run = await chay_ok(client, h, ds, 3)
    assert (await dong_luot(client, h, ds, run["id"]))[x]["tab"] == "auto"  # tiền đề: em đạt thật ở danh sách
    sau = (await dong_luot(client, h, nam, (await chay_ok(client, h, nam, 2))["id"]))[x]
    assert sau == truoc


async def test_em_dat_o_hai_danh_sach_nhap_thi_co_canh_bao(client, admin_token_headers, nen):
    """Đối chứng của mục 2: giữa HAI lần xét theo danh sách thì cờ "đang ở danh sách nháp khác" vẫn bật."""
    h, x = admin_token_headers, nen["hs"]["x"]
    for _ in range(2):
        sid = await lan_xet_san(client, h, nen)
        await them_ok(client, h, sid, [x], 2)
        await chay_ok(client, h, sid, 3)
    muc = (await theo_ho_so(client, h, sid))[x]
    assert (muc["result"], ma_canh_bao(muc)) == ("passed_with_warning", ["selected_in_other_draft_session"])


async def _a_da_kiem_b_chua(client, h, nen) -> tuple:
    """Danh sách A đã kiểm và xếp em x (``version`` 3); danh sách B cũng có em x, chưa kiểm (``version`` 3)."""
    a, b = await lan_xet_san(client, h, nen), await lan_xet_san(client, h, nen)
    for sid in (a, b):
        await them_ok(client, h, sid, [nen["hs"]["x"]], 2)
    run = await chay_ok(client, h, a, 3)
    assert (await dong_luot(client, h, a, run["id"]))[nen["hs"]["x"]]["tab"] == "auto"  # tiền đề
    return a, b


async def _canh_bao_x(client, h, nen, sid) -> list:
    await chay_ok(client, h, sid, 3)
    return ma_canh_bao((await theo_ho_so(client, h, sid))[nen["hs"]["x"]])


@pytest.mark.parametrize("cach", ["bo_em", "doi_diem_san", "doi_chi_tieu", "doi_bo_luat"])
async def test_ket_qua_cu_cua_danh_sach_kia_khong_sinh_canh_bao(client, admin_token_headers, nen, monkeypatch, cach):
    """Codex R1: lượt mới nhất của A đã cũ (bảng kiểm của A cũng thôi hiện kết quả) ⇒ B không được báo em x "đang được xếp" ở A."""
    h = admin_token_headers
    a, b = await _a_da_kiem_b_chua(client, h, nen)
    if cach == "bo_em":
        await bo_ok(client, h, a, nen["hs"]["x"], 3)
    elif cach == "doi_diem_san":
        await luu_san(client, h, nen, a, 3, oto="9.50")
    elif cach == "doi_chi_tieu":
        await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=nen["ai"]["oto_cd"])
    else:
        monkeypatch.setattr("app.services.admission_review_rules.RULE_VERSION_LIST", "gd2c-list-thu")
    assert await _canh_bao_x(client, h, nen, b) == []


async def _moi_noi_hien_x(client, h, nen, sid) -> list:
    """Mã cảnh báo của em x ở cả bốn nơi: bảng kiểm, route tìm, chi tiết một em, tệp XLSX (câu chữ)."""
    x = nen["hs"]["x"]
    muc = (await theo_ho_so(client, h, sid))[x]
    (tim_x,) = [m for m in (await tim(client, h, sid, "HS-2026-%05d" % x))["items"] if m["profile_id"] == x]
    ct = await client.get(f"{P}/{sid}/members/{muc['member_id']}", headers=h)
    assert ct.status_code == 200, ct.text
    _, dong, _ = await _tai(client, h, sid)
    cau = [d[5] for d in dong[7:] if d[4] == "Cảnh báo"]
    assert cau == [w["text"] for w in muc["warnings"]]
    return [ma_canh_bao(m) for m in (muc, tim_x, ct.json()["item"])]


async def test_bo_em_khoi_danh_sach_kia_thi_canh_bao_da_ghi_cung_het(client, admin_token_headers, nen):
    """Codex lần 3 V1: B đã kiểm khi em x còn đạt ở A ⇒ dòng của B mang cờ. A bỏ em x ⇒ B KHÔNG đổi gì, không cần kiểm lại, mà vẫn phải
    thôi báo "đang được xếp ở lần xét khác"."""
    h = admin_token_headers
    a, b = await _a_da_kiem_b_chua(client, h, nen)
    assert await _canh_bao_x(client, h, nen, b) == ["selected_in_other_draft_session"]  # tiền đề
    await bo_ok(client, h, a, nen["hs"]["x"], 3)
    than = await bang(client, h, b)
    assert (than["input_outdated"], than["rule_outdated"], than["can_export"]) == (False, False, True)
    assert (than["counts"]["passed"], than["counts"]["passed_with_warning"]) == (1, 0)
    assert await _moi_noi_hien_x(client, h, nen, b) == [[], [], []]


async def test_danh_sach_kia_kiem_sau_thi_canh_bao_hien_ngay_o_day(client, admin_token_headers, nen):
    """Chiều ngược lại: B kiểm trước (chưa ai xếp em x), A kiểm sau và xếp em x ⇒ B báo ngay, không đợi kiểm lại."""
    h, x = admin_token_headers, nen["hs"]["x"]
    a, b = await lan_xet_san(client, h, nen), await lan_xet_san(client, h, nen)
    for sid in (a, b):
        await them_ok(client, h, sid, [x], 2)
    assert await _canh_bao_x(client, h, nen, b) == []  # tiền đề
    await chay_ok(client, h, a, 3)
    assert await _moi_noi_hien_x(client, h, nen, b) == [["selected_in_other_draft_session"]] * 3
    than = await bang(client, h, b)
    assert (than["counts"]["passed"], than["counts"]["passed_with_warning"], than["passed_total"]) == (0, 1, 1)


async def test_huy_danh_sach_kia_thi_canh_bao_het(client, admin_token_headers, nen):
    h = admin_token_headers
    a, b = await _a_da_kiem_b_chua(client, h, nen)
    assert await _canh_bao_x(client, h, nen, b) == ["selected_in_other_draft_session"]  # tiền đề
    await _huy(client, h, a, 3)
    assert ma_canh_bao((await theo_ho_so(client, h, b))[nen["hs"]["x"]]) == []


async def test_danh_sach_kia_kiem_lai_thi_canh_bao_tro_lai(client, admin_token_headers, nen):
    h = admin_token_headers
    a, b = await _a_da_kiem_b_chua(client, h, nen)
    await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=nen["ai"]["oto_cd"])
    await chay_ok(client, h, a, 3)
    assert await _canh_bao_x(client, h, nen, b) == ["selected_in_other_draft_session"]


async def test_toan_nam_van_doi_chieu_luot_moi_nhat_nhu_truoc(client, admin_token_headers, nen):
    """Lần xét toàn năm không có khái niệm đầu vào cũ: chỉ tiêu đổi sau lượt của A, cờ ở B vẫn bật như trước S1."""
    h, x = admin_token_headers, nen["hs"]["x"]
    a, b = [await lan_xet_san(client, h, nen, scope_kind="year") for _ in range(2)]
    await chay_ok(client, h, a, 2)
    await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=nen["ai"]["oto_cd"])
    run = await chay_ok(client, h, b, 2)
    assert "selected_in_other_draft_session" in (await dong_luot(client, h, b, run["id"]))[x]["flags"]


async def test_ban_nhap_trong_tron_van_co_dong_du_ma(client, admin_token_headers, nen):
    """Mục 8: lượt không lỗi; dòng nêu ĐỦ mọi thứ thiếu, không dừng ở "còn là bản nháp"."""
    h, nhap = admin_token_headers, nen["hs"]["nhap"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [nhap], 2)
    run = await chay_ok(client, h, sid, 3)
    dong = (await dong_luot(client, h, sid, run["id"]))[nhap]
    assert dong["tab"] == "ineligible"
    assert {"profile_draft", "nhieu_nv_khong_co_nv", "thieu_hoc_phi_hk1", "mandatory_document_missing"} <= set(dong["reason_codes"])
    muc = (await theo_ho_so(client, h, sid))[nhap]
    assert muc["result"] == "incomplete" and set(ma_muc(muc)) == set(dong["reason_codes"])


@pytest.mark.parametrize(
    "trang_thai, ket_qua, ma", [("rejected", "incomplete", "profile_rejected"), ("withdrawn", "withdrawn", "profile_withdrawn")]
)
async def test_ho_so_bi_tu_choi_hoac_da_rut_van_co_dong(client, admin_token_headers, nen, trang_thai, ket_qua, ma):
    h, x = admin_token_headers, nen["hs"]["x"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [x], 2)
    await sql("UPDATE admission_profile SET status = :t WHERE id = :p", t=trang_thai, p=x)
    await chay_ok(client, h, sid, 3)
    muc = (await theo_ho_so(client, h, sid))[x]
    assert (muc["result"], ma_muc(muc)) == (ket_qua, [ma])


# ═══════════════════════════════════════════ bổ sung 1 §2 — cờ của lượt ═══════════════════════════════════════════
async def _co(client, h, sid) -> tuple:
    r = (await chi_tiet(client, h, sid))["latest_run"]
    return r["config_changed_since_run"], r["input_outdated"], r["rule_outdated"]


async def test_them_roi_bo_chinh_em_ay_thi_ca_hai_co_deu_tat(client, admin_token_headers, nen):
    """Bổ sung 1 §2: ``version`` đã tăng hai lần nhưng đầu vào của máy xét y nguyên."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"]], 2)
    await chay_ok(client, h, sid, 3)
    await them_ok(client, h, sid, [hs["y"]], 3)
    assert await _co(client, h, sid) == (True, True, False)
    await bo_ok(client, h, sid, hs["y"], 4)
    assert (await lan_xet(sid))[1] == 5 and await _co(client, h, sid) == (False, False, False)


DOI_CHI_TIEU = {
    "giam_chi_tieu_nganh": "UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = %(oto)d",
    "chi_tang_version_bang": "UPDATE admission_quota_table SET version = version + 1 WHERE academic_year = %(nam)d",
}


@pytest.mark.parametrize("cach", sorted(DOI_CHI_TIEU))
async def test_bang_chi_tieu_doi_thi_ket_qua_cu_o_moi_noi(client, admin_token_headers, nen, cach):
    """Codex S4 (bổ sung 3 §1): danh sách, điểm sàn, giấy tờ, học phí y nguyên, chỉ bảng chỉ tiêu đổi ⇒ cờ của lượt, bảng kiểm, khung chi
    tiết và cổng tải tệp cùng coi kết quả là cũ. Ca ``chi_tang_version_bang``: sửa trần nhóm chỉ hiện ở ``version``."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"]], 2)
    await chay_ok(client, h, sid, 3)
    truoc = await bang(client, h, sid)
    assert (truoc["input_outdated"], truoc["passed_total"], truoc["can_export"]) == (False, 1, True)  # tiền đề
    kq = await sql(DOI_CHI_TIEU[cach] % {"oto": nen["ai"]["oto_cd"], "nam": NAM})
    assert kq.rowcount == 1
    assert await _co(client, h, sid) == (True, True, False)
    than = await bang(client, h, sid)
    assert (than["input_outdated"], than["passed_total"], than["can_export"]) == (True, None, False)
    ct = await client.get(f"{P}/{sid}/members/{than['items'][0]['member_id']}", headers=h)
    assert ct.json()["input_outdated"] is True
    r = await client.get(f"{P}/{sid}/members/export", headers=h)
    loi(r, 409, "REVIEW_EXPORT_NOT_READY", "review_export_not_ready")
    assert await vet(sid, "members_exported") == []


@pytest.mark.parametrize("ca", ["binh_thuong", "hoc_vu_da_xoa_mem", "nam_khong_co_hoc_vu"])
async def test_trang_thai_bang_chi_tieu_cung_dau_voi_bang_chi_tieu(nen, ca):
    """``quota_table_state`` đọc trạng thái và chỉ tiêu bằng một câu riêng ⇒ dấu phải trùng dấu mà trang bảng chỉ tiêu tính."""
    from app.services.admission_quota_table_service import read_quota_fingerprint
    from app.services.admission_review_service import quota_table_state

    nam = NAM
    if ca == "hoc_vu_da_xoa_mem":
        await sql("UPDATE offering_academic_info SET is_deleted = true WHERE id = :i", i=nen["ai"]["oto_lt"])
    if ca == "nam_khong_co_hoc_vu":
        nam = 2099
        await sql("INSERT INTO admission_quota_table (academic_year, status, version) VALUES (:y, 'draft', 7)", y=nam)
    async with AsyncSessionLocal() as s:
        so_hoc_vu = (
            await s.execute(text("SELECT count(*) FROM offering_academic_info WHERE academic_year = :y"), {"y": nam})
        ).scalar_one()
        assert (so_hoc_vu == 0) == (ca == "nam_khong_co_hoc_vu")  # tiền đề
        bang_ct = await quota_table_state(s, nam)
        assert bang_ct == {
            "status": "draft", "version": 7 if nam == 2099 else 1, "quota_fingerprint": await read_quota_fingerprint(s, nam)
        }


async def test_kiem_lai_sau_khi_doi_chi_tieu_thi_het_cu(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"]], 2)
    await chay_ok(client, h, sid, 3)
    await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=nen["ai"]["oto_cd"])
    await chay_ok(client, h, sid, 3)
    assert await _co(client, h, sid) == (False, False, False)
    assert (await bang(client, h, sid))["can_export"] is True


async def test_danh_sach_lan_xet_cung_thay_chi_tieu_doi_o_ca_hai_pham_vi(client, admin_token_headers, nen):
    """E2 đọc bảng chỉ tiêu một lần cho cả trang: lần xét theo danh sách bật cả hai cờ; toàn năm giữ như trước (chỉ cờ cấu hình)."""
    h, hs = admin_token_headers, nen["hs"]
    ds = await lan_xet_san(client, h, nen)
    await them_ok(client, h, ds, [hs["x"]], 2)
    await chay_ok(client, h, ds, 3)
    nam = await lan_xet_san(client, h, nen, scope_kind="year")
    await chay_ok(client, h, nam, 2)

    async def _co_e2():
        return {
            x["id"]: (x["latest_run"]["config_changed_since_run"], x["latest_run"]["input_outdated"])
            for x in (await client.get(P, headers=h)).json()["items"]
        }

    assert await _co_e2() == {ds: (False, False), nam: (False, False)}
    await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=nen["ai"]["oto_cd"])
    assert await _co_e2() == {ds: (True, True), nam: (True, False)}


async def test_doi_diem_san_thi_ket_qua_cu(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"]], 2)
    await chay_ok(client, h, sid, 3)
    await luu_san(client, h, nen, sid, 3, oto="13.00")
    assert await _co(client, h, sid) == (True, True, False)


# ═══════════════════════════════════════════ M1 / M2 / M3 — bảng kiểm ═══════════════════════════════════════════
@pytest_asyncio.fixture
async def da_kiem(client, admin_token_headers, nen):
    """Danh sách năm em, đã chạy một lượt: hai đạt, một cần quyết, một không đạt, một chưa đủ (``version`` 3)."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen, **QD)
    await them_ok(client, h, sid, [hs[k] for k in ("x", "y", "lech", "duoi_san", "thieu")], 2)
    run = await chay_ok(client, h, sid, 3)
    return {"sid": sid, "rid": run["id"], "hs": hs, "d": nen}


async def test_bang_kiem_dem_dung_tung_ket_qua(client, admin_token_headers, da_kiem):
    than = await bang(client, admin_token_headers, da_kiem["sid"])
    assert than["counts"] == {
        "passed": 2, "passed_with_warning": 0, "needs_decision": 1, "incomplete": 1, "not_passed": 1, "withdrawn": 0,
        "not_checked": 0, "action_needed": 3,
    }
    assert (than["member_count"], than["passed_total"], than["run"]["id"]) == (5, 2, da_kiem["rid"])
    assert (than["notice"], than["input_outdated"], than["can_export"], than["export_blocked_text"]) == (None, False, True, None)


async def test_bam_loc_ra_dung_so_em_da_dem(client, admin_token_headers, da_kiem):
    """Mục 12: ô đếm và danh sách sau khi bấm lọc dùng cùng một bảng — theo kết quả và theo nhóm xử lý."""
    h, sid = admin_token_headers, da_kiem["sid"]
    than = await bang(client, h, sid)
    for ket_qua, so in than["counts"].items():
        assert (await bang(client, h, sid, result=ket_qua))["total"] == so, ket_qua
    assert than["owner_groups"]
    for nhom in than["owner_groups"]:
        assert (await bang(client, h, sid, owner_group=nhom["code"]))["total"] == nhom["member_count"], nhom["code"]


async def test_tim_khong_phan_biet_dau_va_theo_ma_ho_so(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    for q in ("tro gia binh", "BÌNH", "HS-2026-%05d" % hs["y"]):
        assert [x["profile_id"] for x in (await tim(client, h, sid, q))["items"]] == [hs["y"]], q


async def test_tim_cung_phan_hoi_voi_bang_kiem_va_ket_hop_bo_loc(client, admin_token_headers, da_kiem):
    """Chữ tìm rỗng ⇒ đúng thân của M1; kèm bộ lọc ⇒ kết hợp VÀ; số đếm luôn trên CẢ danh sách."""
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    m1 = await bang(client, h, sid)
    assert await tim(client, h, sid, "  ") == m1
    than = await tim(client, h, sid, "tro gia", result="action_needed", page_size=1)
    assert (than["total"], len(than["items"]), than["counts"]) == (3, 1, m1["counts"])
    assert [x["profile_id"] for x in (await tim(client, h, sid, "tro gia", result="needs_decision"))["items"]] == [hs["lech"]]


async def test_bang_kiem_khong_nhan_chu_tim_tren_url(client, admin_token_headers, da_kiem):
    """``?q=`` không còn là tham số: gửi lên cũng không lọc (không có đường nào đưa chữ tìm qua URL mà chạy được)."""
    h, sid = admin_token_headers, da_kiem["sid"]
    assert (await bang(client, h, sid, q="khong co ai ten nay"))["total"] == 5


async def test_phan_trang_ghep_du_danh_sach(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    trang = [await bang(client, h, sid, page=p, page_size=2) for p in (1, 2, 3)]
    assert [x["profile_id"] for t in trang for x in t["items"]] == [hs[k] for k in ("x", "y", "lech", "duoi_san", "thieu")]
    assert {(t["total"], t["total_pages"]) for t in trang} == {(5, 3)}


async def test_em_them_sau_luot_kiem_la_chua_kiem_va_an_so_dat(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    await them_ok(client, h, sid, [hs["z"]], 3)
    than = await bang(client, h, sid)
    assert than["items"][-1]["result"] == "not_checked" and than["counts"]["not_checked"] == 1
    assert (than["passed_total"], than["input_outdated"], than["can_export"]) == (None, True, False)
    assert than["notice"] == (
        "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm. Cần kiểm lại để cập nhật kết quả."
    )


async def test_bo_het_em_thi_cau_canh_bao_khong_bao_kiem_lai(client, admin_token_headers, nen):
    """Codex lần 5 X4: danh sách rỗng thì không kiểm được ⇒ câu cảnh báo chỉ nêu sự thật."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["x"]], 2)
    await chay_ok(client, h, sid, 3)
    await bo_ok(client, h, sid, hs["x"], 3)
    than = await bang(client, h, sid)
    assert (than["member_count"], than["input_outdated"]) == (0, True)  # tiền đề
    assert than["notice"] == "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm."


async def test_chua_kiem_lan_nao_thi_moi_em_chua_kiem(client, admin_token_headers, nen):
    h, hs = admin_token_headers, nen["hs"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [hs["x"]], 1)
    than = await bang(client, h, sid)
    assert (than["run"], than["notice"], than["passed_total"], than["items"][0]["result"]) == (None, None, None, "not_checked")


async def test_lan_xet_da_huy_thi_giu_ly_do_nhung_khong_chi_viec(client, admin_token_headers, da_kiem):
    """Codex lần 3 V5: huỷ rồi thì không bước nào của bảng tra (bỏ em, nhập điểm sàn, kiểm lại…) còn làm được ở lần xét này."""
    h, sid = admin_token_headers, da_kiem["sid"]
    truoc = (await bang(client, h, sid))["items"]
    assert len({m["next_step"] for x in truoc for m in x["issues"]}) > 3  # tiền đề: trước khi huỷ, mỗi mục một việc
    await _huy(client, h, sid, 3)
    than = await bang(client, h, sid)
    muc = [m for x in than["items"] for m in x["issues"] + x["warnings"]]
    assert {m["next_step"] for m in muc} == {"Lần xét đã huỷ, không còn việc phải làm ở đây."}
    assert [ma_muc(x) for x in than["items"]] == [ma_muc(x) for x in truoc] and than["notice"] is None
    mid = than["items"][-1]["member_id"]
    assert (await client.get(f"{P}/{sid}/members/{mid}", headers=h)).json()["item"] == than["items"][-1]


async def test_chi_tiet_mot_em_khop_bang_va_dong_may_xet(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    muc = (await theo_ho_so(client, h, sid))[hs["thieu"]]
    r = await client.get(f"{P}/{sid}/members/{muc['member_id']}", headers=h)
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-store", r.text
    than = r.json()
    assert than["item"] == muc and than["run"]["id"] == da_kiem["rid"] and than["input_outdated"] is False
    assert than["row"] == (await dong_luot(client, h, sid, da_kiem["rid"]))[hs["thieu"]]
    assert khong_du_lieu_ca_nhan(than)


async def test_chi_tiet_em_da_bo_404(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    mid = (await theo_ho_so(client, h, sid))[hs["x"]]["member_id"]
    await bo_ok(client, h, sid, hs["x"], 3)
    loi(await client.get(f"{P}/{sid}/members/{mid}", headers=h), 404, "RESOURCE_NOT_FOUND", "review_member_not_found")


async def _tai(client, h, sid, **loc):
    r = await client.get(f"{P}/{sid}/members/export", headers=h, params=loc)
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).active
    return r, [list(d) for d in ws.iter_rows(values_only=True)], ws


async def test_tep_khop_tung_o_voi_bang_kiem(client, admin_token_headers, da_kiem):
    """Mục 12: đọc lại tệp bằng thư viện rồi so TỪNG Ô với M1. Họ tên mở đầu bằng ``=`` còn nguyên là chữ."""
    h, sid = admin_token_headers, da_kiem["sid"]
    r, dong, ws = await _tai(client, h, sid)
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert r.headers.get("cache-control") == "no-store"
    ky_vong = []
    for stt, x in enumerate((await bang(client, h, sid))["items"], 1):
        dau = [stt, x["profile_code"], x["full_name"], x["result_label"]]
        muc = [("Còn thiếu", i) for i in x["issues"]] + [("Cảnh báo", i) for i in x["warnings"]]
        if not muc:
            ky_vong.append(dau + [None] * 5)
        ky_vong += [dau + [loai, i["text"], i["detail"], i["owner_group_label"], i["next_step"]] for loai, i in muc]
    assert [d[:9] for d in dong[7:]] == ky_vong
    o = next(c for hang in ws.iter_rows(min_row=8) for c in hang if c.value == "=Trò Giả Giang")
    assert o.data_type == "s"


async def test_tep_theo_nhom_chi_co_muc_cua_nhom_ay(client, admin_token_headers, da_kiem):
    h, sid = admin_token_headers, da_kiem["sid"]
    _, dong, _ = await _tai(client, h, sid, owner_group="accountant")
    than = await bang(client, h, sid, owner_group="accountant")
    ky_vong = [i["text"] for x in than["items"] for i in x["issues"] + x["warnings"] if i["owner_group"] == "accountant"]
    assert ky_vong and [d[5] for d in dong[7:]] == ky_vong


async def test_em_hoc_phi_khac_nganh_la_viec_cua_can_bo_ho_so_khong_phai_cua_ke_toan(client, admin_token_headers, da_kiem):
    """Đo ở ô lọc "Ai xử lý" và ở tệp Excel: hai nơi cán bộ mở ra để lấy việc của mình."""
    h, sid, ma = admin_token_headers, da_kiem["sid"], "HS-2026-%05d" % da_kiem["hs"]["lech"]
    for nhom, co in (("profile_officer", True), ("accountant", False)):
        o_loc = {x["profile_code"] for x in (await bang(client, h, sid, owner_group=nhom))["items"]}
        trong_tep = {d[1] for d in (await _tai(client, h, sid, owner_group=nhom))[1][7:]}
        assert (ma in o_loc, ma in trong_tep) == (co, co), nhom


async def test_tai_tep_ghi_vet_bo_loc_va_so_dong(client, admin_token_headers, admin_user_in_db, da_kiem):
    h, sid = admin_token_headers, da_kiem["sid"]
    _, dong, _ = await _tai(client, h, sid, result="passed")
    (v,) = await vet(sid, "members_exported")
    assert v["actor_user_id"] == admin_user_in_db["id"]
    assert v["new_value"] == {
        "run_id": da_kiem["rid"], "filters": {"result": "passed", "owner_group": None},
        "member_count": 2, "row_count": len(dong) - 7,
    }


async def test_chu_tim_gui_kem_route_tai_khong_vao_tep_khong_vao_vet(client, admin_token_headers, da_kiem):
    """Codex S7: số CCCD dán nhầm ở ô tìm. Kể cả khi có ai tự thêm ``?q=`` vào đường tải, số ấy không nằm ở ô nào và không vào vết."""
    h, sid, so = admin_token_headers, da_kiem["sid"], ma_gia(41_999)
    _, dong, _ = await _tai(client, h, sid, q=so)
    assert len({d[1] for d in dong[7:]}) == 5  # tiền đề: tệp vẫn đủ năm em
    assert so not in "\n".join(str(o) for d in dong for o in d)
    assert so not in json.dumps(await vet(sid, "members_exported"), ensure_ascii=False, default=str)


async def test_ket_qua_cu_thi_khong_tai_duoc_cung_cau_voi_bang(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    await bo_ok(client, h, sid, hs["x"], 3)
    r = await client.get(f"{P}/{sid}/members/export", headers=h)
    than = loi(r, 409, "REVIEW_EXPORT_NOT_READY", "review_export_not_ready")
    assert than["detail"] == (await bang(client, h, sid))["export_blocked_text"]
    assert await vet(sid, "members_exported") == []


# ═══════════════════════════════════════════ M7 — Quyết định cũ ═══════════════════════════════════════════
def _qd(so, ngay, cu_so=None, cu_ngay=None) -> dict:
    return {"number": so, "signed_on": ngay, "expected_number": cu_so, "expected_signed_on": cu_ngay}


async def test_sua_quyet_dinh_cu_khong_tang_version_khong_lam_cu_luot(client, admin_token_headers, da_kiem):
    """Mục 13 (vế lựa chọn: ``test_s1_lua_chon_api.py``)."""
    h, sid = admin_token_headers, da_kiem["sid"]
    r = await client.put(f"{P}/{sid}/old-decision", headers=h, json=_qd("16/QĐ-GIA", "2026-09-02", "15/QĐ-GIA", "2026-09-01"))
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["old_decision"]) == (3, {"number": "16/QĐ-GIA", "signed_on": "2026-09-02"})
    assert await _co(client, h, sid) == (False, False, False)
    (v,) = await vet(sid, "old_decision_changed")
    assert (v["old_value"], v["new_value"]) == (
        {"old_decision": {"number": "15/QĐ-GIA", "signed_on": "2026-09-01"}},
        {"old_decision": {"number": "16/QĐ-GIA", "signed_on": "2026-09-02"}},
    )


async def test_go_quyet_dinh_cu(client, admin_token_headers, da_kiem):
    h, sid = admin_token_headers, da_kiem["sid"]
    r = await client.put(f"{P}/{sid}/old-decision", headers=h, json=_qd(None, None, "15/QĐ-GIA", "2026-09-01"))
    assert r.status_code == 200 and r.json()["old_decision"] is None, r.text


async def test_sua_quyet_dinh_cu_khi_nguoi_khac_vua_sua_409(client, admin_token_headers, da_kiem):
    h, sid = admin_token_headers, da_kiem["sid"]
    r = await client.put(f"{P}/{sid}/old-decision", headers=h, json=_qd("17/QĐ-GIA", "2026-09-03", "14/QĐ-GIA", "2026-09-01"))
    loi(r, 409, "REVIEW_OLD_DECISION_CHANGED", "review_old_decision_changed")
    assert (await chi_tiet(client, h, sid))["old_decision"]["number"] == "15/QĐ-GIA"


async def test_sua_quyet_dinh_cu_thieu_mot_nua_400(client, admin_token_headers, da_kiem):
    h, sid = admin_token_headers, da_kiem["sid"]
    r = await client.put(f"{P}/{sid}/old-decision", headers=h, json=_qd("17/QĐ-GIA", None, "15/QĐ-GIA", "2026-09-01"))
    loi(r, 400, "VALIDATION_ERROR", "old_decision_incomplete")


async def test_bo_em_sai_version_409(client, admin_token_headers, da_kiem):
    h, sid, hs = admin_token_headers, da_kiem["sid"], da_kiem["hs"]
    loi(await bo(client, h, sid, hs["x"], 1), 409, "REVIEW_SESSION_STALE", "review_session_stale")
    assert len(await theo_ho_so(client, h, sid)) == 5


# ═══════════════════════════════════════════ hồ sơ có tên trong danh sách ═══════════════════════════════════════════
async def test_khong_xoa_duoc_ho_so_dang_co_ten_trong_danh_sach(client, admin_token_headers, nen):
    """Khoá ngoại RESTRICT giữ vết danh sách ⇒ đường xoá hồ sơ phải trả 409 đúng câu, không phải 500. Dùng bản nháp trống: không có giấy
    đã duyệt nên không vấp cổng 409 khác đứng trước."""
    from app.services.admission_service import MESSAGE_PROFILE_IN_REVIEW_LIST

    h, nhap = admin_token_headers, nen["hs"]["nhap"]
    sid = (await tao(client, h, nen))["id"]
    await them_ok(client, h, sid, [nhap], 1)
    r = await client.delete(f"/api/admissions/{nhap}", headers=h)
    assert r.status_code == 409 and MESSAGE_PROFILE_IN_REVIEW_LIST in json.dumps(r.json(), ensure_ascii=False), r.text
    assert (await sql("SELECT count(*) FROM admission_profile WHERE id = :p", p=nhap)).scalar_one() == 1
