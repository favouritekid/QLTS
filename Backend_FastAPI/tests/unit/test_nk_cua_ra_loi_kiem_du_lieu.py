# -*- coding: utf-8 -*-
"""NK-422 (09-12-2026) — lỗi KIỂM DỮ LIỆU ném trong mã KHÔNG đưa GIÁ TRỊ gửi lên ra nhật ký, đo ở CỬA RA THẬT.

Owner 09-12 (Q-NK-1 = gộp lỗi ném trong mã, Q-NK-2 = không cờ gỡ lỗi). ``ValidationError`` của pydantic chèn
``input_value=<giá trị>`` vào thông điệp; lỗi kiểm dữ liệu của FastAPI (lớp cha ``ValidationException`` — gồm
``ResponseValidationError``) in nguyên từng lỗi kèm ``input``. Tầng CHỦ SỞ HỮU: cửa ra che nhật ký
``app/core/log_redaction.py`` (cùng chỗ đã che lỗi CSDL, V6); bộ mô tả nội dung là ``app/utils/redact.py::
mo_ta_loi_an_toan`` ("vị trí: mô tả [mã]"; lớp không nhận cờ loại trừ ⇒ chỉ tên lớp).

Vì sao chạy trong TIẾN TRÌNH CON (khuôn ``tests/unit/test_che_log_pii.py``): ``configure_logging`` xoá sạch handler
gốc (cả handler của caplog) và đặt cấu hình structlog toàn cục — đo trong tiến trình pytest là đo một cấu hình khác
production và làm hỏng các test khác. Tiến trình con gọi ĐÚNG ``configure_logging("web")`` rồi ghi nhật ký qua
logger / structlog thật; đầu ra (stdout + stderr) là thứ rời tiến trình.

Mỗi đầu dò: một chuỗi GIẢ riêng (``GIANK7…giatri``, dựng bằng phép nối để mã nguồn không chứa nguyên chuỗi) và một
tên trường riêng (``nk7…_truong``). Điều kiện tiên quyết (đỏ là HẠ TẦNG, không phải "bắt được đột biến"): tiến trình
con chạy hết; bản THÔ (``str`` / ``repr`` của ngoại lệ) CÓ chuỗi giả; dấu của dòng nhật ký có mặt. Mỗi ca kiểm MỘT
bất biến: chuỗi giả không có trong đầu ra; sau đó mới khẳng định chẩn đoán còn (tên trường + mã lỗi).

NK-7i đo đường THẬT production: tiến trình ``gunicorn -c gunicorn.conf.py`` (``UvicornWorker``) với một ứng dụng thử
tối thiểu (``configure_logging("web")`` + ``register_exception_handlers``, bọc Socket.IO như ``app/main.py``) — KHÔNG
nạp ``app.main`` (cần CSDL + Redis). gunicorn không chạy trên Windows ⇒ ca bỏ qua ở Windows; CI (Linux) chạy.
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------------------
# Tiến trình con: configure_logging("web") thật + các đầu dò
# ---------------------------------------------------------------------------

_DRIVER = r'''
import logging, sys
from app.core.log_redaction import configure_logging, mo_ta_loi

configure_logging("web")

import structlog
from fastapi.exceptions import ResponseValidationError
from pydantic import ValidationError, create_model

UV = logging.getLogger("uvicorn.error")
SL = structlog.get_logger("nk422.struct")
TH = logging.getLogger("nk422.thuong")


def bao_tho(ma, chuoi_tho, gia):
    """Tiên quyết: bản THÔ có chuỗi giả. KHÔNG in chuỗi giả."""
    print("NK_THO|%s|%s" % (ma, "CO" if gia in chuoi_tho else "KHONG"))
    sys.stdout.flush()


def loi_pydantic(ten_truong, gia):
    """ValidationError THẬT (ném rồi bắt ⇒ có traceback): trường số nguyên nhận chuỗi giả ⇒ int_parsing."""
    model = create_model("M_" + ten_truong, **{ten_truong: (int, ...)})
    try:
        model(**{ten_truong: gia})
    except ValidationError as e:
        return e
    raise AssertionError("model không ném")


def boc(goc, mau, from_none=False):
    """Ngoại lệ BỌC ném TRONG except của ``goc`` (chuỗi ``__context__``); chữ của nó chép ``str(goc)``."""
    try:
        raise goc
    except ValidationError as e:
        try:
            if from_none:
                raise RuntimeError(mau % e) from None
            raise RuntimeError(mau % e)
        except RuntimeError as w:
            return w


# ---- NK-7a: dòng "Exception in ASGI application" của uvicorn.error + exc_info = ValidationError (NGOÀI except)
G7A = "GIANK7A" + "giatri"
e7a = loi_pydantic("nk7a_truong", G7A)
bao_tho("7a", str(e7a), G7A)
UV.error("Exception in ASGI application\n", exc_info=e7a)

# ---- NK-7b: lỗi BỌC qua __context__ (raise trong except, không from)
G7B = "GIANK7B" + "giatri"
e7b = boc(loi_pydantic("nk7b_truong", G7B), "luu that bai nk7b: %s")
bao_tho("7b", str(e7b), G7B)
UV.error("Exception in ASGI application\n", exc_info=e7b)

# ---- NK-7b2: lỗi BỌC ``from None`` (ngữ cảnh bị giấu khi in nhưng VẪN gắn __context__)
G7B2 = "GIANK7B2" + "giatri"
e7b2 = boc(loi_pydantic("nk7b2_truong", G7B2), "luu that bai nk7b2: %s", from_none=True)
bao_tho("7b2", str(e7b2), G7B2)
UV.error("Exception in ASGI application\n", exc_info=e7b2)

# ---- NK-7c: ResponseValidationError (lớp kiểm dữ liệu của FastAPI, KHÔNG phải lớp con của pydantic)
G7C = "GIANK7C" + "giatri"
e7c = ResponseValidationError(
    [{"type": "string_type", "loc": ("response", "nk7c_truong"), "msg": "Input should be a valid string",
      "input": G7C}]
)
try:
    raise e7c
except ResponseValidationError:
    pass
bao_tho("7c", str(e7c), G7C)
UV.error("Exception in ASGI application\n", exc_info=e7c)

# ---- NK-7d: mo_ta_loi (dùng THAY str(exc) ở handler 500) — lỗi trực tiếp và lỗi bọc
G7D = "GIANK7D" + "giatri"
e7d = loi_pydantic("nk7d_truong", G7D)
bao_tho("7d_truc_tiep", str(e7d), G7D)
print("NK7D|truc_tiep|" + mo_ta_loi(e7d))
G7D2 = "GIANK7D2" + "giatri"
e7d2 = boc(loi_pydantic("nk7d2_truong", G7D2), "boc nk7d2: %s")
bao_tho("7d_boc", str(e7d2), G7D2)
print("NK7D|boc|" + mo_ta_loi(e7d2))
sys.stdout.flush()

# ---- NK-7e: structlog, exc_info = ValidationError NGOÀI except (chỉ đường exc_info của processor che được)
G7E = "GIANK7E" + "giatri"
e7e = loi_pydantic("nk7e_truong", G7E)
bao_tho("7e", str(e7e), G7E)
SL.error("nk7e_su_kien", exc_info=e7e)

# ---- NK-7g: structlog error=str(e) TRONG except (chữ đã chèn sẵn — khuôn tuition_discount / organization_service)
G7G = "GIANK7G" + "giatri"
try:
    raise loi_pydantic("nk7g_truong", G7G)
except ValidationError as _e:
    bao_tho("7g", str(_e), G7G)
    SL.warning("nk7g_su_kien", error=str(_e))

# ---- NK-7g2: logging thường, câu đã nội suy str(e) TRONG except
G7G2 = "GIANK7G2" + "giatri"
try:
    raise loi_pydantic("nk7g2_truong", G7G2)
except ValidationError as _e:
    bao_tho("7g2", str(_e), G7G2)
    TH.warning("nk7g2_su_kien loi: " + str(_e))

# ---- NK-7h: bản ghi dạng Celery (celery.app.trace): "%(exc)s" = repr của ngoại lệ + exc_info, NGOÀI except
G7H = "GIANK7H" + "giatri"
e7h = loi_pydantic("nk7h_truong", G7H)
ngu_canh_7h = {
    "hostname": "nk422@dau-do", "id": "nk7h-id", "name": "nk7h_task", "description": "raised unexpected",
    "exc": repr(e7h), "traceback": "", "args": "()", "kwargs": "{}", "internal": False,
}
bao_tho("7h", ngu_canh_7h["exc"], G7H)
logging.getLogger("celery.app.trace").error(
    "Task %(name)s[%(id)s] %(description)s: %(exc)s", ngu_canh_7h,
    exc_info=(type(e7h), e7h, e7h.__traceback__),
)

# ---- NK-7j (K2a, cổng lười — nhánh "mảnh của mắt xích khác"): lỗi BỌC chép giá trị THÔ (không dấu, không tiêu
#      đề) ném trong except của lỗi kiểm dữ liệu; câu log trong except của lỗi bọc chép chữ của nó
G7J = "GIANK7J" + "giatri"
try:
    try:
        raise loi_pydantic("nk7j_truong", "x")
    except ValidationError:
        raise ValueError("nk7j cccd " + G7J + " khong hop le")
except ValueError as _w:
    bao_tho("7j", str(_w), G7J)
    print("NK_KHONGDAU|7j|%s" % ("CO" if ("[type=" in str(_w) or "validation error" in str(_w)) else "KHONG"))
    TH.warning("nk7j_su_kien loi: %s" % _w)

# ---- NK-7k (K2a, cổng lười — nhánh "tiêu đề"): bản CẮT str(e) dừng TRƯỚC dấu giá trị đầu tiên, nhưng đã chứa
#      msg của validator tự viết (mang giá trị) — structlog error=<bản cắt> trong except
from pydantic import BaseModel, field_validator

G7K = "GIANK7K" + "giatri"


class M7K(BaseModel):
    nk7k_truong: str

    @field_validator("nk7k_truong")
    @classmethod
    def _kiem(cls, v):
        raise ValueError("nk7k gia tri " + v + " sai")


try:
    M7K(nk7k_truong=G7K)
except ValidationError as _e:
    _cat = str(_e)[: str(_e).index("[type=")]
    bao_tho("7k", _cat, G7K)
    print("NK_KHONGDAU|7k|%s" % ("CO" if ("[type=" in _cat or "input_value=" in _cat) else "KHONG"))
    SL.warning("nk7k_su_kien", error=_cat)

# ---- NK-7l (Codex vòng 2, SỬA 2 — đường SO CHUỖI CON): lỗi BỌC mang chữ MỘT dòng dài hơn 256 ký tự (không dấu, không
#      tiêu đề) ném trong except của lỗi kiểm dữ liệu; câu log trong except của lỗi bọc chép chữ của nó. Mảnh dài hơn
#      trần mảnh regex ⇒ chỉ đường so chuỗi con (``_thay_chuoi_con`` + vòng mảnh dài của ``gia_tri``) nhận ra nó
G7L = "GIANK7L" + "giatri"
try:
    try:
        raise loi_pydantic("nk7l_truong", "x")
    except ValidationError:
        raise ValueError("nk7l luu that bai " + G7L + " " + "y" * 300)
except ValueError as _w:
    _c7l = str(_w)
    bao_tho("7l", _c7l, G7L)
    print("NK_KHONGDAU|7l|%s" % ("CO" if ("[type=" in _c7l or "input_value=" in _c7l or "validation error" in _c7l) else "KHONG"))
    print("NK_DAI|7l|%s" % ("CO" if (len(_c7l) > 256 and "\n" not in _c7l) else "KHONG"))
    TH.warning("nk7l_su_kien loi: %s" % _w)

sys.stdout.flush()
sys.stderr.flush()
print("NK_XONG")
'''


def _chay(code: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONSTARTUP", None)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
        env=env,
    )


@pytest.fixture(scope="module")
def ra() -> subprocess.CompletedProcess:
    return _chay(_DRIVER)


def _dau_ra(r: subprocess.CompletedProcess, ma: str, dau_do: list) -> str:
    """Tiên quyết (đỏ ở đây là HẠ TẦNG): tiến trình con chạy hết; bản thô của đầu dò ``ma`` CÓ chuỗi giả; mọi
    dấu trong ``dau_do`` (độc lập với bộ che — có cả ở bản thô lẫn bản đã che) có mặt. Trả toàn bộ đầu ra."""
    out = r.stdout + "\n" + r.stderr
    assert r.returncode == 0 and "NK_XONG" in out, (
        "HẠ TẦNG: tiến trình con không chạy hết (rc=%s)\n--- stderr (đuôi) ---\n%s" % (r.returncode, r.stderr[-3000:])
    )
    assert ("NK_THO|%s|CO" % ma) in r.stdout, (
        "HẠ TẦNG: bản thô của đầu dò %s KHÔNG chứa chuỗi giả — đầu dò không chạm đường lọt" % ma
    )
    for d in dau_do:
        assert d in out, "HẠ TẦNG: thiếu dấu %r của đầu dò %s — dòng nhật ký không ra" % (d, ma)
    return out


#: Dạng mô tả của ``mo_ta_loi_an_toan`` cho lỗi int_parsing (một nguồn — ``app/utils/redact.py``).
def _mo_ta(ten_truong: str) -> str:
    return "%s: không phải số nguyên hợp lệ [int_parsing]" % ten_truong


# ---------------------------------------------------------------------------
# Các ca — mỗi ca MỘT bất biến: chuỗi giả không ra khỏi tiến trình
# ---------------------------------------------------------------------------


def test_nk7a_uvicorn_exc_info_loi_kiem_du_lieu_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7a", ["Exception in ASGI application", "nk7a_truong"])
    assert "GIANK7Agiatri" not in out, "traceback lỗi kiểm dữ liệu qua uvicorn.error lọt giá trị"
    assert _mo_ta("nk7a_truong") in out, "mất chẩn đoán: thiếu mô tả an toàn (vị trí + mã lỗi)"


def test_nk7b_loi_boc_qua_context_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7b", ["nk7b_truong"])
    assert "GIANK7Bgiatri" not in out, "lỗi BỌC (__context__) lọt chữ đã nội suy giá trị"
    assert _mo_ta("nk7b_truong") in out


def test_nk7b2_loi_boc_from_none_khong_ra_gia_tri(ra):
    """``raise X(f"…{e}") from None``: ngữ cảnh bị giấu khi in nhưng chữ của X vẫn mang giá trị — nhận diện phải
    đi cả ``__context__`` bị giấu."""
    out = _dau_ra(ra, "7b2", ["Exception in ASGI application"])
    assert "GIANK7B2giatri" not in out, "lỗi bọc 'from None' lọt chữ đã nội suy giá trị"


def test_nk7c_response_validation_error_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7c", ["fastapi.exceptions.ResponseValidationError"])
    assert "GIANK7Cgiatri" not in out, "ResponseValidationError (FastAPI) lọt giá trị bản ghi trả về"


def test_nk7c2_lop_cha_fastapi_ton_tai_va_phu_ba_lop_con():
    """K3 (Codex rà mã NK-422): bộ nhận diện ở ``log_redaction._lop_loi_kiem_du_lieu`` chỉ dựa vào lớp cha
    ``fastapi.exceptions.ValidationException`` (ba lớp con dự phòng đã gỡ — mã chết ở bản FastAPI đang ghim). Ca này
    khoá tiền đề ấy: lớp cha CÓ, và là cha của cả ba lớp lỗi kiểm dữ liệu của FastAPI (request, websocket, phản hồi).
    Nâng FastAPI mà mất lớp cha ⇒ ĐỎ ở đây thay vì bộ che lặng lẽ không nhận lỗi của FastAPI. Chạy trong tiến trình
    pytest: chỉ đọc lớp, không gọi ``configure_logging``."""
    import fastapi.exceptions as fe

    cha = getattr(fe, "ValidationException", None)
    assert isinstance(cha, type), "fastapi.exceptions.ValidationException không còn — bộ nhận diện mất lớp FastAPI"
    for ten in ("RequestValidationError", "WebSocketRequestValidationError", "ResponseValidationError"):
        con = getattr(fe, ten, None)
        assert isinstance(con, type) and issubclass(con, cha), "%s không còn là lớp con của ValidationException" % ten


@pytest.mark.parametrize(
    "ma, ten_truong, gia",
    [("truc_tiep", "nk7d_truong", "GIANK7Dgiatri"), ("boc", "nk7d2_truong", "GIANK7D2giatri")],
    ids=["truc_tiep", "boc"],
)
def test_nk7d_mo_ta_loi_khong_ra_gia_tri(ra, ma, ten_truong, gia):
    _dau_ra(ra, "7d_" + ma, ["NK7D|%s|" % ma])
    (dong,) = [x for x in ra.stdout.splitlines() if x.startswith("NK7D|%s|" % ma)]
    assert gia not in dong, "mo_ta_loi chép giá trị: %s" % dong
    assert _mo_ta(ten_truong) in dong, dong


def test_nk7e_structlog_exc_info_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7e", ["nk7e_su_kien", "nk7e_truong"])
    assert "GIANK7Egiatri" not in out, "structlog exc_info (format_exc_info) lọt giá trị"


def test_nk7g_structlog_chu_chen_san_trong_except_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7g", ["nk7g_su_kien"])
    assert "GIANK7Ggiatri" not in out, "structlog error=str(e) trong except lọt giá trị"


def test_nk7g2_logging_chu_chen_san_trong_except_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7g2", ["nk7g2_su_kien"])
    assert "GIANK7G2giatri" not in out, "logging thường: câu đã nội suy str(e) trong except lọt giá trị"


def test_nk7h_ban_ghi_dang_celery_khong_ra_gia_tri(ra):
    out = _dau_ra(ra, "7h", ["nk7h_task", "nk7h_truong"])
    assert "GIANK7Hgiatri" not in out, "bản ghi dạng Celery (%(exc)s + exc_info) lọt giá trị"


def test_nk7j_loi_boc_chep_gia_tri_khong_dau_khong_ra_gia_tri(ra):
    """K2a — cổng lười, nhánh "mảnh của mắt xích KHÁC": chữ lỗi bọc mang giá trị THÔ, không dấu giá trị, không tiêu
    đề ⇒ chỉ bảng rẻ của cổng nhận ra nó (bản phá ``bien-the/nk422-k2a-cong-bo-bang-re`` ⇒ đỏ)."""
    out = _dau_ra(ra, "7j", ["nk7j_su_kien"])
    assert "NK_KHONGDAU|7j|KHONG" in ra.stdout, "HẠ TẦNG: chữ lỗi bọc có dấu / tiêu đề — ca không đo nhánh bảng rẻ"
    assert "GIANK7Jgiatri" not in out, "chữ lỗi bọc (không dấu) trong except của lỗi kiểm dữ liệu lọt giá trị"


def test_nk7k_ban_cat_truoc_dau_gia_tri_khong_ra_gia_tri(ra):
    """K2a — cổng lười, nhánh "tiêu đề": bản cắt ``str(e)`` dừng trước dấu giá trị đầu tiên nhưng đã chứa ``msg`` của
    validator tự viết ⇒ chỉ tiêu đề mở cổng (bản phá ``bien-the/nk422-k2a-cong-bo-tieu-de`` ⇒ đỏ)."""
    out = _dau_ra(ra, "7k", ["nk7k_su_kien"])
    assert "NK_KHONGDAU|7k|KHONG" in ra.stdout, "HẠ TẦNG: bản cắt còn dấu giá trị — ca không đo nhánh tiêu đề"
    assert "GIANK7Kgiatri" not in out, "bản cắt str(e) trước dấu giá trị lọt msg mang giá trị"


def test_nk7l_loi_boc_mot_dong_dai_khong_dau_khong_ra_gia_tri(ra):
    """Codex vòng 2 (SỬA 2) — đường SO CHUỖI CON: chữ lỗi bọc là MỘT dòng dài hơn trần mảnh regex (256), không dấu,
    không tiêu đề ⇒ cả cổng lười (vòng mảnh dài của ``gia_tri``) lẫn phép thay (``_thay_chuoi_con``) chỉ đi đường so
    chuỗi con (bản phá ``bien-the/nk422-v2-bo-chuoi-con`` ⇒ đỏ)."""
    out = _dau_ra(ra, "7l", ["nk7l_su_kien"])
    assert "NK_KHONGDAU|7l|KHONG" in ra.stdout, "HẠ TẦNG: chữ lỗi bọc có dấu / tiêu đề — ca không đo đường so chuỗi con"
    assert "NK_DAI|7l|CO" in ra.stdout, "HẠ TẦNG: chữ lỗi bọc không phải MỘT dòng > 256 ký tự — ca rơi về đường regex"
    assert "GIANK7Lgiatri" not in out, "chữ lỗi bọc một dòng dài (không dấu) trong except của lỗi kiểm dữ liệu lọt giá trị"


# ---------------------------------------------------------------------------
# NK-7i — tiến trình gunicorn THẬT (UvicornWorker) — đường production
# ---------------------------------------------------------------------------

_UNG_DUNG_THU = '''
import socketio
from fastapi import FastAPI
from pydantic import BaseModel

from app.core.log_redaction import configure_logging

configure_logging("web")

from app.middleware.exception_handlers import register_exception_handlers

GIA = "GIANK7I" + "giatri"


class _MoHinhNk7i(BaseModel):
    nk7i_truong: int


fastapi_app = FastAPI()
register_exception_handlers(fastapi_app)


@fastapi_app.get("/thu-nk7i")
async def _nem_loi_kiem_du_lieu():
    _MoHinhNk7i(nk7i_truong=GIA)


app = socketio.ASGIApp(socketio.AsyncServer(async_mode="asgi"), fastapi_app)
'''


def _goi_unix(duong_sock: str, duong: str) -> str:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(30)
    try:
        s.connect(duong_sock)
        s.sendall(("GET %s HTTP/1.1\r\nHost: nk7i\r\nConnection: close\r\n\r\n" % duong).encode("ascii"))
        phan = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            phan.append(b)
    finally:
        s.close()
    return b"".join(phan).decode("utf-8", "replace")


def _cho_san_sang(tien_trinh, duong_sock: str, tep_log: Path, han: float) -> None:
    het = time.monotonic() + han
    while time.monotonic() < het:
        if tien_trinh.poll() is not None:
            pytest.fail(
                "HẠ TẦNG: gunicorn thoát sớm (rc=%s)\n%s"
                % (tien_trinh.returncode, tep_log.read_text(encoding="utf-8", errors="replace")[-3000:])
            )
        if os.path.exists(duong_sock):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(duong_sock)
                return
            except OSError:
                pass
            finally:
                s.close()
        time.sleep(0.2)
    pytest.fail(
        "HẠ TẦNG: gunicorn không sẵn sàng sau %ss\n%s"
        % (han, tep_log.read_text(encoding="utf-8", errors="replace")[-3000:])
    )


@pytest.mark.skipif(sys.platform == "win32", reason="gunicorn không chạy trên Windows; CI (Linux) chạy ca này")
def test_nk7i_gunicorn_that_loi_kiem_du_lieu_khong_ra_gia_tri():
    thu_muc = tempfile.mkdtemp(prefix="nk7i-")  # đường ngắn: socket UNIX giới hạn ~108 ký tự
    duong_sock = os.path.join(thu_muc, "g.sock")
    tep_log = Path(thu_muc) / "gunicorn.log"
    (Path(thu_muc) / "nk7i_ung_dung_thu.py").write_text(_UNG_DUNG_THU, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("PYTHONSTARTUP", None)
    tien_trinh = None
    try:
        with open(tep_log, "wb") as ghi:
            tien_trinh = subprocess.Popen(
                [
                    sys.executable, "-m", "gunicorn",
                    "-c", "gunicorn.conf.py",
                    "-w", "1",
                    "-b", "unix:" + duong_sock,
                    "--graceful-timeout", "5",
                    "--pythonpath", thu_muc,
                    "nk7i_ung_dung_thu:app",
                ],
                cwd=str(BACKEND),
                stdout=ghi,
                stderr=subprocess.STDOUT,
                env=env,
            )
        _cho_san_sang(tien_trinh, duong_sock, tep_log, han=90)
        phan_hoi = _goi_unix(duong_sock, "/thu-nk7i")
        assert phan_hoi.startswith("HTTP/1.1 500"), "HẠ TẦNG: route thử không trả 500: %r" % phan_hoi[:200]
        het = time.monotonic() + 30
        while time.monotonic() < het:
            if "Exception in ASGI application" in tep_log.read_text(encoding="utf-8", errors="replace"):
                break
            time.sleep(0.2)
    finally:
        if tien_trinh is not None and tien_trinh.poll() is None:
            tien_trinh.send_signal(signal.SIGTERM)
            try:
                tien_trinh.wait(timeout=30)
            except subprocess.TimeoutExpired:
                tien_trinh.kill()
                tien_trinh.wait(timeout=10)
    try:
        out = tep_log.read_text(encoding="utf-8", errors="replace")
    finally:
        shutil.rmtree(thu_muc, ignore_errors=True)
    assert "Exception in ASGI application" in out, (
        "HẠ TẦNG: không thấy dòng 'Exception in ASGI application' của uvicorn — không đo được đường thật\n%s"
        % out[-3000:]
    )
    assert "nk7i_truong" in out, "HẠ TẦNG: không thấy dấu của lỗi thử trong nhật ký\n%s" % out[-3000:]
    assert "GIANK7Igiatri" not in out, "tiến trình gunicorn thật lọt giá trị lỗi kiểm dữ liệu:\n%s" % out[-3000:]
