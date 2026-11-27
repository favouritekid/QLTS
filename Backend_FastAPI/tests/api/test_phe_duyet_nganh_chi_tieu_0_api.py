# -*- coding: utf-8 -*-
"""N4 — ngành chỉ tiêu năm 0 ĐÓNG TUYỆT ĐỐI với nút "Phê duyệt" cũ (đơn + lô), kể cả Admin xin vượt.

Nguồn luật: ``logs-P5/cong-bo-ket-qua/gd2/QUYET-DINH-OWNER-H1-VA-N4-2026-11-20.md`` (owner 20-11, THẮNG hai bản phân tích N4)
+ vị trí chốt theo ``PHAN-TICH-N4-BO-SUNG-CODEX-2026-11-20.md`` (ngay sau nhánh chỉ tiêu trống, TRƯỚC khi cần
``lead.offering_id``). Tầng chủ sở hữu: ``admission_service._assert_quota_or_bypass`` (mọi lối Phê duyệt cũ đi qua);
vị từ "ngành đóng" MỘT nguồn: ``quota_occupancy_service.is_offering_closed``.

Mọi ca đi qua REQUEST THẬT (route đơn ``/approve``, route lô ``/bulk/approve``, ``/finalize``); kết cục đo bằng SQL ở KẾT
NỐI KHÁC (``qd._q`` / ``_ban`` / ``_da_dung`` mở phiên mới) — vết từ chối phải còn sau khi giao dịch Phê duyệt lùi. Mỗi ca
MỘT bất biến; ca đối chứng chỉ khác đúng điều kiện được canh.

* N4-2 — Admin xin vượt ở ngành 0 bị chặn (đơn, lô); câu hướng dẫn theo bảng chỉ tiêu năm (đã khoá / chưa khoá).
* N4-3 — hồ sơ ĐÃ được tính chỗ nhờ Quyết định hiệu lực vẫn bị chặn khi bấm Phê duyệt.
* Codex — hồ sơ có ``applied_rules.academic_info_id`` trỏ ngành 0 nhưng ``lead.offering_id`` đã mất vẫn bị chặn.
* N4-6 — Quản lý xin vượt ở ngành 0 ⇒ 400 (không còn 403); ngành chỉ tiêu dương vẫn 403; lô giữ HTTP 200 + lý do từng hồ sơ.
* N4-7 — Admin xin vượt bị chặn ⇒ ĐÚNG MỘT vết ``quota_bypass_denied_closed``; Phê duyệt thường ⇒ 0 vết xin vượt; ghi /
  commit vết hỏng ⇒ lỗi kỹ thuật (đơn 503, lô: mục báo lỗi kỹ thuật), hồ sơ giữ nguyên, không vết dở (Codex 22-11 lượt 2).
* N4-1 — ``/finalize`` giữ luật cũ: em đã chiếm chỗ hoàn tất nhập học, số chỗ đã dùng giữ nguyên; cơ chế Admin xin vượt cũ
  còn; cùng ngành ấy, hồ sơ MỚI xin Phê duyệt vẫn bị chặn.
* Đối chứng "trống ≠ 0" và "N4 không lan sang chỉ tiêu dương".
* R4-đơn (gộp main 563361c8, 23-11) — Phê duyệt ĐƠN đọc chỉ tiêu ô cổng DƯỚI khoá: phiên khác đổi chỉ tiêu chen giữa lần dò
  không khoá (F230) và lần đọc dưới khoá ⇒ chốt dùng giá trị MỚI (hai chiều: đóng ⇒ chặn; mở lại ⇒ duyệt).

N4-4 (ghi nhận Quyết định vào ngành 0 chỉ cảnh báo) KHÔNG đổi mã — canh bởi
``test_council_decision_canh_bao_chi_tieu_api.py::test_n9_vuot_chi_tieu_nganh_va_duong_xet_van_ghi_kem_canh_bao`` (Tier 5g).
"""
import pytest

from app import models
from app.database import AsyncSessionLocal
from app.services import admission_service as asv
from app.services import quota_occupancy_service as qos
from tests.api import test_council_decisions_api as qd
from tests.api.test_council_bulk_ngu_canh_chi_tieu_api import _nganh_khac
from tests.api.test_council_decision_hai_phien_api import (
    _da_dung,
    _dam_bao_sts09,
    _nop,
    _o_chi_tieu,
)
from tests.api.test_council_decision_khoa_cheo_api import _gan_nganh
from tests.api.test_council_decision_profile_gates_api import (  # noqa: F401 — fixture
    A,
    SACH,
    _ban,
    _co_qd,
    ad,
    hs,
    tk,
)

pytestmark = pytest.mark.integration

NAM = 2026
#: Lý do xin vượt hợp lệ (≥ 20 ký tự — lược đồ chặn lý do ngắn bằng 422 trước khi tới dịch vụ).
LY_DO_XIN_VUOT = "GIA Hiệu trưởng cho nhận thêm một em vào ngành đã đóng"
CAU_DONG = "Ngành đã đóng tuyển (chỉ tiêu 0)"
#: Owner 22-11 Q1 (phương án c) — câu NGUYÊN VĂN khi không ghi được vết từ chối bắt buộc (viết tay, không lấy hằng của lớp lỗi).
CAU_LOI_VET = "Không ghi được nhật ký từ chối — hồ sơ chưa đổi, vui lòng thử lại."


def _cau_mong_doi(bang_da_khoa):
    """Câu báo NGUYÊN VĂN (owner 20-11: N4-6 lý do; N4-2 hướng dẫn theo bảng chỉ tiêu năm). Viết tay ở đây — KHÔNG lấy
    hằng của dịch vụ — để test khoá chữ đã chốt."""
    if bang_da_khoa:
        huong_dan = (
            "Bảng chỉ tiêu năm %d đã khoá: muốn nhận thêm, Admin mở khoá bảng có ghi lý do, đặt chỉ tiêu ngành > 0, "
            "rồi khoá lại." % NAM
        )
    else:
        huong_dan = (
            "Bảng chỉ tiêu năm %d chưa khoá: muốn nhận thêm, Admin đặt lại chỉ tiêu ngành > 0 rồi khoá bảng." % NAM
        )
    return CAU_DONG + " — chặn Phê duyệt, kể cả khi Admin ghi lý do xin vượt chỉ tiêu. " + huong_dan


# ── công cụ ─────────────────────────────────────────────────────────────────────────────────────────────────────
async def _chi_tieu(o):
    return await qd._q1("SELECT annual_admission_quota FROM offering_academic_info WHERE id = :a", a=o["ai"])


async def _ho_so_nganh(hs, chi_tieu, nhan=SACH[0]):
    """Hồ sơ ``nhan`` "Đã nộp", lead → ngành của ô K (NV1 của ``SACH[0]``), chỉ tiêu năm của K = ``chi_tieu`` (None = trống).
    ``applied_rules`` của dữ liệu giả rỗng ⇒ ngữ cảnh chỉ tiêu dò theo ``lead.offering_id`` + năm. Trả (id hồ sơ, ô K)."""
    o = await _o_chi_tieu(hs, SACH[0], chi_tieu=chi_tieu)
    pid = hs[nhan][1]
    await _nop(pid)
    await _gan_nganh(pid, o["off"])
    assert await _chi_tieu(o) == chi_tieu, "tiền điều kiện: chỉ tiêu ô K chưa đặt được"
    assert (await _ban(pid))[0] == "submitted"
    return pid, o


async def _chiem_cho(pid, o, trang_thai="approved"):
    """Hồ sơ ``pid`` CHIẾM một chỗ ở ô K (trạng thái chiếm chỗ, lead → ngành của K) — dữ liệu giả, SQL."""
    await qd._sql("UPDATE admission_profile SET status = :s WHERE id = :p", s=trang_thai, p=pid)
    await _gan_nganh(pid, o["off"])


def _duyet(client, h, pid, ver, xin_vuot=False):
    body = {"version": ver}
    if xin_vuot:
        body.update(bypass_quota=True, bypass_reason=LY_DO_XIN_VUOT)
    return client.post(A + "/%d/approve" % pid, json=body, headers=h)


def _duyet_lo(client, h, *muc):
    """``muc`` = (id hồ sơ, version, xin_vuot) — mỗi mục mang cặp xin vượt RIÊNG (``BulkApproveItem``)."""
    items = []
    for pid, ver, xin_vuot in muc:
        item = {"profile_id": pid, "version": ver}
        if xin_vuot:
            item.update(bypass_quota=True, bypass_reason=LY_DO_XIN_VUOT)
        items.append(item)
    return client.post(A + "/bulk/approve", json={"items": items}, headers=h)


async def _vet_xin_vuot(pid):
    """Mọi vết liên quan xin vượt chỉ tiêu của hồ sơ (thành công lẫn bị từ chối), đọc ở KẾT NỐI KHÁC: [(action, người)]."""
    return [
        tuple(r)
        for r in await qd._q(
            "SELECT action, actor_user_id FROM entity_audit_log WHERE entity_type = 'AdmissionProfile' "
            "AND entity_id = :p AND action LIKE 'quota_bypass%' ORDER BY id",
            p=pid,
        )
    ]


async def _id_nguoi(ten):
    return await qd._q1('SELECT id FROM "user" WHERE username = :u', u="gia_e2_" + ten)


async def _dam_bao_sts11():
    """Trạng thái tư vấn đích của "Đã nhập học" (``sync_lead_from_admission``: enrolled → sts11) — seed Hội đồng không có;
    id + giai đoạn chép từ ``conftest.seed_lead_dependencies``."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            if await s.get(models.PipelineStage, "stg06") is None:
                s.add(models.PipelineStage(id="stg06", name="Da nhap hoc", order=1006, is_final_stage=True))
                await s.flush()
            if await s.get(models.ConsultationStatus, "sts11") is None:
                s.add(
                    models.ConsultationStatus(id="sts11", name="Da nhap hoc", color_code="#006600", stage_id="stg06")
                )


# ═══════════════════════════════ N4-2 — Admin xin vượt ở ngành 0 bị chặn ═══════════════════════════════════════
async def test_n4_2_admin_xin_vuot_nganh_0_bi_chan_don(client, hs, ad):  # noqa: F811
    await _dam_bao_sts09()  # thiếu chốt ⇒ Phê duyệt đi tới 200 thật (không dừng ở đồng bộ lead)
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted"


async def test_n4_2_admin_xin_vuot_nganh_0_bi_chan_lo(client, hs, ad):  # noqa: F811
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet_lo(client, ad, (pid, (await _ban(pid))[1], True))
    assert r.status_code == 200, r.text
    kq = r.json()
    assert (kq["success_count"], kq["failed_ids"]) == (0, [pid]), kq
    assert kq["errors"][str(pid)].startswith(CAU_DONG), kq
    assert (await _ban(pid))[0] == "submitted"


@pytest.mark.parametrize("bang", ["da_khoa", "nhap", "chua_co"])
async def test_n4_2_cau_bao_theo_bang_chi_tieu_nam(client, hs, ad, bang):  # noqa: F811
    # Đã khoá ⇒ hướng dẫn mở khoá có lý do, đặt > 0, khoá lại. Nháp / năm chưa có bảng ⇒ đặt lại chỉ tiêu, khoá bảng (KHÔNG
    # bảo mở một bảng chưa khoá). Chỉ tiêu đặt TRƯỚC khi khoá bảng (trigger luật B chặn sửa chỉ tiêu năm đã khoá).
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, 0)
    if bang == "da_khoa":
        await qd._sql(
            "INSERT INTO admission_quota_table (academic_year, status, locked_by_user_id, locked_at) "
            "VALUES (:n, 'locked', :u, now())",
            n=NAM,
            u=await _id_nguoi("admin"),
        )
    elif bang == "nhap":
        await qd._sql("INSERT INTO admission_quota_table (academic_year, status) VALUES (:n, 'draft')", n=NAM)
    trang_thai_bang = await qd._q("SELECT status FROM admission_quota_table WHERE academic_year = :n", n=NAM)
    assert [r[0] for r in trang_thai_bang] == {"da_khoa": ["locked"], "nhap": ["draft"], "chua_co": []}[bang]
    r = await _duyet(client, ad, pid, (await _ban(pid))[1])
    assert r.status_code == 400 and r.json()["detail"] == _cau_mong_doi(bang == "da_khoa"), r.text


# ═══════════════════════════════ N4-3 — đã được tính chỗ vẫn bị chặn ═══════════════════════════════════════════
async def test_n4_3_ho_so_da_tinh_cho_nho_quyet_dinh_van_bi_chan(client, hs, ad):  # noqa: F811
    # Em có Quyết định hiệu lực (Phần B) — được đếm là đã chiếm chỗ; là người DUY NHẤT của ô K. Luật cũ: không cộng thêm
    # chỗ ⇒ 0 + 0 ≤ 0 ⇒ CHO QUA. Owner N4-3: Phê duyệt vào ngành 0 VẪN chặn, kể cả hồ sơ đã được tính chỗ.
    await _dam_bao_sts09()
    pid = await _co_qd(client, ad, hs, SACH[0], trang_thai="submitted")
    o = await _o_chi_tieu(hs, SACH[0], chi_tieu=0)
    await _gan_nganh(pid, o["off"])
    async with AsyncSessionLocal() as db:
        assert await qos.has_effective_row(db, pid), "tiền điều kiện: em phải có Quyết định hiệu lực"
    assert await _da_dung(o) == 1, "tiền điều kiện: em là người duy nhất chiếm chỗ ô K"
    r = await _duyet(client, ad, pid, (await _ban(pid))[1])
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted" and await _da_dung(o) == 1


# ═══════════════════════════════ Codex — mất lead.offering_id vẫn bị chặn ═══════════════════════════════════════
@pytest.mark.parametrize("duong, xin_vuot", [("don", False), ("lo", False), ("don", True)])
async def test_n4_codex_mat_nganh_o_lead_van_bi_chan(client, hs, ad, duong, xin_vuot):  # noqa: F811
    # Ảnh chụp luật trỏ thẳng học vụ chỉ tiêu 0; ``lead.offering_id`` = NULL ⇒ phép đếm của luật cũ "bỏ qua" (return sớm).
    # Chốt đặt sau phép đếm sẽ lọt; chốt đúng chỗ (ngay sau nhánh chỉ tiêu trống) chặn mọi lối.
    await _dam_bao_sts09()
    o = await _o_chi_tieu(hs, SACH[0], chi_tieu=0)
    pid = hs[SACH[0]][1]
    await _nop(pid)
    await qd._sql(
        "UPDATE admission_profile SET applied_rules = jsonb_build_object('academic_info_id', CAST(:a AS integer)) "
        "WHERE id = :p",
        a=o["ai"],
        p=pid,
    )
    await qd._sql(
        "UPDATE lead SET offering_id = NULL WHERE id = (SELECT lead_id FROM admission_profile WHERE id = :p)", p=pid
    )
    assert await qd._q1(
        "SELECT l.offering_id IS NULL AND (p.applied_rules ->> 'academic_info_id')::int = :a "
        "FROM admission_profile p JOIN lead l ON l.id = p.lead_id WHERE p.id = :p",
        a=o["ai"],
        p=pid,
    ), "tiền điều kiện: ảnh chụp trỏ ô K, lead mất ngành"
    ver = (await _ban(pid))[1]
    if duong == "don":
        r = await _duyet(client, ad, pid, ver, xin_vuot=xin_vuot)
        assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    else:
        r = await _duyet_lo(client, ad, (pid, ver, xin_vuot))
        assert r.status_code == 200, r.text
        assert r.json()["failed_ids"] == [pid] and r.json()["errors"][str(pid)].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted"


# ═══════════════════════════════ N4-6 — mã lỗi theo đúng ca ngành 0 ═══════════════════════════════════════════
async def test_n4_6_quan_ly_xin_vuot_nganh_0_tra_400(client, hs, ad, tk):  # noqa: F811
    # Trước N4: Quản lý xin vượt ⇒ 403 "Chỉ Admin được phép ghi đè…". Owner N4-6: ngành 0 ⇒ 400, lý do ngành đóng.
    await _dam_bao_sts09()
    ql = await tk("ql_u1")
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet(client, ql, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted"


async def test_n4_6_quan_ly_xin_vuot_nganh_duong_van_403(client, hs, ad, tk):  # noqa: F811
    # Đối chứng: ngành chỉ tiêu 1 đã đầy (em khác chiếm chỗ) ⇒ Quản lý xin vượt VẪN 403 như cũ (N4 không lan sang > 0).
    await _dam_bao_sts09()
    ql = await tk("ql_u1")
    pid, o = await _ho_so_nganh(hs, 1)
    await _chiem_cho(hs[SACH[2]][1], o)
    assert await _da_dung(o) == 1, "tiền điều kiện: ô K đã đầy"
    r = await _duyet(client, ql, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 403, r.text
    assert (await _ban(pid))[0] == "submitted"


async def test_n4_6_lo_tra_200_ly_do_tung_ho_so(client, hs, ad):  # noqa: F811
    # Lô hai mục: p ở ngành 0, q ở ngành khác còn chỗ ⇒ HTTP 200 (hợp đồng lô), p bị chặn với ĐÚNG câu ngành đóng, q vẫn duyệt.
    await _dam_bao_sts09()
    p, o = await _ho_so_nganh(hs, 0)
    q = hs[SACH[2]][1]
    off2, ai2 = await _nganh_khac(o["off"])
    await qd._sql("UPDATE offering_academic_info SET annual_admission_quota = 5 WHERE id = :a", a=ai2)
    await _nop(q)
    await _gan_nganh(q, off2)
    r = await _duyet_lo(client, ad, (p, (await _ban(p))[1], False), (q, (await _ban(q))[1], False))
    assert r.status_code == 200, r.text
    kq = r.json()
    assert (kq["success_count"], kq["failed_ids"]) == (1, [p]), kq
    assert kq["errors"][str(p)] == _cau_mong_doi(False), kq
    assert ((await _ban(p))[0], (await _ban(q))[0]) == ("submitted", "approved")


# ═══════════════════════════════ N4-7 — vết lần xin vượt bị chặn ═══════════════════════════════════════════════
async def test_n4_7_admin_xin_vuot_bi_chan_ghi_dung_mot_vet(client, hs, ad):  # noqa: F811
    # Giao dịch Phê duyệt LÙI (400) — vết phải ở phiên riêng; đọc ở kết nối khác thấy ĐÚNG MỘT vết, đúng mã, đúng người.
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1], xin_vuot=True)
    # Codex 22-11 lượt 2 (A-P3 c): lỗi NGHIỆP VỤ đúng mã — không phải lỗi kỹ thuật cùng mã HTTP.
    assert r.status_code == 400 and r.json()["error_code"] == "BUSINESS_RULE_VIOLATION", r.text
    assert await _vet_xin_vuot(pid) == [("quota_bypass_denied_closed", await _id_nguoi("admin"))]
    assert (await _ban(pid))[0] == "submitted"


def _hong_vet(monkeypatch, kieu):
    """Làm HỎNG phiên ghi vết ``quota_bypass_denied_closed`` (chỉ vết ấy): ``kieu`` = "ghi" ⇒ lệnh ghi ném lỗi; "commit" ⇒
    ghi xong nhưng commit của PHIÊN VẾT ném lỗi (dòng đã thêm vào phiên mà không commit được). Chỉ trong test."""
    from app.services import audit_service

    goc = audit_service.log_audit

    async def boc(db, *a, **kw):
        if kw.get("action") != "quota_bypass_denied_closed":
            return await goc(db, *a, **kw)
        if kieu == "ghi":
            raise RuntimeError("GIA lỗi ghi vết (test)")
        kq = await goc(db, *a, **kw)

        async def commit_hong():
            raise RuntimeError("GIA lỗi commit vết (test)")

        db.commit = commit_hong
        return kq

    monkeypatch.setattr(audit_service, "log_audit", boc)


@pytest.mark.parametrize("loi", ["ghi", "commit"])
@pytest.mark.parametrize("duong", ["don", "lo"])
async def test_n4_7_loi_ghi_vet_bat_buoc_thi_bao_loi_ky_thuat_ho_so_giu_nguyen(  # noqa: F811
    client, hs, ad, monkeypatch, duong, loi
):
    # Codex 22-11 lượt 2 (A-P2 / A-P3 a) + owner 22-11 Q1 (phương án c): vết N4-7 BẮT BUỘC ⇒ ghi / commit vết hỏng thì KHÔNG
    # trả lỗi nghiệp vụ "ngành đóng" như thể vết đã có. Đơn: 503 mã riêng ``AUDIT_TRAIL_UNAVAILABLE`` + câu riêng; lô: HTTP 200
    # theo hợp đồng lô, mục ấy báo ĐÚNG câu riêng (không phải "Unexpected error"). Cả hai: hồ sơ giữ nguyên, không vết dở.
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, 0)
    ver = (await _ban(pid))[1]
    _hong_vet(monkeypatch, loi)
    if duong == "don":
        r = await _duyet(client, ad, pid, ver, xin_vuot=True)
        assert (r.status_code, r.json().get("error_code"), r.json().get("detail")) == (
            503,
            "AUDIT_TRAIL_UNAVAILABLE",
            CAU_LOI_VET,
        ), r.text
    else:
        r = await _duyet_lo(client, ad, (pid, ver, True))
        assert r.status_code == 200, r.text
        kq = r.json()
        assert kq["failed_ids"] == [pid] and kq["errors"][str(pid)] == CAU_LOI_VET, kq
    monkeypatch.undo()
    assert (await _ban(pid))[0] == "submitted"
    assert await _vet_xin_vuot(pid) == []


async def test_n4_7_phe_duyet_thuong_khong_ghi_vet_xin_vuot(client, hs, ad):  # noqa: F811
    # Bấm Phê duyệt THÔNG THƯỜNG (không xin vượt) ở ngành 0: vẫn báo ngành đóng nhưng KHÔNG ghi nhầm thành một lần xin vượt.
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1])
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert await _vet_xin_vuot(pid) == []


async def test_n4_7_lo_moi_muc_xin_vuot_mot_vet(client, hs, ad):  # noqa: F811
    # Lô, cùng ngành 0: p xin vượt ⇒ một vết; q không xin vượt ⇒ không vết. Cặp xin vượt lấy theo TỪNG mục.
    await _dam_bao_sts09()
    p, o = await _ho_so_nganh(hs, 0)
    q = hs[SACH[2]][1]
    await _nop(q)
    await _gan_nganh(q, o["off"])
    r = await _duyet_lo(client, ad, (p, (await _ban(p))[1], True), (q, (await _ban(q))[1], False))
    assert r.status_code == 200 and sorted(r.json()["failed_ids"]) == sorted([p, q]), r.text
    admin = await _id_nguoi("admin")
    assert (await _vet_xin_vuot(p), await _vet_xin_vuot(q)) == ([("quota_bypass_denied_closed", admin)], [])


async def test_n4_7_quan_ly_xin_vuot_nganh_0_ghi_mot_vet(client, hs, ad, tk):  # noqa: F811
    # Giữ hợp đồng sẵn có "mọi lần xin vượt bị từ chối đều để lại vết" (trước N4 ca này ghi ``quota_bypass_denied_role``):
    # nay ngành đóng chặn TRƯỚC kiểm vai ⇒ một vết ``quota_bypass_denied_closed``. [Chờ owner xác nhận — câu hỏi Q2 pha 1.]
    await _dam_bao_sts09()
    ql = await tk("ql_u1")
    pid, _ = await _ho_so_nganh(hs, 0)
    r = await _duyet(client, ql, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 400, r.text
    assert await _vet_xin_vuot(pid) == [("quota_bypass_denied_closed", await _id_nguoi("ql_u1"))]


# ═══════════════════════════════ N4-1 — /finalize giữ luật cũ ═══════════════════════════════════════════════════
async def test_n4_1_hoan_tat_nhap_hoc_em_duy_nhat_giu_luat_cu(client, hs, ad):  # noqa: F811
    # Em đã được nhận (chiếm chỗ) rồi ngành mới đóng: hoàn tất nhập học theo luật cũ, số chỗ đã dùng 1 → 1 (owner N4-1, N4-3).
    await _dam_bao_sts11()
    pid, o = await _ho_so_nganh(hs, 0)
    await _chiem_cho(pid, o, trang_thai="confirmed")
    assert await _da_dung(o) == 1, "tiền điều kiện: em là người duy nhất chiếm chỗ ô K"
    r = await client.post(A + "/%d/finalize" % pid, json={"version": (await _ban(pid))[1]}, headers=ad)
    assert r.status_code == 200, r.text
    assert ((await _ban(pid))[0], await _da_dung(o)) == ("enrolled", 1)


async def test_n4_1_hoan_tat_nhap_hoc_admin_xin_vuot_theo_co_che_cu(client, hs, ad):  # noqa: F811
    # Ngành 0 có HAI em chiếm chỗ ⇒ hoàn tất cho một em là "vượt" theo luật cũ; Admin ghi lý do xin vượt VẪN qua (cơ chế hiện
    # hành giữ cho /finalize — owner N4-1), có vết ``quota_bypassed``; số chỗ đã dùng 2 → 2.
    await _dam_bao_sts11()
    pid, o = await _ho_so_nganh(hs, 0)
    await _chiem_cho(pid, o, trang_thai="confirmed")
    await _chiem_cho(hs[SACH[2]][1], o)
    assert await _da_dung(o) == 2, "tiền điều kiện: hai em chiếm chỗ ô K"
    r = await client.post(
        A + "/%d/finalize" % pid,
        json={"version": (await _ban(pid))[1], "bypass_quota": True, "bypass_reason": LY_DO_XIN_VUOT},
        headers=ad,
    )
    assert r.status_code == 200, r.text
    assert ((await _ban(pid))[0], await _da_dung(o)) == ("enrolled", 2)
    assert await _vet_xin_vuot(pid) == [("quota_bypassed", await _id_nguoi("admin"))]


async def test_n4_1_cung_nganh_da_dong_ho_so_moi_xin_vuot_bi_chan(client, hs, ad):  # noqa: F811
    # Cùng ngành đã đóng có một em đã chiếm chỗ: hồ sơ MỚI, Admin xin vượt ⇒ bị chặn (owner N4-1 "test thêm"). Ca này khác
    # N4-2 đơn ở chỗ ngành CÓ người dùng chỗ (chốt không được phụ thuộc "chưa ai dùng").
    await _dam_bao_sts09()
    pid, o = await _ho_so_nganh(hs, 0)
    await _chiem_cho(hs[SACH[2]][1], o, trang_thai="confirmed")
    assert await _da_dung(o) == 1, "tiền điều kiện: ô K đã có một em chiếm chỗ"
    r = await _duyet(client, ad, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted" and await _da_dung(o) == 1


# ═══════════════════════════════ đối chứng / ca biên ═════════════════════════════════════════════════════════════
async def test_n4_chi_tieu_trong_van_khong_gioi_han(client, hs, ad):  # noqa: F811
    # Trống ≠ 0: chỉ tiêu NULL ⇒ nút cũ vẫn hiểu là không giới hạn (owner giữ) — Phê duyệt thường qua.
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, None)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1])
    assert r.status_code == 200, r.text
    assert (await _ban(pid))[0] == "approved"


async def test_n4_doi_chung_admin_xin_vuot_nganh_duong_van_qua(client, hs, ad):  # noqa: F811
    # N4 không lan sang chỉ tiêu dương: ngành 1 đã đầy, Admin ghi lý do xin vượt ⇒ vẫn duyệt được, có vết ``quota_bypassed``.
    await _dam_bao_sts09()
    pid, o = await _ho_so_nganh(hs, 1)
    await _chiem_cho(hs[SACH[2]][1], o)
    assert await _da_dung(o) == 1, "tiền điều kiện: ô K đã đầy"
    r = await _duyet(client, ad, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 200, r.text
    assert (await _ban(pid))[0] == "approved"
    assert await _vet_xin_vuot(pid) == [("quota_bypassed", await _id_nguoi("admin"))]


async def test_n4_chi_tieu_am_coi_nhu_dong(client, hs, ad):  # noqa: F811
    # Chỉ tiêu âm chỉ có qua SQL tay (cột không có CHECK ≥ 0). Coi như ngành đóng: Admin xin vượt vẫn bị chặn.
    # [Chờ owner xác nhận — câu hỏi Q3 pha 1.]
    await _dam_bao_sts09()
    pid, _ = await _ho_so_nganh(hs, -1)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1], xin_vuot=True)
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted"


# ═══════════════════════════════ R4-đơn — Phê duyệt ĐƠN đọc chỉ tiêu DƯỚI khoá ═════════════════════════════════════
# Gộp main 563361c8 (23-11, ``gd2/n4/BAN-GIAO-N4-R4-DON-2026-11-23.md``): từ F230, ``approve_profile`` dò ô cổng KHÔNG khoá
# (``_resolve_quota_context(lock=False)``) rồi mới khoá ô MỘT lần (``lock_quota_for_profiles``); chốt ngành đóng N4 + trần ADM-026
# đọc lại ô cổng DƯỚI khoá (``_resolve_quota_context(lock=True)`` trong ``_assert_quota_or_bypass``). Đối tượng của lần dò còn
# trong identity map của phiên ⇒ câu khoá thiếu ``populate_existing`` trả lại giá trị ĐỌC TRƯỚC khoá. Khuôn theo R4 của nhánh lô
# (``test_council_bulk_ngu_canh_chi_tieu_api.py::test_r4_dong_nganh_giua_do_va_khoa_khong_duyet_theo_tran_cu`` — chỉ canh nhánh
# ``probed_context``): phiên khác đổi chỉ tiêu (commit) CHEN ở lần gọi ĐẦU ``qos.lock_quota_cells`` — sau lần dò, trước lần đọc dưới
# khoá; giữ tham chiếu MẠNH tới mọi ô cổng ``_resolve_quota_context`` trả (như R4 lô — không dựa vào biến cục bộ của mã). Mỗi ca MỘT
# bất biến: đọc dưới khoá thấy giá trị MỚI (ca đóng ngành ⇒ chặn; ca đối chứng mở lại ⇒ duyệt theo giá trị mới).
async def _r4_don(client, hs, ad, monkeypatch, truoc, sau):  # noqa: F811
    """Phê duyệt đơn (không xin vượt) hồ sơ ở ô K chỉ tiêu ``truoc``; phiên khác đặt chỉ tiêu ``sau`` (commit) ở lần gọi ĐẦU
    ``qos.lock_quota_cells``. Trả (phản hồi, id hồ sơ, ô K, nhật ký [("doc", có khoá, id ô, chỉ tiêu) | ("chen", sau)])."""
    await _dam_bao_sts09()
    pid, o = await _ho_so_nganh(hs, truoc)
    nhat_ky, giu = [], []
    goc_doc = asv._resolve_quota_context
    goc_khoa = qos.lock_quota_cells

    async def doc(db, profile, *a, **kw):
        kq = await goc_doc(db, profile, *a, **kw)
        if kq[0] is not None:
            giu.append(kq[0])
            nhat_ky.append(("doc", bool(kw.get("lock", True)), kq[0].id, kq[1]))
        return kq

    async def khoa(*a, **kw):
        if not any(m[0] == "chen" for m in nhat_ky):
            await qd._sql(
                "UPDATE offering_academic_info SET annual_admission_quota = :q WHERE id = :a", q=sau, a=o["ai"]
            )
            nhat_ky.append(("chen", sau))
        return await goc_khoa(*a, **kw)

    monkeypatch.setattr(asv, "_resolve_quota_context", doc)
    monkeypatch.setattr(qos, "lock_quota_cells", khoa)
    r = await _duyet(client, ad, pid, (await _ban(pid))[1])
    return r, pid, o, nhat_ky


def _chi_tieu_doc_duoi_khoa(nhat_ky, o, truoc):
    """Phép đo hợp lệ: dò ô K KHÔNG khoá (thấy ``truoc``) → chen đúng một lần → đọc ô K DƯỚI khoá. Trả chỉ tiêu đọc dưới khoá."""
    chen = [i for i, m in enumerate(nhat_ky) if m[0] == "chen"]
    assert len(chen) == 1, ("phép đo không hợp lệ: phải chen đúng một lần", nhat_ky)
    assert ("doc", False, o["ai"], truoc) in nhat_ky[: chen[0]], (
        "phép đo không hợp lệ: Phê duyệt đơn phải dò ô K KHÔNG khoá (thấy chỉ tiêu cũ) TRƯỚC lần khoá ô",
        nhat_ky,
    )
    duoi_khoa = [m for m in nhat_ky[chen[0] + 1 :] if m[0] == "doc" and m[1] and m[2] == o["ai"]]
    assert duoi_khoa, ("phép đo không hợp lệ: không có lần đọc ô K DƯỚI khoá sau lúc chen", nhat_ky)
    return duoi_khoa[0][3]


async def test_r4_don_dong_nganh_giua_do_va_khoa_bi_chan(client, hs, ad, monkeypatch):  # noqa: F811
    # Chỉ tiêu 10 lúc dò → phiên khác đóng ngành (0) trước khi khoá ⇒ đọc dưới khoá thấy 0 ⇒ chốt N4 chặn, hồ sơ giữ "Đã nộp".
    # Câu khoá thiếu ``populate_existing`` ⇒ đọc lại 10 (giá trị lần dò) ⇒ duyệt vào ngành đã đóng.
    r, pid, o, nhat_ky = await _r4_don(client, hs, ad, monkeypatch, 10, 0)
    assert _chi_tieu_doc_duoi_khoa(nhat_ky, o, 10) == 0, (
        "Phê duyệt đơn phải thấy chỉ tiêu MỚI khi đọc dưới khoá (0), không phải giá trị lần dò trước khoá (10)",
        nhat_ky,
    )
    assert r.status_code == 400 and r.json()["detail"].startswith(CAU_DONG), r.text
    assert (await _ban(pid))[0] == "submitted"


async def test_r4_don_mo_lai_nganh_giua_do_va_khoa_duyet_theo_chi_tieu_moi(client, hs, ad, monkeypatch):  # noqa: F811
    # Đối chứng chiều ngược: chỉ tiêu 0 lúc dò → phiên khác mở lại (10) trước khi khoá ⇒ đọc dưới khoá thấy 10 ⇒ duyệt được (không
    # bị "ngành đóng" theo giá trị cũ). Câu khoá thiếu ``populate_existing`` ⇒ đọc lại 0 ⇒ 400 "ngành đóng".
    r, pid, o, nhat_ky = await _r4_don(client, hs, ad, monkeypatch, 0, 10)
    assert _chi_tieu_doc_duoi_khoa(nhat_ky, o, 0) == 10, (
        "Phê duyệt đơn phải thấy chỉ tiêu MỚI khi đọc dưới khoá (10), không phải giá trị lần dò trước khoá (0)",
        nhat_ky,
    )
    assert r.status_code == 200, r.text
    assert (await _ban(pid))[0] == "approved"


# ═══════════════════════════════ E4 (diễn tập 26-11) — lô Phê duyệt liệt kê hồ sơ lỗi + lý do ═════════════════════════════
async def test_e4_lo_liet_ke_ho_so_loi_kem_ly_do_giong_duyet_don(client, hs, ad):  # noqa: F811
    """Lô ba mục — p ở ngành chỉ tiêu 0, q ở ngành còn chỗ, một id KHÔNG tồn tại ⇒ ``failed_items`` liệt kê ĐÚNG hai hồ sơ lỗi
    theo thứ tự xử lý (id tăng dần), mỗi mục một câu lý do = ``errors[id]``; câu của p = ĐÚNG câu Phê duyệt ĐƠN trả cho p.
    Hồ sơ không có ⇒ câu "không tìm thấy" (cùng câu với hồ sơ không được xem — không lộ tồn tại)."""
    await _dam_bao_sts09()
    p, o = await _ho_so_nganh(hs, 0)
    q = hs[SACH[2]][1]
    off2, ai2 = await _nganh_khac(o["off"])
    await qd._sql("UPDATE offering_academic_info SET annual_admission_quota = 5 WHERE id = :a", a=ai2)
    await _nop(q)
    await _gan_nganh(q, off2)
    khong_co = int(await qd._q1("SELECT COALESCE(MAX(id), 0) + 100000 FROM admission_profile"))
    r = await _duyet_lo(
        client, ad, (p, (await _ban(p))[1], False), (q, (await _ban(q))[1], False), (khong_co, 1, False)
    )
    assert r.status_code == 200, r.text
    kq = r.json()
    assert kq["success_count"] == 1, kq
    assert [m["profile_id"] for m in kq["failed_items"]] == sorted([p, khong_co]), kq
    ly_do = {m["profile_id"]: m["reason"] for m in kq["failed_items"]}
    assert ly_do == {int(k): v for k, v in kq["errors"].items()}, kq
    assert ly_do[p] == _cau_mong_doi(False), kq
    don = await _duyet(client, ad, p, (await _ban(p))[1])
    assert don.status_code == 400 and don.json()["detail"] == ly_do[p], (don.text, ly_do[p])


def test_e4_failed_items_dung_tu_failed_ids_va_errors_moi_ho_so_mot_lan():
    """``failed_items`` (một nguồn cho ba lô: duyệt / từ chối / phân công) giữ thứ tự ``failed_ids``, mỗi hồ sơ MỘT lần, lý do
    = ``errors[id]``; JSON giữ ``profile_id`` là SỐ (khác khoá chuỗi của ``errors``)."""
    from app.schemas import BulkActionResponse

    kq = BulkActionResponse(success_count=0, failed_count=3, failed_ids=[7, 3, 7], errors={7: "a", 3: "b"}, message="x")
    assert kq.model_dump(mode="json")["failed_items"] == [
        {"profile_id": 7, "reason": "a"},
        {"profile_id": 3, "reason": "b"},
    ]


# ═══════════════════ R2 nhóm 5 (bảng câu chữ owner duyệt 26-11) — câu tiếng Việt của ba lô ═══════════════════
#: Câu owner duyệt — gõ TAY (không lấy hằng của dịch vụ).
CAU_KHONG_TIM_THAY = "Không tìm thấy hồ sơ"
CAU_SAI_TRANG_THAI = "Trạng thái hiện tại của hồ sơ không cho phép thao tác này."


async def _hai_muc_loi(hs):
    """Hồ sơ ``SACH[1]`` ở trạng thái CUỐI (``enrolled`` — không duyệt / từ chối được) + một id không tồn tại."""
    sai = hs[SACH[1]][1]
    await qd._sql("UPDATE admission_profile SET status = 'enrolled' WHERE id = :p", p=sai)
    khong_co = int(await qd._q1("SELECT COALESCE(MAX(id), 0) + 100000 FROM admission_profile"))
    return sai, khong_co


async def test_r2_lo_phe_duyet_cau_tong_ket_va_ly_do_tieng_viet(client, hs, ad):  # noqa: F811
    sai, khong_co = await _hai_muc_loi(hs)
    r = await _duyet_lo(client, ad, (sai, (await _ban(sai))[1], False), (khong_co, 1, False))
    assert r.status_code == 200, r.text
    kq = r.json()
    assert kq["message"] == "Đã phê duyệt 0/2 hồ sơ", kq
    assert {m["profile_id"]: m["reason"] for m in kq["failed_items"]} == {
        sai: CAU_SAI_TRANG_THAI,
        khong_co: CAU_KHONG_TIM_THAY,
    }, kq


async def test_r2_lo_tu_choi_cau_tong_ket_va_ly_do_tieng_viet(client, hs, ad):  # noqa: F811
    sai, khong_co = await _hai_muc_loi(hs)
    r = await client.post(
        A + "/bulk/reject",
        json={
            "items": [{"profile_id": sai, "version": (await _ban(sai))[1]}, {"profile_id": khong_co, "version": 1}],
            "reason": "GIA lý do từ chối hàng loạt R2",
        },
        headers=ad,
    )
    assert r.status_code == 200, r.text
    kq = r.json()
    assert kq["message"] == "Đã từ chối 0/2 hồ sơ", kq
    assert {m["profile_id"]: m["reason"] for m in kq["failed_items"]} == {
        sai: CAU_SAI_TRANG_THAI,
        khong_co: CAU_KHONG_TIM_THAY,
    }, kq


def test_r2_hang_cau_chu_ba_lo_dung_nguyen_van_owner_duyet():
    """Các câu lô (5.1–5.3 + câu mục lỗi) — nguyên văn; câu phân công hồ sơ (5.3, R13) và lỗi ngoài dự kiến chỉ khoá ở đây + test
    ``test_admission_bulk_error_mapping`` (lô phân công cần dựng cán bộ cùng đơn vị — không có trong dữ liệu Hội đồng)."""
    assert asv.BULK_APPROVE_SUMMARY_TEMPLATE.format(n=1, m=3) == "Đã phê duyệt 1/3 hồ sơ"
    assert asv.BULK_REJECT_SUMMARY_TEMPLATE.format(n=0, m=2) == "Đã từ chối 0/2 hồ sơ"
    assert asv.BULK_ASSIGN_SUMMARY_TEMPLATE.format(n=2, m=5) == "Đã phân công 2/5 hồ sơ cho cán bộ"  # R13
    assert asv.BULK_PROFILE_NOT_FOUND == CAU_KHONG_TIM_THAY
    assert asv.BULK_INVALID_TRANSITION == CAU_SAI_TRANG_THAI
    assert asv.BULK_UNEXPECTED_ERROR_TEMPLATE.format(ref="abc123") == (
        "Lỗi không mong đợi (mã tham chiếu: abc123). Báo quản trị hệ thống."
    )


def test_r2_ba_lo_khong_con_cau_tieng_anh_va_lo_giao_dung_hang():
    """Dây nối (AST): thân ba hàm lô không còn chuỗi "Profile not found" / "of … profiles" và không đưa ``str(ValueError)`` của máy
    trạng thái ra mục lỗi; lô phân công dùng hằng câu tổng kết."""
    import ast
    import inspect
    import textwrap

    for ten in ("bulk_approve", "bulk_reject", "bulk_assign"):
        cay = ast.parse(textwrap.dedent(inspect.getsource(getattr(asv, ten))))
        chuoi = [n.value for n in ast.walk(cay) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not [c for c in chuoi if "Profile not found" in c], ten
        # Câu tổng kết cũ là f-chuỗi "Approved {n} of {m} profiles" — không còn f-chuỗi nào mang chữ " profiles".
        f_chuoi = [ast.unparse(n) for n in ast.walk(cay) if isinstance(n, ast.JoinedStr)]
        assert not [f for f in f_chuoi if " profiles" in f], (ten, f_chuoi)
        ten_dung = {n.id for n in ast.walk(cay) if isinstance(n, ast.Name)}
        assert "BULK_PROFILE_NOT_FOUND" in ten_dung, ten
    nguon_giao = inspect.getsource(asv.bulk_assign)
    assert "BULK_ASSIGN_SUMMARY_TEMPLATE.format(" in nguon_giao
    # R13 (owner 26-11): lô phân công dùng chữ "phân công", không còn "giao".
    assert "Đã giao" not in nguon_giao and "giao" not in asv.BULK_ASSIGN_SUMMARY_TEMPLATE


# ═══════════════ G12 (kiểm ngược 27-11) — lô: hồ sơ KHÔNG được xem ≡ hồ sơ KHÔNG có (IDOR, không lộ tồn tại) ═══════════════
#: Tên đơn vị của hồ sơ bị giấu (``tests.fixtures.hoi_dong_seed.danh_muc`` — ``d["u2"]``) — gõ TAY, không được lọt vào thân.
TEN_DON_VI_AN = "Đơn vị giả 2"


async def test_g12_lo_quan_ly_ho_so_don_vi_khac_giong_het_ho_so_khong_co(client, hs, tk):  # noqa: F811
    """Quản lý đơn vị u1 chạy lô Phê duyệt VÀ lô Từ chối trên (hồ sơ ``don_vi_khac`` của đơn vị u2 — "Đã nộp", phiên bản đúng) +
    (một id không tồn tại, CÙNG phiên bản gửi lên) ⇒ hai mục lỗi GIỐNG HỆT nhau: cùng câu "Không tìm thấy hồ sơ", không lộ trạng
    thái / phiên bản / đơn vị của hồ sơ bị giấu ở bất cứ đâu trong thân; hồ sơ bị giấu không bị ghi gì."""
    ql = await tk("ql_u1")
    an = hs["don_vi_khac"][1]
    await _nop(an)
    trang_thai, phien_ban = await _ban(an)
    assert trang_thai == "submitted", "tiền đề: hồ sơ bị giấu duyệt / từ chối được nếu người gọi được xem"
    truoc = await qd._q("SELECT status, version, updated_at FROM admission_profile WHERE id = :p", p=an)
    khong_co = int(await qd._q1("SELECT COALESCE(MAX(id), 0) + 100000 FROM admission_profile"))
    muc = [{"profile_id": an, "version": phien_ban}, {"profile_id": khong_co, "version": phien_ban}]
    for duong, than in (
        ("/bulk/approve", {"items": muc}),
        ("/bulk/reject", {"items": muc, "reason": "GIA lý do từ chối kiểm IDOR G12"}),
    ):
        r = await client.post(A + duong, json=than, headers=ql)
        assert r.status_code == 200, (duong, r.text)
        kq = r.json()
        assert (kq["success_count"], kq["failed_count"]) == (0, 2), (duong, kq)
        assert sorted(kq["failed_ids"]) == sorted([an, khong_co]), (duong, kq)
        assert {m["profile_id"]: m["reason"] for m in kq["failed_items"]} == {
            an: "Không tìm thấy hồ sơ",
            khong_co: "Không tìm thấy hồ sơ",
        }, (duong, kq)
        assert kq["errors"] == {str(an): "Không tìm thấy hồ sơ", str(khong_co): "Không tìm thấy hồ sơ"}, (duong, kq)
        # Hai mục chỉ khác nhau ở id: bỏ id đi thì y hệt.
        assert [{k: v for k, v in m.items() if k != "profile_id"} for m in kq["failed_items"]] == [
            {"reason": "Không tìm thấy hồ sơ"}
        ] * 2, (duong, kq)
        for lo in ("submitted", TEN_DON_VI_AN):
            assert lo not in r.text, (duong, lo, r.text)
    assert await qd._q("SELECT status, version, updated_at FROM admission_profile WHERE id = :p", p=an) == truoc


# ═══════════ R22 (Codex T7) — lô KIỂM QUYỀN TRƯỚC KHI KHOÁ: hồ sơ không được xem không bị khoá dòng (≡ id không có) ═══════════
import contextlib as _ctx
import re as _re

_MAU_KHOA = _re.compile(r"\bFOR\s+(NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(KEY\s+)?SHARE\b", _re.I)
_MAU_BANG_HO_SO = _re.compile(r"\bFROM\s+(admission_profile|lead)\b", _re.I)


@_ctx.contextmanager
def _bat_cau_sql():
    """Ghi (câu, tham số) của MỌI câu SQL gửi xuống CSDL trong khối (mọi engine đồng bộ — gồm engine nền của AsyncEngine)."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    cau = []

    def _nghe(conn, cursor, statement, parameters, context, executemany):
        cau.append((statement, parameters))

    event.listen(Engine, "before_cursor_execute", _nghe)
    try:
        yield cau
    finally:
        event.remove(Engine, "before_cursor_execute", _nghe)


def _phang(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _phang(v)
    elif isinstance(x, (list, tuple, set)):
        for v in x:
            yield from _phang(v)
    else:
        yield x


def _cau_khoa_ho_so(cau, pid: int):
    """Câu KHOÁ dòng (FOR UPDATE / FOR NO KEY UPDATE / FOR SHARE / FOR KEY SHARE) trên bảng hồ sơ / lead có ``pid`` trong tham số."""
    return [s for s, prm in cau if _MAU_KHOA.search(s) and _MAU_BANG_HO_SO.search(s) and pid in set(_phang(prm))]


async def _bo_ba_kiem_khoa(hs):
    """(hồ sơ ĐƯỢC xem của u1 — đối chứng, hồ sơ đơn vị u2 bị giấu, id không có) — cả hai hồ sơ "Đã nộp"."""
    await _dam_bao_sts09()
    thay, an = hs[SACH[2]][1], hs["don_vi_khac"][1]
    await _nop(thay)
    await _nop(an)
    khong_co = int(await qd._q1("SELECT COALESCE(MAX(id), 0) + 100000 FROM admission_profile"))
    return thay, an, khong_co


async def test_t7_lo_phe_duyet_khong_khoa_ho_so_khong_duoc_xem(client, hs, tk):  # noqa: F811
    ql = await tk("ql_u1")
    thay, an, khong_co = await _bo_ba_kiem_khoa(hs)
    muc = [{"profile_id": i, "version": (await _ban(i))[1] if i != khong_co else 1} for i in (thay, an, khong_co)]
    with _bat_cau_sql() as cau:
        r = await client.post(A + "/bulk/approve", json={"items": muc}, headers=ql)
    assert r.status_code == 200, r.text
    assert _cau_khoa_ho_so(cau, thay), "phép đo rỗng: hồ sơ ĐƯỢC xem phải bị khoá"
    assert _cau_khoa_ho_so(cau, an) == [] and _cau_khoa_ho_so(cau, khong_co) == [], _cau_khoa_ho_so(cau, an)


async def test_t7_lo_tu_choi_khong_khoa_ho_so_khong_duoc_xem(client, hs, tk):  # noqa: F811
    ql = await tk("ql_u1")
    thay, an, khong_co = await _bo_ba_kiem_khoa(hs)
    muc = [{"profile_id": i, "version": (await _ban(i))[1] if i != khong_co else 1} for i in (thay, an, khong_co)]
    with _bat_cau_sql() as cau:
        r = await client.post(
            A + "/bulk/reject", json={"items": muc, "reason": "GIA lý do từ chối kiểm khoá T7"}, headers=ql
        )
    assert r.status_code == 200, r.text
    assert _cau_khoa_ho_so(cau, thay), "phép đo rỗng: hồ sơ ĐƯỢC xem phải bị khoá"
    assert _cau_khoa_ho_so(cau, an) == [] and _cau_khoa_ho_so(cau, khong_co) == [], _cau_khoa_ho_so(cau, an)


async def test_t7_lo_phan_cong_khong_khoa_lead_cua_ho_so_khong_duoc_xem(client, hs, tk):  # noqa: F811
    ql = await tk("ql_u1")
    await tk("can_bo")  # cán bộ đơn vị u1 — người nhận phân công
    can_bo_id = int(await qd._q1('SELECT id FROM "user" WHERE username = :u', u="gia_e2_can_bo"))
    thay, an, khong_co = await _bo_ba_kiem_khoa(hs)
    with _bat_cau_sql() as cau:
        r = await client.post(
            A + "/bulk/assign", json={"profile_ids": [thay, an, khong_co], "officer_id": can_bo_id}, headers=ql
        )
    assert r.status_code == 200, r.text
    assert {m["profile_id"]: m["reason"] for m in r.json()["failed_items"]} == {
        an: "Không tìm thấy hồ sơ",
        khong_co: "Không tìm thấy hồ sơ",
    }, r.text
    assert _cau_khoa_ho_so(cau, thay), "phép đo rỗng: lead của hồ sơ ĐƯỢC xem phải bị khoá"
    assert _cau_khoa_ho_so(cau, an) == [] and _cau_khoa_ho_so(cau, khong_co) == [], _cau_khoa_ho_so(cau, an)



# ═══════════ R32 / W4 (Codex 27-11) — lô đọc LẠI vai / đơn vị người gọi DƯỚI khoá, không tin bản nạp từ đầu yêu cầu ═══════════
from sqlalchemy import text as _text


async def _doi_nguoi_da_commit(user_id: int, **cot) -> None:
    """Đổi dòng ``user`` ở phiên RIÊNG, COMMIT ngay (``lock_timeout`` để không treo nếu dòng đang bị giữ)."""
    from app.database import engine as _eng

    async with _eng.begin() as c:
        await c.execute(_text("SET LOCAL lock_timeout = '5s'"))
        for ten, gia_tri in cot.items():
            assert ten in ("role", "unit_id"), ten
            await c.execute(_text(f'UPDATE "user" SET {ten} = :v WHERE id = :i'), {"v": gia_tri, "i": user_id})


def _xen_sau_loc(monkeypatch, pid: int, user_id: int, **cot):
    """Sau lần lọc quyền TRƯỚC khoá (``_visible_profile_ids_for_bulk`` — vẫn dùng bản nạp từ đầu yêu cầu, hồ sơ ``pid`` lọt qua),
    TRƯỚC khoá dòng và lần kiểm quyền từng mục: đổi vai / đơn vị người gọi ở phiên khác (đã commit)."""
    goc = asv._visible_profile_ids_for_bulk

    async def _xen(db, profile_ids, actor):
        kq = await goc(db, profile_ids, actor)
        assert pid in kq, "tiền đề: hồ sơ lọt qua lần lọc trước khoá"
        if cot:
            await _doi_nguoi_da_commit(user_id, **cot)
        return kq

    monkeypatch.setattr(asv, "_visible_profile_ids_for_bulk", _xen)


async def _lo_mot_ho_so(client, h, duong: str, pid: int):
    if duong == "assign":
        can_bo_id = int(await qd._q1('SELECT id FROM "user" WHERE username = :u', u="gia_e2_can_bo"))
        return await client.post(A + "/bulk/assign", json={"profile_ids": [pid], "officer_id": can_bo_id}, headers=h)
    muc = [{"profile_id": pid, "version": (await _ban(pid))[1]}]
    if duong == "reject":
        return await client.post(A + "/bulk/reject", json={"items": muc, "reason": "GIA lý do từ chối kiểm W4"}, headers=h)
    return await client.post(A + "/bulk/approve", json={"items": muc}, headers=h)


async def _dung_cho_w4(hs, tk):
    ql = await tk("ql_u1")
    await tk("can_bo")  # cán bộ u1 — người nhận ở lô phân công
    await _dam_bao_sts09()
    pid = hs[SACH[2]][1]
    await _nop(pid)
    ql_id = int(await qd._q1('SELECT id FROM "user" WHERE username = :u', u="gia_e2_ql_u1"))
    return ql, pid, ql_id


async def _dau_vet(pid: int):
    return await qd._q(
        "SELECT p.status, p.version, p.updated_at, l.assigned_officer_id FROM admission_profile p "
        "JOIN lead l ON l.id = p.lead_id WHERE p.id = :p",
        p=pid,
    )


@pytest.mark.parametrize("duong", ["approve", "reject", "assign"])
async def test_w4_lo_ha_vai_giua_dau_yeu_cau_va_khoa_thi_tu_choi_theo_vai_moi(client, hs, tk, monkeypatch, duong):  # noqa: F811
    """Quản lý u1 bị hạ xuống Cán bộ (commit ở phiên khác) SAU lần lọc trước khoá, TRƯỚC lần kiểm quyền từng mục ⇒ mục bị từ chối
    như hồ sơ không được xem ("Không tìm thấy hồ sơ"), hồ sơ / lead không đổi. Tin bản nạp từ đầu yêu cầu thì vẫn là Quản lý."""
    ql, pid, ql_id = await _dung_cho_w4(hs, tk)
    truoc = await _dau_vet(pid)
    _xen_sau_loc(monkeypatch, pid, ql_id, role="officer")
    r = await _lo_mot_ho_so(client, ql, duong, pid)
    assert r.status_code == 200, r.text
    assert {m["profile_id"]: m["reason"] for m in r.json()["failed_items"]} == {pid: CAU_KHONG_TIM_THAY}, r.text
    assert r.json()["success_count"] == 0, r.text
    assert await _dau_vet(pid) == truoc


async def test_w4_lo_phe_duyet_doi_don_vi_giua_chung_thi_ap_don_vi_moi(client, hs, tk, monkeypatch):  # noqa: F811
    """Quản lý u1 chuyển sang đơn vị u2 (commit ở phiên khác) giữa lần lọc và khoá ⇒ hồ sơ của u1 bị từ chối theo đơn vị MỚI."""
    ql, pid, ql_id = await _dung_cho_w4(hs, tk)
    truoc = await _dau_vet(pid)
    _xen_sau_loc(monkeypatch, pid, ql_id, unit_id=hs["_danh_muc"]["u2"])
    r = await _lo_mot_ho_so(client, ql, "approve", pid)
    assert r.status_code == 200, r.text
    assert {m["profile_id"]: m["reason"] for m in r.json()["failed_items"]} == {pid: CAU_KHONG_TIM_THAY}, r.text
    assert await _dau_vet(pid) == truoc


@pytest.mark.parametrize("duong", ["approve", "reject", "assign"])
async def test_w4_doi_chung_vai_khong_doi_thi_muc_khong_bi_coi_la_khong_thay(client, hs, tk, monkeypatch, duong):  # noqa: F811
    """Đối chứng: cùng dựng, KHÔNG đổi gì ⇒ mục không bị "Không tìm thấy hồ sơ" (từ chối / phân công thành công; phê duyệt có thể
    dừng ở cổng KHÁC của lô — không phải cổng quyền)."""
    ql, pid, ql_id = await _dung_cho_w4(hs, tk)
    _xen_sau_loc(monkeypatch, pid, ql_id)
    r = await _lo_mot_ho_so(client, ql, duong, pid)
    assert r.status_code == 200, r.text
    ly_do = {m["profile_id"]: m["reason"] for m in r.json()["failed_items"]}
    assert ly_do.get(pid) != CAU_KHONG_TIM_THAY, r.text
    if duong != "approve":
        assert r.json()["success_count"] == 1, r.text
