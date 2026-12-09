# -*- coding: utf-8 -*-
"""NK-422 (09-12-2026) — nhật ký KHÔNG ghi giá trị người dùng gửi: luật chung 422 + dây nối lỗi kiểm dữ liệu.

Owner 09-12: Q-NK-1 = gộp lỗi kiểm dữ liệu ném trong mã, Q-NK-2 = không cờ gỡ lỗi. Kế hoạch
``KE-HOACH-LUAT-NHAT-KY-422-CHUNG`` bản 3 (= bản 2 + sửa).

Tầng CHỦ SỞ HỮU:
* nhật ký 422 → handler 422 ``app/middleware/exception_handlers.py::pydantic_validation_error_handler`` — MỘT luật cho
  MỌI route: ``errors`` = ``_safe_422_error_for_log(raw_errors, route)`` (chỉ ``type`` + ``loc`` đã lọc), ``path`` =
  KHUÔN route (``_route_path_for_log``). PHẢN HỒI cho chính người gửi KHÔNG đổi.
* lỗi kiểm dữ liệu ném trong mã → cửa ra ``app/core/log_redaction.py`` (đo ở ``tests/unit/test_nk_cua_ra_loi_kiem_du_lieu.py``,
  tiến trình con). Ở đây chỉ đo DÂY NỐI (NK-7f, NK-8a/8b) qua handler thật.

Cách đo (mỗi ca MỘT bất biến — CLAUDE.md §3):
* Request THẬT tới route THẬT của ``fastapi_app`` (§10 wiring) khi có route hợp; route THỬ (``register_exception_handlers``
  thật) cho dạng lỗi mà không route thật nào sinh được ổn định (validator chép giá trị vào ``msg`` / ``ctx``, khoá thừa
  ``extra="forbid"``, header có kiểu, lỗi ném trong endpoint).
* Bản ghi CHỤP NGAY TẠI TẦNG PHÁT: một handler gắn vào logger ``app`` (cha của mọi logger ứng dụng) — chạy TRƯỚC handler
  gốc. Handler gốc do ``configure_logging`` dựng (``app.main`` gọi lúc nạp) có ``RedactingFilter`` SỬA bản ghi tại chỗ;
  chụp sau nó (caplog) là đo bộ lọc chứ không đo handler. Bản chụp: câu đã định dạng + traceback (nếu có ``exc_info``) +
  ``repr`` toàn bộ thuộc tính bản ghi (gồm ``extra``). Bản ghi của ``httpx`` (URL request) KHÔNG thuộc phép đo này.
* Trước mọi "không chứa chuỗi giả": khẳng định nhánh đã chạy — đúng mã trạng thái, có bản ghi của handler, và bản THÔ
  (gián điệp trên ``RequestValidationError.errors`` / ``str`` của ngoại lệ) CÓ chuỗi giả.
* Mọi chuỗi giả mang dấu ``GIANK`` (không bao giờ là dữ liệu thật).
"""
import ast
import inspect
import logging
import textwrap
import types

import pytest
from fastapi import FastAPI, Header
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from pydantic_core import PydanticCustomError

from app.core import deps
from app.main import fastapi_app
from app.middleware import exception_handlers as eh

pytestmark = pytest.mark.security

# --- Chuỗi GIẢ --------------------------------------------------------------------------------------
CCCD_GIA_1A = "GIANK1A-cccd-gia-0123456789"  # > 20 ký tự ⇒ string_too_long ở ``id_card_number``
DON_VI_GIA_5A = "GIANK5Adonvigia"  # query ``unit_id`` (int) ⇒ int_parsing
MA_CTV_GIA_5B = "GIANK5Bmactvgia"  # path ``collaborator_id`` (int) ⇒ int_parsing
HEADER_GIA_5C = "GIANK5Cheadergia"
KHOA_GIA_4 = "GIANK4khoathuagia"  # khoá JSON THỪA (extra="forbid") — tên khoá chính là dữ liệu
DAU_MSG_3B = "GIANK3B-dau-msg"
DAU_CTX_3A = "GIANK3A-dau-ctx"
GIA_7F = "GIANK7Fgiatri"
GIA_8 = "GIANK8giatri"

INFO_422 = "Request validation error"
SO_DIEN_THOAI_HOP_LE = "0912345678"


# =====================================================================================================
# Hạ tầng
# =====================================================================================================
class _ChupBanGhi(logging.Handler):
    """Chụp bản ghi NGAY khi logger ứng dụng phát (trước handler gốc + ``RedactingFilter``)."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.ban_ghi: list = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            cau = record.getMessage()
        except Exception:  # noqa: BLE001
            cau = repr(record.msg)
        khung = logging.Formatter().formatException(record.exc_info) if record.exc_info else ""
        self.ban_ghi.append(
            types.SimpleNamespace(
                name=record.name,
                levelno=record.levelno,
                cau=cau,
                khung=khung,
                thuoc_tinh=dict(record.__dict__),
                toan_bo=cau + "\n" + khung + "\n" + repr(record.__dict__),
            )
        )


@pytest.fixture
def chup():
    lg = logging.getLogger("app")
    h = _ChupBanGhi()
    muc_goc = lg.level
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    try:
        yield h
    finally:
        lg.removeHandler(h)
        lg.setLevel(muc_goc)


def _toan_bo(chup) -> str:
    return "\n".join(b.toan_bo for b in chup.ban_ghi)


def _ban_ghi_422(chup) -> list:
    return [
        b for b in chup.ban_ghi
        if b.name == eh.logger.name and b.levelno == logging.INFO and b.cau.startswith(INFO_422)
    ]


@pytest.fixture
def ghi_de_xac_thuc():
    """Ghi đè dependency xác thực bằng người dùng giả (không CSDL) — lỗi 422 xảy ra TRƯỚC mọi truy vấn."""
    nguoi_gia = types.SimpleNamespace(
        id=990422, role="admin", username="gia_nk422", status="active", mfa_enabled=True, unit_id=None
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
    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
def loi_tho(monkeypatch):
    """Gián điệp: lỗi THÔ (trước chuẩn hoá) mà handler 422 nhận."""
    bat: list = []
    goc = RequestValidationError.errors

    def gian_diep(self):
        r = goc(self)
        bat.append(r)
        return r

    monkeypatch.setattr(RequestValidationError, "errors", gian_diep)
    return bat


def _khang_dinh_422(r, chup, loi_tho, loc: tuple, kieu: str, gia: str) -> None:
    """Chống xanh giả: 422 + đúng ``loc`` / ``type`` trong phản hồi + có bản ghi INFO của handler + lỗi THÔ có chuỗi giả."""
    assert r.status_code == 422, r.text
    loi = r.json()["errors"]
    assert any(list(e["loc"]) == list(loc) and e["type"] == kieu for e in loi), loi
    assert _ban_ghi_422(chup), "thiếu bản ghi INFO của handler 422"
    assert loi_tho and gia in repr(loi_tho[-1]), "lỗi thô KHÔNG chứa chuỗi giả — ca không chạm đường lọt"


def _app_thu() -> FastAPI:
    """Ứng dụng thử với ĐÚNG bộ handler của ứng dụng thật."""
    app = FastAPI()
    eh.register_exception_handlers(app)
    return app


async def _goi(app: FastAPI, method: str, url: str, **kw):
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
    ) as c:
        return await c.request(method, url, **kw)


# =====================================================================================================
# NK-1, NK-2 — route THƯỜNG (tạo CTV: không mật khẩu, không bí mật) qua request THẬT
# =====================================================================================================
async def _gui_tao_ctv(may_khach):
    return await may_khach.post(
        "/api/collaborators",
        json={"full_name": "CTV giả NK-422", "phone": SO_DIEN_THOAI_HOP_LE, "id_card_number": CCCD_GIA_1A},
    )


async def test_nk1a_log_422_route_thuong_khong_chua_chuoi_gia(may_khach, chup, loi_tho):
    r = await _gui_tao_ctv(may_khach)
    _khang_dinh_422(r, chup, loi_tho, ("body", "id_card_number"), "string_too_long", CCCD_GIA_1A)
    assert CCCD_GIA_1A not in _toan_bo(chup)


async def test_nk1b_log_422_chi_con_khoa_type_loc(may_khach, chup, loi_tho):
    r = await _gui_tao_ctv(may_khach)
    _khang_dinh_422(r, chup, loi_tho, ("body", "id_card_number"), "string_too_long", CCCD_GIA_1A)
    loi_log = _ban_ghi_422(chup)[-1].thuoc_tinh["errors"]
    assert loi_log and all(set(e) == {"type", "loc"} for e in loi_log), loi_log


async def test_nk2_phan_hoi_422_route_thuong_giu_nguyen(may_khach, chup, loi_tho):
    """Phản hồi cho chính người gửi giữ hình dạng thô (``input`` + ``msg``)."""
    r = await _gui_tao_ctv(may_khach)
    _khang_dinh_422(r, chup, loi_tho, ("body", "id_card_number"), "string_too_long", CCCD_GIA_1A)
    loi = [e for e in r.json()["errors"] if list(e["loc"]) == ["body", "id_card_number"]]
    assert loi and "msg" in loi[0] and loi[0].get("input") == CCCD_GIA_1A, loi


# =====================================================================================================
# NK-3 — validator tự viết chép giá trị vào ``ctx`` / ``msg`` (route THỬ, handler thật)
# =====================================================================================================
class _MoHinhNk3(BaseModel):
    ghi_chu: str

    @field_validator("ghi_chu")
    @classmethod
    def _nem_dau(cls, v: str) -> str:
        raise PydanticCustomError("nk3_dau_nhan_biet", "Lỗi giả mang dấu " + DAU_MSG_3B, {"dau": DAU_CTX_3A})


async def _gui_nk3(chup, loi_tho):
    app = _app_thu()

    async def ep(than: _MoHinhNk3):
        return {}

    app.add_api_route("/thu-nk422/nk3", ep, methods=["POST"])
    r = await _goi(app, "POST", "/thu-nk422/nk3", json={"ghi_chu": "abc"})
    assert r.status_code == 422, r.text
    assert _ban_ghi_422(chup), "thiếu bản ghi INFO của handler 422"
    loi_dau = [e for e in (loi_tho[-1] if loi_tho else []) if e.get("type") == "nk3_dau_nhan_biet"]
    assert loi_dau and DAU_MSG_3B in loi_dau[0]["msg"] and DAU_CTX_3A in repr(loi_dau[0].get("ctx")), loi_dau
    return r


async def test_nk3a_dau_ctx_khong_vao_log(chup, loi_tho):
    await _gui_nk3(chup, loi_tho)
    assert DAU_CTX_3A not in _toan_bo(chup)


async def test_nk3b_dau_msg_khong_vao_log(chup, loi_tho):
    await _gui_nk3(chup, loi_tho)
    assert DAU_MSG_3B not in _toan_bo(chup)


# =====================================================================================================
# NK-4 — khoá JSON THỪA mang dữ liệu ⇒ ``loc`` thành nhãn; NK-4b — metadata hỏng ⇒ nhãn (fail-closed)
# =====================================================================================================
class _MoHinhNk4(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nk4_truong: str = ""


async def test_nk4_khoa_thua_ghi_nhan_khong_khai(chup, loi_tho):
    app = _app_thu()

    async def ep(than: _MoHinhNk4):
        return {}

    app.add_api_route("/thu-nk422/nk4", ep, methods=["POST"])
    r = await _goi(app, "POST", "/thu-nk422/nk4", json={KHOA_GIA_4: "x"})
    _khang_dinh_422(r, chup, loi_tho, ("body", KHOA_GIA_4), "extra_forbidden", KHOA_GIA_4)
    assert KHOA_GIA_4 not in _toan_bo(chup)


class _MoHinhNk4b(BaseModel):
    nk4b_truong: str

    model_config = ConfigDict(str_max_length=3)


async def test_nk4b_metadata_khong_doc_duoc_loc_thanh_nhan(chup, loi_tho, monkeypatch):
    """(Chuyển từ MFA-422 ``test_fail_safe_bi_mat_metadata_khong_doc_duoc``.) Bộ đọc tên khai ném ⇒ tập tên khai RỖNG
    ⇒ mọi chuỗi của ``loc`` sau nơi tham số thành nhãn cố định — không rơi về tên thô."""
    app = _app_thu()

    async def ep(than: _MoHinhNk4b):
        return {}

    app.add_api_route("/thu-nk422/nk4b", ep, methods=["POST"])

    def hong(*a, **k):
        raise RuntimeError("giả lập metadata hỏng")

    monkeypatch.setattr(eh, "_declared_names_of_type", hong)
    r = await _goi(app, "POST", "/thu-nk422/nk4b", json={"nk4b_truong": "dai-qua"})
    assert r.status_code == 422, r.text
    ban_ghi = _ban_ghi_422(chup)
    assert ban_ghi, "thiếu bản ghi INFO của handler 422"
    assert ban_ghi[-1].thuoc_tinh["errors"] == [
        {"type": "string_too_long", "loc": ["body", eh.UNDECLARED_LOC_LABEL]}
    ], ban_ghi[-1].thuoc_tinh["errors"]


# =====================================================================================================
# NK-5 — tham số NGOÀI thân: query (GET), đường dẫn, header
# =====================================================================================================
async def test_nk5a_query_get_khong_vao_log(may_khach, chup, loi_tho):
    r = await may_khach.get("/api/collaborators", params={"unit_id": DON_VI_GIA_5A})
    _khang_dinh_422(r, chup, loi_tho, ("query", "unit_id"), "int_parsing", DON_VI_GIA_5A)
    assert DON_VI_GIA_5A not in _toan_bo(chup)


async def test_nk5b_tham_so_duong_dan_log_ghi_khuon_route(may_khach, chup, loi_tho):
    """Đường dẫn THẬT mang chuỗi giả ⇒ ``path`` của bản ghi 422 là KHUÔN route, không chứa chuỗi giả."""
    r = await may_khach.get("/api/collaborators/" + MA_CTV_GIA_5B)
    _khang_dinh_422(r, chup, loi_tho, ("path", "collaborator_id"), "int_parsing", MA_CTV_GIA_5B)
    assert _ban_ghi_422(chup)[-1].thuoc_tinh["path"] == "/api/collaborators/{collaborator_id}"


async def test_nk5b2_tham_so_duong_dan_khong_vao_log(may_khach, chup, loi_tho):
    r = await may_khach.get("/api/collaborators/" + MA_CTV_GIA_5B)
    _khang_dinh_422(r, chup, loi_tho, ("path", "collaborator_id"), "int_parsing", MA_CTV_GIA_5B)
    assert MA_CTV_GIA_5B not in _toan_bo(chup)


async def test_nk5c_header_khong_vao_log(chup, loi_tho):
    app = _app_thu()

    async def ep(x_nk5c: int = Header(...)):
        return {}

    app.add_api_route("/thu-nk422/nk5c", ep, methods=["GET"])
    r = await _goi(app, "GET", "/thu-nk422/nk5c", headers={"x-nk5c": HEADER_GIA_5C})
    _khang_dinh_422(r, chup, loi_tho, ("header", "x-nk5c"), "int_parsing", HEADER_GIA_5C)
    assert HEADER_GIA_5C not in _toan_bo(chup)


async def test_nk5d_khong_route_log_ghi_nhan_co_dinh(chup):
    """Không có route trong scope ⇒ ``path`` = nhãn cố định, KHÔNG rơi về đường dẫn thật."""
    from starlette.requests import Request

    yeu_cau = Request({
        "type": "http", "method": "GET", "path": "/khong-route/" + MA_CTV_GIA_5B,
        "raw_path": ("/khong-route/" + MA_CTV_GIA_5B).encode(), "headers": [], "query_string": b"",
    })
    r = await eh.pydantic_validation_error_handler(
        yeu_cau, RequestValidationError([{"type": "missing", "loc": ("query", "x"), "msg": "m", "input": None}])
    )
    assert r.status_code == 422
    ban_ghi = _ban_ghi_422(chup)
    assert ban_ghi, "thiếu bản ghi INFO của handler 422"
    assert ban_ghi[-1].thuoc_tinh["path"] == eh.NO_ROUTE_PATH_LABEL


# =====================================================================================================
# NK-6 — khoá tĩnh AST: lời ghi nhật ký DUY NHẤT của handler 422 + dây nối đăng ký
# =====================================================================================================
_TEN_GHI_LOG = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "log"})


def _loi_ghi_log_cua_handler_422() -> list:
    nguon = textwrap.dedent(inspect.getsource(eh))
    cay = ast.parse(nguon)
    ham = [
        n for n in ast.walk(cay)
        if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == "pydantic_validation_error_handler"
    ]
    assert len(ham) == 1, "không thấy (hoặc thấy nhiều) hàm pydantic_validation_error_handler — khoá tĩnh không đo được"
    return [
        n for n in ast.walk(ham[0])
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _TEN_GHI_LOG
    ]


def _goi_truc_tiep(nut, ten: str) -> bool:
    return isinstance(nut, ast.Call) and isinstance(nut.func, ast.Name) and nut.func.id == ten


def test_nk6_handler_422_dung_mot_loi_ghi_log():
    loi_goi = _loi_ghi_log_cua_handler_422()
    assert len(loi_goi) == 1, ["dòng %d: .%s(…)" % (n.lineno, n.func.attr) for n in loi_goi]


def test_nk6_extra_chi_path_errors_qua_ham_chuan_hoa():
    (goi,) = _loi_ghi_log_cua_handler_422()
    extra = [k.value for k in goi.keywords if k.arg == "extra"]
    assert len(extra) == 1 and isinstance(extra[0], ast.Dict), "extra phải là dict viết thẳng"
    khoa = [k.value if isinstance(k, ast.Constant) else None for k in extra[0].keys]
    assert sorted(map(str, khoa)) == ["errors", "path"], khoa
    gia = dict(zip(khoa, extra[0].values))
    assert _goi_truc_tiep(gia["errors"], "_safe_422_error_for_log"), ast.dump(gia["errors"])
    assert isinstance(gia["errors"].args[0], ast.Name) and gia["errors"].args[0].id == "raw_errors"
    assert _goi_truc_tiep(gia["path"], "_route_path_for_log"), ast.dump(gia["path"])


def test_nk6_khong_exc_info_khong_doi_so_phu():
    (goi,) = _loi_ghi_log_cua_handler_422()
    assert {k.arg for k in goi.keywords} == {"extra"}, [k.arg for k in goi.keywords]
    assert len(goi.args) == 1, "câu log không được kèm đối số định dạng"


def test_nk6_cau_log_chi_chen_len_raw_errors():
    (goi,) = _loi_ghi_log_cua_handler_422()
    cau = goi.args[0]
    if isinstance(cau, ast.Constant):
        return
    assert isinstance(cau, ast.JoinedStr), ast.dump(cau)
    chen = [v for v in cau.values if isinstance(v, ast.FormattedValue)]
    for v in chen:
        bt = v.value
        assert (
            _goi_truc_tiep(bt, "len") and len(bt.args) == 1
            and isinstance(bt.args[0], ast.Name) and bt.args[0].id == "raw_errors"
        ), ast.dump(bt)


def test_nk6b_day_noi_handler_422_cua_ung_dung_that():
    assert fastapi_app.exception_handlers.get(RequestValidationError) is eh.pydantic_validation_error_handler


# =====================================================================================================
# NK-7f — dây nối: lỗi kiểm dữ liệu ném TRONG endpoint ⇒ 500; bản ghi ERROR của handler chung không chứa giá trị
# =====================================================================================================
class _MoHinhNk7f(BaseModel):
    nk7f_truong: int


async def test_nk7f_loi_kiem_du_lieu_trong_endpoint_khong_vao_log(chup):
    app = _app_thu()
    tho: list = []

    async def ep():
        try:
            _MoHinhNk7f(nk7f_truong=GIA_7F)
        except ValidationError as e:
            tho.append(str(e))
            raise

    app.add_api_route("/thu-nk422/nk7f", ep, methods=["GET"])
    r = await _goi(app, "GET", "/thu-nk422/nk7f")
    assert r.status_code == 500, r.text
    assert tho and GIA_7F in tho[0], "lỗi thô KHÔNG chứa chuỗi giả — ca không chạm đường lọt"
    loi = [b for b in chup.ban_ghi if b.name == eh.logger.name and b.levelno == logging.ERROR]
    assert loi and "nk7f_truong" in loi[-1].cau, "thiếu bản ghi ERROR của handler chung"
    assert GIA_7F not in _toan_bo(chup)


# =====================================================================================================
# NK-8 — tuition_discount: cấu hình JSON sai (lỗi kiểm dữ liệu ném trong mã, bọc ``BadRequest(f"…{e}")``)
# =====================================================================================================
_PHAM_VI_SAI = {"major_program_ids": [GIA_8]}


def _app_nk8() -> FastAPI:
    from app.services.tuition_discount_service import _validate_json_fields

    app = _app_thu()

    async def ep():
        _validate_json_fields(_PHAM_VI_SAI, None)
        return {}

    app.add_api_route("/thu-nk422/nk8", ep, methods=["POST"])
    return app


def _chi_tiet_mong_doi() -> str:
    from app.schemas.tuition_discount_policy import ApplicableScope

    try:
        ApplicableScope(**_PHAM_VI_SAI)
    except ValidationError as e:
        return f"Cấu hình phạm vi áp dụng không hợp lệ: {str(e)}"
    raise AssertionError("ApplicableScope không ném với cấu hình sai")


async def test_nk8a_cau_hinh_giam_hoc_phi_sai_khong_vao_log(chup):
    r = await _goi(_app_nk8(), "POST", "/thu-nk422/nk8")
    assert r.status_code == 400, r.text
    assert GIA_8 in _chi_tiet_mong_doi(), "lỗi thô KHÔNG chứa chuỗi giả — ca không chạm đường lọt"
    canh_bao = [b for b in chup.ban_ghi if b.name.endswith("tuition_discount_service") and b.levelno == logging.WARNING]
    assert canh_bao, "thiếu bản ghi cảnh báo của tuition_discount_service"
    assert [b for b in chup.ban_ghi if b.name == eh.logger.name and b.cau.startswith("Validation error")], (
        "thiếu bản ghi của handler 400"
    )
    assert GIA_8 not in _toan_bo(chup)


async def test_nk8b_phan_hoi_cau_hinh_giam_hoc_phi_giu_nguyen(chup):
    r = await _goi(_app_nk8(), "POST", "/thu-nk422/nk8")
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == _chi_tiet_mong_doi()
