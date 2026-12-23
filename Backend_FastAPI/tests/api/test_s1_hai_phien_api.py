# tests/api/test_s1_hai_phien_api.py
"""S1 — HAI PHIÊN CSDL THẬT cho lần xét theo danh sách (thiết kế bản 4 §5.9 mục 5; thứ tự khoá: năm → dòng lần xét → hồ sơ).

Ba cách đo:

* **Chen giữa**: ngay khi lượt chạy đang đọc ảnh chụp (trước câu đọc học vụ), một phiên khác COMMIT thay đổi danh sách / điểm sàn. Ảnh chụp
  không thấy thay đổi ấy ⇒ chỉ phép so lại ``version`` dưới khoá mới bắt được.
* **Chen giữa lúc xem**: như trên cho các đường ĐỌC — mỗi phản hồi ghép từ nhiều câu nên phải lấy từ một ảnh chụp.
* **Chờ khoá**: phiên giữ gọi ĐÚNG hàm dịch vụ của route rồi CHƯA commit; phía chờ là REQUEST THẬT. "Chờ" hỏi CSDL từ phiên thứ ba
  (``pg_blocking_pids``), không hỏi spy.

Dữ liệu GIẢ. Mỗi ca một bất biến.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text

import app.database as csdl
from app.database import AsyncSessionLocal
from app.repositories import admission_review_load_repository as load_repo
from app.repositories import admission_review_repository as review_repo
from app.services import admission_review_member_service as member_service
from app.services import admission_review_service as review_service
from tests.api.gd2b_lan_xet_tro_giup import (
    NAM,
    NAM_KHAC,
    P,
    bi_chan_boi,
    dong,
    ho_so_xet,
    lan_xet,
    mo_ta,
    nen_lan_xet,
    pid_cua,
    so_run,
)
from tests.api.s1_tro_giup import chay, chay_ok, dong_luot, lan_xet_san, loi, luu_san, tao, them_ok, theo_ho_so

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def nen(client, admin_token_headers, admin_user_in_db, setup_test_database):
    """Lần xét theo danh sách ``version`` 3 có một em (a); hai em b, c ở ngoài; chưa chạy lần nào."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["hs"] = {k: await ho_so_xet(conn, d, 45_001 + i) for i, k in enumerate("abc")}
    d["sid"] = await lan_xet_san(client, admin_token_headers, d)
    await them_ok(client, admin_token_headers, d["sid"], [d["hs"]["a"]], 2)
    d["admin"] = admin_user_in_db["id"]
    return d


async def _them_em(s, d, ten: str = "b", phien_ban: int = 3) -> None:
    await member_service.add_members(
        s, d["sid"], profile_ids=[d["hs"][ten]], version=phien_ban, actor_user_id=d["admin"]
    )


async def _bo_em(s, d) -> None:
    mid = (
        await s.execute(
            text("SELECT id FROM admission_review_session_member WHERE session_id = :s AND profile_id = :p"),
            {"s": d["sid"], "p": d["hs"]["a"]},
        )
    ).scalar_one()
    await member_service.remove_member(s, d["sid"], mid, reason="Lý do giả", version=3, actor_user_id=d["admin"])


async def _doi_san(s, d) -> None:
    await review_service.replace_floors(
        s, d["sid"], version=3, floors=[(d["ai"]["oto_cd"], Decimal("13.00"))], actor_user_id=d["admin"]
    )


@pytest.mark.parametrize("doi", [_them_em, _bo_em, _doi_san], ids=["them_em", "bo_em", "doi_diem_san"])
async def test_dau_vao_doi_trong_luc_dang_tinh_thi_409_khong_co_luot(client, admin_token_headers, nen, monkeypatch, doi):
    """Mục 5, cách chen giữa."""
    goc, lan = load_repo.read_academic_infos, []

    async def _chen_giua(conn, academic_year, extra_ids):
        lan.append(1)
        async with AsyncSessionLocal() as s:
            await doi(s, nen)
            await s.commit()
        return await goc(conn, academic_year, extra_ids)

    monkeypatch.setattr(load_repo, "read_academic_infos", _chen_giua)
    r = await chay(client, admin_token_headers, nen["sid"], 3)
    assert lan == [1] and (await lan_xet(nen["sid"]))[1] == 4  # tiền đề: thay đổi ĐÃ commit trong lúc lượt đang đọc
    assert loi(r, 409, "REVIEW_SESSION_STALE", "review_session_stale")["current_version"] == 4
    assert await so_run(nen["sid"]) == 0


async def _chay_khi_phien_khac_dang_them(client, h, d, ket: str):
    """Phiên 1 thêm em (chưa commit) → E6 phải CHỜ đúng phiên ấy ở khoá dòng lần xét → phiên 1 ``commit`` / ``rollback`` → phản hồi E6."""
    s1 = AsyncSessionLocal()
    viec = None
    try:
        pid1 = await pid_cua(s1)
        await _them_em(s1, d)
        viec = asyncio.ensure_future(chay(client, h, d["sid"], 3))
        loai = await bi_chan_boi(pid1, viec)
        assert loai in ("transactionid", "tuple"), "Lượt chạy KHÔNG chờ khoá dòng lần xét (%s) — %s" % (loai, mo_ta(viec))
        await getattr(s1, ket)()
        return await asyncio.wait_for(viec, 20)
    finally:
        await dong(s1, viec)


async def test_luot_chay_cho_lenh_them_dang_do_roi_409(client, admin_token_headers, nen):
    """Mục 5, cách chờ khoá."""
    r = await _chay_khi_phien_khac_dang_them(client, admin_token_headers, nen, "commit")
    loi(r, 409, "REVIEW_SESSION_STALE", "review_session_stale")
    assert await so_run(nen["sid"]) == 0


async def test_lenh_them_bi_huy_thi_luot_chay_thanh_cong(client, admin_token_headers, nen):
    """Đối chứng: phiên kia lùi lại ⇒ đầu vào không đổi ⇒ lượt chạy xong."""
    r = await _chay_khi_phien_khac_dang_them(client, admin_token_headers, nen, "rollback")
    assert r.status_code == 202, r.text
    assert await so_run(nen["sid"]) == 1


async def _ghi_lua_chon_khi_phien_khac_dang_them(client, h, d, ket: str):
    """Đã có một lượt xong. Phiên 1 thêm em b (chưa commit) → ghi lựa chọn cho em a phải CHỜ khoá dòng lần xét → phiên 1 kết thúc."""
    rid = (await chay_ok(client, h, d["sid"], 3))["id"]
    bam = (await dong_luot(client, h, d["sid"], rid))[d["hs"]["a"]]["row_hash"]
    than = {"kind": "exclude_this_session", "based_on_row_hash": bam, "supersedes_id": None, "note": "Lý do giả", "based_on_run_id": rid}
    s1 = AsyncSessionLocal()
    viec = None
    try:
        pid1 = await pid_cua(s1)
        await _them_em(s1, d)
        viec = asyncio.ensure_future(client.put(f"{P}/{d['sid']}/selections/{d['hs']['a']}", headers=h, json=than))
        loai = await bi_chan_boi(pid1, viec)
        assert loai in ("transactionid", "tuple"), "Ghi lựa chọn KHÔNG chờ khoá dòng lần xét (%s) — %s" % (loai, mo_ta(viec))
        await getattr(s1, ket)()
        return await asyncio.wait_for(viec, 20)
    finally:
        await dong(s1, viec)


async def _so_lua_chon(sid: int) -> int:
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(text("SELECT count(*) FROM admission_review_selection WHERE session_id = :s"), {"s": sid})
        ).scalar_one()


async def test_ghi_lua_chon_cho_lenh_them_dang_do_roi_409(client, admin_token_headers, nen):
    """Danh sách phải được đọc SAU khi có khoá: đọc trước thì thấy danh sách cũ, ghi lựa chọn lên một lượt đã cũ."""
    r = await _ghi_lua_chon_khi_phien_khac_dang_them(client, admin_token_headers, nen, "commit")
    loi(r, 409, "RUN_INPUT_OUTDATED", "run_input_outdated")
    assert await _so_lua_chon(nen["sid"]) == 0


async def test_lenh_them_bi_huy_thi_ghi_lua_chon_thanh_cong(client, admin_token_headers, nen):
    """Đối chứng: phiên kia lùi lại ⇒ lượt còn đúng ⇒ ghi được."""
    r = await _ghi_lua_chon_khi_phien_khac_dang_them(client, admin_token_headers, nen, "rollback")
    assert r.status_code == 200, r.text
    assert await _so_lua_chon(nen["sid"]) == 1


async def test_hai_nguoi_cung_them_nguoi_sau_409(client, admin_token_headers, nen):
    """Hai lệnh thêm cùng ``version``: người sau chờ khoá dòng lần xét rồi 409; danh sách chỉ có em của người trước."""
    h, d = admin_token_headers, nen
    s1 = AsyncSessionLocal()
    viec = None
    try:
        pid1 = await pid_cua(s1)
        await _them_em(s1, d, "b")
        viec = asyncio.ensure_future(
            client.post(f"{P}/{d['sid']}/members", headers=h, json={"profile_ids": [d["hs"]["c"]], "version": 3})
        )
        loai = await bi_chan_boi(pid1, viec)
        assert loai in ("transactionid", "tuple"), "Lệnh thêm thứ hai KHÔNG chờ khoá dòng (%s) — %s" % (loai, mo_ta(viec))
        await s1.commit()
        loi(await asyncio.wait_for(viec, 20), 409, "REVIEW_SESSION_STALE", "review_session_stale")
    finally:
        await dong(s1, viec)
    assert set(await theo_ho_so(client, h, d["sid"])) == {d["hs"]["a"], d["hs"]["b"]}


async def test_ho_so_dang_doi_nam_thi_lenh_them_cho_roi_tu_choi(client, admin_token_headers, nen):
    """Mục 4 dưới tranh chấp: phiên 1 đổi năm của em b, chưa commit. Lệnh thêm em b phải CHỜ (``FOR SHARE`` trên hồ sơ) rồi thấy năm mới —
    không chờ thì em khác năm lọt vào danh sách."""
    h, d = admin_token_headers, nen
    s1 = AsyncSessionLocal()
    viec = None
    try:
        pid1 = await pid_cua(s1)
        await s1.execute(
            text("UPDATE admission_profile SET academic_year = :n WHERE id = :p"), {"n": NAM_KHAC, "p": d["hs"]["b"]}
        )
        viec = asyncio.ensure_future(
            client.post(f"{P}/{d['sid']}/members", headers=h, json={"profile_ids": [d["hs"]["b"]], "version": 3})
        )
        loai = await bi_chan_boi(pid1, viec)
        assert loai in ("transactionid", "tuple"), "Lệnh thêm KHÔNG chờ khoá hồ sơ (%s) — %s" % (loai, mo_ta(viec))
        await s1.commit()
        than = loi(await asyncio.wait_for(viec, 20), 400, "VALIDATION_ERROR", "review_members_invalid")
        assert [(x["line_no"], x["error_code"]) for x in than["rows"]] == [(1, "wrong_year")]
    finally:
        await dong(s1, viec)
    assert (await lan_xet(d["sid"]))[1] == 3


# ── chen giữa lúc XEM ─────────────────────────────────────────────────────────────────────────────────────────────────
@pytest_asyncio.fixture
async def luot_cu(client, admin_token_headers, nen):
    """Lần xét khác, một em (b): kiểm khi CHƯA có điểm sàn, ghi lựa chọn, rồi mới đặt sàn ⇒ lượt và lựa chọn đã cũ, ``version`` 3. Lượt cũ
    có bảng sàn RỖNG — đúng hình dạng bảng sàn sau khi huỷ lần xét."""
    h, d = admin_token_headers, dict(nen)
    sid, pid = (await tao(client, h, d))["id"], d["hs"]["b"]
    await them_ok(client, h, sid, [pid], 1)
    rid = (await chay_ok(client, h, sid, 2))["id"]
    bam = (await dong_luot(client, h, sid, rid))[pid]["row_hash"]
    r = await client.put(
        f"{P}/{sid}/selections/{pid}", headers=h,
        json={"kind": "exclude_this_session", "based_on_row_hash": bam, "supersedes_id": None, "note": "Lý do giả", "based_on_run_id": rid},
    )
    assert r.status_code == 200 and r.json()["stale_reasons"] == [], r.text
    await luu_san(client, h, d, sid, 2)
    muc = (await theo_ho_so(client, h, sid))[pid]
    return {**d, "sid": sid, "pid": pid, "rid": rid, "mid": muc["member_id"]}


def _lan_xet_trong_trang(than, d):
    return next(x for x in than["items"] if x["id"] == d["sid"])["latest_run"]["input_outdated"]


def _lua_chon_cu(than, d):
    return than["items"][0]["stale_reasons"] == ["input_outdated"]


#: Mọi đường đọc nói lượt / lựa chọn còn đúng hay đã cũ ⇒ ``(phương thức, đuôi đường dẫn, tham số, cách đọc cờ)``.
DUONG_XEM = {
    "E2": ("GET", "", {"academic_year": NAM}, _lan_xet_trong_trang),
    "E3": ("GET", "/{sid}", None, lambda t, d: t["latest_run"]["input_outdated"]),
    "E7": ("GET", "/{sid}/runs", None, lambda t, d: t["items"][0]["input_outdated"]),
    "E8": ("GET", "/{sid}/runs/{rid}", None, lambda t, d: t["input_outdated"]),
    "M1": ("GET", "/{sid}/members", None, lambda t, d: t["input_outdated"]),
    "tim": ("POST", "/{sid}/members/search", {"q": "HS"}, lambda t, d: t["input_outdated"]),
    "M2": ("GET", "/{sid}/members/{mid}", None, lambda t, d: t["input_outdated"]),
    "lua_chon": ("GET", "/{sid}/selections", None, _lua_chon_cu),
    "lich_su_lua_chon": ("GET", "/{sid}/selections/{pid}", None, _lua_chon_cu),
}


async def _xem(client, h, d, duong: str) -> bool:
    pt, duoi, ts, doc = DUONG_XEM[duong]
    r = await client.request(pt, P + duoi.format(**d), headers=h, **({"json": ts} if pt == "POST" else {"params": ts}))
    assert r.status_code == 200, r.text
    return doc(r.json(), d)


def _huy_ngay_truoc_cau_doc_diem_san(monkeypatch, d) -> list:
    """Phiên khác huỷ lần xét và COMMIT sau khi đường đọc đã đọc dòng lần xét, ngay trước câu đọc điểm sàn (câu ấy sẽ thấy bảng sàn rỗng)."""
    goc, lan = review_repo.floors_by_session, []

    async def _chen_giua(db, session_ids):
        if not lan:  # ``cancel_session`` cũng dựng phản hồi qua chính hàm này
            lan.append(1)
            async with AsyncSessionLocal() as s:
                await review_service.cancel_session(s, d["sid"], version=3, reason="Lý do giả huỷ", actor_user_id=d["admin"])
                await s.commit()
        return await goc(db, session_ids)

    monkeypatch.setattr(review_repo, "floors_by_session", _chen_giua)
    return lan


@pytest.mark.parametrize("duong", list(DUONG_XEM))
async def test_huy_chen_giua_luc_xem_khong_lam_luot_cu_thanh_moi(client, admin_token_headers, luot_cu, monkeypatch, duong):
    """Codex lần 4 W1. Trước khi huỷ lượt đã cũ, sau khi huỷ cũng cũ ⇒ không ảnh chụp nào của CSDL cho phép trả "còn đúng"."""
    lan = _huy_ngay_truoc_cau_doc_diem_san(monkeypatch, luot_cu)
    cu = await _xem(client, admin_token_headers, luot_cu, duong)
    assert lan == [1] and (await lan_xet(luot_cu["sid"]))[1] == 4  # tiền đề: đã huỷ thật giữa lúc xem
    assert cu is True


async def test_huy_chen_giua_luc_tai_tep_thi_khong_tai_duoc(client, admin_token_headers, luot_cu, monkeypatch):
    lan = _huy_ngay_truoc_cau_doc_diem_san(monkeypatch, luot_cu)
    r = await client.get(f"{P}/{luot_cu['sid']}/members/export", headers=admin_token_headers)
    assert lan == [1] and (await lan_xet(luot_cu["sid"]))[1] == 4  # tiền đề
    than = loi(r, 409, "REVIEW_EXPORT_NOT_READY")
    assert than["detail"] == member_service.EXPORT_BLOCKED_INPUT_OUTDATED


@pytest.mark.parametrize("duong", list(DUONG_XEM))
async def test_huy_xong_roi_moi_xem_thi_luot_van_cu(client, admin_token_headers, luot_cu, duong):
    """Huỷ xoá mọi sàn ⇒ bảng sàn rỗng TRÙNG bảng sàn của lượt chạy lúc chưa đặt sàn. Ảnh chụp không cứu được ca này."""
    h, d = admin_token_headers, luot_cu
    r = await client.post(f"{P}/{d['sid']}/cancel", headers=h, json={"version": 3, "reason": "Lý do giả huỷ"})
    assert r.status_code == 200 and r.json()["floors"] == [], r.text
    assert await _xem(client, h, d, duong) is True
