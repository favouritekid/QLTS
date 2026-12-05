# tests/security/test_admin_cache_security_keys.py
# -*- coding: utf-8 -*-
"""Gói D — R110 / Q-D18: công cụ quản trị bộ nhớ tạm (``/api/admin/cache``) KHÔNG chạm khoá bảo mật.

Bất biến (tầng chủ sở hữu: ``app/routers/admin/cache.py``, nguồn họ khoá: ``app.database.SECURITY_KEY_PREFIXES`` +
``SECURITY_EXACT_KEYS`` / ``is_security_key``). R111 thêm hai khoá KHỚP CHÍNH XÁC (``zalo:access_token``,
``zalo:refresh_token`` — token OA Zalo của trường): chúng nằm trong cùng các ca tham số hoá theo họ / khoá dưới đây; họ
``zalo:`` KHÔNG bị chặn cả họ (khoá ``zalo:<khác>`` và ``zalo:access_token_x`` vẫn là cache thường).

* B1 — đọc MỘT khoá bảo mật đang tồn tại ⇒ phản hồi Y HỆT khoá vắng (404, cùng thân): không lộ giá trị, không lộ tồn tại.
* B2 — xoá MỘT khoá bảo mật ⇒ phản hồi Y HỆT khoá vắng (404, cùng thân).
* B3 — xoá MỘT khoá bảo mật ⇒ khoá VẪN CÒN, giá trị nguyên (đo bằng client Redis riêng).
* B4 — liệt kê theo mẫu NÀO (kể cả ``*``) cũng không trả khoá bảo mật: lọc theo KẾT QUẢ, không theo mẫu.
* B5 — ``POST /clear`` theo mẫu NÀO cũng không xoá khoá bảo mật (đo bằng client riêng).
* B6 — ``POST /clear`` không ghi tên khoá bảo mật vào ``deleted_keys`` (không lộ tên qua phản hồi).
* B7 — ``GET /patterns`` không gợi ý họ khoá bảo mật.
* U1–U5 — ``is_security_key``: khớp TIỀN TỐ đủ ``:``, không chuỗi con; token Zalo khớp ĐÚNG khoá; bảng hằng = bảng kế
  hoạch (nhóm A §D4 + ``zalo_bot:link:`` + hai khoá token); tên khoá token = tên cổng Zalo thật sự ghi; ``bytes`` xét
  như ``str``; kiểu lạ ⇒ coi là bảo mật (fail-closed).
* Đối chứng (C1–C4, mỗi ca × ba khoá) — khoá cache thường vẫn liệt kê / đọc / xoá / dọn được như trước: tên CHỨA ``session:``
  ở giữa (bắt biến thể khớp chuỗi con), ``zalo:<khác>`` (bắt biến thể chặn cả họ ``zalo:``), ``zalo:access_token_<hậu tố>``
  (bắt biến thể khớp TIỀN TỐ cho token) — cả ba ở tầng HTTP.

Mỗi ca HTTP đi request THẬT qua ASGI (fixture ``client``) bằng tài khoản Admin (``admin_token_headers``); trạng thái
Redis đo bằng ``test_redis_client`` — client RIÊNG trên cùng FakeServer với ứng dụng. Khoá mẫu mang hậu tố ngẫu nhiên
riêng từng ca và được xoá khi ca kết thúc (FakeServer sống suốt tiến trình pytest).

Gói P1 (03-12-2026) thêm:

* R113-a — họ ``pending_login_notif:`` (``pending_login_notif:{uid}:{jti}``: TÊN khoá mang jti, GIÁ TRỊ mang IP + thành phố) vào bảng:
  cùng các ca tham số hoá U1–U3 / B1–B6 / C1–C4 như mọi họ. Thêm P1–P4 gieo ĐÚNG hình dạng thật (LIST JSON qua LPUSH — nơi ghi là
  ``login_history_service``; các ca B gieo chuỗi), B8 (``POST /invalidate/*`` không chạm khoá bảo mật), C5 (đối chứng: ``/invalidate/*``
  vẫn xoá khoá cache thường mà route nhắm tới).
* R118 — ``mlt:`` / ``cft:`` (bộ đếm lượt dò magic-link) CỐ Ý KHÔNG chặn: ``test_r118_*`` khoá quyết định của owner (``is_security_key``
  là ``False``; công cụ quản trị liệt kê và XOÁ được qua HTTP). Ai thêm chúng vào bảng sẽ thấy đỏ ⇒ phải HỎI OWNER.
* AC-1 — ``test_ac1_*`` (AST, không cần Redis): ``app/database.py`` KHÔNG import ``app.gateways``; ``app/core/redis_keys.py`` là mô-đun
  trung lập (không import gì); hai tên khoá token Zalo chỉ được viết thành chuỗi ở MỘT nơi trong ``app/``.
"""
import ast
import json
import uuid
from pathlib import Path

import pytest
import pytest_asyncio

from app.database import (
    ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES,
    SECURITY_EXACT_KEYS,
    SECURITY_KEY_PREFIXES,
    is_admin_cache_protected_key,
    is_security_key,
)
from app.gateways.zalo import ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY
from app.services.magic_link_rate_limit import _key as khoa_dem_magic_link

pytestmark = pytest.mark.security

BACKEND = Path(__file__).resolve().parents[2]  # tests/security/<tệp> → Backend_FastAPI/

URL_KHOA = "/api/admin/cache/keys"
URL_DON = "/api/admin/cache/clear"
URL_MAU = "/api/admin/cache/patterns"
GIA_TRI = "gia-tri-bao-mat-d18-khong-duoc-lo"
GIA_TRI_CACHE = "gia-tri-cache-thuong-d18"

#: Bảng họ khoá bảo mật theo kế hoạch bản 3.1 §4 D4 "Nhóm A" + ``zalo_bot:link:`` (R110 / K4). Đổi bảng ⇒ sửa CẢ hằng
#: ``SECURITY_KEY_PREFIXES`` LẪN bảng này (và bảng bàn giao) trong cùng lượt.
#: Lượt D4b-1 (R133-2): ``pending_login_notif:`` RỜI bảng này (không còn ai ghi ⇒ không định tuyến) nhưng công cụ quản trị VẪN
#: chặn khoá cũ còn sót (R113-a) — xem ``HO_CU_VAN_CHAN``.
HO_BAO_MAT_KE_HOACH = (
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

#: Họ CŨ công cụ quản trị VẪN chặn dù đã rời bảng định tuyến (R113-a + R133-2): tên khoá mang jti, giá trị mang IP + thành phố.
#: Đổi bảng ⇒ sửa CẢ ``ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES`` LẪN bảng này.
HO_CU_VAN_CHAN = ("pending_login_notif:",)

#: Khoá KHỚP CHÍNH XÁC (R111): token OA Zalo của trường. Bảng ĐỘC LẬP của test — viết thẳng chuỗi, KHÔNG lấy từ
#: ``ZALO_*_KEY`` / ``SECURITY_EXACT_KEYS`` (nếu lấy từ nguồn ứng dụng thì biến thể làm hụt một khoá trong nguồn ấy cũng làm
#: hụt luôn phép kiểm). Đổi bảng ⇒ sửa CẢ ``SECURITY_EXACT_KEYS`` (qua hằng của cổng Zalo) LẪN bảng này.
KHOA_CHINH_XAC_KE_HOACH = (
    "zalo:access_token",
    "zalo:refresh_token",
)

#: Mỗi họ một khoá mẫu (dạng như mã ghi thật); Zalo hai dạng — con trỏ theo người và mã đang sống (K4). Hai khoá token Zalo
#: là khoá CỐ ĐỊNH (không hậu tố; ``format`` bỏ qua ``{u}``) — đúng tên cổng Zalo ghi.
#: ``{u}`` = hậu tố riêng của ca (không bao giờ trùng định danh thật của fixture khác).
KHUON_KHOA_BAO_MAT = {
    "session": "session:d18-{u}",
    "blacklist": "blacklist:d18-{u}",
    "user_blacklist": "user_blacklist:d18{u}",
    "reset_gen": "reset_gen:d18{u}",
    "mfa_used": "mfa_used:d18-{u}",
    "totp_used": "totp_used:d18{u}",
    "mfa_setup": "mfa_setup:d18{u}",
    "mfa_attempts": "mfa_attempts:d18{u}",
    "refresh_fail": "refresh_fail:d18{u}",
    "zalo_con_tro": "zalo_bot:link:user:d18{u}",
    "zalo_ma": "zalo_bot:link:D18{U}",
    "zalo_access_token": "zalo:access_token",
    "zalo_refresh_token": "zalo:refresh_token",
    # R113-a: dạng ``pending_login_notif:{uid}:{jti}``. Ca B gieo CHUỖI (để dùng chung ``tao_khoa``); hình dạng THẬT (LIST JSON) ở P1–P4.
    "pending_login_notif": "pending_login_notif:9{u}:d18jti{u}",
}
HO_MAU = sorted(KHUON_KHOA_BAO_MAT)

#: Mẫu liệt kê / dọn — mọi mẫu đều KHỚP khoá bảo mật ở tầng Redis; bộ lọc theo mẫu (thay vì theo kết quả) hụt ít nhất
#: một trong số này. ``zalo:*`` khớp hai khoá token Zalo (R111) mà KHÔNG khớp ``zalo_bot:*``. ``pending_login_notif:*`` /
#: ``p?nding_login_notif:*`` (R113-a) khớp họ thông báo đăng nhập đang chờ — không mẫu nào ở trên khớp nó ngoài ``*``, ``*:*``, ``*d18*``.
MAU_LIET_KE = [
    "*",
    "*:*",
    "session:*",
    "s?ssion:*",
    "[bmrstuz]*",
    "zalo_bot:*",
    "zalo:*",
    "*d18*",
    "pending_login_notif:*",
    "p?nding_login_notif:*",
]
CHE_DO_DON = {
    "tat_ca": ["*"],
    "moi_khoa_co_hai_cham": ["*:*"],
    "ho_phien_tuong_minh": ["session:*", "blacklist:*", "user_blacklist:*"],
    "mau_ky_tu_dai_dien": ["s?ssion:*", "[mrtz]*"],
    "ho_mfa_zalo_reset": ["mfa_setup:*", "mfa_*", "totp_used:*", "zalo_bot:*", "reset_gen:*", "refresh_fail:*"],
    # R111: mẫu = TÊN KHOÁ token đúng nguyên văn, và họ ``zalo:*`` — đường xoá bằng tên đầy đủ.
    "ten_khoa_token_zalo": ["zalo:access_token", "zalo:refresh_token", "zalo:*"],
    # R113-a: họ thông báo đăng nhập đang chờ — tên họ đúng nguyên văn và mẫu ký tự đại diện.
    "ho_pending_login_notif": ["pending_login_notif:*", "p?nding_login_notif:*"],
}


def _la_khoa_bao_mat(key: str) -> bool:
    """Phán xét ĐỘC LẬP của test (bảng kế hoạch), KHÔNG dùng ``app.database.is_security_key``: ca HTTP mà phán bằng chính
    hàm của ứng dụng thì biến thể làm hụt một họ trong hàm ấy cũng làm hụt luôn phép kiểm ⇒ xanh giả."""
    # D4b-1: phán xét của CÔNG CỤ QUẢN TRỊ — gồm cả họ cũ vẫn chặn (``HO_CU_VAN_CHAN``, R113-a), không phải của định tuyến.
    return key.startswith(HO_BAO_MAT_KE_HOACH + HO_CU_VAN_CHAN) or key in KHOA_CHINH_XAC_KE_HOACH


def _khoa(ho: str, u: str) -> str:
    return KHUON_KHOA_BAO_MAT[ho].format(u=u, U=u.upper())


#: Khoá cache THƯỜNG dùng làm đối chứng ở tầng HTTP. Mỗi kiểu bắt MỘT biến thể sai của ``is_security_key``:
#: * ``chua_session_o_giua`` — CHỨA ``session:`` ở GIỮA ⇒ biến thể "khớp chuỗi con" ẩn / khoá nhầm khoá này;
#: * ``zalo_khac`` — họ ``zalo:`` nhưng KHÔNG phải hai khoá token ⇒ biến thể "chặn cả họ ``zalo:``" khoá nhầm;
#: * ``zalo_token_hau_to`` — đứng sau tên khoá token một hậu tố ⇒ biến thể "khớp TIỀN TỐ cho token" khoá nhầm;
#: * ``pending_hau_to`` (R113-a) — ``pending_login_notifx:…``: tên họ thêm một ký tự TRƯỚC dấu ``:`` ⇒ biến thể khớp tiền tố THIẾU dấu
#:   ``:`` (``"pending_login_notif"``) khoá nhầm khoá này.
KIEU_KHOA_DOI_CHUNG = {
    "chua_session_o_giua": "d18_doi_chung:session:{u}",
    "zalo_khac": "zalo:d18khac{u}",
    "zalo_token_hau_to": "zalo:access_token_d18{u}",
    "pending_hau_to": "pending_login_notifx:d18{u}",
}
KIEU_DOI_CHUNG = sorted(KIEU_KHOA_DOI_CHUNG)


def _khoa_cache_thuong(kieu: str, u: str) -> str:
    return KIEU_KHOA_DOI_CHUNG[kieu].format(u=u)


@pytest.fixture
def u() -> str:
    return uuid.uuid4().hex[:10]


@pytest_asyncio.fixture
async def tao_khoa(test_redis_client):
    """Ghi khoá bằng client RIÊNG; xoá hết khi ca kết thúc (kể cả khi ca đỏ)."""
    da_tao = []

    async def _tao(key: str, value: str = GIA_TRI) -> str:
        await test_redis_client.set(key, value, ex=600)
        assert await test_redis_client.get(key) == value  # tiền đề: khoá mẫu thật sự có mặt
        da_tao.append(key)
        return key

    yield _tao
    if da_tao:
        await test_redis_client.delete(*da_tao)


async def _tao_moi_khoa_bao_mat(tao_khoa, u: str) -> list:
    return [await tao_khoa(_khoa(ho, u)) for ho in HO_MAU]


# =============================================================================
# U — is_security_key (một nguồn)
# =============================================================================


#: Họ mẫu thuộc bảng ĐỊNH TUYẾN (mọi họ mẫu trừ họ cũ chỉ còn bị công cụ quản trị chặn).
HO_MAU_DINH_TUYEN = [ho for ho in HO_MAU if not _khoa(ho, "abc123").startswith(HO_CU_VAN_CHAN)]


@pytest.mark.parametrize("ho", HO_MAU_DINH_TUYEN)
def test_u1_is_security_key_nhan_moi_ho_bao_mat(ho):
    assert is_security_key(_khoa(ho, "abc123")) is True


@pytest.mark.parametrize("ho", HO_MAU)
def test_u1b_cong_cu_quan_tri_chan_moi_ho_mau(ho):
    """D4b-1: công cụ quản trị chặn MỌI họ mẫu — họ định tuyến LẪN họ cũ ``pending_login_notif:`` (R113-a)."""
    assert is_admin_cache_protected_key(_khoa(ho, "abc123")) is True


def test_u1c_pending_login_notif_roi_bang_dinh_tuyen():
    """R133-2: không còn ai ghi ⇒ ``pending_login_notif:`` KHÔNG còn là khoá định tuyến sang Redis bảo mật."""
    assert is_security_key(_khoa("pending_login_notif", "abc123")) is False


@pytest.mark.parametrize(
    "key",
    [
        "notsession:x",
        "xsession:1",
        "sessionx:1",
        "session",
        "cache:session:1",
        "user_session:1",
        "blacklisted:1",
        "my_user_blacklist:1",
        "pre_reset_gen:1",
        "mfa_setupx:1",
        "zalo_bot:linkx:1",
        "zalo_bot:ratelimit:link_code:1",
        "zalo_bot:webhook_rl:1",
        "org:all_units_tree",
        "login_attempts:someone",
        "d18_doi_chung:session:abc",
        # R111 — hai khoá token Zalo khớp CHÍNH XÁC: hậu tố / tiền tố lạ / họ ``zalo:`` khác KHÔNG phải khoá bảo mật.
        "zalo:access_token_x",
        "zalo:refresh_token_x",
        "zalo:access_token:1",
        "xzalo:refresh_token",
        "zalo:access",
        "zalo:khac",
        # R113-a — họ ``pending_login_notif:`` khớp TIỀN TỐ ĐỦ ``:``: thiếu ``:`` / hậu tố / tiền tố lạ KHÔNG phải khoá bảo mật.
        "pending_login_notif",
        "pending_login_notifx:1:abc",
        "pending_login_notif_old:1:abc",
        "xpending_login_notif:1:abc",
        "cache:pending_login_notif:1:abc",
    ],
)
def test_u2_is_security_key_khop_tien_to_khong_khop_chuoi_con(key):
    assert is_security_key(key) is False


def test_u3_bang_ho_bao_mat_dung_bang_ke_hoach():
    assert sorted(SECURITY_KEY_PREFIXES) == sorted(HO_BAO_MAT_KE_HOACH)


def test_u3d_bang_ho_cu_van_chan_dung_bang_ke_hoach():
    """D4b-1 (R113-a + R133-2): họ cũ công cụ quản trị vẫn chặn = bảng độc lập."""
    assert sorted(ADMIN_CACHE_LEGACY_PROTECTED_PREFIXES) == sorted(HO_CU_VAN_CHAN)


def test_u3b_bang_khoa_chinh_xac_dung_bang_ke_hoach():
    assert sorted(SECURITY_EXACT_KEYS) == sorted(KHOA_CHINH_XAC_KE_HOACH)


def test_u3c_khoa_token_bao_mat_la_khoa_cong_zalo_that_su_ghi():
    # Khoá mà cổng Zalo GHI (tên ở ``core/redis_keys.py``, cổng tái xuất — cũng là nguồn của ``SECURITY_EXACT_KEYS``) = bảng độc
    # lập: đổi tên khoá mà bảng này không đổi theo ⇒ đỏ, buộc rà lại (không để công cụ quản trị cache lại đọc được khoá token mới).
    assert sorted((ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY)) == sorted(KHOA_CHINH_XAC_KE_HOACH)


@pytest.mark.parametrize(
    "key,ky_vong",
    [
        ("session:abc", True),
        ("zalo_bot:link:ABC123", True),
        ("org:x", False),
        ("zalo:refresh_token", True),
        ("zalo:refresh_token_x", False),
        ("pending_login_notif:1:abc", False),
    ],
)
def test_u4_is_security_key_bytes_xet_nhu_str(key, ky_vong):
    assert is_security_key(key.encode()) is ky_vong


@pytest.mark.parametrize(
    "key,ky_vong",
    [
        ("session:abc", True),
        ("pending_login_notif:1:abc", True),
        ("pending_login_notifx:1:abc", False),
        ("org:x", False),
    ],
)
def test_u4b_is_admin_cache_protected_key_bytes_xet_nhu_str(key, ky_vong):
    """D4b-1: hàm chặn của công cụ quản trị xét ``bytes`` như ``str`` — kể cả họ cũ ``pending_login_notif:``."""
    assert is_admin_cache_protected_key(key.encode()) is ky_vong


@pytest.mark.parametrize("gia_tri", [None, 123, ["session:x"]])
def test_u5_is_security_key_kieu_la_coi_la_bao_mat(gia_tri):
    assert is_security_key(gia_tri) is True


# =============================================================================
# R118 — ``mlt:`` / ``cft:`` CỐ Ý KHÔNG chặn (owner 03-12: như bộ đếm sai mật khẩu, đường gỡ chặn bằng tay)
# =============================================================================
#
# Hai họ là BỘ ĐẾM số lượt dò mã magic-link (``services/magic_link_rate_limit.py``): tên khoá = băm 16 ký tự của token, giá trị = số
# đếm. Xoá = đặt lại lượt dò — owner CHO PHÉP (R118), cùng loại ``login_attempts:``. Các ca dưới đây KHOÁ quyết định ấy: ai thêm
# ``mlt:`` / ``cft:`` vào ``SECURITY_KEY_PREFIXES`` (và cả bảng test) sẽ làm chúng ĐỎ ⇒ phải hỏi owner, không tự sửa test cho xanh.

HO_DEM_TAY = ("mlt", "cft")  # tiền tố = họ + ":"


@pytest.mark.parametrize("ho", HO_DEM_TAY)
def test_r118_u1_khoa_dem_magic_link_khong_phai_khoa_bao_mat(ho):
    assert is_security_key("%s:d18p1abcdef0123" % ho) is False


@pytest.mark.parametrize("ho", HO_DEM_TAY)
def test_r118_u2_khoa_dem_do_ung_dung_dung_khong_phai_khoa_bao_mat(ho):
    # Tên khoá do CHÍNH bộ đếm dựng (băm của token), không phải chuỗi tự viết: đổi dạng khoá mà vẫn mang tiền tố này thì vẫn bị khoá.
    khoa = khoa_dem_magic_link("token-r118-d18", key_namespace="%s:" % ho)
    assert khoa.startswith("%s:" % ho), khoa  # tiền đề: đúng họ
    assert is_security_key(khoa) is False


@pytest.mark.parametrize("ho", HO_DEM_TAY)
async def test_r118_h1_xoa_mot_khoa_dem_qua_http_van_duoc(client, admin_token_headers, test_redis_client, tao_khoa, u, ho):
    key = await tao_khoa("%s:d18p1%s" % (ho, u), "3")
    r = await client.delete("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.exists(key) == 0


@pytest.mark.parametrize("ho", HO_DEM_TAY)
async def test_r118_h2_clear_theo_ho_xoa_khoa_dem(client, admin_token_headers, test_redis_client, tao_khoa, u, ho):
    key = await tao_khoa("%s:d18p1%s" % (ho, u), "3")
    r = await client.post(URL_DON, json={"patterns": ["%s:*" % ho]}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.exists(key) == 0


@pytest.mark.parametrize("ho", HO_DEM_TAY)
async def test_r118_h3_liet_ke_van_thay_khoa_dem(client, admin_token_headers, tao_khoa, u, ho):
    key = await tao_khoa("%s:d18p1%s" % (ho, u), "3")
    r = await client.get(URL_KHOA, params={"pattern": "%s:*" % ho, "limit": 1000}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert key in [k["key"] for k in r.json()], r.text


# =============================================================================
# AC-1 — tách lớp (Codex K6): hạ tầng KHÔNG phụ thuộc cổng ngoài; tên khoá token Zalo một nguồn (AST, không cần Redis)
# =============================================================================


def _doc_cay(duong_dan: Path) -> ast.AST:
    return ast.parse(duong_dan.read_text(encoding="utf-8"))


def _module_duoc_import(cay: ast.AST, goi_cua_tep: str) -> list:
    """Mọi tên module mà cây ``cay`` import — KỂ CẢ import nằm trong hàm, import tương đối (``from .x import``) và dạng ``from <gói> import <con>``.

    ``goi_cua_tep`` = tên gói chứa tệp (``database.py`` ở ``app/`` ⇒ ``"app"``), để đổi import tương đối thành tên tuyệt đối.
    """
    ds = []
    for nut in ast.walk(cay):
        if isinstance(nut, ast.Import):
            ds.extend(a.name for a in nut.names)
        elif isinstance(nut, ast.ImportFrom):
            goc = nut.module or ""
            if nut.level:
                phan = goi_cua_tep.split(".")
                co_so = ".".join(phan[: len(phan) - (nut.level - 1)])
                goc = co_so + ("." + goc if goc else "")
            ds.append(goc)
            ds.extend(goc + "." + a.name for a in nut.names)
    return ds


def test_ac1_database_khong_import_gateways():
    cay = _doc_cay(BACKEND / "app" / "database.py")
    lo = sorted(m for m in _module_duoc_import(cay, "app") if m == "app.gateways" or m.startswith("app.gateways."))
    # import động qua chuỗi (``importlib.import_module("app.gateways.zalo")``) cũng là phụ thuộc
    lo += sorted(
        "chuoi:" + n.value
        for n in ast.walk(cay)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and (n.value == "app.gateways" or n.value.startswith(("app.gateways.", ".gateways")))
    )
    assert lo == [], lo


def test_ac1_redis_keys_la_mo_dun_trung_lap():
    cay = _doc_cay(BACKEND / "app" / "core" / "redis_keys.py")
    nhap = [ast.unparse(n) for n in ast.walk(cay) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert nhap == [], nhap


#: Viết thẳng chuỗi (KHÔNG lấy từ ``redis_keys``): đây là bảng ĐỘC LẬP để quét xem chuỗi có bị chép ra nơi thứ hai không.
HAI_KHOA_TOKEN_ZALO = ("zalo:access_token", "zalo:refresh_token")


def test_ac1_ten_khoa_token_zalo_chi_viet_o_mot_noi():
    nguon = BACKEND / "app" / "core" / "redis_keys.py"
    lo = []
    for tep in sorted((BACKEND / "app").rglob("*.py")):
        if tep == nguon:
            continue
        for n in ast.walk(_doc_cay(tep)):
            if isinstance(n, ast.Constant) and n.value in HAI_KHOA_TOKEN_ZALO:
                lo.append("%s:%d" % (tep.relative_to(BACKEND).as_posix(), n.lineno))
    assert lo == [], lo


# =============================================================================
# B — request THẬT qua /api/admin/cache bằng Admin
# =============================================================================


async def _phan_hoi_khoa_vang(client, headers, method: str, key: str, u: str):
    """Phản hồi THẬT của đường "khoá không tồn tại" (khoá THƯỜNG vắng, không đi nhánh bảo mật), tên khoá đổi thành ``key``.

    So với nhánh vắng THẬT — không so với chính khoá bảo mật sau khi xoá (cả hai cùng nhánh bảo mật ⇒ biến thể đổi câu 404
    của riêng nhánh ấy vẫn xanh giả).
    """
    vang = "d18_vang:%s" % u
    r = await client.request(method, "%s/%s" % (URL_KHOA, vang), headers=headers)
    assert r.status_code == 404, r.text  # tiền đề: đường khoá vắng vẫn là 404
    return r.status_code, json.loads(r.text.replace(vang, key))


@pytest.mark.parametrize("ho", HO_MAU)
async def test_b1_doc_khoa_bao_mat_giong_het_khoa_vang(client, admin_token_headers, tao_khoa, u, ho):
    key = await tao_khoa(_khoa(ho, u))
    co_mat = await client.get("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    mong = await _phan_hoi_khoa_vang(client, admin_token_headers, "GET", key, u)
    assert (co_mat.status_code, co_mat.json()) == mong, co_mat.text


@pytest.mark.parametrize("ho", HO_MAU)
async def test_b2_xoa_khoa_bao_mat_giong_het_khoa_vang(client, admin_token_headers, tao_khoa, u, ho):
    key = await tao_khoa(_khoa(ho, u))
    co_mat = await client.delete("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    mong = await _phan_hoi_khoa_vang(client, admin_token_headers, "DELETE", key, u)
    assert (co_mat.status_code, co_mat.json()) == mong, co_mat.text


@pytest.mark.parametrize("ho", HO_MAU)
async def test_b3_xoa_khoa_bao_mat_khoa_van_con(client, admin_token_headers, test_redis_client, tao_khoa, u, ho):
    key = await tao_khoa(_khoa(ho, u))
    await client.delete("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    assert await test_redis_client.get(key) == GIA_TRI


@pytest.mark.parametrize("mau", MAU_LIET_KE)
async def test_b4_liet_ke_khong_tra_khoa_bao_mat(client, admin_token_headers, tao_khoa, u, mau):
    await _tao_moi_khoa_bao_mat(tao_khoa, u)
    r = await client.get(URL_KHOA, params={"pattern": mau, "limit": 1000}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    lo = sorted(k["key"] for k in r.json() if _la_khoa_bao_mat(k["key"]))
    assert lo == [], lo


@pytest.mark.parametrize("che_do", sorted(CHE_DO_DON))
async def test_b5_clear_khong_xoa_khoa_bao_mat(client, admin_token_headers, test_redis_client, tao_khoa, u, che_do):
    khoa = await _tao_moi_khoa_bao_mat(tao_khoa, u)
    r = await client.post(URL_DON, json={"patterns": CHE_DO_DON[che_do]}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    mat = [k for k in khoa if await test_redis_client.get(k) != GIA_TRI]
    assert mat == [], mat


@pytest.mark.parametrize("che_do", sorted(CHE_DO_DON))
async def test_b6_clear_khong_liet_ke_khoa_bao_mat(client, admin_token_headers, tao_khoa, u, che_do):
    await _tao_moi_khoa_bao_mat(tao_khoa, u)
    r = await client.post(URL_DON, json={"patterns": CHE_DO_DON[che_do]}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    lo = sorted(k for k in r.json()["deleted_keys"] if _la_khoa_bao_mat(k))
    assert lo == [], lo


async def test_b7_patterns_khong_goi_y_ho_bao_mat(client, admin_token_headers):
    r = await client.get(URL_MAU, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    goi_y = sorted(p["pattern"] for p in r.json()["patterns"] if _la_khoa_bao_mat(p["pattern"]))
    assert goi_y == [], goi_y


# =============================================================================
# C — đối chứng: khoá cache thường vẫn dùng được như trước
# =============================================================================


@pytest.mark.parametrize("kieu", KIEU_DOI_CHUNG)
async def test_c1_liet_ke_van_tra_khoa_cache_thuong(client, admin_token_headers, tao_khoa, u, kieu):
    key = await tao_khoa(_khoa_cache_thuong(kieu, u), GIA_TRI_CACHE)
    r = await client.get(URL_KHOA, params={"pattern": "*", "limit": 1000}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert key in [k["key"] for k in r.json()], r.text


@pytest.mark.parametrize("kieu", KIEU_DOI_CHUNG)
async def test_c2_doc_khoa_cache_thuong_van_duoc(client, admin_token_headers, tao_khoa, u, kieu):
    key = await tao_khoa(_khoa_cache_thuong(kieu, u), GIA_TRI_CACHE)
    r = await client.get("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    assert (r.status_code, r.json().get("value")) == (200, GIA_TRI_CACHE), r.text


@pytest.mark.parametrize("kieu", KIEU_DOI_CHUNG)
async def test_c3_xoa_khoa_cache_thuong_van_duoc(client, admin_token_headers, test_redis_client, tao_khoa, u, kieu):
    key = await tao_khoa(_khoa_cache_thuong(kieu, u), GIA_TRI_CACHE)
    r = await client.delete("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.exists(key) == 0


@pytest.mark.parametrize("kieu", KIEU_DOI_CHUNG)
async def test_c4_clear_van_xoa_khoa_cache_thuong(client, admin_token_headers, test_redis_client, tao_khoa, u, kieu):
    key = await tao_khoa(_khoa_cache_thuong(kieu, u), GIA_TRI_CACHE)
    r = await client.post(URL_DON, json={"patterns": ["*"]}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.exists(key) == 0


# =============================================================================
# P — R113-a: ``pending_login_notif:`` ở HÌNH DẠNG THẬT (LIST JSON mang IP + thành phố), request THẬT bằng Admin
# =============================================================================
#
# ``login_history_service`` ghi ``LPUSH pending_login_notif:{uid}:{jti} <JSON>`` rồi ``EXPIRE 60``. Các ca B gieo CHUỖI để dùng chung
# ``tao_khoa``; ở đây gieo LIST với giá trị thật để đường ĐỌC (``LRANGE``) / XOÁ / DỌN chạm đúng kiểu dữ liệu ứng dụng ghi. Hạn gieo = 600 s
# (thật là 60 s) để ca không hết hạn giữa chừng.

IP_THAT = "203.0.113.77"  # dải TEST-NET-3 (RFC 5737) — không phải IP của ai
THANH_PHO_THAT = "ThanhPhoTestP1"
#: Dấu vết của GIÁ TRỊ — không được xuất hiện trong bất kỳ phản hồi nào (tên khoá do admin tự gõ nên không nằm trong danh sách này).
DAU_VET_GIA_TRI = (IP_THAT, THANH_PHO_THAT, "SUSPICIOUS_LOGIN")


@pytest_asyncio.fixture
async def hang_cho_that(test_redis_client, u):
    """Gieo ``pending_login_notif:{uid}:{jti}`` đúng như ``login_history_service`` ghi; xoá khi ca kết thúc. Trả ``(khoá, giá trị JSON)``."""
    key = "pending_login_notif:9%s:p1jti%s" % (u, u)
    gia_tri = json.dumps(
        {
            "type": "SUSPICIOUS_LOGIN",
            "login_id": 1,
            "ip_address": IP_THAT,
            "city": THANH_PHO_THAT,
            "country": "VN",
            "device_type": "desktop",
            "risk_score": 80,
            "is_new_ip": True,
        }
    )
    await test_redis_client.lpush(key, gia_tri)
    await test_redis_client.expire(key, 600)
    assert await test_redis_client.lrange(key, 0, -1) == [gia_tri]  # tiền đề: khoá thật sự có mặt, kiểu LIST
    yield key, gia_tri
    await test_redis_client.delete(key)


async def test_p1_doc_khoa_that_khong_lo_ip_thanh_pho(client, admin_token_headers, hang_cho_that):
    key, _ = hang_cho_that
    r = await client.get("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    lo = [d for d in DAU_VET_GIA_TRI if d in r.text]
    assert (r.status_code, lo) == (404, []), r.text


@pytest.mark.parametrize("mau", ["*", "pending_login_notif:*", "p?nding_login_notif:*"])
async def test_p2_liet_ke_khong_tra_khoa_that(client, admin_token_headers, hang_cho_that, mau):
    key, _ = hang_cho_that
    r = await client.get(URL_KHOA, params={"pattern": mau, "limit": 1000}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert key not in [k["key"] for k in r.json()], r.text


async def test_p3_xoa_khoa_that_khoa_van_con_nguyen_gia_tri(client, admin_token_headers, test_redis_client, hang_cho_that):
    key, gia_tri = hang_cho_that
    await client.delete("%s/%s" % (URL_KHOA, key), headers=admin_token_headers)
    assert await test_redis_client.lrange(key, 0, -1) == [gia_tri]


@pytest.mark.parametrize("mau", ["*", "*:*", "pending_login_notif:*", "p?nding_login_notif:*"])
async def test_p4_clear_khong_xoa_khoa_that(client, admin_token_headers, test_redis_client, hang_cho_that, mau):
    key, gia_tri = hang_cho_that
    r = await client.post(URL_DON, json={"patterns": [mau]}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.lrange(key, 0, -1) == [gia_tri]


# =============================================================================
# /invalidate/* — ba route dọn cache theo mẫu CỐ ĐỊNH, cùng đi qua hàm xoá chung
# =============================================================================

#: tên → (đường dẫn, mẫu khoá cache THƯỜNG mà route nhắm tới; ``{u}`` = hậu tố riêng của ca)
ROUTE_INVALIDATE = {
    "organization": ("/api/admin/cache/invalidate/organization", "org:all_units_tree"),
    "pipeline": ("/api/admin/cache/invalidate/pipeline", "pipeline:all_stages"),
    "config": ("/api/admin/cache/invalidate/config", "config:assignment:d18p1{u}"),
}


@pytest.mark.parametrize("route", sorted(ROUTE_INVALIDATE))
async def test_b8_invalidate_khong_xoa_khoa_bao_mat(
    client, admin_token_headers, test_redis_client, tao_khoa, hang_cho_that, u, route
):
    duong, _ = ROUTE_INVALIDATE[route]
    khoa = await _tao_moi_khoa_bao_mat(tao_khoa, u)
    key_that, gia_tri_that = hang_cho_that
    r = await client.post(duong, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    mat = [k for k in khoa if await test_redis_client.get(k) != GIA_TRI]
    assert mat == [], mat
    assert await test_redis_client.lrange(key_that, 0, -1) == [gia_tri_that]


@pytest.mark.parametrize("route", sorted(ROUTE_INVALIDATE))
async def test_c5_invalidate_van_xoa_khoa_cache_thuong(client, admin_token_headers, test_redis_client, tao_khoa, u, route):
    duong, mau_khoa = ROUTE_INVALIDATE[route]
    key = await tao_khoa(mau_khoa.format(u=u), GIA_TRI_CACHE)
    r = await client.post(duong, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    assert await test_redis_client.exists(key) == 0
