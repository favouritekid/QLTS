"""Dữ liệu GIẢ cho bản bấm thử. `--users`: đơn vị + hai cán bộ (trước khi backend chạy, để Casbin nạp được).
`--leads`: xoá hết lead rồi gieo lại (mỗi cỡ màn một lần, giờ hẹn tính theo lúc gieo)."""
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, "/tmp/app")
os.chdir("/tmp/app")

from sqlalchemy import select, text  # noqa: E402

from app import models  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.security import get_password_hash  # noqa: E402
from app.services.lead_cache_service import update_lead_cache  # noqa: E402

OFFICERS = (("ui_canbo1", "Cán Bộ Thử Một"), ("ui_canbo2", "Cán Bộ Thử Hai"))


async def users(db):
    if (await db.execute(select(models.User).where(models.User.username == OFFICERS[0][0]))).scalars().first():
        return
    unit = models.OrganizationUnit(name="Đơn vị thử giao diện", type="department", is_active=True)
    db.add(unit)
    await db.flush()
    now = datetime.now(timezone.utc)
    for username, name in OFFICERS:
        u = models.User(username=username, email=f"{username}@example.com", full_name=name, role="officer",
                        password_hash=get_password_hash(os.environ["UI_PASSWORD"]), unit_id=unit.id, status="active")
        db.add(u)
        await db.flush()
        a = models.UserUnitAssignment(user_id=u.id, unit_id=unit.id, role="officer", start_date=now, is_active=True,
                                      created_at=now, updated_at=now)
        db.add(a)
        await db.flush()
        u.current_assignment_id = a.id
        await db.execute(text("INSERT INTO casbin_rule (ptype, v0, v1) VALUES ('g', :u, 'role:officer')"), {"u": f"user:{u.id}"})
    await db.commit()


async def leads(db):
    await db.execute(text("TRUNCATE lead RESTART IDENTITY CASCADE"))
    # Cấu hình gốc không có trạng thái từ chối BẮT BUỘC lý do nào mà cán bộ tự chọn được ở khâu tư vấn: thêm một trạng thái giả.
    await db.execute(text("""INSERT INTO consultation_status (id, code, name, stage_id, color_code, outcome_type, is_final,
        status_type, selectable_mode, is_universal, updates_pipeline, counts_for_funnel, phase, display_order)
        VALUES ('uithu', 'UI_THU_REFUSE', 'Từ chối hẳn (thử)', 'stg02', '#991B1B', 'negative', true, 'transition', 'user',
        false, true, true, 'consultation', 36) ON CONFLICT (id) DO NOTHING"""))
    await db.execute(text("""INSERT INTO allowed_transitions (from_status_id, to_status_id, trigger_type, required_phase, is_active, created_at, updated_at)
        SELECT 'sts03', 'uithu', 'user', 'consultation', true, NOW(), NOW()
        WHERE NOT EXISTS (SELECT 1 FROM allowed_transitions WHERE from_status_id='sts03' AND to_status_id='uithu')"""))
    officers = {u.username: u for u in (await db.execute(
        select(models.User).where(models.User.username.in_([o[0] for o in OFFICERS])))).scalars()}
    stages = dict((await db.execute(text("SELECT id, stage_id FROM consultation_status"))).all())
    now = datetime.now(timezone.utc)
    vn = now.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    later = min(vn + timedelta(hours=2), vn.replace(hour=23, minute=55, second=0, microsecond=0))
    later = later.replace(second=0, microsecond=0)
    d = lambda days=0, **kw: now - timedelta(days=days, **kw)
    due = d(minutes=5).replace(second=0, microsecond=0)
    # (khoá, tên, điểm, trạng thái, tạo cách đây (ngày), [(cách đây ngày, phương thức, trạng thái, giờ hẹn)])
    spec = [
        ("due_now", "Trần Thử Hẹn Vừa Tới", 55, "sts05", 9, [(1, "phone", "sts05", due)]),
        ("late3", "Lê Thử Trễ Ba Ngày", 80, "sts05", 9, [(5, "phone", "sts05", d(3))]),
        ("late1", "Phạm Thử Trễ Một Ngày", 40, "sts05", 9, [(2, "zalo", "sts05", d(1))]),
        ("today", "Võ Thử Hẹn Chiều Nay", 65, "sts05", 9, [(1, "phone", "sts05", later)]),
        ("new2", "Đặng Thử Mới Chờ Lâu", 30, "sts00", 2, []),
        ("new1", "Nguyễn Hoàng Thử Mới Tên Rất Dài Để Đo Tràn Ngang", 90, "sts00", 1, []),
        ("old10", "Bùi Thử Lâu Chưa Gọi", 20, "sts02", 30,
         [(20, "phone", "sts02", None), (15, "system", "sts02", None), (10, "zalo", "sts02", None)]),
        ("mid5", "Đỗ Thử Đang Quan Tâm", 45, "sts03", 12, [(5, "phone", "sts03", None)]),
        ("hot1", "Hồ Thử Điểm Cao", 85, "sts03", 8, [(1, "phone", "sts03", None)]),
        ("refused", "Ngô Thử Đã Từ Chối", 75, "sts04", 20, [(12, "phone", "sts04", None)]),
        ("admit", "Dương Thử Khâu Hồ Sơ", 95, "sts07", 40, [(2, "phone", "sts07", None)]),
        ("fee", "Lý Thử Khâu Học Phí", 88, "sts14", 50, [(3, "phone", "sts14", None)]),
        ("extra", "Mai Thử Hồ Sơ Phụ", 50, "sts07", 40, [(4, "zalo", "sts07", None)]),
        ("other1", "Cao Thử Của Cán Bộ Hai", 70, "sts00", 3, []),
        ("other2", "Tạ Thử Của Cán Bộ Hai", 60, "sts03", 6, [(2, "zalo", "sts03", None)]),
    ]
    out = {}
    for i, (key, name, score, status, age, history) in enumerate(spec, 1):
        officer = officers["ui_canbo2" if key.startswith("other") else "ui_canbo1"]
        lead = models.Lead(full_name=name, phone=f"09000000{i:02d}", source="website", status="assigned",
                           assignment_status="assigned", unit_id=officer.unit_id, assigned_officer_id=officer.id,
                           assigned_at=d(age), created_at=d(age), lead_score=score,
                           consultation_status_id=status, pipeline_stage_id=stages[status])
        db.add(lead)
        await db.flush()
        for days, method, st, scheduled in history:
            db.add(models.Consultation(lead_id=lead.id, officer_id=officer.id, method=method, consultation_status_id=st,
                                       consultation_date=d(days), created_at=now if key == "old10" else d(days),
                                       scheduled_at=scheduled, notes=f"Ghi chú giả {method} của {key}"))
        await db.flush()
        await update_lead_cache(db, lead.id, lead)
        out[key] = {"id": lead.id, "name": name, "phone": lead.phone}
    await db.commit()
    hhmm = lambda t: t.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M")
    print("JSON:" + json.dumps({"leads": out, "due": hhmm(due), "later": hhmm(later),
                                "dueIsToday": due.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).date() == vn.date()}, ensure_ascii=False))


async def main():
    async with AsyncSessionLocal() as db:
        await (users(db) if "--users" in sys.argv else leads(db))


asyncio.run(main())
