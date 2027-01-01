# -*- coding: utf-8 -*-
"""S2 — kết quả cuối của TỪNG em (``admission_review_outcome``): trúng, loại, hay còn vướng gì; và loại lựa chọn nào ghi được lúc này.
Hàm thuần, không CSDL. Mỗi ca kiểm MỘT bất biến.

Dòng kiểm dựng bằng CHÍNH máy xét (bộ dựng hồ sơ sạch của ``test_gd2b_luat_thuan``) rồi đọc qua ``column_values()`` như đọc từ CSDL, nên
máy xét đổi hình dòng thì các ca này đỏ."""
import dataclasses
import itertools
from decimal import Decimal as D

import pytest

from app.models import admission_review_selection as m
from app.services import admission_review_answers as A
from app.services import admission_review_outcome as O
from app.services import admission_review_reason_catalog as C
from app.services import admission_review_rules as R
from app.services import admission_review_selection_service as S
from tests.unit import test_gd2b_luat_thuan as B

pytestmark = pytest.mark.unit

NV = 501
CHO, DAN_TOC, NGUNG, LOAI = (
    "admit_over_major_quota",
    "admit_without_ethnic_bonus",
    "keep_despite_inactive",
    "exclude_this_session",
)
HAI_LOAI_VE_CHO = (CHO, "consider_next_choice")
CU = ("row_changed",)


# ═══════════════════════════════════════════ dựng dòng kiểm và câu trả lời ═══════════════════════════════════════════
def _dong(ho_so=None, *, toi_da=None, hv1=None, **run_kw):
    hv = {B.HV1: B._hv(B.HV1, **(hv1 or {})), B.HV2: B._hv(B.HV2), B.HV3: B._hv(B.HV3)}
    run = B._run(hv=hv, scope_kind="list", session_caps={} if toi_da is None else {B.HV1: toi_da}, **run_kw)
    return O.row_from_columns(B._dong(ho_so or B._ho_so(), run=run).column_values())


def _duoi_san(ho_so=B._ho_so, **kw):
    nv_kw = kw.pop("nv", {})
    return ho_so(nvs=[B._nv(NV, 1, B.HV1, subject_total=D("10"), **nv_kw)], **kw)


def _chua_ro_dan_toc(**kw):
    """Em khai dân tộc thiểu số mà xã thường trú không tra ra khu vực ⇒ máy chưa biết có được cộng điểm hay không."""
    return B._dtts(area=None, **kw)


def _con_nguyen_vong_hai(*, ho_so=B._ho_so, **hv1):
    """Máy xếp em ở nguyện vọng một; nguyện vọng hai cũng đủ điều kiện nên còn nút "Xét nguyện vọng kế" khi máy có câu phải hỏi."""
    return _dong(ho_so(nvs=[B._nv(NV, 1, B.HV1), B._nv(502, 2, B.HV2)]), hv1=hv1)


def _cau(loai, *, so=None, nv=NV, cu=()):
    """Một câu trả lời đã đọc; ``cu``: lý do đã cũ (rỗng = còn dùng được). Số dòng mặc định theo thứ tự loại."""
    so = so or 100 + m.SELECTION_KINDS_ALL.index(loai)
    dong = A.SelectionLine(so, loai, nv, 7, "a" * 64, "gd2c-list-3", None)
    return A.ReadSelection(dong, m.SELECTION_QUESTION_BY_KIND[loai], tuple(cu))


def _tra_loi(*cau):
    ra = {}
    for c in cau:
        c = _cau(c) if isinstance(c, str) else c
        assert c.question not in ra, "hai câu trả lời cho cùng một câu hỏi"
        ra[c.question] = c
    return ra


def _kq(dong, *cau):
    return O.profile_outcome(dong, _tra_loi(*cau))


def _vuong(ket_qua):
    """Tập (mã, câu hỏi) còn vướng; em có kết quả thì phải rỗng và ngược lại."""
    assert (ket_qua.outcome is None) == bool(ket_qua.blockers)
    return {(b.code, b.question) for b in ket_qua.blockers}


SACH = lambda: _dong()  # noqa: E731 — máy thấy đạt
HET_CHO = lambda: _dong(hv1=dict(used=10))  # noqa: E731
CHUA_RO = lambda: _dong(_chua_ro_dan_toc())  # noqa: E731
DANG_NGUNG = lambda: _dong(hv1=dict(offering_inactive=True))  # noqa: E731
DUOI_SAN = lambda: _dong(_duoi_san())  # noqa: E731
TRUOT_CHUNG = lambda: _dong(B._ho_so(tuition=None))  # noqa: E731 — thiếu khoản học phí, dòng không có nguyện vọng nào
LECH_HOC_PHI = lambda: _dong(B._ho_so(hp_nganh_id=6))  # noqa: E731


# ═══════════════════════════════════════════ không vướng gì / từng câu hỏi ═══════════════════════════════════════════
def test_may_thay_dat_thi_trung_nguon_la_may():
    kq = _kq(SACH())
    assert (kq.outcome, kq.decision_source, kq.selection_ids, kq.final_choice.choice_id) == ("admitted", "machine", (), NV)


BA_CAU = [(HET_CHO, "seat", CHO), (CHUA_RO, "ethnic", DAN_TOC), (DANG_NGUNG, "inactive", NGUNG)]
TEN_BA_CAU = ["cho", "dan_toc", "dang_ngung"]


@pytest.mark.parametrize("dong, cau_hoi, loai", BA_CAU, ids=TEN_BA_CAU)
def test_cau_chua_ai_tra_loi_thi_vuong_dung_cau_ay(dong, cau_hoi, loai):
    assert _vuong(_kq(dong())) == {("answer_missing", cau_hoi)}


@pytest.mark.parametrize("dong, cau_hoi, loai", BA_CAU, ids=TEN_BA_CAU)
def test_tra_loi_dung_loai_thi_trung_nguon_la_ban_thu_ky(dong, cau_hoi, loai):
    kq = _kq(dong(), _cau(loai, so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "secretary", (33,))


@pytest.mark.parametrize("dong, cau_hoi, loai", BA_CAU, ids=TEN_BA_CAU)
def test_cau_tra_loi_da_cu_thi_vuong_dung_cau_ay(dong, cau_hoi, loai):
    assert _vuong(_kq(dong(), _cau(loai, cu=CU))) == {("answer_stale", cau_hoi)}


@pytest.mark.parametrize("dong, cau_hoi, loai", BA_CAU, ids=TEN_BA_CAU)
def test_tra_loi_cho_nguyen_vong_khac_thi_cau_hoi_van_con_trong(dong, cau_hoi, loai):
    assert _vuong(_kq(dong(), _cau(loai, nv=999))) == {("answer_missing", cau_hoi)}


def test_hai_cau_hoi_moi_tra_loi_mot_thi_con_vuong_dung_cau_kia():
    dong = _dong(_chua_ro_dan_toc(), hv1=dict(used=10))
    assert _vuong(_kq(dong, CHO)) == {("answer_missing", "ethnic")}


def test_mot_cau_ve_cho_go_moi_ma_ve_cho():
    dong = _dong(hv1=dict(used=10), toi_da=0)
    assert set(dong.reason_codes) == {"over_major_quota", "over_session_cap"}
    assert _kq(dong, CHO).outcome == "admitted"


@pytest.mark.parametrize("loai", [CHO, "consider_next_choice", DAN_TOC, "defer_supplement"])
def test_lua_chon_cua_cau_khac_khong_go_duoc_cau_nganh_dang_ngung(loai):
    """Chỉ "Vẫn giữ" và "Loại khỏi lần này" xử lý được ngành đang ngừng."""
    assert ("answer_missing", "inactive") in _vuong(_kq(_dong(hv1=dict(offering_inactive=True)), loai))


def test_loai_hinh_mo_ma_nganh_ngung_van_hoi():
    assert _vuong(_kq(_dong(hv1=dict(major_inactive=True)))) == {("answer_missing", "inactive")}


def test_khong_ro_nganh_dang_ngung_hay_khong_thi_hoi_chu_khong_coi_la_dang_mo():
    dong = SACH()
    nv = dataclasses.replace(dong.choices[0], major_inactive=None)
    assert _vuong(_kq(dataclasses.replace(dong, choices=(nv,)))) == {("answer_missing", "inactive")}


def test_may_khong_con_hoi_thi_cau_tra_loi_da_cu_khong_can_gi():
    """Em từng vượt chỉ tiêu, nay đủ chỗ: câu "cho trúng" cũ không còn ý nghĩa, em trúng do máy."""
    kq = _kq(SACH(), _cau(CHO, cu=CU))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "machine", ())


# ═══════════════════════════════════════════ hai câu "còn phải chờ" ═══════════════════════════════════════════
@pytest.mark.parametrize("dong", [HET_CHO, SACH], ids=["may_dang_hoi", "may_khong_hoi"])
def test_xet_nguyen_vong_ke_thi_em_van_vuong(dong):
    assert _vuong(_kq(dong(), "consider_next_choice")) == {("next_choice_unavailable", "seat")}


@pytest.mark.parametrize("dong", [CHUA_RO, SACH], ids=["may_dang_hoi", "may_khong_hoi"])
def test_cho_bo_sung_thi_em_van_vuong(dong):
    assert _vuong(_kq(dong(), "defer_supplement")) == {("waiting_supplement", "ethnic")}


def test_cho_bo_sung_da_cu_ma_may_khong_con_hoi_thi_em_trung():
    """Em đã bổ sung giấy và được duyệt: dòng đổi, câu "chờ bổ sung" cũ không được giữ em lại."""
    assert _kq(SACH(), _cau("defer_supplement", cu=CU)).outcome == "admitted"


# ═══════════════════════════════════════════ loại, và quyết định đã cũ ═══════════════════════════════════════════
MOI_DONG = [SACH, HET_CHO, CHUA_RO, DANG_NGUNG, DUOI_SAN, TRUOT_CHUNG, LECH_HOC_PHI]
TEN_MOI_DONG = ["sach", "het_cho", "chua_ro", "dang_ngung", "duoi_san", "truot_chung", "lech_hoc_phi"]


@pytest.mark.parametrize("dong", MOI_DONG, ids=TEN_MOI_DONG)
def test_ban_thu_ky_loai_thi_em_bi_loai_o_moi_dong(dong):
    kq = _kq(dong(), _cau(LOAI, so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("excluded", "secretary", (33,))


@pytest.mark.parametrize("dong", MOI_DONG, ids=TEN_MOI_DONG)
def test_admin_loai_ra_thi_em_bi_loai_o_moi_dong(dong):
    kq = _kq(dong(), _cau("admin_remove", so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("excluded", "admin", (33,))


@pytest.mark.parametrize("ly_do", ["row_changed", "replaced_by_old_rule"])
@pytest.mark.parametrize(
    "loai, vuong", [(LOAI, ("answer_stale", "exclude")), ("admin_remove", ("adjustment_stale", None))], ids=["ban_thu_ky", "admin"]
)
def test_quyet_dinh_loai_da_cu_thi_vuong_chu_khong_thanh_trung(loai, vuong, ly_do):
    """Máy thấy em đạt. Coi quyết định đã cũ như chưa có thì em đã bị loại lại thành trúng mà không ai quyết."""
    assert _vuong(_kq(SACH(), _cau(loai, cu=(ly_do,)))) == {vuong}


# ═══════════════════════════════════════════ Admin cho vào ═══════════════════════════════════════════
def test_admin_cho_vao_thang_cau_loai_cua_ban_thu_ky():
    kq = _kq(SACH(), _cau(LOAI, so=40), _cau("admin_add", so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "admin", (33,))


def test_admin_cho_vao_go_cau_ve_cho():
    kq = _kq(HET_CHO(), _cau("admin_add", so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "admin", (33,))


@pytest.mark.parametrize("dong", [HET_CHO, SACH], ids=["may_dang_hoi", "may_khong_hoi"])
def test_admin_cho_vao_thang_cau_xet_nguyen_vong_ke(dong):
    """Cùng là câu về chỗ, nên bất kể ai bấm trước, em trúng ở nguyện vọng Admin cho vào."""
    kq = _kq(dong(), _cau("consider_next_choice", so=40), _cau("admin_add", so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "admin", (33,))


def test_admin_cho_vao_khong_thay_duoc_giay_to_con_cho():
    """"Chờ bổ sung giấy" là câu về dân tộc: Admin cho vào thì em vẫn phải chờ."""
    assert _vuong(_kq(_dong(_chua_ro_dan_toc(), hv1=dict(used=10)), "defer_supplement", "admin_add")) == {("waiting_supplement", "ethnic")}


def test_admin_cho_vao_nguyen_vong_duoi_san_thi_trung_o_nguyen_vong_ay():
    kq = _kq(DUOI_SAN(), _cau("admin_add", so=33))
    assert (kq.outcome, kq.decision_source, kq.final_choice.choice_id) == ("admitted", "admin", NV)


DUOI_SAN_CON_CAU = [
    (lambda: _dong(_duoi_san(_chua_ro_dan_toc)), "ethnic", DAN_TOC),
    (lambda: _dong(_duoi_san(), hv1=dict(offering_inactive=True)), "inactive", NGUNG),
]
TEN_DUOI_SAN = ["dan_toc", "dang_ngung"]


@pytest.mark.parametrize("dong, cau_hoi, loai", DUOI_SAN_CON_CAU, ids=TEN_DUOI_SAN)
def test_admin_cho_vao_khong_tra_loi_thay_ban_thu_ky(dong, cau_hoi, loai):
    assert _vuong(_kq(dong(), "admin_add")) == {("answer_missing", cau_hoi)}


@pytest.mark.parametrize("dong, cau_hoi, loai", DUOI_SAN_CON_CAU, ids=TEN_DUOI_SAN)
def test_ban_thu_ky_tra_loi_truoc_thi_admin_cho_vao_la_trung_ngay(dong, cau_hoi, loai):
    kq = _kq(dong(), _cau(loai, so=20), _cau("admin_add", so=33))
    assert (kq.outcome, kq.decision_source, kq.selection_ids) == ("admitted", "admin", (20, 33))


def test_dieu_chinh_cua_admin_da_cu_thi_vuong_ca_dieu_chinh_lan_cau_may_hoi():
    assert _vuong(_kq(HET_CHO(), _cau("admin_add", cu=CU))) == {("adjustment_stale", None), ("answer_missing", "seat")}


def test_admin_cho_vao_nguyen_vong_khac_nguyen_vong_may_xep_thi_nhu_dieu_chinh_da_cu():
    assert _vuong(_kq(SACH(), _cau("admin_add", nv=999))) == {("adjustment_stale", None)}


def test_ban_thu_ky_da_loai_ma_dieu_chinh_cua_admin_da_cu_thi_chi_cho_admin():
    """Câu "Loại" còn dùng được: đừng bắt Ban thư ký trả lời thêm câu nào trong lúc chờ Admin."""
    assert _vuong(_kq(HET_CHO(), LOAI, _cau("admin_add", cu=CU))) == {("adjustment_stale", None)}


@pytest.mark.parametrize("dong", MOI_DONG, ids=TEN_MOI_DONG)
def test_admin_loai_ra_da_cu_thi_chi_vuong_dung_dieu_chinh_ay(dong):
    """Kiểm lại mà thấy em vượt chỗ, dưới sàn hay thiếu học phí: em vẫn đang bị Admin loại ra, nên việc kế tiếp chỉ là của Admin."""
    assert _vuong(_kq(dong(), _cau("admin_remove", cu=CU))) == {("adjustment_stale", None)}


def test_loai_va_admin_loai_ra_deu_da_cu_thi_chi_cho_admin():
    assert _vuong(_kq(HET_CHO(), _cau(LOAI, cu=CU), _cau("admin_remove", cu=CU))) == {("adjustment_stale", None)}


# ═══════════════════════════════════════════ dưới điểm sàn, giới hạn cứng, mã lạ ═══════════════════════════════════════════
def test_duoi_san_chua_ai_cho_vao_thi_cho_admin():
    assert _vuong(_kq(DUOI_SAN())) == {("below_floor", None)}


@pytest.mark.parametrize("dong, cau_hoi, loai", DUOI_SAN_CON_CAU, ids=TEN_DUOI_SAN)
def test_duoi_san_con_cau_de_trong_thi_chi_nhac_chu_khong_vuong(dong, cau_hoi, loai):
    kq = _kq(dong())
    assert (_vuong(kq), kq.open_in_advance) == ({("below_floor", None)}, (cau_hoi,))


@pytest.mark.parametrize("dong, cau_hoi, loai", DUOI_SAN_CON_CAU, ids=TEN_DUOI_SAN)
def test_duoi_san_da_tra_loi_truoc_thi_het_nhac(dong, cau_hoi, loai):
    assert _kq(dong(), loai).open_in_advance == ()


def test_truot_dieu_kien_chung_thi_vuong_kem_dung_ma_cua_dong():
    kq = _kq(TRUOT_CHUNG())
    assert [(b.code, b.reason_codes) for b in kq.blockers] == [("profile_ineligible", ("thieu_hoc_phi_hk1",))]


def test_duoi_san_ma_lech_nganh_hoc_phi_thi_admin_khong_cho_vao_duoc():
    """Không phải ``below_floor``: bảo Admin cho vào là chỉ một lối bị từ chối."""
    kq = _kq(_dong(_duoi_san(hp_nganh_id=6)))
    assert [(b.code, "tuition_major_mismatch" in b.reason_codes) for b in kq.blockers] == [("profile_ineligible", True)]


@pytest.mark.parametrize("cau", [(), ("admin_add",)], ids=["chua_ai_quyet", "admin_da_cho_vao"])
def test_lech_nganh_hoc_phi_thi_khong_cau_tra_loi_nao_go_duoc(cau):
    ma = {"tuition_major_mismatch"} if not cau else {"adjustment_hard_limit"}
    assert {b.code for b in _kq(LECH_HOC_PHI(), *cau).blockers} == ma


@pytest.mark.parametrize("dong", [SACH, DUOI_SAN, TRUOT_CHUNG], ids=["duoc_xep", "duoi_san", "truot_chung"])
def test_ma_ly_do_la_thi_vuong(dong):
    """Máy xét thêm mã mà quên khai ở đây thì em không lặng lẽ thành trúng."""
    d = dong()
    kq = _kq(dataclasses.replace(d, reason_codes=(*d.reason_codes, "ma_moi_chua_khai")), *(["admin_add"] if d.choices else []))
    assert any(b.code == "profile_ineligible" and "ma_moi_chua_khai" in b.reason_codes for b in kq.blockers)


def test_dong_khong_neu_ly_do_nao_thi_van_vuong():
    kq = _kq(dataclasses.replace(TRUOT_CHUNG(), reason_codes=()))
    assert [(b.code, b.reason_codes) for b in kq.blockers] == [("profile_ineligible", ("row_unexplained",))]


GIOI_HAN = [
    ("truot_dieu_kien_chung", TRUOT_CHUNG, NV, ("thieu_hoc_phi_hk1",)),
    ("nguyen_vong_khong_co_trong_dong", SACH, 999, ("choice_not_in_row",)),
    ("truot_cong", lambda: _dong(B._ho_so(nvs=[B._nv(NV, 1, B.HV1, gate=R.GATE_FAILED, gate_codes=("X",))])), NV, ("X",)),
    ("nganh_dong", lambda: _dong(hv1=dict(annual_quota=0)), NV, ("quota_closed",)),
    ("lech_hoc_phi", LECH_HOC_PHI, NV, ("tuition_major_mismatch",)),
    ("duoi_san", DUOI_SAN, NV, ()),
    ("het_cho", HET_CHO, NV, ()),
]


@pytest.mark.parametrize("ten, dong, nv, mong", GIOI_HAN, ids=[g[0] for g in GIOI_HAN])
def test_gioi_han_cung_doc_dung_dong_kiem(ten, dong, nv, mong):
    assert O.hard_limit_codes(dong(), nv) == mong


def test_khong_ro_nganh_hoc_phi_thi_coi_la_lech():
    dong = SACH()
    nv = dataclasses.replace(dong.choices[0], tuition_major_matches=None)
    assert O.hard_limit_codes(dataclasses.replace(dong, choices=(nv,)), NV) == ("tuition_major_mismatch",)


# ═══════════════════════════════════════════ vét cạn mọi tổ hợp mã của máy xét ═══════════════════════════════════════════
VE_CHO = {
    "du_cho": dict(),
    "vuot_nganh": dict(hv1=dict(used=10)),
    "vuot_so_toi_da": dict(toi_da=0),
    "vuot_ca_hai": dict(hv1=dict(used=10), toi_da=0),
    "vuot_nganh_nhom_het_cho": dict(hv1=dict(used=10), groups=(R.GroupFacts(B.NHOM, "N1", "Nhóm 1", ceiling=5, used=5),)),
}
CO_NGUNG = {"dang_mo": {}, "loai_hinh_ngung": dict(offering_inactive=True), "nganh_ngung": dict(major_inactive=True)}
HAI_NV = lambda **nv: [B._nv(NV, 1, B.HV1, **nv), B._nv(502, 2, B.HV2)]  # noqa: E731


def _moi_dong_duoc_xep():
    """Mọi tổ hợp: chỗ × lệch học phí × chưa rõ dân tộc × ngành ngừng × còn nguyện vọng sau ⇒ (tổ hợp, dòng của máy xét)."""
    for ve_cho, lech, chua_ro, ngung, hai_nv in itertools.product(VE_CHO, (False, True), (False, True), CO_NGUNG, (False, True)):
        run_kw = {**VE_CHO[ve_cho], "hv1": {**VE_CHO[ve_cho].get("hv1", {}), **CO_NGUNG[ngung]}}
        dung = _chua_ro_dan_toc if chua_ro else B._ho_so
        ho_so = dung(nvs=HAI_NV() if hai_nv else None, **(dict(hp_nganh_id=6) if lech else {}))
        toi_da = run_kw.pop("toi_da", None)
        hv = {B.HV1: B._hv(B.HV1, **run_kw.pop("hv1")), B.HV2: B._hv(B.HV2), B.HV3: B._hv(B.HV3)}
        run = B._run(hv=hv, scope_kind="list", session_caps={} if toi_da is None else {B.HV1: toi_da}, **run_kw)
        yield (ve_cho, lech, chua_ro, ngung, hai_nv), B._dong(ho_so, run=run)


def test_vet_can_moi_dong_duoc_xep_hoi_dung_cau_va_tra_loi_du_thi_trung():
    so_dong = 0
    for (ve_cho, lech, chua_ro, ngung, hai_nv), goc in _moi_dong_duoc_xep():
        dong = O.row_from_columns(goc.column_values())
        cau = {"seat": (ve_cho != "du_cho", CHO), "ethnic": (chua_ro, DAN_TOC), "inactive": (ngung != "dang_mo", NGUNG)}
        mong = {("answer_missing", q) for q, (hoi, _) in cau.items() if hoi} | ({("tuition_major_mismatch", None)} if lech else set())
        ten = (ve_cho, lech, chua_ro, ngung, hai_nv)
        assert O.unknown_reason_codes(dong) == (), ten
        assert _vuong(_kq(dong)) == mong, ten
        du = _kq(dong, *(loai for hoi, loai in cau.values() if hoi))
        assert (du.outcome == "admitted") == (not lech), ten
        so_dong += 1
    assert so_dong == 5 * 2 * 2 * 3 * 2


def _cach_hoi_cu(goc):
    """Đối chứng: bảng "loại áp được" của bản trước — đọc ``decision_hints`` và ``flags`` của dòng có nguyện vọng được xếp."""
    goi_y, ngung = set(goc.decision_hints), {"offering_inactive", "major_inactive"} & set(goc.flags)
    return [
        k
        for k in m.SELECTION_KINDS
        if k == LOAI or (k == NGUNG and ngung) or (k not in (LOAI, NGUNG) and k in goi_y)
    ]


def test_vet_can_loai_ghi_duoc_trung_cach_hoi_cu():
    for ten, goc in _moi_dong_duoc_xep():
        dong = O.row_from_columns(goc.column_values())
        assert O.applicable_kinds(dong, {}) == _cach_hoi_cu(goc), ten


NV_KHONG_DUOC_XEP = {
    "duoi_san": dict(subject_total=D("10")),
    "truot_cong": dict(gate=R.GATE_FAILED, gate_codes=("SUBJECT_BELOW_THRESHOLD",)),
    "khong_co_hoc_vu": dict(ai=None),
    "nganh_dong": dict(ai=B.HV3),
    "chua_co_san": dict(ai=64),
}


def test_vet_can_dong_khong_duoc_xep_khong_ma_nao_la_va_khong_em_nao_thanh_trung():
    hv = {B.HV1: B._hv(B.HV1), B.HV2: B._hv(B.HV2), B.HV3: B._hv(B.HV3, annual_quota=0), 64: B._hv(64)}
    for a, b in itertools.product(NV_KHONG_DUOC_XEP, repeat=2):
        nvs = [B._nv(NV, 1, **{"ai": B.HV1, **NV_KHONG_DUOC_XEP[a]}), B._nv(502, 2, **{"ai": B.HV2, **NV_KHONG_DUOC_XEP[b]})]
        dong = O.row_from_columns(B._dong(B._ho_so(nvs=nvs), run=B._run(hv=hv, scope_kind="list")).column_values())
        assert O.unknown_reason_codes(dong) == (), (a, b)
        assert _kq(dong).outcome is None, (a, b)


# ═══════════════════════════════════════════ loại nào ghi được ═══════════════════════════════════════════
def test_dang_co_admin_cho_vao_thi_tu_choi_loai_ke_ca_khi_dieu_chinh_da_cu():
    for cu in ((), CU):
        assert O.answer_refusal(LOAI, SACH(), _tra_loi(_cau("admin_add", cu=cu))) == "admin_add_in_force"


def test_em_dang_bi_loai_thi_ban_thu_ky_chi_ghi_lai_duoc_cau_loai():
    """Một lần bấm không trả lời ngầm hai câu: muốn cho trúng thì bỏ câu "Loại" trước."""
    assert O.applicable_kinds(HET_CHO(), _tra_loi(LOAI)) == [LOAI]


def test_em_bi_admin_loai_ra_thi_ban_thu_ky_khong_ghi_duoc_gi():
    assert O.applicable_kinds(HET_CHO(), _tra_loi("admin_remove")) == []


def test_admin_da_cho_vao_thi_ban_thu_ky_van_tra_loi_duoc_cau_cua_minh():
    dong, cau_hoi, loai = DUOI_SAN_CON_CAU[0]
    assert loai in O.applicable_kinds(dong(), _tra_loi("admin_add"))


def test_admin_da_cho_vao_thi_tu_choi_cau_ve_cho():
    """Admin đã gỡ câu ấy, Ban thư ký bấm cũng không đổi gì."""
    dong = _con_nguyen_vong_hai(used=10)
    assert [O.answer_refusal(k, dong, {}) for k in HAI_LOAI_VE_CHO] == [None, None]
    assert [O.answer_refusal(k, dong, _tra_loi("admin_add")) for k in HAI_LOAI_VE_CHO] == ["admin_add_in_force"] * 2


def test_dieu_chinh_cho_vao_da_cu_thi_van_tra_loi_duoc_cau_ve_cho():
    assert CHO in O.applicable_kinds(HET_CHO(), _tra_loi(_cau("admin_add", cu=CU)))


@pytest.mark.parametrize("dong, cau_hoi, loai", DUOI_SAN_CON_CAU, ids=TEN_DUOI_SAN)
def test_em_duoi_san_van_ghi_truoc_duoc_cau_tra_loi(dong, cau_hoi, loai):
    assert loai in O.applicable_kinds(dong(), {})


def test_nhom_het_cho_thi_khong_ghi_duoc_cau_cho_trung():
    dong = _dong(hv1=dict(used=10), groups=(R.GroupFacts(B.NHOM, "N1", "Nhóm 1", ceiling=5, used=5),))
    assert CHO not in O.applicable_kinds(dong, {})


def test_loai_la_va_loai_cua_admin_khong_ghi_duoc_o_cong_cua_ban_thu_ky():
    assert [O.answer_refusal(k, SACH(), {}) for k in ("admin_add", "clear_seat", "loai_la")] == ["selection_kind_not_applicable"] * 3


@pytest.mark.parametrize(
    "dong, loai, mong",
    [
        (SACH, LOAI, NV),
        (HET_CHO, CHO, NV),
        (DUOI_SAN_CON_CAU[0][0], DAN_TOC, NV),
        (DUOI_SAN_CON_CAU[0][0], "defer_supplement", None),
        (DUOI_SAN_CON_CAU[0][0], LOAI, None),
        (TRUOT_CHUNG, LOAI, None),
    ],
    ids=["xep_loai", "xep_cho", "duoi_san_dan_toc", "duoi_san_cho_bo_sung", "duoi_san_loai", "truot_chung_loai"],
)
def test_nguyen_vong_ghi_kem_cau_tra_loi_dung_luat_cua_csdl(dong, loai, mong):
    assert O.answer_choice_id(loai, dong(), {}) == mong


# ═══════════════════════════════════════════ Admin điều chỉnh: nhận hay từ chối ═══════════════════════════════════════════
CON_CHO_CON_NV_HAI = lambda: _con_nguyen_vong_hai(ho_so=_chua_ro_dan_toc)  # noqa: E731
TU_CHOI = [
    ("loai_ra_luon_nhan", "admin_remove", TRUOT_CHUNG, None, (), None),
    ("cho_vao_khi_het_cho", "admin_add", HET_CHO, NV, (), None),
    ("cho_vao_khi_duoi_san", "admin_add", DUOI_SAN, NV, (), None),
    ("cho_vao_khi_ban_thu_ky_da_loai", "admin_add", SACH, NV, (LOAI,), None),
    ("cho_vao_khi_ban_thu_ky_cho_nguyen_vong_ke", "admin_add", CON_CHO_CON_NV_HAI, NV, ("consider_next_choice", DAN_TOC), None),
    ("cho_vao_khi_cau_nguyen_vong_ke_da_cu", "admin_add", CON_CHO_CON_NV_HAI, NV, (_cau("consider_next_choice", cu=CU),),
     ("adjustment_not_needed", ())),
    ("cho_vao_khi_khong_can", "admin_add", SACH, NV, (), ("adjustment_not_needed", ())),
    ("cho_vao_ho_so_truot_chung", "admin_add", TRUOT_CHUNG, NV, (), ("adjustment_hard_limit", ("thieu_hoc_phi_hk1",))),
    ("cho_vao_ho_so_lech_hoc_phi", "admin_add", LECH_HOC_PHI, NV, (LOAI,), ("adjustment_hard_limit", ("tuition_major_mismatch",))),
    ("cho_vao_nguyen_vong_khong_co", "admin_add", HET_CHO, 999, (), ("adjustment_hard_limit", ("choice_not_in_row",))),
    ("loai_cua_ban_thu_ky", CHO, HET_CHO, NV, (), ("selection_kind_not_applicable", ())),
]


@pytest.mark.parametrize("ten, loai, dong, nv, dang_co, mong", TU_CHOI, ids=[t[0] for t in TU_CHOI])
def test_dieu_chinh_cua_admin_nhan_hay_tu_choi(ten, loai, dong, nv, dang_co, mong):
    tu_choi = O.adjustment_refusal(loai, nv, dong(), _tra_loi(*dang_co))
    assert (tu_choi and (tu_choi.code, tu_choi.codes)) == mong


def test_admin_chi_cho_vao_dung_nguyen_vong_may_da_xep():
    """Nguyện vọng một dưới sàn, máy đã xếp em ở nguyện vọng hai."""
    dong = _dong(B._ho_so(nvs=[B._nv(NV, 1, B.HV1, subject_total=D("10")), B._nv(502, 2, B.HV2)]))
    assert O.adjustment_refusal("admin_add", NV, dong, _tra_loi(LOAI)) == O.Refusal("adjustment_hard_limit", ("other_choice_placed",))


def test_truoc_khi_admin_cho_vao_bao_dung_cau_ban_thu_ky_con_no():
    dong = _dong(_duoi_san(_chua_ro_dan_toc), hv1=dict(offering_inactive=True))
    assert O.answers_needed_if_added(dong, _tra_loi(NGUNG), NV) == ("ethnic",)


@pytest.mark.parametrize("cau", [(), ("consider_next_choice",), (_cau(CHO, cu=CU),)], ids=["de_trong", "xet_nguyen_vong_ke", "da_cu"])
def test_cau_ve_cho_khong_bao_la_con_no_khi_admin_sap_cho_vao(cau):
    assert O.answers_needed_if_added(HET_CHO(), _tra_loi(*cau), NV) == ()


def test_vet_can_cau_con_no_bao_truoc_dung_bang_dieu_vuong_sau_khi_cho_vao():
    """Mọi dòng Admin cho vào được × mọi tình huống trả lời: câu báo trước khi bấm = câu còn làm em vướng sau khi bấm."""
    so_ca = con_no = 0
    for d, tra_loi in itertools.product(_dong_moi_loai(), list(_moi_tinh_huong_tra_loi())):
        if "admin" in tra_loi or O.hard_limit_codes(d, NV):
            continue
        sau = O.profile_outcome(d, {**tra_loi, "admin": _cau("admin_add")})
        assert set(O.answers_needed_if_added(d, tra_loi, NV)) == {b.question for b in sau.blockers}, (d.reason_codes, sau.blockers)
        so_ca, con_no = so_ca + 1, con_no + bool(sau.blockers)
    assert so_ca == 8 * 5 * 5 * 3 * 3 and con_no > 0


# ═══════════════════════════════════════════ câu hỏi trên màn chi tiết ═══════════════════════════════════════════
def _man(dong, *cau):
    return {q.question: (q.required, q.in_advance, q.kinds) for q in O.question_states(dong, _tra_loi(*cau))}


def test_man_chi_tiet_cua_em_duoi_san_danh_dau_cau_tra_loi_truoc():
    man = _man(DUOI_SAN_CON_CAU[0][0]())
    assert man["ethnic"] == (False, True, ("defer_supplement", DAN_TOC))


def test_man_chi_tiet_cua_em_het_cho():
    man = _man(HET_CHO())
    assert man == {
        "seat": (True, False, (CHO,)),
        "ethnic": (False, False, ()),
        "inactive": (False, False, ()),
        "exclude": (False, False, (LOAI,)),
    }


def test_man_chi_tiet_cua_em_dang_bi_loai_khong_con_cau_bat_buoc():
    assert not any(bat_buoc for bat_buoc, _, _ in _man(HET_CHO(), LOAI).values())


def test_cau_loai_da_cu_la_cau_phai_tra_loi_lai():
    """Máy thấy em đạt mà em chưa trúng, chỉ vì câu "Loại" đã cũ: không đánh dấu câu ấy thì không ai biết phải làm gì."""
    assert {q for q, (bat_buoc, _, _) in _man(SACH(), _cau(LOAI, cu=CU)).items() if bat_buoc} == {"exclude"}


@pytest.mark.parametrize(
    "loai, cu, bam_duoc", [("admin_add", (), ()), ("admin_remove", CU, (CHO,))], ids=["admin_da_cho_vao", "admin_loai_ra_da_cu"]
)
def test_cau_ve_cho_may_van_hoi_ma_khong_con_phai_tra_loi(loai, cu, bam_duoc):
    """Câu vẫn hiện mà không đòi nữa. "Cho vào" đã gỡ câu ấy nên không bấm được; "Loại ra" đã cũ thì trả lời trước được, trong lúc chờ Admin."""
    cau = {q.question: q for q in O.question_states(HET_CHO(), _tra_loi(_cau(loai, cu=cu)))}["seat"]
    assert (cau.asked, cau.required, cau.kinds) == (True, False, bam_duoc)


def _dong_moi_loai():
    dong = [lam() for lam in (*MOI_DONG, *(d for d, _, _ in DUOI_SAN_CON_CAU))]
    return [*dong, _dong(_chua_ro_dan_toc(), hv1=dict(used=10, offering_inactive=True))]


def _moi_tinh_huong_tra_loi():
    """Mỗi câu hỏi: chưa trả lời, hoặc một loại của câu ấy, còn mới hay đã cũ; ghép mọi cách."""
    theo_cau = {q: [None] for q in m.SELECTION_QUESTIONS}
    for loai, cau in m.SELECTION_QUESTION_BY_KIND.items():
        if loai not in m.SELECTION_KINDS_CLEAR:
            theo_cau[cau] += [_cau(loai), _cau(loai, cu=CU)]
    for bo in itertools.product(*theo_cau.values()):
        yield {c.question: c for c in bo if c is not None}


def test_vet_can_man_doi_tra_loi_dung_nhung_cau_dang_lam_em_vuong():
    """Mọi dòng × mọi tình huống trả lời: màn ghi "phải trả lời" ở đúng những câu mà kết quả của em nêu là còn thiếu, đã cũ hay còn chờ. Câu
    đã trả lời xong mà vẫn ghi "phải trả lời" thì bỏ câu trả lời ấy đi là em vướng."""
    so_ca = co_vuong = 0
    for d, tra_loi in itertools.product(_dong_moi_loai(), list(_moi_tinh_huong_tra_loi())):
        vuong = {b.question for b in O.profile_outcome(d, tra_loi).blockers if b.question}
        doi = {q.question for q in O.question_states(d, tra_loi) if q.required}
        bo_di = {q for q in tra_loi if q in {b.question for b in O.profile_outcome(d, {k: v for k, v in tra_loi.items() if k != q}).blockers}}
        assert doi == vuong | bo_di, (d.reason_codes, {q: (c.kind, c.is_stale) for q, c in tra_loi.items()})
        so_ca, co_vuong = so_ca + 1, co_vuong + bool(vuong)
    assert so_ca == 10 * 5 * 5 * 3 * 3 * 5 and co_vuong > 0


def _ket_luan(dong, tra_loi):
    kq = O.profile_outcome(dong, tra_loi)
    return kq.outcome, kq.blockers, kq.open_in_advance


def _them(tra_loi, loai):
    return {**tra_loi, m.SELECTION_QUESTION_BY_KIND[loai]: _cau(loai)}


def test_vet_can_chi_noi_khong_can_cho_vao_khi_cho_vao_khong_doi_gi():
    """Mọi dòng × mọi tình huống trả lời mà Admin chưa điều chỉnh: từ chối vì "không cần" thì cho vào thật cũng ra đúng kết quả ấy."""
    so_tu_choi = 0
    for d, tra_loi in itertools.product([*_dong_moi_loai(), CON_CHO_CON_NV_HAI()], list(_moi_tinh_huong_tra_loi())):
        if "admin" in tra_loi or O.adjustment_refusal("admin_add", NV, d, tra_loi) != O.Refusal("adjustment_not_needed"):
            continue
        so_tu_choi += 1
        assert _ket_luan(d, _them(tra_loi, "admin_add")) == _ket_luan(d, tra_loi), {q: c.kind for q, c in tra_loi.items()}
    assert so_tu_choi > 0


def test_vet_can_chi_tu_choi_cau_ve_cho_vi_admin_khi_bam_khong_doi_gi():
    so_tu_choi = 0
    for d, tra_loi, loai in itertools.product(_dong_moi_loai(), list(_moi_tinh_huong_tra_loi()), HAI_LOAI_VE_CHO):
        if O.answer_refusal(loai, d, tra_loi) != "admin_add_in_force":
            continue
        so_tu_choi += 1
        assert _ket_luan(d, _them(tra_loi, loai)) == _ket_luan(d, tra_loi), (loai, {q: c.kind for q, c in tra_loi.items()})
    assert so_tu_choi > 0


# ═══════════════════════════════════════════ danh mục điều vướng ═══════════════════════════════════════════
def test_danh_muc_dieu_vuong_dung_bang_da_duyet():
    """(ai gỡ, chặn đề xuất, chặn khoá). ``None`` = theo nhóm xử lý của từng mã trong dòng."""
    assert {e.code: (e.owner_group, e.blocks_proposal, e.blocks_lock) for e in O.BLOCKERS} == {
        "run_missing": ("admin", True, True),
        "run_outdated": ("admin", True, True),
        "quota_table_not_locked": ("admin", True, True),
        "profile_ineligible": (None, True, True),
        "answer_missing": ("secretary", True, True),
        "answer_stale": ("secretary", True, True),
        "waiting_supplement": ("secretary", True, True),
        "next_choice_unavailable": ("secretary", True, True),
        "tuition_major_mismatch": ("profile_officer", True, True),
        "session_cap_missing": ("admin", True, True),
        "session_cap_total_mismatch": ("admin", True, True),
        "group_ceiling_exceeded": ("secretary", True, True),
        "occupants_major_unclear": ("profile_officer", True, True),
        "nobody_admitted": ("secretary", True, True),
        "below_floor": ("admin", False, True),
        "adjustment_stale": ("admin", False, True),
        "adjustment_hard_limit": ("admin", False, True),
        "major_over_quota": ("secretary", False, False),
        "major_over_session_cap": ("secretary", False, False),
        "path_over_quota": ("secretary", False, False),
        "session_cap_differs": ("admin", False, False),
        "tie_seats_left": ("secretary", False, False),
        "below_floor_answers_open": ("secretary", False, False),
    }


def test_moi_dieu_vuong_deu_co_loi_ra_viet_san():
    assert [e.code for e in O.BLOCKERS if not e.next_step.strip()] == []


def test_dan_kiem_lai_thi_noi_ro_admin_kiem():
    """Chỉ Admin bấm được "Kiểm hồ sơ", mà bảng này ai xem lần xét cũng đọc."""
    dan = {e.code: e.next_step for e in O.BLOCKERS if e.owner_group != "admin" and "kiểm lại" in e.next_step}
    assert set(dan) == {"profile_ineligible", "waiting_supplement"}
    assert [ma for ma, cau in dan.items() if "Admin kiểm lại" not in cau] == []


@pytest.mark.parametrize("ma,ai_lam", [
    ("next_choice_unavailable", "Quản lý hoặc Admin yêu cầu sửa hồ sơ"),
    ("tuition_major_mismatch", "Quản lý hoặc Admin mở hồ sơ"),
    ("occupants_major_unclear", "Admin trả hồ sơ về nháp"),
])
def test_viec_can_nguoi_khac_bam_thi_noi_ro_ai_bam(ma, ai_lam):
    """Cán bộ không có nút yêu cầu sửa, và chỉ Admin trả được hồ sơ về nháp."""
    muc = O.BLOCKER_BY_CODE[ma]
    assert muc.owner_group != "admin" and ai_lam in muc.next_step


def test_hoc_phi_khac_nganh_ma_ho_so_thieu_nut_hoac_thieu_o_thi_cau_dan_van_co_loi_ra():
    """Nút "Yêu cầu sửa" chỉ có khi hồ sơ đã nộp hoặc đã nộp lại. Có nút mà ô "Cho phép đổi ngành" vẫn ẩn: tính năng đổi ngành đang tắt, hoặc
    lần đổi trước còn chờ kế toán xác nhận."""
    cau = O.BLOCKER_BY_CODE["tuition_major_mismatch"].next_step
    assert 'bấm "Yêu cầu sửa", tích "Cho phép đổi ngành"' in cau
    assert 'Không thấy nút hoặc ô ấy, hoặc không sửa, thì Ban thư ký chọn "Loại khỏi lần này"' in cau


def test_hoc_phi_khac_nganh_thi_danh_sach_em_va_the_chot_giao_cung_nguoi():
    """Cùng một em mà hai màn giao cho hai người thì hai bên chờ nhau."""
    assert C.REASON_BY_CODE["tuition_major_mismatch"].owner_group == O.BLOCKER_BY_CODE["tuition_major_mismatch"].owner_group


def test_cau_dan_o_danh_sach_em_khong_bao_gio_dan_loai_em():
    """Danh sách và tệp Excel vẫn nêu lý do của em ĐÃ bị loại, mà cổng ghi từ chối loại em ấy lần nữa (:func:`O.answer_refusal`)."""
    assert O.answer_refusal(LOAI, _dong(), _tra_loi(m.SELECTION_ADMIN_REMOVE)) is not None
    assert [e.code for e in (*C.REASON_BY_CODE.values(), *C.WARNINGS) if "Loại khỏi lần này" in e.next_step] == []


def test_dang_xet_nguyen_vong_ke_ma_con_cho_thi_cau_dan_neu_ca_bo_lua_chon():
    """Em chưa rõ dân tộc, ngành còn chỗ: "Cho trúng" đang tắt, bỏ lựa chọn là em trúng lại. Câu dặn thiếu vế ấy thì chỉ còn bấm được "Loại"."""
    dong = _con_nguyen_vong_hai(ho_so=_chua_ro_dan_toc)
    tra_loi = _tra_loi("consider_next_choice", DAN_TOC)
    assert _vuong(O.profile_outcome(dong, tra_loi)) == {("next_choice_unavailable", "seat")}
    assert CHO not in O.applicable_kinds(dong, tra_loi)
    assert _kq(dong, DAN_TOC).outcome == "admitted"
    assert "bỏ lựa chọn này" in O.BLOCKER_BY_CODE["next_choice_unavailable"].next_step


def test_ham_cu_cua_dich_vu_lua_chon_khong_con_la_nguon_thu_hai():
    """Hai nguồn cho cùng một câu hỏi thì sớm muộn cũng lệch nhau."""
    cu = ("kind_applicability_error", "applicable_selection_kinds", "classify_inactive_row", "inactive_flag_blockers",
          "assert_inactive_flags_resolved")
    assert [n for n in cu if hasattr(S, n)] == []
