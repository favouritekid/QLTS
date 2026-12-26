"""Quy đổi cột ``notification_delivery.error_reason`` thành mã lý do AN TOÀN.

Cột này có thể chứa chữ của ngoại lệ hoặc của nhà cung cấp (số điện thoại,
email, token). Vì vậy chỉ nhận theo danh sách cho phép: kết quả luôn dựng từ
hằng ở đây cộng nhiều nhất một số nguyên đã khớp mẫu, không bao giờ chép lại
đoạn nào của câu lỗi.
"""
import re
from typing import Any

UNKNOWN_REASON = "không rõ lý do"
EMAIL_REFUSED_REASON = "máy chủ thư không nhận, xem nhật ký"

# Mã là chính cả câu lỗi.
_WORD_CODES = (
    "no_zalo_bot_link",
    "empty_text",
    "consent_not_granted",
    "consent_revoked",
    "preference_disabled",
    "quota_exhausted",
    "circuit_breaker_open",
    "channel_not_implemented",
    "execute_delivery_not_supported",
    "queued_stale_max_retries",
    "delivery_failed",
)

# Câu cố định mà hệ thống ghi ⇒ mã.
_FIXED_SENTENCES = {
    "EmailService.send_delivery_email returned False": EMAIL_REFUSED_REASON,
    "reconcile: queued_stale_max_retries": "queued_stale_max_retries",
    "No valid phone number for Zalo delivery": "no_phone",
    "No zalo_template_id in payload_snapshot": "no_zalo_template_id",
    "Delivery has neither user_id nor destination": "no_destination",
}

# Các mẫu đều neo ở đầu câu và chỉ dùng ``[0-9]`` (``\d`` nhận cả chữ số lạ).
_RETRY_WRAPPER = re.compile(r"max_retries_exceeded \([0-9]{1,6}\): ")
_EXHAUSTED = re.compile(r"(quota_exhausted|circuit_breaker_open)_max_retries \([0-9]{1,6}\)")
_ZALO_NUMBER = re.compile(r"(Zalo error|Zalo callback error|Zalo Bot error) (-?[0-9]{1,6}):")
_ZALO_WORD = re.compile(r"(?:Zalo error|Zalo Bot error) ([a-z_]{1,40}):")
_SMTP_CODE = re.compile(
    r"(?:Unexpected error: )?[A-Za-z_][A-Za-z0-9_]{0,80}"
    r"\[(?:[a-z_]{1,20}=-?[0-9]{1,9} )*smtp_code=([2-5][0-9]{2})(?![0-9])"
)
_USER_NOT_FOUND = re.compile(r"User [0-9]{1,12} not found")
_USER_NO_EMAIL = re.compile(r"User [0-9]{1,12} has no email")

# Mọi mã nhận diện được đều nằm ở đầu câu.
_MAX_SCANNED = 500


def classify_failure_reason(raw: Any) -> str:
    """Hàm thuần, không ném lỗi với mọi đầu vào."""
    if not isinstance(raw, str):
        return UNKNOWN_REASON
    text = raw[:_MAX_SCANNED]

    # Bóc lớp bọc trước: số trong ngoặc của nó không phải mã lỗi.
    wrapper = _RETRY_WRAPPER.match(text)
    if wrapper:
        text = text[wrapper.end():]

    if text in _WORD_CODES:
        # Trả hằng của mình, không trả chính chuỗi đầu vào.
        return _WORD_CODES[_WORD_CODES.index(text)]
    if text in _FIXED_SENTENCES:
        return _FIXED_SENTENCES[text]

    match = _EXHAUSTED.fullmatch(text)
    if match:
        return "quota_exhausted" if match[1] == "quota_exhausted" else "circuit_breaker_open"
    match = _ZALO_NUMBER.match(text)
    if match:
        return f"{match[1]} {int(match[2])}"
    # ``zalo_error_code_text`` có thể in hằng của hệ thống vào chỗ của mã số.
    match = _ZALO_WORD.match(text)
    if match and match[1] in _WORD_CODES:
        return _WORD_CODES[_WORD_CODES.index(match[1])]
    match = _SMTP_CODE.match(text)
    if match:
        return f"smtp_code={int(match[1])}"
    if _USER_NOT_FOUND.fullmatch(text):
        return "user_not_found"
    if _USER_NO_EMAIL.fullmatch(text):
        return "no_email"
    if text.startswith("Unexpected error: "):
        return "unexpected_error"
    return UNKNOWN_REASON
