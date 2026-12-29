# tests/integration/test_s2_may_xet_db.py
"""S2 — "Kiểm hồ sơ" của lần xét theo danh sách, chạy trọn lượt trên CSDL thật: em đang giữ chỗ ở lần xét khác đã khoá.

Nền và bộ gieo dùng chung với BT35 (``test_gd2b_bt35_toan_luot_db.py``): ngành ô tô có điểm sàn, mỗi em một nguyện vọng ô tô 24 điểm. Lần
xét đã khoá dựng qua đủ bốn bước mà trigger cho phép (``tests/fixtures/lan_xet_da_khoa.py``). Mã lý do và tab viết TAY.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text

import app.database as csdl
from app.database import AsyncSessionLocal
from app.repositories.council_candidate_repository import read_only_transaction
from app.services import admission_review_loader as loader
from app.services import admission_review_member_service as member_service
from app.services import admission_review_run_service as run_service
from app.services import admission_review_service as review_service
from app.services import council_candidate_service as candidate_service
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, mo_khoa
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
            text("SELECT profile_id, tab, reason_codes, row_hash FROM admission_review_row WHERE run_id = :r"), {"r": rid}
        )
        return {r.profile_id: r for r in hang.all()}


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
