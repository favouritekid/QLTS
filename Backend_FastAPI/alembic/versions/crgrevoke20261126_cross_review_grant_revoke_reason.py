"""E6 (owner 26-11, sau diễn tập giao diện) — lưu lý do thu hồi quyền DUYỆT CHÉO, như quyền Thư ký Hội đồng.

Revision ID: crgrevoke20261126
Revises: thcsmap20261122
Create Date: 2026-11-26

Bảng ``document_cross_review_grant`` có ``revoked_at`` / ``revoked_by_user_id`` mà không có cột lý do; quyền Thư ký
(``admission_review_secretary_grant``, ``gd2c20261122``) có ``revoke_reason``. Owner chốt: lưu và hiện lý do thu hồi như
quyền Thư ký. Thêm:

* cột ``revoke_reason TEXT NULL``;
* CHECK ``ck_cross_review_grant_revoke_reason`` — có thì không rỗng (chuỗi chép NGUYÊN từ model
  ``CK_CROSS_REVIEW_GRANT_REVOKE_REASON_SQL``; ``tests/unit/test_migration_go_sau_phu_du.py`` so hai bên).

KHÔNG chép ngược lý do cho quyền thu hồi TRƯỚC migration (để NULL): bảng quyền Thư ký là bảng MỚI nên không có tiền lệ chép
ngược; lý do cũ vẫn còn nguyên ở ``entity_audit_log`` (``entity_type='document_cross_review_grant'``, ``action='revoked'``,
cột ``reason``). KHÔNG thêm ràng buộc "đã thu hồi ⇒ có lý do": dòng cũ sẽ vi phạm; mọi đường thu hồi mới đi qua MỘT hàm ghi
(``document_cross_review_service._write_revocations``) và hàm ấy từ chối lý do rỗng.

MỘT câu ``DO`` mỗi chiều (``env.py`` chạy ``AUTOCOMMIT`` ⇒ chỉ một câu mới là một giao dịch). Cột / CHECK CHƯA có ⇒ tạo; ĐÃ
có (CSDL dựng bằng ``create_all`` của model) ⇒ SO ĐỊNH NGHĨA (kiểu ``text``, cho NULL, không mặc định; CHECK so với MẪU
dựng trên bảng tạm), lệch ⇒ RAISE ``QLT06`` khi CHƯA ghi gì. Hậu kiểm trước khi câu ``DO`` kết thúc (CLAUDE.md chung §8).
``ADD COLUMN`` không mặc định chỉ đổi catalog (không viết lại bảng) nhưng cần khoá ``ACCESS EXCLUSIVE`` ngắn ⇒
``lock_timeout`` 10 s: chờ quá ⇒ câu ``DO`` lùi trọn, chạy lại khi bảng rảnh.

Hạ cấp: gỡ CHECK + cột. Lý do thu hồi đã ghi vào cột MẤT khỏi bảng nhưng KHÔNG mất hẳn — cùng câu đã ghi ở
``entity_audit_log`` trong CÙNG giao dịch thu hồi (``_write_revocations``) ⇒ không cần cờ cho phép.
"""
from typing import Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "crgrevoke20261126"
down_revision: Union[str, None] = "thcsmap20261122"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
#: SQLSTATE riêng khi cột / CHECK CÙNG TÊN đã có nhưng LỆCH định nghĩa (``env.py`` che chữ lỗi CSDL, chỉ giữ SQLSTATE).
SQLSTATE_EXISTING_MISMATCH = "QLT06"

#: Chép NGUYÊN từ ``app/models/admission_config/document_review.py`` (``CK_CROSS_REVIEW_GRANT_REVOKE_REASON_SQL``).
SQL_CK_REVOKE_REASON = "revoke_reason IS NULL OR length(btrim(revoke_reason)) > 0"

UPGRADE_SQL = f"""
DO $crgrevoke$
DECLARE
    v_co_cot boolean;
    v_co_ck boolean;
    v_mau text;
    v_ghi text := '';
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE document_cross_review_grant IN ACCESS EXCLUSIVE MODE;

    -- PHA 1 - KIEM (chi doc catalog + bang mau TAM). Lech => RAISE khi CHUA ghi gi.
    v_co_cot := EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'document_cross_review_grant' AND column_name = 'revoke_reason'
    );
    v_co_ck := EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_cross_review_grant_revoke_reason' AND conrelid = 'document_cross_review_grant'::regclass
    );
    IF v_co_cot AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'document_cross_review_grant' AND column_name = 'revoke_reason'
          AND data_type = 'text' AND is_nullable = 'YES' AND column_default IS NULL AND collation_name IS NULL
    ) THEN
        RAISE EXCEPTION 'crgrevoke20261126: cot revoke_reason da co nhung LECH dinh nghia'
            USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
    END IF;
    CREATE TEMP TABLE crgrevoke_mau (revoke_reason text) ON COMMIT DROP;
    ALTER TABLE crgrevoke_mau ADD CONSTRAINT crgrevoke_mau_ck CHECK ({SQL_CK_REVOKE_REASON});
    SELECT pg_get_constraintdef(oid) INTO v_mau FROM pg_constraint
     WHERE conrelid = 'crgrevoke_mau'::regclass AND conname = 'crgrevoke_mau_ck';
    IF v_co_ck AND NOT (v_mau IS NOT NULL AND EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_cross_review_grant_revoke_reason' AND conrelid = 'document_cross_review_grant'::regclass
          AND contype = 'c' AND convalidated AND pg_get_constraintdef(oid) = v_mau
    )) THEN
        RAISE EXCEPTION 'crgrevoke20261126: ck_cross_review_grant_revoke_reason da co nhung LECH dinh nghia'
            USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
    END IF;
    IF v_co_ck AND NOT v_co_cot THEN
        RAISE EXCEPTION 'crgrevoke20261126: CHECK co ma cot khong co' USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
    END IF;
    DROP TABLE crgrevoke_mau;

    -- PHA 2 - TAO phan con thieu (DDL thuoc giao dich).
    IF NOT v_co_cot THEN
        ALTER TABLE document_cross_review_grant ADD COLUMN revoke_reason TEXT;
        v_ghi := v_ghi || ' cot: da tao;';
    ELSE
        v_ghi := v_ghi || ' cot: da co, khop;';
    END IF;
    IF NOT v_co_ck THEN
        ALTER TABLE document_cross_review_grant
            ADD CONSTRAINT ck_cross_review_grant_revoke_reason CHECK ({SQL_CK_REVOKE_REASON});
        v_ghi := v_ghi || ' check: da tao;';
    ELSE
        v_ghi := v_ghi || ' check: da co, khop;';
    END IF;

    -- HAU KIEM (truoc khi cau DO ket thuc): ca hai doi tuong phai co.
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'document_cross_review_grant' AND column_name = 'revoke_reason'
          AND data_type = 'text' AND is_nullable = 'YES'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_cross_review_grant_revoke_reason' AND conrelid = 'document_cross_review_grant'::regclass
    ) THEN
        RAISE EXCEPTION 'crgrevoke20261126: hau kiem that bai - cot / CHECK khong co sau khi tao';
    END IF;
    RAISE NOTICE 'crgrevoke20261126: ly do thu hoi quyen duyet cheo:%', v_ghi;
END
$crgrevoke$
"""

DOWNGRADE_SQL = f"""
DO $crgrevoke_down$
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE document_cross_review_grant IN ACCESS EXCLUSIVE MODE;
    ALTER TABLE document_cross_review_grant DROP CONSTRAINT ck_cross_review_grant_revoke_reason;
    ALTER TABLE document_cross_review_grant DROP COLUMN revoke_reason;
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'document_cross_review_grant' AND column_name = 'revoke_reason'
    ) THEN
        RAISE EXCEPTION 'crgrevoke20261126: hau kiem ha cap that bai - cot revoke_reason van con';
    END IF;
    RAISE NOTICE 'crgrevoke20261126: da go cot revoke_reason (ly do van con o entity_audit_log)';
END
$crgrevoke_down$
"""


class UpgradeLockTimeout(RuntimeError):
    """Chờ khoá quá ``LOCK_TIMEOUT``. Câu ``DO`` rollback trọn ⇒ không còn gì dở dang; chạy lại khi bảng rảnh."""


class ExistingObjectMismatch(RuntimeError):
    """Cột / CHECK cùng tên đã có nhưng LỆCH định nghĩa của model. Phát hiện ở pha KIỂM, khi CHƯA ghi gì ⇒ phiên bản
    Alembic không đổi — người vận hành so tay rồi gỡ / sửa đối tượng ấy trước khi nâng lại."""


def _sqlstate(e: DBAPIError) -> str:
    orig = getattr(e, "orig", None)
    for o in (orig, getattr(orig, "__cause__", None)):
        for a in ("sqlstate", "pgcode"):
            v = getattr(o, a, None)
            if isinstance(v, str) and v:
                return v
    return ""


def _chay(sql: str, chieu: str) -> None:
    bind = op.get_bind()
    try:
        # exec_driver_sql: câu có ``$`` (dollar-quote) — không qua ``text()``.
        bind.exec_driver_sql(sql)
    except DBAPIError as e:
        ma = _sqlstate(e)
        if ma == _SQLSTATE_LOCK_TIMEOUT:
            raise UpgradeLockTimeout(
                "%s crgrevoke20261126 dừng: chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh."
                % (chieu, LOCK_TIMEOUT)
            ) from None
        if ma == SQLSTATE_EXISTING_MISMATCH:
            raise ExistingObjectMismatch(
                "%s crgrevoke20261126 dừng (SQLSTATE %s): cột revoke_reason / CHECK ck_cross_review_grant_revoke_reason "
                "đã có nhưng LỆCH định nghĩa của model. Chưa ghi gì, phiên bản Alembic không đổi." % (chieu, ma)
            ) from None
        raise


def upgrade() -> None:
    _chay(UPGRADE_SQL, "Nâng cấp")


def downgrade() -> None:
    _chay(DOWNGRADE_SQL, "Hạ cấp")
