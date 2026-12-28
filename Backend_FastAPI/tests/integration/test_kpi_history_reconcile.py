# -*- coding: utf-8 -*-
"""Kiểm sổ người phụ trách mỗi đêm và đối soát: chạy qua ĐÚNG tác vụ Celery và ĐÚNG ``main()`` của script, mỗi bên một engine riêng.

``create_all()`` không dựng hàng điều khiển, nên ca tự làm mốc T0 bằng chính hàm chụp của repository.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
import structlog
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import models
from app.database import AsyncSessionLocal
from app.repositories import kpi_history_repository as repo
from app.services import kpi_history_service as service
from app.tasks.kpi_history_tasks import LeadOfficerHistoryUnhealthy, check_lead_officer_history_task
from app.utils.exceptions import BusinessRuleViolation
from scripts import reconcile_lead_officer_history as script
from tests.services.conftest import (  # noqa: F401 - fixture dùng theo tên
    db,
    officer_user,
    officer_user_2,
    seeded_dependencies,
)

# ruff: noqa: F811

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

H, GAP, CONTROL = models.LeadOfficerHistory, models.KpiHistoryGap, models.KpiHistoryControl
GOC = Path(__file__).resolve().parents[2]
TAT = "ALTER TABLE lead DISABLE TRIGGER trg_lead_officer_history"
BAT = "ALTER TABLE lead ENABLE ALWAYS TRIGGER trg_lead_officer_history"
MUC_THUONG = "ALTER TABLE lead ENABLE TRIGGER trg_lead_officer_history"


# ── dựng cảnh ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def them_em(db, don_vi, nguoi, so, **o):
    em = models.Lead(
        full_name=f"Em {so}", phone=f"09880000{so:02d}", source="website", unit_id=don_vi, status="new", assigned_officer_id=nguoi,
        **o,
    )
    db.add(em)
    await db.flush()
    return em.id


async def lam_moc_t0(db, dat_lan_cuoi=timedelta(days=2)):
    """Mốc T0 như migration: chụp mọi em rồi ghi hàng điều khiển; lần đạt gần nhất cách đây ``dat_lan_cuoi``."""
    bay_gio = await repo.clock_now(db)
    await repo.insert_snapshot_of_every_lead(db, bay_gio)
    db.add(CONTROL(
        t0=bay_gio, last_ok_at=bay_gio - dat_lan_cuoi, trigger_mark=await repo.read_trigger_mark(db), referrer_suspect_lead_ids=[],
        t0_lead_ids=list(await db.scalars(select(models.Lead.id))), appsheet_lot_lead_ids=[],
    ))
    await db.commit()


@pytest_asyncio.fixture
async def so(db, officer_user, officer_user_2, seeded_dependencies):
    """Ba em của người thứ nhất, sổ đã có mốc. Cuối ca trả bộ ghi về nguyên bản: lược đồ dùng chung cho cả phiên pytest."""
    dv = seeded_dependencies["unit_id"]
    em = [await them_em(db, dv, officer_user.id, i) for i in range(3)]
    await lam_moc_t0(db)
    ket = type("So", (), dict(em=em, dv=dv, a=officer_user.id, b=officer_user_2.id))
    yield ket
    await db.rollback()
    await phuc_hoi_bo_ghi(db)


async def phuc_hoi_bo_ghi(db):
    from app.models.kpi_history_ddl import STATEMENTS

    await db.execute(text("DROP TRIGGER IF EXISTS trg_lead_officer_history ON lead"))
    await db.execute(text("DROP FUNCTION IF EXISTS lead_officer_history_write()"))
    for cau in STATEMENTS:
        await db.execute(text(cau))
    await db.commit()


async def sql(db, *cau, **tham_so):
    for c in cau:
        await db.execute(text(c), tham_so if ":" in c else {})
    await db.commit()


async def giao(db, em, nguoi):
    await sql(db, "UPDATE lead SET assigned_officer_id = :nguoi WHERE id = :em", nguoi=nguoi, em=em)


async def mat_dong(db, em, nguoi):
    """Đổi người đúng lúc bộ ghi bị tắt, rồi bật lại y như cũ."""
    await sql(db, TAT)
    await giao(db, em, nguoi)
    await sql(db, BAT)


# ── chạy qua đường thật ──────────────────────────────────────────────────────────────────────────────────────────────────────────


async def kiem_dem() -> str:
    """Chạy tác vụ Celery thật trong luồng riêng: ``dat`` hoặc lý do nó báo đỏ."""

    async def _trong_vong_lap_rieng():
        # Tác vụ thấy vòng lặp đang chạy thì tự mở luồng và vòng lặp mới, nên hai lượt chồng nhau không dùng chung vòng lặp.
        return check_lead_officer_history_task.run()

    try:
        ket = await asyncio.to_thread(lambda: asyncio.run(_trong_vong_lap_rieng()))
    except LeadOfficerHistoryUnhealthy as loi:
        return str(loi).split(": ")[1].split(",")[0]
    assert ket == {"status": "ok"}
    return "dat"


async def doi_soat(*, ghi=True, ten="Người đối soát") -> service.ReconcileResult:
    """Chạy ``main()`` thật của script trong luồng riêng, đối số đi qua đúng phép kiểm của nó."""
    doi_so = ["--closed-by", ten]
    if ghi:
        doi_so += ["--apply", "--database", "qlts_test"]
        os.environ[script.APPLY_FLAG] = "1"
    try:
        args = script.parse_args(doi_so)
    finally:
        os.environ.pop(script.APPLY_FLAG, None)
    return await asyncio.to_thread(lambda: asyncio.run(script.main(args)))


async def khoang(db):
    """Mọi khoảng ngừng ghi: (lý do, đã đóng chưa)."""
    dong = [(g.reason, g.to_at is not None) for g in (await db.execute(select(GAP).order_by(GAP.id))).scalars()]
    await db.commit()
    return dong


async def dieu_khien(db):
    dong = (await db.execute(select(CONTROL.t0, CONTROL.last_ok_at, CONTROL.trigger_mark))).one()
    await db.commit()
    return dong


async def day_so(db):
    """Vị trí hai dãy số cấp mã: tiến là đã chạy câu chèn, hoàn tác cũng không lùi lại."""
    dong = [
        tuple((await db.execute(text(f"SELECT last_value, is_called FROM {day}"))).one())
        for day in ("lead_officer_history_id_seq", "kpi_history_gap_id_seq")
    ]
    await db.commit()
    return dong


async def dem_so(db):
    so = await db.scalar(select(func.count()).select_from(H))
    await db.commit()
    return so


# ── kiểm mỗi đêm ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_so_khop_thi_dat_va_doi_moc_lan_dat_gan_nhat(db, so):
    truoc = await dieu_khien(db)
    await giao(db, so.em[0], so.b)
    assert await kiem_dem() == "dat"
    sau = await dieu_khien(db)
    assert sau.last_ok_at > truoc.last_ok_at and (sau.t0, sau.trigger_mark) == (truoc.t0, truoc.trigger_mark)
    assert await khoang(db) == []


async def test_dau_hieu_doi_thi_dem_nao_cung_do_du_so_van_khop(db, so):
    """Tắt rồi bật lại, không ai đổi người lúc ấy: sổ khớp từng dòng, nhưng không ai biết chắc điều đó nếu chỉ nhìn sổ. Kiểm đêm không
    được tự nhận dấu hiệu mới."""
    truoc = await dieu_khien(db)
    await sql(db, TAT, BAT)
    assert (await repo.count_leads_not_matching_last_row(db), await repo.count_leads_with_broken_chain(db)) == (0, 0), "tiền đề"
    await db.commit()
    for _ in range(3):
        assert await kiem_dem() == service.REASON_WRITER_CHANGED
    assert await dieu_khien(db) == truoc
    assert await khoang(db) == [(service.REASON_WRITER_CHANGED, False)]


@pytest.mark.parametrize("pha", [
    TAT,
    MUC_THUONG,
    "DROP TRIGGER trg_lead_officer_history ON lead",
    "CREATE OR REPLACE FUNCTION lead_officer_history_write() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END'",
    "ALTER FUNCTION lead_officer_history_write() SECURITY DEFINER",
])
async def test_moi_cach_dung_vao_bo_ghi_deu_do(db, so, pha):
    await sql(db, pha)
    assert await kiem_dem() == service.REASON_WRITER_CHANGED


async def test_khoang_ngung_ghi_lui_mot_ngay_truoc_lan_dat_gan_nhat(db, so):
    truoc = await dieu_khien(db)
    await sql(db, TAT, BAT)
    await kiem_dem()
    g = (await db.execute(select(GAP))).scalar_one()
    assert g.from_at == truoc.last_ok_at - timedelta(days=1) and g.from_at < truoc.last_ok_at < g.detected_at
    assert (g.to_at, g.closed_by) == (None, None)


async def test_dong_cuoi_khac_em_thi_do_kem_so_em(db, so):
    await giao(db, so.em[0], so.b)
    await sql(db, "DELETE FROM lead_officer_history WHERE lead_id = :em AND source = 'trigger' AND officer_id = :b", em=so.em[0], b=so.b)
    await sql(db, "DELETE FROM lead_officer_history WHERE lead_id = :em", em=so.em[1])
    with pytest.raises(LeadOfficerHistoryUnhealthy, match="lead_mismatch, 2 em lệch"):
        check_lead_officer_history_task.run()
    assert await khoang(db) == [(service.REASON_LEAD_MISMATCH, False)]


async def test_mat_dong_giua_chuoi_thi_do(db, so):
    await giao(db, so.em[0], so.b)
    mat = await db.scalar(select(func.max(H.id)))
    await giao(db, so.em[0], None)
    await sql(db, "DELETE FROM lead_officer_history WHERE id = :mat", mat=mat)
    assert await repo.count_leads_not_matching_last_row(db) == 0, "tiền đề: dòng cuối vẫn khớp"
    await db.commit()
    assert await kiem_dem() == service.REASON_CHAIN_BROKEN


async def test_em_tao_sau_moc_ma_mat_dong_dau_tien_thi_do(db, so):
    """Em không có dòng chụp nào để đứng trước: dòng đầu tiên lại là dòng SỬA thì dòng tạo đã mất."""
    moi = await them_em(db, so.dv, so.a, 7)
    await db.commit()
    await giao(db, moi, so.b)
    await sql(db, "DELETE FROM lead_officer_history WHERE lead_id = :em AND prev_unit_id IS NULL", em=moi)
    assert await kiem_dem() == service.REASON_CHAIN_BROKEN


async def test_em_co_tu_truoc_moc_bi_xoa_cung_roi_nap_lai_thi_do_toi_khi_doi_soat(db, so):
    """Xoá em là xoá luôn dòng chụp (khoá ngoại CASCADE); nạp lại thì em chỉ còn một dòng trông như vừa được tạo."""
    em = so.em[2]
    await sql(
        db, f"CREATE TEMP TABLE cuu ON COMMIT DROP AS SELECT * FROM lead WHERE id = {em}", f"DELETE FROM lead WHERE id = {em}",
        "INSERT INTO lead SELECT * FROM cuu",
    )
    assert await repo.count_leads_not_matching_last_row(db) == 0, "tiền đề: dòng cuối vẫn khớp"
    await db.commit()
    assert await kiem_dem() == service.REASON_CHAIN_BROKEN
    assert (await doi_soat()).closed
    assert await kiem_dem() == "dat"


@pytest.mark.parametrize("nap_lai, mong", [
    # Hai lần giao đã mất. Dòng chụp mang mã MỚI, lớn hơn dòng trigger của lần nạp lại em, nhưng giờ của nó vẫn là T0.
    ("INSERT INTO lead_officer_history (lead_id, officer_id, unit_id, effective_at, source) "
     "SELECT lead_id, officer_id, unit_id, effective_at, source FROM so_cu WHERE source = 'snapshot'", service.REASON_CHAIN_BROKEN),
    # Nạp lại trọn sổ của em, bỏ dòng trigger ghi lúc nạp lại em: không mất gì.
    ("WITH bo AS (DELETE FROM lead_officer_history WHERE lead_id IN (SELECT id FROM cuu)) INSERT INTO lead_officer_history SELECT * FROM so_cu",
     "dat"),
], ids=["chi_dong_chup", "tron_so_cua_em"])
async def test_nap_lai_em_da_doi_nguoi_thi_phai_nap_lai_tron_so_cua_em(db, so, nap_lai, mong):
    em = so.em[2]
    await giao(db, em, so.b)
    await giao(db, em, so.a)
    await sql(
        db, f"CREATE TEMP TABLE cuu ON COMMIT DROP AS SELECT * FROM lead WHERE id = {em}",
        f"CREATE TEMP TABLE so_cu ON COMMIT DROP AS SELECT * FROM lead_officer_history WHERE lead_id = {em}",
        f"DELETE FROM lead WHERE id = {em}", "INSERT INTO lead SELECT * FROM cuu", nap_lai,
    )
    assert await repo.count_leads_not_matching_last_row(db) == 0, "tiền đề: dòng cuối vẫn khớp"
    await db.commit()
    assert await kiem_dem() == mong


async def test_em_moi_mang_ma_nho_hon_em_da_co_o_moc_thi_dat(db, officer_user, seeded_dependencies):
    """Trước mốc có em chèn thẳng một mã cao hơn dãy số: các em tạo sau mốc mang mã thấp hơn mã ấy mà vẫn là em mới."""
    dv = seeded_dependencies["unit_id"]
    cao = await them_em(db, dv, officer_user.id, 1, id=900001)
    await lam_moc_t0(db)
    moi = await them_em(db, dv, officer_user.id, 2)
    await db.commit()
    assert moi < cao, "tiền đề"
    assert await kiem_dem() == "dat"


async def test_em_tao_sau_moc_binh_thuong_thi_dat(db, so):
    moi = await them_em(db, so.dv, None, 7)
    await db.commit()
    await giao(db, moi, so.b)
    assert await kiem_dem() == "dat"


async def test_dong_nap_lich_su_khong_lam_do(db, so):
    """Dòng nạp đứng trước mốc và không mang ``prev_*``: không thuộc chuỗi phải kiểm."""
    db.add(H(
        lead_id=so.em[0], officer_id=so.b, unit_id=so.dv, effective_at=datetime(2026, 6, 1, tzinfo=timezone.utc), source="backfill",
        source_row_key="assignment_log:1",
    ))
    await db.commit()
    assert await kiem_dem() == "dat"


async def test_so_da_khop_ma_con_khoang_mo_thi_van_do(db, so):
    db.add(GAP(from_at=await repo.clock_now(db), detected_at=await repo.clock_now(db), reason="thu"))
    await db.commit()
    truoc = await dieu_khien(db)
    assert await kiem_dem() == service.REASON_GAP_STILL_OPEN
    assert await dieu_khien(db) == truoc


# ── đối soát ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("dem_thay_truoc", [False, True])
async def test_tat_bo_ghi_doi_a_sang_b_bat_lai_b_sang_c_roi_doi_soat(db, so, dem_thay_truoc):
    """Cảnh khó nhất: dòng cuối đã khớp trở lại, chỉ dấu hiệu và chuỗi còn nói lên chỗ mất. Đối soát chạy trước lượt kiểm đêm thì phải
    tự mở khoảng, nếu không chỗ mất ấy không ai biết nữa."""
    truoc = await dieu_khien(db)
    await mat_dong(db, so.em[0], so.b)
    if dem_thay_truoc:
        assert await kiem_dem() == service.REASON_WRITER_CHANGED
    await giao(db, so.em[0], None)

    ket = await doi_soat()
    assert ket.closed and ket.snapshot_rows == 3 and ket.from_at == truoc.last_ok_at - timedelta(days=1)
    assert await khoang(db) == [(service.REASON_WRITER_CHANGED, True)]
    g = (await db.execute(select(GAP))).scalar_one()
    assert g.closed_by == "Người đối soát"
    sau = await dieu_khien(db)
    assert sau.trigger_mark == await repo.read_trigger_mark(db) != truoc.trigger_mark
    assert sau.last_ok_at == g.to_at and sau.t0 == truoc.t0
    chup = (await db.execute(select(H.lead_id, H.officer_id, H.unit_id).where(H.effective_at == g.to_at).order_by(H.lead_id))).all()
    assert [tuple(r) for r in chup] == [(so.em[0], None, so.dv), (so.em[1], so.a, so.dv), (so.em[2], so.a, so.dv)]
    await db.commit()

    # Chỗ đứt nằm trước dòng chụp nên không hỏi lại; khoảng vẫn nằm đó.
    assert await kiem_dem() == "dat"
    assert await khoang(db) == [(service.REASON_WRITER_CHANGED, True)]
    await giao(db, so.em[0], so.a)
    assert await kiem_dem() == "dat"


async def test_khong_co_gi_de_doi_soat_thi_khong_ghi_gi(db, so):
    truoc = (await dem_so(db), await dieu_khien(db))
    assert not (await doi_soat()).closed
    assert (await dem_so(db), await dieu_khien(db)) == truoc and await khoang(db) == []


@pytest.mark.parametrize("ghi", [False, True])
@pytest.mark.parametrize("bang", ["payment", "lead"])
async def test_khong_co_gi_de_doi_soat_thi_ghi_that_cung_khong_cho_ai(db, so, monkeypatch, bang, ghi):
    """Bảng học phí đang bị giữ trọn, hoặc có người đang ghi em: chạy thử không vướng thì ghi thật cũng không được vướng."""
    monkeypatch.setattr(repo, "LOCK_TIMEOUT", "300ms")
    async with AsyncSessionLocal() as dang_giu:
        if bang == "payment":
            await dang_giu.execute(text("LOCK TABLE payment IN ACCESS EXCLUSIVE MODE"))
        else:
            await dang_giu.execute(text("UPDATE lead SET assigned_officer_id = :b WHERE id = :em"), {"b": so.b, "em": so.em[0]})
        assert not (await doi_soat(ghi=ghi)).closed
        await dang_giu.rollback()


@pytest.mark.parametrize("ghi", [False, True])
@pytest.mark.parametrize("lui, duoi_kip", [
    pytest.param(
        "UPDATE lead_officer_history SET effective_at = effective_at + interval '1 hour' WHERE prev_officer_id IS NOT NULL",
        "UPDATE lead_officer_history SET effective_at = effective_at - interval '1 hour' WHERE prev_officer_id IS NOT NULL", id="lan_giao",
    ),
    pytest.param(
        "UPDATE kpi_history_gap SET from_at = from_at + interval '30 days'",
        "UPDATE kpi_history_gap SET from_at = from_at - interval '30 days'", id="khoang_dang_mo",
    ),
])
async def test_dong_ho_vua_lui_thi_doi_soat_doi_toi_khi_duoi_kip(db, so, lui, duoi_kip, ghi):
    """Mốc trong sổ mang giờ của đồng hồ chạy nhanh, rồi đồng hồ được chỉnh về. Đóng khoảng lúc này thì dòng chụp của MỌI em phải mang giờ ở
    tương lai, và đè lên mọi lần giao từ nay tới giờ ấy. Lùi các mốc về đúng bằng khoảng lệch là cảnh đồng hồ đã đuổi kịp."""
    await giao(db, so.em[0], so.b)
    await mat_dong(db, so.em[1], so.b)
    assert await kiem_dem() == service.REASON_WRITER_CHANGED
    await sql(db, lui)
    truoc = (await dem_so(db), await dieu_khien(db), await khoang(db), await day_so(db))
    with pytest.raises(BusinessRuleViolation, match=r"Đồng hồ CSDL đang chậm \d+ giây so với mốc muộn nhất của sổ"):
        await doi_soat(ghi=ghi)
    assert (await dem_so(db), await dieu_khien(db), await khoang(db), await day_so(db)) == truoc

    await sql(db, duoi_kip)
    ket = await doi_soat(ghi=ghi)
    assert ket.closed and so.em[0] in {x.lead_id for x in ket.assignments}, "lần giao ấy phải nằm trong khoảng"
    if ghi:
        await giao(db, so.em[2], so.b)
        assert await kiem_dem() == "dat", "em khác được giao ngay sau lượt đối soát"


async def test_dong_ho_lui_trong_luc_dang_doi_soat_thi_khong_dong(db, so, monkeypatch, capsys):
    """Giờ đóng khoảng đã chốt, chụp lại xong thì đồng hồ mới lùi: ghi xong mà đồng hồ còn đứng trước giờ ấy thì lần giao kế tiếp nằm trước
    dòng chụp. Đã hoàn tác thì cũng không được để lại lời nào nói là đã đối soát."""
    await mat_dong(db, so.em[0], so.b)
    gio_that, chup_that, lech = repo.clock_now, repo.insert_snapshot_of_every_lead, [timedelta(0)]

    async def dong_ho(phien):
        return await gio_that(phien) - lech[0]

    async def chup_xong_thi_lui(phien, luc):
        so_dong = await chup_that(phien, luc)
        lech[0] = timedelta(minutes=1)
        return so_dong

    monkeypatch.setattr(repo, "clock_now", dong_ho)
    monkeypatch.setattr(repo, "insert_snapshot_of_every_lead", chup_xong_thi_lui)
    truoc = (await dem_so(db), await dieu_khien(db), await khoang(db))
    with structlog.testing.capture_logs() as nhat_ky:
        with pytest.raises(BusinessRuleViolation, match=r"Đồng hồ CSDL đang chậm \d+ giây so với mốc muộn nhất của sổ"):
            await doi_soat()
    assert lech[0], "tiền đề: đã chụp lại rồi mới lùi"
    assert (await dem_so(db), await dieu_khien(db), await khoang(db)) == truoc
    assert nhat_ky == [] and "ĐÃ GHI" not in capsys.readouterr().out


async def test_dong_ho_lui_sau_khi_doi_soat_xong_thi_kiem_dem_do_va_dong_lai_duoc(db, so):
    """Không chặn được từ trước, nên phải lộ ra. Cộng một giờ vào mọi mốc là cảnh đồng hồ lùi một giờ; trừ lại là cảnh nó đã đuổi kịp."""
    doi_moi_moc = (
        "UPDATE lead_officer_history SET effective_at = effective_at + CAST(:lech AS interval)",
        "UPDATE kpi_history_gap SET from_at = from_at + CAST(:lech AS interval), to_at = to_at + CAST(:lech AS interval)",
        "UPDATE kpi_history_control SET last_ok_at = last_ok_at + CAST(:lech AS interval)",
    )
    await mat_dong(db, so.em[0], so.b)
    lan_1 = await doi_soat()
    for cau in doi_moi_moc:
        await db.execute(text(cau), {"lech": timedelta(hours=1)})
    await db.commit()
    await giao(db, so.em[1], so.b)
    assert await kiem_dem() == service.REASON_LEAD_MISMATCH
    with pytest.raises(BusinessRuleViolation, match="Đồng hồ CSDL đang chậm"):
        await doi_soat()

    for cau in doi_moi_moc:
        await db.execute(text(cau), {"lech": -timedelta(hours=1)})
    await db.commit()
    lan_2 = await doi_soat()
    assert lan_2.closed and lan_2.from_at < lan_1.to_at, "khoảng mới phải trùm qua lúc đồng hồ lùi"
    assert so.em[1] in {x.lead_id for x in lan_2.assignments}
    assert await kiem_dem() == "dat"


async def test_su_co_lan_hai_khoang_cu_con_nguyen(db, so):
    await mat_dong(db, so.em[0], so.b)
    lan_1 = await doi_soat()
    await mat_dong(db, so.em[1], so.b)
    lan_2 = await doi_soat()
    cu, moi = (await db.execute(select(GAP).order_by(GAP.id))).scalars().all()
    assert (cu.from_at, cu.to_at) == (lan_1.from_at, lan_1.to_at) and (moi.from_at, moi.to_at) == (lan_2.from_at, lan_2.to_at)
    await db.commit()
    assert await kiem_dem() == "dat"


@pytest.mark.parametrize("pha, noi", [
    (TAT, "luôn bật"),
    (MUC_THUONG, "luôn bật"),
    ("DROP TRIGGER trg_lead_officer_history ON lead", "không có trigger"),
    (
        "CREATE OR REPLACE TRIGGER trg_lead_officer_history AFTER UPDATE OF assigned_officer_id, unit_id ON lead "
        "FOR EACH ROW EXECUTE FUNCTION lead_officer_history_write()",
        "trigger khác định nghĩa",
    ),
    (
        "CREATE OR REPLACE FUNCTION lead_officer_history_write() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END'",
        "hàm ghi sổ khác định nghĩa",
    ),
    ("ALTER FUNCTION lead_officer_history_write() SECURITY DEFINER", "hàm ghi sổ khác định nghĩa"),
])
async def test_bo_ghi_chua_dung_nguyen_ban_thi_khong_dong_duoc(db, so, pha, noi):
    await sql(db, pha)
    await kiem_dem()
    truoc = (await dem_so(db), await dieu_khien(db))
    with pytest.raises(BusinessRuleViolation, match=noi):
        await doi_soat()
    assert (await dem_so(db), await dieu_khien(db)) == truoc
    assert await khoang(db) == [(service.REASON_WRITER_CHANGED, False)]


async def test_ham_bi_thay_giua_luc_kiem_va_luc_chup_thi_dem_sau_phai_do(db, so, monkeypatch):
    """Khoá bảng ``lead`` không chặn ``CREATE OR REPLACE FUNCTION`` của phiên khác."""
    await mat_dong(db, so.em[0], so.b)
    chup_that = repo.insert_snapshot_of_every_lead

    async def thay_ham_roi_chup(phien, luc):
        async with AsyncSessionLocal() as phien_khac:
            await sql(
                phien_khac,
                "CREATE OR REPLACE FUNCTION lead_officer_history_write() RETURNS trigger LANGUAGE plpgsql "
                "AS 'BEGIN RETURN NULL; END'",
            )
        return await chup_that(phien, luc)

    monkeypatch.setattr(repo, "insert_snapshot_of_every_lead", thay_ham_roi_chup)
    async with AsyncSessionLocal() as s:
        ket = await service.reconcile(s, closed_by="Người đối soát", apply=True)
        await s.commit()
    assert ket.closed
    assert await repo.find_writer_faults(db) == ["hàm ghi sổ khác định nghĩa"], "tiền đề: hàm đã bị thay"
    await db.commit()
    assert await kiem_dem() == service.REASON_WRITER_CHANGED


async def test_in_dung_em_nop_hoc_phi_va_lan_giao_nam_trong_khoang(db, so, capsys):
    """Mốc đạt gần nhất cách đây 2 ngày nên khoảng bắt đầu cách đây 3 ngày."""
    bay_gio = datetime.now(timezone.utc)
    pt = models.PaymentMethod(code="tien_mat", name="Tiền mặt")
    db.add(pt)
    await db.flush()

    async def nop(em, ngay_truoc, loai="tuition", huy=False, ky=1):
        hs = models.AdmissionProfile(
            lead_id=em, status="submitted", citizen_id=f"{em:012d}", academic_year=2026, version=1, applied_rules={}
        )
        db.add(hs)
        await db.flush()
        phi = models.Fee(
            admission_profile_id=hs.id, fee_type=loai, academic_year=2026, base_amount=Decimal(100), final_amount=Decimal(100),
            semester_no=ky if loai == "tuition" else None, calculated_at=bay_gio,
        )
        db.add(phi)
        await db.flush()
        hd = models.Invoice(
            fee_id=phi.id, invoice_number=f"HD{em}", installment_no=1, amount=Decimal(100), due_date=bay_gio.date()
        )
        db.add(hd)
        await db.flush()
        phieu = models.Payment(
            invoice_id=hd.id, method_id=pt.id, amount=Decimal(100), status="verified", created_by_id=so.a,
            payment_date=bay_gio - timedelta(days=ngay_truoc),
        )
        db.add(phieu)
        await db.flush()
        for kieu, so_tien in [("payment", 100)] + ([("reversal", -100)] if huy else []):
            db.add(models.PaymentTransaction(
                fee_id=phi.id, payment_id=phieu.id, transaction_type=kieu, amount=Decimal(so_tien), balance_before=Decimal(0),
                balance_after=Decimal(0),
            ))
        await db.flush()

    trong, ngoai, da_huy = so.em
    ky_hai = await them_em(db, so.dv, so.a, 9)
    le_phi = await them_em(db, so.dv, so.a, 8)
    await nop(trong, 1)
    await nop(ngoai, 10)
    await nop(da_huy, 1, huy=True)
    await nop(le_phi, 1, loai="application")
    await nop(ky_hai, 1, ky=2)
    await db.commit()
    await mat_dong(db, trong, so.b)
    await giao(db, trong, so.a)
    await giao(db, ngoai, None)

    ket = await doi_soat()
    assert ket.paid_lead_ids == [trong]
    # Lượt tạo ``le_phi`` và lượt đổi cuối của ``trong`` có dòng; lượt đổi lúc bộ ghi tắt thì không; dòng về trống người không phải giao.
    assert [(x.lead_id, x.officer_id) for x in ket.assignments[-2:]] == [(le_phi, so.a), (trong, so.a)]
    ra = capsys.readouterr().out
    assert "ĐÃ GHI" in ra and f"kỳ 1 trong khoảng (1): {trong}" in ra and "Em 0" not in ra and "0988" not in ra

    def gio_vn(luc):
        return luc.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M") + " (+07:00)"

    assert f"Khoảng ngừng ghi: {gio_vn(ket.from_at)} tới {gio_vn(ket.to_at)}, lý do" in ra
    cuoi = ket.assignments[-1]
    assert f"em {cuoi.lead_id} cho người {cuoi.officer_id} lúc {gio_vn(cuoi.effective_at)}" in ra and "+00:00" not in ra


# ── chốt của script ──────────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("dem_thay_truoc", [False, True])
async def test_chay_thu_noi_dung_nhung_gi_se_ghi_ma_khong_chay_cau_ghi_nao(db, so, capsys, dem_thay_truoc):
    """Ghi rồi hoàn tác không phải là không ghi: dãy số vẫn tiến, dù chưa ai cho phép ghi."""
    await mat_dong(db, so.em[0], so.b)
    if dem_thay_truoc:
        await kiem_dem()
    await giao(db, so.em[1], so.b)
    truoc = (await dem_so(db), await dieu_khien(db), await khoang(db), await day_so(db))
    thu = await doi_soat(ghi=False)
    assert (await dem_so(db), await dieu_khien(db), await khoang(db), await day_so(db)) == truoc
    ra = capsys.readouterr().out
    assert "CHẠY THỬ, không ghi gì" in ra and "Sẽ chụp lại 3 em" in ra and "Đã chụp" not in ra

    that = await doi_soat()
    assert (thu.closed, thu.reason, thu.from_at, thu.snapshot_rows, thu.paid_lead_ids, thu.assignments) == (
        True, that.reason, that.from_at, that.snapshot_rows, that.paid_lead_ids, that.assignments
    )
    assert [x.lead_id for x in thu.assignments][-1:] == [so.em[1]]
    assert "ĐÃ GHI" in capsys.readouterr().out


@pytest.mark.parametrize("ghi", [False, True])
async def test_ten_nguoi_doi_soat_dai_qua_cot_thi_chay_thu_cung_dung(db, so, ghi):
    """Chạy thử nói "sẽ chụp lại" mà ghi thật hỏng ở câu chèn là chạy thử nói sai."""
    await mat_dong(db, so.em[0], so.b)
    with pytest.raises(BusinessRuleViolation, match="dài 101 ký tự, sổ chỉ chứa được 100"):
        await doi_soat(ghi=ghi, ten="ẵ" * 101)
    assert await khoang(db) == []
    assert (await doi_soat(ghi=ghi, ten=f"  {'ẵ' * 100}  ")).closed


@pytest.mark.parametrize("doi_so, co, ma", [
    (["--apply", "--database", "qlts_test"], None, 2),
    (["--apply", "--database", "qlts_test"], "true", 2),
    (["--apply"], "1", 2),
    (["--apply", "--database", "qlts_khac"], "1", 1),
    (["--closed-by", "  "], None, 1),
    ([], None, 0),
])
async def test_ma_thoat_cua_lenh_that(db, so, doi_so, co, ma):
    """Chạy đúng lệnh trong tiến trình con. Thiếu một tầng cho phép, sai tên CSDL, hay lỗi nghiệp vụ đều thoát khác 0 và không ghi."""
    await mat_dong(db, so.em[0], so.b)
    truoc = (await dem_so(db), await dieu_khien(db), await day_so(db))
    env = {k: v for k, v in os.environ.items() if k != script.APPLY_FLAG}
    if co is not None:
        env[script.APPLY_FLAG] = co
    p = await asyncio.create_subprocess_exec(
        sys.executable, "scripts/reconcile_lead_officer_history.py", "--closed-by", "Người đối soát", *doi_so, cwd=str(GOC), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    ra, _ = await asyncio.wait_for(p.communicate(), 120)
    assert p.returncode == ma, ra.decode()[-2000:]
    assert (await dem_so(db), await dieu_khien(db), await day_so(db)) == truoc and await khoang(db) == []


async def test_mat_hang_dieu_khien_thi_ca_hai_duong_deu_dung(db, so):
    await sql(db, "DELETE FROM kpi_history_control")
    with pytest.raises(BusinessRuleViolation, match="kpi_history_control"):
        check_lead_officer_history_task.run()
    with pytest.raises(BusinessRuleViolation, match="kpi_history_control"):
        await doi_soat()


async def test_khong_o_muc_read_committed_thi_dung(db, so):
    """Ở mức cao hơn, câu đọc sau khoá vẫn thấy ảnh chụp cũ, nên khoá không còn tác dụng."""
    async with AsyncSessionLocal() as s:
        await s.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        with pytest.raises(BusinessRuleViolation, match="READ COMMITTED"):
            await repo.lock_history_control(s)
        await s.rollback()


class _DaHenChayLai(Exception):
    pass


def _bat_hen_chay_lai(monkeypatch) -> list:
    """Thay ``retry`` của tác vụ: ghi lại lỗi nào được hẹn chạy lại."""
    da_hen = []

    def _hen(*_args, **tham_so):
        da_hen.append(type(tham_so.get("exc")))
        return _DaHenChayLai()

    monkeypatch.setattr(check_lead_officer_history_task, "retry", _hen)
    return da_hen


async def test_loi_csdl_thi_tac_vu_hen_chay_lai(db, so, monkeypatch):
    da_hen = _bat_hen_chay_lai(monkeypatch)

    async def _mat_ket_noi(_db):
        raise DBAPIError("SELECT 1", {}, Exception("mất kết nối"))

    monkeypatch.setattr(service, "run_nightly_check", _mat_ket_noi)
    with pytest.raises(_DaHenChayLai):
        check_lead_officer_history_task.run()
    assert da_hen == [DBAPIError]


async def test_so_co_loi_thi_tac_vu_khong_hen_chay_lai(db, so, monkeypatch):
    da_hen = _bat_hen_chay_lai(monkeypatch)
    await mat_dong(db, so.em[0], so.b)
    with pytest.raises(LeadOfficerHistoryUnhealthy):
        check_lead_officer_history_task.run()
    assert da_hen == []


async def test_lich_chay_moi_dem():
    from app.celery_app import celery_app

    lich = celery_app.conf.beat_schedule["check-lead-officer-history-nightly"]
    assert lich["task"] == check_lead_officer_history_task.name and lich["task"] in celery_app.tasks
    assert (lich["schedule"].hour, lich["schedule"].minute, lich["schedule"].day_of_week) == ({1}, {15}, set(range(7)))
