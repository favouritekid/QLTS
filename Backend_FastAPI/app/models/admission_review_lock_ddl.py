# app/models/admission_review_lock_ddl.py
"""S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" — trigger giữ bất biến của lần xét đã khoá, của lượt đề xuất / lượt khoá, của kết quả
cuối, của số trên giấy, và của cạnh mở bảng chỉ tiêu. Tầng chủ sở hữu = trigger CSDL: bắt mọi đường ghi, kể cả SQL tay. Dịch vụ kiểm
trước để trả lỗi nghiệp vụ rõ (lớp phụ).

Sáu trigger MỚI; năm cái đầu có hàm RIÊNG:

* ``admission_quota_table`` — ``BEFORE UPDATE`` (:data:`SQLSTATE_QUOTA_TABLE_UNLOCK`): bảng rời ``locked`` thì năm ấy không được còn lần
  xét ``locked``. Đầu kia của cùng bất biến nằm ở trigger lần xét (khoá lần xét thì bảng phải đang khoá); cả hai xin cùng một khoá năm
  trước khi hỏi, nên chạy cùng lúc cũng không lọt. Năm không đổi, số phiên bản không bao giờ giảm và rời ``locked`` thì phải tăng: đề xuất
  chụp "đang khoá, phiên bản V" mà lúc khoá lần xét vẫn đúng như vậy thì bảng chưa từng mở ra từ lúc đề xuất (dòng bảng thì không xoá rồi
  chèn lại được: khoá ngoại của lần xét giữ nó).

* ``admission_review_session`` — ``BEFORE INSERT OR UPDATE`` (:data:`SQLSTATE_REVIEW_SESSION_LOCK`): dòng mới luôn ``draft``; ``draft`` →
  ``locked`` kiểm mười điều theo thứ tự (mức cô lập + khoá năm; không cột nào khác đổi kèm; bảng chỉ tiêu đang khoá; lượt khoá đúng loại,
  đã xong, đúng ``version``, đúng người; dựa vào đề xuất mới nhất; không gì đổi từ lúc đề xuất; lượt khoá phủ đúng danh sách; có em
  trúng; giữ được dòng hồ sơ của mọi em và hồ sơ đúng năm của lần xét; không em nào đang giữ chỗ ở lần xét khác); ``locked`` → ``draft``
  đòi bộ ba mở khoá mới và ``version + 1``, và đó là chỗ DUY NHẤT ghi được bộ ba ấy; đang ``locked`` thì không sửa cột nào khác, không huỷ.
  "Không gì đổi từ lúc đề xuất" gồm cả dấu chỉ tiêu từng ngành, tính lại từ bảng học vụ bằng đúng công thức của
  ``admission_quota_table_service.quota_fingerprint_of`` (có ca khoá hai bên): bảng đang khoá vẫn thêm, xoá được học vụ CHƯA có chỉ tiêu, mà
  trạng thái và số phiên bản của bảng thì y nguyên. Khoá năm chỉ nối tiếp các lần xét CÙNG
  năm; dòng hồ sơ mới là thứ hai lần xét khác năm tranh nhau khi có chung một em, nên phải giữ nó trước khi hỏi điều cuối. Giữ kiểu
  ``SKIP LOCKED``: em đang có người khác giữ thì từ chối, không chờ (lý do như khoá năm ở dưới).

* ``admission_review_run`` — ``BEFORE INSERT OR UPDATE`` (:data:`SQLSTATE_REVIEW_RUN_LOCK`): thêm ``proposal`` / ``lock`` khi lần xét còn
  nháp, dựa vào đúng loại lượt đã xong của cùng lần xét, người khoá khác người đề xuất; mốc lựa chọn của đề xuất là đúng số của lựa chọn
  mới nhất, đọc khi đã giữ dòng lần xét (mốc cao hơn thì che mất lựa chọn ghi sau, mà bước khoá chỉ tìm số lớn hơn mốc); sửa lượt thì
  không đổi cột gốc, KỂ CẢ khi lượt đang chạy (trigger của GĐ2-B chỉ giữ lượt đã xong).

* ``admission_review_row`` — ``BEFORE INSERT`` (:data:`SQLSTATE_REVIEW_ROW_OUTCOME`): lượt kiểm thì trống kết quả cuối, lượt khoá thì phải
  có, đề xuất thì không có dòng nào; em trúng thì năm cột ``final_*`` khớp ĐÚNG một phần tử ``per_choice`` của chính dòng.

* ``admission_review_session_cap`` — ``BEFORE INSERT OR UPDATE OR DELETE`` (:data:`SQLSTATE_REVIEW_SESSION_CAP`): chỉ khi lần xét nháp
  (hàm kiểm chung của GĐ2-B ⇒ ``QLC02``) và là ``list``.

* ``offering_academic_info`` — ``BEFORE DELETE OR UPDATE OF id``, chỉ học vụ CÓ chỉ tiêu (``QLC01``; dùng lại hàm chặn theo năm của
  ``admission_quota_ddl``): bảng chỉ tiêu đã khoá thì không xoá hẳn, không đổi ``id``. Trigger GĐ2-F1 đã canh thêm, sửa chỉ tiêu, đổi năm và
  xoá mềm. Thiếu nó thì câu xoá chưa commit vẫn hiện trong ảnh chụp của bước khoá lần xét: dấu tính lại còn khớp, rồi câu xoá commit trước. Câu
  xoá bắt đầu lúc bảng còn nháp thì giữ dòng bảng ``FOR SHARE``, nên câu khoá bảng chờ nó xong.

Hàm chung ``admission_review_take_year_lock``: đòi ``read committed`` (mức cao hơn đọc ảnh chụp từ câu đầu của giao dịch, chờ xong vẫn thấy
số cũ) rồi xin khoá năm ĐỘC QUYỀN kiểu KHÔNG CHỜ — trigger chạy khi câu ``UPDATE`` đã giữ dòng, chờ khoá năm ở đây là khép vòng với các
đường ghi giữ khoá năm chia sẻ rồi chờ chính dòng ấy. Số ``711170003`` viết cứng trong hàm = ``REVIEW_YEAR_NS`` ở
``app/core/advisory_lock_keys.py`` (có ca khoá).

Hai hàm THAY CHỮ (:data:`REPLACED_FUNCTION_SIGNATURES`) — chúng đang cấm đúng việc S2 cần, mà trigger thêm vào không nới được luật của
trigger khác:

* ``admission_review_selection_guard`` (chữ cũ ở ``admission_review_selection_ddl``, khoá với migration ``gd2cs20261122``): dòng dựa vào không
  có NV được xếp thì ``admin_add``, ``admit_without_ethnic_bonus``, ``keep_despite_inactive`` phải trỏ một NV dưới sàn của chính dòng ấy;
  số của dòng mới phải lớn hơn mọi lựa chọn đã có của lần xét. Số cấp TRƯỚC khi câu ghi chờ được dòng lần xét, nên câu SQL tay chờ xong
  có thể mang số nhỏ hơn mốc của một đề xuất vừa ghi;
* ``admission_review_session_member_guard`` (chữ cũ ở ``admission_review_member_ddl``, khoá với migration ``s1list20261223``): dòng đã bỏ đổi
  được đúng cột ``removed_as_mistake``.

Hai hằng chữ cũ ở hai tệp kia để NGUYÊN. Tệp này đăng ký SAU chúng nên với ``create_all()`` chữ mới thắng; hạ cấp trả lại nguyên chữ cũ.

SQLSTATE riêng (5 ký tự, lớp tự đặt) — dịch vụ không bao giờ chạm tới (đã tự kiểm dưới khoá) ⇒ gặp mã này = có đường ghi sai ⇒ để 500
(fail-closed), KHÔNG đổi ở handler (khuôn ``QLC03`` của GĐ2-B, ``QLC30`` của S1). ``QLC40``–``QLC44`` là của migration KPI; ``QLC46``–``QLC50``
là các điểm dừng của migration ``s2lock20261229``.

Bản cho ``create_all()`` (khuôn ``admission_review_member_ddl``). Bản thật: migration ``s2lock20261229`` chép NGUYÊN :data:`STATEMENTS`
(``tests/unit/test_s2_khoa_ddl_lockin.py`` so từng câu). KHÔNG dùng ``%`` (``DDL()`` nội suy bằng ``%``) và ``::`` (``text()`` hiểu
``:tên`` là tham số).
"""
from sqlalchemy import DDL, event

from app.models.base import Base

#: Trạng thái lần xét đi sai cạnh / khoá, mở khoá khi thiếu điều kiện.
SQLSTATE_REVIEW_SESSION_LOCK = "QLC36"
#: Lượt đề xuất / lượt khoá dựa vào sai lượt, sai người; sửa cột gốc của một lượt.
SQLSTATE_REVIEW_RUN_LOCK = "QLC37"
#: Kết quả cuối không đúng loại lượt / không khớp nguyện vọng của dòng.
SQLSTATE_REVIEW_ROW_OUTCOME = "QLC38"
#: Mở bảng chỉ tiêu khi năm còn lần xét đang khoá.
SQLSTATE_QUOTA_TABLE_UNLOCK = "QLC39"
#: Ghi số trên giấy cho lần xét toàn năm.
SQLSTATE_REVIEW_SESSION_CAP = "QLC45"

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

#: THAY chữ hàm của C2 (chữ cũ: ``admission_review_selection_ddl.SQL_FN_SELECTION_GUARD``).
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

#: THAY chữ hàm của S1 (chữ cũ: ``admission_review_member_ddl.SQL_FN_MEMBER_GUARD``).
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

#: NGUYÊN VĂN migration ``s2lock20261229``. Thứ tự: hàm trước (hàm chung trước hàm gọi nó), trigger sau.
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

#: Sáu hàm MỚI (kèm chữ ký) — hạ cấp gỡ đúng danh sách này.
FUNCTION_SIGNATURES = (
    "admission_review_take_year_lock(integer, text)",
    "admission_quota_table_unlock_guard()",
    "admission_review_session_lock_guard()",
    "admission_review_run_lock_guard()",
    "admission_review_row_outcome_guard()",
    "admission_review_session_cap_guard()",
)

#: Hai hàm có từ trước, bị THAY chữ — hạ cấp trả lại chữ cũ, KHÔNG gỡ. Cùng với :data:`FUNCTION_SIGNATURES` là đủ mọi câu
#: ``CREATE FUNCTION`` ở trên (test so).
REPLACED_FUNCTION_SIGNATURES = (
    "admission_review_selection_guard()",
    "admission_review_session_member_guard()",
)


def _register():
    """Gắn vào ``after_create`` của METADATA (mọi bảng, cả khoá ngoại dựng sau, đã có mặt). Module này nạp SAU ``admission_quota_ddl``,
    ``admission_review_ddl``, ``admission_review_selection_ddl``, ``admission_review_member_ddl`` trong ``app/models/__init__.py``: chữ mới của
    hai hàm phải chạy sau chữ cũ. ``CREATE TRIGGER`` chạy lại được nhờ ĐÚNG helper của ``duplicate_guard_ddl`` (một nguồn);
    :data:`STATEMENTS` giữ nguyên văn để khớp migration."""
    from app.models.finance.duplicate_guard_ddl import _lam_chay_lai_duoc

    for statement in STATEMENTS:
        event.listen(
            Base.metadata, "after_create", DDL(_lam_chay_lai_duoc(statement)).execute_if(dialect="postgresql")
        )


_register()
