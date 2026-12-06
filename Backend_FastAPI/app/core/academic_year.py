# app/core/academic_year.py
"""Biên năm tuyển sinh — MỘT nguồn cho phép đọc chặt ``current_intake_year`` (menu L1b).

Route bảng chỉ tiêu năm khai ``Path(..., ge=2000, le=2100)`` (``app/routers/admission_review.py``); ca B29
(``tests/unit/test_menu_dong_bo_quyen_catalog.py``) khoá hai hằng này BẰNG ``ge`` / ``le`` đọc từ metadata của route THẬT —
đổi một bên mà quên bên kia ⇒ CI đỏ (CLAUDE.md §7).
"""

ACADEMIC_YEAR_MIN = 2000
ACADEMIC_YEAR_MAX = 2100
