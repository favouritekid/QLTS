"""R39 (owner 28-11, Codex rà lại lần 2 gói sửa lỗi diễn tập — Y1 CHẶN) — chỉ mục DUY NHẤT trên email tài khoản đã gập hoa thường ASCII.

Revision ID: emailfold20261128
Revises: crgrevoke20261126
Create Date: 2026-11-28

Căn cứ: ``logs-P5/cong-bo-ket-qua/dien-tap-giao-dien/QUYET-DINH-R39-R40-CHUP-2026-11-28.md`` (R39: chỉ mục duy nhất trên email đã
gập ASCII ``translate`` ngay trong đoàn này; production đo 0 trùng — R37: 22 tài khoản, 0 trùng gập ASCII lẫn ``lower()``, 0 email
ngoài ASCII).

Khoá tư vấn R31 (``UserRepository.email_in_use_by_other``) chỉ tuần tự hoá các đường ĐI QUA cổng kiểm trùng; Codex Y1 chỉ ra đường
nạp Excel ghi email thẳng. Chỉ mục này là chốt ở CSDL cho MỌI đường: ``uq_user_email_ascii_fold`` trên
``translate(email, 'A…Z', 'a…z')`` — chép NGUYÊN câu tạo từ model (``app/models/user.py``, biểu thức chung
``app.utils.email_case.sql_fold_email_case``; migration không import mã ứng dụng) — ``tests/unit/test_migration_go_sau_phu_du.py``
so câu này với câu biên dịch từ model. ``email`` là ``NOT NULL`` ở model ⇒ chỉ mục toàn phần, không vế ``WHERE``.

KHÔNG ``CONCURRENTLY``: khuôn của các migration trong đoàn này là MỘT câu ``DO`` mỗi chiều (``env.py`` chạy ``AUTOCOMMIT`` ⇒ chỉ một
câu mới là một giao dịch — kiểm trùng, tạo và hậu kiểm cùng lùi trọn), còn ``CREATE INDEX CONCURRENTLY`` không chạy được trong
giao dịch và khi đổ vì trùng để lại chỉ mục ``INVALID`` phải dọn tay. Bảng ``user`` ở production có 22 dòng ⇒ khoá ngắn.
``LOCK TABLE "user" IN SHARE MODE`` (mức ``CREATE INDEX`` vẫn cần) lấy TRƯỚC phép đếm trùng ⇒ không dòng nào chen vào giữa phép
đếm và câu tạo; ``lock_timeout`` 10 s: chờ quá ⇒ câu ``DO`` lùi trọn, chạy lại khi bảng rảnh.

Nâng cấp — ba pha trong MỘT câu ``DO``:

1. KIỂM (chỉ đọc catalog + bảng mẫu TẠM): chỉ mục CÙNG TÊN đã có (CSDL dựng bằng ``create_all`` của model HEAD; các test migration
   cũ nâng tới ``head`` trên CSDL ấy) ⇒ SO ĐỊNH NGHĨA với MẪU dựng đúng câu trên bảng tạm ``(LIKE "user")`` (duy nhất, hợp lệ,
   không vế ``WHERE``, phần sau ``USING`` của ``pg_get_indexdef`` bằng nhau). Lệch ⇒ RAISE ``QLT07`` khi CHƯA ghi gì.
2. Chưa có ⇒ ĐẾM nhóm email trùng khi gập (chỉ đếm SỐ NHÓM, không đọc ra địa chỉ nào): > 0 ⇒ RAISE ``QLT08`` (fail-closed, chưa
   tạo gì; phần Python đếm lại để báo số nhóm vì ``env.py`` che chữ lỗi CSDL). 0 ⇒ ``CREATE UNIQUE INDEX``.
3. HẬU KIỂM trước khi câu ``DO`` kết thúc: chỉ mục có, duy nhất, hợp lệ (CLAUDE.md chung §8).

Trước khi nâng cấp production, đo lại (chỉ đọc) đúng phiếu ``dem-email-trung.sql`` (R37) — phải còn 0 nhóm trùng.

Hạ cấp: gỡ chỉ mục. Không đổi dữ liệu ở chiều nào ⇒ không cần cờ cho phép.
"""
from typing import Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "emailfold20261128"
down_revision: Union[str, None] = "crgrevoke20261126"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
#: SQLSTATE riêng (``env.py`` che chữ lỗi CSDL, chỉ giữ SQLSTATE).
SQLSTATE_EXISTING_MISMATCH = "QLT07"
SQLSTATE_DUPLICATE_GROUPS = "QLT08"

INDEX_NAME = "uq_user_email_ascii_fold"
# ---------------------------------------------------------------------------------------------------------------------
# Chép NGUYÊN từ ``app/utils/email_case.py`` (``ASCII_UPPER`` / ``ASCII_LOWER``) và câu biên dịch của chỉ mục model
# (``CreateIndex`` trên phương ngữ PostgreSQL). ``tests/unit/test_migration_go_sau_phu_du.py`` so cả ba.
# ---------------------------------------------------------------------------------------------------------------------
ASCII_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
ASCII_LOWER = "abcdefghijklmnopqrstuvwxyz"
SQL_FOLD_EXPR = "translate(email, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"
SQL_CREATE_INDEX = 'CREATE UNIQUE INDEX uq_user_email_ascii_fold ON "user" (' + SQL_FOLD_EXPR + ")"
#: Số NHÓM email trùng khi gập (mỗi nhóm ≥ 2 tài khoản) — chỉ một con số, không địa chỉ nào.
SQL_COUNT_DUPLICATE_GROUPS = (
    'SELECT count(*) FROM (SELECT 1 FROM "user" GROUP BY ' + SQL_FOLD_EXPR + " HAVING count(*) > 1) AS nhom_trung"
)

_SQL_COUNT_DUPLICATE_GROUPS_INTO = SQL_COUNT_DUPLICATE_GROUPS.replace(
    "SELECT count(*) FROM", "SELECT count(*) INTO v_nhom FROM", 1
)

UPGRADE_SQL = f"""
DO $emailfold$
DECLARE
    v_cm regclass;
    v_mau text;
    v_nhom bigint;
    v_ghi text;
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE "user" IN SHARE MODE;

    -- PHA 1 - KIEM (chi doc catalog + bang mau TAM). Lech => RAISE khi CHUA ghi gi.
    v_cm := to_regclass('{INDEX_NAME}');
    CREATE TEMP TABLE emailfold_mau (LIKE "user") ON COMMIT DROP;
    CREATE UNIQUE INDEX emailfold_mau_uq ON emailfold_mau ({SQL_FOLD_EXPR});
    SELECT regexp_replace(pg_get_indexdef(indexrelid), '^.*? USING ', '') INTO v_mau FROM pg_index
     WHERE indexrelid = 'emailfold_mau_uq'::regclass;
    IF v_cm IS NOT NULL AND NOT (v_mau IS NOT NULL AND EXISTS (
        SELECT 1 FROM pg_index
        WHERE indexrelid = v_cm AND indrelid = '"user"'::regclass
          AND indisunique AND indisvalid AND indpred IS NULL
          AND regexp_replace(pg_get_indexdef(indexrelid), '^.*? USING ', '') = v_mau
    )) THEN
        RAISE EXCEPTION 'emailfold20261128: {INDEX_NAME} da co nhung LECH dinh nghia'
            USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
    END IF;
    DROP TABLE emailfold_mau;

    -- PHA 2 - chua co => DEM nhom trung (chi so nhom), > 0 => dung; 0 => TAO.
    IF v_cm IS NULL THEN
        {_SQL_COUNT_DUPLICATE_GROUPS_INTO};
        IF v_nhom > 0 THEN
            RAISE EXCEPTION 'emailfold20261128: % nhom email trung khi gap hoa thuong ASCII - chua tao chi muc', v_nhom
                USING ERRCODE = '{SQLSTATE_DUPLICATE_GROUPS}';
        END IF;
        {SQL_CREATE_INDEX};
        v_ghi := 'chi muc: da tao';
    ELSE
        v_ghi := 'chi muc: da co, khop';
    END IF;

    -- PHA 3 - HAU KIEM (truoc khi cau DO ket thuc).
    IF NOT EXISTS (
        SELECT 1 FROM pg_index
        WHERE indexrelid = to_regclass('{INDEX_NAME}') AND indrelid = '"user"'::regclass AND indisunique AND indisvalid
    ) THEN
        RAISE EXCEPTION 'emailfold20261128: hau kiem that bai - chi muc khong co / khong hop le sau khi tao';
    END IF;
    RAISE NOTICE 'emailfold20261128: email gap hoa thuong ASCII duy nhat: %', v_ghi;
END
$emailfold$
"""

DOWNGRADE_SQL = f"""
DO $emailfold_down$
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE "user" IN ACCESS EXCLUSIVE MODE;
    DROP INDEX {INDEX_NAME};
    IF to_regclass('{INDEX_NAME}') IS NOT NULL THEN
        RAISE EXCEPTION 'emailfold20261128: hau kiem ha cap that bai - chi muc van con';
    END IF;
    RAISE NOTICE 'emailfold20261128: da go {INDEX_NAME} (du lieu giu nguyen)';
END
$emailfold_down$
"""


class UpgradeLockTimeout(RuntimeError):
    """Chờ khoá quá ``LOCK_TIMEOUT``. Câu ``DO`` rollback trọn ⇒ không còn gì dở dang; chạy lại khi bảng rảnh."""


class ExistingObjectMismatch(RuntimeError):
    """Chỉ mục cùng tên đã có nhưng LỆCH định nghĩa của model. Phát hiện ở pha KIỂM, khi CHƯA ghi gì ⇒ phiên bản Alembic không
    đổi — người vận hành so tay rồi gỡ / sửa chỉ mục ấy trước khi nâng lại."""


class DuplicateFoldedEmails(RuntimeError):
    """Có tài khoản trùng email khi gập hoa thường ASCII ⇒ KHÔNG tạo chỉ mục (fail-closed). Chưa ghi gì, phiên bản Alembic không đổi.
    Người vận hành gộp / sửa các tài khoản trùng (owner quyết từng ca) rồi nâng lại."""


def _sqlstate(e: DBAPIError) -> str:
    orig = getattr(e, "orig", None)
    for o in (orig, getattr(orig, "__cause__", None)):
        for a in ("sqlstate", "pgcode"):
            v = getattr(o, a, None)
            if isinstance(v, str) and v:
                return v
    return ""


def _so_nhom_trung(bind) -> str:
    """Đếm lại số nhóm trùng (chỉ đọc, sau khi câu ``DO`` đã lùi) để câu báo có con số — chữ lỗi CSDL bị ``env.py`` che."""
    try:
        return str(bind.exec_driver_sql(SQL_COUNT_DUPLICATE_GROUPS).scalar())
    except DBAPIError:
        return "?"


def _chay(sql: str, chieu: str) -> None:
    bind = op.get_bind()
    try:
        # exec_driver_sql: câu có ``$`` (dollar-quote) — không qua ``text()``.
        bind.exec_driver_sql(sql)
    except DBAPIError as e:
        ma = _sqlstate(e)
        if ma == _SQLSTATE_LOCK_TIMEOUT:
            raise UpgradeLockTimeout(
                "%s emailfold20261128 dừng: chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh."
                % (chieu, LOCK_TIMEOUT)
            ) from None
        if ma == SQLSTATE_EXISTING_MISMATCH:
            raise ExistingObjectMismatch(
                "%s emailfold20261128 dừng (SQLSTATE %s): chỉ mục %s đã có nhưng LỆCH định nghĩa của model. Chưa ghi gì, "
                "phiên bản Alembic không đổi." % (chieu, ma, INDEX_NAME)
            ) from None
        if ma == SQLSTATE_DUPLICATE_GROUPS:
            raise DuplicateFoldedEmails(
                "%s emailfold20261128 dừng (SQLSTATE %s): %s nhóm tài khoản trùng email khi gập hoa thường ASCII — CHƯA tạo "
                "chỉ mục %s, phiên bản Alembic không đổi. Xử lý các tài khoản trùng rồi nâng lại."
                % (chieu, ma, _so_nhom_trung(bind), INDEX_NAME)
            ) from None
        raise


def upgrade() -> None:
    _chay(UPGRADE_SQL, "Nâng cấp")


def downgrade() -> None:
    _chay(DOWNGRADE_SQL, "Hạ cấp")
