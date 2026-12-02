# app/services/auth_service.py
"""
PHASE 1 - Task 1.9: Token Management Service

Extracted token creation/validation business logic from security.py utility module.
This service provides protocol-independent token management functions.

Protocol Independence:
- No HTTP/FastAPI dependencies
- Uses standard Python types
- Can be called from CLI, Celery, tests, etc.

Functions:
- create_access_token() - Generate JWT access tokens
- create_refresh_token() - Generate JWT refresh tokens
- create_password_reset_token() - Generate password reset tokens
- decode_token() - Decode and validate tokens
- decode_token_for_invalidation() - Decode tokens for blacklisting
- verify_password_reset_token() - Verify password reset tokens
"""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Tuple

import jwt
from jwt.exceptions import PyJWTError as JWTError

from ..config import settings
from ..utils.exceptions import InvalidToken


# =============================================================================
# ACCESS & REFRESH TOKEN MANAGEMENT
# =============================================================================

def create_access_token(
    data: dict,
    refresh_jti: str,
    expires_delta: Optional[timedelta] = None
) -> str:
    """
    Create JWT access token with refresh token linkage.

    Business Rules:
    - Access token contains user claims (sub, role, etc.)
    - Linked to refresh token via r_jti (refresh JTI)
    - Short-lived (default: ACCESS_TOKEN_EXPIRE_MINUTES from settings)
    - Each token has unique JTI for revocation tracking

    Args:
        data: User claims to encode (e.g., {"sub": "user:123", "role": "admin"})
        refresh_jti: JTI of the associated refresh token (for token family tracking)
        expires_delta: Optional custom expiration time

    Returns:
        Encoded JWT access token string

    Example:
        >>> token = create_access_token(
        ...     data={"sub": "user:123", "role": "admin"},
        ...     refresh_jti="refresh-jti-abc123"
        ... )
        >>> # Token contains: {sub, role, exp, jti, type, r_jti}
    """
    to_encode = data.copy()

    # Calculate expiration
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    # Add token metadata
    to_encode.update({
        "exp": expire,
        "jti": secrets.token_urlsafe(16),  # 128-bit cryptographically random token ID
        "type": "access",
        "r_jti": refresh_jti,  # Link to refresh token (for token family)
    })

    # Encode JWT
    encoded_jwt = jwt.encode(
        to_encode,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )
    return encoded_jwt


def create_refresh_token(
    data: dict,
    expires_delta: Optional[timedelta] = None
) -> str:
    """
    Create JWT refresh token.

    Business Rules:
    - Refresh token used to obtain new access tokens
    - Long-lived (default: REFRESH_TOKEN_EXPIRE_DAYS from settings)
    - Each token has unique JTI for revocation tracking
    - Does not contain sensitive claims (only sub)

    Args:
        data: User claims to encode (typically just {"sub": "user:123"})
        expires_delta: Optional custom expiration time

    Returns:
        Encoded JWT refresh token string

    Example:
        >>> token = create_refresh_token(data={"sub": "user:123"})
        >>> # Token contains: {sub, exp, jti, type}
    """
    to_encode = data.copy()

    # Calculate expiration
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            days=settings.REFRESH_TOKEN_EXPIRE_DAYS
        )

    # Add token metadata
    to_encode.update({
        "exp": expire,
        "jti": secrets.token_urlsafe(16),  # 128-bit cryptographically random token ID
        "type": "refresh",
    })

    # Encode JWT
    encoded_jwt = jwt.encode(
        to_encode,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )
    return encoded_jwt


# =============================================================================
# PASSWORD RESET TOKEN MANAGEMENT
# =============================================================================

#: Đời của link đặt lại mật khẩu (giây) — MỘT nguồn cho hạn của token và hạn của ``reset_gen:{uid}``
#: (``user_service``); dấu tiêu / huỷ link sống lâu hơn số này (``user_service.RESET_GEN_TOMBSTONE_TTL_SECONDS``).
PASSWORD_RESET_TOKEN_TTL_SECONDS = 1800


def create_password_reset_token(email: str, generation: str) -> str:
    """
    Create JWT token for password reset flow.

    Business Rules:
    - Short-lived (``PASSWORD_RESET_TOKEN_TTL_SECONDS``)
    - Contains email, password_reset scope, and the link generation
    - Gói D (D1.2, R85): ``generation`` là CHUỖI NGẪU NHIÊN 22 ký tự do ``handle_forgot_password`` sinh và ghi vào
      ``reset_gen:{uid}``; chỉ link mang ĐÚNG chuỗi Redis đang giữ mới được nhận. BẮT BUỘC — không còn mặc định
      ``1`` (một token thiếu thế hệ không được sinh ra từ mã này).

    Args:
        email: User's email address
        generation: Thế hệ link (chuỗi ngẫu nhiên)

    Returns:
        Encoded JWT password reset token
    """
    expire = datetime.now(timezone.utc) + timedelta(seconds=PASSWORD_RESET_TOKEN_TTL_SECONDS)

    to_encode = {
        "exp": expire,
        "sub": email,
        "scope": "password_reset",
        "gen": generation,
    }

    encoded_jwt = jwt.encode(
        to_encode,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )
    return encoded_jwt


def verify_password_reset_token(token: str) -> Optional[Dict]:
    """
    Verify and decode password reset token.

    Business Rules:
    - Token must not be expired
    - Token must have password_reset scope
    - Returns payload dict with 'email' and 'gen' if valid, None if invalid

    Args:
        token: JWT password reset token string

    Returns:
        Dict with 'email' and 'gen' keys if valid, None otherwise
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM]
        )

        # Verify scope
        if payload.get("scope") != "password_reset":
            return None

        email: str = payload.get("sub")
        if not email:
            return None

        # Trả ``gen`` ĐÚNG như trong token; thiếu ⇒ ``None`` (gói D, D1.2 — không bịa thế hệ ``1`` cho token cũ).
        return {"email": email, "gen": payload.get("gen")}

    except JWTError:
        return None


# =============================================================================
# TOKEN DECODING & VALIDATION
# =============================================================================

def decode_token(token: str) -> Dict:
    """
    Decode and validate JWT token.

    Used for authentication - validates signature and expiration.

    Args:
        token: JWT token string

    Returns:
        Decoded token payload (dict)

    Raises:
        InvalidToken: If token is invalid, expired, or malformed

    Example:
        >>> payload = decode_token(access_token)
        >>> user_id = payload["sub"]
        >>> user_role = payload.get("role")
    """
    try:
        return jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM]
        )
    except JWTError as e:
        raise InvalidToken(detail=f"Invalid token: {e}")


def decode_expired_token(token: str) -> Optional[Dict]:
    """Payload of a token whose ONLY defect is expiry — signature, algorithm and form all valid.

    Returns ``None`` when the token is still valid (callers use ``decode_token``) or
    fails for any other reason. ONLY for logout (F62): an expired token grants
    nothing; logout uses it solely to find the session it rides on, and the caller
    must additionally require a validly signed refresh cookie naming that session.
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": False},
        )
    except JWTError:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp > datetime.now(timezone.utc).timestamp():
        return None
    return payload


def decode_token_for_invalidation(token: str) -> Tuple[Optional[str], Optional[int]]:
    """
    Decode token for blacklisting/invalidation purposes.

    Unlike decode_token(), this does NOT verify expiration,
    allowing us to blacklist even expired tokens.

    Business Rules:
    - Extracts JTI (for blacklist key)
    - Calculates remaining TTL (for Redis expiration)
    - Works with both expired and valid tokens

    Args:
        token: JWT token string

    Returns:
        Tuple of (jti, remaining_ttl_seconds)
        - jti: Token ID for blacklist
        - remaining_ttl: Seconds until token expires (for Redis TTL)
        Returns (None, None) if token is malformed

    Example:
        >>> jti, ttl = decode_token_for_invalidation(token)
        >>> if jti:
        ...     # Add to blacklist: redis.setex(f"blacklist:{jti}", ttl, "1")
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": False}  # Don't verify expiration
        )

        jti = payload.get("jti")
        exp = payload.get("exp")

        # Calculate remaining TTL
        remaining_ttl = None
        if exp:
            now = datetime.now(timezone.utc).timestamp()
            remaining_ttl = max(0, int(exp - now))

        return jti, remaining_ttl

    except JWTError:
        return None, None
