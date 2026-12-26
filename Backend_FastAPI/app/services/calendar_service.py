# app/services/calendar_service.py
"""
Calendar Service — Working days calculation (Phase A3)

Counts T2-T7 (Mon-Sat) working days per month, excluding holidays from holiday_calendar.
Used by KPI Planning Engine to compute WD_t for reverse-funnel formulas.
"""
import calendar
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Set

from sqlalchemy import select, and_, or_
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
    holidays = _holiday_dates(await _holiday_rows(db, year), year)
    return _working_days(year, month, holidays, before)


@dataclass(frozen=True)
class YearCalendar:
    """Lịch của một năm, mọi con số lấy từ cùng một lần đọc."""

    #: Ngày công của từng tháng.
    working_days: Dict[int, int]
    #: Lịch nghỉ còn thiếu gì; đủ thì ``None``.
    warning: Optional[str]


async def read_year_calendar(db: AsyncSession, year: int) -> YearCalendar:
    """
    Ngày công cả 12 tháng kèm kết luận lịch nghỉ đã đủ hay chưa.

    Đọc MỘT câu: đọc hai lần mà quản trị bổ sung ngày lễ ở giữa thì phép kiểm nói lịch đã
    đủ trong khi số ngày công vẫn là của lịch thiếu.
    """
    rows = await _holiday_rows(db, year)
    holidays = _holiday_dates(rows, year)
    return YearCalendar(
        working_days={
            month: _working_days(year, month, holidays) for month in range(1, 13)
        },
        warning=_holiday_status(rows, year)["warning"],
    )


async def _holiday_rows(db: AsyncSession, year: int) -> List[Any]:
    """Mọi dòng lịch nghỉ dùng được cho năm ấy, kể cả lễ lặp lại khai ở năm khác."""
    result = await db.execute(
        select(
            HolidayCalendar.name,
            HolidayCalendar.is_recurring,
            HolidayCalendar.year,
            HolidayCalendar.date,
        ).where(
            or_(
                HolidayCalendar.is_recurring == True,  # noqa: E712
                HolidayCalendar.year == year,
                and_(
                    HolidayCalendar.date >= date(year, 1, 1),
                    HolidayCalendar.date <= date(year, 12, 31),
                ),
            )
        )
    )
    return list(result.all())


def _holiday_dates(rows: Iterable[Any], year: int) -> Set[date]:
    """
    Ngày nghỉ của cả năm.

    - Recurring: match month AND day (any year)
    - Non-recurring: match exact date in target year
    """
    holidays: Set[date] = set()
    for row in rows:
        if not row.is_recurring:
            holidays.add(row.date)
            continue
        # Recurring: use the target year with the stored month/day
        try:
            holidays.add(date(year, row.date.month, row.date.day))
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
    return _holiday_status(await _holiday_rows(db, year), year)


def _holiday_status(rows: Iterable[Any], year: int) -> dict:
    # Count holidays applicable to this target year:
    # - Non-recurring: exact year match (lunar dates specific to this year)
    # - Recurring: deduplicated by (month, day) — count each unique date once
    # Deduplicate: recurring holidays may appear in multiple years' seed data
    # Use (month, day) as key for recurring, exact date for non-recurring
    seen_dates: set = set()
    unique_names: list = []
    for name, is_rec, yr, dt in rows:
        if not is_rec and yr != year:
            continue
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
