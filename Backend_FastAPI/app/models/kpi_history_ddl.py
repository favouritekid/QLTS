# app/models/kpi_history_ddl.py
"""Bộ ghi của sổ ``lead_officer_history``: một hàm, một trigger trên ``lead``, và dấu hiệu nhận ra bộ ghi đã bị đụng.

* Trigger chạy SAU khi chèn em hoặc sau câu cập nhật có nhắc tới người phụ trách / đơn vị, và chỉ ghi khi một trong hai thật sự đổi.
* ``ENABLE ALWAYS``: vẫn ghi khi phiên đặt ``session_replication_role = 'replica'``. Để mức thường thì mọi câu sửa tay kiểu ấy đổi
  người mà không để lại dấu.
* Thân hàm chỉ có một câu ``INSERT``, không đọc bảng khác: lưu một em không phải chờ khoá của sổ.
* :data:`TRIGGER_MARK_SQL`: tắt, bật, thay thân hàm, xoá rồi tạo lại đều đổi ``xmin`` hoặc ``oid``; bật lại đúng như cũ cũng không về
  được dấu cũ. Đọc được bằng quyền thường.

Bản cho ``create_all()``. Bản thật: migration ``kpihist20261227`` chép nguyên từng câu.
"""
from sqlalchemy import DDL, event

from .base import Base

TRIGGER_NAME = "trg_lead_officer_history"

SQL_FN_WRITE = """
CREATE OR REPLACE FUNCTION lead_officer_history_write()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.assigned_officer_id IS NOT DISTINCT FROM OLD.assigned_officer_id
       AND NEW.unit_id IS NOT DISTINCT FROM OLD.unit_id THEN
        RETURN NULL;
    END IF;
    INSERT INTO public.lead_officer_history
        (lead_id, officer_id, unit_id, prev_officer_id, prev_unit_id, effective_at, txid, source)
    VALUES (
        NEW.id, NEW.assigned_officer_id, NEW.unit_id,
        CASE WHEN TG_OP = 'UPDATE' THEN OLD.assigned_officer_id END,
        CASE WHEN TG_OP = 'UPDATE' THEN OLD.unit_id END,
        clock_timestamp(), txid_current(), 'trigger'
    );
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""

SQL_TRIGGER = """
CREATE TRIGGER trg_lead_officer_history
AFTER INSERT OR UPDATE OF assigned_officer_id, unit_id ON lead
FOR EACH ROW EXECUTE FUNCTION lead_officer_history_write()
"""

SQL_ENABLE_ALWAYS = "ALTER TABLE lead ENABLE ALWAYS TRIGGER trg_lead_officer_history"

#: NGUYÊN VĂN migration ``kpihist20261227``. Thứ tự: hàm, trigger, mức luôn bật.
STATEMENTS = (SQL_FN_WRITE, SQL_TRIGGER, SQL_ENABLE_ALWAYS)

#: Một chuỗi cho cả trigger lẫn hàm; không thấy trigger thì không có hàng nào.
TRIGGER_MARK_SQL = """SELECT concat_ws('|', t.tgenabled, t.oid, t.xmin, p.oid, p.xmin)
      FROM pg_trigger t
      JOIN pg_proc p ON p.oid = t.tgfoid
     WHERE t.tgrelid = to_regclass('lead') AND t.tgname = 'trg_lead_officer_history'"""

#: Chữ ``pg_get_triggerdef`` in ra cho :data:`SQL_TRIGGER`, đã bỏ tên lược đồ.
TRIGGER_DEFINITION = (
    "CREATE TRIGGER trg_lead_officer_history AFTER INSERT OR UPDATE OF assigned_officer_id, unit_id ON lead "
    "FOR EACH ROW EXECUTE FUNCTION lead_officer_history_write()"
)
#: Thân hàm đúng từng ký tự, để so với ``pg_proc.prosrc``.
FUNCTION_BODY = SQL_FN_WRITE.split("$$")[1]


def _register():
    """``CREATE TRIGGER`` chạy lại được nhờ đúng helper của ``duplicate_guard_ddl``. Thay trigger thì mức bật về mức thường, nên câu
    ``ENABLE ALWAYS`` phải đứng sau, ở mọi lượt."""
    from app.models.finance.duplicate_guard_ddl import _lam_chay_lai_duoc

    for statement in STATEMENTS:
        event.listen(
            Base.metadata, "after_create", DDL(_lam_chay_lai_duoc(statement)).execute_if(dialect="postgresql")
        )


_register()
