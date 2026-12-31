# app/database.py
import re
from contextlib import asynccontextmanager
from datetime import timedelta
from enum import Enum

import redis.asyncio as redis
import structlog
from typing import NamedTuple
from aiobreaker import CircuitBreaker, CircuitBreakerError
from redis.exceptions import (
    AuthenticationError,
    ConnectionError,
    OutOfMemoryError,
    ReadOnlyError,
    ResponseError,
    TimeoutError,
)
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from .config import settings
from .core.log_redaction import loai_loi_an_toan

# R111 + gói P1 / AC-1: tên hai khoá token Zalo OA lấy từ mô-đun TRUNG LẬP ``core/redis_keys.py`` — MỘT nguồn, cùng nguồn với nơi
# ghi (``gateways/zalo.py`` cũng import từ đó). Tầng hạ tầng này KHÔNG import ``app.gateways`` (trước đây import
# ``.gateways.zalo`` ⇒ mọi tiến trình phải nạp thêm VNPay / MoMo / httpx; Codex K6 "tách lớp"). Khoá tĩnh: ``test_ac1_*``.
from .core.redis_keys import ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY

log = structlog.get_logger(__name__)

# === CẤU HÌNH ENGINE CSDL ===
# Different configuration for SQLite (testing) vs PostgreSQL (production)
if "sqlite" in settings.DATABASE_URL:
    # SQLite configuration (for testing)
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=False,
        connect_args={"check_same_thread": False},
    )
else:
    # PostgreSQL configuration (for production)
    engine = create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=3600,
        # Engine DÙNG CHUNG cho web workers + celery-worker + celery-beat (mỗi
        # process 1 pool riêng). Cũ 20+40=60/process × ~4 process → burst tối đa
        # ~240 » Postgres max_connections=100 → nguy cơ "too many connections".
        # Giảm về 10+10=20/process → worst-case 4 process ≈ 80 < 100 (chừa ~20
        # cho psql admin / alembic lúc deploy). ⚠️ Nếu nâng GUNICORN_WORKERS (>2)
        # hoặc celery concurrency, phải tính lại hoặc nâng PG max_connections.
        pool_size=10,
        max_overflow=10,
        echo=False,
        connect_args={
            # ✅ Sét timeout ở mức độ command (phía client driver - asyncpg)
            "command_timeout": 30,  # 30 giây
            "server_settings": {
                "application_name": "qlts_backend_api",
                # ✅ Sét timeout ở mức độ CSDL (PostgreSQL)
                "statement_timeout": "30000",  # 30000ms = 30 giây
            },
        },
    )

AsyncSessionLocal = sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# === KHỞI TẠO REDIS CLIENT GỐC ===
redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)


async def get_redis():
    """Return the shared Redis client for direct operations.

    Use safe_redis_* for simple get/set with circuit breaker protection.
    Use get_redis() when you need SET NX, pipelines, or other advanced
    operations not covered by safe_redis_* wrappers.
    """
    return redis_client


# =============================================================================
# HỌ KHOÁ BẢO MẬT — MỘT NGUỒN (gói D, R110 / Q-D18; kế hoạch bản 3.1 §4 D4 "Nhóm A" + K4 Zalo)
# =============================================================================
# Khoá Redis là BẰNG CHỨNG thu hồi / một lần / bí mật đang sống. Công cụ quản trị bộ nhớ tạm
# (``routers/admin/cache.py``) KHÔNG được đọc, liệt kê hay xoá chúng: đọc ``mfa_setup:{id}`` = lấy bí mật
# TOTP đang thiết lập; đọc ``zalo_bot:link:user:{uid}`` = lấy mã liên kết Zalo đang sống của người khác;
# xoá ``blacklist:`` / ``user_blacklist:`` / ``reset_gen:`` = hồi sinh phiên / link đã thu hồi.
#
# Đặt ở ĐÂY (cạnh ``redis_client`` và các hàm bọc), không ở router hay ``core/constants``: lượt D4b sẽ
# định tuyến các họ này sang Redis bảo mật bằng MỘT bảng tiền tố ở ``database.py`` (kế hoạch §4 D4b) —
# bảng ấy dùng LẠI chính hằng này, không lập bản thứ hai (CLAUDE.md §7).
#
# Khớp theo TIỀN TỐ ĐẦY ĐỦ (có dấu ``:``), không theo chuỗi con: ``notsession:x`` / ``sessionx:1`` KHÔNG
# phải khoá bảo mật. ``zalo_bot:link:`` phủ MỌI họ con (con trỏ ``zalo_bot:link:user:{uid}`` và mã
# ``zalo_bot:link:{MÃ}``); các họ ``zalo_bot:`` khác (đếm hạn mức) KHÔNG thuộc bảng này.
#
# Lượt D4b-1 (R132 điều kiện 1 + R133-2): ``pending_login_notif:`` RỜI bảng này — đường ghi duy nhất
# (``login_history_service.record_login``) đã bị BỎ vì KHÔNG nơi nào đọc khoá ấy (bộ xử lý socket đọc nó đã gỡ từ R1+R2).
# Khoá CŨ còn trên production (TTL 60 s, nhưng LPUSH rồi EXPIRE là hai lệnh tách ⇒ có thể còn khoá KHÔNG hạn) vẫn bị công cụ
# quản trị chặn qua ``ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES`` (R113-a) — xem ``is_admin_cache_protected_key`` bên dưới.
#
# CỐ Ý KHÔNG chặn ``mlt:`` / ``cft:`` (R118, owner 03-12): hai họ ``mlt:{băm token}`` / ``cft:{băm token}``
# (``services/magic_link_rate_limit.py``) là BỘ ĐẾM số lượt dò mã magic-link — xoá = đặt lại lượt dò. Quyết định của owner:
# cho công cụ quản trị xoá được chúng, như ``login_attempts:`` / ``account_lockout:`` (đường gỡ chặn bằng tay), vì tên khoá chỉ là
# băm 16 ký tự và giá trị chỉ là số đếm. Ai thêm ``mlt:`` / ``cft:`` vào bảng này sẽ làm ĐỎ
# ``test_r118_*`` trong ``tests/security/test_admin_cache_security_keys.py`` — dừng lại và HỎI OWNER trước khi đổi.
# Thêm họ mới ⇒ sửa hằng này VÀ bảng khoá trong ``tests/security/test_admin_cache_security_keys.py``.
SECURITY_KEY_PREFIXES: tuple[str, ...] = (
    "session:",
    "blacklist:",
    "user_blacklist:",
    "reset_gen:",
    "mfa_used:",
    "totp_used:",
    "mfa_setup:",
    "mfa_attempts:",
    "refresh_fail:",
    "zalo_bot:link:",
)

# KHOÁ CHÍNH XÁC (R111): bí mật HỆ THỐNG — token OA Zalo của trường (nơi ghi ``gateways/zalo.py``, TÊN khoá ở
# ``core/redis_keys.py``; ``refresh_token`` không hạn, xoá nhầm là hỏng gửi tin). Khớp ĐÚNG TỪNG KHOÁ, KHÔNG phải tiền tố:
# họ ``zalo:`` (nếu sau này có khoá ``zalo:<khác>``) vẫn là cache thường, ``zalo:access_token_x`` / ``zalo:access_token:1``
# cũng KHÔNG bị chặn. Cùng MỘT hàm ``is_security_key`` xét cả hai bảng — nơi gọi không phải biết khoá nào khớp kiểu nào.
# Thêm khoá ⇒ sửa hằng này VÀ bảng độc lập trong tệp test.
SECURITY_EXACT_KEYS: frozenset[str] = frozenset({ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY})


def is_security_key(key) -> bool:
    """``True`` khi ``key`` là khoá bảo mật: thuộc một họ ``SECURITY_KEY_PREFIXES`` (khớp TIỀN TỐ, không chuỗi con)
    HOẶC trùng ĐÚNG một khoá của ``SECURITY_EXACT_KEYS`` (token Zalo OA).

    ``bytes`` được giải mã (thay ký tự hỏng — các tiền tố đều ASCII nên phần đầu vẫn so đúng). Kiểu khác ``str`` /
    ``bytes`` ⇒ ``True`` (fail-closed: không nhận ra thì coi là bảo mật, công cụ quản trị bỏ qua thay vì lộ).
    """
    if isinstance(key, bytes):
        key = key.decode("utf-8", errors="replace")
    if not isinstance(key, str):
        return True
    return key.startswith(SECURITY_KEY_PREFIXES) or key in SECURITY_EXACT_KEYS


# HỌ KHOÁ CŨ mà công cụ quản trị bộ nhớ tạm VẪN chặn dù đã rời ``SECURITY_KEY_PREFIXES`` (R113-a + R133-2, lượt D4b-1).
# KHÔNG dùng để định tuyến: không còn ai ghi họ này, nên không có gì để chuyển sang Redis bảo mật. Chỉ để khoá cũ còn sót trên
# production (có thể không hạn — xem chú thích trên) không bị đọc (lộ IP / thành phố / jti) hay liệt kê qua công cụ quản trị.
# Gỡ khỏi đây CHỈ khi một phiếu đo production chứng minh 0 khoá ``pending_login_notif:*`` còn lại (GO riêng).
ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES: tuple[str, ...] = ("pending_login_notif:",)


def is_admin_cache_protected_key(key) -> bool:
    """``True`` khi công cụ quản trị bộ nhớ tạm KHÔNG được đọc / liệt kê / xoá ``key``: khoá bảo mật (``is_security_key``,
    kể cả kiểu lạ ⇒ fail-closed) HOẶC khoá thuộc họ cũ ``ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES``."""
    if is_security_key(key):
        return True
    if isinstance(key, bytes):
        key = key.decode("utf-8", errors="replace")
    return key.startswith(ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES)


# ===============================================================
# === 🔧 CIRCUIT BREAKER PATTERN VỚI AIOBREAKER (SỬA LẠI) 🔧 ===
# ===============================================================

# Khởi tạo breaker
# ===============================================================
# === 🔧 CIRCUIT BREAKER PATTERN (ĐÃ SỬA safe_redis_pipeline) ===
# ===============================================================

redis_breaker = CircuitBreaker(fail_max=5, timeout_duration=timedelta(seconds=60))

REDIS_BREAKER_EXCEPTIONS = (ConnectionError, TimeoutError)


# =============================================================================
# REDIS BẢO MẬT — ĐỊNH TUYẾN THEO HỌ KHOÁ (gói D lượt D4b-1; kế hoạch D4b §4, R132)
# =============================================================================
# Họ khoá bảo mật (``is_security_key`` — MỘT nguồn, không lập bảng thứ hai, CLAUDE.md §7) đi sang một Redis RIÊNG
# (``SECURITY_REDIS_URL``) để cache / hàng đợi Celery / bộ đếm do người lạ tạo không đẩy được chúng ra (lượt D4c dựng
# Redis ấy với ``noeviction``). Mọi hàm bọc trong tệp này chọn client + cầu dao theo KHOÁ qua ``_route``; module này
# dùng chung cho backend + worker + beat (P4) nên định tuyến nằm ở ĐÂY, không ở nơi gọi.
#
# GIAI ĐOẠN NO-OP (lượt này): thiếu ``SECURITY_REDIS_URL`` ⇒ ``config`` đặt nó BẰNG ``REDIS_URL`` ⇒ ``security_redis_client``
# là ``None`` ⇒ ``_client_and_breaker`` trả ĐÚNG ``redis_client`` + ``redis_breaker`` (đọc biến toàn cục LÚC GỌI) cho mọi
# khoá ⇒ hành vi production không đổi (D4B-9). Tách thật chỉ khi hai URL khác nhau.
#
# Cầu dao bảo mật RIÊNG (kế hoạch 3.1 ``:762``; R132 Q2): bỏ qua ĐÚNG ``OutOfMemoryError`` — Redis bảo mật đầy thì lệnh GHI
# bị từ chối (503 ở nơi gọi) nhưng cầu dao KHÔNG mở, nên việc ĐỌC (người đang đăng nhập duyệt trang) vẫn chạy thay vì bị
# chặn 60 s sau 5 lần ghi lỗi. Lưu ý thư viện (aiobreaker 1.2.0, ``state._handle_error``): lỗi được bỏ qua tính như MỘT
# LẦN THÀNH CÔNG (đặt lại bộ đếm lỗi). Mọi lỗi khác (mất kết nối, hết giờ…) giữ nguyên. Cầu dao cache KHÔNG đổi.


class RedisTarget(Enum):
    """Đích Redis của MỘT khoá: ``SECURITY`` = họ khoá bảo mật (``is_security_key``); ``CACHE`` = mọi khoá còn lại."""

    CACHE = "cache"
    SECURITY = "security"


def _new_security_redis_breaker() -> CircuitBreaker:
    return CircuitBreaker(fail_max=5, timeout_duration=timedelta(seconds=60), exclude=[OutOfMemoryError])


security_redis_breaker = _new_security_redis_breaker()

# ``None`` = CHƯA TÁCH (hai URL trùng nhau). Không bao giờ in / log URL (mang mật khẩu).
security_redis_client = (
    redis.from_url(settings.SECURITY_REDIS_URL, decode_responses=True)
    if settings.SECURITY_REDIS_URL != settings.REDIS_URL
    else None
)


def is_security_redis_separate() -> bool:
    """``True`` khi họ khoá bảo mật đang đi sang một Redis RIÊNG (``SECURITY_REDIS_URL`` khác ``REDIS_URL``)."""
    return security_redis_client is not None


def redis_target_for_key(key) -> RedisTarget:
    """Đích của ``key`` — quyết định DUY NHẤT của định tuyến, dựa đúng ``is_security_key`` (kiểu lạ ⇒ ``SECURITY``)."""
    return RedisTarget.SECURITY if is_security_key(key) else RedisTarget.CACHE


def _client_and_breaker(target: RedisTarget):
    """(client, cầu dao) của một đích. Đọc biến toàn cục LÚC GỌI (test thay ``redis_client`` / ``redis_breaker`` vẫn hiệu lực)."""
    if not isinstance(target, RedisTarget):
        raise TypeError("đích Redis phải là RedisTarget")
    if target is RedisTarget.SECURITY and security_redis_client is not None:
        return security_redis_client, security_redis_breaker
    return redis_client, redis_breaker


def client_for_key(key):
    """Client Redis mà ``key`` đi tới (một nguồn: ``redis_target_for_key``)."""
    return _client_and_breaker(redis_target_for_key(key))[0]


def _route(*keys):
    """(client, cầu dao) chung cho MỌI khoá của MỘT lời gọi (một lệnh / một script).

    Các khoá thuộc HAI đích ⇒ ``ValueError`` — lỗi LẬP TRÌNH, không phải "Redis không trả lời" (không 503): một script chạy
    trên MỘT máy Redis, nên trộn họ bảo mật với họ cache sẽ hỏng ngay khi tách. Xét theo ĐÍCH chứ không theo client ⇒ lỗi
    lộ ra cả ở giai đoạn no-op (hai đích còn cùng một client).
    """
    if not keys:
        raise ValueError("lời gọi Redis không có khoá để định tuyến")
    dich = {redis_target_for_key(k) for k in keys}
    if len(dich) != 1:
        raise ValueError("một lời gọi Redis trộn khoá của hai đích (bảo mật / cache) — lỗi lập trình (D4b)")
    return _client_and_breaker(dich.pop())


# =============================================================================
# NHÃN KHOÁ CHO LOG — gói D lượt D5 (B-D5f, kế hoạch bản 3.1 + Codex K4)
# =============================================================================
# Log lỗi của MỌI hàm bọc Redis trong tệp này KHÔNG chép tên khoá: khoá mang email
# (``rate_limit:forgot_pw:{email}``), mã liên kết Zalo đang sống (``zalo_bot:link:{MÃ}``),
# jti (``session:{jti}``, ``blacklist:{jti}``), tên đăng nhập (``login_attempts:{u}``,
# ``mfa_attempts:{u}``) — và nhánh log là nhánh chạy KHI REDIS SỰ CỐ, tức đúng lúc dễ xảy ra
# nhất. Cũng không ``exc_info`` / ``str(exc)``: chữ lỗi redis-py mang địa chỉ máy chủ, và chữ
# lỗi PIPELINE chép cả lệnh (gồm khoá). Lớp lỗi ghi bằng ``loai_loi_an_toan`` (quy ước R46,
# một nguồn với phần còn lại của dự án).
#
# MỘT quy ước cho cả tệp (giao việc D5): trường log ``key_label``. Helper nghiêm (D1) nhận
# nhãn do NƠI GỌI đặt (``"auth.session"``…); hàm bọc lỏng chỉ có khoá thô nên nhãn được SUY
# từ khoá bằng ``_redis_key_label`` — đoạn trước dấu ``:`` đầu, chỉ ``[A-Za-z_]``, tối đa 32 ký
# tự. KHÔNG dấu vân tay (bỏ ``key_fp`` theo [3.1]): SHA-256 không khoá của một mã Zalo 36^6 hay
# một email có sẵn trong danh sách dò ngược được. Nối các dòng log của cùng một khoá ⇒ HMAC có
# khoá bí mật — NỢ, không làm ở D5. Gộp họ (``zalo_bot:*`` 5 họ thành ``zalo_bot``) — NỢ D4b
# (bảng tiền tố, khớp dài nhất).
_NHAN_KHOA_KHAC = "<khac>"
_HO_KHOA_RE = re.compile(r"[A-Za-z_]+")


def _redis_key_label(key) -> str:
    """Nhãn AN TOÀN để log cho một khoá Redis thô: họ khoá (đoạn trước ``:`` đầu), không bao giờ phần định danh.

    Khoá không có ``:``, họ rỗng hoặc có ký tự ngoài ``[A-Za-z_]`` (chữ số, ``@``, ``.``…) ⇒ ``"<khac>"`` — không
    đoán, không chép.
    """
    if not isinstance(key, str) or ":" not in key:
        return _NHAN_KHOA_KHAC
    ho = key.split(":", 1)[0]
    if not _HO_KHOA_RE.fullmatch(ho):
        return _NHAN_KHOA_KHAC
    return ho[:32]


async def _call_routed(key, command: str, *args, **kwargs):
    """Chạy lệnh ``command`` trên client của ``key``, qua cầu dao của CHÍNH đích ấy (D4b-1). Không bắt gì: hợp đồng lỗi
    giữ nguyên ở từng hàm bọc."""
    client, breaker = _route(key)
    return await breaker.call_async(getattr(client, command), *args, **kwargs)


async def safe_redis_ping():
    """Ping Redis (an toàn qua circuit breaker).

    J1 (R100, gói D D5): ``AuthenticationError`` (sai / thiếu mật khẩu Redis — ``WRONGPASS``, ``NOAUTH``) là con của
    ``redis.exceptions.ConnectionError`` nên vẫn trả ``False`` như mất kết nối (đường request KHÔNG đổi: 503), nhưng
    log gọi ĐÚNG TÊN ở mức CRITICAL — "Redis từ chối xác thực". Cả ``/health/detailed`` lẫn kiểm Redis lúc khởi động
    (``app/main.py``) đi qua hàm này ⇒ MỘT chỗ gọi tên.
    """
    try:
        return await redis_breaker.call_async(redis_client.ping)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        if isinstance(exc, AuthenticationError):
            log.critical("Redis từ chối xác thực", error_type=loai_loi_an_toan(exc))
        else:
            log.error("Redis ping failed", error_type=loai_loi_an_toan(exc))
        return False


#: Chính sách bộ nhớ DUY NHẤT chấp nhận cho Redis bảo mật (bất biến D4: khoá bảo mật không bao giờ bị đẩy).
SECURITY_REDIS_REQUIRED_POLICY = "noeviction"


async def check_security_redis() -> bool:
    """Kiểm Redis bảo mật — cho ``/health/detailed`` và lúc khởi động (D4b-1, kế hoạch §4 mục 4).

    * CHƯA TÁCH (``SECURITY_REDIS_URL`` trùng ``REDIS_URL``): log INFO "chưa tách", trả ``True`` — Redis chung đã được
      ``safe_redis_ping`` kiểm; không báo động giả suốt giai đoạn no-op.
    * ĐÃ TÁCH: PING + ``INFO memory`` qua cầu dao bảo mật. Không trả lời / từ chối ⇒ log ERROR, trả ``False``.
      ``maxmemory_policy`` khác ``noeviction`` (đọc từ ``INFO memory`` — không cần ``CONFIG GET``) ⇒ log CRITICAL nhưng vẫn
      trả ``True``: Redis vẫn phục vụ, phản hồi công khai không đổi (R102); cảnh báo là việc của log / giám sát.
    """
    client = security_redis_client
    if client is None:
        log.info("Redis bảo mật chưa tách (SECURITY_REDIS_URL trùng REDIS_URL) — khoá bảo mật đang ở Redis chung")
        return True
    try:
        pong = await security_redis_breaker.call_async(client.ping)
        info = await security_redis_breaker.call_async(client.info, "memory")
    except (*REDIS_BREAKER_EXCEPTIONS, CircuitBreakerError, ResponseError) as exc:
        if isinstance(exc, AuthenticationError):
            log.critical("Redis bảo mật từ chối xác thực", error_type=loai_loi_an_toan(exc))
        else:
            log.error("Redis bảo mật không trả lời", error_type=loai_loi_an_toan(exc))
        return False
    if pong is not True:
        log.error("Redis bảo mật trả PING lạ", ket_qua_kieu=type(pong).__name__)
        return False
    chinh_sach = info.get("maxmemory_policy") if isinstance(info, dict) else None
    if chinh_sach != SECURITY_REDIS_REQUIRED_POLICY:
        # Giá trị là TÊN chính sách do Redis trả (không bí mật); cắt ngắn phòng giá trị lạ.
        log.critical(
            "Redis bảo mật KHÔNG ở chế độ noeviction — khoá bảo mật có thể bị đẩy",
            maxmemory_policy=str(chinh_sach)[:32],
        )
    return True


async def safe_redis_get(key: str):
    """Lấy key từ Redis (an toàn qua circuit breaker)."""
    try:
        return await _call_routed(key, "get", key)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis GET failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return None


async def safe_redis_exists(key: str) -> bool:
    """Kiểm tra key tồn tại (an toàn qua circuit breaker)."""
    try:
        result = await _call_routed(key, "exists", key)
        return bool(result)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis EXISTS failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return False


async def safe_redis_set(key: str, value: str, ex: int = None, nx: bool = False):
    """Set key trong Redis (an toàn qua circuit breaker).

    Args:
        nx: If True, use SET NX (only set if key doesn't exist).
            Returns True if key was set, False if already exists.
    """
    try:
        kwargs = {}
        if ex is not None:
            kwargs["ex"] = ex
        if nx:
            kwargs["nx"] = True
        return await _call_routed(key, "set", key, value, **kwargs)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis SET failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        raise


async def safe_redis_delete(key: str):
    """Xóa key khỏi Redis (an toàn qua circuit breaker)."""
    try:
        return await _call_routed(key, "delete", key)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis DELETE failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return 0


async def safe_redis_getdel(key: str):
    """Atomic GET + DELETE (Redis 6.2+ ``GETDEL``).

    Returns the previous value or ``None`` if the key did not exist or the
    breaker tripped. Used by Zalo Bot link flow to consume one-shot link
    codes without a TOCTOU window between read and delete.
    """
    try:
        return await _call_routed(key, "getdel", key)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis GETDEL failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return None


# ✅ PHASE 1.2.1: Redis List operations for notification inbox caching
async def safe_redis_lpush(key: str, *values):
    """
    LPUSH values to Redis list (safe with circuit breaker).

    Used for notification inbox cache: adds new notifications to the front of the list.
    """
    try:
        return await _call_routed(key, "lpush", key, *values)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis LPUSH failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return 0


async def safe_redis_ltrim(key: str, start: int, end: int):
    """
    LTRIM Redis list to keep only specified range (safe with circuit breaker).

    Used to maintain max 100 notifications in inbox cache.
    Example: LTRIM user_inbox:123 0 99 → keeps first 100 items
    """
    try:
        return await _call_routed(key, "ltrim", key, start, end)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis LTRIM failed",
            key_label=_redis_key_label(key), start=start, end=end, error_type=loai_loi_an_toan(exc),
        )
        return False


async def safe_redis_lrange(key: str, start: int, end: int):
    """
    LRANGE to get items from Redis list (safe with circuit breaker).

    Used to fetch notification IDs from inbox cache.
    Example: LRANGE user_inbox:123 0 49 → gets first 50 items

    Returns:
        List of items, or empty list if key doesn't exist or error occurs
    """
    try:
        result = await _call_routed(key, "lrange", key, start, end)
        return result if result else []
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis LRANGE failed",
            key_label=_redis_key_label(key), start=start, end=end, error_type=loai_loi_an_toan(exc),
        )
        return []


async def safe_redis_ttl(key: str) -> int:
    """
    Get remaining TTL (time-to-live) of a key in seconds.

    Returns:
        Positive int: seconds remaining
        -1: key exists but has no expiry
        -2: key does not exist
    """
    try:
        return await _call_routed(key, "ttl", key)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis TTL failed", key_label=_redis_key_label(key), error_type=loai_loi_an_toan(exc))
        return -2


async def safe_redis_expire(key: str, seconds: int):
    """
    Set expiration time for a key (safe with circuit breaker).

    Used to set TTL for inbox cache (7 days = 604800 seconds).
    """
    try:
        return await _call_routed(key, "expire", key, seconds)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis EXPIRE failed",
            key_label=_redis_key_label(key), seconds=seconds, error_type=loai_loi_an_toan(exc),
        )
        return False


# =============================================================================
# STRICT READS — "absent" and "unavailable" must not be the same answer
# =============================================================================
# ``safe_redis_get``/``safe_redis_exists``/``safe_redis_ttl`` answer a Redis
# outage (ConnectionError/TimeoutError) with the same value as "key absent"
# (``None``/``False``/``-2``), while an OPEN breaker raises
# ``CircuitBreakerError`` straight through them. A security check that reads
# them therefore takes one decision for an outage while the breaker is CLOSED
# and the opposite decision once it is OPEN.
#
# The helpers below return the value ONLY when Redis answered, and raise
# ``RedisUnavailableError`` for all three outage signals, so the caller's own
# "cannot verify" branch runs in both states. Gói D D5: an operational refusal
# (OOM / READONLY / MISCONF / BUSY — ``is_redis_operational_refusal``) takes the
# same branch; any OTHER ``ResponseError`` (a wrong command) propagates as is. They do NOT decide fail-open vs
# fail-closed: that stays with each caller, next to the contract it states.
#
# ``safe_redis_*`` are unchanged (100+ call sites; changing their contract is
# out of scope), and so is ``REDIS_BREAKER_EXCEPTIONS`` — adding
# ``CircuitBreakerError`` there would make ``safe_redis_exists`` return False
# on an OPEN breaker (see test_resilience.py).
#
# The error path logs a caller-supplied LABEL and the exception class name
# only: never the key (``session:{jti}`` names a live session) and never the
# exception message (a redis-py ConnectionError carries the endpoint).

REDIS_UNAVAILABLE_EXCEPTIONS = (*REDIS_BREAKER_EXCEPTIONS, CircuitBreakerError)


class RedisUnavailableError(Exception):
    """Redis did not answer (connection/timeout error, breaker OPEN) — or, since gói D D5, Redis ANSWERED but refused
    for an operational reason (``is_redis_operational_refusal``)."""


# =============================================================================
# TỪ CHỐI VẬN HÀNH (gói D lượt D5 — J2, J3, J4; R98) — MỘT nguồn
# =============================================================================
# Redis TRẢ LỜI nhưng TỪ CHỐI vì lý do vận hành, không phải vì lệnh sai:
#   * ``-OOM``      (``maxmemory``)        → redis-py 6.4.0 có lớp riêng ``OutOfMemoryError`` (mã bị cắt khỏi chữ);
#   * ``-READONLY`` (bản sao / failover)   → lớp riêng ``ReadOnlyError``;
#   * ``-MISCONF``  (không ghi được đĩa)   → KHÔNG có lớp: ``ResponseError`` TRƠN, mã đứng đầu chữ;
#   * ``-BUSY``     (script Lua chạy quá lâu) → như MISCONF (R98: owner chốt là gián đoạn tạm thời).
# Hai mã sau so NGUYÊN TỪ đầu tiên của ``args[0]`` (đúng nhát cắt của ``BaseParser.parse_error``) trên ``ResponseError``
# ĐÚNG LỚP ấy — không ``in``, không ``startswith``: ``ERR … MISCONF …`` (chỉ trích), ``MISCONFX``, ``BUSYKEY``,
# ``BUSYGROUP``, ``misconf`` là lỗi LỆNH và phải nổi lên (500). Đã đo trên mã redis-py 6.4.0
# (``redis/_parsers/base.py`` ``EXCEPTION_CLASSES``): ``BUSY`` / ``MISCONF`` không có trong bảng.
#
# Pipeline (J4): chữ dạng "Command # N (<lệnh>) of pipeline caused error: <chữ máy chủ>" ⇒ bóc theo lần xuất hiện CUỐI
# của dấu nối (khoá do người dùng đặt có thể chứa đúng chuỗi ấy). ⚠️ GIỚI HẠN ĐÃ ĐO: redis-py 6.4.0 (async,
# ``Pipeline.annotate_exception``) viết vế sau KHÔNG có tiền tố ``f`` ⇒ chữ máy chủ bị THAY bằng nguyên văn
# ``{exception.args}`` ⇒ MISCONF / BUSY ra từ pipeline KHÔNG nhận ra được trên bản này (OOM / READONLY vẫn nhận theo LỚP).
# Bóc tiền tố vẫn giữ để đúng khi thư viện sửa; ca ``test_d5_5d…`` ghim giới hạn này. Mọi pipeline trên đường HTTP hôm
# nay tự bắt ``except Exception`` ⇒ không lọt ra handler.
#
# Vị từ CHỈ đọc lớp + từ đầu và trả ``bool``; không log, không trả chữ (đứng trong ``_S6_HAM_BOC`` của
# ``tests/unit/test_che_log_pii.py``).
_REDIS_REFUSAL_CODES = frozenset({"MISCONF", "BUSY"})
_PIPELINE_ERROR_PREFIX = "Command # "
_PIPELINE_ERROR_SEPARATOR = " of pipeline caused error: "


def is_redis_operational_refusal(exc: BaseException) -> bool:
    """``True`` khi ``exc`` là Redis TỪ CHỐI vì lý do vận hành (OOM / READONLY / MISCONF / BUSY) — xem chú thích trên."""
    if isinstance(exc, (OutOfMemoryError, ReadOnlyError)):
        return True
    if type(exc) is not ResponseError:
        return False
    message = exc.args[0] if exc.args else None
    if not isinstance(message, str):
        return False
    if message.startswith(_PIPELINE_ERROR_PREFIX):
        cut = message.rfind(_PIPELINE_ERROR_SEPARATOR)
        if cut < 0:
            return False
        message = message[cut + len(_PIPELINE_ERROR_SEPARATOR):]
    return message.split(" ")[0] in _REDIS_REFUSAL_CODES


async def _call_or_raise_unavailable(key_label: str, route_keys: tuple, command: str, *args, **kwargs):
    # D4b-1: client + cầu dao chọn theo MỌI khoá của lời gọi (``route_keys``); trộn hai đích ⇒ ``ValueError`` (lỗi lập
    # trình) TRƯỚC khi chạm Redis — không đi vào nhánh "không trả lời" bên dưới.
    client, breaker = _route(*route_keys)
    try:
        return await breaker.call_async(getattr(client, command), *args, **kwargs)
    except REDIS_UNAVAILABLE_EXCEPTIONS as exc:
        error_type = loai_loi_an_toan(exc)
        log.error("Redis unavailable", key_label=key_label, error_type=error_type)
        raise RedisUnavailableError(f"{key_label}: {error_type}") from None
    except ResponseError as exc:
        # D5 (B-D5c): Redis từ chối vì lý do vận hành ⇒ cùng nhánh "không kiểm được" của từng nơi gọi (503 / R93 /
        # R94 / R86 / R87 theo hợp đồng của nơi ấy). Lỗi LỆNH thật (WRONGTYPE, NOSCRIPT…) nổi lên NGUYÊN — 500.
        if not is_redis_operational_refusal(exc):
            raise
        error_type = loai_loi_an_toan(exc)
        log.error("Redis refused (operational)", key_label=key_label, error_type=error_type)
        raise RedisUnavailableError(f"{key_label}: {error_type}") from None


async def redis_get_or_raise(key: str, key_label: str):
    """GET: the value, or ``None`` when Redis ANSWERED that the key is absent.

    Raises ``RedisUnavailableError`` when Redis could not answer.
    """
    return await _call_or_raise_unavailable(key_label, (key,), "get", key)


async def redis_exists_or_raise(key: str, key_label: str) -> bool:
    """EXISTS: ``False`` only when Redis ANSWERED that the key is absent.

    Raises ``RedisUnavailableError`` when Redis could not answer.
    """
    return bool(await _call_or_raise_unavailable(key_label, (key,), "exists", key))


async def redis_ttl_or_raise(key: str, key_label: str) -> int:
    """TTL as Redis answered it (``-2`` absent, ``-1`` no expiry).

    Raises ``RedisUnavailableError`` when Redis could not answer.
    """
    return await _call_or_raise_unavailable(key_label, (key,), "ttl", key)


# -----------------------------------------------------------------------------
# GHI / XOÁ / SO-VÀ-GHI-ĐÈ NGHIÊM (gói D lượt D1) — cùng hợp đồng với ba hàm đọc
# nghiêm ở trên: chỉ trả giá trị khi Redis ĐÃ TRẢ LỜI và câu trả lời đúng KIỂU
# đã đo; mọi thứ khác ⇒ ``RedisUnavailableError`` (fail-closed). Đi qua
# ``_call_or_raise_unavailable`` ⇒ lượt D5 thêm nhánh lỗi vận hành (MISCONF /
# READONLY / OOM) ở MỘT chỗ là cả bốn hàm được hưởng.
#
# Kiểm KIỂU chặt (G15): ``redis_client.set`` trả ``True`` khi ghi được (đo trên
# redis-py 6.4.0, ghi chú ở ``safe_redis_claim_once``); ``eval`` trả ``int``
# Python cho số Lua (``_la_so_nguyen`` ở ``safe_redis_reserve_attempt``). Một
# giá trị "truthy" khác (``1``, ``"OK"``) KHÔNG được coi là đã ghi: thứ không
# diễn giải được phải rơi về từ chối, không rơi về nhánh cho đi tiếp.
#
# Log: CHỈ nhãn + tên lớp lỗi / tên kiểu kết quả — không khoá (``reset_gen:{uid}``,
# ``zalo_bot:link:{MÃ}`` mang định danh / mã sống), không giá trị, không
# ``exc_info``.
# -----------------------------------------------------------------------------


async def redis_set_or_raise(key: str, value: str, ex_seconds: int, key_label: str) -> None:
    """``SET key value EX ex_seconds`` — chỉ trở về khi Redis XÁC NHẬN đã ghi (kết quả ``is True``).

    Raises ``RedisUnavailableError`` khi Redis không trả lời hoặc trả kết quả khác ``True``.
    """
    if not _la_so_nguyen(ex_seconds) or ex_seconds < 1:
        raise ValueError(f"{key_label}: ex_seconds phải là số nguyên dương")
    raw = await _call_or_raise_unavailable(key_label, (key,), "set", key, value, ex=ex_seconds)
    if raw is not True:
        log.error(
            "Redis SET không được xác nhận",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
        )
        raise RedisUnavailableError(f"{key_label}: unconfirmed write")


async def redis_delete_or_raise(key: str, key_label: str) -> int:
    """``DEL key``: số khoá Redis ĐÃ TRẢ LỜI là đã xoá (``0`` = trả lời "không có" — là GIÁ TRỊ, không phải lỗi).

    Raises ``RedisUnavailableError`` khi Redis không trả lời hoặc trả kết quả không phải số nguyên ≥ 0.
    """
    raw = await _call_or_raise_unavailable(key_label, (key,), "delete", key)
    if not _la_so_nguyen(raw) or raw < 0:
        log.error(
            "Redis DEL trả kết quả không diễn giải được",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
        )
        raise RedisUnavailableError(f"{key_label}: unexpected result")
    return raw


# So-và-ghi-đè NGUYÊN TỬ: chỉ ghi khi giá trị hiện tại BẰNG ĐÚNG giá trị mong
# đợi. Khoá vắng ⇒ 0 (không tạo khoá). Hạn MỚI (``EX``), không giữ hạn cũ.
_LUA_SO_VA_GHI_DE = """
local cur = redis.call('GET', KEYS[1])
if (not cur) or cur ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'EX', tonumber(ARGV[3]))
return 1
"""


async def redis_compare_and_set_or_raise(
    key: str, expected: str, new_value: str, ex_seconds: int, key_label: str
) -> bool:
    """GHI ĐÈ ``key`` bằng ``new_value`` (hạn ``ex_seconds`` tính lại) CHỈ KHI giá trị hiện tại == ``expected``.

    ``True`` ⇒ lượt này là lượt DUY NHẤT đã ghi đè; ``False`` ⇒ Redis trả lời: khoá vắng hoặc khác ``expected``.
    Raises ``RedisUnavailableError`` khi Redis không trả lời hoặc kết quả không phải ``int`` ∈ {0, 1}.
    """
    if not _la_so_nguyen(ex_seconds) or ex_seconds < 1:
        raise ValueError(f"{key_label}: ex_seconds phải là số nguyên dương")
    raw = await _call_or_raise_unavailable(
        key_label, (key,), "eval", _LUA_SO_VA_GHI_DE, 1, key, expected, new_value, str(ex_seconds)
    )
    if not _la_so_nguyen(raw) or raw not in (0, 1):
        log.error(
            "Redis so-và-ghi-đè trả kết quả không diễn giải được",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
        )
        raise RedisUnavailableError(f"{key_label}: unexpected result")
    return raw == 1


# Đổi mã liên kết Zalo NGUYÊN TỬ (R84 / R87). Một script: kiểm mã mới chưa ai
# giữ → đọc con trỏ của người dùng → (con trỏ đúng dạng mã) xoá mã cũ → ghi
# con trỏ + mã mới. Không có cửa sổ "đọc con trỏ rồi mới xoá" giữa hai lượt
# đồng thời, nên sau mọi lượt chỉ còn MỘT mã sống của người dùng.
#   1  ⇒ đã đổi; 0 ⇒ mã mới trùng khoá đang có (thử mã khác, KHÔNG đụng gì);
#  -1  ⇒ con trỏ không đúng dạng mã 6 ký tự ⇒ KHÔNG xoá gì (không bao giờ xoá
#        khoá ngoài họ mã, B-D1h).
# Khoá mã cũ (``ARGV[4] .. cu``) KHÔNG khai trong KEYS: hợp lệ trên Redis đơn,
# không hợp lệ trên Cluster — cả họ ``zalo_bot:link:`` phải ở CÙNG một máy Redis.
_LUA_DOI_MA_LIEN_KET = """
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
local cu = redis.call('GET', KEYS[1])
if cu then
  if not string.match(cu, '^[A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9]$') then
    return -1
  end
  redis.call('DEL', ARGV[4] .. cu)
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[3]))
redis.call('SET', KEYS[2], ARGV[2], 'EX', tonumber(ARGV[3]))
return 1
"""


async def redis_swap_link_code_or_raise(
    pointer_key: str,
    code_key: str,
    code: str,
    owner_value: str,
    ttl_seconds: int,
    code_prefix: str,
    key_label: str,
) -> int:
    """Chạy ``_LUA_DOI_MA_LIEN_KET``; trả ``int`` ∈ {1, 0, -1} (xem chú thích script).

    Raises ``RedisUnavailableError`` khi Redis không trả lời hoặc kết quả ngoài {1, 0, -1} kiểu ``int``.
    """
    if not _la_so_nguyen(ttl_seconds) or ttl_seconds < 1:
        raise ValueError(f"{key_label}: ttl_seconds phải là số nguyên dương")
    raw = await _call_or_raise_unavailable(
        key_label,
        (pointer_key, code_key, code_prefix),
        "eval",
        _LUA_DOI_MA_LIEN_KET,
        2,
        pointer_key,
        code_key,
        code,
        owner_value,
        str(ttl_seconds),
        code_prefix,
    )
    if not _la_so_nguyen(raw) or raw not in (1, 0, -1):
        log.error(
            "Redis đổi mã liên kết trả kết quả không diễn giải được",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
        )
        raise RedisUnavailableError(f"{key_label}: unexpected result")
    return raw


# =============================================================================
# BỘ ĐẾM NGUYÊN TỬ (gói D lượt D2 — R2, R5; R106–R109)
# =============================================================================
# Hai script, MỘT khuôn với các helper nghiêm ở trên: đi qua ``_call_or_raise_unavailable`` (mất Redis / breaker MỞ /
# từ chối vận hành ⇒ ``RedisUnavailableError``), kiểm KIỂU + MIỀN kết quả chặt — mọi kết quả không diễn giải được ⇒
# ``RedisUnavailableError`` (nơi gọi từ chối hoặc lùi theo hợp đồng của nó), không bao giờ "coi như đã đếm". Log chỉ
# ``key_label`` + tên kiểu / mã — không khoá (``login_attempts:{tên đăng nhập}``…), không giá trị.
#
# Vì sao script chứ không GET → +1 → SET (cách cũ của ``login_attempts`` / ``refresh_fail``): N lần sai đồng thời cùng
# đọc n, cùng ghi n+1 ⇒ đếm hụt N-1 lần (B-D2a). Vì sao không "INCR rồi EXPIRE khi n == 1" (cách cũ của ba bộ đếm hạn
# mức): EXPIRE hỏng ở lần đầu ⇒ bộ đếm KHÔNG HẠN ⇒ chặn / tắt tiếng vĩnh viễn (B-D2b). Trong script, INCR và EXPIRE
# không tách được, và khoá không hạn có từ trước (mã cũ, ghi tay) được chữa ngay lần đếm kế tiếp.
#
# Giá trị đang lưu không phải số nguyên thập phân ≥ 0 đúng dạng ``INCR`` chấp nhận (``0`` hoặc ``[1-9][0-9]*`` — so CHUỖI,
# không ``tonumber``: ``tonumber`` nhận cả ``" 3"``, ``"3.0"``, ``"1e3"``, ``"0x10"`` mà ``INCR`` từ chối) ⇒ script KHÔNG ghi
# gì, trả mã lỗi ⇒ ``RedisUnavailableError`` (cùng khuôn ``_LUA_DAT_CHO_MFA``: trạng thái hỏng không được tự chuyển thành
# "đếm lại từ 0").


class DemLanSai(NamedTuple):
    """Kết quả MỘT lần đếm lần sai (``redis_count_failure_or_raise``).

    ``count`` — số đếm SAU lần này (lượt chạm ngưỡng trả đúng số đã chạm, dù bộ đếm vừa bị xoá trong script).
    ``locked`` — ``True`` ⇔ CHÍNH lượt này đặt khoá VÀ xoá bộ đếm (cùng script). Quyết định nằm trong script; nơi gọi
    không so ``count`` với ngưỡng lần nữa.
    ``ttl`` — hạn (giây, > 0) của bộ đếm, hoặc của khoá khi ``locked``.
    """

    count: int
    locked: bool
    ttl: int


# Cửa sổ TRƯỢT (giữ đúng ngữ nghĩa cũ của ``login_attempts`` / ``refresh_fail``: mỗi lần sai đặt lại hạn = cửa sổ).
#   ARGV[1] cửa sổ (giây, ≥ 1) · ARGV[2] ngưỡng khoá (0 = không khoá) · ARGV[3] hạn khoá (giây; ≥ 1 khi có ngưỡng)
#   KEYS[1] bộ đếm · KEYS[2] khoá (chỉ khi có ngưỡng)
# Trả {mã, n, ttl}: 1 đã đếm (ttl của bộ đếm) · 2 đã đếm VÀ chạm ngưỡng: đặt khoá + XOÁ bộ đếm trong CÙNG script (ttl
# của khoá; B-D2c) · -1 giá trị đang lưu hỏng (không ghi gì) · -2 tham số sai.
_LUA_DEM_LAN_SAI = """
local window = tonumber(ARGV[1])
local max_attempts = tonumber(ARGV[2])
local lock_ttl = tonumber(ARGV[3])
if window == nil or window < 1 or window ~= math.floor(window)
   or max_attempts == nil or max_attempts < 0 or max_attempts ~= math.floor(max_attempts)
   or lock_ttl == nil or lock_ttl < 0 or lock_ttl ~= math.floor(lock_ttl) then
  return {-2, 0, 0}
end
if max_attempts > 0 and (KEYS[2] == nil or lock_ttl < 1) then
  return {-2, 0, 0}
end
local cur = redis.call('GET', KEYS[1])
if cur and cur ~= '0' and not string.match(cur, '^[1-9][0-9]*$') then
  return {-1, 0, 0}
end
local n = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], window)
if max_attempts > 0 and n >= max_attempts then
  redis.call('SET', KEYS[2], '1', 'EX', lock_ttl)
  redis.call('DEL', KEYS[1])
  return {2, n, redis.call('TTL', KEYS[2])}
end
return {1, n, redis.call('TTL', KEYS[1])}
"""


async def redis_count_failure_or_raise(
    counter_key: str,
    window_seconds: int,
    key_label: str,
    *,
    lock_key: str = None,
    max_attempts: int = 0,
    lock_seconds: int = 0,
) -> DemLanSai:
    """Đếm MỘT lần sai — nguyên tử, cửa sổ TRƯỢT; có ``lock_key`` thì chạm ``max_attempts`` ⇒ khoá ``lock_seconds`` và
    xoá bộ đếm trong cùng script.

    Chỉ trở về khi Redis ĐÃ đếm và kết quả tự nhất quán. Raises ``RedisUnavailableError`` khi Redis không trả lời / từ
    chối vì lý do vận hành / trả kết quả không diễn giải được (kể cả giá trị đang lưu hỏng). Tham số sai ⇒
    ``ValueError`` (lỗi lập trình, không phải "Redis không trả lời").
    """
    if not _la_so_nguyen(window_seconds) or window_seconds < 1:
        raise ValueError(f"{key_label}: window_seconds phải là số nguyên dương")
    if lock_key is None:
        if max_attempts != 0 or lock_seconds != 0:
            raise ValueError(f"{key_label}: không có lock_key thì không khai ngưỡng / hạn khoá")
        keys = (counter_key,)
    else:
        if not _la_so_nguyen(max_attempts) or max_attempts < 1:
            raise ValueError(f"{key_label}: max_attempts phải là số nguyên dương")
        if not _la_so_nguyen(lock_seconds) or lock_seconds < 1:
            raise ValueError(f"{key_label}: lock_seconds phải là số nguyên dương")
        keys = (counter_key, lock_key)
    raw = await _call_or_raise_unavailable(
        key_label,
        keys,
        "eval",
        _LUA_DEM_LAN_SAI,
        len(keys),
        *keys,
        str(window_seconds),
        str(max_attempts),
        str(lock_seconds),
    )
    hop_le = (
        isinstance(raw, (list, tuple))
        and len(raw) == 3
        and all(_la_so_nguyen(x) for x in raw)
    )
    if hop_le:
        ma, dem, ttl = raw
        if ma == 1:
            hop_le = dem >= 1 and ttl > 0 and (lock_key is None or dem < max_attempts)
        elif ma == 2:
            hop_le = lock_key is not None and dem >= max_attempts and ttl > 0
        else:
            hop_le = False
    if not hop_le:
        log.error(
            "Redis đếm lần sai trả kết quả không diễn giải được",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
            ma=raw[0] if isinstance(raw, (list, tuple)) and raw and _la_so_nguyen(raw[0]) else None,
        )
        raise RedisUnavailableError(f"{key_label}: unexpected result")
    return DemLanSai(count=dem, locked=(ma == 2), ttl=ttl)


class DemCuaSo(NamedTuple):
    """Kết quả MỘT lần đếm hạn mức cửa sổ CỐ ĐỊNH (``redis_fixed_window_incr_or_raise``): số đếm sau lần này và hạn
    (giây, > 0) của bộ đếm."""

    count: int
    ttl: int


# Cửa sổ CỐ ĐỊNH (giữ đúng ngữ nghĩa cũ của ba bộ đếm hạn mức — R109: tính từ lần đầu, KHÔNG gia hạn mỗi lần), nhưng
# hạn được đặt TRONG cùng script với INCR, và khoá không hạn (TTL < 0) được chữa ngay (B-D2b).
#   ARGV[1] cửa sổ (giây, ≥ 1) · KEYS[1] bộ đếm
# Trả {n, ttl} (n ≥ 1, ttl > 0); ô đầu -1 = giá trị đang lưu hỏng (không ghi gì), -2 = tham số sai.
# Khoá mới chưa có hạn nên cũng rơi vào TTL < 0. ĐỪNG lấy n == 1 làm dấu hiệu khoá mới: bộ đếm vừa được trả về 0
# (``_LUA_TRA_LAN_DEM``) thì lần này cũng ra 1, đặt hạn lại là kéo dài một cửa sổ đang mở. Cửa sổ ấy còn dưới nửa giây
# thì TTL làm tròn về 0: báo 1, vì lần này vẫn là đã đếm. Từ lần thứ hai thì để nguyên 0, nơi gọi coi là không đếm được.
_LUA_DEM_CUA_SO_CO_DINH = """
local window = tonumber(ARGV[1])
if window == nil or window < 1 or window ~= math.floor(window) then
  return {-2, 0}
end
local cur = redis.call('GET', KEYS[1])
if cur and cur ~= '0' and not string.match(cur, '^[1-9][0-9]*$') then
  return {-1, 0}
end
local n = redis.call('INCR', KEYS[1])
local t = redis.call('TTL', KEYS[1])
if t < 0 then
  redis.call('EXPIRE', KEYS[1], window)
  t = redis.call('TTL', KEYS[1])
elseif n == 1 and t == 0 then
  t = 1
end
return {n, t}
"""


async def redis_fixed_window_incr_or_raise(counter_key: str, window_seconds: int, key_label: str) -> DemCuaSo:
    """``INCR`` hạn mức cửa sổ CỐ ĐỊNH — nguyên tử; khoá mới hoặc khoá không hạn ⇒ đặt hạn ``window_seconds`` trong
    cùng script.

    Raises ``RedisUnavailableError`` khi Redis không trả lời / từ chối vì lý do vận hành / trả kết quả không diễn giải
    được. Nơi gọi quyết lùi về đâu (Zalo: bộ đếm trong tiến trình; thông báo: vẫn gửi — R109).
    """
    if not _la_so_nguyen(window_seconds) or window_seconds < 1:
        raise ValueError(f"{key_label}: window_seconds phải là số nguyên dương")
    raw = await _call_or_raise_unavailable(
        key_label, (counter_key,), "eval", _LUA_DEM_CUA_SO_CO_DINH, 1, counter_key, str(window_seconds)
    )
    if not (
        isinstance(raw, (list, tuple))
        and len(raw) == 2
        and all(_la_so_nguyen(x) for x in raw)
        and raw[0] >= 1
        and raw[1] > 0
    ):
        log.error(
            "Redis đếm hạn mức trả kết quả không diễn giải được",
            key_label=key_label,
            ket_qua_kieu=type(raw).__name__,
        )
        raise RedisUnavailableError(f"{key_label}: unexpected result")
    return DemCuaSo(count=raw[0], ttl=raw[1])


# Trả lại MỘT lần đếm của cửa sổ trên. Bộ đếm đã hết hạn, đã về 0 hay đang hỏng thì để yên: ``DECR`` một khoá vắng là tạo
# ra khoá ``-1`` không hạn, lần đếm sau coi là hỏng.
_LUA_TRA_LAN_DEM = """
local cur = redis.call('GET', KEYS[1])
if cur and string.match(cur, '^[1-9][0-9]*$') then
  redis.call('DECR', KEYS[1])
end
return 0
"""


async def redis_fixed_window_refund_or_raise(counter_key: str, key_label: str) -> None:
    """Trả lại một lần ``redis_fixed_window_incr_or_raise`` đã đếm, hạn của cửa sổ giữ nguyên.

    Raises ``RedisUnavailableError`` khi Redis không trả lời / từ chối vì lý do vận hành.
    """
    await _call_or_raise_unavailable(key_label, (counter_key,), "eval", _LUA_TRA_LAN_DEM, 1, counter_key)


class DatChoMFA(NamedTuple):
    """Kết quả đặt chỗ một lần thử MFA.

    ``allowed`` là quyết định, KHÔNG phải thứ chỗ gọi tự suy ra từ ``count``:
    quy tắc chặn nằm trong script, nên chỉ có một nơi biết ngưỡng. Bắt router
    so ``count`` với trần lần nữa là mở đường cho hai bản luật lệch nhau.
    """

    allowed: bool
    count: int
    ttl: int


# Máy trạng thái đặt chỗ, chạy NGUYÊN TỬ trong Redis.
#
# Vì sao phải là Lua chứ không phải MULTI/EXEC: quyết định phụ thuộc GIÁ TRỊ
# hiện tại (đã chạm trần hay chưa), mà MULTI/EXEC không rẽ nhánh được — nó chỉ
# gửi một chùm lệnh cố định. Đọc trước rồi mới quyết ở phía client là TOCTOU:
# hai request cùng đọc n, cùng kết luận "chưa chạm trần", cùng lọt.
#
# Bốn nhánh, và nhánh thứ ba là chỗ đã có lỗi thật:
#   * chưa có khoá        → tạo count=1, đặt hạn, CHO QUA
#   * count < max         → tăng 1, trượt cửa sổ (giữ semantics cũ), CHO QUA
#   * count >= max        → KHÔNG tăng, KHÔNG gia hạn, CHẶN
#       Bản trước luôn INCR+EXPIRE kể cả khi đã chặn, nên mỗi request của kẻ
#       tấn công vừa đẩy bộ đếm lên vừa kéo hạn về TRỌN cửa sổ. Chỉ cần gõ một
#       lần trước mỗi lần hết hạn là giữ nạn nhân bị khoá MFA vô thời hạn.
#       Một hình phạt đã tuyên không được chính kẻ bị phạt gia hạn.
#   * count >= max, TTL<0 → CHẶN, nhưng đặt lại hạn: khoá không hạn là khoá
#       vĩnh viễn, hỏng theo chiều ngược lại nhưng vẫn là hỏng.
#
# Mã trả về ở ô đầu: 1 cho qua · 0 chặn · -1 bộ đếm không parse được ·
# -2 tham số không hợp lệ. Ô thứ tư báo đã phải sửa hạn (để ghi log).
_LUA_DAT_CHO_MFA = """
local window = tonumber(ARGV[1])
local max_attempts = tonumber(ARGV[2])
if window == nil or window <= 0 or max_attempts == nil or max_attempts < 1 then
  return {-2, 0, 0, 0}
end

local cur = redis.call('GET', KEYS[1])
if cur then
  local n = tonumber(cur)
  -- Bộ đếm CHỈ hợp lệ khi là số nguyên >= 1. Máy trạng thái này không bao giờ
  -- tự sinh ra 0, số âm hay số thập phân, nên gặp chúng nghĩa là dữ liệu đã bị
  -- ai đó/cái gì đó ghi đè. Trước đây chỉ chặn `nil`, nên "-1" lọt qua vế
  -- `n >= max`, rơi xuống INCR thành 0 và được CẤP THÊM LƯỢT — một trạng thái
  -- hỏng tự chuyển thành quyền xác minh. Fail closed: không INCR, không đụng
  -- TTL, không cho qua.
  if n == nil or n < 1 or n ~= math.floor(n) then
    return {-1, 0, 0, 0}
  end
  if n >= max_attempts then
    local t = redis.call('TTL', KEYS[1])
    local da_sua = 0
    if t < 0 then
      redis.call('EXPIRE', KEYS[1], window)
      t = redis.call('TTL', KEYS[1])
      da_sua = 1
    end
    return {0, n, t, da_sua}
  end
end

local n = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], window)
return {1, n, redis.call('TTL', KEYS[1]), 0}
"""


def _la_so_nguyen(x):
    return isinstance(x, int) and not isinstance(x, bool)


async def safe_redis_reserve_attempt(
    key: str, window_seconds: int, max_attempts: int
):
    """Đặt chỗ MỘT lần thử MFA — nguyên tử, và fail closed.

    Toàn bộ quyết định nằm trong một script server-side (``_LUA_DAT_CHO_MFA``),
    nên không có cửa sổ TOCTOU giữa đọc và ghi, và một request ĐÃ BỊ CHẶN không
    tự gia hạn hình phạt của nó.

    Returns:
        ``DatChoMFA(allowed, count, ttl)`` khi đặt chỗ ĐƯỢC CHỨNG MINH — gồm cả
        việc TTL dương. ``None`` ở MỌI ca còn lại: lỗi kết nối, script lỗi, kết
        quả thiếu/sai kiểu, bộ đếm hỏng, hoặc TTL không dương. ``None`` ⇒ chỗ
        gọi phải trả 503 TRƯỚC mọi chi phí CPU.
    """
    nhan = _redis_key_label(key)  # D5 (B-D5f): khoá mang tên đăng nhập ⇒ chỉ họ khoá vào log
    try:
        raw = await _call_routed(
            key,
            "eval",
            _LUA_DAT_CHO_MFA,
            1,
            key,
            str(int(window_seconds)),
            str(int(max_attempts)),
        )
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error("Redis RESERVE failed", key_label=nhan, error_type=loai_loi_an_toan(exc))
        return None
    except Exception as exc:
        # Kể cả lỗi ngoài dự kiến (script lỗi, server không hỗ trợ EVAL) cũng
        # fail closed: đây là hàng rào của một đường brute-force, không phải cache.
        # D5 (B-D5f): không ``exc_info`` — chữ lỗi có thể mang khoá ``mfa_attempts:{username}``.
        log.error("Redis RESERVE unexpected error", key_label=nhan, error_type=loai_loi_an_toan(exc))
        return None

    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        log.error("Redis RESERVE trả kết quả lạ", key_label=nhan, ket_qua=repr(raw))
        return None
    if not all(_la_so_nguyen(x) for x in raw):
        log.error("Redis RESERVE trả sai kiểu", key_label=nhan, ket_qua=repr(raw))
        return None

    ma, dem, ttl, da_sua_han = raw

    if ma == -1:
        # Bộ đếm không phải số: không kết luận được còn bao nhiêu lượt.
        log.error("Redis RESERVE: bộ đếm hỏng, không parse được", key_label=nhan)
        return None
    if ma == -2:
        log.error(
            "Redis RESERVE: tham số không hợp lệ",
            key_label=nhan, window=window_seconds, max_attempts=max_attempts,
        )
        return None
    if ma not in (0, 1):
        log.error("Redis RESERVE: mã trả về lạ", key_label=nhan, ma=ma)
        return None
    if ttl <= 0:
        # Không chứng minh được hạn ⇒ coi như chưa đặt chỗ. Thà 503 còn hơn để
        # lại một bộ đếm không bao giờ tự hết.
        log.error("Redis RESERVE: TTL không dương", key_label=nhan, ttl=ttl)
        return None
    if dem < 1:
        # Kiểm ĐỘC LẬP với Lua, không phải kiểm thừa: nếu script bị đổi, bị
        # thay bản khác, hay Redis trả payload lạ, tầng này vẫn phải từ chối.
        # Mọi lượt hợp lệ đều có count >= 1 (cho qua: >=1; bị chặn: >= max >= 1).
        log.error("Redis RESERVE: bộ đếm ngoài miền", key_label=nhan, dem=dem)
        return None

    if da_sua_han:
        log.warning(
            "mfa_attempt_key_missing_ttl_repaired",
            key_label=nhan, dem=dem, ttl=ttl, action="mfa.reservation_ttl_repaired",
        )

    return DatChoMFA(allowed=(ma == 1), count=dem, ttl=ttl)


# =============================================================================
# TIÊU THỤ MỘT LẦN — bằng chứng MFA chỉ được dùng ĐÚNG MỘT LẦN
# =============================================================================
# Hai helper dưới đây đóng hai cửa sổ TOCTOU cùng họ với cái mà
# ``safe_redis_reserve_attempt`` đã đóng, và cùng một triết lý: quyết định nằm
# TRỌN phía Redis, còn phía Python thì KHÔNG TIN kết quả trả về cho tới khi đã
# kiểm kiểu và miền giá trị.
#
# Cả hai fail CLOSED. Đó là điểm khác biệt đáng nói nhất so với bản trước:
# ``safe_redis_get`` trả ``None`` khi lỗi và ``safe_redis_exists`` trả ``False``
# khi lỗi, nên chỗ gọi cũ đọc được "chưa ai dùng" từ một lượt Redis chết. Một
# hàng rào chống dùng-lại mà biến mất im lặng lúc hạ tầng trục trặc thì không
# phải hàng rào. Quyết định fail-open/fail-closed phải là lựa chọn TƯỜNG MINH,
# không phải hệ quả tình cờ của giá trị mặc định trong một helper dùng chung.


class TieuThuTOTP(NamedTuple):
    """Kết quả tiêu thụ một time step TOTP.

    ``accepted`` là quyết định của script, KHÔNG phải thứ chỗ gọi tự suy ra
    bằng cách so ``stored_counter`` lần nữa — cùng lý do như ``DatChoMFA``:
    một quy tắc, một nơi diễn giải.
    """

    accepted: bool
    stored_counter: int
    ttl: int


# So sánh-rồi-ghi NGUYÊN TỬ cho bộ chống phát lại TOTP (RFC 6238 §5.2).
#
# Vì sao phải là Lua: quyết định phụ thuộc GIÁ TRỊ hiện tại (counter đã tiêu),
# mà ``SET NX`` chỉ biết "có hay không có khoá" chứ không so được lớn hơn/nhỏ
# hơn. Bản trước GET rồi mới SET ở phía client: hai request cùng đọc counter
# cũ, cùng kết luận hợp lệ, cùng được chấp nhận — đo được ``[True, True]`` cho
# MỘT mã TOTP.
#
# Tính ĐƠN ĐIỆU là bất biến thật sự ở đây, không chỉ là "chưa dùng thì cho":
# chấp nhận khi và chỉ khi ``counter > stored_counter``. Nhờ vậy một mã CŨ HƠN
# gửi tới sau một mã mới hơn cũng bị chặn — nếu chỉ chặn trùng khít thì kẻ tấn
# công còn nguyên hai bước ±1 của ``valid_window`` để dùng lại.
#
# Mã trả về ở ô đầu: 1 chấp nhận · 0 từ chối · -1 counter đã lưu không parse
# được · -2 tham số không hợp lệ. Ô thứ tư báo đã phải sửa hạn (để ghi log).
_LUA_TIEU_THU_TOTP = """
local counter = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
if counter == nil or counter ~= math.floor(counter) or counter < 0 then
  return {-2, 0, 0, 0}
end
if ttl == nil or ttl < 1 then
  return {-2, 0, 0, 0}
end

local cur = redis.call('GET', KEYS[1])
if cur then
  local n = tonumber(cur)
  -- Counter đã lưu chỉ hợp lệ khi là số nguyên >= 0. Gặp giá trị khác nghĩa là
  -- khoá đã bị ghi đè bởi ai đó/cái gì đó. Fail closed: KHÔNG ghi đè, KHÔNG
  -- đụng TTL, KHÔNG cho qua. Ghi đè ở đây là tự tay xoá dấu vết của những mã
  -- đã tiêu, tức mở lại đúng cửa sổ phát lại mà hàm này sinh ra để đóng.
  if n == nil or n ~= math.floor(n) or n < 0 then
    return {-1, 0, 0, 0}
  end
  if counter <= n then
    -- Đã dùng (hoặc là bước CŨ HƠN). Từ chối — nhưng khoá không hạn là khoá
    -- VĨNH VIỄN: nó sẽ chặn mọi TOTP tương lai của chính người dùng này, tức
    -- hỏng theo chiều ngược lại. Chặn request hiện tại VÀ sửa hạn về hữu hạn.
    local t = redis.call('TTL', KEYS[1])
    local da_sua = 0
    if t < 0 then
      redis.call('EXPIRE', KEYS[1], ttl)
      t = redis.call('TTL', KEYS[1])
      da_sua = 1
    end
    return {0, n, t, da_sua}
  end
end

redis.call('SET', KEYS[1], string.format('%d', counter), 'EX', ttl)
return {1, counter, redis.call('TTL', KEYS[1]), 0}
"""


# Đường LỖI của ba helper dưới đây KHÔNG được mang khoá vào log.
#
# ``mfa_used:{jti}`` chứa định danh của chính bằng chứng MFA, và nhánh log là
# nhánh chạy KHI REDIS SỰ CỐ — tức đúng lúc dễ xảy ra nhất, không phải một ca
# hiếm. ``key=key`` ở đó đẩy JTI đầy đủ vào log, nơi ai đọc được log cũng đọc
# được, và log sống lâu hơn cái token.
#
# Vì thế chỗ gọi truyền thêm ``nhan_khoa`` — một hằng mô tả LOẠI khoá
# ("mfa.token_claim", "mfa.totp_replay") — và chỉ nhãn ấy vào log.
#
# Cũng không ``exc_info=True``: message của ``ConnectionError`` từ redis-py có
# endpoint, mà ``REDIS_URL`` mang ``user:password``. Chỉ giữ TÊN LỚP exception,
# đủ để phân biệt mất kết nối với hết giờ. Cùng bài học với
# ``tests/integration/test_mfa_reservation_real_redis.py``.
#
# ⚠️ ``safe_redis_exists``/``safe_redis_set`` dùng chung KHÔNG bị đổi: chúng có
# hàng chục caller khác và việc đổi hành vi log của chúng nằm ngoài phạm vi
# bản vá này.


async def safe_redis_khoa_ton_tai(key: str, nhan_khoa: str) -> bool:
    """``EXISTS`` cho khoá NHẠY CẢM — đường lỗi chỉ log nhãn, không log khoá.

    Giống ``safe_redis_exists`` về ngữ nghĩa (lỗi ⇒ ``False``), khác đúng một
    điều: không bao giờ ghi ``key`` ra log. Dùng cho khoá mà bản thân tên khoá
    đã là thông tin cần giữ kín.

    Lỗi ⇒ ``False``, nghĩa là "không biết". Chỉ được dùng cho phép kiểm SỚM
    không có thẩm quyền; cổng quyết định phải là ``safe_redis_claim_once``.
    """
    try:
        return bool(await _call_routed(key, "exists", key))
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis EXISTS failed", nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__
        )
        return False
    except Exception as exc:
        # Phép kiểm SỚM không có thẩm quyền thì không được phép làm hỏng
        # request. Bản trước của nhánh này nằm ở router dưới dạng
        # ``except Exception: log`` — bỏ nó đi mà không thay thế sẽ biến một
        # lỗi Redis lạ (``ResponseError``, breaker mở, client bị patch trong
        # test) thành 500, thay vì để cổng có thẩm quyền ở dưới quyết định.
        log.error(
            "Redis EXISTS unexpected error",
            nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__,
        )
        return False


async def safe_redis_consume_totp_counter(
    key: str, counter: int, ttl_seconds: int, nhan_khoa: str = "mfa.totp_replay"
):
    """Tiêu thụ MỘT time step TOTP — nguyên tử, đơn điệu, và fail closed.

    Chấp nhận khi và chỉ khi ``counter`` LỚN HƠN counter đã tiêu gần nhất.

    Returns:
        ``TieuThuTOTP(accepted, stored_counter, ttl)`` khi kết quả được CHỨNG
        MINH — gồm cả TTL dương. ``None`` ở MỌI ca còn lại: lỗi kết nối, script
        lỗi, kết quả thiếu/sai kiểu, counter đã lưu hỏng, hoặc TTL không dương.
        ``None`` ⇒ chỗ gọi phải TỪ CHỐI mã TOTP, không được coi là "chưa dùng".
    """
    # Kiểm đầu vào TRƯỚC khi chạm Redis: một ``key`` rỗng sẽ gom mọi người dùng
    # vào chung một khoá, còn counter âm/không nguyên thì script từ chối — nhưng
    # bắt lỗi ở đây cho thông báo đúng chỗ sai.
    if not isinstance(key, str) or not key:
        log.error("Redis TOTP consume: key rỗng hoặc sai kiểu")
        return None
    if not _la_so_nguyen(counter) or counter < 0:
        log.error("Redis TOTP consume: counter ngoài miền", nhan_khoa=nhan_khoa)
        return None
    if not _la_so_nguyen(ttl_seconds) or ttl_seconds < 1:
        log.error(
            "Redis TOTP consume: ttl ngoài miền",
            nhan_khoa=nhan_khoa, ttl=ttl_seconds,
        )
        return None

    try:
        raw = await _call_routed(
            key,
            "eval",
            _LUA_TIEU_THU_TOTP,
            1,
            key,
            str(int(counter)),
            str(int(ttl_seconds)),
        )
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis TOTP consume failed",
            nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__,
        )
        return None
    except Exception as exc:
        # Kể cả lỗi ngoài dự kiến (script lỗi, server không hỗ trợ EVAL) cũng
        # fail closed: đây là hàng rào chống phát lại, không phải cache.
        log.error(
            "Redis TOTP consume unexpected error",
            nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__,
        )
        return None

    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        log.error(
            "Redis TOTP consume trả kết quả lạ",
            nhan_khoa=nhan_khoa, ket_qua=repr(raw),
        )
        return None
    if not all(_la_so_nguyen(x) for x in raw):
        log.error(
            "Redis TOTP consume trả sai kiểu",
            nhan_khoa=nhan_khoa, ket_qua=repr(raw),
        )
        return None

    ma, da_luu, ttl, da_sua_han = raw

    if ma == -1:
        log.error(
            "Redis TOTP consume: counter đã lưu hỏng, không parse được",
            nhan_khoa=nhan_khoa,
        )
        return None
    if ma == -2:
        log.error(
            "Redis TOTP consume: tham số không hợp lệ",
            nhan_khoa=nhan_khoa, counter=counter, ttl=ttl_seconds,
        )
        return None
    if ma not in (0, 1):
        log.error("Redis TOTP consume: mã trả về lạ", nhan_khoa=nhan_khoa, ma=ma)
        return None
    if ttl <= 0:
        # Không chứng minh được hạn ⇒ coi như chưa tiêu thụ được. Thà từ chối
        # còn hơn để lại một khoá không bao giờ tự hết.
        log.error("Redis TOTP consume: TTL không dương", nhan_khoa=nhan_khoa, ttl=ttl)
        return None
    if da_luu < 0:
        # Kiểm ĐỘC LẬP với Lua: nếu script bị thay hay Redis trả payload lạ,
        # tầng này vẫn phải từ chối.
        log.error("Redis TOTP consume: counter trả về ngoài miền", nhan_khoa=nhan_khoa)
        return None
    if da_sua_han not in (0, 1):
        # Cờ, không phải số đếm. Giá trị ngoài {0,1} nghĩa là payload không do
        # script này sinh ra — và khi đã không tin được một ô thì không có lý do
        # gì tin ba ô còn lại.
        log.error(
            "Redis TOTP consume: cờ sửa hạn ngoài miền",
            nhan_khoa=nhan_khoa, da_sua_han=da_sua_han,
        )
        return None

    # Quan hệ giữa ba ô phải TỰ NHẤT QUÁN. Kiểm bốn ô là int thôi thì chưa đủ:
    # một payload ``[1, counter-1, ttl, 0]`` vẫn lọt và trả ``accepted=True``
    # trong khi counter được ghi KHÔNG PHẢI counter ta vừa xin tiêu — tức lớp
    # chống phát lại tưởng đã tiêu bước N mà thực tế Redis giữ bước khác.
    if ma == 1 and da_luu != counter:
        log.error(
            "Redis TOTP consume: chấp nhận nhưng counter ghi được khác counter đã xin",
            nhan_khoa=nhan_khoa, counter=counter, da_luu=da_luu,
        )
        return None
    if ma == 0 and da_luu < counter:
        # Từ chối chỉ hợp lệ khi counter đã tiêu LỚN HƠN HOẶC BẰNG counter xin.
        log.error(
            "Redis TOTP consume: từ chối nhưng counter đã lưu nhỏ hơn counter đã xin",
            nhan_khoa=nhan_khoa, counter=counter, da_luu=da_luu,
        )
        return None

    if da_sua_han:
        log.warning(
            "totp_replay_key_missing_ttl_repaired",
            nhan_khoa=nhan_khoa, ttl=ttl, action="mfa.replay_ttl_repaired",
        )

    return TieuThuTOTP(accepted=(ma == 1), stored_counter=da_luu, ttl=ttl)


class KetQuaChiem(Enum):
    """Ba kết cục của một lần chiếm khoá dùng-một-lần.

    Ba, không phải hai. Bản trước chỉ có "đã dùng / chưa dùng" nên lượt Redis
    hỏng bị gộp vào "chưa dùng" và người gọi đi tiếp — fail open. Tách
    ``KHONG_CHUNG_MINH_DUOC`` ra buộc chỗ gọi phải xử lý ca ấy tường minh.
    """

    DA_CHIEM = "claimed"
    DA_BI_CHIEM = "already_claimed"
    KHONG_CHUNG_MINH_DUOC = "unavailable"


async def safe_redis_claim_once(
    key: str, value: str, ttl_seconds: int, nhan_khoa: str = "khoa_mot_lan"
) -> KetQuaChiem:
    """Chiếm MỘT lần duy nhất một khoá — ``SET NX EX``, fail closed.

    ``SET key value NX EX ttl`` là một lệnh, nên nó đã nguyên tử: đúng một
    trong nhiều request đồng thời nhận được ``True``. Không cần Lua ở đây —
    quyết định không phụ thuộc GIÁ TRỊ hiện tại, chỉ phụ thuộc SỰ TỒN TẠI.

    Returns:
        ``DA_CHIEM`` — request này là request duy nhất chiếm được khoá.
        ``DA_BI_CHIEM`` — ai đó đã chiếm trước.
        ``KHONG_CHUNG_MINH_DUOC`` — lỗi kết nối, breaker mở, tham số sai, hoặc
        Redis trả kiểu không nhận ra. Chỗ gọi phải TỪ CHỐI, không được đi tiếp.
    """
    if not isinstance(key, str) or not key:
        log.error("Redis CLAIM: key rỗng hoặc sai kiểu")
        return KetQuaChiem.KHONG_CHUNG_MINH_DUOC
    if not _la_so_nguyen(ttl_seconds) or ttl_seconds < 1:
        log.error("Redis CLAIM: ttl ngoài miền", nhan_khoa=nhan_khoa, ttl=ttl_seconds)
        return KetQuaChiem.KHONG_CHUNG_MINH_DUOC

    try:
        raw = await _call_routed(key, "set", key, value, nx=True, ex=int(ttl_seconds))
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis CLAIM failed",
            nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__,
        )
        return KetQuaChiem.KHONG_CHUNG_MINH_DUOC
    except Exception as exc:
        log.error(
            "Redis CLAIM unexpected error",
            nhan_khoa=nhan_khoa, loai_loi=type(exc).__name__,
        )
        return KetQuaChiem.KHONG_CHUNG_MINH_DUOC

    # Đo trên redis-py 6.4.0 (25-08-2026), cả Redis 7 thật lẫn fakeredis:
    # đặt được → ``True`` · NX trượt → ``None``. ``False`` KHÔNG xuất hiện ở
    # phiên bản này, nhưng vẫn nhận nó như "đã có khoá": một client/phiên bản
    # khác trả ``False`` thì ngữ nghĩa vẫn là NX trượt, và đoán sai theo chiều
    # đó chỉ dẫn tới từ chối — an toàn. Mọi kiểu còn lại là thứ ta không diễn
    # giải được, và "không diễn giải được" phải rơi về fail closed chứ không
    # rơi về nhánh cho đi tiếp.
    if raw is True:
        return KetQuaChiem.DA_CHIEM
    if raw is None or raw is False:
        return KetQuaChiem.DA_BI_CHIEM

    log.error("Redis CLAIM trả kiểu lạ", nhan_khoa=nhan_khoa, ket_qua=repr(raw))
    return KetQuaChiem.KHONG_CHUNG_MINH_DUOC


async def safe_redis_incr(key: str, amount: int = 1):
    """
    Increment a Redis key by amount (safe with circuit breaker).

    Phase C2: Used for per-user rate limiting (INCR + EXPIRE pattern).
    Returns the new value as int, or None on failure.
    """
    try:
        return await _call_routed(key, "incr", key, amount)
    except REDIS_BREAKER_EXCEPTIONS as exc:
        log.error(
            "Redis INCR failed",
            key_label=_redis_key_label(key), amount=amount, error_type=loai_loi_an_toan(exc),
        )
        return None


# ✅ FIX: Tạo async context manager cho pipeline


class _RoutedPipeline:
    """Pipeline đã gắn ĐÍCH (D4b-1): ghi lại khoá của TỪNG lệnh; ``execute`` TỪ CHỐI (``ValueError``, không gửi gì) nếu có
    một khoá định tuyến sang đích khác — một pipeline / MULTI chạy trên MỘT máy Redis, nên trộn họ bảo mật với họ cache sẽ
    ghi nhầm máy ngay khi tách (kế hoạch D4b §4 mục 3).

    Chỉ các lệnh đã khai dưới đây (đúng các lệnh nơi gọi đang dùng); lệnh khác ⇒ ``AttributeError`` — thêm lệnh mới thì thêm
    vào đây kèm cách lấy khoá, không để lọt lệnh không kiểm được khoá.
    """

    def __init__(self, pipe, dich: "RedisTarget"):
        self._pipe = pipe
        self._dich = dich
        self._so_khoa_lech = 0

    def _ghi(self, lenh: str, keys, args, kwargs):
        for k in keys:
            if redis_target_for_key(k) is not self._dich:
                self._so_khoa_lech += 1
        getattr(self._pipe, lenh)(*args, **kwargs)
        return self

    def set(self, name, *args, **kwargs):
        return self._ghi("set", (name,), (name, *args), kwargs)

    def get(self, name):
        return self._ghi("get", (name,), (name,), {})

    def delete(self, *names):
        return self._ghi("delete", names, names, {})

    def exists(self, *names):
        return self._ghi("exists", names, names, {})

    def incr(self, name, *args, **kwargs):
        return self._ghi("incr", (name,), (name, *args), kwargs)

    def expire(self, name, *args, **kwargs):
        return self._ghi("expire", (name,), (name, *args), kwargs)

    def lpush(self, name, *values):
        return self._ghi("lpush", (name,), (name, *values), {})

    def ltrim(self, name, start, end):
        return self._ghi("ltrim", (name,), (name, start, end), {})

    async def execute(self, *args, **kwargs):
        if self._so_khoa_lech:
            # Không log khoá (CLAUDE.md của tệp: D5-24) — chỉ đích + số khoá lệch.
            log.error("Redis PIPELINE trộn đích — từ chối", dich=self._dich.value, so_khoa_lech=self._so_khoa_lech)
            raise ValueError("pipeline Redis có khoá thuộc đích khác — lỗi lập trình (D4b)")
        return await self._pipe.execute(*args, **kwargs)

    async def reset(self):
        return await self._pipe.reset()


@asynccontextmanager
async def safe_redis_pipeline(transaction: bool = True, *, dich: RedisTarget):
    """
    Async context manager cho Redis pipeline với circuit breaker protection.

    ``dich`` BẮT BUỘC (D4b-1, không mặc định): pipeline chạy trên client của đích ấy và TỪ CHỐI ``execute`` nếu một lệnh
    mang khoá định tuyến sang đích khác (``_RoutedPipeline``).

    Usage:
        async with safe_redis_pipeline(dich=RedisTarget.CACHE) as pipe:
            pipe.set("key1", "value1")
            pipe.set("key2", "value2")
            await pipe.execute()
    """
    client, _ = _client_and_breaker(dich)
    pipe = None
    try:
        # Pipeline không cần qua breaker khi tạo (chỉ là object local)
        pipe = _RoutedPipeline(client.pipeline(transaction=transaction), dich)
        yield pipe

    # D5 (B-D5d): chỉ LỚP lỗi. Chữ lỗi pipeline của redis-py chép cả lệnh ("Command # N (INCR
    # rate_limit:forgot_pw:{email}) of pipeline caused error: …") ⇒ ``str(e)`` / ``exc_info`` đưa email / jti vào log.
    except REDIS_BREAKER_EXCEPTIONS as e:
        log.error("Redis PIPELINE operation failed", error_type=loai_loi_an_toan(e))
        if pipe:
            await pipe.reset()  # Cleanup pipeline
        raise
    except Exception as e:
        log.error("Unexpected error in Redis pipeline", error_type=loai_loi_an_toan(e))
        if pipe:
            await pipe.reset()
        raise
    finally:
        # Cleanup (nếu cần)
        pass


# ===============================================================
# === ✅ REDIS DISTRIBUTED LOCK (PRIORITY 2 - Deep Dive Audit) ===
# ===============================================================


@asynccontextmanager
async def redis_distributed_lock(lock_name: str, timeout: int = 10, retry_delay: float = 0.1):
    """
    ✅ PRIORITY 2 FIX (Deep Dive Audit): Redis Distributed Lock

    Replaces asyncio.Lock() to support multi-worker/multi-process deployments.

    This lock works across multiple:
    - uvicorn workers (--workers 4)
    - Kubernetes pods (replicas > 1)
    - Docker containers (scale > 1)
    - Servers behind load balancer

    Args:
        lock_name: Unique lock identifier (e.g., "org_cache_rebuild")
        timeout: Lock auto-expiry in seconds (prevents deadlock if holder crashes)
        retry_delay: Sleep duration between lock acquisition attempts

    Usage:
        async with redis_distributed_lock("org_cache_rebuild"):
            # Critical section - only ONE worker across entire cluster enters here
            cache_data = await rebuild_expensive_cache()
            await redis_client.set("cache_key", cache_data)

    Pattern:
        - Uses Redis SET NX EX (atomic set-if-not-exists with expiry)
        - Auto-releases lock on context exit
        - Auto-expires after timeout (prevents deadlock)
        - Retries acquisition if lock held by another worker

    Refs:
        - Redis SETNX: https://redis.io/commands/setnx/
        - Distributed Locks: https://redis.io/docs/manual/patterns/distributed-locks/
    """
    import asyncio
    import uuid

    lock_key = f"lock:{lock_name}"
    # Unique lock value to prevent accidental release by wrong holder
    lock_value = str(uuid.uuid4())
    acquired = False

    try:
        # Try to acquire lock with retries
        while True:
            # SET NX EX: Set if Not eXists with EXpiry (atomic operation)
            acquired = await _call_routed(
                lock_key,
                "set",
                lock_key,
                lock_value,
                nx=True,  # Only set if key doesn't exist
                ex=timeout  # Auto-expire after timeout seconds
            )

            if acquired:
                log.debug(
                    "Distributed lock acquired",
                    lock_name=lock_name,
                    lock_value=lock_value,
                    timeout=timeout
                )
                break

            # Lock held by another worker - wait and retry
            log.debug(
                "Distributed lock held by another worker, retrying...",
                lock_name=lock_name,
                retry_delay=retry_delay
            )
            await asyncio.sleep(retry_delay)

        # Critical section - caller's code runs here
        yield

    finally:
        # Release lock only if we acquired it (check value to prevent wrong release)
        if acquired:
            try:
                # LUA script ensures atomic check-and-delete
                release_script = """
                if redis.call("get", KEYS[1]) == ARGV[1] then
                    return redis.call("del", KEYS[1])
                else
                    return 0
                end
                """
                released = await _call_routed(
                    lock_key,
                    "eval",
                    release_script,
                    1,
                    lock_key,
                    lock_value
                )

                if released:
                    log.debug("Distributed lock released", lock_name=lock_name)
                else:
                    log.warning(
                        "Lock already expired or released by timeout",
                        lock_name=lock_name
                    )
            except REDIS_BREAKER_EXCEPTIONS as exc:
                # D5 (B-D5f, [3.1]): không ``exc_info`` — chữ lỗi redis-py mang địa chỉ máy chủ.
                log.error(
                    "Failed to release distributed lock (will auto-expire)",
                    lock_name=lock_name,
                    timeout=timeout,
                    error_type=loai_loi_an_toan(exc),
                )


# ===============================================================


async def get_db() -> AsyncSession:
    """Dependency function that yields a new SQLAlchemy AsyncSession."""
    async with AsyncSessionLocal() as session:
        yield session
