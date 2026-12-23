# -*- coding: utf-8 -*-
"""S1 "lần xét theo danh sách" — ràng buộc CSDL, đo bằng câu SQL TRỰC TIẾP (không qua dịch vụ; dịch vụ chỉ là lớp phụ). Tầng chủ sở
hữu: trigger ``app/models/admission_review_member_ddl.py`` + CHECK / chỉ mục một phần / khoá ngoại của
``app/models/admission_review_member.py`` và ``admission_review.py``. Thiết kế bản 4 §5.9 mục 9.

Mỗi ca kiểm MỘT bất biến; lỗi so bằng (SQLSTATE, tên ràng buộc) — không đọc chữ thông báo. Ca "bị chặn" có ca đối chứng ở đầu tệp:
cùng câu ghi, dữ liệu hợp lệ ⇒ chạy được. Dữ liệu GIẢ, một giao dịch, lùi khi ra (fixture ``c``).
"""
import json
from datetime import date

import pytest
from sqlalchemy.exc import DBAPIError

from tests.integration.test_gd2b_rang_buoc_db import HUY, XONG, _dem, _dot, _huy, _lan_xet, _loi, _nguoi, _san
from tests.integration.test_quota_occupancy_db import _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration

NAM = 2026
QLC02 = "QLC02"  # lần xét không còn nháp — CÙNG mã với điểm sàn (admission_review_assert_session_draft)
QLC30 = "QLC30"  # ghi danh sách sai luật / đổi phạm vi (admission_review_member_ddl.SQLSTATE_REVIEW_MEMBER_GUARD)
BANG = "admission_review_session_member"

THEM = (
    "INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id) "
    "VALUES (:s, :y, :p, :u) RETURNING id"
)
BO = (
    "UPDATE admission_review_session_member SET removed_at = now(), removed_by_user_id = :u, remove_reason = :ly_do "
    "WHERE id = :m"
)
CHEN_LAN_XET_DU = (
    "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind, "
    "old_decision_number, old_decision_date) VALUES (:y, :r, :s, :u, :k, :so, :ngay)"
)


# ── dựng dữ liệu ──────────────────────────────────────────────────────────────────────────────────────────────────────
async def _dau(c, gia="1"):
    """Dấu "biết phạm vi" mà repository đặt trước khi ghi (``admission_review_member_ddl.SCOPE_AWARE_SETTING``); chuỗi rỗng = gỡ dấu."""
    await _x(c, "SELECT set_config('qlts.review_scope_aware', :g, true)", g=gia)


async def _danh_sach(c, *, so=1, nam=NAM, dot=None) -> int:
    """Một lần xét nháp theo danh sách."""
    await _x(c, "INSERT INTO admission_quota_table (academic_year) VALUES (:y) ON CONFLICT (academic_year) DO NOTHING", y=nam)
    d = c.info["d"]
    return (
        await _x(
            c,
            "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind) "
            "VALUES (:y, :r, :s, :u, 'list') RETURNING id",
            y=nam, r=dot or d["vong"], s=so, u=d["nguoi"],
        )
    ).scalar_one()


def _ts_them(c, sid, pid, nam=NAM):
    return dict(s=sid, y=nam, p=pid, u=c.info["d"]["nguoi"])


async def _them(c, sid, pid) -> int:
    return (await _x(c, THEM, **_ts_them(c, sid, pid))).scalar_one()


def _ts_bo(c, mid, ly_do="Lý do thử"):
    return dict(m=mid, u=c.info["d"]["nguoi"], ly_do=ly_do)


async def _bo(c, mid):
    assert (await _x(c, BO, **_ts_bo(c, mid))).rowcount == 1


def _ts_lan_xet(c, **sua):
    d = c.info["d"]
    return {**dict(y=NAM, r=d["vong"], s=7, u=d["nguoi"], k="list", so=None, ngay=None), **sua}


# ── đối chứng ─────────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_doi_chung_them_bo_them_lai_deu_ghi_duoc(c):
    """Nếu câu ghi hợp lệ cũng đỏ thì mọi ca "bị chặn" dưới vô nghĩa. Thêm lại em đã bỏ ⇒ dòng MỚI, dòng cũ còn nguyên làm vết."""
    sid, pid = await _danh_sach(c), await _hs(c)
    m1 = await _them(c, sid, pid)
    await _bo(c, m1)
    m2 = await _them(c, sid, pid)
    dong = (await _x(c, "SELECT id, removed_at IS NULL FROM %s WHERE session_id = :s ORDER BY id" % BANG, s=sid)).all()
    assert [tuple(r) for r in dong] == [(m1, False), (m2, True)]


async def test_doi_chung_lan_xet_theo_danh_sach_co_quyet_dinh_cu_chen_duoc(c):
    await _danh_sach(c)
    assert await _loi(c, CHEN_LAN_XET_DU, **_ts_lan_xet(c, so="GIA-01/QĐ", ngay=date(2026, 9, 1))) is None


# ── trigger danh sách ─────────────────────────────────────────────────────────────────────────────────────────────────
async def test_them_vao_lan_xet_toan_nam_bi_chan(c):
    sid, pid = await _lan_xet(c), await _hs(c)
    assert (await _loi(c, THEM, **_ts_them(c, sid, pid)))[0] == QLC30


async def test_them_vao_lan_xet_da_huy_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    await _dau(c)
    await _huy(c, sid)
    assert (await _loi(c, THEM, **_ts_them(c, sid, pid)))[0] == QLC02


async def test_bo_em_cua_lan_xet_da_huy_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    mid = await _them(c, sid, pid)
    await _dau(c)
    await _huy(c, sid)
    assert (await _loi(c, BO, **_ts_bo(c, mid)))[0] == QLC02


async def test_xoa_dong_danh_sach_bi_chan(c):
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    assert (await _loi(c, "DELETE FROM %s WHERE id = :m" % BANG, m=mid))[0] == QLC30


async def test_xoa_dong_da_bo_cung_bi_chan(c):
    """Dòng đã bỏ là vết "ai bỏ, vì sao" — không xoá được kể cả khi em không còn trong danh sách."""
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    await _bo(c, mid)
    assert (await _loi(c, "DELETE FROM %s WHERE id = :m" % BANG, m=mid))[0] == QLC30


async def test_chen_thang_dong_o_dang_da_bo_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    cau = (
        "INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id, removed_at, "
        "removed_by_user_id, remove_reason) VALUES (:s, :y, :p, :u, now(), :u, 'Lý do thử')"
    )
    assert (await _loi(c, cau, **_ts_them(c, sid, pid)))[0] == QLC30


async def test_khoi_phuc_dong_da_bo_bi_chan(c):
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    await _bo(c, mid)
    cau = "UPDATE %s SET removed_at = NULL, removed_by_user_id = NULL, remove_reason = NULL WHERE id = :m" % BANG
    assert (await _loi(c, cau, m=mid))[0] == QLC30


async def test_sua_ly_do_cua_dong_da_bo_bi_chan(c):
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    await _bo(c, mid)
    assert (await _loi(c, "UPDATE %s SET remove_reason = 'Lý do khác' WHERE id = :m" % BANG, m=mid))[0] == QLC30


async def test_sua_dong_dang_co_ma_khong_bo_bi_chan(c):
    """Đổi tên người thêm trên dòng đang có (không phải thao tác bỏ) ⇒ chặn: dòng đang có chỉ có MỘT đường đổi."""
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    khac = await _nguoi(c, "s1_nguoi_khac")
    assert (await _loi(c, "UPDATE %s SET added_by_user_id = :u WHERE id = :m" % BANG, m=mid, u=khac))[0] == QLC30


@pytest.mark.parametrize("cot", ["profile_id", "session_id", "added_by_user_id", "added_at"])
async def test_vua_bo_vua_sua_cot_goc_bi_chan(c, cot):
    """Biến thể tinh vi: câu đúng là "bỏ em" nhưng kèm sửa cột gốc ⇒ vết trỏ sang em / lần xét / người khác."""
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    gia = {
        "profile_id": await _hs(c),
        "session_id": await _danh_sach(c, so=2),
        "added_by_user_id": await _nguoi(c, "s1_nguoi_khac"),
    }.get(cot)
    ve = "added_at = now() - interval '1 day'" if cot == "added_at" else "%s = :gia" % cot
    ts = {} if cot == "added_at" else {"gia": gia}
    cau = BO.replace(" WHERE", ", %s WHERE" % ve)
    assert (await _loi(c, cau, **_ts_bo(c, mid), **ts))[0] == QLC30


# ── trigger phạm vi ───────────────────────────────────────────────────────────────────────────────────────────────────
async def test_doi_pham_vi_toan_nam_thanh_danh_sach_bi_chan(c):
    sid = await _lan_xet(c)
    assert (await _loi(c, "UPDATE admission_review_session SET scope_kind = 'list' WHERE id = :s", s=sid))[0] == QLC30


async def test_doi_pham_vi_danh_sach_thanh_toan_nam_bi_chan(c):
    """Kể cả khi danh sách còn rỗng: đổi được là cả năm bị kiểm bằng một lần xét người dùng tưởng là nhỏ."""
    sid = await _danh_sach(c)
    await _dau(c)  # có dấu ⇒ chỉ còn đúng một lý do bị chặn: đổi phạm vi
    assert (await _loi(c, "UPDATE admission_review_session SET scope_kind = 'year' WHERE id = :s", s=sid))[0] == QLC30


# ── bản ứng dụng không biết phạm vi (ảnh trước S1 trên lược đồ mới) ────────────────────────────────────────────────────────────
TANG_VERSION = "UPDATE admission_review_session SET version = version + 1 WHERE id = :s"
#: Câu CUỐI của hai lệnh sửa lần xét ở ảnh trước S1: thay điểm sàn (tăng ``version``) và huỷ.
HAI_LENH_SUA = {"thay_diem_san": TANG_VERSION, "huy_lan_xet": HUY}


def _ts_lenh(c, ten, sid):
    return dict(s=sid) if ten == "thay_diem_san" else dict(s=sid, u=c.info["d"]["nguoi"])


@pytest.mark.parametrize("ten", sorted(HAI_LENH_SUA))
async def test_lan_xet_danh_sach_ban_co_dau_sua_duoc(c, ten):
    sid = await _danh_sach(c)
    await _dau(c)
    assert await _loi(c, HAI_LENH_SUA[ten], **_ts_lenh(c, ten, sid)) is None


@pytest.mark.parametrize("ten", sorted(HAI_LENH_SUA))
async def test_ban_khong_dau_sua_lan_xet_danh_sach_bi_chan_va_diem_san_con_nguyen(c, ten):
    """Codex R5. Ảnh cũ xoá điểm sàn TRƯỚC rồi mới sửa dòng lần xét, cùng giao dịch ⇒ chặn câu sau là lùi cả câu trước."""
    sid = await _danh_sach(c)
    await _san(c, sid)
    with pytest.raises(DBAPIError) as e:
        async with c.begin_nested():
            await _x(c, "DELETE FROM admission_review_floor WHERE session_id = :s", s=sid)
            await _x(c, HAI_LENH_SUA[ten], **_ts_lenh(c, ten, sid))
    assert e.value.orig.sqlstate == QLC30
    assert await _dem(c, "admission_review_floor", "session_id", sid) == 1


@pytest.mark.parametrize("gia", ["", "0", "true"])
async def test_dau_khac_chu_1_van_bi_chan(c, gia):
    sid = await _danh_sach(c)
    await _dau(c, gia)
    assert (await _loi(c, TANG_VERSION, s=sid))[0] == QLC30


@pytest.mark.parametrize("ten", sorted(HAI_LENH_SUA))
async def test_lan_xet_toan_nam_ban_khong_dau_van_sua_duoc(c, ten):
    sid = await _lan_xet(c)
    assert await _loi(c, HAI_LENH_SUA[ten], **_ts_lenh(c, ten, sid)) is None


# ── ràng buộc của bảng ────────────────────────────────────────────────────────────────────────────────────────────────
async def test_mot_em_hai_dong_dang_co_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    await _them(c, sid, pid)
    assert await _loi(c, THEM, **_ts_them(c, sid, pid)) == ("23505", "uq_admission_review_session_member_active")


async def test_mot_em_o_hai_lan_xet_ghi_duoc(c):
    """Có tên ở lần xét khác chỉ là CẢNH BÁO ở bước dán mã — không phải ràng buộc."""
    pid = await _hs(c)
    s1, s2 = await _danh_sach(c), await _danh_sach(c, so=2)
    await _them(c, s1, pid)
    assert await _loi(c, THEM, **_ts_them(c, s2, pid)) is None


async def test_bo_em_voi_ly_do_trang_bi_chan(c):
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    assert await _loi(c, BO, **_ts_bo(c, mid, "   ")) == ("23514", "ck_admission_review_session_member_removed")


async def test_bo_em_thieu_nguoi_bo_bi_chan(c):
    sid = await _danh_sach(c)
    mid = await _them(c, sid, await _hs(c))
    cau = "UPDATE %s SET removed_at = now(), remove_reason = 'Lý do thử' WHERE id = :m" % BANG
    assert await _loi(c, cau, m=mid) == ("23514", "ck_admission_review_session_member_removed")


async def test_nam_cua_dong_lech_nam_lan_xet_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    assert await _loi(c, THEM, **_ts_them(c, sid, pid, nam=NAM + 1)) == (
        "23503", "fk_admission_review_session_member_session",
    )


async def test_xoa_cung_ho_so_co_ten_trong_danh_sach_bi_chan(c):
    sid, pid = await _danh_sach(c), await _hs(c)
    await _them(c, sid, pid)
    assert await _loi(c, "DELETE FROM admission_profile WHERE id = :p", p=pid) == (
        "23503", "fk_admission_review_session_member_profile",
    )


# ── ba CHECK mới của lần xét ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "so, ngay",
    [("GIA-01/QĐ", None), (None, date(2026, 9, 1)), ("   ", date(2026, 9, 1))],
    ids=["co_so_thieu_ngay", "co_ngay_thieu_so", "so_trang"],
)
async def test_quyet_dinh_cu_phai_du_cap(c, so, ngay):
    await _danh_sach(c)
    assert await _loi(c, CHEN_LAN_XET_DU, **_ts_lan_xet(c, so=so, ngay=ngay)) == (
        "23514", "ck_admission_review_session_old_decision_pair",
    )


async def test_lan_xet_toan_nam_khong_mang_quyet_dinh_cu(c):
    await _danh_sach(c)
    assert await _loi(c, CHEN_LAN_XET_DU, **_ts_lan_xet(c, k="year", so="GIA-01/QĐ", ngay=date(2026, 9, 1))) == (
        "23514", "ck_admission_review_session_old_decision_scope",
    )


async def test_pham_vi_la_bi_chan(c):
    await _danh_sach(c)
    assert await _loi(c, CHEN_LAN_XET_DU, **_ts_lan_xet(c, k="month")) == ("23514", "ck_admission_review_session_scope_kind")


# ── trigger phạm vi của lượt ──────────────────────────────────────────────────────────────────────────────────────────
CHEN_LUOT = (
    "INSERT INTO admission_review_run (session_id, kind, status, rule_version, requested_by_user_id, started_at, inputs) "
    "VALUES (:s, 'evaluate', 'running', 'gd2c-list-1', :u, now(), CAST(:i AS jsonb)) RETURNING id"
)


def _ts_luot(c, sid, **pham_vi):
    return dict(s=sid, u=c.info["d"]["nguoi"], i=json.dumps({"academic_year": NAM, "floors": [], **pham_vi}))


async def test_doi_chung_luot_dung_pham_vi_chen_duoc(c):
    nam, ds = await _lan_xet(c, so=1), await _danh_sach(c, so=2)
    assert await _loi(c, CHEN_LUOT, **_ts_luot(c, nam)) is None
    assert await _loi(c, CHEN_LUOT, **_ts_luot(c, ds, scope_kind="list")) is None


@pytest.mark.parametrize("pham_vi", [{}, {"scope_kind": "year"}, {"scope_kind": None}], ids=["khong_co_khoa", "year", "null"])
async def test_luot_toan_nam_len_lan_xet_theo_danh_sach_bi_chan(c, pham_vi):
    """``khong_co_khoa`` là đúng thứ máy xét trước S1 ghi khi lùi ảnh ứng dụng mà giữ lược đồ."""
    sid = await _danh_sach(c)
    assert (await _loi(c, CHEN_LUOT, **_ts_luot(c, sid, **pham_vi)))[0] == QLC30


async def test_luot_theo_danh_sach_len_lan_xet_toan_nam_bi_chan(c):
    sid = await _lan_xet(c)
    assert (await _loi(c, CHEN_LUOT, **_ts_luot(c, sid, scope_kind="list")))[0] == QLC30


async def _danh_sach_da_kiem(c, **kw) -> int:
    """Lần xét danh sách nháp có một lượt đã xong."""
    sid = await _danh_sach(c, **kw)
    rid = (await _x(c, CHEN_LUOT, **_ts_luot(c, sid, scope_kind="list"))).scalar_one()
    await _x(c, XONG, r=rid)
    return sid


async def test_ban_khong_dau_chay_toan_nam_khi_co_danh_sach_da_kiem_bi_chan(c):
    """Codex R5: câu đọc "đang được xếp ở lần xét nháp khác" của ảnh cũ không lọc phạm vi ⇒ lượt toàn năm sẽ mang nhầm cờ của danh sách."""
    nam = await _lan_xet(c)
    await _danh_sach_da_kiem(c, so=2)
    assert (await _loi(c, CHEN_LUOT, **_ts_luot(c, nam)))[0] == QLC30


async def test_ban_co_dau_chay_toan_nam_khi_co_danh_sach_da_kiem_van_duoc(c):
    nam = await _lan_xet(c)
    await _danh_sach_da_kiem(c, so=2)
    await _dau(c)
    assert await _loi(c, CHEN_LUOT, **_ts_luot(c, nam)) is None


async def test_ban_khong_dau_chay_toan_nam_van_bi_chan_khi_danh_sach_da_kiem_vua_bi_huy(c):
    """Codex lần 3 V4: ảnh cũ đọc cờ từ danh sách còn nháp, danh sách bị huỷ, rồi ảnh cũ mới chèn lượt ⇒ lúc chèn không còn danh sách nháp
    nào mà cờ đã tính từ nó. Lượt đã xong thì không bao giờ mất ⇒ hỏi theo lượt, không theo trạng thái lần xét."""
    nam = await _lan_xet(c)
    sid = await _danh_sach_da_kiem(c, so=2)
    await _dau(c)
    await _huy(c, sid)
    await _dau(c, "")
    assert (await _loi(c, CHEN_LUOT, **_ts_luot(c, nam)))[0] == QLC30


@pytest.mark.parametrize("ca", ["danh_sach_chua_kiem_xong", "danh_sach_nam_khac", "toan_nam_khac_da_kiem"])
async def test_ban_khong_dau_chay_toan_nam_van_duoc_khi_khong_the_lan(c, ca):
    """Hàng rào chỉ chặn khi có kết quả danh sách để mà lẫn; ngoài ra ảnh cũ chạy toàn năm như thường."""
    nam = await _lan_xet(c)
    if ca == "danh_sach_chua_kiem_xong":
        await _x(c, CHEN_LUOT, **_ts_luot(c, await _danh_sach(c, so=2), scope_kind="list"))
    elif ca == "danh_sach_nam_khac":
        await _danh_sach_da_kiem(c, so=2, nam=NAM + 1, dot=await _dot(c, NAM + 1))
    else:
        rid = (await _x(c, CHEN_LUOT, **_ts_luot(c, await _lan_xet(c, so=2)))).scalar_one()
        await _x(c, XONG, r=rid)
    assert await _loi(c, CHEN_LUOT, **_ts_luot(c, nam)) is None


async def test_luot_cua_lan_xet_khong_co_van_bao_loi_khoa_ngoai(c):
    """Trigger không giành lỗi của khoá ngoại (23503)."""
    assert (await _loi(c, CHEN_LUOT, **_ts_luot(c, 2_147_480_000)))[0] == "23503"
