# -*- coding: utf-8 -*-
"""S2 "Ban thư ký quyết, Admin điều chỉnh" — phần hợp đồng API kiểm được KHÔNG cần CSDL: bảy route mới trên bảng route THẬT của ``app.main``,
cổng từng route, dòng Casbin, đóng băng, kiểm phản hồi trước commit, tên trường, và các danh sách mã đóng của phản hồi.

Bảng kỳ vọng gõ TAY theo hợp đồng. Mỗi ca kiểm MỘT bất biến. Hành vi qua request thật: ``tests/api/test_s2_ket_qua_api.py``,
``tests/api/test_s2_so_tren_giay_api.py``.
"""
from __future__ import annotations

import ast
import inspect
from typing import get_args

import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError

pytestmark = pytest.mark.unit

P = "/api/admission-config/review-sessions/{session_id}"
KET_QUA = ("GET", P + "/outcome")
DOC_SO, GHI_SO = ("GET", P + "/caps"), ("PUT", P + "/caps")
BO_CHON = ("POST", P + "/selections/{profile_id}/clear")
DIEU_CHINH, BO_DIEU_CHINH = ("PUT", P + "/adjustments/{profile_id}"), ("POST", P + "/adjustments/{profile_id}/clear")
SUA_DAU = ("POST", P + "/members/{member_id}/removal-mark")

#: Cổng quyền của từng route; không đạt: hai cổng đầu ⇒ 404, cổng Admin ⇒ 403.
CONG = {
    KET_QUA: "require_review_viewer",
    BO_CHON: "require_review_secretary",
    DOC_SO: "require_review_admin",
    GHI_SO: "require_review_admin",
    DIEU_CHINH: "require_review_admin",
    BO_DIEU_CHINH: "require_review_admin",
    SUA_DAU: "require_review_admin",
}
GHI = (GHI_SO, BO_CHON, DIEU_CHINH, BO_DIEU_CHINH, SUA_DAU)


def _route():
    from app.main import fastapi_app

    return {(m, r.path): r for r in fastapi_app.routes if isinstance(r, APIRoute) for m in r.methods}


def _ten(k):
    return "%s %s" % (k[0], k[1].rsplit("{session_id}/", 1)[-1])


def _goi_trong_cay(dependant) -> set:
    out = set()
    for dep in dependant.dependencies:
        out.add(dep.call)
        out |= _goi_trong_cay(dep)
    return out


def _truong(model) -> set:
    return set(model.model_fields)


# ═══════════════════════════════════════════ route + cổng ═══════════════════════════════════════════
def test_module_moi_dung_ba_route():
    assert {k for k, r in _route().items() if r.endpoint.__module__ == "app.routers.admission_review_outcome"} == {
        KET_QUA, DOC_SO, GHI_SO,
    }


@pytest.mark.parametrize("k", CONG, ids=_ten)
def test_route_tra_200(k):
    assert (_route()[k].status_code or 200) == 200


@pytest.mark.parametrize("k", CONG, ids=_ten)
def test_moi_route_qua_casbin_va_dung_mot_cong_quyen(k):
    from app.core import deps

    goi = _goi_trong_cay(_route()[k].dependant)
    cong = {n: getattr(deps, n) for n in ("require_review_viewer", "require_review_secretary", "require_review_admin")}
    assert deps.check_permission in goi
    assert {n for n, ham in cong.items() if ham in goi} == {CONG[k]}


@pytest.mark.parametrize("k", CONG, ids=_ten)
def test_moi_route_co_gioi_han_tan_suat(k):
    assert hasattr(_route()[k].endpoint, "__wrapped__")


@pytest.mark.parametrize("k", CONG, ids=_ten)
def test_casbin_chi_mo_cho_can_bo_dung_hai_route_cua_ban_thu_ky(k):
    """Route của Admin mà có dòng Casbin cho cán bộ thì người không phải Admin nhận 404 thay vì 403, và lớp chặn đầu tiên không còn."""
    from casbin.util import key_match4, regex_match

    from app.casbin_config import policy_templates as pt

    duong = k[1].format(session_id=5, profile_id=7, member_id=9)
    khop = {
        ten
        for ten, mau in vars(pt).items()
        if ten.endswith("_TEMPLATE")
        for p in mau["policies"]
        if key_match4(duong, p["object"]) and regex_match(k[0], p["action"])
    }
    assert khop == {"ADMIN_TEMPLATE"} | ({"OFFICER_TEMPLATE"} if k in (KET_QUA, BO_CHON) else set())


def test_moi_route_ghi_khai_dong_bang():
    from app.middleware.admission_freeze import ADMISSION_ROUTER_MODULES, ADMISSION_WRITE_ROUTES

    assert set(GHI) <= set(ADMISSION_WRITE_ROUTES)
    assert "app.routers.admission_review_outcome" in ADMISSION_ROUTER_MODULES


def _vi_tri(nut, ten):
    return [
        (n.lineno, n.col_offset)
        for n in ast.walk(nut)
        if isinstance(n, ast.Call) and (getattr(n.func, "id", None) == ten or getattr(n.func, "attr", None) == ten)
    ]


@pytest.mark.parametrize("k", GHI, ids=_ten)
def test_route_ghi_kiem_phan_hoi_dung_khuon_truoc_commit(k):
    r = _route()[k]
    nut = ast.parse(inspect.getsource(r.endpoint))
    (kiem,), (commit,) = _vi_tri(nut, "response_checked_before_commit"), _vi_tri(nut, "commit")
    assert kiem < commit
    khuon = next(n.args[0].id for n in ast.walk(nut) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "response_checked_before_commit")
    assert khuon == r.response_model.__name__


@pytest.mark.parametrize("k", (KET_QUA, DOC_SO), ids=_ten)
def test_route_doc_khong_commit(k):
    assert _vi_tri(ast.parse(inspect.getsource(_route()[k].endpoint)), "commit") == []


@pytest.mark.parametrize("ten", ["admission_review_outcome_service", "admission_review_caps_service"])
def test_dich_vu_khong_import_fastapi_khong_commit(ten):
    import importlib

    cay = ast.parse(inspect.getsource(importlib.import_module("app.services." + ten)))
    nhap = {(n.module or "").split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.ImportFrom)}
    nhap |= {a.name.split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.Import) for a in n.names}
    assert "fastapi" not in nhap and _vi_tri(cay, "commit") == []


# ═══════════════════════════════════════════ thân request ═══════════════════════════════════════════
def _than():
    from app.schemas import admission_review_member as em
    from app.schemas import admission_review_outcome as o
    from app.schemas import admission_review_selection as chon

    return {
        o.CapsPutIn: {"version", "caps", "paper_only"},
        o.CapIn: {"offering_academic_info_id", "max_admissions"},
        o.PaperOnlyIn: {"major_label", "max_admissions"},
        chon.SelectionClearIn: {"question", "supersedes_id"},
        chon.AdjustmentPut: {"kind", "choice_id", "note", "based_on_run_id", "based_on_row_hash", "supersedes_id"},
        chon.AdjustmentClearIn: {"supersedes_id"},
        em.MemberRemovalMarkIn: {"as_mistake", "reason", "version"},
    }


def test_ten_truong_than_request_va_cam_khoa_la():
    for model, ten in _than().items():
        assert _truong(model) == ten, model.__name__
        assert model.model_config.get("extra") == "forbid", model.__name__


def test_moi_truong_than_request_deu_bat_buoc():
    """Thiếu khoá thì phải là 422, không được hiểu ngầm: bỏ sót ``choice_id`` khác với gửi ``null``."""
    assert {(m.__name__, f) for m in _than() for f, info in m.model_fields.items() if not info.is_required()} == set()


def test_giao_dien_cu_khong_gui_dau_dua_nham_van_bo_em_duoc():
    from app.schemas.admission_review_member import MemberRemoveIn

    assert MemberRemoveIn(reason="Lý do giả", version=2).as_mistake is False


def _dong_giay(**doi):
    """Một dòng "ngành khác trên giấy" đủ khoá: thiếu khoá thì ca từ chối nào cũng đỏ vì khoá ấy, không vì điều đang thử."""
    from app.schemas.admission_review_outcome import PaperOnlyIn

    return PaperOnlyIn(**{"major_label": "A", "max_admissions": 1, **doi})


@pytest.mark.parametrize("go, luu", [("  Đông   y ", "Đông y"), ("Y\u0323 ho\u0323c", "\u1ef4 h\u1ecdc"), ("A\t\nB", "A B")])
def test_ten_nganh_tren_giay_gop_khoang_trang_va_mot_dang_chu_co_dau(go, luu):
    assert _dong_giay(major_label=go).major_label == luu


@pytest.mark.parametrize("ten", ["", "   ", "x" * 256])
def test_ten_nganh_tren_giay_1_toi_255_ky_tu(ten):
    with pytest.raises(ValidationError):
        _dong_giay(major_label=ten)


def test_dong_theo_ten_khong_mang_duoc_hoc_vu():
    """Một dòng mang cả tên lẫn học vụ thì hai thứ có thể nói hai ngành khác nhau: số của học vụ chỉ đi ở ``caps``."""
    for hoc_vu in (7, None):
        with pytest.raises(ValidationError):
            _dong_giay(offering_academic_info_id=hoc_vu)


@pytest.mark.parametrize("hoc_vu, nhan", [(1, True), (2_147_483_647, True), (0, False), (2_147_483_648, False), (None, False)])
def test_hoc_vu_cua_so_em_la_so_cot_nhan_duoc(hoc_vu, nhan):
    from app.schemas.admission_review_outcome import CapIn

    if nhan:
        assert CapIn(offering_academic_info_id=hoc_vu, max_admissions=1).offering_academic_info_id == hoc_vu
    else:
        with pytest.raises(ValidationError):
            CapIn(offering_academic_info_id=hoc_vu, max_admissions=1)


def _dong_theo_ten(theo_ten=(), da_xoa=()):
    """``paper_only`` của màn nhập: ``theo_ten`` = (tên, số) đã lưu; ``da_xoa`` = (học vụ, tên ngành) đã nhập số rồi bị xoá."""
    from types import SimpleNamespace

    from app.repositories.admission_review_repository import SessionCaps
    from app.services.admission_review_caps_service import _paper_only
    from app.services.admission_review_majors import MajorRef

    return _paper_only(
        SimpleNamespace(
            caps=SessionCaps({ai: 1 for ai, _ in da_xoa}, tuple(theo_ten)),
            accepted=frozenset(),
            majors={ai: MajorRef(ai, "M%d" % ai, ten, "Cao đẳng") for ai, ten in da_xoa},
        )
    )


@pytest.mark.parametrize(
    "theo_ten, da_xoa, mong",
    [
        ([("dược (CAO ĐẲNG)", 2)], [(7, "Dược")], ["dược (CAO ĐẲNG)", "Dược (Cao đẳng) (2)"]),
        ([], [(7, "Dược"), (8, "Dược")], ["Dược (Cao đẳng)", "Dược (Cao đẳng) (2)"]),
        ([("Dược (Cao đẳng) (2)", 2)], [(7, "Dược"), (8, "Dược")], ["Dược (Cao đẳng) (2)", "Dược (Cao đẳng)", "Dược (Cao đẳng) (3)"]),
        ([("Dược (Cao đẳng)", 2)], [(7, " Dược\u00a0 ")], ["Dược (Cao đẳng)", "Dược (Cao đẳng) (2)"]),
        ([], [(7, "x" * 300), (8, "x" * 300)], ["x" * 255, "x" * 251 + " (2)"]),
    ],
    ids=["trung_dong_theo_ten", "hai_hoc_vu_cung_ten", "so_2_da_co_nguoi_dung", "thua_khoang_trang", "ten_qua_dai"],
)
def test_ten_dien_san_cua_nganh_da_xoa_khong_trung_va_gui_lai_duoc(theo_ten, da_xoa, mong):
    """Hai dòng cùng tên thì người nhập không biết dòng nào của ngành nào. Tên điền sẵn cũng phải đúng dạng mà cổng lưu nhận: người nhập có
    thể chép nó sang một dòng ghi theo tên."""
    from app.services.admission_review_caps_service import duplicate_caps

    ten = [dong["major_label"] for dong in _dong_theo_ten(theo_ten, da_xoa)]
    assert ten == mong and duplicate_caps([], ten) == ([], [])
    assert [_dong_giay(major_label=t).major_label for t in ten] == ten


def test_dong_cua_nganh_da_xoa_kem_hoc_vu_goc_dong_theo_ten_thi_khong():
    """Màn nhập đang soạn số của học vụ vừa bị xoá: phải nối được số đang soạn vào đúng dòng ấy."""
    dong = _dong_theo_ten([("Nghề cũ", 2)], [(7, "Dược")])
    assert [(x["offering_academic_info_id"], x["from_removed_major"]) for x in dong] == [(None, False), (7, True)]


def test_ten_nganh_tren_giay_dem_do_dai_sau_khi_gop_khoang_trang():
    assert len(_dong_giay(major_label=" " * 50 + "x" * 255).major_label) == 255


@pytest.mark.parametrize("so, nhan", [(0, True), (9999, True), (-1, False), (10000, False)])
def test_so_em_tren_giay_tu_0_toi_9999(so, nhan):
    from app.schemas.admission_review_outcome import CapIn

    for dung in (lambda: CapIn(offering_academic_info_id=1, max_admissions=so), lambda: _dong_giay(max_admissions=so)):
        if nhan:
            assert dung().max_admissions == so
        else:
            with pytest.raises(ValidationError):
                dung()


def test_moi_danh_sach_so_tren_giay_toi_da_1000_dong():
    from app.schemas.admission_review_outcome import CapsPutIn

    def _gui(so_dong, ten):
        goc = {"version": 1, "caps": [], "paper_only": []}
        dong = {"caps": {"offering_academic_info_id": 1, "max_admissions": 1}, "paper_only": _dong_giay().model_dump()}
        return CapsPutIn(**{**goc, ten: [dong[ten]] * so_dong})

    for ten in ("caps", "paper_only"):
        assert len(getattr(_gui(1000, ten), ten)) == 1000
        with pytest.raises(ValidationError):
            _gui(1001, ten)


DUNG = {"kind": "admin_add", "choice_id": 7, "note": "Lý do giả", "based_on_run_id": 3, "based_on_row_hash": "a" * 64, "supersedes_id": None}


@pytest.mark.parametrize(
    "doi, nhan",
    [
        ({}, True),
        ({"kind": "admin_remove", "choice_id": None}, True),
        ({"choice_id": None}, False),
        ({"kind": "admin_remove"}, False),
        ({"kind": "exclude_this_session"}, False),
        ({"kind": "clear_admin", "choice_id": None}, False),
        ({"note": "   "}, False),
        ({"note": "x" * 501}, False),
        ({"based_on_row_hash": "z" * 64}, False),
        ({"supersedes_id": 0}, False),
    ],
    ids=["cho_vao", "loai_ra", "cho_vao_thieu_nguyen_vong", "loai_ra_kem_nguyen_vong", "loai_cua_ban_thu_ky", "loai_bo_chon", "ly_do_trang",
         "ly_do_qua_dai", "bam_sai_dang", "dong_truoc_la_0"],
)
def test_than_dieu_chinh_nhan_hay_tu_choi(doi, nhan):
    from app.schemas.admission_review_selection import AdjustmentPut

    if nhan:
        assert AdjustmentPut(**{**DUNG, **doi}).note == "Lý do giả"
    else:
        with pytest.raises(ValidationError):
            AdjustmentPut(**{**DUNG, **doi})


def test_bo_chon_khong_nhan_cau_cua_admin():
    """Nhận được thì Ban thư ký bỏ được điều chỉnh của Admin qua cổng của mình."""
    from app.schemas.admission_review_selection import SelectionClearIn

    with pytest.raises(ValidationError):
        SelectionClearIn(question="admin", supersedes_id=1)


# ═══════════════════════════════════════════ tên trường phản hồi ═══════════════════════════════════════════
def test_ten_truong_phan_hoi_ket_qua_tung_em():
    from app.schemas import admission_review_decision as s

    nganh = {"offering_academic_info_id", "major_code", "major_name", "degree_level", "offering_type"}
    ky_vong = {
        s.MajorRefOut: nganh,
        s.MemberDecisionOut: {
            "rule_outdated", "based_on_run_id", "row_hash", "last_selection_id", "seat_ties", "outcome", "decision_source", "final_choice_id", "questions",
            "adjustment", "can_answer", "can_adjust",
        },
        s.QuestionOut: {"question", "text", "required", "in_advance", "answer", "options", "can_clear"},
        s.QuestionOptionOut: {"kind", "label", "note_required", "enabled", "blocked_text"},
        s.AdjustmentOut: {
            "current", "add_choices", "can_add", "add_blocked_text", "add_warnings", "answers_needed", "can_remove", "remove_blocked_text",
            "can_clear",
        },
        s.AddChoiceOut: {"choice_id", "major", "review_total", "floor_score"},
    }
    for model, ten in ky_vong.items():
        assert _truong(model) == ten, (model.__name__, sorted(_truong(model) ^ ten))


def test_ten_truong_phan_hoi_ket_qua_ca_lan_xet():
    from app.schemas import admission_review_outcome as s
    from app.schemas.admission_review_decision import MajorRefOut

    nganh = _truong(MajorRefOut)
    ky_vong = {
        s.OutcomeOut: {
            "session_id", "session_version", "status", "run", "run_usable", "totals", "admitted", "excluded", "undecided", "majors",
            "other_on_paper", "groups", "paths", "blockers", "proposal", "lock", "can_propose", "propose_blocked_text", "can_lock",
            "lock_blocked_text", "available_actions",
        },
        s.OutcomeMajorOut: nganh | {
            "admitted", "excluded", "undecided", "in_list", "removed_counted", "session_cap", "cap_differs", "annual_admission_quota",
            "used", "seats_left", "tie_seats_left",
        },
        s.OutcomeGroupOut: {"group_id", "code", "name", "ceiling", "used", "held", "admitted", "would_exceed"},
        s.OutcomePathOut: {"admission_path_id", "name", "major", "quota", "used", "admitted", "would_exceed"},
        s.BlockerOut: {
            "code", "question", "cause", "major", "group_id", "blocks_proposal", "blocks_lock", "owner_group", "owner_group_label", "text",
            "next_step", "profiles",
        },
        s.ProfileRefOut: {"profile_id", "profile_code", "note"},
        s.CapTotalsOut: {"paper_total", "member_count", "removed_counted", "removed_as_mistake", "compared", "matches"},
        s.OtherOnPaperOut: {"paper_total", "in_list", "removed_counted", "differs"},
        s.CapsOut: {
            "session_id", "session_version", "available_actions", "has_old_decision", "rows", "paper_only", "other_on_paper", "other_majors",
            "totals", "removed_members",
        },
        s.CapRowOut: nganh | {"max_admissions", "in_list", "removed_counted", "differs"},
        s.PaperOnlyOut: {"major_label", "max_admissions", "from_removed_major", "offering_academic_info_id"},
        s.RemovedMemberOut: {
            "member_id", "profile_id", "profile_code", "full_name", "removed_at", "removed_by_full_name", "remove_reason",
            "removed_as_mistake", "can_correct_mark",
        },
    }
    for model, ten in ky_vong.items():
        assert _truong(model) == ten, (model.__name__, sorted(_truong(model) ^ ten))


def _khuon_moi():
    from app.schemas import admission_review_decision, admission_review_outcome

    return [
        m
        for mod in (admission_review_decision, admission_review_outcome)
        for m in vars(mod).values()
        if inspect.isclass(m) and issubclass(m, BaseModel) and m.__module__ == mod.__name__
    ]


def test_moi_khoa_phan_hoi_deu_bat_buoc_co_mat():
    """Dịch vụ quên một khoá thì phải lỗi ngay ở máy chủ, không được lặng lẽ thành ``null`` trên màn."""
    assert {(m.__name__, f) for m in _khuon_moi() for f, info in m.model_fields.items() if not info.is_required()} == set()


def test_khong_khuon_nao_mang_du_lieu_dinh_danh():
    """Họ tên học sinh chỉ có ở danh sách em đã bỏ, mà chỉ Admin xem được. Không CCCD, điện thoại, ngày sinh, địa chỉ ở đâu cả."""
    cam = ("citizen", "cccd", "phone", "birth", "dob", "address", "full_name")
    dinh = {(m.__name__, f) for m in _khuon_moi() for f in m.model_fields if any(c in f.lower() for c in cam)}
    assert len(_khuon_moi()) >= 20
    assert dinh == {("RemovedMemberOut", "full_name"), ("RemovedMemberOut", "removed_by_full_name")}


# ═══════════════════════════════════════════ danh sách mã đóng = hằng của máy chủ ═══════════════════════════════════════════
def _ma_dong():
    from app.models import admission_review as lx
    from app.models import admission_review_selection as chon
    from app.schemas import admission_review as khuon
    from app.schemas import admission_review_decision as qd
    from app.schemas import admission_review_member as em
    from app.schemas import admission_review_outcome as kq
    from app.schemas import admission_review_selection as khuon_chon
    from app.services import admission_review_outcome as luat
    from app.services import admission_review_reason_catalog as bang
    from app.services import admission_review_rules as may_xet
    from app.services import admission_review_service as dv
    from app.services import quota_occupancy_service as dem

    return {
        "trang_thai_lan_xet": (khuon.SessionStatus, lx.REVIEW_SESSION_STATUSES),
        "thao_tac": (khuon.SessionAction, {v for k, v in vars(dv).items() if k.startswith("ACTION_")}),
        "gioi_han_cho": (khuon.SeatLimit, may_xet.SEAT_LIMIT_CODES),
        "ket_qua": (qd.Outcome, lx.REVIEW_OUTCOMES),
        "ai_quyet": (qd.DecisionSource, lx.DECISION_SOURCES),
        "dieu_vuong": (kq.BlockerCode, luat.BLOCKER_BY_CODE),
        "chua_ro_nganh": (kq.UnclearCause, {v for k, v in vars(dem).items() if k.startswith("CAUSE_")}),
        "nhom_xu_ly": (em.OwnerGroup, bang.OWNER_GROUP_LABELS),
        "cau_hoi_cua_ban_thu_ky": (khuon_chon.SecretaryQuestion, set(chon.SELECTION_QUESTIONS) - {chon.SELECTION_QUESTION_ADMIN}),
        "loai_dieu_chinh": (khuon_chon.AdjustmentKind, chon.SELECTION_KINDS_ADMIN),
    }


TEN_MA_DONG = (
    "trang_thai_lan_xet", "thao_tac", "gioi_han_cho", "ket_qua", "ai_quyet", "dieu_vuong", "chua_ro_nganh", "nhom_xu_ly",
    "cau_hoi_cua_ban_thu_ky", "loai_dieu_chinh",
)


@pytest.mark.parametrize("ten", TEN_MA_DONG)
def test_danh_sach_ma_dong_du_dung_hang_cua_may_chu(ten):
    """Sót một mã là cả màn trả 500 đúng lúc mã ấy xuất hiện; thừa một mã là giao diện chờ thứ không bao giờ tới."""
    khuon, hang = _ma_dong()[ten]
    assert set(get_args(khuon)) == set(hang) and len(get_args(khuon)) == len(set(hang))


def test_moi_danh_sach_ma_dong_deu_co_ca_kiem():
    assert set(_ma_dong()) == set(TEN_MA_DONG)
