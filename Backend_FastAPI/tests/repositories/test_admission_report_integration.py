"""Integration tests for the weekly admission report (service + repository + DB).

Resolution here uses the **offering fallback** tier (lead.offering → major) so the
seed stays light — no admission_path / method / criteria / subject-group chain.
The deep multi-NV resolver tiers are covered by the pure unit tests.

Each test uses a UNIQUE academic_year so a ``report(year)`` call never sees another
test's rows (the shared test DB is not rolled back per-test).
"""

import itertools
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.models.pipeline import StatusTypeEnum
from app.repositories.admission_report_repository import (
    UNRESOLVED,
    AdmissionReportRepository,
)
from app.services.admission_report_service import VN_TZ, AdmissionReportService
from app.utils.exceptions import BusinessRuleViolation, ValidationError

pytestmark = pytest.mark.asyncio

_seq = itertools.count(1)
_year_seq = itertools.count(2050)


def _admin() -> models.User:
    return models.User(role="admin", unit_id=None)


def _manager(unit_id: int) -> models.User:
    return models.User(role="manager", unit_id=unit_id)


async def _seed_catalog(
    db: AsyncSession, year: int, unit_id: int, *, quota=None, active=True
):
    n = next(_seq)
    major = models.MajorProgram(
        name=f"Ngành {n}",
        code=f"RPT{n:05d}",
        degree_level="Cao đẳng",
        unit_id=unit_id,
        is_active=active,
    )
    db.add(major)
    await db.flush()
    offering = models.ProgramOffering(
        offering_type="Chính quy", program_id=major.id, is_active=active
    )
    db.add(offering)
    await db.flush()
    db.add(
        models.OfferingAcademicInfo(
            academic_year=year, offering_id=offering.id, annual_admission_quota=quota
        )
    )
    db.add(
        models.OfferingAdmissionRound(
            academic_year=year,
            round_code="DOT_TEST",
            round_name="Đợt test",
            start_date=date(year, 1, 1),
            end_date=date(year, 12, 31),
            is_active=True,
        )
    )
    await db.flush()
    return major, offering


async def _seed_lead_profile(
    db, deps, year, offering_id, officer_id, *, created_at, deleted=False, unit_id=None
):
    n = next(_seq)
    lead = models.Lead(
        full_name=f"RPT Lead {n}",
        phone=f"08{n:08d}",
        email=f"rpt_{n}@t.com",
        source="website",
        unit_id=unit_id or deps["unit_id"],
        consultation_status_id=deps["initial_status_id"],
        status="new",
        offering_id=offering_id,
        assigned_officer_id=officer_id,
        created_at=created_at,
        deleted_at=datetime.now(timezone.utc) if deleted else None,
    )
    db.add(lead)
    await db.flush()
    profile = models.AdmissionProfile(
        lead_id=lead.id,
        status="submitted",
        citizen_id=f"{n:012d}",
        version=1,
        applied_rules={},
        academic_year=year,
        uses_choice_engine=False,
    )
    db.add(profile)
    await db.flush()
    return lead, profile


async def _seed_history(db, profile_id, to_status, occurred_at, from_status="draft"):
    db.add(
        models.AdmissionProfileStatusHistory(
            profile_id=profile_id,
            from_status=from_status,
            to_status=to_status,
            occurred_at=occurred_at,
            transitioned_by_role="system",
            actor_actual_role="system",
            effective_transition_role="system",
        )
    )
    await db.flush()


async def _seed_fee(db, profile_id, year, fee_type="application"):
    fee = models.Fee(
        admission_profile_id=profile_id,
        fee_type=fee_type,
        academic_year=year,
        base_amount=Decimal("1000000"),
        final_amount=Decimal("1000000"),
        semester_no=(1 if fee_type == "tuition" else None),
        calculated_at=datetime.now(timezone.utc),
    )
    db.add(fee)
    await db.flush()
    return fee


async def _add_txn(db, fee_id, ttype, amount, created_at):
    db.add(
        models.PaymentTransaction(
            fee_id=fee_id,
            transaction_type=ttype,
            amount=Decimal(amount),
            balance_before=Decimal("0"),
            balance_after=Decimal("0"),
            created_at=created_at,
        )
    )
    await db.flush()


def _week(year: int):
    anchor = date(year, 6, 17)
    _, win = AdmissionReportService._compute_week(anchor)
    return anchor, win


def _find(rows, key):
    return next((r for r in rows if r.group_key == key), None)


async def test_weekly_report_major_end_to_end(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=2),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=2))
    fee = await _seed_fee(db, profile.id, year)
    await _add_txn(db, fee.id, "payment", "1000000", win.start + timedelta(days=3))
    await _add_txn(db, fee.id, "refund", "-200000", win.start + timedelta(days=3))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )

    row = _find(resp.rows, major.id)
    assert row is not None, "major row must be present"
    assert row.lead.new_in_week == 1
    assert row.admission.submitted_in_week == 1
    assert row.admission.submitted_cumulative == 1
    assert row.finance.gross_in_week == Decimal("1000000")
    assert row.finance.refund_in_week == Decimal("200000")
    assert row.finance.net_in_week == Decimal("800000")
    assert row.finance.application_net_in_week == Decimal("800000")
    assert row.finance.net_cumulative == Decimal("800000")
    assert row.admission.profiles_total == 1
    assert row.finance.profiles_paid == 1
    assert resp.data_quality.total_profiles == 1
    assert resp.totals.finance.net_in_week == Decimal("800000")
    assert resp.week.week_start == win.start.date()


async def _seed_tuition_payment_recognized(
    db, fee, recognized_major_id, amount, created_at, created_by_id
):
    """Tuition payment verified với ``recognized_major_id`` (ngành lúc thu) +
    PaymentTransaction link — mô phỏng kế toán đã thu học phí cho một ngành."""
    from sqlalchemy import select as _sel
    method = (
        await db.execute(
            _sel(models.PaymentMethod).where(models.PaymentMethod.code == "cash")
        )
    ).scalars().first()
    if method is None:
        method = models.PaymentMethod(
            code="cash", name="Tiền mặt", is_online=False, is_active=True
        )
        db.add(method)
        await db.flush()
    n = next(_seq)
    invoice = models.Invoice(
        fee_id=fee.id,
        invoice_number=f"RPTINV-{n}",
        installment_no=1,
        amount=Decimal(amount),
        paid_amount=Decimal(amount),
        penalty_amount=Decimal("0"),
        status="paid",
        due_date=date(2050, 9, 30),
        issued_at=created_at,
    )
    db.add(invoice)
    await db.flush()
    payment = models.Payment(
        invoice_id=invoice.id,
        method_id=method.id,
        amount=Decimal(amount),
        status="verified",
        created_by_id=created_by_id,
        recognized_major_id=recognized_major_id,
        verified_at=created_at,
        payment_date=created_at,
    )
    db.add(payment)
    await db.flush()
    db.add(
        models.PaymentTransaction(
            payment_id=payment.id,
            fee_id=fee.id,
            transaction_type="payment",
            amount=Decimal(amount),
            balance_before=Decimal("0"),
            balance_after=Decimal(amount),
            created_at=created_at,
        )
    )
    await db.flush()
    return payment.id


async def _add_ledger_txn(db, fee_id, payment_id, ttype, amount, created_at):
    """PaymentTransaction (refund/reversal) LINK payment gốc — để finance_rows
    net theo recognized_major của payment gốc."""
    db.add(
        models.PaymentTransaction(
            payment_id=payment_id, fee_id=fee_id, transaction_type=ttype,
            amount=Decimal(amount), balance_before=Decimal("0"),
            balance_after=Decimal("0"), created_at=created_at,
        )
    )
    await db.flush()


async def test_export_revenue_sql_hk1_only_excludes_hk2(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Excel Doanh thu: _REVENUE_SQL CHỈ tính học phí HK1 (semester_no=1) — khớp
    contract + cột đếm hồ sơ (chỉ HK1). Blocker: thiếu semester_no=1 → HK2 lọt
    vào Doanh thu trong khi đếm chỉ HK1. Thực thi SQL THẬT (không mock)."""
    from app.services.admission_summary_export_service import (
        _REVENUE_SQL, _REVENUE_NULL,
    )
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=datetime.now(timezone.utc),
    )
    hk1_fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    # HK2 fee (semester_no=2) — KHÔNG được vào Doanh thu.
    hk2_fee = models.Fee(
        admission_profile_id=profile.id, fee_type="tuition",
        academic_year=year, base_amount=Decimal("3000000"),
        final_amount=Decimal("3000000"), semester_no=2,
        calculated_at=datetime.now(timezone.utc),
    )
    db.add(hk2_fee)
    await db.flush()
    now = datetime.now(timezone.utc)
    await _seed_tuition_payment_recognized(
        db, hk1_fee, major.id, "5000000", now, officer_id)
    await _seed_tuition_payment_recognized(
        db, hk2_fee, major.id, "3000000", now, officer_id)

    rows = (
        await db.execute(
            _REVENUE_SQL,
            {"year": year, "unit": None, "rev_null": _REVENUE_NULL},
        )
    ).mappings().all()
    total = sum(int(r["revenue"]) for r in rows)
    assert total == 5_000_000, (
        f"Doanh thu phải CHỈ HK1 (5M), HK2 (3M) bị loại; got {total}"
    )


async def test_export_revenue_sql_nets_reversal(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Excel _REVENUE_SQL net reversal THẬT (thực thi SQL, không mock): payment
    5M + reversal −2M (void lô) → Doanh thu 3M. Nếu bỏ 'reversal' khỏi
    transaction_type IN(...) → 5M (over-count)."""
    from app.services.admission_summary_export_service import (
        _REVENUE_SQL, _REVENUE_NULL,
    )
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=datetime.now(timezone.utc),
    )
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    now = datetime.now(timezone.utc)
    pay_id = await _seed_tuition_payment_recognized(
        db, fee, major.id, "5000000", now, officer_id)
    await _add_ledger_txn(db, fee.id, pay_id, "reversal", "-2000000", now)

    rows = (await db.execute(
        _REVENUE_SQL, {"year": year, "unit": None, "rev_null": _REVENUE_NULL},
    )).mappings().all()
    assert sum(int(r["revenue"]) for r in rows) == 3_000_000


async def test_export_revenue_sql_excludes_withdrawn(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """F13: học phí của hồ sơ withdrawal_pending (refund duyệt CHƯA post ledger)
    KHÔNG được tính doanh thu — khớp cột đếm hồ sơ (F13 zero). _REVENUE_SQL loại
    theo ap.status."""
    from app.services.admission_summary_export_service import (
        _REVENUE_SQL, _REVENUE_NULL,
    )
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=datetime.now(timezone.utc),
    )
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    await _seed_tuition_payment_recognized(
        db, fee, major.id, "9000000", datetime.now(timezone.utc), officer_id)
    # Chuyển hồ sơ sang withdrawal_pending (refund chưa post → không có ledger bù).
    async with db.begin_nested():
        p = await db.get(models.AdmissionProfile, profile.id)
        p.status = "withdrawal_pending"
    await db.flush()

    rows = (await db.execute(
        _REVENUE_SQL, {"year": year, "unit": None, "rev_null": _REVENUE_NULL},
    )).mappings().all()
    assert sum(int(r["revenue"]) for r in rows) == 0, (
        "học phí hồ sơ đang rút KHÔNG được là doanh thu (F13)"
    )


async def test_reversal_reduces_net_not_counted_as_refund(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Void lô tạo PaymentTransaction(type='reversal', số ÂM) → GIẢM net (in_week
    + cumulative) nhưng KHÔNG vào refund_in_week (reversal ≠ hoàn tiền) và KHÔNG
    vào gross_in_week (không phải thu mới). Blocker: trước đây _CASH_TYPES bỏ sót
    reversal → payment void vẫn nằm nguyên trong net."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=1))
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    pay_id = await _seed_tuition_payment_recognized(
        db, fee, major.id, "5000000", win.start + timedelta(days=2), officer_id,
    )
    # Void 2M (reversal âm) trong tuần — link payment gốc (recognized=major).
    await _add_ledger_txn(
        db, fee.id, pay_id, "reversal", "-2000000",
        win.start + timedelta(days=3),
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major",
        week_start=anchor,
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.finance.gross_in_week == Decimal("5000000")  # chỉ payment
    assert row.finance.refund_in_week == Decimal("0")  # reversal KHÔNG là refund
    assert row.finance.net_in_week == Decimal("3000000")  # 5 − 2 (reversal giảm)
    assert row.finance.net_cumulative == Decimal("3000000")
    assert row.finance.tuition_net_in_week == Decimal("3000000")
    assert row.finance.profiles_paid == 1  # net 3M > 0 → vẫn "đã đóng"


async def test_reversal_full_void_clears_profiles_paid(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Void SẠCH (reversal = −payment) → net 0 → profiles_paid = 0 (KHÔNG còn
    'đã đóng'). Trước fix: profiles_paid vẫn = 1 vì đếm theo 'có payment txn'."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=1))
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    pay_id = await _seed_tuition_payment_recognized(
        db, fee, major.id, "5000000", win.start + timedelta(days=2), officer_id)
    await _add_ledger_txn(
        db, fee.id, pay_id, "reversal", "-5000000",
        win.start + timedelta(days=3))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major",
        week_start=anchor)
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.finance.net_cumulative == Decimal("0")
    assert row.finance.profiles_paid == 0, "void sạch KHÔNG còn 'đã đóng'"


async def test_tuition_revenue_by_recognized_major_after_change(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """ĐỐI SOÁT A/B (đổi ngành): hồ sơ HIỆN ở ngành B, học phí đã THU khi còn ở
    ngành A → doanh thu tuition phải ở ngành A (lúc thu, bất biến), hồ sơ đếm ở
    ngành B. profiles_paid theo hồ sơ (B) — KHÔNG double-count."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major_a, _off_a = await _seed_catalog(db, year, unit_id)
    # major_b tạo thủ công (KHÔNG qua _seed_catalog để tránh tạo trùng
    # OfferingAdmissionRound cùng year — uq_offering_admission_round_year_code).
    _nb = next(_seq)
    major_b = models.MajorProgram(
        name=f"Ngành {_nb}", code=f"RPT{_nb:05d}",
        degree_level="Cao đẳng", unit_id=unit_id, is_active=True,
    )
    db.add(major_b)
    await db.flush()
    off_b = models.ProgramOffering(
        offering_type="Chính quy", program_id=major_b.id, is_active=True
    )
    db.add(off_b)
    await db.flush()
    db.add(models.OfferingAcademicInfo(
        academic_year=year, offering_id=off_b.id, annual_admission_quota=None))
    await db.flush()
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, off_b.id, officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=1))
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    await _seed_tuition_payment_recognized(
        db, fee, major_a.id, "5000000", win.start + timedelta(days=2), officer_id,
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major",
        week_start=anchor,
    )
    row_a = _find(resp.rows, major_a.id)
    row_b = _find(resp.rows, major_b.id)

    # Doanh thu tuition ở NGÀNH A (lúc thu) — ngành A chỉ còn TIỀN, không hồ sơ.
    assert row_a is not None, "ngành A (chỉ còn doanh thu) phải xuất hiện"
    assert row_a.finance.tuition_net_in_week == Decimal("5000000")
    assert row_a.finance.net_cumulative == Decimal("5000000")
    assert row_a.admission.profiles_total == 0
    assert row_a.finance.profiles_paid == 0
    assert row_a.label and "Ngành #" not in row_a.label, "ngành A phải có tên thật"
    # Hồ sơ ở NGÀNH B, KHÔNG có doanh thu tuition; profiles_paid đếm 1 lần ở B.
    assert row_b is not None and row_b.admission.profiles_total == 1
    assert row_b.finance.tuition_net_in_week == Decimal("0")
    assert row_b.finance.profiles_paid == 1
    # Tổng doanh thu không đổi (chỉ phân bổ ngành khác).
    assert resp.totals.finance.net_cumulative == Decimal("5000000")


async def test_tuition_revenue_unknown_major_bucket(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Học phí thu khi fee CHƯA chốt ngành (recognized_major NULL) → dòng bucket
    "unknown_major" riêng, KHÔNG gán ngành hiện tại của hồ sơ."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db, seeded_dependencies, year, offering.id, officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=1))
    fee = await _seed_fee(db, profile.id, year, fee_type="tuition")
    await _seed_tuition_payment_recognized(
        db, fee, None, "3000000", win.start + timedelta(days=2), officer_id,
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major",
        week_start=anchor,
    )
    row_major = _find(resp.rows, major.id)
    bucket = next(
        (r for r in resp.rows if r.is_bucket and r.bucket_kind == "unknown_major"),
        None,
    )
    # Ngành hồ sơ KHÔNG nhận doanh thu tuition (recognized NULL).
    assert row_major is None or row_major.finance.tuition_net_in_week == Decimal("0")
    # Bucket "unknown_major" nhận 3.0M.
    assert bucket is not None, "phải có dòng 'Đã thu, chưa xác định ngành'"
    assert bucket.finance.tuition_net_in_week == Decimal("3000000")


async def test_soft_deleted_lead_excluded_from_report(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major, offering = await _seed_catalog(db, year, unit_id)
    # active
    _, p_active = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    fee_a = await _seed_fee(db, p_active.id, year)
    await _add_txn(db, fee_a.id, "payment", "1000000", win.start + timedelta(days=1))
    # soft-deleted lead — must contribute nothing
    _, p_del = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
        deleted=True,
    )
    fee_d = await _seed_fee(db, p_del.id, year)
    await _add_txn(db, fee_d.id, "payment", "5000000", win.start + timedelta(days=1))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.lead.new_in_week == 1, "deleted lead must not be counted"
    assert row.finance.gross_in_week == Decimal(
        "1000000"
    ), "deleted lead's 5M must be excluded"


async def test_group_by_officer(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    _, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=2),
    )
    await _seed_history(db, profile.id, "submitted", win.start + timedelta(days=2))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="officer", week_start=anchor
    )
    row = _find(resp.rows, officer_id)
    assert row is not None, "officer row must be present"
    assert row.lead.new_in_week == 1
    assert row.admission.submitted_in_week == 1
    assert row.label and not row.is_bucket


async def test_lead_without_offering_goes_to_unresolved_bucket(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    anchor, win = _week(year)

    # need a round for the cohort window even though the lead has no offering
    await _seed_catalog(db, year, unit_id)
    n = next(_seq)
    db.add(
        models.Lead(
            full_name=f"RPT NoOff {n}",
            phone=f"08{n:08d}",
            email=f"rptno_{n}@t.com",
            source="website",
            unit_id=unit_id,
            consultation_status_id=seeded_dependencies["initial_status_id"],
            status="new",
            offering_id=None,
            created_at=win.start + timedelta(days=2),
        )
    )
    await db.flush()

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    bucket = next((r for r in resp.rows if r.bucket_kind == UNRESOLVED), None)
    assert (
        bucket is not None
    ), "lead without offering must land in the unresolved bucket"
    assert bucket.is_bucket and bucket.lead.new_in_week >= 1


async def test_payment_before_week_counts_cumulative_not_in_week(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    fee = await _seed_fee(db, profile.id, year)
    # payment 10 days BEFORE the week → cumulative only
    await _add_txn(db, fee.id, "payment", "300000", win.start - timedelta(days=10))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.finance.net_in_week == Decimal("0")
    assert row.finance.net_cumulative == Decimal("300000")


async def _seed_consult_status(
    db, *, outcome="positive", phase="consultation", is_final=False
):
    n = next(_seq)
    cs = models.ConsultationStatus(
        id=f"rptcs{n}",
        name=f"CS {n}",
        color_code="#00AA00",
        phase=phase,
        outcome_type=models.OutcomeTypeEnum(outcome),
        is_final=is_final,
    )
    db.add(cs)
    await db.flush()
    return cs.id


async def test_consulting_positive_stock(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    cs_id = await _seed_consult_status(db)  # phase=consultation, outcome=positive
    n = next(_seq)
    db.add(
        models.Lead(
            full_name=f"RPT CP {n}",
            phone=f"08{n:08d}",
            email=f"rptcp_{n}@t.com",
            source="website",
            unit_id=unit_id,
            consultation_status_id=cs_id,
            status="new",
            offering_id=offering.id,
            created_at=win.start + timedelta(days=2),
        )
    )
    await db.flush()

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.lead.consulting_positive_current == 1
    assert row.lead.active_current == 1  # not final


async def test_admission_first_transition_not_double_counted(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    _, win_a = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win_a.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "submitted", win_a.start + timedelta(days=1))
    await _seed_history(db, profile.id, "resubmitted", win_a.start + timedelta(days=40))

    later_anchor = (win_a.start + timedelta(days=40)).date()
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=later_anchor,
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.submitted_in_week == 0  # first transition was in week A
    assert row.admission.submitted_cumulative == 1


async def test_cohort_overlapping_rounds_dedup_lead(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    db.add(
        models.OfferingAdmissionRound(
            academic_year=year,
            round_code="DOT_TEST2",
            round_name="Đợt 2",
            start_date=date(year, 1, 1),
            end_date=date(year, 12, 31),
            is_active=True,
        )
    )
    await db.flush()
    await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=2),
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.lead.new_in_week == 1  # not 2 despite overlapping round windows


async def test_round_missing_dates_fails_closed(
    db: AsyncSession, seeded_dependencies: dict
):
    year = next(_year_seq)
    db.add(
        models.OfferingAdmissionRound(
            academic_year=year,
            round_code="DOT_BAD",
            round_name="Bad",
            start_date=None,
            end_date=None,
            is_active=True,
        )
    )
    await db.flush()
    svc = AdmissionReportService(db)
    with pytest.raises(BusinessRuleViolation):
        await svc.get_weekly_report(
            current_user=_admin(),
            academic_year=year,
            group_by="major",
            round_code="DOT_BAD",
            week_start=date(year, 6, 17),  # in-year week → reaches cohort validation
        )


async def test_round_filter_keeps_unresolved_profile_bucket(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    anchor, win = _week(year)
    await _seed_catalog(db, year, unit_id)  # seeds round DOT_TEST with valid dates
    n = next(_seq)
    lead = models.Lead(
        full_name=f"RPT UR {n}",
        phone=f"08{n:08d}",
        email=f"rptur_{n}@t.com",
        source="website",
        unit_id=unit_id,
        consultation_status_id=seeded_dependencies["initial_status_id"],
        status="new",
        offering_id=None,
        created_at=win.start + timedelta(days=2),
    )
    db.add(lead)
    await db.flush()
    db.add(
        models.AdmissionProfile(
            lead_id=lead.id,
            status="submitted",
            citizen_id=f"{n:012d}",
            version=1,
            applied_rules={},
            academic_year=year,
            uses_choice_engine=False,
        )
    )
    await db.flush()

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=anchor,
        round_code="DOT_TEST",
    )
    bucket = next((r for r in resp.rows if r.bucket_kind == UNRESOLVED), None)
    assert bucket is not None, "unresolved profile must survive round filter"
    assert bucket.admission.profiles_total == 1
    assert resp.data_quality.unresolved_profiles == 1


async def test_funnel_monotone_admitted_without_submitted_history(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """A profile with only an 'admitted' history row (override bypassed submitted)
    must still count as submitted — funnel stays monotone (submitted ≥ admitted)."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, profile.id, "admitted", win.start + timedelta(days=2))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.admitted_cumulative == 1
    assert row.admission.submitted_cumulative == 1  # derived (monotone)
    assert row.admission.submitted_in_week >= row.admission.admitted_in_week


async def test_walk_in_lead_outside_window_aligned_via_profile(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """A lead created OUTSIDE the round window but holding an in-scope profile is
    still part of the lead population (admission never exceeds lead)."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=datetime(year - 1, 3, 1, tzinfo=VN_TZ),  # before the round window
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.profiles_total == 1
    assert row.lead.active_current == 1  # included despite created outside window
    assert row.lead.new_in_week == 0  # but NOT a "new this week" lead


async def test_week_start_before_academic_year_rejected(
    db: AsyncSession, seeded_dependencies: dict
):
    year = next(_year_seq)
    svc = AdmissionReportService(db)
    with pytest.raises(ValidationError):
        await svc.get_weekly_report(
            current_user=_admin(),
            academic_year=year,
            group_by="major",
            week_start=date(year - 1, 6, 1),
        )


@pytest.fixture
def current_year(monkeypatch) -> int:
    """Năm "hiện tại" riêng của ca: đồng hồ của dịch vụ dừng ở giữa năm ấy.

    Không đọc ngày chạy thật: những tuần đầu năm, tuần hôm nay hoặc hai tuần liền trước thuộc năm ISO
    trước, dịch vụ cố ý kẹp mốc / trả ``insufficient_data`` (có ca riêng) nên các ca dưới sẽ đỏ oan.
    """
    year = next(_year_seq)
    monkeypatch.setattr(
        "app.services.admission_report_service.today_vn", lambda: date(year, 6, 17)
    )
    return year


async def test_snapshot_as_of_now_flag(
    db: AsyncSession, seeded_dependencies: dict, current_year: int
):
    """Cờ ``snapshot_as_of_now`` = True CHỈ khi lũy-kế đến HÔM NAY thật (anchor
    ngầm=today). FE gate cột snapshot (Nháp/HK1) theo cờ này thay vì tự suy
    week_start==null (proxy sai với năm quá-khứ/tương-lai, week_start tường minh,
    và placeholderData)."""
    svc = AdmissionReportService(db)
    year = current_year
    # năm hiện tại, KHÔNG week_start → anchor None → True
    cur = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major"
    )
    assert cur.snapshot_as_of_now is True
    # năm TƯƠNG LAI (anchor chốt 04/01, KHÔNG phải today) → False
    fut = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2200, group_by="major"
    )
    assert fut.snapshot_as_of_now is False
    # năm QUÁ KHỨ (anchor chốt 28/12) → False
    past = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2020, group_by="major"
    )
    assert past.snapshot_as_of_now is False
    # week_start TƯỜNG MINH (năm hiện tại) → anchor = week_start (≠None) → False
    anchor, _ = _week(year)
    explicit = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    assert explicit.snapshot_as_of_now is False


async def test_week_start_after_academic_year_rejected(
    db: AsyncSession, seeded_dependencies: dict
):
    # Symmetric to the prior-year guard: a "Tuần sau" bookmark whose NORMALIZED ISO
    # year is GREATER than the report year must also fail, so academic_year and
    # week.iso_year can never disagree (blocker: forward week stepping out of year).
    year = next(_year_seq)
    svc = AdmissionReportService(db)
    with pytest.raises(ValidationError):
        await svc.get_weekly_report(
            current_user=_admin(),
            academic_year=year,
            group_by="major",
            week_start=date(year + 1, 6, 1),
        )


async def test_future_year_implicit_week_defaults_in_year(
    db: AsyncSession, seeded_dependencies: dict
):
    # FUTURE academic year + no week_start: anchor to that year's ISO week 1 instead
    # of silently returning the current calendar year's week metadata.
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2200, group_by="major"
    )
    assert resp.week.iso_year == 2200
    assert resp.academic_year == 2200


async def test_implicit_anchor_clamps_year_end_boundary_into_year(
    db: AsyncSession, seeded_dependencies: dict, monkeypatch
):
    # 2025-12-29 has iso_year 2026. Report for CURRENT calendar year 2025 with NO
    # week_start (FE default year = calendar year) must clamp the implicit anchor to
    # the last in-year ISO week (Dec 28) so week.iso_year === academic_year — not
    # silently return a 2026-stamped week. Regression for the reviewer's repro.
    monkeypatch.setattr(
        "app.services.admission_report_service.today_vn",
        lambda: date(2025, 12, 29),
    )
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2025, group_by="major"
    )
    assert resp.week.iso_year == 2025
    assert resp.academic_year == 2025


async def test_implicit_anchor_clamps_year_start_boundary_into_year(
    db: AsyncSession, seeded_dependencies: dict, monkeypatch
):
    # 2027-01-01 has iso_year 2026. Report for CURRENT calendar year 2027 with NO
    # week_start must clamp the implicit anchor to the first in-year ISO week (Jan 4)
    # so week.iso_year === academic_year.
    monkeypatch.setattr(
        "app.services.admission_report_service.today_vn",
        lambda: date(2027, 1, 1),
    )
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2027, group_by="major"
    )
    assert resp.week.iso_year == 2027
    assert resp.academic_year == 2027


async def test_report_years_include_config_only_year(
    db: AsyncSession, seeded_dependencies: dict
):
    # A year with a round configured but NO profiles must still be listable
    # (config ∪ data) — unlike the profile-only get_distinct_academic_years.
    year = next(_year_seq)
    db.add(
        models.OfferingAdmissionRound(
            academic_year=year,
            round_code="DOT_1",
            round_name="Đợt 1",
            start_date=date(year, 1, 1),
            end_date=date(year, 12, 31),
            is_active=True,
        )
    )
    await db.flush()
    repo = AdmissionReportRepository(db)
    assert year in await repo.list_report_years()
    assert await repo.list_report_rounds(year) == ["DOT_1"]


async def test_quota_and_conversion_attached(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)

    major, offering = await _seed_catalog(db, year, unit_id, quota=100)
    # 4 submitted; of those 2 admitted (approved); of those 1 enrolled
    for i in range(4):
        _, p = await _seed_lead_profile(
            db,
            seeded_dependencies,
            year,
            offering.id,
            officer_id,
            created_at=win.start + timedelta(days=1),
        )
        await _seed_history(db, p.id, "submitted", win.start + timedelta(days=1))
        if i < 2:
            await _seed_history(
                db,
                p.id,
                "approved",
                win.start + timedelta(days=2),
                from_status="submitted",
            )
        if i < 1:
            await _seed_history(
                db,
                p.id,
                "enrolled",
                win.start + timedelta(days=3),
                from_status="approved",
            )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.quota == 100
    assert row.admission.submitted_cumulative == 4
    assert row.admission.admitted_cumulative == 2
    assert row.admission.enrolled_cumulative == 1
    assert row.conversion.submit_to_admit == 0.5  # 2/4
    assert row.conversion.admit_to_enroll == 0.5  # 1/2
    assert resp.totals.admission.quota == 100


async def test_quota_none_for_officer_grouping(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    _, offering = await _seed_catalog(db, year, unit_id, quota=50)
    _, p = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, p.id, "submitted", win.start + timedelta(days=1))
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="officer",
        week_start=anchor,
    )
    # officer grouping never carries a major quota
    assert all(r.admission.quota is None for r in resp.rows)
    assert resp.totals.admission.quota is None


async def test_quota_major_with_no_activity_appears(
    db: AsyncSession, seeded_dependencies: dict
):
    # A major with a quota but ZERO leads/profiles MUST still appear (0%, top of
    # the cockpit) — it is exactly the behind-target ngành a manager needs to see.
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    major, _ = await _seed_catalog(db, year, unit_id, quota=120)
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=date(year, 6, 17),
    )
    row = _find(resp.rows, major.id)
    assert row is not None, "quota major with no activity must not vanish"
    assert row.admission.quota == 120
    assert row.admission.submitted_cumulative == 0
    assert row.admission.profiles_total == 0
    assert resp.totals.admission.quota == 120


async def test_quota_hidden_when_round_filtered(
    db: AsyncSession, seeded_dependencies: dict
):
    # Year quota as the denominator only makes sense across the whole year. When a
    # single đợt is filtered, quota is omitted (FE then hides the progress).
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    major, _ = await _seed_catalog(db, year, unit_id, quota=80)
    svc = AdmissionReportService(db)
    full = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=date(year, 6, 17),
    )
    assert full.totals.admission.quota == 80
    assert _find(full.rows, major.id) is not None
    filtered = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=date(year, 6, 17),
        round_code="DOT_TEST",
    )
    assert filtered.totals.admission.quota is None
    assert all(r.admission.quota is None for r in filtered.rows)


async def test_quota_admin_only_hidden_for_unit_scope(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    # Quota is a whole-school per-offering target → shown to admin (scope toàn
    # trường) but hidden for a unit-scoped manager (no per-unit quota split).
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id, quota=100)
    _, p = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, p.id, "submitted", win.start + timedelta(days=1))
    svc = AdmissionReportService(db)
    admin_resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    assert _find(admin_resp.rows, major.id).admission.quota == 100
    # Manager, KHÔNG lọc đợt (round_code=None ⇒ "Tất cả đợt"): quota vẫn phải ẩn
    # vì lý do là SCOPE ĐƠN VỊ, không phải lọc đợt. FE dựa vào đúng contract này
    # để hiện copy "Lát cắt theo đơn vị chưa có chỉ tiêu được phân bổ riêng".
    mgr_resp = await svc.get_weekly_report(
        current_user=_manager(unit_id),
        academic_year=year,
        group_by="major",
        round_code=None,
        week_start=anchor,
    )
    row = _find(mgr_resp.rows, major.id)
    assert row is not None  # manager has the activity
    assert row.admission.quota is None  # whole-school metric hidden for unit scope
    assert mgr_resp.totals.admission.quota is None
    # NO row may carry a quota under unit scope (not just the seeded major).
    assert all(r.admission.quota is None for r in mgr_resp.rows)
    # Scope is echoed so the FE can tell "unit scope" from "round filter".
    assert mgr_resp.scope_unit_id == unit_id


async def test_quota_excludes_archived_major(
    db: AsyncSession, seeded_dependencies: dict
):
    # An archived (is_active=False) major must not surface a live quota row.
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    await _seed_catalog(db, year, unit_id, quota=100, active=False)
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=date(year, 6, 17),
    )
    assert resp.totals.admission.quota is None
    assert resp.rows == []


async def test_past_year_implicit_week_defaults_in_year(
    db: AsyncSession, seeded_dependencies: dict
):
    # Past year + no week_start → anchor inside that year (last ISO week), not
    # today's week (which would compute week/cumulative cutoffs outside the year).
    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=2020, group_by="major"
    )
    assert resp.week.iso_year == 2020
    assert resp.academic_year == 2020


async def test_report_years_include_live_profile_only_year(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    # A year with a LIVE-lead profile but no config IS selectable; a year that
    # exists only via a soft-deleted lead is NOT.
    live_year = next(_year_seq)
    del_year = next(_year_seq)
    officer_id = officer_user_in_db["id"]
    await _seed_lead_profile(
        db,
        seeded_dependencies,
        live_year,
        None,
        officer_id,
        created_at=datetime(live_year, 6, 1, tzinfo=timezone.utc),
    )
    await _seed_lead_profile(
        db,
        seeded_dependencies,
        del_year,
        None,
        officer_id,
        created_at=datetime(del_year, 6, 1, tzinfo=timezone.utc),
        deleted=True,
    )
    repo = AdmissionReportRepository(db)
    years = await repo.list_report_years()
    assert live_year in years
    assert del_year not in years


async def test_synthetic_backfill_row_excluded_from_milestones(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """A phase1_10 synthetic initial-state row (from_status=None → status @
    created_at) must NOT be counted as a milestone (it mis-dates legacy events)."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)
    _, profile = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    # synthetic backfill row — from_status=None, mis-dated at the creation week
    await _seed_history(
        db, profile.id, "enrolled", win.start + timedelta(days=1), from_status=None
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.profiles_total == 1  # profile still present
    assert row.admission.enrolled_cumulative == 0  # synthetic row excluded
    assert row.admission.submitted_cumulative == 0


async def test_iso_week1_monday_in_prior_year_not_rejected(
    db: AsyncSession, seeded_dependencies: dict
):
    """ISO week 1's Monday can fall in the prior calendar year; sending that
    canonical Monday back for the same academic_year must NOT be rejected."""
    year = next(_year_seq)
    jan4 = date(year, 1, 4)  # ISO week 1 always contains Jan 4
    monday_w1 = jan4 - timedelta(days=jan4.isocalendar()[2] - 1)  # Monday of ISO week 1

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(),
        academic_year=year,
        group_by="major",
        week_start=monday_w1,
    )
    assert resp.week.iso_year == year
    assert resp.week.week_start == monday_w1  # refetch-stable, not rejected


async def test_application_paid_without_submit_counts_prepay_draft(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """fee_paid_not_submitted = đã đóng lệ phí XÉT TUYỂN nhưng CHƯA có milestone
    submitted (nhóm prepay-draft cần nhắc hoàn tất). Một hồ sơ đã submit — dù
    cũng đóng lệ phí — KHÔNG tính; lệ phí 'tuition' không tính (chỉ application)."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    anchor, win = _week(year)
    major, offering = await _seed_catalog(db, year, unit_id)

    # (1) prepay-draft: application paid, NO submitted history → counted
    _, p_draft = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    fee_d = await _seed_fee(db, p_draft.id, year)  # application
    await _add_txn(db, fee_d.id, "payment", "1000000", win.start + timedelta(days=2))

    # (2) submitted + application paid → NOT prepay-draft (already nộp)
    _, p_sub = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    await _seed_history(db, p_sub.id, "submitted", win.start + timedelta(days=2))
    fee_s = await _seed_fee(db, p_sub.id, year)
    await _add_txn(db, fee_s.id, "payment", "1000000", win.start + timedelta(days=2))

    # (3) tuition paid only (no application, no submit) → NOT counted
    _, p_tui = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=win.start + timedelta(days=1),
    )
    fee_t = await _seed_fee(db, p_tui.id, year, fee_type="tuition")
    await _add_txn(db, fee_t.id, "payment", "1000000", win.start + timedelta(days=2))

    svc = AdmissionReportService(db)
    resp = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major", week_start=anchor
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.admission.fee_paid_not_submitted == 1  # only p_draft
    assert row.admission.submitted_cumulative == 1  # only p_sub (milestone)
    assert resp.totals.admission.fee_paid_not_submitted == 1


async def test_officer_major_matrix_five_metrics_end_to_end(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Ô matrix đếm 5 chỉ số: submitted/enrolled (milestone) · draft (status hồ
    sơ HIỆN TẠI) · fee_partial/fee_full (học phí HK1). Năm tương lai → cutoff
    cumulative ≈ tuần đầu tháng 1, nên mốc submit/enroll seed vào 04/01 để được
    đếm; draft & học phí không phụ thuộc thời gian.
    """
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    at = datetime(year, 1, 4, 12, tzinfo=VN_TZ)  # trong tuần cutoff (năm tương lai)
    major, offering = await _seed_catalog(db, year, unit_id)

    async def _profile(status="submitted"):
        _, p = await _seed_lead_profile(
            db, seeded_dependencies, year, offering.id, officer_id, created_at=at
        )
        if status != "submitted":
            p.status = status
            await db.flush()
        return p

    # (1) đã nộp
    p_sub = await _profile()
    await _seed_history(db, p_sub.id, "submitted", at)
    # (2) nháp — status='draft', KHÔNG có mốc submitted
    await _profile(status="draft")
    # (3) học phí HK1 một phần (paid>0, còn nợ) + đã nộp
    p_part = await _profile()
    await _seed_history(db, p_part.id, "submitted", at)
    f_part = await _seed_fee(db, p_part.id, year, fee_type="tuition")
    f_part.paid_amount = Decimal("400000")  # final 1,000,000 → remaining 600,000
    await db.flush()
    # (4) đóng đủ HK1 (remaining<=0) + đã nộp + nhập học
    p_full = await _profile()
    await _seed_history(db, p_full.id, "submitted", at)
    await _seed_history(db, p_full.id, "enrolled", at, from_status="submitted")
    f_full = await _seed_fee(db, p_full.id, year, fee_type="tuition")
    f_full.paid_amount = Decimal("1000000")  # remaining 0 → đóng đủ
    await db.flush()
    # (5) MIỄN 100% học phí HK1 (final=0 do chiết khấu hết base) + đã nộp — nghĩa
    # vụ đã tất toán nên tính "đóng đủ" (fee_full), không phải "chưa đóng".
    p_waived = await _profile()
    await _seed_history(db, p_waived.id, "submitted", at)
    f_waived = await _seed_fee(db, p_waived.id, year, fee_type="tuition")
    f_waived.total_discount = Decimal("1000000")
    f_waived.final_amount = Decimal("0")  # base 1.000.000 − chiết khấu 1.000.000
    await db.flush()

    svc = AdmissionReportService(db)
    resp = await svc.get_officer_major_matrix(current_user=_admin(), academic_year=year)

    cell = next(
        c for c in resp.cells if c.officer_id == officer_id and c.major_id == major.id
    )
    assert cell.submitted == 4  # p_sub, p_part, p_full, p_waived (đều có mốc submitted)
    assert cell.draft == 1  # chỉ hồ sơ status='draft'
    assert cell.fee_partial == 1  # p_part
    assert cell.fee_full == 2  # p_full (đóng đủ) + p_waived (miễn 100%)
    assert cell.enrolled == 1  # p_full


async def test_weekly_report_detail_metrics_match_matrix(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Chi tiết hoá (khớp heatmap): get_weekly_report trả draft + fee_hk1_partial/
    full CÙNG con số với các chỉ số tương ứng của ma trận officer×major, tại cùng
    lát cắt lũy-kế → hai bảng của tab 'Phân tích chi tiết' đối chiếu trực tiếp."""
    year = next(_year_seq)
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    at = datetime(year, 1, 4, 12, tzinfo=VN_TZ)  # trong tuần cutoff (năm tương lai)
    major, offering = await _seed_catalog(db, year, unit_id)

    async def _profile(status="submitted"):
        _, p = await _seed_lead_profile(
            db, seeded_dependencies, year, offering.id, officer_id, created_at=at
        )
        if status != "submitted":
            p.status = status
            await db.flush()
        return p

    p_sub = await _profile()
    await _seed_history(db, p_sub.id, "submitted", at)
    await _profile(status="draft")  # nháp
    p_part = await _profile()
    await _seed_history(db, p_part.id, "submitted", at)
    f_part = await _seed_fee(db, p_part.id, year, fee_type="tuition")
    f_part.paid_amount = Decimal("400000")  # remaining 600.000 → một phần
    await db.flush()
    p_full = await _profile()
    await _seed_history(db, p_full.id, "submitted", at)
    await _seed_history(db, p_full.id, "enrolled", at, from_status="submitted")
    f_full = await _seed_fee(db, p_full.id, year, fee_type="tuition")
    f_full.paid_amount = Decimal("1000000")  # remaining 0 → đóng đủ
    await db.flush()

    svc = AdmissionReportService(db)
    weekly = await svc.get_weekly_report(
        current_user=_admin(), academic_year=year, group_by="major"
    )
    matrix = await svc.get_officer_major_matrix(
        current_user=_admin(), academic_year=year
    )
    wr = _find(weekly.rows, major.id)
    cell = next(
        c for c in matrix.cells if c.officer_id == officer_id and c.major_id == major.id
    )
    # các chỉ số CHUNG khớp con số giữa cockpit (weekly) và heatmap (matrix)
    assert wr.admission.submitted_cumulative == cell.submitted == 3
    assert wr.admission.draft == cell.draft == 1
    assert wr.admission.fee_hk1_partial == cell.fee_partial == 1
    assert wr.admission.fee_hk1_full == cell.fee_full == 1
    assert wr.admission.enrolled_cumulative == cell.enrolled == 1
    # totals cockpit cũng cộng đúng
    assert weekly.totals.admission.draft == 1
    assert weekly.totals.admission.fee_hk1_partial == 1
    assert weekly.totals.admission.fee_hk1_full == 1


# --------------------------------------------------------- pipeline funnel (DB)
async def _seed_pstage(db, *, is_final=False):
    n = next(_seq)
    sid = f"rptfst{n}"
    db.add(
        models.PipelineStage(
            id=sid, name=f"FStage {n}", order=900000 + n, is_final_stage=is_final
        )
    )
    await db.flush()
    return sid


async def _seed_funnel_status(
    db,
    *,
    stage_id,
    outcome="neutral",
    is_final=False,
    counts_for_funnel=True,
    status_type="transition",
):
    n = next(_seq)
    cs = models.ConsultationStatus(
        id=f"rptfcs{n}",
        name=f"FCS {n}",
        color_code="#123456",
        stage_id=stage_id,
        outcome_type=models.OutcomeTypeEnum(outcome),
        is_final=is_final,
        counts_for_funnel=counts_for_funnel,
        status_type=StatusTypeEnum(status_type),
    )
    db.add(cs)
    await db.flush()
    return cs.id


async def _seed_funnel_lead(
    db, deps, year, *, stage_id, cs_id, created_at, offering_id=None, with_profile=False
):
    n = next(_seq)
    lead = models.Lead(
        full_name=f"RPT FN {n}",
        phone=f"08{n:08d}",
        email=f"rptfn_{n}@t.com",
        source="website",
        unit_id=deps["unit_id"],
        consultation_status_id=cs_id,
        pipeline_stage_id=stage_id,
        status="new",
        offering_id=offering_id,
        created_at=created_at,
    )
    db.add(lead)
    await db.flush()
    if with_profile:
        db.add(
            models.AdmissionProfile(
                lead_id=lead.id,
                status="submitted",
                citizen_id=f"{n:012d}",
                version=1,
                applied_rules={},
                academic_year=year,
                uses_choice_engine=False,
            )
        )
        await db.flush()
    return lead


async def test_pipeline_funnel_leak_by_outcome_counts_for_funnel_and_walk_in(
    db: AsyncSession, seeded_dependencies: dict, officer_user_in_db: dict
):
    """Funnel aggregation contract exercised WITH data (not the empty-year early
    return at repository.py). Covers the CURRENT-STATE distribution + 3 semantics:
      • count-by-lead: mỗi lead đếm ĐÚNG 1 lần theo pipeline_stage_id (Σ current ==
        total), KỂ CẢ status activity — để khớp Pipeline Board / Lead List;
      • rời-phễu = NEGATIVE-TERMINAL (is_final VÀ negative): "Từ chối tư vấn"
        (negative NON-final) tính CÒN THEO, không rời — khớp KPI "Đang theo";
      • walk-in: a lead created OUTSIDE the round window but holding an in-scope
        profile → pulled into the cohort via profile_lead_ids.
    """
    year = next(_year_seq)
    deps = seeded_dependencies
    _, offering = await _seed_catalog(db, year, deps["unit_id"])  # round covers year
    in_win = datetime(year, 6, 1, tzinfo=VN_TZ)

    stg_a = await _seed_pstage(db)  # progress (lowest order → funnel entry)
    stg_b = await _seed_pstage(db)  # progress (mid — a rejection can happen here)
    stg_neg = await _seed_pstage(db, is_final=True)  # negative terminal stage
    cs_ok = await _seed_funnel_status(db, stage_id=stg_a)  # neutral → on-path
    cs_reject = await _seed_funnel_status(
        db, stage_id=stg_b, outcome="negative", is_final=False
    )  # NON-final negative ("Từ chối tư vấn") → CÒN THEO, KHÔNG rời
    cs_activity = await _seed_funnel_status(
        db, stage_id=stg_a, status_type="activity"
    )  # activity touchpoint → VẪN đếm (mỗi lead 1 lần, khớp board)
    cs_dropped = await _seed_funnel_status(
        db, stage_id=stg_neg, outcome="negative", is_final=True
    )

    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_a, cs_id=cs_ok, created_at=in_win
    )
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_b, cs_id=cs_reject, created_at=in_win
    )
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_a, cs_id=cs_activity, created_at=in_win
    )
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_neg, cs_id=cs_dropped, created_at=in_win
    )
    # walk-in: created BEFORE the round window but holds an in-scope profile
    await _seed_funnel_lead(
        db,
        deps,
        year,
        stage_id=stg_a,
        cs_id=cs_ok,
        created_at=datetime(year - 1, 3, 1, tzinfo=VN_TZ),
        offering_id=offering.id,
        with_profile=True,
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_pipeline_funnel(current_user=_admin(), academic_year=year)
    by_id = {s.stage_id: s for s in resp.stages}

    # ALL 5 counted (activity NOT excluded); leaked = CHỈ dropped (negative-terminal).
    assert resp.total_leads == 5
    assert resp.leaked == 1  # non-final reject = còn theo; chỉ negative-terminal rời
    # current = lead ĐANG ở bậc (mỗi lead 1 lần): stg_a = ok + activity + walk-in = 3.
    assert by_id[stg_a].current == 3
    assert by_id[stg_a].leaked_here == 0
    assert by_id[stg_a].is_leak is False
    assert by_id[stg_b].current == 1  # rejected lead sits AT stg_b (đếm 1 lần)
    assert by_id[stg_b].leaked_here == 0  # NON-final negative → KHÔNG rời
    assert by_id[stg_b].at_risk_here == 1  # ...mà là TẠM ÂM (từ chối, còn theo)
    assert by_id[stg_b].is_leak is False  # mid stage, not a leak STAGE
    assert by_id[stg_neg].current == 1  # dropped lead sits AT the terminal stage
    assert by_id[stg_neg].leaked_here == 1  # negative-TERMINAL → rời
    assert by_id[stg_neg].at_risk_here == 0  # đã đóng, không phải tạm âm
    assert by_id[stg_neg].is_leak is True  # all-negative final stage → leak stage
    # count-by-lead invariant: Σ current == total (mỗi lead đúng 1 lần, không lũy kế).
    assert sum(s.current for s in resp.stages) == resp.total_leads
    # leaked_here là tập con trong current, tổng == leaked.
    assert sum(s.leaked_here for s in resp.stages) == resp.leaked


async def test_funnel_leak_stage_null_status_and_zero_status_final(
    db: AsyncSession, seeded_dependencies: dict
):
    """Hai ca biên phân loại rời-phễu (phân bố hiện trạng):
      (A) lead đậu ở stage NEGATIVE-TERMINAL nhưng consultation_status NULL → vẫn
          tính rời-phễu TẠI bậc (leaked_here), current VẪN đếm nó (mỗi lead 1 lần).
      (B) final stage có 0 status cấu hình KHÔNG coi leak-stage (unconfigured ≠
          negative-terminal) → lead ở đó là 'còn theo', không phải rời.
    Bất biến lõi: Σ current == total_leads (mỗi lead 1 lần; leaked_here là tập con).
    """
    year = next(_year_seq)
    deps = seeded_dependencies
    await _seed_catalog(db, year, deps["unit_id"])
    in_win = datetime(year, 6, 1, tzinfo=VN_TZ)

    stg_prog = await _seed_pstage(db)  # progress (order thấp nhất)
    stg_neg = await _seed_pstage(db, is_final=True)  # negative-terminal (có status neg)
    stg_zero = await _seed_pstage(db, is_final=True)  # final NHƯNG 0 status → ko leak
    await _seed_funnel_status(db, stage_id=stg_neg, outcome="negative", is_final=True)
    # stg_zero: KHÔNG seed status nào (unconfigured final stage)

    # (A) lead ở stg_neg, consultation_status NULL
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_neg, cs_id=None, created_at=in_win
    )
    # (B) lead ở stg_zero (final 0-status), status NULL
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_zero, cs_id=None, created_at=in_win
    )
    # mốc: 1 lead progress bình thường (status NULL)
    await _seed_funnel_lead(
        db, deps, year, stage_id=stg_prog, cs_id=None, created_at=in_win
    )

    svc = AdmissionReportService(db)
    resp = await svc.get_pipeline_funnel(current_user=_admin(), academic_year=year)
    by_id = {s.stage_id: s for s in resp.stages}

    assert resp.total_leads == 3
    assert resp.leaked == 1
    # (A) leak-stage status-NULL lead: đếm 1 lần TẠI stg_neg + đánh dấu rời tại đó.
    assert by_id[stg_neg].is_leak is True
    assert by_id[stg_neg].current == 1 and by_id[stg_neg].leaked_here == 1
    # (B) final-0-status KHÔNG leak; lead là 'còn theo'.
    assert by_id[stg_zero].is_leak is False
    assert by_id[stg_zero].current == 1 and by_id[stg_zero].leaked_here == 0
    assert by_id[stg_prog].current == 1
    # bất biến: Σ current == total (mỗi lead đúng 1 lần); leaked_here ⊆ current.
    assert sum(s.current for s in resp.stages) == resp.total_leads
    assert sum(s.leaked_here for s in resp.stages) == resp.leaked


# ----------------------------------------------------------- week-over-week (WoW)
# WoW so 2 tuần ISO ĐÃ HOÀN TẤT gần nhất, LOẠI tuần đang chạy. Chỉ có nghĩa khi có
# "tuần đang chạy" thật = NĂM HIỆN TẠI → các test giá trị dùng fixture ``current_year``
# (năm riêng của ca, đồng hồ dịch vụ dừng giữa năm ấy). Cách ly bằng năm + MAJOR riêng,
# reconcile totals theo cấu trúc.


def _wow_weeks():
    """Tuần đang chạy (loại) + W-1/W-2 (2 tuần hoàn tất), theo "hôm nay" của dịch vụ."""
    end_meta, run = AdmissionReportService._compute_week(None)
    _m1, w1 = AdmissionReportService._compute_week(
        end_meta.week_start - timedelta(weeks=1)
    )
    _m2, w2 = AdmissionReportService._compute_week(
        end_meta.week_start - timedelta(weeks=2)
    )
    return end_meta, run, w1, w2


async def test_wow_buckets_two_complete_weeks_and_excludes_running_week(
    db: AsyncSession,
    seeded_dependencies: dict,
    officer_user_in_db: dict,
    current_year: int,
):
    """W-1 → count_current, W-2 → count_previous, tuần đang chạy → LOẠI. current=1,
    previous=2 → delta=-1, delta_pct=-50%. Tổng dimension khớp tổng chung."""
    year = current_year
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    end_meta, run, w1, w2 = _wow_weeks()

    major, offering = await _seed_catalog(db, year, unit_id)

    async def _submit_at(occurred_at):
        _, p = await _seed_lead_profile(
            db,
            seeded_dependencies,
            year,
            offering.id,
            officer_id,
            created_at=occurred_at,
        )
        await _seed_history(db, p.id, "submitted", occurred_at)
        return p

    await _submit_at(w1.start + timedelta(days=2))  # W-1 → current
    await _submit_at(w2.start + timedelta(days=1))  # W-2 → previous
    await _submit_at(w2.start + timedelta(days=3))  # W-2 → previous
    await _submit_at(run.start + timedelta(minutes=30))  # tuần đang chạy → LOẠI

    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(
        current_user=_admin(), academic_year=year, group_by="major"
    )
    assert resp.insufficient_data is False
    assert resp.comparison is not None
    # 2 tuần hoàn tất, đều TRƯỚC tuần đang chạy; previous < latest.
    assert resp.comparison.latest_complete_week.week_start < run.start.date()
    assert (
        resp.comparison.previous_complete_week.week_start
        < resp.comparison.latest_complete_week.week_start
    )

    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.submitted.count_current == 1  # chỉ W-1 (tuần đang chạy bị loại)
    assert row.submitted.count_previous == 2  # cả hai W-2
    assert row.submitted.delta == -1
    assert row.submitted.delta_pct == -50.0

    # tổng dimension khớp tổng chung (structural — bền với data khác trong qlts_test).
    for milestone in ("submitted", "admitted", "enrolled"):
        tot = getattr(resp.totals, milestone)
        assert tot.count_current == sum(
            getattr(r, milestone).count_current for r in resp.rows
        )
        assert tot.count_previous == sum(
            getattr(r, milestone).count_previous for r in resp.rows
        )
        assert tot.delta == tot.count_current - tot.count_previous


async def test_wow_previous_zero_delta_pct_is_none(
    db: AsyncSession,
    seeded_dependencies: dict,
    officer_user_in_db: dict,
    current_year: int,
):
    """Tuần trước = 0 (mẫu số 0) → delta_pct=None (ưu tiên số tuyệt đối)."""
    year = current_year
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    _end, _run, w1, _w2 = _wow_weeks()
    major, offering = await _seed_catalog(db, year, unit_id)
    _, p = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=w1.start + timedelta(days=2),
    )
    await _seed_history(db, p.id, "submitted", w1.start + timedelta(days=2))

    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(
        current_user=_admin(), academic_year=year, group_by="major"
    )
    row = _find(resp.rows, major.id)
    assert row is not None
    assert row.submitted.count_current == 1
    assert row.submitted.count_previous == 0
    assert row.submitted.delta == 1
    assert row.submitted.delta_pct is None  # mẫu số 0


async def test_wow_group_by_officer_manager_scope(
    db: AsyncSession,
    seeded_dependencies: dict,
    officer_user_in_db: dict,
    current_year: int,
):
    """group_by=officer + manager bị ép về đơn vị của mình (scope_unit_id)."""
    year = current_year
    unit_id = seeded_dependencies["unit_id"]
    officer_id = officer_user_in_db["id"]
    _end, _run, w1, _w2 = _wow_weeks()
    _, offering = await _seed_catalog(db, year, unit_id)
    _, p = await _seed_lead_profile(
        db,
        seeded_dependencies,
        year,
        offering.id,
        officer_id,
        created_at=w1.start + timedelta(days=2),
    )
    await _seed_history(db, p.id, "submitted", w1.start + timedelta(days=2))

    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(
        current_user=_manager(unit_id), academic_year=year, group_by="officer"
    )
    assert resp.scope_unit_id == unit_id  # manager ép về đơn vị của mình
    row = _find(resp.rows, officer_id)
    assert row is not None and not row.is_bucket
    assert row.submitted.count_current == 1


async def test_wow_future_year_insufficient_data(
    db: AsyncSession, seeded_dependencies: dict
):
    """Năm tương lai → chưa bắt đầu → insufficient_data (không bịa 2 tuần 0 giả)."""
    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(current_user=_admin(), academic_year=2200)
    assert resp.insufficient_data is True
    assert resp.comparison is None
    assert resp.rows == []


async def test_wow_past_year_insufficient_data(
    db: AsyncSession, seeded_dependencies: dict
):
    """Năm quá khứ → không có tuần đang chạy thật → insufficient_data."""
    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(current_user=_admin(), academic_year=2020)
    assert resp.insufficient_data is True
    assert resp.comparison is None


async def test_wow_insufficient_when_complete_weeks_fall_in_prior_year(
    db: AsyncSession, seeded_dependencies: dict, monkeypatch
):
    """Đầu tháng 1 (năm HIỆN TẠI): 2 tuần đã-hoàn-tất gần nhất rơi vào tháng 12 NĂM
    TRƯỚC (iso_year != academic_year) → insufficient_data thay vì so nhịp với tuần
    của năm khác. Mock ``today_vn`` về 04/01 để kích hoạt ranh giới ISO-year."""
    year = next(_year_seq)
    # academic_year == today.year → anchor=None (đường "năm hiện tại"); nhưng W-1/W-2
    # rơi tháng 12 năm trước → guard trả insufficient (KHÔNG bịa so sánh lệch năm).
    monkeypatch.setattr(
        "app.services.admission_report_service.today_vn",
        lambda: date(year, 1, 4),
    )
    svc = AdmissionReportService(db)
    resp = await svc.get_week_over_week(
        current_user=_admin(), academic_year=year, group_by="major"
    )
    assert resp.insufficient_data is True
    assert resp.comparison is None
    assert resp.rows == []
