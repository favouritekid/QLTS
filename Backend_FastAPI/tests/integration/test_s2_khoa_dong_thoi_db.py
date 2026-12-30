# -*- coding: utf-8 -*-
"""S2 — trigger của lần xét đã khoá khi hai phiên CSDL chạy chồng nhau: đồng thời, chen ngang, ảnh chụp cũ (thiết kế S2 + S3 bản 6 §11.1,
§13.1; ca §19: 43, 57, 58, 59, phần chen vào giữa của 60, 74, 94). Phần một kết nối ở ``test_s2_khoa_trigger_db.py``.

Hai kết nối thật, commit thật (``setup_test_database`` xoá sạch ở ca sau). "Đang chờ" hỏi từ phiên THỨ BA (``pg_blocking_pids``), không đo bằng
thời gian. "Bị từ chối ngay" đo bằng ``lock_timeout`` ngắn: câu phải chờ thì ra ``55P03`` chứ không ra mã của trigger. Mọi giao dịch đều có hạn
chờ, để một trigger hỏng không làm treo bộ ca.
"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
import pytest_asyncio
from sqlalchemy.exc import DBAPIError

import app.database as csdl
from app.core.advisory_lock_keys import REVIEW_YEAR_NS
from app.repositories.council_decision_repository import db_error_codes
from app.services.admission_quota_table_service import read_quota_fingerprint
from tests.api.gd2b_lan_xet_tro_giup import bi_chan_boi
from tests.fixtures.hoi_dong_seed import chen, danh_muc
from tests.fixtures.lan_xet_da_khoa import CAU_KHOA, biet_pham_vi, khoa_bang_chi_tieu, them_em
from tests.integration.test_quota_occupancy_db import _x
from tests.integration.test_s2_khoa_trigger_db import (
    NAM,
    QLC01,
    QLC02,
    QLC22,
    QLC36,
    QLC37,
    QLC39,
    SO_MOI,
    XOA_HOC_VU,
    chay,
    chon,
    dat_quyet_dinh,
    dung_nen,
    ghi_san,
    ghi_so,
    hoc_vu_co_chi_tieu,
    lan_xet,
    luot_kiem,
    mo_de_xuat,
    san_khoa,
)

pytestmark = pytest.mark.integration

MO_BANG = (
    "UPDATE admission_quota_table SET status = 'draft', locked_by_user_id = NULL, locked_at = NULL, version = version + 1 "
    "WHERE academic_year = 2026"
)


@pytest_asyncio.fixture
async def n(setup_test_database):
    async with csdl.engine.begin() as conn:
        return await dung_nen(conn, await danh_muc(conn))


async def _dung(n, *, san_so: bool = False, so_lan_xet: int = 1) -> list:
    """``[(lần xét, lượt khoá)]`` đã commit, mỗi lần xét chỉ còn câu chuyển sang ``locked``; các lần xét chung một em."""
    ra = []
    async with csdl.engine.begin() as c:
        await biet_pham_vi(c)
        for _ in range(so_lan_xet):
            sid = await lan_xet(c, n)
            if san_so:
                await ghi_san(c, n, sid, {n.x[0]: "15"})
                await ghi_so(c, n, sid, {n.x[0]: 10})
            ra.append((sid, (await san_khoa(c, n, sid))[2]))
    return ra


_CHAY_KEM: set = set()


def _chay_kem(viec):
    """Cho ``viec`` chạy ở phiên kia, song song với ca."""
    t = asyncio.create_task(viec)
    _CHAY_KEM.add(t)
    t.add_done_callback(_CHAY_KEM.discard)
    return t


@asynccontextmanager
async def _phien(*, muc: str = None):
    """Một kết nối riêng đang mở giao dịch; chưa commit / lùi thì lùi khi ra. Ca hỏng giữa chừng thì chờ câu đang chạy kèm dừng đã (lâu nhất là
    hạn chờ khoá): đóng phiên lúc nó còn chạy là bỏ lại một giao dịch mở, và mọi ca sau treo ở bước dọn bảng."""
    async with csdl.engine.connect() as c:
        if muc:
            await c.execution_options(isolation_level=muc)
        await c.begin()
        await _x(c, "SET LOCAL lock_timeout = '3s'")
        await biet_pham_vi(c)
        try:
            yield c
        finally:
            if _CHAY_KEM:
                await asyncio.wait(_CHAY_KEM)


async def _pid(c) -> int:
    return (await _x(c, "SELECT pg_backend_pid()")).scalar_one()


def _ma(loi):
    return loi and loi[0]


async def _khoa(c, n, sid, luot):
    return _ma(await chay(c, CAU_KHOA.format(them=""), r=luot, u=n.A, s=sid))


async def _mot_giao_dich(cau: str, *, han: str = "3s", **ts):
    """Chạy trọn một giao dịch ở phiên khác; trả SQLSTATE hoặc ``None`` (đã commit)."""
    try:
        async with csdl.engine.begin() as c:
            await _x(c, "SET LOCAL lock_timeout = '%s'" % han)
            await biet_pham_vi(c)
            await _x(c, cau, **ts)
    except DBAPIError as e:
        return db_error_codes(e)[0]
    return None


async def _trang_thai(sid) -> str:
    async with csdl.engine.connect() as c:
        return (await _x(c, "SELECT status FROM admission_review_session WHERE id = :s", s=sid)).scalar_one()


# ═══════════════════════════════════════════ ảnh chụp cũ ═══════════════════════════════════════════
@pytest.mark.parametrize("muc", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_anh_chup_cu_khong_mo_duoc_bang(n, muc):
    """Giao dịch chụp ảnh lúc CHƯA có lần xét khoá, người khác khoá xong rồi mới mở bảng."""
    ((sid, luot),) = await _dung(n)
    async with _phien(muc=muc) as cu:
        assert (await _x(cu, "SELECT count(*) FROM admission_review_session WHERE status = 'locked'")).scalar_one() == 0
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), r=luot, u=n.A, s=sid) is None
        assert _ma(await chay(cu, MO_BANG)) == QLC39


async def test_anh_chup_cu_khong_khoa_duoc_lan_xet(n):
    """Vế đối xứng: chụp lúc bảng còn khoá, người khác mở bảng, rồi mới khoá lần xét."""
    ((sid, luot),) = await _dung(n)
    async with _phien(muc="REPEATABLE READ") as cu:
        assert (await _x(cu, "SELECT status FROM admission_quota_table")).scalar_one() == "locked"
        assert await _mot_giao_dich(MO_BANG) is None
        assert await _khoa(cu, n, sid, luot) == QLC36


@pytest.mark.parametrize("viec, ma", [("de_xuat", QLC37), ("lua_chon", QLC22)])
async def test_anh_chup_cu_khong_ghi_duoc_de_xuat_hay_lua_chon(n, viec, ma):
    """Mốc của đề xuất và số của lựa chọn đều so với dòng mới nhất, mà ảnh chụp cũ không thấy dòng ấy."""
    async with csdl.engine.begin() as c:
        sid = await lan_xet(c, n)
        kiem = await luot_kiem(c, n, sid)
    async with _phien(muc="REPEATABLE READ") as cu:
        assert (await _x(cu, "SELECT count(*) FROM admission_review_selection")).scalar_one() == 0
        if viec == "lua_chon":
            assert _ma(await chon(cu, n, sid, kiem, "admit_over_major_quota", 7001)) == ma
        else:
            with pytest.raises(DBAPIError) as e:
                await mo_de_xuat(cu, sid, n.B, kiem)
            assert db_error_codes(e.value)[0] == ma


async def test_read_committed_da_doc_truoc_van_bi_chan(n):
    """Đã đọc "chưa có lần xét khoá" từ câu trước vẫn không lọt, vì câu trong trigger chụp ảnh mới."""
    ((sid, luot),) = await _dung(n)
    async with _phien() as t1:
        await _x(t1, "SELECT count(*) FROM admission_review_session WHERE status = 'locked'")
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), r=luot, u=n.A, s=sid) is None
        assert _ma(await chay(t1, MO_BANG)) == QLC39


# ═══════════════════════════════════════════ cùng lúc: bên sau bị từ chối, không bên nào chờ ═══════════════════════════════════════════
async def test_dang_mo_bang_do_thi_khoa_lan_xet_bi_tu_choi_ngay(n):
    ((sid, luot),) = await _dung(n)
    async with _phien() as t1:
        assert await chay(t1, MO_BANG) is None
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), han="500ms", r=luot, u=n.A, s=sid) == QLC36
        await t1.commit()
    assert await _mot_giao_dich(CAU_KHOA.format(them=""), r=luot, u=n.A, s=sid) == QLC36  # lần lượt: bảng đã về nháp


async def test_dang_khoa_lan_xet_do_thi_mo_bang_bi_tu_choi_ngay(n):
    ((sid, luot),) = await _dung(n)
    async with _phien() as t1:
        assert await _khoa(t1, n, sid, luot) is None
        assert await _mot_giao_dich(MO_BANG, han="500ms") == QLC39
        await t1.commit()
    assert await _mot_giao_dich(MO_BANG) == QLC39


async def test_hai_lan_xet_chung_mot_em_khoa_cung_luc_thi_lan_sau_bi_tu_choi(n):
    (sid1, luot1), (sid2, luot2) = await _dung(n, so_lan_xet=2)
    async with _phien() as t1:
        assert await _khoa(t1, n, sid1, luot1) is None
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), han="500ms", r=luot2, u=n.A, s=sid2) == QLC36
        await t1.commit()
    assert await _mot_giao_dich(CAU_KHOA.format(them=""), r=luot2, u=n.A, s=sid2) == QLC36  # lần lượt cũng vậy
    assert (await _trang_thai(sid1), await _trang_thai(sid2)) == ("locked", "draft")


async def test_ho_so_dang_co_nguoi_giu_thi_khoa_bi_tu_choi_ngay(n):
    ((sid, luot),) = await _dung(n)
    async with _phien() as t1:
        await _x(t1, "SELECT 1 FROM admission_profile WHERE id = :p FOR NO KEY UPDATE", p=n.p[0])
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), han="500ms", r=luot, u=n.A, s=sid) == QLC36
    assert await _mot_giao_dich(CAU_KHOA.format(them=""), r=luot, u=n.A, s=sid) is None


async def test_hai_lan_xet_khac_nam_khong_cung_giu_mot_em(n):
    """Khoá năm không nối tiếp hai năm khác nhau: chỉ dòng hồ sơ làm được việc ấy. Đang khoá lần xét năm nay thì lần xét năm sau không khoá được,
    năm của hồ sơ cũng đứng yên; đổi năm sau khi khoá xong thì phép hỏi "đang giữ chỗ" chặn."""
    ((sid, luot),) = await _dung(n)
    async with csdl.engine.begin() as c:
        await biet_pham_vi(c)
        await khoa_bang_chi_tieu(c, NAM + 1, n.A)
        dot = await chen(c, "offering_admission_round", academic_year=NAM + 1, round_code="GIA-V1", round_name="Vòng giả năm sau")
        sau = await lan_xet(c, replace(n, dot=dot), nam=NAM + 1)
        await them_em(c, sau, n.A, n.p[0], nam=NAM + 1)
        luot_sau = (await san_khoa(c, n, sau))[2]
    khoa_sau = dict(r=luot_sau, u=n.A, s=sau)
    async with _phien() as t1, _phien() as t2:
        assert await _khoa(t1, n, sid, luot) is None
        assert await _mot_giao_dich(CAU_KHOA.format(them=""), han="500ms", **khoa_sau) == QLC36
        doi_nam = _chay_kem(chay(t2, "UPDATE admission_profile SET academic_year = :y WHERE id = :p", y=NAM + 1, p=n.p[0]))
        assert await bi_chan_boi(await _pid(t1), doi_nam) is not None
        await t1.commit()
        assert await doi_nam is None
        await t2.commit()
    assert await _mot_giao_dich(CAU_KHOA.format(them=""), **khoa_sau) == QLC36
    assert (await _trang_thai(sid), await _trang_thai(sau)) == ("locked", "draft")


# ═══════════════════════════════════════════ xoá học vụ có chỉ tiêu lúc bước khoá đang chạy ═══════════════════════════════════════════
async def _dau_chi_tieu(sid=None) -> str:
    """Dấu chỉ tiêu của năm bây giờ, hoặc dấu mà lượt khoá của lần xét ``sid`` đã chụp."""
    async with csdl.engine.connect() as c:
        if sid is None:
            return await read_quota_fingerprint(c, NAM)
        doc = "SELECT inputs -> 'quota_table' ->> 'quota_fingerprint' FROM admission_review_run WHERE session_id = :s AND kind = 'lock'"
        return (await _x(c, doc, s=sid)).scalar_one()


async def test_cau_xoa_hoc_vu_khong_chen_duoc_vao_buoc_khoa(n):
    """Câu xoá CHƯA commit vẫn hiện trong ảnh chụp của bước khoá, nên tính lại dấu không thấy nó: phải chặn ngay ở câu xoá."""
    async with csdl.engine.begin() as c:
        ai = await hoc_vu_co_chi_tieu(c, n, 7)
    ((sid, luot),) = await _dung(n)
    async with _phien() as tay, _phien() as khoa:
        xoa = _ma(await chay(tay, XOA_HOC_VU, a=ai))
        assert await _khoa(khoa, n, sid, luot) is None
        await tay.commit()
        await khoa.commit()
    assert (xoa, await _dau_chi_tieu()) == (QLC01, await _dau_chi_tieu(sid))


async def test_cau_xoa_hoc_vu_do_dang_thi_khoa_bang_phai_cho(n):
    """Câu xoá bắt đầu lúc bảng còn nháp: nó giữ dòng bảng, nên bảng chỉ khoá được sau khi nó xong và không lần xét nào kịp chụp số cũ."""
    async with csdl.engine.begin() as c:
        ai = await hoc_vu_co_chi_tieu(c, n, 7)
        await _x(c, MO_BANG)
    async with _phien() as tay, _phien() as khoa:
        assert await chay(tay, XOA_HOC_VU, a=ai) is None
        cho = _chay_kem(khoa_bang_chi_tieu(khoa, NAM, n.A))
        assert await bi_chan_boi(await _pid(tay), cho) is not None
        await tay.commit()
        await cho
        await khoa.commit()


async def test_cau_sql_tay_khong_khep_vong_cho_voi_duong_ghi_cua_phan_mem(n):
    """Phiên của phần mềm giữ khoá năm chia sẻ rồi chờ dòng lần xét; câu SQL tay đang giữ dòng ấy thì khoá lần xét. Trigger chờ khoá năm là
    hai bên chờ nhau; trigger thử khoá thì câu SQL tay bị từ chối ngay và phiên kia chạy tiếp."""
    ((sid, luot),) = await _dung(n)
    giu_dong = "SELECT 1 FROM admission_review_session WHERE id = :s FOR UPDATE"
    async with _phien() as tay, _phien() as ung_dung:
        await _x(tay, giu_dong, s=sid)
        await _x(ung_dung, "SELECT pg_advisory_xact_lock_shared(:ns, :y)", ns=REVIEW_YEAR_NS, y=NAM)
        cho = _chay_kem(chay(ung_dung, giu_dong, s=sid))
        assert await bi_chan_boi(await _pid(tay), cho) is not None
        assert await _khoa(tay, n, sid, luot) == QLC36
        await tay.rollback()
        assert await cho is None


# ═══════════════════════════════════════════ chen ngang: câu khoá chờ rồi thấy thay đổi ═══════════════════════════════════════════
async def _them(c, n, sid):
    await them_em(c, sid, n.A, n.p[1])


async def _sua_san(c, n, sid):
    await _x(c, "UPDATE admission_review_floor SET floor_score = 16 WHERE session_id = :s", s=sid)


async def _sua_so(c, n, sid):
    await _x(c, "UPDATE admission_review_session_cap SET max_admissions = 9 WHERE session_id = :s", s=sid)


async def _doi_quyet_dinh(c, n, sid):
    await dat_quyet_dinh(c, sid, SO_MOI)


async def _them_de_xuat(c, n, sid):
    kiem = (await _x(c, "SELECT max(id) FROM admission_review_run WHERE session_id = :s AND kind = 'evaluate'", s=sid)).scalar_one()
    await mo_de_xuat(c, sid, n.B, kiem)
    await _x(
        c,
        "UPDATE admission_review_run SET status = 'done', finished_at = clock_timestamp(), duration_ms = 1, summary = '{}', quota_view = '{}' "
        "WHERE session_id = :s AND status = 'running'",
        s=sid,
    )


@pytest.mark.parametrize("viec", [_them, _sua_san, _sua_so, _doi_quyet_dinh, _them_de_xuat], ids=lambda f: f.__name__.lstrip("_"))
async def test_cau_khoa_cho_thay_doi_dang_do_roi_bi_tu_choi(n, viec):
    ((sid, luot),) = await _dung(n, san_so=True)
    async with _phien() as t1, _phien() as t2:
        await viec(t1, n, sid)
        cho = _chay_kem(_khoa(t2, n, sid, luot))
        assert await bi_chan_boi(await _pid(t1), cho) is not None
        await t1.commit()
        assert await cho == QLC36
    async with csdl.engine.connect() as c:  # không đường nào ở đây tăng số phiên bản
        assert (await _x(c, "SELECT version FROM admission_review_session WHERE id = :s", s=sid)).scalar_one() == 1


@pytest.mark.parametrize("viec, ma", [(_them, QLC02), (_doi_quyet_dinh, QLC36)], ids=["them_em", "doi_quyet_dinh"])
async def test_dang_khoa_do_thi_cau_ghi_phai_cho_roi_bi_tu_choi(n, viec, ma):
    ((sid, luot),) = await _dung(n)

    async def ghi(c):
        try:
            await viec(c, n, sid)
        except DBAPIError as e:
            return db_error_codes(e)[0]

    async with _phien() as t1, _phien() as t2:
        assert await _khoa(t1, n, sid, luot) is None
        cho = _chay_kem(ghi(t2))
        assert await bi_chan_boi(await _pid(t1), cho) is not None
        await t1.commit()
        assert await cho == ma


async def test_de_xuat_cho_lua_chon_dang_ghi_do_roi_bi_tu_choi(n):
    """Không giữ dòng lần xét trước khi đọc thì đề xuất bỏ sót lựa chọn chưa commit, mà số của nó nhỏ hơn mốc nên bước khoá cũng không thấy."""
    async with csdl.engine.begin() as c:
        sid = await lan_xet(c, n)
        kiem = await luot_kiem(c, n, sid)

    async def de_xuat(c):
        try:
            await mo_de_xuat(c, sid, n.B, kiem)
        except DBAPIError as e:
            return db_error_codes(e)[0]

    async with _phien() as t1, _phien() as t2:
        assert await chon(t1, n, sid, kiem, "admit_over_major_quota", 7001) is None
        cho = _chay_kem(de_xuat(t2))
        assert await bi_chan_boi(await _pid(t1), cho) is not None
        await t1.commit()
        assert await cho == QLC37


async def test_lua_chon_cap_so_truoc_ma_ghi_sau_de_xuat_thi_bi_tu_choi(n):
    """Câu SQL tay lấy số rồi mới chờ dòng lần xét. Trong lúc nó chờ, một lựa chọn số lớn hơn và một đề xuất được ghi xong: để nó ghi tiếp là có
    lựa chọn mới mang số nhỏ hơn mốc."""
    async with csdl.engine.begin() as c:
        sid = await lan_xet(c, n)
        kiem = await luot_kiem(c, n, sid)
    async with _phien() as t1, _phien() as t2:
        await _x(t1, "SELECT 1 FROM admission_review_session WHERE id = :s FOR UPDATE", s=sid)
        cho = _chay_kem(chon(t2, n, sid, kiem, "admit_over_major_quota", 7001))
        assert await bi_chan_boi(await _pid(t1), cho) is not None
        assert await chon(t1, n, sid, kiem, "admit_over_major_quota", 7001) is None
        await mo_de_xuat(t1, sid, n.B, kiem)
        await t1.commit()
        assert _ma(await cho) == QLC22
