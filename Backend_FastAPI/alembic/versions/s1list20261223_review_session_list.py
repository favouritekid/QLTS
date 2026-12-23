"""S1 "lần xét theo danh sách" — phạm vi lần xét, Quyết định cũ (chỉ ghi nhớ), bảng danh sách hồ sơ + trigger, năm dòng Casbin.

Revision ID: s1list20261223
Revises: n13pkidx20261204
Create Date: 2026-12-23

Nguồn: thiết kế "nối bước sơ tuyển và xét tuyển" bản 4 §5.1, §5.2, §5.6, §5.8; hợp đồng API S1 §1. CHỈ THÊM: mọi lần xét đang có
thành ``scope_kind = 'year'`` (giá trị mặc định của cột) và chạy đúng như trước; không đổi dữ liệu nào khác.

MỘT câu ``DO`` làm TẤT CẢ (``env.py`` chạy ``AUTOCOMMIT`` ⇒ chỉ một câu mới là một giao dịch): hỏng ở bất kỳ bước nào ⇒ không còn
gì dở dang, phiên bản Alembic chưa đổi, chạy lại được. Trong câu ấy:

0. ``lock_timeout`` 10 s rồi ``LOCK TABLE`` theo THỨ TỰ CỐ ĐỊNH (:data:`LOCKS`): ``"user"`` (SHARE ROW EXCLUSIVE — đúng khoá mà
   ``ADD FOREIGN KEY`` cần) → ``admission_review_session`` (ACCESS EXCLUSIVE — ``ALTER TABLE ... ADD COLUMN`` cần; lấy NGAY từ đầu để
   khỏi nâng khoá giữa chừng) → ``admission_profile`` (SHARE ROW EXCLUSIVE). Cùng chiều với đường ghi của ứng dụng: lần xét trước,
   hồ sơ sau. Quá 10 s ⇒ câu ``DO`` rollback trọn, báo ``UpgradeLockTimeout``.
1. ba cột + ba CHECK của ``admission_review_session`` (thêm cột có mặc định hằng: PostgreSQL chỉ sửa catalog, không viết lại bảng);
2. bảng ``admission_review_session_member`` + chỉ mục — chép NGUYÊN câu ``CREATE`` theo model
   ``app/models/admission_review_member.py`` (``tests/integration/test_s1_migration.py`` so lược đồ sau nâng cấp với CSDL dựng thẳng
   từ model);
3. hàm + trigger — chép NGUYÊN từ ``app/models/admission_review_member_ddl.py`` (``tests/unit/test_s1_ddl_lockin.py`` so từng câu sau
   khi chuẩn hoá khoảng trắng). Hàm gọi ``admission_review_assert_session_draft`` của ``gd2b20261121``;
4. năm dòng Casbin cho cổng xem của Ban thư ký (:data:`CASBIN_POLICIES` — khoá bằng ``policy_templates.S1_REVIEW_VIEWER_OBJECTS``):
   chèn ``WHERE NOT EXISTS`` rồi đếm; lệch ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_CASBIN_COUNT`) ⇒ rollback.

``downgrade``: FAIL-CLOSED — đã có lần xét ``list`` hoặc dòng danh sách ⇒ DỪNG, không gỡ gì (SQLSTATE
:data:`SQLSTATE_DOWNGRADE_DATA_PRESENT`), trừ khi đặt ``S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1`` (cờ CHO PHÉP, mặc định tắt, đúng chữ
``1``). Có cờ mà còn lần xét ``list`` thì lần xét ấy ở lại bảng như một lần xét toàn năm (không xoá được — trigger GĐ2-B): đường
đúng khi đã có dữ liệu thật là lùi ẢNH ứng dụng và GIỮ lược đồ.

Lùi production khi CHƯA có lần xét ``list``: hạ Alembic về ``n13pkidx20261204`` bằng ảnh MỚI trước, rồi mới lùi ảnh (ảnh cũ chạy
``alembic upgrade head`` lúc khởi động, gặp revision lạ ⇒ không khởi động).
"""

import os
from typing import Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "s1list20261223"
down_revision: Union[str, None] = "n13pkidx20261204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
#: SQLSTATE: đếm dòng Casbin sau khi chèn lệch số cần (``env.py`` che chữ lỗi CSDL, chỉ giữ SQLSTATE).
SQLSTATE_CASBIN_COUNT = "QLC31"
#: SQLSTATE của điểm dừng hạ cấp.
SQLSTATE_DOWNGRADE_DATA_PRESENT = "QLC32"
DOWNGRADE_FLAG = "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED"

#: Bảng CÓ SẴN bị sửa / được khoá ngoại trỏ tới — ĐÚNG thứ tự khoá (cả nâng lẫn hạ cấp).
LOCKS = (
    ('"user"', "SHARE ROW EXCLUSIVE"),
    ("admission_review_session", "ACCESS EXCLUSIVE"),
    ("admission_profile", "SHARE ROW EXCLUSIVE"),
)
NEW_TABLE = "admission_review_session_member"

# ---------------------------------------------------------------------------------------------------------------------
# 1. Cột + CHECK của bảng có sẵn (theo model).
# ---------------------------------------------------------------------------------------------------------------------
ALTER_SESSION = (
    "ALTER TABLE admission_review_session ADD COLUMN scope_kind VARCHAR(10) DEFAULT 'year' NOT NULL",
    "ALTER TABLE admission_review_session ADD COLUMN old_decision_number VARCHAR(100)",
    "ALTER TABLE admission_review_session ADD COLUMN old_decision_date DATE",
    "ALTER TABLE admission_review_session ADD CONSTRAINT ck_admission_review_session_scope_kind "
    "CHECK (scope_kind IN ('year','list'))",
    "ALTER TABLE admission_review_session ADD CONSTRAINT ck_admission_review_session_old_decision_pair "
    "CHECK ((old_decision_number IS NULL) = (old_decision_date IS NULL) "
    "AND (old_decision_number IS NULL OR btrim(old_decision_number) <> ''))",
    "ALTER TABLE admission_review_session ADD CONSTRAINT ck_admission_review_session_old_decision_scope "
    "CHECK (scope_kind = 'list' OR old_decision_number IS NULL)",
)

# ---------------------------------------------------------------------------------------------------------------------
# 2. Bảng + chỉ mục (theo model; dạng chữ của ``CreateTable`` / ``CreateIndex`` SQLAlchemy 2.0, dialect postgresql).
# ---------------------------------------------------------------------------------------------------------------------
CREATE_TABLES = (
    """CREATE TABLE admission_review_session_member (
	id SERIAL NOT NULL,
	session_id INTEGER NOT NULL,
	academic_year INTEGER NOT NULL,
	profile_id INTEGER NOT NULL,
	added_by_user_id INTEGER NOT NULL,
	added_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	removed_by_user_id INTEGER,
	removed_at TIMESTAMP WITH TIME ZONE,
	remove_reason TEXT,
	PRIMARY KEY (id),
	CONSTRAINT ck_admission_review_session_member_removed CHECK ((removed_at IS NULL AND removed_by_user_id IS NULL AND remove_reason IS NULL) OR (removed_at IS NOT NULL AND removed_by_user_id IS NOT NULL AND remove_reason IS NOT NULL AND btrim(remove_reason) <> '')),
	CONSTRAINT fk_admission_review_session_member_session FOREIGN KEY(session_id, academic_year) REFERENCES admission_review_session (id, academic_year) ON DELETE RESTRICT,
	CONSTRAINT fk_admission_review_session_member_profile FOREIGN KEY(profile_id) REFERENCES admission_profile (id) ON DELETE RESTRICT,
	CONSTRAINT fk_admission_review_session_member_added_by FOREIGN KEY(added_by_user_id) REFERENCES "user" (id) ON DELETE RESTRICT,
	CONSTRAINT fk_admission_review_session_member_removed_by FOREIGN KEY(removed_by_user_id) REFERENCES "user" (id) ON DELETE RESTRICT
)""",
)

CREATE_INDEXES = (
    "CREATE UNIQUE INDEX uq_admission_review_session_member_active ON admission_review_session_member (session_id, profile_id) "
    "WHERE removed_at IS NULL",
    "CREATE INDEX ix_admission_review_session_member_session ON admission_review_session_member (session_id, id)",
    "CREATE INDEX ix_admission_review_session_member_profile ON admission_review_session_member (profile_id)",
    "CREATE INDEX ix_admission_review_session_member_added_by_user_id ON admission_review_session_member (added_by_user_id)",
    "CREATE INDEX ix_admission_review_session_member_removed_by_user_id ON admission_review_session_member (removed_by_user_id)",
)

# ---------------------------------------------------------------------------------------------------------------------
# 3. Hàm + trigger — chép NGUYÊN từ app/models/admission_review_member_ddl.py (migration KHÔNG import mã ứng dụng).
# ---------------------------------------------------------------------------------------------------------------------
SQL_FN_MEMBER_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_session_member_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_scope text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'admission_review_session_member khong xoa duoc'
            USING ERRCODE = 'QLC30';
    END IF;
    PERFORM admission_review_assert_session_draft(NEW.session_id);
    SELECT s.scope_kind INTO v_scope
      FROM admission_review_session s
     WHERE s.id = NEW.session_id;
    IF v_scope IS DISTINCT FROM 'list' THEN
        RAISE EXCEPTION 'admission_review_session_member chi cho lan xet theo danh sach'
            USING ERRCODE = 'QLC30';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.removed_at IS NOT NULL OR NEW.removed_by_user_id IS NOT NULL OR NEW.remove_reason IS NOT NULL THEN
            RAISE EXCEPTION 'admission_review_session_member chi them o dang dang co'
                USING ERRCODE = 'QLC30';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.removed_at IS NOT NULL OR NEW.removed_at IS NULL THEN
        RAISE EXCEPTION 'admission_review_session_member chi doi tu dang co sang da bo'
            USING ERRCODE = 'QLC30';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.session_id IS DISTINCT FROM OLD.session_id
       OR NEW.academic_year IS DISTINCT FROM OLD.academic_year
       OR NEW.profile_id IS DISTINCT FROM OLD.profile_id
       OR NEW.added_by_user_id IS DISTINCT FROM OLD.added_by_user_id
       OR NEW.added_at IS DISTINCT FROM OLD.added_at THEN
        RAISE EXCEPTION 'admission_review_session_member khong sua cot goc'
            USING ERRCODE = 'QLC30';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_SESSION_SCOPE_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_session_scope_guard()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.scope_kind IS DISTINCT FROM OLD.scope_kind THEN
        RAISE EXCEPTION 'admission_review_session khong doi pham vi'
            USING ERRCODE = 'QLC30';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_TRIGGERS = (
    """
CREATE TRIGGER trg_admission_review_session_member_guard
BEFORE INSERT OR UPDATE OR DELETE ON admission_review_session_member
FOR EACH ROW EXECUTE FUNCTION admission_review_session_member_guard()
""",
    """
CREATE TRIGGER trg_admission_review_session_scope_guard
BEFORE UPDATE ON admission_review_session
FOR EACH ROW EXECUTE FUNCTION admission_review_session_scope_guard()
""",
)

STATEMENTS = (SQL_FN_MEMBER_GUARD, SQL_FN_SESSION_SCOPE_GUARD, *SQL_TRIGGERS)
FUNCTION_SIGNATURES = (
    "admission_review_session_member_guard()",
    "admission_review_session_scope_guard()",
)

# ---------------------------------------------------------------------------------------------------------------------
# 4. Casbin — chép CỨNG (migration không phụ thuộc mã ứng dụng đang đổi). Cán bộ ALLOW; Quản lý / Kế toán kế thừa cán bộ; Admin
#    wildcard. Lớp chặn thật là cổng ``require_review_viewer`` (404 cho người chưa gán quyền Ban thư ký).
#    Câu chèn viết LITERAL từng dòng (không ghép chuỗi) để ``tests/unit/test_casbin_migration_con_cua_mau.py`` ĐỌC được bằng máy;
#    trong ``NOT EXISTS`` / câu đếm, tên vai viết ``concat`` để chỉ có ĐÚNG năm chỗ ghi quyền mang chữ vai.
# ---------------------------------------------------------------------------------------------------------------------
CASBIN_POLICIES = (
    ("role:officer", "/api/admission-config/review-sessions", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members/export", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members/{member_id}", "GET", "allow"),
)
CASBIN_TEMPLATE_ID = "_s1list20261223_review_list"
CASBIN_INSERTS = (
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions', 'GET', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}', 'GET', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/members', 'GET', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/members' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/members/export', 'GET', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/members/export' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/members/{member_id}', 'GET', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/members/{member_id}' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
)
CASBIN_CHECK = (
    """SELECT count(DISTINCT c.v1) INTO n_casbin
      FROM casbin_rule c
     WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v2 = 'GET' AND c.v3 = 'allow'
       AND c.v1 IN (
            '/api/admission-config/review-sessions',
            '/api/admission-config/review-sessions/{session_id}',
            '/api/admission-config/review-sessions/{session_id}/members',
            '/api/admission-config/review-sessions/{session_id}/members/export',
            '/api/admission-config/review-sessions/{session_id}/members/{member_id}'
       )""",
    """IF n_casbin <> 5 THEN
        RAISE EXCEPTION 's1list20261223: dem dong casbin lech' USING ERRCODE = 'QLC31';
    END IF""",
)
#: Hạ cấp gỡ đúng các dòng mang ``template_id`` của migration này.
CASBIN_DELETE = (
    "DELETE FROM casbin_rule WHERE ptype = 'p' AND template_id = '_s1list20261223_review_list'",
)


class UpgradeLockTimeout(RuntimeError):
    """upgrade / downgrade chờ khoá quá ``LOCK_TIMEOUT``. Câu ``DO`` rollback trọn ⇒ không còn gì dở dang; chạy lại khi bảng rảnh."""


class S1ListDataPresent(RuntimeError):
    """downgrade gặp lần xét theo danh sách / dòng danh sách mà cờ cho phép chưa bật — không gỡ gì."""


def _sqlstate(e: DBAPIError) -> str:
    orig = getattr(e, "orig", None)
    for o in (orig, getattr(orig, "__cause__", None)):
        for a in ("sqlstate", "pgcode"):
            v = getattr(o, a, None)
            if isinstance(v, str) and v:
                return v
    return ""


def _join(*groups: Sequence[str]) -> str:
    """Nối các câu SQL (mỗi câu một phần tử) thành thân của một khối ``DO``."""
    return ";\n    ".join(s.strip() for group in groups for s in group)


def _lock_statements() -> Sequence[str]:
    """``set_config('lock_timeout')`` rồi ``LOCK TABLE`` từng bảng có sẵn theo :data:`LOCKS`."""
    return ("PERFORM set_config('lock_timeout', '%s', true)" % LOCK_TIMEOUT,) + tuple(
        "LOCK TABLE %s IN %s MODE" % (table, mode) for table, mode in LOCKS
    )


def _upgrade_sql() -> str:
    body = _join(
        _lock_statements(), ALTER_SESSION, CREATE_TABLES, CREATE_INDEXES, STATEMENTS, CASBIN_INSERTS, CASBIN_CHECK
    )
    return f"""
DO $s1_list$
DECLARE
    n_casbin bigint;
BEGIN
    {body};
    RAISE NOTICE 's1list20261223: lan xet theo danh sach da cai';
END
$s1_list$
"""


def _raise_lock_timeout(e: DBAPIError, direction: str) -> None:
    if _sqlstate(e) == _SQLSTATE_LOCK_TIMEOUT:
        raise UpgradeLockTimeout(
            "%s s1list20261223 dừng: chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh."
            % (direction, LOCK_TIMEOUT)
        ) from None


def upgrade() -> None:
    bind = op.get_bind()
    try:
        # exec_driver_sql: thân hàm plpgsql có ``$$`` — không qua ``text()``.
        bind.exec_driver_sql(_upgrade_sql())
    except DBAPIError as e:
        _raise_lock_timeout(e, "Nâng cấp")
        raise


DROP_STATEMENTS = (
    "DROP TRIGGER trg_admission_review_session_member_guard ON admission_review_session_member",
    "DROP TABLE admission_review_session_member",
    "DROP FUNCTION admission_review_session_member_guard()",
    "DROP TRIGGER trg_admission_review_session_scope_guard ON admission_review_session",
    "DROP FUNCTION admission_review_session_scope_guard()",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_old_decision_scope",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_old_decision_pair",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_scope_kind",
    "ALTER TABLE admission_review_session DROP COLUMN old_decision_date",
    "ALTER TABLE admission_review_session DROP COLUMN old_decision_number",
    "ALTER TABLE admission_review_session DROP COLUMN scope_kind",
)


def _downgrade_sql() -> str:
    locks = _join(_lock_statements())
    drops = _join(DROP_STATEMENTS, CASBIN_DELETE)
    return f"""
DO $s1_list_down$
DECLARE
    n_sessions bigint;
    n_members bigint;
BEGIN
    {locks};
    LOCK TABLE {NEW_TABLE} IN ACCESS EXCLUSIVE MODE;
    SELECT count(*) INTO n_sessions FROM admission_review_session WHERE scope_kind <> 'year';
    SELECT count(*) INTO n_members FROM {NEW_TABLE};
    IF n_sessions + n_members > 0 AND current_setting('s1_list.allow_drop_data', true) IS DISTINCT FROM '1' THEN
        RAISE EXCEPTION 's1list20261223 downgrade: con % lan xet theo danh sach, % dong danh sach - dung, khong go gi',
            n_sessions, n_members USING ERRCODE = '{SQLSTATE_DOWNGRADE_DATA_PRESENT}';
    END IF;
    {drops};
END
$s1_list_down$
"""


def downgrade() -> None:
    """FAIL-CLOSED: đã có lần xét theo danh sách ⇒ dừng, trừ khi ``S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1``."""
    bind = op.get_bind()
    if os.environ.get(DOWNGRADE_FLAG) == "1":
        bind.exec_driver_sql("SELECT set_config('s1_list.allow_drop_data', '1', false)")
    try:
        bind.exec_driver_sql(_downgrade_sql())
    except DBAPIError as e:
        _raise_lock_timeout(e, "Hạ cấp")
        if _sqlstate(e) == SQLSTATE_DOWNGRADE_DATA_PRESENT:
            raise S1ListDataPresent(
                "Hạ cấp s1list20261223 dừng: đã có lần xét theo danh sách. Không gỡ gì. Lùi ảnh ứng dụng và giữ lược đồ, hoặc đặt "
                "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1 nếu thật sự muốn xoá."
            ) from None
        raise
    finally:
        bind.exec_driver_sql("SELECT set_config('s1_list.allow_drop_data', '', false)")
