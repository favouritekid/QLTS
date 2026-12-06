"""Nợ 13 (R150, 04-12) — gỡ HAI chỉ mục trùng khoá chính: ``ix_login_history_id``, ``ix_staff_zalo_bot_link_id``.

Revision ID: n13pkidx20261204
Revises: emailfold20261128
Create Date: 2026-12-04

Căn cứ: phiếu đo production CHỈ ĐỌC 04-12 (``logs-P5/cong-bo-ket-qua/ra-bao-mat/goi-d/phieu-do-worker/
KET-QUA-PHIEU-DO-BACKEND-LAN-2-VA-CHI-MUC-2026-12-04.md``): hai chỉ mục thường trên ``(id)`` (btree, không duy nhất, không vế
``WHERE``) có trên production, trùng hẳn ``<bảng>_pkey`` (duy nhất, btree, cùng cột ``id``). Mọi tra cứu theo ``id`` đi được
qua khoá chính; chỉ mục thừa chỉ tốn ghi (``login_history`` ghi MỖI lần đăng nhập) và dung lượng.

Nguồn gốc (rà bằng máy 04-12, AST ``alembic/versions``): CHÍNH migration tạo bảng dựng hai chỉ mục này — ``z4a5b6c7d8e9``
(``login_history``) và ``zalobot001`` (``staff_zalo_bot_link``) gọi ``op.create_table`` với ``sa.Column("id", …,
primary_key=True, index=True)``; Alembic tạo chỉ mục cho ``Column(index=True)``, tên sinh tự động nên phép grep theo tên không
thấy. ⇒ CSDL dựng từ chuỗi migration CŨNG có hai chỉ mục, như production. Bảy bảng còn lại của nợ 13 không có ``ix_<bảng>_id`` ở
production lẫn trong chuỗi migration ⇒ chỉ sửa model (bỏ ``index=True``), migration này không chạm tới.

Model đi cùng: 9 model nợ 13 bỏ ``index=True`` ở cột ``id`` ⇒ ``create_all`` (CSDL thử) KHÔNG còn dựng các chỉ mục này.
``tests/unit/test_chi_muc_khoa_chinh_co_migration.py`` khoá: model khai chỉ mục trên đúng cột khoá chính thì PHẢI có migration
tạo chỉ mục ấy và không migration nào gỡ nó.

KHÔNG ``CONCURRENTLY``. ``env.py`` chạy ``AUTOCOMMIT`` nên Alembic KHÔNG bọc giao dịch — ``DROP INDEX CONCURRENTLY`` về kỹ thuật
chạy được nếu đứng riêng, nhưng nó KHÔNG chạy được trong khối ``DO`` (hàm) ⇒ mất khuôn MỘT câu ``DO`` mỗi chiều của kho (kiểm
định nghĩa, gỡ, hậu kiểm cùng lùi trọn — CLAUDE.md chung §8); và ``CONCURRENTLY`` hỏng giữa chừng để lại chỉ mục ``INVALID``
phải dọn tay. Đổi lại: ``DROP INDEX`` thường lấy khoá ``ACCESS EXCLUSIVE`` trên bảng, nhưng chỉ trong thời gian đổi catalog
(không quét bảng, không phụ thuộc số dòng) ⇒ rất ngắn. ``lock_timeout`` 10 s: chờ quá (một giao dịch dài đang giữ bảng) ⇒ câu
``DO`` lùi trọn, chạy lại khi bảng rảnh — và trong lúc chờ, phiên mới chạm bảng xếp hàng sau khoá tối đa 10 s. Deploy thường lệ
chạy migration ở Step 6, SAU Step 4c đóng cửa ghi (backend, celery-worker, celery-beat đã dừng) ⇒ không có phiên đăng nhập nào
xếp hàng. Số dòng hai bảng CHƯA đo (phiếu 04-12 không đọc); hạ cấp (TẠO lại) thì quét cả bảng dưới khoá ``SHARE`` (chặn ghi)
trong thời gian tỉ lệ số dòng.

Nâng cấp — MỘT câu ``DO``:

1. KIỂM (chỉ đọc catalog): mỗi bảng có ``<bảng>_pkey`` là khoá chính HỢP LỆ trên đúng ``(id)``; nếu ``ix_<bảng>_id`` có thì
   phải ĐÚNG định nghĩa production (trên đúng bảng, không duy nhất, hợp lệ, không vế ``WHERE``, phần sau ``USING`` là
   ``btree (id)``). Lệch ⇒ RAISE ``QLT09`` khi CHƯA gỡ gì — không gỡ một chỉ mục lạ mang tên trùng.
2. GỠ: ``DROP INDEX IF EXISTS`` từng chỉ mục — CSDL không có (vd. ``create_all`` của model mới) đi qua, không lỗi.
3. HẬU KIỂM trước khi câu ``DO`` kết thúc: hai chỉ mục vắng, hai khoá chính còn và hợp lệ. Hỏng ⇒ RAISE ``QLT10``.

Hạ cấp — MỘT câu ``DO``: ``CREATE INDEX IF NOT EXISTS`` đúng định nghĩa production rồi HẬU KIỂM định nghĩa (``IF NOT EXISTS``
bỏ qua chỉ mục cùng tên lệch ⇒ hậu kiểm bắt, ``QLT10``). Không đổi dữ liệu ở chiều nào ⇒ không cần cờ cho phép.

Lùi production: PHẢI hạ Alembic về ``emailfold20261128`` (one-off ``alembic downgrade emailfold20261128``) TRƯỚC khi lùi ảnh —
ảnh cũ chạy ``alembic upgrade head`` lúc khởi động (``docker-entrypoint.sh``, ``set -e``; ``RUN_MIGRATIONS_ON_STARTUP`` mặc định
bật ở backend), gặp revision ``n13pkidx20261204`` mà mã cũ không biết ⇒ alembic lỗi ⇒ backend cũ KHÔNG khởi động (khởi động lại
liên tục). Không đổi dữ liệu ở chiều nào.
"""
from typing import Sequence, Union

from sqlalchemy.exc import DBAPIError

from alembic import op

revision: str = "n13pkidx20261204"
down_revision: Union[str, None] = "emailfold20261128"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "10s"
_SQLSTATE_LOCK_TIMEOUT = "55P03"
#: SQLSTATE riêng (``env.py`` che chữ lỗi CSDL, chỉ giữ SQLSTATE).
SQLSTATE_EXISTING_MISMATCH = "QLT09"
SQLSTATE_POSTCONDITION = "QLT10"

#: (bảng, chỉ mục trùng khoá chính) — đúng hai cặp production đo 04-12.
BANG_CHI_MUC = (
    ("login_history", "ix_login_history_id"),
    ("staff_zalo_bot_link", "ix_staff_zalo_bot_link_id"),
)
#: Phần sau ``USING`` của ``pg_get_indexdef`` — production 04-12: ``CREATE INDEX ix_<bảng>_id ON public.<bảng> USING btree (id)``.
DINH_NGHIA_SAU_USING = "btree (id)"

_MANG_BANG = "ARRAY[" + ", ".join("'%s'" % b for b, _ in BANG_CHI_MUC) + "]"

#: Vị từ "``v_bang``_pkey là khoá chính hợp lệ trên đúng (id)" — dùng ở pha KIỂM và HẬU KIỂM của nâng cấp.
_KHOA_CHINH_HOP_LE = f"""EXISTS (
            SELECT 1 FROM pg_index i
            WHERE i.indexrelid = to_regclass(v_bang || '_pkey') AND i.indrelid = to_regclass(v_bang)
              AND i.indisprimary AND i.indisvalid AND i.indnatts = 1 AND i.indpred IS NULL
              AND regexp_replace(pg_get_indexdef(i.indexrelid), '^.*? USING ', '') = '{DINH_NGHIA_SAU_USING}'
        )"""
#: Vị từ "``ix_<v_bang>_id`` đúng định nghĩa production" — pha KIỂM của nâng cấp, HẬU KIỂM của hạ cấp.
_CHI_MUC_DUNG_DINH_NGHIA = f"""EXISTS (
            SELECT 1 FROM pg_index i
            WHERE i.indexrelid = to_regclass('ix_' || v_bang || '_id') AND i.indrelid = to_regclass(v_bang)
              AND NOT i.indisunique AND NOT i.indisprimary AND i.indisvalid AND i.indnatts = 1 AND i.indpred IS NULL
              AND regexp_replace(pg_get_indexdef(i.indexrelid), '^.*? USING ', '') = '{DINH_NGHIA_SAU_USING}'
        )"""

UPGRADE_SQL = f"""
DO $n13pkidx$
DECLARE
    v_bang text;
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE login_history, staff_zalo_bot_link IN ACCESS EXCLUSIVE MODE;

    -- PHA 1 - KIEM (chi doc catalog). Lech => RAISE khi CHUA go gi.
    FOREACH v_bang IN ARRAY {_MANG_BANG} LOOP
        IF NOT {_KHOA_CHINH_HOP_LE} THEN
            RAISE EXCEPTION 'n13pkidx20261204: %_pkey khong phai khoa chinh hop le tren (id) - chua go gi', v_bang
                USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
        END IF;
        IF to_regclass('ix_' || v_bang || '_id') IS NOT NULL AND NOT {_CHI_MUC_DUNG_DINH_NGHIA} THEN
            RAISE EXCEPTION 'n13pkidx20261204: ix_%_id da co nhung LECH dinh nghia production - chua go gi', v_bang
                USING ERRCODE = '{SQLSTATE_EXISTING_MISMATCH}';
        END IF;
    END LOOP;

    -- PHA 2 - GO (IF EXISTS: CSDL khong co chi muc van di qua).
    DROP INDEX IF EXISTS ix_login_history_id;
    DROP INDEX IF EXISTS ix_staff_zalo_bot_link_id;

    -- PHA 3 - HAU KIEM (truoc khi cau DO ket thuc).
    FOREACH v_bang IN ARRAY {_MANG_BANG} LOOP
        IF to_regclass('ix_' || v_bang || '_id') IS NOT NULL THEN
            RAISE EXCEPTION 'n13pkidx20261204: hau kiem that bai - ix_%_id van con', v_bang
                USING ERRCODE = '{SQLSTATE_POSTCONDITION}';
        END IF;
        IF NOT {_KHOA_CHINH_HOP_LE} THEN
            RAISE EXCEPTION 'n13pkidx20261204: hau kiem that bai - %_pkey khong con hop le', v_bang
                USING ERRCODE = '{SQLSTATE_POSTCONDITION}';
        END IF;
    END LOOP;
    RAISE NOTICE 'n13pkidx20261204: da go hai chi muc trung khoa chinh (khoa chinh giu nguyen)';
END
$n13pkidx$
"""

DOWNGRADE_SQL = f"""
DO $n13pkidx_down$
DECLARE
    v_bang text;
BEGIN
    PERFORM set_config('lock_timeout', '{LOCK_TIMEOUT}', true);
    LOCK TABLE login_history, staff_zalo_bot_link IN SHARE MODE;
    CREATE INDEX IF NOT EXISTS ix_login_history_id ON login_history USING btree (id);
    CREATE INDEX IF NOT EXISTS ix_staff_zalo_bot_link_id ON staff_zalo_bot_link USING btree (id);

    -- HAU KIEM: dung dinh nghia production (IF NOT EXISTS bo qua chi muc cung ten LECH => bat o day).
    FOREACH v_bang IN ARRAY {_MANG_BANG} LOOP
        IF NOT {_CHI_MUC_DUNG_DINH_NGHIA} THEN
            RAISE EXCEPTION 'n13pkidx20261204: hau kiem ha cap that bai - ix_%_id khong co / lech dinh nghia', v_bang
                USING ERRCODE = '{SQLSTATE_POSTCONDITION}';
        END IF;
    END LOOP;
    RAISE NOTICE 'n13pkidx20261204: da tao lai hai chi muc ix_<bang>_id (du lieu giu nguyen)';
END
$n13pkidx_down$
"""


class UpgradeLockTimeout(RuntimeError):
    """Chờ khoá quá ``LOCK_TIMEOUT``. Câu ``DO`` rollback trọn ⇒ không còn gì dở dang; chạy lại khi bảng rảnh."""


class ExistingObjectMismatch(RuntimeError):
    """Khoá chính không hợp lệ trên ``(id)``, hoặc chỉ mục cùng tên đã có nhưng LỆCH định nghĩa production. Phát hiện ở pha
    KIỂM, khi CHƯA gỡ gì ⇒ phiên bản Alembic không đổi — người vận hành so tay trước khi nâng lại."""


class PostconditionFailed(RuntimeError):
    """Hậu kiểm hỏng (chỉ mục còn / khoá chính mất sau nâng cấp; chỉ mục không có / lệch sau hạ cấp). Câu ``DO`` đã rollback
    trọn ⇒ phiên bản Alembic không đổi."""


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
                "%s n13pkidx20261204 dừng: chờ khoá quá %s. Câu DO đã rollback trọn — chạy lại khi bảng rảnh."
                % (chieu, LOCK_TIMEOUT)
            ) from None
        if ma == SQLSTATE_EXISTING_MISMATCH:
            raise ExistingObjectMismatch(
                "%s n13pkidx20261204 dừng (SQLSTATE %s): khoá chính không hợp lệ trên (id), hoặc chỉ mục ix_<bảng>_id đã có "
                "nhưng LỆCH định nghĩa production. Chưa gỡ gì, phiên bản Alembic không đổi." % (chieu, ma)
            ) from None
        if ma == SQLSTATE_POSTCONDITION:
            raise PostconditionFailed(
                "%s n13pkidx20261204 dừng (SQLSTATE %s): hậu kiểm hỏng. Câu DO đã rollback trọn, phiên bản Alembic không đổi."
                % (chieu, ma)
            ) from None
        raise


def upgrade() -> None:
    _chay(UPGRADE_SQL, "Nâng cấp")


def downgrade() -> None:
    _chay(DOWNGRADE_SQL, "Hạ cấp")
