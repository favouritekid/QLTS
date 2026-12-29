# tests/integration/test_s2_lua_chon_db.py
"""S2 — Ban thư ký trả lời từng câu hỏi của một em: ghi rồi đọc lại trên CSDL thật (``admission_review_selection_service``).

Luật đọc chuỗi và luật "loại nào ghi được" đã có ca thuần (``test_s2_chuoi_lua_chon.py``, ``test_s2_ket_qua_tung_em.py``). Ở đây đo chỗ NỐI:
dịch vụ đọc đủ chuỗi, ghi đúng dòng mà trigger nhận, và câu trả lời thành cũ đúng theo điều đã thật sự đổi trong CSDL. Hai việc chưa có
đường ghi (Admin điều chỉnh, bỏ lựa chọn) thì chèn thẳng, trigger vẫn kiểm.

Ba em bằng điểm, Quyết định cũ chỉ có hai em, loại hình đang ngừng ⇒ mỗi em có đúng HAI câu hỏi: chỗ, và ngành đang ngừng.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Optional

import pytest
import pytest_asyncio
from sqlalchemy import event, text

import app.database as csdl
from app.database import AsyncSessionLocal
from app.repositories import admission_review_selection_repository as repo
from app.schemas.admission_review_selection import SelectionHistoryOut, SelectionListOut, SelectionView
from app.services import admission_review_member_service as member_service
from app.services import admission_review_selection_service as svc
from app.services import admission_review_service as review_service
from app.services.admission_review_errors import ReviewConflict
from tests.fixtures.ket_qua_tung_em import ket_qua_em
from tests.fixtures.lan_xet_da_khoa import chep_luot_kiem
from tests.integration.test_gd2b_bt35_toan_luot_db import _ho_so_kieu
from tests.integration.test_s2_may_xet_db import _kiem, _lan_xet, _nhap_so, d  # noqa: F401

pytestmark = pytest.mark.integration

CHO, GIU, LOAI = "admit_over_major_quota", "keep_despite_inactive", "exclude_this_session"


@dataclass(frozen=True)
class LanXet:
    d: dict
    sid: int
    luot: int
    em: tuple


@pytest_asyncio.fixture
async def lx(d):  # noqa: F811
    async with csdl.engine.begin() as conn:
        await conn.execute(text("UPDATE program_offering SET is_active = false WHERE id = :o"), {"o": d["offering"]})
    sid = await _lan_xet(d, d["em"])
    await _nhap_so(d, sid, {d["ai"]["oto_cd"]: 2})
    return LanXet(d, sid, await _kiem(d, sid), tuple(d["em"]))


async def _kiem_lai(lx: LanXet, *, version: int = 3) -> LanXet:
    return replace(lx, luot=await _kiem(lx.d, lx.sid, version=version))


async def _bam(lx: LanXet, pid: int) -> str:
    async with AsyncSessionLocal() as db:
        return (await repo.get_row(db, lx.luot, pid)).row_hash


async def _chon(lx: LanXet, pid: int, loai: str, *, thay: Optional[int] = None, ly_do: Optional[str] = None) -> dict:
    """Ghi qua dịch vụ, dựa đúng dòng của lượt ``lx.luot``; phản hồi phải qua được khuôn trả về."""
    bam = await _bam(lx, pid)
    async with AsyncSessionLocal() as db:
        ra = await svc.record_selection(
            db, session_id=lx.sid, profile_id=pid, kind=loai, based_on_row_hash=bam, supersedes_id=thay, note=ly_do,
            actor_id=lx.d["nguoi"], based_on_run_id=lx.luot,
        )
        await db.commit()
    return SelectionView.model_validate(ra).model_dump()


async def _chen(lx: LanXet, pid: int, loai: str, *, thay: Optional[int], luot: Optional[int] = None, ly_do: Optional[str] = None) -> int:
    """Chèn thẳng một dòng dựa vào lượt ``luot`` (mặc định lượt đang xem), nguyện vọng = nguyện vọng máy xếp ở dòng ấy."""
    async with csdl.engine.begin() as conn:
        return (
            await conn.execute(
                text(
                    "INSERT INTO admission_review_selection (session_id, academic_year, profile_id, kind, choice_id, based_on_run_id, "
                    "based_on_row_hash, decided_by_user_id, note, supersedes_id) "
                    "SELECT r.session_id, s.academic_year, w.profile_id, :k, w.considered_choice_id, r.id, w.row_hash, :u, :n, :t "
                    "FROM admission_review_run r JOIN admission_review_session s ON s.id = r.session_id "
                    "JOIN admission_review_row w ON w.run_id = r.id WHERE r.id = :r AND w.profile_id = :p RETURNING id"
                ),
                {"k": loai, "u": lx.d["nguoi"], "n": ly_do, "t": thay, "r": luot or lx.luot, "p": pid},
            )
        ).scalar_one()


async def _danh_sach(lx: LanXet) -> dict:
    """``{(hồ sơ, câu hỏi): (số dòng, lý do cũ)}``, đúng thứ tự trả về."""
    async with AsyncSessionLocal() as db:
        ra = SelectionListOut.model_validate(await svc.list_selections(db, session_id=lx.sid))
    return {(x.profile_id, x.question): (x.id, x.stale_reasons) for x in ra.items}


async def _lich_su(lx: LanXet, pid: int) -> SelectionHistoryOut:
    async with AsyncSessionLocal() as db:
        return SelectionHistoryOut.model_validate(await svc.selection_history(db, session_id=lx.sid, profile_id=pid))


async def _ket_qua(lx: LanXet, pid: int) -> tuple:
    return await ket_qua_em(lx.sid, pid)


# ═══════════════════════════════════════════ mỗi câu hỏi một câu trả lời ═══════════════════════════════════════════
async def test_tra_loi_cau_nay_khong_xoa_cau_kia(lx):
    em, khac = lx.em[0], lx.em[1]
    assert await _ket_qua(lx, em) == (None, [("answer_missing", "seat"), ("answer_missing", "inactive")])
    giu = await _chon(lx, em, GIU)
    assert await _ket_qua(lx, em) == (None, [("answer_missing", "seat")])
    cho = await _chon(lx, em, CHO, thay=giu["id"])
    assert await _ket_qua(lx, em) == ("admitted", [])
    cua_em_khac = await _chon(lx, khac, CHO)
    assert list((await _danh_sach(lx)).items()) == [
        ((em, "seat"), (cho["id"], [])), ((em, "inactive"), (giu["id"], [])), ((khac, "seat"), (cua_em_khac["id"], [])),
    ]
    su = await _lich_su(lx, em)
    assert (su.effective_selection_id, [x.id for x in su.items]) == (cho["id"], [cho["id"], giu["id"]])
    assert [(x.question, x.selection_id) for x in su.current_answers] == [("seat", cho["id"]), ("inactive", giu["id"])]


async def test_hai_nguoi_tra_loi_hai_cau_khac_nhau_cua_mot_em_thi_nguoi_sau_phai_tai_lai(lx):
    cho = await _chon(lx, lx.em[0], CHO)
    with pytest.raises(svc.SelectionConflict) as e:
        await _chon(lx, lx.em[0], GIU)
    assert (e.value.error_code, e.value.public_payload["current_selection_id"]) == ("SELECTION_CHANGED", cho["id"])


async def test_bo_lua_chon_thi_dung_cau_ay_trong_tro_lai(lx):
    em = lx.em[0]
    cho = await _chon(lx, em, CHO)
    giu = await _chon(lx, em, GIU, thay=cho["id"])
    bo = await _chen(lx, em, "clear_seat", thay=giu["id"])
    assert await _danh_sach(lx) == {(em, "inactive"): (giu["id"], [])}
    assert await _ket_qua(lx, em) == (None, [("answer_missing", "seat")])
    su = await _lich_su(lx, em)
    assert (su.effective_selection_id, [x.kind for x in su.items]) == (bo, ["clear_seat", GIU, CHO])
    assert (await _chon(lx, em, CHO, thay=bo))["stale_reasons"] == []


async def test_cau_hoi_co_lua_chon_hay_chua_khop_cach_doc_chuoi(lx):
    """Một câu ``EXISTS`` thay cho đọc cả chuỗi: sau mỗi lần ghi, hỏi từng em và hỏi cả lần xét đều phải ra đúng như đọc chuỗi, kể cả khi câu
    trả lời đã cũ vì bản phần mềm cũ ghi chen vào."""
    em, khac = lx.em[0], lx.em[1]

    async def so():
        co = {p for p, _ in await _danh_sach(lx)}
        async with AsyncSessionLocal() as db:
            tung_em = {p for p in lx.em if await repo.has_answers(db, lx.sid, profile_ids=[p])}
            ca_lan = [await repo.has_answers(db, lx.sid, profile_ids=x) for x in (None, lx.em, [])]
        assert (tung_em, ca_lan) == (co, [bool(co), bool(co), False])
        return co

    assert await so() == set()
    cho = await _chon(lx, em, CHO)
    assert await so() == {em}
    giu = await _chon(lx, em, GIU, thay=cho["id"])
    bo_cho = await _chen(lx, em, "clear_seat", thay=giu["id"])
    assert await so() == {em}  # còn câu ngành ngừng
    bo_giu = await _chen(lx, em, "clear_inactive", thay=bo_cho)
    assert await so() == set()
    loai = await _chen(lx, khac, "admin_remove", thay=None, ly_do="Lý do giả")
    assert await so() == {khac}
    bo_loai = await _chen(lx, khac, "clear_admin", thay=loai)
    cho_lai = await _chen(lx, em, CHO, thay=bo_giu)
    # Người khác, rồi lần xét khác, trả lời đúng câu ấy sau đó rồi bỏ: không đụng tới câu trả lời của em ở đây.
    cho_khac = await _chen(lx, khac, CHO, thay=bo_loai)
    await _chen(lx, khac, "clear_seat", thay=cho_khac)
    sid_2 = await _lan_xet(lx.d, lx.em)
    await _nhap_so(lx.d, sid_2, {lx.d["ai"]["oto_cd"]: 2})
    lx_2 = replace(lx, sid=sid_2, luot=await _kiem(lx.d, sid_2))
    await _chen(lx_2, em, "clear_seat", thay=await _chen(lx_2, em, CHO, thay=None))
    await _chen(lx_2, khac, CHO, thay=None)
    assert await so() == {em}
    async with csdl.engine.begin() as conn:
        luot_cu = await chep_luot_kiem(conn, lx.luot, luat="gd2c-list-2")
    await _chen(lx, em, GIU, thay=cho_lai, luot=luot_cu)
    assert await so() == {em}


@pytest.mark.parametrize("loai", [LOAI, CHO], ids=["loai", "cau_ve_cho"])
async def test_admin_da_cho_vao_thi_khong_ghi_duoc_cau_loai_va_cau_ve_cho(lx, loai):
    em = lx.em[0]
    cho_vao = await _chen(lx, em, "admin_add", thay=None, ly_do="Đủ điều kiện theo Quyết định")
    with pytest.raises(svc.SelectionValidationError) as e:
        await _chon(lx, em, loai, thay=cho_vao, ly_do="Thử bấm")
    assert e.value.reason_code == "admin_add_in_force"
    assert await _ket_qua(lx, em) == (None, [("answer_missing", "inactive")])  # "Cho vào" gỡ câu về chỗ, không trả lời thay câu kia


async def test_em_duoi_san_tra_loi_truoc_thi_ghi_dung_nguyen_vong_ma_csdl_doi(d):  # noqa: F811
    """Dòng không có nguyện vọng máy xếp: trigger đòi "Vẫn giữ" trỏ nguyện vọng dưới sàn, còn "Loại" thì để trống."""
    async with csdl.engine.begin() as conn:
        await conn.execute(text("UPDATE program_offering SET is_active = false WHERE id = :o"), {"o": d["offering"]})
    sid = await _lan_xet(d, d["em"])
    async with AsyncSessionLocal() as db:
        await review_service.replace_floors(db, sid, version=3, floors=[(d["ai"]["oto_cd"], Decimal("29"))], actor_user_id=d["nguoi"])
        await db.commit()
    lx, em = LanXet(d, sid, await _kiem(d, sid, version=4), tuple(d["em"])), d["em"][0]
    assert await _ket_qua(lx, em) == (None, [("below_floor", None)])
    async with csdl.engine.connect() as conn:
        nv = (await conn.execute(text("SELECT id FROM admission_profile_choice WHERE admission_profile_id = :p"), {"p": em})).scalar_one()
    giu = await _chon(lx, em, GIU)
    loai = await _chon(lx, em, LOAI, thay=giu["id"], ly_do="Không đủ điểm")
    assert (giu["choice_id"], loai["choice_id"]) == (nv, None)
    assert await _ket_qua(lx, em) == ("excluded", [])


# ═══════════════════════════════════════════ khi nào câu trả lời thành cũ ═══════════════════════════════════════════
async def test_doi_so_toi_da_thi_cau_tra_loi_thanh_cu_toi_khi_tra_loi_lai(lx):
    em, oto = lx.em[0], lx.d["ai"]["oto_cd"]
    cho = await _chon(lx, em, CHO)
    await _nhap_so(lx.d, lx.sid, theo_ten={"Ngành giả A": 4})
    assert (await _danh_sach(lx))[em, "seat"] == (cho["id"], [])  # số của ngành không còn học vụ không xếp hạng ai
    async with csdl.engine.begin() as conn:
        await conn.execute(
            text("UPDATE admission_review_session_cap SET max_admissions = 1 WHERE session_id = :s AND offering_academic_info_id = :a"),
            {"s": lx.sid, "a": oto},
        )
    assert (await _danh_sach(lx))[em, "seat"] == (cho["id"], ["input_outdated"])
    with pytest.raises(ReviewConflict) as e:
        await _chon(lx, em, GIU, thay=cho["id"])
    assert e.value.reason_code == "run_input_outdated"
    sau = await _kiem_lai(lx)
    assert (await _danh_sach(sau))[em, "seat"] == (cho["id"], ["row_changed", "input_outdated"])
    assert ("answer_stale", "seat") in (await _ket_qua(sau, em))[1]
    moi = await _chon(sau, em, CHO, thay=cho["id"])
    assert (await _danh_sach(sau))[em, "seat"] == (moi["id"], [])


@pytest.mark.parametrize("cach, ly_do", [("rut_ho_so", []), ("bo_khoi_danh_sach", ["input_outdated"])])
async def test_nhom_bang_diem_bot_mot_em(lx, cach, ly_do):
    """Bốn em bằng điểm, hai chỗ, đã cho trúng hai. Bớt một em mà số chỗ của nhóm như cũ thì mã băm của ba em kia y nguyên. Em ấy rút hồ sơ
    mà vẫn trong danh sách ⇒ câu trả lời giữ nguyên; bỏ hẳn khỏi danh sách ⇒ mọi câu trả lời thành cũ, kể cả sau khi đã kiểm lại."""
    async with csdl.engine.begin() as conn:
        thu_tu = await _ho_so_kieu(conn, lx.d, 7, "tc_hop_le")
    async with AsyncSessionLocal() as db:
        await member_service.add_members(db, lx.sid, profile_ids=[thu_tu], version=3, actor_user_id=lx.d["nguoi"])
        await db.commit()
    lx = await _kiem_lai(lx, version=4)
    cho = [await _chon(lx, p, CHO) for p in lx.em[:2]]
    cua_em_thu_tu = await _chon(lx, thu_tu, GIU)
    truoc = [await _bam(lx, p) for p in lx.em]
    if cach == "rut_ho_so":
        async with csdl.engine.begin() as conn:
            await conn.execute(text("UPDATE admission_profile SET status = 'withdrawn' WHERE id = :p"), {"p": thu_tu})
        sau = await _kiem_lai(lx, version=4)
    else:
        async with AsyncSessionLocal() as db:
            so = (
                await db.execute(
                    text("SELECT id FROM admission_review_session_member WHERE session_id = :s AND profile_id = :p"),
                    {"s": lx.sid, "p": thu_tu},
                )
            ).scalar_one()
            await member_service.remove_member(
                db, lx.sid, so, version=4, reason="Đưa nhầm", as_mistake=True, actor_user_id=lx.d["nguoi"]
            )
            await db.commit()
        sau = await _kiem_lai(lx, version=5)
    assert [await _bam(sau, p) for p in lx.em] == truoc
    ds = await _danh_sach(sau)
    assert [ds[p, "seat"] for p in lx.em[:2]] == [(c["id"], ly_do) for c in cho]
    assert ds[thu_tu, "inactive"] == (cua_em_thu_tu["id"], ["row_changed", *ly_do])


async def test_lua_chon_ghi_o_ban_phan_mem_cu_khong_song_day_sau_khi_nang_lai(lx):
    """Bản này ghi câu về chỗ; lùi về bản cũ, bản ấy kiểm lại rồi ghi câu ngành ngừng, coi như thay hẳn câu trước; nâng lên lại và kiểm lại:
    câu về chỗ khớp cả bộ luật lẫn mã băm, danh sách cũng y nguyên, nhưng vẫn phải là đã cũ. Trả lời lại từng câu thì nối tiếp chuỗi ấy."""
    em = lx.em[0]
    cho = await _chon(lx, em, CHO)
    async with csdl.engine.begin() as conn:
        luot_cu = await chep_luot_kiem(conn, lx.luot, luat="gd2c-list-2")
    giu = await _chen(lx, em, GIU, thay=cho["id"], luot=luot_cu)
    sau = await _kiem_lai(lx)
    assert await _danh_sach(sau) == {
        (em, "seat"): (cho["id"], ["replaced_by_old_rule"]), (em, "inactive"): (giu, ["rule_outdated"]),
    }
    assert await _ket_qua(sau, em) == (None, [("answer_stale", "seat"), ("answer_stale", "inactive")])
    giu_moi = await _chon(sau, em, GIU, thay=giu)
    cho_moi = await _chon(sau, em, CHO, thay=giu_moi["id"])
    assert await _danh_sach(sau) == {(em, "seat"): (cho_moi["id"], []), (em, "inactive"): (giu_moi["id"], [])}
    assert await _ket_qua(sau, em) == ("admitted", [])


# ═══════════════════════════════════════════ số câu đọc ═══════════════════════════════════════════
async def test_doc_danh_sach_khong_ton_them_cau_theo_so_em(lx):
    async def dem() -> int:
        cau = []
        nghe = lambda conn, cursor, statement, *_: cau.append(statement)  # noqa: E731
        event.listen(csdl.engine.sync_engine, "before_cursor_execute", nghe)
        try:
            await _danh_sach(lx)
        finally:
            event.remove(csdl.engine.sync_engine, "before_cursor_execute", nghe)
        return len(cau)

    dau = await _chon(lx, lx.em[0], CHO)
    mot_em = await dem()
    await _chon(lx, lx.em[0], GIU, thay=dau["id"])
    for p in lx.em[1:]:
        await _chon(lx, p, CHO)
    assert await dem() == mot_em
