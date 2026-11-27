"""MỘT quy tắc "cùng email, khác hoa thường" cho Python VÀ SQL (R32 / Codex W5 phụ, owner 27-11).

Trước: nhánh "email không đổi" (Python) so ``str.casefold()``, còn kiểm trùng (SQL) so ``lower()`` của PostgreSQL — hai quy tắc
KHÁC nhau ngoài ASCII: ``"Straße".casefold() == "strasse"`` nhưng ``lower('Straße') = 'straße'``; còn ``lower()`` của PostgreSQL
lại tuỳ ``LC_CTYPE`` của CSDL (ở ``C`` nó chỉ hạ chữ ASCII; ở ``en_US.utf8`` nó hạ cả ``É``) — chưa đo locale của CSDL thật, nên
không có hàm Python nào chắc chắn khớp nó.

Chọn: hạ hoa thường CHỈ 26 chữ ASCII ``A–Z → a–z``, mọi ký tự khác giữ nguyên — Python ``str.translate`` (:func:`fold_email_case`)
và SQL ``translate(col, 'A…Z', 'a…z')`` (:data:`ASCII_UPPER` / :data:`ASCII_LOWER`) cho CÙNG một kết quả trên mọi chuỗi, không
phụ thuộc locale, và ``translate`` là hàm IMMUTABLE (dựng được chỉ mục duy nhất trên biểu thức ấy ở đoàn sau). Hệ quả: hai địa
chỉ chỉ khác hoa thường NGOÀI ASCII (``Élan@`` / ``élan@``, ``STRASSE@`` / ``straße@``) được coi là KHÁC nhau ở CẢ hai nơi —
không gộp nhầm, không có chỗ "Python bảo không đổi mà SQL bảo trùng" hay ngược lại.

Không dùng cho đăng nhập / quên mật khẩu (tra cứu chính xác — xem ``UserRepository.email_in_use_by_other``).
"""

ASCII_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
ASCII_LOWER = "abcdefghijklmnopqrstuvwxyz"

_FOLD = str.maketrans(ASCII_UPPER, ASCII_LOWER)


def fold_email_case(email: str) -> str:
    """Khoá so sánh của một email: CHỈ ``A–Z`` hạ thành ``a–z`` (giống hệt ``translate(…, ASCII_UPPER, ASCII_LOWER)`` của SQL)."""
    return email.translate(_FOLD)
