"""GĐ2-0 — luật duyệt minh chứng ưu tiên (C1) ở mức hàm thuần + nối dây (không CSDL).

Ca HTTP thật: ``tests/api/test_gd2_minh_chung_uu_tien_api.py``. Ở đây khoá:
  * vị từ người duyệt (b) = ``reviewer_scope`` của giấy tờ (Admin / Quản lý trong đơn vị), cán bộ phụ trách KHÔNG;
  * luật người tải (a) theo từng ca của dòng giấy;
  * luật đường PUT hồ sơ thường (không đặt / đổi / bỏ trạng thái đã duyệt);
  * dịch vụ duyệt / từ chối ném 409 đúng mã khi người tải là người bấm;
  * nối dây: hai route duyệt / từ chối đi qua ``deps.require_priority_evidence_reviewer``.
"""
from __future__ import annotations

import inspect
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import document_review_rules as rules
from app.services.admission_document_policy import DocumentActionPolicy

pytestmark = pytest.mark.unit

DON_VI = 14


def _ho_so(don_vi=DON_VI, can_bo=7, trang_thai="submitted"):
    lead = SimpleNamespace(unit_id=don_vi, assigned_officer_id=can_bo)
    return SimpleNamespace(lead=lead, status=trang_thai)


def _nguoi(vai, uid=7, don_vi=DON_VI):
    return SimpleNamespace(id=uid, role=vai, unit_id=don_vi)


# ── (b) ai được duyệt ───────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "nguoi, mong",
    [
        (_nguoi("admin", 1, None), True),
        (_nguoi("manager", 2, DON_VI), True),
        (_nguoi("manager", 3, 99), False),
        (_nguoi("officer", 7, DON_VI), False),  # cán bộ PHỤ TRÁCH hồ sơ (can_bo=7)
        (_nguoi("accountant", 8, DON_VI), False),
    ],
)
def test_nguoi_duyet_minh_chung_la_admin_va_quan_ly_trong_don_vi(nguoi, mong):
    assert rules.priority_evidence_reviewer(DocumentActionPolicy.for_(_ho_so(), nguoi)) is mong


def test_quan_ly_chua_gan_don_vi_khong_duyet_ho_so_khong_don_vi():
    """Lead không đơn vị + quản lý không đơn vị: ``None == None`` KHÔNG được coi là "trong đơn vị"."""
    assert rules.priority_evidence_reviewer(
        DocumentActionPolicy.for_(_ho_so(don_vi=None), _nguoi("manager", 2, None))
    ) is False


# ── (a) người tải / người nhận không tự duyệt / từ chối; không rõ ⇒ cam kết + lý do (câu 1, 2, 3 owner 19-11) ──────────
def _tep(uploaded_by=5, unknown=False):
    return SimpleNamespace(id=11, file_path="uploads/admissions/1/ut.pdf", uploaded_by=uploaded_by,
                           uploaded_by_unknown=unknown)


def _giay(paper_by=5, unknown=False):
    """Bản giấy đã ghi nhận (dòng KHÔNG tệp) — người nhận = ``paper_submitted_by``."""
    return SimpleNamespace(id=12, file_path=None, paper_submitted_by=paper_by, paper_submitted_by_unknown=unknown,
                           uploaded_by=None, uploaded_by_unknown=False)


@pytest.mark.parametrize("hanh_dong", ["verify", "reject"])
@pytest.mark.parametrize(
    "dong, nguoi_bam, mong",
    [
        # (cho phép, mã chặn, cần cam kết)
        (_tep(uploaded_by=5), 6, (True, None, False)),
        (_tep(uploaded_by=5), 5, (False, rules.OWN_SUBMISSION, False)),
        (_tep(uploaded_by=None), 6, (True, None, True)),  # tệp không rõ người tải
        (_tep(uploaded_by=5, unknown=True), 6, (True, None, True)),
        (_giay(paper_by=5), 6, (True, None, False)),
        (_giay(paper_by=5), 5, (False, rules.OWN_SUBMISSION, False)),  # người nhận giấy tự duyệt / từ chối
        (_giay(paper_by=None), 6, (True, None, True)),  # giấy không rõ người nhận
        (_giay(paper_by=5, unknown=True), 6, (True, None, True)),
        (None, 6, (True, None, True)),  # chưa ghi nhận giấy, chưa có tệp ⇒ không rõ người nhận
    ],
)
def test_luat_nguoi_nhan(hanh_dong, dong, nguoi_bam, mong):
    q = rules.decide_priority_evidence(
        hanh_dong, actor_id=nguoi_bam, evidence=rules.PriorityEvidenceFacts.from_row(dong)
    )
    assert (q.allowed, q.block_reason, q.requires_ack) == mong


def test_cam_ket_khong_mo_duong_khi_nguoi_nhan_la_nguoi_bam():
    """Người nhận đã biết = người bấm ⇒ chặn trước, không thành ca cần cam kết (như ``_receiver_gate``)."""
    q = rules.decide_priority_evidence("verify", actor_id=5, evidence=rules.PriorityEvidenceFacts.from_row(_giay(5)))
    assert not q.allowed and not q.requires_ack


@pytest.mark.parametrize(
    "cam_ket, ly_do, mong",
    [
        (False, "Đã đối chiếu bản gốc", False),
        (True, None, False),
        (True, "", False),
        (True, "   \t ", False),  # bỏ khoảng trắng hai đầu mà rỗng ⇒ từ chối
        (True, "Đã đối chiếu bản gốc", True),
    ],
)
def test_duong_cam_ket_can_co_va_ly_do_khac_rong(cam_ket, ly_do, mong):
    q = rules.decide_priority_evidence("verify", actor_id=6, evidence=rules.PriorityEvidenceFacts.from_row(None))
    assert rules.priority_evidence_ack_satisfied(q, unknown_submitter_ack=cam_ket, reason=ly_do) is mong


def test_nguoi_nhan_ro_thi_khong_can_cam_ket():
    q = rules.decide_priority_evidence("verify", actor_id=6, evidence=rules.PriorityEvidenceFacts.from_row(_giay(5)))
    assert rules.priority_evidence_ack_satisfied(q, unknown_submitter_ack=False, reason=None) is True


def test_cong_tac_tep_khong_ro_nguoi_tai_dao_duoc_o_mot_cho(monkeypatch):
    """Công tắc MỘT chỗ (owner 19-11: giữ "giống GĐ1b" = ``True``). Đảo ⇒ tệp không rõ người tải bị chặn kể cả có cam kết;
    giấy không rõ người nhận vẫn đi cam kết."""
    assert rules.UNKNOWN_UPLOADER_ACK_ALLOWED is True
    monkeypatch.setattr(rules, "UNKNOWN_UPLOADER_ACK_ALLOWED", False)
    q = rules.decide_priority_evidence("verify", actor_id=6, evidence=rules.PriorityEvidenceFacts.from_row(_tep(None)))
    assert (q.allowed, q.block_reason) == (False, rules.UNKNOWN_SUBMITTER)
    q = rules.decide_priority_evidence("verify", actor_id=6, evidence=rules.PriorityEvidenceFacts.from_row(_giay(None)))
    assert q.allowed and q.requires_ack


def test_luat_nguoi_tai_tu_choi_hanh_dong_la():
    with pytest.raises(ValueError):
        rules.decide_priority_evidence("reset", actor_id=1, evidence=rules.PriorityEvidenceFacts.from_row(None))


# ── PUT hồ sơ thường ──────────────────────────────────────────────────────────────────────────────────────────────────
DUYET = {"status": "verified", "verified_by": 9, "document_id": None}
TU_CHOI = {"status": "rejected", "rejected_by": 9, "reject_reason": "x" * 12}
CHO = {"status": "pending"}


@pytest.mark.parametrize(
    "hien_tai, gui, ma_vi_pham",
    [
        ({}, {"04": dict(DUYET)}, ["04"]),  # đặt mới "đã duyệt"
        ({}, {"04": dict(TU_CHOI)}, ["04"]),  # đặt mới "từ chối"
        ({"04": CHO}, {"04": dict(DUYET)}, ["04"]),  # chờ ⇒ đã duyệt
        ({"04": DUYET}, {"04": dict(CHO)}, ["04"]),  # bỏ duyệt
        ({"04": DUYET}, {}, ["04"]),  # bỏ hẳn mục đã duyệt
        ({"04": DUYET}, {"04": dict(DUYET, verified_by=10)}, ["04"]),  # đổi người duyệt
        ({"04": TU_CHOI}, {"04": dict(DUYET)}, ["04"]),  # từ chối ⇒ đã duyệt
        ({"04": DUYET}, {"04": dict(DUYET)}, []),  # gửi lại nguyên
        ({}, {"04": dict(CHO)}, []),  # chỉ "chờ"
        ({"04": CHO}, {}, []),  # bỏ mục "chờ"
        ({"04": DUYET, "06": CHO}, {"04": dict(DUYET), "06": dict(DUYET)}, ["06"]),
        # Câu 2 owner 19-11: mục CHƯA duyệt không được mang dấu của đường duyệt / bản giấy.
        ({}, {"04": dict(CHO, paper_only_verification=True)}, ["04"]),
        ({}, {"04": dict(CHO, document_id=77)}, ["04"]),
        ({"04": CHO}, {"04": dict(CHO, verified_by=9)}, ["04"]),
        ({}, {"04": dict(CHO, rejected_by=9)}, ["04"]),
        ({}, {"04": dict(CHO, paper_only_verification=False, document_id=None)}, []),
    ],
)
def test_put_ho_so_khong_doi_trang_thai_da_duyet(hien_tai, gui, ma_vi_pham):
    _, sai = rules.merge_profile_evidence_update(hien_tai, gui)
    assert sai == ma_vi_pham


def test_put_ho_so_giu_nguyen_ban_luu_cua_muc_da_duyet():
    hien_tai = {"04": dict(DUYET, verified_at="2026-11-01T00:00:00+00:00", paper_only_verification=True)}
    gui = {"04": dict(DUYET, verified_at="2026-12-31T00:00:00+00:00", paper_only_verification=False), "06": dict(CHO)}
    luu, sai = rules.merge_profile_evidence_update(hien_tai, gui)
    assert sai == []
    assert luu == {"04": hien_tai["04"], "06": CHO}


# ── dịch vụ: 409 đúng mã ─────────────────────────────────────────────────────────────────────────────────────────────
def _db(doc_row):
    doc = MagicMock()
    doc.scalar_one_or_none = MagicMock(return_value=doc_row)
    cat = MagicMock()
    cat.all = MagicMock(return_value=[("04", Decimal("1.00"))])

    async def _execute(stmt, *a, **k):
        return doc if "profile_document" in str(stmt).lower() else cat

    db = MagicMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.execute = AsyncMock(side_effect=_execute)
    return db


def _ho_so_dv():
    return SimpleNamespace(
        id=42, lead_id=100, status="submitted", version=5, academic_year=2026,
        priority_object_codes=["04"], priority_object_evidence={}, priority_resolution_snapshot={},
    )


def _nguoi_q(uid=7):
    return SimpleNamespace(id=uid, role="manager", full_name="Q", email="q@example.com")


def _kw(ham, **them):
    kw = {"document_id": None} if ham == "verify_object_evidence" else {"reject_reason": "Minh chứng không đạt yêu cầu"}
    kw.update(them)
    return kw


@pytest.mark.parametrize("ham", ["verify_object_evidence", "reject_object_evidence"])
@pytest.mark.parametrize(
    "dong, ma",
    [
        (_tep(uploaded_by=7), "OWN_SUBMISSION"),
        (_giay(paper_by=7), "OWN_SUBMISSION"),
        (_tep(uploaded_by=None), "UNKNOWN_SUBMITTER"),
        (_giay(paper_by=None), "UNKNOWN_SUBMITTER"),
        (None, "UNKNOWN_SUBMITTER"),
    ],
)
async def test_dich_vu_chan_nguoi_nhan_va_khong_ro_khong_cam_ket(ham, dong, ma):
    from app.services import priority_override_service as svc

    ho_so = _ho_so_dv()
    with pytest.raises(svc.PriorityEvidenceReviewConflict) as e:
        await getattr(svc, ham)(_db(dong), ho_so, sub_code="04", actor=_nguoi_q(), expected_version=5, **_kw(ham))
    assert e.value.error_code == ma  # CÙNG mã lỗi với giấy tờ GĐ1b
    assert ho_so.priority_object_evidence == {} and ho_so.version == 5


async def test_dich_vu_cam_ket_khong_mo_duong_cho_nguoi_nhan_tu_duyet():
    from app.services import priority_override_service as svc

    with pytest.raises(svc.PriorityEvidenceReviewConflict) as e:
        await svc.verify_object_evidence(
            _db(_giay(paper_by=7)), _ho_so_dv(), sub_code="04", document_id=None, actor=_nguoi_q(),
            expected_version=5, unknown_submitter_ack=True, reason="Cam kết",
        )
    assert e.value.error_code == "OWN_SUBMISSION"


@pytest.mark.parametrize("ham", ["verify_object_evidence", "reject_object_evidence"])
@pytest.mark.parametrize("dong", [_tep(uploaded_by=None), _giay(paper_by=None), None])
async def test_dich_vu_khong_ro_nguoi_nhan_co_cam_ket_va_ly_do_thi_qua_va_luu_vet(ham, dong):
    from app import models
    from app.services import priority_override_service as svc

    ho_so, db = _ho_so_dv(), _db(dong)
    them = {"unknown_submitter_ack": True}
    if ham == "verify_object_evidence":
        them["reason"] = "  Đã đối chiếu bản gốc  "
    await getattr(svc, ham)(db, ho_so, sub_code="04", actor=_nguoi_q(), expected_version=5, **_kw(ham, **them))
    vet = [c[0][0] for c in db.add.call_args_list if isinstance(c[0][0], models.PriorityAuditLog)]
    assert len(vet) == 1 and vet[0].actor_id == 7 and vet[0].new_value["sub_code"] == "04"
    ly_do = "Đã đối chiếu bản gốc" if ham == "verify_object_evidence" else "Minh chứng không đạt yêu cầu"
    assert vet[0].audit_metadata["unknown_submitter_ack"] is True
    assert vet[0].audit_metadata["receiver_unknown"] is True
    assert vet[0].audit_metadata["ack_reason"] == ly_do
    assert ho_so.version == 6


async def test_dich_vu_cam_ket_ly_do_toan_khoang_trang_bi_chan():
    from app.services import priority_override_service as svc

    with pytest.raises(svc.PriorityEvidenceReviewConflict) as e:
        await svc.verify_object_evidence(
            _db(None), _ho_so_dv(), sub_code="04", document_id=None, actor=_nguoi_q(),
            expected_version=5, unknown_submitter_ack=True, reason="   ",
        )
    assert e.value.error_code == "UNKNOWN_SUBMITTER"


async def test_dich_vu_duyet_ban_giay_nguoi_khac_nhan_gan_dong_va_la_duyet_giay():
    from app.services import priority_override_service as svc

    giay = _giay(paper_by=99)
    giay.id = 55
    ho_so, _ = await svc.verify_object_evidence(
        _db(giay), _ho_so_dv(), sub_code="04", document_id=None, actor=_nguoi_q(), expected_version=5,
    )
    muc = ho_so.priority_object_evidence["04"]
    assert (muc["status"], muc["document_id"], muc["paper_only_verification"]) == ("verified", 55, True)


# ── nối dây ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "duong",
    [
        "/api/v2/admissions/{profile_id}/priority-objects/{sub_code}/verify",
        "/api/v2/admissions/{profile_id}/priority-objects/{sub_code}/reject",
    ],
)
def test_route_duyet_tu_choi_di_qua_cong_nguoi_duyet(duong):
    from fastapi.routing import APIRoute

    from app.core import deps
    from app.main import fastapi_app

    route = next(r for r in fastapi_app.routes if isinstance(r, APIRoute) and r.path == duong)

    def _goi(dep):
        yield dep.call
        for con in dep.dependencies:
            yield from _goi(con)

    goi = set(_goi(route.dependant))
    assert deps.require_priority_evidence_reviewer in goi, duong
    assert deps.get_admission_for_user in goi, duong


def test_route_ghi_nhan_ban_giay_co_dong_casbin_template_bang_migration():
    """Route ghi nhận bản giấy: template (seed dev / test) sinh ĐÚNG các dòng migration ``gd2a20261118`` chép cứng (seed
    production): cán bộ allow, kế toán deny. Thiếu dòng ⇒ 403 cho mọi vai trừ Admin."""
    import importlib.util
    from pathlib import Path

    from app.casbin_config import policy_templates as pt

    mig = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "gd2a20261118_quota_table.py"
    spec = importlib.util.spec_from_file_location("_gd2a_mig_casbin", mig)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    doi_tuong = set(pt.GD2_PRIORITY_PAPER_OBJECTS)
    tu_template = set()
    for tid in pt.POLICY_TEMPLATES:
        for r in pt.apply_template(tid, f"role:{tid}"):
            if (r["object"], r["action"]) in doi_tuong:
                tu_template.add((r["subject"], r["object"], r["action"], r["eft"]))
    assert set(m.CASBIN_POLICIES) == tu_template
    assert ("role:officer", *next(iter(doi_tuong)), "allow") in tu_template
    assert ("role:accountant", *next(iter(doi_tuong)), "deny") in tu_template
    assert f"template_id = '{m.CASBIN_TEMPLATE_ID}'" in m.DOWNGRADE_SQL


def test_route_ghi_nhan_ban_giay_khop_dong_casbin():
    from fastapi.routing import APIRoute

    from app.casbin_config import policy_templates as pt
    from app.main import fastapi_app

    duong = [
        (m, r.path) for r in fastapi_app.routes if isinstance(r, APIRoute) and r.path.endswith("/paper-submitted")
        and "priority-evidence" in r.path for m in r.methods
    ]
    assert duong == [("POST", "/api/v2/admissions/{profile_id}/priority-evidence/{sub_code}/paper-submitted")]
    assert pt.GD2_PRIORITY_PAPER_OBJECTS == (("/api/v2/admissions/*/priority-evidence/*/paper-submitted", "POST"),)


def test_ghi_nhan_ban_giay_khoa_ho_so_truoc_va_ghi_nguoi_nhan():
    from app.services import admission_service

    src = inspect.getsource(admission_service.mark_priority_evidence_paper_submitted)
    assert src.index("_lock_profile_for_document_write(") < src.index("models.ProfileDocument(")
    assert src.count("paper_submitted_by=current_user.id") == 1


def test_tai_minh_chung_khoa_ho_so_truoc_va_ghi_nguoi_tai():
    from app.services import admission_service

    src = inspect.getsource(admission_service.upload_priority_evidence_document)
    assert src.index("_lock_profile_for_document_write(") < src.index("models.ProfileDocument(")
    assert src.count("uploaded_by=current_user.id") == 1
    assert src.count("doc_row.uploaded_by = current_user.id") == 1


# ── GĐ2-F1: cờ máy chủ cho giao diện — tính bằng ĐÚNG hàm luật của cổng ghi ───────────────────────────────────────────
@pytest.mark.parametrize(
    "nguoi, trang_thai, co_dong, mong",
    [
        (_nguoi("officer", 7, DON_VI), "submitted", False, True),  # cán bộ PHỤ TRÁCH, chưa có dòng
        (_nguoi("manager", 2, DON_VI), "submitted", False, True),
        (_nguoi("admin", 1, None), "submitted", False, True),
        (_nguoi("officer", 7, DON_VI), "submitted", True, False),  # đã có dòng (tệp / bản giấy)
        (_nguoi("officer", 7, DON_VI), "approved", False, False),  # hồ sơ không ở trạng thái cho sửa giấy
        (_nguoi("officer", 9, DON_VI), "submitted", False, False),  # cán bộ KHÔNG phụ trách
        (_nguoi("manager", 3, 99), "submitted", False, False),  # quản lý đơn vị khác
        (_nguoi("accountant", 8, DON_VI), "submitted", False, False),
    ],
)
def test_vi_tu_ghi_nhan_ban_giay_minh_chung(nguoi, trang_thai, co_dong, mong):
    pol = DocumentActionPolicy.for_(_ho_so(trang_thai=trang_thai), nguoi)
    assert rules.priority_evidence_paper_recordable(pol, has_row=co_dong) is mong


@pytest.mark.parametrize(
    "dong, nguoi_bam",
    [
        (_tep(uploaded_by=5), 6),
        (_tep(uploaded_by=5), 5),
        (_tep(uploaded_by=None), 6),
        (_giay(paper_by=5), 5),
        (_giay(paper_by=None), 6),
        (None, 6),
    ],
)
def test_co_theo_ma_dien_bang_quyet_dinh_cua_cong(dong, nguoi_bam):
    """Cờ ``requires_ack`` / ``review_block_reason`` của phản hồi = ĐÚNG ``decide_priority_evidence`` mà cổng duyệt / từ
    chối gọi (cùng dòng giấy, cùng người)."""
    from app.services.admission_service import _priority_evidence_item_flags

    pol = DocumentActionPolicy.for_(_ho_so(), _nguoi("manager", nguoi_bam, DON_VI))
    co = _priority_evidence_item_flags(dong, policy=pol, actor_id=nguoi_bam, in_open_catalog=True)
    for hanh_dong in ("verify", "reject"):
        d = rules.decide_priority_evidence(
            hanh_dong, actor_id=nguoi_bam, evidence=rules.PriorityEvidenceFacts.from_row(dong)
        )
        assert (co["requires_ack"], co["review_block_reason"]) == (
            d.requires_ack, None if d.allowed else d.block_reason
        ), (hanh_dong, dong, nguoi_bam)


def test_co_ghi_nhan_ban_giay_can_hang_danh_muc_dang_mo():
    from app.services.admission_service import _priority_evidence_item_flags

    pol = DocumentActionPolicy.for_(_ho_so(), _nguoi("officer", 7, DON_VI))
    assert _priority_evidence_item_flags(None, policy=pol, actor_id=7, in_open_catalog=True)["can_mark_paper_submitted"]
    assert not _priority_evidence_item_flags(None, policy=pol, actor_id=7, in_open_catalog=False)[
        "can_mark_paper_submitted"
    ]


def test_route_ghi_nhan_ban_giay_goi_cung_vi_tu_voi_co():
    """Nối dây: cổng route ghi nhận bản giấy gọi CÙNG hàm với cờ ``can_mark_paper_submitted``; vị từ dựng TRƯỚC khoá hồ
    sơ (khoá ``populate_existing`` có thể làm hết hạn ``lead``)."""
    from app.services import admission_service

    src = inspect.getsource(admission_service.mark_priority_evidence_paper_submitted)
    assert src.count("priority_evidence_paper_recordable(viewer_policy, has_row=existing is not None)") == 1
    assert src.index("DocumentActionPolicy.for_(profile, current_user)") < src.index(
        "_lock_profile_for_document_write("
    )
    flags_src = inspect.getsource(admission_service._priority_evidence_item_flags)
    assert "priority_evidence_paper_recordable(policy, has_row=doc is not None)" in flags_src
    assert "decide_priority_evidence(" in flags_src


@pytest.mark.parametrize(
    "trang_thai, mong",
    [("draft", ["edit", "lock"]), ("locked", ["unlock"]), ("la", [])],
)
def test_thao_tac_bang_chi_tieu_theo_trang_thai(trang_thai, mong):
    from app.services.admission_quota_table_service import quota_table_actions

    assert quota_table_actions(trang_thai) == mong


# ── Nợ 11 (Codex N1-5) + nợ 58: 7 route ghi dựng + kiểm phản hồi TRƯỚC commit ───────────────────────────────────────────
# Nợ 11 = 5 route minh chứng ưu tiên; nợ 58 = ấn định KV tay + đổi thông tư áp dụng (``ROUTE_N58``). Hành vi (thân lệch ⇒ 500 VÀ
# CSDL không đổi; tệp tạm bị dọn / tệp không bị xoá): ``tests/api/test_gd2_minh_chung_uu_tien_api.py`` ``test_n11_*`` /
# ``test_n58_*``. Ở đây khoá CẤU TRÚC bằng AST — mỗi ca một bất biến; ca nào tham số hoá theo ``ROUTE_KIEM_TRUOC_COMMIT`` thì chạy
# trên cả bảy route.
ROUTE_MINH_CHUNG_N11 = (
    "verify_priority_object_evidence",
    "reject_priority_object_evidence",
    "upload_priority_evidence",
    "mark_priority_evidence_paper_submitted",
    "untick_priority_object_evidence",
)
#: Hai route có bước tệp ADM-007 (``finalize(False)`` dọn khi chưa commit / ``finalize(True)`` chốt sau commit).
ROUTE_CO_TEP_N11 = {"upload_priority_evidence": "finalize", "untick_priority_object_evidence": "finalize_cb"}
#: Nợ 58: hai route còn lại cùng lỗi "commit rồi mới dựng phản hồi" — ấn định KV tay + đổi thông tư áp dụng. Nay cùng khuôn: dịch vụ
#: ghi + ``flush`` → ``_evidence_response`` dựng → ``response_checked_before_commit`` kiểm → ``commit`` → trả đúng đối tượng đã kiểm.
ROUTE_N58 = ("override_priority_kv", "change_applicable_circular")
#: Mọi route dựng + kiểm phản hồi TRƯỚC commit (5 nợ 11 + 2 nợ 58) — các ca AST chung chạy trên cả bảy.
ROUTE_KIEM_TRUOC_COMMIT = ROUTE_MINH_CHUNG_N11 + ROUTE_N58


def _n11_cay(ten):
    import ast

    from app.routers import admissions_v2

    return ast.parse(inspect.getsource(getattr(admissions_v2, ten)))


def _n11_goi(cay, ten_ham):
    """Các lời gọi ``ten_ham(...)`` (tên trần) hoặc ``x.ten_ham(...)`` trong cây, theo thứ tự nguồn."""
    import ast

    ra = [
        n for n in ast.walk(cay)
        if isinstance(n, ast.Call)
        and ((isinstance(n.func, ast.Name) and n.func.id == ten_ham)
             or (isinstance(n.func, ast.Attribute) and n.func.attr == ten_ham))
    ]
    return sorted(ra, key=lambda n: (n.lineno, n.col_offset))


def _n11_vi_tri(n):
    return (n.lineno, n.col_offset)


def _n11_bieu_thuc(nut):
    import ast

    return ast.Expression(body=nut)


@pytest.mark.parametrize("ten", ROUTE_KIEM_TRUOC_COMMIT)
def test_n11_route_minh_chung_kiem_phan_hoi_truoc_commit(ten):
    """``response_checked_before_commit`` gọi ĐÚNG một lần, ``commit`` đúng một lần, lời kiểm đứng TRƯỚC ``commit``."""
    cay = _n11_cay(ten)
    kiem = _n11_goi(cay, "response_checked_before_commit")
    commit = _n11_goi(cay, "commit")
    assert len(kiem) == 1 and len(commit) == 1, (ten, len(kiem), len(commit))
    assert _n11_vi_tri(kiem[0]) < _n11_vi_tri(commit[0]), ten


@pytest.mark.parametrize("ten", ROUTE_KIEM_TRUOC_COMMIT)
def test_n11_route_minh_chung_kiem_dung_response_model(ten):
    """Đối số model của lời kiểm = ĐÚNG ĐỐI TƯỢNG ``response_model`` của route (tra ``fastapi_app.routes``, so ``is`` — không so
    tên: nợ N1-3 của Codex)."""
    from fastapi.routing import APIRoute

    from app.main import fastapi_app
    from app.routers import admissions_v2

    kiem = _n11_goi(_n11_cay(ten), "response_checked_before_commit")
    assert len(kiem) == 1, (ten, len(kiem))
    model = eval(compile(_n11_bieu_thuc(kiem[0].args[0]), "<n11>", "eval"), vars(admissions_v2))  # noqa: S307 — nguồn của kho
    route = next(x for x in fastapi_app.routes if isinstance(x, APIRoute) and x.endpoint is getattr(admissions_v2, ten))
    assert model is route.response_model, (ten, model, route.response_model)


@pytest.mark.parametrize("ten", ROUTE_KIEM_TRUOC_COMMIT)
def test_n11_route_minh_chung_tra_dung_phan_hoi_da_kiem(ten):
    """Đối tượng kiểm = đối tượng dựng = đối tượng trả: ``_evidence_response`` gọi ĐÚNG một lần, làm đối số thứ hai của lời kiểm
    (``await _evidence_response(...)``); kết quả gán vào MỘT tên, và MỌI ``return`` của route trả đúng tên ấy. Bắt biến thể "kiểm
    một bản trước commit rồi dựng / trả bản khác sau commit"."""
    import ast

    cay = _n11_cay(ten)
    dung = _n11_goi(cay, "_evidence_response")
    kiem = _n11_goi(cay, "response_checked_before_commit")
    assert len(dung) == 1 and len(kiem) == 1, (ten, len(dung), len(kiem))
    doi_so = kiem[0].args[1]
    assert isinstance(doi_so, ast.Await) and doi_so.value is dung[0], ten
    gan = [
        n for n in ast.walk(cay)
        if isinstance(n, ast.Assign) and n.value is kiem[0] and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
    ]
    assert len(gan) == 1, ten
    tra = [n for n in ast.walk(cay) if isinstance(n, ast.Return)]
    assert tra and all(isinstance(r.value, ast.Name) and r.value.id == gan[0].targets[0].id for r in tra), ten


#: Lời gọi làm ĐỔI trạng thái đối tượng đã kiểm (gán thuộc tính bằng hàm; nạp lại / làm hết hạn / gỡ khỏi phiên).
_N58_LOI_GOI_SUA_DOI = frozenset({"setattr", "delattr", "refresh", "expire", "expire_all", "expunge", "expunge_all"})


def _n58_vi_pham_sau_kiem(cay):
    """Những chỗ làm đối tượng phản hồi ĐÃ KIỂM bị thay hoặc sửa sau lời kiểm (``[]`` = sạch). Nợ Codex N11-K3.

    ``tra_dung_phan_hoi_da_kiem`` chỉ biết "MỌI ``return`` trả đúng tên ``out``" — không cấm gán lại ``out`` bằng một đối tượng
    hợp lệ KHÁC (bản chép, bản cũ) sau phép kiểm rồi vẫn ``return out``. Ở đây: (1) tên ``out`` chỉ được xuất hiện ĐÚNG hai kiểu —
    vế trái của phép gán nhận kết quả lời kiểm, và giá trị của ``return``; mọi kiểu dùng khác (gán lại, ``out.x = …``, ``setattr(out, …)``,
    ``del out``, ``as out``, đối số của lời gọi…) là vi phạm; (2) từ sau phép gán ấy trở xuống KHÔNG còn phép gán / gán tăng cường / xoá
    nào (cả vào thuộc tính của một tên khác trỏ cùng đối tượng, vd ``profile.version = …``) và không lời gọi ``setattr`` / ``refresh`` /
    ``expire`` / …"""
    import ast

    kiem = _n11_goi(cay, "response_checked_before_commit")
    assert len(kiem) == 1, len(kiem)
    gan = [
        n for n in ast.walk(cay)
        if isinstance(n, ast.Assign) and n.value is kiem[0] and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
    ]
    assert len(gan) == 1, len(gan)
    ten = gan[0].targets[0].id
    cuoi = (gan[0].end_lineno, gan[0].end_col_offset)
    duoc_phep = {id(gan[0].targets[0])} | {
        id(r.value) for r in ast.walk(cay) if isinstance(r, ast.Return) and r.value is not None
    }
    vi_pham = []
    for n in ast.walk(cay):
        if isinstance(n, ast.Name) and n.id == ten and id(n) not in duoc_phep:
            vi_pham.append(("dung_ten_ngoai_phep_gan_va_return", n.lineno))
        # Kiểu buộc tên KHÔNG qua ``ast.Name``: ``except … as out``, tham số, ``import … as out``, ``global``, ``def out`` …
        buoc = [getattr(n, "name", None), getattr(n, "rest", None)]
        if isinstance(n, ast.arg):
            buoc.append(n.arg)
        if isinstance(n, ast.alias):
            buoc.append(n.asname or n.name)
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            buoc.extend(n.names)
        if ten in buoc:
            vi_pham.append(("buoc_ten_kieu_khac", getattr(n, "lineno", 0)))
        if (n.__class__ in (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.NamedExpr, ast.Delete)) and (
            (n.lineno, n.col_offset) > cuoi
        ):
            vi_pham.append(("gan_hoac_xoa_sau_kiem", n.lineno))
        if isinstance(n, ast.Call) and (n.lineno, n.col_offset) > cuoi:
            f = n.func
            if (isinstance(f, ast.Name) and f.id in _N58_LOI_GOI_SUA_DOI) or (
                isinstance(f, ast.Attribute) and f.attr in _N58_LOI_GOI_SUA_DOI
            ):
                vi_pham.append(("loi_goi_sua_doi_sau_kiem", n.lineno))
    return sorted(vi_pham)


@pytest.mark.parametrize("ten", ROUTE_KIEM_TRUOC_COMMIT)
def test_n58_route_khong_gan_lai_hay_sua_phan_hoi_sau_kiem(ten):
    """Đối tượng đã kiểm là đối tượng trả: sau ``response_checked_before_commit`` không có chỗ nào gán lại ``out`` bằng đối tượng
    khác (hợp lệ nhưng cũ / bản chép) hay sửa nó. Một ca tham số hoá cho cả BẢY route (5 nợ 11 + 2 nợ 58) — gỡ nợ Codex N11-K3."""
    assert _n58_vi_pham_sau_kiem(_n11_cay(ten)) == [], ten


def _n11_khoi_don_tep(cay, ten_fin):
    """Các khối ``try`` có nhánh ``except`` gọi ``ten_fin(False)`` (dọn tệp khi CHƯA commit)."""
    import ast

    def _goi_false(nut):
        return any(
            isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == ten_fin
            and len(c.args) == 1 and isinstance(c.args[0], ast.Constant) and c.args[0].value is False
            for c in ast.walk(nut)
        )

    return [n for n in ast.walk(cay) if isinstance(n, ast.Try) and any(_goi_false(h) for h in n.handlers)]


def _n11_trong(nut, khoi):
    import ast

    return any(nut is x for s in khoi.body for x in ast.walk(s))


@pytest.mark.parametrize("ten", sorted(ROUTE_CO_TEP_N11))
def test_n11_tai_tep_bo_tick_dung_phan_hoi_trong_khoi_don_tep(ten):
    """Tải tệp / bỏ diện: lời DỰNG phản hồi, lời KIỂM và ``commit`` cùng nằm trong THÂN của đúng một khối ``try`` mà nhánh lỗi gọi
    ``finalize(False)`` — dựng / kiểm hỏng ⇒ giao dịch lùi VÀ tệp tạm được dọn (không mồ côi)."""
    cay = _n11_cay(ten)
    khoi = _n11_khoi_don_tep(cay, ROUTE_CO_TEP_N11[ten])
    assert len(khoi) == 1, (ten, len(khoi))
    for ten_goi in ("_evidence_response", "response_checked_before_commit", "commit"):
        goi = _n11_goi(cay, ten_goi)
        assert len(goi) == 1 and _n11_trong(goi[0], khoi[0]), (ten, ten_goi)


@pytest.mark.parametrize("ten", sorted(ROUTE_CO_TEP_N11))
def test_n11_tai_tep_bo_tick_chot_tep_chi_sau_commit(ten):
    """ADM-007 giữ nguyên: ``finalize(True)`` gọi đúng một lần, NGOÀI khối ``try`` dọn tệp và SAU ``commit`` — không đưa bước
    chốt / xoá tệp lên trước commit."""
    import ast

    cay = _n11_cay(ten)
    ten_fin = ROUTE_CO_TEP_N11[ten]
    chot = [
        c for c in _n11_goi(cay, ten_fin)
        if len(c.args) == 1 and isinstance(c.args[0], ast.Constant) and c.args[0].value is True
    ]
    commit = _n11_goi(cay, "commit")
    khoi = _n11_khoi_don_tep(cay, ten_fin)
    assert len(chot) == 1 and len(commit) == 1 and len(khoi) == 1, (ten, len(chot), len(commit), len(khoi))
    assert _n11_vi_tri(commit[0]) < _n11_vi_tri(chot[0]) and not _n11_trong(chot[0], khoi[0]), ten


def test_n11_router_minh_chung_dung_chung_helper_kiem_phan_hoi():
    """CLAUDE.md §7: ``admissions_v2`` IMPORT ``response_checked_before_commit`` của ``admission_review`` (cùng đối tượng), không
    chép một bản riêng."""
    from app.routers import admission_review, admissions_v2

    assert admissions_v2.response_checked_before_commit is admission_review.response_checked_before_commit
