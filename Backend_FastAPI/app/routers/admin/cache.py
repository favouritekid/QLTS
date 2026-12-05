# app/routers/admin/cache.py
"""
Admin Cache Management Router

Provides endpoints for viewing and managing Redis cache.
Only accessible by admins.

KHOÁ BẢO MẬT (gói D, R110 / Q-D18, R111; gói P1, R113-a): công cụ này KHÔNG BAO GIỜ đọc, liệt kê hay xoá khoá thuộc
``database.SECURITY_KEY_PREFIXES`` (phiên, danh sách thu hồi, thế hệ link đặt lại, MFA, mã liên kết Zalo) hay
``database.SECURITY_EXACT_KEYS`` (token OA Zalo của trường — khớp đúng khoá), CỘNG họ cũ ``database.ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES``
(thông báo đăng nhập đáng ngờ ``pending_login_notif:`` — lượt D4b-1 / R133-2 đã bỏ đường ghi và gỡ họ này khỏi bảng định tuyến, nhưng
khoá cũ còn sót trên production vẫn mang IP / thành phố / jti nên VẪN bị chặn ở đây — R113-a).
Lọc theo KẾT QUẢ — từng khoá Redis trả về / từng khoá được hỏi — bằng ``database.is_admin_cache_protected_key``, KHÔNG
theo mẫu người dùng nhập (mẫu ``*``, ``s?ssion:*``, ``[s]ession:*``… đều khớp khoá bảo mật). Đọc / xoá MỘT
khoá bảo mật ⇒ 404 y hệt khoá không tồn tại (không lộ tồn tại).

CỐ Ý CHO XOÁ (R118, owner 03-12): bộ đếm lượt dò magic-link ``mlt:`` / ``cft:`` (``services/magic_link_rate_limit.py``) KHÔNG
thuộc bảng khoá bảo mật — xoá = đặt lại lượt dò, đường gỡ chặn bằng tay cùng loại ``login_attempts:`` / ``account_lockout:``. Đừng
thêm chúng vào bảng mà chưa hỏi owner (``test_r118_*`` sẽ đỏ).

TOKEN ZALO OA — CÔNG CỤ NÀY KHÔNG PHẢI ĐƯỜNG LÀM MỚI TOKEN (gói P1 / AC-2; sửa theo Codex P1 K5):
- Từ R111 công cụ này không đọc / liệt kê / xoá được ``zalo:access_token`` / ``zalo:refresh_token``. Không route quản trị nào ép làm
  mới token Zalo. Xoá khoá token Redis CHƯA BAO GIỜ đủ để ép làm mới khi hàng bảng còn hạn (xem thứ tự đọc dưới đây).
- ⚠️ Thứ tự đọc trong ``gateways/zalo.py``: ``get_access_token`` đọc Redis ``zalo:access_token`` → bảng DB (dùng lại token của bảng khi
  ``access_token_expires_at`` còn ở tương lai) → làm mới; ``refresh_access_token`` đọc Redis ``zalo:refresh_token`` → bảng DB → biến
  môi trường. Khoá Redis LUÔN che hàng bảng: ``zalo:refresh_token`` ghi KHÔNG hạn ⇒ che tới khi bị xoá; ``zalo:access_token`` che tới
  khi hết hạn (tối đa 24 giờ).
- Khi Zalo thu hồi token (hoặc token đang lưu hỏng), cần CẢ HAI bước, đúng thứ tự:
  1. SỬA HÀNG bảng ``zalo_token_store`` (``oa_id = settings.ZALO_OA_ID``, mô hình ``models/zalo_token_store.py``) bằng quy trình SQL
     sửa tay có kiểm hậu điều kiện: ghi token mới, HOẶC đặt ``access_token_expires_at`` về quá khứ (nếu không, bước đọc bảng ở
     ``get_access_token`` sẽ hồi sinh token cũ).
  2. SAU ĐÓ mới gỡ hai khoá Redis ``zalo:access_token`` / ``zalo:refresh_token`` trên máy chủ, NGOÀI công cụ này. Làm ngược thứ tự thì
     một lượt gửi chen giữa sẽ chép hàng cũ vào lại Redis.
  Cả hai là ghi production ⇒ xin phép như mọi ghi production; không có script riêng — đừng tự thêm ở đây; runbook chờ owner (Q4).
  (Biến môi trường ``ZALO_REFRESH_TOKEN`` chỉ là bước KHỞI TẠO: dùng khi bảng chưa có hàng.)
"""
from app.core.rate_limits import limiter, RateLimits  # ✅ Rate limiting

from typing import Optional, List
from fastapi import APIRouter, Depends, Query, HTTPException, Request
from pydantic import BaseModel
import structlog

from app.core.deps import CasbinAuth  # Phase 2.2
from app import models, database

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/cache", tags=["Admin - Cache Management"])



# =============================================================================
# SCHEMAS
# =============================================================================

class CacheKeyInfo(BaseModel):
    """Information about a cache key."""
    key: str
    ttl: int  # -1 = no expiry, -2 = key doesn't exist
    type: str
    size_bytes: Optional[int] = None


class CacheStats(BaseModel):
    """Overall cache statistics."""
    total_keys: int
    memory_used: str
    connected_clients: int
    uptime_seconds: int


class ClearCacheRequest(BaseModel):
    """Request to clear specific cache keys."""
    patterns: List[str]  # e.g., ["org:*", "pipeline:*"]


class ClearCacheResponse(BaseModel):
    """Response after clearing cache."""
    deleted_count: int
    deleted_keys: List[str]


# =============================================================================
# KNOWN CACHE KEY PATTERNS
# =============================================================================

KNOWN_CACHE_PATTERNS = {
    "org:all_units_tree": "Organization tree hierarchy",
    "org:tree_with_aggregation:*": "Organization tree with aggregation stats",
    "pipeline:all_stages": "Pipeline stages list",
    "pipeline:all_statuses": "Consultation statuses list",
    "config:assignment:*": "Assignment configuration per unit",
    # KHÔNG liệt kê họ khoá bảo mật (``session:*``, ``blacklist:*``, ``user_blacklist:*``…) — công cụ không
    # chạm chúng (R110).
    "socket_rate_limit:*": "Socket.IO rate limiting",
    "lock:*": "Distributed locks",
}


def _decode_key(key) -> str:
    return key.decode() if isinstance(key, bytes) else key


def _key_not_found(key: str) -> HTTPException:
    """MỘT câu 404 cho cả khoá vắng lẫn khoá bảo mật — cùng mã, cùng thân (không lộ tồn tại)."""
    return HTTPException(status_code=404, detail=f"Key '{key}' not found")


async def _delete_matching_cache_keys(pattern: str) -> List[str]:
    """Xoá mọi khoá khớp ``pattern`` TRỪ khoá bảo mật; trả danh sách khoá ĐÃ xoá.

    MỌI đường xoá theo mẫu của tệp này đi qua đây. Lọc từng khoá KẾT QUẢ của ``KEYS`` (mẫu tuỳ ý vẫn khớp
    khoá bảo mật). Khoá bảo mật bị bỏ qua KHÔNG được ghi tên vào phản hồi hay log — chỉ ghi số lượng.
    """
    deleted_keys: List[str] = []
    skipped = 0
    keys = await database.redis_client.keys(pattern)
    for key in keys:
        key_str = _decode_key(key)
        if database.is_admin_cache_protected_key(key_str):
            skipped += 1
            continue
        await database.redis_client.delete(key_str)
        deleted_keys.append(key_str)
    if skipped:
        log.warning("admin_cache.security_keys_skipped", skipped_count=skipped)
    return deleted_keys


# =============================================================================
# ENDPOINTS
# =============================================================================

@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/keys", response_model=List[CacheKeyInfo])
async def list_cache_keys(
    request: Request,
    current_admin: models.User = CasbinAuth,
    pattern: str = Query("*", description="Key pattern to search (e.g., 'org:*', 'pipeline:*')"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum keys to return"),
):
    """
    List all cache keys matching the pattern.

    **Pattern examples:**
    - `*` - All keys
    - `org:*` - Organization cache
    - `pipeline:*` - Pipeline cache
    - `config:*` - Configuration cache

    Khoá bảo mật KHÔNG BAO GIỜ có trong kết quả, mẫu nào cũng vậy (kể cả `*`).
    """
    try:
        keys = await database.redis_client.keys(pattern)
        # Lọc theo KẾT QUẢ trước, cắt ``limit`` sau (R110).
        visible = [k for k in map(_decode_key, keys) if not database.is_admin_cache_protected_key(k)]
        visible = visible[:limit]  # Limit results

        result = []
        for key_str in visible:
            ttl = await database.redis_client.ttl(key_str)
            key_type = await database.redis_client.type(key_str)
            type_str = key_type.decode() if isinstance(key_type, bytes) else key_type

            # Get size if string type
            size = None
            if type_str == "string":
                size = await database.redis_client.strlen(key_str)

            result.append(CacheKeyInfo(
                key=key_str,
                ttl=ttl,
                type=type_str,
                size_bytes=size,
            ))

        # Sort by key name
        result.sort(key=lambda x: x.key)
        return result

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/keys/{key:path}")
async def get_cache_value(
    request: Request,
    key: str,
    current_admin: models.User = CasbinAuth,
):
    """
    Get the value of a specific cache key.

    **Note:** Large values will be truncated to 10KB.

    Khoá bảo mật ⇒ 404 y hệt khoá không tồn tại (không chạm Redis).
    """
    if database.is_admin_cache_protected_key(key):
        raise _key_not_found(key)
    try:
        key_type = await database.redis_client.type(key)
        type_str = key_type.decode() if isinstance(key_type, bytes) else key_type

        if type_str == "none":
            raise _key_not_found(key)

        ttl = await database.redis_client.ttl(key)

        # Get value based on type
        if type_str == "string":
            value = await database.redis_client.get(key)
            value_str = value.decode() if isinstance(value, bytes) else value
            # Truncate if too large
            if len(value_str) > 10240:
                value_str = value_str[:10240] + "... [TRUNCATED]"
        elif type_str == "list":
            value_str = await database.redis_client.lrange(key, 0, 100)
        elif type_str == "set":
            value_str = list(await database.redis_client.smembers(key))[:100]
        elif type_str == "hash":
            value_str = await database.redis_client.hgetall(key)
        else:
            value_str = f"[Type: {type_str} - cannot display]"

        return {
            "key": key,
            "type": type_str,
            "ttl": ttl,
            "value": value_str,
        }

    except HTTPException:
        raise
    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_DELETE)  # 50/hour
@router.delete("/keys/{key:path}")
async def delete_cache_key(
    request: Request,
    key: str,
    current_admin: models.User = CasbinAuth,
):
    """
    Delete a specific cache key.

    Khoá bảo mật ⇒ 404 y hệt khoá không tồn tại, KHÔNG xoá (không chạm Redis).
    """
    if database.is_admin_cache_protected_key(key):
        raise _key_not_found(key)
    try:
        exists = await database.redis_client.exists(key)
        if not exists:
            raise _key_not_found(key)

        deleted = await database.redis_client.delete(key)

        return {
            "success": True,
            "deleted_key": key,
            "deleted_count": deleted,
        }

    except HTTPException:
        raise
    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/clear", response_model=ClearCacheResponse)
async def clear_cache_by_patterns(
    request: Request,  # Required for rate limiter
    body: ClearCacheRequest,  # Renamed from 'request' to avoid conflict
    current_admin: models.User = CasbinAuth,
):
    """
    Clear cache keys matching specified patterns.

    **Example patterns:**
    - `org:*` - Clear all organization cache
    - `pipeline:*` - Clear all pipeline cache
    - `config:assignment:*` - Clear all assignment config cache

    **Safety:** NEVER deletes security keys (session, token blacklist, password-reset
    generation, MFA, Zalo link codes — ``database.SECURITY_KEY_PREFIXES``; the Zalo OA
    tokens — ``database.SECURITY_EXACT_KEYS``; leftover pending suspicious-login notices —
    ``database.ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES``), whatever the pattern (including `*` or `session:*`). They are skipped and not listed in the response.
    """
    deleted_keys = []

    try:
        for pattern in body.patterns:  # Changed from request. to body.
            deleted_keys.extend(await _delete_matching_cache_keys(pattern))

        return ClearCacheResponse(
            deleted_count=len(deleted_keys),
            deleted_keys=deleted_keys,
        )

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/stats", response_model=CacheStats)
async def get_cache_stats(
    request: Request,
    current_admin: models.User = CasbinAuth,
):
    """
    Get Redis cache statistics.
    """
    try:
        info = await database.redis_client.info()
        dbsize = await database.redis_client.dbsize()

        return CacheStats(
            total_keys=dbsize,
            memory_used=info.get("used_memory_human", "unknown"),
            connected_clients=info.get("connected_clients", 0),
            uptime_seconds=info.get("uptime_in_seconds", 0),
        )

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_READ)  # 300/hour
@router.get("/patterns")
async def get_known_patterns(
    request: Request,
    current_admin: models.User = CasbinAuth,
):
    """
    Get list of known cache key patterns used in this application.
    """
    return {
        "patterns": [
            {"pattern": k, "description": v}
            for k, v in KNOWN_CACHE_PATTERNS.items()
        ]
    }


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/invalidate/organization")
async def invalidate_organization_cache(
    request: Request,
    current_admin: models.User = CasbinAuth,
):
    """
    Invalidate all organization-related cache.

    Use this after bulk organization changes.
    """
    patterns = ["org:all_units_tree", "org:tree_with_aggregation:*"]
    deleted_keys = []

    try:
        for pattern in patterns:
            deleted_keys.extend(await _delete_matching_cache_keys(pattern))

        return {
            "success": True,
            "invalidated": deleted_keys,
            "message": "Organization cache invalidated. Next request will rebuild cache.",
        }

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/invalidate/pipeline")
async def invalidate_pipeline_cache(
    request: Request,
    current_admin: models.User = CasbinAuth,
):
    """
    Invalidate all pipeline-related cache.

    Use this after pipeline stage/status changes.
    """
    patterns = ["pipeline:all_stages", "pipeline:all_statuses"]
    deleted_keys = []

    try:
        for pattern in patterns:
            deleted_keys.extend(await _delete_matching_cache_keys(pattern))

        return {
            "success": True,
            "invalidated": deleted_keys,
            "message": "Pipeline cache invalidated. Next request will rebuild cache.",
        }

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")


@limiter.limit(RateLimits.ADMIN_WRITE)  # 100/hour
@router.post("/invalidate/config")
async def invalidate_config_cache(
    request: Request,
    current_admin: models.User = CasbinAuth,
    unit_id: Optional[int] = Query(None, description="Specific unit ID, or None for all"),
):
    """
    Invalidate assignment configuration cache.

    Use this after configuration changes.
    """
    if unit_id:
        pattern = f"config:assignment:{unit_id}"
    else:
        pattern = "config:assignment:*"

    try:
        deleted_keys = await _delete_matching_cache_keys(pattern)

        return {
            "success": True,
            "invalidated": deleted_keys,
            "message": "Config cache invalidated. Next request will rebuild cache.",
        }

    except Exception as e:
        log.error("Redis operation failed", error=str(e))
        raise HTTPException(status_code=500, detail="Cache service unavailable")