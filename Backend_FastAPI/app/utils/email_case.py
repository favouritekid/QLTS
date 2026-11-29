"""MỘT quy tắc "cùng email, khác hoa thường" cho Python VÀ SQL (R32 / Codex W5 phụ, owner 27-11).

Trước: nhánh "email không đổi" (Python) so ``str.casefold()``, còn kiểm trùng (SQL) so ``lower()`` của PostgreSQL — hai quy tắc
KHÁC nhau ngoài ASCII: ``"Straße".casefold() == "strasse"`` nhưng ``lower('Straße') = 'straße'``; còn ``lower()`` của PostgreSQL
lại tuỳ ``LC_CTYPE`` của CSDL (ở ``C`` nó chỉ hạ chữ ASCII; ở ``en_US.utf8`` nó hạ cả ``É``) — chưa đo locale của CSDL thật, nên
không có hàm Python nào chắc chắn khớp nó.

Chọn: hạ hoa thường CHỈ 26 chữ ASCII ``A–Z → a–z``, mọi ký tự khác giữ nguyên — Python ``str.translate`` (:func:`fold_email_case`)
và SQL ``translate(col, 'A…Z', 'a…z')`` (:data:`ASCII_UPPER` / :data:`ASCII_LOWER`) cho CÙNG một kết quả trên mọi chuỗi, không
phụ thuộc locale, và ``translate`` là hàm IMMUTABLE (R39: chỉ mục duy nhất ``uq_user_email_ascii_fold`` dựng trên chính biểu thức
ấy — :func:`sql_fold_email_case`). Hệ quả: hai địa
chỉ chỉ khác hoa thường NGOÀI ASCII (``Élan@`` / ``élan@``, ``STRASSE@`` / ``straße@``) được coi là KHÁC nhau ở CẢ hai nơi —
không gộp nhầm, không có chỗ "Python bảo không đổi mà SQL bảo trùng" hay ngược lại.

Không dùng cho đăng nhập / quên mật khẩu (tra cứu chính xác — xem ``UserRepository.email_in_use_by_other``).
"""

from sqlalchemy import func

ASCII_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
ASCII_LOWER = "abcdefghijklmnopqrstuvwxyz"

_FOLD = str.maketrans(ASCII_UPPER, ASCII_LOWER)


def fold_email_case(email: str) -> str:
    """Khoá so sánh của một email: CHỈ ``A–Z`` hạ thành ``a–z`` (giống hệt ``translate(…, ASCII_UPPER, ASCII_LOWER)`` của SQL)."""
    return email.translate(_FOLD)


def sql_fold_email_case(column):
    """Vế SQL của :func:`fold_email_case` — MỘT biểu thức cho câu kiểm trùng (``UserRepository.email_in_use_by_other``) VÀ chỉ mục
    duy nhất ``uq_user_email_ascii_fold`` của model (R39, owner 28-11). Migration ``emailfold20261128`` chép NGUYÊN câu tạo chỉ mục
    (migration không import mã ứng dụng); ``tests/unit/test_migration_go_sau_phu_du.py`` so câu ấy với câu biên dịch từ model."""
    return func.translate(column, ASCII_UPPER, ASCII_LOWER)
