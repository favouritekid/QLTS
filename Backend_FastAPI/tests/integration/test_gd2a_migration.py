# -*- coding: utf-8 -*-
"""GĐ2-A — migration ``gd2a20261118`` trên PostgreSQL THẬT (CSDL dùng một lần), nâng / hạ qua ĐÚNG ``alembic`` (tiến trình
con ⇒ đúng ``env.py`` AUTOCOMMIT). Khuôn ``test_gd1b_migration.py``.

CSDL trước nâng cấp = ``create_all()`` của model HIỆN TẠI rồi gỡ mọi phần nối sau GĐ2-B (:data:`GO_SAU_GD2B`), phần
GĐ2-B (nối sau, phụ thuộc GĐ2-A — :data:`GO_GD2B`) và ĐÚNG phần GĐ2-A (3 bảng, 4 hàm + 4 trigger, ràng buộc
``uq_offering_academic_info_id_year``) ⇒ mọi thứ khác y như thật. Sau nâng cấp, so lược đồ phần GĐ2-A với một CSDL dựng
thẳng từ model: đó là phép khoá "migration = model". Hạ cấp FAIL-CLOSED khi còn dữ liệu; cờ CHO PHÉP mới xoá.
"""
import asyncio
import os
import secrets
import sys
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url

from app.config import settings
from app.models.admission_review_member_ddl import SQL_FN_MEMBER_GUARD
from app.models.admission_review_selection_ddl import SQL_FN_SELECTION_GUARD
from app.models.base import Base
from tests.fixtures.database import kiem_url_csdl_test

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

GOC = Path(__file__).resolve().parents[2]
TRUOC = "gd1b20261117"
SAU = "gd2a20261118"
CO = "GD2A_DOWNGRADE_DROP_DATA_ENABLED"
BANG_MOI = ("admission_quota_group_member", "admission_quota_group", "admission_quota_table")
HAM = (
    "admission_quota_assert_table_unlocked",
    "chan_sua_chi_tieu_nganh_khi_bang_khoa",
    "chan_sua_nhom_chi_tieu_khi_bang_khoa",
    "chan_xoa_bang_chi_tieu_da_khoa",
)
#: GĐ2-B (``gd2b20261121``, nối SAU ``gd2f20261119``): bốn bảng lần xét trỏ khoá ngoại vào ``admission_quota_table`` và
#: ``uq_offering_academic_info_id_year`` ⇒ phải gỡ TRƯỚC phần GĐ2-A (không thì ``DROP TABLE admission_quota_table`` / ``DROP
#: CONSTRAINT`` đổ vì phụ thuộc). Bỏ bảng là bỏ luôn trigger trên bảng; ràng buộc ``offering_admission_round`` cũng của GĐ2-B.
#: ``tests/integration/test_gd2b_migration.py`` dùng ĐÚNG danh sách này để dựng CSDL "ở ``gd2f20261119``".
GO_GD2B = (
    "DROP TABLE admission_review_row, admission_review_run, admission_review_floor, admission_review_session",
    "DROP FUNCTION admission_review_assert_session_draft(integer), admission_review_session_guard(), "
    "admission_review_floor_guard(), admission_review_run_guard(), admission_review_row_guard()",
    "ALTER TABLE offering_admission_round DROP CONSTRAINT uq_offering_admission_round_id_year",
)
#: GĐ2-C C1 (``gd2c20261122``, nối SAU ``gd2b20261121``): bảng quyền Thư ký + hàm trigger "chỉ thu hồi".
#: ``tests/integration/test_gd2c_c1_migration.py`` dùng ĐÚNG danh sách này.
GO_GD2C_C1 = (
    "DROP TABLE admission_review_secretary_grant",
    "DROP FUNCTION admission_review_secretary_grant_revoke_only()",
)
#: GĐ2-C C2 (``gd2cs20261122``, nối SAU ``gd2c20261122``): bảng lựa chọn Ban thư ký + hàm trigger. Bảng mất ⇒ trigger mất theo.
#: Dòng Casbin của migration ấy KHÔNG gỡ: ``create_all()`` không chèn dòng Casbin nào; migration chèn ``WHERE NOT EXISTS``.
#: ``tests/integration/test_gd2c_c2_migration.py`` dùng ĐÚNG danh sách này.
GO_GD2C_C2 = (
    "DROP TABLE admission_review_selection",
    "DROP FUNCTION admission_review_selection_guard()",
)
#: Danh mục THCS — bảng ghép tên trường (``thcsmap20261122``, nối SAU ``thcsnb20261122``). Bảng có khoá ngoại vào
#: ``vn_school`` ⇒ gỡ TRƯỚC phần mã nội bộ. ``test_thcs_mapping_migration.py`` gỡ đúng bảng này.
GO_THCS_MAP = ("DROP TABLE thcs_school_name_mapping",)
#: E6 — lý do thu hồi quyền duyệt chéo (``crgrevoke20261126``, nối SAU ``thcsmap20261122``): bỏ cột là bỏ luôn CHECK
#: ``ck_cross_review_grant_revoke_reason`` trên cột ấy. ``test_thcs_mapping_migration.py`` (fixture ``csdl_truoc_crg``) gỡ
#: đúng danh sách này để đo đường TẠO.
GO_CRG_REVOKE = ("ALTER TABLE document_cross_review_grant DROP COLUMN revoke_reason",)
#: R39 — chỉ mục duy nhất email đã gập hoa thường ASCII (``emailfold20261128``, nối SAU ``crgrevoke20261126``).
#: ``test_thcs_mapping_migration.py`` (fixture ``csdl_truoc_emailfold``) gỡ đúng danh sách này để đo đường TẠO.
GO_EMAIL_FOLD = ("DROP INDEX uq_user_email_ascii_fold",)
#: Nợ 13 — gỡ hai chỉ mục trùng khoá chính (``n13pkidx20261204``, nối SAU ``emailfold20261128``). Migration CHỈ GỠ, không thêm
#: gì ⇒ ``create_all()`` của model HEAD (đã bỏ ``index=True`` ở 9 model) không có phần nào của revision này để gỡ: RỖNG có chủ
#: ý (``tests/unit/test_migration_go_sau_phu_du.py`` chỉ cho rỗng với revision khai trong ``REVISION_CHI_GO``). CSDL "trước"
#: revision này (có hai chỉ mục, như production và CSDL dựng từ chuỗi migration) do fixture của
#: ``tests/integration/test_n13_chi_muc_trung_khoa_chinh_migration.py`` TẠO lại.
GO_N13_PKIDX = ()
#: S1 "lần xét theo danh sách" (``s1list20261223``, nối SAU ``n13pkidx20261204``): bảng danh sách + ba trigger + ba cột của
#: ``admission_review_session``. Chữ gõ tay, khoá bằng ``DROP_STATEMENTS`` của migration ở ``tests/unit/test_s1_ddl_lockin.py``.
#: ``tests/integration/test_s1_migration.py`` dùng ĐÚNG danh sách này. Sáu dòng Casbin KHÔNG gỡ (``create_all()`` không chèn).
GO_S1 = (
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
#: KPI: sổ người phụ trách (``kpihist20261227``, nối SAU ``s1list20261223``): trigger trên ``lead`` + hàm + ba bảng. Chữ gõ tay, khoá bằng
#: ``DROP_STATEMENTS`` của migration ở ``tests/unit/test_kpi_history_ddl_lockin.py``.
GO_KPIHIST = (
    "DROP TRIGGER trg_lead_officer_history ON lead",
    "DROP FUNCTION lead_officer_history_write()",
    "DROP TABLE kpi_history_gap",
    "DROP TABLE kpi_history_control",
    "DROP TABLE lead_officer_history",
)
#: S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" (``s2lock20261229``, nối SAU ``kpihist20261227``): năm trigger + sáu hàm + bảng số trên giấy
#: + cột, ràng buộc của năm bảng lần xét. Khác các danh sách khác ở chỗ migration ấy THAY CHỮ bốn CHECK và hai hàm có từ trước ⇒ danh sách này
#: còn trả lại chữ cũ, nếu không các migration trước sẽ báo lược đồ dở dang. Chữ gõ tay, khoá bằng ``DROP_STATEMENTS`` của migration ở
#: ``tests/unit/test_s2_khoa_ddl_lockin.py``; hai hàm cũ lấy từ đúng tệp DDL mà ``create_all()`` dùng. Ba dòng Casbin KHÔNG gỡ.
GO_S2_LOCK = (
    "DROP TRIGGER trg_admission_quota_table_unlock_guard ON admission_quota_table",
    "DROP TRIGGER trg_admission_review_session_lock_guard ON admission_review_session",
    "DROP TRIGGER trg_admission_review_run_lock_guard ON admission_review_run",
    "DROP TRIGGER trg_admission_review_row_outcome_guard ON admission_review_row",
    "DROP TRIGGER trg_admission_review_session_cap_guard ON admission_review_session_cap",
    "DROP TRIGGER trg_offering_academic_info_quota_lock_guard ON offering_academic_info",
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
    SQL_FN_SELECTION_GUARD,
    SQL_FN_MEMBER_GUARD,
)
#: Danh mục THCS — mã nội bộ ``NB`` (``thcsnb20261122``; đoàn 3b nối THẲNG sau ``gd2cs20261122``, trước đó sau
#: ``gd2f20261119``): chỉ mục + CHECK trên ``vn_school`` + sequence. ``test_thcs_danh_muc_migration.py`` dùng ĐÚNG danh sách này.
GO_THCS_NB = (
    "DROP INDEX uq_vn_school_internal_code",
    "ALTER TABLE vn_school DROP CONSTRAINT ck_vn_school_internal_code_format",
    "DROP SEQUENCE vn_school_internal_code_seq",
)
#: Mọi phần nối SAU C2 (mới tới cũ) — đoàn 3b: danh mục THCS. ``test_gd2c_c2_migration.py`` dựng CSDL "ở ``gd2c20261122``"
#: bằng ``(*GO_SAU_GD2C_C2, *GO_GD2C_C2)``. ``tests/unit/test_migration_go_sau_phu_du.py`` khoá: mỗi ``GO_SAU_*`` = ghép
#: ĐÚNG các danh sách gỡ của MỌI revision nối sau nó (migration mới nối sau head mà chưa có danh sách gỡ ⇒ ĐỎ).
GO_SAU_GD2C_C2 = (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1, *GO_N13_PKIDX, *GO_EMAIL_FOLD, *GO_CRG_REVOKE, *GO_THCS_MAP, *GO_THCS_NB)
#: Mọi phần nối SAU C1 (mới tới cũ) — ``test_gd2c_c1_migration.py`` dựng CSDL "ở ``gd2b20261121``" bằng
#: ``(*GO_SAU_GD2C_C1, *GO_GD2C_C1)``.
GO_SAU_GD2C_C1 = (*GO_SAU_GD2C_C2, *GO_GD2C_C2)
#: MỌI phần nối SAU GĐ2-B, xếp từ MỚI tới cũ (gỡ ngược chuỗi Alembic). Lượt nâng tới ``head`` ở
#: :func:`test_nang_cap_luoc_do_khop_model_va_trigger_song` chạy lại mọi migration sau GĐ2-A ⇒ CSDL trước nâng cấp KHÔNG được còn
#: phần nào của chúng (``CREATE TABLE`` trùng ⇒ đỏ). Migration mới nối sau head ⇒ thêm phần gỡ của nó vào ĐẦU bộ này.
#: ``tests/integration/test_gd2b_migration.py`` dựng CSDL "ở ``gd2f20261119``" bằng ``(*GO_SAU_GD2B, *GO_GD2B)``.
GO_SAU_GD2B = (*GO_SAU_GD2C_C1, *GO_GD2C_C1)
GO_GD2A = (
    *GO_SAU_GD2B,
    *GO_GD2B,
    "DROP TRIGGER trg_chan_sua_chi_tieu_nganh_khi_bang_khoa ON offering_academic_info",
    "DROP TABLE admission_quota_group_member, admission_quota_group, admission_quota_table",
    "DROP FUNCTION chan_sua_chi_tieu_nganh_khi_bang_khoa(), chan_sua_nhom_chi_tieu_khi_bang_khoa(), "
    "chan_xoa_bang_chi_tieu_da_khoa(), admission_quota_assert_table_unlocked(integer)",
    "ALTER TABLE offering_academic_info DROP CONSTRAINT uq_offering_academic_info_id_year",
)


def _url(ten_db, driver):
    return make_url(settings.DATABASE_URL).set(drivername=driver, database=ten_db).render_as_string(hide_password=False)


async def _tao_db():
    ten = "qlts_test_gd2a_%s" % secrets.token_hex(4)
    assert kiem_url_csdl_test(_url(ten, "postgresql+asyncpg")) is None
    q = await asyncpg.connect(_url(make_url(settings.DATABASE_URL).database, "postgresql"))
    try:
        await q.execute('CREATE DATABASE "%s"' % ten)
    finally:
        await q.close()
    return ten


async def _xoa_db(ten):
    q = await asyncpg.connect(_url(make_url(settings.DATABASE_URL).database, "postgresql"))
    try:
        await q.execute('DROP DATABASE IF EXISTS "%s" WITH (FORCE)' % ten)
    finally:
        await q.close()


async def _create_all(ten):
    from types import SimpleNamespace

    from casbin_async_sqlalchemy_adapter import Base as CasbinBase

    from tests.fixtures.database import init_schema_once

    await init_schema_once(SimpleNamespace(DATABASE_URL=_url(ten, "postgresql+asyncpg")), Base, CasbinBase)


async def _alembic(ten_db, lenh, dich, cho_phep_xoa=False):
    env = dict(os.environ)
    env["DATABASE_URL"] = _url(ten_db, "postgresql+asyncpg")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop(CO, None)
    if cho_phep_xoa:
        env[CO] = "1"
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", lenh, dich, cwd=str(GOC), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(p.communicate(), 180)
    return p.returncode, out.decode("utf-8", "replace")


async def _phien_ban(k):
    return await k.fetchval("SELECT version_num FROM alembic_version")


async def _casbin_gd2(k):
    """Số dòng Casbin mang ``template_id`` GĐ2-0 của migration (route ghi nhận minh chứng ưu tiên bằng bản giấy)."""
    return await k.fetchval(
        "SELECT count(*) FROM casbin_rule WHERE ptype = 'p' AND template_id = '_gd2a20261118_priority_paper'"
    )


async def _luoc_do(k):
    """Phần lược đồ GĐ2-A: cột, ràng buộc, chỉ mục của 3 bảng mới + ràng buộc / trigger của ``offering_academic_info``,
    thân 4 hàm."""
    bang = list(BANG_MOI)
    cot = await k.fetch(
        "SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ANY($1) ORDER BY 1, 2",
        bang,
    )
    rb = await k.fetch(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid::regclass::text = ANY($1) ORDER BY 1, 2",
        bang + ["offering_academic_info"],
    )
    cm = await k.fetch(
        "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = ANY($1) "
        "ORDER BY 1, 2",
        bang + ["offering_academic_info"],
    )
    tg = await k.fetch(
        "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger "
        "WHERE tgrelid::regclass::text = ANY($1) AND NOT tgisinternal ORDER BY 1, 2",
        bang + ["offering_academic_info"],
    )
    ham = await k.fetch("SELECT proname, prosrc FROM pg_proc WHERE proname = ANY($1) ORDER BY 1", list(HAM))
    return (
        [tuple(r) for r in cot],
        [tuple(r) for r in rb],
        [tuple(r) for r in cm],
        [tuple(r) for r in tg],
        [(r[0], " ".join(r[1].split())) for r in ham],
    )


@pytest_asyncio.fixture
async def csdl_truoc():
    """CSDL ở phiên bản ``gd1b20261117``: lược đồ model hiện tại trừ phần GĐ2-A."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in GO_GD2A:
                await k.execute(s)
            await k.execute(
                "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            await k.execute("INSERT INTO alembic_version VALUES ($1)", TRUOC)
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


async def _hoc_vu(k, nam=2026):
    """Một học vụ tối thiểu (chế độ replica: bỏ khoá ngoại để khỏi dựng ngành / hình thức)."""
    await k.execute("SET session_replication_role = replica")
    try:
        return await k.fetchval(
            "INSERT INTO offering_academic_info (academic_year, is_published, is_deleted, offering_id, "
            "annual_admission_quota, created_at, updated_at) VALUES ($1, false, false, $2, 10, now(), now()) RETURNING id",
            nam,
            990000 + int(secrets.token_hex(2), 16),
        )
    finally:
        await k.execute("SET session_replication_role = origin")


async def test_nang_cap_luoc_do_khop_model_va_trigger_song(csdl_truoc):
    ten = csdl_truoc
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        assert await _phien_ban(k) == SAU
        # GĐ2-0: hai dòng Casbin của route ghi nhận bản giấy (cán bộ allow, kế toán deny).
        assert await _casbin_gd2(k) == 2
        assert {tuple(r) for r in await k.fetch(
            "SELECT v0, v3 FROM casbin_rule WHERE template_id = '_gd2a20261118_priority_paper'"
        )} == {("role:officer", "allow"), ("role:accountant", "deny")}
        # Trigger sống sau nâng cấp: bảng khoá ⇒ sửa chỉ tiêu ngành bị chặn bằng SQLSTATE riêng.
        ai = await _hoc_vu(k)
        await k.execute("INSERT INTO admission_quota_table (academic_year) VALUES (2026)")
        g = await k.fetchval(
            "INSERT INTO admission_quota_group (academic_year, code, name, ceiling) VALUES (2026, 'N1', 'Nhóm 1', 5) "
            "RETURNING id"
        )
        await k.execute(
            "INSERT INTO admission_quota_group_member (group_id, offering_academic_info_id, academic_year) "
            "VALUES ($1, $2, 2026)",
            g, ai,
        )
        u = await k.fetchval(
            "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
            "VALUES ('gd2a_mig', 'gd2a_mig@example.com', 'x', 'admin', 0) RETURNING id"
        )
        await k.execute(
            "UPDATE admission_quota_table SET status = 'locked', locked_by_user_id = $1, locked_at = now()", u
        )
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute("UPDATE offering_academic_info SET annual_admission_quota = 11 WHERE id = $1", ai)
        assert e.value.sqlstate == "QLC01"

        # Lược đồ GĐ2-A sau nâng cấp == lược đồ dựng thẳng từ model. Model (``admission_quota_ddl.STATEMENTS``) mang trạng
        # thái HEAD — GĐ2-F1 luật B (``gd2f20261119``) thay hàm + trigger học vụ ⇒ nâng nốt tới head rồi mới so.
        rc, out = await _alembic(ten, "upgrade", "head")
        assert rc == 0, out[-3000:]
        ten_mau = await _tao_db()
        try:
            await _create_all(ten_mau)
            km = await asyncpg.connect(_url(ten_mau, "postgresql"))
            try:
                mau = await _luoc_do(km)
            finally:
                await km.close()
        finally:
            await _xoa_db(ten_mau)
        that = await _luoc_do(k)
        for i, ten_phan in enumerate(("cột", "ràng buộc", "chỉ mục", "trigger", "thân hàm")):
            assert that[i] == mau[i], ten_phan
    finally:
        await k.close()


async def test_ha_cap_con_du_lieu_thi_dung_khong_xoa_gi_rong_thi_ha_duoc_va_nang_lai_duoc(csdl_truoc):
    ten = csdl_truoc
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("INSERT INTO admission_quota_table (academic_year) VALUES (2026)")
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc != 0
        assert "GD2ADataPresent" in out, out[-3000:]
        assert await _phien_ban(k) == SAU
        assert await k.fetchval("SELECT count(*) FROM admission_quota_table") == 1
        assert await _casbin_gd2(k) == 2  # dừng ⇒ Casbin cũng còn nguyên
        # Rỗng ⇒ hạ được, gỡ đủ.
        await k.execute("DELETE FROM admission_quota_table")
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        for bang in BANG_MOI:
            assert await k.fetchval("SELECT to_regclass($1)", bang) is None, bang
        assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE proname = ANY($1)", list(HAM)) == 0
        assert await k.fetchval(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_offering_academic_info_id_year'"
        ) == 0
        assert await _casbin_gd2(k) == 0
        # Nâng lại được (câu DO chạy lại trên CSDL đã hạ).
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == SAU
        assert await _casbin_gd2(k) == 2
    finally:
        await k.close()


async def test_ha_cap_co_co_cho_phep_thi_xoa(csdl_truoc):
    ten = csdl_truoc
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("INSERT INTO admission_quota_table (academic_year) VALUES (2026)")
        rc, out = await _alembic(ten, "downgrade", TRUOC, cho_phep_xoa=True)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        assert await k.fetchval("SELECT to_regclass('admission_quota_table')") is None
    finally:
        await k.close()
