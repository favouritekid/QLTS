# app/utils/exceptions.py
"""
Custom exception hierarchy for the application.

This module defines all custom exceptions used throughout the application,
replacing direct usage of FastAPI's HTTPException in service and utility layers.

Exception Hierarchy:
    BaseAppException
    ├── ResourceNotFoundError
    │   ├── UserNotFoundError
    │   ├── LeadNotFoundError
    │   ├── OrganizationNotFoundError
    │   └── SessionNotFoundError
    ├── DuplicateResourceError
    ├── ConflictError
    ├── ValidationError
    │   ├── FileValidationError
    │   │   ├── FileSizeError
    │   │   └── FileTypeError
    │   └── DataValidationError
    ├── PermissionDeniedError
    ├── AuthenticationError
    │   ├── InvalidCredentials
    │   ├── InvalidToken
    │   └── SessionRevokedError
    └── ServiceError
        ├── CacheServiceError
        ├── SessionServiceError
        ├── EmailServiceError
        ├── UserServiceError
        └── WebSocketServiceError

Usage:
    In services, raise custom exceptions:
        raise UserNotFoundError(f"User {user_id} not found")

    In routers, catch and convert to HTTPException:
        try:
            user = await user_service.get_user(db, user_id)
        except UserNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))

    Or use exception handlers in main.py to auto-convert.
"""

from typing import Any, Dict, Optional
from fastapi import status


# ============================================================================
# BASE EXCEPTIONS
# ============================================================================


class BaseAppException(Exception):
    """
    Base class for all custom exceptions in the application.

    Attributes:
        status_code: HTTP status code for this exception (default 500)
        detail: Human-readable error message
        error_code: Machine-readable error code for API consumers
        context: Additional context data for debugging
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "An internal server error occurred."
    error_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        detail: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        public_payload: Optional[Dict[str, Any]] = None,
    ):
        """
        Initialize exception with custom detail message and context.

        Args:
            detail: Custom error message (overrides class default)
            context: Additional context data (e.g., {"user_id": 123})
            public_payload: Dữ liệu ĐƯỢC PHÉP đi ra tới client, tách hẳn khỏi
                ``context``. Hai thứ này phục vụ hai mục đích đối lập nhau:
                ``context`` là để người vận hành đọc log (có thể chứa id nội
                bộ, tham số truy vấn, dữ liệu nhạy cảm), còn cái này là một
                phần của hợp đồng API. Trộn chúng lại là cách rò dữ liệu debug
                ra ngoài mà không ai kịp nhận ra.
                Giá trị phải **đã serialize sẵn** (JSON thuần): handler đưa
                thẳng vào ``JSONResponse``, nên một ``Decimal`` hay
                ``datetime`` lọt vào đây sẽ biến chính thông báo lỗi thành
                lỗi 500.
        """
        if detail is not None:
            self.detail = detail
        # Khởi tạo theo TỪNG instance. Đặt mặc định ở cấp lớp (kiểu
        # `public_payload: dict = {}`) là chia sẻ MỘT dict cho mọi lần ném:
        # hai lỗi liên tiếp sẽ đắp dữ liệu của nhau, và người dùng thứ hai
        # thấy danh sách phiếu của người thứ nhất.
        self.context = context or {}
        self.public_payload: Dict[str, Any] = public_payload or {}
        super().__init__(self.detail)

    def __str__(self) -> str:
        """String representation of the exception."""
        if self.context:
            return f"{self.detail} (context: {self.context})"
        return self.detail


# ============================================================================
# RESOURCE EXCEPTIONS (404, 409)
# ============================================================================


class ResourceNotFoundError(BaseAppException):
    """Base class for resource not found errors (HTTP 404)."""

    status_code = status.HTTP_404_NOT_FOUND
    detail = "The requested resource was not found."
    error_code = "RESOURCE_NOT_FOUND"


class QuotaTableCurrentYearUnavailable(ResourceNotFoundError):
    """Menu L1b: ``system_config.current_intake_year`` vắng / sai kiểu / ngoài biên ⇒ API quyền "Bảng chỉ tiêu năm" 404 và
    menu ẩn ĐÚNG mục ấy (lớp con ``ResourceNotFoundError`` ⇒ bộ đánh giá menu coi là TỪ CHỐI, không phải 503). Thân chung
    như cổng Thư ký — không lộ lý do (lý do nằm ở log ``quota_table_current_year_invalid``)."""

    detail = "Không tìm thấy"
    error_code = "RESOURCE_NOT_FOUND"


class UserNotFoundError(ResourceNotFoundError):
    """User not found in database."""

    detail = "User not found."
    error_code = "USER_NOT_FOUND"


class LeadNotFoundError(ResourceNotFoundError):
    """Lead not found in database."""

    detail = "Lead not found."
    error_code = "LEAD_NOT_FOUND"


class OrganizationNotFoundError(ResourceNotFoundError):
    """Organization unit not found in database."""

    detail = "Organization unit not found."
    error_code = "ORGANIZATION_NOT_FOUND"


class SessionNotFoundError(ResourceNotFoundError):
    """User session not found in database."""

    detail = "Session not found."
    error_code = "SESSION_NOT_FOUND"


class DuplicateResourceError(BaseAppException):
    """Resource already exists (HTTP 409)."""

    status_code = status.HTTP_409_CONFLICT
    detail = "This resource already exists."
    error_code = "DUPLICATE_RESOURCE"


class ConflictError(BaseAppException):
    """
    State conflict error (HTTP 409).

    Used for:
    - Optimistic locking failures (version mismatch)
    - Concurrent operation conflicts (race conditions)
    - Business logic state conflicts

    Different from DuplicateResourceError which is for unique constraint violations.
    """

    status_code = status.HTTP_409_CONFLICT
    detail = "Request conflicts with current state."
    error_code = "CONFLICT"


class CombinedKeyChangeAndRevokeError(ConflictError):
    """Một lần lưu tài khoản vừa ĐỔI cột khoá (email / tên đăng nhập) vừa kéo theo TỰ THU HỒI quyền — quyền duyệt chéo (khoá
    tài khoản, hạ vai khỏi Cán bộ) hoặc, từ GĐ2-C C1, quyền Thư ký Hội đồng (khoá tài khoản, đổi Quản lý / Cán bộ sang vai
    không được gán) ⇒ từ chối (HTTP 409) — owner 23-11, PR-B lượt 8 ("chặn gộp, làm 2 bước"); owner 23-11 C1 câu 1 "Giữ chặn
    mọi ca thu hồi".

    Vì sao: đổi cột khoá buộc khoá dòng người ``FOR UPDATE`` ngay từ đầu (lượt 6); thu hồi phải đi chờ dòng quyền chéo
    ``FOR UPDATE``; lô duyệt chéo (§5.4) giữ dòng quyền ``FOR SHARE`` rồi xin người bấm ``FOR KEY SHARE`` ⇒ hai bên chờ nhau
    (``40P01``). Luật: không đường nào giữ dòng người ở mức ``FOR UPDATE`` rồi đi chờ dòng quyền
    (``repositories/document_bulk_repository.lock_user_key_share``). Hai lần lưu riêng thì không chờ nhau; thứ tự không
    quan trọng. Quyết định đọc DƯỚI khoá dòng người (``document_cross_review_service.revoke_grants_on_account_change``) và
    báo TRƯỚC khi khoá dòng quyền — không ghi gì.

    Mã lỗi: owner duyệt 23-11 (``gd1b/sua/QUYET-DINH-OWNER-PR-B-LUOT8-CAU-CHU-VA-DOCKER-2026-11-23.md``). Câu ``detail``:
    owner duyệt nguyên văn 23-11, câu chung cho cả quyền duyệt chéo lẫn quyền Thư ký, CHỈ áp trong nhánh C1 (PR-B đứng riêng
    giữ câu cũ) — ``gd2/gd2c/c1/QUYET-DINH-OWNER-C1-CHAN-GOP-VA-CAU-409-2026-11-23.md`` câu 2. Không đổi chữ nào; khoá ở
    ``tests/api/test_gd2c_c1_thu_ky_chan_gop.py``. Tiêu đề giao diện ("Cần lưu làm hai lần") ở ``useAdminUpdateUser``."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "COMBINED_KEY_CHANGE_AND_REVOKE"
    detail = (
        "Không thể vừa đổi email vừa khoá tài khoản hoặc đổi vai làm mất quyền duyệt chéo / quyền Thư ký trong cùng một "
        "lần lưu. Hãy lưu hai lần: đổi email trước, rồi khoá tài khoản / đổi vai (hoặc ngược lại)."
    )


class PaymentDuplicateSuspected(ConflictError):
    """Phiếu thu nghi TRÙNG với một phiếu đã có (HTTP 409).

    Không phải lỗi dữ liệu: nộp hai lần cùng số tiền là chuyện có thật, nên
    đây là hàng rào MỀM — người ghi soát lại rồi gửi lại kèm ``review_token``
    mà chính phản hồi này cấp là ghi được. Có mã riêng (không dùng chung
    ``CONFLICT``) vì giao diện phải phân biệt được ca này để hiện danh sách
    phiếu nghi trùng thay vì một thông báo đỏ chung chung.

    ``review_token`` thay cho cụm cờ boolean + danh sách mã + tổng + dấu vân mà
    giao diện từng phải tự ghép. Nó mờ với giao diện và ràng buộc vào đúng hoàn
    cảnh sinh ra nó (người, đơn vị, khoản phí, hoá đơn, số tiền, ngày, và
    ``fee.duplicate_guard_version``), nên không có đường nào dùng lại nó cho một
    hoàn cảnh khác.

    Mang theo ``duplicates`` để người ghi **nhìn thấy thứ mình đang bị so
    sánh** rồi mới quyết định — một cảnh báo không kèm bằng chứng thì chỉ còn
    là một cánh cửa để bấm qua.

    ``duplicates`` phải là JSON thuần **đã serialize sẵn** (xem
    ``schemas.finance.DuplicatePaymentInfo``); nhận thẳng ORM object hay
    ``Decimal`` ở đây là biến 409 thành 500 tại tầng handler.
    """

    detail = "Khoản thu này trùng với một phiếu đã ghi nhận gần đây."
    error_code = "PAYMENT_DUPLICATE_SUSPECTED"

    def __init__(
        self,
        detail: Optional[str] = None,
        duplicates: Optional[list] = None,
        duplicates_truncated: bool = False,
        duplicates_total: int = 0,
        review_token: str = "",
        context: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            detail=detail,
            context=context,
            public_payload={
                "duplicates": duplicates or [],
                "duplicates_truncated": duplicates_truncated,
                # TỔNG thật, không phải độ dài danh sách đã cắt: "20 phiếu"
                # trong khi có 200 là một câu sai mà người đọc sẽ dựa vào để
                # quyết định.
                "duplicates_total": duplicates_total,
                # Phiếu xác nhận do máy chủ cấp — quyền xác nhận DUY NHẤT. Giao
                # diện gửi lại nguyên văn ở lần bấm sau; nó không đọc được thân
                # phiếu và không cần đọc.
                "review_token": review_token,
            },
        )


class AccountingOperationLocked(ConflictError):
    """Thao tác kế toán bị KHOÁ bằng kill-switch phía máy chủ (HTTP 409).

    Không phải lỗi của người dùng và không phải lỗi dữ liệu: thao tác hợp lệ
    về nghiệp vụ nhưng **hạ tầng sổ sách chưa sẵn sàng** để chịu nó. Xem
    ``app/services/finance_killswitch.py`` cho lý do đo được của từng thao tác.

    Chọn 409 chứ không 403/503:
    - **403** nói "bạn không có quyền" — sai, admin CÓ quyền; cái thiếu là
      trạng thái hệ thống. Người dùng sẽ đi xin cấp quyền, và ai đó sẽ cấp.
    - **503** nói "thử lại sau" — sai, thử lại không bao giờ đổi kết quả cho
      tới khi có người sửa cấu hình. Client tự retry sẽ quay vô hạn.
    - **409** đúng nghĩa: yêu cầu xung đột với **trạng thái hiện tại** của hệ
      thống. Ổn định, không phụ thuộc vai trò, và không mời gọi retry.

    ``operation`` đi vào ``public_payload`` để giao diện phân biệt được thao
    tác nào đang khoá mà không phải dò chuỗi tiếng Việt trong ``detail``.
    """

    status_code = status.HTTP_409_CONFLICT
    error_code = "ACCOUNTING_OPERATION_LOCKED"
    detail = "Thao tác kế toán này đang bị khoá ở máy chủ."

    def __init__(
        self,
        operation: str,
        detail: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            detail=detail,
            context={**(context or {}), "operation": operation},
            # Chỉ tên thao tác đi ra ngoài. Tên biến môi trường và giá trị cờ
            # là thông tin cấu hình máy chủ — ở lại trong log.
            public_payload={"operation": operation},
        )
        self.operation = operation


class ProfileLockedByDecisionError(ConflictError):
    """Hồ sơ có tên trong Quyết định ĐÃ KÝ đang hiệu lực (hoặc mang dấu "Đã trúng tuyển theo QĐ số …"
    nhập từ AppSheet — owner 07-11 E1), hoặc đang chờ Admin quyết sau khi Quyết định bị huỷ — thao tác
    bị chặn (HTTP 409). F230 lượt I; owner C4 (tạm chặn rút), C5 (không về Nháp), C7 (chờ Admin quyết),
    J1 dòng 12 (không Từ chối).

    409: yêu cầu xung đột với trạng thái hiện tại (văn bản đã ký); muốn đổi thì ghi nhận văn bản điều
    chỉnh / huỷ trước. ``public_payload`` chỉ mã lý do + id văn bản (không dữ liệu cá nhân)."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "COUNCIL_DECISION_LOCKS_PROFILE"
    detail = "Hồ sơ đã có tên trong Quyết định đã ký — thao tác bị chặn."


class ProfileHeldByReviewSession(ProfileLockedByDecisionError):
    """Hồ sơ đang GIỮ CHỖ ở một lần xét đã khoá: chỉ còn rút được, thao tác làm kết quả của lần xét không còn đúng thì bị
    chặn (HTTP 409).

    PHẢI là lớp CON của :class:`ProfileLockedByDecisionError`: router gói ``ConflictError`` thành ``HTTPException`` chỉ để
    lớp ấy đi qua nguyên vẹn, lớp ngang hàng sẽ mất mã lỗi. ``sessions`` là các lần xét đang giữ chỗ (số, không dữ liệu cá
    nhân), đi ra client; câu lỗi do nơi ném viết. KHÔNG nhận ``context``: duyệt / từ chối theo lô hiện ``str(lỗi)`` ở từng mục."""

    error_code = "PROFILE_HELD_BY_REVIEW_SESSION"
    detail = "Hồ sơ đang giữ chỗ ở một lần xét đã khoá — thao tác bị chặn."

    def __init__(self, detail: Optional[str] = None, *, sessions: list[Dict[str, int]]):
        super().__init__(detail, public_payload={"sessions": sessions})
        self.sessions = sessions


#: Owner 22-11 (``QUYET-DINH-OWNER-THCS-CAU-409``) DUYỆT NGUYÊN CÂU — lưu form hồ sơ bằng bản đã cũ (``update_profile``).
#: Không đổi chữ nào (test khoá nguyên văn).
PROFILE_VERSION_CONFLICT_SAVE_DETAIL = (
    "Hồ sơ vừa được cập nhật ở nơi khác sau khi bạn mở (người dùng khác, hoặc Admin áp ghép trường THCS vào lịch "
    "sử học). Bản bạn đang sửa đã cũ nên CHƯA được lưu. Tải lại trang hồ sơ rồi nhập lại phần vừa sửa."
)
#: Câu TRUNG TÍNH cho mọi THAO TÁC trên hồ sơ (duyệt, từ chối, yêu cầu bổ sung, nộp lại, ghi đè, nhận / bỏ nhận duyệt,
#: hoàn tất, rút, đánh dấu bỏ học, hiệu chỉnh nhỏ, ấn định KV, duyệt / từ chối / bỏ tick minh chứng ưu tiên, đổi thông
#: tư, mục lô duyệt / từ chối). Owner 22-11 (``QUYET-DINH-OWNER-THCS-CAU-THAO-TAC``) DUYỆT NGUYÊN CÂU — không đổi chữ
#: nào (test khoá nguyên văn).
PROFILE_VERSION_CONFLICT_ACTION_DETAIL = (
    "Hồ sơ vừa được cập nhật ở nơi khác sau khi bạn mở. Thao tác CHƯA được thực hiện. Tải lại trang rồi thử lại."
)


class ProfileVersionConflict(ConflictError):
    """Thao tác / lưu hồ sơ bằng bản đã CŨ (khoá lạc quan ``version`` lệch) — HTTP 409, mã ``PROFILE_VERSION_CONFLICT``.

    MỘT lớp cho MỌI chỗ kiểm ``version`` của hồ sơ tuyển sinh (owner 22-11: câu 1 công cụ ghép THCS + câu 409). Mã riêng
    để giao diện hiện NGUYÊN câu (``USER_FACING_CONFLICT_CODES``) thay vì câu chung "trùng hoặc đã thay đổi". Câu mặc định
    là câu THAO TÁC trung tính; đường lưu form truyền :data:`PROFILE_VERSION_CONFLICT_SAVE_DETAIL`. ``public_payload``
    chỉ mang số phiên bản hiện tại (không dữ liệu cá nhân). Router gói ``ConflictError`` thành ``HTTPException`` PHẢI để
    lớp này đi qua (``except (ProfileLockedByDecisionError, ProfileVersionConflict): raise``)."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "PROFILE_VERSION_CONFLICT"
    detail = PROFILE_VERSION_CONFLICT_ACTION_DETAIL

    def __init__(
        self,
        *,
        current_version: Any,
        expected_version: Any = None,
        detail: Optional[str] = None,
    ):
        super().__init__(
            detail=detail,
            context={"expected_version": expected_version, "current_version": current_version},
            public_payload={"current_version": current_version},
        )
        self.current_version = current_version


# ============================================================================
# GONE / CLOSED RESOURCES (410)
# ============================================================================


class GoneError(BaseAppException):
    """Resource is no longer available (HTTP 410).

    Used for hard-deadline cutoffs: round closed, archived offers, etc.
    Subclass BaseAppException directly (NOT ValidationError) so the
    global ``base_app_exception_handler`` (middleware/exception_handlers.py)
    picks up ``status_code=410`` correctly. Subclassing ValidationError
    would map to 400 via the inheritance chain.

    Strict fail-closed semantic — no implicit override. Admin extends
    a closed round via a separate explicit endpoint, NOT by bypassing
    this gate (per plan v4 locked decision 2026-05-28).
    """

    status_code = status.HTTP_410_GONE
    detail = "This resource is no longer available."
    error_code = "GONE"


class RoundClosedError(GoneError):
    """Admission round end_date has passed.

    Raised by create_profile, submit_and_evaluate, and choice CRUD
    modification endpoints (POST/PATCH; DELETE intentionally allowed
    per plan v4 — candidate retains right to withdraw a choice after
    the round closes, but cannot create/modify).
    """

    detail = "Đợt tuyển sinh đã đóng."
    error_code = "ROUND_CLOSED"


# ============================================================================
# VALIDATION EXCEPTIONS (400)
# ============================================================================


class ValidationError(BaseAppException):
    """Base class for validation errors (HTTP 400)."""

    status_code = status.HTTP_400_BAD_REQUEST
    detail = "Validation error."
    error_code = "VALIDATION_ERROR"


class DataValidationError(ValidationError):
    """Data validation failed."""

    detail = "Data validation failed."
    error_code = "DATA_VALIDATION_ERROR"


class FileValidationError(ValidationError):
    """File validation error base class."""

    detail = "File validation failed."
    error_code = "FILE_VALIDATION_ERROR"


class FileSizeError(FileValidationError):
    """File size exceeds limit."""

    detail = "File size exceeds maximum allowed size."
    error_code = "FILE_SIZE_ERROR"


class FileTypeError(FileValidationError):
    """File type not allowed."""

    detail = "File type not allowed."
    error_code = "FILE_TYPE_ERROR"


class BusinessRuleViolation(ValidationError):
    """
    Business rule violation (HTTP 400).
    
    Used when a business rule is violated, such as:
    - Activating a path without required configuration
    - Updating an archived record
    - Invalid state transition
    """

    detail = "Business rule violation."
    error_code = "BUSINESS_RULE_VIOLATION"


class GroupCeilingExceeded(BusinessRuleViolation):
    """Nhóm ngành đã hết chỗ theo trần của bảng chỉ tiêu năm (HTTP 400): không đưa thêm em vào trạng thái chiếm chỗ, kể cả Admin xin vượt.

    Ném ở chốt đổi trạng thái (``quota_occupancy_service.check_group_ceiling_for_transition``) nên mọi nút gặp cùng một câu, cùng một mã. Số
    liệu của nhóm để ở ``public_payload`` (mã nhóm, tên, trần, đã dùng, đang giữ chỗ); không dữ liệu cá nhân của em nào khác. Không đặt
    ``context``: ``str(exc)`` nối ``context`` vào câu, mà phê duyệt hàng loạt đưa thẳng ``str(exc)`` làm lý do của từng em."""

    detail = "Nhóm ngành đã hết chỗ."
    error_code = "GROUP_CEILING_EXCEEDED"

    def __init__(self, *, group_id: int, group_name: str, used: int, held: int, ceiling: int):
        super().__init__(
            detail=(
                f"Nhóm ngành “{group_name}” đã hết chỗ: trần {ceiling} em, đã dùng {used} em"
                + (f" (trong đó {held} em đang giữ chỗ)" if held else "")
                + ". Hồ sơ giữ nguyên trạng thái."
            ),
            public_payload={
                "group_id": int(group_id),
                "group_name": str(group_name),
                "ceiling": int(ceiling),
                "used": int(used),
                "held": int(held),
            },
        )


# ============================================================================
# AUTHENTICATION & AUTHORIZATION EXCEPTIONS (401, 403)
# ============================================================================


class AuthenticationError(BaseAppException):
    """Base class for authentication errors (HTTP 401)."""

    status_code = status.HTTP_401_UNAUTHORIZED
    detail = "Authentication required."
    error_code = "AUTHENTICATION_ERROR"
    headers = {"WWW-Authenticate": "Bearer"}


class InvalidCredentials(AuthenticationError):
    """Invalid username or password."""

    detail = "Incorrect username or password."
    error_code = "INVALID_CREDENTIALS"


class InvalidToken(AuthenticationError):
    """JWT token is invalid or expired."""

    detail = "Could not validate credentials (invalid or expired token)."
    error_code = "INVALID_TOKEN"


class RefreshSessionNotLive(InvalidToken):
    """The refresh token names a session row of THIS user that the DB has
    already revoked, or whose ``expires_at`` has passed (HTTP 401
    ``INVALID_TOKEN``).

    Raised by ``session_service.lock_live_refresh_session`` (the one classifier
    of ``/auth/refresh``): after the Redis ``session:{jti}`` check passed — the
    key outlived a revoke whose Redis write was lost — or, since gói D D3, after
    Redis ANSWERED that the key is absent. The DB row is the source of truth,
    so the refresh is refused.

    A class of its own so ``/auth/refresh`` can answer it BEFORE its generic
    ``InvalidToken`` arms: the server itself ended this session, which is not
    evidence of token abuse, so it must not feed ``refresh_fail:{username}``
    nor trigger ``invalidate_all_sessions``. A subclass of ``InvalidToken`` so
    that any caller unaware of it still refuses with the same 401
    ``INVALID_TOKEN`` (for ``/auth/refresh`` that means falling back to being
    counted, never to a 500).
    """

    detail = "Refresh session is revoked or expired."


class SessionRevokedError(AuthenticationError):
    """User session has been revoked."""

    detail = "Your session has been revoked. Please login again."
    error_code = "SESSION_REVOKED"


class SessionExpiredError(AuthenticationError):
    """User session has expired."""

    detail = "Your session has expired. Please login again."
    error_code = "SESSION_EXPIRED"


class PermissionDeniedError(BaseAppException):
    """User does not have permission (HTTP 403)."""

    status_code = status.HTTP_403_FORBIDDEN
    detail = "You do not have permission to perform this action."
    error_code = "PERMISSION_DENIED"


# Alias for convenience (Level-specific IDOR checks)
ForbiddenError = PermissionDeniedError


class ServiceUnavailableError(BaseAppException):
    """Feature/endpoint chưa cấu hình đủ để phục vụ (HTTP 503).

    Dùng cho fail-closed: vd website lead intake khi thiếu API key hoặc đơn vị
    mặc định → trả 503 thay vì tạo dữ liệu treo.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    detail = "Dịch vụ tạm thời chưa sẵn sàng."
    error_code = "SERVICE_UNAVAILABLE"


class InitialLeadStatusNotConfigured(ServiceUnavailableError):
    """Không tìm được hàng ``consultation_status`` khởi tạo hợp lệ (HTTP 503).

    Cùng hình dạng với ca website-intake thiếu API key / thiếu đơn vị mặc định:
    **dữ liệu tham chiếu của máy chủ thiếu**, không phải người dùng gửi sai. Vì
    thế nó là ``ServiceUnavailableError`` chứ không phải:

    - **400/``ValidationError``** — nói "tệp của bạn sai", và người nhập sẽ đi
      sửa tệp mãi mãi. Đường ``POST /api/leads/import`` trước bản vá này trả
      đúng 400 kèm chuỗi "System configuration error", tức một câu tự mâu thuẫn
      với chính mã trạng thái nó mang.
    - **409/``ConflictError``** — 409 là "xung đột với trạng thái hiện tại của
      một tài nguyên"; ở đây không có tài nguyên nào để xung đột.
    - **500** — 500 là "đã xảy ra chuyện ngoài dự kiến"; ca này *đã được lường
      trước* và có hành động sửa rõ ràng (seed lại hàng trạng thái).

    Mã lỗi riêng (không dùng chung ``SERVICE_UNAVAILABLE``) để giao diện và
    người trực phân biệt được "thiếu hàng trạng thái khởi tạo" với mọi ca 503
    khác mà không phải dò chuỗi tiếng Việt trong ``detail`` — cùng lý do
    ``PaymentDuplicateSuspected`` và ``AccountingOperationLocked`` có mã riêng.

    Chi tiết hàng nào sai ở lại trong ``context`` (log của người vận hành);
    ``public_payload`` để RỖNG vì tên mã trạng thái nội bộ không phải thứ cần
    đi ra tới trình duyệt.
    """

    detail = (
        "Hệ thống chưa có trạng thái khởi tạo hợp lệ cho lead mới. "
        "Liên hệ quản trị để seed lại bảng trạng thái tư vấn."
    )
    error_code = "INITIAL_LEAD_STATUS_NOT_CONFIGURED"


class AuditTrailUnavailable(ServiceUnavailableError):
    """Không ghi được vết từ chối BẮT BUỘC nên yêu cầu bị từ chối (HTTP 503) — N4-7 / owner 22-11 Q1 (phương án c).

    Ca: Phê duyệt vào ngành chỉ tiêu 0 có xin vượt ⇒ phải ghi ĐÚNG MỘT vết ``quota_bypass_denied_closed`` ở phiên CSDL riêng;
    ghi / commit vết ấy thất bại ⇒ KHÔNG trả lỗi nghiệp vụ "ngành đóng" như thể vết đã có. Hồ sơ chưa đổi; thử lại có ích (CSDL
    chập chờn) ⇒ họ 503 fail-closed, không phải 500 (lỗi lập trình).

    Mã lỗi riêng để log / giao diện phân biệt với mọi ca 503 khác (cùng lý do ``InitialLeadStatusNotConfigured``). Lô Phê
    duyệt hiện câu này ở mục bị lỗi (lớp nằm trong ``_BULK_SAFE_DOMAIN_EXCEPTIONS`` của ``admission_service``)."""

    detail = "Không ghi được nhật ký từ chối — hồ sơ chưa đổi, vui lòng thử lại."
    error_code = "AUDIT_TRAIL_UNAVAILABLE"


class SessionRevocationUnavailable(ServiceUnavailableError):
    """Không thu hồi được mọi phiên + cắt socket của một tài khoản TRƯỚC commit ⇒ thao tác bị TỪ CHỐI (HTTP 503).

    F154 (owner 25-11 Q-A9): Quản trị đặt mật khẩu / đổi vai / đổi đơn vị / khoá tài khoản mà Redis không ghi được
    ``user_blacklist`` hay không dọn được ``session:{jti}``, CSDL lỗi khi đánh dấu thu hồi, hoặc không worker socket nào
    xác nhận (ACK) lệnh cắt ⇒ router KHÔNG commit: mật khẩu / vai / đơn vị / trạng thái và hàng thu hồi cùng rollback.
    Thử lại có ích (Redis / worker chập chờn) ⇒ họ 503 fail-closed, không phải 500.

    Phía Redis có thể đã đổi trước khi lỗi (``user_blacklist`` đã đặt rồi bước cắt socket mới hỏng) ⇒ người đích bị đăng
    xuất cho tới lần đăng nhập kế — lệch về phía an toàn, cùng hành vi khoá tài khoản cũ.

    KHÔNG khai ``error_code`` riêng: đi ra ``SERVICE_UNAVAILABLE`` của lớp cha, mã giao diện đã hiện nguyên ``detail``
    (``frontend/src/lib/api/error-codes.ts`` ``USER_FACING_UNAVAILABLE_ERROR_CODES``; khoá bởi
    ``tests/unit/test_fe_ma_loi_503_mot_nguon.py``). Tên lớp riêng để log phân biệt được.
    """

    detail = "Không thu hồi được phiên đăng nhập cũ của tài khoản — chưa thay đổi gì, vui lòng thử lại."  # [ĐX]


class AuthStateUnavailable(ServiceUnavailableError):
    """Auth state kept in Redis could not be verified, so the request is refused (HTTP 503).

    This class is the ONE backend source of that refusal's response contract:

    - ``error_code`` — what the client branches on. The frontend mirrors it in
      ``frontend/src/lib/api/error-codes.ts``; it lets the client tell this 503
      apart from a gateway 503 (nginx answers with an HTML body, no code)
      without parsing ``detail``.
    - ``detail`` — the user-facing text.
    - ``retry_after_seconds`` — sent as ``Retry-After`` through ``headers``,
      which ``base_app_exception_handler`` copies onto the response.

    Raise a subclass and let the global handler build the response. A router
    must not re-declare the code or the header value.

    ``Retry-After`` is only a HINT of when trying again is reasonable, not a
    promise that it will work: 60 s is ``redis_breaker``'s
    ``timeout_duration``, the earliest an OPEN breaker lets a trial call
    through. Nothing says Redis has recovered by then.

    "Could not verify" is its own answer: neither the negative answer of the
    check (it would blame the user for something nobody established) nor the
    positive one (it would fail open for the length of every outage).
    """

    detail = "Hệ thống xác thực tạm thời không sẵn sàng. Vui lòng thử lại sau."
    error_code = "AUTH_STATE_UNAVAILABLE"
    retry_after_seconds: int = 60

    @property
    def headers(self) -> Dict[str, str]:
        """``Retry-After`` derived from ``retry_after_seconds`` (never a second literal)."""
        return {"Retry-After": str(self.retry_after_seconds)}


class AccountLockoutStateUnavailable(AuthStateUnavailable):
    """Whether the account is locked could not be verified (HTTP 503).

    Raised by ``AccountLockoutService.check_lockout`` when:

    - Redis did not answer the lockout EXISTS or TTL (connection/timeout
      error, circuit breaker OPEN), or the check failed in an unexpected way;
    - Redis answered that the lockout key exists with NO expiry (TTL -1): not
      a lockout this service writes (it always sets one), so it is neither a
      lockout with a known end nor "not locked".

    NOT a 429: nothing says this user typed a wrong password too many times.
    NOT "not locked": that hands brute force a free window. ``/login`` refuses
    BEFORE any credential is checked, so nothing (token, cookie, session, MFA
    token) is created and no failed attempt is counted.

    Declares nothing of its own: code, text and ``Retry-After`` come from
    ``AuthStateUnavailable``.
    """


class RefreshStateUnavailable(AuthStateUnavailable):
    """Whether this refresh token may rotate could not be verified (HTTP 503).

    Raised by ``POST /auth/refresh`` when Redis did not answer one of the three
    reads that decide it — ``blacklist:{jti}`` (EXISTS), ``user_blacklist:{user_id}``
    (EXISTS) and ``session:{jti}`` (GET) — whether a connection/timeout error or
    an OPEN breaker. All three reads run BEFORE the rotation: no Redis write has
    happened, no DB change survives (the first read runs before the DB is even
    read, the other two inside a savepoint that rolls back) and no cookie is
    set, so the refresh token the client holds is untouched and trying again
    after ``Retry-After`` is safe.
    The frontend retries exactly this (status, ``error_code``) pair for that
    reason (``frontend/src/lib/api/refresh-coordination/safe-retry.ts``).

    NOT a 401: nothing says the token is bad, and ``/refresh``'s 401 path
    counts ``refresh_fail`` and, at the threshold, revokes every session.
    ``refresh_access_token`` re-raises ``AuthStateUnavailable`` untouched so it
    never reaches that path. A failure AFTER the rotation started proves
    nothing of the sort and must never use this class.

    Declares nothing of its own: code, text and ``Retry-After`` come from
    ``AuthStateUnavailable``.
    """


class AccessStateUnavailable(AuthStateUnavailable):
    """Whether this access token may still be used could not be verified (HTTP 503).

    Raised by ``get_current_user`` (``app/core/deps.py``) when Redis did not
    answer one of its two blacklist EXISTS reads — a connection/timeout error or
    an OPEN breaker:

    - STEP 2, ``blacklist:{access_jti}``: logout writes it for the access token
      it authenticated, before its COMMIT; when that COMMIT fails the DB row
      stays live and only Redis records the logout.
    - STEP 3, ``user_blacklist:{user_id}``: ``invalidate_all_sessions`` sets it
      when it ends every session of the user; the DB revoke that goes with it
      is only staged in the caller's transaction, so when the caller rolls back
      or never commits, the key is the only record of that decision.

    NOT "not blacklisted": that let a logged-out token or a revoked user through
    for the length of every outage. NOT a 401: nothing says the token is bad.
    The request is refused before the endpoint runs; nothing has been written.

    STEP 4's ``session:{r_jti}`` is NOT one of these reads: it caches the DB
    row STEP 4b always checks, so when Redis cannot answer it the DB decides.

    Declares nothing of its own: code, text and ``Retry-After`` come from
    ``AuthStateUnavailable``.
    """


class FailedLoginAttemptUnrecorded(AuthStateUnavailable):
    """``/login`` sai mật khẩu mà Redis KHÔNG xác nhận đã đếm lần sai ⇒ TỪ CHỐI (HTTP 503) — R107 (gói D, D2).

    Trước D2 lần sai không ghi được vẫn trả 401 "sai mật khẩu" và KHÔNG được đếm ⇒ dò mật khẩu không giới hạn đúng lúc
    bộ nhớ tạm từ chối ghi (đầy đĩa / chỉ đọc / mất kết nối). Nay ``AccountLockoutService.record_failed_attempt``
    (``fail_closed=True``, chỉ ``/login``) ném lớp này; không token / phiên / cookie nào được tạo (mật khẩu đã sai).
    ``/verify-mfa`` KHÔNG dùng lớp này (R108: giữ 401, chỉ log). Làm mới phiên không đổi (R107).

    Không khai gì riêng: mã ``AUTH_STATE_UNAVAILABLE``, câu và ``Retry-After`` lấy từ ``AuthStateUnavailable`` (một
    nguồn — trang đăng nhập hiện nguyên ``detail`` của mã này). Tên lớp riêng để log phân biệt được.
    """


class LoginBlacklistClearUnavailable(AuthStateUnavailable):
    """Đăng nhập mà Redis KHÔNG xác nhận được việc gỡ ``user_blacklist:{id}`` ⇒ TỪ CHỐI (HTTP 503) — R86 (gói D, D1.4).

    ``user_blacklist`` là dấu "đã đăng xuất mọi nơi" (đổi / đặt lại mật khẩu, khoá tài khoản…). Trước D1, lệnh gỡ
    lỗi bị nuốt và đăng nhập vẫn đi tiếp, rồi người dùng bị đá ra ở request sau (dấu còn đó). Nay ``/login`` và
    ``/verify-mfa`` (cùng ``_complete_login_flow``) từ chối NGAY, TRƯỚC khi tạo token / khoá ``session:*`` / hàng
    phiên / cookie. "Redis TRẢ LỜI: không có khoá" (DEL = 0) vẫn là đăng nhập bình thường.

    Không khai gì riêng: mã ``AUTH_STATE_UNAVAILABLE``, câu R86 và ``Retry-After`` lấy từ ``AuthStateUnavailable``
    (một nguồn). Tên lớp riêng để log phân biệt được.
    """


class LoginSessionStoreUnavailable(AuthStateUnavailable):
    """Đăng nhập mà Redis KHÔNG xác nhận được việc ghi ``session:{jti}`` ⇒ TỪ CHỐI (HTTP 503) — gói D lượt D4b-1 (P1, R132 Q7).

    Redis không trả lời, hoặc TRẢ LỜI nhưng từ chối ghi (OOM khi Redis bảo mật ``noeviction`` đầy, READONLY, MISCONF…).
    Trước D4b-1 lỗi ấy rơi vào ``except Exception`` của ``_complete_login_flow`` ⇒ 500 tiếng Anh "Could not process
    session". Nay: rollback, KHÔNG hàng phiên, KHÔNG cookie (như cũ) + câu R86 đã duyệt.

    Không khai gì riêng: mã ``AUTH_STATE_UNAVAILABLE``, câu R86 và ``Retry-After`` lấy từ ``AuthStateUnavailable``
    (một nguồn). Tên lớp riêng để log phân biệt được với ``LoginBlacklistClearUnavailable``.
    """


class RefreshRotationUnavailable(ServiceUnavailableError):
    """``POST /auth/refresh`` failed AFTER the rotation started (Redis pipeline of STEP 7, or the DB commit of STEP 8) (HTTP 503).

    R2 (owner 26-11, wording table group 6): replaces the English ``HTTPException(503, "Auth service unavailable")`` (whose
    handler code was ``HTTP_503``). The user-facing sentence is the SAME approved sentence as ``AuthStateUnavailable``
    (single source: the class attribute is reused, not copied).

    Deliberately NOT ``RefreshStateUnavailable`` / ``AUTH_STATE_UNAVAILABLE``: the frontend auto-retries that code because it
    proves the token was never rotated (``frontend/src/lib/api/refresh-coordination/safe-retry.ts``); here the rotation may
    have been applied partially, so the client must treat the 503 as ``ambiguous``. ``error_code`` is the inherited
    ``SERVICE_UNAVAILABLE`` (shown by the frontend as a user-facing 503, never in the safe-retry list). No ``Retry-After``:
    nothing says retrying the same token is safe. ``test_auth_security_hardening.py`` locks the code split.
    """

    detail = AuthStateUnavailable.detail


class RedisStateUnavailable(ServiceUnavailableError):
    """A request needed Redis and Redis did not answer, and no narrower contract caught it (HTTP 503) — E2, owner 26-11.

    Built ONLY by the global handler (``app/middleware/exception_handlers.py``) for a Redis outage signal
    (``redis`` ``ConnectionError`` / ``TimeoutError``, an OPEN ``redis_breaker``, ``RedisUnavailableError``) that
    escaped every caller. Before, such an exception reached the catch-all ``Exception`` handler, which Starlette
    runs OUTSIDE every middleware ⇒ a 500 with NO CORS header (the browser then reports "CORS
    MissingAllowOriginHeader" instead of the error). A class handler runs inside ``ExceptionMiddleware`` ⇒ the
    response passes back through ``CORSMiddleware``.

    The request is REFUSED (fail-closed), never let through. It is NOT ``AuthStateUnavailable``: the frontend retries
    that code as "nothing was written" (``/auth/refresh``), which nothing proves here. Callers that own a contract
    keep raising their own class (``AccessStateUnavailable``, ``RefreshStateUnavailable``, …).

    ``error_code`` is deliberately the INHERITED ``SERVICE_UNAVAILABLE``: the frontend already shows the ``detail`` of
    that code (``USER_FACING_UNAVAILABLE_ERROR_CODES``) and nothing in the client branches on "Redis" specifically.
    Operators tell it apart by the log line (exception class name) of ``redis_outage_exception_handler``.
    """

    detail = "Hệ thống đang tạm gián đoạn. Vui lòng thử lại sau ít phút."
    retry_after_seconds: int = 60

    @property
    def headers(self) -> Dict[str, str]:
        return {"Retry-After": str(self.retry_after_seconds)}


# ============================================================================
# SERVICE LAYER EXCEPTIONS (500)
# ============================================================================


class ServiceError(BaseAppException):
    """
    Base class for service layer errors.

    These exceptions indicate that something went wrong in the service layer,
    independent of HTTP protocol. They should be caught by routers and
    converted to appropriate HTTP responses.
    """

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail = "A service error occurred."
    error_code = "SERVICE_ERROR"


class CacheServiceError(ServiceError):
    """Error occurred in cache operations (Redis)."""

    detail = "Cache operation failed."
    error_code = "CACHE_ERROR"


class SessionServiceError(ServiceError):
    """Error occurred in session management."""

    detail = "Session management error."
    error_code = "SESSION_SERVICE_ERROR"


class SessionRevocationError(SessionServiceError):
    """Failed to revoke user session."""

    detail = "Failed to revoke session."
    error_code = "SESSION_REVOCATION_ERROR"


class EmailServiceError(ServiceError):
    """Error occurred in email sending."""

    detail = "Email service error."
    error_code = "EMAIL_ERROR"


class UserServiceError(ServiceError):
    """Error occurred in user service operations."""

    detail = "User service error."
    error_code = "USER_SERVICE_ERROR"


class WebSocketServiceError(ServiceError):
    """Error occurred in WebSocket operations."""

    detail = "WebSocket service error."
    error_code = "WEBSOCKET_ERROR"


# ============================================================================
# TRANSIENT/RETRYABLE EXCEPTIONS
# ============================================================================


class TransientError(ServiceError):
    """
    Base class for transient errors that should trigger retry.

    Used for temporary failures that may succeed on retry, such as:
    - Database lock contention
    - External service timeouts
    - Rate limiting

    Celery tasks can catch this and call self.retry() with appropriate parameters.
    """

    detail = "A transient error occurred. Please retry."
    error_code = "TRANSIENT_ERROR"


class LockContentionError(TransientError):
    """
    Database lock contention error.

    Raised when a database row lock cannot be obtained (e.g., FOR UPDATE SKIP LOCKED).
    The operation should be retried after a short delay.
    """

    detail = "Database lock contention. Please retry."
    error_code = "LOCK_CONTENTION"


# ============================================================================
# NOTIFICATION EXCEPTIONS
# ============================================================================


class NotificationConfigError(ServiceError):
    """
    Raised when notification rule configuration is invalid at runtime.

    Examples: resolver deserialization failure, missing required fields.
    Dispatcher catches this to log and skip (fail-closed, no fallback).
    """

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail = "Notification configuration error."
    error_code = "NOTIFICATION_CONFIG_ERROR"


# ============================================================================
# T6 (CÔNG BỐ KẾT QUẢ) — DỪNG CÓ NHÃN, KHÔNG GHI QUYẾT ĐỊNH
# ============================================================================
#
# Owner Q10-kèm, Q17(a), Q19(d)(ii), Q20(a): thiếu dữ liệu/cấu hình thì T6 DỪNG hồ sơ ấy, không chấm 0 điểm và
# không ghi "trượt". Lỗi nổi lên tới router ⇒ giao dịch của request rollback ⇒ không quyết định nào được ghi,
# trạng thái giữ nguyên. ``detail`` nói cán bộ phải làm gì; ``public_payload`` là JSON thuần; ``context`` chỉ để log.
# Tập lỗi dừng của T6 là ``T6_PER_PROFILE_STOP_ERRORS`` ở ``admission_choice_engine_service``; FE khoá tập mã ở
# ``frontend/src/lib/api/error-codes.ts`` (test khoá hai bên bằng nhau).


class PriorityRateNotConfigured(ServiceUnavailableError):
    """Không có hàng mức điểm ưu tiên ĐANG MỞ cho năm tuyển sinh của hồ sơ (HTTP 503).

    Dữ liệu tham chiếu của máy chủ thiếu — cùng họ ``InitialLeadStatusNotConfigured``. Mã nào thiếu thì ném, kể cả
    khi mã khác có hàng: không lấy max trên phần còn lại vì không chứng minh được max khi thiếu một mã.
    """

    detail = "Chưa có mức điểm ưu tiên đang áp dụng."
    error_code = "PRIORITY_RATE_NOT_CONFIGURED"

    def __init__(
        self,
        *,
        table: str,
        academic_year: int,
        missing_codes: list,
        context: Optional[Dict[str, Any]] = None,
    ):
        loai = "khu vực" if table == "priority_area_config" else "đối tượng"
        ma = ", ".join(str(m) for m in missing_codes)
        super().__init__(
            detail=(
                f"Chưa có mức điểm ưu tiên đang áp dụng cho {loai} {ma} năm {academic_year}. "
                "Cấu hình mức rồi công bố lại."
            ),
            context=context,
            public_payload={
                "table": table,
                "academic_year": int(academic_year),
                "missing_codes": [str(m) for m in missing_codes],
            },
        )
        self.table = table
        self.academic_year = academic_year
        self.missing_codes = list(missing_codes)


class PriorityYearMismatch(BusinessRuleViolation):
    """Năm tuyển sinh của hồ sơ khác năm của đợt xét tuyển của nguyện vọng (HTTP 400)."""

    detail = "Năm tuyển sinh của hồ sơ khác năm của đợt xét tuyển."
    error_code = "PRIORITY_YEAR_MISMATCH"

    def __init__(self, *, profile_year: int, round_year: int, context: Optional[Dict[str, Any]] = None):
        super().__init__(
            detail=(
                f"Năm tuyển sinh của hồ sơ ({profile_year}) khác năm của đợt xét tuyển ({round_year}). "
                "Chưa công bố."
            ),
            context=context,
            public_payload={"profile_year": int(profile_year), "round_year": int(round_year)},
        )


class PriorityKvUnresolved(BusinessRuleViolation):
    """T6 cần điểm khu vực nhưng KV của hồ sơ chưa phân giải được (HTTP 400).

    Trạng thái hồ sơ mà cán bộ sửa được (ấn định KV thủ công hoặc sửa khai báo quá trình học) — cùng họ các tiền
    kiểm khác của ``publish_result``.
    """

    detail = "Chưa xác định được khu vực ưu tiên."
    error_code = "PRIORITY_KV_UNRESOLVED"

    def __init__(
        self,
        *,
        rule_applied: Optional[str],
        reason: Optional[str],
        context: Optional[Dict[str, Any]] = None,
        pending_verification: Optional[str] = None,
    ):
        # L3 (owner 22-11): nhãn riêng "KV chờ xác minh" — câu chữ CHỜ owner duyệt (bàn giao L3-a). ``pending_verification``:
        # ``"thcs_history"`` (trung cấp sau THCS — tính được khi trường THCS có trong danh mục) | ``"manual"`` (sơ cấp, nhánh cũ —
        # chỉ xác minh tay) | ``None`` (không phải chờ xác minh).
        if pending_verification == "thcs_history":
            detail = (
                f"Khu vực ưu tiên đang chờ xác minh ({reason or 'không rõ'}). Cán bộ tra trường THCS của thí sinh từ học bạ, "
                "báo Admin thêm trường vào danh mục trường (kèm xã và khu vực) rồi chọn lại trường trong lịch sử học; hoặc "
                "Quản lý / Admin ấn định khu vực thủ công có minh chứng. Xong thì công bố lại."
            )
        elif pending_verification is not None:
            detail = (
                f"Khu vực ưu tiên đang chờ xác minh ({reason or 'không rõ'}). Quản lý / Admin xác minh từ học bạ và ấn định "
                "khu vực thủ công có minh chứng, rồi công bố lại."
            )
        else:
            detail = (
                f"Chưa xác định được khu vực ưu tiên ({rule_applied or 'không rõ'}: {reason or 'không rõ'}). "
                "Ấn định khu vực thủ công hoặc sửa khai báo quá trình học, rồi công bố lại."
            )
        super().__init__(
            detail=detail,
            context=context,
            public_payload={"rule_applied": rule_applied, "reason": reason},
        )


class PrioritySnapshotFreezeFailed(ServiceError):
    """T6 không đóng băng lại được dữ liệu ưu tiên (HTTP 500).

    Lỗi máy chủ ngoài dự kiến trong ``freeze_priority_snapshot``. Trước đây T6 chỉ log rồi chấm tiếp trên snapshot
    CŨ; nay dừng: không ra quyết định trên dữ liệu không đóng băng được.
    """

    detail = (
        "Không đóng băng lại được dữ liệu ưu tiên lúc công bố — chưa ghi kết quả nào. Báo quản trị hệ thống."
    )
    error_code = "PRIORITY_FREEZE_FAILED"

    def __init__(self, context: Optional[Dict[str, Any]] = None):
        super().__init__(context=context, public_payload={"stage": "freeze_priority_snapshot"})


class TargetLevelConfigGap(BusinessRuleViolation):
    """``derive_target_level_and_type`` không suy ra được (trình độ, loại hình) của nguyện vọng (HTTP 400).

    Giữ lớp cha ``BusinessRuleViolation`` + chuỗi ``CONFIG_GAP_TARGET_LEVEL: …`` để mọi chỗ đang bắt/đọc không đổi.
    ``gap_kind`` tách các nguyên nhân khác bản chất (review C8 R2):

    * ``relation_not_loaded`` — chuỗi quan hệ chưa nạp: LỖI MÃ của nơi gọi, không phải cấu hình;
    * ``degree_level_missing`` / ``offering_type_missing`` — FK NULL: cấu hình ngành thiếu;
    * ``level_out_of_scope`` — trình độ có nhưng ngoài phạm vi hệ thống đang hỗ trợ (vd trung học nghề);
    * ``admission_path_missing`` — hồ sơ không có đường xét nào để suy ra trình độ: ``derive_profile_target_context``
      với ``strict=True`` và bước kiểm điều kiện của hồ sơ kiểu cũ ném, T6 không gặp (T6 duyệt theo từng nguyện vọng đã có đường).
    """

    def __init__(self, detail: str, *, gap_kind: str, level_code: Optional[str] = None):
        super().__init__(detail=detail)
        self.gap_kind = gap_kind
        self.level_code = level_code


class ChoiceTargetLevelNotConfigured(ServiceUnavailableError):
    """Ngành/hệ của nguyện vọng thiếu/ngoài phạm vi trình độ hoặc loại hình đào tạo (HTTP 503) — owner Q20(a).

    Lỗi cấu hình/phạm vi của trường, KHÔNG phải kết luận thí sinh không đạt: T6 dừng, không ghi ``rejected``.
    ``gap_kind`` ∈ {``degree_level_missing``, ``offering_type_missing``, ``level_out_of_scope``}; chuỗi quan hệ
    chưa nạp KHÔNG đi đường này (``T6ChainNotLoaded``, 500).
    """

    detail = "Nguyện vọng chưa đủ cấu hình trình độ/loại hình đào tạo."
    error_code = "CHOICE_TARGET_LEVEL_NOT_CONFIGURED"

    def __init__(
        self,
        *,
        display_order: Optional[int],
        gap_kind: str,
        level_code: Optional[str] = None,
        major_code: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ):
        nv = f"Nguyện vọng {display_order}" if display_order is not None else "Nguyện vọng"
        nganh = f" (ngành {major_code})" if major_code else ""
        if gap_kind == "level_out_of_scope":
            cau = (
                f"{nv}{nganh} thuộc trình độ '{level_code}', ngoài phạm vi xét tuyển hệ thống đang hỗ trợ (cao đẳng, "
                "trung cấp, sơ cấp) — chưa công bố. Đây không phải lỗi khai báo ngành; cần mở rộng hệ thống."
            )
        elif gap_kind == "offering_type_missing":
            cau = f"{nv}{nganh} chưa gán loại hình đào tạo — chưa công bố. Cấu hình ngành rồi công bố lại."
        else:
            cau = f"{nv}{nganh} chưa gán trình độ đào tạo — chưa công bố. Cấu hình ngành rồi công bố lại."
        super().__init__(
            detail=cau,
            context=context,
            public_payload={
                "display_order": display_order,
                "gap_kind": gap_kind,
                "level_code": level_code,
                "major_code": major_code,
            },
        )


class T6ChainNotLoaded(ServiceError):
    """T6 nhận nguyện vọng mà chuỗi quan hệ path → … → trình độ/loại hình CHƯA nạp (HTTP 500).

    Lỗi mã của nơi gọi (thiếu ``t6_profile_load_options()``), không phải dữ liệu của trường ⇒ KHÔNG thuộc
    ``T6_PER_PROFILE_STOP_ERRORS`` (lô tương lai phải dừng cả lô, không bỏ qua hồ sơ).
    """

    detail = "Lỗi máy chủ khi nạp dữ liệu nguyện vọng — chưa công bố. Báo quản trị hệ thống."
    error_code = "T6_CHAIN_NOT_LOADED"

    def __init__(self, context: Optional[Dict[str, Any]] = None):
        super().__init__(context=context)


# ============================================================================
# LEGACY SUPPORT (Deprecated)
# ============================================================================


class BadRequest(ValidationError):
    """
    DEPRECATED: Use ValidationError or specific subclasses instead.
    Kept for backward compatibility.
    """

    detail = "Bad request."
    error_code = "BAD_REQUEST"


# ============================================================================
# EXCEPTION MAPPING TABLE (for documentation)
# ============================================================================

EXCEPTION_HTTP_STATUS_MAP = {
    # 400 Bad Request
    ValidationError: 400,
    DataValidationError: 400,
    FileValidationError: 400,
    FileSizeError: 400,
    FileTypeError: 400,
    BadRequest: 400,
    # 401 Unauthorized
    AuthenticationError: 401,
    InvalidCredentials: 401,
    InvalidToken: 401,
    SessionRevokedError: 401,
    # 403 Forbidden
    PermissionDeniedError: 403,
    # 404 Not Found
    ResourceNotFoundError: 404,
    UserNotFoundError: 404,
    LeadNotFoundError: 404,
    OrganizationNotFoundError: 404,
    SessionNotFoundError: 404,
    # 409 Conflict
    DuplicateResourceError: 409,
    ConflictError: 409,
    ProfileLockedByDecisionError: 409,
    # 410 Gone
    GoneError: 410,
    RoundClosedError: 410,
    # 500 Internal Server Error
    BaseAppException: 500,
    ServiceError: 500,
    CacheServiceError: 500,
    SessionServiceError: 500,
    SessionRevocationError: 500,
    EmailServiceError: 500,
    UserServiceError: 500,
    WebSocketServiceError: 500,
    # 503 Service Unavailable (Transient/Retryable)
    TransientError: 503,
    LockContentionError: 503,
    # 503 Service Unavailable (thiếu cấu hình/dữ liệu tham chiếu — fail-closed)
    ServiceUnavailableError: 503,
    InitialLeadStatusNotConfigured: 503,
    # T6 dừng có nhãn (owner Q10-kèm/Q17/Q20)
    PriorityRateNotConfigured: 503,
    ChoiceTargetLevelNotConfigured: 503,
    PriorityYearMismatch: 400,
    PriorityKvUnresolved: 400,
    TargetLevelConfigGap: 400,
    PrioritySnapshotFreezeFailed: 500,
    T6ChainNotLoaded: 500,
    # 503 Service Unavailable (auth state in Redis could not be verified — fail-closed)
    AuthStateUnavailable: 503,
    AccountLockoutStateUnavailable: 503,
    RefreshStateUnavailable: 503,
}
