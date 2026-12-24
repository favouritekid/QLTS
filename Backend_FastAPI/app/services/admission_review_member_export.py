# app/services/admission_review_member_export.py
"""S1 "lần xét theo danh sách" — dựng tệp XLSX của bảng kiểm (M3). Hàm THUẦN: nhận chữ đã tính sẵn (``admission_review_member_view``),
trả bytes; không CSDL, không log, không FastAPI.

Ô chữ LUÔN ghi kiểu chuỗi (``data_type = "s"``): họ tên mở đầu bằng ``= + - @`` không bao giờ chạy như công thức. Không dùng
``sanitize_csv_cell`` (thêm dấu nháy vào dữ liệu và ghi giá trị vào log). Ký tự điều khiển mà XML không nhận thì bỏ — một ký tự lạ
trong một họ tên không được làm hỏng cả tệp.
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from app.constants.admission_circular import VN_TZ
from app.services import admission_review_reason_catalog as catalog
from app.services.admission_review_member_view import EXPORT_HEADERS

SHEET_TITLE = "Kiểm hồ sơ"
DISCLAIMER = "Kết quả nháp, chưa giữ chỗ; đủ ở bước kiểm chưa phải trúng tuyển."
NO_OLD_DECISION = "Chưa gắn"
NO_FILTER = "Toàn bộ danh sách"
_COLUMN_WIDTHS = (6, 16, 28, 18, 12, 42, 48, 18, 48)

#: Ký tự ngoài tập ``Char`` của XML 1.0 (bao trùm tập openpyxl cấm).
_RE_OUTSIDE_XML = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


def export_filename(seq_no: int, academic_year: int) -> str:
    """Tên tệp ASCII, không mang dữ liệu cá nhân."""
    return "kiem-ho-so-lan-xet-%d-nam-%d.xlsx" % (int(seq_no), int(academic_year))


def _date_text(value: date) -> str:
    return "%02d/%02d/%04d" % (value.day, value.month, value.year)


def old_decision_text(old_decision: Optional[Mapping[str, Any]]) -> str:
    if old_decision is None:
        return NO_OLD_DECISION
    return "Số %s, ngày ký %s" % (old_decision["number"], _date_text(old_decision["signed_on"]))


def checked_at_text(run_id: int, finished_at: datetime) -> str:
    """Giờ kiểm theo giờ Việt Nam + số lượt."""
    local = finished_at.astimezone(VN_TZ)
    return "%02d:%02d ngày %s (lượt #%d)" % (local.hour, local.minute, _date_text(local), int(run_id))


def filter_text(*, result: Optional[str], owner_group: Optional[str]) -> str:
    """Chữ "Bộ lọc" ở đầu tệp — chỉ nhãn cố định của hệ thống. Không nhận chữ người dùng gõ ở ô tìm (có thể là số CCCD dán nhầm)."""
    parts: List[str] = []
    if result is not None:
        label = catalog.ACTION_NEEDED_LABEL if result == catalog.RESULT_ACTION_NEEDED else catalog.RESULT_LABELS[result]
        parts.append("Kết quả: %s" % label)
    if owner_group is not None:
        parts.append("Ai xử lý: %s" % catalog.OWNER_GROUP_LABELS[owner_group])
    return "; ".join(parts) or NO_FILTER


def _put(ws: Any, row_no: int, col_no: int, value: Any) -> Any:
    """NƠI DUY NHẤT ghi ô của tệp."""
    cell = ws.cell(row=row_no, column=col_no)
    if isinstance(value, str):
        cell.value = _RE_OUTSIDE_XML.sub("", value)
        cell.data_type = "s"  # openpyxl tự biến chuỗi mở đầu bằng "=" thành công thức — ép lại thành chữ
    else:
        cell.value = value
    return cell


def build_workbook(*, heading: Sequence[Tuple[str, Optional[str]]], rows: Sequence[Sequence[Any]]) -> bytes:
    """Phần đầu (mỗi cặp ``(nhãn, chữ)`` một dòng; chữ ``None`` ⇒ dòng một ô) · dòng trống · tên cột · dữ liệu."""
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_TITLE
    bold = Font(bold=True)
    for i, (label, value) in enumerate(heading, 1):
        _put(ws, i, 1, label).font = bold
        if value is not None:
            _put(ws, i, 3, value)
    header_row = len(heading) + 2
    for col, name in enumerate(EXPORT_HEADERS, 1):
        _put(ws, header_row, col, name).font = bold
        ws.column_dimensions[ws.cell(row=header_row, column=col).column_letter].width = _COLUMN_WIDTHS[col - 1]
    wrap = Alignment(vertical="top", wrap_text=True)
    for r, row in enumerate(rows, header_row + 1):
        for col, value in enumerate(row, 1):
            if value is not None:
                _put(ws, r, col, value).alignment = wrap
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1).coordinate
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
