"""G14 (gói D, lượt D1) — đo trên REDIS THẬT hai hành vi mà thiết kế "dấu số" (R92) dựa vào.

Vì sao tệp này tồn tại: toàn bộ pytest còn lại chạy trên FakeRedis (``tests/fixtures/redis.py`` thay
``redis.asyncio.from_url`` TRƯỚC khi app được import). Kế hoạch bản 3.1 §4 D1.0 ghi hai điểm M1, M2 là [SUY-TV] —
Codex kết luận từ tài liệu Redis, nhưng vẫn giữ ca này làm khoá hồi quy:

- **M1** — ``INCR`` trên dấu ``"1000000000000"`` ⇒ ``1000000000001``; ``MULTI / INCR / EXPIRE 1800 / EXEC`` trên giá trị
  ấy ⇒ cả hai thành công, TTL 1800. Đây là lý do mã CŨ (đích lùi a57c6c70, ``user_service.py:1340-1346``) vẫn cấp được
  link mới ngay sau khi lùi (bảng D1.1, hàng "dấu số").
- **M2** — khoá giữ chuỗi 22 ký tự (thế hệ của mã mới), TTL 100: ``pipeline(transaction=True)`` INCR + EXPIRE 1800 ⇒
  ``execute()`` ném ``ResponseError`` VÀ TTL sau lệnh = 1800 (EXPIRE trong cùng EXEC vẫn chạy). Đây là lý do owner bác
  dấu CHỮ (R92): mã cũ xin link trên chữ thì INCR lỗi mà hạn bị kéo về 30' mỗi lần xin.
  Nếu ca (ii) ĐỎ vì TTL không đổi: lý do R92 bác dấu chữ yếu đi nhưng thiết kế dấu số VẪN đúng — ghi bàn giao, báo owner
  (không sửa thiết kế ở lượt mã).

Khách hàng Redis dựng bằng callable GỐC lưu trước lúc patch (cùng cách ``test_mfa_reservation_real_redis.py``) ⇒ kết nối
thật tới server thật. Không tới được ⇒ ĐỎ, không skip: "không đo được" không phải "đạt". Thông báo lỗi KHÔNG mang URL /
thông điệp của ngoại lệ (``REDIS_URL`` có thể chứa mật khẩu).

An toàn: khoá riêng có UUID, xoá trong ``finally``. KHÔNG ``FLUSHDB``.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from redis.exceptions import ResponseError

from tests.fixtures.redis import _original_from_url_async

pytestmark = pytest.mark.asyncio

#: Ghim NGUYÊN VĂN (không đọc hằng của mã): ca đo hành vi REDIS với đúng giá trị owner chốt ở R92.
DAU_SO = "1000000000000"
THE_HE_CHUOI = "AbCdEfGhIjKlMnOpQrSt_-"  # dạng secrets.token_urlsafe(16): 22 ký tự


def _redis_url() -> str:
    """URL Redis thật. CI Tier 2 dựng redis:7-alpine ở localhost:6379."""
    return os.getenv("REDIS_URL") or "redis://localhost:6379/0"


@pytest_asyncio.fixture
async def redis_that():
    try:
        client = _original_from_url_async(_redis_url(), decode_responses=True)
    except Exception as exc:  # pragma: no cover - lỗi cấu hình
        pytest.fail(f"Không dựng được client Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    assert "fakeredis" not in (type(client).__module__ or ""), "client vẫn là FakeRedis — ca mất ý nghĩa"
    try:
        assert await client.ping() is True
        info = await client.info("server")
    except Exception as exc:
        await client.aclose()
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}). Kiểm REDIS_URL / service redis của CI.")
    assert info.get("redis_version"), "INFO không trả redis_version — không phải server thật"
    try:
        yield client
    finally:
        await client.aclose()


def _khoa_moi() -> str:
    return f"reset_gen:g14_{uuid.uuid4().hex}"


async def test_m1_incr_on_numeric_tombstone_and_old_issue_pipeline(redis_that):
    """M1 — INCR trên dấu số ⇒ 10^12 + 1; đường CẤP cũ (MULTI INCR + EXPIRE 1800) trên dấu ⇒ thành công, TTL 1800."""
    khoa = _khoa_moi()
    try:
        await redis_that.set(khoa, DAU_SO, ex=1860)
        assert await redis_that.incr(khoa) == 10**12 + 1

        await redis_that.set(khoa, DAU_SO, ex=1860)
        pipe = redis_that.pipeline(transaction=True)
        pipe.incr(khoa)
        pipe.expire(khoa, 1800)
        ket_qua = await pipe.execute()
        assert (int(ket_qua[0]), await redis_that.ttl(khoa)) == (10**12 + 1, 1800), ket_qua
    finally:
        await redis_that.delete(khoa)


async def test_m2_old_issue_pipeline_on_string_generation_errors_but_extends_ttl(redis_that):
    """M2 — khoá giữ thế hệ CHUỖI, TTL 100: MULTI INCR + EXPIRE 1800 ⇒ ``ResponseError`` VÀ TTL sau = 1800."""
    khoa = _khoa_moi()
    try:
        await redis_that.set(khoa, THE_HE_CHUOI, ex=100)
        pipe = redis_that.pipeline(transaction=True)
        pipe.incr(khoa)
        pipe.expire(khoa, 1800)
        with pytest.raises(ResponseError):
            await pipe.execute()

        assert (await redis_that.get(khoa), await redis_that.ttl(khoa)) == (THE_HE_CHUOI, 1800), (
            "EXPIRE trong cùng EXEC KHÔNG chạy khi INCR lỗi — lý do R92 bác dấu chữ yếu đi (thiết kế dấu số vẫn đúng); "
            "ghi bàn giao, báo owner"
        )
    finally:
        await redis_that.delete(khoa)
