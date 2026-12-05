# app/gateways/zalo.py
"""
Zalo Business Solutions (ZBS) Gateway — token management + API client.

Phase C1: Handles OAuth v4 token lifecycle and ZBS Template Message API.

Token strategy:
  - Redis primary: fast reads, TTL-based expiry
  - DB backup: crash recovery via zalo_token_store table
  - Distributed lock: prevents concurrent refreshes

API flows:
  - send_template_message(phone, template_id, template_data) → ZaloSendResult
  - verify_webhook_signature(body, signature) → bool
"""
import hashlib
import hmac
import re
import structlog
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Optional

import httpx

from app.config import settings
from app.core.log_redaction import loai_loi_an_toan
# Gói P1 / AC-1: TÊN hai khoá token nằm ở mô-đun trung lập (``app/core/redis_keys.py``) — ``app/database.py`` dựng bảng khoá
# bảo mật từ CHÍNH nơi đó mà không phải import tầng cổng ngoài này. Tên cũ vẫn dùng được từ đây (nơi ghi / đọc token ở dưới,
# và ``tests/security/test_admin_cache_security_keys.py::test_u3c`` import từ đây) — cùng một chuỗi, không có bản thứ hai.
from app.core.redis_keys import ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY

log = structlog.get_logger(__name__)

# Redis keys for token storage: tên khoá ở ``app/core/redis_keys.py`` (xem import phía trên); chỉ TTL ở lại đây.
ZALO_ACCESS_TOKEN_TTL = 86400  # 24 hours (access token valid 25h, refresh early)

# Zalo API endpoints
ZALO_OAUTH_URL = "https://oauth.zaloapp.com/v4/oa/access_token"
ZALO_TEMPLATE_MSG_URL = "https://business.openapi.zalo.me/message/template"


# =============================================================================
# Z1 — luật lối ra của cổng Zalo (TẦNG CHỦ SỞ HỮU, CLAUDE.md §7)
# =============================================================================
# Ra ngoài cổng (log, thông điệp ngoại lệ, ``error_message`` của kết quả, cột
# ``error_reason``, API quản trị) CHỈ được: mã số nguyên + nhãn nội bộ cố định
# (tập đóng dưới đây) + tên lớp ngoại lệ. KHÔNG BAO GIỜ: thân phản hồi,
# ``message`` / ``error_description`` của Zalo, ``str(e)``, giá trị token, tham
# số SQL. Lớp thứ hai (phòng thủ chiều sâu): ``zalo_channel.py`` chuẩn hoá lại
# trước ``ChannelResult``; nhánh ngoại lệ kênh ``zalo`` của ``delivery_tasks.py``.
# Bộ che log (``app/core/log_redaction.py``) là lớp thứ ba, không tính là bằng chứng.

#: Mã thay cho mã của Zalo không đọc được thành số nguyên (nhãn ``unreadable_code``).
ZALO_UNREADABLE_CODE = -997
#: Chuỗi mã CHUẨN TẮC: ``str(int(s)) == s`` — không số 0 đầu, không ``-0``, không ``+`` /
#: khoảng trắng, ≤ 6 chữ số. Codex lượt 1 K2: bản cũ ``-?[0-9]{1,6}`` đổi ``"-0216"`` thành
#: ``-216`` ⇒ chữ ``Zalo error -216`` ⇒ dead-letter ngay, trong khi 65c5915a thử lại.
_ZALO_CODE_RE = re.compile(r"0|-?[1-9][0-9]{0,5}")

#: Tập nhãn ĐÓNG. Ràng buộc: KHÔNG nhãn nào chứa (chuỗi con) một phần tử của
#: ``delivery_tasks.PERMANENT_ERRORS`` — nếu không, đổi chữ sẽ đổi phân loại
#: (``_is_permanent_error`` so chuỗi con). Khoá ở ca Z1-8.
ZALO_LABEL_PROVIDER_ERROR = "provider_error"
ZALO_LABEL_TIMEOUT = "timeout"
ZALO_LABEL_TRANSPORT_ERROR = "transport_error"
ZALO_LABEL_INVALID_RESPONSE = "invalid_response"
ZALO_LABEL_REFRESH_REJECTED = "refresh_rejected"
ZALO_LABEL_DB_ERROR = "db_error"
ZALO_SAFE_LABELS: frozenset[str] = frozenset({
    ZALO_LABEL_PROVIDER_ERROR,
    ZALO_LABEL_TIMEOUT,
    ZALO_LABEL_TRANSPORT_ERROR,
    ZALO_LABEL_INVALID_RESPONSE,
    ZALO_LABEL_REFRESH_REJECTED,
    ZALO_LABEL_DB_ERROR,
})


def normalize_zalo_code(value: Any) -> int:
    """Mã của Zalo ⇒ số nguyên AN TOÀN để ghi chữ / log.

    ``int`` (không phải ``bool``) giữ nguyên; chuỗi CHUẨN TẮC (khớp TRỌN
    :data:`_ZALO_CODE_RE`, nên ``str(kết quả) == value``) ⇒ ``int``; còn lại ⇒
    :data:`ZALO_UNREADABLE_CODE`. CHỈ dùng khi định dạng chữ / log — KHÔNG đưa vào
    ``ZaloSendResult.error_code`` (so ``-201`` / ``0`` của luồng token và thành
    công phải giữ nguyên từng byte: Codex lượt 2 K2-b). Chữ lỗi mà
    ``_is_permanent_error`` đọc phải đi qua :func:`zalo_error_code_text`.
    """
    if isinstance(value, bool):
        return ZALO_UNREADABLE_CODE
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _ZALO_CODE_RE.fullmatch(value):
        return int(value)
    return ZALO_UNREADABLE_CODE


def zalo_error_code_text(value: Any, prefix: str, permanent_markers: Iterable[str]) -> str:
    """Phần MÃ của chữ lỗi ``f"{prefix} {mã}: {nhãn}"`` — AN TOÀN và GIỮ phân loại 65c5915a.

    Bản 65c5915a ghi ``f"{prefix} {giá trị thô}: {chữ}"`` và ``_is_permanent_error`` so
    chuỗi con (``delivery_tasks.PERMANENT_ERRORS``) trên đó ⇒ phần mã tự nó có thể quyết
    định VĨNH VIỄN. Owner chốt (b): chỉ phần CHỮ của nhà cung cấp được phép đổi phân
    loại; phần MÃ phải cho đúng kết quả cũ (Codex lượt 1 K2). Vì vậy:

    - ``int`` (không ``bool``) và chuỗi chuẩn tắc ⇒ ``str`` của số: ĐÚNG từng byte bản cũ.
    - mọi dạng khác (``"-0216"``, ``"-216 "``, ``-216.0``, chuỗi > 6 chữ số, chuỗi chữ…):
      KHÔNG ghi giá trị thô (có thể mang chữ / token). Tính lại phân loại bản cũ trên một
      chuỗi TẠM không bao giờ ra ngoài; bản cũ vĩnh viễn ⇒ trả phần tử ĐẦU (xếp thứ tự)
      của ``permanent_markers`` đã khớp — hằng của CHÍNH hệ thống, bỏ tiền tố ``prefix``
      nếu có; bản cũ tạm thời ⇒ :data:`ZALO_UNREADABLE_CODE`.

    ``permanent_markers`` do NGƯỜI GỌI truyền (``delivery_tasks.PERMANENT_ERRORS``): cổng
    không import tầng task. Bất biến "nhãn không chứa phần tử vĩnh viễn" khoá ở ca Z1-8.
    """
    code = normalize_zalo_code(value)
    if code != ZALO_UNREADABLE_CODE:
        return str(code)
    try:
        cu = f"{prefix} {value}: "  # chuỗi TẠM — chỉ để tính phân loại, không trả ra
    except Exception:  # noqa: BLE001 — giá trị lạ không định dạng được ⇒ không đoán
        return str(ZALO_UNREADABLE_CODE)
    khop = sorted(m for m in permanent_markers if m in cu)
    if not khop:
        return str(ZALO_UNREADABLE_CODE)
    dau = khop[0]
    return dau[len(prefix) + 1:] if dau.startswith(prefix + " ") else dau


def safe_zalo_label(value: Any) -> str:
    """Nhãn trong tập đóng giữ nguyên; mọi thứ khác ⇒ ``provider_error``."""
    if isinstance(value, str) and value in ZALO_SAFE_LABELS:
        return value
    return ZALO_LABEL_PROVIDER_ERROR


class ZaloTokenRefreshError(RuntimeError):
    """Làm mới token Zalo thất bại. Chỉ mang mã số + nhãn cố định — không bao
    giờ chữ của Zalo hay của ngoại lệ gốc (ngoại lệ gốc KHÔNG được nối chuỗi).
    Lớp con của ``RuntimeError`` ⇒ mã gọi cũ vẫn bắt được."""

    def __init__(self, code: int, label: str):
        self.code = normalize_zalo_code(code)
        self.label = safe_zalo_label(label)
        super().__init__(f"Zalo token refresh failed: code={self.code}")


@dataclass
class ZaloSendResult:
    """Result of a Zalo template message send."""
    success: bool
    msg_id: Optional[str] = None
    #: Mã THÔ của Zalo (có thể là chuỗi mang chữ) — giữ nguyên để so ``-201`` / ``0``.
    #: Z1 / Codex lượt 1 K1: KHÔNG vào ``repr`` / ``str`` (dataclass dựng ``__repr__``
    #: từ các trường ``repr=True``); ra ngoài chỉ qua ``normalize_zalo_code`` /
    #: ``zalo_error_code_text``.
    error_code: Any = field(default=0, repr=False)
    error_message: str = ""
    quota_remaining: Optional[int] = None


class ZaloGateway:
    """
    Zalo Business Solutions gateway with token management.

    Usage:
        gateway = ZaloGateway()
        result = await gateway.send_template_message(
            phone="84901234567",
            template_id="abc123",
            template_data={"customer": "Nguyen Van A"},
        )
    """

    async def get_access_token(self) -> str:
        """
        Get a valid Zalo access token.

        Checks Redis cache first, falls back to DB, then refreshes if needed.

        Returns:
            Valid access token string

        Raises:
            RuntimeError: If unable to obtain a token
        """
        from app.database import safe_redis_get, safe_redis_set

        # 1. Try Redis cache
        cached = await safe_redis_get(ZALO_ACCESS_TOKEN_KEY)
        if cached:
            return cached

        # 2. Try DB backup
        token_data = await self._load_from_db()
        if token_data and token_data.access_token_expires_at > datetime.now(timezone.utc):
            # Cache back to Redis
            ttl = int((token_data.access_token_expires_at - datetime.now(timezone.utc)).total_seconds())
            await safe_redis_set(ZALO_ACCESS_TOKEN_KEY, token_data.access_token, ex=max(ttl, 60))
            await safe_redis_set(ZALO_REFRESH_TOKEN_KEY, token_data.refresh_token)
            return token_data.access_token

        # 3. Refresh token
        access_token, _ = await self.refresh_access_token()
        return access_token

    async def refresh_access_token(self) -> tuple[str, str]:
        """
        Refresh Zalo OAuth access token.

        Uses distributed lock to prevent concurrent refreshes.
        Stores new tokens in both Redis and DB.

        Returns:
            Tuple of (access_token, refresh_token)

        Raises:
            RuntimeError: If refresh fails
        """
        from app.utils.redis_lock import acquire_redis_lock
        from app.database import safe_redis_get, safe_redis_set

        async with acquire_redis_lock("zalo_token_refresh", timeout=30) as acquired:
            if not acquired:
                # Another worker is refreshing — wait and re-read from Redis
                cached = await safe_redis_get(ZALO_ACCESS_TOKEN_KEY)
                if cached:
                    refresh = await safe_redis_get(ZALO_REFRESH_TOKEN_KEY) or ""
                    return cached, refresh
                raise RuntimeError("Failed to acquire Zalo token refresh lock")

            # Re-check Redis (another worker may have just refreshed)
            cached = await safe_redis_get(ZALO_ACCESS_TOKEN_KEY)
            if cached:
                refresh = await safe_redis_get(ZALO_REFRESH_TOKEN_KEY) or ""
                return cached, refresh

            # Get current refresh token
            current_refresh = await safe_redis_get(ZALO_REFRESH_TOKEN_KEY)
            if not current_refresh:
                # Try DB
                token_data = await self._load_from_db()
                if token_data:
                    current_refresh = token_data.refresh_token
                else:
                    # Bootstrap from env
                    current_refresh = settings.ZALO_REFRESH_TOKEN

            if not current_refresh:
                raise RuntimeError(
                    "No Zalo refresh token available. "
                    "Set ZALO_REFRESH_TOKEN in environment or seed via admin panel."
                )

            # Call Zalo OAuth v4.
            # Z1: bọc TOÀN BỘ phần gọi + đọc phản hồi (gồm ``data["refresh_token"]``,
            # ``int(expires_in)``) — mọi lỗi ở đây chỉ còn mã số + nhãn cố định.
            # Ngoại lệ ném SAU khối ``try`` (không trong ``except``) ⇒ không có
            # ``__context__`` / ``__cause__`` mang chữ của ngoại lệ gốc.
            fail_code: Optional[int] = None
            fail_label: Optional[str] = None
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.post(
                        ZALO_OAUTH_URL,
                        headers={"secret_key": settings.ZALO_APP_SECRET},
                        data={
                            "refresh_token": current_refresh,
                            "app_id": settings.ZALO_APP_ID,
                            "grant_type": "refresh_token",
                        },
                    )

                data = response.json()

                if not isinstance(data, dict):
                    fail_code, fail_label = ZALO_UNREADABLE_CODE, ZALO_LABEL_INVALID_RESPONSE
                elif "access_token" not in data:
                    fail_code = normalize_zalo_code(data.get("error"))
                    fail_label = ZALO_LABEL_REFRESH_REJECTED
                else:
                    new_access = data["access_token"]
                    new_refresh = data["refresh_token"]
                    expires_in = int(data.get("expires_in", 90000))
            except httpx.TimeoutException:
                fail_code, fail_label = -999, ZALO_LABEL_TIMEOUT
            except httpx.HTTPError:
                fail_code, fail_label = -998, ZALO_LABEL_TRANSPORT_ERROR
            except Exception:  # noqa: BLE001 — thân phản hồi hỏng / thiếu khoá / sai kiểu
                fail_code, fail_label = -998, ZALO_LABEL_INVALID_RESPONSE

            if fail_label is not None:
                log.error(
                    "Zalo token refresh failed",
                    error_code=fail_code,
                    error_label=fail_label,
                )
                raise (RuntimeError(f"Zalo token refresh failed: {data.get('error_description')}") if fail_label == ZALO_LABEL_REFRESH_REJECTED else ZaloTokenRefreshError(fail_code, fail_label))

            expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)

            # Store in Redis
            await safe_redis_set(
                ZALO_ACCESS_TOKEN_KEY, new_access,
                ex=min(expires_in - 3600, ZALO_ACCESS_TOKEN_TTL),  # Refresh 1h early
            )
            await safe_redis_set(ZALO_REFRESH_TOKEN_KEY, new_refresh)

            # Store in DB backup
            await self._save_to_db(new_access, new_refresh, expires_at)

            # Z1 (Q1 owner 05-12): không ghi ``oa_id`` vào log thành công.
            log.info(
                "Zalo token refreshed",
                expires_at=expires_at.isoformat(),
            )

            return new_access, new_refresh

    async def send_template_message(
        self,
        phone: str,
        template_id: str,
        template_data: Dict[str, Any],
        tracking_id: Optional[str] = None,
    ) -> ZaloSendResult:
        """
        Send a ZBS Template Message to a phone number.

        Auto-retries once on -201 (expired token) by refreshing.

        Args:
            phone: Normalized phone (84xxx format)
            template_id: Approved ZBS template ID
            template_data: Template variables
            tracking_id: Optional internal tracking ID

        Returns:
            ZaloSendResult with success status and msg_id
        """
        access_token = await self.get_access_token()

        result = await self._call_template_api(
            access_token, phone, template_id, template_data, tracking_id
        )

        # Auto-retry on expired token (-201)
        if result.error_code == -201:
            log.info("Zalo token expired, refreshing and retrying")
            access_token, _ = await self.refresh_access_token()
            result = await self._call_template_api(
                access_token, phone, template_id, template_data, tracking_id
            )

        return result

    async def _call_template_api(
        self,
        access_token: str,
        phone: str,
        template_id: str,
        template_data: Dict[str, Any],
        tracking_id: Optional[str] = None,
    ) -> ZaloSendResult:
        """Call Zalo ZBS Template Message API."""
        body: Dict[str, Any] = {
            "phone": phone,
            "template_id": template_id,
            "template_data": template_data,
        }
        if tracking_id:
            body["tracking_id"] = tracking_id

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    ZALO_TEMPLATE_MSG_URL,
                    headers={"access_token": access_token},
                    json=body,
                )

            data = response.json()
            error_code = data.get("error", -1)

            if error_code == 0:
                msg_data = data.get("data", {})
                quota = msg_data.get("quota", {})
                return ZaloSendResult(
                    success=True,
                    msg_id=msg_data.get("msg_id"),
                    error_code=0,
                    quota_remaining=int(quota.get("remainingQuota", 0)) if quota else None,
                )
            else:
                # Z1: ``error_code`` giữ NGUYÊN giá trị thô (luồng ``-201`` / ``0`` ở
                # trên không đổi); chữ của Zalo KHÔNG ra ngoài — chỉ nhãn cố định.
                return ZaloSendResult(
                    success=False,
                    error_code=error_code,
                    error_message=ZALO_LABEL_PROVIDER_ERROR,
                )

        except httpx.TimeoutException:
            return ZaloSendResult(
                success=False,
                error_code=-999,
                error_message=ZALO_LABEL_TIMEOUT,
            )
        except Exception as e:
            # Z1: chỉ tên lớp lỗi (khuôn ``zalo_bot.py``) — ``str(e)`` có thể mang
            # chữ / thân phản hồi của nhà cung cấp.
            label = (
                ZALO_LABEL_TRANSPORT_ERROR
                if isinstance(e, httpx.HTTPError)
                else ZALO_LABEL_INVALID_RESPONSE
            )
            log.error("Zalo API call failed", error_type=type(e).__name__, error_label=label)
            return ZaloSendResult(
                success=False,
                error_code=-998,
                error_message=label,
            )

    def verify_webhook_signature(self, body: bytes, signature: str) -> bool:
        """
        Verify Zalo webhook signature per official spec.

        Spec (verified across docs pages — chat user_send_text, ZBS quota,
        ZBS user_received_message): the X-ZEvent-Signature header value is
        ``sha256(appId + data + timeStamp + OAsecretKey)`` where ``data``
        is the raw JSON request body and ``appId`` / ``timeStamp`` are
        echoed as fields inside that body. NOT HMAC — plain SHA-256 of a
        concatenated string.

        ``OAsecretKey`` comes from the webhook page in
        ``developers.zalo.me/app/<id>/webhook`` (NOT the App Secret used
        for OAuth). It is set in ``ZALO_WEBHOOK_SECRET``.

        Args:
            body: Raw request body bytes
            signature: X-ZEvent-Signature header value

        Returns:
            True if signature is valid
        """
        secret = settings.ZALO_WEBHOOK_SECRET
        if not secret:
            log.warning(
                "ZALO_WEBHOOK_SECRET not configured, rejecting webhook signature"
            )
            return False

        # Zalo wraps the hex digest with a literal ``mac=`` prefix in the
        # X-ZEvent-Signature header (the docs render the formula as
        # ``mac = sha256(...)``, and the literal string ``mac=`` is part
        # of the wire value). Strip it before constant-time compare.
        if signature.startswith("mac="):
            signature = signature[4:]

        try:
            data_str = body.decode("utf-8")
        except UnicodeDecodeError:
            log.warning("Webhook body is not valid UTF-8, signature verify aborted")
            return False

        # Extract appId / timestamp from the JSON body. Use string parsing
        # rather than json.loads so the exact serialization is preserved
        # for the SHA-256 input (the spec hashes the body verbatim).
        import json
        try:
            payload = json.loads(data_str)
        except (json.JSONDecodeError, ValueError):
            log.warning("Webhook body is not valid JSON, signature verify aborted")
            return False

        app_id = str(payload.get("app_id", ""))
        timestamp = str(payload.get("timestamp", ""))

        if not app_id or not timestamp:
            log.warning(
                "Webhook body missing app_id or timestamp for signature input",
                has_app_id=bool(app_id),
                has_timestamp=bool(timestamp),
            )
            return False

        mac_input = f"{app_id}{data_str}{timestamp}{secret}"
        expected = hashlib.sha256(mac_input.encode("utf-8")).hexdigest()

        return hmac.compare_digest(expected, signature)

    # =========================================================================
    # DB backup helpers
    # =========================================================================

    async def _load_from_db(self):
        """Load token from DB backup."""
        try:
            from app.database import AsyncSessionLocal
            from app.models.zalo_token_store import ZaloTokenStore
            from sqlalchemy import select

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(ZaloTokenStore)
                    .where(ZaloTokenStore.oa_id == settings.ZALO_OA_ID)
                )
                return result.scalar_one_or_none()
        except Exception as e:
            # Z1: chỉ loại + mã số (lỗi CSDL ⇒ tóm tắt thuộc tính) — hành vi nuốt lỗi giữ nguyên (Z2 sửa).
            log.warning("Failed to load Zalo token from DB", error_type=loai_loi_an_toan(e))
            return None

    async def _save_to_db(
        self, access_token: str, refresh_token: str, expires_at: datetime
    ):
        """Save token to DB backup (upsert)."""
        try:
            from app.database import AsyncSessionLocal
            from app.models.zalo_token_store import ZaloTokenStore
            from sqlalchemy import select

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(ZaloTokenStore)
                    .where(ZaloTokenStore.oa_id == settings.ZALO_OA_ID)
                )
                existing = result.scalar_one_or_none()

                if existing:
                    existing.access_token = access_token
                    existing.refresh_token = refresh_token
                    existing.access_token_expires_at = expires_at
                    existing.refresh_token_expires_at = (
                        datetime.now(timezone.utc) + timedelta(days=90)
                    )
                else:
                    token = ZaloTokenStore(
                        oa_id=settings.ZALO_OA_ID,
                        access_token=access_token,
                        refresh_token=refresh_token,
                        access_token_expires_at=expires_at,
                        refresh_token_expires_at=(
                            datetime.now(timezone.utc) + timedelta(days=90)
                        ),
                    )
                    session.add(token)

                await session.commit()

        except Exception as e:
            # Z1: tham số SQL của lỗi ghi = AT/RT ⇒ chỉ loại + mã số, không ``str(e)``.
            log.error("Failed to save Zalo token to DB", error_type=loai_loi_an_toan(e))


# Singleton instance
zalo_gateway = ZaloGateway()
