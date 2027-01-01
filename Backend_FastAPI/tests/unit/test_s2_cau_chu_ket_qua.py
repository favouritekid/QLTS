# -*- coding: utf-8 -*-
"""S2 — câu chữ của phần chốt lần xét (``admission_review_outcome_text``) và khối "kết quả cuối" của từng em trên màn
(``admission_review_decision_view``). Hàm thuần, không CSDL. Mỗi ca kiểm MỘT bất biến.

Dòng kiểm và câu trả lời dựng bằng bộ dựng của ``test_s2_ket_qua_tung_em`` (một nguồn). Câu kỳ vọng gõ TAY: đọc từ mã thì sửa chữ vẫn
xanh."""
import dataclasses
import inspect
import re
from decimal import Decimal as D

import pytest

from app.models import admission_review_selection as m
from app.services import admission_review_answers as A
from app.services import admission_review_decision_view as V
from app.services import admission_review_outcome as O
from app.services import admission_review_outcome_text as T
from app.services import admission_review_rules as R
from app.services import admission_review_session_outcome as P
from app.services.admission_review_majors import MajorRef, major_order, major_text
from tests.unit import test_gd2b_luat_thuan as B
from tests.unit import test_s2_ket_qua_tung_em as E

pytestmark = pytest.mark.unit

NV, LOAI, CHO = E.NV, E.LOAI, E.CHO
NHOM_HET_CHO = (R.GroupFacts(B.NHOM, "N1", "Nhóm 1", ceiling=5, used=5),)
NHOM_DAY = lambda: E._dong(hv1=dict(used=10), groups=NHOM_HET_CHO)  # noqa: E731
DUOI_SAN_CHUA_RO = lambda: E._dong(E._duoi_san(E._chua_ro_dan_toc))  # noqa: E731


def _bang_diem(*, cho, toi_da=None):
    """Ba em cùng điểm tranh chỗ cuối của một ngành còn ``cho`` chỗ; trả dòng của em đầu."""
    hv = {B.HV1: B._hv(B.HV1, annual_quota=cho)}
    run = B._run(hv=hv, scope_kind="list", session_caps={} if toi_da is None else {B.HV1: toi_da})
    ket_qua = R.evaluate_run([B._ho_so(so, nvs=[B._nv(so * 10, 1, B.HV1)]) for so in (1, 2, 3)], run=run)
    return O.row_from_columns(next(r for r in ket_qua.rows if r.profile_id == 1).column_values())


# ═══════════════════════════════════════════ nút tắt = cổng ghi từ chối ═══════════════════════════════════════════
def _moi_tinh_huong():
    """Mọi dòng được xếp mà máy xét sinh ra, thêm các dòng không được xếp, mỗi dòng ở mọi tình huống câu trả lời đang có."""
    dong = [O.row_from_columns(goc.column_values()) for _, goc in E._moi_dong_duoc_xep()]
    dong += [d() for d in (E.DUOI_SAN, E.TRUOT_CHUNG, DUOI_SAN_CHUA_RO)]
    for d in dong:
        for cau in ((), (LOAI,), ("admin_remove",), ("admin_add",), (E._cau(LOAI, cu=E.CU),), (E._cau("admin_add", cu=E.CU),), (CHO,)):
            yield d, E._tra_loi(*cau)


def test_nut_tat_khi_va_chi_khi_cong_ghi_tu_choi_va_luon_co_cau():
    """Cổng ghi từ chối mà không có câu ⇒ người bấm nhận 500; nút sáng mà cổng từ chối ⇒ bấm xong mới biết không được."""
    gap = set()
    for dong, tra_loi in _moi_tinh_huong():
        for loai in m.SELECTION_KINDS:
            tu_choi, cau = O.answer_refusal(loai, dong, tra_loi), T.answer_blocked_text(loai, dong, tra_loi)
            assert (tu_choi is None) == (cau is None), (loai, dong.reason_codes, tra_loi)
            assert cau is None or (cau.endswith(".") and "%" not in cau)
            gap.add(tu_choi)
    ten = set(re.findall(r"\bREFUSE_[A-Z_]+\b", inspect.getsource(O.answer_refusal)))
    assert gap == {None} | {getattr(O, t) for t in ten}


VI_SAO_TAT = [
    ("ban_thu_ky_da_loai", CHO, E.HET_CHO, (LOAI,), "Em đang bị loại khỏi lần này. Bỏ lựa chọn loại trước rồi chọn lại."),
    ("admin_da_loai", CHO, E.HET_CHO, ("admin_remove",), "Admin đã loại em này ra. Admin bỏ điều chỉnh trước rồi chọn lại."),
    ("admin_da_cho_vao", LOAI, E.HET_CHO, ("admin_add",),
     "Admin đã cho em này vào, nên chưa loại được — Admin bỏ điều chỉnh trước rồi chọn lại."),
    ("admin_da_cho_vao_cau_ve_cho", CHO, NHOM_DAY, ("admin_add",), "Admin đã cho em này vào, nên không cần trả lời câu này."),
    ("nhom_het_cho", CHO, NHOM_DAY, (), "Nhóm ngành đã hết chỗ, không cho trúng thêm được."),
    ("khong_con_nguyen_vong", "consider_next_choice", E.HET_CHO, (), "Em không còn nguyện vọng nào sau nguyện vọng đang xét."),
    ("may_khong_hoi", CHO, E.SACH, (), "Lựa chọn này không áp dụng cho em ở kết quả kiểm hiện tại."),
]


@pytest.mark.parametrize("ten, loai, dong, dang_co, mong", VI_SAO_TAT, ids=[v[0] for v in VI_SAO_TAT])
def test_vi_sao_nut_tat(ten, loai, dong, dang_co, mong):
    assert T.answer_blocked_text(loai, dong(), E._tra_loi(*dang_co)) == mong


NHAN_CHO_TRUNG = [
    ("chi_vuot_chi_tieu_nganh", E.HET_CHO, "Trúng vượt chỉ tiêu ngành"),
    ("vuot_so_toi_da", lambda: E._dong(toi_da=0), "Cho trúng"),
    ("vuot_ca_hai", lambda: E._dong(hv1=dict(used=10), toi_da=0), "Cho trúng"),
    ("bang_diem_o_cho_cuoi", lambda: _bang_diem(cho=2), "Cho trúng"),
]


@pytest.mark.parametrize("ten, dong, mong", NHAN_CHO_TRUNG, ids=[n[0] for n in NHAN_CHO_TRUNG])
def test_nhan_nut_cho_trung_chi_noi_vuot_chi_tieu_nganh_khi_dung_the(ten, dong, mong):
    assert T.option_label(CHO, dong()) == mong


def test_moi_loai_cua_ban_thu_ky_co_nhan_va_moi_cau_hoi_co_loi():
    assert set(T.OPTION_LABELS) == set(m.SELECTION_KINDS)
    assert set(T.QUESTION_TEXT) == set(m.SELECTION_QUESTIONS) - {m.SELECTION_QUESTION_ADMIN}


# ═══════════════════════════════════════════ Admin điều chỉnh ═══════════════════════════════════════════
HAI_NV_TRUOT = [B._nv(NV, 1, B.HV1, gate=R.GATE_FAILED, gate_codes=("SUBJECT_BELOW_THRESHOLD",)), B._nv(502, 2, B.HV3)]
KHONG_CHO_VAO = [
    ("khong_can", E.SACH, "Em này không vượt chỗ, không dưới điểm sàn và không bị loại, nên không cần Admin cho vào."),
    ("truot_dieu_kien_chung", E.TRUOT_CHUNG, "Không cho em này vào được, kể cả Admin: chưa có khoản học phí học kỳ 1."),
    ("lech_hoc_phi", E.LECH_HOC_PHI, "Không cho em này vào được, kể cả Admin: học phí ghi khác ngành đang xét."),
]


@pytest.mark.parametrize("ten, dong, mong", KHONG_CHO_VAO, ids=[k[0] for k in KHONG_CHO_VAO])
def test_vi_sao_admin_khong_cho_vao_duoc(ten, dong, mong):
    assert T.add_blocked_text(dong(), {}) == mong


def test_khong_nguyen_vong_nao_nhan_thi_gop_ly_do_cua_moi_nguyen_vong():
    hv = {B.HV1: B._hv(B.HV1), B.HV2: B._hv(B.HV2), B.HV3: B._hv(B.HV3, annual_quota=0)}
    dong = O.row_from_columns(B._dong(B._ho_so(nvs=HAI_NV_TRUOT), run=B._run(hv=hv, scope_kind="list")).column_values())
    cau = T.add_blocked_text(dong, {})
    assert cau.startswith("Không cho em này vào được, kể cả Admin: ") and cau.count("; ") == 1


def test_nguyen_vong_chua_xet_toi_thi_chi_neu_dieu_dang_thieu_o_nguyen_vong_truoc():
    """Ngành của nguyện vọng một chưa có điểm sàn nên máy dừng ở đó."""
    hai_nv = B._ho_so(nvs=[B._nv(NV, 1, B.HV1), B._nv(502, 2, B.HV2)])
    dong = O.row_from_columns(B._dong(hai_nv, run=B._run(floors={B.HV2: D("15.00")}, scope_kind="list")).column_values())
    assert [c.status for c in dong.choices] == [R.CHOICE_CONFIG_MISSING, R.CHOICE_NOT_REACHED]
    assert T.add_blocked_text(dong, {}) == "Không cho em này vào được, kể cả Admin: lần xét chưa có điểm sàn cho ngành này."


@pytest.mark.parametrize(
    "trang_thai, mong",
    [
        (R.CHOICE_NOT_CONSIDERED, "Không cho em này vào được, kể cả Admin: em đang được xếp ở nguyện vọng khác."),
        (R.CHOICE_NOT_REACHED, "Không cho em này vào được, kể cả Admin: máy chưa xét tới nguyện vọng này."),
    ],
)
def test_cho_vao_nguyen_vong_may_khong_xet_thi_noi_ro_vi_sao(trang_thai, mong):
    """Hai trạng thái không kèm mã lý do nào: chính chúng đứng làm lý do ở câu báo."""
    assert T.adjustment_refusal_text(O.Refusal("adjustment_hard_limit", (trang_thai,))) == mong


@pytest.mark.parametrize("dong, dang_co", [(E.HET_CHO, ()), (E.DUOI_SAN, ()), (E.SACH, (LOAI,))], ids=["het_cho", "duoi_san", "da_loai"])
def test_cho_vao_duoc_thi_khong_co_cau_vi_sao(dong, dang_co):
    assert T.add_blocked_text(dong(), E._tra_loi(*dang_co)) is None


CANH_BAO = [
    ("het_chi_tieu_nganh", E.HET_CHO, (), ["Ngành đã hết chỉ tiêu."]),
    ("vuot_so_toi_da", lambda: E._dong(toi_da=0), (), ["Vượt số tối đa của lần xét."]),
    ("bang_diem", lambda: _bang_diem(cho=2), (), ["Bằng điểm ở chỗ cuối của chỉ tiêu ngành: nhóm 3 em, còn 2 chỗ."]),
    ("bang_diem_so_toi_da", lambda: _bang_diem(cho=9, toi_da=1), (), ["Bằng điểm ở chỗ cuối của số tối đa: nhóm 3 em, còn 1 chỗ."]),
    ("nhom_het_cho", NHOM_DAY, (),
     ["Ngành đã hết chỉ tiêu.",
      'Nhóm ngành đã hết chỗ. Cho vào thì lần xét vượt trần nhóm, chưa khoá được. Cách gỡ ghi ở phần "Còn phải xử lý".']),
    ("ban_thu_ky_da_loai", E.SACH, (LOAI,), ['Ban thư ký đã chọn "Loại khỏi lần này".']),
    ("ban_thu_ky_cho_nguyen_vong_ke", E.HET_CHO, ("consider_next_choice",),
     ["Ngành đã hết chỉ tiêu.", 'Ban thư ký đã chọn "Xét nguyện vọng kế".']),
    ("khong_cho_vao_duoc", E.TRUOT_CHUNG, (LOAI,), []),
]


@pytest.mark.parametrize("ten, dong, dang_co, mong", CANH_BAO, ids=[c[0] for c in CANH_BAO])
def test_truoc_khi_cho_vao_thay_moi_dieu_dang_vuot(ten, dong, dang_co, mong):
    assert T.add_warnings(dong(), E._tra_loi(*dang_co)) == mong


def test_cho_em_duoi_san_vao_thi_canh_bao_neu_diem_va_san_cua_tung_nguyen_vong():
    """Dấu phẩy thập phân, như mọi con số khác trên màn; khuôn dữ liệu thì vẫn dấu chấm."""
    dong = E._dong(B._ho_so(nvs=[B._nv(NV, 1, B.HV1, subject_total=D("10")), B._nv(502, 2, B.HV2, subject_total=D("9"))]))
    assert T.add_warnings(dong, {}) == [
        "Dưới điểm sàn ở nguyện vọng 1: được 10,75 điểm, điểm sàn 15,00.",
        "Dưới điểm sàn ở nguyện vọng 2: được 9,75 điểm, điểm sàn 15,00.",
    ]


def test_ly_do_ghep_cau_dung_thu_tu_bang_tra_va_khong_lap():
    mot = T.reasons_text(["tuition_major_mismatch", "thieu_hoc_phi_hk1", "thieu_hoc_phi_hk1"])
    assert mot == T.reasons_text(["thieu_hoc_phi_hk1", "tuition_major_mismatch"]) and mot.count("; ") == 1


# ═══════════════════════════════════════════ câu của từng điều vướng ═══════════════════════════════════════════
NGANH = {5: MajorRef(5, "6720301", "Điều dưỡng", "Cao đẳng", "Chính quy")}
Y_SO = dict(used=3, admitted=4, limit=6)
CAU_VUONG = [
    ("run_missing", {}, "Lần xét chưa kiểm hồ sơ."),
    ("run_outdated", {}, "Kết quả kiểm đã cũ: danh sách, điểm sàn, số tối đa, bảng chỉ tiêu hoặc luật xét đã đổi sau lần kiểm."),
    ("quota_table_not_locked", {}, "Bảng chỉ tiêu năm chưa khoá."),
    ("profile_ineligible", dict(reason_codes=("thieu_hoc_phi_hk1",)), "2 em chưa đạt điều kiện: chưa có khoản học phí học kỳ 1."),
    ("answer_missing", dict(question="seat"), "2 em chưa có câu trả lời về chỗ còn lại."),
    ("answer_missing", dict(question="ethnic"), "2 em chưa có câu trả lời về ưu tiên dân tộc."),
    ("answer_missing", dict(question="inactive"), "2 em chưa có câu trả lời về ngành hoặc loại hình đang ngừng."),
    ("answer_stale", dict(question="seat"), "2 em có câu trả lời về chỗ còn lại đã cũ."),
    ("answer_stale", dict(question="exclude"), '2 em có lựa chọn "Loại khỏi lần này" đã cũ.'),
    ("waiting_supplement", {}, "2 em đang chờ bổ sung giấy ưu tiên dân tộc."),
    ("next_choice_unavailable", {}, '2 em đang được chọn "Xét nguyện vọng kế".'),
    ("tuition_major_mismatch", {}, "2 em có khoản học phí ghi khác ngành đang xét."),
    ("session_cap_missing", dict(offering_academic_info_id=5), "Chưa nhập số em theo Quyết định của ngành Điều dưỡng (Cao đẳng), mã 6720301."),
    ("session_cap_total_mismatch", dict(counts=dict(paper_total=30, member_count=28, removed_counted=1)),
     "Các số trên Quyết định cộng lại là 30 em, mà danh sách có 28 em và đã bỏ có lý do 1 em."),
    ("group_ceiling_exceeded", dict(group_id=9, counts=Y_SO), "Nhóm Sức khoẻ vượt trần: đã dùng 3, lần này trúng 4, trần là 6."),
    ("occupants_major_unclear", dict(cause="not_counted"), "2 em đang chiếm chỗ mà không tìm ra ngành."),
    ("occupants_major_unclear", dict(cause="keys_conflict"), "2 em đang chiếm chỗ mà ghi hai ngành hay hai năm khác nhau."),
    ("nobody_admitted", {}, "Chưa em nào trúng."),
    ("below_floor", {}, "2 em dưới điểm sàn, chưa có ai quyết."),
    ("adjustment_stale", {}, "2 em có điều chỉnh của Admin đã cũ."),
    ("adjustment_hard_limit", dict(reason_codes=("thieu_hoc_phi_hk1",)),
     "2 em được Admin cho vào nhưng nay không vào được: chưa có khoản học phí học kỳ 1."),
    ("major_over_quota", dict(offering_academic_info_id=5, counts=Y_SO),
     "Ngành Điều dưỡng (Cao đẳng), mã 6720301 vượt chỉ tiêu: đã dùng 3, lần này trúng 4, chỉ tiêu là 6."),
    ("major_over_session_cap", dict(offering_academic_info_id=5, counts=dict(admitted=4, limit=3)),
     "Ngành Điều dưỡng (Cao đẳng), mã 6720301 có 4 em trúng, nhiều hơn số tối đa là 3."),
    ("path_over_quota", dict(admission_path_id=8, counts=Y_SO),
     "Đường xét Học bạ vượt chỉ tiêu: đã dùng 3, lần này trúng 4, chỉ tiêu là 6."),
    ("session_cap_differs", dict(offering_academic_info_id=5, counts=dict(on_paper=5, in_list=3, removed_counted=1)),
     "Ngành Điều dưỡng (Cao đẳng), mã 6720301: trên Quyết định 5 em, danh sách có 3 em, đã bỏ có lý do 1 em."),
    ("session_cap_differs", dict(counts=dict(on_paper=5, in_list=3, removed_counted=1)),
     "Các ngành khác trên giấy: trên Quyết định 5 em, danh sách có 3 em, đã bỏ có lý do 1 em."),
    ("session_cap_differs", dict(offering_academic_info_id=5, counts=dict(in_list=0, removed_counted=1)),
     "Ngành Điều dưỡng (Cao đẳng), mã 6720301: chưa nhập số trên Quyết định, danh sách có 0 em, đã bỏ có lý do 1 em."),
    ("session_cap_differs", dict(counts=dict(in_list=1, removed_counted=0)),
     "Các ngành khác trên giấy: chưa nhập số trên Quyết định, danh sách có 1 em, đã bỏ có lý do 0 em."),
    ("tie_seats_left", dict(offering_academic_info_id=5, counts=dict(seats_left=1)),
     "Nhóm bằng điểm của ngành Điều dưỡng (Cao đẳng), mã 6720301 còn trống 1 chỗ."),
    ("below_floor_answers_open", {}, "2 em dưới điểm sàn còn câu Ban thư ký chưa trả lời."),
]


@pytest.mark.parametrize("ma, them, mong", CAU_VUONG, ids=["%s-%d" % (c[0], i) for i, c in enumerate(CAU_VUONG)])
def test_cau_cua_tung_dieu_vuong(ma, them, mong):
    muc = O.BLOCKER_BY_CODE[ma]
    vuong = P._blocker(ma, **{"owner_group": muc.owner_group or "accountant", "profile_ids": (1, 2), **them})
    assert T.blocker_text(vuong, majors=NGANH, group_names={9: "Sức khoẻ"}, path_names={8: "Học bạ"}) == mong


def test_em_chua_ro_nganh_thi_noi_dang_ghi_nganh_nao():
    """Kèm năm: hai khoá có thể trỏ cùng một ngành ở hai năm. Xếp theo mã ngành, không theo thứ tự đọc được."""
    dieu_duong, khong_ten = NGANH[5], MajorRef(77)
    assert T.claimed_majors_text([]) is None
    assert T.claimed_majors_text([(khong_ten, 2026), (dieu_duong, 2027), (dieu_duong, 2026)]) == (
        "Đang ghi ngành Điều dưỡng (Cao đẳng), mã 6720301, năm 2026; Điều dưỡng (Cao đẳng), mã 6720301, năm 2027; "
        "ngành không còn tên (học vụ số 77), năm 2026."
    )


def test_moi_dieu_vuong_deu_co_cau_va_co_ca_kiem():
    assert set(T._BLOCKER_TEXT) == set(O.BLOCKER_BY_CODE) == {c[0] for c in CAU_VUONG}


def test_cac_so_cua_dieu_vuong_that_du_cho_cau_cua_no():
    """Số do ``session_outcome`` đưa ra phải đủ khoá mà câu cần: ca trên tự gõ các số ấy nên không thấy được chỗ lệch."""
    from tests.unit import test_s2_ket_qua_lan_xet as L

    HV1, HV2 = L.HV1, L.HV2
    giay = L._giay({1: HV1, 2: HV1}, bo=[(3, HV2, False)], caps={HV1: 1, HV2: 9}, theo_ten=[("Ngành cũ", 4)])
    kq = L._lan_xet(
        {1: L.DAT(1), 2: (L._dong_cua(2), [L._cau(2, LOAI)])},
        paper=giay, session_caps={HV1: 0}, majors={HV1: P.SeatUse(0, 5), HV2: P.SeatUse(1, 0)}, groups={L.NHOM: P.SeatUse(0, 1)},
        paths={L.DUONG: P.SeatUse(0, 1)},
    )
    ten = {ai: MajorRef(ai, "M%d" % ai, "Ngành %d" % ai) for ai in (HV1, HV2, L.HV3)}
    cau = {b.code: T.blocker_text(b, majors=ten, group_names={L.NHOM: "Nhóm"}, path_names={L.DUONG: "Đường"}) for b in kq.blockers}
    co_so = {c[0] for c in CAU_VUONG if "counts" in c[1]} - {"tie_seats_left"}  # số chỗ của nhóm bằng điểm: ca riêng ở tệp kia
    assert co_so <= set(cau), co_so - set(cau)


# ═══════════════════════════════════════════ khối "kết quả cuối" của một em ═══════════════════════════════════════════
MO = V.DecisionGate(can_answer=True, can_adjust=True, blocked_text=None, rule_outdated=False)


def _chuoi(*cau):
    tra_loi = E._tra_loi(*cau)
    return A.SelectionChain(tuple(tra_loi.values()), tra_loi, max((c.id for c in tra_loi.values()), default=None))


def _khoi(dong, *cau, gate=MO, con_dung=True):
    chuoi = _chuoi(*cau)
    xem = {q: {"id": c.id} for q, c in chuoi.answers.items()}
    ten = {ai: MajorRef(ai, "M%d" % ai, "Ngành %d" % ai) for ai in (B.HV1, B.HV2, B.HV3)}
    return V.member_decision(dong, chuoi, run_id=9, results_current=con_dung, answer_views=xem, majors=ten, gate=gate)


def _cau_hoi(khoi):
    return {q["question"]: q for q in khoi["questions"]}


def test_em_may_thay_dat_thi_trung_va_chi_con_cau_loai():
    khoi = _khoi(E.SACH())
    assert (khoi["outcome"], khoi["decision_source"], khoi["final_choice_id"]) == ("admitted", "machine", NV)
    assert list(_cau_hoi(khoi)) == ["exclude"]


def test_bon_cau_hoi_dung_thu_tu_va_dung_loi():
    dong = E._dong(E._chua_ro_dan_toc(), hv1=dict(used=10, offering_inactive=True))
    assert [(q["question"], q["text"], q["required"]) for q in _khoi(dong)["questions"]] == [
        ("seat", "Có nhận em này vào chỗ còn lại không?", True),
        ("ethnic", "Chưa đủ căn cứ để cộng điểm ưu tiên dân tộc. Xét em này thế nào?", True),
        ("inactive", "Ngành hoặc loại hình của em đang ngừng. Có giữ em ở nguyện vọng này không?", True),
        ("exclude", "Có loại em này khỏi lần xét không?", False),
    ]


def test_cau_ve_cho_ma_may_khong_hoi_thi_chi_hoi_nguyen_vong_ke():
    """Em chưa rõ ưu tiên dân tộc, còn chỗ, còn nguyện vọng sau: chọn được "Xét nguyện vọng kế" dù không ai hỏi chuyện chỗ."""
    cau = _cau_hoi(_khoi(E._dong(E._chua_ro_dan_toc(nvs=E.HAI_NV()))))["seat"]
    assert (cau["text"], cau["required"]) == ("Có xét em này ở nguyện vọng kế không?", False)
    assert {o["kind"]: o["enabled"] for o in cau["options"]} == {CHO: False, "consider_next_choice": True}


def test_em_duoi_san_thi_cau_hoi_danh_dau_tra_loi_truoc():
    cau = _cau_hoi(_khoi(DUOI_SAN_CHUA_RO()))["ethnic"]
    assert (cau["required"], cau["in_advance"]) == (False, True)


def test_ly_do_bat_buoc_dung_hai_loai_cua_ban_thu_ky():
    dong = E._dong(E._chua_ro_dan_toc(), hv1=dict(used=10, offering_inactive=True))
    bat_buoc = {o["kind"] for q in _khoi(dong)["questions"] for o in q["options"] if o["note_required"]}
    assert bat_buoc == {"defer_supplement", LOAI}


def test_em_dang_bi_loai_van_thay_cau_dang_cho_kem_loi_bo_loai_truoc():
    """Người muốn đổi ý phải biết bỏ lựa chọn loại xong thì còn câu nào phải trả lời."""
    khoi = _khoi(E.HET_CHO(), LOAI)
    cau = _cau_hoi(khoi)
    assert (khoi["outcome"], khoi["decision_source"]) == ("excluded", "secretary")
    assert set(cau) == {"seat", "exclude"} and cau["seat"]["required"] is False
    assert {o["blocked_text"] for o in cau["seat"]["options"]} == {"Em đang bị loại khỏi lần này. Bỏ lựa chọn loại trước rồi chọn lại."}
    assert cau["seat"]["text"] == "Có nhận em này vào chỗ còn lại không?"


def test_chi_bo_duoc_cau_dang_co_cau_tra_loi():
    cau = _cau_hoi(_khoi(E.HET_CHO(), CHO))
    assert {q: c["can_clear"] for q, c in cau.items()} == {"seat": True, "exclude": False}


def test_dong_cuoi_de_gui_lai_la_dong_moi_nhat_cua_moi_cau_hoi():
    khoi = _khoi(E.HET_CHO(), E._cau(CHO, so=41), E._cau("admin_add", so=52))
    assert (khoi["last_selection_id"], khoi["based_on_run_id"], khoi["row_hash"]) == (52, 9, E.HET_CHO().row_hash)


def test_bang_diem_thi_neu_so_em_cua_nhom_va_so_cho():
    assert _khoi(_bang_diem(cho=2, toi_da=1))["seat_ties"] == [
        {"limit": "major_quota", "seats": 2, "tied": 3}, {"limit": "session_cap", "seats": 1, "tied": 3},
    ]


CU = dataclasses.replace(MO, blocked_text="Câu giả: đã cũ.")


def test_luot_kiem_da_cu_thi_khong_ket_qua_khong_nut_nao_nhung_van_thay_cau_hoi():
    khoi = _khoi(E.HET_CHO(), CHO, gate=CU, con_dung=False)
    assert (khoi["outcome"], khoi["decision_source"], khoi["final_choice_id"]) == (None, None, None)
    nut = [o for q in khoi["questions"] for o in q["options"]]
    assert nut and {(o["enabled"], o["blocked_text"]) for o in nut} == {(False, "Câu giả: đã cũ.")}
    assert not any(q["can_clear"] for q in khoi["questions"])
    dc = khoi["adjustment"]
    assert (dc["can_add"], dc["can_remove"], dc["can_clear"]) == (False, False, False)
    assert (dc["add_blocked_text"], dc["remove_blocked_text"]) == ("Câu giả: đã cũ.",) * 2


def test_luot_kiem_theo_luat_cu_thi_khong_dung_cau_hoi_tu_dong_thieu_du_kien():
    khoi = _khoi(E.DUOI_SAN(), gate=dataclasses.replace(CU, rule_outdated=True), con_dung=False)
    dc = khoi["adjustment"]
    assert (khoi["questions"], dc["add_choices"], dc["add_warnings"], dc["answers_needed"]) == ([], [], [], [])


def test_luot_kiem_theo_luat_cu_van_doc_duoc_cau_da_tra_loi_nhung_khong_nut_nao():
    """Nâng bản phần mềm giữa chừng: câu Ban thư ký đã trả lời không được biến mất khỏi màn, chỉ là chưa trả lời lại được."""
    khoi = _khoi(E.HET_CHO(), LOAI, CHO, "admin_add", gate=dataclasses.replace(CU, rule_outdated=True), con_dung=False)
    assert [(q["question"], q["text"], q["answer"]["id"]) for q in khoi["questions"]] == [
        ("seat", "Có nhận em này vào chỗ còn lại không?", E._cau(CHO).id), ("exclude", "Có loại em này khỏi lần xét không?", E._cau(LOAI).id),
    ]
    assert {(q["required"], q["in_advance"], q["can_clear"], len(q["options"])) for q in khoi["questions"]} == {(False, False, False, 0)}
    assert (khoi["rule_outdated"], khoi["outcome"], khoi["adjustment"]["current"]["id"]) == (True, None, E._cau("admin_add").id)


def test_luot_kiem_dung_luat_hien_hanh_thi_khong_bao_luat_cu():
    assert [_khoi(E.HET_CHO(), gate=g)["rule_outdated"] for g in (MO, CU)] == [False, False]


def test_admin_da_cho_vao_thi_cau_ve_cho_giu_loi_hoi_nhung_khong_doi_tra_loi():
    """Không được đổi thành "Có xét em này ở nguyện vọng kế không?": máy vẫn đang hỏi chuyện chỗ."""
    khoi = _khoi(E.HET_CHO(), "admin_add")
    cau = _cau_hoi(khoi)["seat"]
    assert (khoi["outcome"], cau["text"], cau["required"]) == ("admitted", "Có nhận em này vào chỗ còn lại không?", False)


CHI_XEM = dataclasses.replace(MO, can_adjust=False)


def test_ban_thu_ky_thay_dieu_chinh_dang_co_nhung_khong_co_nut():
    dc = _khoi(E.HET_CHO(), "admin_add", gate=CHI_XEM)["adjustment"]
    assert dc["current"] is not None and (dc["can_add"], dc["can_remove"], dc["can_clear"]) == (False, False, False)
    assert {dc["add_blocked_text"], dc["remove_blocked_text"]} == {"Chỉ Admin được cho em vào hoặc loại em ra."}


def test_ban_thu_ky_van_thay_admin_cho_vao_duoc_o_dau_va_vuot_gi():
    dc = _khoi(E.HET_CHO(), gate=CHI_XEM)["adjustment"]
    assert [c["choice_id"] for c in dc["add_choices"]] == [NV] and dc["add_warnings"] == ["Ngành đã hết chỉ tiêu."]


def test_nguyen_vong_cho_vao_duoc_kem_ten_nganh_diem_va_san():
    dong = E.DUOI_SAN()
    (muc,) = _khoi(dong)["adjustment"]["add_choices"]
    c = dong.choices[0]
    assert muc["major"]["offering_academic_info_id"] == B.HV1 and muc["major"]["major_code"] == "M%d" % B.HV1
    assert (muc["choice_id"], muc["review_total"], muc["floor_score"]) == (NV, "%.2f" % c.review_total, "%.2f" % c.floor_score)


def test_cho_vao_ma_con_cau_chua_tra_loi_thi_bao_truoc_cau_nao():
    assert _khoi(DUOI_SAN_CHUA_RO())["adjustment"]["answers_needed"] == ["ethnic"]
    assert _khoi(DUOI_SAN_CHUA_RO(), E.DAN_TOC)["adjustment"]["answers_needed"] == []


def test_admin_loai_ra_luon_bam_duoc_ke_ca_em_khong_cho_vao_duoc():
    dc = _khoi(E.TRUOT_CHUNG())["adjustment"]
    assert (dc["can_add"], dc["can_remove"], dc["remove_blocked_text"]) == (False, True, None)


KET_QUA_DANH_SACH = [
    ("chua_kiem", None, (None, "Chưa có kết quả", None)),
    ("con_vuong", lambda: E._kq(E.HET_CHO()), (None, "Chưa có kết quả", None)),
    ("trung", lambda: E._kq(E.SACH()), ("admitted", "Trúng", "machine")),
    ("loai", lambda: E._kq(E.SACH(), "admin_remove"), ("excluded", "Loại", "admin")),
]


@pytest.mark.parametrize("ten, kq, mong", KET_QUA_DANH_SACH, ids=[k[0] for k in KET_QUA_DANH_SACH])
def test_ba_khoa_ket_qua_cuoi_o_danh_sach(ten, kq, mong):
    ra = V.outcome_fields(kq() if kq else None)
    assert (ra["outcome"], ra["outcome_label"], ra["decision_source"]) == mong


# ═══════════════════════════════════════════ tên ngành ═══════════════════════════════════════════
def test_nganh_trung_ten_khac_trinh_do_thi_cau_van_phan_biet_duoc():
    cd, tc = MajorRef(1, "6720301", "Điều dưỡng", "Cao đẳng"), MajorRef(2, "5720301", "Điều dưỡng", "Trung cấp")
    assert (major_text(cd), major_text(tc)) == ("Điều dưỡng (Cao đẳng), mã 6720301", "Điều dưỡng (Trung cấp), mã 5720301")


def test_hoc_vu_khong_con_ten_nganh_thi_neu_so_de_tra():
    assert major_text(MajorRef(77)) == "ngành không còn tên (học vụ số 77)"


def test_sap_nganh_theo_ma_thieu_ma_dung_cuoi():
    a, b, c = MajorRef(3, "5", "A"), MajorRef(2, "6", "A"), MajorRef(1)
    assert sorted((c, b, a), key=major_order) == [a, b, c]
