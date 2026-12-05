# -*- coding: utf-8 -*-
"""B0 (05-12-2026) — lỗi 422 của ROUTE NHẬN MẬT KHẨU không dội giá trị ra phản hồi / log.

Kế hoạch form mật khẩu bản 4 §H′ + bản 5 §H″ + bản 6 (CHỐT). Tầng chủ sở hữu: handler 422 ở
``app/middleware/exception_handlers.py`` (+ ``model_validation_422_response`` cho nhánh Admin tạo).

Cách đo (mỗi ca MỘT bất biến — CLAUDE.md §3):

* Request THẬT tới ROUTE THẬT của ``fastapi_app`` (không app tối thiểu). Không cần CSDL: chỉ ghi đè
  hai dependency xác thực (``deps.get_current_user``, ``deps.check_permission``) — lỗi 422 xảy ra
  TRƯỚC mọi truy vấn. Bảng route / schema / handler / middleware là của ứng dụng thật.
* Trước khi kiểm "không chứa chuỗi giả", mỗi ca KHẲNG ĐỊNH nhánh đã chạy: mã 422, có lỗi đúng
  ``loc`` / ``type``, có bản ghi INFO của handler chung, và lỗi THÔ (trước chuẩn hoá — bắt bằng
  gián điệp trên ``RequestValidationError.errors``) CÓ chứa chuỗi giả. Thiếu bước ấy thì một ca
  xanh có thể chỉ vì request không chạm tới đường lọt.
* Nhánh Admin tạo người dùng tự trả 422 ⇒ ca riêng: khẳng định ``detail`` / ``field`` / ``message``
  (nhánh này KHÔNG phát bản ghi INFO của handler chung — không đòi).
* Mật khẩu trong mọi ca là chuỗi GIẢ có dấu ``GIA-B0-``.
* Lượt câu luật (05-12-2026, owner 17:27): lỗi LUẬT ở ô mật khẩu MỚI hiện nguyên câu luật cố định
  (``exception_handlers.PASSWORD_RULE_422_MESSAGE``) thay cho câu chung — phần cuối tệp.
* Lượt giữ khoá ``msg`` (05-12-2026): HỢP ĐỒNG 422 với giao diện — handler chung trả ``errors[]`` với
  ``{type, loc, msg}`` (``msg`` mang câu cố định, ĐÚNG TÊN khoá như trước B0 vì ``readApiError`` của giao
  diện loại phần tử thiếu ``msg``); nhánh Admin tạo giữ ``{detail, errors: [{field, message}]}`` — phần
  cuối tệp (``test_hop_dong_422_*``, ``test_mau_422_*``).
"""
import ast
import json
import logging
import pathlib
import re
import string
import types
from dataclasses import dataclass
from typing import Optional

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from pydantic import AliasChoices, AliasPath, BaseModel, Field, TypeAdapter, constr, field_validator
from pydantic import ValidationError as PydanticValidationError
from pydantic_core import PydanticCustomError
from starlette.routing import Route

import app.schemas.user as schemas_user
from app import schemas
from app.core import deps
from app.main import fastapi_app
from app.middleware import exception_handlers as eh
from app.routers import zalo_webhooks
from tests.fixtures.goc_repo import goc_repo_co

pytestmark = pytest.mark.security

APP_DIR = pathlib.Path(__file__).resolve().parents[2] / "app"

# --- Chuỗi GIẢ (không bao giờ là mật khẩu thật) ----------------------------------------------------
GIA_SAI_LUAT = "GIA-B0-sai-luat-x9"  # có hoa / thường / số, THIẾU ký tự đặc biệt ⇒ value_error
GIA_HOP_LE = "GIA-B0-hop-le!9Xyz"  # đạt luật hiện hành
GIA_KHAC = "GIA-B0-truong-khac"  # nằm trong một trường KHÁC trường mật khẩu
GIA_DAU_MAT_KHAU = "GIA-B0-mat-khau-dau"  # đủ dài để tới validator bị thay
DAU_MSG = "GIA-B0-DAU-MSG"  # dấu nhận biết CHỈ nằm trong ``msg``
DAU_CTX = "GIA-B0-DAU-CTX"  # dấu nhận biết CHỈ nằm trong ``ctx``
EMAIL_GIA = "gia-b0@example.com"

# --- Danh sách route nhận mật khẩu MONG ĐỢI — viết TAY, lập bằng ``git grep`` lúc làm mã (bản 5 H″.5),
# ĐỘC LẬP với bộ nhận diện. Thêm / bớt route mật khẩu ⇒ sửa ở đây có chủ đích.
EXPECTED_PASSWORD_ROUTES = {
    "POST /api/auth/register": "schemas.UserCreate.password (routers/auth.py)",
    "POST /api/auth/login": "OAuth2PasswordRequestForm.password — dependency con (routers/auth.py)",
    "POST /api/auth/reset-password": "schemas.ResetPasswordSchema.new_password",
    "POST /api/auth/change-password": "schemas.ChangePasswordSchema.old_password / new_password",
    "POST /api/auth/mfa/disable": "schemas.MfaDisableRequest.password",
    "POST /api/auth/mfa/backup-codes": "schemas.MfaBackupCodesRequest.password",
    "POST /api/admin/users": "Form(password) (routers/admin/users.py, nhánh Admin tạo)",
    "POST /api/admin/users/{user_id}/password": "schemas.AdminSetPasswordSchema.new_password",
}

INFO_422 = "Request validation error"


# =====================================================================================================
# Hạ tầng ca
# =====================================================================================================
@pytest.fixture
def ghi_de_xac_thuc():
    """Ghi đè ĐÚNG hai dependency xác thực bằng một người dùng giả (không CSDL)."""
    nguoi_gia = types.SimpleNamespace(
        id=990001, role="admin", username="gia_b0", status="active", mfa_enabled=True, unit_id=None
    )
    goc = dict(fastapi_app.dependency_overrides)
    fastapi_app.dependency_overrides[deps.get_current_user] = lambda: nguoi_gia
    fastapi_app.dependency_overrides[deps.check_permission] = lambda: nguoi_gia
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
    path: str
    loc: tuple
    type: str
    dau: str
    json: object = None
    data: Optional[dict] = None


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


async def _gui(may_khach, ca: Ca):
    if ca.data is not None:
        return await may_khach.post(ca.path, data=ca.data)
    return await may_khach.post(ca.path, json=ca.json)


def _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca: Ca) -> None:
    """Chống xanh giả: 422 + đúng ``loc`` / ``type`` + bản ghi INFO + lỗi THÔ có chuỗi giả."""
    assert r.status_code == 422, r.text
    loi = r.json()["errors"]
    assert any(list(e["loc"]) == list(ca.loc) and e["type"] == ca.type for e in loi), loi
    assert _ban_ghi_info_422(caplog), "thiếu bản ghi INFO của handler 422 chung"
    assert loi_tho and ca.dau in repr(loi_tho[-1]), "lỗi thô KHÔNG chứa chuỗi giả — ca không chạm đường lọt"


# --- Các ca của handler chung (mỗi ca: một route × một kiểu lỗi; lỗi thô CÓ chuỗi giả) --------------
CA_SAI_LUAT = [
    Ca("sai_luat-register", "/api/auth/register", ("body", "password"), "value_error", GIA_SAI_LUAT,
       json={"username": "giab0u", "email": EMAIL_GIA, "password": GIA_SAI_LUAT}),
    Ca("sai_luat-reset", "/api/auth/reset-password", ("body", "new_password"), "value_error", GIA_SAI_LUAT,
       json={"token": "gia-b0-token", "new_password": GIA_SAI_LUAT}),
    Ca("sai_luat-change", "/api/auth/change-password", ("body", "new_password"), "value_error", GIA_SAI_LUAT,
       json={"old_password": "GIA-B0-cu-Xy9!abc", "new_password": GIA_SAI_LUAT}),
    Ca("sai_luat-admin_set", "/api/admin/users/1/password", ("body", "new_password"), "value_error",
       GIA_SAI_LUAT, json={"new_password": GIA_SAI_LUAT}),
]
CA_THIEU_TRUONG = [
    Ca("thieu-register", "/api/auth/register", ("body", "username"), "missing", GIA_HOP_LE,
       json={"email": EMAIL_GIA, "password": GIA_HOP_LE}),
    Ca("thieu-reset", "/api/auth/reset-password", ("body", "token"), "missing", GIA_HOP_LE,
       json={"new_password": GIA_HOP_LE}),
    Ca("thieu-change", "/api/auth/change-password", ("body", "old_password"), "missing", GIA_HOP_LE,
       json={"new_password": GIA_HOP_LE}),
    Ca("thieu-mfa_disable", "/api/auth/mfa/disable", ("body", "password"), "missing", GIA_HOP_LE,
       json={"Password": GIA_HOP_LE}),
    Ca("thieu-mfa_backup", "/api/auth/mfa/backup-codes", ("body", "password"), "missing", GIA_HOP_LE,
       json={"Password": GIA_HOP_LE}),
    Ca("thieu-admin_set", "/api/admin/users/1/password", ("body", "new_password"), "missing", GIA_HOP_LE,
       json={"New_Password": GIA_HOP_LE}),
]
CA_SAI_KIEU_CA_THAN = [
    Ca("sai_kieu_than-" + ten, path, ("body",), "model_attributes_type", GIA_KHAC, json=[GIA_KHAC])
    for ten, path in (
        ("register", "/api/auth/register"),
        ("reset", "/api/auth/reset-password"),
        ("change", "/api/auth/change-password"),
        ("mfa_disable", "/api/auth/mfa/disable"),
        ("mfa_backup", "/api/auth/mfa/backup-codes"),
        ("admin_set", "/api/admin/users/1/password"),
    )
]
CA_TRUONG_KHAC = [
    Ca("truong_khac-register", "/api/auth/register", ("body", "username"), "string_type", GIA_KHAC,
       json={"username": {"lot": GIA_KHAC}, "email": EMAIL_GIA, "password": GIA_HOP_LE}),
    Ca("truong_khac-reset", "/api/auth/reset-password", ("body", "token"), "string_type", GIA_KHAC,
       json={"token": {"lot": GIA_KHAC}, "new_password": GIA_HOP_LE}),
    Ca("truong_khac-login", "/api/auth/login", ("body", "grant_type"), "string_pattern_mismatch", GIA_KHAC,
       data={"username": "giab0", "password": GIA_HOP_LE, "grant_type": GIA_KHAC}),
    Ca("truong_khac-admin_create", "/api/admin/users", ("body", "unit_id"), "int_parsing", GIA_KHAC,
       data={"username": "giab0", "email": EMAIL_GIA, "password": GIA_HOP_LE, "full_name": "Gia B0",
             "unit_id": GIA_KHAC}),
]
CA_HANDLER_CHUNG = CA_SAI_LUAT + CA_THIEU_TRUONG + CA_SAI_KIEU_CA_THAN + CA_TRUONG_KHAC


@pytest.mark.parametrize("ca", CA_HANDLER_CHUNG, ids=lambda c: c.id)
async def test_phan_hoi_422_khong_doi_chuoi_gia(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert ca.dau not in r.text


@pytest.mark.parametrize("ca", CA_HANDLER_CHUNG, ids=lambda c: c.id)
async def test_log_422_khong_chua_chuoi_gia(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert ca.dau not in _toan_bo_log(caplog)


# Hình dạng (một ca mỗi route): khoá trên cùng giữ cho client cũ; MỖI lỗi đúng ba khoá; câu cố định.
CA_HINH_DANG = [
    CA_THIEU_TRUONG[0],  # register
    CA_TRUONG_KHAC[2],  # login
    CA_THIEU_TRUONG[1],  # reset
    CA_THIEU_TRUONG[2],  # change
    CA_THIEU_TRUONG[3],  # mfa disable
    CA_THIEU_TRUONG[4],  # mfa backup
    CA_TRUONG_KHAC[3],  # admin create (handler chung)
    CA_THIEU_TRUONG[5],  # admin set
]


@pytest.mark.parametrize("ca", CA_HINH_DANG, ids=lambda c: c.id)
async def test_hinh_dang_loi_chuan_hoa(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    than = r.json()
    assert than["detail"] == eh.VALIDATION_FAILED_DETAIL and than["error_code"] == "VALIDATION_ERROR"
    for e in than["errors"]:
        assert set(e) == {"type", "loc", "msg"}, e
        assert e["msg"] == eh.fixed_422_message(e["type"]), e


def test_ca_hinh_dang_phu_du_route_mong_doi():
    """Ca hình dạng phủ ĐỦ tám route mong đợi (đường dẫn thật, ``{user_id}`` = 1)."""
    phu = {"POST " + c.path.replace("/users/1/", "/users/{user_id}/") for c in CA_HINH_DANG}
    assert phu == set(EXPECTED_PASSWORD_ROUTES)


# --- Ca dấu nhận biết (bản 5 H″.7 + bản 6 điểm 3): validator thật ném lỗi mang dấu trong msg VÀ ctx --
@pytest.fixture
def validator_mang_dau(monkeypatch):
    """Thay ``schemas.user.validate_password_strength_logic`` (validator thật gọi tên này lúc chạy)."""
    dem = {"lan": 0}

    def gia(v: str) -> str:
        dem["lan"] += 1
        raise PydanticCustomError("b0_dau_nhan_biet", "Lỗi giả mang dấu " + DAU_MSG, {"dau": DAU_CTX})

    monkeypatch.setattr(schemas_user, "validate_password_strength_logic", gia)
    return dem


CA_DAU = [
    Ca("dau-register", "/api/auth/register", ("body", "password"), "b0_dau_nhan_biet", DAU_MSG,
       json={"username": "giab0u", "email": EMAIL_GIA, "password": GIA_DAU_MAT_KHAU}),
    Ca("dau-reset", "/api/auth/reset-password", ("body", "new_password"), "b0_dau_nhan_biet", DAU_MSG,
       json={"token": "gia-b0-token", "new_password": GIA_DAU_MAT_KHAU}),
    Ca("dau-change", "/api/auth/change-password", ("body", "new_password"), "b0_dau_nhan_biet", DAU_MSG,
       json={"old_password": "GIA-B0-cu-Xy9!abc", "new_password": GIA_DAU_MAT_KHAU}),
    Ca("dau-admin_set", "/api/admin/users/1/password", ("body", "new_password"), "b0_dau_nhan_biet",
       DAU_MSG, json={"new_password": GIA_DAU_MAT_KHAU}),
]


def _khang_dinh_dau_truoc_chuan_hoa(r, caplog, loi_tho, validator_mang_dau, ca: Ca) -> None:
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert validator_mang_dau["lan"] > 0, "validator bị thay CHƯA chạy"
    loi_dau = [e for e in loi_tho[-1] if e.get("type") == "b0_dau_nhan_biet"]
    assert loi_dau and DAU_MSG in loi_dau[0]["msg"] and DAU_CTX in repr(loi_dau[0].get("ctx")), loi_dau


@pytest.mark.parametrize("ca", CA_DAU, ids=lambda c: c.id)
async def test_dau_msg_khong_ra_phan_hoi(may_khach, loi_tho, caplog, validator_mang_dau, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_dau_truoc_chuan_hoa(r, caplog, loi_tho, validator_mang_dau, ca)
    assert DAU_MSG not in r.text


@pytest.mark.parametrize("ca", CA_DAU, ids=lambda c: c.id)
async def test_dau_ctx_khong_ra_phan_hoi(may_khach, loi_tho, caplog, validator_mang_dau, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_dau_truoc_chuan_hoa(r, caplog, loi_tho, validator_mang_dau, ca)
    assert DAU_CTX not in r.text


@pytest.mark.parametrize("ca", CA_DAU, ids=lambda c: c.id)
async def test_dau_msg_khong_vao_log(may_khach, loi_tho, caplog, validator_mang_dau, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_dau_truoc_chuan_hoa(r, caplog, loi_tho, validator_mang_dau, ca)
    assert DAU_MSG not in _toan_bo_log(caplog)


@pytest.mark.parametrize("ca", CA_DAU, ids=lambda c: c.id)
async def test_dau_ctx_khong_vao_log(may_khach, loi_tho, caplog, validator_mang_dau, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_dau_truoc_chuan_hoa(r, caplog, loi_tho, validator_mang_dau, ca)
    assert DAU_CTX not in _toan_bo_log(caplog)


# =====================================================================================================
# Nhánh Admin tạo người dùng (tự trả 422 từ ``Form``) — hợp đồng ``{detail, errors: [{field, message}]}``
# =====================================================================================================
FORM_ADMIN = {"username": "giab0admin", "email": EMAIL_GIA, "full_name": "Gia B0"}


async def _admin_tao(may_khach, mat_khau: str):
    r = await may_khach.post("/api/admin/users", data={**FORM_ADMIN, "password": mat_khau})
    assert r.status_code == 422, r.text
    than = r.json()
    assert than["detail"] == eh.ADMIN_FORM_422_DETAIL, than
    loi_mat_khau = [e for e in than["errors"] if e.get("field") == "password"]
    assert loi_mat_khau, than
    return r, loi_mat_khau


async def test_admin_tao_hop_dong_422_cau_tieng_viet_co_dinh(may_khach):
    # Mật khẩu yếu như ``tests/api/test_admin_users.py`` (``TestUsers.WEAK_PASSWORD`` = "123") ⇒ quá ngắn
    # ⇒ ô mật khẩu MỚI sai luật ⇒ nguyên câu luật (lượt câu luật, owner 05-12 17:27).
    _, loi = await _admin_tao(may_khach, "123")
    assert loi[0]["message"] == eh.PASSWORD_RULE_422_MESSAGE
    assert set(loi[0]) == {"field", "message"}


def _dau_truoc_chuan_hoa_admin(validator_mang_dau) -> None:
    """Lỗi của ĐÚNG model nhánh Admin dựng (trước chuẩn hoá) có dấu trong msg và ctx."""
    with pytest.raises(PydanticValidationError) as ei:
        schemas.AdminUserCreate(**FORM_ADMIN, password=GIA_DAU_MAT_KHAU)
    loi = [e for e in ei.value.errors() if e["type"] == "b0_dau_nhan_biet"]
    assert loi and DAU_MSG in loi[0]["msg"] and DAU_CTX in repr(loi[0].get("ctx")), loi
    assert validator_mang_dau["lan"] > 0


async def test_admin_tao_dau_msg_khong_ra_phan_hoi(may_khach, validator_mang_dau):
    _dau_truoc_chuan_hoa_admin(validator_mang_dau)
    r, _ = await _admin_tao(may_khach, GIA_DAU_MAT_KHAU)
    assert DAU_MSG not in r.text


async def test_admin_tao_dau_ctx_khong_ra_phan_hoi(may_khach, validator_mang_dau):
    _dau_truoc_chuan_hoa_admin(validator_mang_dau)
    r, _ = await _admin_tao(may_khach, GIA_DAU_MAT_KHAU)
    assert DAU_CTX not in r.text


# =====================================================================================================
# Route KHÔNG nhận mật khẩu: giữ nguyên hành vi trước B0
# =====================================================================================================
async def test_route_khong_nhan_mat_khau_giu_nguyen_phan_hoi(may_khach):
    """``/forgot-password`` có chữ "password" trong ĐƯỜNG DẪN nhưng mô hình không có trường mật khẩu ⇒
    vị từ theo mô hình KHÔNG chạm: phản hồi vẫn mang ``input`` / ``msg`` như trước."""
    gia = "GIA-B0-khong-phai-email"
    r = await may_khach.post("/api/auth/forgot-password", json={"email": gia})
    assert r.status_code == 422, r.text
    loi = r.json()["errors"]
    assert any(e.get("input") == gia and "msg" in e for e in loi), loi


# =====================================================================================================
# Bộ kiểm kê route (bản 5 H″.2–H″.6 + bản 6 điểm 1–2)
# =====================================================================================================
def _kiem_ke():
    return eh.password_route_inventory(fastapi_app)


def test_danh_sach_mong_doi_bang_ket_qua_nhan_dien():
    nhan_dien = {
        k
        for r, v in _kiem_ke()
        if isinstance(r, APIRoute) and v.receives_password
        for k in v.keys
    }
    assert nhan_dien == set(EXPECTED_PASSWORD_ROUTES), (
        "thiếu: %s · thừa: %s"
        % (sorted(set(EXPECTED_PASSWORD_ROUTES) - nhan_dien), sorted(nhan_dien - set(EXPECTED_PASSWORD_ROUTES)))
    )


def _route_that(method: str, path: str) -> APIRoute:
    hits = [r for r in fastapi_app.routes if isinstance(r, APIRoute) and r.path == path and method in r.methods]
    assert len(hits) == 1, hits
    return hits[0]


def test_dang_nhap_nhan_dien_qua_dependency_con():
    """``OAuth2PasswordRequestForm`` khai ``password`` ở DEPENDENCY CON, không ở thân của endpoint."""
    route = _route_that("POST", "/api/auth/login")
    assert not any(eh._is_password_name(f.name) for f in route.dependant.body_params)
    assert eh.classify_route(route).password_names == frozenset({"password"})


def _route_thu(endpoint, path="/thu", methods=("POST",)) -> APIRoute:
    app = FastAPI()
    app.add_api_route(path, endpoint, methods=list(methods))
    return [r for r in app.routes if isinstance(r, APIRoute)][0]


class _AliasChuoi(BaseModel):
    secret_value: str = Field(validation_alias="password")


class _AliasPathRieng(BaseModel):
    secret_value: str = Field(validation_alias=AliasPath("thong_tin", "password"))


class _AliasChoicesChuoi(BaseModel):
    secret_value: str = Field(validation_alias=AliasChoices("ma_bi_mat", "password"))


class _AliasPathTrongChoices(BaseModel):
    secret_value: str = Field(validation_alias=AliasChoices("ma_bi_mat", AliasPath("ho_so", "password")))


class _MoHinhTrong(BaseModel):
    new_password: str


class _MoHinhLong(BaseModel):
    ghi_chu: str
    chi_tiet: Optional[list[_MoHinhTrong]] = None


class _KhongMatKhau(BaseModel):
    ghi_chu: str
    so_luong: int


def _nhan_dien(model) -> eh.PasswordRouteVerdict:
    async def ep(than: model):  # type: ignore[valid-type]
        return {}

    return eh.classify_route(_route_thu(ep))


def test_alias_validation_alias_chuoi():
    assert "password" in _nhan_dien(_AliasChuoi).password_names


def test_alias_aliaspath_rieng():
    assert "password" in _nhan_dien(_AliasPathRieng).password_names


def test_alias_chuoi_trong_aliaschoices():
    assert "password" in _nhan_dien(_AliasChoicesChuoi).password_names


def test_alias_aliaspath_trong_aliaschoices():
    assert "password" in _nhan_dien(_AliasPathTrongChoices).password_names


def test_model_long_nhan_dien():
    assert _nhan_dien(_MoHinhLong).password_names == frozenset({"new_password"})


def test_doi_chung_model_khong_mat_khau_khong_nhan_dien():
    v = _nhan_dien(_KhongMatKhau)
    assert v.unreadable is None and not v.receives_password


def test_mount_co_route_duoc_duyet():
    con = FastAPI()

    async def ep(than: _MoHinhTrong):
        return {}

    con.add_api_route("/doi", ep, methods=["POST"])
    cha = FastAPI()
    cha.mount("/con", con)
    nhan_dien = {k for _, v in eh.password_route_inventory(cha) if v.receives_password for k in v.keys}
    assert "POST /con/doi" in nhan_dien


# --- Đọc thân thủ công: phân loại theo ROUTE (bản 6 điểm 2) ---------------------------------------
def test_route_moi_goi_lai_ham_doc_than_cu_bi_thay_chua_phan_loai():
    async def ep_moi(request: Request):
        return await zalo_webhooks.zalo_webhook(request, db=None)

    v = eh.classify_route(_route_thu(ep_moi, path="/api/thu-b0/doc-than"))
    assert v.body_reader and not v.manually_classified
    assert v.receives_password  # chưa phân loại ⇒ chuẩn hoá (fail-safe)


def test_khoa_tinh_moi_route_doc_than_da_phan_loai():
    chua = [v.keys for r, v in _kiem_ke() if v.body_reader and not v.manually_classified]
    assert chua == [], "route đọc thân thủ công CHƯA phân loại: %s" % chua


def test_khoa_tinh_phan_loai_khong_thua():
    doc_than = {k for _, v in _kiem_ke() if v.body_reader for k in v.keys}
    thua = (set(eh.MANUAL_BODY_PASSWORD_ROUTES) | set(eh.MANUAL_BODY_NOT_PASSWORD_ROUTES)) - doc_than
    assert not thua, "phân loại trỏ tới route không còn / không đọc thân: %s" % sorted(thua)


def _ham_doc_than_trong_ma_nguon():
    """Quét TĨNH ``app/``: mọi hàm có ``<request>.json|body|form|stream|receive|_receive`` trên tham số
    tên ``request`` / ``req`` hoặc chú thích ``Request``."""
    out = []
    for p in sorted(APP_DIR.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        module = "app." + ".".join(p.relative_to(APP_DIR).with_suffix("").parts)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            ten_req = {
                a.arg
                for a in node.args.args + node.args.kwonlyargs
                if a.arg in ("request", "req")
                or (a.annotation is not None and ast.unparse(a.annotation).split(".")[-1] == "Request")
            }
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Attribute)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id in ten_req
                    and sub.attr in ("json", "body", "form", "stream", "receive", "_receive")
                ):
                    out.append((module.removesuffix(".__init__"), node.name, node.lineno))
                    break
    return out


def test_khoa_tinh_moi_ham_doc_than_deu_co_route_da_phan_loai_cham_toi():
    tim_thay = _ham_doc_than_trong_ma_nguon()
    assert tim_thay, "quét tĩnh không thấy hàm đọc thân nào — phép quét hỏng"
    doc_truc_tiep: set = set()
    for r, v in _kiem_ke():
        if isinstance(r, APIRoute) and v.body_reader:
            stack = [r.dependant]
            while stack:
                d = stack.pop()
                if d.call is not None:
                    eh._function_reads_body(d.call, direct_readers=doc_truc_tiep)
                stack.extend(d.dependencies)
    # So theo (đuôi đường dẫn tệp trong ``app/``, tên hàm) — không theo số dòng (dòng của decorator).
    ten_cham_toi = {
        (c.co_filename.replace("\\", "/").rsplit("/app/", 1)[-1], c.co_name) for c in doc_truc_tiep
    }
    khong_cham = []
    for module, ten, dong in tim_thay:
        duoi = "/".join(module.split(".")[1:]) + ".py"
        if (duoi, ten) not in ten_cham_toi and (duoi.replace(".py", "/__init__.py"), ten) not in ten_cham_toi:
            khong_cham.append((module, ten, dong))
    assert not khong_cham, "hàm đọc thân KHÔNG route đã phân loại nào chạm tới: %s" % khong_cham


# --- Fail-safe (bản 5 H″.6) ------------------------------------------------------------------------
def test_fail_safe_khong_co_route():
    assert eh.route_receives_password(None) is True


def test_fail_safe_route_khong_phai_apiroute():
    async def ep(request):
        return None

    assert eh.route_receives_password(Route("/thu-b0", ep)) is True


def test_fail_safe_metadata_khong_doc_duoc(monkeypatch):
    async def ep(than: _KhongMatKhau):
        return {}

    route = _route_thu(ep, path="/thu-b0/hong")

    def hong(*a, **k):
        raise RuntimeError("giả lập metadata hỏng")

    monkeypatch.setattr(eh, "_password_names_in_type", hong)
    assert eh.route_receives_password(route) is True


async def test_fail_safe_422_route_doc_than_chua_phan_loai_qua_handler_that(loi_tho):
    """Route MỚI đọc thân qua hàm cũ, chưa phân loại: 422 (tham số đường dẫn) đi qua ĐÚNG handler thật
    (``register_exception_handlers``) ⇒ phản hồi không còn chuỗi giả."""
    app = FastAPI()
    eh.register_exception_handlers(app)

    async def ep(so: int, request: Request):
        return await zalo_webhooks.zalo_webhook(request, db=None)

    app.add_api_route("/thu-b0/{so}", ep, methods=["POST"])
    gia = "GIA-B0-so-gia"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        r = await c.post("/thu-b0/" + gia)
    assert r.status_code == 422 and loi_tho and gia in repr(loi_tho[-1]), r.text
    assert gia not in r.text


# =====================================================================================================
# LƯỢT CÂU LUẬT Ô MẬT KHẨU (05-12-2026, owner 17:27) — lỗi LUẬT ở ô mật khẩu MỚI hiện nguyên câu luật
# cố định thay cho câu chung "Giá trị chưa đạt yêu cầu.". Tầng chủ sở hữu: ``exception_handlers.py``
# (``PASSWORD_RULE_422_MESSAGE`` + ``fixed_422_message_at``).
# Trường MỚI = ``password`` / ``new_password`` VÀ ``type`` ∈ {value_error, string_too_short}. Trường CŨ /
# xác minh và ``type`` khác giữ câu theo bảng 15 câu. Mật khẩu trong mọi ca vẫn là chuỗi GIẢ.
# =====================================================================================================
# Câu luật chép TAY (không lấy từ ``eh``) — ca khoá nguyên văn so với hằng thật, tránh so hằng với chính nó.
CAU_LUAT = (
    "Mật khẩu phải có ít nhất 12 ký tự, gồm chữ hoa, chữ thường, chữ số và một ký tự đặc biệt (@ $ ! % * ? &)."
)
CAU_CHUNG_VALUE_ERROR = "Giá trị chưa đạt yêu cầu."
CAU_NGAN_HON = "Giá trị ngắn hơn độ dài tối thiểu."
CAU_THEO_BANG = {
    "missing": "Thiếu thông tin bắt buộc.",
    "string_type": "Giá trị phải là chuỗi ký tự.",
}

GIA_THIEU_HOA = "gia-b0-thieu-hoa-x9!"  # thường + số + đặc biệt, 20 ký tự, THIẾU chữ hoa ⇒ value_error
GIA_NGAN = "Gb0-ng!9"  # đủ bốn nhóm nhưng 8 ký tự < 12 ⇒ string_too_short
# 16 ký tự, MỌI ký tự vắng ở câu luật và ở khung phản hồi; thiếu chữ thường ⇒ value_error.
GIA_KHONG_CHUNG_KY_TU = "QZJXK~^|QZJXK~^|"
GIA_YEU_CHO_TRUONG_XAC_MINH = ["", "a", "ab", "abc12", "KHONG-CO-SO-NAO", "11111111111"]


def _loi_tai(r, loc) -> list:
    return [e for e in r.json()["errors"] if list(e["loc"]) == list(loc)]


# Mỗi route nhận ô mật khẩu MỚI (trừ Admin tạo — nhánh riêng bên dưới) × {thiếu chữ hoa, ngắn hơn 12}.
CA_CAU_LUAT = [
    Ca("thieu_hoa-register", "/api/auth/register", ("body", "password"), "value_error", GIA_THIEU_HOA,
       json={"username": "giab0u", "email": EMAIL_GIA, "password": GIA_THIEU_HOA}),
    Ca("ngan-register", "/api/auth/register", ("body", "password"), "string_too_short", GIA_NGAN,
       json={"username": "giab0u", "email": EMAIL_GIA, "password": GIA_NGAN}),
    Ca("thieu_hoa-reset", "/api/auth/reset-password", ("body", "new_password"), "value_error", GIA_THIEU_HOA,
       json={"token": "gia-b0-token", "new_password": GIA_THIEU_HOA}),
    Ca("ngan-reset", "/api/auth/reset-password", ("body", "new_password"), "string_too_short", GIA_NGAN,
       json={"token": "gia-b0-token", "new_password": GIA_NGAN}),
    Ca("thieu_hoa-change", "/api/auth/change-password", ("body", "new_password"), "value_error", GIA_THIEU_HOA,
       json={"old_password": GIA_HOP_LE, "new_password": GIA_THIEU_HOA}),
    Ca("ngan-change", "/api/auth/change-password", ("body", "new_password"), "string_too_short", GIA_NGAN,
       json={"old_password": GIA_HOP_LE, "new_password": GIA_NGAN}),
    Ca("thieu_hoa-admin_set", "/api/admin/users/1/password", ("body", "new_password"), "value_error",
       GIA_THIEU_HOA, json={"new_password": GIA_THIEU_HOA}),
    Ca("ngan-admin_set", "/api/admin/users/1/password", ("body", "new_password"), "string_too_short",
       GIA_NGAN, json={"new_password": GIA_NGAN}),
]


def test_cau_luat_hang_dung_nguyen_van():
    assert eh.PASSWORD_RULE_422_MESSAGE == CAU_LUAT


@pytest.mark.parametrize("ca", CA_CAU_LUAT, ids=lambda c: c.id)
async def test_cau_luat_hien_nguyen_van_o_ba_route_handler_chung(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert [e["msg"] for e in _loi_tai(r, ca.loc)] == [CAU_LUAT], r.text


@pytest.mark.parametrize("ca", CA_CAU_LUAT, ids=lambda c: c.id)
async def test_cau_luat_khong_chua_chuoi_gia_o_phan_hoi(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert ca.dau not in r.text


@pytest.mark.parametrize("ca", CA_CAU_LUAT, ids=lambda c: c.id)
async def test_cau_luat_khong_chua_chuoi_gia_o_log(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert ca.dau not in _toan_bo_log(caplog)


# --- Nhánh Admin tạo người dùng (tự trả 422 từ ``Form``) -----------------------------------------------
CA_CAU_LUAT_ADMIN_TAO = [("thieu_hoa", GIA_THIEU_HOA, "value_error"), ("ngan", GIA_NGAN, "string_too_short")]


@pytest.mark.parametrize("gia,loai", [(g, t) for _, g, t in CA_CAU_LUAT_ADMIN_TAO],
                         ids=[k for k, _, _ in CA_CAU_LUAT_ADMIN_TAO])
async def test_cau_luat_hien_nguyen_van_o_admin_tao(may_khach, gia, loai):
    with pytest.raises(PydanticValidationError) as ei:  # lỗi thô của ĐÚNG model nhánh dựng: đúng ``type``
        schemas.AdminUserCreate(**FORM_ADMIN, password=gia)
    assert [e["type"] for e in ei.value.errors() if e["loc"] == ("password",)] == [loai]
    _, loi = await _admin_tao(may_khach, gia)
    assert [e["message"] for e in loi] == [CAU_LUAT]


@pytest.mark.parametrize("gia,loai", [(g, t) for _, g, t in CA_CAU_LUAT_ADMIN_TAO],
                         ids=[k for k, _, _ in CA_CAU_LUAT_ADMIN_TAO])
async def test_cau_luat_khong_chua_chuoi_gia_o_admin_tao(may_khach, gia, loai):
    with pytest.raises(PydanticValidationError) as ei:
        schemas.AdminUserCreate(**FORM_ADMIN, password=gia)
    assert gia in repr(ei.value.errors()), "lỗi thô KHÔNG chứa giá trị — ca không chạm đường lọt"
    r, _ = await _admin_tao(may_khach, gia)
    assert gia not in r.text


# --- Trường mật khẩu CŨ / xác minh và ``type`` khác: KHÔNG hiện câu luật -------------------------------
CA_TRUONG_CU_XAC_MINH = [
    Ca("old_password-doi_mat_khau", "/api/auth/change-password", ("body", "old_password"), "string_type",
       GIA_KHAC, json={"old_password": {"lot": GIA_KHAC}, "new_password": GIA_HOP_LE}),
    Ca("password-mfa_disable", "/api/auth/mfa/disable", ("body", "password"), "string_type", GIA_KHAC,
       json={"password": {"lot": GIA_KHAC}}),
    Ca("password-mfa_backup", "/api/auth/mfa/backup-codes", ("body", "password"), "string_type", GIA_KHAC,
       json={"password": {"lot": GIA_KHAC}}),
]


@pytest.mark.parametrize("ca", CA_TRUONG_CU_XAC_MINH, ids=lambda c: c.id)
async def test_truong_cu_va_xac_minh_giu_cau_theo_bang(may_khach, loi_tho, caplog, ca):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert [e["msg"] for e in _loi_tai(r, ca.loc)] == [CAU_THEO_BANG[ca.type]], r.text
    assert all(e["msg"] != CAU_LUAT for e in r.json()["errors"]), r.text


async def test_dang_nhap_thieu_password_giu_cau_theo_bang(may_khach, caplog):
    """Đăng nhập (``password`` xác minh, khai ở dependency con) thiếu trường: ``missing`` của biểu mẫu có
    ``input`` = ``None`` (không có giá trị nào để lọt) nên không dùng ``_khang_dinh_nhanh_da_chay``."""
    caplog.set_level(logging.INFO)
    r = await may_khach.post("/api/auth/login", data={"username": "giab0"})
    assert r.status_code == 422, r.text
    assert _ban_ghi_info_422(caplog), "thiếu bản ghi INFO của handler 422 chung"
    loi = _loi_tai(r, ("body", "password"))
    assert [(e["type"], e["msg"]) for e in loi] == [("missing", CAU_THEO_BANG["missing"])], r.text
    assert all(e["msg"] != CAU_LUAT for e in r.json()["errors"]), r.text


class _DoiMatKhauThu(BaseModel):
    """Mô hình THỬ: ép HAI trường mật khẩu CŨ / xác minh sinh đúng hai ``type`` của luật (``string_too_short``,
    ``value_error``) — hôm nay chúng là ``str`` trần nên không sinh được — cạnh một trường MỚI."""

    old_password: constr(min_length=12)
    current_password: str
    new_password: constr(min_length=12)

    @field_validator("current_password")
    @classmethod
    def _luon_sai(cls, v: str) -> str:
        raise ValueError("loi gia cua truong xac minh")


async def _loi_mo_hinh_thu() -> dict:
    app = FastAPI()
    eh.register_exception_handlers(app)

    async def ep(than: _DoiMatKhauThu):
        return {}

    app.add_api_route("/thu-b0/doi-mat-khau", ep, methods=["POST"])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        r = await c.post(
            "/thu-b0/doi-mat-khau",
            json={"old_password": "ngan", "current_password": "GIA-B0-xac-minh", "new_password": "ngan"},
        )
    assert r.status_code == 422, r.text
    return {e["loc"][-1]: e for e in r.json()["errors"]}


@pytest.mark.parametrize(
    "truong,loai,cau",
    [
        ("old_password", "string_too_short", CAU_NGAN_HON),
        ("current_password", "value_error", CAU_CHUNG_VALUE_ERROR),
        ("new_password", "string_too_short", CAU_LUAT),
    ],
)
async def test_cau_luat_chi_o_truong_moi_tren_mo_hinh_thu(truong, loai, cau):
    loi = await _loi_mo_hinh_thu()
    assert loi[truong]["type"] == loai, loi  # đúng ``type`` của luật ⇒ chỉ ``loc`` quyết định câu
    assert loi[truong]["msg"] == cau, loi


# --- Trường KHÁC (email, tên đăng nhập) cũng ``value_error`` / ``string_too_short`` nhưng KHÔNG nhận câu luật
CA_TRUONG_KHAC_CUNG_TYPE = [
    (Ca("email-register", "/api/auth/register", ("body", "email"), "value_error", "GIA-B0-khong-phai-email",
        json={"username": "giab0u", "email": "GIA-B0-khong-phai-email", "password": GIA_HOP_LE}),
     CAU_CHUNG_VALUE_ERROR),
    (Ca("username_ngan-register", "/api/auth/register", ("body", "username"), "string_too_short", "ab",
        json={"username": "ab", "email": EMAIL_GIA, "password": GIA_HOP_LE}),
     CAU_NGAN_HON),
]


@pytest.mark.parametrize("ca,cau", CA_TRUONG_KHAC_CUNG_TYPE, ids=[c.id for c, _ in CA_TRUONG_KHAC_CUNG_TYPE])
async def test_truong_khac_cung_type_giu_cau_chung_o_handler_chung(may_khach, loi_tho, caplog, ca, cau):
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    assert [e["msg"] for e in _loi_tai(r, ca.loc)] == [cau], r.text
    assert all(e["msg"] != CAU_LUAT for e in r.json()["errors"]), r.text


async def test_email_sai_o_form_admin_giu_cau_chung(may_khach):
    form = {**FORM_ADMIN, "email": "GIA-B0-khong-phai-email", "password": GIA_HOP_LE}
    with pytest.raises(PydanticValidationError) as ei:  # lỗi thô: ``value_error`` — cùng ``type`` với lỗi luật
        schemas.AdminUserCreate(**form)
    assert [e["type"] for e in ei.value.errors() if e["loc"] == ("email",)] == ["value_error"]
    r = await may_khach.post("/api/admin/users", data=form)
    assert r.status_code == 422, r.text
    loi = r.json()["errors"]
    assert [e["message"] for e in loi if e["field"] == "email"] == [CAU_CHUNG_VALUE_ERROR], loi
    assert all(e["message"] != CAU_LUAT for e in loi), loi


async def test_loi_dong_thoi_cau_luat_chi_gan_cho_mat_khau(may_khach):
    """Email sai VÀ mật khẩu thiếu chữ hoa trong CÙNG một yêu cầu: mỗi trường nhận câu của MÌNH."""
    form = {**FORM_ADMIN, "email": "GIA-B0-khong-phai-email", "password": GIA_THIEU_HOA}
    r = await may_khach.post("/api/admin/users", data=form)
    assert r.status_code == 422, r.text
    theo_truong = {e["field"]: e["message"] for e in r.json()["errors"]}
    assert theo_truong == {"email": CAU_CHUNG_VALUE_ERROR, "password": CAU_LUAT}, theo_truong


# --- Câu luật là HẰNG CHỮ: không phụ thuộc, không chứa giá trị nhập -----------------------------------
async def test_cau_luat_khong_phu_thuoc_gia_tri_nhap(may_khach):
    cau = []
    for gia in (GIA_THIEU_HOA, GIA_NGAN, "Z" * 24):
        r = await may_khach.post(
            "/api/auth/reset-password", json={"token": "gia-b0-token", "new_password": gia}
        )
        assert r.status_code == 422, r.text
        cau += [e["msg"] for e in _loi_tai(r, ("body", "new_password"))]
    assert cau == [CAU_LUAT] * 3, cau


@pytest.mark.parametrize("duong", ["handler_chung", "admin_tao"])
async def test_cau_luat_khong_chua_ky_tu_nao_cua_gia_tri_nhap(may_khach, duong):
    gia = GIA_KHONG_CHUNG_KY_TU
    # Tiền điều kiện (của chính ca): giá trị thử dùng ký tự mà câu luật KHÔNG có.
    assert not (set(gia) & set(CAU_LUAT)), sorted(set(gia) & set(CAU_LUAT))
    if duong == "handler_chung":
        r = await may_khach.post(
            "/api/auth/reset-password", json={"token": "gia-b0-token", "new_password": gia}
        )
        assert r.status_code == 422, r.text
        cau = [e["msg"] for e in _loi_tai(r, ("body", "new_password"))]
    else:
        r, loi = await _admin_tao(may_khach, gia)
        cau = [e["message"] for e in loi]
    assert cau == [CAU_LUAT], r.text
    assert not (set(cau[0]) & set(gia))
    assert not (set(r.text) & set(gia)), sorted(set(r.text) & set(gia))


# --- Câu luật phải KHỚP luật hiện hành ở ``app/schemas/user.py`` (bước B đổi luật ⇒ đổi hằng cùng lúc) ----
def test_cau_luat_khop_luat_hien_hanh_do_dai():
    so = int(re.search(r"ít nhất (\d+) ký tự", eh.PASSWORD_RULE_422_MESSAGE).group(1))
    adapter = TypeAdapter(schemas_user.PasswordStr)
    assert adapter.validate_python("a" * so) == "a" * so
    with pytest.raises(PydanticValidationError):
        adapter.validate_python("a" * (so - 1))


def test_cau_luat_khop_luat_hien_hanh_ky_tu_dac_biet():
    liet_ke = set(re.search(r"\(([^)]*)\)", eh.PASSWORD_RULE_422_MESSAGE).group(1).split())
    chap_nhan = set()
    for c in string.punctuation:
        try:
            schemas_user.validate_password_strength_logic("Aa1" + c)
        except ValueError:
            continue
        chap_nhan.add(c)
    assert chap_nhan == liet_ke, (sorted(chap_nhan), sorted(liet_ke))


@pytest.mark.parametrize(
    "gia,nhom",
    [("aa1@", "chữ hoa"), ("AA1@", "chữ thường"), ("Aaa@", "chữ số")],
    ids=["thieu_hoa", "thieu_thuong", "thieu_so"],
)
def test_cau_luat_khop_luat_hien_hanh_nhom_ky_tu(gia, nhom):
    assert nhom in eh.PASSWORD_RULE_422_MESSAGE
    assert schemas_user.validate_password_strength_logic("Aa1@") == "Aa1@"
    with pytest.raises(ValueError):
        schemas_user.validate_password_strength_logic(gia)


# --- Trường xác minh là ``str`` TRẦN ⇒ không bao giờ sinh lỗi luật (nên dùng chung tên ``password`` là an toàn)
def _truong_theo_ten(route: APIRoute, ten: str) -> list:
    out, stack = [], [route.dependant]
    while stack:
        d = stack.pop()
        out += [f for f in d.body_params if f.name == ten]
        stack.extend(d.dependencies)
    return out


def test_truong_xac_minh_dang_nhap_la_str_tran():
    truong = _truong_theo_ten(_route_that("POST", "/api/auth/login"), "password")
    assert len(truong) == 1, truong
    for gia in GIA_YEU_CHO_TRUONG_XAC_MINH:
        gia_tri, loi = truong[0].validate(gia, {}, loc=("body", "password"))
        assert loi == [] and gia_tri == gia, (gia, loi)


@pytest.mark.parametrize(
    "tao",
    [
        lambda g: schemas.MfaDisableRequest(password=g),
        lambda g: schemas.MfaBackupCodesRequest(password=g),
        lambda g: schemas.ChangePasswordSchema(old_password=g, new_password=GIA_HOP_LE),
    ],
    ids=["mfa_disable.password", "mfa_backup.password", "change.old_password"],
)
def test_truong_xac_minh_schema_la_str_tran(tao):
    for gia in GIA_YEU_CHO_TRUONG_XAC_MINH:
        tao(gia)  # không ném ⇒ không thể sinh ``value_error`` / ``string_too_short``


# =====================================================================================================
# LƯỢT GIỮ KHOÁ ``msg`` (05-12-2026) — HỢP ĐỒNG 422 VỚI GIAO DIỆN
# -----------------------------------------------------------------------------------------------------
# Trước B0 handler 422 chung trả ``errors[] = {type, loc, msg, input, [ctx]}``; giao diện đọc ``loc`` +
# ``msg`` ở ``readApiError`` (``frontend/src/lib/error-handler.ts``) và LOẠI phần tử thiếu ``msg`` ⇒
# ``validation = []`` ⇒ mất câu "ô X chưa hợp lệ" theo nhãn ô. Lượt B0 đầu đổi tên ``msg`` thành ``message``
# ⇒ hồi quy giao diện ở cả tám route. Hợp đồng nay: tập khoá của MỖI phần tử ⊇ {type, loc, msg} và KHÔNG có
# khoá mang giá trị (``input`` / ``ctx`` / ``url``). Nhánh Admin tạo giữ hợp đồng cũ ``field`` / ``message``
# (b87d0f7a trả đúng tên ấy; giao diện form Admin chỉ đọc ``detail`` dạng chuỗi — ``useAdminCreateUser``).
# Các tập khoá chép TAY (không lấy từ ``eh``) để ca không so hằng với chính nó.
# =====================================================================================================
KHOA_GIAO_DIEN_DOC = {"type", "loc", "msg"}
KHOA_MANG_GIA_TRI = {"input", "ctx", "url"}
DETAIL_ADMIN_TAO_CU = "Validation Error"  # b87d0f7a: ``"detail": "Validation Error"`` — chép tay
MAU_422_TUONG_DOI = "frontend/src/test/fixtures/422-route-mat-khau-b0.json"


async def _loi_hop_dong(may_khach, loi_tho, caplog, ca: Ca) -> list:
    """``errors[]`` của MỘT route nhận mật khẩu qua handler chung (đã khẳng định nhánh chạy, chống xanh giả)."""
    caplog.set_level(logging.INFO)
    r = await _gui(may_khach, ca)
    _khang_dinh_nhanh_da_chay(r, caplog, loi_tho, ca)
    loi = r.json()["errors"]
    assert loi, r.text
    return loi


@pytest.mark.parametrize("ca", CA_HINH_DANG, ids=lambda c: c.id)
async def test_hop_dong_422_moi_loi_co_du_khoa_giao_dien_doc(may_khach, loi_tho, caplog, ca):
    for e in await _loi_hop_dong(may_khach, loi_tho, caplog, ca):
        assert KHOA_GIAO_DIEN_DOC <= set(e), e


@pytest.mark.parametrize("ca", CA_HINH_DANG, ids=lambda c: c.id)
async def test_hop_dong_422_khong_khoa_mang_gia_tri(may_khach, loi_tho, caplog, ca):
    for e in await _loi_hop_dong(may_khach, loi_tho, caplog, ca):
        assert not (KHOA_MANG_GIA_TRI & set(e)), e


@pytest.mark.parametrize("ca", CA_HINH_DANG, ids=lambda c: c.id)
async def test_hop_dong_422_msg_la_chuoi_khong_rong(may_khach, loi_tho, caplog, ca):
    """``readApiError`` chỉ nhận phần tử có ``msg`` là chuỗi KHÔNG rỗng (``asString``)."""
    for e in await _loi_hop_dong(may_khach, loi_tho, caplog, ca):
        assert isinstance(e["msg"], str) and e["msg"].strip(), e


async def test_hop_dong_422_admin_tao_detail_la_chuoi_cu(may_khach):
    """Form Admin tạo người dùng đọc ``detail`` (``useAdminCreateUser.onError``: ``typeof detail === "string"``)."""
    r, _ = await _admin_tao(may_khach, "123")
    assert r.json()["detail"] == DETAIL_ADMIN_TAO_CU, r.text


async def test_hop_dong_422_admin_tao_giu_khoa_field_va_message(may_khach):
    """Nhánh Admin tạo giữ ``errors[] = {field, message}`` như b87d0f7a (client cũ); ``message`` chuỗi không rỗng."""
    r, _ = await _admin_tao(may_khach, "123")
    loi = r.json()["errors"]
    assert loi, r.text
    for e in loi:
        assert {"field", "message"} <= set(e), e
        assert isinstance(e["field"], str) and e["field"], e
        assert isinstance(e["message"], str) and e["message"].strip(), e


# --- Mẫu 422 DÙNG CHUNG với giao diện: thân THẬT của handler == tệp mẫu mà Vitest đọc -----------------
async def test_mau_422_dung_chung_voi_giao_dien_bang_phan_hoi_that(may_khach):
    """Thân 422 THẬT của ``POST /api/auth/reset-password`` (thiếu ``token`` + mật khẩu mới sai luật) ==
    ``frontend/src/test/fixtures/422-route-mat-khau-b0.json``. Giao diện đọc đúng tệp này
    (``frontend/src/lib/error-handler.mat-khau-422.test.ts``) ⇒ hai bên khoá cùng MỘT khuôn; đổi handler mà
    không đổi tệp mẫu (hoặc ngược lại) ⇒ đỏ."""
    r = await may_khach.post("/api/auth/reset-password", json={"new_password": GIA_THIEU_HOA})
    assert r.status_code == 422, r.text
    mau = json.loads((goc_repo_co(MAU_422_TUONG_DOI) / MAU_422_TUONG_DOI).read_text(encoding="utf-8"))
    assert r.json() == mau, json.dumps(r.json(), ensure_ascii=False)
