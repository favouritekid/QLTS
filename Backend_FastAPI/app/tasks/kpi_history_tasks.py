# app/tasks/kpi_history_tasks.py
"""Kiểm sổ người phụ trách mỗi đêm.

Tác vụ chỉ được mở khoảng ngừng ghi, không bao giờ đóng: đóng là việc của ``scripts/reconcile_lead_officer_history.py``. Sổ có lỗi thì
tác vụ ghi khoảng, ``commit``, rồi KẾT THÚC BẰNG LỖI, để Celery ghi nhận lượt ấy hỏng; đêm nào chưa đối soát thì đêm ấy vẫn hỏng.
"""
import logging

from sqlalchemy.exc import DBAPIError

from ..celery_app import celery_app
from ..services import kpi_history_service
from .utils import run_async_task, task_db_session

log = logging.getLogger(__name__)

TASK_NAME = "check_lead_officer_history_task"


class LeadOfficerHistoryUnhealthy(RuntimeError):
    """Sổ người phụ trách không đáng tin kể từ một mốc nào đó; phải đối soát."""


# Chỉ chạy lại khi lỗi do CSDL (chờ khoá quá giờ, mất kết nối). Sổ có lỗi thì chạy lại cũng vẫn lỗi.
@celery_app.task(name=TASK_NAME, bind=True, autoretry_for=(DBAPIError,), max_retries=2, default_retry_delay=300)
def check_lead_officer_history_task(self):
    async def _check():
        async with task_db_session() as db:
            result = await kpi_history_service.run_nightly_check(db)
            await db.commit()
        if not result.ok:
            raise LeadOfficerHistoryUnhealthy(
                f"Sổ người phụ trách cần đối soát: {result.reason}, {result.lead_count} em lệch. "
                "Chạy scripts/reconcile_lead_officer_history.py."
            )
        return {"status": "ok"}

    return run_async_task(_check, TASK_NAME, log)
