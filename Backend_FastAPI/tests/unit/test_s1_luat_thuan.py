# -*- coding: utf-8 -*-
"""S1 "lần xét theo danh sách" — luật THUẦN (không CSDL): nhãn bộ luật theo phạm vi, tập xét, mã trượt của bốn trạng thái không có
dòng ở lần xét toàn năm, điều kiện học phí của em đang chờ rút, dấu tập em, "đầu vào đã đổi", hậu kiểm dòng kết quả, kiểm dòng của
danh sách thêm, thao tác theo quyền.

Dữ kiện dựng bằng bộ dựng hồ sơ SẠCH của ``test_gd2b_luat_thuan`` (một nguồn). Nguồn: thiết kế bản 4 §4, §5; hợp đồng API S1 §1–§5 và
bổ sung 1. Mỗi ca kiểm MỘT bất biến. Ca CSDL / API: ``tests/api/test_s1_*.py``.
"""
import dataclasses
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.services import admission_review_rules as R
from app.services import fee_gate_rules as fg
from tests.unit import test_gd2b_luat_thuan as B

pytestmark = pytest.mark.unit

BON_TRANG_THAI = ("draft", "rejected", "withdrawal_pending", "withdrawn")
HAI_CHE_DO = (fg.FEE_GATE_MODE_LEGACY, fg.FEE_GATE_MODE_SEMESTER_HK1)


def _run_list(**kw):
    return B._run(scope_kind="list", **kw)


def _dong_list(ho_so, **kw):
    return B._dong(ho_so, run=_run_list(**kw))


def _cho_rut(status="paid", da_dong="5000000", *, da_hoan=False, **kw):
    """Em ĐANG CHỜ RÚT, mọi điều kiện khác sạch; ``status`` / ``da_dong`` = trạng thái và số còn giữ của khoản học phí HK1."""
    ho_so = B._ho_so(status="withdrawal_pending", tuition=R.FeeFacts(9001, status, D(da_dong)), **kw)
    return dataclasses.replace(ho_so, tuition_refund_paid=da_hoan)


# ═══════════════════════════════════════════ nhãn bộ luật ═══════════════════════════════════════════
def test_nhan_bo_luat_toan_nam():
    assert R.RULE_VERSION == "gd2b-4" == R.current_rule_version("year")
    assert R.rule_outdated("gd2b-4", "year") is False


def test_nhan_bo_luat_danh_sach_rieng():
    assert R.current_rule_version("list") == "gd2c-list-3"
    assert R.rule_outdated("gd2c-list-3", "list") is False


@pytest.mark.parametrize("nhan, pham_vi", [("gd2b-4", "list"), ("gd2c-list-3", "year"), (None, "list")])
def test_nhan_cua_pham_vi_khac_la_luat_cu(nhan, pham_vi):
    assert R.rule_outdated(nhan, pham_vi) is True


@pytest.mark.parametrize("nhan, pham_vi", [("gd2b-2", "year"), ("gd2c-list-1", "list"), ("gd2b-3", "year"), ("gd2c-list-2", "list")])
def test_luot_tinh_khi_da_dung_con_dem_cach_khac_la_luat_cu(nhan, pham_vi):
    """Hai bộ luật đầu lấy số lớn hơn của hai cách đếm; hai bộ luật sau chưa kể chỗ đang giữ ở lần xét đã khoá ⇒ có thể thừa chỗ, phải kiểm
    lại, ở CẢ HAI phạm vi."""
    assert R.rule_outdated(nhan, pham_vi) is True


@pytest.mark.parametrize("ham", [R.current_rule_version, R.pool_statuses, lambda k: R.rule_outdated("gd2b-4", k)])
def test_pham_vi_la_thi_loi_khong_doan(ham):
    with pytest.raises(R.ReviewInputError):
        ham("month")


# ═══════════════════════════════════════════ tập xét + có dòng ═══════════════════════════════════════════
def test_tap_xet_toan_nam_dung_ba_trang_thai_cu():
    assert R.pool_statuses("year") == R.POOL_STATUSES == ("submitted", "resubmitted", "reviewing")


def test_tap_xet_danh_sach_them_dung_em_dang_cho_rut():
    assert set(R.pool_statuses("list")) - set(R.pool_statuses("year")) == {"withdrawal_pending"}


@pytest.mark.parametrize("trang_thai", BON_TRANG_THAI)
def test_bon_trang_thai_khong_co_dong_o_toan_nam_nhung_co_o_danh_sach(trang_thai):
    assert (R.has_row(trang_thai, "year"), R.has_row(trang_thai, "list")) == (False, True)


def test_moi_trang_thai_cua_app_deu_co_dong_o_lan_xet_theo_danh_sach():
    from app.services.admission_state_machine import AdmissionStatus

    assert [s.value for s in AdmissionStatus if not R.has_row(s.value, "list")] == []


@pytest.mark.parametrize("pham_vi", ["year", "list"])
def test_trang_thai_la_thi_loi_o_ca_hai_pham_vi(pham_vi):
    with pytest.raises(R.ReviewInputError):
        R.has_row("trang_thai_moi", pham_vi)


@pytest.mark.parametrize(
    "trang_thai, ma", [("draft", "profile_draft"), ("rejected", "profile_rejected"), ("withdrawn", "profile_withdrawn")]
)
def test_ho_so_ngoai_tap_xet_co_dong_mang_dung_ma_trang_thai(trang_thai, ma):
    """Điều kiện khác đều sạch ⇒ dòng chỉ mang ĐÚNG mã trạng thái (không lẫn mã "trạng thái chưa vào bước xét" chung)."""
    dong = _dong_list(B._ho_so(status=trang_thai))
    assert (dong.tab, dong.reason_codes) == (R.TAB_INELIGIBLE, (ma,))


def test_nhap_thieu_moi_thu_van_co_dong_mang_du_ma():
    """Mục 8 §5.9: bản nháp chưa có nguyện vọng, giấy, học phí, lệ phí, CCCD ⇒ một dòng, ĐỦ mã để biết còn thiếu gì."""
    dong = _dong_list(
        B._ho_so(status="draft", nvs=[], tuition=None, app_fees=(), docs={}, thieu_ma_ho_so=True)
    )
    assert dong.tab == R.TAB_INELIGIBLE
    assert {
        "profile_draft",
        "thieu_hoc_phi_hk1",
        "application_fee_not_cleared",
        "mandatory_document_missing",
        "thieu_ma_ho_so",
        "nhieu_nv_khong_co_nv",
    } <= set(dong.reason_codes)


@pytest.mark.parametrize("trang_thai", ["submitted", "revision_requested", "approved", "enrolled"])
def test_trang_thai_da_co_dong_o_toan_nam_thi_danh_sach_ra_cung_dong(trang_thai):
    """Nhánh ``list`` chỉ thêm cho bốn trạng thái; em khác ra ĐÚNG dòng ấy, cùng mã băm."""
    ho_so = B._ho_so(status=trang_thai)
    assert _dong_list(ho_so) == B._dong(ho_so)


# ═══════════════════════════════════════════ giấy phải nộp lại (hợp đồng bổ sung 2 §1) ═══════════════════════════════════════════
def _giay_o(trang_thai):
    return B._ho_so(docs={B.HOC_BA: R.DocumentRowFacts(1, trang_thai)})


@pytest.mark.parametrize("trang_thai", ["rejected", "missing"], ids=["bi_tu_choi", "da_dat_lai"])
def test_giay_nguoi_duyet_khong_duyet_duoc_nua_thi_danh_sach_bao_thieu(trang_thai):
    """Báo "chờ duyệt" là giao nhầm việc: người duyệt không còn nút nào, em phải nộp lại."""
    dong = _dong_list(_giay_o(trang_thai))
    assert (dong.reason_codes, dong.document_gaps) == (
        ("mandatory_document_missing",), {"missing": [B.HOC_BA], "not_verified": []}
    )


@pytest.mark.parametrize("trang_thai", ["uploaded", "paper_submitted"])
def test_giay_con_duyet_duoc_thi_danh_sach_van_bao_cho_duyet(trang_thai):
    dong = _dong_list(_giay_o(trang_thai))
    assert (dong.reason_codes, dong.document_gaps) == (
        ("mandatory_document_not_verified",), {"missing": [], "not_verified": [B.HOC_BA]}
    )


@pytest.mark.parametrize("trang_thai", ["rejected", "missing"])
def test_giay_phai_nop_lai_o_toan_nam_giu_ma_cu(trang_thai):
    """Lần xét toàn năm: đổi mã là đổi mã băm dòng của lượt đang có."""
    assert B._dong(_giay_o(trang_thai)).reason_codes == ("mandatory_document_not_verified",)


# ═══════════════════════════════════════════ em đang chờ rút (mục 7 §5.9) ═══════════════════════════════════════════
@pytest.mark.parametrize("che_do", HAI_CHE_DO)
def test_cho_rut_hoc_phi_con_du_thi_dat_kem_co(che_do):
    dong = _dong_list(_cho_rut(), fee_gate_mode=che_do)
    assert (dong.tab, dong.reason_codes, dong.flags) == (R.TAB_AUTO, (), ("withdrawal_pending_unrefunded",))


def test_cho_rut_duoc_mien_hoc_phi_thi_dat():
    assert _dong_list(_cho_rut("waived", "0")).tab == R.TAB_AUTO


def test_cho_rut_da_hoan_phan_thua_ma_con_du_thi_dat_kem_co():
    """Có phiếu hoàn ĐÃ CHI nhưng khoản vẫn ``paid`` (chỉ hoàn phần đóng thừa) ⇒ đạt: kết luận theo khoản, không theo phiếu hoàn."""
    dong = _dong_list(_cho_rut(da_hoan=True))
    assert (dong.tab, dong.flags) == (R.TAB_AUTO, ("withdrawal_pending_unrefunded",))


@pytest.mark.parametrize("che_do", HAI_CHE_DO)
def test_cho_rut_da_hoan_mot_phan_thi_truot_o_ca_hai_che_do(che_do):
    """``semester_hk1`` nhận khoản đóng dở của em thường — với em chờ rút thì KHÔNG: tiền đã trả lại một phần."""
    dong = _dong_list(_cho_rut("partial", "3000000", da_hoan=True), fee_gate_mode=che_do)
    assert (dong.tab, dong.reason_codes) == (R.TAB_INELIGIBLE, ("withdrawal_fee_partly_refunded",))


@pytest.mark.parametrize("che_do", HAI_CHE_DO)
def test_cho_rut_chua_dong_du_ma_chua_hoan_gi_thi_cau_khac(che_do):
    dong = _dong_list(_cho_rut("partial", "3000000"), fee_gate_mode=che_do)
    assert dong.reason_codes == ("withdrawal_fee_short",)


@pytest.mark.parametrize("trang_thai", ["pending", "cancelled", "refunded", "overdue"])
def test_cho_rut_da_hoan_het_ma_con_cho_thi_truot_khong_loi(trang_thai):
    dong = _dong_list(_cho_rut(trang_thai, "0", da_hoan=True))
    assert (dong.tab, dong.reason_codes) == (R.TAB_INELIGIBLE, ("withdrawal_fee_partly_refunded",))


def test_cho_rut_khong_co_khoan_hoc_phi_thi_chi_mang_ma_thieu_khoan():
    dong = _dong_list(B._ho_so(status="withdrawal_pending", tuition=None))
    assert (dong.reason_codes, dong.flags) == (("thieu_hoc_phi_hk1",), ())


def test_cho_rut_hoc_phi_khong_du_thi_khong_mang_co_chua_hoan():
    assert "withdrawal_pending_unrefunded" not in _dong_list(_cho_rut("partial", "1")).flags


def test_co_chua_hoan_chi_cua_em_cho_rut():
    assert "withdrawal_pending_unrefunded" not in _dong_list(B._ho_so()).flags


def test_cho_rut_o_toan_nam_van_khong_co_dong():
    assert B._chay(_cho_rut()).rows == ()


def test_dieu_kien_hoc_phi_cho_rut_khong_nhan_che_do():
    """Bất biến ở chữ ký: hàm chỉ nhận trạng thái khoản ⇒ không nơi nào truyền chế độ cổng vào được."""
    import inspect

    assert list(inspect.signature(fg.withdrawal_pending_fee_condition).parameters) == ["status"]
    assert [s for s in ("paid", "waived", "partial", "pending", "overdue", "cancelled") if fg.withdrawal_pending_fee_condition(s)] == [
        "paid", "waived",
    ]


def test_pool_total_cua_danh_sach_dem_ca_em_cho_rut():
    ket_qua = B._chay(B._ho_so(1001), _cho_rut(pid=1002), B._ho_so(1003, status="draft"), run=_run_list())
    assert (ket_qua.summary["rows_total"], ket_qua.summary["pool_total"]) == (3, 2)


# ═══════════════════════════════════════════ dấu tập em + "đầu vào đã đổi" ═══════════════════════════════════════════
SAN = ({"offering_academic_info_id": 41, "floor_score": "15.00"},)
BANG_CT = {"status": "draft", "version": 3, "quota_fingerprint": "f" * 64}
TOI_DA = ({"offering_academic_info_id": 41, "max_admissions": 2},)


def _dau_vao(ids, floors=SAN, caps=()):
    return {
        "member_set_sha256": R.member_set_sha256(ids), "member_count": len(ids), "floors": [dict(f) for f in floors],
        "quota_table": dict(BANG_CT), "session_caps": [dict(c) for c in caps],
    }


def _hien_tai(ids, floors=SAN, bang=BANG_CT, caps=()):
    return R.SessionInputs(
        scope_kind="list", member_ids=tuple(ids), floors=tuple(floors), quota_table=bang, session_caps=tuple(caps)
    )


def test_dau_tap_em_la_sha256_cua_id_sap_tang_noi_phay():
    import hashlib

    assert R.member_set_sha256([30, 4, 11]) == hashlib.sha256(b"4,11,30").hexdigest()


def test_dau_tap_em_khong_phu_thuoc_thu_tu_va_trung():
    assert R.member_set_sha256([3, 1, 2, 2]) == R.member_set_sha256([1, 2, 3])


def test_dau_tap_em_khong_nham_ranh_gioi_so():
    assert R.member_set_sha256([1, 23]) != R.member_set_sha256([12, 3])


def test_dau_vao_y_nguyen_thi_khong_cu():
    assert R.input_outdated(_dau_vao([1, 2]), _hien_tai([1, 2])) is False


def test_doi_a_lay_b_giu_so_em_thi_cu():
    """Mục 6 §5.9: ``member_count`` không đổi — so số lượng là lọt."""
    assert R.input_outdated(_dau_vao([1, 2]), _hien_tai([1, 3])) is True


def test_doi_diem_san_thi_cu():
    san_moi = ({"offering_academic_info_id": 41, "floor_score": "15.50"},)
    assert R.input_outdated(_dau_vao([1, 2]), _hien_tai([1, 2], san_moi)) is True


@pytest.mark.parametrize(
    "caps", [(), ({"offering_academic_info_id": 41, "max_admissions": 1},), ({"offering_academic_info_id": 42, "max_admissions": 2},),
             (*TOI_DA, {"offering_academic_info_id": 42, "max_admissions": 0})],
    ids=["go_so", "doi_so", "doi_nganh", "them_nganh"],
)
def test_doi_so_toi_da_thi_cu(caps):
    """Số trên Quyết định cũ quyết ai còn chỗ ⇒ đổi số thì thứ hạng đã tính không còn đúng."""
    assert R.input_outdated(_dau_vao([1, 2], caps=TOI_DA), _hien_tai([1, 2], caps=TOI_DA)) is False  # đối chứng: số y nguyên
    assert R.input_outdated(_dau_vao([1, 2], caps=TOI_DA), _hien_tai([1, 2], caps=caps)) is True


@pytest.mark.parametrize("khoa, gia", [("status", "locked"), ("version", 4), ("quota_fingerprint", "e" * 64)])
def test_doi_bang_chi_tieu_thi_cu(khoa, gia):
    """Bổ sung 3 §1: danh sách, điểm sàn y nguyên mà chỉ tiêu đổi ⇒ thứ hạng và số chỗ của lượt không còn đúng. ``version`` phải tự nó
    đủ làm cũ: trần nhóm và thành viên nhóm không nằm trong dấu chỉ tiêu."""
    assert R.input_outdated(_dau_vao([1, 2]), _hien_tai([1, 2], bang={**BANG_CT, khoa: gia})) is True


def test_khong_doc_duoc_bang_chi_tieu_hien_tai_thi_coi_la_cu():
    assert R.input_outdated(_dau_vao([1, 2]), _hien_tai([1, 2], bang=None)) is True


def test_san_da_giai_phong_khi_huy_thi_luon_cu():
    """Lượt chạy lúc chưa đặt sàn: ``inputs.floors`` rỗng, bảng sàn sau khi huỷ cũng rỗng — bằng nhau mà không nói lên điều gì."""
    assert R.input_outdated(_dau_vao([1, 2], ()), _hien_tai([1, 2], ())) is False  # đối chứng: còn nháp
    da_huy = dataclasses.replace(_hien_tai([1, 2]), floors=None)
    assert R.input_outdated(_dau_vao([1, 2], ()), da_huy) is True


@pytest.mark.parametrize("khoa", ["member_set_sha256", "floors", "quota_table", "session_caps"])
def test_luot_thieu_khoa_dau_vao_thi_coi_la_cu(khoa):
    vao = _dau_vao([1, 2])
    del vao[khoa]
    assert R.input_outdated(vao, _hien_tai([1, 2])) is True


def test_toan_nam_khong_bao_gio_cu_theo_dau_vao():
    """Mục 1 §5.9: lựa chọn toàn năm trước S1 không tự thành "cũ" dù điểm sàn hay chỉ tiêu đã đổi (hành vi cũ giữ nguyên)."""
    assert R.input_outdated({}, R.SessionInputs(scope_kind="year", floors=SAN, quota_table=BANG_CT)) is False


# ── ``config_changed_since_run`` (bổ sung 1 §2, bổ sung 3 §1) ──
def _da_doi(ids_luot, ids_nay, *, phien_ban_luot=2, phien_ban_nay=2, bang_nay=BANG_CT, pham_vi="list"):
    from app.services.admission_review_service import config_changed_since_run

    vao = {**_dau_vao(ids_luot), "session_version": phien_ban_luot}
    hien_tai = dataclasses.replace(_hien_tai(ids_nay, bang=bang_nay), scope_kind=pham_vi)
    return config_changed_since_run(vao, session_version=phien_ban_nay, quota_table=bang_nay, current=hien_tai)


def test_danh_sach_them_roi_bo_chinh_em_ay_thi_ca_hai_co_tat():
    """``version`` đã tăng hai lần mà nội dung y nguyên ⇒ không bắt chạy lại."""
    assert _da_doi([1, 2], [1, 2], phien_ban_nay=4) is False


def test_danh_sach_doi_bang_chi_tieu_thi_co_cau_hinh_bat():
    assert _da_doi([1, 2], [1, 2], bang_nay={**BANG_CT, "version": 4}) is True


def test_danh_sach_doi_em_thi_co_cau_hinh_cung_bat():
    assert _da_doi([1, 2], [1, 3]) is True


def test_toan_nam_van_so_theo_version_nhu_truoc():
    assert _da_doi([1, 2], [1, 2], phien_ban_nay=3, pham_vi="year") is True
    assert _da_doi([1, 2], [1, 2], phien_ban_nay=2, pham_vi="year") is False


def test_toan_nam_van_so_bang_chi_tieu_nhu_truoc():
    assert _da_doi([1, 2], [1, 2], bang_nay={**BANG_CT, "quota_fingerprint": "e" * 64}, pham_vi="year") is True


# ═══════════════════════════════════════════ hậu kiểm + ``inputs`` của lượt ═══════════════════════════════════════════
def _nap(ids, pham_vi="list", toi_da=None, nganh_khac=()):
    run = SimpleNamespace(session_caps=toi_da or {}, session_caps_unmatched=tuple(nganh_khac))
    return SimpleNamespace(scope_kind=pham_vi, member_ids=tuple(ids), run=run)


def _cac_dong(*ids):
    return [SimpleNamespace(profile_id=i) for i in ids]


def test_hau_kiem_khop_tap_thi_qua_khong_ke_thu_tu():
    from app.services.admission_review_run_service import check_rows_match_members

    check_rows_match_members(_nap([1, 2, 3]), _cac_dong(3, 1, 2))


@pytest.mark.parametrize(
    "dong", [(1, 2, 4), (1, 2), (1, 2, 3, 4), (1, 2, 2), (1, 2, 3, 3)],
    ids=["mat_c_thua_d_giu_so", "thieu_mot", "thua_mot", "trung_giu_so", "trung_du_tap"],
)
def test_hau_kiem_so_tap_id_khong_so_so_luong(dong):
    from app.services.admission_review_run_service import check_rows_match_members

    with pytest.raises(R.ReviewInputError):
        check_rows_match_members(_nap([1, 2, 3]), _cac_dong(*dong))


def test_hau_kiem_khong_ap_cho_toan_nam():
    from app.services.admission_review_run_service import check_rows_match_members

    check_rows_match_members(_nap((), "year"), _cac_dong(1, 2))


def test_inputs_cua_luot_toan_nam_khong_them_khoa_nao():
    from app.services.admission_review_run_service import list_run_inputs

    assert list_run_inputs(_nap((), "year")) == {}


def test_inputs_cua_luot_danh_sach_them_dung_nam_khoa():
    """Hai khoá số tối đa LUÔN có mặt, chưa nhập số nào thì là mảng rỗng: vắng khoá là lần xét không bao giờ khoá được."""
    from app.services.admission_review_run_service import list_run_inputs

    chung = {"scope_kind": "list", "member_count": 2, "member_set_sha256": R.member_set_sha256([5, 6])}
    assert list_run_inputs(_nap([5, 6])) == {**chung, "session_caps": [], "session_caps_unmatched": []}
    co_so = _nap([5, 6], toi_da={42: 3, 41: 0}, nganh_khac=[("Đông y", 2), ("a", 1), ("Z", 4)])
    assert list_run_inputs(co_so) == {
        **chung,
        "session_caps": [
            {"offering_academic_info_id": 41, "max_admissions": 0}, {"offering_academic_info_id": 42, "max_admissions": 3},
        ],
        "session_caps_unmatched": [
            {"major_label": "Z", "max_admissions": 4}, {"major_label": "a", "max_admissions": 1},
            {"major_label": "Đông y", "max_admissions": 2},
        ],
    }


# ═══════════════════════════════════════════ câu "kết quả đã cũ" ═══════════════════════════════════════════
def _bang_cu(*, dau_vao, luat, kiem_lai_duoc, lan_xet="draft"):
    from types import SimpleNamespace

    from app.services.admission_review_member_service import MemberBoard, RunState

    return MemberBoard(
        session=SimpleNamespace(status=lan_xet), state=RunState(object(), dau_vao, luat), items=(1,), can_recheck=kiem_lai_duoc
    )


@pytest.mark.parametrize("dau_vao, luat", [(True, False), (False, True), (True, True)])
def test_chi_nguoi_kiem_lai_duoc_moi_bi_bao_kiem_lai(dau_vao, luat):
    from app.services import admission_review_member_service as svc

    for ham in (svc.board_notice, svc.export_blocked_text):
        duoc, khong = (ham(_bang_cu(dau_vao=dau_vao, luat=luat, kiem_lai_duoc=k)) for k in (True, False))
        assert "Cần kiểm lại" in duoc and "kiểm lại" not in khong and khong.startswith(duoc.split(".")[0])


@pytest.mark.parametrize("kiem_lai_duoc", [True, False])
def test_ket_qua_con_dung_thi_khong_cau_nao(kiem_lai_duoc):
    from app.services import admission_review_member_service as svc

    con_dung = _bang_cu(dau_vao=False, luat=False, kiem_lai_duoc=kiem_lai_duoc)
    assert (svc.board_notice(con_dung), svc.export_blocked_text(con_dung)) == (None, None)


@pytest.mark.parametrize("dau_vao, luat", [(True, False), (False, True), (True, True)])
@pytest.mark.parametrize("lan_xet, tai", [("locked", None), ("cancelled", "Lần xét đã huỷ, không tải được bảng kiểm.")])
def test_lan_xet_khong_con_nhap_thi_khong_bao_cu_va_chi_da_huy_moi_khong_tai_duoc(lan_xet, tai, dau_vao, luat):
    """Đang khoá: kết quả đã đứng yên, đòi kiểm lại là đòi việc không làm được; bảng kiểm vẫn cần để lập văn bản."""
    from app.services import admission_review_member_service as svc

    bang = _bang_cu(dau_vao=dau_vao, luat=luat, kiem_lai_duoc=True, lan_xet=lan_xet)
    assert (svc.board_notice(bang), svc.export_blocked_text(bang)) == (None, tai)


# ═══════════════════════════════════════════ lựa chọn cũ theo đầu vào ═══════════════════════════════════════════
BAM = "a" * 64


def test_dau_vao_da_doi_thi_cau_tra_loi_mang_ly_do_ay():
    """Mã băm dòng và bộ luật đều khớp, chỉ danh sách đã đổi: câu trả lời phải thành cũ — nếu không, lựa chọn cũ vẫn mở được bước khoá."""
    from app.services import admission_review_answers as A
    from app.services.admission_review_rules import RULE_VERSION_LIST
    from app.services.admission_review_selection_service import SessionStaleness

    dong = A.SelectionLine(1, "exclude_this_session", None, 7, BAM, RULE_VERSION_LIST, None)
    can_cu = SessionStaleness(_hien_tai([1, 3]), {7: _dau_vao([1, 2])})
    chuoi = A.read_answers(
        [dong], scope_kind="list", current_row_hash=BAM, latest_run_rule_version=RULE_VERSION_LIST, input_reason_of=can_cu.input_reason
    )
    assert chuoi.answers["exclude"].stale_reasons == ("input_outdated",)


@pytest.mark.parametrize(
    "bam_nay, luat, vao, mong",
    [
        (BAM, False, None, []),
        (BAM, False, "input_outdated", ["input_outdated"]),
        ("b" * 64, False, "input_outdated", ["row_changed", "input_outdated"]),
        (None, True, "session_cancelled", ["row_changed", "rule_outdated", "session_cancelled"]),
    ],
)
def test_ly_do_cu_day_du_dung_thu_tu(bam_nay, luat, vao, mong):
    from app.services.admission_review_answers import selection_stale_reasons

    assert selection_stale_reasons(bam_nay, BAM, rule_outdated=luat, input_reason=vao) == mong


def test_luot_khong_doc_duoc_dau_vao_thi_lua_chon_cu():
    from app.services.admission_review_selection_service import SessionStaleness

    can_cu = SessionStaleness(_hien_tai([1, 2]), {7: _dau_vao([1, 2])})
    assert (can_cu.input_outdated(7), can_cu.input_outdated(8), can_cu.input_outdated(None)) == (False, True, True)


def test_ly_do_theo_dau_vao_cua_lan_xet_con_nhap():
    from app.services.admission_review_selection_service import SessionStaleness

    assert SessionStaleness(_hien_tai([1, 2]), {7: _dau_vao([1, 2])}).input_reason(7) is None
    assert SessionStaleness(_hien_tai([1, 3]), {7: _dau_vao([1, 2])}).input_reason(7) == "input_outdated"


@pytest.mark.parametrize("em", [[1, 2], [1, 3]], ids=["khong_gi_doi", "danh_sach_da_doi"])
def test_lan_xet_da_huy_thi_ly_do_la_da_huy(em):
    """Codex lần 5 X1: sàn đã giải phóng nên không biết đầu vào có đổi hay không ⇒ không được nói "đã đổi"."""
    from app.services.admission_review_selection_service import SessionStaleness

    da_huy = dataclasses.replace(_hien_tai(em), floors=None)
    assert SessionStaleness(da_huy, {7: _dau_vao([1, 2])}).input_reason(7) == "session_cancelled"


def test_toan_nam_khong_co_ly_do_theo_dau_vao():
    from app.services.admission_review_selection_service import SessionStaleness

    toan_nam = R.SessionInputs(scope_kind="year", floors=None, quota_table=None)
    assert SessionStaleness(toan_nam, {}).input_reason(7) is None


# ═══════════════════════════════════════════ thao tác + dòng sai của danh sách thêm ═══════════════════════════════════
def test_thao_tac_lan_xet_theo_danh_sach_con_nhap():
    from app.services.admission_review_service import session_actions

    assert session_actions("draft", scope_kind="list", can_manage=True, is_secretary=True) == [
        "edit_members", "edit_old_decision", "edit_floors", "run_evaluate", "cancel", "edit_caps", "adjust", "select",
    ]


@pytest.mark.parametrize("pham_vi", ["year", "list"])
def test_ban_thu_ky_chi_co_thao_tac_chon(pham_vi):
    from app.services.admission_review_service import session_actions

    assert session_actions("draft", scope_kind=pham_vi, can_manage=False, is_secretary=True) == ["select"]


@pytest.mark.parametrize("pham_vi", ["year", "list"])
def test_nguoi_khong_vai_nao_khong_co_thao_tac_nao(pham_vi):
    from app.services.admission_review_service import session_actions

    assert session_actions("draft", scope_kind=pham_vi, can_manage=False, is_secretary=False) == []


@pytest.mark.parametrize("trang_thai, pham_vi", [("cancelled", "list"), ("locked", "list"), ("draft", "month")])
def test_trang_thai_hay_pham_vi_la_thi_khong_thao_tac(trang_thai, pham_vi):
    from app.services.admission_review_service import session_actions

    assert session_actions(trang_thai, scope_kind=pham_vi, can_manage=True, is_secretary=True) == []


def _dong_sai(ids, *, nam=None, da_co=()):
    from app.services.admission_review_member_service import invalid_member_lines

    nam_cua = {i: 2026 for i in ids if i is not None} if nam is None else nam
    return [(d["line_no"], d["error_code"]) for d in invalid_member_lines(ids, academic_year=2026, profile_years=nam_cua, members=da_co)]


def test_danh_sach_them_sach_thi_khong_dong_sai():
    assert _dong_sai([1, 2, 3], da_co=[9]) == []


@pytest.mark.parametrize(
    "ids, nam, da_co, mong",
    [
        ([1, 2, 1], {1: 2026, 2: 2026}, (), [(3, "duplicate")]),
        ([1, 2], {1: 2026}, (), [(2, "not_found")]),
        ([1, 2], {1: 2026, 2: 2025}, (), [(2, "wrong_year")]),
        ([1, 2], {1: 2026, 2: 2026}, (1,), [(1, "already_member")]),
    ],
)
def test_danh_sach_them_moi_loai_loi_dung_dong_dung_ma(ids, nam, da_co, mong):
    assert _dong_sai(ids, nam=nam, da_co=da_co) == mong


def test_dong_trung_cua_em_khac_nam_bao_trung_khong_bao_hai_loi():
    """Mỗi dòng MỘT lỗi, theo thứ tự: trùng → không có → khác năm → đã có."""
    assert _dong_sai([1, 1], nam={1: 2025}) == [(1, "wrong_year"), (2, "duplicate")]
