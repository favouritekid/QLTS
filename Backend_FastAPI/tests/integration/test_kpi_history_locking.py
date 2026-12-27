# -*- coding: utf-8 -*-
"""Kiểm đêm và đối soát chạy CHỒNG nhau, mỗi bên một phiên CSDL thật, gọi qua đúng tác vụ Celery và đúng ``main()`` của script.

Trình tự được ép bằng khoá tư vấn chứ không bằng thời gian: lượt vào trước dừng ngay trước hoặc ngay sau lúc hỏi sổ, và ca chỉ đi tiếp
khi ``pg_locks`` cho thấy lượt vào sau THẬT SỰ đang chờ.
"""
import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.database import AsyncSessionLocal
from app.models.kpi_history_ddl import SQL_ENABLE_ALWAYS, SQL_TRIGGER
from app.repositories import kpi_history_repository as repo
from app.repositories.lead_repository import LeadRepository
from app.services import kpi_history_service as service
from app.utils.exceptions import BusinessRuleViolation
from tests.integration.test_kpi_history_reconcile import (  # noqa: F401 - fixture dùng theo tên
    TAT,
    doi_soat,
    khoang,
    kiem_dem,
    mat_dong,
    so,
)
from tests.services.conftest import db, officer_user, officer_user_2, seeded_dependencies  # noqa: F401

# ruff: noqa: F811

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CUA = 420127
DA_DONG, DAT, DOI = "da_dong", "dat", service.REASON_WRITER_CHANGED


class Cua:
    """Giữ khoá tư vấn; lượt hỏi sổ ĐẦU TIÊN (hoặc lượt thứ ``luot``) phải dừng ở đó, trước hoặc sau khi đọc. Các lượt khác đi thẳng."""

    def __init__(self, monkeypatch, giu, diem, luot=1):
        self.giu, self.con = giu, [diem, *[None] * (luot - 1)]
        hoi_that = service._find_problem

        async def _hoi(phien, control):
            diem_dung = self.con.pop() if self.con else None
            if diem_dung == "truoc_khi_doc":
                await self._cho(phien)
            ket = await hoi_that(phien, control)
            if diem_dung == "sau_khi_doc":
                await self._cho(phien)
            return ket

        monkeypatch.setattr(service, "_find_problem", _hoi)

    @staticmethod
    async def _cho(phien):
        await phien.execute(text(f"SELECT pg_advisory_xact_lock_shared({CUA})"))

    async def dong(self):
        await self.giu.execute(text(f"SELECT pg_advisory_lock({CUA})"))

    async def mo(self):
        await self.giu.execute(text(f"SELECT pg_advisory_unlock({CUA})"))

    async def dang_cho(self, viec, *, o_cua: int, o_khoa: int) -> bool:
        """Đợi tới khi đúng ngần ấy phiên đứng chờ: ở cửa, và ở khoá dữ liệu. ``False`` khi ``viec`` chạy xong mà không phải chờ."""
        for _ in range(400):
            thay = (
                await self.giu.execute(
                    text(
                        "SELECT count(DISTINCT pid) FILTER (WHERE locktype = 'advisory'), "
                        "count(DISTINCT pid) FILTER (WHERE locktype <> 'advisory') FROM pg_locks WHERE NOT granted"
                    )
                )
            ).one()
            if tuple(thay) == (o_cua, o_khoa):
                return True
            if viec.done():
                return False
            await asyncio.sleep(0.02)
        raise AssertionError(f"không tới được điểm chờ, đang thấy {tuple(thay)}")


async def _xong(viec):
    try:
        ket = await asyncio.wait_for(viec, 30)
    except DBAPIError as loi:
        return type(loi.orig.__cause__ or loi.orig).__name__
    if isinstance(ket, service.ReconcileResult):
        return DA_DONG if ket.closed else "khong_co_gi"
    return ket


@pytest.fixture
async def giu():
    async with AsyncSessionLocal() as s:
        await s.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        yield s
        await s.execute(text("SELECT pg_advisory_unlock_all()"))


async def _hau_kiem(db):
    """(số khoảng, số khoảng còn mở, kết quả đêm kế tiếp)."""
    ds = await khoang(db)
    return len(ds), sum(not da_dong for _, da_dong in ds), await kiem_dem()


@pytest.mark.parametrize("truoc, sau, mong, hau_kiem", [
    # Kiểm đêm đã đọc thấy lỗi nhưng chưa ghi thì đối soát tới.
    (kiem_dem, doi_soat, [DOI, DA_DONG], (1, 0, DAT)),
    # Đối soát đang dở thì kiểm đêm tới: kiểm đêm phải thấy sổ SAU đối soát.
    (doi_soat, kiem_dem, [DA_DONG, DAT], (1, 0, DAT)),
    # Hai lượt kiểm đêm chồng nhau: một khoảng, không lượt nào tự cho qua.
    (kiem_dem, kiem_dem, [DOI, DOI], (1, 1, DOI)),
], ids=["kiem_dem_roi_doi_soat", "doi_soat_roi_kiem_dem", "hai_kiem_dem"])
async def test_hai_luot_chong_nhau_thi_luot_sau_phai_cho(db, so, giu, monkeypatch, truoc, sau, mong, hau_kiem):
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, "sau_khi_doc")
    await cua.dong()
    luot_1 = asyncio.create_task(truoc())
    assert await cua.dang_cho(luot_1, o_cua=1, o_khoa=0), "lượt trước phải dừng ở cửa"
    luot_2 = asyncio.create_task(sau())
    phai_cho = await cua.dang_cho(luot_2, o_cua=1, o_khoa=1)
    await cua.mo()
    assert [await _xong(luot_1), await _xong(luot_2)] == mong
    assert phai_cho, "lượt sau chạy xong mà không chờ lượt trước"
    assert await _hau_kiem(db) == hau_kiem


async def test_can_bo_dang_luu_do_mot_em_khong_ai_khoa_cheo_ai(db, so, giu, monkeypatch):
    """Cán bộ giữ em, đối soát giữ hàng điều khiển và chờ cán bộ, kiểm đêm chờ đối soát: một hàng dài, không thành vòng."""
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, None)
    async with AsyncSessionLocal() as can_bo:
        await can_bo.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": so.b, "em": so.em[1]})
        ds = asyncio.create_task(doi_soat())
        assert await cua.dang_cho(ds, o_cua=0, o_khoa=1)
        kd = asyncio.create_task(kiem_dem())
        assert await cua.dang_cho(kd, o_cua=0, o_khoa=2)
        await can_bo.commit()
    assert [await _xong(ds), await _xong(kd)] == [DA_DONG, DAT]
    assert await _hau_kiem(db) == (1, 0, DAT)


async def test_can_bo_giu_em_truoc_roi_moi_ghi_thi_doi_soat_cho_chu_khong_khoa_cheo(db, so, giu, monkeypatch):
    """Đường lưu em thật: khoá em bằng ``FOR UPDATE``, xét quyền, rồi mới ghi. Đối soát tới đúng khoảng giữa ấy thì phải đứng chờ NGAY ở
    khoá bảng; lọt qua rồi mới vướng ở từng em lúc chụp thì cán bộ chờ nó và nó chờ cán bộ."""
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, None)
    async with AsyncSessionLocal() as can_bo:
        em = await LeadRepository(can_bo).get_by_id_for_update(so.em[1])
        ds = asyncio.create_task(doi_soat())
        assert await cua.dang_cho(ds, o_cua=0, o_khoa=1)
        em.assigned_officer_id = so.b
        await can_bo.commit()
    assert await _xong(ds) == DA_DONG
    assert await _hau_kiem(db) == (1, 0, DAT)
    assert await db.scalar(text("SELECT assigned_officer_id FROM lead WHERE id = :em"), {"em": so.em[1]}) == so.b
    await db.commit()


@pytest.mark.parametrize("bang", ["admission_profile", "lead_officer_history"])
async def test_dang_phuc_hoi_bang_con_thi_doi_soat_cho_ma_chua_giu_em(db, so, giu, monkeypatch, bang):
    """Lượt phục hồi giữ trọn một bảng con rồi chạm từng em qua khoá ngoại. Đối soát mà giữ ``lead`` trước rồi mới chờ bảng ấy thì hai bên
    chờ nhau."""
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, None)
    async with AsyncSessionLocal() as phuc_hoi:
        await phuc_hoi.execute(text(f"LOCK TABLE {bang} IN ACCESS EXCLUSIVE MODE"))
        ds = asyncio.create_task(doi_soat())
        assert await cua.dang_cho(ds, o_cua=0, o_khoa=1)
        await phuc_hoi.execute(text("SELECT id FROM lead WHERE id = :em FOR KEY SHARE"), {"em": so.em[1]})
        await phuc_hoi.commit()
    assert await _xong(ds) == DA_DONG
    assert await _hau_kiem(db) == (1, 0, DAT)


async def bang_dang_khoa(phien) -> set:
    """Bảng thật mà chính phiên này đang giữ khoá, mức nào cũng tính."""
    return set(await phien.scalars(text(
        "SELECT r.relname FROM pg_locks k JOIN pg_class r ON r.oid = k.relation "
        "WHERE k.pid = pg_backend_pid() AND k.granted AND r.relkind = 'r' AND r.relnamespace = 'public'::regnamespace"
    )))


async def test_doi_soat_da_giu_em_thi_khong_khoa_them_bang_nao(db, so, monkeypatch):
    """Canh chung cho mọi câu đọc thêm sau này: bảng nào đối soát còn đụng tới cũng phải khoá trước ``lead``."""
    await mat_dong(db, so.em[0], so.b)
    khoa_that, luc_giu_em = repo.lock_leads, []

    async def khoa_roi_ghi_lai(phien, **tham_so):
        await khoa_that(phien, **tham_so)
        luc_giu_em.append(await bang_dang_khoa(phien))

    monkeypatch.setattr(repo, "lock_leads", khoa_roi_ghi_lai)
    async with AsyncSessionLocal() as s:
        ket = await service.reconcile(s, closed_by="Người đối soát", apply=True)
        cuoi = await bang_dang_khoa(s)
        await s.rollback()
    assert ket.closed and "lead" in luc_giu_em[0] and "payment" in cuoi, "tiền đề"
    assert cuoi - luc_giu_em[0] == set()


async def test_bo_ghi_bi_tat_giua_hai_luot_hoi_thi_khong_dong(db, so, giu, monkeypatch):
    """Lượt hỏi đầu chưa khoá ai nên câu trả lời của nó có thể cũ: đối soát phải hỏi lại khi đã giữ ``lead`` rồi mới được đóng."""
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, "sau_khi_doc")
    await cua.dong()
    ds = asyncio.create_task(doi_soat())
    assert await cua.dang_cho(ds, o_cua=1, o_khoa=0)
    async with AsyncSessionLocal() as s:
        await asyncio.wait_for(s.execute(text(TAT)), 5)
        await s.commit()
    await cua.mo()
    with pytest.raises(BusinessRuleViolation, match="luôn bật"):
        await asyncio.wait_for(ds, 30)
    assert await khoang(db) == []


async def test_chay_thu_khong_cho_va_khong_chan_nguoi_dang_luu_em(db, so, giu, monkeypatch):
    await mat_dong(db, so.em[0], so.b)
    async with AsyncSessionLocal() as can_bo:
        await can_bo.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": so.b, "em": so.em[1]})
        ket = await asyncio.wait_for(doi_soat(ghi=False), 8)
        assert ket.closed and ket.snapshot_rows == 3
        await can_bo.commit()


async def _thay_bo_ghi(khoa_truoc: bool):
    """Một migration sau này thay bộ ghi rồi tự đối soát trong cùng giao dịch."""
    async with AsyncSessionLocal() as s:
        if khoa_truoc:
            await repo.lock_history_control(s)
        await s.execute(text("DROP TRIGGER trg_lead_officer_history ON lead"))
        await s.execute(text(SQL_TRIGGER))
        await s.execute(text(SQL_ENABLE_ALWAYS))
        ket = await service.reconcile(s, closed_by="migration", apply=True)
        await s.commit()
        return ket


async def test_migration_khoa_so_truoc_roi_moi_thay_bo_ghi(db, so, giu, monkeypatch):
    cua = Cua(monkeypatch, giu, "truoc_khi_doc")
    await cua.dong()
    kd = asyncio.create_task(kiem_dem())
    assert await cua.dang_cho(kd, o_cua=1, o_khoa=0)
    mig = asyncio.create_task(_thay_bo_ghi(khoa_truoc=True))
    assert await cua.dang_cho(mig, o_cua=1, o_khoa=1)
    await cua.mo()
    assert [await _xong(kd), await _xong(mig)] == [DAT, DA_DONG]
    assert await _hau_kiem(db) == (1, 0, DAT)


async def test_thay_bo_ghi_truoc_roi_moi_khoa_so_thi_khoa_cheo(db, so, giu, monkeypatch):
    """Thứ tự SAI, để thấy vì sao thứ tự khoá là luật: PostgreSQL phải huỷ một bên."""
    cua = Cua(monkeypatch, giu, "truoc_khi_doc")
    await cua.dong()
    kd = asyncio.create_task(kiem_dem())
    assert await cua.dang_cho(kd, o_cua=1, o_khoa=0)
    mig = asyncio.create_task(_thay_bo_ghi(khoa_truoc=False))
    assert await cua.dang_cho(mig, o_cua=1, o_khoa=1)
    await cua.mo()
    assert "DeadlockDetectedError" in [await _xong(kd), await _xong(mig)]


async def test_hang_dieu_khien_bi_giu_qua_lau_thi_hong_chu_khong_bo_qua(db, so, monkeypatch):
    monkeypatch.setattr(repo, "LOCK_TIMEOUT", "200ms")
    truoc = await db.scalar(text("SELECT last_ok_at FROM kpi_history_control"))
    await db.commit()
    async with AsyncSessionLocal() as dang_giu:
        await repo.lock_history_control(dang_giu)
        for viec in (kiem_dem, doi_soat):
            assert await _xong(asyncio.create_task(viec())) == "LockNotAvailableError"
        await dang_giu.rollback()
    assert await db.scalar(text("SELECT last_ok_at FROM kpi_history_control")) == truoc
    await db.commit()
    assert await kiem_dem() == DAT


async def test_doi_soat_chan_moi_luot_luu_em_toi_khi_xong(db, so, giu, monkeypatch):
    """Lượt lưu em chen giữa lúc chụp và lúc đóng khoảng sẽ nằm sau dòng chụp mà mang giờ trước nó. Đối soát hỏi hai lần: lần đầu chưa khoá
    ai, lần hai đã giữ mọi em."""
    await mat_dong(db, so.em[0], so.b)
    cua = Cua(monkeypatch, giu, "sau_khi_doc", luot=2)
    await cua.dong()
    ds = asyncio.create_task(doi_soat())
    assert await cua.dang_cho(ds, o_cua=1, o_khoa=0)

    async def _luu():
        async with AsyncSessionLocal() as s:
            await s.execute(text("UPDATE lead SET assigned_officer_id = NULL WHERE id = :em"), {"em": so.em[2]})
            await s.commit()

    luu = asyncio.create_task(_luu())
    assert await cua.dang_cho(luu, o_cua=1, o_khoa=1)
    await cua.mo()
    assert await _xong(ds) == DA_DONG
    await luu
    assert await _hau_kiem(db) == (1, 0, DAT)
