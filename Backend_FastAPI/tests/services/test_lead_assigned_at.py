# tests/services/test_lead_assigned_at.py
"""Ngày giao lead đổi khi và chỉ khi người phụ trách đổi.

Thời gian phản hồi của cán bộ và nhóm "lead mới" của thẻ việc ưu tiên đều tính từ
``lead.assigned_at``. Mỗi đường đổi người phụ trách một ca chạy qua đúng hàm nghiệp vụ;
đường tạo hồ sơ nằm ở ``test_phase3_create_profile_inherits_multi_nv.py``. Khoá tĩnh ở
cuối tệp bắt đường mới mọc thêm.
"""
import ast
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

import app as app_package
from app import models
from app.database import AsyncSessionLocal
from app.repositories.lead_repository import LeadRepository
from app.schemas.collaborator import CollaboratorUpdate, LeadClaimCreate, LeadClaimData
from app.services import admission_service, collaborator_service, lead_service
from app.services.status_helper import StatusHelper

OLD = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)
RECENT = timedelta(minutes=5)


def _is_recent(value) -> bool:
    return value is not None and abs(datetime.now(timezone.utc) - value) < RECENT


@pytest.fixture
def lead_at_old_date(db, seeded_lead):
    """Lead của ``officer_user``, giao từ lâu."""
    async def _make(**extra) -> models.Lead:
        seeded_lead.assigned_at = OLD
        for key, value in extra.items():
            setattr(seeded_lead, key, value)
        await db.flush()
        return seeded_lead
    return _make


@pytest.mark.parametrize("truoc, sau, ngay", [
    (7, 8, "moi"), (None, 8, "moi"), (7, None, "trong"), (7, 7, "cu"), (None, None, "cu"),
])
def test_ngay_giao_theo_nguoi_phu_trach(truoc, sau, ngay):
    lead = models.Lead(assigned_officer_id=truoc, assigned_at=OLD)

    StatusHelper.set_assigned_officer(lead, sau)

    assert lead.assigned_officer_id == sau
    if ngay == "moi":
        assert _is_recent(lead.assigned_at)
    else:
        assert lead.assigned_at == (OLD if ngay == "cu" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("dung_nguoi_dang_giu", [False, True])
async def test_giao_tay(
    db, lead_at_old_date, officer_user, officer_user_2, admin_user, dung_nguoi_dang_giu
):
    lead = await lead_at_old_date()
    officer = officer_user if dung_nguoi_dang_giu else officer_user_2

    await lead_service.assign_lead_manually(db, lead.id, officer.id, admin_user)
    await db.flush()
    await db.refresh(lead)

    assert lead.assigned_officer_id == officer.id
    if dung_nguoi_dang_giu:
        assert lead.assigned_at == OLD
    else:
        assert _is_recent(lead.assigned_at)


@pytest.mark.asyncio
async def test_giao_tay_dung_luc_nguoi_khac_vua_chuyen_lead(
    db, lead_at_old_date, officer_user, officer_user_2, admin_user
):
    """Lệnh giao tay cho B đứng đợi khoá trong lúc lead vừa được chuyển sang chính B.
    Xét trên bản đọc từ trước khoá thì đó là "đổi người": ngày giao chạy lại, và phiên
    bản ghi đè trùng số với lượt vừa xong."""
    lead = await lead_at_old_date()
    await db.commit()
    await db.refresh(lead)
    phien_ban, vua_chuyen = lead.version, OLD + timedelta(days=1)

    async with AsyncSessionLocal() as chuyen, AsyncSessionLocal() as giao:
        # Cổng quyền của lệnh giao tay nạp lead khi người phụ trách còn là A.
        cu = await lead_service.get_lead_by_id_shallow(giao, lead.id)
        assert cu.assigned_officer_id == officer_user.id
        dang_giu = await LeadRepository(chuyen).get_by_id_for_update(lead.id)
        dang_giu.assigned_officer_id = officer_user_2.id
        dang_giu.assigned_at = vua_chuyen
        dang_giu.version += 1
        await chuyen.flush()

        luot = asyncio.create_task(
            lead_service.assign_lead_manually(giao, lead.id, officer_user_2.id, admin_user)
        )
        for _ in range(100):
            if await chuyen.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("lệnh giao tay phải đứng đợi khoá")
        await chuyen.commit()
        await luot
        await giao.commit()

    await db.refresh(lead)
    assert lead.assigned_officer_id == officer_user_2.id
    assert lead.assigned_at == vua_chuyen
    assert lead.version == phien_ban + 2


@pytest.mark.asyncio
@pytest.mark.parametrize("nguoi_truoc", ["nguoi_khac", "khong_ai", "van_nguoi_ay"])
async def test_hoan_tac_trang_thai(
    db, lead_at_old_date, officer_user, officer_user_2, admin_user,
    seeded_dependencies, nguoi_truoc,
):
    """Hoàn tác từ người này về người khác cũng là giao cho người khác."""
    lead = await lead_at_old_date()
    previous_id = {
        "nguoi_khac": officer_user_2.id, "khong_ai": None, "van_nguoi_ay": officer_user.id,
    }[nguoi_truoc]
    db.add(models.LeadStatusHistory(
        lead_id=lead.id, changed_by_user_id=admin_user.id,
        old_status="contacted", new_status=lead.status,
        old_consultation_status_id=lead.consultation_status_id,
        new_consultation_status_id=lead.consultation_status_id,
        old_pipeline_stage_id=lead.pipeline_stage_id,
        new_pipeline_stage_id=lead.pipeline_stage_id,
        old_assigned_officer_id=previous_id, new_assigned_officer_id=officer_user.id,
    ))
    await db.flush()

    await lead_service.revert_last_status(db, lead.id, admin_user, reason="thử")
    await db.flush()
    await db.refresh(lead)

    assert lead.status == "contacted"
    assert lead.assigned_officer_id == previous_id
    if nguoi_truoc == "nguoi_khac":
        assert _is_recent(lead.assigned_at)
    else:
        assert lead.assigned_at == (OLD if nguoi_truoc == "van_nguoi_ay" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("dung_nguoi_dang_giu", [False, True])
async def test_giao_ho_so_theo_lo(
    db, lead_at_old_date, officer_user, officer_user_2, admin_user, dung_nguoi_dang_giu
):
    lead = await lead_at_old_date()
    officer = officer_user if dung_nguoi_dang_giu else officer_user_2
    profile = models.AdmissionProfile(
        lead_id=lead.id, status="submitted", citizen_id="012345000001",
        academic_year=2026, version=1, applied_rules={},
    )
    db.add(profile)
    await db.flush()

    result = await admission_service.bulk_assign(db, [profile.id], officer.id, admin_user)
    assert result["success_count"] == 1, result
    await db.refresh(lead)

    assert lead.assigned_officer_id == officer.id
    if dung_nguoi_dang_giu:
        assert lead.assigned_at == OLD
    else:
        assert _is_recent(lead.assigned_at)


@pytest.mark.asyncio
async def test_doi_nguoi_quan_ly_cong_tac_vien(
    db, active_collaborator, officer_user, officer_user_2, referred_leads
):
    """Câu ``UPDATE`` hàng loạt: lead được chuyển đổi cả ngày giao lẫn phiên bản, lead
    không thuộc diện chuyển giữ nguyên cả hai."""
    versions = {}
    for lead in referred_leads:
        lead.assigned_at = OLD
    await db.commit()
    for lead in referred_leads:
        await db.refresh(lead)
        versions[lead.id] = lead.version

    await collaborator_service.update_collaborator(
        db, active_collaborator, CollaboratorUpdate(managed_by_officer_id=officer_user_2.id)
    )
    await db.commit()

    moved = []
    for lead in referred_leads:
        await db.refresh(lead)
        moved.append(lead.assigned_officer_id == officer_user_2.id)
        if moved[-1]:
            assert _is_recent(lead.assigned_at)
            assert lead.version == versions[lead.id] + 1
        else:
            assert lead.assigned_officer_id == officer_user.id
            assert lead.assigned_at == OLD
            assert lead.version == versions[lead.id]
    assert True in moved and False in moved


@pytest.mark.asyncio
@pytest.mark.parametrize("co_can_bo_quan_ly", [True, False])
async def test_cong_tac_vien_gui_lead_moi(
    db, active_collaborator, independent_collaborator, officer_user, co_can_bo_quan_ly
):
    collaborator = active_collaborator if co_can_bo_quan_ly else independent_collaborator
    (lead, _claim), _ = await collaborator_service.submit_lead_claim(
        db, collaborator,
        LeadClaimCreate(lead_data=LeadClaimData(full_name="Lead thử", phone="0988100777")),
    )
    await db.flush()
    await db.refresh(lead)

    if co_can_bo_quan_ly:
        assert lead.assigned_officer_id == officer_user.id
        assert _is_recent(lead.assigned_at)
    else:
        assert lead.assigned_officer_id is None
        assert lead.assigned_at is None


# =============================================================================
# KHOÁ TĨNH
# =============================================================================

#: Hàm được gán thẳng ``assigned_officer_id``: mỗi hàm tự đặt ngày giao ngay cạnh đó.
#: Thêm một dòng ở đây là khẳng định đã kiểm điều ấy; đường mới thì gọi hàm chung.
DIRECT_WRITERS = {
    ("services/status_helper.py", "set_assigned_officer"),
    ("services/assignment_service.py", "automatically_assign_lead"),
    ("services/lead_service.py", "create_lead"),
    ("services/lead_service.py", "update_lead"),
    ("services/lead_service.py", "process_officer_action"),
}


def _written_columns(call: ast.Call) -> set:
    """Tên cột mà một lời gọi ``Lead(…)`` / ``.values(…)`` ghi, kể cả dạng từ điển."""
    columns = {keyword.arg for keyword in call.keywords}
    for argument in call.args:
        for key in argument.keys if isinstance(argument, ast.Dict) else ():
            columns.add(getattr(key, "attr", getattr(key, "value", None)))
    return columns


def _scan(source: str, path: str) -> tuple:
    """(hàm gán thẳng, lời gọi thiếu ngày giao) trong một tệp mã."""
    writers, missing = set(), []

    def _visit(node, function):
        for child in ast.iter_child_nodes(node):
            name = function
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if (
                isinstance(child, ast.Attribute)
                and child.attr == "assigned_officer_id"
                and isinstance(child.ctx, ast.Store)
                # ``self``: bộ lọc danh sách lead, không phải bản ghi lead.
                and not (isinstance(child.value, ast.Name) and child.value.id == "self")
            ):
                writers.add((path, name))
            if isinstance(child, ast.Call):
                called = getattr(child.func, "attr", getattr(child.func, "id", None))
                columns = _written_columns(child)
                if (
                    called in {"Lead", "values"}
                    and "assigned_officer_id" in columns
                    and "assigned_at" not in columns
                ):
                    missing.append((path, name, child.lineno))
                if called == "setattr" and any(
                    getattr(argument, "value", None) == "assigned_officer_id"
                    for argument in child.args[1:2]
                ):
                    writers.add((path, name))
            _visit(child, name)

    _visit(ast.parse(source), None)
    return writers, missing


def test_moi_duong_doi_nguoi_phu_trach_deu_dat_ngay_giao():
    root = Path(app_package.__file__).parent
    writers, missing = set(), []
    for path in root.rglob("*.py"):
        found = _scan(path.read_text(encoding="utf-8"), path.relative_to(root).as_posix())
        writers |= found[0]
        missing += found[1]

    assert writers == DIRECT_WRITERS, (
        "đường đổi người phụ trách mới phải gọi StatusHelper.set_assigned_officer"
    )
    assert missing == [], "ghi người phụ trách mà không ghi assigned_at"


@pytest.mark.parametrize("source, bat_duoc", [
    ("def f(lead):\n    lead.assigned_officer_id = 1", True),
    ("def f(p):\n    p.lead.assigned_officer_id = 1", True),
    ("def f():\n    return models.Lead(assigned_officer_id=1)", True),
    ("def f():\n    return update(Lead).values(assigned_officer_id=1)", True),
    ("def f(lead):\n    setattr(lead, 'assigned_officer_id', 1)", True),
    ("def f():\n    return update(Lead).values({Lead.assigned_officer_id: 1})", True),
    ("def f():\n    return update(Lead).values({'assigned_officer_id': 1})", True),
    ("def f():\n    return update(Lead).values({Lead.assigned_officer_id: 1, Lead.assigned_at: x})", False),
    ("def f(lead):\n    setattr(lead, 'assigned_at', 1)", False),
    ("def f():\n    return models.Lead(assigned_officer_id=1, assigned_at=x)", False),
    ("def f(lead):\n    return lead.assigned_officer_id == 1", False),
])
def test_khoa_tinh_nhan_ra_tung_dang_viet(source, bat_duoc):
    assert any(_scan(source, "x.py")) is bat_duoc
