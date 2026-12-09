# -*- coding: utf-8 -*-
"""MFA-422 (08-12-2026) — lỗi 422 của ROUTE NHẬN BÍ MẬT không phải mật khẩu KHÔNG ghi giá trị vào LOG.

Nợ Codex rà B0 (05-12): ``POST /api/auth/verify-mfa`` không phải route mật khẩu ⇒ lỗi 422 ghi nguyên ``input``
vào log INFO — thiếu ``code`` ⇒ CẢ thân request gồm ``mfa_token``; mã dự phòng 10 ký tự dán thừa dấu cách
thành 11 ⇒ nguyên mã còn dùng được. Tầng chủ sở hữu: handler 422 ở ``app/middleware/exception_handlers.py``
(cùng chỗ B0). PHẢN HỒI cho chính người gửi KHÔNG đổi (giao việc).

NK-422 (09-12-2026): bộ nhận diện "route nhận bí mật" của MFA-422 đã GỠ — log 422 của MỌI route giờ chỉ còn
``type`` + ``loc`` đã lọc (``_safe_422_error_for_log``; ca chung ở ``tests/security/test_nk422_nhat_ky_khong_gia_tri.py``).
Tệp này GIỮ các ca hồi quy qua route bí mật THẬT (cùng chuỗi giả, cùng route) và ca dấu ``msg`` / ``ctx``; các
ca của bộ nhận diện (tên bí mật theo phần từ, kiểm kê route bí mật, fail-safe của ``route_receives_secret``) bỏ
theo bộ nhận diện. ``EXPECTED_SECRET_ROUTES`` giờ là danh sách CỐ ĐỊNH các route bí mật cần có ca hồi quy.

Cách đo (mỗi ca MỘT bất biến — CLAUDE.md §3):

* Request THẬT tới ROUTE THẬT của ``fastapi_app`` (§10 wiring). Không cần CSDL: chỉ ghi đè các dependency xác
  thực (``get_current_user``, ``check_permission``, ``get_current_active_user``, ``require_finance_staff``) —
  lỗi 422 xảy ra TRƯỚC mọi truy vấn.
* Trước khi kiểm "log không chứa chuỗi giả", mỗi ca KHẲNG ĐỊNH nhánh đã chạy: mã 422, có lỗi đúng ``loc`` /
  ``type``, có bản ghi INFO của handler chung, và lỗi THÔ (gián điệp trên ``RequestValidationError.errors``)
  CÓ chứa chuỗi giả.
* Mọi bí mật trong ca là chuỗi GIẢ có dấu ``GIA``; token trên đường dẫn KHÔNG mang dấu ấy (đường dẫn còn đi
  vào log của httpx — không phải thứ ca này canh).
"""
import logging
import types
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, field_validator
from pydantic_core import PydanticCustomError

from app.core import deps
from app.main import fastapi_app
from app.middleware import exception_handlers as eh

pytestmark = pytest.mark.security

# --- Chuỗi GIẢ (không bao giờ là bí mật thật) -------------------------------------------------------
MA_DU_PHONG_GIA = "GIAMFA4220"  # đúng 10 ký tự như mã dự phòng; dán thừa dấu cách ⇒ 11 ⇒ string_too_long
TOKEN_MFA_GIA = "GIA-MFA422-mfa-token-gia"
MA_TOTP_GIA = "GIA4227"  # 7 ký tự, trường TOTP đòi đúng 6 ⇒ string_too_long
CCCD_GIA = "GIA4229"  # 7 ký tự, trường 4 số cuối CCCD đòi đúng 4 ⇒ string_too_long
PHIEU_GIA = "GIA-MFA422-phieu-nghi-trung-gia"
TOKEN_PHIEN_GIA = "GIA-MFA422-session-token-gia"
TOKEN_DUONG_DAN = "tokenduongdanthumfa422"  # KHÔNG mang dấu "GIA"
DAU_MSG = "GIA-MFA422-DAU-MSG"  # dấu nhận biết CHỈ nằm trong ``msg``
DAU_CTX = "GIA-MFA422-DAU-CTX"  # dấu nhận biết CHỈ nằm trong ``ctx``

# --- Danh sách route nhận BÍ MẬT (không phải mật khẩu) — viết TAY, lập bằng ``git grep`` + quét AST lúc làm mã
# (bàn giao MFA-422 bước 1). NK-422: bộ nhận diện đã gỡ ⇒ đây là danh sách CỐ ĐỊNH các route cần ca hồi quy
# (``test_ca_log_phu_du_route_bi_mat``). Thêm / bớt ⇒ sửa ở đây có chủ đích.
EXPECTED_SECRET_ROUTES = {
    "POST /api/auth/verify-mfa": "schemas.MfaVerifySchema: mfa_token + code (mã TOTP / mã dự phòng)",
    "POST /api/auth/mfa/enable": "schemas.MfaEnableRequest.code (mã TOTP — nhận theo TÊN LỚP Mfa…)",
    "POST /api/auth/refresh": "Cookie refresh_token của CHÍNH endpoint",
    "GET /api/admissions/confirm/{token}": "bearer {token} trên đường dẫn",
    "POST /api/admissions/confirm/{token}": "bearer {token} + ConfirmTokenVerifyRequest (4 số cuối CCCD)",
    "POST /api/v2/admissions/magic-link/{action}/{token}": "bearer {token} + MagicLinkConsumeRequest.cccd (4 số cuối)",
    "POST /api/payments": "finance.PaymentCreate.review_token (phiếu xác nhận nghi trùng do máy chủ ký)",
    "POST /api/payments/import/{batch_id}/commit": "PaymentImportCommitIn.confirmed_rows[].review_token",
    "POST /api/public/sms/landing/{code}/program-view": "sms.SmsProgramViewRequest.session_token",
    "POST /api/public/sms/landing/{code}/heartbeat": "sms.SmsHeartbeatRequest.session_token",
}

#: Route bí mật KHÔNG thể sinh 422 (mọi tham số là chuỗi trần, không thân) ⇒ không có ca log. (NK-422: ca khoá
#: riêng ``test_route_khong_the_422_chi_co_tham_so_chuoi_tran`` đã bỏ — dù route này có sinh 422 thì log cũng chỉ
#: còn ``type`` + ``loc`` đã lọc theo luật chung.)
KHONG_THE_422 = {
    "POST /api/auth/refresh": "chỉ Cookie refresh_token: str = Cookie(None) — không ràng buộc",
    "GET /api/admissions/confirm/{token}": "chỉ {token}: str trên đường dẫn — không ràng buộc",
}

INFO_422 = "Request validation error"


# =====================================================================================================
# Hạ tầng ca
# =====================================================================================================
@pytest.fixture
def ghi_de_xac_thuc():
    """Ghi đè các dependency xác thực bằng một người dùng giả (không CSDL)."""
    nguoi_gia = types.SimpleNamespace(
        id=990002, role="admin", username="gia_mfa422", status="active", mfa_enabled=True, unit_id=None
    )
    goc = dict(fastapi_app.dependency_overrides)
    for dep in (
        deps.get_current_user,
        deps.check_permission,
        deps.get_current_active_user,
        deps.require_finance_staff,
    ):
        fastapi_app.dependency_overrides[dep] = lambda: nguoi_gia
    yield nguoi_gia
    fastapi_app.dependency_overrides.clear()
    fastapi_app.dependency_overrides.update(goc)


@pytest.fixture
async def may_khach(ghi_de_xac_thuc):
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://testserver"
    ) as c:
        yield c


@pytest.fixture
def loi_tho(monkeypatch):
    """Gián điệp: lỗi THÔ (trước chuẩn hoá) mà handler 422 nhận được trong request vừa gửi."""
    bat = []
    goc = RequestValidationError.errors

    def gian_diep(self):
        r = goc(self)
        bat.append(r)
        return r

    monkeypatch.setattr(RequestValidationError, "errors", gian_diep)
    return bat


@dataclass(frozen=True)
class Ca:
    id: str
    route: str  # khoá "<METHOD> <path mẫu>" trong EXPECTED_SECRET_ROUTES
    path: str
    loc: tuple
    type: str
    dau: str
    json: object = None


def _ban_ghi_info_422(caplog):
    return [
        r
        for r in caplog.records
        if r.name == eh.logger.name
        and r.levelno == logging.INFO
        and r.getMessage().startswith(INFO_422)
    ]


def _toan_bo_log(caplog) -> str:
    return repr([r.__dict__ for r in caplog.records]) + caplog.text


def _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca: Ca) -> None:
    """Chống xanh giả: 422 + đúng ``loc`` / ``type`` + bản ghi INFO + lỗi THÔ có chuỗi giả."""
    assert r.status_code == 422, r.text
    loi = r.json()["errors"]
    assert any(list(e["loc"]) == list(ca.loc) and e["type"] == ca.type for e in loi), loi
    assert _ban_ghi_info_422(caplog), "thiếu bản ghi INFO của handler 422 chung"
    assert loi_tho and ca.dau in repr(loi_tho[-1]), "lỗi thô KHÔNG chứa chuỗi giả — ca không chạm đường lọt"


# --- Ca qua route THẬT (mỗi ca: một route × một kiểu lỗi; lỗi thô CÓ chuỗi giả) ---------------------
CA_BI_MAT = [
    # verify-mfa: mã dự phòng 10 ký tự dán thừa dấu cách ⇒ 11 ⇒ ``input`` = NGUYÊN mã còn dùng được.
    Ca("verify_mfa-ma_du_phong_11_ky_tu", "POST /api/auth/verify-mfa", "/api/auth/verify-mfa",
       ("body", "code"), "string_too_long", MA_DU_PHONG_GIA,
       json={"mfa_token": "x", "code": MA_DU_PHONG_GIA + " "}),
    Ca("verify_mfa-mfa_token_sai_kieu", "POST /api/auth/verify-mfa", "/api/auth/verify-mfa",
       ("body", "mfa_token"), "string_type", TOKEN_MFA_GIA,
       json={"mfa_token": {"lot": TOKEN_MFA_GIA}, "code": "123456"}),
    # thiếu ``code`` ⇒ ``input`` = CẢ thân request ⇒ có ``mfa_token``.
    Ca("verify_mfa-thieu_code", "POST /api/auth/verify-mfa", "/api/auth/verify-mfa",
       ("body", "code"), "missing", TOKEN_MFA_GIA, json={"mfa_token": TOKEN_MFA_GIA}),
    Ca("verify_mfa-thieu_mfa_token", "POST /api/auth/verify-mfa", "/api/auth/verify-mfa",
       ("body", "mfa_token"), "missing", MA_DU_PHONG_GIA, json={"code": MA_DU_PHONG_GIA}),
    Ca("mfa_enable-ma_totp_thua_ky_tu", "POST /api/auth/mfa/enable", "/api/auth/mfa/enable",
       ("body", "code"), "string_too_long", MA_TOTP_GIA, json={"code": MA_TOTP_GIA}),
    Ca("mfa_enable-thieu_code", "POST /api/auth/mfa/enable", "/api/auth/mfa/enable",
       ("body", "code"), "missing", MA_TOTP_GIA, json={"Code": MA_TOTP_GIA}),
    Ca("xac_nhan_token-cccd_thua_ky_tu", "POST /api/admissions/confirm/{token}",
       "/api/admissions/confirm/" + TOKEN_DUONG_DAN,
       ("body", "last_digits_citizen_id"), "string_too_long", CCCD_GIA,
       json={"last_digits_citizen_id": CCCD_GIA}),
    Ca("magic_link-cccd_thua_ky_tu", "POST /api/v2/admissions/magic-link/{action}/{token}",
       "/api/v2/admissions/magic-link/confirm/" + TOKEN_DUONG_DAN,
       ("body", "cccd"), "string_too_long", CCCD_GIA, json={"cccd": CCCD_GIA}),
    Ca("ghi_phieu_thu-thieu_truong_kem_phieu", "POST /api/payments", "/api/payments",
       ("body", "invoice_id"), "missing", PHIEU_GIA,
       json={"method_id": 1, "amount": "1000", "review_token": PHIEU_GIA}),
    Ca("ghi_lo_import-dong_thieu_row_no", "POST /api/payments/import/{batch_id}/commit",
       "/api/payments/import/1/commit",
       ("body", "confirmed_rows", 0, "row_no"), "missing", PHIEU_GIA,
       json={"confirmed_rows": [{"review_token": PHIEU_GIA}]}),
    Ca("sms_xem_nganh-session_token_sai_kieu", "POST /api/public/sms/landing/{code}/program-view",
       "/api/public/sms/landing/abc/program-view",
       ("body", "session_token"), "string_type", TOKEN_PHIEN_GIA,
       json={"session_token": {"lot": TOKEN_PHIEN_GIA}, "major_program_id": 1}),
    Ca("sms_heartbeat-session_token_sai_kieu", "POST /api/public/sms/landing/{code}/heartbeat",
       "/api/public/sms/landing/abc/heartbeat",
       ("body", "session_token"), "string_type", TOKEN_PHIEN_GIA,
       json={"session_token": {"lot": TOKEN_PHIEN_GIA}, "program_view_id": 1, "dwell_seconds": 5}),
]


@pytest.mark.parametrize("ca", CA_BI_MAT, ids=lambda c: c.id)
async def test_log_422_route_bi_mat_khong_chua_chuoi_gia(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await may_khach.post(ca.path, json=ca.json)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert ca.dau not in _toan_bo_log(caplog)


@pytest.mark.parametrize("ca", CA_BI_MAT, ids=lambda c: c.id)
async def test_log_422_route_bi_mat_chi_con_type_loc(may_khach, loi_tho, caplog, ca):
    """Bản ghi INFO của route bí mật chỉ mang ``type`` + ``loc`` — không ``input`` / ``msg`` / ``ctx`` / ``url``."""
    caplog.set_level(logging.INFO)
    r = await may_khach.post(ca.path, json=ca.json)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    loi_log = _ban_ghi_info_422(caplog)[-1].errors
    assert loi_log and all(set(e) == {"type", "loc"} for e in loi_log), loi_log


@pytest.mark.parametrize("ca", CA_BI_MAT, ids=lambda c: c.id)
async def test_phan_hoi_422_route_bi_mat_giu_nguyen(may_khach, loi_tho, caplog, ca):
    """Giao việc: CHỈ đổi log — phản hồi cho chính người gửi giữ nguyên hình dạng thô (``input`` vẫn có)."""
    caplog.set_level(logging.INFO)
    r = await may_khach.post(ca.path, json=ca.json)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    loi = [e for e in r.json()["errors"] if list(e["loc"]) == list(ca.loc)]
    assert loi and "input" in loi[0] and "msg" in loi[0] and ca.dau in repr(loi[0]["input"]), loi


# =====================================================================================================
# Độ phủ ca hồi quy trên danh sách route bí mật CỐ ĐỊNH
# =====================================================================================================
def test_ca_log_phu_du_route_bi_mat():
    """Mọi route bí mật mong đợi có ca log qua request THẬT, trừ route KHÔNG thể sinh 422 (khoá riêng)."""
    phu = {c.route for c in CA_BI_MAT}
    assert not (phu & set(KHONG_THE_422)), phu & set(KHONG_THE_422)
    assert phu | set(KHONG_THE_422) == set(EXPECTED_SECRET_ROUTES)


# =====================================================================================================
# Dấu nhận biết trong ``msg`` / ``ctx`` — route THỬ qua handler THẬT (``register_exception_handlers``)
# =====================================================================================================
class _DauThu(BaseModel):
    ma_otp: str

    @field_validator("ma_otp")
    @classmethod
    def _nem_dau(cls, v: str) -> str:
        raise PydanticCustomError("mfa422_dau_nhan_biet", "Lỗi giả mang dấu " + DAU_MSG, {"dau": DAU_CTX})


async def _gui_dau(loi_tho, caplog):
    caplog.set_level(logging.INFO)
    app = FastAPI()
    eh.register_exception_handlers(app)

    async def ep(than: _DauThu):
        return {}

    app.add_api_route("/thu-mfa422/dau", ep, methods=["POST"])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        r = await c.post("/thu-mfa422/dau", json={"ma_otp": "abcdef"})
    assert r.status_code == 422, r.text
    assert _ban_ghi_info_422(caplog), "thiếu bản ghi INFO của handler 422 chung"
    loi_dau = [e for e in (loi_tho[-1] if loi_tho else []) if e.get("type") == "mfa422_dau_nhan_biet"]
    assert loi_dau and DAU_MSG in loi_dau[0]["msg"] and DAU_CTX in repr(loi_dau[0].get("ctx")), loi_dau
    return r


async def test_dau_msg_route_bi_mat_khong_vao_log(loi_tho, caplog):
    await _gui_dau(loi_tho, caplog)
    assert DAU_MSG not in _toan_bo_log(caplog)


async def test_dau_ctx_route_bi_mat_khong_vao_log(loi_tho, caplog):
    await _gui_dau(loi_tho, caplog)
    assert DAU_CTX not in _toan_bo_log(caplog)


async def test_dau_route_bi_mat_phan_hoi_giu_nguyen(loi_tho, caplog):
    r = await _gui_dau(loi_tho, caplog)
    assert DAU_MSG in r.text
