# app/services/kpi_errors.py
"""
Lỗi miền của phần KPI: câu tiếng Việt cho người dùng, ``error_code`` cho giao diện.

Mỗi luật một mã, nên giao diện và ca thử phân biệt được "bị ĐÚNG luật này chặn" với
"tình cờ cũng 400". Dịch vụ thuần: không import FastAPI.
"""
from app.utils.exceptions import BusinessRuleViolation, ConflictError

__all__ = ["KpiConflict", "KpiRuleViolation"]


class KpiRuleViolation(BusinessRuleViolation):
    """Thao tác KPI trái luật nghiệp vụ (HTTP 400)."""

    def __init__(self, error_code: str, detail: str):
        super().__init__(detail=detail)
        self.error_code = error_code


class KpiConflict(ConflictError):
    """Dữ liệu KPI đã có sẵn hoặc vừa bị người khác đổi (HTTP 409)."""

    def __init__(self, error_code: str, detail: str):
        super().__init__(detail=detail)
        self.error_code = error_code
