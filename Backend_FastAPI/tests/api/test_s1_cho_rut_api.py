# tests/api/test_s1_cho_rut_api.py
"""S1 — em ĐANG CHỜ RÚT trong lần xét theo danh sách (thiết kế bản 4 §4, §5.9 mục 7; owner chốt câu 103), chạy TRỌN LƯỢT qua API:
router → bộ nạp (câu đọc khoản học phí + phiếu hoàn đã chi) → máy xét → bảng kiểm.

Luật: còn đủ học phí học kỳ 1 (khoản ``paid`` / ``waived``) ⇒ vẫn xét, kèm cờ; đã hoàn một phần hay hoàn hết ⇒ chưa đủ điều kiện, ở CẢ
HAI chế độ cổng học phí. Khoản học phí được đặt đúng như kế toán để lại (mỗi lần chi hoàn giảm ``paid_amount`` rồi tính lại
``status``); phiếu hoàn chỉ dùng để chọn câu báo. Dữ liệu GIẢ. Mỗi ca một bất biến.
"""
from __future__ import annotations

import pytest
import pytest_asyncio

import app.database as csdl
from app.config import settings
from tests.api.gd2b_lan_xet_tro_giup import ho_so_xet, nen_lan_xet, sql
from tests.api.s1_tro_giup import (
    bang,
    chay_ok,
    dong_luot,
    lan_xet_san,
    ma_canh_bao,
    ma_muc,
    phieu_hoan,
    them_ok,
    theo_ho_so,
)

pytestmark = pytest.mark.integration

CO = "withdrawal_pending_unrefunded"
HAI_CHE_DO = pytest.mark.parametrize("che_do", ["legacy", "semester_hk1"])


@pytest_asyncio.fixture
async def nen(setup_test_database):
    """Một em đã nộp, đủ giấy, đã đóng đủ học phí học kỳ 1 (1.000 / 1.000), nay CHỜ RÚT."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["em"] = await ho_so_xet(conn, d, 43_001)
    await sql("UPDATE admission_profile SET status = 'withdrawal_pending' WHERE id = :p", p=d["em"])
    return d


async def _dat_hoc_phi(pid: int, trang_thai: str, da_dong: int) -> None:
    await sql(
        "UPDATE fee SET status = :t, paid_amount = :d WHERE admission_profile_id = :p AND fee_type = 'tuition'",
        t=trang_thai, d=da_dong, p=pid,
    )


async def _kiem(client, h, d):
    """Chạy trọn lượt cho danh sách một em. Trả (tóm tắt lượt, dòng máy xét, mục bảng kiểm)."""
    sid = await lan_xet_san(client, h, d)
    await them_ok(client, h, sid, [d["em"]], 2)
    run = await chay_ok(client, h, sid, 3)
    assert run["status"] == "done"
    return run["summary"], (await dong_luot(client, h, sid, run["id"]))[d["em"]], (await theo_ho_so(client, h, sid))[d["em"]]


def _dat_co_canh_bao(tom, dong, muc) -> None:
    assert (dong["tab"], dong["reason_codes"], CO in dong["flags"]) == ("auto", [], True), dong
    assert (muc["result"], ma_canh_bao(muc)) == ("passed_with_warning", [CO])
    assert tom["pool_total"] == 1


@HAI_CHE_DO
async def test_dong_du_chua_hoan_thi_dat_kem_co_va_nam_trong_tap_xet(client, admin_token_headers, nen, monkeypatch, che_do):
    monkeypatch.setattr(settings, "ADMISSION_FEE_GATE_MODE", che_do)
    _dat_co_canh_bao(*await _kiem(client, admin_token_headers, nen))


async def test_phieu_hoan_moi_duyet_chua_chi_thi_van_dat(client, admin_token_headers, admin_user_in_db, nen):
    await phieu_hoan(nen["em"], admin_user_in_db["id"], trang_thai="approved")
    _dat_co_canh_bao(*await _kiem(client, admin_token_headers, nen))


async def test_hoan_phan_dong_thua_thi_van_dat(client, admin_token_headers, admin_user_in_db, nen):
    """Đóng 1.200, hoàn 200 ⇒ khoản còn 1.000, vẫn ``paid``. Có phiếu hoàn ĐÃ CHI mà không trượt: phiếu hoàn không quyết đạt / trượt."""
    await phieu_hoan(nen["em"], admin_user_in_db["id"], trang_thai="refunded", so_tien="200")
    _dat_co_canh_bao(*await _kiem(client, admin_token_headers, nen))


@HAI_CHE_DO
async def test_hoan_mot_phan_thi_truot_dung_cau_o_ca_hai_che_do(
    client, admin_token_headers, admin_user_in_db, nen, monkeypatch, che_do
):
    """``semester_hk1`` cho khoản ``partial`` của em thường qua cổng — em chờ rút thì KHÔNG."""
    monkeypatch.setattr(settings, "ADMISSION_FEE_GATE_MODE", che_do)
    await _dat_hoc_phi(nen["em"], "partial", 600)
    await phieu_hoan(nen["em"], admin_user_in_db["id"], trang_thai="refunded", so_tien="400")
    _, dong, muc = await _kiem(client, admin_token_headers, nen)
    assert (dong["tab"], dong["reason_codes"]) == ("ineligible", ["withdrawal_fee_partly_refunded"])
    assert (muc["result"], [i["text"] for i in muc["issues"]]) == ("incomplete", ["Đang chờ rút, đã hoàn một phần"])


@HAI_CHE_DO
async def test_chua_dong_du_ma_chua_hoan_gi_thi_truot_cau_khac(client, admin_token_headers, nen, monkeypatch, che_do):
    monkeypatch.setattr(settings, "ADMISSION_FEE_GATE_MODE", che_do)
    await _dat_hoc_phi(nen["em"], "partial", 600)
    _, dong, muc = await _kiem(client, admin_token_headers, nen)
    assert (dong["tab"], dong["reason_codes"]) == ("ineligible", ["withdrawal_fee_short"])
    assert [i["text"] for i in muc["issues"]] == ["Đang chờ rút, học phí học kỳ 1 chưa đủ"]


async def test_chua_dong_du_phieu_hoan_moi_duyet_thi_khong_noi_da_hoan(client, admin_token_headers, admin_user_in_db, nen):
    """Phiếu hoàn mới duyệt, chưa chi đồng nào ⇒ câu báo vẫn là "chưa đủ", không phải "đã hoàn một phần"."""
    await _dat_hoc_phi(nen["em"], "partial", 600)
    await phieu_hoan(nen["em"], admin_user_in_db["id"], trang_thai="approved")
    _, dong, _ = await _kiem(client, admin_token_headers, nen)
    assert (dong["tab"], dong["reason_codes"]) == ("ineligible", ["withdrawal_fee_short"])


async def test_hoan_het_hoc_ky_1_ma_con_cho_rut_thi_truot_luot_khong_loi(client, admin_token_headers, admin_user_in_db, nen):
    """Hồ sơ còn chờ rút vì khoản khác; khoản học kỳ 1 đã về 0."""
    await _dat_hoc_phi(nen["em"], "pending", 0)
    await phieu_hoan(nen["em"], admin_user_in_db["id"], trang_thai="refunded")
    tom, dong, muc = await _kiem(client, admin_token_headers, nen)
    assert (dong["tab"], ma_muc(muc)) == ("ineligible", ["withdrawal_fee_partly_refunded"])
    assert CO not in dong["flags"] and tom["tab_counts"]["ineligible"] == 1


async def test_em_cho_rut_khong_co_khoan_hoc_phi_thi_chi_bao_thieu_hoc_phi(client, admin_token_headers, nen):
    await sql("DELETE FROM fee WHERE admission_profile_id = :p", p=nen["em"])
    _, dong, _ = await _kiem(client, admin_token_headers, nen)
    assert (dong["tab"], dong["reason_codes"], CO in dong["flags"]) == ("ineligible", ["thieu_hoc_phi_hk1"], False)


async def test_lan_xet_toan_nam_van_khong_co_dong_cho_em_cho_rut(client, admin_token_headers, nen):
    """Đối chứng: tập xét của lần xét toàn năm không nới."""
    h = admin_token_headers
    sid = await lan_xet_san(client, h, nen, scope_kind="year")
    run = await chay_ok(client, h, sid, 2)
    assert (run["summary"]["rows_total"], run["summary"]["pool_total"]) == (0, 0)


async def test_em_cho_rut_duoc_dem_la_dat_tren_bang(client, admin_token_headers, nen):
    h = admin_token_headers
    sid = await lan_xet_san(client, h, nen)
    await them_ok(client, h, sid, [nen["em"]], 2)
    await chay_ok(client, h, sid, 3)
    than = await bang(client, h, sid)
    assert (than["counts"]["passed_with_warning"], than["passed_total"]) == (1, 1)
