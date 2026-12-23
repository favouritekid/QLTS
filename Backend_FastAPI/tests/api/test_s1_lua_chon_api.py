# tests/api/test_s1_lua_chon_api.py
"""S1 — lựa chọn của Ban thư ký ở lần xét THEO DANH SÁCH, qua REQUEST THẬT (thiết kế bản 4 §5.9 mục 6, mục 13; mục 1 phần lựa chọn của
lần xét toàn năm).

Tình huống của mục 6: danh sách {A, X}, đã kiểm; bỏ A, thêm B ⇒ SỐ EM giữ nguyên và dòng của X giữ nguyên mã băm (thứ hạng, số chỗ không
nằm trong mã băm). Chỉ so số lượng, hoặc chỉ so mã băm, thì không thấy gì đổi — mọi ca dưới đây phải thấy.

Admin luôn là Ban thư ký ⇒ mọi ca dùng một danh tính (quyền theo vai: ``test_s1_quyen_api.py``). Dữ liệu GIẢ.
"""
from __future__ import annotations

import pytest
import pytest_asyncio

import app.database as csdl
from app.database import AsyncSessionLocal
from tests.api.gd2b_lan_xet_tro_giup import P, ho_so_xet, nen_lan_xet, sql
from tests.api.s1_tro_giup import bo_ok, chay_ok, chi_tiet, dong_luot, lan_xet_san, loi, luu_san, them_ok

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def nen(setup_test_database):
    """Ba em A, X, B cùng đạt ngành ô tô; loại hình của ngành ấy đang ngừng ⇒ dòng mang cờ "đang ngừng" (để đo phép kiểm cờ)."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["hs"] = {k: await ho_so_xet(conn, d, 42_001 + i) for i, k in enumerate("AXB")}
    await sql(
        "UPDATE program_offering SET is_active = false WHERE id = "
        "(SELECT offering_id FROM offering_academic_info WHERE id = :i)",
        i=d["ai"]["oto_cd"],
    )
    return d


async def _ghi(client, h, sid, pid, *, bam, luot=None, thay=None):
    than = {"kind": "keep_despite_inactive", "based_on_row_hash": bam, "supersedes_id": thay, "note": None}
    if luot is not None:
        than["based_on_run_id"] = luot
    return await client.put(f"{P}/{sid}/selections/{pid}", headers=h, json=than)


async def _so_lua_chon(sid: int) -> int:
    return (await sql("SELECT count(*) FROM admission_review_selection WHERE session_id = :s", s=sid)).scalar_one()


async def _ly_do_cu(client, h, sid, pid) -> tuple:
    """``stale_reasons`` của lựa chọn hiệu lực ở (danh sách, lịch sử) và mã vấn đề ở phép kiểm cờ — ba đường đọc."""
    from app.services.admission_review_selection_service import inactive_flag_blockers

    ds = (await client.get(f"{P}/{sid}/selections", headers=h)).json()["items"]
    ls = (await client.get(f"{P}/{sid}/selections/{pid}", headers=h)).json()
    hieu_luc = next(x for x in ls["items"] if x["id"] == ls["effective_selection_id"])
    async with AsyncSessionLocal() as s:
        chan = {b.profile_id: b.problem for b in await inactive_flag_blockers(s, sid)}
    return next(x for x in ds if x["profile_id"] == pid)["stale_reasons"], hieu_luc["stale_reasons"], chan.get(pid)


@pytest_asyncio.fixture
async def da_kiem(client, admin_token_headers, nen):
    """Danh sách {A, X} ``version`` 3, một lượt xong."""
    h, hs = admin_token_headers, nen["hs"]
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [hs["A"], hs["X"]], 2)
    rid = (await chay_ok(client, h, sid, 3))["id"]
    return {"sid": sid, "rid": rid, "bam": (await dong_luot(client, h, sid, rid))[hs["X"]]["row_hash"], "hs": hs, "d": nen}


async def _doi_a_lay_b(client, h, k) -> None:
    await bo_ok(client, h, k["sid"], k["hs"]["A"], 3)
    out = await them_ok(client, h, k["sid"], [k["hs"]["B"]], 4)
    assert (out["version"], out["member_count"]) == (5, 2)  # tiền đề: số em y như lúc kiểm


# ═══════════════════════════════════════════ ghi ═══════════════════════════════════════════
async def test_ghi_tren_luot_moi_nhat_thi_duoc_va_khong_cu(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    r = await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])
    assert r.status_code == 200, r.text
    assert (r.json()["based_on_run_id"], r.json()["stale_reasons"]) == (k["rid"], [])


async def test_theo_danh_sach_khong_gui_ma_luot_400(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    r = await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"])
    loi(r, 400, "VALIDATION_ERROR", "based_on_run_id_required")
    assert await _so_lua_chon(k["sid"]) == 0


# ═══════════════════════════════════════════ mục 6 — bỏ A, thêm B ═══════════════════════════════════════════
async def test_6a_doi_a_lay_b_chua_kiem_lai_thi_khong_ghi_duoc(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    await _doi_a_lay_b(client, h, k)
    r = await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])
    loi(r, 409, "RUN_INPUT_OUTDATED", "run_input_outdated")
    assert await _so_lua_chon(k["sid"]) == 0


async def test_6b_kiem_lai_roi_ma_gui_luot_cu_thi_409_du_ma_bam_trung(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    await _doi_a_lay_b(client, h, k)
    moi = (await chay_ok(client, h, k["sid"], 5))["id"]
    assert (await dong_luot(client, h, k["sid"], moi))[k["hs"]["X"]]["row_hash"] == k["bam"]  # tiền đề: mã băm KHÔNG đổi
    than = loi(
        await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"]), 409, "SELECTION_STALE", "selection_stale"
    )
    assert than["latest_run_id"] == moi and await _so_lua_chon(k["sid"]) == 0


@pytest.mark.parametrize("kiem_lai", [False, True], ids=["chua_kiem_lai", "da_kiem_lai"])
async def test_6c_lua_chon_cu_hien_cu_o_ca_ba_duong_doc(client, admin_token_headers, da_kiem, kiem_lai):
    h, k = admin_token_headers, da_kiem
    assert (await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])).status_code == 200
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == ([], [], None)  # tiền đề: trước khi đổi thì còn hiệu lực
    await _doi_a_lay_b(client, h, k)
    if kiem_lai:
        await chay_ok(client, h, k["sid"], 5)
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == (["input_outdated"], ["input_outdated"], "stale")


async def test_6d_ghi_lai_tren_luot_moi_thi_het_cu(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    cu = (await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])).json()["id"]
    await _doi_a_lay_b(client, h, k)
    moi = (await chay_ok(client, h, k["sid"], 5))["id"]
    r = await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=moi, thay=cu)
    assert r.status_code == 200, r.text
    assert (r.json()["based_on_run_id"], r.json()["is_stale"], r.json()["stale_reasons"]) == (moi, False, [])
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == ([], [], None)


async def test_doi_diem_san_thi_lua_chon_cung_cu(client, admin_token_headers, da_kiem):
    """Điểm sàn cũng là đầu vào của lượt. Sàn đổi mà chưa kiểm lại ⇒ mã băm dòng chưa đổi, chỉ lý do đầu vào bật."""
    h, k = admin_token_headers, da_kiem
    assert (await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])).status_code == 200
    await luu_san(client, h, k["d"], k["sid"], 3, oto="13.00")
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == (["input_outdated"], ["input_outdated"], "stale")


async def _giam_chi_tieu(k) -> None:
    kq = await sql("UPDATE offering_academic_info SET annual_admission_quota = 499 WHERE id = :i", i=k["d"]["ai"]["oto_cd"])
    assert kq.rowcount == 1


async def test_giam_chi_tieu_chua_kiem_lai_thi_khong_ghi_duoc(client, admin_token_headers, da_kiem):
    """Codex S4: danh sách, điểm sàn, nhãn luật và mã băm dòng đều khớp, chỉ chỉ tiêu của ngành đã giảm."""
    h, k = admin_token_headers, da_kiem
    await _giam_chi_tieu(k)
    r = await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])
    loi(r, 409, "RUN_INPUT_OUTDATED", "run_input_outdated")
    assert await _so_lua_chon(k["sid"]) == 0


async def test_giam_chi_tieu_thi_lua_chon_da_ghi_cung_cu_o_ca_ba_duong_doc(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    assert (await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])).status_code == 200
    await _giam_chi_tieu(k)
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == (["input_outdated"], ["input_outdated"], "stale")


async def test_giam_chi_tieu_thi_phep_kiem_co_doi_kiem_lai(client, admin_token_headers, da_kiem):
    from app.services.admission_review_errors import ReviewConflict
    from app.services.admission_review_selection_service import assert_inactive_flags_resolved

    h, k = admin_token_headers, da_kiem
    dong = await dong_luot(client, h, k["sid"], k["rid"])
    for ten in "AX":
        pid = k["hs"][ten]
        assert (await _ghi(client, h, k["sid"], pid, bam=dong[pid]["row_hash"], luot=k["rid"])).status_code == 200
    await _giam_chi_tieu(k)
    async with AsyncSessionLocal() as s:
        with pytest.raises(ReviewConflict) as e:
            await assert_inactive_flags_resolved(s, k["sid"])
    assert e.value.reason_code == "run_input_outdated"


async def test_them_em_chua_kiem_lai_thi_khong_coi_la_da_xu_ly_het_co(client, admin_token_headers, da_kiem):
    """Em mới vào danh sách chưa có dòng kết quả nào để mang cờ ⇒ phép kiểm cờ phải đòi kiểm lại, không trả lời thay em ấy."""
    from app.services.admission_review_errors import ReviewConflict
    from app.services.admission_review_selection_service import assert_inactive_flags_resolved

    h, k = admin_token_headers, da_kiem
    dong = await dong_luot(client, h, k["sid"], k["rid"])
    for ten in "AX":
        pid = k["hs"][ten]
        assert (await _ghi(client, h, k["sid"], pid, bam=dong[pid]["row_hash"], luot=k["rid"])).status_code == 200
    async with AsyncSessionLocal() as s:
        await assert_inactive_flags_resolved(s, k["sid"])  # tiền đề: hai em đang có đều đã xử lý cờ
    await them_ok(client, h, k["sid"], [k["hs"]["B"]], 3)
    async with AsyncSessionLocal() as s:
        with pytest.raises(ReviewConflict) as e:
            await assert_inactive_flags_resolved(s, k["sid"])
    assert e.value.reason_code == "run_input_outdated"


# ═══════════════════════════════════════════ mục 13 ═══════════════════════════════════════════
async def test_sua_quyet_dinh_cu_thi_lua_chon_van_con_hieu_luc(client, admin_token_headers, da_kiem):
    h, k = admin_token_headers, da_kiem
    assert (await _ghi(client, h, k["sid"], k["hs"]["X"], bam=k["bam"], luot=k["rid"])).status_code == 200
    r = await client.put(f"{P}/{k['sid']}/old-decision", headers=h, json={
        "number": "20/QĐ-GIA", "signed_on": "2026-09-05", "expected_number": None, "expected_signed_on": None})
    assert r.status_code == 200, r.text
    assert (await chi_tiet(client, h, k["sid"]))["version"] == 3
    assert await _ly_do_cu(client, h, k["sid"], k["hs"]["X"]) == ([], [], None)


# ═══════════════════════════════════════════ lần xét toàn năm ═══════════════════════════════════════════
@pytest_asyncio.fixture
async def toan_nam(client, admin_token_headers, nen):
    h, x = admin_token_headers, nen["hs"]["X"]
    sid = await lan_xet_san(client, h, nen, scope_kind="year")
    rid = (await chay_ok(client, h, sid, 2))["id"]
    return {"sid": sid, "rid": rid, "x": x, "bam": (await dong_luot(client, h, sid, rid))[x]["row_hash"], "d": nen}


async def test_toan_nam_khong_gui_ma_luot_van_ghi_duoc(client, admin_token_headers, toan_nam):
    """Mục 1: yêu cầu của giao diện cũ (không có ``based_on_run_id``). Lượt dựng tay không có khoá S1 nào trong ``inputs`` thì
    ``test_gd2c_c2_lua_chon_api.py`` đã phủ."""
    h, k = admin_token_headers, toan_nam
    r = await _ghi(client, h, k["sid"], k["x"], bam=k["bam"])
    assert r.status_code == 200 and r.json()["stale_reasons"] == [], r.text


async def test_toan_nam_doi_diem_san_khong_them_ly_do_moi(client, admin_token_headers, toan_nam):
    """Lần xét toàn năm giữ hành vi cũ: đổi sàn mà chưa kiểm lại thì lựa chọn chưa bị báo cũ."""
    h, k = admin_token_headers, toan_nam
    assert (await _ghi(client, h, k["sid"], k["x"], bam=k["bam"])).status_code == 200
    await luu_san(client, h, k["d"], k["sid"], 2, oto="13.00")
    assert await _ly_do_cu(client, h, k["sid"], k["x"]) == ([], [], None)


async def test_toan_nam_gui_ma_luot_cu_thi_409(client, admin_token_headers, toan_nam):
    h, k = admin_token_headers, toan_nam
    moi = (await chay_ok(client, h, k["sid"], 2))["id"]
    than = loi(await _ghi(client, h, k["sid"], k["x"], bam=k["bam"], luot=k["rid"]), 409, "SELECTION_STALE", "selection_stale")
    assert than["latest_run_id"] == moi
