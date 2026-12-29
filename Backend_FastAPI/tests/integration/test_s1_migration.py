# -*- coding: utf-8 -*-
"""S1 "lần xét theo danh sách" — migration ``s1list20261223`` trên PostgreSQL THẬT (CSDL dùng một lần), nâng / hạ qua ĐÚNG
``alembic`` (tiến trình con ⇒ đúng ``env.py`` AUTOCOMMIT). Khuôn + helper: ``test_gd2a_migration.py`` / ``test_gd2c_c2_migration.py``.

CSDL trước nâng cấp = ``create_all()`` của model HIỆN TẠI rồi gỡ ĐÚNG phần S1 (``GO_S1`` của ``test_gd2a_migration.py`` — một danh
sách, khoá bằng ``DROP_STATEMENTS`` ở ``tests/unit/test_s1_ddl_lockin.py``) ⇒ ở ``n13pkidx20261204``, mọi thứ khác y như thật.

Sau nâng cấp: lược đồ (cột, ràng buộc, chỉ mục, trigger, thân hàm) của bảng danh sách VÀ bảng lần xét = CSDL dựng thẳng từ model;
lần xét có sẵn thành ``year``; sáu dòng Casbin có mặt đúng bộ. Hạ cấp fail-closed khi còn lần xét ``list``; cờ CHO PHÉP đúng chữ
``1`` mới xoá; không còn dữ liệu S1 ⇒ hạ được, nâng lại được. Câu ``DO`` đã xong mà phiên bản Alembic chưa kịp ghi ⇒ chạy lại được, dữ
liệu còn nguyên; lược đồ dở dang ⇒ dừng, không cài thêm / gỡ bớt. Mỗi ca kiểm một bất biến.
"""
import asyncio
import importlib.util
import os
import sys

import asyncpg
import pytest
import pytest_asyncio

from tests.integration.test_gd2a_migration import (
    GO_KPIHIST,
    GO_S1,
    GO_S2_LOCK,
    GOC,
    _create_all,
    _phien_ban,
    _tao_db,
    _url,
    _xoa_db,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TRUOC = "n13pkidx20261204"
SAU = "s1list20261223"
CO = "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED"
BANG = "admission_review_session_member"
#: Bảng danh sách là bảng MỚI; bảng lần xét được thêm ba cột + ba CHECK + một trigger; bảng lượt được thêm một trigger ⇒ so cả ba.
BA_BANG = [BANG, "admission_review_session", "admission_review_run"]
HAM = [
    "admission_review_run_scope_guard", "admission_review_session_member_guard", "admission_review_session_scope_guard",
]
BA_COT = {"scope_kind", "old_decision_number", "old_decision_date"}
NAM = 2026


def _mig():
    spec = importlib.util.spec_from_file_location(
        "_s1_mig_tich_hop", GOC / "alembic" / "versions" / "s1list20261223_review_session_list.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _alembic(ten_db, lenh, dich, co=None, ten_co=CO):
    """``python -m alembic <lenh> <dich>`` trên CSDL ``ten_db``. ``co`` = giá trị cờ CHO PHÉP hạ cấp xoá dữ liệu (``None`` = KHÔNG
    đặt — kể cả khi môi trường của người chạy test có đặt); ``ten_co`` = tên cờ, mỗi migration một cờ."""
    env = dict(os.environ)
    env["DATABASE_URL"] = _url(ten_db, "postgresql+asyncpg")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop(ten_co, None)
    if co is not None:
        env[ten_co] = co
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", lenh, dich, cwd=str(GOC), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(p.communicate(), 180)
    return p.returncode, out.decode("utf-8", "replace")


async def _luoc_do(k, bang=BA_BANG, cac_ham=HAM, day_so=BANG + "_id_seq"):
    """Lược đồ THẬT của các bảng ``bang``, thân các hàm ``cac_ham`` và một dãy số (migration nối sau gọi lại với bảng của nó)."""
    cot = await k.fetch(
        "SELECT table_name, column_name, data_type, character_maximum_length, is_nullable, column_default, collation_name, is_generated, "
        "is_identity FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY($1) ORDER BY 1, 2",
        bang,
    )
    rb = await k.fetch(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid::regclass::text = ANY($1) ORDER BY 1, 2",
        bang,
    )
    cm = await k.fetch(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = ANY($1) ORDER BY 1", bang
    )
    tg = await k.fetch(
        "SELECT tgname, tgenabled, pg_get_triggerdef(oid) FROM pg_trigger WHERE tgrelid::regclass::text = ANY($1) AND NOT tgisinternal "
        "ORDER BY 1",
        bang,
    )
    ham = await k.fetch(
        "SELECT proname, prosrc, prosecdef, proconfig, provolatile::text FROM pg_proc WHERE proname = ANY($1) ORDER BY 1", cac_ham
    )
    b = await k.fetch(
        "SELECT relname, relkind::text, relpersistence::text, relrowsecurity FROM pg_class WHERE oid::regclass::text = ANY($1) ORDER BY 1",
        bang,
    )
    ds = await k.fetch(
        "SELECT r.relkind::text, q.seqtypid::regtype::text, q.seqstart, q.seqincrement, q.seqmin, q.seqmax, q.seqcache, q.seqcycle, "
        "(SELECT string_agg(a.attname || ':' || d.deptype::text, ',') FROM pg_depend d JOIN pg_attribute a ON a.attrelid = d.refobjid "
        "AND a.attnum = d.refobjsubid WHERE d.classid = 'pg_class'::regclass AND d.objid = r.oid AND d.deptype IN ('a', 'i')) "
        "FROM pg_class r LEFT JOIN pg_sequence q ON q.seqrelid = r.oid "
        "WHERE r.relnamespace = 'public'::regnamespace AND r.relname = $1",
        day_so,
    )
    return {
        "dãy số": [tuple(r) for r in ds],
        "cột": [tuple(r) for r in cot],
        "ràng buộc": [tuple(r) for r in rb],
        "chỉ mục": [tuple(r) for r in cm],
        "trigger": [tuple(r) for r in tg],
        "hàm": [(r[0], " ".join(r[1].split()), *r[2:]) for r in ham],
        "bảng": [tuple(r) for r in b],
    }


async def _casbin(k):
    return {
        tuple(r)
        for r in await k.fetch(
            "SELECT v0, v1, v2, v3 FROM casbin_rule WHERE ptype = 'p' AND template_id = $1", _mig().CASBIN_TEMPLATE_ID
        )
    }


async def _ba_cot(k) -> set:
    return {
        r[0]
        for r in await k.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'admission_review_session' "
            "AND column_name = ANY($1)",
            sorted(BA_COT),
        )
    }


@pytest_asyncio.fixture
async def csdl_truoc_s1():
    """CSDL ở phiên bản ``n13pkidx20261204``: lược đồ model hiện tại trừ ĐÚNG phần S1."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1):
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


async def _nen(k):
    """Dữ liệu giả tối thiểu: người, bảng chỉ tiêu, đợt. Trả (id người, id đợt)."""
    u = await k.fetchval(
        "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
        "VALUES ('s1_mig', 's1_mig@example.com', 'x', 'admin', 0) RETURNING id"
    )
    await k.execute("INSERT INTO admission_quota_table (academic_year) VALUES ($1)", NAM)
    dot = await k.fetchval(
        "INSERT INTO offering_admission_round (academic_year, round_code, round_name) VALUES ($1, 'GIA-S1', 'Đợt giả') "
        "RETURNING id",
        NAM,
    )
    return u, dot


async def _lan_xet_cu(k, u, dot, so):
    """Lần xét ghi đúng kiểu trước S1: câu chèn KHÔNG nhắc tới ``scope_kind``."""
    return await k.fetchval(
        "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id) "
        "VALUES ($1, $2, $3, $4) RETURNING id",
        NAM, dot, so, u,
    )


async def _lan_xet_danh_sach(k, u, dot, so):
    return await k.fetchval(
        "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind) "
        "VALUES ($1, $2, $3, $4, 'list') RETURNING id",
        NAM, dot, so, u,
    )


async def _nang(ten):
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]


async def test_nang_cap_luoc_do_khop_model(csdl_truoc_s1):
    """Phép khoá "migration = model" trên lược đồ THẬT của cả ba bảng."""
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        assert await _ba_cot(k) == set() and await k.fetchval("SELECT to_regclass($1)", BANG) is None  # tiền đề: đã gỡ thật
        await _nang(ten)
        assert await _phien_ban(k) == SAU
        # Model mang trạng thái HEAD: ``s2lock20261229`` thêm cột, ràng buộc, trigger vào chính ba bảng này và thay chữ hàm danh sách ⇒ nâng
        # nốt tới head rồi mới so (khuôn ``test_gd2b_migration.py``).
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
        for phan in mau:
            assert that[phan] == mau[phan], phan
        assert BA_COT <= {c[1] for c in mau["cột"]} and len(mau["hàm"]) == 3, "tiền đề: CSDL mẫu có phần S1"
    finally:
        await k.close()


async def test_nang_cap_ghi_dung_sau_dong_casbin(csdl_truoc_s1):
    await _nang(csdl_truoc_s1)
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    try:
        assert len(_mig().CASBIN_POLICIES) == 6
        assert await _casbin(k) == set(_mig().CASBIN_POLICIES)
    finally:
        await k.close()


async def test_nang_cap_khong_chen_trung_dong_casbin_da_co_tren_may(csdl_truoc_s1):
    """Máy đã có sẵn một trong sáu dòng (ứng dụng mới khởi động trước, tự nạp template) ⇒ nâng cấp vẫn chạy, không thành dòng đôi."""
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    try:
        sub, obj, act, eft = _mig().CASBIN_POLICIES[0]
        await k.execute(
            "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', $1, $2, $3, $4)", sub, obj, act, eft
        )
        await _nang(csdl_truoc_s1)
        for p in _mig().CASBIN_POLICIES:
            assert await k.fetchval(
                "SELECT count(*) FROM casbin_rule WHERE ptype = 'p' AND v0 = $1 AND v1 = $2 AND v2 = $3", p[0], p[1], p[2]
            ) == 1, p
    finally:
        await k.close()


async def test_lan_xet_co_san_thanh_toan_nam_moi_cot_khac_giu_nguyen(csdl_truoc_s1):
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    try:
        u, dot = await _nen(k)
        sid = await _lan_xet_cu(k, u, dot, 1)
        cau = "SELECT * FROM admission_review_session WHERE id = $1"
        truoc = dict(await k.fetchrow(cau, sid))
        await _nang(csdl_truoc_s1)
        k2 = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))  # phiên mới: kế hoạch câu cũ đã lỗi thời sau ALTER
        try:
            sau = dict(await k2.fetchrow(cau, sid))
        finally:
            await k2.close()
        moi = {ten: sau.pop(ten) for ten in BA_COT}
        assert moi == {"scope_kind": "year", "old_decision_number": None, "old_decision_date": None}
        assert sau == truoc
    finally:
        await k.close()


async def test_trigger_song_sau_nang_cap(csdl_truoc_s1):
    """Đổi phạm vi của một lần xét ngay sau nâng cấp ⇒ CSDL từ chối (trigger do MIGRATION dựng, không phải ``create_all``)."""
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    try:
        u, dot = await _nen(k)
        await _nang(csdl_truoc_s1)
        sid = await _lan_xet_cu(k, u, dot, 1)
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute("UPDATE admission_review_session SET scope_kind = 'list' WHERE id = $1", sid)
        assert e.value.sqlstate == "QLC30"
    finally:
        await k.close()


CHEN_LUOT_KIEU_CU = (
    "INSERT INTO admission_review_run (session_id, kind, status, rule_version, requested_by_user_id, started_at, inputs) "
    "VALUES ($1, 'evaluate', 'running', 'gd2b-2', $2, now(), '{\"academic_year\": 2026, \"floors\": []}') RETURNING id"
)


async def test_anh_cu_tren_luoc_do_moi_khong_ghi_duoc_luot_len_lan_xet_theo_danh_sach(csdl_truoc_s1):
    """Đường lùi khi đã có lần xét ``list``: ảnh ứng dụng trước S1 chạy trên lược đồ mới. Lượt nó ghi không có ``scope_kind`` (máy xét ấy
    đọc cả năm) ⇒ CSDL từ chối ở lần xét ``list``, vẫn nhận ở lần xét toàn năm."""
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    try:
        u, dot = await _nen(k)
        await _nang(csdl_truoc_s1)
        nam, ds = await _lan_xet_cu(k, u, dot, 1), await _lan_xet_danh_sach(k, u, dot, 2)
        assert await k.fetchval(CHEN_LUOT_KIEU_CU, nam, u)
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(CHEN_LUOT_KIEU_CU, ds, u)
        assert e.value.sqlstate == "QLC30"
    finally:
        await k.close()


# ── câu DO đã xong, phiên bản chưa kịp ghi ────────────────────────────────────────────────────────────────────────────
async def _dat_phien_ban(k, v):
    """Đúng trạng thái còn lại khi tiến trình chết giữa câu ``DO`` và câu ghi phiên bản (hai giao dịch khác nhau)."""
    assert await k.execute("UPDATE alembic_version SET version_num = $1", v) == "UPDATE 1"


async def test_chay_lai_nang_cap_khi_da_cai_ma_chua_ghi_phien_ban(csdl_truoc_s1):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        u, dot = await _nen(k)
        sid = await _lan_xet_danh_sach(k, u, dot, 1)
        truoc = await _luoc_do(k)
        await _dat_phien_ban(k, TRUOC)
        await _nang(ten)
        assert await _phien_ban(k) == SAU and await _luoc_do(k) == truoc
        assert await k.fetchval("SELECT scope_kind FROM admission_review_session WHERE id = $1", sid) == "list"
    finally:
        await k.close()


async def test_chay_lai_nang_cap_van_bu_dong_casbin_thieu(csdl_truoc_s1):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("DELETE FROM casbin_rule WHERE v1 = $1 AND v2 = $2", *_mig().CASBIN_POLICIES[-1][1:3])
        await _dat_phien_ban(k, TRUOC)
        await _nang(ten)
        assert await _casbin(k) == set(_mig().CASBIN_POLICIES)
    finally:
        await k.close()


def _thay_check(ten, than, bang="admission_review_session"):
    return "ALTER TABLE %s DROP CONSTRAINT %s; ALTER TABLE %s ADD CONSTRAINT %s %s" % (bang, ten, bang, ten, than)


def _thay_trigger(ten, bang, su_kien, ham):
    return "DROP TRIGGER %s ON %s; CREATE TRIGGER %s %s ON %s FOR EACH ROW EXECUTE FUNCTION %s()" % (ten, bang, ten, su_kien, bang, ham)


#: Mỗi ca hỏng ĐÚNG một đối tượng ⇒ ``(câu phá, thứ câu lỗi phải nêu)``. Trừ ba ca đầu, đối tượng vẫn còn TÊN.
LAM_HONG = {
    "thieu_mot_trigger": (
        "DROP TRIGGER trg_admission_review_run_scope_guard ON admission_review_run",
        "trigger trg_admission_review_run_scope_guard: thiếu",
    ),
    "thieu_mot_chi_muc": (
        "DROP INDEX uq_admission_review_session_member_active", "index uq_admission_review_session_member_active: thiếu",
    ),
    "thieu_mot_check": (
        "ALTER TABLE admission_review_session DROP CONSTRAINT ck_admission_review_session_scope_kind",
        "constraint ck_admission_review_session_scope_kind: thiếu",
    ),
    "trigger_bi_tat": (
        "ALTER TABLE admission_review_run DISABLE TRIGGER trg_admission_review_run_scope_guard",
        "trigger trg_admission_review_run_scope_guard: khác định nghĩa",
    ),
    "trigger_chi_chay_o_ban_sao": (
        "ALTER TABLE admission_review_session ENABLE REPLICA TRIGGER trg_admission_review_session_scope_guard",
        "trigger trg_admission_review_session_scope_guard: khác định nghĩa",
    ),
    "trigger_goi_ham_khac": (
        _thay_trigger(
            "trg_admission_review_run_scope_guard", "admission_review_run", "BEFORE INSERT", "admission_review_session_scope_guard"
        ),
        "trigger trg_admission_review_run_scope_guard: khác định nghĩa",
    ),
    "trigger_sai_su_kien": (
        _thay_trigger(
            "trg_admission_review_run_scope_guard", "admission_review_run", "BEFORE DELETE", "admission_review_run_scope_guard"
        ),
        "trigger trg_admission_review_run_scope_guard: khác định nghĩa",
    ),
    "trigger_thieu_mot_su_kien": (
        _thay_trigger(
            "trg_admission_review_session_member_guard", BANG, "BEFORE INSERT OR DELETE", "admission_review_session_member_guard"
        ),
        "trigger trg_admission_review_session_member_guard: khác định nghĩa",
    ),
    "ham_rong_ruot": (
        "CREATE OR REPLACE FUNCTION admission_review_run_scope_guard() RETURNS TRIGGER AS $$ BEGIN RETURN NEW; END; $$ LANGUAGE plpgsql",
        "function admission_review_run_scope_guard(): khác định nghĩa",
    ),
    "check_chua_kiem_du_lieu_cu": (
        _thay_check("ck_admission_review_session_scope_kind", "CHECK (scope_kind = 'year' OR scope_kind = 'list') NOT VALID"),
        "constraint ck_admission_review_session_scope_kind: khác định nghĩa",
    ),
    "check_noi_ra": (
        _thay_check("ck_admission_review_session_scope_kind", "CHECK (scope_kind = 'year' OR scope_kind = 'list' OR scope_kind = 'khac')"),
        "constraint ck_admission_review_session_scope_kind: khác định nghĩa",
    ),
    "chi_muc_hong": (
        "UPDATE pg_index SET indisvalid = false WHERE indexrelid = to_regclass('uq_admission_review_session_member_active')",
        "index uq_admission_review_session_member_active: khác định nghĩa",
    ),
    "chi_muc_khong_con_duy_nhat": (
        "DROP INDEX uq_admission_review_session_member_active; CREATE INDEX uq_admission_review_session_member_active "
        "ON admission_review_session_member (session_id, profile_id) WHERE removed_at IS NULL",
        "index uq_admission_review_session_member_active: khác định nghĩa",
    ),
    "khoa_ngoai_xoa_lan": (
        _thay_check(
            "fk_admission_review_session_member_profile",
            "FOREIGN KEY (profile_id) REFERENCES admission_profile (id) ON DELETE CASCADE", BANG,
        ),
        "constraint fk_admission_review_session_member_profile: khác định nghĩa",
    ),
    "khoa_ngoai_bi_tat": (
        "UPDATE pg_trigger SET tgenabled = 'D' WHERE tgconstraint = "
        "(SELECT oid FROM pg_constraint WHERE conname = 'fk_admission_review_session_member_profile')",
        "constraint fk_admission_review_session_member_profile: khác định nghĩa",
    ),
    "bang_bat_loc_theo_dong": (
        "ALTER TABLE admission_review_session_member ENABLE ROW LEVEL SECURITY",
        "table admission_review_session_member: khác định nghĩa",
    ),
    "ham_chay_quyen_chu": (
        "ALTER FUNCTION admission_review_session_scope_guard() SECURITY DEFINER",
        "function admission_review_session_scope_guard(): khác định nghĩa",
    ),
    "ham_mang_cau_hinh_rieng": (
        "ALTER FUNCTION admission_review_run_scope_guard() SET qlts.review_scope_aware = '1'",
        "function admission_review_run_scope_guard(): khác định nghĩa",
    ),
    "cot_doi_mac_dinh": (
        "ALTER TABLE admission_review_session ALTER COLUMN scope_kind SET DEFAULT 'list'",
        "column admission_review_session.scope_kind: khác định nghĩa",
    ),
    "cot_doi_kieu": (
        "ALTER TABLE admission_review_session ALTER COLUMN old_decision_number TYPE VARCHAR(50)",
        "column admission_review_session.old_decision_number: khác định nghĩa",
    ),
    "cot_cho_phep_trong": (
        "ALTER TABLE admission_review_session ALTER COLUMN scope_kind DROP NOT NULL",
        "column admission_review_session.scope_kind: khác định nghĩa",
    ),
    # Codex lần 4 W3: chữ của CHECK y nguyên mà ``LIST`` lọt qua.
    "cot_khong_phan_biet_hoa_thuong": (
        "CREATE COLLATION s1_khong_phan_biet_hoa (provider = icu, locale = 'und-u-ks-level2', deterministic = false); "
        "ALTER TABLE admission_review_session ALTER COLUMN scope_kind TYPE VARCHAR(10) COLLATE s1_khong_phan_biet_hoa",
        "column admission_review_session.scope_kind: khác định nghĩa",
    ),
    "cot_tu_sinh": (  # biểu thức in ra y hệt giá trị mặc định
        "ALTER TABLE admission_review_session DROP COLUMN scope_kind; "
        "ALTER TABLE admission_review_session ADD COLUMN scope_kind VARCHAR(10) GENERATED ALWAYS AS ('year') STORED NOT NULL, "
        "ADD CONSTRAINT ck_admission_review_session_scope_kind CHECK (scope_kind = 'year' OR scope_kind = 'list'), "
        "ADD CONSTRAINT ck_admission_review_session_old_decision_scope CHECK (scope_kind = 'list' OR old_decision_number IS NULL)",
        "column admission_review_session.scope_kind: khác định nghĩa",
    ),
    "cot_tu_tang": (
        "ALTER TABLE admission_review_session_member ALTER COLUMN profile_id ADD GENERATED BY DEFAULT AS IDENTITY",
        "column admission_review_session_member.profile_id: khác định nghĩa",
    ),
    # Codex lần 10 W1: mặc định của cột ``id`` chỉ in TÊN dãy số ⇒ ba ca này chữ của mặc định y nguyên.
    "day_so_bi_thay_bang_bang_thuong": (
        "ALTER TABLE admission_review_session_member ALTER COLUMN id DROP DEFAULT; "
        "DROP SEQUENCE admission_review_session_member_id_seq; "
        "CREATE TABLE admission_review_session_member_id_seq (last_value bigint); "
        "ALTER TABLE admission_review_session_member ALTER COLUMN id SET DEFAULT nextval('admission_review_session_member_id_seq')",
        "sequence admission_review_session_member_id_seq: khác định nghĩa",
    ),
    "day_so_khong_con_thuoc_cot": (
        "ALTER SEQUENCE admission_review_session_member_id_seq OWNED BY NONE",
        "sequence admission_review_session_member_id_seq: khác định nghĩa",
    ),
    "day_so_quay_vong": (
        "ALTER SEQUENCE admission_review_session_member_id_seq CYCLE",
        "sequence admission_review_session_member_id_seq: khác định nghĩa",
    ),
    "ham_doc_anh_chup_cu": (
        "ALTER FUNCTION admission_review_session_member_guard() STABLE",
        "function admission_review_session_member_guard(): khác định nghĩa",
    ),
}


async def _dung_lai_tu_dinh_nghia_da_in(k) -> int:
    """Dựng lại CHECK, chỉ mục, trigger và giá trị mặc định từ chính câu PostgreSQL in ra — đúng việc ``pg_dump`` rồi khôi phục làm."""
    cau = []
    for bang, ten, dn in await k.fetch(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' AND "
        "(conrelid = $1::text::regclass OR conname ~ '^ck_admission_review_session_(scope_kind|old_decision)')", BANG,
    ):
        cau.append(_thay_check(ten, dn, bang))
    for ten, dn in await k.fetch(
        "SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "WHERE i.indrelid = $1::text::regclass AND NOT i.indisprimary", BANG,
    ):
        cau.append("DROP INDEX %s; %s" % (ten, dn))
    for bang, ten, dn in await k.fetch(
        "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY($1)",
        [t[1] for t in _mig().EXPECTED_OBJECTS if t[0] == "trigger"],
    ):
        cau.append("DROP TRIGGER %s ON %s; %s" % (ten, bang, dn))
    for bang, cot, dn in await k.fetch(
        "SELECT d.adrelid::regclass::text, a.attname, pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d "
        "JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
        "WHERE d.adrelid = $1::text::regclass OR a.attname = 'scope_kind'", BANG,
    ):
        cau.append("ALTER TABLE %s ALTER COLUMN %s SET DEFAULT %s" % (bang, cot, dn))
    for c in cau:
        await k.execute(c)
    return len(cau)


@pytest.mark.parametrize("huong", ["upgrade", "downgrade"])
async def test_csdl_khoi_phuc_tu_ban_sao_luu_van_duoc_nhan_la_da_cai_du(csdl_truoc_s1, huong):
    """PostgreSQL có thể in định nghĩa bằng chữ KHÁC sau khi khôi phục (vd CHECK viết bằng ``IN``). Báo lệch nhầm ⇒ kẹt cả đường lùi."""
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        goc = await _luoc_do(k)
        assert await _dung_lai_tu_dinh_nghia_da_in(k) == 4 + 5 + 3 + 3  # CHECK, chỉ mục, trigger, mặc định
        if huong == "upgrade":
            await _dat_phien_ban(k, TRUOC)
            await _nang(ten)
            assert await _phien_ban(k) == SAU and await _luoc_do(k) == goc
        else:
            rc, out = await _alembic(ten, "downgrade", TRUOC)
            assert rc == 0, out[-3000:]
            assert await _phien_ban(k) == TRUOC and await k.fetchval("SELECT to_regclass($1)", BANG) is None
    finally:
        await k.close()


#: Lược đồ lạ đứng TRƯỚC ``public`` trong đường tìm, có dãy số trùng tên với dãy số của S1 (Codex lần 4 W3).
LUOC_DO_LA = "CREATE SCHEMA la; CREATE SEQUENCE la.admission_review_session_member_id_seq"


async def _dat_duong_tim(k, ten):
    """Áp cho MỌI kết nối mới tới CSDL (kể cả tiến trình ``alembic``); kết nối đang mở giữ đường tìm cũ."""
    await k.execute('ALTER DATABASE "%s" SET search_path = la, public' % ten)
    k2 = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        assert await k2.fetchval("SELECT current_schema()") == "la"  # tiền đề: lược đồ lạ đứng đầu thật
    finally:
        await k2.close()


@pytest.mark.parametrize("huong", ["upgrade", "downgrade"])
async def test_ban_cai_dung_van_duoc_nhan_khi_luoc_do_khac_dung_truoc_trong_duong_tim(csdl_truoc_s1, huong):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(LUOC_DO_LA)
        await _dat_duong_tim(k, ten)
        goc = await _luoc_do(k)
        if huong == "upgrade":
            await _dat_phien_ban(k, TRUOC)
            await _nang(ten)
            assert await _phien_ban(k) == SAU and await _luoc_do(k) == goc
        else:
            rc, out = await _alembic(ten, "downgrade", TRUOC)
            assert rc == 0, out[-3000:]
            assert await _phien_ban(k) == TRUOC and await k.fetchval("SELECT to_regclass($1)", BANG) is None
    finally:
        await k.close()


@pytest.mark.parametrize("huong", ["upgrade", "downgrade"])
async def test_mac_dinh_tro_sang_day_so_cua_luoc_do_khac_thi_dung(csdl_truoc_s1, huong):
    """Lược đồ lạ đứng đầu đường tìm ⇒ PostgreSQL in dãy số LẠ không tiền tố, trùng chữ với bản đúng."""
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(LUOC_DO_LA)
        await k.execute(
            "ALTER TABLE admission_review_session_member ALTER COLUMN id SET DEFAULT nextval('la.admission_review_session_member_id_seq')"
        )
        await _dat_duong_tim(k, ten)
        dau, dich = (TRUOC, SAU) if huong == "upgrade" else (SAU, TRUOC)
        await _dat_phien_ban(k, dau)
        truoc = await _luoc_do(k)
        rc, out = await _alembic(ten, huong, dich)
        assert rc != 0 and "S1ListHalfInstalled" in out, out[-3000:]
        assert "Lệch: column admission_review_session_member.id: khác định nghĩa." in out, out[-3000:]
        assert await _phien_ban(k) == dau and await _luoc_do(k) == truoc
    finally:
        await k.close()


async def test_cai_lan_dau_dat_bang_canh_bang_lan_xet_du_luoc_do_khac_dung_truoc(csdl_truoc_s1):
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("CREATE SCHEMA la")
        await _dat_duong_tim(k, ten)
        await _nang(ten)
        noi = await k.fetch("SELECT relnamespace::regnamespace::text FROM pg_class WHERE relname = $1", BANG)
        assert [r[0] for r in noi] == ["public"]
        assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE pronamespace = 'la'::regnamespace") == 0
    finally:
        await k.close()


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
async def test_tra_lai_cau_hinh_cho_cau_sau_trong_cung_giao_dich(csdl_truoc_s1, ham):
    """Đường tìm có dấu gạch ngược + ``standard_conforming_strings`` tắt: ghép tay vào chuỗi SQL thì dấu ấy thành ký tự thoát."""
    if ham == "_downgrade_sql":
        await _nang(csdl_truoc_s1)
    k = await asyncpg.connect(_url(csdl_truoc_s1, "postgresql"))
    dat = {"search_path": 'la, public, "la%snoi"' % chr(92), "quote_all_identifiers": "on"}
    doc = "SELECT current_setting('search_path'), current_setting('quote_all_identifiers')"
    try:
        await k.execute("CREATE SCHEMA la; SET standard_conforming_strings = off")
        for ten, gia_tri in dat.items():
            await k.execute("SELECT set_config('%s', $1, false)" % ten, gia_tri)
        async with k.transaction():
            await k.execute(getattr(_mig(), ham)())
            assert tuple(await k.fetchrow(doc)) == tuple(dat.values())
    finally:
        await k.close()


async def test_may_in_moi_ten_kem_dau_nhay_van_cai_chay_lai_va_ha_duoc(csdl_truoc_s1):
    """``quote_all_identifiers`` bật ⇒ PostgreSQL in định nghĩa bằng chữ khác. Báo lệch nhầm ⇒ kẹt cả ba đường."""
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute('ALTER DATABASE "%s" SET quote_all_identifiers = on' % ten)
        k2 = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            assert await k2.fetchval("SELECT 'admission_review_run'::regclass::text") == '"admission_review_run"'  # tiền đề
        finally:
            await k2.close()
        await _nang(ten)
        await _dat_phien_ban(k, TRUOC)
        await _nang(ten)
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
    finally:
        await k.close()


#: Đối tượng TẠM trùng tên trên CHÍNH kết nối chạy migration (Codex lần 5 X3): đường tìm không nêu ``pg_temp`` thì PostgreSQL tra nó TRƯỚC
#: mọi lược đồ khác.
DO_TAM = {
    "admission_review_session_member_id_seq": "CREATE TEMP SEQUENCE admission_review_session_member_id_seq",
    "admission_review_session_member": "CREATE TEMP TABLE admission_review_session_member (id integer)",
    "admission_review_session": "CREATE TEMP TABLE admission_review_session (id integer)",
}


async def _chay_khoi_co_do_tam(ten, ham: str, tam: str) -> None:
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(DO_TAM[tam])
        loai = await k.fetchval("SELECT relpersistence::text FROM pg_class WHERE oid = to_regclass($1)", tam)
        assert loai == "t"  # tiền đề: tên trần đang trỏ vào đồ tạm
        await k.execute(getattr(_mig(), ham)())
    finally:
        await k.close()


@pytest.mark.parametrize("tam", list(DO_TAM))
async def test_cai_lan_dau_dung_ban_goc_du_ket_noi_co_do_tam_trung_ten(csdl_truoc_s1, tam):
    ten = csdl_truoc_s1
    await _chay_khoi_co_do_tam(ten, "_upgrade_sql", tam)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        cai_co_do_tam = await _luoc_do(k)
        await k.execute(_mig()._downgrade_sql())
        await _nang(ten)
        assert BA_COT <= {c[1] for c in cai_co_do_tam["cột"]} and cai_co_do_tam == await _luoc_do(k)
    finally:
        await k.close()


@pytest.mark.parametrize("tam", list(DO_TAM))
async def test_ban_cai_dung_van_duoc_nhan_du_ket_noi_co_do_tam_trung_ten(csdl_truoc_s1, tam):
    """Báo lệch thì khối ném lỗi ngay ở lần chạy lại."""
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        goc = await _luoc_do(k)
        await _chay_khoi_co_do_tam(ten, "_upgrade_sql", tam)
        assert await _luoc_do(k) == goc
    finally:
        await k.close()


@pytest.mark.parametrize("tam", list(DO_TAM))
async def test_ha_cap_go_dung_ban_that_du_ket_noi_co_do_tam_trung_ten(csdl_truoc_s1, tam):
    ten = csdl_truoc_s1
    await _nang(ten)
    await _chay_khoi_co_do_tam(ten, "_downgrade_sql", tam)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        assert await _ba_cot(k) == set() and await k.fetchval("SELECT to_regclass($1)", BANG) is None
    finally:
        await k.close()


#: Codex lần 6 Y3 — từng bảng nền vắng khỏi lược đồ đang giữ bảng lần xét, trong khi chính kết nối ấy có bảng TẠM trùng tên và ĐỦ CỘT.
#: Hai cách vắng: dời sang lược đồ khác, đổi tên.
CACH_VANG = {
    "doi_luoc_do": 'CREATE SCHEMA noi_khac; ALTER TABLE public."%s" SET SCHEMA noi_khac',
    "doi_ten": 'ALTER TABLE public."%s" RENAME TO ten_khac',
}
BANG_NEN = ["user", "admission_review_session", "admission_review_run", "admission_profile", "casbin_rule"]


async def _trigger_s1(k) -> list:
    return [
        tuple(r)
        for r in await k.fetch(
            "SELECT tgrelid::regclass::text, tgname FROM pg_trigger WHERE tgname = ANY($1) ORDER BY 1, 2",
            [t[1] for t in _mig().EXPECTED_OBJECTS if t[0] == "trigger"],
        )
    ]


@pytest.mark.parametrize("cach", list(CACH_VANG))
@pytest.mark.parametrize("bang", BANG_NEN)
@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
async def test_thieu_bang_nen_that_thi_dung_du_co_bang_tam_trung_ten(csdl_truoc_s1, ham, bang, cach):
    """Trước đây: khoá và gắn trigger vào bảng tạm rồi báo cài xong, bảng thật không có hàng rào nào. Mất chính bảng lần xét ⇒ không còn
    lược đồ nào để ghim ⇒ báo thiếu cả năm bảng."""
    ten = csdl_truoc_s1
    assert set(BANG_NEN) == set(_mig().BASE_TABLES)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        if ham == "_downgrade_sql":
            await k.execute(_mig()._upgrade_sql())
        await k.execute('CREATE TEMP TABLE "%s" (LIKE public."%s" INCLUDING ALL)' % (bang, bang))
        await k.execute(CACH_VANG[cach] % bang)
        assert await k.fetchval(
            "SELECT relpersistence::text FROM pg_class WHERE oid = to_regclass($1)", '"%s"' % bang
        ) == "t"  # tiền đề: tên trần đang trỏ vào bảng tạm
        truoc = await _luoc_do(k), await _trigger_s1(k)
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(getattr(_mig(), ham)())
        assert e.value.sqlstate == "QLC34"
        assert e.value.detail == (", ".join(sorted(BANG_NEN)) if bang == "admission_review_session" else bang)
        assert (await _luoc_do(k), await _trigger_s1(k)) == truoc
    finally:
        await k.close()


async def _cho_bi_chan(k, pid: int) -> None:
    """Chờ tới khi phiên ``pid`` đang đợi một khoá (hỏi CSDL từ phiên khác)."""
    for _ in range(160):
        if await k.fetchval("SELECT cardinality(pg_blocking_pids($1)) > 0", pid):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("phép đo không hợp lệ: khối migration không dừng ở chỗ hẹn")


@pytest.mark.parametrize("ham, so_dong", [("_upgrade_sql", 6), ("_downgrade_sql", 0)])
async def test_phien_khac_khong_doi_duoc_bang_nen_khi_khoi_dang_chay(csdl_truoc_s1, ham, so_dong):
    """Codex lần 7 Z3: kiểm bảng nền xong mà không khoá thì phiên khác vẫn dời được bảng quyền; sáu dòng quyền khi ấy chèn / xoá trên bảng
    TẠM trùng tên và khối báo xong. Khối dừng ở câu ``CREATE`` / ``DROP TRIGGER`` đầu tiên (sau mọi lần kiểm, trước câu quyền)."""
    ten = csdl_truoc_s1
    k, giu, pha = [await asyncpg.connect(_url(ten, "postgresql")) for _ in range(3)]
    try:
        if ham == "_downgrade_sql":
            await k.execute(_mig()._upgrade_sql())
        await giu.execute(
            "CREATE SCHEMA noi_khac; "
            "CREATE FUNCTION public.dung_lai() RETURNS event_trigger AS $$ BEGIN PERFORM pg_catalog.pg_advisory_xact_lock(7); END $$ "
            "LANGUAGE plpgsql; "
            "CREATE EVENT TRIGGER dung_lai ON ddl_command_start WHEN TAG IN ('CREATE TRIGGER', 'DROP TRIGGER') "
            "EXECUTE FUNCTION public.dung_lai(); "
            "SELECT pg_advisory_lock(7)"
        )
        await k.execute("CREATE TEMP TABLE casbin_rule (LIKE public.casbin_rule INCLUDING ALL)")
        chay = asyncio.create_task(k.execute(getattr(_mig(), ham)()))
        await _cho_bi_chan(giu, k.get_server_pid())
        await pha.execute("SET lock_timeout = '300ms'")
        doi_duoc = []
        for bang in BANG_NEN:
            try:
                await pha.execute('ALTER TABLE public."%s" SET SCHEMA noi_khac' % bang)
                doi_duoc.append(bang)
            except asyncpg.LockNotAvailableError:
                pass
        await giu.execute("SELECT pg_advisory_unlock(7)")
        await chay
        that = await giu.fetchval(
            "SELECT oid::regclass::text FROM pg_class WHERE relname = 'casbin_rule' AND relpersistence = 'p'"
        )
        dong = await giu.fetchval("SELECT count(*) FROM %s WHERE template_id = $1" % that, _mig().CASBIN_TEMPLATE_ID)
        assert (doi_duoc, dong) == ([], so_dong)
    finally:
        for c in (giu, pha, k):
            await c.close()


async def test_bang_quyen_bi_doi_trong_luc_cho_khoa_thi_dung_khong_doi_gi(csdl_truoc_s1):
    """Bảng còn đủ ở lần kiểm đầu, bị dời trong lúc khối chờ khoá bảng đứng trước nó ⇒ câu khoá không được giữ nhầm bảng tạm rồi đi tiếp."""
    ten = csdl_truoc_s1
    k, giu, pha = [await asyncpg.connect(_url(ten, "postgresql")) for _ in range(3)]
    try:
        await k.execute("CREATE TEMP TABLE casbin_rule (LIKE public.casbin_rule INCLUDING ALL)")
        truoc = await _luoc_do(pha), await _trigger_s1(pha)
        async with giu.transaction():
            await giu.execute('LOCK TABLE public."user" IN ROW EXCLUSIVE MODE')
            chay = asyncio.create_task(k.execute(_mig()._upgrade_sql()))
            await _cho_bi_chan(pha, k.get_server_pid())
            await pha.execute(CACH_VANG["doi_luoc_do"] % "casbin_rule")
        with pytest.raises(asyncpg.UndefinedTableError):
            await chay
        assert (await _luoc_do(pha), await _trigger_s1(pha)) == truoc
        assert await k.fetchval("SELECT count(*) FROM pg_temp.casbin_rule") == 0
    finally:
        for c in (giu, pha, k):
            await c.close()


#: Dựng bảng trùng tên, đủ cột, ở ``pg_catalog`` — lược đồ PostgreSQL luôn tra TRƯỚC đường tìm (Codex lần 8 T1).
BANG_CHE = 'SET allow_system_table_mods = on; CREATE TABLE pg_catalog."%s" (LIKE public."%s" INCLUDING ALL)'


async def _o_dau(k, ten_tran: str) -> str:
    return await k.fetchval("SELECT relnamespace::regnamespace::text FROM pg_class WHERE oid = to_regclass($1)", '"%s"' % ten_tran)


@pytest.mark.parametrize("bang", BANG_NEN)
@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
async def test_bang_trung_ten_o_pg_catalog_che_bang_nen_thi_dung_khong_doi_gi(csdl_truoc_s1, ham, bang):
    """Bảng thật vẫn đủ và bị khoá đúng, nhưng tên trần ra bảng kia: trước đây sáu dòng quyền chèn, đếm (hoặc xoá) trên bảng kia rồi khối
    báo xong."""
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        if ham == "_downgrade_sql":
            await k.execute(_mig()._upgrade_sql())
        truoc = await _luoc_do(k), await _trigger_s1(k), await _casbin(k)
        await k.execute(BANG_CHE % (bang, bang))
        assert await _o_dau(k, bang) == "pg_catalog"  # tiền đề
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(getattr(_mig(), ham)())
        assert (e.value.sqlstate, e.value.detail) == ("QLC34", bang)
        await k.execute('DROP TABLE pg_catalog."%s"' % bang)
        assert (await _luoc_do(k), await _trigger_s1(k), await _casbin(k)) == truoc
    finally:
        await k.close()


async def _chay_va_chen_ngang(ten, khoi: str, chen_ngang: str):
    """Chạy câu ``DO`` ``khoi`` (của S1 hoặc của migration nối sau cùng khuôn), dừng nó ở câu ``CREATE`` / ``DROP TRIGGER`` đầu tiên (sau hai
    lần kiểm bảng nền, trước câu quyền), cho phiên khác chạy ``chen_ngang`` rồi thả ra. Trả lỗi của khối, ``'DO'`` nếu nó báo xong."""
    k, giu, pha = [await asyncpg.connect(_url(ten, "postgresql")) for _ in range(3)]
    try:
        await giu.execute(
            "CREATE FUNCTION public.dung_lai() RETURNS event_trigger AS $$ BEGIN "
            "IF current_setting('thu.dung_lai', true) = '1' THEN PERFORM pg_catalog.pg_advisory_xact_lock(7); END IF; END $$ LANGUAGE plpgsql; "
            "CREATE EVENT TRIGGER dung_lai ON ddl_command_start WHEN TAG IN ('CREATE TRIGGER', 'DROP TRIGGER') "
            "EXECUTE FUNCTION public.dung_lai(); "
            "SELECT pg_advisory_lock(7)"
        )
        await k.execute("SET thu.dung_lai = '1'")
        chay = asyncio.create_task(k.execute(khoi))
        await _cho_bi_chan(giu, k.get_server_pid())
        await pha.execute("SET lock_timeout = '5s'")
        await pha.execute(chen_ngang)
        await giu.execute("SELECT pg_advisory_unlock(7)")
        return (await asyncio.gather(chay, return_exceptions=True))[0]
    finally:
        await giu.execute("DROP EVENT TRIGGER IF EXISTS dung_lai")
        for c in (giu, pha, k):
            await c.close()


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
async def test_bang_quyen_trung_ten_dung_len_giua_chung_thi_rollback_tron(csdl_truoc_s1, ham):
    """Khoá bảng thật không cản được phiên khác DỰNG bảng trùng tên ở ``pg_catalog`` sau hai lần kiểm đầu ⇒ phải hỏi lại trước khi xong."""
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        if ham == "_downgrade_sql":
            await k.execute(_mig()._upgrade_sql())
        truoc = await _luoc_do(k), await _trigger_s1(k), await _casbin(k)
        loi = await _chay_va_chen_ngang(ten, getattr(_mig(), ham)(), BANG_CHE % ("casbin_rule", "casbin_rule"))
        assert await _o_dau(k, "casbin_rule") == "pg_catalog"  # tiền đề: phiên kia dựng được thật
        assert (getattr(loi, "sqlstate", loi), getattr(loi, "detail", None)) == ("QLC34", "casbin_rule")
        await k.execute("SET allow_system_table_mods = on; DROP TABLE pg_catalog.casbin_rule")
        assert (await _luoc_do(k), await _trigger_s1(k), await _casbin(k)) == truoc
    finally:
        await k.close()


def _sang_pg_catalog(cau: str) -> str:
    """Câu ``CREATE FUNCTION`` của migration, dựng bản sao cùng thân ở ``pg_catalog``."""
    assert cau.count("CREATE OR REPLACE FUNCTION admission_") == 1
    return cau.replace("CREATE OR REPLACE FUNCTION admission_", "CREATE FUNCTION pg_catalog.admission_")


@pytest.mark.parametrize("ham_s1", HAM)
async def test_ham_trung_ten_trung_than_dung_len_giua_luc_cai_khong_duoc_nhan_la_ham_cua_s1(csdl_truoc_s1, ham_s1):
    """Phiên khác dựng hàm ấy ở ``pg_catalog`` sau khi khối tạo hàm, trước khi khối tạo trigger ⇒ trigger của S1 gọi hàm kia. Phép so mà tra
    bằng tên trần thì cũng ra đúng hàm kia, trùng thân, nên báo khớp và cài xong."""
    ten, mig = csdl_truoc_s1, _mig()
    (cau,) = [s for s in mig.STATEMENTS if "FUNCTION %s()\nRETURNS TRIGGER" % ham_s1 in s]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        truoc = await _luoc_do(k), await _trigger_s1(k)
        loi = await _chay_va_chen_ngang(ten, mig._upgrade_sql(), _sang_pg_catalog(cau))
        assert (getattr(loi, "sqlstate", loi), getattr(loi, "detail", None)) == ("QLC35", "function %s(): khác định nghĩa" % ham_s1)
        await k.execute("DROP FUNCTION pg_catalog.%s()" % ham_s1)
        assert (await _luoc_do(k), await _trigger_s1(k)) == truoc
    finally:
        await k.close()


async def test_ha_cap_go_nham_ban_sao_o_pg_catalog_thi_rollback_tron(csdl_truoc_s1):
    """Hậu điều kiện của hạ cấp: phiên khác dựng trọn bản sao phần S1 (bảng, trigger, ba hàm) ở ``pg_catalog`` lúc khối đang chạy ⇒ các câu
    gỡ trúng bản sao mà vẫn "thành công", bảng danh sách thật còn nguyên."""
    ten, mig = csdl_truoc_s1, _mig()
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(mig._upgrade_sql())
        # Mẫu để chép dựng TRƯỚC: lúc chen ngang thì khối đang giữ khoá độc quyền trên bảng danh sách thật.
        await k.execute("CREATE SCHEMA noi_khac; CREATE TABLE noi_khac.%s (LIKE public.%s INCLUDING ALL)" % (BANG, BANG))
        truoc = await _luoc_do(k), await _trigger_s1(k), await _casbin(k)
        ham = ";".join(_sang_pg_catalog(s) for s in (mig.SQL_FN_MEMBER_GUARD, mig.SQL_FN_SESSION_SCOPE_GUARD, mig.SQL_FN_RUN_SCOPE_GUARD))
        bang = (BANG_CHE % (BANG, BANG)).replace("LIKE public.", "LIKE noi_khac.")
        ban_sao = ";".join((bang, ham, mig.SQL_TRIGGERS[0]))
        # Trigger thứ nhất viết tên trần: sau hai câu trên, cả bảng lẫn hàm của nó đều ra bản ở ``pg_catalog``.
        loi = await _chay_va_chen_ngang(ten, mig._downgrade_sql(), ban_sao)
        assert getattr(loi, "sqlstate", loi) == "QLC35" and "table %s" % BANG in loi.detail.split("; ")
        assert await _o_dau(k, BANG) == "pg_catalog"  # khối rollback trọn nên bản sao vẫn còn
        await k.execute("SET allow_system_table_mods = on; DROP TABLE pg_catalog.%s" % BANG)
        await k.execute(";".join("DROP FUNCTION pg_catalog.%s()" % h for h in HAM))
        assert (await _luoc_do(k), await _trigger_s1(k), await _casbin(k)) == truoc
    finally:
        await k.close()


@pytest.mark.parametrize("ham_s1", HAM)
async def test_ha_cap_con_sot_mot_ham_ma_ham_ay_bi_che_thi_dung_khong_go_quyen(csdl_truoc_s1, ham_s1):
    """Codex lần 9 U1: phần S1 đã bị gỡ tay chỉ còn một hàm, và ``pg_catalog`` có hàm trùng tên ⇒ trước đây đếm ra 0 đối tượng, khối xoá sáu
    dòng quyền rồi báo đã gỡ, hàm thật còn nguyên."""
    ten, mig = csdl_truoc_s1, _mig()
    (cau,) = [s for s in mig.STATEMENTS if "FUNCTION %s()\nRETURNS TRIGGER" % ham_s1 in s]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(mig._upgrade_sql())
        await k.execute(";".join(s for s in mig.DROP_STATEMENTS if s != "DROP FUNCTION %s()" % ham_s1))
        await k.execute(_sang_pg_catalog(cau))
        assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE proname = $1", ham_s1) == 2  # tiền đề
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(mig._downgrade_sql())
        assert e.value.sqlstate == "QLC33" and "function %s(): khác định nghĩa" % ham_s1 in e.value.detail
        assert await _casbin(k) == set(mig.CASBIN_POLICIES)
    finally:
        await k.close()


async def test_ha_cap_con_sot_day_so_da_tach_khoi_bang_thi_dung(csdl_truoc_s1):
    """Dãy số không còn thuộc cột ``id`` thì gỡ bảng không kéo nó đi: phần S1 gỡ tay còn sót đúng nó cũng không được coi là đã gỡ sạch."""
    ten, mig = csdl_truoc_s1, _mig()
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(mig._upgrade_sql())
        await k.execute(LAM_HONG["day_so_khong_con_thuoc_cot"][0])
        await k.execute(";".join(mig.DROP_STATEMENTS))
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(mig._downgrade_sql())
        assert e.value.sqlstate == "QLC33" and "sequence %s_id_seq: khác định nghĩa" % BANG in e.value.detail
        assert await _casbin(k) == set(mig.CASBIN_POLICIES)
    finally:
        await k.close()


#: Thứ trùng tên với bảng / dãy số MỚI của S1 ở ``pg_catalog``, dựng khi S1 đã cài. Mặc định trỏ sang dãy số kia in ra y hệt mặc định đúng.
CHE_TEN_MOI = {
    BANG: BANG_CHE % (BANG, BANG),
    BANG + "_id_seq": "SET allow_system_table_mods = on; CREATE SEQUENCE pg_catalog.%s_id_seq; "
    "ALTER TABLE public.%s ALTER COLUMN id SET DEFAULT nextval('pg_catalog.%s_id_seq')" % (BANG, BANG, BANG),
}


@pytest.mark.parametrize("che", list(CHE_TEN_MOI))
@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
async def test_ten_moi_cua_s1_co_ban_trung_o_pg_catalog_thi_dung_khong_doi_gi(csdl_truoc_s1, ham, che):
    ten, mig = csdl_truoc_s1, _mig()
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(mig._upgrade_sql())
        await k.execute(CHE_TEN_MOI[che])
        truoc = await _luoc_do(k), await _trigger_s1(k), await _casbin(k)
        with pytest.raises(asyncpg.PostgresError) as e:
            await k.execute(getattr(mig, ham)())
        assert (e.value.sqlstate, e.value.detail) == ("QLC34", "pg_catalog." + che)
        assert (await _luoc_do(k), await _trigger_s1(k), await _casbin(k)) == truoc
    finally:
        await k.close()


@pytest.mark.parametrize("huong", ["upgrade", "downgrade"])
async def test_thieu_bang_nen_thi_alembic_noi_ten_bang_thieu(csdl_truoc_s1, huong):
    ten = csdl_truoc_s1
    if huong == "downgrade":
        await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(CACH_VANG["doi_luoc_do"] % "admission_review_run")
        dau, dich = (TRUOC, SAU) if huong == "upgrade" else (SAU, TRUOC)
        rc, out = await _alembic(ten, huong, dich)
        assert rc != 0 and "S1ListBaseMissing" in out and "Tên: admission_review_run." in out, out[-3000:]
        assert await _phien_ban(k) == dau
    finally:
        await k.close()


async def test_vua_cai_ma_hang_rao_khong_co_hieu_luc_thi_rollback_tron(csdl_truoc_s1):
    """Hậu điều kiện của lần cài ĐẦU: một event trigger tắt trigger ngay khi nó được tạo ⇒ mọi câu trong khối đều "thành công" mà hàng rào
    không chạy. Trước đây khối này báo cài xong."""
    ten = csdl_truoc_s1
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(
            "CREATE FUNCTION tat_hang_rao() RETURNS event_trigger AS $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_admission_review_run_scope_guard' AND tgenabled = 'O') THEN "
            "ALTER TABLE admission_review_run DISABLE TRIGGER trg_admission_review_run_scope_guard; END IF; END $$ LANGUAGE plpgsql; "
            "CREATE EVENT TRIGGER tat_hang_rao ON ddl_command_end WHEN TAG IN ('CREATE TRIGGER') EXECUTE FUNCTION tat_hang_rao()"
        )
        truoc = await _luoc_do(k)
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc != 0 and "S1ListInstallMismatch" in out, out[-3000:]
        assert "Lệch lúc kiểm, trước khi hoàn tác: trigger trg_admission_review_run_scope_guard: khác định nghĩa." in out, out[-3000:]
        assert await _phien_ban(k) == TRUOC and await _luoc_do(k) == truoc and await _casbin(k) == set()
    finally:
        await k.close()


#: Ca phá thẳng danh mục hệ thống mà :func:`_luoc_do` không nhìn thấy ⇒ tiền đề kiểm bằng số dòng đã sửa.
PHA_DANH_MUC = {"chi_muc_hong": 1, "khoa_ngoai_bi_tat": 4}


@pytest.mark.parametrize("ca", list(LAM_HONG))
@pytest.mark.parametrize("huong", ["upgrade", "downgrade"])
async def test_luoc_do_do_dang_thi_dung_khong_doi_gi(csdl_truoc_s1, ca, huong):
    """Thiếu ĐÚNG một đối tượng, hoặc (Codex lần 2 R4, lần 3 V3) đối tượng còn TÊN mà định nghĩa đã khác / không còn hiệu lực — đếm theo tên
    thì vẫn "đủ" và nâng cấp bỏ qua phần cài trong khi hàng rào đã mất. Câu lỗi nêu đúng MỘT cái lệch."""
    ten, (lam_hong, neu) = csdl_truoc_s1, LAM_HONG[ca]
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        goc = await _luoc_do(k)
        xong = await k.execute(lam_hong)
        if ca in PHA_DANH_MUC:
            assert xong == "UPDATE %d" % PHA_DANH_MUC[ca]  # tiền đề: đã phá thật
        else:
            assert await _luoc_do(k) != goc  # tiền đề: đã phá thật
        dau, dich = (TRUOC, SAU) if huong == "upgrade" else (SAU, TRUOC)
        await _dat_phien_ban(k, dau)
        truoc = await _luoc_do(k)
        rc, out = await _alembic(ten, huong, dich)
        assert rc != 0 and "S1ListHalfInstalled" in out and "Lệch: %s." % neu in out, out[-3000:]
        assert await _phien_ban(k) == dau and await _luoc_do(k) == truoc
    finally:
        await k.close()


async def test_chay_lai_ha_cap_khi_da_go_ma_chua_ghi_phien_ban(csdl_truoc_s1):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
        await _dat_phien_ban(k, SAU)
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC and await _ba_cot(k) == set()
    finally:
        await k.close()


async def test_ha_cap_con_lan_xet_theo_danh_sach_thi_dung_khong_xoa_gi(csdl_truoc_s1):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        u, dot = await _nen(k)
        await _lan_xet_danh_sach(k, u, dot, 1)
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc != 0 and "S1ListDataPresent" in out, out[-3000:]
        assert await _phien_ban(k) == SAU
        assert await _ba_cot(k) == BA_COT and await k.fetchval("SELECT to_regclass($1)", BANG) is not None
        assert await _casbin(k) == set(_mig().CASBIN_POLICIES)  # dừng ⇒ Casbin cũng còn nguyên
    finally:
        await k.close()


@pytest.mark.parametrize("gia_tri", ["true", "0", ""])
async def test_co_ha_cap_khac_chu_1_van_dung(csdl_truoc_s1, gia_tri):
    """Cờ CHO PHÉP chỉ nhận ĐÚNG chữ ``1`` (fail-closed)."""
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        u, dot = await _nen(k)
        await _lan_xet_danh_sach(k, u, dot, 1)
        rc, out = await _alembic(ten, "downgrade", TRUOC, co=gia_tri)
        assert rc != 0 and "S1ListDataPresent" in out, out[-3000:]
        assert await k.fetchval("SELECT count(*) FROM admission_review_session WHERE scope_kind = 'list'") == 1
    finally:
        await k.close()


async def test_ha_cap_co_co_cho_phep_thi_go_phan_s1(csdl_truoc_s1):
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        u, dot = await _nen(k)
        await _lan_xet_danh_sach(k, u, dot, 1)
        rc, out = await _alembic(ten, "downgrade", TRUOC, co="1")
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        assert await _ba_cot(k) == set() and await k.fetchval("SELECT to_regclass($1)", BANG) is None
    finally:
        await k.close()


async def test_chi_con_lan_xet_toan_nam_thi_ha_duoc_va_nang_lai_duoc(csdl_truoc_s1):
    """Lần xét ``year`` không phải dữ liệu của S1 ⇒ không cản hạ cấp, và còn nguyên sau khi hạ."""
    ten = csdl_truoc_s1
    await _nang(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        u, dot = await _nen(k)
        sid = await _lan_xet_cu(k, u, dot, 1)
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
        assert await k.fetchval("SELECT count(*) FROM admission_review_session WHERE id = $1", sid) == 1
        assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE proname = ANY($1)", HAM) == 0
        assert await _casbin(k) == set()
        await _nang(ten)
        assert await _phien_ban(k) == SAU
        assert await _ba_cot(k) == BA_COT and await _casbin(k) == set(_mig().CASBIN_POLICIES)
    finally:
        await k.close()
