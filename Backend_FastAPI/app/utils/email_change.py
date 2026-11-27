"""Đổi email của tài khoản — MỘT nguồn cho màn Quản trị (``PUT /api/admin/users/{id}``) và màn Hồ sơ cá nhân (``PUT
/api/profile``).

Owner 26-11 (R3, bảng câu chữ 3.3): chỉ kiểm dạng email khi email THỰC SỰ ĐỔI. Trước đây cả hai màn kiểm dạng TRƯỚC khi so
"có đổi không" ⇒ một tài khoản đang mang email cũ sai dạng không lưu được BẤT KỲ thay đổi nào khác (khoá, đổi vai…).
Câu báo lỗi: bảng câu chữ 3.1 / 3.2 (owner duyệt nguyên văn).

"Không đổi" = so sau khi bỏ khoảng trắng hai đầu, không phân biệt hoa thường (cùng một hộp thư với ứng dụng này), TRƯỚC khi
kiểm dạng; sau khi kiểm dạng (``EmailStr`` có thể chuẩn hoá phần tên miền) so thêm một lần nữa.
"""
from typing import Optional

from fastapi import HTTPException, status
from pydantic import EmailStr, TypeAdapter, ValidationError

#: Bảng câu chữ 3.1 — ``{email}`` là chuỗi người dùng vừa gõ (đã bỏ khoảng trắng hai đầu).
EMAIL_INVALID_DETAIL_TEMPLATE = 'Email "{email}" không hợp lệ. Kiểm tra lại cách viết.'
#: Bảng câu chữ 3.2 + cổng kiểm trùng: ``app.services.user_service.EMAIL_TAKEN_DETAIL`` / ``assert_email_free`` (R25 — MỘT nguồn
#: cho router + dịch vụ; dịch vụ không import FastAPI nên không đặt ở tệp này).

_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def email_unchanged(new_email: str, stored_email: Optional[str]) -> bool:
    """Email gửi lên có phải CHÍNH email đang lưu không (bỏ khoảng trắng; hoa thường theo ``email_case.fold_email_case`` — CÙNG
    quy tắc với câu kiểm trùng SQL, R32 / W5 phụ; trước đây ``casefold`` coi ``STRASSE@`` là "không đổi" so với ``straße@``)."""
    from app.utils.email_case import fold_email_case

    if stored_email is None:
        return False
    return fold_email_case(new_email.strip()) == fold_email_case(stored_email.strip())


async def resolve_email_change(
    db, new_email_raw: Optional[str], stored_email: Optional[str], *, user_id: Optional[int]
) -> Optional[str]:
    """Email MỚI hợp lệ cần ghi, hoặc ``None`` khi không đổi (vắng / rỗng / trùng email đang lưu — KHÔNG kiểm dạng).

    Đổi thật: sai dạng ⇒ 422 :data:`EMAIL_INVALID_DETAIL_TEMPLATE`; đã thuộc tài khoản KHÁC (``user_id`` = người đang sửa) —
    so KHÔNG phân biệt hoa thường (R22 / Codex T8, ``UserRepository.email_in_use_by_other``) ⇒ 409 ``DUPLICATE_RESOURCE`` + ``user_service.EMAIL_TAKEN_DETAIL``."""
    if new_email_raw is None or not new_email_raw.strip():
        return None
    cleaned = new_email_raw.strip()
    if email_unchanged(cleaned, stored_email):
        return None
    try:
        valid = _EMAIL_ADAPTER.validate_python(cleaned)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=EMAIL_INVALID_DETAIL_TEMPLATE.format(email=cleaned),
        ) from None
    if email_unchanged(valid, stored_email):
        return None
    from app.services.user_service import assert_email_free

    await assert_email_free(db, valid, exclude_user_id=user_id)
    return valid
