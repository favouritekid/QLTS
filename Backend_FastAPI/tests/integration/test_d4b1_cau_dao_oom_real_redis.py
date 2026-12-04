"""Gói D lượt D4b-1 — D4B-10 trên REDIS THẬT: cầu dao bảo mật BỎ QUA lỗi "đầy bộ nhớ" (R132 Q2 + điều kiện 2).

Vì sao Redis thật (R132 điều kiện 2): loại lỗi Redis trả cho lệnh GHI bên trong script Lua lúc đầy bộ nhớ phụ thuộc phiên bản
máy chủ (Redis 6 bọc thành ``ERR Error running script … -OOM …``; Redis 7 được kỳ vọng giữ mã ``OOM`` ⇒ redis-py dựng
``OutOfMemoryError``). FakeRedis không có ``maxmemory`` ⇒ KHÔNG đo được gì ở đây — ca chạy trên FakeRedis là xanh giả.

Máy Redis: service RIÊNG ``redis-oom`` (``redis:7-alpine``, cổng 6390) trong job pytest của ba workflow (``backend-test.yml``
lát matrix, ``nightly-backend-pytest.yml`` lát matrix, ``ci-chon-ca.yml``), URL qua ``REDIS_OOM_TEST_URL``. CHỈ tệp này dùng
máy ấy ⇒ được phép ``CONFIG SET maxmemory`` / ``maxmemory-policy noeviction`` / ``FLUSHALL`` trên nó (KHÔNG chạm service
``redis`` dùng chung của lát — kế hoạch D4b §4 ghi chú D4B2-7). Thiếu biến / không tới được ⇒ ĐỎ, không skip ("không đo
được" không phải "đạt"). Cấu hình gốc được trả lại trong ``finally`` và KIỂM lại.

* **D4B-10a** (tham số hoá 3 lệnh ghi của họ khoá bảo mật mà R132 nêu — dấu MFA đã dùng ``SET NX``, bộ đếm MFA script, mã
  liên kết Zalo script): Redis đầy ⇒ redis-py ném ĐÚNG lớp ``OutOfMemoryError`` (không phải ``ResponseError`` trơn). Ca này
  GHI LẠI loại lỗi THẬT nếu khác (thông báo lỗi nêu tên lớp + mã đầu dòng).
* **D4B-10b**: 5 lần ghi OOM liên tiếp QUA HÀM SẢN PHẨM (``redis_set_or_raise`` ``session:``, ``safe_redis_reserve_attempt``
  ``mfa_attempts:``, ``redis_swap_link_code_or_raise`` ``zalo_bot:link:``, ``safe_redis_claim_once`` ``mfa_used:``,
  ``redis_count_failure_or_raise`` ``refresh_fail:``) ⇒ cầu dao bảo mật VẪN ĐÓNG và một GET nghiêm khoá bảo mật có từ trước
  VẪN trả giá trị. Tiền đề đo ở máy chủ: ``INFO errorstats`` ``errorstat_OOM`` tăng ≥ 5 (đúng 5 lần bị từ chối vì đầy).

Nhẹ: vài chục lệnh, không HTTP, không CSDL, không bcrypt.
"""
from __future__ import annotations

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from aiobreaker import CircuitBreaker, CircuitBreakerState
from redis.exceptions import OutOfMemoryError, ResponseError

from app import database as db_mod
from tests.fixtures.redis import _original_from_url_async

pytestmark = pytest.mark.asyncio

BIEN_URL = "REDIS_OOM_TEST_URL"
#: Dựng tiền đề "ĐẦY" (lượt sửa CI 04-12): lấp ``SO_KHOA_RAC`` × ``CO_RAC`` (≈ 2 MB) KHI CHƯA có trần, rồi đặt trần THẤP HƠN mức
#: đang dùng đúng ``DU_VUOT`` (1 MB). Cách cũ (đặt trần = dùng + 1 MB rồi lấp tới lần OOM đầu tiên) để ``used_memory`` dừng
#: SÁT trần: lần ghi 64 KB bị từ chối chỉ vì bộ đệm truy vấn của CHÍNH nó (đối số 64 KB được tính vào ``used_memory`` lúc
#: kiểm); bị từ chối xong bộ đệm ấy được giải phóng ⇒ ``used_memory`` có thể lại DƯỚI trần ⇒ lệnh ghi nhỏ kế tiếp được nhận
#: (CI 47239753347: 2/3 ca 10a + 10b đỏ "tiền đề hỏng" / DID NOT RAISE, 1/3 xanh — đúng kiểu ngẫu nhiên theo biên).
#: Vượt trần 1 MB thì không dao động bộ đệm nào (vài chục KB) kéo được về dưới trần.
SO_KHOA_RAC = 32
CO_RAC = 64 * 1024
DU_VUOT = 1_000_000


def _url() -> str:
    url = os.getenv(BIEN_URL)
    if not url:
        pytest.fail(
            f"Thiếu {BIEN_URL} — ca D4B-10 cần Redis THẬT riêng (service redis-oom của CI). Không skip: không đo được ≠ đạt."
        )
    return url


async def _so_oom(client) -> int:
    """``errorstat_OOM`` của ``INFO errorstats`` (Redis ≥ 6.2); vắng ⇒ 0."""
    stats = await client.info("errorstats")
    o = stats.get("errorstat_OOM") if isinstance(stats, dict) else None
    if isinstance(o, dict):
        return int(o.get("count", 0))
    if isinstance(o, str) and "count=" in o:
        return int(o.split("count=", 1)[1].split(",", 1)[0])
    return 0


@pytest_asyncio.fixture
async def redis_day():
    """Redis THẬT riêng, đã ĐẦY ở chế độ ``noeviction``; có sẵn ``session:d4b10-truoc`` (ghi TRƯỚC khi đầy).

    Trả (client, khoá_có_sẵn, giá_trị). Cấu hình gốc + dữ liệu trả lại trong ``finally``.
    """
    try:
        client = _original_from_url_async(_url(), decode_responses=True)
    except Exception as exc:  # pragma: no cover - lỗi cấu hình
        pytest.fail(f"Không dựng được client Redis thật ({type(exc).__name__}).")
    assert "fakeredis" not in (type(client).__module__ or ""), "client vẫn là FakeRedis — ca mất ý nghĩa"
    try:
        assert await client.ping() is True
        info = await client.info("server")
    except Exception as exc:
        await client.aclose()
        pytest.fail(f"Không kết nối được Redis thật ({type(exc).__name__}). Kiểm {BIEN_URL} / service redis-oom của CI.")
    assert info.get("redis_version"), "INFO không trả redis_version — không phải server thật"
    assert int(str(info["redis_version"]).split(".")[0]) >= 7, "Redis bảo mật đích là Redis 7: %r" % info["redis_version"]

    goc = {k: (await client.config_get(k))[k] for k in ("maxmemory", "maxmemory-policy")}
    khoa_truoc, gia_tri_truoc = "session:d4b10-truoc", "gia-tri-co-tu-truoc"
    try:
        # Lấp KHI CHƯA có trần (khoá rác KHÔNG TTL ⇒ không tự hết hạn), rồi mới bật noeviction và hạ trần dưới mức đang dùng.
        # Thứ tự noeviction TRƯỚC hạ trần: chính sách gốc nếu là *-lru thì hạ trần sẽ đẩy mất khoá có sẵn.
        await client.config_set("maxmemory", "0")
        await client.flushall()
        await client.set(khoa_truoc, gia_tri_truoc, ex=600)
        for i in range(SO_KHOA_RAC):
            await client.set(f"d4b10rac:{i}", "x" * CO_RAC)
        await client.config_set("maxmemory-policy", "noeviction")
        dung = int((await client.info("memory"))["used_memory"])
        tran = dung - DU_VUOT
        assert tran > 0, "tiền đề: lấp chưa đủ để đặt trần dưới mức dùng (%d byte)" % dung
        await client.config_set("maxmemory", str(tran))

        # Tiền đề đo ở MÁY CHỦ, không tin lệnh CONFIG SET trả OK: chính sách + trần đọc lại đúng; ``used_memory`` vượt
        # trần ÍT NHẤT nửa ``DU_VUOT``; một lệnh ghi NHỎ (cỡ lệnh đang đo) bị từ chối đúng lớp OOM; khoá có sẵn còn.
        cau_hinh = {k: (await client.config_get(k))[k] for k in ("maxmemory", "maxmemory-policy")}
        assert cau_hinh == {"maxmemory": str(tran), "maxmemory-policy": "noeviction"}, (
            "tiền đề: cấu hình đọc lại %r" % cau_hinh
        )
        mem = await client.info("memory")
        dung_sau, tran_info = int(mem["used_memory"]), int(mem["maxmemory"])
        assert tran_info == tran and dung_sau > tran_info + DU_VUOT // 2, (
            "tiền đề: chưa VƯỢT trần chắc chắn — used_memory %d, maxmemory %d" % (dung_sau, tran_info)
        )
        try:
            await client.set(f"d4b10do:{uuid.uuid4().hex[:12]}", "1", ex=60)
        except OutOfMemoryError:
            pass
        else:
            pytest.fail("tiền đề: Redis đã vượt trần (%d > %d) mà lệnh ghi nhỏ vẫn được nhận" % (dung_sau, tran_info))
        assert await client.get(khoa_truoc) == gia_tri_truoc, "tiền đề: khoá có từ trước phải còn (noeviction)"
        yield client, khoa_truoc, gia_tri_truoc
    finally:
        try:
            await client.config_set("maxmemory", "0")
            await client.flushall()
            await client.config_set("maxmemory-policy", goc["maxmemory-policy"])
            await client.config_set("maxmemory", goc["maxmemory"])
            lai = {k: (await client.config_get(k))[k] for k in ("maxmemory", "maxmemory-policy")}
            assert lai == goc, "KHÔNG trả lại được cấu hình gốc của Redis riêng: %r ≠ %r" % (lai, goc)
        finally:
            await client.aclose()


@pytest.fixture
def tach_sang_redis_day(redis_day, monkeypatch):
    """Ứng dụng ở chế độ ĐÃ TÁCH, Redis bảo mật = máy Redis đầy; CẢ HAI cầu dao MỚI (đóng, đếm 0).

    Cầu dao cache toàn cục ``redis_breaker`` cũng được thay (Codex D4b-1 lượt 1): một biến thể / lỗi định tuyến làm lệnh ghi họ
    bảo mật chạy qua cầu dao CHUNG thì 5 lần OOM ở đây mở cầu dao chung THẬT 60 s, và các ca chạy sau (tệp khác) hỏng ở bước
    dựng (V5: 8 ERROR ở ``test_admin_cache_security_keys.py``). ``monkeypatch`` trả lại đối tượng gốc khi ca xong.
    """
    client, _, _ = redis_day
    monkeypatch.setattr(db_mod, "security_redis_client", client)
    monkeypatch.setattr(db_mod, "security_redis_breaker", db_mod._new_security_redis_breaker())
    monkeypatch.setattr(db_mod, "redis_breaker", CircuitBreaker(fail_max=5, timeout_duration=timedelta(seconds=60)))
    return redis_day


def _u() -> str:
    return uuid.uuid4().hex[:12]


async def _ghi_dau_mfa_da_dung(client):
    await client.set(f"mfa_used:d4b10{_u()}", "1", nx=True, ex=300)


async def _ghi_bo_dem_mfa_script(client):
    await client.eval(db_mod._LUA_DAT_CHO_MFA, 1, f"mfa_attempts:d4b10{_u()}", "300", "5")


async def _ghi_ma_lien_ket_zalo_script(client):
    uid = _u()
    await client.eval(
        db_mod._LUA_DOI_MA_LIEN_KET, 2, f"zalo_bot:link:user:{uid}", "zalo_bot:link:D4B10Z", "D4B10Z", uid, "600",
        "zalo_bot:link:",
    )


LENH_GHI = {
    "mfa_used_set_nx": _ghi_dau_mfa_da_dung,
    "mfa_attempts_script": _ghi_bo_dem_mfa_script,
    "zalo_link_script": _ghi_ma_lien_ket_zalo_script,
}


@pytest.mark.parametrize("lenh", sorted(LENH_GHI))
async def test_d4b_10a_ghi_khi_day_ra_dung_lop_out_of_memory(redis_day, lenh):
    client, _, _ = redis_day
    try:
        await LENH_GHI[lenh](client)
    except ResponseError as exc:
        chu = exc.args[0] if exc.args and isinstance(exc.args[0], str) else ""
        assert type(exc) is OutOfMemoryError, (
            "%s: Redis thật trả lớp %s (từ đầu: %r) thay vì OutOfMemoryError — ghi lại loại THẬT và xử lý theo nó"
            % (lenh, type(exc).__name__, chu.split(" ")[0])
        )
    else:
        pytest.fail("%s: Redis ĐẦY mà lệnh ghi vẫn được nhận — tiền đề hỏng" % lenh)


async def test_d4b_10b_nam_lan_ghi_oom_cau_dao_bao_mat_van_dong_doc_van_chay(tach_sang_redis_day):
    client, khoa_truoc, gia_tri_truoc = tach_sang_redis_day
    u = _u()
    truoc = await _so_oom(client)

    with pytest.raises(db_mod.RedisUnavailableError):
        await db_mod.redis_set_or_raise(f"session:d4b10{u}", "1", ex_seconds=60, key_label="d4b10.session")
    assert await db_mod.safe_redis_reserve_attempt(f"mfa_attempts:d4b10{u}", 300, 5) is None
    with pytest.raises(db_mod.RedisUnavailableError):
        await db_mod.redis_swap_link_code_or_raise(
            f"zalo_bot:link:user:d4b10{u}", "zalo_bot:link:D4B10Y", "D4B10Y", u, 600, "zalo_bot:link:", "d4b10.zalo"
        )
    assert await db_mod.safe_redis_claim_once(f"mfa_used:d4b10{u}", "1", 300) is db_mod.KetQuaChiem.KHONG_CHUNG_MINH_DUOC
    with pytest.raises(db_mod.RedisUnavailableError):
        await db_mod.redis_count_failure_or_raise(f"refresh_fail:d4b10{u}", 300, "d4b10.refresh_fail")

    so_oom = await _so_oom(client) - truoc
    assert so_oom >= 5, "tiền đề: 5 lần ghi phải bị Redis TỪ CHỐI vì đầy (errorstat_OOM tăng %d)" % so_oom

    trang_thai = db_mod.security_redis_breaker.current_state
    doc = None
    try:
        doc = await db_mod.redis_get_or_raise(khoa_truoc, "d4b10.doc")
    except db_mod.RedisUnavailableError:
        doc = "<RedisUnavailableError>"
    assert (trang_thai, doc) == (CircuitBreakerState.CLOSED, gia_tri_truoc), (
        "sau 5 lần ghi OOM: cầu dao bảo mật %s, GET khoá có sẵn = %r (mong CLOSED + giá trị)" % (trang_thai, doc)
    )
