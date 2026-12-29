# -*- coding: utf-8 -*-
"""Hồ sơ ĐANG GIỮ CHỖ ở một lần xét đã khoá: chỉ còn rút được, mọi lần đổi trạng thái khác bị chặn (HTTP 409).

Tầng chủ sở hữu luật: ``council_decision_status_service.check_status_transition``, gọi từ ``admission_state_service.transition``. Lỗi là
lớp con của lỗi "có Quyết định" nên các router để nó đi qua nguyên vẹn, kèm số lần xét. Trạng thái và phiên bản đo bằng SQL. Hồ sơ KHÔNG
giữ chỗ đi cùng từng ca: mọi đường phải chạy y như trước."""
import pytest
from sqlalchemy import select

from app import models
from app.database import AsyncSessionLocal
from app.services import admission_state_service as state_service
from app.services import council_decision_status_service as tt_qd
from app.services.admission_state_machine import ALLOWED_TRANSITIONS
from app.services.quota_occupancy_service import lock_quota_for_profiles, lock_years_of_profiles, sessions_holding
from app.utils.exceptions import BaseAppException, ProfileHeldByReviewSession
from tests._cho_khoa import cho_bi_chan, mo_phien
from tests.api import test_council_decisions_api as qd
from tests.api.s2_giu_cho_tro_giup import (
    dem_cau_sql,
    du_trang_thai_tu_van,
    dung_loi_giu_cho,
    giu_cho,
    giu_dong,
    khoa_lan_xet,
    lan_xet,
)
from tests.api.test_council_decision_hai_phien_api import _cau_hinh_trinh_do
from tests.api.test_council_decision_profile_gates_api import A, SACH, V2, _ban, ad, hs, tk  # noqa: F401 — fixture
from tests.fixtures.lan_xet_da_khoa import mo_khoa

pytestmark = pytest.mark.integration

RUT = {"withdrawal_pending", "withdrawn"}
MOI_CANH = sorted((tu.value, den.value) for tu, dich in ALLOWED_TRANSITIONS.items() for den in dich)
#: Bốn trạng thái mà một hồ sơ đang giữ chỗ đứng được.
DUNG_DUOC = {"submitted", "resubmitted", "reviewing", "withdrawal_pending"}


async def _dat(pid, trang_thai):
    await qd._sql("UPDATE admission_profile SET status = :s WHERE id = :p", s=trang_thai, p=pid)


async def _doi_het(pid, canh, *, khoa_o=False):
    """Đi từng cạnh bằng ``transition`` thật rồi lùi giao dịch: ``{cạnh: lỗi hoặc None}``. Bị chặn thì hồ sơ trong tay phải còn nguyên.
    ``khoa_o``: khoá năm rồi ô chỉ tiêu trước, như mọi đường rút thật (``_finalize_withdrawn``); rút hẳn là trả chỗ nên chốt đòi khoá."""
    ra = {}
    for tu, den in canh:
        await _dat(pid, tu)
        async with AsyncSessionLocal() as db:
            if khoa_o:
                await lock_quota_for_profiles(db, locked_years=await lock_years_of_profiles(db, [pid]), profile_ids=[pid])
            p = await db.get(models.AdmissionProfile, pid)
            truoc = (p.status, p.version)
            try:
                await state_service.transition(db, p, den, skip_dispatch=True)
                ra[tu, den] = None
            except BaseAppException as e:
                ra[tu, den] = e
                assert (p.status, p.version) == truoc, "bị chặn mà hồ sơ đã đổi: %s" % ((tu, den),)
            await db.rollback()
    return ra


# ═══════════════════════════════ mọi cạnh của bảng chuyển trạng thái ═════════════════════════
async def test_em_giu_cho_moi_canh_tru_hai_dich_rut_deu_bi_chan(hs):
    canh = [c for c in MOI_CANH if c[1] not in RUT]
    assert len([c for c in canh if c[0] in DUNG_DUOC]) >= 14, "phép đo rỗng"
    pid = hs[SACH[0]][1]
    lx = await giu_cho(pid)
    kq = await _doi_het(pid, canh)
    lot = [c for c, e in kq.items() if not isinstance(e, ProfileHeldByReviewSession)]
    assert not lot, "đang giữ chỗ mà không bị chặn: %s" % lot
    assert all(e.sessions == lan_xet(lx) for e in kq.values())


async def test_em_giu_cho_van_di_duoc_hai_dich_rut(hs):
    canh = [c for c in MOI_CANH if c[1] in RUT and c[0] in DUNG_DUOC]
    assert len(canh) == 7, "phép đo rỗng: %s" % canh
    pid = hs[SACH[0]][1]
    await giu_cho(pid)
    chan = {c: str(e) for c, e in (await _doi_het(pid, canh, khoa_o=True)).items() if e}
    assert not chan, "đang giữ chỗ mà không rút được: %s" % chan


async def test_em_khong_giu_cho_moi_canh_nhu_cu_va_dung_so_cau_doc(hs):
    # Trước đây chỉ bốn đích bị khoá theo Quyết định mới khoá hồ sơ rồi đọc (hai câu). Nay mọi đích đều hỏi, trừ cạnh chốt rút khi
    # hoàn tiền xong: cạnh ấy vẫn không tốn câu nào.
    pid = hs[SACH[0]][1]
    so_cau = {}
    for tu, den in MOI_CANH:
        async with AsyncSessionLocal() as db:
            with dem_cau_sql() as cau:
                await tt_qd.check_status_transition(db, pid, tu, den)
            so_cau[tu, den] = len(cau)
    assert so_cau == {c: 0 if c == ("withdrawal_pending", "withdrawn") else 2 for c in MOI_CANH}


async def test_mo_khoa_lan_xet_thi_doi_trang_thai_duoc_lai(hs):
    pid = hs[SACH[0]][1]
    lx = await giu_cho(pid)
    canh = [("submitted", "revision_requested")]
    assert isinstance((await _doi_het(pid, canh))[canh[0]], ProfileHeldByReviewSession)
    async with AsyncSessionLocal() as db, db.begin():
        await mo_khoa(db, lx)
    assert (await _doi_het(pid, canh))[canh[0]] is None


# ═══════════════════════════════ các nút thật, qua HTTP ══════════════════════════════════════
#: nhãn: (trạng thái trước, đường gọi, thân ngoài phiên bản, có gửi phiên bản, em KHÔNG giữ chỗ bấm xong thì ở trạng thái nào)
NUT = {
    "phe_duyet": ("submitted", A + "/%d/approve", {}, True, {"approved"}),
    "tu_choi": ("submitted", A + "/%d/reject", {"reason": "GIA tu choi thu"}, True, {"rejected"}),
    "yeu_cau_bo_sung": ("resubmitted", A + "/%d/request-revision", {"reason": "GIA bo sung giay"}, True, {"revision_requested"}),
    "cong_bo_theo_nguyen_vong": ("reviewing", V2 + "/%d/publish-result", {}, False, {"admitted", "waitlisted", "rejected"}),
    "tra_ve_nhap": ("reviewing", V2 + "/%d/admin-rollback", {"reason": "GIA tra ve nhap thu"}, False, {"draft"}),
    "huy_yeu_cau_rut": ("withdrawal_pending", A + "/%d/cancel-withdrawal", {"reason": "GIA huy quy trinh rut"}, False, {"draft"}),
}


@pytest.mark.parametrize("nut", list(NUT))
async def test_nut_cua_em_giu_cho_tra_409_dung_ma_va_so_lan_xet(client, hs, ad, nut):
    tu, duong, than, co_phien_ban, dich = NUT[nut]
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    await _cau_hinh_trinh_do()
    await du_trang_thai_tu_van()
    for p in (giu, tu_do):
        await _dat(p, tu)
    lx = await giu_cho(giu)
    truoc = await _ban(giu)

    async def bam(p):
        them = {"version": (await _ban(p))[1]} if co_phien_ban else {}
        return await client.post(duong % p, json={**than, **them}, headers=ad)

    dung_loi_giu_cho(await bam(giu), lx)
    assert await _ban(giu) == truoc, "bị chặn mà hồ sơ đã đổi"
    r = await bam(tu_do)
    assert r.status_code == 200 and (await _ban(tu_do))[0] in dich, "em không giữ chỗ phải như cũ: %s" % r.text


@pytest.mark.parametrize(
    "duong, them, dich", [("/bulk/approve", {}, "approved"), ("/bulk/reject", {"reason": "GIA tu choi lo"}, "rejected")]
)
async def test_theo_lo_em_giu_cho_bao_loi_rieng_ca_lo_van_chay(client, hs, ad, duong, them, dich):
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    await du_trang_thai_tu_van()
    for p in (giu, tu_do):
        await _dat(p, "submitted")
    lx = await giu_cho(giu)
    muc = [{"profile_id": p, "version": (await _ban(p))[1]} for p in (giu, tu_do)]
    r = await client.post(A + duong, json={"items": muc, **them}, headers=ad)
    assert r.status_code == 200, r.text
    assert r.json()["failed_items"] == [{"profile_id": giu, "reason": tt_qd.HELD_PROFILE_MESSAGE % ("số %d năm 2026" % lx.seq_no)}], r.text
    assert (await _ban(giu))[0] == "submitted" and (await _ban(tu_do))[0] == dich


async def test_em_giu_cho_van_rut_duoc_qua_http_va_tra_cho(client, hs, ad):
    pid = hs[SACH[0]][1]
    await _dat(pid, "submitted")
    lx = await giu_cho(pid)
    r = await client.post(A + "/%d/send-magic-link" % pid, json={"action": "withdraw"}, headers=ad)
    assert r.status_code in (200, 201), r.text
    async with AsyncSessionLocal() as db:
        assert [s.session_id for s in (await sessions_holding(db, [pid]))[pid]] == [lx.session_id]
    r = await client.post(A + "/%d/withdraw" % pid, json={"reason": "GIA em xin rut", "version": (await _ban(pid))[1]}, headers=ad)
    assert r.status_code == 200 and (await _ban(pid))[0] == "withdrawn", r.text
    async with AsyncSessionLocal() as db:
        assert await sessions_holding(db, [pid]) == {}


# ═══════════════════════════════ hai lớp kiểm sớm ════════════════════════════════════════════
@pytest.mark.parametrize(
    "thao_tac, chan",
    [("tra_ve_nhap", True), ("huy_quy_trinh_rut", True), ("thao_tac_them_sau", True), ("rut_ho_so", False), ("tao_link_rut", False)],
)
async def test_kiem_som_chi_cho_hai_thao_tac_rut(hs, thao_tac, chan):
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    await giu_cho(giu)
    async with AsyncSessionLocal() as db:
        await tt_qd.early_check_status_lock(db, tu_do, thao_tac)
        if not chan:
            return await tt_qd.early_check_status_lock(db, giu, thao_tac)
        with pytest.raises(ProfileHeldByReviewSession):
            await tt_qd.early_check_status_lock(db, giu, thao_tac)


async def test_cong_bo_bao_dung_ly_do_giu_cho_khong_bao_co_quyet_dinh(hs):
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    lx = await giu_cho(giu)
    async with AsyncSessionLocal() as db:
        await tt_qd.check_new_admission(db, tu_do, "cong_bo_theo_nguyen_vong")
        with pytest.raises(BaseAppException) as loi:
            await tt_qd.check_new_admission(db, giu, "cong_bo_theo_nguyen_vong")
    assert type(loi.value) is ProfileHeldByReviewSession and loi.value.sessions == lan_xet(lx), "báo nhầm lý do: %s" % loi.value


# ═══════════════════════════════ hai phiên thật: đổi trạng thái ↔ khoá lần xét ═══════════════
async def test_khoa_truoc_doi_trang_thai_sau_thi_cho_roi_bi_chan(hs):
    # Gọi thẳng ``transition`` KHÔNG khoá hồ sơ trước, để thứ giữ bất biến chỉ còn là khoá của chính chốt.
    pid = hs[SACH[0]][1]
    await _dat(pid, "submitted")
    truoc = await _ban(pid)
    async with mo_phien(2) as (khoa, doi, chay):
        await giu_dong(khoa, pid)
        lx = await khoa_lan_xet(khoa, [pid])

        async def yeu_cau_bo_sung():
            p = await doi.get(models.AdmissionProfile, pid)
            await state_service.transition(doi, p, "revision_requested", skip_dispatch=True)
            await doi.commit()

        luot = chay(yeu_cau_bo_sung())
        await cho_bi_chan(khoa, luot, models.AdmissionProfile)
        await khoa.commit()
        with pytest.raises(ProfileHeldByReviewSession) as loi:
            await luot
    assert loi.value.sessions == lan_xet(lx) and await _ban(pid) == truoc


async def test_doi_trang_thai_truoc_khoa_sau_thi_cho_roi_thay_trang_thai_moi(hs):
    pid = hs[SACH[0]][1]
    await _dat(pid, "submitted")
    async with mo_phien(2) as (doi, khoa, chay):
        p = await doi.get(models.AdmissionProfile, pid)
        # Chưa đẩy gì xuống CSDL: khoá đang giữ dòng hồ sơ lúc này chỉ là khoá của chốt.
        await state_service.transition(doi, p, "revision_requested", skip_dispatch=True)
        luot = chay(giu_dong(khoa, pid))
        await cho_bi_chan(doi, luot, models.AdmissionProfile)
        await doi.commit()
        await luot
        thay = await khoa.scalar(select(models.AdmissionProfile.status).where(models.AdmissionProfile.id == pid))
    assert thay == "revision_requested"
