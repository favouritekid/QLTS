"""Hotfix R8 (Phase 3 close-out): anchor tests for the XFF-aware
``get_client_ip`` helper.

The helper underpins the ``100/day`` per-IP slowapi cap on the
public magic-link consume endpoints (both the legacy
``/api/admissions/confirm/{token}`` and the new v2
``/api/v2/admissions/magic-link/{action}/{token}``). Behind nginx in
production, ``request.client.host`` is the nginx container IP for
every candidate, so a naive helper collapses the per-IP cap to a
single bucket shared across all real clients.
"""
from __future__ import annotations

import ast
import contextlib
import secrets
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from structlog.testing import capture_logs

from app import socket_manager as sm
from app.core import client_ip as cip
from app.core.client_ip import (
    SOCKET_UNTRUSTED_BUCKET,
    ProxyProof,
    get_client_ip,
    get_socket_client_ip,
)
from tests._khoa_proxy_thu import NHAN_KHOA_PROXY, tra_khoa_proxy


def _make_request(*, xff: str | None = None, client_host: str | None = None):
    """Build a minimal Starlette-shaped Request mock for the helper.

    The helper only touches ``request.headers.get`` and ``request.client.host``
    — so a SimpleNamespace with those two attributes is enough.
    """
    headers = {}
    if xff is not None:
        headers["x-forwarded-for"] = xff
    client = SimpleNamespace(host=client_host) if client_host is not None else None
    return SimpleNamespace(headers=headers, client=client)


def test_returns_first_hop_when_xff_set():
    """X-Forwarded-For: 1.2.3.4 → 1.2.3.4 (not the nginx hop)."""
    req = _make_request(xff="1.2.3.4", client_host="172.18.0.5")
    assert get_client_ip(req) == "1.2.3.4"


def test_returns_first_hop_when_xff_chain():
    """X-Forwarded-For: <client>, <proxy>, <proxy> → first hop wins.

    Per RFC 7239 / nginx ``$proxy_add_x_forwarded_for`` semantics the
    leftmost entry is the original client. Critical for rate-limit
    keying so the cap really counts per-candidate.
    """
    req = _make_request(xff="203.0.113.10, 10.0.0.1, 10.0.0.2", client_host="172.18.0.5")
    assert get_client_ip(req) == "203.0.113.10"


def test_strips_whitespace_around_first_hop():
    """X-Forwarded-For: '  203.0.113.10 , 10.0.0.1' → '203.0.113.10'."""
    req = _make_request(xff="  203.0.113.10 , 10.0.0.1", client_host=None)
    assert get_client_ip(req) == "203.0.113.10"


def test_falls_back_to_client_host_when_xff_missing():
    """No X-Forwarded-For → ``request.client.host`` (test bench / direct hit)."""
    req = _make_request(xff=None, client_host="10.0.0.99")
    assert get_client_ip(req) == "10.0.0.99"


def test_falls_back_to_client_host_when_xff_empty():
    """Empty X-Forwarded-For header → ``request.client.host``."""
    req = _make_request(xff="", client_host="10.0.0.99")
    assert get_client_ip(req) == "10.0.0.99"


def test_returns_unknown_when_no_client_and_no_xff():
    """Defensive: missing both → 'unknown' (no AttributeError)."""
    req = _make_request(xff=None, client_host=None)
    assert get_client_ip(req) == "unknown"


def test_returns_unknown_when_xff_only_commas_and_spaces():
    """Pathological header → falls through to client fallback."""
    req = _make_request(xff="   ,   ", client_host="10.0.0.99")
    # First split[0] = "   " → strip = "" → falsy → fall through
    assert get_client_ip(req) == "10.0.0.99"


# --------------------------------------------------------------------------- #
# S-IP (owner W3, 16-12-2026): MỘT lõi, hai lớp bọc. HTTP giữ nguyên hợp đồng (không đòi khoá — IP-12) NGOẠI TRỪ MỘT
# ngoại lệ có chủ ý: ``X-Real-IP`` khác rỗng nhưng sai định dạng IP thì BỊ BỎ QUA (lùi xuống XFF → đầu kia TCP) thay vì được
# trả nguyên chuỗi như bản trước gói (``00c04533``) — owner chốt (Q2, 17-12-2026), khoá bởi
# ``test_ip_u1b_http_bo_qua_x_real_ip_meo``; lý do đầy đủ: docstring ``get_client_ip`` (``app/core/client_ip.py``). Bắt tay
# socket chỉ tin X-Real-IP khi có khoá nginx–máy chủ khớp, còn lại ⇒ MỘT bộ đếm chung cố định. Mỗi ca MỘT bất biến.
# Khoá thử SINH lúc chạy (``secrets``) — không chuỗi khoá cố định nào trong kho.
# --------------------------------------------------------------------------- #
def _req(*, real=None, xff=None, peer=None, khoa=None):
    headers = {}
    if real is not None:
        headers["x-real-ip"] = real
    if xff is not None:
        headers["x-forwarded-for"] = xff
    if khoa is not None:
        headers["x-qlts-proxy-key"] = khoa
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer) if peer is not None else None)


def _lech_ky_tu_cuoi(khoa: str) -> str:
    """Cùng độ dài, khác đúng ký tự cuối."""
    return khoa[:-1] + ("0" if khoa[-1] != "0" else "1")


@pytest.mark.parametrize(
    "real,xff,peer,mong",
    [
        ("203.0.113.9", "198.51.100.1", "172.18.0.5", "203.0.113.9"),
        ("2001:db8::7", "198.51.100.1", "172.18.0.5", "2001:db8::7"),
        (None, "198.51.100.1, 10.0.0.1", "172.18.0.5", "198.51.100.1"),
        (None, None, "172.18.0.5", "172.18.0.5"),
        (None, None, None, "unknown"),
    ],
    ids=["x_real_ip_thang", "x_real_ip_ipv6", "xff_khi_khong_x_real_ip", "dau_kia_tcp", "tat_ca_trong"],
)
def test_ip_u1a_http_thu_tu_tin_x_real_ip_roi_xff_roi_dau_kia(real, xff, peer, mong):
    """IP-5 (HTTP): ``X-Real-IP`` → chặng đầu ``X-Forwarded-For`` → đầu kia TCP → ``"unknown"``."""
    assert get_client_ip(_req(real=real, xff=xff, peer=peer)) == mong


@pytest.mark.parametrize(
    "real",
    ["khong-phai-ip", "203.0.113.9, 203.0.113.10", "", "   ", "203.0.113.999"],
    ids=["chu", "dau_phay_hai_header_noi", "rong", "khoang_trang", "ngoai_dai"],
)
def test_ip_u1b_http_bo_qua_x_real_ip_meo(real):
    """IP-6: ``X-Real-IP`` không phải MỘT địa chỉ IP hợp lệ (Engine.IO nối hai header trùng tên bằng dấu phẩy) bị bỏ qua —
    HTTP lùi xuống bước sau (chặng đầu XFF).

    NGOẠI LỆ CÓ CHỦ Ý của "đường HTTP giữ nguyên" (Codex K3; owner chọn "giữ bản mới, ghi ngoại lệ" — Q2 của
    ``QUYET-DINH-OWNER-SAU-CODEX-MA-S-SD-S-IP-2026-12-17.md``, 17-12-2026): bản trước gói (``00c04533``) trả NGUYÊN chuỗi
    sai định dạng (khác rỗng) làm địa chỉ; ca ``chu`` / ``dau_phay_hai_header_noi`` / ``ngoai_dai`` khoá hành vi MỚI. Chỉ
    lộ khi không có nginx đứng trước — qua nginx, ``X-Real-IP`` luôn bị ghi đè bằng ``$remote_addr``. Lý do đầy đủ:
    docstring ``get_client_ip`` (``app/core/client_ip.py``)."""
    assert get_client_ip(_req(real=real, xff="198.51.100.1", peer="172.18.0.5")) == "198.51.100.1"


@pytest.mark.parametrize("real", ["203.0.113.9", "2001:db8::7", "  203.0.113.9  "], ids=["ipv4", "ipv6", "khoang_trang"])
def test_ip_u1c_http_va_socket_cung_mot_ket_qua_khi_khoa_khop(real):
    """IP-4 (§7, một lõi): khoá khớp + ``X-Real-IP`` hợp lệ ⇒ ``get_client_ip(request)`` ĐÚNG BẰNG kết quả của bắt tay socket."""
    khoa = secrets.token_hex(32)
    http = get_client_ip(_req(real=real, xff="198.51.100.1", peer="172.18.0.5", khoa=khoa))
    environ = {
        "HTTP_X_REAL_IP": real,
        "HTTP_X_FORWARDED_FOR": "198.51.100.1",
        "HTTP_X_QLTS_PROXY_KEY": khoa,
    }
    assert http == get_socket_client_ip(environ, khoa)[0] == real.strip()


def test_ip_u1d_http_khong_doi_khoa():
    """IP-12: HTTP có ``X-Real-IP`` hợp lệ, KHÔNG header khoá ⇒ vẫn trả ``X-Real-IP`` (SSR gọi thẳng backend, không qua
    nginx) — không trả bộ đếm chung."""
    assert get_client_ip(_req(real="203.0.113.9", xff="198.51.100.1", peer="172.18.0.5")) == "203.0.113.9"


def test_ip_u2_khong_doc_truong_dia_chi_wsgi_trong_app():
    """IP-4 (tĩnh): 0 lần tên trường địa chỉ WSGI cố định của Engine.IO trong ``app/`` (P-X1: mọi bắt tay chung một giá trị)."""
    goc = Path(sm.__file__).parent
    ten = "REMOTE" + "_ADDR"
    sai = [p.relative_to(goc).as_posix() for p in sorted(goc.rglob("*.py")) if ten in p.read_text(encoding="utf-8")]
    assert sai == [], sai


def test_ip_u2_connect_chon_bo_dem_qua_get_socket_client_ip():
    """IP-4 (tĩnh, dây nối): handler ``connect`` gọi ``get_socket_client_ip`` — không tự dựng địa chỉ."""
    cay = ast.parse(Path(sm.__file__).read_text(encoding="utf-8"))
    ham = [n for n in ast.walk(cay) if isinstance(n, ast.AsyncFunctionDef) and n.name == "connect"]
    assert len(ham) == 1, "HẠ TẦNG: không thấy đúng MỘT handler connect"
    goi = {n.func.id for n in ast.walk(ham[0]) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "get_socket_client_ip" in goi, sorted(goi)


@contextlib.contextmanager
def _san_xuat(khoa):
    """Production, cổng cưỡng chế ĐÓNG (``connect`` từ chối NGAY sau phần chọn bộ đếm + cảnh báo — không chạm Redis / CSDL),
    sổ cảnh báo của tiến trình sạch."""
    with patch.object(sm, "is_prod", True), \
            patch.object(sm, "_untrusted_proxy_warned", set()), \
            patch.object(sm.settings, "SOCKET_PROXY_KEY", khoa), \
            patch.object(sm, "_socket_gate", sm.SocketEnforcementGate()):
        yield


async def _connect_bi_tu_choi(environ):
    with contextlib.suppress(Exception):
        await sm.connect("sid-ip-u3", environ, None)


@pytest.mark.asyncio
async def test_ip_u3a_canh_bao_moi_ly_do_mot_lan_moi_tien_trinh():
    """IP-7: production; ba lần ``connect`` thiếu khoá + một lần sai khoá ⇒ ĐÚNG hai dòng ``socket.proxy_proof_untrusted``
    (``missing`` ×1, ``mismatch`` ×1) — không ngập log khi nginx cũ còn chạy."""
    khoa = secrets.token_hex(32)
    with _san_xuat(khoa), capture_logs() as cap:
        for _ in range(3):
            await _connect_bi_tu_choi({"HTTP_X_REAL_IP": "203.0.113.9"})
        await _connect_bi_tu_choi({"HTTP_X_REAL_IP": "203.0.113.9", "HTTP_X_QLTS_PROXY_KEY": _lech_ky_tu_cuoi(khoa)})
    ly_do = [d.get("reason") for d in cap if d.get("action") == "socket.proxy_proof_untrusted"]
    assert ly_do == ["missing", "mismatch"], ly_do


#: Trường structlog chuẩn được phép đi kèm (ngoài hai trường của chính dòng cảnh báo).
_TRUONG_CHUAN_LOG = {"event", "log_level", "level", "timestamp", "logger"}


@pytest.mark.asyncio
async def test_ip_u3b_dong_canh_bao_chi_mang_ly_do():
    """IP-8: dòng cảnh báo chỉ có ``action`` + ``reason`` (cộng trường chuẩn); không mang khoá thử, không mang địa chỉ nào
    của ``environ``."""
    khoa = secrets.token_hex(32)
    sai_khoa = _lech_ky_tu_cuoi(khoa)
    dia_chi = ("203.0.113.9", "198.51.100.2", "192.0.2.44")
    environ = {
        "HTTP_X_REAL_IP": dia_chi[0],
        "HTTP_X_FORWARDED_FOR": dia_chi[1],
        "REMOTE" + "_ADDR": dia_chi[2],
        "HTTP_X_QLTS_PROXY_KEY": sai_khoa,
    }
    with _san_xuat(khoa), capture_logs() as cap:
        await _connect_bi_tu_choi(environ)
    dong = [d for d in cap if d.get("action") == "socket.proxy_proof_untrusted"]
    assert len(dong) == 1, "HẠ TẦNG: không có đúng một dòng cảnh báo"
    lo = [i for i, x in enumerate((khoa, sai_khoa) + dia_chi) if x in repr(dong[0])]
    assert (sorted(set(dong[0]) - _TRUONG_CHUAN_LOG), lo) == (["action", "reason"], []), sorted(dong[0])


def test_ip_u3c_log_socket_khong_mang_dia_chi():
    """IP-8 (tĩnh): không lời gọi ``log.*`` nào trong ``connect`` / ``check_rate_limit`` có đối số từ khoá ``client_ip``."""
    cay = ast.parse(Path(sm.__file__).read_text(encoding="utf-8"))
    sai = []
    for ten in ("connect", "check_rate_limit"):
        ham = [n for n in ast.walk(cay) if isinstance(n, ast.AsyncFunctionDef) and n.name == ten]
        assert len(ham) == 1, "HẠ TẦNG: không thấy đúng MỘT hàm %s" % ten
        sai += [
            "%s:%d" % (ten, n.lineno) for n in ast.walk(ham[0])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "log"
            and any(k.arg == "client_ip" for k in n.keywords)
        ]
    assert sai == [], sai


def test_ip_u5a_khoa_khop_thi_tin_x_real_ip():
    """IP-9: khoá khớp ⇒ ``OK`` và bộ đếm là ``X-Real-IP``."""
    khoa = secrets.token_hex(32)
    environ = {"HTTP_X_REAL_IP": "203.0.113.9", "HTTP_X_QLTS_PROXY_KEY": khoa}
    assert get_socket_client_ip(environ, khoa) == ("203.0.113.9", ProxyProof.OK)


@pytest.mark.parametrize("gui", [None, ""], ids=["khong_header", "header_rong"])
def test_ip_u5b_thieu_khoa_thi_bo_dem_chung(gui):
    """IP-10 (thiếu): không header khoá / header rỗng ⇒ ``MISSING`` ⇒ bộ đếm chung."""
    khoa = secrets.token_hex(32)
    environ = {"HTTP_X_REAL_IP": "203.0.113.9"}
    if gui is not None:
        environ["HTTP_X_QLTS_PROXY_KEY"] = gui
    assert get_socket_client_ip(environ, khoa) == (SOCKET_UNTRUSTED_BUCKET, ProxyProof.MISSING)


def test_ip_u5c_sai_khoa_thi_bo_dem_chung():
    """IP-10 (sai): khoá cùng độ dài, khác ký tự cuối ⇒ ``MISMATCH`` ⇒ bộ đếm chung."""
    khoa = secrets.token_hex(32)
    environ = {"HTTP_X_REAL_IP": "203.0.113.9", "HTTP_X_QLTS_PROXY_KEY": _lech_ky_tu_cuoi(khoa)}
    assert get_socket_client_ip(environ, khoa) == (SOCKET_UNTRUSTED_BUCKET, ProxyProof.MISMATCH)


@pytest.mark.parametrize(
    "cau_hinh,gui",
    [("", ""), ("", "khoa-client-tu-gui"), (None, "")],
    ids=["rong_va_client_gui_rong", "rong_va_client_gui_khoa", "none_va_client_gui_rong"],
)
def test_ip_u5d_may_chu_chua_co_khoa_thi_khong_bao_gio_tin(cau_hinh, gui):
    """IP-9 + O5: khoá cấu hình rỗng / ``None`` ⇒ ``UNCONFIGURED`` ⇒ bộ đếm chung — kể cả khi client gửi đúng chuỗi rỗng
    (so sánh rỗng với rỗng KHÔNG được thành "khớp")."""
    environ = {"HTTP_X_REAL_IP": "203.0.113.9", "HTTP_X_QLTS_PROXY_KEY": gui}
    assert get_socket_client_ip(environ, cau_hinh) == (SOCKET_UNTRUSTED_BUCKET, ProxyProof.UNCONFIGURED)


@pytest.mark.parametrize("ca", ["thieu", "sai", "chua_cau_hinh"])
def test_ip_u5e_khong_chung_minh_thi_khong_doc_nguon_nao_khac(ca):
    """IP-10 (nguồn): ``environ`` có bốn địa chỉ KHÁC nhau ở trường WSGI, ``X-Forwarded-For``, ``asgi.scope`` và
    ``X-Real-IP`` mà khoá thiếu / sai / chưa cấu hình ⇒ kết quả ĐÚNG BẰNG bộ đếm chung (không nguồn nào được đọc)."""
    khoa = secrets.token_hex(32)
    environ = {
        "REMOTE" + "_ADDR": "192.0.2.1",
        "HTTP_X_FORWARDED_FOR": "198.51.100.2",
        "asgi.scope": {"client": ("198.51.100.3", 40000)},
        "HTTP_X_REAL_IP": "203.0.113.4",
    }
    cau_hinh = khoa
    if ca == "sai":
        environ["HTTP_X_QLTS_PROXY_KEY"] = _lech_ky_tu_cuoi(khoa)
    elif ca == "chua_cau_hinh":
        environ["HTTP_X_QLTS_PROXY_KEY"] = khoa
        cau_hinh = ""
    assert get_socket_client_ip(environ, cau_hinh)[0] == SOCKET_UNTRUSTED_BUCKET


@pytest.mark.parametrize(
    "real",
    [None, "", "khong-phai-ip", "203.0.113.4, 203.0.113.5"],
    ids=["khong_header", "rong", "chu", "dau_phay"],
)
def test_ip_u5f_khoa_khop_ma_x_real_ip_meo_thi_bo_dem_chung(real):
    """IP-10 (khoá khớp, IP méo): KHÔNG lùi về ``X-Forwarded-For`` / trường WSGI — bộ đếm chung + lý do ``real_ip_invalid``."""
    khoa = secrets.token_hex(32)
    environ = {"HTTP_X_FORWARDED_FOR": "198.51.100.2", "REMOTE" + "_ADDR": "192.0.2.1", "HTTP_X_QLTS_PROXY_KEY": khoa}
    if real is not None:
        environ["HTTP_X_REAL_IP"] = real
    assert get_socket_client_ip(environ, khoa) == (SOCKET_UNTRUSTED_BUCKET, ProxyProof.REAL_IP_INVALID)


def test_ip_u5g_so_khoa_bang_phep_so_hang_thoi_gian():
    """IP-9 (tĩnh): ``check_proxy_key`` gọi ``hmac.compare_digest``; không phép so ``==`` / ``!=`` nào chạm tham số khoá
    (kết quả như nhau nên chỉ khoá tĩnh bắt được phép so thường)."""
    cay = ast.parse(Path(cip.__file__).read_text(encoding="utf-8"))
    ham = [n for n in ast.walk(cay) if isinstance(n, ast.FunctionDef) and n.name == "check_proxy_key"]
    assert len(ham) == 1, "HẠ TẦNG: không thấy đúng MỘT hàm check_proxy_key"
    tham_so = {a.arg for a in ham[0].args.args}
    goi = {ast.unparse(n.func) for n in ast.walk(ham[0]) if isinstance(n, ast.Call)}
    so_thuong = [
        ast.unparse(n) for n in ast.walk(ham[0])
        if isinstance(n, ast.Compare) and any(isinstance(o, (ast.Eq, ast.NotEq)) for o in n.ops)
        and any(isinstance(x, ast.Name) and x.id in tham_so for x in ast.walk(n))
    ]
    assert ("hmac.compare_digest" in goi, so_thuong) == (True, []), (sorted(goi), so_thuong)


@pytest.mark.parametrize("nhan", NHAN_KHOA_PROXY)
def test_ip_u6_validator_khoa_proxy_cua_settings(nhan):
    """IP-13 (backend): rỗng / ≥ 64 hex thường ⇒ hợp lệ; thiếu ký tự, chữ ngoài hex, chữ HOA, dấu cách thừa, chuỗi giữ chỗ
    ⇒ lỗi. Bảng chung với K-EQ (``tests/_khoa_proxy_thu.py``)."""
    from pydantic import ValidationError

    from app.config import Settings

    gia_tri, hop_le = tra_khoa_proxy(nhan)
    try:
        Settings(APP_ENV="development", SOCKET_PROXY_KEY=gia_tri)
        nhan_duoc = True
    except ValidationError:
        nhan_duoc = False
    assert nhan_duoc is hop_le, nhan
