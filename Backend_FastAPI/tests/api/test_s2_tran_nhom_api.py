# -*- coding: utf-8 -*-
"""S2 — trần nhóm ngành ở bốn nút đang chạy, qua REQUEST THẬT; kết cục đọc bằng SQL ở kết nối khác; thiết kế S2 + S3 §14.

Cổng chỉ tiêu của từng nút chỉ so chỉ tiêu NGÀNH, nên nhóm còn đúng một chỗ mà lần xét đang giữ chỗ ấy thì cổng ấy vẫn cho em khác vào.
Chốt nằm ở ``admission_state_service.transition`` (``quota_occupancy_service.check_group_ceiling_for_transition``). LUẬT của chốt (chuyển nào,
nhóm nào, tính thế nào) đo ở ``tests/integration/test_s2_chot_doi_trang_thai_db.py``; tệp này đo CHỖ NỐI: nút nào cũng qua chốt, mã lỗi ra
tới người bấm, không ghi dở gì.

* 45 — chỗ cuối của nhóm đang được giữ ⇒ Phê duyệt, Phê duyệt hàng loạt, công bố, chuyển chờ đều bị chặn, hồ sơ giữ nguyên. Đối chứng ngay
  trong ca: trả chỗ ấy ra rồi bấm lại ĐÚNG yêu cầu ấy thì qua. Admin xin vượt chỉ tiêu ngành vẫn được như cũ, mà trần nhóm thì không.
* 46 — hai ngành cùng nhóm, còn một chỗ, hai người bấm Phê duyệt cùng lúc ⇒ một em vào, một em bị chặn.
* Dòng nào được giữ — nút đưa em vào giữ dòng nhóm khi CHƯA giữ dòng khách; đường trả chỗ không giữ dòng nhóm ⇒ duyệt hàng loạt và hoàn khoản
  cuối của cùng một khách không chờ vòng nhau.
"""
import asyncio
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text

import app.database as csdl
from app.models.finance import Fee, Invoice, Payment, PaymentMethod, RefundRequest
from app.services import admission_choice_engine_service as engine
from app.services import quota_occupancy_service as qos
from app.services.payment_service import RefundService
from tests.api import test_council_decisions_api as qd
from tests.api.test_council_bulk_ngu_canh_chi_tieu_api import _thu_khoa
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


# ═══════════════════════════════ dòng nào được giữ ════════════════════════════════════════════
TIEN = 1_000_000


async def _phieu_hoan_cuoi(pid, nguoi):
    """Em "chờ hoàn để rút" còn đúng một khoản đã thu, phiếu hoàn khoản ấy đã được duyệt ⇒ chi xong là chốt rút. Trả mã phiếu hoàn."""
    await qd._sql("UPDATE admission_profile SET status = 'withdrawal_pending' WHERE id = :p", p=pid)
    async with csdl.AsyncSessionLocal() as s, s.begin():

        async def them(hang):
            s.add(hang)
            await s.flush()
            return hang.id

        cach = await them(PaymentMethod(code="gia_tien_mat", name="Tiền mặt", is_online=False, is_active=True))
        so_tien = {"base_amount": TIEN, "final_amount": TIEN, "paid_amount": TIEN, "status": "paid"}
        phi = await them(Fee(admission_profile_id=pid, fee_type="tuition", academic_year=2026, semester_no=2, **so_tien))
        hoa_don = await them(
            Invoice(fee_id=phi, invoice_number="GIA-HOAN", installment_no=1, amount=TIEN, paid_amount=TIEN, status="paid", due_date=date(2026, 12, 1))
        )
        thu = await them(
            Payment(
                invoice_id=hoa_don, method_id=cach, amount=TIEN, status="verified", created_by_id=nguoi,
                payment_date=datetime(2026, 11, 1, tzinfo=timezone.utc),
            )
        )
        return await them(
            RefundRequest(payment_id=thu, reason="GIA rut ho so", amount=TIEN, status="approved", source="withdrawal", requested_by_id=nguoi)
        )


async def _chi_hoan(phieu, nguoi):
    async with csdl.AsyncSessionLocal() as s:
        await RefundService(s).process_approved_refund(phieu, nguoi)
        await s.commit()


async def _ho_so_nam_truoc(pid):
    """Hồ sơ năm trước, đã nộp, của CÙNG khách với ``pid``: chép hàng rồi đổi năm. Trả (hồ sơ, phiên bản)."""
    async with csdl.engine.begin() as c:
        cu = await c.execute(
            text(
                "INSERT INTO admission_profile SELECT moi.* FROM admission_profile goc CROSS JOIN LATERAL jsonb_populate_record(goc, "
                "jsonb_build_object('id', nextval(pg_get_serial_sequence('admission_profile', 'id')), 'academic_year', 2025, "
                "'status', 'submitted')) moi WHERE goc.id = :p RETURNING id"
            ),
            {"p": pid},
        )
        cu = cu.scalar_one()
    return cu, (await _ban(cu))[1]


async def _dung_luc_khoa_xong_o(monkeypatch, bam):
    """Chạy ``bam`` tới khi giao dịch vừa khoá xong ô chỉ tiêu, chưa ghi gì. Trả (việc đang chạy, điểm dừng)."""
    diem = _Diem()
    _boc(monkeypatch, qos, "lock_quota_cells", diem)
    viec = asyncio.create_task(bam())
    toi = asyncio.create_task(diem.toi.wait())
    await asyncio.wait({viec, toi}, timeout=30, return_when=asyncio.FIRST_COMPLETED)
    assert diem.toi.is_set(), "phép đo không hợp lệ: chưa tới bước khoá ô (%s)" % (viec.done() and viec.result(),)
    return viec, diem


@pytest.mark.parametrize("nut", ["phe_duyet", "phe_duyet_hang_loat", "cong_bo", "chuyen_cho", "rut", "tra_ve_nhap", "hoan_khoan_cuoi"])
async def test_vao_thi_giu_dong_nhom_khi_chua_giu_khach_ra_thi_khong_giu_dong_nhom(client, hs, tk, monkeypatch, nut):  # noqa: F811
    """Đường VÀO giữ dòng nhóm rồi mới xin dòng khách, nên lúc giữ dòng nhóm nó chưa được giữ dòng khách. Đường hoàn tiền thì ngược lại, tới
    bước trả chỗ đã giữ dòng khách rồi ⇒ mọi đường TRẢ chỗ không xin dòng nhóm. Hỏi từ kết nối khác, đúng lúc nút vừa khoá xong ô."""
    monkeypatch.setattr(engine, "_evaluate_single_choice", lambda *a, **kw: ("admitted", None, []))
    await _dam_bao_sts09()
    await _cau_hinh_trinh_do()
    x, _, _ = await _nhom(hs, 9, co_em_giu=False)
    h, nguoi = await tk("admin"), hs["_danh_muc"]["nguoi"]
    pid, ver = await _em_da_nop(hs, EM_MOI, x)

    async def dat(trang_thai, nguyen_vong=None):
        await qd._sql("UPDATE admission_profile SET status = :s WHERE id = :p", s=trang_thai, p=pid)
        if nguyen_vong:
            await qd._sql("UPDATE admission_profile_choice SET decision = :d WHERE admission_profile_id = :p", d=nguyen_vong, p=pid)

    vao = nut in ("phe_duyet", "phe_duyet_hang_loat", "cong_bo", "chuyen_cho")
    if nut == "chuyen_cho":
        await dat("waitlisted", "waitlisted")
        nv = await qd._q1("SELECT id FROM admission_profile_choice WHERE admission_profile_id = :p", p=pid)
    elif nut == "rut":
        await dat("admitted", "admitted")
    elif nut == "tra_ve_nhap":
        await dat("approved")
    elif nut == "hoan_khoan_cuoi":
        phieu = await _phieu_hoan_cuoi(pid, nguoi)
    bam = {
        "phe_duyet": lambda: _duyet(client, h, pid, ver),
        "phe_duyet_hang_loat": lambda: _duyet_lo(client, h, (pid, ver, False)),
        "cong_bo": lambda: _cong_bo(client, h, pid),
        "chuyen_cho": lambda: client.post(V2 + "/%d/waitlist-promote" % pid, json={"choice_id": nv, "reason": "GIA dua len"}, headers=h),
        "rut": lambda: client.post("/api/admissions/%d/withdraw" % pid, json={"reason": "GIA xin rut", "version": ver}, headers=h),
        "tra_ve_nhap": lambda: client.post(V2 + "/%d/admin-rollback" % pid, json={"reason": "GIA tra ve nhap"}, headers=h),
        "hoan_khoan_cuoi": lambda: _chi_hoan(phieu, nguoi),
    }[nut]
    nhom, khach = await qd._q1("SELECT id FROM admission_quota_group"), await qd._q1("SELECT lead_id FROM admission_profile WHERE id = :p", p=pid)
    viec, diem = await _dung_luc_khoa_xong_o(monkeypatch, bam)
    giu = {
        "học vụ": await _thu_khoa("offering_academic_info", x["ai"]),
        "nhóm": await _thu_khoa("admission_quota_group", nhom),
        "khách": await _thu_khoa("lead", khach),
    }
    diem.di.set()
    r = await viec
    mong = {"học vụ": "bi_giu", "nhóm": "bi_giu" if vao else "trong", "khách": "bi_giu" if nut == "hoan_khoan_cuoi" else "trong"}
    assert giu == mong, "dòng đang giữ (ra, mong): %s" % ((giu, mong),)
    assert r is None or r.status_code == 200, r.text
    sau = {"cong_bo": "admitted", "chuyen_cho": "admitted", "rut": "withdrawn", "tra_ve_nhap": "draft", "hoan_khoan_cuoi": "withdrawn"}
    assert (await _ban(pid))[0] == sau.get(nut, "approved")


async def test_duyet_hang_loat_va_hoan_khoan_cuoi_cua_cung_khach_khong_cho_vong(client, hs, tk, monkeypatch):  # noqa: F811
    """Lô có hồ sơ NĂM TRƯỚC của khách X và hồ sơ năm nay của khách Y; cùng lúc hoàn khoản cuối cho hồ sơ năm nay của X. Hai hồ sơ năm nay ở hai
    ngành khác nhau, chỉ chung nhóm. Lô giữ dòng nhóm rồi chờ dòng khách X; bên hoàn tiền giữ dòng khách X. Bên hoàn tiền mà cũng xin dòng nhóm
    thì hai bên chờ vòng và một bên bị huỷ."""
    await _dam_bao_sts09()
    x, y, _ = await _nhom(hs, 9, co_em_giu=False)
    ql, nguoi = await tk("ql_u1"), hs["_danh_muc"]["nguoi"]
    nay, _ = await _em_da_nop(hs, EM_MOI, x)
    truoc = await _ho_so_nam_truoc(nay)
    khac = await _em_da_nop(hs, EM_NGANH_Y, y)
    phieu = await _phieu_hoan_cuoi(nay, nguoi)
    lo, diem = await _dung_luc_khoa_xong_o(monkeypatch, lambda: _duyet_lo(client, ql, *((p, v, False) for p, v in (truoc, khac))))
    hoan = asyncio.create_task(_chi_hoan(phieu, nguoi))
    do = await _cho_bi_chan_hoac_xong(hoan)
    diem.di.set()
    r, loi = await asyncio.gather(lo, hoan, return_exceptions=True)
    ra = r.status_code, r.json()["success_count"], r.json()["failed_ids"], loi, [(await _ban(p))[0] for p in (truoc[0], khac[0], nay)]
    assert ra == (200, 2, [], None, ["approved", "approved", "withdrawn"]), (ra, r.text)
    assert do == "xong", "bên hoàn tiền phải xong mà không chờ lô (%s)" % do
