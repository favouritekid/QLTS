"""Lead GIẢ cho kịch bản chặng 1 (lịch hẹn, lý do từ chối, số điện thoại): xoá hết lead của bản chạy thử rồi gieo lại."""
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
from app.services.lead_cache_service import update_lead_cache  # noqa: E402

VN = ZoneInfo("Asia/Ho_Chi_Minh")


async def main():
    async with AsyncSessionLocal() as db:
        officer = (await db.execute(select(models.User).where(models.User.username == "ui_canbo1"))).scalars().one()
        await db.execute(text("TRUNCATE lead RESTART IDENTITY CASCADE"))
        stages = dict((await db.execute(text("SELECT id, stage_id FROM consultation_status"))).all())
        now = datetime.now(timezone.utc)

        def at(days, hour, minute=0):
            return (now.astimezone(VN) + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)

        # (khoá, tên, trạng thái, [(cách đây ngày, kết quả, giờ hẹn, lý do)])
        spec = [
            ("dat_hen", "Trịnh Thử Đặt Hẹn", "sts03", [(2, "sts03", None, None)]),
            ("co_hen", "Quách Thử Đang Có Hẹn", "sts05", [(1, "sts05", at(2, 9), None)]),
            ("hen_chong", "La Thử Hẹn Chồng", "sts05", [(3, "sts05", at(6, 10), None), (1, "sts01", at(4, 14), None)]),
            ("da_noi", "Hà Thử Đã Nói Chuyện", "sts06", [(3, "sts05", at(6, 10), None), (1, "sts06", None, None)]),
            ("tu_choi", "Kiều Thử Từ Chối", "sts03", [(1, "sts03", None, None)]),
            ("tu_choi_cu", "Tống Thử Từ Chối Cũ", "sts04", [(0.05, "sts04", None, None)]),
            ("sap_toi", "Hứa Thử Sắp Tới Giờ", "sts05", [(1, "sts05", at(1, 8), None)]),
            ("giu_bi_huy", "Doãn Thử Giữ Hẹn", "sts05", [(1, "sts05", at(2, 10), None)]),
            ("doi_bi_huy", "Tạ Thử Dời Hẹn", "sts05", [(1, "sts05", at(3, 10), None)]),
        ]
        out = {}
        for i, (key, name, status, history) in enumerate(spec, 1):
            first = now - timedelta(days=9)
            lead = models.Lead(full_name=name, phone=f"09001100{i:02d}", phone2="0911223344" if key == "co_hen" else None,
                               source="website", status="assigned", assignment_status="assigned", unit_id=officer.unit_id,
                               assigned_officer_id=officer.id, assigned_at=first, created_at=first, lead_score=50,
                               consultation_status_id=status, pipeline_stage_id=stages[status])
            db.add(lead)
            await db.flush()
            for days, st, scheduled, reason in history:
                moment = now - timedelta(days=days)
                db.add(models.Consultation(lead_id=lead.id, officer_id=officer.id, method="phone", consultation_status_id=st,
                                           consultation_date=moment, created_at=moment, scheduled_at=scheduled,
                                           loss_reason_code=reason, notes=f"Ghi chú giả của {key}"))
                await db.flush()
            await update_lead_cache(db, lead.id, lead)
            out[key] = {"id": lead.id, "name": name, "phone": lead.phone}
        await db.commit()
        print("JSON:" + json.dumps(out, ensure_ascii=False))


asyncio.run(main())
