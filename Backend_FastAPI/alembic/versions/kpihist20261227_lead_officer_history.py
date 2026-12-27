"""KPI: sổ "lúc ấy ai phụ trách em, em thuộc đơn vị nào" do trigger trên ``lead`` ghi, hàng điều khiển và các khoảng ngừng ghi.

Revision ID: kpihist20261227
Revises: s1list20261223
Create Date: 2026-12-27

CHỈ THÊM: ba bảng, một hàm, một trigger; không đổi dữ liệu nào đang có. MỘT câu ``DO`` làm TẤT CẢ (``env.py`` chạy ``AUTOCOMMIT`` nên chỉ
một câu mới là một giao dịch): hỏng ở bất kỳ bước nào thì không còn gì dở dang, chạy lại được. Câu ``DO`` xong mà tiến trình chết trước
khi Alembic kịp ghi phiên bản thì lần chạy lại so từng đối tượng với :data:`EXPECTED_OBJECTS`: chưa có gì thì cài; đủ và đúng định nghĩa
thì bỏ qua (mốc T0 và các dòng chụp giữ nguyên); thiếu hoặc khác thì dừng, nêu tên cái lệch. Trong câu ấy:

0. ghim đường tìm về lược đồ đang giữ ``lead``, đòi lược đồ ấy là ``public`` (hàm ghi sổ nêu đích danh ``public``), đủ các bảng nền ở
   đúng đó và ``lead.unit_id`` cấm trống; ``lock_timeout`` 10 giây; khoá ba bảng của sổ nếu đã có, rồi các bảng chỉ đọc, rồi mới
   khoá ``lead`` (chặn mọi lượt ghi em và giữ em), xem :data:`LOCK_LEDGER_FIRST` và :data:`UPGRADE_LOCKS`;
1. ba bảng, chỉ mục, hàm, trigger ``ENABLE ALWAYS``: chép NGUYÊN từ ``app/models/kpi_history.py`` và ``kpi_history_ddl.py``
   (``tests/unit/test_kpi_history_ddl_lockin.py`` so chữ, ``tests/integration/test_kpi_history_migration.py`` so lược đồ thật); so lại đủ
   định nghĩa;
2. T0 = giờ lúc ấy; chụp MỘT dòng cho MỖI em (kể cả em đang trống người, em đã xoá mềm);
3. ghi hàng điều khiển: T0, dấu hiệu bộ ghi, mốc sửa cộng tác viên (:data:`REFERRER_EDIT_UNTIL_SQL`), danh sách em chưa loại trừ được là
   từng có cộng tác viên (:data:`REFERRER_SUSPECT_LEADS_SQL`), mã của mọi em, em mang dấu lô AppSheet (:data:`APPSHEET_LOT_SQL`). Bốn cái
   sau tính MỘT lần ở đây vì việc làm sau T0 (sửa cộng tác viên, gắn em, xoá rồi nạp lại em, thêm ghi chú máy cùng mẫu) sẽ làm kết quả nạp
   lịch sử đổi theo;
4. đếm lại: mỗi em đúng một dòng chụp, đúng một hàng điều khiển.

``downgrade``: đòi sổ không có dòng nào do trigger ghi (mất dòng ấy là mất hẳn), trừ khi đặt ``KPI_HISTORY_DOWNGRADE_DROP_DATA_ENABLED=1``
(cờ CHO PHÉP, mặc định tắt, đúng chữ ``1``; đọc ở đúng lượt chạy, không qua cấu hình của phiên CSDL). Lùi ảnh ứng dụng thì GIỮ lược đồ, ``RUN_MIGRATIONS_ON_STARTUP=false``: trigger nằm ở CSDL
nên trong lúc lùi vẫn ghi.

Trigger làm hỏng việc lưu em thì ``ALTER TABLE lead DISABLE TRIGGER trg_lead_officer_history``; bật lại bằng ``ENABLE ALWAYS`` rồi chạy
``scripts/reconcile_lead_officer_history.py``.

Migration sau này đụng trigger hay hàm này: trong cùng một giao dịch khoá hàng ``kpi_history_control`` TRƯỚC, rồi mới thay, rồi đối soát.
"""

import hashlib
import os
from typing import Optional, Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "kpihist20261227"
down_revision: Union[str, None] = "s1list20261223"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
# SQLSTATE riêng: ``env.py`` che chữ lỗi CSDL, chỉ giữ mã.
SQLSTATE_BASE_MISSING = "QLC40"
SQLSTATE_HALF_INSTALLED = "QLC41"
SQLSTATE_INSTALL_MISMATCH = "QLC42"
SQLSTATE_DATA_MISMATCH = "QLC43"
SQLSTATE_DOWNGRADE_DATA_PRESENT = "QLC44"
DOWNGRADE_FLAG = "KPI_HISTORY_DOWNGRADE_DROP_DATA_ENABLED"

#: Bảng CÓ SẴN mà migration gọi bằng tên trần, đúng thứ tự khoá: ``lead`` SAU CÙNG. Các bảng đứng trước chỉ đọc lúc T0: mức nhẹ nhất, chỉ
#: để không ai dời bảng đi giữa chừng. Khoá ``lead`` trước chúng thì lượt đang giữ trọn một bảng con để phục hồi sẽ chờ ``lead`` (khoá ngoại
#: của từng dòng nạp lại) trong lúc ta chờ bảng con ấy. ``lead``: mức ``EXCLUSIVE``, nặng hơn mức ``CREATE TRIGGER`` cần một nấc, vì câu chụp
#: đòi ``FOR KEY SHARE`` trên từng em: lượt lưu đã giữ em bằng ``FOR UPDATE`` mà chưa ghi thì mức nhẹ hơn không chờ nó, rồi hai bên chờ nhau.
UPGRADE_LOCKS = (
    ("collaborator", "ACCESS SHARE"),
    ("lead_claim", "ACCESS SHARE"),
    ("entity_audit_log", "ACCESS SHARE"),
    ("consultation", "ACCESS SHARE"),
    ("lead", "EXCLUSIVE"),
)
#: Gỡ trigger và khoá ngoại đòi khoá đọc của ``lead``: lấy ngay từ đầu để khỏi nâng khoá giữa chừng.
DOWNGRADE_LOCKS = (("lead", "ACCESS EXCLUSIVE"),)
CONTROL_TABLE = "kpi_history_control"
NEW_TABLES = ("lead_officer_history", CONTROL_TABLE, "kpi_history_gap")
NEW_SEQUENCES = ("lead_officer_history_id_seq", "kpi_history_gap_id_seq")
TRIGGER_NAME = "trg_lead_officer_history"
FUNCTION_SIGNATURE = "lead_officer_history_write()"

# ---------------------------------------------------------------------------------------------------------------------
# 1. Bảng, chỉ mục (dạng chữ của ``CreateTable`` / ``CreateIndex``), hàm, trigger. Migration KHÔNG import mã ứng dụng.
# ---------------------------------------------------------------------------------------------------------------------
CREATE_TABLES = (
    """CREATE TABLE lead_officer_history (
	id BIGSERIAL NOT NULL,
	lead_id INTEGER NOT NULL,
	officer_id INTEGER,
	unit_id INTEGER NOT NULL,
	prev_officer_id INTEGER,
	prev_unit_id INTEGER,
	effective_at TIMESTAMP WITH TIME ZONE NOT NULL,
	txid BIGINT,
	source VARCHAR(32) NOT NULL,
	is_trusted BOOLEAN DEFAULT true NOT NULL,
	source_row_key VARCHAR(100),
	PRIMARY KEY (id),
	CONSTRAINT ck_lead_officer_history_source CHECK (source IN ('trigger', 'snapshot', 'backfill', 'appsheet_import', 'backfill_unknown')),
	CONSTRAINT uq_lead_officer_history_source_row_key UNIQUE (source_row_key),
	CONSTRAINT fk_lead_officer_history_lead FOREIGN KEY(lead_id) REFERENCES lead (id) ON DELETE CASCADE
)""",
    """CREATE TABLE kpi_history_control (
	t0 TIMESTAMP WITH TIME ZONE NOT NULL,
	history_loaded_at TIMESTAMP WITH TIME ZONE,
	last_ok_at TIMESTAMP WITH TIME ZONE NOT NULL,
	trigger_mark TEXT NOT NULL,
	referrer_edit_until TIMESTAMP WITH TIME ZONE,
	referrer_suspect_lead_ids INTEGER[] NOT NULL,
	t0_lead_ids INTEGER[] NOT NULL,
	appsheet_lot_lead_ids INTEGER[] NOT NULL
)""",
    """CREATE TABLE kpi_history_gap (
	id SERIAL NOT NULL,
	from_at TIMESTAMP WITH TIME ZONE NOT NULL,
	to_at TIMESTAMP WITH TIME ZONE,
	detected_at TIMESTAMP WITH TIME ZONE NOT NULL,
	reason VARCHAR(50) NOT NULL,
	closed_by VARCHAR(100),
	PRIMARY KEY (id),
	CONSTRAINT ck_kpi_history_gap_closed CHECK ((to_at IS NULL) = (closed_by IS NULL)),
	CONSTRAINT ck_kpi_history_gap_order CHECK (to_at IS NULL OR to_at > from_at)
)""",
)

CREATE_INDEXES = (
    "CREATE INDEX ix_lead_officer_history_lead_effective ON lead_officer_history (lead_id, effective_at DESC, id DESC)",
    "CREATE UNIQUE INDEX uq_kpi_history_control_one_row ON kpi_history_control ((true))",
    "CREATE UNIQUE INDEX uq_kpi_history_gap_open ON kpi_history_gap ((true)) WHERE to_at IS NULL",
)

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

STATEMENTS = (SQL_FN_WRITE, SQL_TRIGGER, SQL_ENABLE_ALWAYS)

# ---------------------------------------------------------------------------------------------------------------------
# 2. Dữ liệu ở T0.
# ---------------------------------------------------------------------------------------------------------------------
TRIGGER_MARK_SQL = """SELECT concat_ws('|', t.tgenabled, t.oid, t.xmin, p.oid, p.xmin)
      FROM pg_trigger t
      JOIN pg_proc p ON p.oid = t.tgfoid
     WHERE t.tgrelid = to_regclass('lead') AND t.tgname = 'trg_lead_officer_history'"""

#: Mốc muộn nhất mà đường chuyển ngầm (đổi người quản lý một cộng tác viên) CÒN CÓ THỂ đã chạy. Mặc định coi mọi cộng tác viên là đã bị
#: sửa vào giờ ``updated_at``. Chỉ bỏ qua một người khi chứng minh được chưa em nào bị chuyển qua người ấy, cần ĐỦ hai điều:
#: (a) giờ tạo và giờ sửa cách nhau dưới 10 phần nghìn giây, tức cùng một câu ``INSERT``: muốn chuyển ngầm phải có thêm hai giao dịch nữa
#: sau khi tạo (gắn em, rồi đổi người quản lý); (b) quanh khoảng ấy, nới 10 giây mỗi đầu, không em nào được tạo, được nhận hay được sửa.
#: Thiếu một điều thì mốc muộn hơn, không bao giờ sớm hơn sự thật.
REFERRER_EDIT_UNTIL_SQL = """SELECT max(c.updated_at)
      FROM collaborator c
     WHERE NOT (
        c.updated_at < c.created_at + interval '10 milliseconds'
        AND NOT EXISTS (
            SELECT 1 FROM lead x
             WHERE x.created_at BETWEEN c.created_at - interval '10 seconds' AND c.updated_at + interval '10 seconds'
        )
        AND NOT EXISTS (
            SELECT 1 FROM lead_claim x
             WHERE x.created_at BETWEEN c.created_at - interval '10 seconds' AND c.updated_at + interval '10 seconds'
        )
        AND NOT EXISTS (
            SELECT 1 FROM entity_audit_log x
             WHERE x.entity_type = 'Lead'
               AND x.created_at BETWEEN c.created_at - interval '10 seconds' AND c.updated_at + interval '10 seconds'
        )
     )"""

#: Em KHÔNG loại trừ được là từng có cộng tác viên, xét đúng lúc T0: đang gắn cộng tác viên; nguồn là giới thiệu; có đơn nhận em; vết sửa
#: ghi ô cộng tác viên; vết sửa ghi ô nguồn từng là giới thiệu (gắn cộng tác viên luôn kéo nguồn về đó, nên bắt được cả lúc ô cộng tác viên
#: chưa ghi vết); vết sửa đọc không ra.
REFERRER_SUSPECT_LEADS_SQL = """SELECT l.id AS lead_id
      FROM lead l
     WHERE l.referrer_id IS NOT NULL
        OR l.source = 'referral'
        OR EXISTS (SELECT 1 FROM lead_claim k WHERE k.lead_id = l.id)
        OR EXISTS (
            SELECT 1 FROM entity_audit_log e
             WHERE e.entity_type = 'Lead' AND e.entity_id = l.id
               AND (
                    coalesce(e.changes #>> '{referrer_id,old}', e.changes #>> '{referrer_id,new}') IS NOT NULL
                    OR 'referral' IN (e.changes #>> '{source,old}', e.changes #>> '{source,new}')
                    OR (e.action = 'updated' AND coalesce(jsonb_typeof(e.changes), 'null') <> 'object')
               )
        )"""

#: Em mang dấu lô của đợt nhập AppSheet: dòng tư vấn do MÁY ghi theo đúng mẫu của công cụ nhập. Chữ khớp hằng của ứng dụng
#: (``tests/unit/test_kpi_history_ddl_lockin.py``).
APPSHEET_LOT_SQL = """SELECT DISTINCT c.lead_id
      FROM consultation c
     WHERE c.method = 'system' AND c.notes LIKE 'Đã trúng tuyển theo QĐ số %KHÔNG duyệt lại%'"""

SNAPSHOT_SQL = """INSERT INTO lead_officer_history (lead_id, officer_id, unit_id, effective_at, txid, source)
    SELECT l.id, l.assigned_officer_id, l.unit_id, v_t0, txid_current(), 'snapshot' FROM lead l ORDER BY l.id"""

INSERT_CONTROL_SQL = f"""INSERT INTO kpi_history_control
        (t0, last_ok_at, trigger_mark, referrer_edit_until, referrer_suspect_lead_ids, t0_lead_ids, appsheet_lot_lead_ids)
    SELECT v_t0, v_t0,
        ({TRIGGER_MARK_SQL}),
        ({REFERRER_EDIT_UNTIL_SQL}),
        coalesce((SELECT array_agg(s.lead_id ORDER BY s.lead_id) FROM ({REFERRER_SUSPECT_LEADS_SQL}) s), ARRAY[]::integer[]),
        coalesce((SELECT array_agg(l.id ORDER BY l.id) FROM lead l), ARRAY[]::integer[]),
        coalesce((SELECT array_agg(s.lead_id ORDER BY s.lead_id) FROM ({APPSHEET_LOT_SQL}) s), ARRAY[]::integer[])"""

T0_DATA = (
    "v_t0 := clock_timestamp()",
    SNAPSHOT_SQL,
    INSERT_CONTROL_SQL,
    f"""IF EXISTS (
            SELECT 1 FROM lead l LEFT JOIN lead_officer_history h ON h.lead_id = l.id GROUP BY l.id HAVING count(h.id) <> 1
       ) THEN
        RAISE EXCEPTION 'kpihist20261227: co em khong co dung mot dong chup - rollback' USING ERRCODE = '{SQLSTATE_DATA_MISMATCH}';
    END IF""",
)
#: Chạy ở cả hai nhánh (vừa cài, đã cài từ trước).
CONTROL_CHECK = f"""IF (SELECT count(*) FROM kpi_history_control) <> 1 THEN
        RAISE EXCEPTION 'kpihist20261227: bang dieu khien khong co dung mot hang' USING ERRCODE = '{SQLSTATE_DATA_MISMATCH}';
    END IF"""


# ---------------------------------------------------------------------------------------------------------------------
# 3. Đã cài chưa: so ĐỊNH NGHĨA từng đối tượng, không chỉ so tên. Trigger ở mức thường, gắn thiếu sự kiện, chỉ mục mất chữ UNIQUE, CHECK
#    nới ra… đều là "có tên mà hàng rào đã mất".
# ---------------------------------------------------------------------------------------------------------------------
def _function_definition(create_sql: str) -> str:
    """``ngôn ngữ|độ biến động|security definer|cấu hình|md5(thân)``, đúng dạng :data:`ACTUAL_OBJECTS` đọc ra."""
    body = create_sql.split("$$")[1]
    return "plpgsql|v|f||%s" % hashlib.md5(body.encode("utf-8"), usedforsecurity=False).hexdigest()


#: ``(loại, tên, định nghĩa)`` đúng chữ PostgreSQL 16 in ra. Lần cài đầu cũng so với bảng này trước khi xong.
EXPECTED_OBJECTS = (
    ("table", "lead_officer_history", "r|p|f"),
    ("table", "kpi_history_control", "r|p|f"),
    ("table", "kpi_history_gap", "r|p|f"),
    ("sequence", "lead_officer_history_id_seq", "bigint|1|1|9223372036854775807|1|f lead_officer_history.id"),
    ("sequence", "kpi_history_gap_id_seq", "integer|1|1|2147483647|1|f kpi_history_gap.id"),
    ("column", "lead_officer_history.id", "bigint NOT NULL DEFAULT nextval('lead_officer_history_id_seq'::regclass)"),
    ("column", "lead_officer_history.lead_id", "integer NOT NULL"),
    ("column", "lead_officer_history.officer_id", "integer"),
    ("column", "lead_officer_history.unit_id", "integer NOT NULL"),
    ("column", "lead_officer_history.prev_officer_id", "integer"),
    ("column", "lead_officer_history.prev_unit_id", "integer"),
    ("column", "lead_officer_history.effective_at", "timestamp with time zone NOT NULL"),
    ("column", "lead_officer_history.txid", "bigint"),
    ("column", "lead_officer_history.source", "character varying(32) NOT NULL"),
    ("column", "lead_officer_history.is_trusted", "boolean NOT NULL DEFAULT true"),
    ("column", "lead_officer_history.source_row_key", "character varying(100)"),
    ("column", "kpi_history_control.t0", "timestamp with time zone NOT NULL"),
    ("column", "kpi_history_control.history_loaded_at", "timestamp with time zone"),
    ("column", "kpi_history_control.last_ok_at", "timestamp with time zone NOT NULL"),
    ("column", "kpi_history_control.trigger_mark", "text NOT NULL"),
    ("column", "kpi_history_control.referrer_edit_until", "timestamp with time zone"),
    ("column", "kpi_history_control.referrer_suspect_lead_ids", "integer[] NOT NULL"),
    ("column", "kpi_history_control.t0_lead_ids", "integer[] NOT NULL"),
    ("column", "kpi_history_control.appsheet_lot_lead_ids", "integer[] NOT NULL"),
    ("column", "kpi_history_gap.id", "integer NOT NULL DEFAULT nextval('kpi_history_gap_id_seq'::regclass)"),
    ("column", "kpi_history_gap.from_at", "timestamp with time zone NOT NULL"),
    ("column", "kpi_history_gap.to_at", "timestamp with time zone"),
    ("column", "kpi_history_gap.detected_at", "timestamp with time zone NOT NULL"),
    ("column", "kpi_history_gap.reason", "character varying(50) NOT NULL"),
    ("column", "kpi_history_gap.closed_by", "character varying(100)"),
    ("constraint", "lead_officer_history_pkey", "PRIMARY KEY (id)"),
    (
        "constraint", "ck_lead_officer_history_source",
        "CHECK (((source)::text = ANY ((ARRAY['trigger'::character varying, 'snapshot'::character varying, 'backfill'::character varying, "
        "'appsheet_import'::character varying, 'backfill_unknown'::character varying])::text[])))",
    ),
    ("constraint", "uq_lead_officer_history_source_row_key", "UNIQUE (source_row_key)"),
    ("constraint", "fk_lead_officer_history_lead", "FOREIGN KEY (lead_id) REFERENCES lead(id) ON DELETE CASCADE"),
    ("constraint", "kpi_history_gap_pkey", "PRIMARY KEY (id)"),
    ("constraint", "ck_kpi_history_gap_closed", "CHECK (((to_at IS NULL) = (closed_by IS NULL)))"),
    ("constraint", "ck_kpi_history_gap_order", "CHECK (((to_at IS NULL) OR (to_at > from_at)))"),
    ("index", "lead_officer_history_pkey", "CREATE UNIQUE INDEX lead_officer_history_pkey ON lead_officer_history USING btree (id)"),
    (
        "index", "uq_lead_officer_history_source_row_key",
        "CREATE UNIQUE INDEX uq_lead_officer_history_source_row_key ON lead_officer_history USING btree (source_row_key)",
    ),
    (
        "index", "ix_lead_officer_history_lead_effective",
        "CREATE INDEX ix_lead_officer_history_lead_effective ON lead_officer_history USING btree (lead_id, effective_at DESC, id DESC)",
    ),
    (
        "index", "uq_kpi_history_control_one_row",
        "CREATE UNIQUE INDEX uq_kpi_history_control_one_row ON kpi_history_control USING btree ((true))",
    ),
    ("index", "kpi_history_gap_pkey", "CREATE UNIQUE INDEX kpi_history_gap_pkey ON kpi_history_gap USING btree (id)"),
    (
        "index", "uq_kpi_history_gap_open",
        "CREATE UNIQUE INDEX uq_kpi_history_gap_open ON kpi_history_gap USING btree ((true)) WHERE (to_at IS NULL)",
    ),
    ("function", FUNCTION_SIGNATURE, _function_definition(SQL_FN_WRITE)),
    (
        "trigger", TRIGGER_NAME,
        "A CREATE TRIGGER trg_lead_officer_history AFTER INSERT OR UPDATE OF assigned_officer_id, unit_id ON lead "
        "FOR EACH ROW EXECUTE FUNCTION lead_officer_history_write()",
    ),
)
INSTALLED_TOTAL = len(EXPECTED_OBJECTS)


def _regclass(name: str) -> str:
    """Viết đủ tên lược đồ đã ghim: tên trần thì một bảng tạm trùng tên trên chính kết nối này bị nhận nhầm."""
    return "to_regclass(quote_ident(current_schema()) || '.%s')" % name


_TABLES = ", ".join(_regclass(name) for name in NEW_TABLES)
_SEQUENCES = ", ".join(_regclass(name) for name in NEW_SEQUENCES)
_FUNCTION = "to_regprocedure(quote_ident(current_schema()) || '.%s')" % FUNCTION_SIGNATURE
#: Đối tượng ĐANG CÓ, cùng dạng với :data:`EXPECTED_OBJECTS`. Trên ``lead`` chỉ xem trigger của sổ này; dòng trigger mang chữ mức bật đứng
#: đầu, nên trigger tắt hay ở mức thường không bao giờ khớp. Thứ không còn hiệu lực mang thêm đuôi (``INVALID``, ``DISABLED``,
#: ``SHADOWED``).
ACTUAL_OBJECTS = f"""SELECT 'table'::text AS kind, r.relname::text AS name,
           concat_ws('|', r.relkind, r.relpersistence, r.relrowsecurity) AS definition
      FROM pg_class r
     WHERE r.oid IN ({_TABLES})
    UNION ALL
    SELECT 'sequence', r.relname::text,
           concat_ws('|', q.seqtypid::regtype, q.seqstart, q.seqincrement, q.seqmax, q.seqcache, q.seqcycle)
           || coalesce((
               SELECT ' ' || o.relname || '.' || a.attname
                 FROM pg_depend d
                 JOIN pg_class o ON o.oid = d.refobjid
                 JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
                WHERE d.classid = 'pg_class'::regclass AND d.objid = r.oid AND d.deptype = 'a'
                  AND d.refclassid = 'pg_class'::regclass
           ), '')
      FROM pg_class r
      LEFT JOIN pg_sequence q ON q.seqrelid = r.oid
     WHERE r.oid IN ({_SEQUENCES})
    UNION ALL
    SELECT 'column', r.relname || '.' || a.attname,
           format_type(a.atttypid, a.atttypmod)
           || CASE WHEN a.attcollation = y.typcollation THEN '' ELSE ' COLLATE ' || a.attcollation::regcollation::text END
           || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END
           || CASE WHEN a.attidentity = '' THEN '' ELSE ' IDENTITY' END
           || coalesce(CASE WHEN a.attgenerated = '' THEN ' DEFAULT ' ELSE ' GENERATED ' END || pg_get_expr(d.adbin, d.adrelid), '')
      FROM pg_attribute a
      JOIN pg_class r ON r.oid = a.attrelid
      JOIN pg_type y ON y.oid = a.atttypid
      LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
     WHERE a.attrelid IN ({_TABLES}) AND a.attnum > 0 AND NOT a.attisdropped
    UNION ALL
    SELECT 'constraint', k.conname::text,
           pg_get_constraintdef(k.oid) || CASE WHEN EXISTS (
               SELECT 1 FROM pg_trigger t WHERE t.tgconstraint = k.oid AND t.tgenabled NOT IN ('O', 'A')
           ) THEN ' DISABLED' ELSE '' END
      FROM pg_constraint k
     WHERE k.conrelid IN ({_TABLES})
    UNION ALL
    SELECT 'index', r.relname::text,
           replace(pg_get_indexdef(i.indexrelid), quote_ident(current_schema()) || '.', '')
           || CASE WHEN i.indisvalid AND i.indisready THEN '' ELSE ' INVALID' END
      FROM pg_index i
      JOIN pg_class r ON r.oid = i.indexrelid
     WHERE i.indrelid IN ({_TABLES})
    UNION ALL
    SELECT 'function', p.proname || '()',
           concat_ws('|', l.lanname, p.provolatile, p.prosecdef, coalesce(array_to_string(p.proconfig, ','), ''), md5(p.prosrc))
           || CASE WHEN pg_function_is_visible(p.oid) THEN '' ELSE ' SHADOWED' END
      FROM pg_proc p
      JOIN pg_language l ON l.oid = p.prolang
     WHERE p.oid = {_FUNCTION}
    UNION ALL
    SELECT 'trigger', t.tgname::text,
           t.tgenabled::text || ' ' || replace(pg_get_triggerdef(t.oid), quote_ident(current_schema()) || '.', '')
      FROM pg_trigger t
     WHERE NOT t.tgisinternal
       AND ((t.tgrelid = {_regclass("lead")} AND t.tgname = '{TRIGGER_NAME}') OR t.tgrelid IN ({_TABLES}))"""

#: Ghim ``search_path`` về lược đồ đang giữ ``lead`` trong SUỐT câu ``DO``: không ghim thì chữ PostgreSQL in ra phụ thuộc cấu hình máy, và
#: bảng mới có thể rơi sang lược đồ khác. ``pg_temp`` nêu rõ và đứng CUỐI, nếu không PostgreSQL tra nó trước. Không thấy ``lead`` thì đường
#: tìm rỗng và :data:`BASE_CHECK` dừng.
PIN_SETTINGS = (
    "PERFORM set_config('search_path', coalesce((SELECT quote_ident(s.name) || ', pg_temp' "
    "FROM unnest(current_schemas(false)) WITH ORDINALITY AS s(name, ord) "
    "JOIN pg_catalog.pg_namespace n ON n.nspname = s.name "
    "JOIN pg_catalog.pg_class r ON r.relnamespace = n.oid AND r.relname = 'lead' "
    "AND r.relkind IN ('r', 'p') AND r.relpersistence <> 't' "
    "ORDER BY s.ord LIMIT 1), ''), true)",
    "PERFORM set_config('quote_all_identifiers', 'off', true)",
)
UNPIN_SETTINGS = (
    "PERFORM set_config('quote_all_identifiers', v_quote_all, true)",
    "PERFORM set_config('search_path', v_search_path, true)",
)
_DECLARE = """v_search_path text := current_setting('search_path');
    v_quote_all text := current_setting('quote_all_identifiers');
    v_diff text;
    v_present text;
    n_present bigint;"""


def _base_check(tables: Sequence[str]) -> tuple:
    """Bảng nền là bảng THẬT ở lược đồ đã ghim và tên trần trỏ đúng vào nó; lược đồ ấy là ``public``, vì hàm ghi sổ chèn thẳng vào
    ``public.lead_officer_history``: ``lead`` ở chỗ khác thì lần lưu em đầu tiên hỏng, hoặc ghi nhầm sang sổ của lược đồ ``public``;
    ``pg_catalog`` không có thứ trùng tên bảng mới; ``lead.unit_id`` cấm trống (sổ chép ô ấy vào cột cấm trống: ô trống được thì lưu em
    sẽ hỏng)."""
    return (
        """SELECT string_agg(x.name, ', ' ORDER BY x.name) INTO v_diff
      FROM (
        SELECT b.name FROM unnest(ARRAY[%s]) AS b(name)
         WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_class r JOIN pg_catalog.pg_namespace n ON n.oid = r.relnamespace
             WHERE n.nspname = current_schema() AND r.relname = b.name AND r.relkind IN ('r', 'p') AND r.relpersistence <> 't'
               AND r.oid = to_regclass(quote_ident(b.name))
         )
        UNION ALL
        SELECT 'lead nam o luoc do ' || current_schema() || ', khong phai public' WHERE current_schema() <> 'public'
        UNION ALL
        SELECT 'pg_catalog.' || r.relname FROM pg_catalog.pg_class r
         WHERE r.relnamespace = 'pg_catalog'::regnamespace AND r.relname IN (%s)
        UNION ALL
        SELECT 'lead.unit_id cho phep trong' FROM pg_catalog.pg_attribute a
         WHERE a.attrelid = %s AND a.attname = 'unit_id' AND NOT a.attnotnull
      ) AS x(name)"""
        % (
            ", ".join("'%s'" % name for name in tables),
            ", ".join("'%s'" % name for name in (*NEW_TABLES, *NEW_SEQUENCES)),
            _regclass("lead"),
        ),
        """IF v_diff IS NOT NULL THEN
        RAISE EXCEPTION 'kpihist20261227: bang nen vang mat hoac khong dung nhu can - dung, khong doi gi'
            USING ERRCODE = '%s', DETAIL = v_diff;
    END IF"""
        % SQLSTATE_BASE_MISSING,
    )


def _literal(value: str) -> str:
    """Chỉ cho chữ viết sẵn trong tệp này."""
    return "'%s'" % value.replace("'", "''")


_EXPECTED_ROWS = ",\n        ".join("(%s)" % ", ".join(_literal(v) for v in row) for row in EXPECTED_OBJECTS)
#: ``n_present`` = số đối tượng đang có; ``v_diff`` = những cái thiếu / khác / thừa, trống khi đúng cả; ``v_present`` = tên những cái đang có.
INSTALLED_STATE = f"""WITH expected(kind, name, definition) AS (VALUES
        {_EXPECTED_ROWS}
    ), actual AS (
    {ACTUAL_OBJECTS}
    )
    SELECT count(a.name),
           string_agg(coalesce(e.kind, a.kind) || ' ' || coalesce(e.name, a.name)
                      || CASE WHEN a.name IS NULL THEN ': thiếu' WHEN e.name IS NULL THEN ': thừa' ELSE ': khác định nghĩa' END, '; '
                      ORDER BY coalesce(e.kind, a.kind), coalesce(e.name, a.name))
               FILTER (WHERE a.definition IS DISTINCT FROM e.definition),
           string_agg(a.kind || ' ' || a.name, '; ' ORDER BY a.kind, a.name) FILTER (WHERE a.name IS NOT NULL)
      INTO n_present, v_diff, v_present
      FROM expected e FULL JOIN actual a ON a.kind = e.kind AND a.name = e.name"""


class UpgradeLockTimeout(RuntimeError):
    """Chờ khoá quá :data:`LOCK_TIMEOUT`. Câu ``DO`` đã hoàn tác trọn; chạy lại khi bảng rảnh."""


class KpiHistoryBaseMissing(RuntimeError):
    """Bảng nền vắng, bị bảng trùng tên che, không nằm ở ``public``, hoặc ``lead.unit_id`` cho phép trống. Không đổi gì."""


class KpiHistoryHalfInstalled(RuntimeError):
    """CSDL có một phần của sổ này, hoặc có cái khác định nghĩa. Không cài thêm, không gỡ bớt."""


class KpiHistoryInstallMismatch(RuntimeError):
    """Vừa cài hoặc vừa gỡ xong mà đối tượng không đúng như mong đợi. Đã hoàn tác trọn."""


class KpiHistoryDataMismatch(RuntimeError):
    """Bảng điều khiển không có đúng một hàng, hoặc có em không có đúng một dòng chụp. Đã hoàn tác trọn."""


class KpiHistoryDataPresent(RuntimeError):
    """Hạ cấp khi sổ đã có dòng do trigger ghi mà cờ cho phép chưa bật. Không gỡ gì."""


def _error_field(e: DBAPIError, *names: str) -> str:
    orig = getattr(e, "orig", None)
    for o in (orig, getattr(orig, "__cause__", None)):
        for a in names:
            v = getattr(o, a, None)
            if isinstance(v, str) and v:
                return v
    return ""


def _join(*groups: Sequence[str]) -> str:
    return ";\n    ".join(s.strip() for group in groups for s in group)


def _before(locks: Sequence[tuple]) -> str:
    """Ghim, đòi đủ bảng nền, khoá, đòi lại (chỉ sau khoá thì bảng mới không thể bị dời đi nữa), rồi đọc phần đang có."""
    base_check = _base_check([table for table, _ in locks])
    lock_statements = tuple(
        "EXECUTE format('LOCK TABLE %%I.%%I IN %s MODE', current_schema(), '%s')" % (mode, table) for table, mode in locks
    )
    return _join(PIN_SETTINGS, base_check, (_SET_LOCK_TIMEOUT,), lock_statements, base_check, (INSTALLED_STATE,))


def _lock_if_present(table: str, mode: str) -> str:
    return f"""IF {_regclass(table)} IS NOT NULL THEN
        EXECUTE format('LOCK TABLE %I.%I IN {mode} MODE', current_schema(), '{table}');
    END IF"""


_SET_LOCK_TIMEOUT = f"PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true)"
#: Lượt nâng cấp chạy lại khi sổ đã cài sẽ đọc sổ trong lúc giữ ``lead``. Khoá sổ trước, hàng điều khiển đứng đầu: cùng thứ tự với hạ cấp,
#: với đối soát và với lượt đang giữ trọn bảng sổ để phục hồi.
LOCK_LEDGER_FIRST = _join(
    (_SET_LOCK_TIMEOUT,),
    tuple(_lock_if_present(table, "ACCESS SHARE") for table in (CONTROL_TABLE, "lead_officer_history", "kpi_history_gap")),
)
#: Kiểm mỗi đêm khoá hàng điều khiển rồi mới đọc ``lead``: hạ cấp cũng phải theo thứ tự ấy, không thì khoá chéo.
LOCK_CONTROL_FIRST = _join((_SET_LOCK_TIMEOUT, _lock_if_present(CONTROL_TABLE, "ACCESS EXCLUSIVE")))


def _upgrade_sql() -> str:
    install = _join(CREATE_TABLES, CREATE_INDEXES, STATEMENTS)
    return f"""
DO $kpi_history$
DECLARE
    {_DECLARE}
    v_t0 timestamptz;
BEGIN
    {_join(PIN_SETTINGS)};
    {LOCK_LEDGER_FIRST};
    {_before(UPGRADE_LOCKS)};
    IF n_present = 0 THEN
    {install};
    {INSTALLED_STATE};
        IF v_diff IS NOT NULL THEN
            RAISE EXCEPTION 'kpihist20261227: vua cai xong ma sai dinh nghia - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = v_diff;
        END IF;
    {_join(T0_DATA)};
    ELSIF v_diff IS NOT NULL THEN
        RAISE EXCEPTION 'kpihist20261227: do dang, co % doi tuong - dung, khong cai them', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = v_diff;
    ELSE
        RAISE NOTICE 'kpihist20261227: luoc do da cai du tu lan truoc, bo qua phan cai';
    END IF;
    {CONTROL_CHECK};
    {_join(UNPIN_SETTINGS)};
END
$kpi_history$
"""


def _known_error(e: DBAPIError, direction: str) -> Optional[RuntimeError]:
    """Lỗi mang SQLSTATE của migration này thành lỗi nói rõ phải xem gì; ``None`` nếu là lỗi khác. ``detail`` do chính câu ``DO`` soạn:
    chỉ tên bảng và đối tượng. Nơi gọi phải ném NGOÀI khối ``except``: ném bên trong thì lớp che của ``env.py`` xoá mất danh sách tên."""
    state, detail = _error_field(e, "sqlstate", "pgcode"), _error_field(e, "detail")
    head = "%s kpihist20261227 dừng: " % direction
    if state == _SQLSTATE_LOCK_TIMEOUT:
        return UpgradeLockTimeout(head + "chờ khoá quá %s. Đã hoàn tác trọn, chạy lại khi bảng rảnh." % LOCK_TIMEOUT)
    if state == SQLSTATE_BASE_MISSING:
        return KpiHistoryBaseMissing(head + "bảng nền không đúng như cần. Không đổi gì. Tên: %s." % detail)
    if state == SQLSTATE_HALF_INSTALLED:
        return KpiHistoryHalfInstalled(
            head + "CSDL có phần của sổ người phụ trách nhưng không đúng nguyên bản (cần đủ %d đối tượng đúng định nghĩa, hoặc không có "
            "gì). Không đổi gì, đối chiếu lược đồ bằng tay trước khi chạy lại. Lệch: %s." % (INSTALLED_TOTAL, detail)
        )
    if state == SQLSTATE_INSTALL_MISMATCH:
        return KpiHistoryInstallMismatch(
            head + "vừa làm xong mà lược đồ không đúng như mong đợi. Đã hoàn tác trọn. Lệch: %s." % detail
        )
    if state == SQLSTATE_DATA_MISMATCH:
        return KpiHistoryDataMismatch(
            head + "bảng điều khiển không có đúng một hàng, hoặc có em không có đúng một dòng chụp. Đã hoàn tác trọn."
        )
    if state == SQLSTATE_DOWNGRADE_DATA_PRESENT:
        return KpiHistoryDataPresent(
            head + "sổ đã có dòng do trigger ghi, gỡ là mất hẳn. Không gỡ gì. Lùi ảnh ứng dụng và giữ lược đồ, hoặc đặt "
            "%s=1 nếu thật sự muốn xoá." % DOWNGRADE_FLAG
        )
    return None


def upgrade() -> None:
    bind = op.get_bind()
    known = None
    try:
        # exec_driver_sql: thân hàm plpgsql có ``$$`` nên không qua ``text()``.
        bind.exec_driver_sql(_upgrade_sql())
    except DBAPIError as e:
        known = _known_error(e, "Nâng cấp")
        if known is None:
            raise
    if known is not None:
        raise known


DROP_STATEMENTS = (
    "DROP TRIGGER trg_lead_officer_history ON lead",
    "DROP FUNCTION lead_officer_history_write()",
    "DROP TABLE kpi_history_gap",
    "DROP TABLE kpi_history_control",
    "DROP TABLE lead_officer_history",
)

def _downgrade_sql(*, drop_data: bool) -> str:
    """``drop_data`` vào thẳng câu lệnh: hỏi lại cấu hình của phiên CSDL thì giá trị đặt sẵn ở vai trò hay ở CSDL cũng cho xoá được."""
    return f"""
DO $kpi_history_down$
DECLARE
    {_DECLARE}
    n_written bigint;
BEGIN
    {_join(PIN_SETTINGS)};
    {LOCK_CONTROL_FIRST};
    {_before(DOWNGRADE_LOCKS)};
    IF v_diff IS NULL THEN
        LOCK TABLE lead_officer_history IN ACCESS EXCLUSIVE MODE;
        SELECT count(*) INTO n_written FROM lead_officer_history WHERE source = 'trigger';
        IF n_written > 0 AND NOT {"true" if drop_data else "false"} THEN
            RAISE EXCEPTION 'kpihist20261227 downgrade: con % dong do trigger ghi - dung, khong go gi', n_written
                USING ERRCODE = '{SQLSTATE_DOWNGRADE_DATA_PRESENT}';
        END IF;
    {_join(DROP_STATEMENTS)};
    {INSTALLED_STATE};
        IF n_present <> 0 THEN
            RAISE EXCEPTION 'kpihist20261227 downgrade: vua go xong ma con doi tuong - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = v_present;
        END IF;
    ELSIF n_present <> 0 THEN
        RAISE EXCEPTION 'kpihist20261227 downgrade: do dang, co % doi tuong - dung, khong go gi', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = v_diff;
    ELSE
        RAISE NOTICE 'kpihist20261227 downgrade: luoc do da go tu lan truoc, bo qua phan go';
    END IF;
    {_join(UNPIN_SETTINGS)};
END
$kpi_history_down$
"""


def downgrade() -> None:
    bind = op.get_bind()
    known = None
    try:
        bind.exec_driver_sql(_downgrade_sql(drop_data=os.environ.get(DOWNGRADE_FLAG) == "1"))
    except DBAPIError as e:
        known = _known_error(e, "Hạ cấp")
        if known is None:
            raise
    if known is not None:
        raise known
