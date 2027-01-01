# -*- coding: utf-8 -*-
"""Nợ 13 — migration ``n13pkidx20261204`` (gỡ ``ix_login_history_id``, ``ix_staff_zalo_bot_link_id``, trùng khoá chính) trên
PostgreSQL THẬT (CSDL dùng một lần), nâng / hạ qua ĐÚNG ``alembic`` (tiến trình con ⇒ đúng ``env.py`` AUTOCOMMIT). Khuôn +
helper: ``test_gd2a_migration.py``.

Hai CSDL "ở ``emailfold20261128``":

* :func:`csdl_truoc_n13` — ``create_all()`` của model HEAD (đã bỏ ``index=True``) rồi TẠO lại hai chỉ mục đúng câu production
  đo 04-12 (``CREATE INDEX ix_<bảng>_id ON public.<bảng> USING btree (id)``) — như production và như CSDL dựng từ chuỗi
  migration (``z4a5b6c7d8e9`` / ``zalobot001`` tạo chúng qua ``Column(index=True)``).
* :func:`csdl_truoc_n13_khong_chi_muc` — ``create_all()`` của model HEAD, KHÔNG có hai chỉ mục (CSDL thử của CI).

Nối sau ``n13pkidx20261204``: ``s1list20261223``, ``kpihist20261227``, ``s2lock20261229`` ⇒ hai fixture gỡ ba phần ấy trước
(``tests/unit/test_migration_go_sau_phu_du.py`` khoá: migration mới nối sau thì fixture phải gỡ phần của nó).
"""
import asyncio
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

TRUOC = "emailfold20261128"
SAU = "n13pkidx20261204"
#: (bảng, chỉ mục trùng khoá chính, khoá chính).
CAP = (
    ("login_history", "ix_login_history_id", "login_history_pkey"),
    ("staff_zalo_bot_link", "ix_staff_zalo_bot_link_id", "staff_zalo_bot_link_pkey"),
)
#: Câu tạo đúng định nghĩa production đo 04-12 (``pg_get_indexdef``).
TAO_CHI_MUC_PRODUCTION = (
    "CREATE INDEX ix_login_history_id ON public.login_history USING btree (id)",
    "CREATE INDEX ix_staff_zalo_bot_link_id ON public.staff_zalo_bot_link USING btree (id)",
)
#: Định nghĩa mong đợi của chỉ mục trùng: (bảng, duy nhất, khoá chính, hợp lệ, có WHERE, phần sau ``USING``).
DINH_NGHIA_PRODUCTION = {
    "ix_login_history_id": ("login_history", False, False, True, False, "btree (id)"),
    "ix_staff_zalo_bot_link_id": ("staff_zalo_bot_link", False, False, True, False, "btree (id)"),
}


async def _alembic(ten_db, lenh, dich, han=180):
    env = dict(os.environ)
    env["DATABASE_URL"] = _url(ten_db, "postgresql+asyncpg")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", lenh, dich, cwd=str(GOC), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(p.communicate(), han)
    return p.returncode, out.decode("utf-8", "replace")


async def _dung_csdl_truoc(tao_chi_muc: bool):
    ten = await _tao_db()
    await _create_all(ten)
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        if tao_chi_muc:
            for cau in TAO_CHI_MUC_PRODUCTION:
                await k.execute(cau)
        await k.execute(
            "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
            "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
        )
        await k.execute("INSERT INTO alembic_version VALUES ($1)", TRUOC)
    finally:
        await k.close()
    return ten


@pytest_asyncio.fixture
async def csdl_truoc_n13():
    """CSDL ở phiên bản ``emailfold20261128`` CÓ hai chỉ mục đúng định nghĩa production."""
    ten = await _dung_csdl_truoc(tao_chi_muc=True)
    try:
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1):
                await k.execute(s)
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


@pytest_asyncio.fixture
async def csdl_truoc_n13_khong_chi_muc():
    """CSDL ở phiên bản ``emailfold20261128`` KHÔNG có hai chỉ mục (``create_all`` của model HEAD)."""
    ten = await _dung_csdl_truoc(tao_chi_muc=False)
    try:
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in (*GO_S2_LOCK, *GO_KPIHIST, *GO_S1):
                await k.execute(s)
        finally:
            await k.close()
        yield ten
    finally:
        await _xoa_db(ten)


async def _dinh_nghia(k, ten_cm):
    """(bảng, duy nhất, khoá chính, hợp lệ, có WHERE, phần sau ``USING``) của chỉ mục — ``None`` nếu không có."""
    r = await k.fetchrow(
        "SELECT i.indrelid::regclass::text, i.indisunique, i.indisprimary, i.indisvalid, i.indpred IS NOT NULL, "
        "regexp_replace(pg_get_indexdef(i.indexrelid), '^.*? USING ', '') "
        "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
        ten_cm,
    )
    return tuple(r) if r is not None else None


async def _khoa_chinh(k, bang):
    """(tên ràng buộc khoá chính, phần sau ``USING`` của chỉ mục đỡ nó, hợp lệ) — ``None`` nếu bảng không có khoá chính."""
    r = await k.fetchrow(
        "SELECT c.conname, regexp_replace(pg_get_indexdef(c.conindid), '^.*? USING ', ''), i.indisvalid "
        "FROM pg_constraint c JOIN pg_index i ON i.indexrelid = c.conindid "
        "WHERE c.conrelid = to_regclass($1) AND c.contype = 'p'",
        bang,
    )
    return tuple(r) if r is not None else None


async def test_n13_nang_cap_go_hai_chi_muc_trung(csdl_truoc_n13):
    """(a1) CSDL như production (có hai chỉ mục) ⇒ nâng cấp xong, cả hai chỉ mục VẮNG, phiên bản = ``n13pkidx20261204``."""
    ten = csdl_truoc_n13
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for _, cm, _ in CAP:
            assert await _dinh_nghia(k, cm) == DINH_NGHIA_PRODUCTION[cm], "tiền đề: có %s đúng định nghĩa" % cm
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == SAU
        for _, cm, _ in CAP:
            assert await _dinh_nghia(k, cm) is None, cm
    finally:
        await k.close()


async def test_n13_nang_cap_giu_nguyen_khoa_chinh(csdl_truoc_n13):
    """(a2) Sau nâng cấp, ``<bảng>_pkey`` của cả hai bảng còn nguyên: khoá chính, btree ``(id)``, hợp lệ."""
    ten = csdl_truoc_n13
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for bang, _, pk in CAP:
            assert await _khoa_chinh(k, bang) == (pk, "btree (id)", True), bang
    finally:
        await k.close()


async def test_n13_ha_cap_tao_lai_dung_dinh_nghia_production(csdl_truoc_n13):
    """(b) Hạ cấp tạo lại ĐÚNG định nghĩa production (btree ``(id)``, không duy nhất, hợp lệ, không WHERE); nâng lại được."""
    ten = csdl_truoc_n13
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        for _, cm, _ in CAP:
            assert await _dinh_nghia(k, cm) == DINH_NGHIA_PRODUCTION[cm], cm
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        for _, cm, _ in CAP:
            assert await _dinh_nghia(k, cm) is None, cm
    finally:
        await k.close()


async def test_n13_nang_cap_tren_csdl_khong_co_chi_muc_van_dat(csdl_truoc_n13_khong_chi_muc):
    """(c) CSDL KHÔNG có hai chỉ mục (``create_all`` của model HEAD) ⇒ nâng cấp vẫn đạt nhờ ``IF EXISTS``, khoá chính còn."""
    ten = csdl_truoc_n13_khong_chi_muc
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        for _, cm, _ in CAP:
            assert await _dinh_nghia(k, cm) is None, "tiền đề: CSDL không có %s" % cm
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc == 0, out[-3000:]
        assert await _phien_ban(k) == SAU
        for bang, _, pk in CAP:
            assert await _khoa_chinh(k, bang) == (pk, "btree (id)", True), bang
    finally:
        await k.close()


async def test_n13_chi_muc_cung_ten_lech_dinh_nghia_thi_dung_khong_go(csdl_truoc_n13_khong_chi_muc):
    """(e) Fail-closed: ``ix_staff_zalo_bot_link_id`` CÙNG TÊN nhưng trên cột khác (``user_id``) ⇒ nâng cấp DỪNG (QLT09) khi chưa
    gỡ gì: chỉ mục lạ còn nguyên, phiên bản không đổi."""
    ten = csdl_truoc_n13_khong_chi_muc
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("CREATE INDEX ix_staff_zalo_bot_link_id ON staff_zalo_bot_link (user_id)")
        rc, out = await _alembic(ten, "upgrade", SAU)
        assert rc != 0
        assert "ExistingObjectMismatch" in out and "QLT09" in out, out[-3000:]
        assert await _phien_ban(k) == TRUOC
        assert (await _dinh_nghia(k, "ix_staff_zalo_bot_link_id"))[5] == "btree (user_id)"
    finally:
        await k.close()


async def test_n13_ha_cap_gap_chi_muc_cung_ten_lech_thi_dung(csdl_truoc_n13_khong_chi_muc):
    """(f) Hậu kiểm hạ cấp: chỉ mục CÙNG TÊN lệch định nghĩa có sẵn (``IF NOT EXISTS`` bỏ qua nó) ⇒ hạ cấp DỪNG (QLT10), phiên
    bản không đổi."""
    ten = csdl_truoc_n13_khong_chi_muc
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    k = await asyncpg.connect(_url(ten, "postgresql"))
    try:
        await k.execute("CREATE UNIQUE INDEX ix_login_history_id ON login_history (id)")
        rc, out = await _alembic(ten, "downgrade", TRUOC)
        assert rc != 0
        assert "PostconditionFailed" in out and "QLT10" in out, out[-3000:]
        assert await _phien_ban(k) == SAU
    finally:
        await k.close()


@pytest.mark.timeout(900)
async def test_n13_csdl_dung_tu_chuoi_migration_co_hai_chi_muc_roi_nang_cap_go():
    """(g) CSDL TRẮNG dựng bằng CHUỖI migration tới ``emailfold20261128`` (như deploy) CÓ cả hai chỉ mục đúng định nghĩa
    production — ``z4a5b6c7d8e9`` / ``zalobot001`` tạo chúng qua ``Column(index=True)`` trong ``op.create_table`` (đối chứng
    phiếu đo 04-12 ghi "không migration nào tạo"). Nâng cấp ``n13pkidx20261204`` gỡ cả hai, khoá chính còn. Chạy cả chuỗi
    (~300 revision) ⇒ hạn rộng như ``test_mkchk_migration_applies.py``."""
    ten = await _tao_db()
    try:
        rc, out = await _alembic(ten, "upgrade", TRUOC, han=840)
        assert rc == 0, out[-3000:]
        k = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for _, cm, _ in CAP:
                assert await _dinh_nghia(k, cm) == DINH_NGHIA_PRODUCTION[cm], cm
            rc, out = await _alembic(ten, "upgrade", SAU)
            assert rc == 0, out[-3000:]
            assert await _phien_ban(k) == SAU
            for bang, cm, pk in CAP:
                assert await _dinh_nghia(k, cm) is None, cm
                assert await _khoa_chinh(k, bang) == (pk, "btree (id)", True), bang
        finally:
            await k.close()
    finally:
        await _xoa_db(ten)
