"""Lối liên kết của thí sinh KHÔNG được lưu dở (kế hoạch §3 S1, S7) — đi qua HTTP thật, đọc lại từ PHIÊN KHÁC.

Số ca theo kế hoạch §6: 8, 9, 10, 11, 12, 16.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, update

from app import models
from app.database import AsyncSessionLocal
from app.services import priority_service
from tests.api.test_major_change_reprice import _fee, _path_count
from tests.integration.test_resubmit_priority_snapshot import (
    GPA_ONLY,
    candidate,
    make_profile,
    make_thcs_profile,
    make_token,
    officer_submit,
    old_snapshot,
    patch_profile,
    read_audit,
    read_profile,
    rebuild_documents,
    seed_chain,
    seed_major_change,
    seed_school,
    thpt_history,
)
from tests.fixtures.builders import _next_id

pytestmark = pytest.mark.asyncio

CANDIDATE_MESSAGE = (
    "Chưa xác định được khu vực ưu tiên của hồ sơ. Vui lòng liên hệ cán bộ tuyển sinh."
)


async def _token_row(value: str):
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(
                select(models.AdmissionConfirmationToken).where(
                    models.AdmissionConfirmationToken.token == value
                )
            )
        ).scalar_one()


async def _documents(profile_id: int) -> tuple[list, int]:
    """(dòng giấy của hồ sơ, số dòng sổ "đã dựng lại bộ giấy")."""
    async with AsyncSessionLocal() as s:
        rows = await s.execute(
            select(models.ProfileDocument.document_type_id, models.ProfileDocument.status)
            .where(models.ProfileDocument.profile_id == profile_id)
            .order_by(models.ProfileDocument.id)
        )
        audit = await s.execute(
            select(models.EntityAuditLog.id).where(
                models.EntityAuditLog.entity_type == "AdmissionProfile",
                models.EntityAuditLog.entity_id == profile_id,
                models.EntityAuditLog.action == "documents_reresolved",
            )
        )
        return [tuple(row) for row in rows.all()], len(audit.all())


async def _set_path_b(ids: dict, **values) -> None:
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.AdmissionPath)
                .where(models.AdmissionPath.id == ids["majors"]["path_b"])
                .values(**values)
            )


async def _seed_optional_document(path_id: int) -> None:
    """Cấu hình giấy THẬT cho phương thức của đường xét: một loại giấy KHÔNG bắt buộc (bộ giấy đổi mà không chặn nộp)."""
    n = _next_id()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            path = await s.get(models.AdmissionPath, path_id)
            offering_type = (
                await s.execute(
                    select(models.ConfigOfferingType).where(models.ConfigOfferingType.code == "chinh_quy")
                )
            ).scalar_one()
            document = models.ConfigDocumentType(code=f"kv_doc_{n}", name=f"Giấy thử {n}", display_order=1)
            group = models.DocumentGroup(
                offering_type_id=offering_type.id, admission_method_id=path.admission_method_id,
                code=f"KVDG_{n}", name=f"Nhóm giấy thử {n}", is_active=True,
            )
            s.add_all([document, group])
            await s.flush()
            s.add(models.DocumentGroupItem(
                group_id=group.id, document_type_id=document.id, is_mandatory=False, requires_upload=True,
                submission_format="photo", display_order=1,
            ))


async def _state(ids: dict, token: str) -> dict:
    """Mọi thứ phải "như cũ" sau một lượt bị từ chối."""
    profile = await read_profile(ids["profile_id"])
    documents, documents_audit = await _documents(ids["profile_id"])
    row = await _token_row(token)
    return {
        "status": profile.status,
        "applied_rules": profile.applied_rules,
        "snapshot": profile.priority_resolution_snapshot,
        "major_change_requested": profile.major_change_requested,
        "path_a": await _path_count(ids["majors"]["path_a"]),
        "path_b": await _path_count(ids["majors"]["path_b"]),
        "token_used": row.confirmed_at,
        "token_attempts": row.attempt_count,
        "audit": len(await read_audit(ids["profile_id"])),
        "documents": documents,
        "documents_audit": documents_audit,
    }


async def test_ca08_ca16_doi_nganh_truot_kv_thi_lui_het_va_dung_lai_chinh_lien_ket_do(
    client, seed_lead_dependencies, monkeypatch
):
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(
        seed_lead_dependencies, status="revision_requested",
        priority_resolution_snapshot=old_snapshot("KV1"),
    )
    history = (await read_profile(ids["profile_id"])).academic_history
    await patch_profile(ids["profile_id"], academic_history=[])
    token = await make_token(ids["profile_id"], "resubmit")
    before = await _state(ids, token)

    response = await candidate(client, "resubmit", token, ids["last4"])

    # Ca này CHỈ canh việc lùi giao dịch; hình dạng câu trả lời do ``test_ca16_truot_kv_…`` canh riêng.
    assert response.status_code == 400, response.text
    assert await _state(ids, token) == before

    await patch_profile(ids["profile_id"], academic_history=history)
    again = await candidate(client, "resubmit", token, ids["last4"])

    assert again.status_code == 200, again.text
    after = await _state(ids, token)
    assert after["status"] == "resubmitted"
    assert (after["path_a"], after["path_b"]) == (4, 1)
    assert after["token_used"] is not None


async def test_ca08_dinh_gia_lai_tu_choi_sau_khi_da_chup_kv_thi_lui_het(
    client, seed_lead_dependencies, monkeypatch
):
    """Bước định giá lại chạy SAU khi đã chụp KV, chuyển chỉ tiêu, ghi sổ và đổi trạng thái: nó từ chối thì mọi thứ phải lùi."""
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(
        seed_lead_dependencies, status="revision_requested", priced_from_tag="a",
        priority_resolution_snapshot=old_snapshot("KV1"),
    )
    token = await make_token(ids["profile_id"], "resubmit")
    before = await _state(ids, token)

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert "nguyện vọng trúng tuyển" in response.json()["detail"], response.text  # đúng bước định giá lại từ chối
    assert await _state(ids, token) == before
    fee = await _fee(ids["fee_id"])
    assert (fee.final_amount, fee.awaiting_accountant_confirmation) == (6500000, False)


async def test_ca16_truot_kv_thi_thi_sinh_chi_nhan_hai_khoa(client, seed_lead_dependencies):
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    ids = await make_profile(
        seed_lead_dependencies, offering_admission_config_id=chain["config_id"], academic_history=[],
    )
    token = await make_token(ids["profile_id"], "resubmit")

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json() == {
        "detail": CANDIDATE_MESSAGE,
        "error_code": "BUSINESS_RULE_VIOLATION",
    }


async def test_ca15_nop_lan_dau_qua_lien_ket_gap_ma_la_thi_khong_lo_gia_tri_tho(client, seed_lead_dependencies):
    """Danh mục trả mã khu vực lạ: cán bộ thấy giá trị thô để sửa, thí sinh chỉ thấy câu chung; ảnh chụp vẫn lưu nguyên."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV9")
    ids = await make_profile(
        seed_lead_dependencies, status="draft", applied_rules=GPA_ONLY, gpa=8.0,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )
    token = await make_token(ids["profile_id"], "submit")

    response = await candidate(client, "submit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == CANDIDATE_MESSAGE, response.text
    assert (await read_profile(ids["profile_id"])).priority_resolution_snapshot["kv_resolved"] == "KV9"


async def test_ca15_nop_lan_dau_qua_lien_ket_buoc_chup_hong_thi_khong_lo_anh_cu(
    client, seed_lead_dependencies, monkeypatch
):
    """Bước chụp hỏng ⇒ câu báo đọc ảnh CŨ: mã luật, lý do thô và tên lỗi máy chủ không được tới tay thí sinh."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"])
    school = await seed_school("KV2")
    old = old_snapshot("KV1", rule_applied="luat_noi_bo", reason="ly_do_tho")
    ids = await make_profile(
        seed_lead_dependencies, status="draft", applied_rules=GPA_ONLY, gpa=8.0,
        priority_resolution_snapshot=old,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )
    token = await make_token(ids["profile_id"], "submit")

    async def _boom(*args, **kwargs):
        raise RuntimeError("lỗi lạ khi tính khu vực")

    monkeypatch.setattr(priority_service, "resolve_kv_honouring_manual_override", _boom)

    response = await candidate(client, "submit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == CANDIDATE_MESSAGE, response.text
    assert (await read_profile(ids["profile_id"])).priority_resolution_snapshot == old


@pytest.mark.parametrize("degree_code, has_config", [
    pytest.param("trung_hoc_nghe", True, id="trinh_do_ngoai_pham_vi"),
    pytest.param(None, True, id="nganh_chua_gan_trinh_do"),
    pytest.param("cao_dang", False, id="ho_so_chua_co_cau_hinh"),
])
async def test_ca16_nop_lan_dau_ma_cau_hinh_nganh_hong_thi_thi_sinh_chi_nhan_cau_chung(
    client, admin_token_headers, seed_lead_dependencies, degree_code, has_config
):
    """Bước kiểm điều kiện chạy TRƯỚC bước tính KV: mã trình độ thô chỉ tới cán bộ; liên kết của thí sinh chưa bị đánh dấu."""
    chain = await seed_chain(seed_lead_dependencies["unit_id"], degree_code=degree_code)
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies, status="draft", applied_rules=GPA_ONLY, gpa=8.0,
        offering_admission_config_id=chain["config_id"] if has_config else None, academic_history=thpt_history(school),
    )
    token = await make_token(ids["profile_id"], "submit")

    response = await candidate(client, "submit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json() == {"detail": CANDIDATE_MESSAGE, "error_code": "BUSINESS_RULE_VIOLATION"}
    assert (await read_profile(ids["profile_id"])).status == "draft"
    assert (await _token_row(token)).confirmed_at is None
    officer = await officer_submit(client, admin_token_headers, ids["profile_id"])
    assert officer.status_code == 400 and "CONFIG_GAP_TARGET_LEVEL" in officer.json()["detail"], officer.text


async def test_ca15_can_cu_anh_cu_sai_kieu_thi_nop_lai_qua_lien_ket_van_duoc(client, seed_lead_dependencies):
    ids = await make_thcs_profile(seed_lead_dependencies, broken={"basis": ["THUONG_TRU"]})
    token = await make_token(ids["profile_id"], "resubmit")

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 200, response.text
    profile = await read_profile(ids["profile_id"])
    assert (profile.status, profile.priority_resolution_snapshot["kv_resolved"]) == ("resubmitted", "KV1")


async def test_ca16_khong_nguyen_vong_thi_thi_sinh_chi_nhan_hai_khoa(client, seed_lead_dependencies):
    school = await seed_school("KV2")
    ids = await make_profile(
        seed_lead_dependencies, uses_choice_engine=True, academic_history=thpt_history(school),
    )
    token = await make_token(ids["profile_id"], "resubmit")

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json() == {
        "detail": CANDIDATE_MESSAGE,
        "error_code": "BUSINESS_RULE_VIOLATION",
    }
    assert (await _token_row(token)).confirmed_at is None


@pytest.mark.parametrize(
    "action, status", [("resubmit", "revision_requested"), ("submit", "draft")]
)
async def test_ca09_duong_moi_day_chi_tieu_thi_lui_het(
    client, seed_lead_dependencies, monkeypatch, action, status
):
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(
        seed_lead_dependencies, status=status, priority_resolution_snapshot=old_snapshot("KV1"),
    )
    await _set_path_b(ids, round_quota=1, submission_count=1)
    token = await make_token(ids["profile_id"], action)
    before = await _state(ids, token)
    assert (before["path_a"], before["path_b"]) == (5, 1)

    response = await candidate(client, action, token, ids["last4"])

    assert response.status_code == 400, response.text
    assert "đủ chỉ tiêu" in response.json()["detail"], response.text
    assert await _state(ids, token) == before


@pytest.mark.parametrize(
    "action, status", [("resubmit", "revision_requested"), ("submit", "draft")]
)
async def test_ca09_bo_giay_dung_that_cung_lui_het(client, seed_lead_dependencies, action, status):
    """Không thay bước dựng bộ giấy: dòng giấy và dòng sổ mà nó ghi THẬT phải lùi cùng giao dịch. Lượt sau (đã mở chỗ) đi
    trọn và có đúng một dòng mỗi loại — chứng minh ở lượt đầu bước ấy có ghi, chứ không phải đứng yên."""
    ids = await seed_major_change(
        seed_lead_dependencies, status=status, priority_resolution_snapshot=old_snapshot("KV1"),
    )
    await _seed_optional_document(ids["majors"]["path_b"])
    await _set_path_b(ids, round_quota=1, submission_count=1)
    token = await make_token(ids["profile_id"], action)
    before = await _state(ids, token)
    assert (before["documents"], before["documents_audit"]) == ([], 0)

    response = await candidate(client, action, token, ids["last4"])

    assert response.status_code == 400, response.text
    assert "đủ chỉ tiêu" in response.json()["detail"], response.text
    assert await _state(ids, token) == before

    await _set_path_b(ids, round_quota=5)
    again = await candidate(client, action, token, ids["last4"])

    assert again.status_code == 200, again.text
    after = await _state(ids, token)
    assert (len(after["documents"]), after["documents_audit"]) == (1, 1)


async def test_ca10_rut_o_trang_thai_khong_rut_duoc_thi_lien_ket_chua_bi_danh_dau(
    client, seed_lead_dependencies
):
    ids = await make_profile(seed_lead_dependencies, status="enrolled")
    token = await make_token(ids["profile_id"], "withdraw")

    response = await candidate(client, "withdraw", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert (await _token_row(token)).confirmed_at is None
    assert (await read_profile(ids["profile_id"])).status == "enrolled"


async def _draft_missing_family(deps: dict) -> dict:
    """Nháp tính được KV nhưng trượt kiểm tra ở chỗ khác (thiếu thông tin gia đình)."""
    chain = await seed_chain(deps["unit_id"])
    school = await seed_school("KV2")
    return await make_profile(
        deps, status="draft", family_info=[], applied_rules=GPA_ONLY,
        offering_admission_config_id=chain["config_id"], academic_history=thpt_history(school),
    )


async def test_ca11_nop_lan_dau_qua_lien_ket_truot_kiem_tra_van_luu_anh_kv(
    client, seed_lead_dependencies
):
    ids = await _draft_missing_family(seed_lead_dependencies)
    token = await make_token(ids["profile_id"], "submit")

    response = await candidate(client, "submit", token, ids["last4"])

    assert response.status_code == 400, response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.status == "draft"
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2"
    assert (await _token_row(token)).confirmed_at is not None, "hành vi cũ: liên kết vẫn bị tính đã dùng"


async def test_ca11_loi_can_bo_truot_kiem_tra_van_luu_anh_kv(
    client, admin_token_headers, seed_lead_dependencies
):
    ids = await _draft_missing_family(seed_lead_dependencies)

    response = await officer_submit(client, admin_token_headers, ids["profile_id"])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "draft", response.text
    profile = await read_profile(ids["profile_id"])
    assert profile.priority_resolution_snapshot["kv_resolved"] == "KV2"


async def test_ca12_nhap_sai_bon_so_cccd_thi_lan_sai_van_duoc_dem(client, seed_lead_dependencies):
    ids = await make_profile(seed_lead_dependencies)
    token = await make_token(ids["profile_id"], "resubmit")
    wrong = "0000" if ids["last4"] != "0000" else "1111"

    response = await candidate(client, "resubmit", token, wrong)

    assert response.status_code == 400, response.text
    row = await _token_row(token)
    assert row.attempt_count == 1
    assert row.confirmed_at is None


async def test_ca12_nhap_sai_toi_nguong_thi_khoa_ghi_vet_va_goi_bao_sau_khi_luu(
    client, seed_lead_dependencies, monkeypatch
):
    from app.services import notification_dispatcher
    from app.services.admission_confirmation_cooldown import HARD_LOCK_THRESHOLD

    ids = await make_profile(seed_lead_dependencies)
    token = await make_token(ids["profile_id"], "resubmit")
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.AdmissionConfirmationToken)
                .where(models.AdmissionConfirmationToken.token == token)
                .values(attempt_count=HARD_LOCK_THRESHOLD - 1)
            )
    locked_when_called = []

    async def _fake_dispatch(**kwargs):
        async def _after_commit():
            locked_when_called.append((await _token_row(token)).locked_at is not None)

        return None, _after_commit

    monkeypatch.setattr(notification_dispatcher, "dispatch", _fake_dispatch)
    wrong = "0000" if ids["last4"] != "0000" else "1111"

    response = await candidate(client, "resubmit", token, wrong)

    assert response.status_code == 400, response.text
    row = await _token_row(token)
    assert (row.attempt_count, row.lock_count) == (HARD_LOCK_THRESHOLD, 1)
    assert row.locked_at is not None and row.confirmed_at is None
    assert locked_when_called == [True], "lời báo phải chạy đúng một lần, SAU khi khoá đã lưu"
    async with AsyncSessionLocal() as s:
        audit = await s.execute(
            select(models.EntityAuditLog).where(
                models.EntityAuditLog.entity_type == "AdmissionConfirmationToken",
                models.EntityAuditLog.entity_id == row.id,
                models.EntityAuditLog.action == "confirmation_hard_locked",
            )
        )
        assert len(list(audit.scalars().all())) == 1


async def test_ca16_dang_doi_nganh_ma_nganh_thieu_trinh_do_thi_thi_sinh_chi_nhan_cau_chung(
    client, seed_lead_dependencies, monkeypatch
):
    """Bước kiểm điều kiện của khối đổi ngành chạy TRƯỚC bước tính KV: lỗi cấu hình không được lọt câu kỹ thuật ra ngoài."""
    rebuild_documents(monkeypatch)
    ids = await seed_major_change(
        seed_lead_dependencies, status="revision_requested",
        priority_resolution_snapshot=old_snapshot("KV1"),
    )
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                update(models.MajorProgram)
                .where(models.MajorProgram.id == seed_lead_dependencies["major_program_id"])
                .values(degree_level_id=None)
            )
    token = await make_token(ids["profile_id"], "resubmit")
    before = await _state(ids, token)

    response = await candidate(client, "resubmit", token, ids["last4"])

    assert response.status_code == 400, response.text
    assert response.json() == {
        "detail": CANDIDATE_MESSAGE,
        "error_code": "BUSINESS_RULE_VIOLATION",
    }
    assert await _state(ids, token) == before
