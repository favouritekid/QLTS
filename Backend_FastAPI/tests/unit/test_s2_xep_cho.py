# -*- coding: utf-8 -*-
"""S2 — xếp chỗ theo HAI giới hạn (chỉ tiêu ngành còn lại, số tối đa theo Quyết định cũ), nhóm bằng điểm ở chỗ cuối, và những gì vào mã băm
của dòng. Hàm thuần, không CSDL. Mỗi ca kiểm MỘT bất biến.

Dữ kiện dựng bằng bộ dựng hồ sơ SẠCH của ``test_gd2b_luat_thuan`` (một nguồn)."""
import itertools
from decimal import Decimal as D

import pytest

from app.services import admission_review_rules as R
from tests.unit import test_gd2b_luat_thuan as B

pytestmark = pytest.mark.unit

NGANH, LAN = R.SEAT_LIMIT_MAJOR_QUOTA, R.SEAT_LIMIT_SESSION_CAP


def _diem(*diem):
    """{hồ sơ: điểm}, hồ sơ đánh số từ 1."""
    return {i: D(str(d)) for i, d in enumerate(diem, start=1)}


def _ma(ket_qua):
    return {em: v.seat_reasons for em, v in ket_qua.items()}


def _cac_dong(*diem, chi_tieu=10, da_dung=0, toi_da=None, hv1=None, **run_kw):
    """Các em cùng xét vào học vụ ``HV1`` của một lần xét theo danh sách ⇒ {hồ sơ: dòng}."""
    hv = {B.HV1: B._hv(B.HV1, annual_quota=chi_tieu, used=da_dung, **(hv1 or {})), B.HV2: B._hv(B.HV2), B.HV3: B._hv(B.HV3)}
    caps = {} if toi_da is None else {B.HV1: toi_da}
    ho_so = [B._ho_so(1000 + i, nvs=[B._nv(500 + i, 1, B.HV1, subject_total=D(str(d)))]) for i, d in enumerate(diem, start=1)]
    run = B._run(hv=hv, scope_kind="list", session_caps=caps, **run_kw)
    return {r.profile_id - 1000: r for r in B._chay(*ho_so, run=run).rows}


# ═══════════════════════════════════════════ số tối đa của lần xét ═══════════════════════════════════════════
def test_so_toi_da_nho_hon_so_em_dat_thi_dung_cac_em_diem_thap_mang_ma():
    assert _ma(R.rank_major(_diem(18, 17, 16), 10, 2)) == {1: (), 2: (), 3: ("over_session_cap",)}


def test_bang_diem_o_cho_cuoi_cua_so_toi_da_thi_ca_nhom_mang_ma_kem_so_cho_va_so_em():
    nhom = {LAN: R.SeatTie(seats=1, tied=2)}
    assert R.rank_major(_diem(18, 16, 16), 10, 2) == {
        1: R.SeatOutcome(1, True),
        2: R.SeatOutcome(2, False, ("tie_at_session_cap",), nhom),
        3: R.SeatOutcome(2, False, ("tie_at_session_cap",), nhom),
    }


def test_so_toi_da_bang_0_thi_moi_em_vuot():
    assert _ma(R.rank_major(_diem(18, 17), 10, 0)) == {1: ("over_session_cap",), 2: ("over_session_cap",)}


def test_nganh_khong_co_so_toi_da_thi_khong_ai_bi_gioi_han_ay():
    """Thiếu số KHÔNG phải là số 0."""
    assert {em: d.tab for em, d in _cac_dong(18, 17).items()} == {1: R.TAB_AUTO, 2: R.TAB_AUTO}


def test_so_toi_da_chi_ap_cho_dung_nganh_cua_no():
    dong = B._dong(B._ho_so(), run=B._run(scope_kind="list", session_caps={B.HV2: 0}))
    assert dong.reason_codes == ()


def test_vuot_ca_hai_gioi_han_thi_mang_ca_hai_ma():
    assert _ma(R.rank_major(_diem(18, 17), 1, 1))[2] == ("over_major_quota", "over_session_cap")


def test_vuot_gioi_han_nay_bang_diem_o_gioi_han_kia_thi_giu_rieng_tung_ma():
    """Hai em bằng điểm, ngành hết chỗ, số tối đa còn một: gộp thành "lấy số nhỏ hơn" thì mất mã bằng điểm."""
    assert _ma(R.rank_major(_diem(16, 16), 0, 1))[1] == ("over_major_quota", "tie_at_session_cap")


def _mot_gioi_han(diem, cho):
    """Đối chứng: cách xếp MỘT giới hạn viết theo lời của luật ⇒ {em: "" / "vuot" / "bang"}."""
    ra = {}
    for em, d in diem.items():
        tren = sum(1 for x in diem.values() if x > d)
        nhom = sum(1 for x in diem.values() if x == d)
        ra[em] = "" if tren + nhom <= cho else "bang" if tren < cho else "vuot"
    return ra


def test_vet_can_hai_gioi_han_bang_hai_lan_xep_rieng():
    ten = {NGANH: {"vuot": "over_major_quota", "bang": "tie_at_last_seat"}, LAN: {"vuot": "over_session_cap", "bang": "tie_at_session_cap"}}
    da_so = 0
    for n in range(1, 5):
        for bo in itertools.product(range(1, n + 1), repeat=n):
            diem = _diem(*bo)
            for cho, toi_da in itertools.product(range(6), (None, *range(6))):
                han = {NGANH: cho} if toi_da is None else {NGANH: cho, LAN: toi_da}
                for em, v in R.rank_major(diem, cho, toi_da).items():
                    mong = {g: _mot_gioi_han(diem, s)[em] for g, s in han.items()}
                    tren = sum(1 for x in diem.values() if x > diem[em])
                    assert v.seat_reasons == tuple(sorted(ten[g][k] for g, k in mong.items() if k)), (bo, cho, toi_da, em)
                    assert v.within_seats == (not v.seat_reasons)
                    assert {g: t.seats for g, t in v.ties.items()} == {g: han[g] - tren for g, k in mong.items() if k == "bang"}
                    da_so += 1
    assert da_so == sum(n * n**n for n in range(1, 5)) * 42


@pytest.mark.parametrize("cho, toi_da", [(-1, None), (1, -1)])
def test_so_cho_am_thi_loi(cho, toi_da):
    with pytest.raises(ValueError):
        R.rank_major(_diem(18), cho, toi_da)


# ═══════════════════════════════════════════ gợi ý và mã băm của dòng ═══════════════════════════════════════════
def test_vuot_so_toi_da_ma_nhom_con_cho_thi_van_goi_y_cho_trung():
    dong = _cac_dong(18, 17, toi_da=1)[2]
    assert (dong.reason_codes, "admit_over_major_quota" in dong.decision_hints) == (("over_session_cap",), True)


def test_them_ma_thu_hai_thi_ma_bam_dong_doi():
    """Trả lời lúc em chỉ vượt chỉ tiêu, sau vượt thêm số tối đa ⇒ câu trả lời cũ phải hết hiệu lực."""
    truoc, sau = _cac_dong(18, 17, chi_tieu=1), _cac_dong(18, 17, chi_tieu=1, toi_da=1)
    assert truoc[2].row_hash != sau[2].row_hash


def test_so_cho_cua_nhom_bang_diem_giam_thi_ma_bam_dong_doi():
    """Ba em bằng điểm, còn 2 chỗ rồi còn 1: cả ba vẫn mang đúng một mã như cũ, chỉ số chỗ của nhóm khác."""
    truoc, sau = _cac_dong(16, 16, 16, chi_tieu=2), _cac_dong(16, 16, 16, chi_tieu=2, da_dung=1)
    assert (truoc[1].reason_codes, truoc[1].row_hash != sau[1].row_hash) == (sau[1].reason_codes, True)


def test_nhom_bang_diem_bot_em_ma_so_cho_nhu_cu_thi_giu_ma_bam():
    """Bốn em bằng điểm còn 2 chỗ, một em ra khỏi danh sách: câu trả lời của ba em còn lại vẫn đúng."""
    bon, ba = _cac_dong(16, 16, 16, 16, chi_tieu=2), _cac_dong(16, 16, 16, chi_tieu=2)
    assert (bon[1].seat_ties[NGANH].tied, ba[1].seat_ties[NGANH].tied) == (4, 3)
    assert bon[1].row_hash == ba[1].row_hash


@pytest.mark.parametrize("co", ["offering_inactive", "major_inactive"])
def test_nganh_hay_loai_hinh_vua_ngung_thi_ma_bam_dong_doi(co):
    assert _cac_dong(18)[1].row_hash != _cac_dong(18, hv1={co: True})[1].row_hash


def test_giu_cho_o_lan_xet_khac_thi_ma_bam_dong_doi():
    """Cùng một mã trượt, nhưng chỗ của em nằm ở lần xét khác thì phải quyết lại."""
    assert B._dong(B._ho_so(held_session_id=9)).row_hash != B._dong(B._ho_so(held_session_id=10)).row_hash


def test_cot_seat_ties_ghi_ca_so_cho_lan_so_em():
    assert _cac_dong(18, 16, 16, toi_da=2)[2].column_values()["seat_ties"] == {"session_cap": {"seats": 1, "tied": 2}}


def test_dong_khong_bang_diem_ghi_seat_ties_rong():
    assert _cac_dong(18)[1].column_values()["seat_ties"] == {}


# ═══════════════════════════════════════════ năm trường về ngành của per_choice ═══════════════════════════════════════════
NAM_TRUONG = ("offering_id", "admission_path_id", "tuition_major_matches", "offering_inactive", "major_inactive")


@pytest.mark.parametrize(
    "trang_thai, nv, chi_tieu, run_kw",
    [
        ("passed_floor", dict(), 10, dict()),
        ("below_floor", dict(subject_total=D("10")), 10, dict()),
        ("failed_gate", dict(gate=R.GATE_FAILED, gate_codes=("X",)), 10, dict()),
        ("quota_closed", dict(), 0, dict()),
        ("config_missing", dict(), 10, dict(floors={})),
    ],
)
def test_nam_truong_ve_nganh_co_o_moi_trang_thai_cua_nguyen_vong(trang_thai, nv, chi_tieu, run_kw):
    """Bước khoá chụp ngành cuối từ chính phần tử này, kể cả nguyện vọng dưới sàn mà Admin cho vào."""
    hv = {B.HV1: B._hv(B.HV1, annual_quota=chi_tieu, offering_inactive=True)}
    dong = B._dong(B._ho_so(nvs=[B._nv(501, 1, B.HV1, **nv)]), run=B._run(hv=hv, scope_kind="list", **run_kw))
    phan_tu = dong.column_values()["per_choice"][0]
    assert phan_tu["status"] == trang_thai
    assert {k: phan_tu[k] for k in NAM_TRUONG} == {
        "offering_id": B.HV1 + 1000,
        "admission_path_id": 88,
        "tuition_major_matches": True,
        "offering_inactive": True,
        "major_inactive": False,
    }


def test_nguyen_vong_may_khong_xet_toi_van_ghi_nganh_cua_chinh_no():
    nvs = [B._nv(501, 1, B.HV1), B._nv(502, 2, B.HV2, path_id=89, major_id=6)]
    phan_tu = B._dong(B._ho_so(nvs=nvs), run=B._run(scope_kind="list")).column_values()["per_choice"][1]
    assert (phan_tu["status"], phan_tu["offering_id"], phan_tu["admission_path_id"], phan_tu["tuition_major_matches"]) == (
        "not_considered",
        B.HV2 + 1000,
        89,
        False,
    )


def test_nguyen_vong_khong_co_hoc_vu_thi_nganh_la_khong_ro_chu_khong_phai_dang_mo():
    phan_tu = B._dong(B._ho_so(nvs=[B._nv(501, 1, None)]), run=B._run(scope_kind="list")).column_values()["per_choice"][0]
    assert [phan_tu[k] for k in ("offering_id", "offering_inactive", "major_inactive")] == [None, None, None]
