# -*- coding: utf-8 -*-
"""S2 — điều còn vướng và các số tổng của CẢ lần xét (``admission_review_session_outcome``). Hàm thuần, không CSDL. Mỗi ca kiểm MỘT bất
biến. Dòng kiểm dựng bằng chính máy xét, câu trả lời dựng bằng bộ dựng của ``test_s2_ket_qua_tung_em`` (một nguồn)."""
import itertools
from collections import Counter
from decimal import Decimal as D

import pytest

from app.services import admission_review_outcome as O
from app.services import admission_review_session_outcome as P
from tests.unit import test_gd2b_luat_thuan as B
from tests.unit import test_s2_ket_qua_tung_em as E

pytestmark = pytest.mark.unit

HV1, HV2, HV3 = B.HV1, B.HV2, B.HV3
NHOM, DUONG = B.NHOM, 88
KHAC_NAM = 77  # học vụ mà cổng nhập điểm sàn không nhận


# ═══════════════════════════════════════════ dựng một lần xét ═══════════════════════════════════════════
def _dong_cua(so, *diem_nganh, toi_da=None, hv1=None, **ho_so_kw):
    """Dòng kiểm của hồ sơ ``so``; ``diem_nganh``: (điểm, học vụ) của từng nguyện vọng."""
    nvs = [B._nv(so * 10 + i, i, ai, subject_total=D(str(d))) for i, (d, ai) in enumerate(diem_nganh or ((15, HV1),), start=1)]
    return E._dong(B._ho_so(so, nvs=nvs, **ho_so_kw), toi_da=toi_da, hv1=hv1)


def _cau(so, loai, **kw):
    return E._cau(loai, **{"nv": so * 10 + 1, **kw})


def _lan_xet(em, **ghi_de):
    """``em``: {hồ sơ: (dòng, [câu trả lời])}. Mặc định mọi thứ khác đều ổn: bảng chỉ tiêu đã khoá, chỗ còn nhiều, không có Quyết định cũ."""
    ket_qua = {so: O.profile_outcome(dong, E._tra_loi(*cau)) for so, (dong, cau) in em.items()}
    goc = dict(
        run_blocker=None,
        quota_table_locked=True,
        first_choices={so: HV1 for so in em},
        paper=_giay({so: HV1 for so in em}, compared=False),
        session_caps={},
        accepted_majors={HV1, HV2, HV3},
        rows={so: dong for so, (dong, _) in em.items()},
        outcomes=ket_qua,
        majors={ai: P.SeatUse(100, 0) for ai in (HV1, HV2, HV3)},
        groups={NHOM: P.SeatUse(100, 0)},
        paths={DUONG: P.SeatUse(None, 0)},
        group_of_major={ai: NHOM for ai in (HV1, HV2, HV3)},
    )
    goc.update(ghi_de)
    return P.session_outcome(P.SessionFacts(**goc))


def _giay(dang_co, *, bo=(), caps=None, theo_ten=(), compared=True, nhan=(HV1, HV2, HV3)):
    """Phép so với Quyết định cũ. ``dang_co``: {hồ sơ: ngành}; ``bo``: (hồ sơ, ngành, đưa nhầm)."""
    dong = [P.MemberLine(i, so, False, False, ai) for i, (so, ai) in enumerate(dang_co.items(), start=1)]
    dong += [P.MemberLine(1000 + i, so, True, nham, ai) for i, (so, ai, nham) in enumerate(bo)]
    return P.compare_with_paper(dong, caps=caps or {}, caps_by_label=theo_ten, accepted_majors=set(nhan), compared=compared)


def _ma(kq):
    return [b.code for b in kq.blockers]


def _muc(kq, ma):
    ra = [b for b in kq.blockers if b.code == ma]
    assert len(ra) == 1, (ma, _ma(kq))
    return ra[0]


DAT = lambda so: (_dong_cua(so), [])  # noqa: E731
DUOI_SAN = lambda so: (_dong_cua(so, (10, HV1)), [])  # noqa: E731
DA_LOAI = lambda so: (_dong_cua(so), [_cau(so, E.LOAI)])  # noqa: E731
ADMIN_CHO_VAO = lambda so: (_dong_cua(so, hv1=dict(used=10)), [_cau(so, "admin_add")])  # noqa: E731


# ═══════════════════════════════════════════ không vướng gì ═══════════════════════════════════════════
def test_moi_em_dat_thi_khong_dieu_vuong_nao():
    kq = _lan_xet({1: DAT(1), 2: DAT(2)})
    assert (kq.blockers, kq.blocks_proposal, kq.blocks_lock) == ((), False, False)


def test_ba_so_tong_cong_lai_bang_so_em_trong_danh_sach():
    kq = _lan_xet({1: DAT(1), 2: DA_LOAI(2), 3: DUOI_SAN(3), 4: DAT(4)})
    assert (kq.admitted, kq.excluded, kq.undecided) == (2, 1, 1)


# ═══════════════════════════════════════════ chưa có lượt kiểm dùng được ═══════════════════════════════════════════
@pytest.mark.parametrize("ma", ["run_missing", "run_outdated"])
def test_khong_co_luot_kiem_dung_duoc_thi_chi_neu_dieu_khong_can_luot_kiem(ma):
    """Chưa kiểm mà nói "không em nào trúng" hay "em chưa có dòng" là nói thừa, và chôn mất việc cần làm trước."""
    kq = _lan_xet({}, run_blocker=ma, first_choices={1: HV1, 2: HV1}, quota_table_locked=False)
    assert (_ma(kq), kq.undecided) == ([ma, "quota_table_not_locked"], 2)


@pytest.mark.parametrize("ma,co_em,mong", [
    ("run_missing", True, "Chạy kiểm hồ sơ."),
    ("run_outdated", True, 'Bấm "Kiểm lại".'),
    ("run_missing", False, "Thêm em vào danh sách rồi kiểm hồ sơ."),
    ("run_outdated", False, "Thêm em vào danh sách rồi kiểm hồ sơ."),
])
def test_danh_sach_trong_thi_dan_them_em_truoc(ma, co_em, mong):
    """Danh sách trống thì nút chạy kiểm khoá: dặn bấm nó là dặn một việc chưa làm được."""
    kq = _lan_xet({}, run_blocker=ma, first_choices={1: HV1} if co_em else {})
    assert (_muc(kq, ma).owner_group, _muc(kq, ma).next_step) == ("admin", mong)


def test_chua_kiem_van_so_duoc_so_em_voi_quyet_dinh_cu():
    giay = _giay({1: HV1, 2: HV1}, caps={HV1: 5})
    kq = _lan_xet({}, run_blocker="run_missing", first_choices={1: HV1, 2: HV1}, paper=giay, session_caps={HV1: 5})
    assert _ma(kq) == ["run_missing", "session_cap_total_mismatch", "session_cap_differs"]


def test_chua_kiem_van_neu_em_chiem_cho_ma_chua_ro_nganh():
    kq = _lan_xet({}, run_blocker="run_missing", first_choices={1: HV1}, unclear_occupants=((9, "not_counted"),))
    assert _ma(kq) == ["occupants_major_unclear", "run_missing"]


def test_khong_co_luot_kiem_ma_van_dua_ket_qua_vao_thi_loi():
    with pytest.raises(ValueError):
        _lan_xet({1: DAT(1)}, run_blocker="run_outdated")


def test_em_trong_danh_sach_ma_luot_kiem_khong_co_dong_thi_vuong():
    kq = _lan_xet({1: DAT(1)}, first_choices={1: HV1, 9: HV1})
    muc = _muc(kq, "profile_ineligible")
    assert (muc.reason_codes, muc.profile_ids, kq.undecided) == (("member_without_row",), (9,), 1)


# ═══════════════════════════════════════════ gộp điều vướng của từng em ═══════════════════════════════════════════
def test_cung_ma_cung_cau_hoi_thi_gop_mot_muc_kem_moi_ho_so():
    het_cho = {so: (_dong_cua(so, hv1=dict(used=10)), []) for so in (3, 1, 2)}
    assert _muc(_lan_xet(het_cho), "answer_missing").profile_ids == (1, 2, 3)


def test_khac_cau_hoi_thi_hai_muc_rieng():
    kq = _lan_xet({1: (_dong_cua(1, hv1=dict(used=10, offering_inactive=True)), [])})
    assert [(b.code, b.question) for b in kq.blockers if b.code == "answer_missing"] == [("answer_missing", "seat"), ("answer_missing", "inactive")]


def test_ho_so_chua_du_dieu_kien_chia_theo_nhom_xu_ly_cua_tung_ma():
    """Thiếu học phí là việc của Kế toán, giấy chưa duyệt là việc của Người duyệt giấy: em vướng cả hai đứng ở cả hai mục."""
    dong = E._dong(B._ho_so(1, tuition=None, docs={B.HOC_BA: B._giay(status="uploaded")}))
    muc = [b for b in _lan_xet({1: (dong, [])}).blockers if b.code == "profile_ineligible"]
    assert [(b.owner_group, b.reason_codes, b.profile_ids) for b in muc] == [
        ("document_reviewer", ("mandatory_document_not_verified",), (1,)),
        ("accountant", ("thieu_hoc_phi_hk1",), (1,)),
    ]


def test_dieu_chan_dung_truoc_canh_bao():
    kq = _lan_xet({1: DAT(1), 2: DUOI_SAN(2)}, majors={HV1: P.SeatUse(0, 5)})
    assert _ma(kq) == ["below_floor", "major_over_quota"]


# ═══════════════════════════════════════════ em dưới sàn, và danh sách không em nào trúng ═══════════════════════════════════════════
def test_ca_danh_sach_duoi_san_thi_van_de_xuat_duoc_nhung_chua_khoa_duoc():
    kq = _lan_xet({1: DUOI_SAN(1), 2: DUOI_SAN(2)})
    assert (set(_ma(kq)), kq.blocks_proposal, kq.blocks_lock) == ({"below_floor", "nobody_admitted"}, False, True)


def test_admin_cho_mot_em_duoi_san_vao_va_loai_em_kia_thi_khoa_duoc():
    em = {1: (_dong_cua(1, (10, HV1)), [_cau(1, "admin_add")]), 2: (_dong_cua(2, (10, HV1)), [_cau(2, "admin_remove")])}
    assert _lan_xet(em).blockers == ()


def test_ca_danh_sach_da_bi_loai_thi_khong_de_xuat_duoc():
    kq = _lan_xet({1: DA_LOAI(1), 2: DA_LOAI(2)})
    assert (_ma(kq), kq.blocks_proposal) == (["nobody_admitted"], True)


def test_em_duoi_san_con_cau_de_trong_thi_chi_nhac():
    kq = _lan_xet({1: DAT(1), 2: (_dong_cua(2, (10, HV1), hv1=dict(major_inactive=True)), [])})
    muc = _muc(kq, "below_floor_answers_open")
    assert (muc.profile_ids, muc.blocks_proposal, muc.blocks_lock) == ((2,), False, False)


# ═══════════════════════════════════════════ chỗ của nhóm, ngành, đường xét ═══════════════════════════════════════════
def test_vuot_tran_nhom_thi_chan_ke_ca_khi_do_admin_cho_vao():
    em = {1: DAT(1), 2: (_dong_cua(2, (10, HV1)), [_cau(2, "admin_add")])}
    kq = _lan_xet(em, groups={NHOM: P.SeatUse(limit=100, used=99)})
    muc = _muc(kq, "group_ceiling_exceeded")
    assert (muc.group_id, dict(muc.counts), kq.blocks_proposal) == (NHOM, {"used": 99, "admitted": 2, "limit": 100}, True)


def test_vua_du_tran_nhom_thi_khong_chan():
    assert _lan_xet({1: DAT(1), 2: DAT(2)}, groups={NHOM: P.SeatUse(limit=100, used=98)}).blockers == ()


def test_tran_nhom_cong_em_cua_moi_nganh_trong_nhom():
    em = {1: DAT(1), 2: (_dong_cua(2, (15, HV2)), [])}
    kq = _lan_xet(em, first_choices={1: HV1, 2: HV2}, groups={NHOM: P.SeatUse(limit=100, used=99)})
    assert _ma(kq) == ["group_ceiling_exceeded"]


def test_em_bi_loai_khong_tinh_vao_cho_cua_nhom():
    kq = _lan_xet({1: DAT(1), 2: DA_LOAI(2)}, groups={NHOM: P.SeatUse(limit=100, used=99)})
    assert (kq.blockers, dict(kq.group_admitted)) == ((), {NHOM: 1})


NHOM_KHAC = 99


def _hai_nhom(em, *, nhom, nhom_khac, **ghi_de):
    """``HV1`` ở ``NHOM``, ``HV2`` ở nhóm khác."""
    return _lan_xet(em, group_of_major={HV1: NHOM, HV2: NHOM_KHAC}, groups={NHOM: nhom, NHOM_KHAC: nhom_khac}, **ghi_de)


def test_nhom_da_vuot_tran_tu_truoc_thi_chan_ke_ca_khi_moi_em_cua_nhom_ay_bi_loai():
    """Trần hạ sau khi đã dùng: 6 + 0 vẫn lớn hơn 5. Nhóm kia có em trúng nên lần xét không vướng gì khác."""
    em = {1: DA_LOAI(1), 2: (_dong_cua(2, (15, HV2)), [])}
    kq = _hai_nhom(em, first_choices={1: HV1, 2: HV2}, nhom=P.SeatUse(limit=5, used=6), nhom_khac=P.SeatUse(100, 0))
    assert [(b.code, b.group_id, dict(b.counts)) for b in kq.blockers] == [
        ("group_ceiling_exceeded", NHOM, {"used": 6, "admitted": 0, "limit": 5})
    ]
    assert (kq.exceeded_groups, dict(kq.group_admitted)) == ({NHOM}, {NHOM: 0, NHOM_KHAC: 1})


def test_nhom_chi_co_o_nguyen_vong_khac_cua_em_thi_khong_keo_vao():
    """Em trúng nguyện vọng một; nhóm của nguyện vọng hai đã vượt trần từ trước là chuyện của lần xét khác."""
    em = {1: (_dong_cua(1, (15, HV1), (15, HV2)), [])}
    kq = _hai_nhom(em, nhom=P.SeatUse(100, 0), nhom_khac=P.SeatUse(limit=5, used=6))
    assert (kq.blockers, kq.exceeded_groups) == ((), frozenset())


def test_chua_kiem_van_neu_nhom_da_vuot_tran():
    """Kiểm xong cũng không khoá được: nói sớm để Admin nâng trần trước."""
    kq = _lan_xet({}, run_blocker="run_missing", first_choices={1: HV1}, groups={NHOM: P.SeatUse(limit=5, used=6)})
    assert set(_ma(kq)) == {"run_missing", "group_ceiling_exceeded"}


#: Bảng đang mở thì nâng trần được ngay, nên việc mở khoá đi sau chữ "đang khoá thì": bảo Admin mở khoá một bảng đang mở là chỉ sai việc.
NANG_TRAN = "Admin nâng trần ở Bảng chỉ tiêu năm. Bảng đang khoá thì mở khoá hết các lần xét đang khoá của năm, rồi mở khoá bảng."


@pytest.mark.parametrize("bang_khoa", [True, False], ids=["bang_khoa", "bang_mo"])
@pytest.mark.parametrize(
    "da_dung, ai_go, loi_ra",
    [
        (3, "secretary", "Bớt số em trúng của nhóm. Không bớt được thì " + NANG_TRAN),
        (5, "secretary", "Bớt số em trúng của nhóm. Không bớt được thì " + NANG_TRAN),
        (6, "admin", "Nhóm đã vượt trần từ trước lần này, bớt hết em cũng chưa đủ. " + NANG_TRAN),
    ],
    ids=["con_cho", "vua_day", "da_vuot_tu_truoc"],
)
def test_nhom_vuot_tran_thi_giao_dung_nguoi_go_duoc(da_dung, ai_go, loi_ra, bang_khoa):
    """Ban thư ký chỉ bớt được em của lần này. Loại hết em mà vẫn vướng thì không được giao cho Ban thư ký."""
    nen = dict(quota_table_locked=bang_khoa, groups={NHOM: P.SeatUse(limit=5, used=da_dung)})
    muc = _muc(_lan_xet({so: DAT(so) for so in (1, 2, 3)}, **nen), "group_ceiling_exceeded")
    assert (muc.owner_group, muc.next_step) == (ai_go, loi_ra)
    loai_het = _lan_xet({so: DA_LOAI(so) for so in (1, 2, 3)}, **nen)
    assert ("group_ceiling_exceeded" in _ma(loai_het)) is (ai_go == "admin")


@pytest.mark.parametrize("da_dung, may, admin", [(5, 0, 1), (4, 0, 2), (4, 1, 2)], ids=["day", "con_mot_cho", "them_em_may_xet"])
def test_nhom_vuot_tran_vi_em_admin_cho_vao_thi_giao_admin(da_dung, may, admin):
    em = {**{so: DAT(so) for so in range(1, may + 1)}, **{so: ADMIN_CHO_VAO(so) for so in range(11, 11 + admin)}}
    muc = _muc(_lan_xet(em, groups={NHOM: P.SeatUse(limit=5, used=da_dung)}), "group_ceiling_exceeded")
    assert (muc.owner_group, muc.next_step) == (
        "admin",
        "Số em Admin cho vào nhiều hơn số chỗ còn lại của nhóm, Ban thư ký không loại được các em ấy. Admin bỏ điều chỉnh hoặc loại bớt em. "
        "Không bớt được thì " + NANG_TRAN,
    )


def _ban_thu_ky_loai(so, dong, cau):
    """Ban thư ký loại em ấy nếu cổng ghi cho."""
    return (dong, cau + [_cau(so, E.LOAI)]) if O.answer_refusal(E.LOAI, dong, E._tra_loi(*cau)) is None else (dong, cau)


def test_vet_can_nguoi_go_nhom_vuot_tran_dung_bang_viec_ban_thu_ky_lam_duoc():
    """Ban thư ký loại hết những em mình loại được: vẫn vướng thì người gỡ phải là Admin, hết vướng thì phải là Ban thư ký."""
    da_gap = Counter()
    for da_dung, may, admin in itertools.product(range(8), range(4), range(4)):
        if may + admin == 0:
            continue
        em = {**{so: DAT(so) for so in range(1, may + 1)}, **{so: ADMIN_CHO_VAO(so) for so in range(11, 11 + admin)}}
        nen = dict(groups={NHOM: P.SeatUse(limit=5, used=da_dung)})
        muc = [b for b in _lan_xet(em, **nen).blockers if b.code == "group_ceiling_exceeded"]
        sau = _ma(_lan_xet({so: _ban_thu_ky_loai(so, *x) for so, x in em.items()}, **nen))
        mong = [] if da_dung + may + admin <= 5 else ["admin" if "group_ceiling_exceeded" in sau else "secretary"]
        assert [b.owner_group for b in muc] == mong, (da_dung, may, admin)
        da_gap.update(mong)
    assert set(da_gap) == {"admin", "secretary"}


def test_duong_xet_da_vuot_tu_truoc_thi_canh_bao_ke_ca_khi_lan_nay_khong_em_nao_trung_o_do():
    kq = _lan_xet({1: DA_LOAI(1)}, paths={DUONG: P.SeatUse(limit=5, used=6)})
    assert dict(_muc(kq, "path_over_quota").counts) == {"used": 6, "admitted": 0, "limit": 5}
    assert (kq.exceeded_paths, _lan_xet({1: DAT(1)}).exceeded_paths) == ({DUONG}, frozenset())


@pytest.mark.parametrize(
    "ghi_de, ma",
    [
        (dict(majors={HV1: P.SeatUse(1, 0)}), "major_over_quota"),
        (dict(session_caps={HV1: 1}), "major_over_session_cap"),
        (dict(paths={DUONG: P.SeatUse(1, 0)}), "path_over_quota"),
    ],
    ids=["chi_tieu_nganh", "so_toi_da", "duong_xet"],
)
def test_vuot_nganh_so_toi_da_hay_duong_xet_thi_chi_canh_bao(ghi_de, ma):
    kq = _lan_xet({1: DAT(1), 2: DAT(2)}, **ghi_de)
    assert (_ma(kq), kq.blocks_lock) == ([ma], False)


def test_so_theo_nganh_tinh_o_nguyen_vong_cuoi_chu_khong_o_nguyen_vong_thu_nhat():
    """Nguyện vọng một dưới sàn, em trúng nguyện vọng hai."""
    kq = _lan_xet({1: (_dong_cua(1, (10, HV1), (15, HV2)), [])})
    assert [(m.offering_academic_info_id, m.admitted) for m in kq.majors] == [(HV2, 1)]


def test_em_chua_co_nguyen_vong_cuoi_tinh_o_nguyen_vong_thu_nhat():
    kq = _lan_xet({1: (E._dong(B._ho_so(1, tuition=None)), [])}, first_choices={1: HV3})
    assert [(m.offering_academic_info_id, m.undecided) for m in kq.majors] == [(HV3, 1)]


# ═══════════════════════════════════════════ em chiếm chỗ mà chưa rõ ngành ═══════════════════════════════════════════
def test_em_chua_ro_nganh_thi_chan_moi_nguyen_nhan_mot_muc():
    kq = _lan_xet({1: DAT(1)}, unclear_occupants=((9, "not_counted"), (7, "keys_conflict"), (3, "not_counted")))
    assert [(b.cause, b.profile_ids) for b in kq.blockers] == [("keys_conflict", (7,)), ("not_counted", (3, 9))]


# ═══════════════════════════════════════════ so với Quyết định cũ: N = M + K ═══════════════════════════════════════════
def test_tong_tren_giay_bang_em_dang_co_cong_em_da_bo_co_ly_do():
    giay = _giay({1: HV1, 2: HV1}, bo=[(3, HV2, False)], caps={HV1: 2, HV2: 1})
    assert (giay.paper_total, giay.member_count, giay.removed_counted, giay.matches) == (3, 2, 1, True)


def test_em_dua_nham_khong_tinh_vao_so_da_bo():
    giay = _giay({1: HV1}, bo=[(2, HV1, True)], caps={HV1: 1})
    assert (giay.removed_counted, giay.removed_as_mistake, giay.matches) == (0, 1, True)


def test_so_theo_ten_cung_cong_vao_tong():
    assert _giay({1: HV1, 2: KHAC_NAM}, caps={HV1: 1}, theo_ten=[("Nghề đã xoá", 1)]).matches is True


def test_so_theo_hoc_vu_nay_da_xoa_van_cong_vao_tong():
    """Học vụ bị xoá sau khi đã nhập: tổng trên giấy không được tự nhỏ đi."""
    giay = _giay({1: HV1}, caps={HV1: 1, KHAC_NAM: 4})
    assert (giay.paper_total, giay.other and giay.other.on_paper) == (5, 4)


def test_em_bo_nhieu_lan_thi_theo_lan_bo_gan_nhat():
    dong = [P.MemberLine(1, 5, True, True, HV1), P.MemberLine(2, 5, True, False, HV1)]
    for thu_tu in (dong, dong[::-1]):
        giay = P.compare_with_paper(thu_tu, caps={HV1: 1}, caps_by_label=(), accepted_majors={HV1}, compared=True)
        assert (giay.removed_counted, giay.removed_as_mistake) == (1, 0)


def test_em_bo_ra_roi_dua_lai_thi_la_em_dang_co():
    dong = [P.MemberLine(1, 5, True, False, HV1), P.MemberLine(2, 5, False, False, HV1)]
    giay = P.compare_with_paper(dong, caps={HV1: 1}, caps_by_label=(), accepted_majors={HV1}, compared=True)
    assert (giay.member_count, giay.removed_counted) == (1, 0)


def test_tong_lech_thi_chan_kem_ba_so():
    kq = _lan_xet({1: DAT(1)}, paper=_giay({1: HV1}, bo=[(2, HV1, False)], caps={HV1: 5}), session_caps={HV1: 5})
    muc = _muc(kq, "session_cap_total_mismatch")
    assert (dict(muc.counts), kq.blocks_proposal) == ({"paper_total": 5, "member_count": 1, "removed_counted": 1}, True)


def test_chua_gan_quyet_dinh_cu_thi_khong_so_gi():
    giay = _giay({1: HV1}, caps={HV1: 5}, compared=False)
    kq = _lan_xet({1: DAT(1)}, paper=giay, session_caps={HV1: 5})
    assert (kq.blockers, giay.matches, [m.differs for m in giay.majors]) == ((), None, [False])


# ═══════════════════════════════════════════ so từng ngành ═══════════════════════════════════════════
def test_nhap_nham_so_cua_hai_nganh_thi_canh_bao_dung_hai_nganh_va_van_de_xuat_duoc():
    em = {1: DAT(1), 2: DAT(2), 3: (_dong_cua(3, (15, HV2)), [])}
    nganh = {1: HV1, 2: HV1, 3: HV2}
    kq = _lan_xet(em, first_choices=nganh, paper=_giay(nganh, caps={HV1: 1, HV2: 2}), session_caps={HV1: 2, HV2: 2})
    assert [(b.code, b.offering_academic_info_id) for b in kq.blockers] == [("session_cap_differs", HV1), ("session_cap_differs", HV2)]
    assert kq.blocks_proposal is False


def test_nganh_ngoai_danh_sach_nhan_thi_so_gop_mot_hang_khong_ghep_theo_ten():
    giay = _giay({1: HV1, 2: KHAC_NAM, 3: None}, caps={HV1: 1}, theo_ten=[("Tên A", 1), ("Tên B", 1)])
    assert (giay.other, [m.differs for m in giay.majors]) == (P.PaperOther(2, 2, 0, False), [False])


def test_hang_gop_chua_nhap_dong_nao_khac_voi_da_nhap_so_0():
    """Hai ca cùng cộng ra 0. Chỉ một ca là có người đã đọc giấy và ghi 0, dù ghi theo tên hay theo học vụ nay đã xoá."""
    khac = {1: HV1, 2: KHAC_NAM}
    assert _giay(khac, caps={HV1: 1}).other == P.PaperOther(None, 1, 0, True)
    assert _giay(khac, caps={HV1: 1}, theo_ten=[("Tên A", 0)]).other == P.PaperOther(0, 1, 0, True)
    assert _giay(khac, caps={HV1: 1, KHAC_NAM: 0}).other == P.PaperOther(0, 1, 0, True)
    assert _giay({1: HV1}, caps={HV1: 1}, theo_ten=[("Tên A", 0)]).other == P.PaperOther(0, 0, 0, False)


def test_hang_nao_chua_nhap_so_thi_dieu_lech_khong_ghi_so_0():
    """Ghi "trên Quyết định 0 em" cho một hàng chưa ai nhập là bịa số của giấy. ``HV2`` chỉ còn em đã bỏ."""
    giay = _giay({1: HV1, 2: KHAC_NAM}, bo=[(3, HV2, False)], caps={HV1: 2})
    kq = _lan_xet({1: DAT(1)}, paper=giay, session_caps={HV1: 2})
    assert {b.offering_academic_info_id: dict(b.counts) for b in kq.blockers if b.code == "session_cap_differs"} == {
        HV1: {"on_paper": 2, "in_list": 1, "removed_counted": 0},
        HV2: {"in_list": 0, "removed_counted": 1},
        None: {"in_list": 1, "removed_counted": 0},
    }


def test_hang_gop_lech_thi_canh_bao_sau_cung_khong_kem_nganh():
    giay = _giay({1: HV1, 2: KHAC_NAM}, caps={HV1: 2})
    kq = _lan_xet({1: DAT(1)}, paper=giay, session_caps={HV1: 2})
    assert [b.offering_academic_info_id for b in kq.blockers if b.code == "session_cap_differs"] == [HV1, None]


def test_em_da_bo_co_ly_do_tinh_vao_nganh_cua_em_ay():
    giay = _giay({1: HV1}, bo=[(2, HV2, False)], caps={HV1: 1, HV2: 1})
    assert [(m.offering_academic_info_id, m.differs) for m in giay.majors] == [(HV1, False), (HV2, False)]


# ═══════════════════════════════════════════ ngành còn thiếu số ═══════════════════════════════════════════
def _hai_nganh(so=1):
    """Nguyện vọng một ở ``HV1``, nguyện vọng hai ở ``HV2``."""
    return _dong_cua(so, (15, HV1), (15, HV2))


def test_nganh_cua_moi_nguyen_vong_deu_phai_co_so():
    kq = _lan_xet({1: (_hai_nganh(), [])}, paper=_giay({1: HV1}, caps={HV1: 1}), session_caps={HV1: 1})
    muc = _muc(kq, "session_cap_missing")
    assert (muc.offering_academic_info_id, kq.blocks_proposal) == (HV2, True)


def test_nganh_ma_cong_nhap_san_khong_nhan_thi_khong_doi_so_theo_hoc_vu():
    """Đòi số ở ngành mà không ô nào nhập được là kẹt hẳn."""
    kq = _lan_xet(
        {1: (_hai_nganh(), [])}, paper=_giay({1: HV1}, caps={HV1: 1}), session_caps={HV1: 1}, accepted_majors={HV1}
    )
    assert kq.blockers == ()


def test_so_0_la_da_nhap():
    kq = _lan_xet({1: (_hai_nganh(), [])}, paper=_giay({1: HV1}, caps={HV1: 1, HV2: 0}), session_caps={HV1: 1, HV2: 0})
    assert kq.blockers == ()


def test_nganh_da_bao_thieu_so_thi_khong_bao_them_lech_so():
    kq = _lan_xet({1: DAT(1)}, paper=_giay({1: HV1}, caps={}), session_caps={})
    assert "session_cap_differs" not in _ma(kq)


def test_khong_co_quyet_dinh_cu_thi_khong_doi_so_cua_nganh_nao():
    assert _lan_xet({1: DAT(1)}).blockers == ()


# ═══════════════════════════════════════════ nhắc còn trống chỗ ở nhóm bằng điểm ═══════════════════════════════════════════
def _nhom(diem, cho, *, trung=(), loai=(), toi_da=None):
    """Các em cùng xét vào ``HV1`` còn ``cho`` chỗ; ``trung`` / ``loai``: em Ban thư ký đã cho trúng / đã loại (đánh số từ 1)."""
    hv = {HV1: B._hv(HV1, annual_quota=cho or 1, used=0 if cho else 1), HV2: B._hv(HV2), HV3: B._hv(HV3)}
    run = B._run(hv=hv, scope_kind="list", session_caps={} if toi_da is None else {HV1: toi_da})
    ho_so = [B._ho_so(i, nvs=[B._nv(i * 10 + 1, 1, HV1, subject_total=D(str(15 + d)))]) for i, d in enumerate(diem, start=1)]
    rows = {r.profile_id: O.row_from_columns(r.column_values()) for r in B._chay(*ho_so, run=run).rows}
    cau = {i: [_cau(i, E.LOAI)] if i in loai else [_cau(i, E.CHO)] if i in trung else [] for i in rows}
    ket_qua = {i: O.profile_outcome(rows[i], E._tra_loi(*cau[i])) for i in rows}
    return P.tie_seats_left(rows, ket_qua)


def test_nhom_ba_em_hai_cho_moi_cho_trung_mot_thi_nhac_con_mot():
    assert _nhom((1, 1, 1), 2, trung=(1,), loai=(2, 3)) == {HV1: 1}


def test_nhom_da_du_cho_thi_khong_nhac():
    assert _nhom((1, 1, 1), 2, trung=(1, 2), loai=(3,)) == {}


def test_cho_cua_em_diem_cao_hon_da_bi_loai_khong_tinh_la_trong():
    """Em điểm 2 bị loại, nhóm dưới còn một chỗ và đã cho trúng một: không nhắc, vì chỗ của em trên không tự chuyển xuống."""
    assert _nhom((2, 1, 1), 2, trung=(2,), loai=(1, 3)) == {}


def test_con_em_chua_quyet_thi_chua_nhac():
    """Hai em đã bị loại, em thứ ba chưa ai quyết: cho em ấy trúng rồi vẫn còn một chỗ, nhưng nhắc lúc này là nhắc sớm."""
    assert _nhom((1, 1, 1), 2, loai=(2, 3)) == {}


def test_gioi_han_kia_da_het_cho_thi_khong_con_cho_nao_de_nhac():
    """Hai em bằng điểm ở số tối đa (còn một), nhưng ngành đã hết chỗ."""
    assert _nhom((1, 1), 0, loai=(1, 2), toi_da=1) == {}


def _doi_chung(diem, cho, toi_da, trung):
    """Đối chứng: thử cho thêm từng em cùng điểm vào tới khi vượt một giới hạn. Em điểm cao hơn tính là đã lấy chỗ."""
    ra = 0
    han = [cho] + ([] if toi_da is None else [toi_da])
    for muc in set(diem):
        nhom = [i for i, d in enumerate(diem, start=1) if d == muc]
        tren = sum(1 for d in diem if d > muc)
        if not any(tren < h < tren + len(nhom) for h in han):
            continue
        da = len([i for i in nhom if i in trung])
        them = 0
        while da + them < len(nhom) and all(tren + da + them + 1 <= h for h in han):
            them += 1
        ra += them
    return ra


def test_vet_can_nhac_trong_cho_khop_doi_chung():
    """Mọi cách xếp điểm của ba em × số chỗ × số tối đa × mọi tập em trúng. Em máy thấy đạt thì không ghi câu nào khi trúng."""
    co_nhac = 0
    for diem in itertools.product((1, 2, 3), repeat=3):
        for cho, toi_da in itertools.product(range(4), (None, 0, 1, 2)):
            for k in range(4):
                for trung in itertools.combinations((1, 2, 3), k):
                    loai = tuple(i for i in (1, 2, 3) if i not in trung)
                    co = sum(_nhom(diem, cho, trung=trung, loai=loai, toi_da=toi_da).values())
                    assert co == _doi_chung(diem, cho, toi_da, trung), (diem, cho, toi_da, trung)
                    co_nhac += bool(co)
    assert co_nhac > 0


def test_nhac_trong_cho_la_canh_bao_kem_nganh_va_so_cho():
    hv1 = dict(annual_quota=1)
    ho_so = [B._ho_so(i, nvs=[B._nv(i * 10 + 1, 1, HV1)]) for i in (1, 2)]
    hv = {HV1: B._hv(HV1, **hv1), HV2: B._hv(HV2), HV3: B._hv(HV3)}
    rows = {r.profile_id: O.row_from_columns(r.column_values()) for r in B._chay(*ho_so, run=B._run(hv=hv, scope_kind="list")).rows}
    khac = _dong_cua(3, (15, HV2))
    em = {1: (rows[1], [_cau(1, E.LOAI)]), 2: (rows[2], [_cau(2, E.LOAI)]), 3: (khac, [])}
    kq = _lan_xet(em)
    muc = _muc(kq, "tie_seats_left")
    assert (muc.offering_academic_info_id, dict(muc.counts), kq.blocks_lock) == (HV1, {"seats_left": 1}, False)
    assert {m.offering_academic_info_id: m.tie_seats_left for m in kq.majors} == {HV1: 1, HV2: 0}
