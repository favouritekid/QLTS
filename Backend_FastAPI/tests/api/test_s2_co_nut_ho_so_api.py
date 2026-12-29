# -*- coding: utf-8 -*-
"""Cờ nút của hồ sơ ĐANG GIỮ CHỖ ở một lần xét đã khoá: máy chủ chặn thao tác nào thì giao diện không bày nút ấy, nút rút vẫn còn.

Mỗi ca có hai em cùng trạng thái, cùng dữ liệu, chỉ khác chỗ đang giữ: phần chênh giữa hai bộ cờ phải ĐÚNG bằng các nút bị chặn, không
thừa, không thiếu. Phản hồi hồ sơ kèm ``held_by_review_session`` để giao diện ghi em đang giữ chỗ ở lần xét nào."""
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio

from app import models
from app.database import AsyncSessionLocal
from app.services import council_decision_status_service as tt_qd
from tests.api import test_council_decisions_api as qd
from tests.api.s2_giu_cho_tro_giup import dem_cau_sql, giu_cho, lan_xet
from tests.api.test_council_decision_profile_gates_api import A, SACH, ad, hs, tk  # noqa: F401 — fixture

pytestmark = pytest.mark.integration

DIEN = "04"
DU_KIEN = {"override_priority_kv", "change_applicable_circular", "verify_priority_object"}
#: Trạng thái: nút nào em KHÔNG giữ chỗ có (Admin xem) mà em giữ chỗ phải mất. ``has_decision`` = "còn nút quyết định nào không".
NUT_MAT = {
    "submitted": DU_KIEN | {"approve", "reject", "publish_result", "request_revision", "admin_rollback", "has_decision"},
    "resubmitted": DU_KIEN | {"approve", "reject", "request_revision", "admin_rollback", "has_decision"},
    "reviewing": DU_KIEN | {"publish_result", "has_decision"},
    "withdrawal_pending": {"cancel_withdrawal"},
}


@pytest_asyncio.fixture
async def hai_em(hs):  # noqa: F811
    """``(em đang giữ chỗ, em không giữ chỗ, lần xét)``: cùng "Đã nộp", cùng chọn diện 04, chưa có giấy minh chứng."""
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    async with AsyncSessionLocal() as s, s.begin():
        s.add(
            models.PriorityObjectConfig(
                academic_year=2026, group_code="UT1", sub_code=DIEN, description="Diện giả", bonus_points=Decimal("1.00"),
                effective_from=date(2025, 1, 1), effective_to=None,
            )
        )
    await qd._sql(
        "UPDATE admission_profile SET status = 'submitted', priority_object_codes = CAST(:c AS jsonb) WHERE id = ANY(:p)",
        c='["%s"]' % DIEN, p=[giu, tu_do],
    )
    return giu, tu_do, await giu_cho(giu)


async def _dat(trang_thai, *pids):
    await qd._sql("UPDATE admission_profile SET status = :s WHERE id = ANY(:p)", s=trang_thai, p=list(pids))


async def _xem(client, h, pid):
    r = await client.get(A + "/%d" % pid, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("trang_thai", list(NUT_MAT))
async def test_trang_ho_so_em_giu_cho_mat_dung_cac_nut_bi_chan(client, ad, hai_em, trang_thai):  # noqa: F811
    giu, tu_do, lx = hai_em
    await _dat(trang_thai, giu, tu_do)
    j_giu, j_tu_do = await _xem(client, ad, giu), await _xem(client, ad, tu_do)
    co_giu, co_tu_do = j_giu["permissions"], j_tu_do["permissions"]
    assert set(co_giu) == set(co_tu_do)
    assert {k for k in co_giu if co_giu[k] != co_tu_do[k]} == NUT_MAT[trang_thai]
    assert not any(co_giu[k] for k in NUT_MAT[trang_thai]), "em giữ chỗ lại có thêm nút"
    assert set(j_tu_do["available_actions"]) - set(j_giu["available_actions"]) == NUT_MAT[trang_thai]
    if trang_thai != "withdrawal_pending":
        assert co_giu["send_withdraw_link"], "đang giữ chỗ vẫn phải rút được"
    assert (j_giu["held_by_review_session"], j_tu_do["held_by_review_session"]) == (lan_xet(lx)[0], None)


async def test_nut_da_nhan_ban_giay_cua_dien_uu_tien_tat_khi_giu_cho(client, ad, hai_em):  # noqa: F811
    giu, tu_do, _lx = hai_em
    co = {}
    for pid in (giu, tu_do):
        (muc,) = (await _xem(client, ad, pid))["priority_evidence_documents"]
        assert muc["sub_code"] == DIEN
        co[pid] = muc["can_mark_paper_submitted"]
    assert co == {giu: False, tu_do: True}


async def test_hang_danh_sach_em_giu_cho_khong_con_duyet_va_tu_choi(client, ad, hai_em):  # noqa: F811
    giu, tu_do, _lx = hai_em
    r = await client.get(A, params={"page": 1, "page_size": 100, "status": "submitted"}, headers=ad)
    assert r.status_code == 200, r.text
    nut = {h["id"]: set(h["available_actions"]) for h in r.json()["profiles"]}
    assert {"approve", "reject"} <= nut[tu_do]
    assert nut[tu_do] - nut[giu] == {"approve", "reject"} and not nut[giu] - nut[tu_do], nut


async def test_khong_ai_giu_cho_thi_gan_co_van_mot_cau_doc(hai_em):
    giu, tu_do, lx = hai_em
    so_cau = {}
    for nhan, pids in (("khong_ai", [tu_do]), ("co_em_giu", [giu, tu_do])):
        async with AsyncSessionLocal() as db:
            ho_so = [await db.get(models.AdmissionProfile, p) for p in pids]
            with dem_cau_sql() as cau:
                await tt_qd.attach_decision_state(db, ho_so)
            so_cau[nhan] = len(cau)
            assert [p.held_by_review_session.session_id for p in ho_so if p.held_by_review_session] == (
                [lx.session_id] if giu in pids else []
            )
    assert so_cau == {"khong_ai": 1, "co_em_giu": 2}
