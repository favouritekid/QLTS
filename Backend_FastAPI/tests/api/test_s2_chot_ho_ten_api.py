# -*- coding: utf-8 -*-
"""Họ tên của khách có hồ sơ ĐANG GIỮ CHỖ ở một lần xét đã khoá: Quyết định sẽ in họ tên ấy nên đường sửa khách không đổi được nữa.

So theo giá trị: hộp sửa khách lần nào cũng gửi đủ họ tên, nên gửi lại đúng tên cũ, hoặc chỉ khác dấu cách, thì các ô khác vẫn lưu. Đổi
họ tên thì giữ MỌI hồ sơ của khách, bất kể trạng thái, rồi mới hỏi "có đang giữ chỗ không": chạy cùng lúc với khoá lần xét thì bên đến
sau luôn thấy việc bên trước vừa làm. Khách không có hồ sơ giữ chỗ phải ra đúng kết quả như trước."""
import asyncio
import unicodedata

import pytest
import pytest_asyncio
from sqlalchemy import text

import app.database as csdl
from app import models
from app.database import AsyncSessionLocal
from app.schemas.lead import LeadUpdate
from app.services import lead_service
from app.services.admission_state_machine import AdmissionStatus
from app.utils.exceptions import ProfileHeldByReviewSession
from tests._cho_khoa import cho_bi_chan, mo_phien
from tests.api import test_council_decisions_api as qd
from tests.api.s2_giu_cho_tro_giup import dem_cau_sql, dung_loi_giu_cho, em_cua, giu_cho, giu_dong, khoa_lan_xet, lan_xet
from tests.api.test_council_decision_profile_gates_api import SACH, hs, tk  # noqa: F401 — fixture
from tests.fixtures.hoi_dong_seed import LUC, chen, ma_gia

pytestmark = pytest.mark.integration

#: ``CU`` có hai dấu cách liền nhau và dấu cách cuối, như dữ liệu cũ; ``GON`` là cùng tên ấy sau khi hộp sửa khách cắt dấu cách.
CU, GON, MOI = "Nguyễn Thị  Giả ", "Nguyễn Thị Giả", "Trần Văn Mới"
#: Bốn trạng thái mà một hồ sơ đang giữ chỗ đứng được.
DUNG_DUOC = ["submitted", "resubmitted", "reviewing", "withdrawal_pending"]


async def _dat(pid, trang_thai="submitted", ten=CU):
    """Hồ sơ ở trạng thái này, họ tên ở khách và ở hồ sơ giống hệt nhau."""
    await qd._sql(
        "WITH p AS (UPDATE admission_profile SET status = :s, full_name = :t WHERE id = :p RETURNING lead_id) "
        "UPDATE lead SET full_name = :t WHERE id = (SELECT lead_id FROM p)",
        s=trang_thai, t=ten, p=pid,
    )


async def _anh(lead):
    """Dòng khách và mọi dòng hồ sơ của khách, để so trước và sau."""
    return [
        tuple(r)
        for r in await qd._q(
            "SELECT to_jsonb(l), to_jsonb(p) FROM lead l LEFT JOIN admission_profile p ON p.lead_id = l.id WHERE l.id = :l ORDER BY p.id",
            l=lead,
        )
    ]


async def _ten(pid):
    """(họ tên ở khách, họ tên ở hồ sơ)."""
    return tuple(
        (
            await qd._q(
                "SELECT l.full_name, p.full_name FROM admission_profile p JOIN lead l ON l.id = p.lead_id WHERE p.id = :p", p=pid
            )
        )[0]
    )


@pytest_asyncio.fixture
async def khach(hs):  # noqa: F811
    """``(id hồ sơ, id khách)``, hồ sơ "Đã nộp"."""
    pid = hs[SACH[0]][1]
    await _dat(pid)
    return pid, await qd._q1("SELECT lead_id FROM admission_profile WHERE id = :p", p=pid)


@pytest_asyncio.fixture
async def sua(client, tk):  # noqa: F811
    """Sửa khách qua HTTP bằng tài khoản Admin."""
    dau = await tk("admin")

    async def goi(lead, **truong):
        return await client.put("/api/leads/%d" % lead, json=truong, headers=dau)

    return goi


# ═══════════════════════════════ khách có hồ sơ giữ chỗ, qua HTTP ═════════════════════════════
@pytest.mark.parametrize("gui", [MOI, "NGUYỄN THỊ GIẢ"], ids=["ten_khac", "chi_khac_hoa_thuong"])
async def test_doi_ho_ten_khi_giu_cho_thi_409_khach_va_ho_so_giu_nguyen(khach, sua, gui):
    pid, lead = khach
    lx = await giu_cho(pid)
    truoc = await _anh(lead)
    dung_loi_giu_cho(await sua(lead, full_name=gui, location="Nơi ở mới"), lx)
    assert await _anh(lead) == truoc, "bị chặn mà dữ liệu đã đổi"


async def test_gui_lai_dung_ho_ten_cu_kem_so_dien_thoai_moi_thi_luu_duoc(khach, sua):
    pid, lead = khach
    await _dat(pid, ten=GON)
    await giu_cho(pid)
    r = await sua(lead, full_name=GON, phone="0987654321", email="moi@example.com")
    assert r.status_code == 200, r.text
    so = await qd._q(
        "SELECT l.phone, p.phone, l.email, p.email FROM lead l JOIN admission_profile p ON p.lead_id = l.id WHERE l.id = :l", l=lead
    )
    assert tuple(so[0]) == ("0987654321", "0987654321", "moi@example.com", "moi@example.com"), "điện thoại, email vẫn phải sang hồ sơ"
    assert await _ten(pid) == (GON, GON)


async def test_ho_ten_chi_khac_dau_cach_thi_dia_chi_luu_duoc_ho_ten_giu_tung_ky_tu(khach, sua):
    pid, lead = khach
    await giu_cho(pid)
    for gui in (GON, "Nguyễn  Thị   Giả", unicodedata.normalize("NFD", CU)):
        noi_o = "Nơi ở %d" % len(gui)
        r = await sua(lead, full_name=gui, location=noi_o)
        assert r.status_code == 200, r.text
        assert await qd._q1("SELECT location FROM lead WHERE id = :l", l=lead) == noi_o
        assert await _ten(pid) == (CU, CU), "họ tên phải giữ nguyên từng ký tự khi gửi %r" % gui


async def _ho_so_nam_sau(d, pid, lead):
    """Hồ sơ thứ hai của cùng khách ở năm 2027, đủ đợt, học vụ, đường xét và một nguyện vọng của năm ấy. ``d``: danh mục giả."""
    luc = {"created_at": LUC, "updated_at": LUC}
    async with csdl.engine.begin() as c:
        offering = (await em_cua(c, pid)).offering_id
        dot = await chen(c, "offering_admission_round", academic_year=2027, round_code="GIA-V2", round_name="Vòng giả 2027")
        hoc_vu = await chen(c, "offering_academic_info", academic_year=2027, is_published=True, offering_id=offering)
        duong = await chen(
            c, "admission_path", academic_info_id=hoc_vu, admission_method_id=d["pt"], status="active", display_order=1,
            visibility="public", admission_round_id=dot, **luc,
        )
        to_hop = await chen(c, "path_subject_group_config", admission_path_id=duong, subject_group_id=d["to_hop"]["g1"])
        moi = await chen(
            c, "admission_profile", lead_id=lead, academic_year=2027, citizen_id=ma_gia(81001), applied_rules={}, status="reviewing",
            uses_choice_engine=True, full_name=CU, **luc,
        )
        await chen(
            c, "admission_profile_choice", admission_profile_id=moi, admission_path_id=duong, path_subject_group_config_id=to_hop,
            display_order=1,
        )
    return moi


async def test_hai_ho_so_hai_nam_deu_giu_cho_thi_loi_neu_ca_hai_lan_xet(hs, khach, sua):  # noqa: F811
    pid, lead = khach
    nam_sau = await _ho_so_nam_sau(hs["_danh_muc"], pid, lead)
    lx_2027 = await giu_cho(nam_sau, nam=2027)
    lx_2026 = await giu_cho(pid)
    truoc = await _anh(lead)
    dung_loi_giu_cho(await sua(lead, full_name=MOI), lx_2026, lx_2027)
    assert await _anh(lead) == truoc


# ═══════════════════════════════ cùng lúc với khoá lần xét: hai phiên thật ════════════════════
# Bước khoá lần xét được giả bằng đúng việc nó làm: giữ hồ sơ theo id tăng, đọc họ tên, dựng lượt khoá, commit.
async def _sua_ho_ten(db, hs, lead):  # noqa: F811
    nguoi = await db.get(models.User, hs["_danh_muc"]["nguoi"])
    await lead_service.update_lead(db, lead, LeadUpdate(full_name=MOI), nguoi)


@pytest.mark.parametrize("trang_thai", DUNG_DUOC)
async def test_khoa_lan_xet_truoc_thi_doi_ho_ten_cho_roi_409(hs, khach, trang_thai):  # noqa: F811
    pid, lead = khach
    await _dat(pid, trang_thai)
    truoc = await _anh(lead)
    async with mo_phien(2) as (khoa, sua_khach, chay):
        await giu_dong(khoa, pid)
        lx = await khoa_lan_xet(khoa, [pid])
        luot = chay(_sua_ho_ten(sua_khach, hs, lead))
        await cho_bi_chan(khoa, luot, models.AdmissionProfile)
        await khoa.commit()
        with pytest.raises(ProfileHeldByReviewSession) as e:
            await asyncio.wait_for(luot, 20)
        await sua_khach.rollback()
    assert e.value.sessions == lan_xet(lx)
    assert await _anh(lead) == truoc, "bị chặn mà dữ liệu đã đổi"


@pytest.mark.parametrize("trang_thai", DUNG_DUOC)
async def test_doi_ho_ten_truoc_thi_khoa_lan_xet_cho_roi_doc_ten_dang_co(hs, khach, trang_thai):  # noqa: F811
    pid, lead = khach
    await _dat(pid, trang_thai)
    async with mo_phien(2) as (sua_khach, khoa, chay):

        async def khoa_lan_xet_roi_luu():
            await giu_dong(khoa, pid)
            ten = await khoa.scalar(text("SELECT full_name FROM admission_profile WHERE id = :p"), {"p": pid})
            await khoa_lan_xet(khoa, [pid])
            await khoa.commit()
            return ten

        await _sua_ho_ten(sua_khach, hs, lead)
        ranh = await khoa.scalar(text("SELECT id FROM admission_profile WHERE id = :p FOR NO KEY UPDATE SKIP LOCKED"), {"p": pid})
        assert ranh is None, "bước khoá lần xét phải thấy hồ sơ đang bận"
        luot = chay(khoa_lan_xet_roi_luu())
        await cho_bi_chan(sua_khach, luot, models.AdmissionProfile)
        await sua_khach.commit()
        ten_lan_xet_doc = await asyncio.wait_for(luot, 20)
    # Họ tên chỉ được ghi sang hồ sơ "Nháp", "Đã nộp"; ba trạng thái còn lại vốn giữ tên cũ. Lần xét luôn đọc đúng tên đang có ở hồ sơ.
    assert await _ten(pid) == (MOI, ten_lan_xet_doc)
    assert ten_lan_xet_doc == (MOI if trang_thai == "submitted" else CU)


# ═══════════════════════════════ khách không có hồ sơ giữ chỗ: y như trước ════════════════════
async def test_khong_giu_cho_thi_doi_ho_ten_ra_ket_qua_nhu_truoc_o_moi_trang_thai(khach, sua):
    pid, lead = khach
    ra = {}
    for tt in AdmissionStatus:
        await _dat(pid, tt.value)
        r = await sua(lead, full_name=MOI)
        ra[tt.value] = (r.status_code, *await _ten(pid))
    chan, sang_ho_so, chi_khach = (400, CU, CU), (200, MOI, MOI), (200, MOI, CU)
    assert ra == {
        "draft": sang_ho_so, "submitted": sang_ho_so, "resubmitted": chi_khach, "revision_requested": chi_khach, "reviewing": chi_khach,
        "result_published": chi_khach, "waitlisted": chi_khach, "rejected": chi_khach, "confirmed": chi_khach, "overridden": chi_khach,
        "withdrawal_pending": chi_khach, "withdrawn": chi_khach, "approved": chan, "admitted": chan, "enrolled": chan,
    }


async def test_khong_giu_cho_chi_them_mot_cau_hoi_va_chi_khi_doi_ho_ten(hs, khach):  # noqa: F811
    pid, lead = khach
    ra = {}
    for nhan, tt, truong in (
        ("doi_ho_ten", "submitted", {"full_name": MOI}),
        ("doi_ho_ten_ho_so_khong_ghi_sang", "reviewing", {"full_name": MOI}),
        ("doi_so_dien_thoai", "submitted", {"phone": "0987654321"}),
        ("doi_so_dien_thoai_ho_so_khong_ghi_sang", "reviewing", {"phone": "0987654322"}),
        ("gui_lai_dung_ho_ten", "submitted", {"full_name": GON, "location": "Nơi ở mới"}),
    ):
        await _dat(pid, tt, GON)
        async with AsyncSessionLocal() as db:
            nguoi = await db.get(models.User, hs["_danh_muc"]["nguoi"])
            with dem_cau_sql() as cau:
                await lead_service.update_lead(db, lead, LeadUpdate(**truong), nguoi)
            await db.rollback()
        ra[nhan] = (
            sum("admission_review_row" in c for c in cau),
            sum("FROM admission_profile" in c and "FOR NO KEY UPDATE" in c for c in cau),
            sum("FROM lead" in c and "FOR UPDATE" in c for c in cau),
        )
    # (câu hỏi "có đang giữ chỗ không", câu giữ hồ sơ, câu giữ khách)
    assert ra == {
        "doi_ho_ten": (1, 1, 2), "doi_ho_ten_ho_so_khong_ghi_sang": (1, 1, 2), "doi_so_dien_thoai": (0, 1, 2),
        "doi_so_dien_thoai_ho_so_khong_ghi_sang": (0, 0, 1), "gui_lai_dung_ho_ten": (0, 0, 1),
    }
