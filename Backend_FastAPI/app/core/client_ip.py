"""Client address: ONE core, two wrappers — HTTP (``get_client_ip``) and Socket.IO (``get_socket_client_ip``).

HTTP (Hotfix R8, unchanged contract — IP-12 — with ONE deliberate exception for a malformed ``X-Real-IP``, see
:func:`get_client_ip`). Behind nginx (production setup), ``request.client.host`` is always the
nginx container IP, so per-IP rate limits keyed on it collapse to a single bucket shared by ALL real clients. nginx sets
``X-Real-IP $remote_addr`` at SERVER level (``nginx/templates/default.conf.template``) and every HTTP location inherits
it: that is the trusted evidence of HTTP, present in every template since ``ddf7f5df`` (10-02-2026). HTTP never requires
the proxy key: server-side rendering calls the backend directly (no nginx, no key) and forwards ``x-real-ip`` — requiring
the key would collapse every SSR request, and the login limiter after a rollback of nginx, into ONE shared bucket.

Socket.IO (S-IP, owner decision W3 16-12-2026). Engine.IO hands the handshake over with a FIXED WSGI remote-address field
(measured P-X1: every handshake shared ``127.0.0.1``) and the client's own headers; under ``forwarded_allow_ips="*"`` the ASGI peer is the LEFTMOST ``X-Forwarded-For`` hop the client
wrote. So a socket handshake trusts ``X-Real-IP`` ONLY when it also carries the secret nginx–backend key
(``X-QLTS-Proxy-Key``, written by ``location /socket.io/`` from ``SOCKET_PROXY_KEY``) and that key matches the configured
one (constant-time). Anything else — key not configured / empty / missing / wrong, or a matching key with a missing /
malformed ``X-Real-IP`` — lands in ONE fixed shared bucket, :data:`SOCKET_UNTRUSTED_BUCKET`. Never the WSGI
remote-address field, never ``X-Forwarded-For``, never the ASGI scope: nothing a client can choose selects a socket bucket
(static lock IP-U2: that field's name appears nowhere in ``app/``).

Single trusted nginx hop only. A multi-proxy topology (CDN→nginx→backend) would make X-Real-IP the CDN IP — revisit
then. ``request.client.host`` / the XFF fallback of HTTP stay as they were (debt "S-IP2", owner question 6).
"""
from __future__ import annotations

import hmac
import ipaddress
from enum import Enum
from typing import Mapping, Optional, Tuple

from starlette.requests import Request

#: Fixed shared rate-limit bucket of every socket handshake WITHOUT a valid proxy proof (owner W3, 16-12-2026). Not a valid
#: IP address, so it can never coincide with the bucket of a real address (IP-6 drops every non-IP value).
SOCKET_UNTRUSTED_BUCKET = "untrusted-proxy"

#: WSGI-style key under which Engine.IO exposes the ``X-QLTS-Proxy-Key`` request header.
PROXY_KEY_ENVIRON = "HTTP_X_QLTS_PROXY_KEY"
#: WSGI-style key of ``X-Real-IP`` (Engine.IO joins repeated headers with a comma — rejected by :func:`_valid_ip`).
REAL_IP_ENVIRON = "HTTP_X_REAL_IP"


class ProxyProof(str, Enum):
    """Outcome of checking a socket handshake's proxy proof. Only ``OK`` makes ``X-Real-IP`` trusted."""

    OK = "ok"
    UNCONFIGURED = "unconfigured"
    MISSING = "missing"
    MISMATCH = "mismatch"
    REAL_IP_INVALID = "real_ip_invalid"


def _valid_ip(value: Optional[str]) -> Optional[str]:
    """IP-6: the stripped value when it is ONE valid IPv4 / IPv6 address, else ``None`` (empty, comma-joined, garbage,
    non-string)."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or "," in candidate:
        return None
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return candidate


def check_proxy_key(presented: Optional[str], configured: Optional[str]) -> ProxyProof:
    """IP-9 / O5: never trust when the server has no key (``None`` or empty) — checked BEFORE any comparison, so an empty
    configured key can never "match" an empty presented one. The comparison is constant-time (``hmac.compare_digest``)."""
    if not configured:
        return ProxyProof.UNCONFIGURED
    if not presented:
        return ProxyProof.MISSING
    try:
        same = hmac.compare_digest(str(presented).encode("utf-8"), str(configured).encode("utf-8"))
    except Exception:  # an odd type / encoding at this new fence ⇒ a wrong key, never an exception (CLAUDE.md §6)
        same = False
    return ProxyProof.OK if same else ProxyProof.MISMATCH


def resolve_client_ip(
    real_ip: Optional[str],
    forwarded_for: Optional[str],
    peer: Optional[str],
    *,
    proof: Optional[ProxyProof] = None,
) -> str:
    """THE core (IP-4).

    ``proof is None`` — HTTP: no key required; ``X-Real-IP`` (when a valid IP) → first ``X-Forwarded-For`` hop → TCP peer
    → ``"unknown"``. "When a valid IP" is the deliberate exception to "HTTP unchanged" — see :func:`get_client_ip`.

    ``proof`` given — Socket.IO: ONLY ``X-Real-IP`` and ONLY when ``proof`` is ``OK``; everything else ⇒
    :data:`SOCKET_UNTRUSTED_BUCKET`. ``forwarded_for`` / ``peer`` are never read on this path."""
    if proof is not None:
        if proof is not ProxyProof.OK:
            return SOCKET_UNTRUSTED_BUCKET
        return _valid_ip(real_ip) or SOCKET_UNTRUSTED_BUCKET
    real = _valid_ip(real_ip)
    if real:
        return real
    if forwarded_for:
        first = forwarded_for.split(",", 1)[0].strip()
        if first:
            return first
    if peer:
        return peer
    return "unknown"


def get_client_ip(request: Request) -> str:
    """Return the real client IP for per-IP rate limits / hashing (HTTP — signature and callers unchanged; behaviour
    unchanged EXCEPT the one case below).

    Prefer ``X-Real-IP`` (nginx sets it to ``$remote_addr`` at server level and OVERWRITES any client-supplied value), so
    it is NOT spoofable through nginx. Fall back to the first ``X-Forwarded-For`` hop (nginx APPENDS, so the first hop is
    client-controlled — only reached when X-Real-IP is absent, i.e. no nginx in front), then ``request.client.host``.

    NGOẠI LỆ CÓ CHỦ Ý của "đường HTTP giữ nguyên" (Codex rà mã S-SD + S-IP lượt 1, K3; owner chọn "giữ bản mới, ghi ngoại
    lệ" — Q2 của ``QUYET-DINH-OWNER-SAU-CODEX-MA-S-SD-S-IP-2026-12-17.md``, 17-12-2026): ``X-Real-IP`` khác rỗng nhưng
    KHÔNG phải MỘT địa chỉ IP hợp lệ (chữ, hai giá trị nối bằng dấu phẩy, số ngoài dải…) — bản trước gói (``00c04533``)
    trả NGUYÊN chuỗi ấy (đã cắt khoảng trắng) làm địa chỉ người gửi (khoá bộ đếm giới hạn / băm); nay bỏ qua và lùi xuống
    chặng đầu ``X-Forwarded-For`` → đầu kia TCP. Lý do: (1) chỉ
    lộ khi KHÔNG có nginx đứng trước (máy dev / gọi thẳng cổng backend) — qua nginx, ``X-Real-IP`` luôn bị ghi đè bằng
    ``$remote_addr``, một IP hợp lệ; (2) không mở đường giả mạo mới — không có nginx thì cả hai header vốn đều do người
    gửi đặt; (3) HTTP và bắt tay socket dùng CHUNG một phép kiểm địa chỉ (``_valid_ip``, CLAUDE.md §7). Khoá hành vi:
    ``tests/unit/test_client_ip_helper.py::test_ip_u1b_http_bo_qua_x_real_ip_meo``."""
    return resolve_client_ip(
        request.headers.get("x-real-ip"),
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )


def get_socket_client_ip(environ: Mapping, configured_key: Optional[str]) -> Tuple[str, ProxyProof]:
    """Socket.IO handshake: ``(bucket id, proof)``. Reads EXACTLY two keys of ``environ`` — the proxy key and
    ``X-Real-IP``. NOT the remote-address field, NOT ``HTTP_X_FORWARDED_FOR``, NOT ``asgi.scope`` (IP-10)."""
    proof = check_proxy_key(environ.get(PROXY_KEY_ENVIRON), configured_key)
    ip = resolve_client_ip(environ.get(REAL_IP_ENVIRON), None, None, proof=proof)
    if proof is ProxyProof.OK and ip == SOCKET_UNTRUSTED_BUCKET:
        proof = ProxyProof.REAL_IP_INVALID
    return ip, proof
