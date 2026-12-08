# app/middleware/exception_handlers.py
"""
Exception handlers for converting custom exceptions to HTTP responses.

This module provides handlers that automatically convert our custom exceptions
(defined in app.utils.exceptions) to appropriate HTTP responses, eliminating
the need to manually catch and convert them in routers.

Usage:
    In main.py:
        from app.middleware import register_exception_handlers
        register_exception_handlers(app)

    In services:
        raise UserNotFoundError(f"User {user_id} not found")

    Result:
        Automatically returns HTTP 404 with proper JSON response
"""

import ast
import builtins
import dataclasses
import functools
import importlib
import importlib.util
import inspect
import logging
import re
import textwrap
import typing

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AliasChoices, AliasPath, BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import HTTPConnection as StarletteHTTPConnection

from app.core.log_redaction import (
    PII_BODY_ROUTE_PREFIXES,
    SMS_BEARER_PREFIXES,
    dinh_dang_traceback_an_toan,
    la_loi_csdl,
    mo_ta_loi,
    redact_text,
    thay_loi_csdl_trong_chuoi,
)
from app.utils.exceptions import (
    BaseAppException,
    ResourceNotFoundError,
    UserNotFoundError,
    LeadNotFoundError,
    OrganizationNotFoundError,
    SessionNotFoundError,
    DuplicateResourceError,
    ValidationError,
    DataValidationError,
    FileValidationError,
    FileSizeError,
    FileTypeError,
    BusinessRuleViolation,
    AuthenticationError,
    InvalidCredentials,
    InvalidToken,
    SessionRevokedError,
    PermissionDeniedError,
    ServiceError,
    CacheServiceError,
    SessionServiceError,
    SessionRevocationError,
    EmailServiceError,
    UserServiceError,
    WebSocketServiceError,
)

logger = logging.getLogger(__name__)

#: Câu ``detail`` của mọi 422 do Pydantic (bảng câu chữ 26-11, mục 2.1 — owner duyệt; trước: "Request validation failed").
#: ``error_code`` (``VALIDATION_ERROR``) và danh sách ``errors`` KHÔNG đổi — giao diện rẽ nhánh theo hai thứ ấy.
VALIDATION_FAILED_DETAIL = "Dữ liệu gửi lên chưa hợp lệ."

# Đường dẫn mang bí mật (mã SMS PR-5 §11.3, token xác nhận nhập học,
# magic-link) → KHÔNG được log nguyên. Mẫu che chỉ khai MỘT lần ở
# `app/core/log_redaction.py` (V6) — đừng chép lại danh sách tiền tố ở đây.
# Ghi chú: dòng log của các handler dưới đây còn đi qua `RedactingFilter` ở
# handler gốc; `_redact_path` là lớp phụ cho trường `extra["path"]`.


def _redact_path(path: str) -> str:
    """Che phần bí mật trong path trước khi đưa vào log (giữ tiền tố route)."""
    return redact_text(path)


def _chi_tiet_an_toan(exc: BaseException) -> str:
    """``exc.detail`` để GHI LOG: nếu ngoại lệ bọc một lỗi CSDL (``raise …(f"…{e}")
    from e``) thì phần chữ đã nội suy từ lỗi CSDL được thay bằng tóm tắt (V6 vòng 4 —
    ngừng ghi nội dung lỗi PostgreSQL). Phản hồi cho client KHÔNG đổi."""
    return thay_loi_csdl_trong_chuoi(str(getattr(exc, "detail", "")), exc)


def _traceback_cho_log(exc: BaseException) -> tuple:
    """(``exc_info``, hậu tố câu log) cho một lỗi ghi ở mức ERROR kèm khung ngăn xếp (R46 (3)). Lỗi CSDL — hoặc ngoại lệ BỌC lỗi CSDL
    qua ``__cause__`` / ``__context__`` (``DuplicateResourceError … from IntegrityError``, ``UserServiceError`` ném trong ``except``) —
    thì ``exc_info=True`` làm trình định dạng in lại thông điệp THÔ của lỗi gốc (``DETAIL: Key (email)=(…)``, ``[parameters: …]``) ⇒
    KHÔNG dùng; thay bằng khung ngăn xếp ``dinh_dang_traceback_an_toan`` (thông điệp CSDL đã thành tóm tắt SQLSTATE / ràng buộc)
    nối vào câu log. Lỗi khác ⇒ ``exc_info=True`` như cũ."""
    try:
        if la_loi_csdl(exc):
            return False, "\n" + dinh_dang_traceback_an_toan(exc)
    except Exception:  # noqa: BLE001 - bộ ghi log hỏng không được làm hỏng bộ xử lý lỗi; hỏng => bỏ khung (fail-closed)
        return False, ""
    return True, ""


def _no_log_input_422(path: str, route=None) -> bool:
    """MỘT vị từ: route mà lỗi 422 chỉ được ghi vào log ở dạng ĐÃ CHUẨN HOÁ
    (:func:`_safe_422_error_for_log`) — không ``input`` / ``msg`` / ``ctx``, ``loc`` chỉ giữ
    phần chứng minh được an toàn. PHẢN HỒI cho chính người gửi KHÔNG đổi.

    * Route mang bearer code SMS (path HOẶC body opt-out) — ``input`` có thể là raw code
      (§11.3).
    * Route văn bản Hội đồng (``PII_BODY_ROUTE_PREFIXES``) — thân request mang danh sách mã
      hồ sơ (CCCD); lỗi kiểu ``missing`` trả CẢ thân request trong ``input``; khoá JSON thừa
      (``extra="forbid"``) nằm trong ``loc``. Khớp theo ĐOẠN đường dẫn
      (``/api/admission-config/council-documentsX`` không khớp).
    * (MFA-422, 08-12-2026) ``route`` nhận BÍ MẬT không phải mật khẩu — nhận diện theo MÔ HÌNH
      (:func:`route_receives_secret`): ``mfa_token``, mã TOTP / mã dự phòng, phiếu / token, mã
      xác minh đi kèm bearer token trên đường dẫn… ``route`` vắng (người gọi chỉ có đường dẫn)
      ⇒ chỉ xét hai luật trên.
    """
    return (
        path.startswith(SMS_BEARER_PREFIXES)
        or path == "/api/public/sms/opt-out"
        or any(path == t or path.startswith(t + "/") for t in PII_BODY_ROUTE_PREFIXES)
        or (route is not None and route_receives_secret(route))
    )


# Phần tử ĐẦU của ``loc`` do FastAPI đặt (nơi tham số nằm) — tập cố định, không do client.
_JOIN_PARAMS_422 = frozenset({"body", "query", "path", "header", "cookie"})
# Nhãn cố định thay cho mọi phần tử chuỗi của ``loc`` không chứng minh được là tên trường
# khai trong schema (khoá JSON thừa, khoá của dict, nhãn nhánh union …).
UNDECLARED_LOC_LABEL = "<khong-khai>"


class _UnreadableRouteMetadata(Exception):
    """Metadata của route / model không đọc được theo cách đã biết ⇒ người gọi đi nhánh an toàn."""


def _alias_strings(alias) -> list:
    """Mọi tên CHUỖI mà một ``alias`` / ``validation_alias`` của Pydantic có thể khớp ở thân
    request (B0, kế hoạch bản 5 H″.2 + bản 6 điểm 1): chuỗi; mọi phần tử chuỗi của
    ``AliasPath``; mọi lựa chọn của ``AliasChoices`` — kể cả ``AliasPath`` nằm TRONG
    ``AliasChoices``. Kiểu lạ ⇒ :class:`_UnreadableRouteMetadata` (người gọi chọn nhánh an toàn)."""
    if alias is None:
        return []
    if isinstance(alias, str):
        return [alias]
    if isinstance(alias, AliasPath):
        return [p for p in alias.path if isinstance(p, str)]
    if isinstance(alias, AliasChoices):
        out: list = []
        for choice in alias.choices:
            out.extend(_alias_strings(choice))
        return out
    raise _UnreadableRouteMetadata("alias kiểu lạ: " + type(alias).__name__)


def _declared_names_of_type(annotation_type, out: set, seen: set) -> None:
    """Gom tên (+ ``alias`` + mọi tên chuỗi của ``validation_alias``) mọi trường của các model
    Pydantic nằm trong chú thích kiểu ``annotation_type`` (đệ quy qua ``Optional`` / ``List`` /
    ``Dict`` / ``Union`` / model lồng). ``validation_alias`` kiểu lạ ⇒ ném (người gọi chọn tập
    rỗng = fail-closed)."""
    if id(annotation_type) in seen:
        return
    seen.add(id(annotation_type))
    if isinstance(annotation_type, type) and issubclass(annotation_type, BaseModel):
        for field_name, f in annotation_type.model_fields.items():
            out.add(field_name)
            if isinstance(f.alias, str):
                out.add(f.alias)
            out.update(_alias_strings(f.validation_alias))
            _declared_names_of_type(f.annotation, out, seen)
        return
    for arg in typing.get_args(annotation_type):
        _declared_names_of_type(arg, out, seen)


def _declared_names_of_route(route) -> frozenset:
    """Tên tham số + tên trường schema mà ROUTE đã khớp khai (body / query / path / header /
    cookie, kể cả của dependency con). Không đọc được ⇒ tập RỖNG (fail-closed: mọi chuỗi
    của ``loc`` thành nhãn cố định)."""
    out: set = set()
    try:
        stack = [getattr(route, "dependant")]
        seen: set = set()
        while stack:
            d = stack.pop()
            for group in (
                "path_params",
                "query_params",
                "header_params",
                "cookie_params",
                "body_params",
            ):
                for f in getattr(d, group, None) or ():
                    for name in (getattr(f, "name", None), getattr(f, "alias", None)):
                        if isinstance(name, str):
                            out.add(name)
                    _declared_names_of_type(
                        getattr(getattr(f, "field_info", None), "annotation", None),
                        out,
                        seen,
                    )
            stack.extend(getattr(d, "dependencies", None) or ())
    except Exception:  # noqa: BLE001 — bộ chuẩn hoá log không được làm hỏng request
        return frozenset()
    return frozenset(out)


def _safe_422_error_for_log(errors: list, route) -> list:
    """MỘT chỗ chuẩn hoá lỗi 422 trước khi ghi log cho MỌI route của
    :func:`_no_log_input_422` (F217). Chỉ giữ thứ CHỨNG MINH được an toàn:

    * ``type`` — mã lỗi do Pydantic / mã nguồn đặt, không lấy từ dữ liệu gửi lên;
    * ``loc`` đã chuẩn hoá — số nguyên (chỉ số phần tử danh sách) giữ nguyên; phần tử ĐẦU
      thuộc tập nơi tham số cố định giữ nguyên; chuỗi khác CHỈ giữ khi là tên trường / tham
      số khai trong schema của route (:func:`_declared_names_of_route`), còn lại thay
      :data:`UNDECLARED_LOC_LABEL` (khoá JSON thừa có thể chính là một CCCD).

    Bỏ hẳn ``input``, ``msg``, ``ctx``, ``url`` (``msg`` / ``ctx`` có thể nội suy giá trị)."""
    declared_names = _declared_names_of_route(route) if route is not None else frozenset()
    return [
        {"type": _safe_error_type(e), "loc": _filter_loc(e.get("loc"), declared_names)}
        for e in errors
    ]


def _safe_error_type(error: dict) -> str:
    """``type`` của một lỗi 422 — mã do Pydantic / mã nguồn đặt; không phải chuỗi ⇒ nhãn cố định."""
    t = error.get("type")
    return t if isinstance(t, str) else UNDECLARED_LOC_LABEL


def _filter_loc(loc, declared_names, *, first_is_source: bool = True) -> list:
    """``loc`` đã lọc (MỘT nguồn cho log F217 lẫn chuẩn hoá B0): số nguyên giữ nguyên; phần tử
    ĐẦU thuộc tập nơi tham số cố định giữ nguyên (``first_is_source`` — lỗi của
    ``RequestValidationError``); chuỗi khác CHỈ giữ khi là tên khai trong schema, còn lại thay
    :data:`UNDECLARED_LOC_LABEL`. ``first_is_source=False``: lỗi dựng thẳng từ một model (nhánh
    Admin tạo người dùng) — mọi phần tử đều phải là tên khai."""
    out = []
    for i, p in enumerate(loc or ()):
        if isinstance(p, int) and not isinstance(p, bool):
            out.append(p)
        elif isinstance(p, str) and (
            (first_is_source and i == 0 and p in _JOIN_PARAMS_422)
            or ((i > 0 or not first_is_source) and p in declared_names)
        ):
            out.append(p)
        else:
            out.append(UNDECLARED_LOC_LABEL)
    return out


# ============================================================================
# B0 (05-12-2026) — 422 CỦA ROUTE NHẬN MẬT KHẨU KHÔNG DỘI GIÁ TRỊ
# ============================================================================
# Kế hoạch form mật khẩu bản 4 §H′ + bản 5 §H″ + bản 6 (CHỐT). Tầng CHỦ SỞ HỮU bất biến: handler 422
# của tệp này (:func:`pydantic_validation_error_handler`). Nhánh Admin tạo người dùng (tự dựng 422 từ
# ``Form``) gọi lại CÙNG bộ chuẩn hoá qua :func:`model_validation_422_response` — một nguồn (CLAUDE.md §7).
#
# "Route nhận mật khẩu" xác định theo MÔ HÌNH của route, KHÔNG theo đường dẫn:
#   * thân (JSON / form) khai qua ``dependant.body_params`` — duyệt ĐỆ QUY dependency con (``Form`` của
#     ``OAuth2PasswordRequestForm``), model LỒNG, tên ``name`` / ``alias`` / ``validation_alias`` (chuỗi,
#     ``AliasChoices``, ``AliasPath`` — kể cả ``AliasPath`` nằm trong ``AliasChoices``) khớp
#     :data:`PASSWORD_NAME_MARKER`;
#   * route ĐỌC THÂN thủ công (``.json()`` / ``.body()`` / ``.form()`` / ``.stream()`` / ``receive`` trên
#     đối tượng request — lần theo endpoint ⇒ dependency ⇒ hàm nhận request): phân loại gắn với ROUTE ở
#     :data:`MANUAL_BODY_PASSWORD_ROUTES` / :data:`MANUAL_BODY_NOT_PASSWORD_ROUTES`; CHƯA phân loại ⇒
#     coi là nhận mật khẩu (và khoá tĩnh đỏ);
#   * không đọc được metadata (ngoại lệ, route không phải ``APIRoute``, kiểu lạ) ⇒ coi là nhận mật khẩu
#     (fail-safe: che bớt, không bao giờ để lọt).
# Với route nhận mật khẩu, MỌI lỗi 422 — cả PHẢN HỒI lẫn ``extra`` của LOG — chỉ còn ``type``, ``loc`` đã
# lọc và ``msg`` = câu tiếng Việt CỐ ĐỊNH theo ``type`` (bỏ ``input`` / ``ctx`` / ``url`` và giá trị ``msg``
# thô: validator tự viết có thể nội suy giá trị vào ``msg`` / ``ctx``; ``input`` của lỗi ``missing`` là CẢ
# thân request). HỢP ĐỒNG VỚI GIAO DIỆN (05-12-2026): tên khoá ``msg`` giữ như trước B0 — ``readApiError``
# (``frontend/src/lib/error-handler.ts``) loại phần tử thiếu ``msg``; đổi tên khoá ⇒ mất câu "ô X chưa hợp
# lệ" theo nhãn ô trên cả tám route (ca khoá ``test_hop_dong_422_*`` + mẫu dùng chung với giao diện).
# Ngoại lệ duy nhất (owner 05-12-2026): lỗi LUẬT ở ô mật khẩu MỚI hiện :data:`PASSWORD_RULE_422_MESSAGE`
# (xem :func:`fixed_422_message_at`) — vẫn là hằng chữ, không chứa giá trị nhập.
# Route khác: giữ nguyên hành vi trước B0.

#: Tên trường (``name`` / ``alias`` / tên chuỗi của ``validation_alias``) CHỨA chuỗi này — không phân biệt
#: hoa thường — là trường kiểu mật khẩu.
PASSWORD_NAME_MARKER = "password"

#: Route đọc thân THỦ CÔNG mà xử lý mật khẩu (khoá ``"<METHOD> <path>"``). 05-12-2026: KHÔNG có route nào.
MANUAL_BODY_PASSWORD_ROUTES: frozenset = frozenset()

#: Route đọc thân thủ công ĐÃ XÉT, KHÔNG nhận mật khẩu — kèm lý do (khoá ``"<METHOD> <path>"``).
MANUAL_BODY_NOT_PASSWORD_ROUTES: typing.Mapping[str, str] = {
    "POST /api/payments/callback/{gateway_code}": (
        "IPN của cổng thanh toán (routers/payments.py): thân là tham số giao dịch do cổng ký; "
        "không trường mật khẩu, không người dùng gõ vào"
    ),
    "POST /api/webhooks/zalo": (
        "webhook Zalo OA (routers/zalo_webhooks.py): sự kiện do Zalo gửi; không trường mật khẩu"
    ),
    "POST /api/webhooks/zalo-bot": (
        "webhook Zalo Bot (routers/zalo_bot_webhooks.py): tin nhắn do nền tảng Zalo Bot gửi, xác thực "
        "bằng header bí mật; thân không có trường mật khẩu"
    ),
}

#: Câu tiếng Việt CỐ ĐỊNH theo ``type`` — thay ``msg`` (có thể nội suy giá trị) ở route nhận mật khẩu.
_FIXED_422_MESSAGES: typing.Mapping[str, str] = {
    "missing": "Thiếu thông tin bắt buộc.",
    "string_too_short": "Giá trị ngắn hơn độ dài tối thiểu.",
    "string_too_long": "Giá trị dài hơn độ dài tối đa.",
    "string_type": "Giá trị phải là chuỗi ký tự.",
    "string_pattern_mismatch": "Giá trị không đúng định dạng.",
    "value_error": "Giá trị chưa đạt yêu cầu.",
    "model_attributes_type": "Dữ liệu gửi lên phải là một đối tượng.",
    "model_type": "Dữ liệu gửi lên phải là một đối tượng.",
    "dict_type": "Dữ liệu gửi lên phải là một đối tượng.",
    "json_invalid": "Dữ liệu gửi lên không phải JSON hợp lệ.",
    "int_parsing": "Giá trị phải là số nguyên.",
    "int_type": "Giá trị phải là số nguyên.",
    "literal_error": "Giá trị không nằm trong danh sách cho phép.",
    "extra_forbidden": "Có trường không được phép gửi lên.",
}
#: Câu cho mọi ``type`` không có trong bảng trên.
FIXED_422_FALLBACK_MESSAGE = "Giá trị không hợp lệ."

#: Câu LUẬT cố định cho ô mật khẩu MỚI (owner 05-12-2026 17:27, thay câu chung "Giá trị chưa đạt yêu cầu."):
#: hằng chữ — KHÔNG nội suy giá trị nhập, KHÔNG lấy ``msg`` của Pydantic.
#: ⚠️ Phải ĐÚNG luật hiện hành ở ``app/schemas/user.py`` (``PasswordStr`` = ``constr(min_length=12)`` +
#: ``validate_password_strength_logic``: chữ hoa, chữ thường, chữ số, một trong bảy ký tự ``@ $ ! % * ? &``).
#: ⚠️ Bước B (luật mới Q2–Q4) phải sửa hằng này CÙNG LÚC với luật; ca khoá
#: ``test_cau_luat_khop_luat_hien_hanh`` (tests/security/test_b0_422_khong_doi_mat_khau.py) đỏ nếu lệch.
PASSWORD_RULE_422_MESSAGE = (
    "Mật khẩu phải có ít nhất 12 ký tự, gồm chữ hoa, chữ thường, chữ số "
    "và một ký tự đặc biệt (@ $ ! % * ? &)."
)

#: Tên trường mật khẩu MỚI — nơi luật độ mạnh áp (đọc từ schema thật, 05-12-2026): ``password``
#: (``UserCreate`` ⇒ ``/auth/register``, ``AdminUserCreate`` ⇒ Admin tạo người dùng) và ``new_password``
#: (``ResetPasswordSchema``, ``ChangePasswordSchema``, ``AdminSetPasswordSchema``). KHÔNG có trường
#: ``confirm_password`` nào trong schema (``confirm_password=`` ở ``routers/admin/users.py`` là khoá thừa bị
#: Pydantic bỏ). Trường mật khẩu CŨ / XÁC MINH — ``old_password`` (đổi mật khẩu), ``password`` của đăng nhập
#: (``OAuth2PasswordRequestForm``), tắt MFA, tạo lại mã dự phòng — là ``str`` TRẦN, không ràng buộc, nên không
#: bao giờ sinh lỗi thuộc :data:`PASSWORD_RULE_422_ERROR_TYPES` (khoá ở ``test_truong_xac_minh_dang_nhap_la_str_tran``
#: và ``test_truong_xac_minh_schema_la_str_tran``); chúng luôn nhận câu theo ``type`` ở bảng trên.
NEW_PASSWORD_FIELD_NAMES = frozenset({"password", "new_password"})

#: ``type`` mà luật mật khẩu (``min_length`` + ``validate_password_strength_logic``) sinh ra. ``missing``,
#: ``string_type``… KHÔNG phải lỗi luật ⇒ giữ câu theo bảng.
PASSWORD_RULE_422_ERROR_TYPES = frozenset({"value_error", "string_too_short"})

#: ``detail`` của 422 nhánh Admin tạo người dùng — hợp đồng cũ, client cũ đọc đúng chữ này.
ADMIN_FORM_422_DETAIL = "Validation Error"


def fixed_422_message(error_type) -> str:
    """Câu tiếng Việt cố định cho một ``type`` lỗi 422 (MỘT nguồn cho handler chung lẫn nhánh Admin)."""
    return _FIXED_422_MESSAGES.get(error_type, FIXED_422_FALLBACK_MESSAGE)


def _is_new_password_rule_error(error_type, loc) -> bool:
    """Lỗi LUẬT ở ô mật khẩu MỚI: ``loc`` (ĐÃ lọc — chỉ tên khai trong schema mới còn nguyên) kết thúc bằng
    một tên trong :data:`NEW_PASSWORD_FIELD_NAMES` VÀ ``type`` thuộc :data:`PASSWORD_RULE_422_ERROR_TYPES`.
    Email sai, tên đăng nhập ngắn… cũng là ``value_error`` / ``string_too_short`` nhưng ``loc`` khác ⇒ không."""
    return (
        error_type in PASSWORD_RULE_422_ERROR_TYPES
        and bool(loc)
        and isinstance(loc[-1], str)
        and loc[-1] in NEW_PASSWORD_FIELD_NAMES
    )


def fixed_422_message_at(error_type, loc) -> str:
    """Câu cố định cho MỘT lỗi: ô mật khẩu MỚI sai luật ⇒ :data:`PASSWORD_RULE_422_MESSAGE`; còn lại ⇒
    :func:`fixed_422_message` theo ``type``. ``loc`` phải là ``loc`` ĐÃ lọc (:func:`_filter_loc`)."""
    if _is_new_password_rule_error(error_type, loc):
        return PASSWORD_RULE_422_MESSAGE
    return fixed_422_message(error_type)


def normalize_422_errors(errors, declared_names, *, first_is_source: bool = True) -> list:
    """Chuẩn hoá B0 — MỖI lỗi chỉ còn ``type``, ``loc`` đã lọc, ``msg``. ``msg`` GIỮ ĐÚNG TÊN khoá mà handler
    422 trả từ trước B0 (giao diện đọc ``errors[].msg`` + ``errors[].loc`` ở ``readApiError``,
    ``frontend/src/lib/error-handler.ts`` — phần tử thiếu ``msg`` bị LOẠI) nhưng mang câu tiếng Việt CỐ ĐỊNH
    (theo ``type``; ô mật khẩu MỚI sai luật ⇒ câu luật), KHÔNG phải ``msg`` thô của Pydantic. Không bao giờ chép
    ``input`` / ``ctx`` / ``url`` và không chép giá trị của ``msg`` thô."""
    out = []
    for e in errors:
        error = e if isinstance(e, dict) else {}
        t = _safe_error_type(error)
        loc = _filter_loc(error.get("loc"), declared_names, first_is_source=first_is_source)
        out.append({"type": t, "loc": loc, "msg": fixed_422_message_at(t, loc)})
    return out


def model_validation_422_response(exc, model) -> JSONResponse:
    """422 cho lỗi Pydantic của một model dựng THỦ CÔNG trong router (Admin tạo người dùng —
    ``routers/admin/users.py``): GIỮ hình dạng cũ ``{detail: "Validation Error", errors: [{field,
    message}]}`` (khác handler chung: nhánh này luôn dùng ``field`` / ``message``, từ trước B0) nhưng
    ``message`` là câu cố định (theo ``type``; ô mật khẩu MỚI sai luật ⇒ câu luật — lấy từ ``msg`` của
    :func:`normalize_422_errors`) và ``field`` là ``loc`` đã lọc theo tên khai của ``model``. Giao diện form
    Admin chỉ đọc ``detail`` (chuỗi) của nhánh này. Nhánh này KHÔNG ghi log (như trước B0)."""
    declared: set = set()
    try:
        _declared_names_of_type(model, declared, set())
    except Exception:  # noqa: BLE001 — đọc schema hỏng ⇒ tập rỗng (mọi chuỗi của ``loc`` thành nhãn)
        declared = set()
    normalized = normalize_422_errors(
        exc.errors(), frozenset(declared), first_is_source=False
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": ADMIN_FORM_422_DETAIL,
            "errors": [
                {"field": ".".join(str(p) for p in n["loc"]), "message": n["msg"]}
                for n in normalized
            ],
        },
    )


def _is_password_name(name) -> bool:
    return isinstance(name, str) and PASSWORD_NAME_MARKER in name.lower()


def _matching_names_in_type(annotation, found: set, seen: set, is_name, type_names: bool) -> None:
    """MỘT bộ duyệt chú thích kiểu (model Pydantic / dataclass / TypedDict, lồng qua ``Optional`` /
    ``List`` / ``Union`` / ``Annotated``…) cho cả nhận diện mật khẩu (B0) lẫn bí mật (MFA-422): gom mọi
    tên trường (``name`` / ``alias`` / tên chuỗi của ``validation_alias``) mà ``is_name`` nhận; với
    ``type_names`` thì gom cả TÊN LỚP chứa trường (model / dataclass / TypedDict) mà ``is_name`` nhận.
    Chú thích chưa phân giải ⇒ ném (người gọi chọn nhánh an toàn)."""
    if annotation is None:
        return
    if isinstance(annotation, (str, typing.ForwardRef)):
        raise _UnreadableRouteMetadata("chú thích kiểu chưa phân giải")
    if id(annotation) in seen:
        return
    seen.add(id(annotation))
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return
    if origin is typing.Annotated:
        _matching_names_in_type(typing.get_args(annotation)[0], found, seen, is_name, type_names)
        return
    is_model = isinstance(annotation, type) and issubclass(annotation, BaseModel)
    is_dataclass_type = isinstance(annotation, type) and dataclasses.is_dataclass(annotation)
    is_typeddict = typing.is_typeddict(annotation)
    if type_names and (is_model or is_dataclass_type or is_typeddict):
        if is_name(getattr(annotation, "__name__", None)):
            found.add(annotation.__name__)
    if is_model:
        for field_name, f in annotation.model_fields.items():
            for n in (field_name, f.alias, *_alias_strings(f.validation_alias)):
                if is_name(n):
                    found.add(n)
            _matching_names_in_type(f.annotation, found, seen, is_name, type_names)
        return
    if is_dataclass_type:
        hints = typing.get_type_hints(annotation)
        for fld in dataclasses.fields(annotation):
            if is_name(fld.name):
                found.add(fld.name)
            _matching_names_in_type(hints.get(fld.name), found, seen, is_name, type_names)
        return
    if is_typeddict:
        for key, value in typing.get_type_hints(annotation).items():
            if is_name(key):
                found.add(key)
            _matching_names_in_type(value, found, seen, is_name, type_names)
        return
    for arg in typing.get_args(annotation):
        _matching_names_in_type(arg, found, seen, is_name, type_names)


def _password_names_in_type(annotation, found: set, seen: set) -> None:
    """Gom tên trường mật khẩu trong chú thích kiểu (model Pydantic / dataclass / TypedDict, lồng qua
    ``Optional`` / ``List`` / ``Union`` / ``Annotated``…). Chú thích chưa phân giải ⇒ ném."""
    _matching_names_in_type(annotation, found, seen, _is_password_name, type_names=False)


# ============================================================================
# MFA-422 (08-12-2026) — 422 CỦA ROUTE NHẬN BÍ MẬT KHÔNG PHẢI MẬT KHẨU: LOG KHÔNG GHI GIÁ TRỊ
# ============================================================================
# Nợ Codex rà B0 (05-12): ``POST /api/auth/verify-mfa`` không phải route mật khẩu ⇒ lỗi 422 ghi nguyên ``input``
# vào log INFO (``missing`` ⇒ CẢ thân request gồm ``mfa_token``; mã dự phòng 10 ký tự dán thừa dấu cách thành 11
# ⇒ nguyên mã còn dùng được). Tầng CHỦ SỞ HỮU: handler 422 của tệp này — cùng chỗ B0.
#
# Thiết kế (giao việc 08-12, bước 2, chọn (b) + nhận diện theo MÔ HÌNH của B0):
#   * CHỈ đổi LOG: route nhận bí mật (không phải mật khẩu) đi đường log-only ĐÃ CÓ (:func:`_no_log_input_422` ⇒
#     :func:`_safe_422_error_for_log`: chỉ ``type`` + ``loc`` đã lọc). PHẢN HỒI cho chính người gửi giữ nguyên
#     (giao việc cấm đổi; không thấy đường nào dội phản hồi 422 cho bên thứ ba).
#   * Nhận diện ở MỘT chỗ: :func:`classify_route` (cùng lượt duyệt với B0) gom :attr:`PasswordRouteVerdict.secret_names`;
#     vị từ :attr:`PasswordRouteVerdict.receives_secret` (mật khẩu cũng là bí mật). Không đọc được metadata ⇒
#     ``unreadable`` ⇒ nhánh mật khẩu của B0 (che cả phản hồi lẫn log — chặt hơn, fail-closed).
#   * Tên bí mật so theo PHẦN TỪ (tách ``snake_case`` / ``CamelCase``), KHÔNG theo chuỗi con: ``ForgotPasswordSchema``
#     chứa chuỗi "otp", ``ReviewSecretary…`` chứa chuỗi "secret" — đều không phải bí mật.
#   * Phạm vi tên: (1) THÂN request — tham số thân của endpoint VÀ dependency con, đệ quy model lồng, cả TÊN LỚP model
#     (``MfaEnableRequest.code``: "code" là tên chung của hàng chục mã nghiệp vụ, chính TÊN LỚP mới nói nó là mã TOTP);
#     (2) tham số path / query / header / cookie của CHÍNH endpoint (bearer ``{token}`` trên đường dẫn ⇒ mọi thứ khác
#     trong thân là yếu tố xác minh đi kèm, vd 4 số cuối CCCD của magic-link). Tham số NGOÀI thân của dependency con
#     (cookie ``access_token``, header ``X-API-Key`` của tầng xác thực — có ở gần như MỌI route) KHÔNG tính: chúng là
#     ``str`` không ràng buộc nên không bao giờ sinh 422 mang giá trị — khoá ở
#     ``test_tham_so_ngoai_than_ten_bi_mat_khong_rang_buoc`` (tests/security/test_mfa422_che_nhat_ky_bi_mat.py).
#   * ``app/core/log_redaction.SECRET_KEY_SUBSTRINGS`` (che khoá ``extra`` / dict trong log) là tập anh em: mọi tên
#     trong đó — trừ ``password`` (B0 sở hữu), ``payload`` / ``authorization`` (tên tham số chung, không phải tên
#     trường bí mật của thân request) — phải được :func:`is_secret_name` nhận (ca khoá
#     ``test_hai_nguon_ten_bi_mat_khop``).

#: PHẦN TỪ (sau khi tách ``snake_case`` / ``CamelCase``, hạ chữ thường; số nhiều đuôi ``s`` cũng khớp) đánh dấu tên bí mật.
SECRET_NAME_PARTS: frozenset = frozenset(
    {
        "token",
        "secret",
        "otp",
        "totp",
        "mfa",
        "apikey",
        "jti",
        "nonce",
        "signature",
        "credential",
        "csrf",
        "ssn",
        "passcode",
        "pin",
    }
)
#: Chuỗi PHẦN TỪ liền nhau đánh dấu tên bí mật (``x_api_key``, ``backupCodes``…).
SECRET_NAME_PART_SEQUENCES: tuple = (
    ("api", "key"),
    ("backup", "code"),
    ("recovery", "code"),
    ("private", "key"),
    ("credit", "card"),
)


def _name_parts(name: str) -> list:
    """Tách tên thành phần từ chữ thường: ``MfaVerifySchema`` ⇒ mfa/verify/schema; ``TOTPCode`` ⇒ totp/code;
    ``X-API-Key`` ⇒ x/api/key."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    return [p for p in re.split(r"[^a-z0-9]+", s.lower()) if p]


def _part_forms(part: str) -> set:
    return {part, part[:-1]} if part.endswith("s") and len(part) > 3 else {part}


def is_secret_name(name) -> bool:
    """Tên (trường / alias / tham số / lớp) mang BÍ MẬT — theo PHẦN TỪ, không theo chuỗi con."""
    if not isinstance(name, str):
        return False
    low = name.lower()
    return any(p in low for p in SECRET_NAME_PARTS) or any(
        "_".join(s) in low for s in SECRET_NAME_PART_SEQUENCES
    )
    forms = [_part_forms(p) for p in _name_parts(name)]
    if any(f & SECRET_NAME_PARTS for f in forms):
        return True
    return any(
        all(seq[j] in forms[i + j] for j in range(len(seq)))
        for seq in SECRET_NAME_PART_SEQUENCES
        for i in range(len(forms) - len(seq) + 1)
    )


def _secret_names_in_type(annotation, found: set, seen: set) -> None:
    """Gom tên bí mật trong chú thích kiểu — tên trường / alias VÀ tên lớp model (MFA-422)."""
    _matching_names_in_type(annotation, found, seen, is_secret_name, type_names=True)


# --- Đọc thân THỦ CÔNG: lần theo route ⇒ endpoint ⇒ dependency ⇒ hàm nhận đối tượng request ---------------
_BODY_READ_ATTRS = frozenset({"json", "body", "form", "stream", "receive", "_receive"})
_REQUEST_PARAM_NAMES = frozenset({"request", "req"})


def _analysis_target(call):
    """Hàm Python thật cần đọc mã: bỏ lớp bọc (``functools.wraps``); lớp ⇒ ``__init__``; đối tượng gọi
    được ⇒ ``__call__``. Không có hàm Python (C, builtin) ⇒ ``None``."""
    target = call
    while isinstance(target, functools.partial):
        target = target.func
    if isinstance(target, type):
        target = target.__init__
    elif not inspect.isfunction(inspect.unwrap(target)) and not inspect.ismethod(target):
        target = getattr(type(target), "__call__", None)
    if target is None:
        return None
    target = inspect.unwrap(target)
    target = getattr(target, "__func__", target)
    return target if inspect.isfunction(target) else None


@functools.lru_cache(maxsize=4096)
def _function_tree(func) -> ast.AST:
    return ast.parse(textwrap.dedent(inspect.getsource(func)))


_REQUEST_ANNOTATION_STRINGS = frozenset(
    {"Request", "StarletteRequest", "fastapi.Request", "starlette.requests.Request"}
)


def _request_params(func) -> set:
    """Tham số nhận đối tượng request: chú thích là ``Request`` của Starlette/FastAPI (kể cả chú thích
    dạng chuỗi) hoặc tên quen dùng (``request`` / ``req``); tham số ASGI tên ``receive``."""
    out = set()
    for name, p in inspect.signature(func).parameters.items():
        ann = p.annotation
        if (
            name in _REQUEST_PARAM_NAMES
            or name == "receive"
            or (isinstance(ann, type) and issubclass(ann, StarletteHTTPConnection))
            or (isinstance(ann, str) and ann in _REQUEST_ANNOTATION_STRINGS)
        ):
            out.add(name)
    return out


def _local_import_names(tree: ast.AST) -> dict:
    """Tên do ``import`` / ``from … import`` NẰM TRONG thân hàm sinh ra ⇒ (module, thuộc tính|None, cấp)."""
    names: dict = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                names[a.asname or a.name] = (node.module or "", a.name, node.level)
        elif isinstance(node, ast.Import):
            for a in node.names:
                names[a.asname or a.name.split(".")[0]] = (
                    a.name if a.asname else a.name.split(".")[0],
                    None,
                    0,
                )
    return names


def _resolve_local_import(entry, func):
    module, attr, level = entry
    if level:
        # ``resolve_name`` cần TÊN GÓI chứa module của hàm (cấp 1 = gói cha trực tiếp).
        package = func.__module__.rsplit(".", 1)[0]
        full = importlib.util.resolve_name("." * level + module, package)
    else:
        full = module
    if attr is None:
        return importlib.import_module(full)
    mod = importlib.import_module(full)
    if hasattr(mod, attr):
        return getattr(mod, attr)
    return importlib.import_module(full + "." + attr)


def _resolve_callee(expr, func, local_names):
    if isinstance(expr, ast.Name):
        if expr.id in local_names:
            return _resolve_local_import(local_names[expr.id], func)
        g = getattr(func, "__globals__", {})
        if expr.id in g:
            return g[expr.id]
        return getattr(builtins, expr.id, None)
    if isinstance(expr, ast.Attribute):
        base = _resolve_callee(expr.value, func, local_names)
        return None if base is None else getattr(base, expr.attr, None)
    return None


def _analysable(func, root_module: str) -> bool:
    mod = getattr(func, "__module__", "") or ""
    return mod == "app" or mod.startswith("app.") or mod == root_module


def _function_reads_body(
    call, root_module=None, extra_request_names=frozenset(), seen=None, direct_readers=None
) -> bool:
    """``True`` khi ``call`` — hoặc một hàm (của ``app``) mà nó TRAO đối tượng request cho, đệ quy — đọc
    thân request thủ công. Mã nguồn không đọc được ⇒ ném (người gọi chọn nhánh an toàn).

    ``direct_readers`` (chỉ cho khoá tĩnh): tập nhận ``__code__`` của MỌI hàm tự đọc thân gặp trên đường
    lần — khi có tập này, không dừng ở chỗ đọc đầu tiên."""
    seen = set() if seen is None else seen
    func = _analysis_target(call)
    if func is None:
        return False
    root_module = func.__module__ if root_module is None else root_module
    if func.__code__ in seen:
        return False
    seen.add(func.__code__)
    request_names = _request_params(func) | set(extra_request_names)
    if not request_names:
        return False
    tree = _function_tree(func)
    local_names = _local_import_names(tree)
    found = False

    def _is_request(expr) -> bool:
        return isinstance(expr, ast.Name) and expr.id in request_names

    for node in ast.walk(tree):
        direct = (
            isinstance(node, ast.Attribute) and _is_request(node.value) and node.attr in _BODY_READ_ATTRS
        ) or (
            isinstance(node, ast.Name)
            and node.id == "receive"
            and "receive" in request_names
            and isinstance(node.ctx, ast.Load)
        )
        if direct:
            if direct_readers is None:
                return True
            direct_readers.add(func.__code__)
            found = True
            continue
        if not isinstance(node, ast.Call):
            continue
        passed_positions = [i for i, a in enumerate(node.args) if _is_request(a)]
        passed_keywords = [k.arg for k in node.keywords if k.arg and _is_request(k.value)]
        if not passed_positions and not passed_keywords:
            continue
        try:
            callee = _resolve_callee(node.func, func, local_names)
        except Exception:  # noqa: BLE001 — import cục bộ hỏng ⇒ không lần tiếp được qua lời gọi này
            callee = None
        target = _analysis_target(callee) if callee is not None else None
        if target is None or not _analysable(target, root_module):
            continue
        params = list(inspect.signature(target).parameters)
        if isinstance(callee, type) or inspect.ismethod(callee):
            params = params[1:]  # ``self`` của ``__init__`` / phương thức đã gắn
        hint = {params[i] for i in passed_positions if i < len(params)} | set(passed_keywords)
        if _function_reads_body(callee, root_module, frozenset(hint), seen, direct_readers):
            if direct_readers is None:
                return True
            found = True
    return found


def _route_keys(route, path_prefix: str = "") -> tuple:
    return tuple(sorted(f"{m} {path_prefix}{route.path}" for m in (route.methods or ())))


@dataclasses.dataclass(frozen=True)
class PasswordRouteVerdict:
    """Kết quả nhận diện MỘT route (B0)."""

    keys: tuple
    password_names: frozenset
    body_reader: bool
    unreadable: typing.Optional[str]
    #: MFA-422: tên bí mật (không phải mật khẩu) nhận diện được — xem :func:`classify_route`.
    secret_names: frozenset = frozenset()

    @property
    def manually_classified(self) -> bool:
        return any(
            k in MANUAL_BODY_PASSWORD_ROUTES or k in MANUAL_BODY_NOT_PASSWORD_ROUTES
            for k in self.keys
        )

    @property
    def receives_password(self) -> bool:
        if self.unreadable is not None or self.password_names:
            return True
        if any(k in MANUAL_BODY_PASSWORD_ROUTES for k in self.keys):
            return True
        if self.body_reader:
            # đọc thân thủ công: CHỈ được coi là không nhận mật khẩu khi MỌI khoá của route đã xét
            return not (self.keys and all(k in MANUAL_BODY_NOT_PASSWORD_ROUTES for k in self.keys))
        return False

    @property
    def receives_secret(self) -> bool:
        """MFA-422: route nhận BÍ MẬT — mật khẩu (gồm mọi nhánh fail-safe của :attr:`receives_password`) hoặc
        tên bí mật khác. ``True`` ⇒ log 422 chỉ nhận bản đã chuẩn hoá."""
        return self.receives_password or bool(self.secret_names)


#: Nhóm tham số NGOÀI thân xét tên bí mật — chỉ ở CHÍNH endpoint (xem khối chú thích MFA-422).
_ENDPOINT_NON_BODY_PARAM_GROUPS = ("path_params", "query_params", "header_params", "cookie_params")


def classify_route(route, path_prefix: str = "") -> PasswordRouteVerdict:
    """Nhận diện route nhận mật khẩu (B0) và bí mật (MFA-422) theo MÔ HÌNH. Không bao giờ ném."""
    keys: tuple = ()
    try:
        if not isinstance(route, APIRoute):
            return PasswordRouteVerdict((), frozenset(), False, "không phải APIRoute: " + type(route).__name__)
        keys = _route_keys(route, path_prefix)
        names: set = set()
        seen_types: set = set()
        secret: set = set()
        seen_secret_types: set = set()
        for group in _ENDPOINT_NON_BODY_PARAM_GROUPS:
            for f in getattr(route.dependant, group, None) or ():
                for n in (getattr(f, "name", None), getattr(f, "alias", None)):
                    if is_secret_name(n):
                        secret.add(n)
                _secret_names_in_type(
                    getattr(getattr(f, "field_info", None), "annotation", None), secret, seen_secret_types
                )
        callables = []
        stack = [route.dependant]
        while stack:
            d = stack.pop()
            if d.call is not None:
                callables.append(d.call)
            for f in d.body_params or ():
                field_info = getattr(f, "field_info", None)
                for n in (
                    getattr(f, "name", None),
                    getattr(f, "alias", None),
                    *_alias_strings(getattr(field_info, "validation_alias", None)),
                ):
                    if _is_password_name(n):
                        names.add(n)
                    if is_secret_name(n):
                        secret.add(n)
                _password_names_in_type(getattr(field_info, "annotation", None), names, seen_types)
                _secret_names_in_type(getattr(field_info, "annotation", None), secret, seen_secret_types)
            stack.extend(d.dependencies or ())
        root_module = getattr(inspect.unwrap(route.endpoint), "__module__", None)
        body_reader = any(_function_reads_body(c, root_module) for c in callables)
        return PasswordRouteVerdict(keys, frozenset(names), body_reader, None, frozenset(secret))
    except Exception as exc:  # noqa: BLE001 — fail-safe: không đọc được ⇒ coi là nhận mật khẩu
        return PasswordRouteVerdict(keys, frozenset(), False, type(exc).__name__)


_ROUTE_VERDICT_CACHE: dict = {}


def _route_verdict(route) -> PasswordRouteVerdict:
    """Kết luận của MỘT route (có cache theo route). Không có route ⇒ :func:`classify_route` trả "không đọc được"."""
    if route is None:
        return classify_route(None)
    cached = _ROUTE_VERDICT_CACHE.get(id(route))
    if cached is None or cached[0] is not route:
        cached = (route, classify_route(route))
        _ROUTE_VERDICT_CACHE[id(route)] = cached
    return cached[1]


def route_receives_password(route) -> bool:
    """Vị từ của handler 422 — theo ROUTE (``request.scope["route"]``). Không có route ⇒ :func:`classify_route`
    trả kết luận "không đọc được" ⇒ ``True`` (fail-safe gom về MỘT luật: ``PasswordRouteVerdict.receives_password``)."""
    try:
        return _route_verdict(route).receives_password
    except Exception:  # noqa: BLE001 — fail-safe
        return True


def route_receives_secret(route) -> bool:
    """MFA-422: vị từ "log 422 của route này chỉ nhận bản chuẩn hoá" — cùng kết luận (cùng cache) với
    :func:`route_receives_password`; luật ở ``PasswordRouteVerdict.receives_secret``. Lỗi ⇒ ``True`` (fail-safe)."""
    try:
        return _route_verdict(route).receives_secret
    except Exception:  # noqa: BLE001 — fail-safe
        return True


def iter_routes_for_inventory(routes, path_prefix: str = ""):
    """Duyệt bảng route, ĐI VÀO mọi ``Mount`` / ``Host`` có route con ⇒ ``(route, tiền tố đường dẫn)``."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r, path_prefix
            continue
        sub_routes = getattr(r, "routes", None)
        if sub_routes:
            yield from iter_routes_for_inventory(sub_routes, path_prefix + getattr(r, "path", ""))
        else:
            yield r, path_prefix


def password_route_inventory(app) -> list:
    """Kiểm kê B0 trên ``fastapi_app`` (KHÔNG phải lớp bọc Socket.IO): ``[(route, verdict)]``."""
    return [(r, classify_route(r, prefix)) for r, prefix in iter_routes_for_inventory(app.routes)]


# ============================================================================
# CUSTOM EXCEPTION HANDLERS
# ============================================================================


async def base_app_exception_handler(
    request: Request, exc: BaseAppException
) -> JSONResponse:
    """
    Generic handler for all BaseAppException subclasses.

    This handler converts any custom exception into a JSON response with:
    - status_code: from exception.status_code
    - detail: from exception.detail
    - error_code: machine-readable error code
    - context: additional debugging information (only in dev mode)

    Args:
        request: The incoming request
        exc: The custom exception

    Returns:
        JSONResponse with error details
    """
    # Log the exception with context
    logger.warning(
        f"{exc.__class__.__name__}: {_chi_tiet_an_toan(exc)}",
        extra={
            "error_code": exc.error_code,
            "context": exc.context,
            "path": _redact_path(request.url.path),
            "method": request.method,
        },
    )

    # Build response payload.
    #
    # Thứ tự ở đây là một hàng rào, không phải thói quen viết code: payload
    # công khai đổ vào TRƯỚC, rồi `detail`/`error_code` chuẩn của máy chủ ghi
    # đè lên. Ngược lại thì một payload lỡ mang khoá `error_code` sẽ đổi được
    # mã lỗi mà client dùng để rẽ nhánh — và mã lỗi là thứ duy nhất client
    # được phép tin.
    #
    # `context` KHÔNG bao giờ đi ra: nó là chỗ chứa dữ liệu debug (id nội bộ,
    # tham số truy vấn). Cái đi ra là `public_payload`, một trường tách riêng
    # mà người ném lỗi phải chủ động điền — mặc định rỗng, tức fail-closed.
    response_data = dict(getattr(exc, "public_payload", None) or {})
    response_data["detail"] = exc.detail
    response_data["error_code"] = exc.error_code

    # Add headers if present (e.g., WWW-Authenticate for 401)
    headers = getattr(exc, "headers", None)

    return JSONResponse(
        status_code=exc.status_code,
        content=response_data,
        headers=headers,
    )


async def resource_not_found_handler(
    request: Request, exc: ResourceNotFoundError
) -> JSONResponse:
    """
    Handler for resource not found errors (404).

    Provides more specific logging for missing resources.
    """
    logger.info(
        f"Resource not found: {_chi_tiet_an_toan(exc)}",
        extra={
            "error_code": exc.error_code,
            "context": exc.context,
            "path": _redact_path(request.url.path),
        },
    )

    # GĐ2-F1: ``public_payload`` đi ra như ở ``base_app_exception_handler`` (đổ TRƯỚC, ``detail`` / ``error_code`` ghi đè) —
    # mặc định rỗng ⇒ mọi 404 khác không đổi; chỉ người ném CHỦ ĐỘNG điền (vd dấu chỉ tiêu của năm chưa có bảng chỉ tiêu).
    content = dict(getattr(exc, "public_payload", None) or {})
    content["detail"] = exc.detail
    content["error_code"] = exc.error_code
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content=content,
    )


async def validation_error_handler(
    request: Request, exc: ValidationError
) -> JSONResponse:
    """
    Handler for validation errors (400).

    Includes validation context when available.
    """
    logger.info(
        f"Validation error: {_chi_tiet_an_toan(exc)}",
        extra={
            "error_code": exc.error_code,
            "context": exc.context,
            "path": _redact_path(request.url.path),
        },
    )

    # ``public_payload`` là hợp đồng API của lỗi (xem ``BaseAppException``): đổ vào TRƯỚC, ``detail``/``error_code``
    # ghi đè SAU — cùng hàng rào với ``base_app_exception_handler``. Trước đây handler 400 bỏ mất payload.
    response_data = dict(getattr(exc, "public_payload", None) or {})
    response_data["detail"] = exc.detail
    response_data["error_code"] = exc.error_code

    # Include validation errors if present
    if exc.context and "errors" in exc.context:
        response_data["errors"] = exc.context["errors"]

    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content=response_data,
    )


async def authentication_error_handler(
    request: Request, exc: AuthenticationError
) -> JSONResponse:
    """
    Handler for authentication errors (401).

    Includes WWW-Authenticate header as required by HTTP spec.
    """
    logger.warning(
        f"Authentication error: {_chi_tiet_an_toan(exc)}",
        extra={
            "error_code": exc.error_code,
            "path": _redact_path(request.url.path),
        },
    )

    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "detail": exc.detail,
            "error_code": exc.error_code,
        },
        headers=exc.headers,
    )


async def service_error_handler(
    request: Request, exc: ServiceError
) -> JSONResponse:
    """
    Handler for service layer errors (500).

    Logs full error details for debugging while returning safe message to client.
    """
    co_exc_info, traceback_an_toan = _traceback_cho_log(exc)
    logger.error(
        f"Service error: {_chi_tiet_an_toan(exc)}{traceback_an_toan}",
        extra={
            "error_code": exc.error_code,
            "context": exc.context,
            "path": _redact_path(request.url.path),
            "method": request.method,
        },
        exc_info=co_exc_info,  # Include stack trace (R46: lỗi CSDL ⇒ khung an toàn trong câu, không exc_info thô)
    )

    # ``public_payload`` (JSON thuần, người ném chủ động điền) đi ra như ở ``base_app_exception_handler``;
    # ``context`` thì KHÔNG. ``detail``/``error_code`` ghi đè sau.
    response_data = dict(getattr(exc, "public_payload", None) or {})
    response_data["detail"] = exc.detail
    response_data["error_code"] = exc.error_code
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=response_data,
    )


# ============================================================================
# PYDANTIC VALIDATION ERROR HANDLER
# ============================================================================


async def pydantic_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """
    Handler for Pydantic validation errors from request body/query params.

    Formats Pydantic errors into a consistent structure.
    """
    # Safely serialize errors - convert any non-JSON-serializable objects to strings
    def serialize_error(error: dict) -> dict:
        serialized = {}
        for key, value in error.items():
            if key == "ctx" and isinstance(value, dict):
                # Context might contain non-serializable objects like ValueError
                serialized[key] = {
                    k: str(v) if not isinstance(v, (str, int, float, bool, list, dict, type(None))) else v
                    for k, v in value.items()
                }
            elif isinstance(value, Exception):
                serialized[key] = str(value)
            else:
                serialized[key] = value
        return serialized

    raw_errors = exc.errors()
    route = request.scope.get("route")

    if route_receives_password(route):
        # B0: route nhận mật khẩu (theo MÔ HÌNH; không đọc được ⇒ coi là có) ⇒ MỌI lỗi, cả phản hồi
        # lẫn log, chỉ còn ``type`` + ``loc`` đã lọc + câu cố định theo ``type``.
        declared_names = _declared_names_of_route(route) if route is not None else frozenset()
        response_errors = normalize_422_errors(raw_errors, declared_names)
        log_errors = response_errors
    else:
        response_errors = [serialize_error(e) for e in raw_errors]
        # Route bearer (/r/, /lp/, landing, body opt-out), route văn bản Hội đồng (thân
        # request = danh sách CCCD) và route nhận BÍ MẬT không phải mật khẩu theo mô hình
        # (MFA-422: mfa_token, mã TOTP / dự phòng, phiếu / token…): 'input' / 'msg' / 'ctx' có
        # thể mang raw bearer code / bí mật / dữ liệu cá nhân, khoá JSON thừa nằm trong 'loc' ⇒
        # LOG chỉ nhận bản đã chuẩn hoá (vẫn giữ nguyên trong response cho chính người gửi).
        # §11.3, F217, MFA-422.
        log_errors = response_errors
        if _no_log_input_422(request.url.path, route):
            log_errors = _safe_422_error_for_log(response_errors, route)

    logger.info(
        f"Request validation error: {len(raw_errors)} errors",
        extra={
            "path": _redact_path(request.url.path),
            "errors": log_errors,
        },
    )

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": VALIDATION_FAILED_DETAIL,
            "error_code": "VALIDATION_ERROR",
            "errors": response_errors,
        },
    )


# ============================================================================
# STARLETTE HTTP EXCEPTION HANDLER (Fallback)
# ============================================================================


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """
    Handler for Starlette HTTPException (backward compatibility).

    This handles any HTTPException raised directly (e.g., from dependencies).
    """
    logger.warning(
        f"HTTP {exc.status_code}: {_chi_tiet_an_toan(exc)}",
        extra={
            "status_code": exc.status_code,
            "path": _redact_path(request.url.path),
        },
    )

    # Một số HTTPException chuyên biệt mang sẵn ``error_code`` (vd
    # ``RefreshAbuseLocked`` ở routers/auth.py) vì client phải phân biệt được
    # nhiều nghĩa của cùng một status. Tôn trọng mã đó; mọi HTTPException
    # thường vẫn nhận mã mặc định ``HTTP_<status>`` như trước.
    error_code = getattr(exc, "error_code", None) or f"HTTP_{exc.status_code}"

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error_code": error_code,
        },
        headers=getattr(exc, "headers", None),
    )


# ============================================================================
# GENERIC EXCEPTION HANDLER (Catch-all)
# ============================================================================


async def database_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi CSDL (``sqlalchemy.exc.DBAPIError``). CHỈ đổi đúng SQLSTATE của trigger khoá cấu hình K-2
    (``app.models.council_config_lock_ddl``) thành 409 câu dễ hiểu — trigger là tầng chủ sở hữu bất biến, bắt mọi
    đường ghi (sửa / xoá dòng học vụ, đường xét, xoá dây chuyền). Mọi lỗi CSDL khác: NÉM LẠI nguyên trạng ⇒ đi đúng
    đường cũ (``ServerErrorMiddleware`` → ``generic_exception_handler`` 500 + ném tiếp như trước — test client có
    ``raise_app_exceptions`` vẫn thấy ngoại lệ). Đọc SQLSTATE bằng thuộc tính (``db_error_codes``), không đọc chữ."""
    from app.models.council_config_lock_ddl import (
        SQLSTATE_CONFIG_IN_USE,
        MESSAGE_CONFIG_IN_USE,
    )
    from app.repositories.council_decision_repository import db_error_codes

    if db_error_codes(exc)[0] == SQLSTATE_CONFIG_IN_USE:
        logger.warning(
            "config_row_locked_by_signed_decision",
            extra={"path": _redact_path(request.url.path), "method": request.method},
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": MESSAGE_CONFIG_IN_USE, "error_code": "CAU_HINH_DA_DUOC_QUYET_DINH_DUNG"},
        )
    # GĐ2-A: trigger "bảng chỉ tiêu năm đã khoá" (``app.models.admission_quota_ddl``) — bắt mọi đường sửa chỉ tiêu ngành
    # / nhóm / trần (kể cả API sửa học vụ có sẵn) ⇒ 409 câu dễ hiểu, cùng cách như K-2.
    from app.models.admission_quota_ddl import MESSAGE_QUOTA_TABLE_LOCKED, SQLSTATE_QUOTA_TABLE_LOCKED

    if db_error_codes(exc)[0] == SQLSTATE_QUOTA_TABLE_LOCKED:
        logger.warning(
            "quota_table_locked_write_blocked",
            extra={"path": _redact_path(request.url.path), "method": request.method},
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": MESSAGE_QUOTA_TABLE_LOCKED, "error_code": "QUOTA_TABLE_LOCKED"},
        )
    # GĐ2-B: trigger "lần xét không còn nháp" (``app.models.admission_review_ddl`` — ghi điểm sàn khi lần xét không ``draft``,
    # sửa lần xét đã huỷ; bắt cả SQL tay) ⇒ 409 CÙNG ``error_code`` / ``reason_code`` / ``detail`` với lỗi kiểm trước ở dịch vụ
    # (``admission_review_errors.review_session_not_draft`` — MỘT nguồn), KHÔNG có ``status`` (hợp đồng API GĐ2-B bản 4 §1.3).
    # SQLSTATE ``QLC04`` (huỷ lần xét ở mức cô lập khác ``read committed``): xem nhánh riêng dưới — 500 có mã riêng.
    # SQLSTATE ``QLC03`` (dữ liệu lần xét bất biến: xoá lần xét, đổi năm, huỷ khi còn sàn, lượt / dòng đã xong) CỐ Ý KHÔNG đổi ở
    # đây: không route nào của GĐ2-B làm những việc ấy ⇒ gặp là lỗi lập trình ⇒ rơi xuống ``raise exc`` dưới (500
    # ``INTERNAL_ERROR`` — hợp đồng §5 "lỗi không lường; không ghi gì"), như mọi lỗi CSDL khác.
    from app.models.admission_review_ddl import SQLSTATE_REVIEW_SESSION_NOT_DRAFT

    if db_error_codes(exc)[0] == SQLSTATE_REVIEW_SESSION_NOT_DRAFT:
        from app.services.admission_review_errors import review_session_not_draft

        loi = review_session_not_draft()
        logger.warning(
            "review_session_not_draft_write_blocked",
            extra={"path": _redact_path(request.url.path), "method": request.method},
        )
        content = dict(loi.public_payload)
        content["detail"] = loi.detail
        content["error_code"] = loi.error_code
        return JSONResponse(status_code=loi.status_code, content=content)
    # GĐ2-B (Codex 22-11 lượt 2, E5): ``QLC04`` = dịch vụ huỷ chạy sai mức cô lập — lỗi lập trình ⇒ GIỮ 500 (không 409 / 503: người
    # dùng không làm gì được), nhưng thân CỐ ĐỊNH có mã riêng + log mức lỗi kèm SQLSTATE (không câu SQL, không tham số).
    from app.models.admission_review_ddl import SQLSTATE_REVIEW_ISOLATION_UNSUPPORTED

    if db_error_codes(exc)[0] == SQLSTATE_REVIEW_ISOLATION_UNSUPPORTED:
        from app.services.admission_review_errors import (
            ERROR_CODE_REVIEW_ISOLATION_UNSUPPORTED,
            MESSAGE_REVIEW_ISOLATION_UNSUPPORTED,
        )

        logger.error(
            "review_session_cancel_isolation_unsupported",
            extra={
                "path": _redact_path(request.url.path),
                "method": request.method,
                "sqlstate": SQLSTATE_REVIEW_ISOLATION_UNSUPPORTED,
            },
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": MESSAGE_REVIEW_ISOLATION_UNSUPPORTED,
                "error_code": ERROR_CODE_REVIEW_ISOLATION_UNSUPPORTED,
            },
        )
    raise exc


#: Tín hiệu "Redis không trả lời" (E2, owner 26-11) — CÙNG bộ mà ``app.database`` coi là mất Redis
#: (``REDIS_UNAVAILABLE_EXCEPTIONS`` = ConnectionError/TimeoutError của redis-py + breaker OPEN) cộng
#: ``RedisUnavailableError`` của các hàm ``*_or_raise``. Một nguồn: đọc thẳng từ ``app.database``.
def _redis_outage_exception_classes() -> tuple:
    from app.database import REDIS_UNAVAILABLE_EXCEPTIONS, RedisUnavailableError

    return (*REDIS_UNAVAILABLE_EXCEPTIONS, RedisUnavailableError)


async def redis_outage_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Redis không trả lời và không lớp nào bắt ⇒ 503 tiếng Việt (``RedisStateUnavailable``, mã ``SERVICE_UNAVAILABLE``) — TỪ CHỐI, không cho qua.

    Đăng ký THEO LỚP (không để rơi xuống handler ``Exception``): Starlette chạy handler ``Exception`` ở
    ``ServerErrorMiddleware`` — NGOÀI ``CORSMiddleware`` ⇒ phản hồi thiếu header CORS. Handler theo lớp chạy trong
    ``ExceptionMiddleware`` ⇒ đi ngược qua CORS. Log chỉ TÊN LỚP (thông điệp của redis-py mang địa chỉ máy chủ)."""
    from app.utils.exceptions import RedisStateUnavailable

    logger.error(
        f"Redis unavailable on a request path: {type(exc).__name__}",
        extra={"path": _redact_path(request.url.path), "method": request.method},
    )
    return await base_app_exception_handler(request, RedisStateUnavailable())


async def redis_response_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """``redis.exceptions.ResponseError`` (và lớp con) lọt khỏi mọi nơi gọi — gói D lượt D5 (J3, B-D5a/b).

    Đăng ký THEO LỚP như ``redis_outage_exception_handler`` (chạy trong ``ExceptionMiddleware`` ⇒ có CORS):
    - Redis TỪ CHỐI vì lý do vận hành (``app.database.is_redis_operational_refusal`` — MỘT nguồn: OOM / READONLY /
      MISCONF / BUSY) ⇒ CÙNG 503 tiếng Việt ``SERVICE_UNAVAILABLE`` + ``Retry-After`` của mất Redis;
    - lỗi LỆNH thật (WRONGTYPE, NOSCRIPT, BUSYKEY…) ⇒ CÙNG thân 500 của ``generic_exception_handler`` (một nguồn), nay có
      CORS vì không còn rơi xuống handler ``Exception`` (chạy ở ``ServerErrorMiddleware``, NGOÀI CORS)."""
    from app.database import is_redis_operational_refusal

    if is_redis_operational_refusal(exc):
        return await redis_outage_exception_handler(request, exc)
    return await generic_exception_handler(request, exc)


async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """
    Catch-all handler for unexpected exceptions.

    Logs the full error and returns a generic 500 response to avoid
    leaking implementation details.
    """
    co_exc_info, traceback_an_toan = _traceback_cho_log(exc)
    logger.error(
        # V6 vòng 4: KHÔNG str(exc) — lỗi CSDL mang giá trị (DETAIL, tham số) ⇒ tóm tắt.
        # R46 (3): lỗi CSDL ⇒ KHÔNG ``exc_info=True`` (traceback thô in lại ``DETAIL`` / ``[parameters]`` — email), khung an toàn nối vào câu.
        f"Unhandled exception: {type(exc).__name__}: {mo_ta_loi(exc)}{traceback_an_toan}",
        extra={
            "path": _redact_path(request.url.path),
            "method": request.method,
        },
        exc_info=co_exc_info,
    )

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "An unexpected error occurred. Please try again later.",
            "error_code": "INTERNAL_ERROR",
        },
    )


# ============================================================================
# REGISTRATION FUNCTION
# ============================================================================


def register_exception_handlers(app: FastAPI) -> None:
    """
    Register all exception handlers with the FastAPI application.

    Handlers are registered in order of specificity (most specific first).
    This ensures that subclass exceptions are caught before parent classes.

    Args:
        app: The FastAPI application instance

    Example:
        from fastapi import FastAPI
        from app.middleware import register_exception_handlers

        app = FastAPI()
        register_exception_handlers(app)
    """
    # Register custom exception handlers (most specific first)

    # Service errors (500)
    app.add_exception_handler(CacheServiceError, service_error_handler)
    app.add_exception_handler(SessionServiceError, service_error_handler)
    app.add_exception_handler(SessionRevocationError, service_error_handler)
    app.add_exception_handler(EmailServiceError, service_error_handler)
    app.add_exception_handler(UserServiceError, service_error_handler)
    app.add_exception_handler(WebSocketServiceError, service_error_handler)
    app.add_exception_handler(ServiceError, service_error_handler)

    # Authentication errors (401)
    app.add_exception_handler(InvalidCredentials, authentication_error_handler)
    app.add_exception_handler(InvalidToken, authentication_error_handler)
    app.add_exception_handler(SessionRevokedError, authentication_error_handler)
    app.add_exception_handler(AuthenticationError, authentication_error_handler)

    # Authorization errors (403)
    app.add_exception_handler(PermissionDeniedError, base_app_exception_handler)

    # Resource not found errors (404)
    app.add_exception_handler(UserNotFoundError, resource_not_found_handler)
    app.add_exception_handler(LeadNotFoundError, resource_not_found_handler)
    app.add_exception_handler(OrganizationNotFoundError, resource_not_found_handler)
    app.add_exception_handler(SessionNotFoundError, resource_not_found_handler)
    app.add_exception_handler(ResourceNotFoundError, resource_not_found_handler)

    # Validation errors (400)
    app.add_exception_handler(FileSizeError, validation_error_handler)
    app.add_exception_handler(FileTypeError, validation_error_handler)
    app.add_exception_handler(FileValidationError, validation_error_handler)
    app.add_exception_handler(DataValidationError, validation_error_handler)
    app.add_exception_handler(BusinessRuleViolation, validation_error_handler)
    app.add_exception_handler(ValidationError, validation_error_handler)

    # Duplicate resource (409)
    app.add_exception_handler(DuplicateResourceError, base_app_exception_handler)

    # Base exception handler (catch-all for custom exceptions)
    app.add_exception_handler(BaseAppException, base_app_exception_handler)

    # Pydantic validation errors (422)
    app.add_exception_handler(
        RequestValidationError, pydantic_validation_error_handler
    )

    # Starlette HTTPException (backward compatibility)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)

    # Lỗi CSDL: chỉ SQLSTATE trigger K-2 ⇒ 409; còn lại như generic (500)
    from sqlalchemy.exc import DBAPIError

    app.add_exception_handler(DBAPIError, database_error_handler)

    # E2: mất Redis ⇒ 503 tiếng Việt CÓ header CORS (theo lớp, trước handler ``Exception``)
    for redis_outage_cls in _redis_outage_exception_classes():
        app.add_exception_handler(redis_outage_cls, redis_outage_exception_handler)

    # D5 (J3): Redis TRẢ LỜI lỗi — từ chối vận hành ⇒ 503 như trên; lỗi lệnh ⇒ 500 như handler cuối, cả hai CÓ CORS
    from redis.exceptions import ResponseError as RedisResponseError

    app.add_exception_handler(RedisResponseError, redis_response_error_handler)

    # Generic exception handler (last resort)
    app.add_exception_handler(Exception, generic_exception_handler)

    logger.info("✅ Exception handlers registered successfully")
