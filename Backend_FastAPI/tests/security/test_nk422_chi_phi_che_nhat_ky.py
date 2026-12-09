# -*- coding: utf-8 -*-
"""NK-422 · K2a (09-12-2026) — CHI PHÍ che nhật ký có TRẦN khi lỗi kiểm dữ liệu mang thân request lớn.

Căn cứ: Codex rà mã NK-422 @bbbd621d, K2a CHẶN [ĐO-MÃ cơ chế · SUY độ lớn · PHẢI-ĐO]. Handler 422 ghi log TRONG
``except`` của Starlette ⇒ bộ che ``RedactingFilter`` thấy lỗi kiểm dữ liệu "đang xử lý"; ``str`` của lỗi FastAPI chép
nguyên ``input`` — với lỗi ``missing`` là CẢ thân request (nginx cho tới 10 MB). Bản @bbbd621d dựng bảng thay chữ ngay
và biên dịch regex từ mọi mảnh ⇒ [SUY] chặn vòng sự kiện nhiều giây, bộ nhớ lớn, mẫu bị giữ trong bộ nhớ đệm ``re``.
Tầng CHỦ SỞ HỮU: cửa ra ``app/core/log_redaction.py`` (``_NguCanhThay`` có trần; ``_NguCanhLoiKiemDuLieu`` lười).

Tệp này CỐ Ý không nhập tên mới nào của bản vá — điều phối ghép RIÊNG tệp lên mã cũ @bbbd621d để đo "trước khi vá".

Cách đo (mỗi ca MỘT bất biến — CLAUDE.md §3; đo ở tầng nó sống — §10):
* Request THẬT qua ``fastapi_app`` tới route CÔNG KHAI ``POST /api/auth/forgot-password`` (không xác thực; CSRF miễn;
  ``ForgotPasswordSchema`` chỉ có ``email`` bắt buộc). Thân là JSON HỢP LỆ cú pháp, THIẾU ``email``, kích thước ≥ 1 MiB
  ⇒ lỗi ``missing`` mà ``input`` là cả thân.
* Bản ghi đi qua ĐÚNG bộ che production: một handler mang ``RedactingFilter`` (cùng lớp ``configure_logging`` gắn vào
  handler gốc) gắn vào logger của handler 422, mức INFO bật trong ca (mức gốc của môi trường test không quyết định
  được bản ghi có được tạo hay không). Trước ``RedactingFilter`` là một gián điệp ghi lại ngoại lệ ĐANG xử lý — điều
  kiện tiên quyết: bản ghi 422 được phát khi lỗi kiểm dữ liệu mang thân lớn đang được xử lý (không có điều này thì đo
  thời gian là đo khoảng không).
* Đồng hồ bao TOÀN request (đọc thân, kiểm dữ liệu, handler 422 + ghi log + bộ che, dựng phản hồi). Thân dựng sẵn
  TRƯỚC khi bấm giờ; mọi phép kiểm tiên quyết (kể cả ``str`` của ngoại lệ) chạy SAU khi dừng đồng hồ.

TRẦN THỜI GIAN = 5 giây (lý do con số): đường đã vá là O(kích thước thân) với hằng số nhỏ (``json.loads`` + dựng phản
hồi dội ``input``) — [SUY] dưới 0,5 giây ở 4 MiB trên runner CI; 5 giây chừa lề ≥ 10 lần cho runner dùng chung chậm /
nhiễu. Đường @bbbd621d phải BIÊN DỊCH regex từ các mảnh cỡ MB bằng trình phân tích ``re`` viết bằng Python — [SUY] vượt
xa 5 giây ngay ở 1 MiB (và CI có ``--timeout=60`` mỗi ca). Chưa đo cả hai đầu: [PHẢI-ĐO] trên CI.

CP-4 đo đường KHÁC: chữ của lỗi kiểm dữ liệu cỡ MB ĐÃ được chèn vào câu log trong ``except`` (khuôn ``error=str(e)`` /
``f"…{e}"``) — đường mà ngữ cảnh thay chữ phải dựng (qua cổng lười) và trần độ dài là lớp chặn chi phí.
"""
import json
import logging
import re
import sys
import time

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ValidationError

from app.core.log_redaction import RedactingFilter
from app.main import fastapi_app
from app.middleware import exception_handlers as eh

pytestmark = pytest.mark.security

#: Chuỗi GIẢ — chỉ chữ + số ⇒ ``re.escape`` giữ nguyên, nên tìm được trong mẫu regex đã biên dịch (CP-3).
GIA_CP = "GIANKCPchiphigia"
MIB = 1024 * 1024
TRAN_GIAY = 5.0
DUONG_CONG_KHAI = "/api/auth/forgot-password"
INFO_422 = "Request validation error"


# =====================================================================================================
# Hạ tầng
# =====================================================================================================
class _GianDiepDangXuLy(logging.Filter):
    """Đứng TRƯỚC ``RedactingFilter``: ghi (câu, ngoại lệ ĐANG xử lý) của từng bản ghi. Không đọc ``str`` của ngoại lệ
    (giữ đồng hồ sạch)."""

    def __init__(self) -> None:
        super().__init__()
        self.bat: list = []

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            cau = record.getMessage()
        except Exception:  # noqa: BLE001
            cau = repr(record.msg)
        self.bat.append((cau, sys.exc_info()[1]))
        return True


class _GhiSauBoChe(logging.Handler):
    """Handler mang ĐÚNG bộ che production (``RedactingFilter``); lưu bản ghi SAU khi che: câu + traceback + ``repr``
    mọi thuộc tính (gồm ``extra``)."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.gian_diep = _GianDiepDangXuLy()
        self.addFilter(self.gian_diep)
        self.addFilter(RedactingFilter())
        self.dong: list = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            cau = record.getMessage()
        except Exception:  # noqa: BLE001
            cau = repr(record.msg)
        self.dong.append(cau + "\n" + (record.exc_text or "") + "\n" + repr(record.__dict__))


def _gan(ten_logger: str):
    lg = logging.getLogger(ten_logger)
    h = _GhiSauBoChe()
    muc_goc = lg.level
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    return lg, h, muc_goc


@pytest.fixture
def ghi():
    lg, h, muc_goc = _gan(eh.logger.name)
    try:
        yield h
    finally:
        lg.removeHandler(h)
        lg.setLevel(muc_goc)


def _than_thieu_truong(kich_thuoc: int) -> bytes:
    """JSON hợp lệ cú pháp, THIẾU ``email`` ⇒ lỗi ``missing`` mà ``input`` là CẢ thân; dài ≥ ``kich_thuoc`` byte."""
    than = json.dumps({"nk_cp_dem": GIA_CP + "x" * kich_thuoc}).encode("ascii")
    assert len(than) >= kich_thuoc
    return than


async def _gui_cong_khai(than: bytes):
    """Request THẬT tới route công khai; trả (phản hồi, số giây của TOÀN request)."""
    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://testserver") as c:
        bat_dau = time.perf_counter()
        r = await c.post(DUONG_CONG_KHAI, content=than, headers={"content-type": "application/json"})
        return r, time.perf_counter() - bat_dau


def _khang_dinh_tien_quyet(r, ghi) -> None:
    """Chống xanh giả (đỏ ở đây là HẠ TẦNG, không phải "đo được chi phí"): 422 đúng lỗi ``missing`` của ``email``; bản
    ghi 422 đã đi qua handler mang bộ che; lúc ấy lỗi kiểm dữ liệu ĐANG xử lý và chữ của nó CÓ chuỗi giả (đường đắt
    với mã cũ là có thật)."""
    assert r.status_code == 422, r.text[:500]
    loi = r.json()["errors"]
    assert any(list(e["loc"]) == ["body", "email"] and e["type"] == "missing" for e in loi), str(loi)[:500]
    ban_ghi = [(cau, exc) for cau, exc in ghi.gian_diep.bat if cau.startswith(INFO_422)]
    assert ban_ghi, "HẠ TẦNG: bản ghi 422 không đi qua handler mang bộ che"
    _, exc = ban_ghi[-1]
    assert isinstance(exc, RequestValidationError), (
        "HẠ TẦNG: lúc ghi log 422 KHÔNG có lỗi kiểm dữ liệu đang xử lý (%r) — đo thời gian vô nghĩa" % type(exc)
    )
    assert GIA_CP in str(exc), "HẠ TẦNG: chữ của lỗi đang xử lý không mang thân lớn — ca không chạm đường đắt"


# =====================================================================================================
# CP-1 — thời gian TOÀN request 422 với thân lớn có TRẦN
# =====================================================================================================
@pytest.mark.parametrize("kich_thuoc", [1 * MIB, 4 * MIB], ids=["1mib", "4mib"])
async def test_cp1_request_422_than_lon_xu_ly_trong_tran_thoi_gian(ghi, kich_thuoc):
    than = _than_thieu_truong(kich_thuoc)
    r, giay = await _gui_cong_khai(than)
    _khang_dinh_tien_quyet(r, ghi)
    assert giay < TRAN_GIAY, (
        "request 422 thân %d byte mất %.2f giây (trần %.1f) — chi phí che nhật ký không trần" % (len(than), giay, TRAN_GIAY)
    )


# =====================================================================================================
# CP-2 — giá trị trong thân KHÔNG ra khỏi bộ che
# =====================================================================================================
async def test_cp2_request_422_than_lon_gia_tri_khong_vao_log(ghi):
    r, _ = await _gui_cong_khai(_than_thieu_truong(1 * MIB))
    _khang_dinh_tien_quyet(r, ghi)
    assert ghi.dong, "HẠ TẦNG: handler mang bộ che không nhận bản ghi nào"
    assert GIA_CP not in "\n".join(ghi.dong), "giá trị trong thân request lọt ra nhật ký sau bộ che"


# =====================================================================================================
# CP-3 — không mẫu regex nào dựng từ giá trị người gửi bị giữ trong bộ nhớ đệm của ``re``
# =====================================================================================================
def _mau_trong_bo_dem_re() -> list:
    """Chuỗi mẫu trong bộ nhớ đệm của ``re`` (CPython 3.12: ``re._cache`` + ``re._cache2``, khoá ``(kiểu, mẫu, cờ)``).
    Thiếu cả hai ⇒ HẠ TẦNG (đổi phiên bản Python): ca không đo được thì phải đỏ, không được xanh."""
    cac_bo_dem = [b for b in (getattr(re, "_cache", None), getattr(re, "_cache2", None)) if isinstance(b, dict)]
    assert cac_bo_dem, "HẠ TẦNG: không thấy bộ nhớ đệm của re (re._cache / re._cache2) — phiên bản Python đổi?"
    mau: list = []
    for bo_dem in cac_bo_dem:
        for khoa in list(bo_dem):
            if isinstance(khoa, tuple) and len(khoa) >= 2 and isinstance(khoa[1], str):
                mau.append(khoa[1])
    return mau


async def test_cp3_request_422_than_lon_khong_de_mau_regex_tu_gia_tri(ghi):
    r, _ = await _gui_cong_khai(_than_thieu_truong(1 * MIB))
    _khang_dinh_tien_quyet(r, ghi)
    giu = [len(m) for m in _mau_trong_bo_dem_re() if GIA_CP in m]
    assert not giu, "bộ nhớ đệm re giữ %d mẫu dựng từ thân request (độ dài %s)" % (len(giu), giu[:5])


# =====================================================================================================
# CP-4 — chữ lỗi kiểm dữ liệu cỡ MB đã chèn vào câu log trong ``except`` (đường QUA cổng lười) có TRẦN
# =====================================================================================================
SO_PHAN_TU_CP4 = 10000  # mỗi lỗi int_parsing ≥ ~140 ký tự trong str(e) ⇒ ≥ 1 MiB (khẳng định ở tiên quyết)
LOGGER_CP4 = "app.tests.nk422_chi_phi"


class _MoHinhCp4(BaseModel):
    ds: list[int]


async def test_cp4_chu_loi_kiem_du_lieu_lon_trong_except_xu_ly_trong_tran_thoi_gian():
    tho: list = []
    lg_ung_dung = logging.getLogger(LOGGER_CP4)

    async def ep(than: dict):
        try:
            _MoHinhCp4(**than)
        except ValidationError as e:
            chu = str(e)
            tho.append(chu)
            lg_ung_dung.warning("cau hinh sai: " + chu)
        return {}

    app = FastAPI()
    eh.register_exception_handlers(app)
    app.add_api_route("/thu-nk422/cp4", ep, methods=["POST"])
    than = json.dumps({"ds": [GIA_CP] * SO_PHAN_TU_CP4}).encode("ascii")

    lg, h, muc_goc = _gan(LOGGER_CP4)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
        ) as c:
            bat_dau = time.perf_counter()
            r = await c.post("/thu-nk422/cp4", content=than, headers={"content-type": "application/json"})
            giay = time.perf_counter() - bat_dau
    finally:
        lg.removeHandler(h)
        lg.setLevel(muc_goc)

    assert r.status_code == 200, r.text[:500]
    assert tho and GIA_CP in tho[0] and len(tho[0]) >= MIB, (
        "HẠ TẦNG: chữ lỗi kiểm dữ liệu không đủ lớn / không mang chuỗi giả (%d ký tự)" % (len(tho[0]) if tho else -1)
    )
    ban_ghi = [(cau, exc) for cau, exc in h.gian_diep.bat if cau.startswith("cau hinh sai: ")]
    assert ban_ghi and isinstance(ban_ghi[-1][1], ValidationError), (
        "HẠ TẦNG: bản ghi không đi qua handler mang bộ che trong except của lỗi kiểm dữ liệu"
    )
    assert giay < TRAN_GIAY, (
        "ghi log chữ lỗi kiểm dữ liệu %d ký tự trong except mất %.2f giây (trần %.1f)" % (len(tho[0]), giay, TRAN_GIAY)
    )
