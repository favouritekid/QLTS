"""Dữ liệu GIẢ cho lượt bấm thử bốn chỗ sửa của đợt sau, trên máy GitHub dùng một lần.

`--users`: một quản trị, một cán bộ (chạy TRƯỚC khi máy chủ lên, để quyền của họ được nạp).
`--data` : hai tỉnh, bốn hồ sơ nháp, hai phương án trả góp. In một dòng `JSON:` chứa mã các hàng vừa gieo.
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal

if os.environ.get("APP_ENV") != "development" or "@127.0.0.1:5432/qlts_dev" not in os.environ.get("DATABASE_URL", ""):
    sys.exit("chỉ gieo vào cơ sở dữ liệu tạm của lượt bấm thử")

sys.path.insert(0, "/tmp/app")
os.chdir("/tmp/app")

from sqlalchemy import select, text  # noqa: E402

from app import models  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.administrative_node import AdministrativeLevel, AdministrativeNode  # noqa: E402
from app.models.finance import InstallmentPlan  # noqa: E402
from app.security import get_password_hash  # noqa: E402

YEAR = 2026
ACCOUNTS = (("ui_quantri", "Quản Trị Thử", "admin"), ("ui_canbo1", "Cán Bộ Thử Một", "officer"))


async def users(db):
    unit = models.OrganizationUnit(name="Đơn vị thử giao diện", type="department", is_active=True)
    db.add(unit)
    await db.flush()
    now = datetime.now(timezone.utc)
    for username, name, role in ACCOUNTS:
        user = models.User(username=username, email=f"{username}@example.com", full_name=name, role=role,
                           password_hash=get_password_hash(os.environ["UI_PASSWORD"]), unit_id=unit.id, status="active")
        db.add(user)
        await db.flush()
        assignment = models.UserUnitAssignment(user_id=user.id, unit_id=unit.id, role=role, start_date=now, is_active=True,
                                               created_at=now, updated_at=now)
        db.add(assignment)
        await db.flush()
        user.current_assignment_id = assignment.id
        await db.execute(text("INSERT INTO casbin_rule (ptype, v0, v1) VALUES ('g', :u, :r)"),
                         {"u": f"user:{user.id}", "r": f"role:{role}"})
    await db.commit()


async def data(db):
    from tests.fixtures.builders import ensure_submittable_ward, seed_submittable_offering_config, submittable_profile_fields
    from tests.fixtures.cascade import seed_area_rates

    await ensure_submittable_ward()
    officer = (await db.execute(select(models.User).where(models.User.username == "ui_canbo1"))).scalars().one()
    for code, name in (("99", "Tỉnh Test KV"), ("98", "Tỉnh Thử Hai")):
        db.add(AdministrativeNode(code=code, name=name, level=AdministrativeLevel.PROVINCE, path=code, province_code=code,
                                  valid_from=date(2025, 7, 1), valid_to=None, is_active=True))
    await seed_area_rates(db, academic_year=YEAR, rates={"KV1": Decimal("0.75"), "KV3": Decimal("0.00")})

    college = await seed_submittable_offering_config(db, officer.unit_id, YEAR)
    basic = await seed_submittable_offering_config(db, officer.unit_id, YEAR)
    level = (await db.execute(select(models.ConfigDegreeLevel).where(models.ConfigDegreeLevel.code == "so_cap"))).scalars().first()
    if level is None:
        level = models.ConfigDegreeLevel(code="so_cap", name="Sơ cấp", display_order=4, is_active=True)
        db.add(level)
        await db.flush()
    (await db.get(models.MajorProgram, basic["major_program_id"])).degree_level_id = level.id

    stage = (await db.execute(text("SELECT stage_id FROM consultation_status WHERE id = 'sts07'"))).scalar_one()
    now = datetime.now(timezone.utc)
    # Sơ cấp, không khai trình độ: hồ sơ thật sự không cần trình độ. Ba hồ sơ còn lại đủ trình độ, trường có trong danh mục
    # nhưng năm học nằm ngoài khoảng đã khai khu vực ⇒ máy không tự tính được, phải ấn định tay.
    spec = (("so_cap", "Trịnh Thử Sơ Cấp", True), ("so_cap_2", "Quách Thử Sơ Cấp Hai", True),
            ("doi_xa", "Kiều Thử Đổi Xã", False), ("tinh_hong", "Hứa Thử Tính Hỏng", False))
    out = {"ho_so": {}, "phuong_an": {}}
    for i, (key, name, is_basic) in enumerate(spec, 1):
        lead = models.Lead(full_name=name, phone=f"09002200{i:02d}", source="website", status="assigned",
                           assignment_status="assigned", unit_id=officer.unit_id, assigned_officer_id=officer.id,
                           assigned_at=now, created_at=now, consultation_status_id="sts07", pipeline_stage_id=stage)
        db.add(lead)
        await db.flush()
        fields = submittable_profile_fields(basic if is_basic else college)
        fields["full_name"] = name
        if is_basic:
            fields |= {"cultural_education_level": None, "academic_history": []}
        else:
            fields["academic_history"] = [{**fields["academic_history"][0], "year_from": 2010, "year_to": 2014}]
        profile = models.AdmissionProfile(lead_id=lead.id, citizen_id=f"0990000000{i:02d}", status="draft", academic_year=YEAR,
                                          applied_rules={}, **fields)
        db.add(profile)
        await db.flush()
        out["ho_so"][key] = {"id": profile.id, "ten": name}

    def terms(*percents):
        return [{"installment_no": n, "percent": p, "due_days_offset": 60 * (n - 1)} for n, p in enumerate(percents, 1)]

    in_use = InstallmentPlan(code="DANG_DUNG_THU", name="Đang dùng (thử)", installment_count=2, schedule=terms(33.33, 66.67))
    odd = InstallmentPlan(code="LICH_LE_THU", name="Ba đợt lẻ (thử)", installment_count=3, schedule=terms(33.333, 33.333, 33.334))
    db.add_all([in_use, odd])
    await db.flush()
    db.add(models.Fee(admission_profile_id=out["ho_so"]["tinh_hong"]["id"], installment_plan_id=in_use.id, fee_type="dormitory",
                      academic_year=YEAR, base_amount=Decimal("1000000"), final_amount=Decimal("1000000"), status="invoiced"))
    out["phuong_an"] = {"dang_dung": in_use.id, "lich_le": odd.id}
    await db.commit()
    print("JSON:" + json.dumps(out, ensure_ascii=False))


async def main():
    async with AsyncSessionLocal() as db:
        await (users(db) if "--users" in sys.argv else data(db))


asyncio.run(main())
