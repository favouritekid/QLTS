"""Datetime formatting helpers for Vietnamese locale.

Naive datetimes are treated as app-local time (``settings.TIMEZONE``) to
match the convention used by ``notification_tasks.py:239-240`` which
localises naive ``Consultation.scheduled_at`` with
``pytz.timezone(settings.TIMEZONE)``. Aware datetimes are converted to
``Asia/Ho_Chi_Minh`` for display.

Used by notification payload builders when rendering into channels that
require specific formats (e.g., Zalo ZNS DATE fields capped at 20 chars).
"""
from datetime import date, datetime, time, timezone
from typing import Optional, Union
from zoneinfo import ZoneInfo

from app.config import settings

_APP_TZ = ZoneInfo(settings.TIMEZONE)  # source tz for naive inputs (app convention)
_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")  # display tz for output


def _to_display(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        # Naive values are app-local time — matches notification_tasks.py:239-240.
        dt = dt.replace(tzinfo=_APP_TZ)
    return dt.astimezone(_VN_TZ)


def normalize_to_utc(dt: datetime) -> datetime:
    """Đưa một mốc thời gian về UTC **có múi giờ**, theo quy ước của repo.

    Naive = giờ app (``settings.TIMEZONE``) — cùng quy ước với ``_to_display``
    và ``notification_tasks.py``. Đây là chỗ dễ sai một cách âm thầm: coi naive
    là UTC thì một giá trị như ``2026-08-05T23:30`` (người dùng gõ giờ Việt
    Nam) sẽ được hiểu thành 06:30 sáng **hôm sau** giờ VN, và mọi phép so theo
    ngày lịch lệch đúng một ngày.

    Dùng khi một giá trị vừa phải đem đi SO SÁNH vừa phải được GHI XUỐNG: chuẩn
    hoá một lần rồi dùng chung, để phép so và giá trị lưu không bao giờ nói hai
    thời điểm khác nhau.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_APP_TZ)
    return dt.astimezone(timezone.utc)


def vn_calendar_date(dt: datetime) -> date:
    """Ngày lịch Việt Nam của một mốc thời gian (naive = giờ app).

    Cặp với ``normalize_to_utc``: cả hai đọc naive theo cùng một quy ước, nên
    "ngày lịch của giá trị sắp ghi" và "ngày lịch của giá trị đã ghi" luôn khớp.
    """
    return normalize_to_utc(dt).astimezone(_VN_TZ).date()


def today_vn() -> date:
    """Current calendar day in ``Asia/Ho_Chi_Minh``.

    Use when comparing against ``Date`` columns (admission-round windows,
    due dates) so the day boundary doesn't drift by one around UTC
    midnight on a container running in UTC. ``date.today()`` reads the
    container clock (UTC in prod) and would flip a day early/late near
    midnight VN time. See the public-admissions round-eligibility filter.
    """
    return datetime.now(_VN_TZ).date()


def vn_day_start(day: date) -> datetime:
    """0 giờ Việt Nam của ngày ấy, để lọc cột có múi giờ theo ngày."""
    return datetime.combine(day, time.min, tzinfo=_VN_TZ)


def format_vn_date(dt: Optional[Union[date, datetime]]) -> str:
    """Return ``DD/MM/YYYY`` (10 chars). Empty string if None.

    Accepts both ``date`` and ``datetime``. ``Invoice.due_date`` and a
    handful of other DB columns are typed ``Mapped[date]`` (no tzinfo,
    just calendar day) — for those the timezone conversion is a no-op
    and we format directly. ``datetime`` inputs go through
    ``_to_display``: naive treated as ``settings.TIMEZONE``, aware
    converted to ``Asia/Ho_Chi_Minh``.

    Order of ``isinstance`` matters: ``datetime`` is a subclass of
    ``date``, so check ``datetime`` first to avoid stripping tzinfo
    from aware datetimes.
    """
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        return _to_display(dt).strftime("%d/%m/%Y")
    # Plain ``date``: no timezone semantics, format the calendar day
    # as-is. Avoids the ``AttributeError: 'datetime.date' object has
    # no attribute 'tzinfo'`` regression.
    return dt.strftime("%d/%m/%Y")


def format_vn_datetime(dt: Optional[datetime]) -> str:
    """Return ``DD/MM/YYYY HH:MM`` (16 chars). Empty string if None.

    Naive inputs treated as ``settings.TIMEZONE`` (app-local); aware
    inputs converted to ``Asia/Ho_Chi_Minh`` for display. Unlike
    ``format_vn_date``, this requires a ``datetime`` because the
    output renders a clock time — passing a plain ``date`` would
    silently print ``00:00`` and hide the call-site bug.
    """
    if dt is None:
        return ""
    return _to_display(dt).strftime("%d/%m/%Y %H:%M")


def format_zalo_schedule_time(dt: Optional[datetime]) -> str:
    """Return ``HH:MM:SS DD/MM/YYYY`` (19 chars) for the Zalo ZNS DATE param.

    Zalo ZBS template DATE param (e.g. template 569736 ``schedule_time``) only
    accepts this time-first layout; ``DD/MM/YYYY HH:MM`` is rejected with error
    -1124 "schedule_time has invalid format" (verified by a real prod send
    2026-06-19). Same TZ semantics as ``format_vn_datetime`` (naive = app TZ,
    aware → Asia/Ho_Chi_Minh).
    """
    if dt is None:
        return ""
    return _to_display(dt).strftime("%H:%M:%S %d/%m/%Y")
