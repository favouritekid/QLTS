# -*- coding: utf-8 -*-
"""S2 — trigger giữ lần xét đã khoá, đo bằng câu SQL TRỰC TIẾP trên CSDL thật (``admission_review_lock_ddl.py``; dịch vụ chỉ là lớp phụ).
Thiết kế S2 + S3 bản 6 §11, ca §19: 10 (SQL), 21, 22, 33–36, 44, 60–62, 71–73, 79, 90, 94, 95. Phần cần hai kết nối (đồng thời, chen ngang,
ảnh chụp cũ) ở ``test_s2_khoa_dong_thoi_db.py``.

Mỗi ca kiểm MỘT bất biến; lỗi so bằng (SQLSTATE, tên ràng buộc) — không đọc chữ thông báo. Ca "bị chặn" nào cũng có đối chứng: cùng câu ghi,
dữ liệu hợp lệ thì chạy được. Dữ liệu GIẢ, một giao dịch, lùi khi ra (fixture ``c``). Lần xét dựng từng bước bằng đúng các câu mà trigger cho
phép (``tests/fixtures/lan_xet_da_khoa.py``), số liệu vào chụp từ CSDL bằng các hàm của phần mềm.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.repositories import admission_review_repository as repo
from app.repositories.council_decision_repository import db_error_codes
from tests.fixtures.hoi_dong_seed import chen, ho_so, ma_gia
from tests.fixtures.lan_xet_da_khoa import (
    CAU_KHOA,
    CAU_MO_KHOA,
    ROW_HASH,
    EmLanXet,
    biet_pham_vi,
    bo_em,
    chen_dong,
    chen_luot,
    dau_vao_tu_csdl,
    khoa_bang_chi_tieu,
    luot_xong,
    nguoi_gia,
    them_em,
)
from tests.integration.test_gd2b_rang_buoc_db import HUY, _loi
from tests.integration.test_quota_occupancy_db import _x, c  # noqa: F401

pytestmark = pytest.mark.integration

NAM = 2026
QLC01, QLC02, QLC22, QLC30 = "QLC01", "QLC02", "QLC22", "QLC30"
QLC36, QLC37, QLC38, QLC39, QLC45 = "QLC36", "QLC37", "QLC38", "QLC39", "QLC45"
CHECK, TRUNG, KHOA_NGOAI = "23514", "23505", "23503"
SO_CU, SO_MOI = ("GIA-01/QĐ", date(2026, 9, 1)), ("GIA-02/QĐ", date(2026, 10, 2))
#: Bảy khoá của ``inputs`` mà trigger so lúc khoá (§11.2), và khoá con của bảng chỉ tiêu mà nó so riêng.
KHOA_PHAI_SO = (
    "session_version", "quota_table", "quota_table.quota_fingerprint", "member_set_sha256", "floors", "session_caps",
    "session_caps_unmatched", "old_decision",
)


# ═══════════════════════════════════════════ dựng dữ liệu ═══════════════════════════════════════════
@dataclass(frozen=True)
class Nen:
    """Ba người A, B, C; bốn hồ sơ ``p``; hai ô (học vụ, loại hình, đường xét) ``x``, ``y``; đợt của năm."""

    A: int
    B: int
    C: int
    p: tuple
    x: tuple
    y: tuple
    dot: int


async def dung_nen(conn, d) -> Nen:
    o = []
    for nganh in ("oto_cd", "duoc_cd"):
        path = d["psg"][(nganh, "cq", "g1")][0]
        ai, off = (
            await _x(
                conn,
                "SELECT ap.academic_info_id, oai.offering_id FROM admission_path ap JOIN offering_academic_info oai ON oai.id = ap.academic_info_id "
                "WHERE ap.id = :p",
                p=path,
            )
        ).one()
        o.append((ai, off, path))
    nguoi = [await nguoi_gia(conn, v) for v in "abc"]
    em = tuple([await ho_so(conn, d, cccd=ma_gia(90000 + i), status="submitted") for i in range(4)])
    await khoa_bang_chi_tieu(conn, NAM, nguoi[0])
    await biet_pham_vi(conn)
    return Nen(*nguoi, em, o[0], o[1], d["vong"])


@pytest_asyncio.fixture
async def n(c):  # noqa: F811
    return await dung_nen(c, c.info["d"])


def _em(n: Nen, pid: int, outcome: str = "admitted") -> EmLanXet:
    return EmLanXet(pid, *n.x, outcome=outcome)


def _nv(n: Nen) -> list:
    """Bản chụp nguyện vọng: một nguyện vọng được xếp (7001), một chưa xét (7002, ô khác)."""
    return [
        {"choice_id": 7001, "display_order": 1, "offering_academic_info_id": n.x[0], "offering_id": n.x[1], "admission_path_id": n.x[2],
         "status": "passed_floor", "review_total": "21.50"},
        {"choice_id": 7002, "display_order": 2, "offering_academic_info_id": n.y[0], "offering_id": n.y[1], "admission_path_id": n.y[2],
         "status": "not_considered", "review_total": None},
    ]


MO_BANG = "UPDATE admission_quota_table SET status = 'draft', locked_by_user_id = NULL, locked_at = NULL%s WHERE academic_year = 2026"


async def lan_xet(c, n: Nen, *, pham_vi: str = "list", nam: int = NAM) -> int:
    return (
        await _x(
            c,
            "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind) "
            "SELECT :y, :r, coalesce(max(seq_no), 0) + 1, :u, :k FROM admission_review_session WHERE academic_year = :y RETURNING id",
            y=nam, r=n.dot, u=n.A, k=pham_vi,
        )
    ).scalar_one()


async def ghi_san(c, n: Nen, sid: int, san: dict):
    for ai, diem in san.items():
        await _x(
            c,
            "INSERT INTO admission_review_floor (session_id, academic_year, offering_academic_info_id, floor_score, updated_by_user_id) "
            "VALUES (:s, :y, :a, :f, :u)",
            s=sid, y=NAM, a=ai, f=Decimal(diem), u=n.A,
        )


CHEN_SO = (
    "INSERT INTO admission_review_session_cap (session_id, offering_academic_info_id, major_label, max_admissions, updated_by_user_id) "
    "VALUES (:s, :a, :t, :m, :u)"
)


async def ghi_so(c, n: Nen, sid: int, hoc_vu: dict = None, ten: dict = None):
    """Số em theo Quyết định: theo học vụ và theo tên ngành gõ tay."""
    for ai, nhan, so in [(a, None, m) for a, m in (hoc_vu or {}).items()] + [(None, t, m) for t, m in (ten or {}).items()]:
        await _x(c, CHEN_SO, s=sid, a=ai, t=nhan, m=so, u=n.A)


async def dat_quyet_dinh(c, sid: int, qd):
    """Đúng hàm ghi mà đường "sửa Quyết định cũ" đang gọi."""
    await repo.update_session(c, sid, {"old_decision_number": qd and qd[0], "old_decision_date": qd and qd[1]})


async def luot_kiem(c, n: Nen, sid: int, ds=None, *, ngoai=()) -> int:
    """Đưa các em chưa có vào danh sách rồi một lượt kiểm đã xong; ``ngoai`` = dòng của em KHÔNG có trong danh sách."""
    ds = ds or (n.p[0],)
    await biet_pham_vi(c)
    co = (await _x(c, "SELECT profile_id FROM admission_review_session_member WHERE session_id = :s AND removed_at IS NULL", s=sid)).scalars().all()
    await them_em(c, sid, n.A, *[p for p in ds if p not in co])
    rid = await chen_luot(c, sid, "evaluate", n.A, await dau_vao_tu_csdl(c, sid))
    for p in (*ds, *ngoai):
        await chen_dong(c, rid, _em(n, p), None, per_choice=_nv(n))
    await luot_xong(c, rid)
    return rid


async def mo_de_xuat(c, sid: int, nguoi: int, kiem: int, *, bo_khoa=()) -> int:
    """Đề xuất đang chạy; ``bo_khoa`` = khoá bị quên ghi vào ``inputs`` (``a.b`` = khoá con ``b`` của ``a``)."""
    await biet_pham_vi(c)
    dv = await dau_vao_tu_csdl(c, sid)
    for khoa_bo in bo_khoa:
        cha, _, con = khoa_bo.partition(".")
        del (dv[cha] if con else dv)[con or cha]
    moc = (await _x(c, "SELECT coalesce(max(id), 0) FROM admission_review_selection WHERE session_id = :s", s=sid)).scalar_one()
    return await chen_luot(c, sid, "proposal", nguoi, dv, dua_vao=kiem, moc=moc)


async def de_xuat(c, sid: int, nguoi: int, kiem: int, *, bo_khoa=()) -> int:
    rid = await mo_de_xuat(c, sid, nguoi, kiem, bo_khoa=bo_khoa)
    await luot_xong(c, rid)
    return rid


async def mo_luot_khoa(c, n: Nen, sid: int, nguoi: int, de: int, ds=None, *, phien=None, loai=(), bam=None) -> int:
    """Lượt khoá đang chạy, đủ dòng. ``loai`` = em bị loại; ``bam`` = mã băm khác bảng kiểm; ``phien`` = số phiên bản ghi sai."""
    await biet_pham_vi(c)
    dv = await dau_vao_tu_csdl(c, sid)
    if phien is not None:
        dv["session_version"] = phien
    rid = await chen_luot(c, sid, "lock", nguoi, dv, dua_vao=de)
    for p in ds or (n.p[0],):
        await chen_dong(c, rid, _em(n, p), "excluded" if p in loai else "admitted", bam=(bam or {}).get(p, ROW_HASH), per_choice=_nv(n))
    return rid


async def luot_khoa(c, n: Nen, sid: int, nguoi: int, de: int, ds=None, **kw) -> int:
    rid = await mo_luot_khoa(c, n, sid, nguoi, de, ds, **kw)
    await luot_xong(c, rid)
    return rid


async def san_khoa(c, n: Nen, sid: int, ds=None, *, de_boi=None, khoa_boi=None) -> tuple:
    """Dựng tới lúc chỉ còn câu chuyển sang ``locked``: trả (lượt kiểm, đề xuất, lượt khoá). C đề xuất, A khoá."""
    kiem = await luot_kiem(c, n, sid, ds)
    de = await de_xuat(c, sid, de_boi or n.C, kiem)
    return kiem, de, await luot_khoa(c, n, sid, khoa_boi or n.A, de, ds)


async def khoa(c, sid: int, luot: int, nguoi: int, them: str = ""):
    """``(SQLSTATE, ràng buộc)`` hoặc ``None`` (khoá được, và ở lại trạng thái khoá)."""
    await biet_pham_vi(c)
    return await chay(c, CAU_KHOA.format(them=them), r=luot, u=nguoi, s=sid)


async def mo(c, sid: int, nguoi: int, *, them: str = ", version = version + 1", luc: str = "clock_timestamp()"):
    await biet_pham_vi(c)
    return await chay(c, CAU_MO_KHOA.format(them=them, luc=luc), u=nguoi, s=sid)


async def chay(c, cau: str, **ts):
    """Chạy và GIỮ kết quả nếu được; bị CSDL từ chối thì lùi riêng câu ấy và trả ``(SQLSTATE, tên ràng buộc)``."""
    sp = await c.begin_nested()
    try:
        await _x(c, cau, **ts)
    except DBAPIError as e:
        await sp.rollback()
        return db_error_codes(e)
    await sp.commit()
    return None


async def da_khoa(c, n: Nen) -> tuple:
    sid = await lan_xet(c, n)
    kiem, de, luot = await san_khoa(c, n, sid)
    assert await khoa(c, sid, luot, n.A) is None
    return sid, kiem, de, luot


# ═══════════════════════════════════════════ đường đúng ═══════════════════════════════════════════
async def test_doi_chung_ca_vong_doi_khoa_mo_khoa_huy(c, n):
    """Mọi việc hợp lệ đều chạy được. Sàn và số ghi ngược thứ tự, tên ngành có dấu: ảnh chụp do phần mềm sắp phải khớp ảnh chụp do trigger sắp."""
    sid = await lan_xet(c, n)
    await ghi_san(c, n, sid, {n.y[0]: "16.5", n.x[0]: "15"})
    await ghi_so(c, n, sid, {n.y[0]: 5, n.x[0]: 10}, {"Điện lạnh": 2, "an toàn": 3, "Áo dài": 1, "Zz": 0})
    _, _, luot = await san_khoa(c, n, sid)
    await _x(c, "SELECT pg_advisory_xact_lock(711170003, :y)", y=NAM)  # dịch vụ giữ khoá năm trước: trigger xin lại trong cùng giao dịch
    assert await khoa(c, sid, luot, n.A) is None
    assert await mo(c, sid, n.A) is None
    _, _, luot = await san_khoa(c, n, sid)
    assert await khoa(c, sid, luot, n.A) is None
    assert await mo(c, sid, n.B) is None
    assert await chay(c, MO_BANG % ", version = version + 1") is None
    await khoa_bang_chi_tieu(c, NAM, n.A)
    await _x(c, "DELETE FROM admission_review_floor WHERE session_id = :s", s=sid)
    assert await chay(c, HUY, u=n.A, s=sid) is None


# ═══════════════════════════════════════════ lúc khoá: không gì đổi từ lúc đề xuất, lượt khoá đúng ═══════════════════════════════════════════
async def _sua_sau_de_xuat(c, n, cau: str):
    sid = await lan_xet(c, n)
    await ghi_san(c, n, sid, {n.x[0]: "15"})
    await ghi_so(c, n, sid, {n.x[0]: 10}, {"Điện lạnh": 2})
    _, _, luot = await san_khoa(c, n, sid)
    await _x(c, cau, s=sid)
    return sid, luot, n.A


async def _doi_san(c, n):
    return await _sua_sau_de_xuat(c, n, "UPDATE admission_review_floor SET floor_score = 16 WHERE session_id = :s")


async def _doi_so(c, n):
    return await _sua_sau_de_xuat(
        c, n, "UPDATE admission_review_session_cap SET max_admissions = 9 WHERE session_id = :s AND offering_academic_info_id IS NOT NULL")


async def _doi_so_nganh_khac(c, n):
    return await _sua_sau_de_xuat(
        c, n, "UPDATE admission_review_session_cap SET max_admissions = 3 WHERE session_id = :s AND major_label IS NOT NULL")


async def _them_em_sau_de_xuat(c, n):
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    await them_em(c, sid, n.A, n.p[1])
    return sid, luot, n.A


async def _danh_sach_rong_hon_luc_de_xuat(c, n):
    """Lúc đề xuất danh sách chỉ có một em; đưa em kia lại rồi lượt khoá đủ hai em: tập em và mã băm đều khớp, chỉ dấu danh sách khác."""
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid, n.p[:2])
    await bo_em(c, sid, n.A, n.p[1])
    de = await de_xuat(c, sid, n.C, kiem)
    await them_em(c, sid, n.A, n.p[1])
    return sid, await luot_khoa(c, n, sid, n.A, de, n.p[:2]), n.A


async def _luot_khoa_lech(c, n, kiem_em: tuple, khoa_em: tuple, *, ngoai=(), them_sau_kiem=(), **kw):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid, kiem_em, ngoai=ngoai)
    await them_em(c, sid, n.A, *them_sau_kiem)
    return sid, await luot_khoa(c, n, sid, n.A, await de_xuat(c, sid, n.C, kiem), khoa_em, **kw), n.A


async def _thieu_em(c, n):
    return await _luot_khoa_lech(c, n, n.p[:2], n.p[:1])


async def _thua_em(c, n):
    return await _luot_khoa_lech(c, n, n.p[:1], (n.p[0], n.p[2]), ngoai=(n.p[2],))


async def _ma_bam_khac(c, n):
    return await _luot_khoa_lech(c, n, n.p[:2], n.p[:2], bam={n.p[1]: "b" * 64})


async def _em_chua_kiem(c, n):
    return await _luot_khoa_lech(c, n, n.p[:1], n.p[:2], them_sau_kiem=(n.p[1],))


async def _khong_em_trung(c, n):
    return await _luot_khoa_lech(c, n, n.p[:2], n.p[:2], loai=n.p[:2])


async def _ban_thu_ky_chon_them(c, n):
    sid = await lan_xet(c, n)
    kiem, _, luot = await san_khoa(c, n, sid)
    assert await chon(c, n, sid, kiem, "admit_over_major_quota", 7001) is None
    return sid, luot, n.A


async def _bang_con_nhap(c, n):
    await _x(c, MO_BANG % ", version = version + 1")
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    return sid, luot, n.A


async def _bang_con_nhap_luc_de_xuat(c, n):
    """Đề xuất lúc bảng đang nháp, chỉ tiêu còn sửa được; rồi câu SQL tay khoá bảng mà giữ nguyên số phiên bản."""
    sid, luot, nguoi = await _bang_con_nhap(c, n)
    await _x(
        c, "UPDATE admission_quota_table SET status = 'locked', locked_by_user_id = :u, locked_at = clock_timestamp() WHERE academic_year = :y",
        u=n.A, y=NAM,
    )
    return sid, luot, nguoi


async def _bang_mo_roi_khoa_lai(c, n):
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    await _x(c, "UPDATE admission_quota_table SET status = 'draft', locked_by_user_id = NULL, locked_at = NULL, version = version + 1")
    await khoa_bang_chi_tieu(c, NAM, n.A)
    return sid, luot, n.A


XOA_HOC_VU = "DELETE FROM offering_academic_info WHERE id = :a"


async def hoc_vu_co_chi_tieu(c, n, chi_tieu: int) -> int:
    """Học vụ có chỉ tiêu mà chưa ai dùng (không đường xét, không nhóm, không điểm sàn): mở bảng, thêm, khoá lại."""
    await _x(c, MO_BANG % ", version = version + 1")
    ai = await _hoc_vu_moi(c, n, 9, annual_admission_quota=chi_tieu)
    await khoa_bang_chi_tieu(c, NAM, n.A)
    return ai


async def _xoa_han_hoc_vu_trong_chi_tieu(c, n):
    """Bảng đang khoá vẫn xoá được học vụ chưa có chỉ tiêu: bảng vẫn khoá, vẫn số phiên bản cũ, chỉ dấu chỉ tiêu khác."""
    ai = await _hoc_vu_moi(c, n, 9)
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    truoc = await _bang(c)
    await _x(c, XOA_HOC_VU, a=ai)
    assert await _bang(c) == truoc and truoc[0] == "locked"
    return sid, luot, n.A


async def _them_hoc_vu_trong_chi_tieu(c, n):
    """Bảng đang khoá vẫn thêm được học vụ chưa có chỉ tiêu; phần mềm coi lượt kiểm trước đó là đã cũ, CSDL cũng vậy."""
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    await _hoc_vu_moi(c, n, 9)
    return sid, luot, n.A


async def _bang(c) -> tuple:
    return tuple((await _x(c, "SELECT status, version FROM admission_quota_table WHERE academic_year = :y", y=NAM)).one())


async def _lan_xet_tang_phien_ban(c, n):
    sid = await lan_xet(c, n)
    de = await de_xuat(c, sid, n.C, await luot_kiem(c, n, sid))
    await repo.update_session(c, sid, {"version": 2})
    return sid, await luot_khoa(c, n, sid, n.A, de), n.A


async def _luot_khoa_tinh_cho_phien_cu(c, n):
    sid = await lan_xet(c, n)
    await repo.update_session(c, sid, {"version": 2})
    de = await de_xuat(c, sid, n.C, await luot_kiem(c, n, sid))
    return sid, await luot_khoa(c, n, sid, n.A, de, phien=1), n.A


async def _bang_luot_kiem(c, n):
    sid = await lan_xet(c, n)
    kiem, _, _ = await san_khoa(c, n, sid)
    return sid, kiem, n.A


async def _bang_de_xuat(c, n):
    sid = await lan_xet(c, n)
    _, de, _ = await san_khoa(c, n, sid)
    return sid, de, n.C


async def _luot_khoa_chua_xong(c, n):
    sid = await lan_xet(c, n)
    de = await de_xuat(c, sid, n.C, await luot_kiem(c, n, sid))
    return sid, await mo_luot_khoa(c, n, sid, n.A, de), n.A


async def _muon_luot_khoa(c, n):
    sid, khac = await lan_xet(c, n), await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    await them_em(c, khac, n.A, n.p[0])  # hai danh sách giống nhau: chỉ phép so lần xét của lượt là khác
    return khac, luot, n.A


async def _ho_so_khac_nam(c, n):
    """Em thứ hai không trúng: năm của hồ sơ phải đúng với MỌI em trong danh sách."""
    sid = await lan_xet(c, n)
    _, de, _ = await san_khoa(c, n, sid, n.p[:2])
    luot = await luot_khoa(c, n, sid, n.A, de, n.p[:2], loai=(n.p[1],))
    await _x(c, "UPDATE admission_profile SET academic_year = 2027 WHERE id = :p", p=n.p[1])
    return sid, luot, n.A


async def _ghi_ten_nguoi_khac(c, n):
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    return sid, luot, n.B


async def _em_da_trung_o_lan_khoa_khac(c, n):
    khac, sid = await lan_xet(c, n), await lan_xet(c, n)
    _, _, luot_khac = await san_khoa(c, n, khac)
    _, _, luot = await san_khoa(c, n, sid)
    assert await khoa(c, khac, luot_khac, n.A) is None
    return sid, luot, n.A


async def _de_xuat_cu(c, n, *, moi_da_xong: bool):
    """A đề xuất, rồi B đề xuất lại, rồi chính B khoá theo đề xuất CŨ của A."""
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    cu = await de_xuat(c, sid, n.A, kiem)
    if moi_da_xong:
        await de_xuat(c, sid, n.B, kiem)
    luot = await luot_khoa(c, n, sid, n.B, cu)
    if not moi_da_xong:  # mở sau lượt khoá: mỗi lần xét chỉ một lượt đang chạy
        await mo_de_xuat(c, sid, n.B, kiem)
    return sid, luot, n.B


async def _theo_de_xuat_cu(c, n):
    return await _de_xuat_cu(c, n, moi_da_xong=True)


async def _de_xuat_moi_con_do(c, n):
    return await _de_xuat_cu(c, n, moi_da_xong=False)


@pytest.mark.parametrize("dung", [
    _doi_san, _doi_so, _doi_so_nganh_khac, _them_em_sau_de_xuat, _danh_sach_rong_hon_luc_de_xuat, _thieu_em, _thua_em, _ma_bam_khac,
    _em_chua_kiem, _khong_em_trung, _ban_thu_ky_chon_them, _bang_con_nhap, _bang_con_nhap_luc_de_xuat, _bang_mo_roi_khoa_lai,
    _xoa_han_hoc_vu_trong_chi_tieu, _them_hoc_vu_trong_chi_tieu,
    _lan_xet_tang_phien_ban, _luot_khoa_tinh_cho_phien_cu, _bang_luot_kiem, _bang_de_xuat, _luot_khoa_chua_xong, _muon_luot_khoa,
    _ghi_ten_nguoi_khac, _theo_de_xuat_cu, _de_xuat_moi_con_do, _em_da_trung_o_lan_khoa_khac, _ho_so_khac_nam,
], ids=lambda f: f.__name__.lstrip("_"))
async def test_khoa_bi_chan(c, n, dung):
    sid, luot, nguoi = await dung(c, n)
    assert await khoa(c, sid, luot, nguoi) == (QLC36, None)


async def test_khoa_kem_sua_cot_khac_bi_chan(c, n):
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    them = ", old_decision_number = 'X', old_decision_date = '2026-01-01'"
    assert await khoa(c, sid, luot, n.A, them) == (QLC36, None)
    assert await khoa(c, sid, luot, n.A) is None


async def test_khoa_theo_de_xuat_moi_nhat_thi_duoc(c, n):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    await de_xuat(c, sid, n.A, kiem)
    moi = await de_xuat(c, sid, n.B, kiem)
    assert await khoa(c, sid, await luot_khoa(c, n, sid, n.A, moi), n.A) is None


async def test_em_da_bo_ra_va_em_dua_lai_khong_can_khoa(c, n):
    """Em đã bỏ khỏi danh sách trước khi kiểm (nay hồ sơ ở năm khác), và em bỏ rồi đưa lại sau đề xuất: tập em không đổi."""
    sid = await lan_xet(c, n)
    await them_em(c, sid, n.A, *n.p[:2])
    await bo_em(c, sid, n.A, n.p[1])
    _, _, luot = await san_khoa(c, n, sid)
    await _x(c, "UPDATE admission_profile SET academic_year = 2027 WHERE id = :p", p=n.p[1])
    await bo_em(c, sid, n.A, n.p[0])
    await them_em(c, sid, n.A, n.p[0])
    assert await khoa(c, sid, luot, n.A) is None


async def test_admin_dieu_chinh_sau_de_xuat_van_khoa_duoc(c, n):
    sid = await lan_xet(c, n)
    kiem, _, luot = await san_khoa(c, n, sid)
    for loai, ly_do in (("admin_add", "thử"), ("admin_remove", "thử"), ("clear_admin", None)):
        assert await chon(c, n, sid, kiem, loai, 7001, ly_do) is None
    assert await khoa(c, sid, luot, n.A) is None


# ── Quyết định cũ: sửa được bằng nút bấm mà không tăng ``version`` ─────────────────────────────────────────────────────────────────
async def _doi_quyet_dinh_sau_de_xuat(c, n, truoc, *sau, kieu_ngay=None):
    sid = await lan_xet(c, n)
    await dat_quyet_dinh(c, sid, truoc)
    _, _, luot = await san_khoa(c, n, sid)
    for qd in sau:
        await dat_quyet_dinh(c, sid, qd)
    assert (await _x(c, "SELECT version FROM admission_review_session WHERE id = :s", s=sid)).scalar_one() == 1
    if kieu_ngay:
        await _x(c, "SELECT set_config('DateStyle', :k, true)", k=kieu_ngay)
    return await khoa(c, sid, luot, n.A)


@pytest.mark.parametrize("truoc, sau", [
    (SO_CU, SO_MOI), (SO_CU, (SO_MOI[0], SO_CU[1])), (SO_CU, (SO_CU[0], SO_MOI[1])), (None, SO_CU), (SO_CU, None),
], ids=["doi_ca_cap", "chi_doi_so", "chi_doi_ngay", "gan", "go"])
async def test_quyet_dinh_cu_doi_sau_de_xuat_thi_khong_khoa_duoc(c, n, truoc, sau):
    assert await _doi_quyet_dinh_sau_de_xuat(c, n, truoc, sau) == (QLC36, None)


@pytest.mark.parametrize("truoc, sau, kieu_ngay", [
    (SO_CU, (), None), (None, (), None), (SO_CU, (), "German, DMY"), (SO_CU, (SO_MOI, SO_CU), None),
], ids=["con_nguyen", "chua_gan", "csdl_in_ngay_kieu_khac", "doi_roi_tra_lai"])
async def test_quyet_dinh_cu_nhu_luc_de_xuat_thi_khoa_duoc(c, n, truoc, sau, kieu_ngay):
    assert await _doi_quyet_dinh_sau_de_xuat(c, n, truoc, *sau, kieu_ngay=kieu_ngay) is None


@pytest.mark.parametrize("khoa_thieu", KHOA_PHAI_SO)
async def test_de_xuat_thieu_mot_khoa_so_lieu_thi_khong_khoa_duoc(c, n, khoa_thieu):
    sid = await lan_xet(c, n)
    await ghi_san(c, n, sid, {n.x[0]: "15"})
    await ghi_so(c, n, sid, {n.x[0]: 1}, {"Điện lạnh": 2})
    de = await de_xuat(c, sid, n.C, await luot_kiem(c, n, sid), bo_khoa=(khoa_thieu,))
    assert await khoa(c, sid, await luot_khoa(c, n, sid, n.A, de), n.A) == (QLC36, None)


# ═══════════════════════════════════════════ sinh ra đã khoá; đang khoá; mở khoá ═══════════════════════════════════════════
_COT_SINH = "INSERT INTO admission_review_session (id, academic_year, admission_round_id, seq_no, status, created_by_user_id, scope_kind, " \
            "lock_run_id, locked_by_user_id, locked_at) VALUES (90, :y, :r, 90, 'locked', :u, 'list', 900, :u, now())"


@pytest.mark.parametrize("cau", [
    _COT_SINH,
    # Một câu ghi cả hai bảng: khoá ngoại vòng giữa lần xét và lượt chỉ kiểm ở cuối câu nên không chặn được.
    "WITH s AS (" + _COT_SINH + " RETURNING id) INSERT INTO admission_review_run (id, session_id, kind, status, rule_version, "
    "requested_by_user_id, started_at, inputs) SELECT 900, s.id, 'evaluate', 'running', 'gia', :u, now(), CAST(:i AS jsonb) FROM s",
], ids=["chen_thang", "kem_luot_trong_mot_cau"])
async def test_chen_thang_lan_xet_da_khoa_bi_chan(c, n, cau):
    assert await _loi(c, cau, y=NAM, r=n.dot, u=n.A, i='{"scope_kind": "list"}') == (QLC36, None)


DANG_KHOA = {
    "sua_quyet_dinh_cu": (QLC36, "UPDATE admission_review_session SET old_decision_number = 'X', old_decision_date = '2026-01-01' WHERE id = :s"),
    "tang_phien_ban": (QLC36, "UPDATE admission_review_session SET version = version + 1 WHERE id = :s"),
    "huy": (QLC36, "UPDATE admission_review_session SET status = 'cancelled', lock_run_id = NULL, locked_by_user_id = NULL, locked_at = NULL, "
                   "cancelled_by_user_id = :u, cancelled_at = now(), cancel_reason = 'thử' WHERE id = :s"),
    "them_em": (QLC02, "INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id) "
                       "VALUES (:s, 2026, :moi, :u)"),
    "bo_em": (QLC02, "UPDATE admission_review_session_member SET removed_at = now(), removed_by_user_id = :u, remove_reason = 'thử' "
                     "WHERE session_id = :s"),
    "ghi_san": (QLC02, "INSERT INTO admission_review_floor (session_id, academic_year, offering_academic_info_id, floor_score, "
                       "updated_by_user_id) VALUES (:s, 2026, :a, 15, :u)"),
    "ghi_so": (QLC02, "INSERT INTO admission_review_session_cap (session_id, offering_academic_info_id, max_admissions, updated_by_user_id) "
                      "VALUES (:s, :a, 1, :u)"),
}


@pytest.mark.parametrize("ten", DANG_KHOA)
async def test_dang_khoa_thi_khong_sua(c, n, ten):
    ma, cau = DANG_KHOA[ten]
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    ts = {k: v for k, v in {"s": sid, "u": n.A, "moi": n.p[1], "a": n.x[0]}.items() if ":" + k in cau}
    await biet_pham_vi(c)
    assert await _loi(c, cau, **ts) is None  # đối chứng: còn nháp thì ghi được
    assert await khoa(c, sid, luot, n.A) is None
    assert await _loi(c, cau, **ts) == (ma, None)


async def test_dang_khoa_thi_khong_them_de_xuat_hay_lua_chon(c, n):
    sid, kiem, _, _ = await da_khoa(c, n)
    sp = await c.begin_nested()
    with pytest.raises(DBAPIError) as e:
        await de_xuat(c, sid, n.B, kiem)
    await sp.rollback()
    assert db_error_codes(e.value) == (QLC02, None)
    assert await chon(c, n, sid, kiem, "admin_remove", 7001, "thử") == (QLC02, None)


@pytest.mark.parametrize("kw", [
    dict(them=""),
    dict(them=", version = version + 1, old_decision_number = 'X', old_decision_date = '2026-01-01'"),
    dict(luc="NULL"),
], ids=["khong_tang_phien_ban", "sua_kem_cot_khac", "khong_ghi_gio_mo"])
async def test_mo_khoa_sai_cot_bi_chan(c, n, kw):
    sid, *_ = await da_khoa(c, n)
    assert await mo(c, sid, n.A, **kw) == (QLC36, None)
    assert await mo(c, sid, n.A) is None


# ── Dấu mở khoá (ai, lúc nào, vì sao): chỉ câu mở khoá ghi được ─────────────────────────────────────────────────────────────────
DAU_MO = "unlocked_by_user_id = :u, unlocked_at = now(), unlock_reason = 'thử'"


async def test_lan_xet_moi_khong_mang_san_dau_mo_khoa(c, n):
    cau = (
        "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind, unlocked_by_user_id, "
        "unlocked_at, unlock_reason) VALUES (:y, :r, 91, :u, 'list', %s)"
    )
    assert await _loi(c, cau % "NULL, NULL, NULL", y=NAM, r=n.dot, u=n.A) is None  # đối chứng
    assert await _loi(c, cau % ":u, now(), 'thử'", y=NAM, r=n.dot, u=n.A) == (QLC36, None)


@pytest.mark.parametrize("cau", [
    "UPDATE admission_review_session SET " + DAU_MO + " WHERE id = :s",
    HUY.replace("SET ", "SET unlocked_by_user_id = :u, unlocked_at = now(), unlock_reason = 'thử', ", 1),
], ids=["ghi_thang", "kem_luc_huy"])
async def test_lan_xet_chua_khoa_khong_ghi_duoc_dau_mo_khoa(c, n, cau):
    """Dấu mở khoá không có lượt khoá đứng sau thì hạ cấp không nhận ra để dừng, và người đọc tưởng lần xét từng khoá."""
    assert await _loi(c, cau, u=n.A, s=await lan_xet(c, n)) == (QLC36, None)


@pytest.mark.parametrize("dat", [
    "unlock_reason = 'lý do khác'", "unlocked_by_user_id = :b", "unlocked_at = now() + interval '1 day'",
    "unlocked_by_user_id = NULL, unlocked_at = NULL, unlock_reason = NULL",
], ids=["doi_ly_do", "doi_nguoi", "doi_gio", "xoa_dau"])
async def test_dau_mo_khoa_da_ghi_thi_khong_sua(c, n, dat):
    sid, *_ = await da_khoa(c, n)
    assert await mo(c, sid, n.A) is None
    ts = {"s": sid, **({"b": n.B} if ":b" in dat else {})}
    assert await _loi(c, "UPDATE admission_review_session SET %s WHERE id = :s" % dat, **ts) == (QLC36, None)
    assert await _loi(c, "UPDATE admission_review_session SET version = version + 1 WHERE id = :s", s=sid) is None  # đối chứng


# ═══════════════════════════════════════════ bảng chỉ tiêu, học vụ khi còn lần xét khoá ═══════════════════════════════════════════
@pytest.mark.parametrize("cau, ma", [
    ("UPDATE admission_quota_table SET status = 'draft', locked_by_user_id = NULL, locked_at = NULL, version = version + 1 "
     "WHERE academic_year = 2026", (QLC39, None)),
    ("DELETE FROM admission_quota_table WHERE academic_year = 2026", (QLC01, None)),
], ids=["mo_bang", "xoa_bang"])
async def test_bang_chi_tieu_khi_con_lan_xet_khoa(c, n, cau, ma):
    await da_khoa(c, n)
    assert await _loi(c, cau) == ma


TRAO_NAM = (
    "WITH ra AS (UPDATE admission_quota_table SET academic_year = 2099 WHERE academic_year = 2026 RETURNING 1) "
    "UPDATE admission_quota_table SET academic_year = 2026 WHERE academic_year = 2027 AND (SELECT count(*) FROM ra) = 1"
)


@pytest.mark.parametrize("cau", ["UPDATE admission_quota_table SET academic_year = 2099 WHERE academic_year = 2026", TRAO_NAM],
                         ids=["doi_nam", "trao_cho_bang_nam_khac"])
async def test_nam_cua_bang_chi_tieu_khong_doi(c, n, cau):
    """Trao hai bảng cho nhau trong một câu thì khoá ngoại của lần xét không thấy gì: cuối câu vẫn có bảng của năm ấy, mà là bảng khác."""
    await _x(c, "INSERT INTO admission_quota_table (academic_year) VALUES (2027) ON CONFLICT DO NOTHING")
    await lan_xet(c, n)
    assert await _loi(c, cau) == (QLC39, None)


async def test_con_lan_xet_thi_khong_xoa_duoc_bang_dang_nhap(c, n):
    """Xoá rồi chèn lại đúng số phiên bản cũ là cách thay bảng mà số phiên bản không lộ ra."""
    await lan_xet(c, n)
    await _x(c, MO_BANG % ", version = version + 1")
    assert await _loi(c, "DELETE FROM admission_quota_table WHERE academic_year = 2026") == (
        KHOA_NGOAI, "fk_admission_review_session_quota_table"
    )


@pytest.mark.parametrize("dang", ["dang_khoa", "dang_nhap"])
@pytest.mark.parametrize("them, duoc", [
    ("version = version - 1", False), ("version = version", True), ("version = version + 1", True),
], ids=["lui_so", "giu_so", "tang_so"])
async def test_so_phien_ban_cua_bang_chi_tang(c, n, dang, them, duoc):
    """Đề xuất nhận ra bảng đã mở nhờ số phiên bản: lùi được số thì mở bảng, sửa trần, khoá lại rồi đặt lại số cũ là đề xuất cũ vẫn khoá được."""
    if dang == "dang_nhap":
        await _x(c, MO_BANG % ", version = version + 1")
    assert await _loi(c, "UPDATE admission_quota_table SET %s WHERE academic_year = 2026" % them) == (None if duoc else (QLC39, None))


@pytest.mark.parametrize("them, duoc", [("", False), (", version = version - 1", False), (", version = version + 1", True)],
                         ids=["giu_so", "lui_so", "tang_so"])
async def test_mo_bang_phai_tang_so_phien_ban(c, n, them, duoc):
    """Kể cả khi không lần xét nào đang khoá."""
    assert await _loi(c, MO_BANG % them) == (None if duoc else (QLC39, None))


async def _hoc_vu_moi(c, n, so: int, **cot) -> int:
    """Học vụ không có đường xét, chỉ tiêu hay nhóm nào: chỉ điểm sàn / dòng số mới giữ chân nó. ``cot`` ghi đè từng cột."""
    mp = (await _x(c, "SELECT program_id FROM program_offering WHERE id = :o", o=n.x[1])).scalar_one()
    po = await chen(c, "program_offering", offering_type="gia_moi_%d" % so, is_active=True, program_id=mp)
    return await chen(c, "offering_academic_info", **{"academic_year": NAM, "is_published": True, "offering_id": po, **cot})


async def test_dau_chi_tieu_cua_trigger_bang_dau_cua_phan_mem(c, n):
    """Hai bên tính bằng hai ngôn ngữ. Đủ ca dễ lệch: chưa có chỉ tiêu, chỉ tiêu 0, đã xoá mềm, số thứ tự 999999 đứng trước 1000000 (xếp theo
    chữ thì ngược), và học vụ của năm khác thì không tính."""
    await _x(c, MO_BANG % ", version = version + 1")
    for so, cot in enumerate((
        dict(id=999999, annual_admission_quota=0), dict(id=1000000, annual_admission_quota=12), dict(id=1000001),
        dict(id=1000002, annual_admission_quota=5, is_deleted=True), dict(id=1000003, is_deleted=True),
        dict(id=1000004, annual_admission_quota=9, academic_year=2027),
    ), start=20):
        await _hoc_vu_moi(c, n, so, **cot)
    await khoa_bang_chi_tieu(c, NAM, n.A)
    sid = await lan_xet(c, n)
    _, _, luot = await san_khoa(c, n, sid)
    assert await khoa(c, sid, luot, n.A) is None


@pytest.mark.parametrize("cau", [
    XOA_HOC_VU, "DELETE FROM program_offering WHERE id = (SELECT offering_id FROM offering_academic_info WHERE id = :a)",
    "UPDATE offering_academic_info SET id = id + 1000000 WHERE id = :a",
], ids=["xoa_han", "xoa_day_chuyen_tu_nganh", "doi_id"])
@pytest.mark.parametrize("bang, chi_tieu, duoc", [("khoa", 7, False), ("khoa", 0, False), ("khoa", None, True), ("nhap", 7, True)],
                         ids=["bang_khoa", "chi_tieu_0", "chua_co_chi_tieu", "bang_nhap"])
async def test_hoc_vu_co_chi_tieu_khong_bien_mat_khi_bang_da_khoa(c, n, cau, bang, chi_tieu, duoc):
    """Ba câu cùng làm một học vụ có chỉ tiêu rời khỏi bảng số mà không đụng cột nào trigger GĐ2-F1 theo dõi. Chỉ tiêu 0 khác chưa có."""
    ai = await _hoc_vu_moi(c, n, 9) if chi_tieu is None else await hoc_vu_co_chi_tieu(c, n, chi_tieu)
    if bang == "nhap":
        await _x(c, MO_BANG % ", version = version + 1")
    assert await _loi(c, cau, a=ai) == (None if duoc else (QLC01, None))


DOI_NAM = "UPDATE offering_academic_info SET academic_year = 2027 WHERE id = :a"


async def test_dang_khoa_thi_hoc_vu_co_diem_san_khong_doi_nam(c, n):
    ai = await _hoc_vu_moi(c, n, 1)
    sid = await lan_xet(c, n)
    await ghi_san(c, n, sid, {ai: "15"})
    _, _, luot = await san_khoa(c, n, sid)
    assert await _loi(c, DOI_NAM, a=ai) == (KHOA_NGOAI, "fk_admission_review_floor_oai")
    assert await khoa(c, sid, luot, n.A) is None
    assert await _loi(c, DOI_NAM, a=ai) == (KHOA_NGOAI, "fk_admission_review_floor_oai")
    assert await _loi(c, "DELETE FROM admission_review_floor WHERE offering_academic_info_id = :a", a=ai) == (QLC02, None)


async def test_so_cua_lan_xet_da_huy_khong_can_viec_doi_nam(c, n):
    """Khoá ngoại của số chỉ theo id học vụ (huỷ lần xét giữ dòng số làm vết)."""
    ai = await _hoc_vu_moi(c, n, 2)
    sid = await lan_xet(c, n)
    await ghi_so(c, n, sid, {ai: 3})
    assert await chay(c, HUY, u=n.A, s=sid) is None
    assert await chay(c, DOI_NAM, a=ai) is None


async def test_bang_buoc_khoa_ghi_chi_co_khoa_ngoai_toi_bang_khong_tranh_chap(c):
    """Thêm khoá ngoại vào dòng kết quả (vd ở ``final_choice_id``) thì câu ghi phải chờ dòng nguyện vọng mà người khác đang giữ."""
    dich = (
        await _x(
            c,
            "SELECT DISTINCT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint WHERE contype = 'f' AND conrelid IN "
            "('admission_review_session'::regclass, 'admission_review_run'::regclass, 'admission_review_row'::regclass)",
        )
    ).all()
    assert {d for _, d in dich} == {
        "admission_review_session", "admission_review_run", '"user"', "admission_quota_table", "offering_admission_round",
    }
    assert [d for b, d in dich if b == "admission_review_row"] == ["admission_review_run"]


# ═══════════════════════════════════════════ lượt đề xuất, lượt khoá ═══════════════════════════════════════════
async def _loi_cua(c, viec):
    sp = await c.begin_nested()
    try:
        await viec()
    except DBAPIError as e:
        await sp.rollback()
        return db_error_codes(e)
    await sp.rollback()
    return None


async def test_nguoi_de_xuat_khong_tu_khoa(c, n):
    sid = await lan_xet(c, n)
    de = await de_xuat(c, sid, n.B, await luot_kiem(c, n, sid))
    assert await _loi_cua(c, lambda: mo_luot_khoa(c, n, sid, n.B, de)) == (QLC37, None)
    assert await _loi_cua(c, lambda: mo_luot_khoa(c, n, sid, n.A, de)) is None


@pytest.mark.parametrize("cot", ["requested_by_user_id", "based_on_run_id", "inputs"])
async def test_luot_dang_chay_khong_doi_cot_goc(c, n, cot):
    """Không chặn thì B tạo lượt khoá theo đề xuất của A rồi đổi sang đề xuất của mình, hoặc đổi tên người, trước khi cho nó xong."""
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    de, de_khac = await de_xuat(c, sid, n.C, kiem), await de_xuat(c, sid, n.B, kiem)
    luot = await mo_luot_khoa(c, n, sid, n.A, de)
    moi = {"requested_by_user_id": ":v", "based_on_run_id": ":v", "inputs": "jsonb_set(inputs, '{session_version}', CAST(:v AS text)::jsonb)"}
    gia = {"requested_by_user_id": n.B, "based_on_run_id": de_khac, "inputs": "2"}
    cau = "UPDATE admission_review_run SET %s = %s WHERE id = :r" % (cot, moi[cot])
    assert await _loi(c, cau, v=gia[cot], r=luot) == (QLC37, None)
    assert await _loi_cua(c, lambda: luot_xong(c, luot)) is None  # đối chứng: cho lượt ấy xong thì được


@pytest.mark.parametrize("loai, dua_vao", [
    ("proposal", "kiem_hong"), ("proposal", "de_xuat"), ("lock", "kiem"), ("proposal", "kiem_lan_xet_khac"),
], ids=["de_xuat_dua_luot_hong", "de_xuat_dua_de_xuat", "khoa_dua_luot_kiem", "dua_luot_lan_xet_khac"])
async def test_dua_vao_luot_sai_bi_chan(c, n, loai, dua_vao):
    sid, khac = await lan_xet(c, n), await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    hong = await chen_luot(c, sid, "evaluate", n.A, await dau_vao_tu_csdl(c, sid))
    await _x(
        c,
        "UPDATE admission_review_run SET status = 'failed', finished_at = clock_timestamp(), duration_ms = 1, error_code = 'thu' WHERE id = :r",
        r=hong,
    )
    luot = {"kiem": kiem, "kiem_hong": hong, "de_xuat": await de_xuat(c, sid, n.C, kiem), "kiem_lan_xet_khac": kiem}[dua_vao]
    dich = khac if dua_vao == "kiem_lan_xet_khac" else sid
    dv = await dau_vao_tu_csdl(c, sid)
    moc = 0 if loai == "proposal" else None
    assert await _loi_cua(c, lambda: chen_luot(c, dich, loai, n.B, dv, dua_vao=luot, moc=moc)) == (QLC37, None)


async def _so_moi_nhat(c, sid: int) -> int:
    return (await _x(c, "SELECT coalesce(max(id), 0) FROM admission_review_selection WHERE session_id = :s", s=sid)).scalar_one()


@pytest.mark.parametrize("da_chon", [False, True], ids=["chua_chon_gi", "da_chon"])
@pytest.mark.parametrize("lech", [-1, 1, 1000])
async def test_moc_lua_chon_cua_de_xuat_la_dung_so_moi_nhat(c, n, da_chon, lech):
    """Bước khoá chỉ tìm lựa chọn có số LỚN HƠN mốc: đặt sẵn mốc cao thì lựa chọn ghi sau đề xuất không ai thấy. Lựa chọn của lần xét khác, dù
    ghi sau, không phải mốc."""
    sid, khac = await lan_xet(c, n), await lan_xet(c, n)
    kiem, kiem_khac = await luot_kiem(c, n, sid), await luot_kiem(c, n, khac)
    if da_chon:
        assert await chon(c, n, sid, kiem, "admit_over_major_quota", 7001) is None
    assert await chon(c, n, khac, kiem_khac, "admit_over_major_quota", 7001) is None
    moc, dv = await _so_moi_nhat(c, sid), await dau_vao_tu_csdl(c, sid)
    if not da_chon and lech < 0:
        moc, lech = 0, await _so_moi_nhat(c, khac)  # mốc âm thì CHECK đã cấm
    assert await _loi_cua(c, lambda: chen_luot(c, sid, "proposal", n.B, dv, dua_vao=kiem, moc=moc + lech)) == (QLC37, None)
    assert await _loi_cua(c, lambda: chen_luot(c, sid, "proposal", n.B, dv, dua_vao=kiem, moc=moc)) is None


# ═══════════════════════════════════════════ dòng kết quả ═══════════════════════════════════════════
@pytest.mark.parametrize("loai, cuoi", [("evaluate", "admitted"), ("proposal", None), ("lock", None)],
                         ids=["luot_kiem_mang_ket_qua", "de_xuat_co_dong", "luot_khoa_thieu_ket_qua"])
async def test_dong_khong_dung_loai_luot_bi_chan(c, n, loai, cuoi):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    if loai == "evaluate":
        luot = await chen_luot(c, sid, "evaluate", n.A, await dau_vao_tu_csdl(c, sid))
    elif loai == "proposal":
        luot = await mo_de_xuat(c, sid, n.C, kiem)
    else:
        luot = await chen_luot(c, sid, "lock", n.A, await dau_vao_tu_csdl(c, sid), dua_vao=await de_xuat(c, sid, n.C, kiem))
    assert await _loi_cua(c, lambda: chen_dong(c, luot, _em(n, n.p[1]), cuoi, per_choice=_nv(n))) == (QLC38, None)


@pytest.mark.parametrize("cot", [
    "final_choice_id", "final_offering_academic_info_id", "final_offering_id", "final_admission_path_id", "final_review_total",
])
async def test_nguyen_vong_cuoi_lech_mot_cot_bi_chan(c, n, cot):
    sid = await lan_xet(c, n)
    de = await de_xuat(c, sid, n.C, await luot_kiem(c, n, sid))
    luot = await chen_luot(c, sid, "lock", n.A, await dau_vao_tu_csdl(c, sid), dua_vao=de)
    khac = {"final_choice_id": 7002, "final_offering_academic_info_id": n.y[0], "final_offering_id": n.y[1],
            "final_admission_path_id": n.y[2], "final_review_total": Decimal("20.00")}
    lech = lambda: chen_dong(c, luot, _em(n, n.p[1]), "admitted", per_choice=_nv(n), sua={cot: khac[cot]})  # noqa: E731
    assert await _loi_cua(c, lech) == (QLC38, None)
    await chen_dong(c, luot, _em(n, n.p[0]), "admitted", per_choice=_nv(n))  # đối chứng: dòng khớp và dòng loại đều ghi được
    await chen_dong(c, luot, _em(n, n.p[2]), "excluded", per_choice=_nv(n))


# ═══════════════════════════════════════════ lựa chọn ═══════════════════════════════════════════
async def chon(c, n: Nen, sid: int, luot: int, loai: str, nv=None, ly_do=None, *, noi: bool = True):
    """Ghi một lựa chọn cho em đầu, tự nối sau dòng cuối như dịch vụ; trả ``(SQLSTATE, ràng buộc)`` hoặc ``None``."""
    cuoi = (
        await _x(c, "SELECT max(id) FROM admission_review_selection WHERE session_id = :s AND profile_id = :p", s=sid, p=n.p[0])
    ).scalar_one()
    return await chay(
        c,
        "INSERT INTO admission_review_selection (session_id, academic_year, profile_id, kind, choice_id, based_on_run_id, based_on_row_hash, "
        "decided_by_user_id, note, supersedes_id) VALUES (:s, 2026, :p, :k, :nv, :r, :h, :u, :l, :t)",
        s=sid, p=n.p[0], k=loai, nv=nv, r=luot, h=ROW_HASH, u=n.A, l=ly_do, t=cuoi if noi else None,
    )


async def test_so_cua_lua_chon_lon_hon_moi_dong_da_co_cua_lan_xet(c, n):
    """Mốc của đề xuất là một con số, nên lựa chọn ghi SAU phải mang số LỚN hơn. Số nhỏ hơn chỉ sai trong cùng một lần xét."""
    sid, khac = await lan_xet(c, n), await lan_xet(c, n)
    kiem, kiem_khac = await luot_kiem(c, n, sid), await luot_kiem(c, n, khac)
    nho = (await _x(c, "SELECT nextval('admission_review_selection_id_seq')")).scalar_one()
    assert await chon(c, n, sid, kiem, "admit_over_major_quota", 7001) is None
    assert await _so_moi_nhat(c, sid) > nho
    ghi = (
        "INSERT INTO admission_review_selection (id, session_id, academic_year, profile_id, kind, choice_id, based_on_run_id, "
        "based_on_row_hash, decided_by_user_id) VALUES (:i, :s, 2026, :p, 'admit_over_major_quota', 7001, :r, :h, :u)"
    )
    assert await chay(c, ghi, i=nho, s=sid, p=n.p[0], r=kiem, h=ROW_HASH, u=n.A) == (QLC22, None)
    assert await chay(c, ghi, i=nho, s=khac, p=n.p[0], r=kiem_khac, h=ROW_HASH, u=n.A) is None


async def _luot_kiem_duoi_san(c, n, sid: int) -> int:
    """Em không có nguyện vọng được xếp: một nguyện vọng dưới sàn (8001), một trượt cổng (8002)."""
    await them_em(c, sid, n.A, n.p[0])
    await biet_pham_vi(c)
    rid = await chen_luot(c, sid, "evaluate", n.A, await dau_vao_tu_csdl(c, sid))
    nv = [{**x, "choice_id": i, "status": t, "review_total": d}
          for x, (i, t, d) in zip(_nv(n), ((8001, "below_floor", "14.00"), (8002, "failed_gate", None)))]
    trong = dict.fromkeys(("considered_choice_id", "considered_display_order", "considered_offering_academic_info_id",
                           "considered_offering_id", "considered_admission_path_id", "review_total"))
    await chen_dong(c, rid, _em(n, n.p[0]), None, per_choice=nv, sua={**trong, "tab": "not_passed", "reason_codes": ["below_floor"]})
    await luot_xong(c, rid)
    return rid


@pytest.mark.parametrize("loai, nv, duoc", [
    ("admin_add", None, False),
    ("admin_add", 8002, False),
    ("admin_add", 9999, False),
    ("admin_add", 8001, True),
    ("admit_without_ethnic_bonus", 8001, True),
    ("keep_despite_inactive", 8001, True),
    ("exclude_this_session", 8001, False),
    ("admit_over_major_quota", 8001, False),
    ("exclude_this_session", None, True),
    ("admin_remove", None, True),
])
async def test_lua_chon_cua_em_duoi_san(c, n, loai, nv, duoc):
    sid = await lan_xet(c, n)
    kiem = await _luot_kiem_duoi_san(c, n, sid)
    assert await chon(c, n, sid, kiem, loai, nv, "thử") == (None if duoc else (QLC22, None))


@pytest.mark.parametrize("loai, nv, duoc", [
    ("admit_over_major_quota", 7001, True),
    ("admin_add", 7001, True),
    ("admin_add", 7002, False),
    ("admin_add", None, False),
    ("keep_despite_inactive", 7002, False),
    ("admin_remove", 7001, True),
])
async def test_lua_chon_cua_em_duoc_xep_phai_tro_dung_nguyen_vong_ay(c, n, loai, nv, duoc):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    assert await chon(c, n, sid, kiem, loai, nv, "thử") == (None if duoc else (QLC22, None))


@pytest.mark.parametrize("loai, ly_do, rang_buoc", [
    ("clear_seat", None, "ck_admission_review_selection_clear_supersedes"),
    ("admin_add", None, "ck_admission_review_selection_note_required"),
    ("admin_remove", None, "ck_admission_review_selection_note_required"),
    ("admin_swap", "thử", "ck_admission_review_selection_kind"),
])
async def test_rang_buoc_cua_lua_chon(c, n, loai, ly_do, rang_buoc):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    assert await chon(c, n, sid, kiem, loai, 7001, ly_do, noi=False) == (CHECK, rang_buoc)


async def test_lua_chon_chi_them_va_chi_dua_vao_luot_kiem(c, n):
    sid = await lan_xet(c, n)
    kiem = await luot_kiem(c, n, sid)
    de = await de_xuat(c, sid, n.C, kiem)
    assert await chon(c, n, sid, de, "admin_add", 7001, "thử") == (QLC22, None)
    assert await chon(c, n, sid, kiem, "admit_over_major_quota", 7001) is None
    assert await chon(c, n, sid, kiem, "clear_seat", 7001) is None
    assert await _loi(c, "UPDATE admission_review_selection SET note = 'khác'") == (QLC22, None)
    assert await _loi(c, "DELETE FROM admission_review_selection") == (QLC22, None)


# ═══════════════════════════════════════════ số trên giấy ═══════════════════════════════════════════
@pytest.mark.parametrize("a, ten, so, ma", [
    ("x", "Điện", 1, (CHECK, "ck_admission_review_session_cap_major")),
    (None, None, 1, (CHECK, "ck_admission_review_session_cap_major")),
    (None, "  ", 1, (CHECK, "ck_admission_review_session_cap_major")),
    ("y", None, -1, (CHECK, "ck_admission_review_session_cap_max")),
    ("x", None, 1, (TRUNG, "uq_admission_review_session_cap_academic_info")),
    (None, "Điện lạnh", 1, (TRUNG, "uq_admission_review_session_cap_label")),
    ("y", None, 0, None),
], ids=["ca_hoc_vu_lan_ten", "khong_co_gi", "ten_trang", "so_am", "trung_hoc_vu", "trung_ten", "hop_le"])
async def test_rang_buoc_cua_so_tren_giay(c, n, a, ten, so, ma):
    sid = await lan_xet(c, n)
    await ghi_so(c, n, sid, {n.x[0]: 10}, {"Điện lạnh": 2})
    hoc_vu = {"x": n.x[0], "y": n.y[0], None: None}[a]
    assert await _loi(c, CHEN_SO, s=sid, a=hoc_vu, t=ten, m=so, u=n.A) == ma


async def test_so_tren_giay_chi_cho_lan_xet_theo_danh_sach(c, n):
    sid = await lan_xet(c, n, pham_vi="year")
    assert await _loi(c, CHEN_SO, s=sid, a=n.x[0], t=None, m=1, u=n.A) == (QLC45, None)


@pytest.mark.parametrize("cau", [
    "INSERT INTO admission_review_session_cap (session_id, major_label, max_admissions, updated_by_user_id) VALUES (:khoa, 'Mới', 1, :u)",
    "UPDATE admission_review_session_cap SET session_id = :khoa WHERE session_id = :nhap",
    "UPDATE admission_review_session_cap SET session_id = :nhap WHERE session_id = :khoa",
    "UPDATE admission_review_session_cap SET max_admissions = 9 WHERE session_id = :khoa",
    "DELETE FROM admission_review_session_cap WHERE session_id = :khoa",
], ids=["them", "doi_tu_lan_xet_nhap_vao", "doi_sang_lan_xet_nhap", "sua", "xoa"])
@pytest.mark.parametrize("trang_thai", ["locked", "cancelled"])
async def test_so_cua_lan_xet_khong_con_nhap_thi_khong_ghi(c, n, cau, trang_thai):
    sid, nhap = await lan_xet(c, n), await lan_xet(c, n)
    await ghi_so(c, n, sid, ten={"Điện lạnh": 2})
    await ghi_so(c, n, nhap, ten={"Hàn": 1})
    ts = {k: v for k, v in {"khoa": sid, "nhap": nhap, "u": n.A}.items() if ":" + k in cau}
    await biet_pham_vi(c)
    assert await _loi(c, cau, **ts) is None
    if trang_thai == "locked":
        _, _, luot = await san_khoa(c, n, sid)
        assert await khoa(c, sid, luot, n.A) is None
    else:
        assert await chay(c, HUY, u=n.A, s=sid) is None
    assert await _loi(c, cau, **ts) == (QLC02, None)


# ═══════════════════════════════════════════ danh sách: dấu "đưa nhầm" ═══════════════════════════════════════════
SUA_EM = "UPDATE admission_review_session_member SET "
BO = "removed_at = now(), removed_by_user_id = :u, remove_reason = 'thử'"


async def _dong_da_bo(c, n: Nen, *, dau: str = "") -> int:
    sid = await lan_xet(c, n)
    await them_em(c, sid, n.A, n.p[0])
    await _x(c, SUA_EM + BO + dau + " WHERE session_id = :s", u=n.A, s=sid)
    return sid


async def test_dau_dua_nham_chi_ghi_luc_bo(c, n):
    sid = await lan_xet(c, n)
    them = ("INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id, removed_as_mistake) "
            "VALUES (:s, 2026, :p, :u, true)")
    assert await _loi(c, them, s=sid, p=n.p[0], u=n.A) == (CHECK, "ck_admission_review_session_member_mistake")
    await them_em(c, sid, n.A, n.p[0])
    assert await _loi(c, SUA_EM + "removed_as_mistake = true") == (QLC30, None)
    assert await chay(c, SUA_EM + BO + ", removed_as_mistake = true", u=n.A) is None


async def test_dong_da_bo_dinh_chinh_duoc_dau_hai_chieu_ke_ca_khi_em_da_chuyen_nam(c, n):
    await _dong_da_bo(c, n)
    await _x(c, "UPDATE admission_profile SET academic_year = 2027 WHERE id = :p", p=n.p[0])
    cot_khac = "SELECT to_jsonb(m) - 'removed_as_mistake' FROM admission_review_session_member m"
    truoc = (await _x(c, cot_khac)).scalar_one()
    for dau in ("true", "false"):
        assert await chay(c, SUA_EM + "removed_as_mistake = " + dau) is None
    assert (await _x(c, cot_khac)).scalar_one() == truoc


@pytest.mark.parametrize("sua", [
    "id = id + 100", "session_id = :khac", "academic_year = 2027", "profile_id = :moi", "added_by_user_id = :u2",
    "added_at = added_at - interval '1 day'", "removed_by_user_id = :u2", "removed_at = removed_at - interval '1 day'",
    "remove_reason = 'lý do khác'",
])
async def test_dong_da_bo_khong_doi_duoc_cot_nao_khac(c, n, sua):
    await _dong_da_bo(c, n)
    khac = await lan_xet(c, n)
    ts = {k: v for k, v in {"khac": khac, "moi": n.p[1], "u2": n.B}.items() if ":" + k in sua}
    assert await _loi(c, SUA_EM + "removed_as_mistake = true, " + sua, **ts) == (QLC30, None)


@pytest.mark.parametrize("cau", [
    SUA_EM + "removed_at = NULL, removed_by_user_id = NULL, remove_reason = NULL, removed_as_mistake = false",
    "DELETE FROM admission_review_session_member",
], ids=["dua_ve_dang_co", "xoa"])
async def test_dong_da_bo_khong_dua_ve_va_khong_xoa(c, n, cau):
    await _dong_da_bo(c, n, dau=", removed_as_mistake = true")
    assert await _loi(c, cau) == (QLC30, None)


@pytest.mark.parametrize("trang_thai", ["locked", "cancelled"])
async def test_lan_xet_khong_con_nhap_thi_khong_sua_dau(c, n, trang_thai):
    sid = await _dong_da_bo(c, n)
    doi = SUA_EM + "removed_as_mistake = NOT removed_as_mistake WHERE profile_id = :p AND removed_at IS NOT NULL"
    _, _, luot = await san_khoa(c, n, sid, (n.p[1],))
    assert await _loi(c, doi, p=n.p[0]) is None
    if trang_thai == "locked":
        assert await khoa(c, sid, luot, n.A) is None
    else:
        await biet_pham_vi(c)
        assert await chay(c, HUY, u=n.A, s=sid) is None
    assert await _loi(c, doi, p=n.p[0]) == (QLC02, None)
