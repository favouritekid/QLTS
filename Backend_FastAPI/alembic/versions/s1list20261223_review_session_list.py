"""S1 "lần xét theo danh sách" — phạm vi lần xét, Quyết định cũ (chỉ ghi nhớ), bảng danh sách hồ sơ + trigger, sáu dòng Casbin.

Revision ID: s1list20261223
Revises: n13pkidx20261204
Create Date: 2026-12-23

Nguồn: thiết kế "nối bước sơ tuyển và xét tuyển" bản 4 §5.1, §5.2, §5.6, §5.8; hợp đồng API S1 §1 + bổ sung 3. CHỈ THÊM: mọi lần xét đang có
thành ``scope_kind = 'year'`` (giá trị mặc định của cột) và chạy đúng như trước; không đổi dữ liệu nào khác.

MỘT câu ``DO`` làm TẤT CẢ (``env.py`` chạy ``AUTOCOMMIT`` ⇒ chỉ một câu mới là một giao dịch): hỏng ở bất kỳ bước nào ⇒ không còn
gì dở dang, phiên bản Alembic chưa đổi, chạy lại được. Câu ``DO`` XONG mà tiến trình chết trước khi Alembic kịp ghi phiên bản (câu ghi
ấy là một giao dịch KHÁC) ⇒ lược đồ đã cài đủ còn phiên bản vẫn cũ: lần chạy lại so các đối tượng của S1 với
:data:`EXPECTED_OBJECTS` (:data:`INSTALLED_STATE`) — chưa có gì ⇒ cài; đủ :data:`INSTALLED_TOTAL` đúng định nghĩa ⇒ bỏ qua phần cài, vẫn
bù và đếm dòng Casbin; thiếu một cái, hoặc một cái cùng tên mà khác định nghĩa / không có hiệu lực ⇒ ``RAISE`` (SQLSTATE
:data:`SQLSTATE_HALF_INSTALLED`), không đoán, không vá, câu lỗi nêu tên cái lệch. Trong câu ấy:

0. ghim đường tìm về lược đồ đang giữ bảng lần xét, rồi đòi đủ các bảng nền (:data:`BASE_TABLES`) ở ĐÚNG lược đồ ấy; thiếu ⇒ ``RAISE``
   (SQLSTATE :data:`SQLSTATE_BASE_MISSING`) trước khi đổi gì — nếu không, tên trần rơi xuống bảng TẠM trùng tên và hàng rào gắn nhầm vào
   đó. ``lock_timeout`` 10 s rồi ``LOCK TABLE`` MỌI bảng nền theo THỨ TỰ CỐ ĐỊNH (:data:`LOCKS`): ``"user"`` (SHARE ROW EXCLUSIVE — đúng
   khoá mà ``ADD FOREIGN KEY`` cần) → ``admission_review_session`` (ACCESS EXCLUSIVE — ``ALTER TABLE ... ADD COLUMN`` cần; lấy NGAY từ
   đầu để khỏi nâng khoá giữa chừng) → ``admission_review_run`` (SHARE ROW EXCLUSIVE — ``CREATE TRIGGER`` cần) → ``admission_profile``
   (SHARE ROW EXCLUSIVE) → ``casbin_rule`` (ROW EXCLUSIVE — đúng khoá mà câu chèn / xoá cần, không chặn ai đang ghi quyền). Cùng chiều với
   đường ghi của ứng dụng: lần xét trước, lượt và hồ sơ sau. Quá 10 s ⇒ câu ``DO`` rollback trọn, báo ``UpgradeLockTimeout``.
1. ba cột + ba CHECK của ``admission_review_session`` (thêm cột có mặc định hằng: PostgreSQL chỉ sửa catalog, không viết lại bảng);
2. bảng ``admission_review_session_member`` + chỉ mục — chép NGUYÊN câu ``CREATE`` theo model
   ``app/models/admission_review_member.py`` (``tests/integration/test_s1_migration.py`` so lược đồ sau nâng cấp với CSDL dựng thẳng
   từ model);
3. hàm + trigger — chép NGUYÊN từ ``app/models/admission_review_member_ddl.py`` (``tests/unit/test_s1_ddl_lockin.py`` so từng câu sau
   khi chuẩn hoá khoảng trắng). Hàm gọi ``admission_review_assert_session_draft`` của ``gd2b20261121``. Vừa cài xong thì so lại
   đủ :data:`INSTALLED_TOTAL` định nghĩa; lệch ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_INSTALL_MISMATCH`) ⇒ rollback;
4. sáu dòng Casbin cho cổng xem của Ban thư ký (:data:`CASBIN_POLICIES` — khoá bằng ``policy_templates.S1_REVIEW_VIEWER_OBJECTS``):
   chèn ``WHERE NOT EXISTS`` rồi đếm; lệch ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_CASBIN_COUNT`) ⇒ rollback.

``downgrade``: FAIL-CLOSED — đã có lần xét ``list`` hoặc dòng danh sách ⇒ DỪNG, không gỡ gì (SQLSTATE
:data:`SQLSTATE_DOWNGRADE_DATA_PRESENT`), trừ khi đặt ``S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1`` (cờ CHO PHÉP, mặc định tắt, đúng chữ
``1``). Có cờ mà còn lần xét ``list`` thì lần xét ấy ở lại bảng như một lần xét toàn năm (không xoá được — trigger GĐ2-B): đường
đúng khi đã có dữ liệu thật là lùi ẢNH ứng dụng và GIỮ lược đồ. Hạ cấp cũng đếm đối tượng trước như nâng cấp (đã gỡ hết mà phiên bản
chưa kịp ghi ⇒ chạy lại được; dở dang ⇒ dừng).

Lùi production khi CHƯA có lần xét ``list``: hạ Alembic về ``n13pkidx20261204`` bằng ảnh MỚI trước, rồi mới lùi ảnh (ảnh cũ chạy
``alembic upgrade head`` lúc khởi động, gặp revision lạ ⇒ không khởi động).

Lùi production khi ĐÃ có lần xét ``list``: giữ lược đồ, lùi ảnh với ``RUN_MIGRATIONS_ON_STARTUP=false`` (cùng lý do revision lạ). Ảnh cũ
không biết ``scope_kind`` nên trên lần xét ``list`` nó chỉ ĐỌC được: thay điểm sàn và huỷ lần xét bị trigger
``trg_admission_review_session_scope_guard`` chặn (ảnh cũ không đặt dấu ``qlts.review_scope_aware``), chạy kiểm bị
``trg_admission_review_run_scope_guard`` chặn (nếu không, nó đọc cả năm), ghi lựa chọn trên lượt ``list`` bị 409 vì nhãn luật khác. Chạy
kiểm TOÀN NĂM bằng ảnh cũ cũng bị chặn khi năm ấy đã có lượt xong của một lần xét ``list``, kể cả đã huỷ (câu đọc của ảnh cũ không lọc
phạm vi nên sẽ ghi nhầm cờ; danh sách có thể bị huỷ giữa lúc nó đọc và lúc nó ghi); mọi ca bị chặn là 500 và không ghi gì. Hai route
xem lần xét ở ảnh cũ vẫn đòi Admin ngay trong mã nên các dòng Casbin ở lại không mở thêm quyền. Danh sách, điểm sàn, Quyết định cũ và kết quả còn nguyên để dùng tiếp khi lên lại bản mới.
"""

import hashlib
import os
from typing import Optional, Sequence, Union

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
#: SQLSTATE: CSDL có MỘT PHẦN đối tượng của S1 — không phải kết quả của migration này ⇒ dừng để người vận hành xem.
SQLSTATE_HALF_INSTALLED = "QLC33"
#: SQLSTATE: bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc bị bảng trùng tên che ⇒ dừng, không đổi gì.
SQLSTATE_BASE_MISSING = "QLC34"
#: SQLSTATE: vừa cài xong mà có đối tượng không đúng định nghĩa, hoặc vừa gỡ xong mà còn đối tượng ⇒ rollback trọn.
SQLSTATE_INSTALL_MISMATCH = "QLC35"
DOWNGRADE_FLAG = "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED"

#: MỌI bảng CÓ SẴN mà migration gọi bằng tên trần — ĐÚNG thứ tự khoá (cả nâng lẫn hạ cấp). Bảng nào không bị khoá thì phiên khác dời đi
#: được sau lần kiểm cuối, và tên trần rơi xuống bảng tạm trùng tên: sáu dòng quyền chèn và đếm đủ trên bảng tạm (Codex lần 7 Z3).
LOCKS = (
    ("user", "SHARE ROW EXCLUSIVE"),
    ("admission_review_session", "ACCESS EXCLUSIVE"),
    ("admission_review_run", "SHARE ROW EXCLUSIVE"),
    ("admission_profile", "SHARE ROW EXCLUSIVE"),
    ("casbin_rule", "ROW EXCLUSIVE"),
)
BASE_TABLES = tuple(table for table, _ in LOCKS)
NEW_TABLE = "admission_review_session_member"

# ---------------------------------------------------------------------------------------------------------------------
# 1. Cột + CHECK của bảng có sẵn (theo model).
# ---------------------------------------------------------------------------------------------------------------------
ALTER_SESSION = (
    "ALTER TABLE admission_review_session ADD COLUMN scope_kind VARCHAR(10) DEFAULT 'year' NOT NULL",
    "ALTER TABLE admission_review_session ADD COLUMN old_decision_number VARCHAR(100)",
    "ALTER TABLE admission_review_session ADD COLUMN old_decision_date DATE",
    "ALTER TABLE admission_review_session ADD CONSTRAINT ck_admission_review_session_scope_kind "
    "CHECK (scope_kind = 'year' OR scope_kind = 'list')",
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
    IF OLD.scope_kind = 'list' AND current_setting('qlts.review_scope_aware', true) IS DISTINCT FROM '1' THEN
        RAISE EXCEPTION 'admission_review_session theo danh sach chi ban ung dung biet pham vi moi sua duoc'
            USING ERRCODE = 'QLC30';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_RUN_SCOPE_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_run_scope_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_scope text;
    v_year integer;
BEGIN
    SELECT s.scope_kind, s.academic_year INTO v_scope, v_year
      FROM admission_review_session s
     WHERE s.id = NEW.session_id;
    IF v_scope IS NOT NULL AND coalesce(NEW.inputs ->> 'scope_kind', 'year') <> v_scope THEN
        RAISE EXCEPTION 'admission_review_run khac pham vi voi lan xet'
            USING ERRCODE = 'QLC30';
    END IF;
    IF v_scope = 'year' AND current_setting('qlts.review_scope_aware', true) IS DISTINCT FROM '1' THEN
        IF EXISTS (
            SELECT 1
              FROM admission_review_session o
              JOIN admission_review_run r ON r.session_id = o.id
             WHERE o.academic_year = v_year AND o.scope_kind = 'list' AND r.status = 'done'
        ) THEN
            RAISE EXCEPTION 'admission_review_run toan nam cua ban ung dung khong biet pham vi se lan ket qua cua danh sach'
                USING ERRCODE = 'QLC30';
        END IF;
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
    """
CREATE TRIGGER trg_admission_review_run_scope_guard
BEFORE INSERT ON admission_review_run
FOR EACH ROW EXECUTE FUNCTION admission_review_run_scope_guard()
""",
)

STATEMENTS = (SQL_FN_MEMBER_GUARD, SQL_FN_SESSION_SCOPE_GUARD, SQL_FN_RUN_SCOPE_GUARD, *SQL_TRIGGERS)
FUNCTION_SIGNATURES = (
    "admission_review_session_member_guard()",
    "admission_review_session_scope_guard()",
    "admission_review_run_scope_guard()",
)

# ---------------------------------------------------------------------------------------------------------------------
# 3b. Phần S1 đã có trong CSDL chưa — so ĐỊNH NGHĨA từng đối tượng, không chỉ so tên (Codex lần 2 R4, lần 3 V3): trigger bị tắt / gắn sai
#     sự kiện / gọi hàm khác, chỉ mục chống trùng bị thay bằng chỉ mục thường cùng tên, CHECK nới ra… đều là "có tên mà hàng rào đã mất".
# ---------------------------------------------------------------------------------------------------------------------
def _function_definition(create_sql: str) -> str:
    """``ngôn ngữ|độ biến động|security definer|md5(thân)`` của hàm trong câu ``CREATE FUNCTION`` ở trên, đúng dạng :data:`ACTUAL_OBJECTS`
    đọc ra. Độ biến động phải là ``v``: hàm ``STABLE`` hỏi CSDL bằng ảnh chụp của câu gọi nó, không thấy thứ vừa commit trước đó."""
    body = create_sql.split("$$")[1]
    return "plpgsql|v|f|%s" % hashlib.md5(body.encode("utf-8"), usedforsecurity=False).hexdigest()


#: ``(loại, tên, định nghĩa)`` của MỌI đối tượng S1, đúng chữ PostgreSQL 16 in ra (production, CI và máy phát triển cùng ``postgres:16``).
#: Chữ ấy phải giữ nguyên qua một vòng sao lưu / khôi phục (dựng lại từ chính định nghĩa đã in): ``test_s1_migration.py`` khoá.
#: Lần cài đầu cũng so với bảng này trước khi xong ⇒ PostgreSQL in khác chữ thì cả lần cài dừng (fail-closed, không để lại gì).
EXPECTED_OBJECTS = (
    ("table", "admission_review_session_member", "r|p|f"),
    ("sequence", "admission_review_session_member_id_seq", "S|p|integer|1|1|1|2147483647|1|f OWNED"),
    ("column", "admission_review_session.scope_kind", "character varying(10) NOT NULL DEFAULT 'year'::character varying"),
    ("column", "admission_review_session.old_decision_number", "character varying(100)"),
    ("column", "admission_review_session.old_decision_date", "date"),
    (
        "column", "admission_review_session_member.id",
        "integer NOT NULL DEFAULT nextval('admission_review_session_member_id_seq'::regclass)",
    ),
    ("column", "admission_review_session_member.session_id", "integer NOT NULL"),
    ("column", "admission_review_session_member.academic_year", "integer NOT NULL"),
    ("column", "admission_review_session_member.profile_id", "integer NOT NULL"),
    ("column", "admission_review_session_member.added_by_user_id", "integer NOT NULL"),
    ("column", "admission_review_session_member.added_at", "timestamp with time zone NOT NULL DEFAULT now()"),
    ("column", "admission_review_session_member.removed_by_user_id", "integer"),
    ("column", "admission_review_session_member.removed_at", "timestamp with time zone"),
    ("column", "admission_review_session_member.remove_reason", "text"),
    (
        "constraint", "ck_admission_review_session_scope_kind",
        "CHECK ((((scope_kind)::text = 'year'::text) OR ((scope_kind)::text = 'list'::text)))",
    ),
    (
        "constraint", "ck_admission_review_session_old_decision_pair",
        "CHECK ((((old_decision_number IS NULL) = (old_decision_date IS NULL)) AND ((old_decision_number IS NULL) OR "
        "(btrim((old_decision_number)::text) <> ''::text))))",
    ),
    (
        "constraint", "ck_admission_review_session_old_decision_scope",
        "CHECK ((((scope_kind)::text = 'list'::text) OR (old_decision_number IS NULL)))",
    ),
    ("constraint", "admission_review_session_member_pkey", "PRIMARY KEY (id)"),
    (
        "constraint", "ck_admission_review_session_member_removed",
        "CHECK ((((removed_at IS NULL) AND (removed_by_user_id IS NULL) AND (remove_reason IS NULL)) OR ((removed_at IS NOT NULL) AND "
        "(removed_by_user_id IS NOT NULL) AND (remove_reason IS NOT NULL) AND (btrim(remove_reason) <> ''::text))))",
    ),
    (
        "constraint", "fk_admission_review_session_member_session",
        "FOREIGN KEY (session_id, academic_year) REFERENCES admission_review_session(id, academic_year) ON DELETE RESTRICT",
    ),
    (
        "constraint", "fk_admission_review_session_member_profile",
        "FOREIGN KEY (profile_id) REFERENCES admission_profile(id) ON DELETE RESTRICT",
    ),
    (
        "constraint", "fk_admission_review_session_member_added_by",
        'FOREIGN KEY (added_by_user_id) REFERENCES "user"(id) ON DELETE RESTRICT',
    ),
    (
        "constraint", "fk_admission_review_session_member_removed_by",
        'FOREIGN KEY (removed_by_user_id) REFERENCES "user"(id) ON DELETE RESTRICT',
    ),
    (
        "index", "admission_review_session_member_pkey",
        "CREATE UNIQUE INDEX admission_review_session_member_pkey ON admission_review_session_member USING btree (id)",
    ),
    (
        "index", "uq_admission_review_session_member_active",
        "CREATE UNIQUE INDEX uq_admission_review_session_member_active ON admission_review_session_member USING btree "
        "(session_id, profile_id) WHERE (removed_at IS NULL)",
    ),
    (
        "index", "ix_admission_review_session_member_session",
        "CREATE INDEX ix_admission_review_session_member_session ON admission_review_session_member USING btree (session_id, id)",
    ),
    (
        "index", "ix_admission_review_session_member_profile",
        "CREATE INDEX ix_admission_review_session_member_profile ON admission_review_session_member USING btree (profile_id)",
    ),
    (
        "index", "ix_admission_review_session_member_added_by_user_id",
        "CREATE INDEX ix_admission_review_session_member_added_by_user_id ON admission_review_session_member USING btree "
        "(added_by_user_id)",
    ),
    (
        "index", "ix_admission_review_session_member_removed_by_user_id",
        "CREATE INDEX ix_admission_review_session_member_removed_by_user_id ON admission_review_session_member USING btree "
        "(removed_by_user_id)",
    ),
    ("function", "admission_review_session_member_guard()", _function_definition(SQL_FN_MEMBER_GUARD)),
    ("function", "admission_review_session_scope_guard()", _function_definition(SQL_FN_SESSION_SCOPE_GUARD)),
    ("function", "admission_review_run_scope_guard()", _function_definition(SQL_FN_RUN_SCOPE_GUARD)),
    (
        "trigger", "trg_admission_review_session_member_guard",
        "CREATE TRIGGER trg_admission_review_session_member_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_session_member "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_member_guard()",
    ),
    (
        "trigger", "trg_admission_review_session_scope_guard",
        "CREATE TRIGGER trg_admission_review_session_scope_guard BEFORE UPDATE ON admission_review_session "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_scope_guard()",
    ),
    (
        "trigger", "trg_admission_review_run_scope_guard",
        "CREATE TRIGGER trg_admission_review_run_scope_guard BEFORE INSERT ON admission_review_run "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_run_scope_guard()",
    ),
)
INSTALLED_TOTAL = len(EXPECTED_OBJECTS)

#: Ba bảng ở ĐÚNG lược đồ đã ghim (:data:`PIN_SEARCH_PATH` đặt nó đầu đường tìm). Viết đủ tiền tố: tên trần thì khi S1 chưa cài, một bảng
#: tạm trùng tên trên chính kết nối này bị nhận nhầm là bảng của S1.
_SESSION, _MEMBER, _RUN = (
    "to_regclass(quote_ident(current_schema()) || '.%s')" % name
    for name in ("admission_review_session", "admission_review_session_member", "admission_review_run")
)
#: Ba hàm cũng vậy: tra bằng tên trần thì một hàm trùng tên, trùng thân dựng lên ở ``pg_catalog`` giữa lúc cài được nhận thay hàm của S1.
#: Tên lấy từ ``proname``, không từ ``regprocedure``: hàm bị che thì ``regprocedure`` in kèm lược đồ, trượt phép nối theo tên, và hạ cấp đếm
#: ra 0 đối tượng trong khi hàm thật còn đó (Codex lần 9 U1). Bị che thì định nghĩa mang đuôi ``SHADOWED``: trigger sẽ gọi hàm kia.
_FUNCTIONS = ", ".join("to_regprocedure(quote_ident(current_schema()) || '.%s')" % name for name in FUNCTION_SIGNATURES)
#: Dãy số của cột ``id`` cũng là một đối tượng: mặc định của cột chỉ in TÊN, nên một bảng thường mang đúng tên ấy vẫn cho ra chữ y hệt
#: (Codex lần 10 W1). ``OWNED`` = thuộc cột ``id``, tức gỡ bảng thì nó đi theo; tra ``pg_depend`` vì
#: ``pg_get_serial_sequence`` tự báo lỗi khi bảng đã mất, đúng lúc cần đếm dãy số còn sót.
_SEQUENCE = "to_regclass(quote_ident(current_schema()) || '.admission_review_session_member_id_seq')"
#: Đối tượng ĐANG CÓ trên ba bảng, cùng dạng với :data:`EXPECTED_OBJECTS`. Không hiệu lực thì định nghĩa mang thêm đuôi (``INVALID`` /
#: ``DISABLED``) ⇒ không bao giờ khớp: chỉ mục hỏng; trigger tắt hoặc chỉ chạy ở bản sao; khoá ngoại bị tắt trigger hệ thống. ``NOT VALID``
#: của ràng buộc do chính PostgreSQL in ra. Cột mang thêm ``COLLATE`` khi khác mặc định của kiểu (collation không phân biệt hoa thường thì
#: CHECK nhận cả ``LIST`` mà chữ của CHECK không đổi) và ``GENERATED`` / ``IDENTITY`` khi giá trị do CSDL tự sinh.
#: Chạy khi ``search_path`` đã ghim về đúng lược đồ của S1 (:data:`PIN_SEARCH_PATH`): đối tượng nhà in không tiền tố, đối tượng lược đồ
#: khác luôn in kèm tên lược đồ.
ACTUAL_OBJECTS = f"""SELECT 'table'::text AS kind, r.relname::text AS name,
           concat_ws('|', r.relkind, r.relpersistence, r.relrowsecurity) AS definition
      FROM pg_class r
     WHERE r.oid = {_MEMBER}
    UNION ALL
    SELECT 'sequence', r.relname::text,
           concat_ws('|', r.relkind, r.relpersistence, q.seqtypid::regtype, q.seqstart, q.seqincrement, q.seqmin, q.seqmax, q.seqcache,
                     q.seqcycle)
           || CASE WHEN EXISTS (
               SELECT 1 FROM pg_depend d JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
                WHERE d.classid = 'pg_class'::regclass AND d.objid = r.oid AND d.deptype = 'a'
                  AND d.refclassid = 'pg_class'::regclass AND d.refobjid = {_MEMBER} AND a.attname = 'id'
           ) THEN ' OWNED' ELSE '' END
      FROM pg_class r
      LEFT JOIN pg_sequence q ON q.seqrelid = r.oid
     WHERE r.oid = {_SEQUENCE}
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
     WHERE a.attrelid IN ({_SESSION}, {_MEMBER})
       AND a.attnum > 0 AND NOT a.attisdropped
    UNION ALL
    SELECT 'constraint', k.conname::text,
           pg_get_constraintdef(k.oid) || CASE WHEN EXISTS (
               SELECT 1 FROM pg_trigger t WHERE t.tgconstraint = k.oid AND t.tgenabled NOT IN ('O', 'A')
           ) THEN ' DISABLED' ELSE '' END
      FROM pg_constraint k
     WHERE k.conrelid IN ({_SESSION}, {_MEMBER})
    UNION ALL
    SELECT 'index', r.relname::text,
           replace(pg_get_indexdef(i.indexrelid), quote_ident(current_schema()) || '.', '')
           || CASE WHEN i.indisvalid AND i.indisready THEN '' ELSE ' INVALID' END
      FROM pg_index i
      JOIN pg_class r ON r.oid = i.indexrelid
     WHERE i.indrelid = {_MEMBER}
    UNION ALL
    SELECT 'function', p.proname || '()',
           concat_ws('|', l.lanname, p.provolatile, p.prosecdef, array_to_string(p.proconfig, ','), md5(p.prosrc))
           || CASE WHEN pg_function_is_visible(p.oid) THEN '' ELSE ' SHADOWED' END
      FROM pg_proc p
      JOIN pg_language l ON l.oid = p.prolang
     WHERE p.oid IN ({_FUNCTIONS})
    UNION ALL
    SELECT 'trigger', t.tgname::text,
           replace(pg_get_triggerdef(t.oid), quote_ident(current_schema()) || '.', '')
           || CASE WHEN t.tgenabled IN ('O', 'A') THEN '' ELSE ' DISABLED' END
      FROM pg_trigger t
     WHERE NOT t.tgisinternal
       AND t.tgrelid IN ({_MEMBER}, {_SESSION},
                         {_RUN})"""


#: Ghim ``search_path`` về lược đồ đang giữ bảng lần xét, trong SUỐT câu ``DO`` (so định nghĩa, cài, gỡ). Không ghim thì phép so phụ thuộc
#: cấu hình máy: lược đồ khác đứng trước mà có dãy số trùng tên ⇒ PostgreSQL in dãy số của S1 kèm ``public.`` và bản cài đúng bị báo lệch;
#: ngược lại, mặc định trỏ sang dãy số của lược đồ ấy lại in không tiền tố và khớp nhầm. Bảng mới cũng sẽ rơi sang lược đồ khác.
#: ``pg_temp`` phải nêu rõ và đứng CUỐI: không nêu thì PostgreSQL luôn tra nó TRƯỚC, một dãy số tạm trùng tên trên chính kết nối này cũng
#: làm bản cài đúng bị báo lệch. Cùng lẽ ấy, lược đồ được tìm qua danh mục chứ không qua ``to_regclass``: bảng tạm trùng tên không được
#: nhận là bảng lần xét, và tên bảng danh mục viết đủ tiền tố.
#: Không thấy bảng lần xét ⇒ đường tìm RỖNG (``set_config`` với NULL lại trả về mặc định của máy) ⇒ :data:`BASE_CHECK` dừng.
PIN_SEARCH_PATH = (
    "PERFORM set_config('search_path', coalesce((SELECT quote_ident(s.name) || ', pg_temp' "
    "FROM unnest(current_schemas(false)) WITH ORDINALITY AS s(name, ord) "
    "JOIN pg_catalog.pg_namespace n ON n.nspname = s.name "
    "JOIN pg_catalog.pg_class r ON r.relnamespace = n.oid AND r.relname = 'admission_review_session' "
    "AND r.relkind IN ('r', 'p') AND r.relpersistence <> 't' "
    "ORDER BY s.ord LIMIT 1), ''), true)"
)
#: ``quote_all_identifiers`` bật ở máy chủ / CSDL / vai thì PostgreSQL in mọi tên kèm dấu nháy ⇒ bản cài đúng cũng bị báo lệch.
PIN_SETTINGS = (PIN_SEARCH_PATH, "PERFORM set_config('quote_all_identifiers', 'off', true)")
#: Trả lại trước khi ra khỏi câu ``DO``: ``set_config(…, true)`` sống tới hết giao dịch, mà câu sau có thể cùng giao dịch.
UNPIN_SETTINGS = (
    "PERFORM set_config('quote_all_identifiers', v_quote_all, true)",
    "PERFORM set_config('search_path', v_search_path, true)",
)
_DECLARE_PIN = """v_search_path text := current_setting('search_path');
    v_quote_all text := current_setting('quote_all_identifiers');"""

#: Đủ bảng nền là bảng THẬT ở lược đồ đã ghim, VÀ tên trần của từng bảng trỏ đúng vào nó. Bảng thật vắng thì tên trần rơi xuống bảng tạm
#: trùng tên trên chính kết nối này (Codex lần 6 Y3); bảng thật còn đó mà ``pg_catalog`` có bảng trùng tên thì tên trần ra bảng ấy, vì
#: PostgreSQL luôn tra ``pg_catalog`` trước đường tìm (Codex lần 8 T1). Không đưa ``pg_catalog`` ra sau lược đồ nhà: khi ấy một hàm trùng
#: tên hàm có sẵn (``now``, ``btrim``) lại đứng trước hàm thật.
#: Bảng và dãy số MỚI của S1 thì chưa chắc đã có, nên chỉ đòi ``pg_catalog`` không có thứ trùng tên: có thì các câu gỡ trúng nhầm bảng kia,
#: và mặc định trỏ sang dãy số kia in ra y hệt mặc định đúng.
BASE_CHECK = (
    """SELECT string_agg(x.name, ', ' ORDER BY x.name) INTO v_diff
      FROM (
        SELECT b.name FROM unnest(ARRAY[%s]) AS b(name)
         WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_class r JOIN pg_catalog.pg_namespace n ON n.oid = r.relnamespace
             WHERE n.nspname = current_schema() AND r.relname = b.name AND r.relkind IN ('r', 'p') AND r.relpersistence <> 't'
               AND r.oid = to_regclass(quote_ident(b.name))
         )
        UNION ALL
        SELECT 'pg_catalog.' || r.relname FROM pg_catalog.pg_class r
         WHERE r.relnamespace = 'pg_catalog'::regnamespace AND r.relname IN ('%s', '%s_id_seq')
      ) AS x(name)"""
    % (", ".join("'%s'" % name for name in BASE_TABLES), NEW_TABLE, NEW_TABLE),
    """IF v_diff IS NOT NULL THEN
        RAISE EXCEPTION 's1list20261223: bang nen vang mat hoac bi bang trung ten che - dung, khong doi gi'
            USING ERRCODE = '%s', DETAIL = v_diff;
    END IF"""
    % SQLSTATE_BASE_MISSING,
)


def _literal(value: str) -> str:
    """Chỉ cho chữ viết sẵn trong tệp này (:data:`EXPECTED_OBJECTS` — không có dấu ``\\``); giá trị đọc từ CSDL thì dùng tham số."""
    return "'%s'" % value.replace("'", "''")


_EXPECTED_ROWS = ",\n        ".join("(%s)" % ", ".join(_literal(v) for v in row) for row in EXPECTED_OBJECTS)
#: ``n_present`` = số đối tượng mang tên của S1; ``v_diff`` = những cái thiếu / khác định nghĩa (loại + tên, cho câu lỗi), NULL khi đủ và
#: đúng cả; ``v_present`` = tên những cái đang có. ``n_present = 0`` ⇒ chưa cài; ``v_diff IS NULL`` ⇒ đã cài; còn lại ⇒ dừng.
INSTALLED_STATE = f"""WITH expected(kind, name, definition) AS (VALUES
        {_EXPECTED_ROWS}
    ), actual AS (
    {ACTUAL_OBJECTS}
    )
    SELECT count(a.name),
           string_agg(e.kind || ' ' || e.name || CASE WHEN a.name IS NULL THEN ': thiếu' ELSE ': khác định nghĩa' END, '; '
                      ORDER BY e.kind, e.name) FILTER (WHERE a.definition IS DISTINCT FROM e.definition),
           string_agg(e.kind || ' ' || e.name, '; ' ORDER BY e.kind, e.name) FILTER (WHERE a.name IS NOT NULL)
      INTO n_present, v_diff, v_present
      FROM expected e LEFT JOIN actual a ON a.kind = e.kind AND a.name = e.name"""

# ---------------------------------------------------------------------------------------------------------------------
# 4. Casbin — chép CỨNG (migration không phụ thuộc mã ứng dụng đang đổi). Cán bộ ALLOW; Quản lý / Kế toán kế thừa cán bộ; Admin
#    wildcard. Lớp chặn thật là cổng ``require_review_viewer`` (404 cho người chưa gán quyền Ban thư ký).
#    Câu chèn viết LITERAL từng dòng (không ghép chuỗi) để ``tests/unit/test_casbin_migration_con_cua_mau.py`` ĐỌC được bằng máy;
#    trong ``NOT EXISTS`` / câu đếm, tên vai viết ``concat`` để chỉ có ĐÚNG sáu chỗ ghi quyền mang chữ vai.
# ---------------------------------------------------------------------------------------------------------------------
CASBIN_POLICIES = (
    ("role:officer", "/api/admission-config/review-sessions", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members/export", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members/{member_id}", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/members/search", "POST", "allow"),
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
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/members/search', 'POST', 'allow', '_s1list20261223_review_list', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/members/search' AND c.v2 = 'POST' AND c.v3 = 'allow'
     )""",
)
CASBIN_CHECK = (
    """SELECT count(DISTINCT (c.v1, c.v2)) INTO n_casbin
      FROM casbin_rule c
     WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v3 = 'allow'
       AND (c.v1, c.v2) IN (
            ('/api/admission-config/review-sessions', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}/members', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}/members/export', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}/members/{member_id}', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}/members/search', 'POST')
       )""",
    """IF n_casbin <> 6 THEN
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


class S1ListHalfInstalled(RuntimeError):
    """CSDL có đối tượng của S1 nhưng thiếu, hoặc có cái khác định nghĩa — không cài thêm, không gỡ bớt."""


class S1ListBaseMissing(RuntimeError):
    """Bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc bị một bảng trùng tên che — không đổi gì."""


class S1ListInstallMismatch(RuntimeError):
    """Vừa cài xong mà có đối tượng không đúng định nghĩa, hoặc vừa gỡ xong mà còn đối tượng — đã rollback trọn."""


def _error_field(e: DBAPIError, *names: str) -> str:
    orig = getattr(e, "orig", None)
    for o in (orig, getattr(orig, "__cause__", None)):
        for a in names:
            v = getattr(o, a, None)
            if isinstance(v, str) and v:
                return v
    return ""


def _join(*groups: Sequence[str]) -> str:
    """Nối các câu SQL (mỗi câu một phần tử) thành thân của một khối ``DO``."""
    return ";\n    ".join(s.strip() for group in groups for s in group)


def _before() -> str:
    """Phần đầu chung của hai chiều: ghim, đòi đủ bảng nền, khoá theo :data:`LOCKS`, rồi đọc phần S1 đang có. Hỏi bảng nền HAI lần: trước
    khoá để câu lỗi nêu được tên bảng thiếu; sau khoá vì chỉ khi ấy bảng mới không thể bị đổi tên hay dời lược đồ nữa. Câu khoá viết đủ tên
    lược đồ: khoá bằng tên trần đúng lúc bảng thật vắng mặt thì giữ nhầm bảng tạm, và bảng thật về kịp trước lần hỏi sau thì không ai biết."""
    locks = tuple(
        "EXECUTE format('LOCK TABLE %%I.%%I IN %s MODE', current_schema(), '%s')" % (mode, table) for table, mode in LOCKS
    )
    lock_timeout = "PERFORM set_config('lock_timeout', '%s', true)" % LOCK_TIMEOUT
    return _join(PIN_SETTINGS, BASE_CHECK, (lock_timeout,), locks, BASE_CHECK, (INSTALLED_STATE,))


def _after() -> str:
    """Phần cuối chung của hai chiều: hỏi bảng nền LẦN CUỐI rồi trả lại cấu hình. Bảng trùng tên có thể được dựng ở ``pg_catalog`` sau lần hỏi
    trước; câu nào đã trúng nó thì giao dịch này còn giữ khoá trên nó, nên nó chưa thể biến mất trước lần hỏi này."""
    return _join(BASE_CHECK, UNPIN_SETTINGS)


def _upgrade_sql() -> str:
    install = _join(ALTER_SESSION, CREATE_TABLES, CREATE_INDEXES, STATEMENTS)
    casbin = _join(CASBIN_INSERTS, CASBIN_CHECK)
    return f"""
DO $s1_list$
DECLARE
    {_DECLARE_PIN}
    v_diff text;
    v_present text;
    n_present bigint;
    n_casbin bigint;
BEGIN
    {_before()};
    IF n_present = 0 THEN
    {install};
    {INSTALLED_STATE};
        IF v_diff IS NOT NULL THEN
            RAISE EXCEPTION 's1list20261223: vua cai xong ma sai dinh nghia - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = v_diff;
        END IF;
    ELSIF v_diff IS NOT NULL THEN
        RAISE EXCEPTION 's1list20261223: do dang, co % doi tuong - dung, khong cai them', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = v_diff;
    ELSE
        RAISE NOTICE 's1list20261223: luoc do da cai du tu lan truoc, bo qua phan cai';
    END IF;
    {casbin};
    {_after()};
    RAISE NOTICE 's1list20261223: lan xet theo danh sach da cai';
END
$s1_list$
"""


def _known_error(e: DBAPIError, direction: str) -> Optional[RuntimeError]:
    """Lỗi mang SQLSTATE của migration này ⇒ lỗi nói rõ phải xem gì, ``None`` nếu là lỗi khác. ``detail`` do chính câu ``DO`` soạn: chỉ
    tên bảng / đối tượng trong hằng của tệp này, không dữ liệu. Mọi ca: câu ``DO`` đã rollback trọn.

    Nơi gọi phải ném lỗi này NGOÀI khối ``except``: ném bên trong thì lỗi CSDL còn treo ở ``__context__`` và lớp che của ``env.py``
    thay mọi chữ trùng ``detail`` ⇒ mất đúng danh sách tên."""
    state, detail = _error_field(e, "sqlstate", "pgcode"), _error_field(e, "detail")
    head = "%s s1list20261223 dừng: " % direction
    if state == _SQLSTATE_LOCK_TIMEOUT:
        return UpgradeLockTimeout(
            head + "chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh." % LOCK_TIMEOUT
        )
    if state == SQLSTATE_BASE_MISSING:
        return S1ListBaseMissing(
            head + "có bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc pg_catalog có bảng / dãy số trùng tên. Không đổi gì — xem lại "
            "CSDL trước khi chạy lại. Tên: %s." % detail
        )
    if state == SQLSTATE_HALF_INSTALLED:
        return S1ListHalfInstalled(
            head + "CSDL có phần S1 nhưng không đúng nguyên bản (cần đủ %d đối tượng đúng định nghĩa, hoặc không có gì). "
            "Không đổi gì — đối chiếu lược đồ bằng tay trước khi chạy lại. Lệch: %s." % (INSTALLED_TOTAL, detail)
        )
    if state == SQLSTATE_INSTALL_MISMATCH:
        what, label = (
            ("vừa gỡ xong mà phần S1 vẫn còn", "Còn lại") if direction == "Hạ cấp"
            else ("vừa cài xong mà có đối tượng không đúng định nghĩa", "Lệch")
        )
        return S1ListInstallMismatch(
            head + "%s. Đã hoàn tác toàn bộ thay đổi của lần chạy này — xem thứ gì trên máy này xen vào (event trigger, đối tượng trùng tên "
            "ở pg_catalog, bản PostgreSQL khác). %s lúc kiểm, trước khi hoàn tác: %s." % (what, label, detail)
        )
    if state == SQLSTATE_DOWNGRADE_DATA_PRESENT:
        return S1ListDataPresent(
            head + "đã có lần xét theo danh sách. Không gỡ gì. Lùi ảnh ứng dụng và giữ lược đồ, hoặc đặt "
            "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1 nếu thật sự muốn xoá."
        )
    return None


def upgrade() -> None:
    bind = op.get_bind()
    known = None
    try:
        # exec_driver_sql: thân hàm plpgsql có ``$$`` — không qua ``text()``.
        bind.exec_driver_sql(_upgrade_sql())
    except DBAPIError as e:
        known = _known_error(e, "Nâng cấp")
        if known is None:
            raise
    if known is not None:
        raise known


DROP_STATEMENTS = (
    "DROP TRIGGER trg_admission_review_session_member_guard ON admission_review_session_member",
    "DROP TABLE admission_review_session_member",
    "DROP FUNCTION admission_review_session_member_guard()",
    "DROP TRIGGER trg_admission_review_session_scope_guard ON admission_review_session",
    "DROP FUNCTION admission_review_session_scope_guard()",
    "DROP TRIGGER trg_admission_review_run_scope_guard ON admission_review_run",
    "DROP FUNCTION admission_review_run_scope_guard()",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_old_decision_scope",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_old_decision_pair",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_scope_kind",
    "ALTER TABLE admission_review_session DROP COLUMN old_decision_date",
    "ALTER TABLE admission_review_session DROP COLUMN old_decision_number",
    "ALTER TABLE admission_review_session DROP COLUMN scope_kind",
)


def _downgrade_sql() -> str:
    drops = _join(DROP_STATEMENTS)
    casbin = _join(CASBIN_DELETE)
    return f"""
DO $s1_list_down$
DECLARE
    {_DECLARE_PIN}
    v_diff text;
    v_present text;
    n_present bigint;
    n_sessions bigint;
    n_members bigint;
BEGIN
    {_before()};
    IF v_diff IS NULL THEN
        LOCK TABLE {NEW_TABLE} IN ACCESS EXCLUSIVE MODE;
        SELECT count(*) INTO n_sessions FROM admission_review_session WHERE scope_kind <> 'year';
        SELECT count(*) INTO n_members FROM {NEW_TABLE};
        IF n_sessions + n_members > 0 AND current_setting('s1_list.allow_drop_data', true) IS DISTINCT FROM '1' THEN
            RAISE EXCEPTION 's1list20261223 downgrade: con % lan xet theo danh sach, % dong danh sach - dung, khong go gi',
                n_sessions, n_members USING ERRCODE = '{SQLSTATE_DOWNGRADE_DATA_PRESENT}';
        END IF;
    {drops};
    {INSTALLED_STATE};
        IF n_present <> 0 THEN
            RAISE EXCEPTION 's1list20261223 downgrade: vua go xong ma con doi tuong - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = v_present;
        END IF;
    ELSIF n_present <> 0 THEN
        RAISE EXCEPTION 's1list20261223 downgrade: do dang, co % doi tuong - dung, khong go gi', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = v_diff;
    ELSE
        RAISE NOTICE 's1list20261223 downgrade: luoc do da go tu lan truoc, bo qua phan go';
    END IF;
    {casbin};
    {_after()};
END
$s1_list_down$
"""


def downgrade() -> None:
    """FAIL-CLOSED: đã có lần xét theo danh sách ⇒ dừng, trừ khi ``S1_LIST_DOWNGRADE_DROP_DATA_ENABLED=1``."""
    bind = op.get_bind()
    if os.environ.get(DOWNGRADE_FLAG) == "1":
        bind.exec_driver_sql("SELECT set_config('s1_list.allow_drop_data', '1', false)")
    known = None
    try:
        bind.exec_driver_sql(_downgrade_sql())
    except DBAPIError as e:
        known = _known_error(e, "Hạ cấp")
        if known is None:
            raise
    finally:
        bind.exec_driver_sql("SELECT set_config('s1_list.allow_drop_data', '', false)")
    if known is not None:
        raise known
