# app/repositories/kpi_history_backfill_repository.py
"""Câu đọc / ghi của lượt NẠP lịch sử người phụ trách TRƯỚC T0 vào ``lead_officer_history``.

Mọi thứ đọc ở đây là trạng thái TẠI T0, nên nạp sớm hay muộn ra y hệt:

* người, đơn vị hiện hành lấy ở dòng chụp T0 (``SNAPSHOT_SQL``), KHÔNG đọc ``lead``;
* ``assignment_log``, ``lead_status_history``, ``consultation``, ``entity_audit_log`` cắt ``< :t0``,
  mỗi nguồn MỘT chỗ trong câu;
* vai người gọi đọc ở ``user_unit_assignment`` đúng lúc gọi, KHÔNG đọc ``"user".role``;
* dấu cộng tác viên, mốc sửa cộng tác viên, dấu lô AppSheet nhận từ ``kpi_history_control``
  (``:suspect``, ``:ctv_edit``, ``:lot``), KHÔNG tính lại;
* em có ở T0 mà nay không còn dòng chụp T0 (xoá cứng rồi nạp lại) thì không biết được nữa:
  :data:`MISSING_SNAPSHOT_SQL` nêu tên, lượt nạp dừng.

Lớp này chỉ đọc / ghi; khoá, quyết định và hậu điều kiện thuộc service.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SYSTEM_CONSULTATION_METHOD
from app.models.kpi_history import (
    SOURCE_APPSHEET_IMPORT,
    SOURCE_BACKFILL,
    SOURCE_BACKFILL_UNKNOWN,
    LeadOfficerHistory,
)

#: Các nguồn do lượt nạp ghi. ``trigger`` và ``snapshot`` là của bộ ghi, lượt nạp không đụng.
LOADED_SOURCES = (SOURCE_BACKFILL, SOURCE_APPSHEET_IMPORT, SOURCE_BACKFILL_UNKNOWN)

#: Dòng chụp T0, mỗi em một dòng: migration ghi với ``effective_at`` đúng bằng T0. Các lượt chụp
#: của đối soát về sau mang giờ khác nên không lọt; em tạo sau T0 không có dòng chụp T0.
SNAPSHOT_SQL = """
select lead_id, officer_id ng, unit_id dv
  from lead_officer_history
 where source = 'snapshot' and effective_at = cast(:t0 as timestamptz)
"""

#: Em có mặt ở T0, nay vẫn còn, mà không còn dòng chụp T0. Hỏi danh sách chốt ở T0 chứ không hỏi tập dòng
#: chụp: em vắng ở đó thì mọi câu dựa vào dòng chụp đều bỏ qua em mà không báo gì.
MISSING_SNAPSHOT_SQL = """
select l.id from lead l
 where l.id = any(cast(:t0_lead_ids as integer[]))
   and not exists(select 1 from lead_officer_history h where h.lead_id=l.id and h.source='snapshot' and h.effective_at=cast(:t0 as timestamptz))
 order by l.id
"""

#: Lý do một đoạn giao trước T0 KHÔNG được tin: tên lý do -> câu in cho người chạy.
DISTRUST_REASONS = {
    "r_unreadable": "dòng giao hàng loạt đọc không ra",
    "r_next_unreadable": "dòng giao kế tiếp đọc không ra",
    "r_prev_mismatch": "dòng giao kế tiếp ghi người cũ khác người của đoạn",
    "r_no_unit": "không xác định được đơn vị của đoạn",
    "r_collaborator": "chưa loại trừ được đường chuyển ngầm qua cộng tác viên",
    "r_no_end_trace": "không có vết của đúng người ấy ở cuối đoạn",
    "r_status_old": "lịch sử trạng thái ghi người cũ là người khác",
    "r_status_new": "lịch sử trạng thái ghi người mới là người khác",
    "r_other_call": "người khác ghi cuộc tư vấn trong đoạn",
    "r_stitch": "dòng nạp cuối lệch dòng chụp T0",
}

#: Chuỗi giao trước T0 kèm bằng chứng từng đoạn. id âm = dòng của ``entity_audit_log`` (giao hàng
#: loạt từ danh sách hồ sơ, đường này không ghi ``assignment_log``), id dương = ``assignment_log``.
#: Vai người gọi theo sổ phân công đúng lúc gọi; không có dòng phân công thì vẫn là vết người khác.
#: ``prior_activity`` = trong đoạn, người phụ trách có ghi cuộc tư vấn thật (chỉ để in số, không
#: đổi kết luận). ``\\:`` là dấu hai chấm thật của biểu thức chính quy, không phải tham số.
HISTORY_SQL = (
    """
with gl as not materialized (select id, lead_id, officer_id, method, reason, timestamp luc from assignment_log where timestamp<:t0/*GL*/),
 ts as not materialized (select lead_id, changed_at luc, old_assigned_officer_id cu, new_assigned_officer_id moi from lead_status_history where changed_at<:t0/*TS*/),
 tv as not materialized (select c.lead_id, c.created_at luc, c.officer_id ng from consultation c where c.method is distinct from '"""
    + SYSTEM_CONSULTATION_METHOD
    + """' and c.created_at<:t0/*TV*/
   and not exists(select 1 from user_unit_assignment p where p.user_id=c.officer_id and p.role='admin' and p.start_date<=c.created_at and (p.end_date is null or p.end_date>c.created_at))),
 ga as not materialized (select -e.id id, e.entity_id lead_id, e.created_at luc, case when e.changes#>>'{assigned_officer_id,new}' ~ '^\\d+$' then (e.changes#>>'{assigned_officer_id,new}')::int end moi, case when e.changes#>>'{assigned_officer_id,old}' ~ '^\\d+$' then (e.changes#>>'{assigned_officer_id,old}')::int end cu,
   coalesce(jsonb_typeof(e.changes#>'{assigned_officer_id,new}')<>'number' or jsonb_typeof(e.changes#>'{assigned_officer_id,old}') not in ('number','null'), true) hong from entity_audit_log e where e.entity_type='Lead' and e.action='assigned' and e.created_at<:t0/*GA*/),
 chup as ("""
    + SNAPSHOT_SQL
    + """),
 nghi as (select unnest(cast(:suspect as integer[])) lead_id),
 doan as (
 select g.id, g.lead_id, g.luc, g.kt, g.ng, g.dv, g.chup, g.dv_chup, g.ctv, g.co_the_ngam,
   coalesce(g.hong, false) r_unreadable,
   coalesce(g.hong_sau, false) r_next_unreadable,
   not coalesce((not co_cu_sau or cu_sau is not distinct from ng), false) r_prev_mismatch,
   not coalesce(dv is not null, false) r_no_unit,
   ng is not null and coalesce(ctv and co_the_ngam, false) r_collaborator,
   ng is not null and not coalesce(((kt is null and chup=ng) or exists(select 1 from ts h where h.lead_id=g.lead_id and h.luc between g.kt-interval '5 seconds' and g.kt+interval '5 seconds' and h.cu=g.ng) or ng_sau=ng or (co_cu_sau and cu_sau=ng)), false) r_no_end_trace,
   ng is not null and exists(select 1 from ts h where h.lead_id=g.lead_id and h.luc>g.luc+interval '3 seconds' and (g.kt is null or h.luc<=g.kt+interval '5 seconds') and h.cu<>g.ng) r_status_old,
   ng is not null and exists(select 1 from ts h where h.lead_id=g.lead_id and h.luc>g.luc+interval '3 seconds' and (g.kt is null or h.luc<g.kt-interval '3 seconds') and h.moi<>g.ng) r_status_new,
   ng is not null and exists(select 1 from tv where tv.lead_id=g.lead_id and tv.luc>g.luc+interval '3 seconds' and (g.kt is null or tv.luc<g.kt-interval '3 seconds') and tv.ng<>g.ng) r_other_call,
   exists(select 1 from tv where tv.lead_id=g.lead_id and tv.luc>=g.luc and (g.kt is null or tv.luc<g.kt) and tv.ng=g.ng) own_call
 from (select z.*, coalesce(z.luc <= cast(:ctv_edit as timestamptz) + interval '5 minutes', false) co_the_ngam,
     -- đơn vị của đoạn: đơn vị CŨ ở lần đổi đơn vị đầu tiên sau đoạn; không có lần nào thì đơn vị ở dòng chụp; đổi giữa đoạn hoặc đọc không ra thì trống
     case when dd.id is null then z.dv_chup when dd.luc<coalesce(z.kt,'infinity') then null else dd.dv_cu end dv
   from (select a.id, a.lead_id, a.luc, a.ng, lead(a.luc) over w kt, lead(a.ng) over w ng_sau, s.ng chup, s.dv dv_chup,
       a.hong, coalesce(lead(a.hong) over w,false) hong_sau, coalesce(lead(a.co_cu) over w,false) co_cu_sau, lead(a.cu) over w cu_sau, exists(select 1 from nghi n where n.lead_id=a.lead_id) ctv
     from (select id, lead_id, luc, case when method in ('officer_reassign','system_auto_reassign') then null else officer_id end ng, null::int cu, false co_cu, false hong from gl where method in ('automatic','manual','manual_reassignment','officer_reassign','system_auto_reassign')
       union all select id, lead_id, luc, moi, cu, true, hong from ga) a
       join chup s on s.lead_id=a.lead_id window w as (partition by a.lead_id order by a.luc,a.id)) z
   left join lateral (select d.id, d.luc, substring(d.reason from 'Unit (?\\:synced|changed from) #(\\d+)')::int dv_cu from gl d where d.lead_id=z.lead_id and d.luc>z.luc and d.method in ('offering_change_unit_synced','system_auto_reassign') order by d.luc, d.id limit 1) dd on true) g),
 noi as (select d.*, d.kt is null and (d.ng is distinct from d.chup or d.dv is distinct from d.dv_chup) r_stitch from doan d)
select n.id, n.lead_id, n.luc, n.kt, n.ng, n.dv, n.chup, n.dv_chup, n.ctv, n.co_the_ngam, n.own_call,
   """
    + ", ".join(f"n.{name}" for name in DISTRUST_REASONS)
    + """,
   not ("""
    + " or ".join(f"n.{name}" for name in DISTRUST_REASONS)
    + """) tin
  from noi n
 order by n.lead_id, n.luc, n.id
"""
)

#: Chốt đúng TỪNG em của lô AppSheet. Một dòng ``dung`` là DỪNG, không ghi gì; dòng ``bao`` chỉ in
#: ra (em nhập thường chưa có dòng giao, không được mang nhãn AppSheet).
APPSHEET_CHECK_SQL = (
    """
with ds as (select unnest(cast(:ids as integer[])) lead_id),
 lo as (select unnest(cast(:lot as integer[])) lead_id),
 co_giao as (select lead_id from assignment_log where timestamp<:t0 union select entity_id from entity_audit_log where entity_type='Lead' and action='assigned' and created_at<:t0),
 chup as ("""
    + SNAPSHOT_SQL
    + """),
 nhap as (select l.id lead_id from lead l where l.created_via='import' and not exists(select 1 from co_giao g where g.lead_id=l.id) and exists(select 1 from chup s where s.lead_id=l.id))
select 'dung' muc, 'trong danh sách nhưng không phải em nhập chưa có dòng giao' ly_do, lead_id from ds where lead_id not in (select lead_id from nhap)
union all select 'dung', 'trong danh sách nhưng thiếu dấu lô', lead_id from ds where lead_id not in (select lead_id from lo)
union all select 'dung', 'có dấu lô, là em nhập, mà ngoài danh sách', lead_id from nhap where lead_id in (select lead_id from lo) and lead_id not in (select lead_id from ds)
union all select 'bao', 'em nhập thường chưa có dòng giao, không gắn nhãn', lead_id from nhap where lead_id not in (select lead_id from lo) and lead_id not in (select lead_id from ds)
"""
)

#: Số em theo từng dấu cộng tác viên, CHỈ để in: xét trên các em đã chốt ở T0, không đổi kết quả nạp.
MARK_COUNTS_SQL = """
with l as (select l.* from lead l where l.id = any(cast(:suspect as integer[]))),
 v as (select e.* from entity_audit_log e where e.entity_type='Lead' and e.created_at<:t0 and e.entity_id in (select id from l))
select 'đang gắn cộng tác viên' dau, count(*) so from l where referrer_id is not null
union all select 'nguồn đang là giới thiệu', count(*) from l where source='referral'
union all select 'có đơn nhận em', count(distinct k.lead_id) from lead_claim k where k.created_at<:t0 and k.lead_id in (select id from l)
union all select 'vết sửa ô cộng tác viên', count(distinct entity_id) from v where coalesce(changes#>>'{referrer_id,old}', changes#>>'{referrer_id,new}') is not null
union all select 'vết sửa nguồn từ / tới giới thiệu', count(distinct entity_id) from v where 'referral' in (changes#>>'{source,old}', changes#>>'{source,new}')
union all select 'vết sửa đọc không ra', count(distinct entity_id) from v where action='updated' and coalesce(jsonb_typeof(changes),'null')<>'object'
"""

#: Em chưa có dòng giao nào: mỗi em một dòng nhãn, đặt ở lúc tạo em (luôn trước T0).
UNASSIGNED_SQL = (
    "with chup as ("
    + SNAPSHOT_SQL
    + """)
select s.lead_id, s.dv, least(l.created_at, cast(:t0 as timestamptz) - interval '1 second') luc
  from chup s join lead l on l.id = s.lead_id
 where not (s.lead_id = any(cast(:chained as integer[])))
 order by s.lead_id
"""
)

#: Hậu điều kiện, đọc lại từ bảng trong cùng giao dịch. Mỗi cột đếm số chỗ SAI.
POSTCONDITION_SQL = (
    """
with chup as ("""
    + SNAPSHOT_SQL
    + """),
 nap as (select * from lead_officer_history where source in ('backfill','appsheet_import','backfill_unknown')),
 cuoi as (select distinct on (lead_id) lead_id, officer_id, unit_id, is_trusted from nap order by lead_id, effective_at desc, case when source_row_key like 'entity_audit_log:%' then -split_part(source_row_key, chr(58), 2)::bigint else split_part(source_row_key, chr(58), 2)::bigint end desc)
select
  (select count(*) from nap where effective_at >= cast(:t0 as timestamptz)) dong_tu_t0,
  (select count(*) from chup s where not exists(select 1 from nap n where n.lead_id=s.lead_id)) em_thieu_dong,
  (select count(*) from cuoi c join chup s on s.lead_id=c.lead_id where c.is_trusted and (c.officer_id is distinct from s.ng or c.unit_id is distinct from s.dv)) lech_dong_chup,
  (select count(*) from nap where source<>'backfill' and (is_trusted or officer_id is not null)) nhan_sai,
  (select count(*) from (select lead_id from nap where source='appsheet_import' except select unnest(cast(:ids as integer[]))) x)
   + (select count(*) from (select unnest(cast(:ids as integer[])) except select lead_id from nap where source='appsheet_import') y) lech_appsheet
"""
)


async def current_database(db: AsyncSession) -> str:
    return (await db.execute(text("select current_database()"))).scalar_one()


#: Mọi cột mà lượt nạp ghi.
LOADED_COLUMNS = (
    "source_row_key", "source", "lead_id", "officer_id", "unit_id", "prev_officer_id", "prev_unit_id",
    "effective_at", "txid", "is_trusted",
)


async def fetch_loaded_rows(db: AsyncSession) -> list[dict[str, Any]]:
    """Các dòng nạp đang nằm trong sổ, cùng dạng với dòng đưa vào :func:`insert_rows`."""
    result = await db.execute(
        select(*(getattr(LeadOfficerHistory, name) for name in LOADED_COLUMNS)).where(
            LeadOfficerHistory.source.in_(LOADED_SOURCES)
        )
    )
    return [dict(row) for row in result.mappings()]


async def fetch_history(
    db: AsyncSession, *, t0: datetime, ctv_edit: Optional[datetime], suspect: Sequence[int]
) -> list[Any]:
    result = await db.execute(
        text(HISTORY_SQL), {"t0": t0, "ctv_edit": ctv_edit, "suspect": list(suspect)}
    )
    return list(result.mappings().all())


async def list_leads_missing_t0_snapshot(
    db: AsyncSession, *, t0: datetime, t0_lead_ids: Sequence[int]
) -> list[int]:
    result = await db.execute(text(MISSING_SNAPSHOT_SQL), {"t0": t0, "t0_lead_ids": list(t0_lead_ids)})
    return list(result.scalars())


async def check_appsheet_list(
    db: AsyncSession, *, t0: datetime, lead_ids: Iterable[int], lot: Sequence[int]
) -> list[Any]:
    result = await db.execute(
        text(APPSHEET_CHECK_SQL), {"t0": t0, "ids": sorted(lead_ids), "lot": list(lot)}
    )
    return list(result.mappings().all())


async def fetch_mark_counts(db: AsyncSession, *, t0: datetime, suspect: Sequence[int]) -> dict[str, int]:
    result = await db.execute(text(MARK_COUNTS_SQL), {"t0": t0, "suspect": list(suspect)})
    return {row.dau: row.so for row in result.all()}


async def fetch_unassigned_leads(db: AsyncSession, *, t0: datetime, chained: Sequence[int]) -> list[Any]:
    result = await db.execute(text(UNASSIGNED_SQL), {"t0": t0, "chained": list(chained)})
    return list(result.mappings().all())


async def insert_rows(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    if rows:
        await db.execute(insert(LeadOfficerHistory), rows)


async def postconditions(db: AsyncSession, *, t0: datetime, lead_ids: Iterable[int]) -> dict[str, int]:
    result = await db.execute(text(POSTCONDITION_SQL), {"t0": t0, "ids": sorted(lead_ids)})
    return dict(result.mappings().one())
