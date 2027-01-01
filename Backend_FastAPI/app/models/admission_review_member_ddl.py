# app/models/admission_review_member_ddl.py
"""S1 "lần xét theo danh sách" — trigger giữ bất biến của danh sách thành viên, của phạm vi lần xét và của phạm vi lượt kiểm. Tầng chủ
sở hữu = trigger CSDL: bắt mọi đường ghi, kể cả SQL tay. Dịch vụ chỉ kiểm trước để trả lỗi nghiệp vụ rõ (lớp phụ).

Ba trigger, ba hàm RIÊNG (không sửa bốn trigger của GĐ2-B — chữ của chúng khoá với migration ``gd2b20261121``):

* ``admission_review_session_member`` — ``BEFORE INSERT OR UPDATE OR DELETE``:

  1. ``DELETE`` ⇒ dừng (:data:`SQLSTATE_REVIEW_MEMBER_GUARD`): bỏ em là điền ba cột bỏ, không xoá dòng;
  2. lần xét phải đang ``draft``: gọi ĐÚNG hàm kiểm chung của GĐ2-B ``admission_review_assert_session_draft`` (đọc dòng lần xét
     ``FOR SHARE``; không nháp / không có ⇒ ``QLC02`` ⇒ handler đổi ra 409 ``REVIEW_SESSION_NOT_DRAFT``). MỘT nguồn với điểm sàn;
  3. lần xét phải là ``list`` (đọc SAU bước 2 — dòng lần xét đang giữ ``FOR SHARE``, và phạm vi bất biến);
  4. ``INSERT`` chỉ ở dạng "đang có" (ba cột bỏ trống);
  5. ``UPDATE`` chỉ MỘT chiều "đang có → đã bỏ", mọi cột khác giữ nguyên. Dòng đã bỏ không sửa được nữa.

* ``admission_review_session`` — ``BEFORE UPDATE``: ``scope_kind`` không bao giờ đổi; và lần xét ``list`` chỉ bản ứng dụng BIẾT phạm vi
  mới sửa được (dấu :data:`SCOPE_AWARE_SETTING`, xem dưới). Trigger riêng, tên
  ``trg_admission_review_session_scope_guard`` (PostgreSQL chạy các trigger cùng thời điểm theo thứ tự tên ⇒ sau
  ``trg_admission_review_session_guard`` của GĐ2-B: lần xét đã huỷ vẫn báo ``QLC02`` như trước).

* ``admission_review_run`` — ``BEFORE INSERT``: phạm vi ghi trong ``inputs`` của lượt phải bằng phạm vi của lần xét; ``inputs`` không có
  ``scope_kind`` = lượt toàn năm (khuôn trước S1). Vì sao cần: lùi ẢNH ứng dụng về bản trước S1 mà GIỮ lược đồ là đường lùi đúng khi đã
  có lần xét ``list``, nhưng máy xét của bản ấy không biết ``scope_kind`` ⇒ chạy kiểm trên lần xét ``list`` sẽ đọc CẢ NĂM. Trigger chặn
  đúng lượt đó (500, không ghi gì). Lượt toàn năm của bản cũ vẫn chạy, TRỪ khi năm ấy đã có lượt xong của một lần xét ``list``: câu đọc
  "đang được xếp ở lần xét nháp khác" của bản cũ không lọc phạm vi nên sẽ ghi nhầm cờ của danh sách vào lượt toàn năm. Tính cả lần xét
  ``list`` ĐÃ HUỶ: bản cũ đọc ở một ảnh chụp rồi mới ghi, danh sách có thể bị huỷ giữa hai bước; lượt đã xong thì không bao giờ mất.

Dấu "biết phạm vi" (:data:`SCOPE_AWARE_SETTING`): tham số của GIAO DỊCH mà repository đặt trước mỗi lệnh sửa lần xét và mỗi lượt chèn
(``admission_review_repository.mark_scope_aware``). Bản trước S1 không đặt ⇒ trên lược đồ mới nó chỉ ĐỌC được lần xét ``list``: thay điểm
sàn và huỷ đều kết thúc bằng một câu sửa dòng lần xét trong CÙNG giao dịch, câu ấy bị chặn thì phần xoá điểm sàn trước đó cũng lùi. SQL
tay muốn sửa lần xét ``list`` phải tự đặt dấu — cố ý.

SQLSTATE riêng (5 ký tự, lớp tự đặt; ``QLC01``–``QLC04``, ``QLC10``–``QLC12``, ``QLC20``–``QLC24`` đã dùng):

* :data:`SQLSTATE_REVIEW_MEMBER_GUARD` (``QLC30``) — dịch vụ không bao giờ chạm tới (đã tự kiểm dưới khoá) ⇒ gặp mã này = có
  đường ghi sai ⇒ để 500 (fail-closed), KHÔNG đổi ở handler (khuôn ``QLC03`` của GĐ2-B, ``QLC22`` của C2).

Bản cho ``create_all()`` (khuôn ``admission_review_ddl``). Bản thật: migration ``s1list20261223`` chép NGUYÊN :data:`STATEMENTS`
(``tests/unit/test_s1_ddl_lockin.py`` so từng câu). KHÔNG dùng ``%`` (``DDL()`` nội suy bằng ``%``) và ``::`` (``text()`` hiểu
``:tên`` là tham số).

Chữ ĐANG CHẠY của hàm ``admission_review_session_member_guard`` nằm ở ``admission_review_lock_ddl.py`` (S2 thay chữ, migration
``s2lock20261229``); chữ ở đây khoá với migration ``s1list20261223`` và là chữ mà hạ cấp S2 trả lại, nên KHÔNG sửa.
"""
from sqlalchemy import DDL, event

from app.models.base import Base

#: Ghi danh sách sai luật / đổi phạm vi lần xét — KHÔNG đổi ở handler (500 nếu lọt tới API).
SQLSTATE_REVIEW_MEMBER_GUARD = "QLC30"
#: Tham số giao dịch: ``'1'`` = bản ứng dụng đang ghi BIẾT ``scope_kind``. Chữ này nằm nguyên trong hai hàm dưới (có ca khoá).
SCOPE_AWARE_SETTING = "qlts.review_scope_aware"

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

#: NGUYÊN VĂN migration ``s1list20261223``. Thứ tự: hàm trước trigger.
STATEMENTS = (SQL_FN_MEMBER_GUARD, SQL_FN_SESSION_SCOPE_GUARD, SQL_FN_RUN_SCOPE_GUARD, *SQL_TRIGGERS)

#: Tên hàm (kèm chữ ký) — hạ cấp gỡ đúng danh sách này; test so với các câu ``CREATE FUNCTION`` ở trên.
FUNCTION_SIGNATURES = (
    "admission_review_session_member_guard()",
    "admission_review_session_scope_guard()",
    "admission_review_run_scope_guard()",
)


def _register():
    """Gắn vào ``after_create`` của METADATA (mọi bảng đã có mặt — hàm gọi ``admission_review_assert_session_draft`` của GĐ2-B,
    đăng ký TRƯỚC module này trong ``app/models/__init__.py``). ``CREATE TRIGGER`` chạy lại được nhờ ĐÚNG helper của
    ``duplicate_guard_ddl`` (một nguồn); :data:`STATEMENTS` giữ nguyên văn để khớp migration."""
    from app.models.finance.duplicate_guard_ddl import _lam_chay_lai_duoc

    for statement in STATEMENTS:
        event.listen(
            Base.metadata, "after_create", DDL(_lam_chay_lai_duoc(statement)).execute_if(dialect="postgresql")
        )


_register()
