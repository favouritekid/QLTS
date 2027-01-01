# tests/integration/test_s2_may_xet_db.py
"""S2 — "Kiểm hồ sơ" của lần xét theo danh sách, chạy trọn lượt trên CSDL thật: em đang giữ chỗ ở lần xét khác đã khoá; số tối đa ghi trên
Quyết định cũ; lượt đề xuất và lượt khoá không bị nhận nhầm là lượt kiểm.

Nền và bộ gieo dùng chung với BT35 (``test_gd2b_bt35_toan_luot_db.py``): ngành ô tô có điểm sàn, mỗi em một nguyện vọng ô tô 24 điểm. Lần
xét đã khoá dựng qua đủ bốn bước mà trigger cho phép (``tests/fixtures/lan_xet_da_khoa.py``). Mã lý do và tab viết TAY.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text

import app.database as csdl
from app.database import AsyncSessionLocal
from app.repositories import admission_review_load_repository as load_repo
from app.repositories import admission_review_repository as review_repo
from app.repositories.council_candidate_repository import read_only_transaction
from app.services import admission_review_loader as loader
from app.services import admission_review_member_service as member_service
from app.services import admission_review_rules as rules
from app.services import admission_review_run_service as run_service
from app.services import admission_review_service as review_service
from app.services import council_candidate_service as candidate_service
from app.utils.exceptions import ResourceNotFoundError
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, khoa_bang_chi_tieu, khoa_tu_luot_kiem, mo_khoa
from tests.integration.test_gd2b_bt35_toan_luot_db import NAM, _ho_so_kieu, _nen

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def d(setup_test_database):
    """Danh mục + ba hồ sơ sạch (``d["em"]``), máy xét xếp được cả ba."""
    async with csdl.engine.begin() as conn:
        d = await _nen(conn)
        d["em"] = [await _ho_so_kieu(conn, d, i, "tc_hop_le") for i in range(3)]
        d["offering"] = (
            await conn.execute(text("SELECT offering_id FROM offering_academic_info WHERE id = :i"), {"i": d["ai"]["oto_cd"]})
        ).scalar_one()
    return d


def _o(d, pid: int, **kw) -> EmLanXet:
    return EmLanXet(pid, d["ai"]["oto_cd"], d["offering"], d["duong"]["oto_cd"], **kw)


async def _lan_xet(d, pids) -> int:
    """Lần xét theo danh sách nháp có điểm sàn ngành ô tô và các em ``pids`` (``version`` 3)."""
    async with AsyncSessionLocal() as db:
        out, _ = await review_service.create_session(
            db, academic_year=NAM, admission_round_id=d["vong"], actor_user_id=d["nguoi"], scope_kind="list"
        )
        sid = out["id"]
        await review_service.replace_floors(
            db, sid, version=1, floors=[(d["ai"]["oto_cd"], Decimal("10.00"))], actor_user_id=d["nguoi"]
        )
        await member_service.add_members(db, sid, profile_ids=list(pids), version=2, actor_user_id=d["nguoi"])
        await db.commit()
    return sid


async def _kiem(d, sid: int, *, version: int = 3) -> int:
    async with AsyncSessionLocal() as db:
        run, _ = await run_service.run_evaluate(
            db, engine=csdl.engine, session_id=sid, session_version=version, actor_user_id=d["nguoi"]
        )
        rid = run.id
        await db.commit()
    return rid


async def _dong(rid: int) -> dict:
    async with csdl.engine.connect() as conn:
        hang = await conn.execute(
            text("SELECT profile_id, tab, reason_codes, seat_ties, row_hash FROM admission_review_row WHERE run_id = :r"), {"r": rid}
        )
        return {r.profile_id: r for r in hang.all()}


async def _dau_vao(rid: int) -> dict:
    async with csdl.engine.connect() as conn:
        vao = (await conn.execute(text("SELECT inputs FROM admission_review_run WHERE id = :r"), {"r": rid})).scalar_one()
    return json.loads(vao) if isinstance(vao, str) else vao


async def _nhap_so(d, sid: int, hoc_vu=None, theo_ten=None) -> None:
    """Số trên Quyết định cũ: ``{học vụ: số}`` và ``{tên ngành: số}``."""
    dong = [(ai, None, n) for ai, n in (hoc_vu or {}).items()] + [(None, ten, n) for ten, n in (theo_ten or {}).items()]
    async with csdl.engine.begin() as conn:
        for ai, ten, n in dong:
            await conn.execute(
                text(
                    "INSERT INTO admission_review_session_cap (session_id, offering_academic_info_id, major_label, max_admissions, "
                    "updated_by_user_id) VALUES (:s, :ai, :ten, :n, :u)"
                ),
                {"s": sid, "ai": ai, "ten": ten, "n": n, "u": d["nguoi"]},
            )


# ═══════════════════════════════════════════ chỗ đang giữ ở lần xét khác ═══════════════════════════════════════════
async def test_em_dang_giu_cho_o_lan_xet_khac_thi_khong_xep_o_day_mo_khoa_thi_xep_lai(d):
    """Một em ``admitted``, một em ``excluded`` ở lần xét đã khoá: chỉ em được nhận bị chặn. Mở khoá rồi kiểm lại thì hết chặn."""
    giu, bi_loai, ngoai = d["em"]
    async with csdl.engine.begin() as conn:
        lx = await dung_lan_xet_da_khoa(conn, [_o(d, giu), _o(d, bi_loai, outcome="excluded")], nam=NAM, dot=d["vong"])
    sid = await _lan_xet(d, d["em"])
    truoc = await _dong(await _kiem(d, sid))
    assert {p: (r.tab, r.reason_codes) for p, r in truoc.items()} == {
        giu: ("ineligible", ["reserved_in_other_session"]),
        bi_loai: ("auto", []),
        ngoai: ("auto", []),
    }
    async with csdl.engine.begin() as conn:
        await mo_khoa(conn, lx)
    sau = await _dong(await _kiem(d, sid))
    assert (sau[giu].tab, sau[giu].reason_codes) == ("auto", [])
    assert sau[giu].row_hash != truoc[giu].row_hash and sau[ngoai].row_hash == truoc[ngoai].row_hash


async def test_may_xet_va_cong_bo_van_ban_doc_cung_mot_cho_dang_giu(d):
    """Hai nơi cùng dựng ``CheckData``: bộ nạp của máy xét và bộ đọc của bản in / danh sách nhập."""
    giu, *con_lai = d["em"]
    async with csdl.engine.begin() as conn:
        lx = await dung_lan_xet_da_khoa(conn, [_o(d, giu)], nam=NAM, dot=d["vong"])
    sid = await _lan_xet(d, d["em"])
    async with read_only_transaction(csdl.engine) as (conn, _):
        nap = await loader.load_run_facts(conn, session_id=sid, session_version=3, fee_gate_mode="legacy")
    ban_in = await candidate_service.read_profiles_by_id(csdl.engine, [p.profile_id for p in nap.profiles], academic_year=NAM)
    mong_doi = {giu: lx.session_id, **{p: None for p in con_lai}}
    assert {p.profile_id: p.check.held_session_id for p in nap.profiles} == mong_doi
    assert dict(zip(sorted(d["em"]), (k.held_session_id for k in ban_in.check_data), strict=True)) == mong_doi


# ═══════════════════════════════════════════ số tối đa trên Quyết định cũ ═══════════════════════════════════════════
async def test_so_toi_da_gioi_han_cho_cua_nganh_va_duoc_chup_vao_luot(d):
    """Ba em bằng điểm, ngành còn 500 chỗ nhưng Quyết định cũ chỉ có hai em ⇒ cả ba chờ Ban thư ký quyết theo số tối đa."""
    sid = await _lan_xet(d, d["em"])
    await _nhap_so(d, sid, {d["ai"]["oto_cd"]: 2, d["ai"]["duoc_cd"]: 0}, {"Ngành giả Đ": 1, "Ngành giả A": 3})
    rid = await _kiem(d, sid)
    dong = (await _dong(rid)).values()
    assert [(r.tab, r.reason_codes) for r in dong] == [("needs_decision", ["tie_at_session_cap"])] * 3
    assert [json.loads(r.seat_ties) if isinstance(r.seat_ties, str) else r.seat_ties for r in dong] == [
        {"session_cap": {"seats": 2, "tied": 3}}
    ] * 3
    vao = await _dau_vao(rid)
    assert vao["session_caps"] == [
        {"offering_academic_info_id": ai, "max_admissions": n}
        for ai, n in sorted({d["ai"]["oto_cd"]: 2, d["ai"]["duoc_cd"]: 0}.items())
    ]
    assert vao["session_caps_unmatched"] == [
        {"major_label": "Ngành giả A", "max_admissions": 3}, {"major_label": "Ngành giả Đ", "max_admissions": 1},
    ]


async def test_khoa_duoc_bang_dung_so_lieu_ma_luot_kiem_da_chup(d):
    """Lúc khoá, trigger dựng lại bằng SQL dấu danh sách, điểm sàn, số tối đa cả hai dạng và Quyết định cũ rồi so từng thứ với bản mà
    Python đã chụp. Lệch một chữ thì không lần xét nào khoá được ⇒ ca này khoá hai cách viết vào nhau."""
    async with csdl.engine.begin() as conn:
        await khoa_bang_chi_tieu(conn, NAM, d["nguoi"])
    sid = await _lan_xet(d, d["em"])
    async with AsyncSessionLocal() as db:
        await review_service.replace_floors(
            db, sid, version=3, floors=[(d["ai"]["oto_cd"], Decimal("10.5")), (d["ai"]["duoc_cd"], Decimal("7"))], actor_user_id=d["nguoi"]
        )
        await member_service.set_old_decision(
            db, sid, number="0001/QĐ-GIA", signed_on=date(2026, 8, 5), expected_number=None, expected_signed_on=None,
            actor_user_id=d["nguoi"],
        )
        cu = review_service.old_decision_audit(await review_repo.get_session(db, sid))
        await db.commit()
    await _nhap_so(d, sid, {d["ai"]["oto_cd"]: 3, d["ai"]["duoc_cd"]: 1}, {"Đông y": 2, "a": 1, "Z": 0, "Âm nhạc": 4})
    kiem = await _kiem(d, sid, version=4)
    async with csdl.engine.begin() as conn:
        lx = await khoa_tu_luot_kiem(conn, kiem, quyet_dinh_cu=cu)  # trigger từ chối thì ném lỗi ngay ở đây
        giu = await conn.execute(
            text("SELECT profile_id FROM admission_review_row WHERE run_id = :r AND outcome = 'admitted' ORDER BY 1"), {"r": lx.lock_run_id}
        )
        assert giu.scalars().all() == sorted(d["em"])


async def test_doi_so_toi_da_thi_luot_thanh_cu_doi_so_cua_nganh_khong_con_hoc_vu_thi_khong(d):
    sid = await _lan_xet(d, d["em"])
    await _nhap_so(d, sid, {d["ai"]["oto_cd"]: 3}, {"Ngành giả A": 3})
    vao = await _dau_vao(await _kiem(d, sid))

    async def cu() -> bool:
        async with AsyncSessionLocal() as db:
            return rules.input_outdated(vao, await review_service.session_inputs_of(db, await review_repo.get_session(db, sid)))

    async def sua(cot: str, so: int) -> None:
        async with csdl.engine.begin() as conn:
            await conn.execute(
                text("UPDATE admission_review_session_cap SET max_admissions = :n WHERE session_id = :s AND %s IS NOT NULL" % cot),
                {"n": so, "s": sid},
            )

    assert await cu() is False
    await sua("major_label", 9)
    assert await cu() is False
    await sua("offering_academic_info_id", 2)
    assert await cu() is True


# ═══════════════════════════════════════════ chỉ lượt kiểm là "lượt mới nhất" ═══════════════════════════════════════════
async def test_luot_de_xuat_va_luot_khoa_khong_bao_gio_la_luot_kiem_moi_nhat(d):
    """Khoá rồi mở khoá: lần xét trở lại nháp, hai lượt có số lớn nhất là đề xuất và khoá. Bốn câu đọc lượt và đường mở một lượt theo số vẫn
    chỉ thấy lượt kiểm; sót câu thứ tư thì các danh sách khác mất lời báo "đang được xếp ở một lần xét nháp khác" mà không gì báo lỗi."""
    async with csdl.engine.begin() as conn:
        await khoa_bang_chi_tieu(conn, NAM, d["nguoi"])
    sid = await _lan_xet(d, d["em"])
    kiem = await _kiem(d, sid)
    async with csdl.engine.begin() as conn:
        lx = await khoa_tu_luot_kiem(conn, kiem)
        await mo_khoa(conn, lx)
    khac = await _lan_xet(d, d["em"][:1])
    async with AsyncSessionLocal() as db:
        assert (await review_repo.latest_runs(db, [sid]))[sid].id == kiem
        assert await review_repo.latest_done_run_ids(db, [sid]) == {sid: kiem}
        trang, tong = await review_repo.list_runs(db, sid)
        assert ([r.id for r in trang], tong) == ([kiem], 1)
        assert [(o.id, o.run_id) for o in await load_repo.read_other_draft_latest_runs(db, khac, NAM, "list")] == [(sid, kiem)]
        assert (await review_service.get_run_out(db, sid, kiem))["id"] == kiem
        for rid in (lx.proposal_run_id, lx.lock_run_id):
            with pytest.raises(ResourceNotFoundError):
                await review_service.get_run_out(db, sid, rid)
