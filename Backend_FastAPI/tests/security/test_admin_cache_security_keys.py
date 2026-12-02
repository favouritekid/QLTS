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
"""
import json
import uuid

import pytest
import pytest_asyncio

from app.database import SECURITY_EXACT_KEYS, SECURITY_KEY_PREFIXES, is_security_key
from app.gateways.zalo import ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY

pytestmark = pytest.mark.security

URL_KHOA = "/api/admin/cache/keys"
URL_DON = "/api/admin/cache/clear"
URL_MAU = "/api/admin/cache/patterns"
GIA_TRI = "gia-tri-bao-mat-d18-khong-duoc-lo"
GIA_TRI_CACHE = "gia-tri-cache-thuong-d18"

#: Bảng họ khoá bảo mật theo kế hoạch bản 3.1 §4 D4 "Nhóm A" + ``zalo_bot:link:`` (R110 / K4). Đổi bảng ⇒ sửa CẢ hằng
#: ``SECURITY_KEY_PREFIXES`` LẪN bảng này (và bảng bàn giao) trong cùng lượt.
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
}
HO_MAU = sorted(KHUON_KHOA_BAO_MAT)

#: Mẫu liệt kê / dọn — mọi mẫu đều KHỚP khoá bảo mật ở tầng Redis; bộ lọc theo mẫu (thay vì theo kết quả) hụt ít nhất
#: một trong số này. ``zalo:*`` khớp hai khoá token Zalo (R111) mà KHÔNG khớp ``zalo_bot:*``.
MAU_LIET_KE = ["*", "*:*", "session:*", "s?ssion:*", "[bmrstuz]*", "zalo_bot:*", "zalo:*", "*d18*"]
CHE_DO_DON = {
    "tat_ca": ["*"],
    "moi_khoa_co_hai_cham": ["*:*"],
    "ho_phien_tuong_minh": ["session:*", "blacklist:*", "user_blacklist:*"],
    "mau_ky_tu_dai_dien": ["s?ssion:*", "[mrtz]*"],
    "ho_mfa_zalo_reset": ["mfa_setup:*", "mfa_*", "totp_used:*", "zalo_bot:*", "reset_gen:*", "refresh_fail:*"],
    # R111: mẫu = TÊN KHOÁ token đúng nguyên văn, và họ ``zalo:*`` — đường xoá bằng tên đầy đủ.
    "ten_khoa_token_zalo": ["zalo:access_token", "zalo:refresh_token", "zalo:*"],
}


def _la_khoa_bao_mat(key: str) -> bool:
    """Phán xét ĐỘC LẬP của test (bảng kế hoạch), KHÔNG dùng ``app.database.is_security_key``: ca HTTP mà phán bằng chính
    hàm của ứng dụng thì biến thể làm hụt một họ trong hàm ấy cũng làm hụt luôn phép kiểm ⇒ xanh giả."""
    return key.startswith(HO_BAO_MAT_KE_HOACH) or key in KHOA_CHINH_XAC_KE_HOACH


def _khoa(ho: str, u: str) -> str:
    return KHUON_KHOA_BAO_MAT[ho].format(u=u, U=u.upper())


#: Khoá cache THƯỜNG dùng làm đối chứng ở tầng HTTP. Mỗi kiểu bắt MỘT biến thể sai của ``is_security_key``:
#: * ``chua_session_o_giua`` — CHỨA ``session:`` ở GIỮA ⇒ biến thể "khớp chuỗi con" ẩn / khoá nhầm khoá này;
#: * ``zalo_khac`` — họ ``zalo:`` nhưng KHÔNG phải hai khoá token ⇒ biến thể "chặn cả họ ``zalo:``" khoá nhầm;
#: * ``zalo_token_hau_to`` — đứng sau tên khoá token một hậu tố ⇒ biến thể "khớp TIỀN TỐ cho token" khoá nhầm.
KIEU_KHOA_DOI_CHUNG = {
    "chua_session_o_giua": "d18_doi_chung:session:{u}",
    "zalo_khac": "zalo:d18khac{u}",
    "zalo_token_hau_to": "zalo:access_token_d18{u}",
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


@pytest.mark.parametrize("ho", HO_MAU)
def test_u1_is_security_key_nhan_moi_ho_bao_mat(ho):
    assert is_security_key(_khoa(ho, "abc123")) is True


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
    ],
)
def test_u2_is_security_key_khop_tien_to_khong_khop_chuoi_con(key):
    assert is_security_key(key) is False


def test_u3_bang_ho_bao_mat_dung_bang_ke_hoach():
    assert sorted(SECURITY_KEY_PREFIXES) == sorted(HO_BAO_MAT_KE_HOACH)


def test_u3b_bang_khoa_chinh_xac_dung_bang_ke_hoach():
    assert sorted(SECURITY_EXACT_KEYS) == sorted(KHOA_CHINH_XAC_KE_HOACH)


def test_u3c_khoa_token_bao_mat_la_khoa_cong_zalo_that_su_ghi():
    # Khoá mà cổng Zalo GHI (nguồn của ``SECURITY_EXACT_KEYS``) = bảng độc lập: cổng đổi tên khoá mà bảng này không đổi theo ⇒ đỏ,
    # buộc rà lại (không để công cụ quản trị cache lại đọc được khoá token mới).
    assert sorted((ZALO_ACCESS_TOKEN_KEY, ZALO_REFRESH_TOKEN_KEY)) == sorted(KHOA_CHINH_XAC_KE_HOACH)


@pytest.mark.parametrize(
    "key,ky_vong",
    [
        ("session:abc", True),
        ("zalo_bot:link:ABC123", True),
        ("org:x", False),
        ("zalo:refresh_token", True),
        ("zalo:refresh_token_x", False),
    ],
)
def test_u4_is_security_key_bytes_xet_nhu_str(key, ky_vong):
    assert is_security_key(key.encode()) is ky_vong


@pytest.mark.parametrize("gia_tri", [None, 123, ["session:x"]])
def test_u5_is_security_key_kieu_la_coi_la_bao_mat(gia_tri):
    assert is_security_key(gia_tri) is True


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
