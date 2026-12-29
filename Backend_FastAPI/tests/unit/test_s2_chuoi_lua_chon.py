# -*- coding: utf-8 -*-
"""S2 — đọc chuỗi lựa chọn của một em thành câu trả lời của từng câu hỏi (``admission_review_answers``). Hàm thuần, không CSDL.

Mỗi ca kiểm MỘT bất biến. Ca vét cạn so với :func:`_so_ghi_tay`, viết độc lập: đi từng dòng theo thời gian như người ngồi ghi sổ, không
dùng khái niệm "mốc" của mã.
"""
import itertools

import pytest

from app.models.admission_review_selection import SELECTION_QUESTION_BY_KIND
from app.services import admission_review_answers as A
from app.services import admission_review_rules as R

pytestmark = pytest.mark.unit

HIEN_HANH = {"year": "gd2b-4", "list": "gd2c-list-3"}
#: Chép tay, KHÔNG đọc từ mã: bản phần mềm nào còn hiểu "dòng mới thay hẳn mọi dòng trước".
TRUOC_KHI_HOI_TUNG_CAU = [
    ("year", "gd2b-1"),
    ("year", "gd2b-2"),
    ("year", "gd2b-3"),
    ("list", "gd2c-list-1"),
    ("list", "gd2c-list-2"),
]
SAU_NAY = {"year": "gd2b-99", "list": "gd2c-list-99"}
BAM = "a" * 64

CHO, DAN_TOC, NGUNG, LOAI = (
    "admit_over_major_quota",
    "admit_without_ethnic_bonus",
    "keep_despite_inactive",
    "exclude_this_session",
)


def _chuoi(*dong, pham_vi="list"):
    """Dựng một chuỗi nối tiếp đúng luật CSDL. Mỗi dòng: loại, hoặc (loại, {ô ghi đè}). Mặc định ghi theo bộ luật hiện hành, dựa lượt 7."""
    ra = []
    for i, d in enumerate(dong, start=1):
        loai, ghi_de = (d, {}) if isinstance(d, str) else d
        goc = dict(
            id=i,
            kind=loai,
            choice_id=501,
            based_on_run_id=7,
            based_on_row_hash=BAM,
            based_on_rule_version=HIEN_HANH[pham_vi],
            supersedes_id=i - 1 or None,
        )
        goc.update(ghi_de)
        ra.append(A.SelectionLine(**goc))
    return ra


def _doc(chuoi, *, pham_vi="list", bam=BAM, luat=None, ly_do_dau_vao=lambda luot: None):
    return A.read_answers(
        chuoi,
        scope_kind=pham_vi,
        current_row_hash=bam,
        latest_run_rule_version=luat or HIEN_HANH[pham_vi],
        input_reason_of=ly_do_dau_vao,
    )


def _tom_tat(ket_qua):
    """{câu hỏi: (loại, lý do cũ)}."""
    return {cau: (c.kind, c.stale_reasons) for cau, c in ket_qua.answers.items()}


# ═══════════════════════════════════════════ mỗi câu hỏi một câu trả lời ═══════════════════════════════════════════
def test_tra_loi_cau_thu_hai_khong_lam_mat_cau_thu_nhat():
    assert _tom_tat(_doc(_chuoi(CHO, DAN_TOC))) == {"seat": (CHO, ()), "ethnic": (DAN_TOC, ())}


def test_cung_cau_hoi_thi_dong_moi_nhat_la_cau_tra_loi():
    assert _tom_tat(_doc(_chuoi(CHO, DAN_TOC, "consider_next_choice"))) == {
        "seat": ("consider_next_choice", ()),
        "ethnic": (DAN_TOC, ()),
    }


def test_bo_lua_chon_thi_dung_cau_ay_vang():
    assert _tom_tat(_doc(_chuoi(CHO, DAN_TOC, "clear_seat"))) == {"ethnic": (DAN_TOC, ())}


def test_bo_lua_chon_roi_tra_loi_lai_thi_cau_ay_co_lai():
    assert _tom_tat(_doc(_chuoi(CHO, "clear_seat", CHO))) == {"seat": (CHO, ())}


def test_dong_cuoi_la_dong_cuoi_cua_ca_chuoi_ke_ca_dong_bo_lua_chon():
    """Lần ghi kế phải nối vào ĐÚNG dòng cuối của chuỗi, không phải vào câu trả lời đang có."""
    assert _doc(_chuoi(CHO, DAN_TOC, "clear_seat")).last_selection_id == 3


def test_chuoi_rong_thi_khong_cau_tra_loi_khong_dong_cuoi():
    assert _doc([]) == A.SelectionChain((), {}, None)


# ═══════════════════════════════════════════ mốc: dòng ghi khi phần mềm còn hiểu cách cũ ═══════════════════════════════════════════
@pytest.mark.parametrize("pham_vi, luat_cu", TRUOC_KHI_HOI_TUNG_CAU)
def test_dong_ghi_theo_cach_cu_lam_moi_cau_dung_truoc_no_da_cu(pham_vi, luat_cu):
    """Bản này ghi câu về chỗ, lùi về bản cũ ghi câu dân tộc (thay hẳn câu về chỗ), tiến lại, kiểm lại ra dòng y nguyên ⇒ câu về chỗ khớp
    cả bộ luật lẫn mã băm mà vẫn đã cũ."""
    chuoi = _chuoi(CHO, (DAN_TOC, {"based_on_rule_version": luat_cu}), pham_vi=pham_vi)
    assert _tom_tat(_doc(chuoi, pham_vi=pham_vi)) == {
        "seat": (CHO, ("replaced_by_old_rule",)),
        "ethnic": (DAN_TOC, ("rule_outdated",)),
    }


def test_cau_tra_loi_sau_moc_van_con_moi():
    chuoi = _chuoi(CHO, (DAN_TOC, {"based_on_rule_version": "gd2c-list-2"}), CHO)
    assert _tom_tat(_doc(chuoi))["seat"] == (CHO, ())


@pytest.mark.parametrize("pham_vi", ["year", "list"])
def test_dong_cua_bo_luat_sau_nay_khong_lam_moc(pham_vi):
    """Lùi từ một bộ luật sau này về bộ luật này: bản kia cũng hỏi theo từng câu ⇒ câu còn đúng đứng trước không mất hiệu lực."""
    chuoi = _chuoi(CHO, (DAN_TOC, {"based_on_rule_version": SAU_NAY[pham_vi]}), pham_vi=pham_vi)
    assert _tom_tat(_doc(chuoi, pham_vi=pham_vi)) == {"seat": (CHO, ()), "ethnic": (DAN_TOC, ("rule_outdated",))}


def test_bo_luat_hien_hanh_khong_nam_trong_hang_cua_cach_cu():
    """Tăng bộ luật mà chép nhầm số mới vào hằng ấy thì mọi câu trả lời vừa ghi đều thành cũ ngay."""
    for pham_vi, hang in A.RULE_VERSIONS_BEFORE_QUESTIONS.items():
        assert R.current_rule_version(pham_vi) not in hang


def test_hang_cua_cach_cu_dung_nam_bo_luat():
    assert [(p, v) for p, hang in A.RULE_VERSIONS_BEFORE_QUESTIONS.items() for v in hang] == TRUOC_KHI_HOI_TUNG_CAU


# ═══════════════════════════════════════════ "đã cũ" khác "chưa có" ═══════════════════════════════════════════
def test_cau_da_cu_van_nam_trong_ket_qua_kem_ly_do():
    """Coi như chưa có thì em từng bị loại lại thành trúng sau một lần kiểm lại."""
    assert _tom_tat(_doc(_chuoi(LOAI), bam="b" * 64)) == {"exclude": (LOAI, ("row_changed",))}


def test_em_khong_con_dong_o_luot_moi_nhat_thi_cau_tra_loi_da_cu():
    assert _tom_tat(_doc(_chuoi(CHO), bam=None)) == {"seat": (CHO, ("row_changed",))}


def test_du_moi_ly_do_theo_dung_thu_tu():
    chuoi = _chuoi(CHO, (DAN_TOC, {"based_on_rule_version": "gd2c-list-2"}))
    ket_qua = _doc(chuoi, bam="b" * 64, luat="gd2c-list-2", ly_do_dau_vao=lambda luot: "input_outdated")
    assert ket_qua.answers["seat"].stale_reasons == ("row_changed", "rule_outdated", "input_outdated", "replaced_by_old_rule")


def test_ly_do_dau_vao_hoi_theo_luot_ma_lua_chon_dua_vao():
    """Hỏi theo lượt mới nhất thì kiểm lại một lần là câu trả lời dựa trên danh sách khác bỗng còn mới."""
    chuoi = _chuoi(CHO, (DAN_TOC, {"based_on_run_id": 9}))
    ket_qua = _doc(chuoi, ly_do_dau_vao=lambda luot: "input_outdated" if luot == 7 else None)
    assert {cau: c.is_stale for cau, c in ket_qua.answers.items()} == {"seat": True, "ethnic": False}


# ═══════════════════════════════════════════ chuỗi phải trọn vẹn ═══════════════════════════════════════════
@pytest.mark.parametrize(
    "bo_dong", [0, 1], ids=["thieu_dong_dau", "thieu_dong_giua"]
)
def test_thieu_dong_trong_chuoi_thi_dung(bo_dong):
    """Đọc thiếu đúng dòng làm mốc thì câu đã cũ bị coi là còn mới ⇒ dừng, không đọc tiếp."""
    chuoi = _chuoi(CHO, DAN_TOC, NGUNG)
    with pytest.raises(A.SelectionChainError):
        _doc(chuoi[:bo_dong] + chuoi[bo_dong + 1 :])


def test_hai_dong_goc_thi_dung():
    with pytest.raises(A.SelectionChainError):
        _doc(_chuoi(CHO, (DAN_TOC, {"supersedes_id": None})))


def test_thu_tu_dua_vao_khong_doi_ket_qua():
    chuoi = _chuoi(CHO, DAN_TOC, "clear_seat", LOAI)
    assert _doc(chuoi[::-1]) == _doc(chuoi)


# ═══════════════════════════════════════════ vét cạn ═══════════════════════════════════════════
_LOAI_CUA_CAU = {"seat": CHO, "ethnic": DAN_TOC, "inactive": NGUNG, "exclude": LOAI, "admin": "admin_add"}


def _so_ghi_tay(chuoi, hien_hanh):
    """Đối chứng: {câu hỏi: (dòng, còn mới)}. Bản cũ ghi một dòng là mọi câu đang có trong sổ hết dùng được."""
    so = {}
    for d in chuoi:
        cau = SELECTION_QUESTION_BY_KIND[d.kind]
        if d.based_on_rule_version in ("gd2c-list-1", "gd2c-list-2"):
            so = {c: (dong, False) for c, (dong, _) in so.items()}
            so[cau] = (d.id, False)
        elif d.kind.startswith("clear_"):
            so.pop(cau, None)
        else:
            so[cau] = (d.id, d.based_on_rule_version == hien_hanh)
    return so


def test_vet_can_moi_chuoi_ngan_khop_so_ghi_tay():
    """Mọi chuỗi dài tới 3 dòng của 28 kiểu dòng: hai bộ luật cũ (không có loại của Admin, không có bỏ lựa chọn), bộ luật này, một bộ luật
    sau này."""
    kieu = [(k, luat) for luat in ("gd2c-list-1", "gd2c-list-2") for cau, k in _LOAI_CUA_CAU.items() if cau != "admin"]
    kieu += [
        (k, luat)
        for luat in (HIEN_HANH["list"], SAU_NAY["list"])
        for cau, goc in _LOAI_CUA_CAU.items()
        for k in (goc, "clear_%s" % cau)
    ]
    da_so = 0
    for dai in range(4):
        for bo in itertools.product(kieu, repeat=dai):
            chuoi = _chuoi(*((k, {"based_on_rule_version": luat}) for k, luat in bo))
            co = {cau: (c.id, not c.is_stale) for cau, c in _doc(chuoi).answers.items()}
            assert co == _so_ghi_tay(chuoi, HIEN_HANH["list"]), bo
            da_so += 1
    assert da_so == 1 + 28 + 28**2 + 28**3
