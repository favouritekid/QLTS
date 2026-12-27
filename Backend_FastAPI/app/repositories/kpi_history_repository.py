# app/repositories/kpi_history_repository.py
"""Đọc / ghi sổ người phụ trách (``lead_officer_history``), hàng điều khiển và các khoảng ngừng ghi.

Thứ tự khoá chung cho MỌI đường ghi vào ba bảng này: (1) :func:`lock_history_control`, đứng trước mọi câu đọc; (2) :func:`lock_leads` nếu
sắp chụp lại, nó khoá mọi bảng còn phải đụng tới TRƯỚC ``lead``; (3) hỏi sổ có lỗi không rồi mới ghi theo câu trả lời ấy. Câu trả lời có
trước (2) chỉ dùng để biết có việc hay không. Đi ngược thứ tự thì hai lượt chạy chồng nhau khoá chéo, hoặc cùng đọc bản cũ rồi cùng ghi.
"""
from datetime import datetime, timedelta
from typing import List, NamedTuple, Optional, Sequence

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.kpi_history import KpiHistoryControl, KpiHistoryGap, LeadOfficerHistory
from app.models.kpi_history_ddl import FUNCTION_BODY, TRIGGER_DEFINITION, TRIGGER_MARK_SQL, TRIGGER_NAME
from app.utils.exceptions import BusinessRuleViolation

#: Chờ khoá quá ngần này thì lượt ấy hỏng và báo đỏ, không bỏ qua.
LOCK_TIMEOUT = "10s"
#: Bảng mà :func:`list_leads_paid_between` đọc khi đối soát đang giữ ``lead``.
PAYMENT_TABLES = ("payment_transaction", "payment", "fee", "admission_profile")


async def lock_history_control(db: AsyncSession) -> KpiHistoryControl:
    """Khoá hàng điều khiển tới hết giao dịch và trả về hàng ấy, đọc SAU khi có khoá.

    Gọi TRƯỚC mọi câu đọc và mọi câu ghi khác. Ném :class:`BusinessRuleViolation` khi không có hàng nào (chạy tiếp là chạy không có
    khoá) hoặc khi giao dịch không ở mức ``READ COMMITTED`` (câu đọc sau khoá sẽ thấy ảnh chụp cũ). Chờ quá :data:`LOCK_TIMEOUT` thì
    lỗi của CSDL đi thẳng ra ngoài.
    """
    # SET LOCAL không chụp ảnh dữ liệu, nên câu khoá vẫn là câu đọc đầu tiên của giao dịch.
    await db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    row = (
        await db.execute(
            select(KpiHistoryControl, func.current_setting("transaction_isolation"))
            .with_for_update(of=KpiHistoryControl)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise BusinessRuleViolation(
            "Bảng kpi_history_control không có hàng nào: sổ người phụ trách chưa được khởi tạo, hoặc hàng điều khiển đã bị xoá."
        )
    control, isolation = row
    if isolation != "read committed":
        raise BusinessRuleViolation(
            f"Đường ghi sổ người phụ trách phải chạy ở mức READ COMMITTED, giao dịch này đang ở mức {isolation}."
        )
    return control


async def lock_leads(db: AsyncSession, *, still_to_read: Sequence[str] = ()) -> None:
    """Chặn mọi lượt ghi em và mọi lượt GIỮ em (``SELECT … FOR UPDATE / SHARE``) tới hết giao dịch; vẫn đọc được.

    Gọi SAU :func:`lock_history_control`, TRƯỚC câu đầu tiên chèn vào sổ. Mức ``EXCLUSIVE`` chứ không nhẹ hơn: chèn vào sổ là khoá
    ngoại đòi ``FOR KEY SHARE`` trên từng em, nên một lượt lưu đã giữ em bằng ``FOR UPDATE`` rồi mới xin ghi sẽ chờ ta trong lúc ta chờ
    nó. ``SHARE ROW EXCLUSIVE`` không đụng ``FOR UPDATE`` nên để lọt đúng vòng chờ ấy.

    ``lead`` khoá SAU CÙNG: lượt đang giữ trọn một bảng con để phục hồi rồi sẽ chờ ``lead`` (khoá ngoại của từng dòng nạp lại), nên ta không
    được vừa giữ ``lead`` vừa chờ bảng con ấy. Hai bảng của sổ khoá ở đúng mức mà câu chèn cần, mức trigger vẫn dùng nên không chặn ai lưu
    em. ``still_to_read``: bảng khác mà giao dịch này CHƯA đọc nhưng sẽ đọc khi đang giữ ``lead``.

    Thứ tự này không che được chiều ngược: ai đã chạm một em (hoặc giữ ``lead``) rồi MỚI đòi ``ACCESS EXCLUSIVE`` trên một bảng con. Chỉ lệnh
    sửa lược đồ hay ``TRUNCATE`` gõ tay làm thế; PostgreSQL huỷ một bên và bên ấy hoàn tác trọn.
    """
    await db.execute(text("LOCK TABLE lead_officer_history, kpi_history_gap IN ROW EXCLUSIVE MODE"))
    if still_to_read:
        await db.execute(text(f"LOCK TABLE {', '.join(still_to_read)} IN ACCESS SHARE MODE"))
    await db.execute(text("LOCK TABLE lead IN EXCLUSIVE MODE"))


async def clock_now(db: AsyncSession) -> datetime:
    """Giờ thật lúc gọi, theo đồng hồ của CSDL: cùng đồng hồ với ``effective_at`` mà trigger ghi."""
    return (await db.execute(select(func.clock_timestamp()))).scalar_one()


async def next_snapshot_time(db: AsyncSession, now: datetime) -> datetime:
    """Giờ cho lượt chụp lại: ``now``, nhưng luôn SAU mọi dòng đã có. Nơi gọi đang giữ :func:`lock_leads`.

    Chuỗi xếp theo giờ. Đồng hồ máy chủ vừa bị chỉnh lùi mà lấy thẳng ``now`` thì dòng chụp nằm trước lần giao nó phải khép lại, và đêm sau
    lại đỏ.
    """
    newest = (await db.execute(select(func.max(LeadOfficerHistory.effective_at)))).scalar_one()
    return now if newest is None else max(now, newest + timedelta(microseconds=1))


async def read_trigger_mark(db: AsyncSession) -> Optional[str]:
    """Dấu hiệu bộ ghi lúc này; ``None`` khi không có trigger."""
    return (await db.execute(text(TRIGGER_MARK_SQL))).scalar_one_or_none()


# Dòng cuối của mỗi em phải khớp em lúc này. Em không có dòng nào cũng là lệch.
_LEAD_MISMATCH_SQL = text(
    """
    SELECT count(*)
      FROM lead l
      LEFT JOIN LATERAL (
          SELECT h.id, h.officer_id, h.unit_id
            FROM lead_officer_history h
           WHERE h.lead_id = l.id
           ORDER BY h.effective_at DESC, h.id DESC
           LIMIT 1
      ) last_row ON true
     WHERE last_row.id IS NULL
        OR last_row.officer_id IS DISTINCT FROM l.assigned_officer_id
        OR last_row.unit_id IS DISTINCT FROM l.unit_id
    """
)

# ``prev_*`` của mỗi dòng trigger phải bằng dòng ngay trước nó, tính từ dòng chụp gần nhất của em: chỗ đứt cũ hơn đã có khoảng ngừng ghi
# giữ lại. "Gần nhất" tính theo GIỜ như thứ tự của chuỗi, không theo mã dòng: dòng chụp T0 nạp lại từ bản sao lưu mang mã lớn hơn các dòng
# trigger đã có, lấy theo mã thì chúng bị bỏ qua hết. Dòng trigger đứng đầu chuỗi mà mang đơn vị cũ là dòng cập nhật đã mất dòng đứng trước.
# Em có mặt ở T0 mà chuỗi mở đầu bằng dòng trigger là em đã bị xoá cứng rồi nạp lại: xoá em là xoá luôn dòng chụp, và em trông như vừa tạo.
_BROKEN_CHAIN_SQL = text(
    """
    WITH last_snapshot AS (
        SELECT DISTINCT ON (lead_id) lead_id, effective_at, id FROM lead_officer_history WHERE source = 'snapshot'
         ORDER BY lead_id, effective_at DESC, id DESC
    ), chain AS (
        SELECT h.lead_id, h.source, h.prev_officer_id, h.prev_unit_id,
               lag(h.id) OVER w AS before_id,
               lag(h.officer_id) OVER w AS before_officer_id,
               lag(h.unit_id) OVER w AS before_unit_id
          FROM lead_officer_history h
          LEFT JOIN last_snapshot s ON s.lead_id = h.lead_id
         WHERE h.source IN ('trigger', 'snapshot') AND (s.id IS NULL OR (h.effective_at, h.id) >= (s.effective_at, s.id))
        WINDOW w AS (PARTITION BY h.lead_id ORDER BY h.effective_at, h.id)
    )
    SELECT count(DISTINCT lead_id)
      FROM chain
     WHERE source = 'trigger'
       AND CASE WHEN before_id IS NULL
                THEN prev_unit_id IS NOT NULL OR lead_id IN (SELECT unnest(c.t0_lead_ids) FROM kpi_history_control c)
                ELSE prev_officer_id IS DISTINCT FROM before_officer_id OR prev_unit_id IS DISTINCT FROM before_unit_id END
    """
)


async def count_leads_not_matching_last_row(db: AsyncSession) -> int:
    return (await db.execute(_LEAD_MISMATCH_SQL)).scalar_one()


async def count_leads_with_broken_chain(db: AsyncSession) -> int:
    return (await db.execute(_BROKEN_CHAIN_SQL)).scalar_one()


async def find_writer_faults(db: AsyncSession) -> List[str]:
    """Bộ ghi khác bản đã duyệt ở chỗ nào: trống là đúng nguyên bản. Đối soát đòi điều này trước khi nhận dấu hiệu mới."""
    row = (
        await db.execute(
            text(
                """
                SELECT CAST(t.tgenabled AS text) AS enabled,
                       replace(pg_get_triggerdef(t.oid), quote_ident(current_schema()) || '.', '') AS definition,
                       l.lanname AS language, CAST(p.provolatile AS text) AS volatility, p.prosecdef AS security_definer,
                       p.proconfig AS config, p.prosrc AS body
                  FROM pg_trigger t
                  JOIN pg_proc p ON p.oid = t.tgfoid
                  JOIN pg_language l ON l.oid = p.prolang
                 WHERE t.tgrelid = to_regclass('lead') AND t.tgname = :name
                """
            ),
            {"name": TRIGGER_NAME},
        )
    ).one_or_none()
    if row is None:
        return ["không có trigger trên bảng lead"]
    checks = (
        (row.enabled == "A", "trigger không ở mức luôn bật (ENABLE ALWAYS)"),
        (row.definition == TRIGGER_DEFINITION, "trigger khác định nghĩa"),
        (
            (row.language, row.volatility, row.security_definer, row.config, row.body)
            == ("plpgsql", "v", False, None, FUNCTION_BODY),
            "hàm ghi sổ khác định nghĩa",
        ),
    )
    return [fault for passed, fault in checks if not passed]


async def get_open_gap(db: AsyncSession) -> Optional[KpiHistoryGap]:
    return (
        await db.execute(
            select(KpiHistoryGap)
            .where(KpiHistoryGap.to_at.is_(None))
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def insert_open_gap(db: AsyncSession, *, from_at: datetime, detected_at: datetime, reason: str) -> KpiHistoryGap:
    gap = KpiHistoryGap(from_at=from_at, detected_at=detected_at, reason=reason)
    db.add(gap)
    await db.flush()
    return gap


async def count_leads(db: AsyncSession) -> int:
    """Số dòng mà :func:`insert_snapshot_of_every_lead` sẽ ghi."""
    return (await db.execute(text("SELECT count(*) FROM lead"))).scalar_one()


async def insert_snapshot_of_every_lead(db: AsyncSession, at: datetime) -> int:
    """Một dòng cho MỖI em theo ``lead`` lúc này, kể cả em trống người và em đã xoá mềm. Nơi gọi đang giữ :func:`lock_leads`."""
    result = await db.execute(
        text(
            "INSERT INTO lead_officer_history (lead_id, officer_id, unit_id, effective_at, txid, source) "
            "SELECT l.id, l.assigned_officer_id, l.unit_id, :at, txid_current(), 'snapshot' FROM lead l ORDER BY l.id"
        ),
        {"at": at},
    )
    return result.rowcount


class AssignmentInGap(NamedTuple):
    history_id: int
    lead_id: int
    officer_id: int
    effective_at: datetime


async def list_leads_paid_between(db: AsyncSession, from_at: datetime, to_at: datetime) -> List[int]:
    """Em có phiếu thu học phí kỳ 1 còn hiệu lực mà NGÀY nộp (giờ Việt Nam) chạm khoảng này. So theo ngày vì phiếu thu hầu như không
    có giờ thật."""
    rows = await db.execute(
        text(
            """
            SELECT DISTINCT ap.lead_id
              FROM payment_transaction t
              JOIN payment p ON p.id = t.payment_id
              JOIN fee f ON f.id = t.fee_id
              JOIN admission_profile ap ON ap.id = f.admission_profile_id
              CROSS JOIN LATERAL (SELECT CAST(p.payment_date AT TIME ZONE 'Asia/Ho_Chi_Minh' AS date) AS paid_on) d
             WHERE f.fee_type = 'tuition' AND f.semester_no = 1 AND t.transaction_type = 'payment'
               AND NOT EXISTS (
                    SELECT 1 FROM payment_transaction r WHERE r.payment_id = t.payment_id AND r.transaction_type = 'reversal'
               )
               AND CAST(d.paid_on AS timestamp) AT TIME ZONE 'Asia/Ho_Chi_Minh' < :to_at
               AND CAST(d.paid_on + 1 AS timestamp) AT TIME ZONE 'Asia/Ho_Chi_Minh' > :from_at
             ORDER BY ap.lead_id
            """
        ),
        {"from_at": from_at, "to_at": to_at},
    )
    return list(rows.scalars())


async def list_assignments_between(db: AsyncSession, from_at: datetime, to_at: datetime) -> List[AssignmentInGap]:
    """Các lần giao mà bộ ghi CÓ ghi trong khoảng (đổi sang một người khác). Lần giao bộ ghi bỏ sót thì không nằm ở đây."""
    rows = await db.execute(
        text(
            """
            SELECT id, lead_id, officer_id, effective_at
              FROM lead_officer_history
             WHERE source = 'trigger' AND officer_id IS NOT NULL AND officer_id IS DISTINCT FROM prev_officer_id
               AND effective_at >= :from_at AND effective_at < :to_at
             ORDER BY effective_at, id
            """
        ),
        {"from_at": from_at, "to_at": to_at},
    )
    return [AssignmentInGap(*row) for row in rows]
