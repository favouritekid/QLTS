# -*- coding: utf-8 -*-
"""Công cụ ghép tên trường THCS — migration ``thcsmap20261122`` (bảng ghép) trên PostgreSQL THẬT (CSDL dùng một lần),
qua ĐÚNG ``alembic`` (tiến trình con). Khuôn + helper: ``test_gd2a_migration.py``.

Sau nâng cấp: lược đồ bảng ghép == CSDL dựng thẳng từ model. Hạ cấp FAIL-CLOSED: còn dòng ghép ⇒ dừng, không xoá gì;
cờ CHO PHÉP ``THCS_MAPPING_DOWNGRADE_DROP_DATA_ENABLED=1`` mới xoá.
"""
import asyncio
import os
import sys

import asyncpg
import pytest
import pytest_asyncio

from tests.integration.test_gd2a_migration import (
    GO_CRG_REVOKE,
    GO_EMAIL_FOLD,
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

TRUOC = "thcsnb20261122"
SAU = "thcsmap20261122"
CO = "THCS_MAPPING_DOWNGRADE_DROP_DATA_ENABLED"
BANG = "thcs_school_name_mapping"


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


async def _luoc_do(k):
    cot = await k.fetch(
        "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1 ORDER BY 1",
        BANG,
    )
    rb = await k.fetch(
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid::regclass::text = $1 ORDER BY 1",
        BANG,
    )
    cm = await k.fetch("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = $1 ORDER BY 1", BANG)
    return [tuple(r) for r in cot], [tuple(r) for r in rb], [tuple(r) for r in cm]


@pytest_asyncio.fixture
async def csdl_truoc_map():
    """CSDL ở phiên bản ``thcsnb20261122``: lược đồ model hiện tại trừ phần nối sau (S1 ``s1list20261223``, R39
    ``emailfold20261128``, E6 ``crgrevoke20261126``) rồi bảng ghép."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1, *GO_EMAIL_FOLD, *GO_CRG_REVOKE):
                await k.execute(s)
            await k.execute(f"DROP TABLE {BANG}")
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


async def _mot_dong_ghep(k):
    u = await k.fetchval(
        "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
        "VALUES ('thcsmap_mig', 'thcsmap_mig@example.com', 'x', 'admin', 0) RETURNING id"
    )
    s = await k.fetchval(
        "INSERT INTO vn_school (moet_school_code, moet_province_code, name, province, level, commune_code) "
        "VALUES ('NB000001', '048', 'THCS mig', 'P', 'THCS', '99001') RETURNING id"
    )
    await k.execute(
        f"INSERT INTO {BANG} (normalized_name, school_id, mapped_by_user_id) VALUES ('lê lợi', $1, $2)", s, u
    )


async def test_nang_cap_luoc_do_khop_model_va_rang_buoc_song(csdl_truoc_map):
    ten = csdl_truoc_map
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        assert await _phien_ban(k) == SAU
        await _mot_dong_ghep(k)
        with pytest.raises(asyncpg.PostgresError) as e:  # một tên chỉ một trường
            await k.execute(
                f"INSERT INTO {BANG} (normalized_name, school_id, mapped_by_user_id) "
                f"SELECT normalized_name, school_id, mapped_by_user_id FROM {BANG}"
            )
        assert e.value.sqlstate == "23505"
        with pytest.raises(asyncpg.PostgresError) as e:  # tên rỗng
            await k.execute(
                f"INSERT INTO {BANG} (normalized_name, school_id, mapped_by_user_id) "
                f"SELECT '  ', school_id, mapped_by_user_id FROM {BANG}"
            )
        assert e.value.sqlstate == "23514"
        with pytest.raises(asyncpg.PostgresError) as e:  # trường đang được ghép không xoá cứng được
            await k.execute("DELETE FROM vn_school")
        assert e.value.sqlstate == "23503"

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
        for i, phan in enumerate(("cột", "ràng buộc", "chỉ mục")):
            assert that[i] == mau[i], phan
            assert that[i], phan
    finally:
        await k.close()


async def test_ha_cap_con_dong_ghep_thi_dung_khong_xoa_co_cho_phep_moi_xoa(csdl_truoc_map):
    ten = csdl_truoc_map
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await _mot_dong_ghep(k)
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc != 0
        assert "ThcsMappingDataPresent" in out, out[-3000:]
        assert await _phien_ban(k) == SAU
        assert await k.fetchval(f"SELECT count(*) FROM {BANG}") == 1
        rc, out = await _alembic(ten, "downgrade", TRUOC, cho_phep_xoa=True)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        assert await k.fetchval("SELECT to_regclass($1)", BANG) is None
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == SAU
    finally:
        await k.close()


# ---------- bảng CÙNG TÊN đã có: so định nghĩa, lệch ⇒ dừng (rà 23-11 F3) ----------


def _mig_map():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        SAU, GOC / "alembic" / "versions" / "thcsmap20261122_thcs_school_name_mapping.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cau_tao_dung() -> list[str]:
    mig = _mig_map()
    return [mig.CREATE_TABLE, *mig.CREATE_INDEXES]


async def test_bang_da_co_dung_dinh_nghia_thi_nang_cap_qua(csdl_truoc_map):
    """Đối chứng (CLAUDE.md chung §3): bảng dựng ĐÚNG câu của migration ⇒ nhánh "đã có" KHỚP, nâng qua."""
    ten = csdl_truoc_map
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for cau in _cau_tao_dung():
            await k.execute(cau)
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == SAU
    finally:
        await k.close()


@pytest.mark.parametrize(
    "vi_tri,thay_tu,thay_bang",
    [
        # Mỗi biến thể lệch ĐÚNG MỘT chỗ (bảng / cột / ràng buộc / khoá ngoại / chỉ mục), kiểu tinh vi nhất.
        (0, "normalized_name VARCHAR(255) NOT NULL", "normalized_name VARCHAR(200) NOT NULL"),
        (0, "CHECK (length(btrim(normalized_name)) > 0)", "CHECK (length(normalized_name) > 0)"),
        (0, "REFERENCES vn_school (id) ON DELETE RESTRICT", "REFERENCES vn_school (id) ON DELETE CASCADE"),
        (2, "ON thcs_school_name_mapping (school_id)", "ON thcs_school_name_mapping (school_id, mapped_at)"),
        # Rà Codex 23-11 F'1 — các ca bản trước cho "khớp":
        # collation khác (UNIQUE / chỉ mục vẫn in y hệt; chỉ chữ ký cột thấy được);
        (0, "normalized_name VARCHAR(255) NOT NULL", 'normalized_name VARCHAR(255) COLLATE "C" NOT NULL'),
        # bảng UNLOGGED (mất dữ liệu khi máy chủ sập; cột / ràng buộc / chỉ mục y hệt);
        (0, "CREATE TABLE thcs_school_name_mapping (", "CREATE UNLOGGED TABLE thcs_school_name_mapping ("),
        # khoá ngoại trì hoãn: đúng ca Codex nêu, và ca tinh vi hơn — DEFERRABLE nhưng INITIALLY IMMEDIATE (mặc định
        # vẫn kiểm ngay, chỉ ``SET CONSTRAINTS … DEFERRED`` mới dời) ⇒ chỉ phép so ``condeferrable`` bắt được.
        (
            0,
            "REFERENCES vn_school (id) ON DELETE RESTRICT",
            "REFERENCES vn_school (id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED",
        ),
        (
            0,
            'REFERENCES "user" (id) ON DELETE RESTRICT',
            'REFERENCES "user" (id) ON DELETE RESTRICT DEFERRABLE INITIALLY IMMEDIATE',
        ),
        # hai thuộc tính đã so từ bản trước nhưng chưa có ca nào canh.
        (
            0,
            "REFERENCES vn_school (id) ON DELETE RESTRICT",
            "REFERENCES vn_school (id) ON DELETE RESTRICT ON UPDATE CASCADE",
        ),
        (0, 'REFERENCES "user" (id) ON DELETE RESTRICT', 'REFERENCES "user" (id) MATCH FULL ON DELETE RESTRICT'),
    ],
    ids=[
        "cot_do_dai",
        "check_bo_btrim",
        "khoa_ngoai_cascade",
        "chi_muc_them_cot",
        "cot_collation_c",
        "bang_unlogged",
        "khoa_ngoai_tri_hoan",
        "khoa_ngoai_co_the_tri_hoan",
        "khoa_ngoai_on_update_cascade",
        "khoa_ngoai_match_full",
    ],
)
async def test_bang_da_co_lech_dinh_nghia_thi_dung_khong_ghi_head(csdl_truoc_map, vi_tri, thay_tu, thay_bang):
    ten = csdl_truoc_map
    cau = _cau_tao_dung()
    assert thay_tu in cau[vi_tri]  # tiền đề: biến thể thật sự đổi câu
    cau[vi_tri] = cau[vi_tri].replace(thay_tu, thay_bang, 1)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for c in cau:
            await k.execute(c)
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc != 0
        assert "ExistingTableMismatch" in out and "QLT05" in out, out[-3000:]
        assert await _phien_ban(k) == TRUOC
    finally:
        await k.close()


# ---------- mặc định ``nextval`` của cột ``id``: so ĐÍCH DANH sequence (rà Codex 23-11 F'1) ----------

_SEQ = "thcs_school_name_mapping_id_seq"  # tên PostgreSQL đặt cho BIGSERIAL của bảng thật
_THAM_SO_SEQ = (
    "(SELECT row(seqtypid, seqstart, seqincrement, seqmin, seqmax, seqcache, seqcycle) FROM pg_sequence "
    "WHERE seqrelid = '%s'::regclass)"
)
_THUOC_COT_ID = (
    "EXISTS (SELECT 1 FROM pg_depend WHERE classid = 'pg_class'::regclass AND objid = '%s'::regclass "
    "AND refclassid = 'pg_class'::regclass AND refobjid = 'thcs_school_name_mapping'::regclass AND deptype = 'a' "
    "AND refobjsubid = (SELECT attnum FROM pg_attribute "
    "WHERE attrelid = 'thcs_school_name_mapping'::regclass AND attname = 'id'))"
)
_MAC_DINH_ID = (
    "(SELECT pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d JOIN pg_attribute a "
    "ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
    "WHERE d.adrelid = 'thcs_school_name_mapping'::regclass AND a.attname = 'id')"
)


@pytest.mark.parametrize(
    "cau_sua,tien_de",
    [
        # Trỏ sang một sequence KHÁC mà cùng MỌI tham số và cũng THUỘC cột id ⇒ chữ "nextval" giống, tham số giống, sở
        # hữu giống — chỉ phép so ĐÍCH DANH (tên chuẩn + schema) bắt được. Biến thể tinh vi nhất của "trỏ nhầm".
        (
            (
                "CREATE SEQUENCE thcsmap_seq_khac AS bigint OWNED BY thcs_school_name_mapping.id",
                "ALTER TABLE thcs_school_name_mapping ALTER COLUMN id "
                "SET DEFAULT nextval('thcsmap_seq_khac'::regclass)",
            ),
            "SELECT %s = %s AND %s AND %s AND %s LIKE '%%thcsmap_seq_khac%%'"
            % (
                _THAM_SO_SEQ % "thcsmap_seq_khac",
                _THAM_SO_SEQ % _SEQ,
                _THUOC_COT_ID % "thcsmap_seq_khac",
                _THUOC_COT_ID % _SEQ,
                _MAC_DINH_ID,
            ),
        ),
        # Đúng sequence, đúng tên, đúng tham số — nhưng KHÔNG thuộc cột (DROP TABLE sẽ bỏ sót nó).
        (
            ("ALTER SEQUENCE %s OWNED BY NONE" % _SEQ,),
            "SELECT NOT %s AND %s LIKE '%%%s%%'" % (_THUOC_COT_ID % _SEQ, _MAC_DINH_ID, _SEQ),
        ),
        # Đúng sequence, đúng sở hữu — tham số khác (trần kiểu int trên cột bigint).
        (
            ("ALTER SEQUENCE %s MAXVALUE 2147483647" % _SEQ,),
            "SELECT %s AND (SELECT seqmax FROM pg_sequence WHERE seqrelid = '%s'::regclass) = 2147483647"
            % (_THUOC_COT_ID % _SEQ, _SEQ),
        ),
    ],
    ids=["tro_sequence_khac_cung_tham_so_cung_so_huu", "sequence_khong_thuoc_cot", "sequence_maxvalue_khac"],
)
async def test_bang_da_co_sequence_cua_cot_id_lech_thi_dung(csdl_truoc_map, cau_sua, tien_de):
    """Bản trước thu mọi mặc định ``nextval(...)`` về MỘT chữ ⇒ cả ba ca đều "khớp", nâng qua, ghi head. Ca đối
    chứng ``test_bang_da_co_dung_dinh_nghia_thi_nang_cap_qua`` + mọi test nâng ``create_all → head`` canh chiều ngược
    lại (phép so không được luôn lệch)."""
    ten = csdl_truoc_map
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for c in (*_cau_tao_dung(), *cau_sua):
            await k.execute(c)
        assert await k.fetchval(tien_de) is True  # tiền đề: biến thể lệch ĐÚNG chỗ định canh, không hơn
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc != 0
        assert "ExistingTableMismatch" in out and "QLT05" in out, out[-3000:]
        assert await _phien_ban(k) == TRUOC
    finally:
        await k.close()


# ═══════════════════ E6 (owner 26-11) — ``crgrevoke20261126``: lý do thu hồi quyền duyệt chéo ═══════════════════
# Đặt ở tệp này (đang thuộc một lát CI) vì cùng khuôn nâng / hạ qua ĐÚNG ``alembic`` và là revision nối ngay sau bảng ghép.
CRG_TRUOC = SAU
CRG = "crgrevoke20261126"
BANG_CRG = "document_cross_review_grant"


@pytest_asyncio.fixture
async def csdl_truoc_crg():
    """CSDL ở phiên bản ``thcsmap20261122``: lược đồ model hiện tại trừ phần nối sau (S1 ``s1list20261223``, R39
    ``emailfold20261128``) rồi ĐÚNG phần E6 (cột ``revoke_reason`` + CHECK)."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1, *GO_EMAIL_FOLD, *GO_CRG_REVOKE):
                await k.execute(s)
            await k.execute(
                "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            await k.execute("INSERT INTO alembic_version VALUES ($1)", CRG_TRUOC)
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


async def _luoc_do_crg(k):
    cot = await k.fetch(
        "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1 ORDER BY 1",
        BANG_CRG,
    )
    rb = await k.fetch(
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid::regclass::text = $1 ORDER BY 1",
        BANG_CRG,
    )
    return [tuple(r) for r in cot], [tuple(r) for r in rb]


async def _quyen_da_thu_hoi_truoc_e6(k) -> int:
    """Một quyền duyệt chéo ĐÃ thu hồi theo khuôn cũ (không cột lý do) — dữ liệu giả."""
    u = await k.fetchval(
        "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
        "VALUES ('crgrevoke_mig', 'crgrevoke_mig@example.com', 'x', 'officer', 0) RETURNING id"
    )
    o = await k.fetchval("INSERT INTO organization_unit (name, type) VALUES ('GIA-crg', 'x') RETURNING id")
    return await k.fetchval(
        f"INSERT INTO {BANG_CRG} (grantee_user_id, unit_id, allow_verify, allow_reject, granted_by_user_id, granted_at, "
        "expires_at, reason, revoked_at, revoked_by_user_id) "
        "VALUES ($1, $2, true, false, $1, now() - interval '1 day', now() + interval '1 day', 'GIA cấp', now(), $1) "
        "RETURNING id",
        u,
        o,
    )


async def test_e6_nang_cap_them_cot_ly_do_thu_hoi_khop_model_quyen_cu_de_trong(csdl_truoc_crg):
    """Nâng cấp: cột ``revoke_reason`` (text, cho NULL) + CHECK "có thì không rỗng" == CSDL dựng thẳng từ model; quyền thu hồi
    TRƯỚC E6 giữ ``revoke_reason`` NULL (không chép ngược — lý do cũ còn ở ``entity_audit_log``)."""
    ten = csdl_truoc_crg
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        g = await _quyen_da_thu_hoi_truoc_e6(k)
        rc, out = await _alembic(ten, "upgrade", CRG)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == CRG
        assert await k.fetchval(f"SELECT revoke_reason FROM {BANG_CRG} WHERE id = $1", g) is None
        with pytest.raises(asyncpg.PostgresError) as e:  # lý do toàn khoảng trắng
            await k.execute(f"UPDATE {BANG_CRG} SET revoke_reason = '   ' WHERE id = $1", g)
        assert e.value.sqlstate == "23514"

        ten_mau = await _tao_db()
        try:
            await _create_all(ten_mau)
            km = await asyncpg.connect(_url(ten_mau, "postgresql"))
            try:
                mau = await _luoc_do_crg(km)
            finally:
                await km.close()
        finally:
            await _xoa_db(ten_mau)
        that = await _luoc_do_crg(k)
        assert ("revoke_reason", "text", "YES", None) in that[0], that[0]
        for i, phan in enumerate(("cột", "ràng buộc")):
            assert that[i] == mau[i], phan
    finally:
        await k.close()


async def test_e6_ha_cap_go_cot_giu_quyen_roi_nang_lai_duoc(csdl_truoc_crg):
    """Hạ cấp: gỡ cột + CHECK, dòng quyền còn nguyên; nâng lại được (đường tạo chạy lại)."""
    ten = csdl_truoc_crg
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        g = await _quyen_da_thu_hoi_truoc_e6(k)
        rc, out = await _alembic(ten, "upgrade", CRG)
        assert rc == 0, out[-3000:]
        await k.execute(f"UPDATE {BANG_CRG} SET revoke_reason = 'Tự thu hồi: tài khoản bị khoá' WHERE id = $1", g)
        rc, out = await _alembic(ten, "downgrade", CRG_TRUOC)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == CRG_TRUOC
        assert await k.fetchval(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = $1 AND column_name = 'revoke_reason'",
            BANG_CRG,
        ) == 0
        assert await k.fetchval(f"SELECT count(*) FROM {BANG_CRG} WHERE id = $1 AND revoked_at IS NOT NULL", g) == 1
        rc, out = await _alembic(ten, "upgrade", CRG)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == CRG
    finally:
        await k.close()


async def test_e6_cot_da_co_lech_kieu_thi_dung_khong_ghi_head(csdl_truoc_crg):
    """Đối chứng nhánh "đã có": cột CÙNG TÊN nhưng lệch kiểu (varchar thay text) ⇒ nâng cấp DỪNG (QLT06), phiên bản không đổi."""
    ten = csdl_truoc_crg
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(f"ALTER TABLE {BANG_CRG} ADD COLUMN revoke_reason varchar(500)")
        rc, out = await _alembic(ten, "upgrade", CRG)
        assert rc != 0
        assert "ExistingObjectMismatch" in out, out[-3000:]
        assert await _phien_ban(k) == CRG_TRUOC
    finally:
        await k.close()



# ═══════════════════ R39 (owner 28-11) — ``emailfold20261128``: chỉ mục duy nhất email đã gập hoa thường ASCII ═══════════════════
# Đặt ở tệp này (đang thuộc lát Tier 5n) như E6: cùng khuôn nâng / hạ qua ĐÚNG ``alembic``, revision nối ngay sau E6.
EMF_TRUOC = CRG
EMF = "emailfold20261128"
CM_EMF = "uq_user_email_ascii_fold"


@pytest_asyncio.fixture
async def csdl_truoc_emailfold():
    """CSDL ở phiên bản ``crgrevoke20261126``: lược đồ model hiện tại trừ phần nối sau (S1) rồi ĐÚNG chỉ mục R39."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1, *GO_EMAIL_FOLD):
                await k.execute(s)
            await k.execute(
                "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            await k.execute("INSERT INTO alembic_version VALUES ($1)", EMF_TRUOC)
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


async def _tai_khoan(k, ten: str, email: str) -> int:
    return await k.fetchval(
        "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
        "VALUES ($1, $2, 'x', 'user', 0) RETURNING id",
        ten,
        email,
    )


async def _dinh_nghia_cm_emf(k):
    """(duy nhất, hợp lệ, có vế WHERE, phần sau ``USING``) của chỉ mục R39 — ``None`` nếu không có."""
    r = await k.fetchrow(
        "SELECT i.indisunique, i.indisvalid, i.indpred IS NOT NULL AS co_where, "
        "regexp_replace(pg_get_indexdef(i.indexrelid), '^.*? USING ', '') AS sau_using "
        "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
        CM_EMF,
    )
    return tuple(r) if r is not None else None


async def test_r39_nang_cap_tao_chi_muc_khop_model(csdl_truoc_emailfold):
    """Đường TẠO: nâng cấp dựng ``uq_user_email_ascii_fold`` (duy nhất, hợp lệ, không vế WHERE) ĐÚNG như CSDL dựng thẳng từ
    model; tài khoản có sẵn (email khác nhau khi gập) giữ nguyên."""
    ten = csdl_truoc_emailfold
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await _tai_khoan(k, "emf_a", "Alice.EMF@example.com")
        await _tai_khoan(k, "emf_b", "bob.emf@example.com")
        assert await _dinh_nghia_cm_emf(k) is None, "tiền đề: CSDL trước nâng cấp chưa có chỉ mục"
        rc, out = await _alembic(ten, "upgrade", EMF)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == EMF
        that = await _dinh_nghia_cm_emf(k)

        ten_mau = await _tao_db()
        try:
            await _create_all(ten_mau)
            km = await asyncpg.connect(_url(ten_mau, "postgresql"))
            try:
                mau = await _dinh_nghia_cm_emf(km)
            finally:
                await km.close()
        finally:
            await _xoa_db(ten_mau)
        assert that is not None and that[:3] == (True, True, False), that
        assert that == mau, (that, mau)
        assert await k.fetchval('SELECT count(*) FROM "user" WHERE username LIKE $1', "emf_%") == 2
    finally:
        await k.close()


async def test_r39_sau_nang_cap_csdl_tu_choi_email_chi_khac_hoa_thuong(csdl_truoc_emailfold):
    """Sau nâng cấp, CSDL từ chối tài khoản thứ hai mang ``ALICE.EMF2@…`` khi đã có ``alice.emf2@…`` (``23505`` đúng tên chỉ mục)."""
    ten = csdl_truoc_emailfold
    rc, out = await _alembic(ten, "upgrade", EMF)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await _tai_khoan(k, "emf2_a", "alice.emf2@example.com")
        with pytest.raises(asyncpg.UniqueViolationError) as e:
            await _tai_khoan(k, "emf2_b", "ALICE.EMF2@example.com")
        assert e.value.constraint_name == CM_EMF, e.value.constraint_name
    finally:
        await k.close()


async def test_r39_co_email_trung_khi_gap_thi_dung_khong_tao_chi_muc(csdl_truoc_emailfold):
    """Fail-closed: hai tài khoản chỉ khác hoa thường ASCII có sẵn ⇒ nâng cấp DỪNG (``DuplicateFoldedEmails``, QLT08) kèm SỐ NHÓM
    (1), KHÔNG in địa chỉ nào; không chỉ mục, phiên bản không đổi, cả hai tài khoản còn nguyên."""
    ten = csdl_truoc_emailfold
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await _tai_khoan(k, "emf3_a", "carol.emf3@example.com")
        await _tai_khoan(k, "emf3_b", "Carol.EMF3@example.com")
        rc, out = await _alembic(ten, "upgrade", EMF)
        assert rc != 0
        assert "DuplicateFoldedEmails" in out and "QLT08" in out and ": 1 nhóm" in out, out[-3000:]
        assert "emf3@example.com" not in out.lower(), "câu báo không được chứa địa chỉ email"
        assert await _phien_ban(k) == EMF_TRUOC
        assert await _dinh_nghia_cm_emf(k) is None
        assert await k.fetchval('SELECT count(*) FROM "user" WHERE username LIKE $1', "emf3_%") == 2
    finally:
        await k.close()


async def test_r39_ha_cap_go_chi_muc_roi_nang_lai_duoc(csdl_truoc_emailfold):
    """Hạ cấp: gỡ chỉ mục, tài khoản còn nguyên; nâng lại được (đường tạo chạy lại)."""
    ten = csdl_truoc_emailfold
    rc, out = await _alembic(ten, "upgrade", EMF)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await _tai_khoan(k, "emf4_a", "dave.emf4@example.com")
        rc, out = await _alembic(ten, "downgrade", EMF_TRUOC)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == EMF_TRUOC
        assert await _dinh_nghia_cm_emf(k) is None
        assert await k.fetchval('SELECT count(*) FROM "user" WHERE username = $1', "emf4_a") == 1
        rc, out = await _alembic(ten, "upgrade", EMF)
        assert rc == 0, out[-3000:]
        assert (await _dinh_nghia_cm_emf(k))[:2] == (True, True)
    finally:
        await k.close()


async def test_r39_chi_muc_cung_ten_lech_bieu_thuc_thi_dung_khong_ghi_head(csdl_truoc_emailfold):
    """Đối chứng nhánh "đã có": chỉ mục CÙNG TÊN nhưng trên ``lower(email)`` (khác biểu thức) ⇒ nâng cấp DỪNG (QLT07), phiên bản
    không đổi."""
    ten = csdl_truoc_emailfold
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute(f'CREATE UNIQUE INDEX {CM_EMF} ON "user" (lower(email))')
        rc, out = await _alembic(ten, "upgrade", EMF)
        assert rc != 0
        assert "ExistingObjectMismatch" in out and "QLT07" in out, out[-3000:]
        assert await _phien_ban(k) == EMF_TRUOC
    finally:
        await k.close()
