# -*- coding: utf-8 -*-
"""Migration ``kpihist20261227`` trên PostgreSQL THẬT (CSDL dùng một lần), nâng và hạ qua ĐÚNG ``alembic`` (tiến trình con, nên đúng
``env.py`` AUTOCOMMIT). Khuôn: ``test_s1_migration.py``.

CSDL trước nâng cấp = ``create_all()`` của model hiện tại rồi gỡ phần nối sau (``GO_S2_LOCK``) và đúng phần của migration này
(``GO_KPIHIST``).
"""
import asyncio
import importlib.util
import os
import sys

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.models.base import Base
from tests.integration.test_gd2a_migration import GO_KPIHIST, GO_S2_LOCK, GOC, _create_all, _phien_ban, _tao_db, _url, _xoa_db

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TRUOC = "s1list20261223"
SAU = "kpihist20261227"
CO = "KPI_HISTORY_DOWNGRADE_DROP_DATA_ENABLED"
BA_BANG = ["kpi_history_control", "kpi_history_gap", "lead_officer_history"]
BO_GHI = "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'lead'::regclass AND NOT tgisinternal"


def _mig():
    spec = importlib.util.spec_from_file_location(
        "_kpihist_mig_tich_hop", GOC / "alembic" / "versions" / "kpihist20261227_lead_officer_history.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _alembic(ten_db, lenh, dich, co=None):
    """``co`` = giá trị cờ cho phép hạ cấp xoá dữ liệu; ``None`` = không đặt, kể cả khi môi trường của người chạy có đặt."""
    env = dict(os.environ, DATABASE_URL=_url(ten_db, "postgresql+asyncpg"), PYTHONDONTWRITEBYTECODE="1")
    env.pop(CO, None)
    if co is not None:
        env[CO] = co
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", lenh, dich, cwd=str(GOC), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(p.communicate(), 180)
    return p.returncode, out.decode("utf-8", "replace")


async def _nang(ten):
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]


async def _luoc_do(k):
    """Mọi thứ migration này tạo, đọc theo cách khác với phép so của chính migration."""
    cot = await k.fetch(
        "SELECT table_name, column_name, data_type, udt_name, character_maximum_length, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY($1) ORDER BY 1, 2",
        BA_BANG,
    )
    rb = await k.fetch(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid::regclass::text = ANY($1) ORDER BY 1, 2",
        BA_BANG,
    )
    cm = await k.fetch("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = ANY($1) ORDER BY 1", BA_BANG)
    tg = await k.fetch(
        "SELECT tgname, tgenabled::text, pg_get_triggerdef(oid) FROM pg_trigger "
        "WHERE tgrelid::regclass::text = ANY($1) AND NOT tgisinternal ORDER BY 1",
        [*BA_BANG, "lead"],
    )
    ham = await k.fetch("SELECT proname, prosrc, provolatile::text, prosecdef FROM pg_proc WHERE proname = 'lead_officer_history_write'")
    return {ten: [tuple(r) for r in ds] for ten, ds in (("cột", cot), ("ràng buộc", rb), ("chỉ mục", cm), ("trigger", tg), ("hàm", ham))}


async def _con_gi(k):
    """Số thứ của migration này còn trong CSDL."""
    bang = await k.fetchval("SELECT count(*) FROM pg_class WHERE relname = ANY($1)", [*BA_BANG, "lead_officer_history_id_seq"])
    ham = await k.fetchval("SELECT count(*) FROM pg_proc WHERE proname = 'lead_officer_history_write'")
    return bang, ham, await k.fetchval(BO_GHI)


@pytest_asyncio.fixture
async def csdl_truoc_so():
    """CSDL ở phiên bản ``s1list20261223``: lược đồ model hiện tại trừ phần nối sau và đúng phần của migration này."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST):
                await k.execute(s)
            await k.execute(
                "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            await k.execute("INSERT INTO alembic_version VALUES ($1)", TRUOC)
            assert await _con_gi(k) == (0, 0, 0), "tiền đề: đã gỡ thật"
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


@pytest_asyncio.fixture
async def k(csdl_truoc_so):
    ket_noi = await asyncpg.connect(_url(csdl_truoc_so, "postgresql"))
    try:
        yield ket_noi
    finally:
        await ket_noi.close()


async def _don_vi(k, ma="DV1"):
    return await k.fetchval(
        "INSERT INTO organization_unit (name, type) VALUES ($1, 'faculty') RETURNING id", ma
    )


async def _nguoi(k, ten):
    return await k.fetchval(
        "INSERT INTO \"user\" (username, email, password_hash, role, total_lead_score) "
        "VALUES ($1, $2, 'x', 'officer', 0) RETURNING id",
        ten, f"{ten}@example.com",
    )


async def _em(k, don_vi, nguoi=None, *, tao="2026-06-01 09:00+07", xoa=False, nguon="walk_in"):
    return await k.fetchval(
        "INSERT INTO lead (full_name, phone, source, status, assignment_status, lead_score, location_proximity, occupation_relevance, "
        "academic_performance, created_at, updated_at, deleted_at, version, consultation_count, cached_urgency_score, is_hot_lead, "
        "is_overdue, unit_id, assigned_officer_id) VALUES ('Em thử', '0900000000', $1, 'new', 'pending', 0, 0, 0, 0, "
        "$2::text::timestamptz, $2::text::timestamptz, CASE WHEN $3 THEN now() END, 1, 0, 50, false, false, $4, $5) RETURNING id",
        nguon, tao, xoa, don_vi, nguoi,
    )


async def _so(k):
    return [
        tuple(r)
        for r in await k.fetch(
            "SELECT lead_id, officer_id, unit_id, prev_officer_id, prev_unit_id, source, is_trusted FROM lead_officer_history ORDER BY id"
        )
    ]


async def test_nang_cap_luoc_do_khop_model(csdl_truoc_so, k):
    await _nang(csdl_truoc_so)
    assert await _phien_ban(k) == SAU
    ten_mau = await _tao_db()
    try:
        await _create_all(ten_mau)
        # Lần thứ hai trên cùng lược đồ, như một phiên pytest vẫn làm: trigger không được nhân đôi hay rơi về mức thường.
        may = create_async_engine(_url(ten_mau, "postgresql+asyncpg"), poolclass=NullPool)
        async with may.begin() as ket_noi:
            await ket_noi.run_sync(Base.metadata.create_all)
        await may.dispose()
        km = await asyncpg.connect(_url(ten_mau, "postgresql"))
        try:
            mau = await _luoc_do(km)
            assert await km.fetchval(BO_GHI) == 1
        finally:
            await km.close()
    finally:
        await _xoa_db(ten_mau)
    that = await _luoc_do(k)
    for phan in mau:
        assert that[phan] == mau[phan], phan
    assert len(that["trigger"]) == 1 and that["trigger"][0][:2] == ("trg_lead_officer_history", "A")


async def test_moc_t0_chup_moi_em_ke_ca_em_trong_nguoi_va_em_da_xoa(csdl_truoc_so, k):
    dv1, dv2, a = await _don_vi(k), await _don_vi(k, "DV2"), await _nguoi(k, "a")
    co_nguoi, trong_nguoi, da_xoa = await _em(k, dv1, a), await _em(k, dv2), await _em(k, dv1, a, xoa=True)
    await _nang(csdl_truoc_so)

    assert await _so(k) == [
        (co_nguoi, a, dv1, None, None, "snapshot", True),
        (trong_nguoi, None, dv2, None, None, "snapshot", True),
        (da_xoa, a, dv1, None, None, "snapshot", True),
    ]
    dk = await k.fetchrow("SELECT * FROM kpi_history_control")
    assert dk["t0"] == dk["last_ok_at"] == await k.fetchval("SELECT max(effective_at) FROM lead_officer_history")
    assert dk["history_loaded_at"] is None and dk["referrer_edit_until"] is None and dk["referrer_suspect_lead_ids"] == []
    assert dk["t0_lead_ids"] == [co_nguoi, trong_nguoi, da_xoa] and dk["appsheet_lot_lead_ids"] == []
    assert dk["trigger_mark"] == await k.fetchval(_mig().TRIGGER_MARK_SQL)
    assert dk["trigger_mark"].startswith("A|")


async def test_trigger_cua_migration_song_va_mot_hang_dieu_khien(csdl_truoc_so, k):
    dv, a, b = await _don_vi(k), await _nguoi(k, "a"), await _nguoi(k, "b")
    em = await _em(k, dv, a)
    await _nang(csdl_truoc_so)
    await k.execute("UPDATE lead SET assigned_officer_id = $1 WHERE id = $2", b, em)
    assert (await _so(k))[1:] == [(em, b, dv, a, dv, "trigger", True)]
    with pytest.raises(asyncpg.UniqueViolationError):
        await k.execute("INSERT INTO kpi_history_control SELECT * FROM kpi_history_control")


async def test_ha_cap_roi_nang_lai_khi_so_chua_co_dong_nao_do_trigger_ghi(csdl_truoc_so, k):
    dv = await _don_vi(k)
    await _em(k, dv)
    await _nang(csdl_truoc_so)
    t0 = await k.fetchval("SELECT t0 FROM kpi_history_control")
    rc, out = await _alembic(csdl_truoc_so, "downgrade", TRUOC)
    assert rc == 0, out[-3000:]
    assert await _con_gi(k) == (0, 0, 0) and await _phien_ban(k) == TRUOC
    await _em(k, dv)
    await _nang(csdl_truoc_so)
    assert len(await _so(k)) == 2 and await k.fetchval("SELECT t0 FROM kpi_history_control") > t0


@pytest.mark.parametrize("co, duoc", [(None, False), ("true", False), ("0", False), ("1", True)])
async def test_ha_cap_khi_so_da_co_dong_do_trigger_ghi(csdl_truoc_so, k, co, duoc):
    await _nang(csdl_truoc_so)
    await _em(k, await _don_vi(k))
    rc, out = await _alembic(csdl_truoc_so, "downgrade", TRUOC, co=co)
    if duoc:
        assert rc == 0 and await _con_gi(k) == (0, 0, 0), out[-3000:]
    else:
        assert rc != 0 and "KpiHistoryDataPresent" in out, out[-3000:]
        assert await _phien_ban(k) == SAU and len(await _so(k)) == 1


async def test_ha_cap_khong_nghe_gia_tri_dat_san_o_csdl(csdl_truoc_so, k):
    """Quyết định xoá chỉ lấy từ cờ của đúng lượt chạy: cấu hình đặt sẵn ở CSDL hay vai trò không được mở cửa thay."""
    await _nang(csdl_truoc_so)
    await _em(k, await _don_vi(k))
    await k.execute(f"ALTER DATABASE \"{csdl_truoc_so}\" SET kpi_history.allow_drop_data = '1'")
    rc, out = await _alembic(csdl_truoc_so, "downgrade", TRUOC)
    assert rc != 0 and "KpiHistoryDataPresent" in out, out[-3000:]
    assert await _phien_ban(k) == SAU and len(await _so(k)) == 1


async def test_hong_o_buoc_cuoi_khong_con_gi_do_dang_roi_chay_lai_duoc(csdl_truoc_so, k):
    """Bước cuối (ghi hàng điều khiển) đọc ``lead_claim.created_at``: đổi tên cột ấy thì mọi bước trước đã làm xong mới hỏng."""
    await _em(k, await _don_vi(k))
    await k.execute(_ctv(1, "0", "0"))
    await k.execute("ALTER TABLE lead_claim RENAME COLUMN created_at TO created_at_tam")
    rc, out = await _alembic(csdl_truoc_so, "upgrade", SAU)
    assert rc != 0, out[-3000:]
    assert await _con_gi(k) == (0, 0, 0) and await _phien_ban(k) == TRUOC
    await k.execute("ALTER TABLE lead_claim RENAME COLUMN created_at_tam TO created_at")
    await _nang(csdl_truoc_so)
    assert await _phien_ban(k) == SAU and len(await _so(k)) == 1


async def test_chay_lai_khi_da_cai_ma_chua_ghi_phien_ban_giu_nguyen_moc_va_so(csdl_truoc_so, k):
    dv, a = await _don_vi(k), await _nguoi(k, "a")
    em = await _em(k, dv)
    await _nang(csdl_truoc_so)
    await k.execute("UPDATE lead SET assigned_officer_id = $1 WHERE id = $2", a, em)
    truoc = (await _so(k), await k.fetchrow("SELECT * FROM kpi_history_control"), await _luoc_do(k))
    await k.execute("UPDATE alembic_version SET version_num = $1", TRUOC)
    await _nang(csdl_truoc_so)
    assert (await _so(k), await k.fetchrow("SELECT * FROM kpi_history_control"), await _luoc_do(k)) == truoc
    assert await _phien_ban(k) == SAU


@pytest.mark.parametrize("pha, neu_ten", [
    ("ALTER TABLE lead ENABLE TRIGGER trg_lead_officer_history", "trigger trg_lead_officer_history: khác định nghĩa"),
    ("ALTER TABLE lead DISABLE TRIGGER trg_lead_officer_history", "trigger trg_lead_officer_history: khác định nghĩa"),
    ("DROP TRIGGER trg_lead_officer_history ON lead", "trigger trg_lead_officer_history: thiếu"),
    (
        "CREATE OR REPLACE TRIGGER trg_lead_officer_history AFTER UPDATE OF assigned_officer_id, unit_id ON lead "
        "FOR EACH ROW EXECUTE FUNCTION lead_officer_history_write(); "
        "ALTER TABLE lead ENABLE ALWAYS TRIGGER trg_lead_officer_history",
        "trigger trg_lead_officer_history: khác định nghĩa",
    ),
    (
        "CREATE OR REPLACE FUNCTION lead_officer_history_write() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END'",
        "function lead_officer_history_write(): khác định nghĩa",
    ),
    ("DROP INDEX uq_kpi_history_gap_open", "index uq_kpi_history_gap_open: thiếu"),
    (
        "DROP INDEX uq_kpi_history_control_one_row; CREATE INDEX uq_kpi_history_control_one_row ON kpi_history_control ((true))",
        "index uq_kpi_history_control_one_row: khác định nghĩa",
    ),
    ("ALTER TABLE lead_officer_history ALTER COLUMN is_trusted DROP DEFAULT", "column lead_officer_history.is_trusted: khác định nghĩa"),
    ("DROP TABLE kpi_history_gap", "table kpi_history_gap: thiếu"),
    ("ALTER TABLE kpi_history_gap ADD COLUMN la integer", "column kpi_history_gap.la: thừa"),
])
@pytest.mark.parametrize("chieu", ["upgrade", "downgrade"])
async def test_do_dang_hoac_khac_dinh_nghia_thi_dung_neu_ten(csdl_truoc_so, k, pha, neu_ten, chieu):
    await _nang(csdl_truoc_so)
    await k.execute(pha)
    truoc = await _luoc_do(k)
    if chieu == "upgrade":
        await k.execute("UPDATE alembic_version SET version_num = $1", TRUOC)
    rc, out = await _alembic(csdl_truoc_so, chieu, SAU if chieu == "upgrade" else TRUOC, co="1")
    assert rc != 0 and "KpiHistoryHalfInstalled" in out and neu_ten in out, out[-3000:]
    assert await _luoc_do(k) == truoc


async def test_chay_lai_ma_mat_hang_dieu_khien_thi_dung(csdl_truoc_so, k):
    await _nang(csdl_truoc_so)
    await k.execute("DELETE FROM kpi_history_control")
    await k.execute("UPDATE alembic_version SET version_num = $1", TRUOC)
    rc, out = await _alembic(csdl_truoc_so, "upgrade", SAU)
    assert rc != 0 and "KpiHistoryDataMismatch" in out, out[-3000:]


async def test_don_vi_cua_em_cho_phep_trong_thi_dung_truoc_khi_doi_gi(csdl_truoc_so, k):
    """Sổ chép đơn vị vào cột cấm trống: máy nào ``lead.unit_id`` trống được thì lưu em sẽ hỏng, nên phải biết trước khi cài."""
    await k.execute("ALTER TABLE lead ALTER COLUMN unit_id DROP NOT NULL")
    rc, out = await _alembic(csdl_truoc_so, "upgrade", SAU)
    assert rc != 0 and "KpiHistoryBaseMissing" in out and "lead.unit_id" in out, out[-3000:]
    assert await _con_gi(k) == (0, 0, 0)


async def test_lead_o_luoc_do_khac_public_thi_dung_truoc_khi_doi_gi(csdl_truoc_so, k):
    """Hàm ghi sổ chèn vào ``public.lead_officer_history``; cài sổ theo ``lead`` ở lược đồ khác thì lần lưu em đầu tiên hỏng."""
    await k.execute("CREATE SCHEMA khac")
    for bang, _ in _mig().UPGRADE_LOCKS:
        await k.execute(f"ALTER TABLE public.{bang} SET SCHEMA khac")
    await k.execute(f'ALTER DATABASE "{csdl_truoc_so}" SET search_path = khac, public')
    rc, out = await _alembic(csdl_truoc_so, "upgrade", SAU)
    assert rc != 0 and "KpiHistoryBaseMissing" in out and "khong phai public" in out, out[-3000:]
    assert await k.fetchval("SELECT count(*) FROM pg_class WHERE relname = ANY($1)", BA_BANG) == 0
    assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE proname = 'lead_officer_history_write'") == 0


async def _cho_toi_khi_bi_chan(k, viec):
    """Gọi trong giao dịch đang giữ khoá: đợi tới khi lượt alembic thật sự đứng chờ khoá."""
    for _ in range(600):
        await k.execute("SELECT pg_stat_clear_snapshot()")  # không thì cả giao dịch này chỉ thấy bản chụp của lần hỏi đầu
        if await k.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock')"
        ):
            return
        assert not viec.done(), (await viec)[1][-3000:]
        await asyncio.sleep(0.1)
    raise AssertionError("lượt nâng cấp không tới điểm chờ")


async def test_can_bo_giu_em_truoc_roi_moi_ghi_thi_nang_cap_cho_chu_khong_khoa_cheo(csdl_truoc_so, k):
    """Câu chụp đòi ``FOR KEY SHARE`` trên từng em: khoá bảng mà không chờ người đang giữ em bằng ``FOR UPDATE`` thì hai bên chờ nhau."""
    a = await _nguoi(k, "a")
    em = await _em(k, await _don_vi(k))
    async with k.transaction():
        await k.execute("SELECT id FROM lead WHERE id = $1 FOR UPDATE", em)
        nang = asyncio.create_task(_alembic(csdl_truoc_so, "upgrade", SAU))
        await _cho_toi_khi_bi_chan(k, nang)
        await k.execute("UPDATE lead SET assigned_officer_id = $1 WHERE id = $2", a, em)
    rc, out = await nang
    assert rc == 0, out[-3000:]
    assert [(d[0], d[1], d[5]) for d in await _so(k)] == [(em, a, "snapshot")]


@pytest.mark.parametrize("bang", ["collaborator", "lead_claim", "entity_audit_log", "consultation"])
async def test_dang_phuc_hoi_bang_con_thi_nang_cap_cho_ma_chua_giu_em(csdl_truoc_so, k, bang):
    """Lượt phục hồi giữ trọn một bảng rồi chạm từng em qua khoá ngoại. Nâng cấp mà giữ ``lead`` trước rồi mới chờ bảng ấy thì hai bên chờ
    nhau."""
    em = await _em(k, await _don_vi(k))
    async with k.transaction():
        await k.execute(f"LOCK TABLE {bang} IN ACCESS EXCLUSIVE MODE")
        nang = asyncio.create_task(_alembic(csdl_truoc_so, "upgrade", SAU))
        await _cho_toi_khi_bi_chan(k, nang)
        await k.execute("SELECT id FROM lead WHERE id = $1 FOR KEY SHARE", em)
    rc, out = await nang
    assert rc == 0, out[-3000:]
    assert [(d[0], d[5]) for d in await _so(k)] == [(em, "snapshot")]


@pytest.mark.parametrize("bang", BA_BANG)
async def test_so_dang_bi_giu_thi_nang_cap_chay_lai_cho_ma_chua_giu_em(csdl_truoc_so, k, bang):
    """Đã cài mà chưa kịp ghi phiên bản. Hạ cấp giữ trọn hàng điều khiển rồi mới xin ``lead``; lượt phục hồi giữ trọn bảng sổ rồi chạm em.
    Nâng cấp chạy lại mà giữ ``lead`` trước rồi mới đọc sổ thì chờ chéo với cả hai."""
    em = await _em(k, await _don_vi(k))
    await _nang(csdl_truoc_so)
    truoc = await _so(k)
    await k.execute("UPDATE alembic_version SET version_num = $1", TRUOC)
    async with k.transaction():
        await k.execute(f"LOCK TABLE {bang} IN ACCESS EXCLUSIVE MODE")
        nang = asyncio.create_task(_alembic(csdl_truoc_so, "upgrade", SAU))
        await _cho_toi_khi_bi_chan(k, nang)
        await k.execute("SET LOCAL lock_timeout = '2s'")
        await k.execute("LOCK TABLE lead IN ACCESS EXCLUSIVE MODE")
    rc, out = await nang
    assert rc == 0, out[-3000:]
    assert await _so(k) == truoc and [d[0] for d in truoc] == [em]


async def test_co_nguoi_dang_luu_em_thi_cho_10_giay_roi_dung_khong_doi_gi(csdl_truoc_so, k):
    em = await _em(k, await _don_vi(k))
    async with k.transaction():
        await k.execute("UPDATE lead SET lead_score = 1 WHERE id = $1", em)
        rc, out = await _alembic(csdl_truoc_so, "upgrade", SAU)
        assert rc != 0 and "UpgradeLockTimeout" in out, out[-3000:]
    assert await _con_gi(k) == (0, 0, 0)
    await _nang(csdl_truoc_so)


# ── mốc sửa cộng tác viên và em từng có cộng tác viên: hỏi bằng ĐÚNG câu của migration, mỗi cảnh một giao dịch rồi hoàn tác ──────────
NEN_GIO = "'2026-08-01 09:00:00+07'::timestamptz"


def _ctv(ma, tao, sua):
    return (
        "INSERT INTO collaborator (code, full_name, phone, status, unit_id, created_at, updated_at) "
        f"SELECT 'C{ma}', 'Người thử', '090000000{ma}', 'active', min(id), {NEN_GIO} + interval '{tao}', {NEN_GIO} + interval '{sua}' "
        "FROM organization_unit;"
    )


def _vet(luc, loai="Lead", hanh_dong="updated", doi="'{}'::jsonb"):
    return (
        "INSERT INTO entity_audit_log (entity_type, entity_id, action, changes, created_at) "
        f"SELECT '{loai}', min(id), '{hanh_dong}', {doi}, {NEN_GIO} + interval '{luc}' FROM lead;"
    )


def _dich_em(luc):
    return f"UPDATE lead SET created_at = {NEN_GIO} + interval '{luc}';"


NHAN_EM = (
    "INSERT INTO lead_claim (collaborator_id, lead_id, status, created_at) SELECT min(c.id), min(l.id), 'pending', "
    f"{NEN_GIO} - interval '5 s' FROM collaborator c, lead l;"
)
#: (cảnh, việc xảy ra, số giây của mốc tính từ 09:00; ``None`` = chưa ai có thể đã bị sửa).
CANH_MOC = [
    ("mới tạo, chưa sửa, quanh đó không có việc gì", _ctv(1, "0", "0.0002 s"), None),
    ("đổi người quản lý 0,3 giây sau khi tạo", _ctv(1, "0", "0.3 s"), 0.3),
    ("đổi sau 0,3 giây, người khác mới tạo muộn hơn", _ctv(1, "0", "0.3 s") + _ctv(2, "1 hour", "1 hour 0.0002 s"), 0.3),
    ("sửa nhiều ngày sau", _ctv(1, "0", "3 days"), 259200),
    ("hai người cùng bị sửa thì lấy lần muộn hơn", _ctv(1, "0", "1 day") + _ctv(2, "0", "2 days"), 172800),
    ("mới tạo mà cùng lúc có em được tạo", _ctv(1, "0", "0.0002 s") + _dich_em("5 s"), 0.0002),
    ("mới tạo mà ngay trước đó có em được nhận", _ctv(1, "0", "0.0002 s") + NHAN_EM, 0.0002),
    ("mới tạo mà cùng lúc có em được sửa", _ctv(1, "0", "0.0002 s") + _vet("0.0001 s"), 0.0002),
    ("cùng lúc chỉ có việc của bảng khác", _ctv(1, "0", "0.0002 s") + _vet("0", loai="Invoice"), None),
    ("việc cách một phút thì không liên quan", _ctv(1, "0", "0.0002 s") + _dich_em("60 s") + _vet("-60 s"), None),
    ("chưa có cộng tác viên nào", "", None),
]
PHA_MOC = [
    ("ngưỡng 1 giây", "interval '10 milliseconds'", "interval '1 second'"),
    ("không có ngưỡng giờ", "c.updated_at < c.created_at + interval '10 milliseconds'", "true"),
    ("không xét em được tạo", "FROM lead x\n             WHERE", "FROM lead x\n             WHERE false AND"),
    ("không xét đơn nhận em", "FROM lead_claim x\n             WHERE", "FROM lead_claim x\n             WHERE false AND"),
    ("không xét vết sửa em", "FROM entity_audit_log x\n             WHERE", "FROM entity_audit_log x\n             WHERE false AND"),
    ("lấy mốc sớm nhất", "max(c.updated_at)", "min(c.updated_at)"),
    ("tính cả bảng khác", "x.entity_type = 'Lead'\n               AND ", ""),
]


async def _trong_giao_dich(k, viec, cau):
    gd = k.transaction()
    await gd.start()
    try:
        if viec:
            await k.execute(viec)
        return await k.fetchval(cau)
    finally:
        await gd.rollback()


async def _sai_canh_moc(k, cau):
    sai = []
    for ten, viec, mong in CANH_MOC:
        ra = await _trong_giao_dich(k, viec, f"SELECT extract(epoch FROM ({cau}) - {NEN_GIO})::float8")
        if (ra is None) != (mong is None) or (mong is not None and abs(ra - mong) > 1e-5):
            sai.append((ten, ra))
    return sai


async def test_moc_sua_cong_tac_vien_khong_bao_gio_som_hon_su_that(k):
    await _em(k, await _don_vi(k))
    cau = _mig().REFERRER_EDIT_UNTIL_SQL
    assert await _sai_canh_moc(k, cau) == []
    for ten, a, b in PHA_MOC:
        assert cau.count(a) == 1, ("CHƯA PHÁ", ten)
        assert await _sai_canh_moc(k, cau.replace(a, b)), f"bản phá lọt: {ten}"


GAN = "'{\"referrer_id\": {\"old\": null, \"new\": 5}}'::jsonb"
GO = "'{\"referrer_id\": {\"old\": 5, \"new\": null}}'::jsonb"
KHONG_GAN = "'{\"referrer_id\": {\"old\": null, \"new\": null}}'::jsonb"
ROI_NGUON = "'{\"source\": {\"old\": \"referral\", \"new\": \"walk_in\"}}'::jsonb"
VE_NGUON = "'{\"source\": {\"old\": \"walk_in\", \"new\": \"referral\"}}'::jsonb"
NGUON_KHAC = "'{\"source\": {\"old\": \"walk_in\", \"new\": \"facebook\"}}'::jsonb"
CANH_DAU = [
    ("không có dấu nào", "", False),
    ("đang gắn cộng tác viên", _ctv(1, "0", "0") + "UPDATE lead SET referrer_id = (SELECT min(id) FROM collaborator);", True),
    ("nguồn là giới thiệu", "UPDATE lead SET source = 'referral';", True),
    ("có đơn nhận em", _ctv(1, "0", "0") + NHAN_EM, True),
    ("vết gắn cộng tác viên", _vet("0", doi=GAN), True),
    ("vết gỡ cộng tác viên", _vet("0", doi=GO), True),
    ("vết ghi ô ấy trống cả hai đầu", _vet("0", doi=KHONG_GAN), False),
    ("mất bốn dấu, còn vết rời nguồn giới thiệu", _vet("0", doi=ROI_NGUON), True),
    ("vết đổi sang nguồn giới thiệu", _vet("0", doi=VE_NGUON), True),
    ("vết đổi giữa hai nguồn khác", _vet("0", doi=NGUON_KHAC), False),
    ("vết sửa trống", _vet("0", doi="NULL"), True),
    ("vết sửa đọc không ra", _vet("0", doi="'\"che\"'::jsonb"), True),
    ("vết trống nhưng không phải lần sửa", _vet("0", hanh_dong="deleted", doi="NULL"), False),
    ("vết của bảng khác", _vet("0", loai="Invoice", doi=GAN), False),
]
PHA_DAU = [
    ("bỏ ô đang gắn", "l.referrer_id IS NOT NULL", "false"),
    ("bỏ nguồn hiện tại", "l.source = 'referral'", "false"),
    ("bỏ đơn nhận em", "WHERE k.lead_id = l.id", "WHERE false"),
    ("chỉ xem giá trị cũ của ô cộng tác viên", "coalesce(e.changes #>> '{referrer_id,old}', e.changes #>> '{referrer_id,new}')",
     "e.changes #>> '{referrer_id,old}'"),
    ("bỏ vết ô nguồn", "'referral' IN (e.changes #>> '{source,old}', e.changes #>> '{source,new}')", "false"),
    ("bỏ vết đọc không ra", "coalesce(jsonb_typeof(e.changes), 'null') <> 'object'", "false"),
    ("vết trống coi như không có gì", "coalesce(jsonb_typeof(e.changes), 'null')", "jsonb_typeof(e.changes)"),
    ("tính cả bảng khác", "e.entity_type = 'Lead' AND ", ""),
    ("tính cả vết không phải lần sửa", "e.action = 'updated' AND ", ""),
]


async def _sai_canh_dau(k, cau):
    sai = []
    for ten, viec, mong in CANH_DAU:
        if bool(await _trong_giao_dich(k, viec, f"SELECT count(*) FROM ({cau}) s")) != mong:
            sai.append(ten)
    return sai


async def test_em_chua_loai_tru_duoc_la_tung_co_cong_tac_vien(k):
    await _em(k, await _don_vi(k))
    cau = _mig().REFERRER_SUSPECT_LEADS_SQL
    assert await _sai_canh_dau(k, cau) == []
    for ten, a, b in PHA_DAU:
        assert cau.count(a) == 1, ("CHƯA PHÁ", ten)
        assert await _sai_canh_dau(k, cau.replace(a, b)), f"bản phá lọt: {ten}"


DAU_LO = "Đã trúng tuyển theo QĐ số 9 ngày x. KHÔNG duyệt lại"
#: (cảnh, cách ghi, lời ghi, có phải em của lô không).
CANH_LO = [
    ("dòng máy đúng mẫu", "system", DAU_LO, True),
    ("người gõ tay câu giống mẫu", "phone", DAU_LO, False),
    ("dòng máy thiếu câu cuối", "system", "Đã trúng tuyển theo QĐ số 9 ngày x.", False),
    ("dòng máy khác mà có câu cuối", "system", "Mở lại em. KHÔNG duyệt lại", False),
    ("dòng máy trống lời ghi", "system", None, False),
]
PHA_LO = [
    ("không đòi dòng máy", "c.method = 'system' AND ", ""),
    ("không đòi câu cuối", "%KHÔNG duyệt lại%", "%"),
    ("không đòi câu đầu", "Đã trúng tuyển theo QĐ số %", "%"),
]


async def _tu_van(k, em, nguoi, cach, loi_ghi):
    await k.execute(
        "INSERT INTO consultation (lead_id, officer_id, method, notes, reminder_sent, consultation_date, created_at) "
        "VALUES ($1, $2, $3, $4, false, now(), now())",
        em, nguoi, cach, loi_ghi,
    )


async def test_dau_lo_appsheet_chi_nhan_dong_may_dung_mau(k):
    dv, nguoi = await _don_vi(k), await _nguoi(k, "may")
    ten_em = {}
    for ten, cach, loi_ghi, _ in CANH_LO:
        em = await _em(k, dv)
        ten_em[em] = ten
        await _tu_van(k, em, nguoi, cach, loi_ghi)

    async def nhan(cau):
        return {ten_em[r["lead_id"]] for r in await k.fetch(cau)}

    cau, dung = _mig().APPSHEET_LOT_SQL, {ten for ten, _, _, mong in CANH_LO if mong}
    assert await nhan(cau) == dung
    for ten, a, b in PHA_LO:
        assert cau.count(a) == 1, ("CHƯA PHÁ", ten)
        assert await nhan(cau.replace(a, b)) != dung, f"bản phá lọt: {ten}"


async def test_moc_va_danh_sach_duoc_chot_vao_hang_dieu_khien(csdl_truoc_so, k):
    dv = await _don_vi(k)
    em_thuong, em_gioi_thieu = await _em(k, dv), await _em(k, dv, nguon="referral")
    await k.execute(_ctv(1, "0", "3 days"))
    nguoi = await _nguoi(k, "may")
    for _ in range(2):  # hai dòng máy của cùng một em chỉ là một em
        await _tu_van(k, em_thuong, nguoi, "system", DAU_LO)
    await _nang(csdl_truoc_so)
    dk = await k.fetchrow("SELECT * FROM kpi_history_control")
    assert dk["appsheet_lot_lead_ids"] == [em_thuong] and dk["t0_lead_ids"] == [em_thuong, em_gioi_thieu]
    assert dk["referrer_suspect_lead_ids"] == [em_gioi_thieu] and em_thuong != em_gioi_thieu
    assert dk["referrer_edit_until"] == await k.fetchval("SELECT updated_at FROM collaborator")
