# -*- coding: utf-8 -*-
"""S2 — trần nhóm ngành ở bốn nút đang chạy, qua REQUEST THẬT; kết cục đọc bằng SQL ở kết nối khác; thiết kế S2 + S3 §14.

Cổng chỉ tiêu của từng nút chỉ so chỉ tiêu NGÀNH, nên nhóm còn đúng một chỗ mà lần xét đang giữ chỗ ấy thì cổng ấy vẫn cho em khác vào.
Chốt nằm ở ``admission_state_service.transition`` (``quota_occupancy_service.check_group_ceiling_for_transition``). LUẬT của chốt (chuyển nào,
nhóm nào, tính thế nào) đo ở ``tests/integration/test_s2_chot_doi_trang_thai_db.py``; tệp này đo CHỖ NỐI: nút nào cũng qua chốt, mã lỗi ra
tới người bấm, không ghi dở gì.

* 45 — chỗ cuối của nhóm đang được giữ ⇒ Phê duyệt, Phê duyệt hàng loạt, công bố, chuyển chờ đều bị chặn, hồ sơ giữ nguyên. Đối chứng ngay
  trong ca: trả chỗ ấy ra rồi bấm lại ĐÚNG yêu cầu ấy thì qua. Admin xin vượt chỉ tiêu ngành vẫn được như cũ, mà trần nhóm thì không.
* 46 — hai ngành cùng nhóm, còn một chỗ, hai người bấm Phê duyệt cùng lúc ⇒ một em vào, một em bị chặn.
"""
import asyncio

import pytest
from sqlalchemy import text

import app.database as csdl
from app.services import admission_choice_engine_service as engine
from app.services import quota_occupancy_service as qos
from tests.api import test_council_decisions_api as qd
from tests.api.test_council_decision_hai_phien_api import (
    _boc,
    _cau_hinh_trinh_do,
    _cho_bi_chan_hoac_xong,
    _cong_bo,
    _dam_bao_sts09,
    _Diem,
    _nop,
    _o_chi_tieu,
)
from tests.api.test_council_decision_khoa_cheo_api import _gan_nganh
from tests.api.test_council_decision_o_hien_tai_api import _o_y
from tests.api.test_council_decision_profile_gates_api import V2, _ban, hs, tk  # noqa: F401 — fixture
from tests.api.test_phe_duyet_nganh_chi_tieu_0_api import _duyet, _duyet_lo, _vet_xin_vuot
from tests.fixtures.lan_xet_da_khoa import EmLanXet, dung_lan_xet_da_khoa, khoa_bang_chi_tieu, mo_khoa

pytestmark = pytest.mark.integration

#: Em giữ chỗ và em mới cùng có nguyện vọng thứ nhất ở ngành X; ngành Y cùng nhóm với X; em cuối ở một ngành ngoài nhóm.
EM_GIU, EM_MOI = "dia_chi_rong", "loai_hinh_chinh_quy"
EM_NGANH_Y, EM_NGOAI_NHOM = "nut_tinh_het_hieu_luc_nv1_khong_diem", "xa_het_hieu_luc_co_hien_hanh"

HET_CHO = "GROUP_CEILING_EXCEEDED"
CAU_HET_CHO = (
    "Nhóm ngành “Nhóm thử” đã hết chỗ: trần 1 em, đã dùng 1 em (trong đó 1 em đang giữ chỗ). Hồ sơ giữ nguyên trạng thái."
)


async def _nhom(hs, tran, *, chi_tieu=10, co_em_giu=True):  # noqa: F811
    """Nhóm gồm ngành X và ngành Y, trần ``tran``, bảng chỉ tiêu của năm đã khoá; ``chi_tieu`` = chỉ tiêu riêng của ngành X. Mọi hồ sơ có sẵn
    về nháp nên chưa ai chiếm chỗ, trừ ``EM_GIU`` đang giữ một chỗ ở X tại một lần xét đã khoá. Trả (ngành X, ngành Y, lần xét)."""
    x, y = await _o_chi_tieu(hs, EM_GIU, chi_tieu=chi_tieu), await _o_y(hs)
    d, em, lx = hs["_danh_muc"], hs[EM_GIU][1], None
    async with csdl.engine.begin() as c:
        await c.execute(text("UPDATE admission_profile SET status = 'draft'"))
        await c.execute(text("INSERT INTO admission_quota_table (academic_year) VALUES (2026)"))
        g = (
            await c.execute(
                text("INSERT INTO admission_quota_group (academic_year, code, name, ceiling) VALUES (2026, 'N1', 'Nhóm thử', :t) RETURNING id"),
                {"t": tran},
            )
        ).scalar_one()
        for o in (x, y):
            await c.execute(
                text("INSERT INTO admission_quota_group_member (group_id, offering_academic_info_id, academic_year) VALUES (:g, :a, 2026)"),
                {"g": g, "a": o["ai"]},
            )
        if co_em_giu:
            await c.execute(text("UPDATE admission_profile SET status = 'submitted' WHERE id = :p"), {"p": em})
            lx = await dung_lan_xet_da_khoa(c, [EmLanXet(em, x["ai"], x["off"], x["path"])], nam=2026, dot=d["vong"])
        else:
            await khoa_bang_chi_tieu(c, 2026, d["nguoi"])
    return x, y, lx


async def _em_da_nop(hs, nhan, o=None):  # noqa: F811
    """Em ``nhan`` đã nộp, khách ghi ngành ``o``. Trả (hồ sơ, phiên bản)."""
    pid = hs[nhan][1]
    await _nop(pid)
    if o is not None:
        await _gan_nganh(pid, o["off"])
    return pid, (await _ban(pid))[1]


async def _dau_vet(pid):
    """Mọi thứ một lần đổi trạng thái có thể để lại: trạng thái, phiên bản, quyết định từng nguyện vọng, số dòng lịch sử."""
    nv = await qd._q("SELECT decision FROM admission_profile_choice WHERE admission_profile_id = :p ORDER BY display_order", p=pid)
    so = await qd._q1("SELECT count(*) FROM admission_profile_status_history WHERE profile_id = :p", p=pid)
    return tuple(await _ban(pid)), [r[0] for r in nv], so


async def _bi_chan_roi_tra_cho_thi_qua(lx, pid, bam):
    """Nhóm hết chỗ ⇒ 400 nêu đúng số, không để lại dấu vết nào. Mở khoá lần xét (trả chỗ) rồi bấm lại ĐÚNG yêu cầu ấy ⇒ 200: thứ duy nhất
    chặn em là chỗ đang giữ."""
    truoc = await _dau_vet(pid)
    r = await bam()
    j = r.json()
    ra = r.status_code, j.get("error_code"), j.get("detail"), j.get("ceiling"), j.get("used"), j.get("held")
    assert ra == (400, HET_CHO, CAU_HET_CHO, 1, 1, 1), r.text
    sau = await _dau_vet(pid)
    assert sau == truoc, "bị chặn mà còn ghi dở (trước, sau): %s" % ((truoc, sau),)
    async with csdl.engine.begin() as c:
        await mo_khoa(c, lx)
    r = await bam()
    assert r.status_code == 200, "đã trả chỗ mà vẫn không qua: " + r.text


# ═══════════════════════════════ 45 — bốn nút ═════════════════════════════════════════════════
async def test_45_phe_duyet(client, hs, tk):  # noqa: F811
    await _dam_bao_sts09()
    x, _, lx = await _nhom(hs, 1)
    ql = await tk("ql_u1")
    pid, ver = await _em_da_nop(hs, EM_MOI, x)
    await _bi_chan_roi_tra_cho_thi_qua(lx, pid, lambda: _duyet(client, ql, pid, ver))


async def test_45_cong_bo(client, hs, tk, monkeypatch):  # noqa: F811
    """Hết chỗ thì dừng và báo lỗi, không tự chuyển em sang danh sách chờ. Điểm ép "đạt": chỉ trần nhóm quyết."""
    monkeypatch.setattr(engine, "_evaluate_single_choice", lambda *a, **kw: ("admitted", None, []))
    await _dam_bao_sts09()
    await _cau_hinh_trinh_do()
    x, _, lx = await _nhom(hs, 1)
    ql = await tk("ql_u1")
    pid, _ = await _em_da_nop(hs, EM_MOI, x)
    await _bi_chan_roi_tra_cho_thi_qua(lx, pid, lambda: _cong_bo(client, ql, pid))


async def test_45_chuyen_cho(client, hs, tk):  # noqa: F811
    await _dam_bao_sts09()
    x, _, lx = await _nhom(hs, 1)
    ql = await tk("ql_u1")
    pid, _ = await _em_da_nop(hs, EM_MOI, x)
    await qd._sql("UPDATE admission_profile SET status = 'waitlisted' WHERE id = :p", p=pid)
    await qd._sql("UPDATE admission_profile_choice SET decision = 'waitlisted' WHERE admission_profile_id = :p", p=pid)
    nv = await qd._q1("SELECT id FROM admission_profile_choice WHERE admission_profile_id = :p", p=pid)
    than = {"choice_id": nv, "reason": "GIA dua len"}
    await _bi_chan_roi_tra_cho_thi_qua(lx, pid, lambda: client.post(V2 + "/%d/waitlist-promote" % pid, json=than, headers=ql))


async def test_45_phe_duyet_hang_loat_chi_loi_rieng_em_o_nhom_het_cho(client, hs, tk):  # noqa: F811
    await _dam_bao_sts09()
    x, _, _ = await _nhom(hs, 1)
    ql = await tk("ql_u1")
    (p, vp), (q, vq) = await _em_da_nop(hs, EM_MOI, x), await _em_da_nop(hs, EM_NGOAI_NHOM)
    r = await _duyet_lo(client, ql, (p, vp, False), (q, vq, False))
    assert r.status_code == 200, r.text
    ra = r.json()["success_count"], r.json()["failed_items"], (await _ban(p))[0], (await _ban(q))[0]
    mong = 1, [{"profile_id": p, "reason": CAU_HET_CHO}], "submitted", "approved"
    assert ra == mong, (ra, mong)


async def test_45_hai_em_trong_mot_lo_tranh_cho_cuoi_thi_chi_em_dau_vao(client, hs, tk):  # noqa: F811
    """Cùng một giao dịch, hai ngành khác nhau: em sau phải thấy em vừa được duyệt trước đó trong lô."""
    await _dam_bao_sts09()
    x, y, _ = await _nhom(hs, 1, co_em_giu=False)
    ql = await tk("ql_u1")
    em = [await _em_da_nop(hs, EM_MOI, x), await _em_da_nop(hs, EM_NGANH_Y, y)]
    r = await _duyet_lo(client, ql, *((p, v, False) for p, v in em))
    dau, sau = sorted(p for p, _ in em)
    ra = r.status_code, r.json()["success_count"], r.json()["failed_ids"], (await _ban(dau))[0], (await _ban(sau))[0]
    assert ra == (200, 1, [sau], "approved", "submitted"), (ra, r.text)


# ═══════════════════════════════ 45 — Admin xin vượt ══════════════════════════════════════════
def _admin_xin_vuot(client, h, lo, pid, ver):
    return _duyet_lo(client, h, (pid, ver, True)) if lo else _duyet(client, h, pid, ver, xin_vuot=True)


@pytest.mark.parametrize("lo", [False, True], ids=["don", "lo"])
async def test_45_admin_xin_vuot_cung_khong_qua_tran_nhom(client, hs, tk, lo):  # noqa: F811
    """Ngành X cũng hết chỉ tiêu (1 trên 1) nên lời xin vượt là cần thật. Không để lại vết "đã vượt" của một lần duyệt không xảy ra."""
    await _dam_bao_sts09()
    x, _, _ = await _nhom(hs, 1, chi_tieu=1)
    h = await tk("admin")
    pid, ver = await _em_da_nop(hs, EM_MOI, x)
    r = await _admin_xin_vuot(client, h, lo, pid, ver)
    cau = (r.json()["errors"] or {}).get(str(pid)) if lo else r.json().get("detail")
    ra = r.status_code, cau, tuple(await _ban(pid)), await _vet_xin_vuot(pid)
    mong = 200 if lo else 400, CAU_HET_CHO, ("submitted", ver), []
    assert ra == mong, (ra, mong)


@pytest.mark.parametrize("lo", [False, True], ids=["don", "lo"])
async def test_45_nhom_con_cho_thi_admin_xin_vuot_chi_tieu_nganh_nhu_cu(client, hs, tk, lo):  # noqa: F811
    """Đối chứng của ca trên: cùng yêu cầu, nhóm còn một chỗ ⇒ qua, và có vết như luật đang chạy."""
    await _dam_bao_sts09()
    x, _, _ = await _nhom(hs, 2, chi_tieu=1)
    h = await tk("admin")
    pid, ver = await _em_da_nop(hs, EM_MOI, x)
    r = await _admin_xin_vuot(client, h, lo, pid, ver)
    ra = r.status_code, (await _ban(pid))[0], [viec for viec, _ in await _vet_xin_vuot(pid)]
    assert ra == (200, "approved", ["quota_bypassed"]), (ra, r.text)


# ═══════════════════════════════ 46 — hai người bấm cùng lúc ══════════════════════════════════
async def test_46_hai_nganh_cung_nhom_con_mot_cho_hai_nguoi_bam_cung_luc(client, hs, tk, monkeypatch):  # noqa: F811
    """Hai em không chung hồ sơ, học vụ hay đường xét nào: chỉ dòng nhóm bắt người thứ hai chờ. Người thứ nhất dừng khi đã đếm xong mà CHƯA ghi
    trạng thái; không có khoá dòng nhóm thì người thứ hai đếm thấy còn chỗ và cả hai cùng vào."""
    await _dam_bao_sts09()
    x, y, _ = await _nhom(hs, 1, co_em_giu=False)
    ql = await tk("ql_u1")
    (a, va), (b, vb) = await _em_da_nop(hs, EM_MOI, x), await _em_da_nop(hs, EM_NGANH_Y, y)
    diem = _Diem()
    _boc(monkeypatch, qos, "check_group_ceiling_for_transition", diem)
    t_a = asyncio.create_task(_duyet(client, ql, a, va))
    await asyncio.wait_for(diem.toi.wait(), 30)
    t_b = asyncio.create_task(_duyet(client, ql, b, vb))
    do = await _cho_bi_chan_hoac_xong(t_b)
    diem.di.set()
    r_a, r_b = await asyncio.gather(t_a, t_b)
    ra = r_a.status_code, r_b.status_code, r_b.json().get("error_code"), (await _ban(a))[0], (await _ban(b))[0]
    assert ra == (200, 400, HET_CHO, "approved", "submitted"), (ra, r_a.text, r_b.text)
    assert do == "chan", "phép đo không hợp lệ: người thứ hai không phải chờ người thứ nhất (%s)" % do
