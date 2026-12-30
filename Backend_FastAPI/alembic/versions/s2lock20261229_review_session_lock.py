"""S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" — cột, ràng buộc, bảng số trên giấy, tám hàm, sáu trigger, ba dòng Casbin.

Revision ID: s2lock20261229
Revises: kpihist20261227
Create Date: 2026-12-29

Không đổi hàng nào đang có: cột mới để trống hoặc mang giá trị mặc định, và mọi lần xét, lượt, dòng, lựa chọn, dòng danh sách ghi trước đây đều
hợp lệ với CHECK mới.

MỘT câu ``DO`` làm TẤT CẢ (khuôn ``s1list20261223``; ``env.py`` chạy ``AUTOCOMMIT`` nên chỉ một câu mới là một giao dịch): hỏng ở bất kỳ bước nào
thì không còn gì dở dang, phiên bản Alembic chưa đổi, chạy lại được. Câu ``DO`` xong mà tiến trình chết trước khi Alembic kịp ghi phiên bản (câu
ghi ấy là một giao dịch KHÁC) thì lần chạy lại so từng đối tượng với :data:`EXPECTED_OBJECTS`.

Khác S1 ở một chỗ: bốn CHECK và hai hàm CÓ TỪ TRƯỚC bị thay chữ (:data:`REPLACED_OBJECTS`), nên "chưa cài" không phải là "không thấy cái nào".
Mười trigger có từ trước trên các bảng này không đổi chữ nhưng luật mới dựa vào chúng (:data:`KEPT_TRIGGERS`): thay chữ một hàm mà trigger gọi
nó đang tắt thì hàng rào vẫn không chạy. Chỉ nhận đúng hai trạng thái (:data:`INSTALLED_STATE`):

* CŨ: mọi đối tượng mới đều vắng, cả sáu đối tượng bị thay đang đúng chữ CŨ, mười trigger kia đủ và đang bật ⇒ cài;
* MỚI: đủ :data:`INSTALLED_TOTAL` đối tượng, đúng chữ mới ⇒ bỏ qua phần cài, vẫn bù và đếm dòng Casbin;
* khác cả hai ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_HALF_INSTALLED`), không đoán, không vá, câu lỗi nêu tên cái lệch.

Trong câu ấy:

0. ghim đường tìm về lược đồ đang giữ bảng lần xét, đòi đủ các bảng nền ở ĐÚNG lược đồ ấy; thiếu ⇒ ``RAISE`` (SQLSTATE
   :data:`SQLSTATE_BASE_MISSING`) trước khi đổi gì. ``lock_timeout`` 10 s rồi ``LOCK TABLE`` mọi bảng nền theo THỨ TỰ CỐ ĐỊNH, mỗi bảng lấy NGAY
   mức mà các câu bên dưới cần (:data:`UPGRADE_LOCKS`, :data:`DOWNGRADE_LOCKS`) để khỏi nâng khoá giữa chừng. Quá 10 s ⇒ rollback trọn, báo
   ``UpgradeLockTimeout``. Bảng điểm sàn không bị chạm nên không bị khoá.
1. cột, bảng ``admission_review_session_cap``, ràng buộc, chỉ mục (:data:`SCHEMA_STATEMENTS`): thêm cột có mặc định hằng, PostgreSQL chỉ sửa
   catalog, không viết lại bảng. Khoá ngoại của lần xét tới lượt khoá đứng sau UNIQUE của bảng lượt mà nó trỏ vào;
2. tám hàm (hai hàm thay chữ) và sáu trigger: chép NGUYÊN từ ``app/models/admission_review_lock_ddl.py``. Vừa cài xong thì so lại đủ định nghĩa;
   lệch ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_INSTALL_MISMATCH`) ⇒ rollback;
3. ba dòng Casbin cho Ban thư ký (:data:`CASBIN_POLICIES`, khoá bằng ``policy_templates.GD2C_S2_SECRETARY_OBJECTS``): chèn ``WHERE NOT EXISTS`` rồi
   đếm; lệch ⇒ ``RAISE`` (SQLSTATE :data:`SQLSTATE_CASBIN_COUNT`) ⇒ rollback. Đủ cả ba dù có route mở sau: dòng thừa không mở được gì.

``tests/unit/test_s2_khoa_ddl_lockin.py`` so chữ với model và tệp DDL; ``tests/integration/test_s2_khoa_migration.py`` so lược đồ thật.

``downgrade``: FAIL-CLOSED. Còn lần xét đang khoá, dấu mở khoá, lượt đề xuất / lượt khoá, lựa chọn loại mới, dòng số trên giấy, dấu "đưa nhầm",
hoặc dòng kết quả có số chỗ của nhóm bằng điểm (chỉ cần "Kiểm hồ sơ" một lần là có thể có) ⇒ DỪNG, không gỡ gì, câu lỗi nêu từng số (SQLSTATE
:data:`SQLSTATE_DOWNGRADE_DATA_PRESENT`), trừ khi đặt ``S2_LOCK_DOWNGRADE_DROP_DATA_ENABLED=1`` (cờ CHO PHÉP, mặc định tắt, đúng chữ ``1``; đọc
ở đúng lượt chạy, không qua cấu hình của phiên CSDL). Có cờ thì xoá ĐỦ để các CHECK cũ gắn lại được, và lượt kiểm nào mất số chỗ thì thành lượt
của bộ luật cũ (:data:`PURGE_DATA`). Hạ cấp trả lại NGUYÊN chữ cũ của bốn CHECK và hai hàm: thiếu một chữ thì chính ``s1list20261223`` từ chối
hạ tiếp.

Lùi production khi CHƯA có dữ liệu nào ở trên: hạ Alembic về ``kpihist20261227`` bằng ảnh MỚI trước, rồi mới lùi ảnh (ảnh cũ chạy
``alembic upgrade head`` lúc khởi động, gặp revision lạ ⇒ không khởi động).

Lùi production khi ĐÃ có dữ liệu ấy: mở khoá hết các lần xét TRƯỚC (ảnh cũ không đếm chỗ đang giữ, không chặn thao tác trên em đang giữ chỗ), rồi
lùi ảnh và GIỮ lược đồ, ``RUN_MIGRATIONS_ON_STARTUP=false``. Câu ghi của ảnh cũ vẫn chạy trên lược đồ này; số trên giấy, lựa chọn, danh sách còn
nguyên để dùng tiếp khi lên lại bản mới.
"""

import hashlib
import os
import re
from typing import Optional, Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "s2lock20261229"
down_revision: Union[str, None] = "kpihist20261227"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
# SQLSTATE riêng cho năm điểm dừng: ``env.py`` che chữ lỗi CSDL, chỉ giữ mã.
#: Đếm dòng Casbin sau khi chèn lệch số cần.
SQLSTATE_CASBIN_COUNT = "QLC46"
#: Hạ cấp khi còn dữ liệu của bước khoá.
SQLSTATE_DOWNGRADE_DATA_PRESENT = "QLC47"
#: CSDL không ở trạng thái cũ, cũng không ở trạng thái mới.
SQLSTATE_HALF_INSTALLED = "QLC48"
#: Bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc bị bảng trùng tên che.
SQLSTATE_BASE_MISSING = "QLC49"
#: Vừa cài hoặc vừa gỡ xong mà lược đồ không đúng như mong đợi.
SQLSTATE_INSTALL_MISMATCH = "QLC50"
DOWNGRADE_FLAG = "S2_LOCK_DOWNGRADE_DROP_DATA_ENABLED"

#: MỌI bảng CÓ SẴN mà migration gọi bằng tên trần, ĐÚNG thứ tự khoá (cả hai chiều). Mức ở đây là mức chính các câu bên dưới xin: khoá ngoại mới
#: và trigger mới đòi ``SHARE ROW EXCLUSIVE`` ở bảng được trỏ tới / bảng mang trigger; ``ALTER TABLE`` đòi ``ACCESS EXCLUSIVE``.
UPGRADE_LOCKS = (
    ("user", "SHARE ROW EXCLUSIVE"),
    ("offering_academic_info", "SHARE ROW EXCLUSIVE"),
    ("admission_quota_table", "SHARE ROW EXCLUSIVE"),
    ("admission_review_session", "ACCESS EXCLUSIVE"),
    ("admission_review_session_member", "ACCESS EXCLUSIVE"),
    ("admission_review_run", "ACCESS EXCLUSIVE"),
    ("admission_review_row", "ACCESS EXCLUSIVE"),
    ("admission_review_selection", "ACCESS EXCLUSIVE"),
    ("casbin_rule", "ROW EXCLUSIVE"),
)
#: Gỡ khoá ngoại và gỡ trigger đòi khoá đọc của cả ba bảng đầu, nặng hơn lúc cài một bậc.
DOWNGRADE_LOCKS = tuple((table, "ROW EXCLUSIVE" if table == "casbin_rule" else "ACCESS EXCLUSIVE") for table, _ in UPGRADE_LOCKS)
BASE_TABLES = tuple(table for table, _ in UPGRADE_LOCKS)
NEW_TABLE = "admission_review_session_cap"

# ---------------------------------------------------------------------------------------------------------------------
# 1. Cột, bảng, ràng buộc, chỉ mục. Migration KHÔNG import mã ứng dụng.
# ---------------------------------------------------------------------------------------------------------------------
SCHEMA_STATEMENTS = (
    """
ALTER TABLE admission_review_session
    ADD COLUMN lock_run_id integer,
    ADD COLUMN locked_by_user_id integer,
    ADD COLUMN locked_at timestamp with time zone,
    ADD COLUMN unlocked_by_user_id integer,
    ADD COLUMN unlocked_at timestamp with time zone,
    ADD COLUMN unlock_reason text
""",
    """
ALTER TABLE admission_review_run
    ADD COLUMN based_on_run_id integer,
    ADD COLUMN selection_cutoff_id integer
""",
    """
ALTER TABLE admission_review_row
    ADD COLUMN seat_ties jsonb NOT NULL DEFAULT '{}',
    ADD COLUMN outcome varchar(20),
    ADD COLUMN decision_source varchar(20),
    ADD COLUMN selection_ids integer[],
    ADD COLUMN final_choice_id integer,
    ADD COLUMN final_offering_academic_info_id integer,
    ADD COLUMN final_offering_id integer,
    ADD COLUMN final_admission_path_id integer,
    ADD COLUMN final_review_total numeric(5, 2)
""",
    """
ALTER TABLE admission_review_session_member
    ADD COLUMN removed_as_mistake boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT ck_admission_review_session_member_mistake CHECK (removed_as_mistake = false OR removed_at IS NOT NULL)
""",
    """
CREATE TABLE admission_review_session_cap (
    id serial PRIMARY KEY,
    session_id integer NOT NULL,
    offering_academic_info_id integer,
    major_label varchar(255),
    max_admissions integer NOT NULL,
    updated_by_user_id integer NOT NULL,
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT uq_admission_review_session_cap_academic_info UNIQUE (session_id, offering_academic_info_id),
    CONSTRAINT uq_admission_review_session_cap_label UNIQUE (session_id, major_label),
    CONSTRAINT ck_admission_review_session_cap_major CHECK (
        (offering_academic_info_id IS NOT NULL AND major_label IS NULL)
        OR (offering_academic_info_id IS NULL AND major_label IS NOT NULL AND btrim(major_label) <> '')
    ),
    CONSTRAINT ck_admission_review_session_cap_max CHECK (max_admissions >= 0),
    CONSTRAINT fk_admission_review_session_cap_session FOREIGN KEY (session_id)
        REFERENCES admission_review_session (id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_review_session_cap_academic_info FOREIGN KEY (offering_academic_info_id)
        REFERENCES offering_academic_info (id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_review_session_cap_updated_by FOREIGN KEY (updated_by_user_id)
        REFERENCES "user" (id) ON DELETE RESTRICT
)
""",
    """
CREATE INDEX ix_admission_review_session_cap_academic_info ON admission_review_session_cap (offering_academic_info_id)
""",
    """
CREATE INDEX ix_admission_review_session_cap_updated_by_user_id ON admission_review_session_cap (updated_by_user_id)
""",
    """
ALTER TABLE admission_review_run
    DROP CONSTRAINT ck_admission_review_run_kind,
    ADD CONSTRAINT ck_admission_review_run_kind CHECK (kind = 'evaluate' OR kind = 'proposal' OR kind = 'lock'),
    ADD CONSTRAINT ck_admission_review_run_based_on CHECK (
        (kind = 'evaluate' AND based_on_run_id IS NULL AND selection_cutoff_id IS NULL)
        OR (kind = 'proposal' AND based_on_run_id IS NOT NULL AND selection_cutoff_id IS NOT NULL
            AND selection_cutoff_id >= 0)
        OR (kind = 'lock' AND based_on_run_id IS NOT NULL AND selection_cutoff_id IS NULL)
    ),
    ADD CONSTRAINT uq_admission_review_run_id_session UNIQUE (id, session_id),
    ADD CONSTRAINT fk_admission_review_run_based_on FOREIGN KEY (based_on_run_id, session_id)
        REFERENCES admission_review_run (id, session_id) ON DELETE RESTRICT
""",
    """
ALTER TABLE admission_review_session
    DROP CONSTRAINT ck_admission_review_session_status,
    ADD CONSTRAINT ck_admission_review_session_status CHECK (
        status = 'draft' OR status = 'locked' OR status = 'cancelled'
    ),
    ADD CONSTRAINT ck_admission_review_session_locked CHECK (
        (status = 'locked' AND lock_run_id IS NOT NULL AND locked_by_user_id IS NOT NULL AND locked_at IS NOT NULL)
        OR (status <> 'locked' AND lock_run_id IS NULL AND locked_by_user_id IS NULL AND locked_at IS NULL)
    ),
    ADD CONSTRAINT ck_admission_review_session_locked_scope CHECK (status <> 'locked' OR scope_kind = 'list'),
    ADD CONSTRAINT ck_admission_review_session_unlocked CHECK (
        (unlocked_by_user_id IS NULL AND unlocked_at IS NULL AND unlock_reason IS NULL)
        OR (unlocked_by_user_id IS NOT NULL AND unlocked_at IS NOT NULL AND unlock_reason IS NOT NULL
            AND btrim(unlock_reason) <> '')
    ),
    ADD CONSTRAINT fk_admission_review_session_lock_run FOREIGN KEY (lock_run_id, id)
        REFERENCES admission_review_run (id, session_id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_admission_review_session_locked_by FOREIGN KEY (locked_by_user_id)
        REFERENCES "user" (id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_admission_review_session_unlocked_by FOREIGN KEY (unlocked_by_user_id)
        REFERENCES "user" (id) ON DELETE RESTRICT
""",
    """
ALTER TABLE admission_review_row
    ADD CONSTRAINT ck_admission_review_row_seat_ties CHECK (jsonb_typeof(seat_ties) = 'object'),
    ADD CONSTRAINT ck_admission_review_row_decision_source CHECK (
        decision_source IS NULL OR decision_source = 'machine' OR decision_source = 'secretary'
        OR decision_source = 'admin'
    ),
    ADD CONSTRAINT ck_admission_review_row_outcome CHECK (
        (outcome IS NULL AND decision_source IS NULL AND selection_ids IS NULL AND final_choice_id IS NULL
            AND final_offering_academic_info_id IS NULL AND final_offering_id IS NULL
            AND final_admission_path_id IS NULL AND final_review_total IS NULL)
        OR (outcome IS NOT NULL AND outcome = 'excluded' AND decision_source IS NOT NULL AND selection_ids IS NOT NULL
            AND final_choice_id IS NULL AND final_offering_academic_info_id IS NULL AND final_offering_id IS NULL
            AND final_admission_path_id IS NULL AND final_review_total IS NULL)
        OR (outcome IS NOT NULL AND outcome = 'admitted' AND decision_source IS NOT NULL AND selection_ids IS NOT NULL
            AND final_choice_id IS NOT NULL AND final_offering_academic_info_id IS NOT NULL
            AND final_offering_id IS NOT NULL AND final_admission_path_id IS NOT NULL AND final_review_total IS NOT NULL)
    )
""",
    """
ALTER TABLE admission_review_selection
    DROP CONSTRAINT ck_admission_review_selection_kind,
    ADD CONSTRAINT ck_admission_review_selection_kind CHECK (
        kind = 'admit_over_major_quota' OR kind = 'consider_next_choice' OR kind = 'defer_supplement'
        OR kind = 'admit_without_ethnic_bonus' OR kind = 'exclude_this_session' OR kind = 'keep_despite_inactive'
        OR kind = 'admin_add' OR kind = 'admin_remove'
        OR kind = 'clear_seat' OR kind = 'clear_ethnic' OR kind = 'clear_inactive' OR kind = 'clear_exclude'
        OR kind = 'clear_admin'
    ),
    DROP CONSTRAINT ck_admission_review_selection_note_required,
    ADD CONSTRAINT ck_admission_review_selection_note_required CHECK (
        (kind <> 'exclude_this_session' AND kind <> 'defer_supplement' AND kind <> 'admin_add' AND kind <> 'admin_remove')
        OR note IS NOT NULL
    ),
    ADD CONSTRAINT ck_admission_review_selection_clear_supersedes CHECK (
        (kind <> 'clear_seat' AND kind <> 'clear_ethnic' AND kind <> 'clear_inactive' AND kind <> 'clear_exclude'
            AND kind <> 'clear_admin')
        OR supersedes_id IS NOT NULL
    )
""",
    """
CREATE INDEX ix_admission_review_row_admitted_profile ON admission_review_row (profile_id) WHERE outcome = 'admitted'
""",
)

# ---------------------------------------------------------------------------------------------------------------------
# 2. Hàm + trigger — chép NGUYÊN từ app/models/admission_review_lock_ddl.py.
# ---------------------------------------------------------------------------------------------------------------------
SQL_FN_TAKE_YEAR_LOCK = """
CREATE OR REPLACE FUNCTION admission_review_take_year_lock(p_year integer, p_errcode text)
RETURNS void AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'chi lam duoc o read committed'
            USING ERRCODE = p_errcode;
    END IF;
    IF NOT pg_try_advisory_xact_lock(711170003, p_year) THEN
        RAISE EXCEPTION 'nam tuyen sinh dang ban'
            USING ERRCODE = p_errcode;
    END IF;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_QUOTA_TABLE_UNLOCK_GUARD = """
CREATE OR REPLACE FUNCTION admission_quota_table_unlock_guard()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.academic_year IS DISTINCT FROM OLD.academic_year THEN
        RAISE EXCEPTION 'admission_quota_table khong doi nam'
            USING ERRCODE = 'QLC39';
    END IF;
    IF NEW.version < OLD.version THEN
        RAISE EXCEPTION 'admission_quota_table so phien ban chi tang'
            USING ERRCODE = 'QLC39';
    END IF;
    IF OLD.status IS DISTINCT FROM 'locked' OR NEW.status IS NOT DISTINCT FROM 'locked' THEN
        RETURN NEW;
    END IF;
    IF NEW.version = OLD.version THEN
        RAISE EXCEPTION 'admission_quota_table mo khoa phai tang so phien ban'
            USING ERRCODE = 'QLC39';
    END IF;
    PERFORM admission_review_take_year_lock(OLD.academic_year, 'QLC39');
    IF EXISTS (
        SELECT 1 FROM admission_review_session s
         WHERE s.academic_year = OLD.academic_year AND s.status = 'locked'
    ) THEN
        RAISE EXCEPTION 'admission_quota_table nam nay con lan xet dang khoa'
            USING ERRCODE = 'QLC39';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_SESSION_LOCK_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_session_lock_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_table_status text;
    v_table_version integer;
    v_run_session integer;
    v_run_kind text;
    v_run_status text;
    v_run_version text;
    v_run_requester integer;
    v_run_proposal integer;
    v_newest_proposal integer;
    v_captured jsonb;
    v_evaluate_run integer;
    v_cutoff integer;
    v_quota_fingerprint text;
    v_member_hash text;
    v_floors jsonb;
    v_caps jsonb;
    v_paper_only jsonb;
    v_later_answers integer;
    v_set_diff integer;
    v_hash_diff integer;
    v_admitted integer;
    v_listed integer;
    v_held integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'admission_review_session chi tao o trang thai nhap'
                USING ERRCODE = 'QLC36';
        END IF;
        IF NEW.unlocked_by_user_id IS NOT NULL OR NEW.unlocked_at IS NOT NULL OR NEW.unlock_reason IS NOT NULL THEN
            RAISE EXCEPTION 'admission_review_session dau mo khoa chi ghi khi mo khoa'
                USING ERRCODE = 'QLC36';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status IS DISTINCT FROM 'locked'
       AND (NEW.unlocked_by_user_id IS DISTINCT FROM OLD.unlocked_by_user_id
            OR NEW.unlocked_at IS DISTINCT FROM OLD.unlocked_at
            OR NEW.unlock_reason IS DISTINCT FROM OLD.unlock_reason) THEN
        RAISE EXCEPTION 'admission_review_session dau mo khoa chi ghi khi mo khoa'
            USING ERRCODE = 'QLC36';
    END IF;
    IF OLD.status IS DISTINCT FROM 'locked' AND NEW.status IS DISTINCT FROM 'locked' THEN
        RETURN NEW;
    END IF;
    IF OLD.status = 'locked' THEN
        IF NEW.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'admission_review_session dang khoa, chi mo khoa duoc'
                USING ERRCODE = 'QLC36';
        END IF;
        PERFORM admission_review_take_year_lock(OLD.academic_year, 'QLC36');
        IF NEW.version IS DISTINCT FROM OLD.version + 1
           OR NEW.unlocked_at IS NULL
           OR NEW.unlocked_at IS NOT DISTINCT FROM OLD.unlocked_at
           OR (to_jsonb(NEW) - ARRAY['status', 'version', 'updated_at', 'lock_run_id', 'locked_by_user_id', 'locked_at',
                                     'unlocked_by_user_id', 'unlocked_at', 'unlock_reason'])
              IS DISTINCT FROM
              (to_jsonb(OLD) - ARRAY['status', 'version', 'updated_at', 'lock_run_id', 'locked_by_user_id', 'locked_at',
                                     'unlocked_by_user_id', 'unlocked_at', 'unlock_reason']) THEN
            RAISE EXCEPTION 'admission_review_session mo khoa sai cot'
                USING ERRCODE = 'QLC36';
        END IF;
        RETURN NEW;
    END IF;
    PERFORM admission_review_take_year_lock(OLD.academic_year, 'QLC36');
    IF (to_jsonb(NEW) - ARRAY['status', 'updated_at', 'lock_run_id', 'locked_by_user_id', 'locked_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['status', 'updated_at', 'lock_run_id', 'locked_by_user_id', 'locked_at']) THEN
        RAISE EXCEPTION 'admission_review_session khoa sai cot'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT t.status, t.version INTO v_table_status, v_table_version
      FROM admission_quota_table t
     WHERE t.academic_year = OLD.academic_year;
    IF v_table_status IS DISTINCT FROM 'locked' THEN
        RAISE EXCEPTION 'admission_review_session bang chi tieu cua nam chua khoa'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT r.session_id, r.kind, r.status, r.inputs ->> 'session_version', r.requested_by_user_id, r.based_on_run_id
      INTO v_run_session, v_run_kind, v_run_status, v_run_version, v_run_requester, v_run_proposal
      FROM admission_review_run r
     WHERE r.id = NEW.lock_run_id;
    IF v_run_session IS DISTINCT FROM OLD.id
       OR v_run_kind IS DISTINCT FROM 'lock'
       OR v_run_status IS DISTINCT FROM 'done'
       OR v_run_version IS DISTINCT FROM CAST(OLD.version AS text) THEN
        RAISE EXCEPTION 'admission_review_session luot khoa khong hop le'
            USING ERRCODE = 'QLC36';
    END IF;
    IF v_run_requester IS DISTINCT FROM NEW.locked_by_user_id THEN
        RAISE EXCEPTION 'admission_review_session nguoi khoa khac nguoi tao luot khoa'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT max(p.id) INTO v_newest_proposal
      FROM admission_review_run p
     WHERE p.session_id = OLD.id AND p.kind = 'proposal' AND p.status <> 'failed';
    IF v_run_proposal IS DISTINCT FROM v_newest_proposal THEN
        RAISE EXCEPTION 'admission_review_session luot khoa khong dua vao de xuat moi nhat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT p.inputs, p.based_on_run_id, p.selection_cutoff_id INTO v_captured, v_evaluate_run, v_cutoff
      FROM admission_review_run p
     WHERE p.id = v_run_proposal;
    IF (v_captured ->> 'session_version') IS DISTINCT FROM CAST(OLD.version AS text) THEN
        RAISE EXCEPTION 'admission_review_session doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    IF (v_captured -> 'quota_table' ->> 'version') IS DISTINCT FROM CAST(v_table_version AS text)
       OR (v_captured -> 'quota_table' ->> 'status') IS DISTINCT FROM v_table_status THEN
        RAISE EXCEPTION 'admission_review_session bang chi tieu doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT encode(sha256(convert_to('qfp-v2|' || coalesce(string_agg(
               CAST(i.id AS text) || '=' || coalesce(CAST(i.annual_admission_quota AS text), 'null')
                   || CASE WHEN i.is_deleted THEN '~xoa' ELSE '' END, ',' ORDER BY i.id), ''), 'UTF8')), 'hex')
      INTO v_quota_fingerprint
      FROM offering_academic_info i
     WHERE i.academic_year = OLD.academic_year;
    IF v_quota_fingerprint IS DISTINCT FROM (v_captured -> 'quota_table' ->> 'quota_fingerprint') THEN
        RAISE EXCEPTION 'admission_review_session chi tieu nganh doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT encode(sha256(convert_to(string_agg(CAST(m.profile_id AS text), ',' ORDER BY m.profile_id), 'UTF8')), 'hex')
      INTO v_member_hash
      FROM admission_review_session_member m
     WHERE m.session_id = OLD.id AND m.removed_at IS NULL;
    IF v_member_hash IS DISTINCT FROM (v_captured ->> 'member_set_sha256') THEN
        RAISE EXCEPTION 'admission_review_session danh sach doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
               'offering_academic_info_id', f.offering_academic_info_id, 'floor_score', CAST(f.floor_score AS text)
           ) ORDER BY f.offering_academic_info_id), CAST('[]' AS jsonb))
      INTO v_floors
      FROM admission_review_floor f
     WHERE f.session_id = OLD.id;
    IF v_floors IS DISTINCT FROM (v_captured -> 'floors') THEN
        RAISE EXCEPTION 'admission_review_session diem san doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
               'offering_academic_info_id', c.offering_academic_info_id, 'max_admissions', c.max_admissions
           ) ORDER BY c.offering_academic_info_id)
               FILTER (WHERE c.offering_academic_info_id IS NOT NULL), CAST('[]' AS jsonb)),
           coalesce(jsonb_agg(jsonb_build_object(
               'major_label', c.major_label, 'max_admissions', c.max_admissions
           ) ORDER BY c.major_label COLLATE "C")
               FILTER (WHERE c.offering_academic_info_id IS NULL), CAST('[]' AS jsonb))
      INTO v_caps, v_paper_only
      FROM admission_review_session_cap c
     WHERE c.session_id = OLD.id;
    IF v_caps IS DISTINCT FROM (v_captured -> 'session_caps') THEN
        RAISE EXCEPTION 'admission_review_session so tren giay doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    IF v_paper_only IS DISTINCT FROM (v_captured -> 'session_caps_unmatched') THEN
        RAISE EXCEPTION 'admission_review_session so cua nganh khac tren giay doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    IF (CASE WHEN OLD.old_decision_number IS NULL THEN CAST('null' AS jsonb)
             ELSE jsonb_build_object('number', OLD.old_decision_number, 'signed_on', OLD.old_decision_date) END)
       IS DISTINCT FROM (v_captured -> 'old_decision') THEN
        RAISE EXCEPTION 'admission_review_session Quyet dinh cu doi sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT count(*) INTO v_later_answers
      FROM admission_review_selection x
     WHERE x.session_id = OLD.id AND x.id > v_cutoff
       AND x.kind <> 'admin_add' AND x.kind <> 'admin_remove' AND x.kind <> 'clear_admin';
    IF v_later_answers > 0 THEN
        RAISE EXCEPTION 'admission_review_session ban thu ky doi lua chon sau khi de xuat'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT count(*) INTO v_set_diff
      FROM (SELECT m.profile_id FROM admission_review_session_member m
             WHERE m.session_id = OLD.id AND m.removed_at IS NULL) listed
      FULL JOIN (SELECT w.profile_id FROM admission_review_row w WHERE w.run_id = NEW.lock_run_id) decided
             ON decided.profile_id = listed.profile_id
     WHERE listed.profile_id IS NULL OR decided.profile_id IS NULL;
    IF v_set_diff > 0 THEN
        RAISE EXCEPTION 'admission_review_session luot khoa khong khop danh sach em'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT count(*) INTO v_hash_diff
      FROM admission_review_row w
      LEFT JOIN admission_review_row e ON e.run_id = v_evaluate_run AND e.profile_id = w.profile_id
     WHERE w.run_id = NEW.lock_run_id AND e.row_hash IS DISTINCT FROM w.row_hash;
    IF v_hash_diff > 0 THEN
        RAISE EXCEPTION 'admission_review_session luot khoa khac bang kiem ma de xuat dua vao'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT count(*) INTO v_admitted
      FROM admission_review_row w
     WHERE w.run_id = NEW.lock_run_id AND w.outcome = 'admitted';
    IF v_admitted = 0 THEN
        RAISE EXCEPTION 'admission_review_session khong em nao trung'
            USING ERRCODE = 'QLC36';
    END IF;
    SELECT count(*) INTO v_listed
      FROM admission_review_session_member m
     WHERE m.session_id = OLD.id AND m.removed_at IS NULL;
    SELECT count(*) INTO v_held
      FROM (SELECT p.id
              FROM admission_profile p
             WHERE p.academic_year = OLD.academic_year
               AND p.id IN (SELECT m.profile_id FROM admission_review_session_member m
                             WHERE m.session_id = OLD.id AND m.removed_at IS NULL)
             ORDER BY p.id
               FOR NO KEY UPDATE SKIP LOCKED) held;
    IF v_held IS DISTINCT FROM v_listed THEN
        RAISE EXCEPTION 'admission_review_session co ho so khac nam hoac dang ban'
            USING ERRCODE = 'QLC36';
    END IF;
    IF EXISTS (
        SELECT 1
          FROM admission_review_row mine
          JOIN admission_review_row other ON other.profile_id = mine.profile_id AND other.outcome = 'admitted'
          JOIN admission_review_session s ON s.lock_run_id = other.run_id AND s.status = 'locked'
         WHERE mine.run_id = NEW.lock_run_id AND mine.outcome = 'admitted' AND s.id <> OLD.id
    ) THEN
        RAISE EXCEPTION 'admission_review_session co em dang giu cho o lan xet khac'
            USING ERRCODE = 'QLC36';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_RUN_LOCK_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_run_lock_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_base_session integer;
    v_base_kind text;
    v_base_status text;
    v_base_requester integer;
    v_newest_selection integer;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.session_id IS DISTINCT FROM OLD.session_id
           OR NEW.kind IS DISTINCT FROM OLD.kind
           OR NEW.rule_version IS DISTINCT FROM OLD.rule_version
           OR NEW.requested_by_user_id IS DISTINCT FROM OLD.requested_by_user_id
           OR NEW.requested_at IS DISTINCT FROM OLD.requested_at
           OR NEW.inputs IS DISTINCT FROM OLD.inputs
           OR NEW.based_on_run_id IS DISTINCT FROM OLD.based_on_run_id
           OR NEW.selection_cutoff_id IS DISTINCT FROM OLD.selection_cutoff_id THEN
            RAISE EXCEPTION 'admission_review_run khong sua cot goc'
                USING ERRCODE = 'QLC37';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.kind = 'evaluate' THEN
        RETURN NEW;
    END IF;
    IF NEW.kind = 'proposal' THEN
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'admission_review_run chi de xuat duoc o read committed'
                USING ERRCODE = 'QLC37';
        END IF;
        PERFORM 1 FROM admission_review_session s WHERE s.id = NEW.session_id FOR NO KEY UPDATE;
        SELECT coalesce(max(x.id), 0) INTO v_newest_selection
          FROM admission_review_selection x
         WHERE x.session_id = NEW.session_id;
        IF NEW.selection_cutoff_id IS DISTINCT FROM v_newest_selection THEN
            RAISE EXCEPTION 'admission_review_run moc lua chon khac lua chon moi nhat'
                USING ERRCODE = 'QLC37';
        END IF;
    END IF;
    PERFORM admission_review_assert_session_draft(NEW.session_id);
    SELECT r.session_id, r.kind, r.status, r.requested_by_user_id
      INTO v_base_session, v_base_kind, v_base_status, v_base_requester
      FROM admission_review_run r
     WHERE r.id = NEW.based_on_run_id;
    IF v_base_session IS DISTINCT FROM NEW.session_id
       OR v_base_status IS DISTINCT FROM 'done'
       OR (NEW.kind = 'proposal' AND v_base_kind IS DISTINCT FROM 'evaluate')
       OR (NEW.kind = 'lock' AND v_base_kind IS DISTINCT FROM 'proposal') THEN
        RAISE EXCEPTION 'admission_review_run dua vao luot khong hop le'
            USING ERRCODE = 'QLC37';
    END IF;
    IF NEW.kind = 'lock' AND v_base_requester IS NOT DISTINCT FROM NEW.requested_by_user_id THEN
        RAISE EXCEPTION 'admission_review_run nguoi khoa phai khac nguoi de xuat'
            USING ERRCODE = 'QLC37';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_ROW_OUTCOME_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_row_outcome_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_kind text;
    v_matches integer;
BEGIN
    SELECT r.kind INTO v_kind
      FROM admission_review_run r
     WHERE r.id = NEW.run_id;
    IF v_kind = 'evaluate' AND NEW.outcome IS NULL THEN
        RETURN NEW;
    END IF;
    IF v_kind IS DISTINCT FROM 'lock' OR NEW.outcome IS NULL THEN
        RAISE EXCEPTION 'admission_review_row ket qua cuoi khong dung loai luot'
            USING ERRCODE = 'QLC38';
    END IF;
    IF NEW.outcome = 'admitted' THEN
        SELECT count(*) INTO v_matches
          FROM jsonb_array_elements(NEW.per_choice) c
         WHERE CAST(c ->> 'choice_id' AS integer) = NEW.final_choice_id
           AND CAST(c ->> 'offering_academic_info_id' AS integer) = NEW.final_offering_academic_info_id
           AND CAST(c ->> 'offering_id' AS integer) = NEW.final_offering_id
           AND CAST(c ->> 'admission_path_id' AS integer) = NEW.final_admission_path_id
           AND CAST(c ->> 'review_total' AS numeric) = NEW.final_review_total;
        IF v_matches IS DISTINCT FROM 1 THEN
            RAISE EXCEPTION 'admission_review_row nguyen vong cuoi khong khop per_choice'
                USING ERRCODE = 'QLC38';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_FN_SELECTION_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_selection_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_run_session integer;
    v_run_kind text;
    v_run_status text;
    v_row_hash text;
    v_row_choice integer;
    v_row_per_choice jsonb;
    v_prev_session integer;
    v_prev_profile integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'admission_review_selection chi them'
            USING ERRCODE = 'QLC22';
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'admission_review_selection chi ghi duoc o read committed'
            USING ERRCODE = 'QLC22';
    END IF;
    PERFORM admission_review_assert_session_draft(NEW.session_id);
    IF EXISTS (
        SELECT 1 FROM admission_review_selection x
         WHERE x.session_id = NEW.session_id AND x.id >= NEW.id
    ) THEN
        RAISE EXCEPTION 'admission_review_selection so phai lon hon moi dong da co'
            USING ERRCODE = 'QLC22';
    END IF;
    SELECT r.session_id, r.kind, r.status INTO v_run_session, v_run_kind, v_run_status
      FROM admission_review_run r
     WHERE r.id = NEW.based_on_run_id;
    IF v_run_session IS DISTINCT FROM NEW.session_id
       OR v_run_kind IS DISTINCT FROM 'evaluate'
       OR v_run_status IS DISTINCT FROM 'done' THEN
        RAISE EXCEPTION 'admission_review_selection dua vao luot khong hop le'
            USING ERRCODE = 'QLC22';
    END IF;
    SELECT w.row_hash, w.considered_choice_id, w.per_choice INTO v_row_hash, v_row_choice, v_row_per_choice
      FROM admission_review_row w
     WHERE w.run_id = NEW.based_on_run_id
       AND w.profile_id = NEW.profile_id;
    IF NOT FOUND
       OR v_row_hash IS DISTINCT FROM NEW.based_on_row_hash THEN
        RAISE EXCEPTION 'admission_review_selection dua vao dong khong khop'
            USING ERRCODE = 'QLC22';
    END IF;
    IF v_row_choice IS NULL
       AND (NEW.kind = 'admin_add' OR NEW.kind = 'admit_without_ethnic_bonus' OR NEW.kind = 'keep_despite_inactive') THEN
        IF NOT EXISTS (
            SELECT 1
              FROM jsonb_array_elements(v_row_per_choice) c
             WHERE CAST(c ->> 'choice_id' AS integer) = NEW.choice_id
               AND c ->> 'status' = 'below_floor'
        ) THEN
            RAISE EXCEPTION 'admission_review_selection nguyen vong khong o duoi san'
                USING ERRCODE = 'QLC22';
        END IF;
    ELSIF v_row_choice IS DISTINCT FROM NEW.choice_id THEN
        RAISE EXCEPTION 'admission_review_selection nguyen vong khong khop dong'
            USING ERRCODE = 'QLC22';
    END IF;
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT p.session_id, p.profile_id INTO v_prev_session, v_prev_profile
          FROM admission_review_selection p
         WHERE p.id = NEW.supersedes_id;
        IF v_prev_session IS DISTINCT FROM NEW.session_id
           OR v_prev_profile IS DISTINCT FROM NEW.profile_id THEN
            RAISE EXCEPTION 'admission_review_selection thay dong khong cung ho so'
                USING ERRCODE = 'QLC22';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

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
    IF OLD.removed_at IS NOT NULL THEN
        IF (to_jsonb(NEW) - 'removed_as_mistake') IS DISTINCT FROM (to_jsonb(OLD) - 'removed_as_mistake') THEN
            RAISE EXCEPTION 'admission_review_session_member da bo thi chi dinh chinh duoc dau dua nham'
                USING ERRCODE = 'QLC30';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.removed_at IS NULL THEN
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

SQL_FN_SESSION_CAP_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_session_cap_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_scope text;
BEGIN
    IF TG_OP = 'UPDATE' OR TG_OP = 'DELETE' THEN
        PERFORM admission_review_assert_session_draft(OLD.session_id);
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    PERFORM admission_review_assert_session_draft(NEW.session_id);
    SELECT s.scope_kind INTO v_scope
      FROM admission_review_session s
     WHERE s.id = NEW.session_id;
    IF v_scope IS DISTINCT FROM 'list' THEN
        RAISE EXCEPTION 'admission_review_session_cap chi cho lan xet theo danh sach'
            USING ERRCODE = 'QLC45';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

SQL_TRIGGERS = (
    """
CREATE TRIGGER trg_admission_quota_table_unlock_guard
BEFORE UPDATE ON admission_quota_table
FOR EACH ROW EXECUTE FUNCTION admission_quota_table_unlock_guard()
""",
    """
CREATE TRIGGER trg_admission_review_session_lock_guard
BEFORE INSERT OR UPDATE ON admission_review_session
FOR EACH ROW EXECUTE FUNCTION admission_review_session_lock_guard()
""",
    """
CREATE TRIGGER trg_admission_review_run_lock_guard
BEFORE INSERT OR UPDATE ON admission_review_run
FOR EACH ROW EXECUTE FUNCTION admission_review_run_lock_guard()
""",
    """
CREATE TRIGGER trg_admission_review_row_outcome_guard
BEFORE INSERT ON admission_review_row
FOR EACH ROW EXECUTE FUNCTION admission_review_row_outcome_guard()
""",
    """
CREATE TRIGGER trg_admission_review_session_cap_guard
BEFORE INSERT OR UPDATE OR DELETE ON admission_review_session_cap
FOR EACH ROW EXECUTE FUNCTION admission_review_session_cap_guard()
""",
    """
CREATE TRIGGER trg_offering_academic_info_quota_lock_guard
BEFORE DELETE OR UPDATE OF id ON offering_academic_info
FOR EACH ROW WHEN (OLD.annual_admission_quota IS NOT NULL)
EXECUTE FUNCTION chan_sua_nhom_chi_tieu_khi_bang_khoa()
""",
)

STATEMENTS = (
    SQL_FN_TAKE_YEAR_LOCK,
    SQL_FN_QUOTA_TABLE_UNLOCK_GUARD,
    SQL_FN_SESSION_LOCK_GUARD,
    SQL_FN_RUN_LOCK_GUARD,
    SQL_FN_ROW_OUTCOME_GUARD,
    SQL_FN_SELECTION_GUARD,
    SQL_FN_MEMBER_GUARD,
    SQL_FN_SESSION_CAP_GUARD,
    *SQL_TRIGGERS,
)
FUNCTION_SIGNATURES = (
    "admission_review_take_year_lock(integer, text)",
    "admission_quota_table_unlock_guard()",
    "admission_review_session_lock_guard()",
    "admission_review_run_lock_guard()",
    "admission_review_row_outcome_guard()",
    "admission_review_session_cap_guard()",
)
#: Hai hàm có từ trước, bị thay chữ.
REPLACED_FUNCTION_SIGNATURES = (
    "admission_review_selection_guard()",
    "admission_review_session_member_guard()",
)

# ---------------------------------------------------------------------------------------------------------------------
# 2b. Chữ CŨ của hai hàm — chép NGUYÊN từ ``gd2cs20261122`` và ``s1list20261223``. Hạ cấp trả lại đúng từng chữ.
# ---------------------------------------------------------------------------------------------------------------------
OLD_SQL_FN_SELECTION_GUARD = """
CREATE OR REPLACE FUNCTION admission_review_selection_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_run_session integer;
    v_run_kind text;
    v_run_status text;
    v_row_hash text;
    v_row_choice integer;
    v_prev_session integer;
    v_prev_profile integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'admission_review_selection chi them'
            USING ERRCODE = 'QLC22';
    END IF;
    PERFORM admission_review_assert_session_draft(NEW.session_id);
    SELECT r.session_id, r.kind, r.status INTO v_run_session, v_run_kind, v_run_status
      FROM admission_review_run r
     WHERE r.id = NEW.based_on_run_id;
    IF v_run_session IS DISTINCT FROM NEW.session_id
       OR v_run_kind IS DISTINCT FROM 'evaluate'
       OR v_run_status IS DISTINCT FROM 'done' THEN
        RAISE EXCEPTION 'admission_review_selection dua vao luot khong hop le'
            USING ERRCODE = 'QLC22';
    END IF;
    SELECT w.row_hash, w.considered_choice_id INTO v_row_hash, v_row_choice
      FROM admission_review_row w
     WHERE w.run_id = NEW.based_on_run_id
       AND w.profile_id = NEW.profile_id;
    IF NOT FOUND
       OR v_row_hash IS DISTINCT FROM NEW.based_on_row_hash
       OR v_row_choice IS DISTINCT FROM NEW.choice_id THEN
        RAISE EXCEPTION 'admission_review_selection dua vao dong khong khop'
            USING ERRCODE = 'QLC22';
    END IF;
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT p.session_id, p.profile_id INTO v_prev_session, v_prev_profile
          FROM admission_review_selection p
         WHERE p.id = NEW.supersedes_id;
        IF v_prev_session IS DISTINCT FROM NEW.session_id
           OR v_prev_profile IS DISTINCT FROM NEW.profile_id THEN
            RAISE EXCEPTION 'admission_review_selection thay dong khong cung ho so'
                USING ERRCODE = 'QLC22';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

OLD_SQL_FN_MEMBER_GUARD = """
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


# ---------------------------------------------------------------------------------------------------------------------
# 3. CSDL đang ở trạng thái nào — so ĐỊNH NGHĨA từng đối tượng, không chỉ so tên: trigger bị tắt / gắn sai sự kiện / gọi hàm khác, CHECK nới ra,
#    chỉ mục hỏng… đều là "có tên mà hàng rào đã mất".
# ---------------------------------------------------------------------------------------------------------------------
def _function_definition(create_sql: str) -> str:
    """``tham số|kiểu trả về|ngôn ngữ|độ biến động|security definer|strict|md5(thân)`` của câu ``CREATE FUNCTION``, đúng dạng
    :data:`ACTUAL_OBJECTS` đọc ra. Có tham số vì hàm khoá năm gọi tham số bằng tên; độ biến động phải là ``v``: hàm ``STABLE`` hỏi CSDL bằng ảnh
    chụp của câu gọi nó."""
    arguments, result = re.search(r"FUNCTION \w+\(([^)]*)\)\s+RETURNS (\w+) AS", create_sql).groups()
    body = create_sql.split("$$")[1]
    return "%s|%s|plpgsql|v|f|f|%s" % (
        arguments, result.lower(), hashlib.md5(body.encode("utf-8"), usedforsecurity=False).hexdigest(),
    )


#: MỌI trigger có từ trước trên các bảng mà migration này sửa: phải còn đủ và đang bật, cả trước khi cài lẫn sau khi cài hay gỡ. Hai cái gọi hai
#: hàm bị thay chữ; bốn cái bị tắt rồi bật lại ở :data:`PURGE_DATA`; cái nào tắt thì luật "đã khoá thì không sửa" cũng hở.
KEPT_TRIGGERS = (
    (
        "trigger", "trg_admission_review_session_guard",
        "CREATE TRIGGER trg_admission_review_session_guard BEFORE DELETE OR UPDATE ON admission_review_session "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_guard()",
    ),
    (
        "trigger", "trg_admission_review_session_scope_guard",
        "CREATE TRIGGER trg_admission_review_session_scope_guard BEFORE UPDATE ON admission_review_session "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_scope_guard()",
    ),
    (
        "trigger", "trg_admission_review_session_member_guard",
        "CREATE TRIGGER trg_admission_review_session_member_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_session_member "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_member_guard()",
    ),
    (
        "trigger", "trg_admission_review_run_guard",
        "CREATE TRIGGER trg_admission_review_run_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_run "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_run_guard()",
    ),
    (
        "trigger", "trg_admission_review_run_scope_guard",
        "CREATE TRIGGER trg_admission_review_run_scope_guard BEFORE INSERT ON admission_review_run "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_run_scope_guard()",
    ),
    (
        "trigger", "trg_admission_review_row_guard",
        "CREATE TRIGGER trg_admission_review_row_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_row "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_row_guard()",
    ),
    (
        "trigger", "trg_admission_review_selection_guard",
        "CREATE TRIGGER trg_admission_review_selection_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_selection "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_selection_guard()",
    ),
    (
        "trigger", "trg_chan_xoa_bang_chi_tieu_da_khoa",
        "CREATE TRIGGER trg_chan_xoa_bang_chi_tieu_da_khoa BEFORE DELETE ON admission_quota_table "
        "FOR EACH ROW EXECUTE FUNCTION chan_xoa_bang_chi_tieu_da_khoa()",
    ),
    (
        "trigger", "trg_chan_sua_chi_tieu_nganh_khi_bang_khoa",
        "CREATE TRIGGER trg_chan_sua_chi_tieu_nganh_khi_bang_khoa BEFORE INSERT OR UPDATE OF annual_admission_quota, academic_year, is_deleted "
        "ON offering_academic_info FOR EACH ROW EXECUTE FUNCTION chan_sua_chi_tieu_nganh_khi_bang_khoa()",
    ),
    (
        "trigger", "trg_chan_sua_hoc_vu_da_tham_chieu",
        "CREATE TRIGGER trg_chan_sua_hoc_vu_da_tham_chieu BEFORE DELETE OR UPDATE OF offering_id, academic_year ON offering_academic_info "
        "FOR EACH ROW EXECUTE FUNCTION chan_sua_hoc_vu_da_tham_chieu()",
    ),
)
#: ``(loại, tên, định nghĩa)`` của MỌI đối tượng migration này thêm, thay hoặc dựa vào, đúng chữ PostgreSQL 16 in ra, và giữ nguyên qua một vòng
#: sao lưu / khôi phục (``test_s2_khoa_migration.py`` khoá). Lần cài đầu cũng so với bảng này trước khi xong.
EXPECTED_OBJECTS = (
    ("table", "admission_review_session_cap", "r|p|f"),
    ("sequence", "admission_review_session_cap_id_seq", "S|p|integer|1|1|1|2147483647|1|f OWNED"),
    ("column", "admission_review_session.lock_run_id", "integer"),
    ("column", "admission_review_session.locked_by_user_id", "integer"),
    ("column", "admission_review_session.locked_at", "timestamp with time zone"),
    ("column", "admission_review_session.unlocked_by_user_id", "integer"),
    ("column", "admission_review_session.unlocked_at", "timestamp with time zone"),
    ("column", "admission_review_session.unlock_reason", "text"),
    ("column", "admission_review_run.based_on_run_id", "integer"),
    ("column", "admission_review_run.selection_cutoff_id", "integer"),
    ("column", "admission_review_row.seat_ties", "jsonb NOT NULL DEFAULT '{}'::jsonb"),
    ("column", "admission_review_row.outcome", "character varying(20)"),
    ("column", "admission_review_row.decision_source", "character varying(20)"),
    ("column", "admission_review_row.selection_ids", "integer[]"),
    ("column", "admission_review_row.final_choice_id", "integer"),
    ("column", "admission_review_row.final_offering_academic_info_id", "integer"),
    ("column", "admission_review_row.final_offering_id", "integer"),
    ("column", "admission_review_row.final_admission_path_id", "integer"),
    ("column", "admission_review_row.final_review_total", "numeric(5,2)"),
    ("column", "admission_review_session_member.removed_as_mistake", "boolean NOT NULL DEFAULT false"),
    (
        "column", "admission_review_session_cap.id",
        "integer NOT NULL DEFAULT nextval('admission_review_session_cap_id_seq'::regclass)",
    ),
    ("column", "admission_review_session_cap.session_id", "integer NOT NULL"),
    ("column", "admission_review_session_cap.offering_academic_info_id", "integer"),
    ("column", "admission_review_session_cap.major_label", "character varying(255)"),
    ("column", "admission_review_session_cap.max_admissions", "integer NOT NULL"),
    ("column", "admission_review_session_cap.updated_by_user_id", "integer NOT NULL"),
    ("column", "admission_review_session_cap.updated_at", "timestamp with time zone NOT NULL DEFAULT now()"),
    (
        "constraint", "ck_admission_review_session_status",
        "CHECK ((((status)::text = 'draft'::text) OR ((status)::text = 'locked'::text) OR ((status)::text = 'cancelled'::text)))",
    ),
    (
        "constraint", "ck_admission_review_session_locked",
        "CHECK (((((status)::text = 'locked'::text) AND (lock_run_id IS NOT NULL) AND (locked_by_user_id IS NOT NULL) AND "
        "(locked_at IS NOT NULL)) OR (((status)::text <> 'locked'::text) AND (lock_run_id IS NULL) AND (locked_by_user_id IS NULL) AND "
        "(locked_at IS NULL))))",
    ),
    (
        "constraint", "ck_admission_review_session_locked_scope",
        "CHECK ((((status)::text <> 'locked'::text) OR ((scope_kind)::text = 'list'::text)))",
    ),
    (
        "constraint", "ck_admission_review_session_unlocked",
        "CHECK ((((unlocked_by_user_id IS NULL) AND (unlocked_at IS NULL) AND (unlock_reason IS NULL)) OR ((unlocked_by_user_id IS NOT NULL) "
        "AND (unlocked_at IS NOT NULL) AND (unlock_reason IS NOT NULL) AND (btrim(unlock_reason) <> ''::text))))",
    ),
    (
        "constraint", "fk_admission_review_session_lock_run",
        "FOREIGN KEY (lock_run_id, id) REFERENCES admission_review_run(id, session_id) ON DELETE RESTRICT",
    ),
    (
        "constraint", "fk_admission_review_session_locked_by",
        'FOREIGN KEY (locked_by_user_id) REFERENCES "user"(id) ON DELETE RESTRICT',
    ),
    (
        "constraint", "fk_admission_review_session_unlocked_by",
        'FOREIGN KEY (unlocked_by_user_id) REFERENCES "user"(id) ON DELETE RESTRICT',
    ),
    (
        "constraint", "ck_admission_review_run_kind",
        "CHECK ((((kind)::text = 'evaluate'::text) OR ((kind)::text = 'proposal'::text) OR ((kind)::text = 'lock'::text)))",
    ),
    (
        "constraint", "ck_admission_review_run_based_on",
        "CHECK (((((kind)::text = 'evaluate'::text) AND (based_on_run_id IS NULL) AND (selection_cutoff_id IS NULL)) OR "
        "(((kind)::text = 'proposal'::text) AND (based_on_run_id IS NOT NULL) AND (selection_cutoff_id IS NOT NULL) AND "
        "(selection_cutoff_id >= 0)) OR (((kind)::text = 'lock'::text) AND (based_on_run_id IS NOT NULL) AND (selection_cutoff_id IS NULL))))",
    ),
    ("constraint", "uq_admission_review_run_id_session", "UNIQUE (id, session_id)"),
    (
        "constraint", "fk_admission_review_run_based_on",
        "FOREIGN KEY (based_on_run_id, session_id) REFERENCES admission_review_run(id, session_id) ON DELETE RESTRICT",
    ),
    ("constraint", "ck_admission_review_row_seat_ties", "CHECK ((jsonb_typeof(seat_ties) = 'object'::text))"),
    (
        "constraint", "ck_admission_review_row_decision_source",
        "CHECK (((decision_source IS NULL) OR ((decision_source)::text = 'machine'::text) OR ((decision_source)::text = 'secretary'::text) OR "
        "((decision_source)::text = 'admin'::text)))",
    ),
    (
        "constraint", "ck_admission_review_row_outcome",
        "CHECK ((((outcome IS NULL) AND (decision_source IS NULL) AND (selection_ids IS NULL) AND (final_choice_id IS NULL) AND "
        "(final_offering_academic_info_id IS NULL) AND (final_offering_id IS NULL) AND (final_admission_path_id IS NULL) AND "
        "(final_review_total IS NULL)) OR ((outcome IS NOT NULL) AND ((outcome)::text = 'excluded'::text) AND (decision_source IS NOT NULL) "
        "AND (selection_ids IS NOT NULL) AND (final_choice_id IS NULL) AND (final_offering_academic_info_id IS NULL) AND "
        "(final_offering_id IS NULL) AND (final_admission_path_id IS NULL) AND (final_review_total IS NULL)) OR ((outcome IS NOT NULL) AND "
        "((outcome)::text = 'admitted'::text) AND (decision_source IS NOT NULL) AND (selection_ids IS NOT NULL) AND "
        "(final_choice_id IS NOT NULL) AND (final_offering_academic_info_id IS NOT NULL) AND (final_offering_id IS NOT NULL) AND "
        "(final_admission_path_id IS NOT NULL) AND (final_review_total IS NOT NULL))))",
    ),
    (
        "constraint", "ck_admission_review_session_member_mistake",
        "CHECK (((removed_as_mistake = false) OR (removed_at IS NOT NULL)))",
    ),
    (
        "constraint", "ck_admission_review_selection_kind",
        "CHECK ((((kind)::text = 'admit_over_major_quota'::text) OR ((kind)::text = 'consider_next_choice'::text) OR "
        "((kind)::text = 'defer_supplement'::text) OR ((kind)::text = 'admit_without_ethnic_bonus'::text) OR "
        "((kind)::text = 'exclude_this_session'::text) OR ((kind)::text = 'keep_despite_inactive'::text) OR "
        "((kind)::text = 'admin_add'::text) OR ((kind)::text = 'admin_remove'::text) OR ((kind)::text = 'clear_seat'::text) OR "
        "((kind)::text = 'clear_ethnic'::text) OR ((kind)::text = 'clear_inactive'::text) OR ((kind)::text = 'clear_exclude'::text) OR "
        "((kind)::text = 'clear_admin'::text)))",
    ),
    (
        "constraint", "ck_admission_review_selection_note_required",
        "CHECK (((((kind)::text <> 'exclude_this_session'::text) AND ((kind)::text <> 'defer_supplement'::text) AND "
        "((kind)::text <> 'admin_add'::text) AND ((kind)::text <> 'admin_remove'::text)) OR (note IS NOT NULL)))",
    ),
    (
        "constraint", "ck_admission_review_selection_clear_supersedes",
        "CHECK (((((kind)::text <> 'clear_seat'::text) AND ((kind)::text <> 'clear_ethnic'::text) AND ((kind)::text <> 'clear_inactive'::text) "
        "AND ((kind)::text <> 'clear_exclude'::text) AND ((kind)::text <> 'clear_admin'::text)) OR (supersedes_id IS NOT NULL)))",
    ),
    ("constraint", "admission_review_session_cap_pkey", "PRIMARY KEY (id)"),
    ("constraint", "uq_admission_review_session_cap_academic_info", "UNIQUE (session_id, offering_academic_info_id)"),
    ("constraint", "uq_admission_review_session_cap_label", "UNIQUE (session_id, major_label)"),
    (
        "constraint", "ck_admission_review_session_cap_major",
        "CHECK ((((offering_academic_info_id IS NOT NULL) AND (major_label IS NULL)) OR ((offering_academic_info_id IS NULL) AND "
        "(major_label IS NOT NULL) AND (btrim((major_label)::text) <> ''::text))))",
    ),
    ("constraint", "ck_admission_review_session_cap_max", "CHECK ((max_admissions >= 0))"),
    (
        "constraint", "fk_admission_review_session_cap_session",
        "FOREIGN KEY (session_id) REFERENCES admission_review_session(id) ON DELETE RESTRICT",
    ),
    (
        "constraint", "fk_admission_review_session_cap_academic_info",
        "FOREIGN KEY (offering_academic_info_id) REFERENCES offering_academic_info(id) ON DELETE RESTRICT",
    ),
    (
        "constraint", "fk_admission_review_session_cap_updated_by",
        'FOREIGN KEY (updated_by_user_id) REFERENCES "user"(id) ON DELETE RESTRICT',
    ),
    (
        "index", "uq_admission_review_run_id_session",
        "CREATE UNIQUE INDEX uq_admission_review_run_id_session ON admission_review_run USING btree (id, session_id)",
    ),
    (
        "index", "ix_admission_review_row_admitted_profile",
        "CREATE INDEX ix_admission_review_row_admitted_profile ON admission_review_row USING btree (profile_id) "
        "WHERE ((outcome)::text = 'admitted'::text)",
    ),
    (
        "index", "admission_review_session_cap_pkey",
        "CREATE UNIQUE INDEX admission_review_session_cap_pkey ON admission_review_session_cap USING btree (id)",
    ),
    (
        "index", "uq_admission_review_session_cap_academic_info",
        "CREATE UNIQUE INDEX uq_admission_review_session_cap_academic_info ON admission_review_session_cap USING btree "
        "(session_id, offering_academic_info_id)",
    ),
    (
        "index", "uq_admission_review_session_cap_label",
        "CREATE UNIQUE INDEX uq_admission_review_session_cap_label ON admission_review_session_cap USING btree (session_id, major_label)",
    ),
    (
        "index", "ix_admission_review_session_cap_academic_info",
        "CREATE INDEX ix_admission_review_session_cap_academic_info ON admission_review_session_cap USING btree (offering_academic_info_id)",
    ),
    (
        "index", "ix_admission_review_session_cap_updated_by_user_id",
        "CREATE INDEX ix_admission_review_session_cap_updated_by_user_id ON admission_review_session_cap USING btree (updated_by_user_id)",
    ),
    ("function", "admission_review_take_year_lock(integer, text)", _function_definition(SQL_FN_TAKE_YEAR_LOCK)),
    ("function", "admission_quota_table_unlock_guard()", _function_definition(SQL_FN_QUOTA_TABLE_UNLOCK_GUARD)),
    ("function", "admission_review_session_lock_guard()", _function_definition(SQL_FN_SESSION_LOCK_GUARD)),
    ("function", "admission_review_run_lock_guard()", _function_definition(SQL_FN_RUN_LOCK_GUARD)),
    ("function", "admission_review_row_outcome_guard()", _function_definition(SQL_FN_ROW_OUTCOME_GUARD)),
    ("function", "admission_review_session_cap_guard()", _function_definition(SQL_FN_SESSION_CAP_GUARD)),
    ("function", "admission_review_selection_guard()", _function_definition(SQL_FN_SELECTION_GUARD)),
    ("function", "admission_review_session_member_guard()", _function_definition(SQL_FN_MEMBER_GUARD)),
    (
        "trigger", "trg_admission_quota_table_unlock_guard",
        "CREATE TRIGGER trg_admission_quota_table_unlock_guard BEFORE UPDATE ON admission_quota_table "
        "FOR EACH ROW EXECUTE FUNCTION admission_quota_table_unlock_guard()",
    ),
    (
        "trigger", "trg_admission_review_session_lock_guard",
        "CREATE TRIGGER trg_admission_review_session_lock_guard BEFORE INSERT OR UPDATE ON admission_review_session "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_lock_guard()",
    ),
    (
        "trigger", "trg_admission_review_run_lock_guard",
        "CREATE TRIGGER trg_admission_review_run_lock_guard BEFORE INSERT OR UPDATE ON admission_review_run "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_run_lock_guard()",
    ),
    (
        "trigger", "trg_admission_review_row_outcome_guard",
        "CREATE TRIGGER trg_admission_review_row_outcome_guard BEFORE INSERT ON admission_review_row "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_row_outcome_guard()",
    ),
    (
        "trigger", "trg_admission_review_session_cap_guard",
        "CREATE TRIGGER trg_admission_review_session_cap_guard BEFORE INSERT OR DELETE OR UPDATE ON admission_review_session_cap "
        "FOR EACH ROW EXECUTE FUNCTION admission_review_session_cap_guard()",
    ),
    (
        "trigger", "trg_offering_academic_info_quota_lock_guard",
        "CREATE TRIGGER trg_offering_academic_info_quota_lock_guard BEFORE DELETE OR UPDATE OF id ON offering_academic_info "
        "FOR EACH ROW WHEN ((old.annual_admission_quota IS NOT NULL)) EXECUTE FUNCTION chan_sua_nhom_chi_tieu_khi_bang_khoa()",
    ),
    *KEPT_TRIGGERS,
)
INSTALLED_TOTAL = len(EXPECTED_OBJECTS)

#: ``(loại, tên, các dạng in của chữ CŨ)`` của sáu đối tượng CÓ TỪ TRƯỚC. CHECK cũ viết bằng ``IN`` nên PostgreSQL in hai dạng: một dạng khi cài từ
#: chính câu ấy, một dạng sau khi CSDL được khôi phục từ bản sao lưu. Chỉ nhận một dạng thì bản khôi phục bị báo dở dang và không nâng cấp được.
REPLACED_OBJECTS = (
    (
        "constraint", "ck_admission_review_session_status",
        (
            "CHECK (((status)::text = ANY ((ARRAY['draft'::character varying, 'cancelled'::character varying])::text[])))",
            "CHECK (((status)::text = ANY (ARRAY[('draft'::character varying)::text, ('cancelled'::character varying)::text])))",
        ),
    ),
    ("constraint", "ck_admission_review_run_kind", ("CHECK (((kind)::text = 'evaluate'::text))",)),
    (
        "constraint", "ck_admission_review_selection_kind",
        (
            "CHECK (((kind)::text = ANY ((ARRAY['admit_over_major_quota'::character varying, 'consider_next_choice'::character varying, "
            "'defer_supplement'::character varying, 'admit_without_ethnic_bonus'::character varying, 'exclude_this_session'::character varying, "
            "'keep_despite_inactive'::character varying])::text[])))",
            "CHECK (((kind)::text = ANY (ARRAY[('admit_over_major_quota'::character varying)::text, "
            "('consider_next_choice'::character varying)::text, ('defer_supplement'::character varying)::text, "
            "('admit_without_ethnic_bonus'::character varying)::text, ('exclude_this_session'::character varying)::text, "
            "('keep_despite_inactive'::character varying)::text])))",
        ),
    ),
    (
        "constraint", "ck_admission_review_selection_note_required",
        (
            "CHECK ((((kind)::text <> ALL ((ARRAY['exclude_this_session'::character varying, 'defer_supplement'::character varying])::text[])) "
            "OR (note IS NOT NULL)))",
            "CHECK ((((kind)::text <> ALL (ARRAY[('exclude_this_session'::character varying)::text, "
            "('defer_supplement'::character varying)::text])) OR (note IS NOT NULL)))",
        ),
    ),
    ("function", "admission_review_selection_guard()", (_function_definition(OLD_SQL_FN_SELECTION_GUARD),)),
    ("function", "admission_review_session_member_guard()", (_function_definition(OLD_SQL_FN_MEMBER_GUARD),)),
)


def _regclass(name: str) -> str:
    """Viết đủ tên lược đồ đã ghim: tên trần thì một bảng tạm trùng tên trên chính kết nối này bị nhận nhầm."""
    return "to_regclass(quote_ident(current_schema()) || '.%s')" % name


_NEW_TABLE = _regclass(NEW_TABLE)
_TABLES = ", ".join(
    _regclass(name)
    for name in (
        "admission_review_session", "admission_review_session_member", "admission_review_run", "admission_review_row",
        "admission_review_selection", NEW_TABLE,
    )
)
#: Tra hàm ở đúng lược đồ đã ghim, tên lấy từ ``proname``: ``pg_catalog`` có hàm trùng tên thì trigger sẽ gọi hàm kia, nên hàm bị che mang đuôi
#: ``SHADOWED`` chứ không được nhận thay.
_FUNCTIONS = ", ".join(
    "to_regprocedure(quote_ident(current_schema()) || '.%s')" % name for name in (*FUNCTION_SIGNATURES, *REPLACED_FUNCTION_SIGNATURES)
)
#: Đối tượng ĐANG CÓ, cùng dạng với :data:`EXPECTED_OBJECTS` (khuôn S1). Không còn hiệu lực thì định nghĩa mang thêm đuôi (``INVALID`` /
#: ``DISABLED`` / ``SHADOWED``) ⇒ không bao giờ khớp. Bảng của migration khác cũng có đối tượng riêng của chúng: phép nối theo tên bỏ qua.
#: Chạy khi ``search_path`` đã ghim (:data:`PIN_SETTINGS`): đối tượng nhà in không tiền tố, đối tượng lược đồ khác luôn in kèm tên lược đồ.
ACTUAL_OBJECTS = f"""SELECT 'table'::text AS kind, r.relname::text AS name,
           concat_ws('|', r.relkind, r.relpersistence, r.relrowsecurity) AS definition
      FROM pg_class r
     WHERE r.oid = {_NEW_TABLE}
    UNION ALL
    SELECT 'sequence', r.relname::text,
           concat_ws('|', r.relkind, r.relpersistence, q.seqtypid::regtype, q.seqstart, q.seqincrement, q.seqmin, q.seqmax, q.seqcache,
                     q.seqcycle)
           || CASE WHEN EXISTS (
               SELECT 1 FROM pg_depend d JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
                WHERE d.classid = 'pg_class'::regclass AND d.objid = r.oid AND d.deptype = 'a'
                  AND d.refclassid = 'pg_class'::regclass AND d.refobjid = {_NEW_TABLE} AND a.attname = 'id'
           ) THEN ' OWNED' ELSE '' END
      FROM pg_class r
      LEFT JOIN pg_sequence q ON q.seqrelid = r.oid
     WHERE r.oid = {_regclass(NEW_TABLE + "_id_seq")}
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
    SELECT 'function', p.proname || '(' || oidvectortypes(p.proargtypes) || ')',
           concat_ws('|', pg_get_function_arguments(p.oid), pg_get_function_result(p.oid), l.lanname, p.provolatile, p.prosecdef,
                     p.proisstrict, array_to_string(p.proconfig, ','), md5(p.prosrc))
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
       AND t.tgrelid IN ({_TABLES}, {_regclass("admission_quota_table")}, {_regclass("offering_academic_info")})"""

#: Ghim ``search_path`` về lược đồ đang giữ bảng lần xét trong SUỐT câu ``DO`` (khuôn và lý do: ``s1list20261223``). ``pg_temp`` nêu rõ và đứng
#: CUỐI, nếu không PostgreSQL luôn tra nó TRƯỚC. Không thấy bảng lần xét ⇒ đường tìm RỖNG ⇒ :data:`BASE_CHECK` dừng.
PIN_SEARCH_PATH = (
    "PERFORM set_config('search_path', coalesce((SELECT quote_ident(s.name) || ', pg_temp' "
    "FROM unnest(current_schemas(false)) WITH ORDINALITY AS s(name, ord) "
    "JOIN pg_catalog.pg_namespace n ON n.nspname = s.name "
    "JOIN pg_catalog.pg_class r ON r.relnamespace = n.oid AND r.relname = 'admission_review_session' "
    "AND r.relkind IN ('r', 'p') AND r.relpersistence <> 't' "
    "ORDER BY s.ord LIMIT 1), ''), true)"
)
#: ``quote_all_identifiers`` bật thì PostgreSQL in mọi tên kèm dấu nháy ⇒ bản cài đúng cũng bị báo lệch.
PIN_SETTINGS = (PIN_SEARCH_PATH, "PERFORM set_config('quote_all_identifiers', 'off', true)")
#: Trả lại trước khi ra khỏi câu ``DO``: ``set_config(…, true)`` sống tới hết giao dịch, mà câu sau có thể cùng giao dịch.
UNPIN_SETTINGS = (
    "PERFORM set_config('quote_all_identifiers', v_quote_all, true)",
    "PERFORM set_config('search_path', v_search_path, true)",
)
_DECLARE = """v_search_path text := current_setting('search_path');
    v_quote_all text := current_setting('quote_all_identifiers');
    v_diff text;
    v_old_diff text;
    v_present text;
    n_present bigint;"""

#: Đủ bảng nền là bảng THẬT ở lược đồ đã ghim, VÀ tên trần của từng bảng trỏ đúng vào nó (bảng tạm, bảng ở ``pg_catalog`` trùng tên đều che được
#: tên trần). Bảng và dãy số MỚI chưa chắc đã có, nên chỉ đòi ``pg_catalog`` không có thứ trùng tên.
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
        RAISE EXCEPTION 's2lock20261229: bang nen vang mat hoac bi bang trung ten che - dung, khong doi gi'
            USING ERRCODE = '%s', DETAIL = v_diff;
    END IF"""
    % SQLSTATE_BASE_MISSING,
)


def _literal(value: str) -> str:
    """Chỉ cho chữ viết sẵn trong tệp này (không có dấu ``\\``)."""
    return "'%s'" % value.replace("'", "''")


#: Mọi đối tượng CÓ TỪ TRƯỚC kèm các dạng in của bản cũ; trigger giữ nguyên thì bản cũ cũng là bản mới.
OLD_OBJECTS = (*REPLACED_OBJECTS, *((kind, name, (definition,)) for kind, name, definition in KEPT_TRIGGERS))
_OLD_NAMES = {(kind, name) for kind, name, _ in OLD_OBJECTS}
_EXPECTED_ROWS = ",\n        ".join(
    "(%s, %s)" % (", ".join(_literal(v) for v in row), "false" if row[:2] in _OLD_NAMES else "true") for row in EXPECTED_OBJECTS
)
_OLD_ROWS = ",\n        ".join(
    "(%s)" % ", ".join(_literal(v) for v in (kind, name, form)) for kind, name, forms in OLD_OBJECTS for form in forms
)
#: ``n_present`` = số đối tượng HOÀN TOÀN MỚI đang có, ``v_present`` = tên chúng. ``v_diff`` = những cái thiếu / khác so với trạng thái mới, NULL khi
#: đủ và đúng cả. ``v_old_diff`` = những cái trong :data:`OLD_OBJECTS` không còn đúng bản cũ. ``n_present = 0`` và ``v_old_diff`` NULL ⇒ trạng thái
#: cũ; ``v_diff`` NULL ⇒ trạng thái mới; còn lại ⇒ dừng.
INSTALLED_STATE = f"""WITH expected(kind, name, definition, is_new) AS (VALUES
        {_EXPECTED_ROWS}
    ), old_form(kind, name, definition) AS (VALUES
        {_OLD_ROWS}
    ), actual AS (
    {ACTUAL_OBJECTS}
    ), state AS (
    SELECT e.kind || ' ' || e.name AS label, e.is_new, a.name IS NOT NULL AS found,
           a.definition IS NOT DISTINCT FROM e.definition AS is_current,
           EXISTS (
               SELECT 1 FROM old_form o WHERE o.kind = e.kind AND o.name = e.name AND o.definition = a.definition
           ) AS is_old
      FROM expected e LEFT JOIN actual a ON a.kind = e.kind AND a.name = e.name
    )
    SELECT count(*) FILTER (WHERE s.is_new AND s.found),
           string_agg(s.label, '; ' ORDER BY s.label) FILTER (WHERE s.is_new AND s.found),
           string_agg(s.label || CASE WHEN s.found THEN ': khác định nghĩa' ELSE ': thiếu' END, '; ' ORDER BY s.label)
               FILTER (WHERE NOT s.is_current),
           string_agg(s.label || CASE WHEN s.found THEN ': khác bản cũ' ELSE ': thiếu' END, '; ' ORDER BY s.label)
               FILTER (WHERE NOT s.is_new AND NOT s.is_old)
      INTO n_present, v_present, v_diff, v_old_diff
      FROM state s"""

# ---------------------------------------------------------------------------------------------------------------------
# 4. Casbin — chép CỨNG. Cán bộ ALLOW; Quản lý / Kế toán kế thừa cán bộ; Admin wildcard. Lớp chặn thật là cổng Ban thư ký ở ``deps.py``.
#    Câu chèn viết LITERAL từng dòng (không ghép chuỗi) để ``tests/unit/test_casbin_migration_con_cua_mau.py`` ĐỌC được bằng máy; trong
#    ``NOT EXISTS`` / câu đếm, tên vai viết ``concat`` để chỉ có ĐÚNG ba chỗ ghi quyền mang chữ vai.
# ---------------------------------------------------------------------------------------------------------------------
CASBIN_POLICIES = (
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/outcome", "GET", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/proposals", "POST", "allow"),
    ("role:officer", "/api/admission-config/review-sessions/{session_id}/selections/{profile_id}/clear", "POST", "allow"),
)
CASBIN_TEMPLATE_ID = "_s2lock20261229_review_lock"
CASBIN_INSERTS = (
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/outcome', 'GET', 'allow', '_s2lock20261229_review_lock', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/outcome' AND c.v2 = 'GET' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/proposals', 'POST', 'allow', '_s2lock20261229_review_lock', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/proposals' AND c.v2 = 'POST' AND c.v3 = 'allow'
     )""",
    """INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
    SELECT 'p', 'role:officer', '/api/admission-config/review-sessions/{session_id}/selections/{profile_id}/clear', 'POST', 'allow', '_s2lock20261229_review_lock', now()
     WHERE NOT EXISTS (
        SELECT 1 FROM casbin_rule c
         WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v1 = '/api/admission-config/review-sessions/{session_id}/selections/{profile_id}/clear' AND c.v2 = 'POST' AND c.v3 = 'allow'
     )""",
)
CASBIN_CHECK = (
    """SELECT count(DISTINCT (c.v1, c.v2)) INTO n_casbin
      FROM casbin_rule c
     WHERE c.ptype = 'p' AND c.v0 = concat('role', ':officer') AND c.v3 = 'allow'
       AND (c.v1, c.v2) IN (
            ('/api/admission-config/review-sessions/{session_id}/outcome', 'GET'),
            ('/api/admission-config/review-sessions/{session_id}/proposals', 'POST'),
            ('/api/admission-config/review-sessions/{session_id}/selections/{profile_id}/clear', 'POST')
       )""",
    """IF n_casbin <> 3 THEN
        RAISE EXCEPTION 's2lock20261229: dem dong casbin lech' USING ERRCODE = 'QLC46';
    END IF""",
)
#: Hạ cấp gỡ đúng các dòng mang ``template_id`` của migration này.
CASBIN_DELETE = (
    "DELETE FROM casbin_rule WHERE ptype = 'p' AND template_id = '_s2lock20261229_review_lock'",
)


class UpgradeLockTimeout(RuntimeError):
    """Chờ khoá quá :data:`LOCK_TIMEOUT`. Câu ``DO`` rollback trọn ⇒ không còn gì dở dang; chạy lại khi bảng rảnh."""


class S2LockDataPresent(RuntimeError):
    """Hạ cấp khi còn dữ liệu của bước khoá mà cờ cho phép chưa bật — không gỡ gì."""


class S2LockHalfInstalled(RuntimeError):
    """CSDL không ở trạng thái cũ, cũng không ở trạng thái mới — không cài thêm, không gỡ bớt."""


class S2LockBaseMissing(RuntimeError):
    """Bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc bị một bảng trùng tên che — không đổi gì."""


class S2LockInstallMismatch(RuntimeError):
    """Vừa cài hoặc vừa gỡ xong mà lược đồ không đúng như mong đợi — đã rollback trọn."""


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


def _before(locks: Sequence[tuple]) -> str:
    """Phần đầu chung của hai chiều: ghim, đòi đủ bảng nền, khoá, đòi lại, rồi đọc trạng thái. Hỏi bảng nền HAI lần: trước khoá để câu lỗi nêu được
    tên bảng thiếu; sau khoá vì chỉ khi ấy bảng mới không thể bị đổi tên hay dời lược đồ nữa. Câu khoá viết đủ tên lược đồ: khoá bằng tên trần đúng
    lúc bảng thật vắng mặt thì giữ nhầm bảng tạm."""
    lock_statements = tuple(
        "EXECUTE format('LOCK TABLE %%I.%%I IN %s MODE', current_schema(), '%s')" % (mode, table) for table, mode in locks
    )
    lock_timeout = "PERFORM set_config('lock_timeout', '%s', true)" % LOCK_TIMEOUT
    return _join(PIN_SETTINGS, BASE_CHECK, (lock_timeout,), lock_statements, BASE_CHECK, (INSTALLED_STATE,))


def _after() -> str:
    """Phần cuối chung của hai chiều: hỏi bảng nền LẦN CUỐI rồi trả lại cấu hình. Bảng trùng tên có thể được dựng ở ``pg_catalog`` sau lần hỏi
    trước; câu nào đã trúng nó thì giao dịch này còn giữ khoá trên nó, nên nó chưa thể biến mất trước lần hỏi này."""
    return _join(BASE_CHECK, UNPIN_SETTINGS)


def _upgrade_sql() -> str:
    install = _join(SCHEMA_STATEMENTS, STATEMENTS)
    casbin = _join(CASBIN_INSERTS, CASBIN_CHECK)
    return f"""
DO $s2_lock$
DECLARE
    {_DECLARE}
    n_casbin bigint;
BEGIN
    {_before(UPGRADE_LOCKS)};
    IF n_present = 0 AND v_old_diff IS NULL THEN
    {install};
    {INSTALLED_STATE};
        IF v_diff IS NOT NULL THEN
            RAISE EXCEPTION 's2lock20261229: vua cai xong ma sai dinh nghia - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = v_diff;
        END IF;
    ELSIF v_diff IS NOT NULL THEN
        RAISE EXCEPTION 's2lock20261229: do dang, co % doi tuong moi - dung, khong cai them', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = CASE WHEN n_present = 0 THEN v_old_diff ELSE v_diff END;
    ELSE
        RAISE NOTICE 's2lock20261229: luoc do da cai du tu lan truoc, bo qua phan cai';
    END IF;
    {casbin};
    {_after()};
    RAISE NOTICE 's2lock20261229: khoa lan xet da cai';
END
$s2_lock$
"""


def _known_error(e: DBAPIError, direction: str) -> Optional[RuntimeError]:
    """Lỗi mang SQLSTATE của migration này ⇒ lỗi nói rõ phải xem gì, ``None`` nếu là lỗi khác. ``detail`` do chính câu ``DO`` soạn: chỉ tên đối
    tượng trong hằng của tệp này và số đếm. Mọi ca: câu ``DO`` đã rollback trọn.

    Nơi gọi phải ném lỗi này NGOÀI khối ``except``: ném bên trong thì lỗi CSDL còn treo ở ``__context__`` và lớp che của ``env.py`` thay mọi chữ
    trùng ``detail`` ⇒ mất đúng danh sách tên."""
    state, detail = _error_field(e, "sqlstate", "pgcode"), _error_field(e, "detail")
    head = "%s s2lock20261229 dừng: " % direction
    if state == _SQLSTATE_LOCK_TIMEOUT:
        return UpgradeLockTimeout(
            head + "chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh." % LOCK_TIMEOUT
        )
    if state == SQLSTATE_BASE_MISSING:
        return S2LockBaseMissing(
            head + "có bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, hoặc pg_catalog có bảng / dãy số trùng tên. Không đổi gì — xem lại "
            "CSDL trước khi chạy lại. Tên: %s." % detail
        )
    if state == SQLSTATE_HALF_INSTALLED:
        return S2LockHalfInstalled(
            head + "CSDL không đúng nguyên bản trước hay sau migration này (cần đủ %d đối tượng đúng bản mới, hoặc chưa có đối tượng mới nào và "
            "%d đối tượng có từ trước còn đúng bản cũ). Không đổi gì — đối chiếu lược đồ bằng tay trước khi chạy lại. Lệch: %s."
            % (INSTALLED_TOTAL, len(OLD_OBJECTS), detail)
        )
    if state == SQLSTATE_INSTALL_MISMATCH:
        what, label = (
            ("vừa gỡ xong mà lược đồ chưa về đúng bản cũ", "Còn lại hoặc khác bản cũ") if direction == "Hạ cấp"
            else ("vừa cài xong mà có đối tượng không đúng định nghĩa", "Lệch")
        )
        return S2LockInstallMismatch(
            head + "%s. Giao dịch của khối DO đã bị rollback — xem thứ gì trên máy này xen vào (event trigger, đối tượng trùng tên "
            "ở pg_catalog, bản PostgreSQL khác). %s lúc kiểm, trước khi hoàn tác: %s." % (what, label, detail)
        )
    if state == SQLSTATE_DOWNGRADE_DATA_PRESENT:
        return S2LockDataPresent(
            head + "còn dữ liệu của bước khoá (%s). Không gỡ gì. Mở khoá hết các lần xét, lùi ảnh ứng dụng và giữ lược đồ, hoặc đặt %s=1 nếu "
            "thật sự muốn xoá." % (detail, DOWNGRADE_FLAG)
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


# ---------------------------------------------------------------------------------------------------------------------
# 5. Hạ cấp.
# ---------------------------------------------------------------------------------------------------------------------
_OLD_KINDS = (
    "'admit_over_major_quota','consider_next_choice','defer_supplement','admit_without_ethnic_bonus','exclude_this_session',"
    "'keep_despite_inactive'"
)
#: ``(biến đếm, nhãn trong câu lỗi, bảng, điều kiện)`` — bảy loại dữ liệu mà bản cũ không giữ được. Kết quả cuối ở dòng đi theo lượt khoá nên
#: không đếm riêng. Dấu mở khoá thì đếm riêng: trigger chỉ cho ghi nó lúc mở khoá, nhưng dòng ghi khi trigger tắt vẫn là dữ liệu sẽ mất.
DOWNGRADE_DATA = (
    ("n_locked", "lần xét đang khoá", "admission_review_session", "status = 'locked'"),
    ("n_unlocked", "lần xét có dấu mở khoá", "admission_review_session", "unlocked_at IS NOT NULL"),
    ("n_runs", "lượt đề xuất hoặc lượt khoá", "admission_review_run", "kind <> 'evaluate'"),
    ("n_selections", "lựa chọn loại mới", "admission_review_selection", "kind NOT IN (%s)" % _OLD_KINDS),
    ("n_caps", "dòng số trên giấy", NEW_TABLE, "true"),
    ("n_mistakes", "dấu đưa nhầm", "admission_review_session_member", "removed_as_mistake"),
    ("n_seat_ties", "dòng kết quả có số chỗ của nhóm bằng điểm", "admission_review_row", "seat_ties <> '{}'"),
)
#: Trigger CÓ TỪ TRƯỚC cấm đúng những việc :data:`PURGE_DATA` làm (mở khoá bằng SQL, xoá và sửa lượt, xoá dòng, xoá lựa chọn): tắt rồi bật lại trong
#: cùng câu ``DO``, và phép so sau khi gỡ đòi chúng đang bật. Khoá ngoại vẫn chạy suốt nên không để lại dòng mồ côi.
PURGE_PAUSED_TRIGGERS = (
    ("admission_review_session", "trg_admission_review_session_scope_guard"),
    ("admission_review_run", "trg_admission_review_run_guard"),
    ("admission_review_row", "trg_admission_review_row_guard"),
    ("admission_review_selection", "trg_admission_review_selection_guard"),
)
#: CHỈ có mặt trong câu ``DO`` khi cờ cho phép bật. Lần xét đang khoá trở về nháp (không xoá được lần xét); lượt khoá trước, đề xuất sau vì lượt sau
#: dựa vào lượt trước. Lựa chọn của một em là MỘT chuỗi, dòng sau nối vào dòng trước: cắt từ dòng loại mới đầu tiên trở đi, kể cả dòng loại cũ đứng
#: sau nó, thì phần còn lại vẫn là chuỗi liền. Số trên giấy, dấu "đưa nhầm", dấu mở khoá mất theo bảng và cột. Số chỗ của nhóm bằng điểm cũng
#: mất theo cột, mà nâng lại thì cột ấy trống: lượt kiểm nào từng có số chỗ phải đổi nhãn bộ luật, để bản mới coi là kết quả của luật cũ và
#: đòi kiểm lại.
PURGE_DATA = (
    "UPDATE admission_review_session SET status = 'draft', version = version + 1, lock_run_id = NULL, locked_by_user_id = NULL, "
    "locked_at = NULL WHERE status = 'locked'",
    "DELETE FROM admission_review_row w USING admission_review_run r WHERE r.id = w.run_id AND r.kind <> 'evaluate'",
    "DELETE FROM admission_review_run WHERE kind = 'lock'",
    "DELETE FROM admission_review_run WHERE kind = 'proposal'",
    "UPDATE admission_review_run r SET rule_version = left(r.rule_version, 40) || '-ha-cap' WHERE EXISTS ("
    "SELECT 1 FROM admission_review_row w WHERE w.run_id = r.id AND w.seat_ties <> '{}')",
    "DELETE FROM admission_review_selection x USING ("
    "SELECT n.session_id, n.profile_id, min(n.id) AS first_id FROM admission_review_selection n WHERE n.kind NOT IN (%s) "
    "GROUP BY n.session_id, n.profile_id) f "
    "WHERE x.session_id = f.session_id AND x.profile_id = f.profile_id AND x.id >= f.first_id" % _OLD_KINDS,
)
DROP_TRIGGERS = (
    "DROP TRIGGER trg_admission_quota_table_unlock_guard ON admission_quota_table",
    "DROP TRIGGER trg_admission_review_session_lock_guard ON admission_review_session",
    "DROP TRIGGER trg_admission_review_run_lock_guard ON admission_review_run",
    "DROP TRIGGER trg_admission_review_row_outcome_guard ON admission_review_row",
    "DROP TRIGGER trg_admission_review_session_cap_guard ON admission_review_session_cap",
    "DROP TRIGGER trg_offering_academic_info_quota_lock_guard ON offering_academic_info",
)
#: Đưa lược đồ về ĐÚNG bản trước. Khoá ngoại của lần xét tới lượt khoá gỡ trước UNIQUE của bảng lượt mà nó trỏ vào.
DROP_STATEMENTS = (
    *DROP_TRIGGERS,
    "DROP FUNCTION admission_quota_table_unlock_guard()",
    "DROP FUNCTION admission_review_session_lock_guard()",
    "DROP FUNCTION admission_review_run_lock_guard()",
    "DROP FUNCTION admission_review_row_outcome_guard()",
    "DROP FUNCTION admission_review_session_cap_guard()",
    "DROP FUNCTION admission_review_take_year_lock(integer, text)",
    "DROP TABLE admission_review_session_cap",
    "DROP INDEX ix_admission_review_row_admitted_profile",
    "ALTER TABLE admission_review_session DROP CONSTRAINT fk_admission_review_session_lock_run, "
    "DROP CONSTRAINT fk_admission_review_session_locked_by, DROP CONSTRAINT fk_admission_review_session_unlocked_by, "
    "DROP CONSTRAINT ck_admission_review_session_locked, DROP CONSTRAINT ck_admission_review_session_locked_scope, "
    "DROP CONSTRAINT ck_admission_review_session_unlocked, DROP COLUMN lock_run_id, DROP COLUMN locked_by_user_id, DROP COLUMN locked_at, "
    "DROP COLUMN unlocked_by_user_id, DROP COLUMN unlocked_at, DROP COLUMN unlock_reason",
    "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_status, "
    "ADD CONSTRAINT ck_admission_review_session_status CHECK (status IN ('draft','cancelled'))",
    "ALTER TABLE admission_review_run DROP CONSTRAINT fk_admission_review_run_based_on, "
    "DROP CONSTRAINT uq_admission_review_run_id_session, DROP CONSTRAINT ck_admission_review_run_based_on, DROP COLUMN based_on_run_id, "
    "DROP COLUMN selection_cutoff_id",
    "ALTER TABLE admission_review_run DROP CONSTRAINT ck_admission_review_run_kind, "
    "ADD CONSTRAINT ck_admission_review_run_kind CHECK (kind IN ('evaluate'))",
    "ALTER TABLE admission_review_row DROP CONSTRAINT ck_admission_review_row_outcome, "
    "DROP CONSTRAINT ck_admission_review_row_decision_source, DROP CONSTRAINT ck_admission_review_row_seat_ties, DROP COLUMN seat_ties, "
    "DROP COLUMN outcome, DROP COLUMN decision_source, DROP COLUMN selection_ids, DROP COLUMN final_choice_id, "
    "DROP COLUMN final_offering_academic_info_id, DROP COLUMN final_offering_id, DROP COLUMN final_admission_path_id, "
    "DROP COLUMN final_review_total",
    "ALTER TABLE admission_review_session_member DROP CONSTRAINT ck_admission_review_session_member_mistake, "
    "DROP COLUMN removed_as_mistake",
    "ALTER TABLE admission_review_selection DROP CONSTRAINT ck_admission_review_selection_clear_supersedes",
    "ALTER TABLE admission_review_selection DROP CONSTRAINT ck_admission_review_selection_kind, "
    "ADD CONSTRAINT ck_admission_review_selection_kind CHECK (kind IN ('admit_over_major_quota','consider_next_choice','defer_supplement',"
    "'admit_without_ethnic_bonus','exclude_this_session','keep_despite_inactive'))",
    "ALTER TABLE admission_review_selection DROP CONSTRAINT ck_admission_review_selection_note_required, "
    "ADD CONSTRAINT ck_admission_review_selection_note_required CHECK (kind NOT IN ('exclude_this_session','defer_supplement') "
    "OR note IS NOT NULL)",
    OLD_SQL_FN_SELECTION_GUARD,
    OLD_SQL_FN_MEMBER_GUARD,
)


def _purge_statements() -> tuple:
    pause = tuple("ALTER TABLE %s DISABLE TRIGGER %s" % x for x in PURGE_PAUSED_TRIGGERS)
    resume = tuple("ALTER TABLE %s ENABLE TRIGGER %s" % x for x in PURGE_PAUSED_TRIGGERS)
    return (*pause, *PURGE_DATA, *resume)


def _downgrade_sql(*, drop_data: bool) -> str:
    """``drop_data`` vào thẳng câu lệnh: hỏi lại cấu hình của phiên CSDL thì giá trị đặt sẵn ở vai trò hay ở CSDL cũng cho xoá được. Không có cờ
    thì câu ``DO`` không chứa câu xoá nào."""
    declare = "\n    ".join("%s bigint;" % variable for variable, *_ in DOWNGRADE_DATA)
    counts = _join(
        "SELECT count(*) INTO %s FROM %s WHERE %s" % (variable, table, condition) for variable, _, table, condition in DOWNGRADE_DATA
    )
    total = " + ".join(variable for variable, *_ in DOWNGRADE_DATA)
    detail = ", '; ', ".join("'%s: ', %s" % (label, variable) for variable, label, *_ in DOWNGRADE_DATA)
    drops = _join(DROP_TRIGGERS, _purge_statements() if drop_data else (), DROP_STATEMENTS[len(DROP_TRIGGERS) :])
    return f"""
DO $s2_lock_down$
DECLARE
    {_DECLARE}
    {declare}
BEGIN
    {_before(DOWNGRADE_LOCKS)};
    IF v_diff IS NULL THEN
        LOCK TABLE {NEW_TABLE} IN ACCESS EXCLUSIVE MODE;
    {counts};
        IF {total} > 0 AND NOT {"true" if drop_data else "false"} THEN
            RAISE EXCEPTION 's2lock20261229 downgrade: con du lieu cua buoc khoa - dung, khong go gi'
                USING ERRCODE = '{SQLSTATE_DOWNGRADE_DATA_PRESENT}', DETAIL = concat({detail});
        END IF;
    {drops};
    {INSTALLED_STATE};
        IF n_present <> 0 OR v_old_diff IS NOT NULL THEN
            RAISE EXCEPTION 's2lock20261229 downgrade: vua go xong ma chua ve dung ban cu - rollback'
                USING ERRCODE = '{SQLSTATE_INSTALL_MISMATCH}', DETAIL = concat_ws('; ', v_present, v_old_diff);
        END IF;
    ELSIF n_present <> 0 OR v_old_diff IS NOT NULL THEN
        RAISE EXCEPTION 's2lock20261229 downgrade: do dang, co % doi tuong moi - dung, khong go gi', n_present
            USING ERRCODE = '{SQLSTATE_HALF_INSTALLED}', DETAIL = CASE WHEN n_present = 0 THEN v_old_diff ELSE v_diff END;
    ELSE
        RAISE NOTICE 's2lock20261229 downgrade: luoc do da go tu lan truoc, bo qua phan go';
    END IF;
    {_join(CASBIN_DELETE)};
    {_after()};
END
$s2_lock_down$
"""


def downgrade() -> None:
    """FAIL-CLOSED: còn dữ liệu của bước khoá ⇒ dừng, trừ khi ``S2_LOCK_DOWNGRADE_DROP_DATA_ENABLED=1``."""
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
