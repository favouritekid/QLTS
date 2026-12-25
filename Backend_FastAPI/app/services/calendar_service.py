# app/services/calendar_service.py
"""
Calendar Service — Working days calculation (Phase A3)

Counts T2-T7 (Mon-Sat) working days per month, excluding holidays from holiday_calendar.
Used by KPI Planning Engine to compute WD_t for reverse-funnel formulas.
"""
import calendar
from datetime import date
from typing import Dict, Optional, Set

from sqlalchemy import select, extract, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config import HolidayCalendar


async def count_working_days(
    db: AsyncSession, year: int, month: int, *, before: Optional[date] = None
) -> int:
    """
    Count working days (T2-T7 = Mon-Sat) in a given month, minus holidays.

    Holiday matching:
    - is_recurring=TRUE: match by month/day regardless of year (e.g. 1/1, 30/4)
    - is_recurring=FALSE: match by exact date (e.g. Tết Nguyên Đán 2026-01-28)
    - No double-counting when both match the same date.

    Args:
        db: Database session (read-only, no commit)
        year: Calendar year (e.g. 2026)
        month: Calendar month (1-12)
        before: Chỉ đếm các ngày TRƯỚC mốc này; dùng cho tháng đang chạy

    Returns:
        Number of working days (≥ 0). Returns 0 if entire month is holidays.

    Raises:
        ValueError: If month not in 1..12
    """
    if not 1 <= month <= 12:
        raise ValueError(f"month must be 1..12, got {month}")
    holidays = await _holiday_dates(db, year, month)
    return _working_days(year, month, holidays, before)


async def count_working_days_by_month(db: AsyncSession, year: int) -> Dict[int, int]:
    """Ngày công theo lịch của cả 12 tháng, đọc cơ sở dữ liệu một lần."""
    holidays = await _holiday_dates(db, year)
    return {month: _working_days(year, month, holidays) for month in range(1, 13)}


async def _holiday_dates(
    db: AsyncSession, year: int, month: Optional[int] = None
) -> Set[date]:
    """
    Ngày nghỉ của một tháng, hoặc của cả năm khi để trống ``month``.

    - Recurring: match month AND day (any year)
    - Non-recurring: match exact date in target year
    """
    first_day = date(year, month or 1, 1)
    last_month = month or 12
    last_day = date(year, last_month, calendar.monthrange(year, last_month)[1])
    recurring = HolidayCalendar.is_recurring == True  # noqa: E712
    if month is not None:
        recurring = and_(recurring, extract("month", HolidayCalendar.date) == month)

    stmt = select(HolidayCalendar.date, HolidayCalendar.is_recurring).where(
        or_(
            # Non-recurring: exact date within the period
            and_(
                HolidayCalendar.is_recurring == False,  # noqa: E712
                HolidayCalendar.date >= first_day,
                HolidayCalendar.date <= last_day,
            ),
            # Recurring: match month/day pattern (any year in DB)
            recurring,
        )
    )
    holidays: Set[date] = set()
    for row_date, is_recurring in (await db.execute(stmt)).all():
        if not is_recurring:
            holidays.add(row_date)
            continue
        # Recurring: use the target year with the stored month/day
        try:
            holidays.add(date(year, row_date.month, row_date.day))
        except ValueError:
            # Edge case: Feb 29 in non-leap year → skip
            continue
    return holidays


def _working_days(
    year: int, month: int, holidays: Set[date], before: Optional[date] = None
) -> int:
    """Số ngày T2-T7 của tháng, trừ ngày nghỉ; ``before`` thì chỉ đếm tới trước mốc ấy."""
    _, last_day_num = calendar.monthrange(year, month)
    days = (date(year, month, day) for day in range(1, last_day_num + 1))
    return sum(
        day.weekday() != 6 and day not in holidays and (before is None or day < before)
        for day in days
    )


# =============================================================================
# HOLIDAY STATUS CHECK (Phase A9)
# =============================================================================

# Known lunar holidays that require manual seeding each year
LUNAR_HOLIDAY_KEYWORDS = ["Tết Nguyên Đán", "Giỗ Tổ Hùng Vương"]
HOLIDAY_COMPLETE_THRESHOLD = 8  # Minimum holidays expected for a complete year


async def get_holiday_status(db: AsyncSession, year: int) -> dict:
    """
    Check if holiday_calendar is sufficiently seeded for a given year.

    Returns dict with:
      - year, total_holidays, has_lunar_holidays, is_complete, warning
    Read-only — no commit.
    """
    from sqlalchemy import func

    # Count holidays applicable to this target year:
    # - Non-recurring: exact year match (lunar dates specific to this year)
    # - Recurring: deduplicated by (month, day) — count each unique date once
    stmt = select(
        HolidayCalendar.name,
        HolidayCalendar.is_recurring,
        HolidayCalendar.year,
        HolidayCalendar.date,
    ).where(
        or_(
            and_(HolidayCalendar.is_recurring == False, HolidayCalendar.year == year),  # noqa: E712
            HolidayCalendar.is_recurring == True,  # noqa: E712
        )
    )
    result = await db.execute(stmt)
    rows = result.all()

    # Deduplicate: recurring holidays may appear in multiple years' seed data
    # Use (month, day) as key for recurring, exact date for non-recurring
    seen_dates: set = set()
    unique_names: list = []
    for name, is_rec, yr, dt in rows:
        key = (dt.month, dt.day) if is_rec else (yr, dt.month, dt.day)
        if key not in seen_dates:
            seen_dates.add(key)
            unique_names.append(name)

    total = len(seen_dates)

    # Check for lunar holidays by keyword match
    all_names = " ".join(unique_names)
    has_tet = any(kw in all_names for kw in ["Tết Nguyên Đán"])
    has_hung_vuong = any(kw in all_names for kw in ["Hùng Vương"])
    has_lunar = has_tet and has_hung_vuong

    is_complete = total >= HOLIDAY_COMPLETE_THRESHOLD and has_lunar

    # Build warning message
    warning = None
    if not is_complete:
        missing = []
        if not has_tet:
            missing.append("Tết Nguyên Đán")
        if not has_hung_vuong:
            missing.append("Giỗ Tổ Hùng Vương")
        if total < HOLIDAY_COMPLETE_THRESHOLD:
            missing.append(f"chỉ có {total}/{HOLIDAY_COMPLETE_THRESHOLD} ngày lễ")
        warning = f"Chưa cấu hình đầy đủ ngày lễ cho năm {year}: {', '.join(missing)}"

    return {
        "year": year,
        "total_holidays": total,
        "has_lunar_holidays": has_lunar,
        "is_complete": is_complete,
        "warning": warning,
    }
