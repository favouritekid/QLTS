# tests/test_resilience.py
# -*- coding: utf-8 -*-
import asyncio
import logging
import uuid
from datetime import timedelta
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from aiobreaker import CircuitBreakerError, CircuitBreakerState
from httpx import AsyncClient
from redis.exceptions import ConnectionError, TimeoutError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from tests.fixtures.users import get_auth_headers
from app.config import settings

# Import các thành phần app
from app import database as db_module
from app.database import AsyncSessionLocal
from app.security.account_lockout import AccountLockoutService
from app.services import organization_service, pipeline_service
from app.utils.exceptions import AccountLockoutStateUnavailable

# Import constants
from tests.fixtures.constants import (  # Sửa import này nếu cần
    NON_EXISTENT_ID,
    AdminURLs,
    AuthURLs,
    PipelineURLs,
    ProfileURLs,
    TestOrgData,
    TestPipelineData,
    TestUsers,
)

log = logging.getLogger(__name__)


# (Fixture seed_basic_pipeline_data giữ nguyên)
@pytest_asyncio.fixture(scope="function")
async def seed_basic_pipeline_data(setup_test_database):
    log.info(
        "--- [FIXTURE] Seeding basic pipeline data (unit, major, stage, status) ---"
    )
    unit_data = TestOrgData.UNIT_1
    major_data = TestOrgData.MAJOR_1
    stage_data = TestPipelineData.STAGE_A
    status_data = TestPipelineData.STATUS_A1
    status_data_fixed = status_data.copy()
    status_data_fixed["stage_id"] = stage_data["id"]
    async with AsyncSessionLocal() as session:
        async with session.begin():
            unit1 = models.OrganizationUnit(**unit_data)
            # `Major` đã bị gỡ sau migration 3 tầng; `MajorProgram` là Level 1.
            major1 = models.MajorProgram(**major_data)
            stage_a = models.PipelineStage(**stage_data)
            status_a1 = models.ConsultationStatus(**status_data_fixed)
            session.add_all([unit1, major1, stage_a, status_a1])
    log.info("--- [FIXTURE] Basic pipeline data seeded ---")
    yield {
        "unit_id": unit_data["id"],
        "major_id": major_data["id"],
        "stage_a_id": stage_data["id"],
        "status_a1_id": status_data_fixed["id"],
    }


# ==================================
# === Test Resilience DB (Module 6)
# ==================================


@pytest.mark.asyncio
# <<< XÓA DÒNG @patch CHO db.rollback >>>
# @patch('app.services.organization_service.db.rollback', new_callable=AsyncMock)
@patch(
    "app.services.organization_service.create_major_program",
    new_callable=AsyncMock,
)
async def test_resilience_db_commit_failure_rolls_back(
    # <<< XÓA THAM SỐ mock_db_rollback >>>
    # mock_db_rollback: AsyncMock,
    mock_create_major: AsyncMock,
    client: AsyncClient,
    admin_token_headers: dict,
    setup_test_database,
    seed_basic_pipeline_data,
):
    """
    Test 6.1: Mô phỏng lỗi DB khi GHI bằng cách patch service.
    Kiểm tra: Ném đúng exception, DB không thay đổi (rollback).
    """
    log.info("--- Running: test_resilience_db_commit_failure_rolls_back ---")

    major_payload = {
        "name": "Fail Major",
        "code": "FM1",
        # `degree_level` là trường BẮT BUỘC của `MajorProgramCreate`; thiếu nó
        # thì request dừng ở 422 và không bao giờ chạm service — ca này sẽ xanh
        # vì lý do sai, không phải vì rollback hoạt động.
        "degree_level": "Cao đẳng",
        "unit_id": seed_basic_pipeline_data["unit_id"],
    }

    db_error_simulation = SQLAlchemyError(
        "Simulated Database Commit Error from Service"
    )

    # ⚠️ Mock KHÔNG được ném lỗi ngay. Nếu nó ném trước khi ghi gì, thì không có
    # INSERT nào xảy ra, và khẳng định "không tìm thấy hàng" ở dưới chỉ chứng
    # minh CHƯA TỪNG GHI — chứ không chứng minh transaction đã rollback. Ca sẽ
    # xanh kể cả khi cơ chế rollback bị gỡ sạch.
    #
    # Nên side effect phải: ghi thật vào session -> flush (hàng đã nằm trong
    # transaction) -> RỒI mới nổ. Khi ấy "không tìm thấy hàng ở session khác"
    # mới là bằng chứng của rollback.
    da_flush = {"xong": False}

    async def _ghi_roi_no(db, program_in, *args, **kwargs):
        db.add(
            models.MajorProgram(
                # id TƯỜNG MINH: fixture chèn MAJOR_1 với id=1 cố định, và một
                # INSERT có id tường minh KHÔNG làm nhích sequence của Postgres.
                # Để id tự sinh ở đây sẽ đụng `major_program_pkey` ngay từ 1 và
                # ca đỏ bằng IntegrityError — một lỗi khác hẳn thứ đang kiểm.
                id=9001,
                name=program_in.name,
                code=program_in.code,
                degree_level=program_in.degree_level,
                unit_id=program_in.unit_id,
            )
        )
        await db.flush()  # hàng đã tồn tại TRONG transaction
        da_flush["xong"] = True
        raise db_error_simulation

    mock_create_major.side_effect = _ghi_roi_no

    # Action và Assert Exception
    with pytest.raises(SQLAlchemyError) as exc_info:
        await client.post(
            AdminURLs.PROGRAMS, json=major_payload, headers=admin_token_headers
        )

    assert exc_info.value == db_error_simulation
    log.info(
        f"Correct exception ({type(db_error_simulation).__name__}) was raised by client call."
    )

    # 0. Bằng chứng hàng ĐÃ được ghi trước khi lỗi nổ — thiếu khẳng định này,
    #    phép kiểm bên dưới không phân biệt được "rollback đúng" với "chưa từng
    #    ghi".
    assert da_flush["xong"] is True, (
        "Mock chưa flush được hàng nào; phép kiểm rollback bên dưới sẽ vô nghĩa."
    )

    # 1. Assert DB State (Rollback)
    async with AsyncSessionLocal() as session:
        db_major = await session.scalar(
            select(models.MajorProgram).where(
                models.MajorProgram.code == major_payload["code"]
            )
        )
        assert (
            db_major is None
        ), "Data should not have been committed to DB after error (rollback failed)"
    log.info("DB state verified: Data was successfully rolled back.")

    # 2. Assert mock calls
    mock_create_major.assert_awaited_once()
    # <<< XÓA ASSERTION CHO mock_db_rollback >>>
    # mock_db_rollback.assert_awaited_once()
    log.info("Mock service call verified.")


# (Các test còn lại giữ nguyên)
# ===================================
# === Test Resilience Redis (Module 6)
# ===================================


@pytest.mark.asyncio
@patch("app.services.pipeline_service.safe_redis_get", new_callable=AsyncMock)
async def test_resilience_redis_cache_fallback(
    mock_safe_get: AsyncMock,
    client: AsyncClient,
    officer_doc_lap_token_headers: dict,
    seed_basic_pipeline_data: dict,
):
    log.info("--- Running: test_resilience_redis_cache_fallback ---")
    mock_safe_get.side_effect = ConnectionError("Simulated Redis Connection Error")
    pipeline_url = PipelineURLs.ALL
    # Dung token OFFICER, khong dung token vai tro `user`:
    # GET /api/pipeline/all nam trong OFFICER_TEMPLATE, con `role:user` la
    # BASIC_USER_TEMPLATE (chi profile/notification/session/security). Cay ke
    # thua la `g, role:officer, role:user` - officer ke thua user, khong nguoc
    # lai. tests/security/test_permissions_matrix.py:245 da khoa san bo ba
    # ("regular", "GET", PipelineURLs.ALL, 403), nen dung token vai tro user o
    # day la mau thuan voi chinh hop dong RBAC dang duoc canh.
    response = await client.get(pipeline_url, headers=officer_doc_lap_token_headers)
    assert response.status_code == 200
    data = response.json()
    assert "stages" in data
    assert "statuses" in data
    assert len(data["stages"]) == 1
    assert data["stages"][0]["id"] == seed_basic_pipeline_data["stage_a_id"]
    assert len(data["statuses"]) == 1
    assert data["statuses"][0]["id"] == seed_basic_pipeline_data["status_a1_id"]
    log.info("API correctly returned 200 OK by falling back to DB.")
    # BON luot, khong phai hai. Moi ham `get_all_*` doc cache HAI lan cho
    # cung mot khoa: mot lan truoc khi giu `redis_distributed_lock`, mot lan
    # nua NGAY SAU khi giu duoc (double-check chong cache stampede - worker
    # khac co the da nap lai cache trong luc minh cho lock). Hai ham x hai
    # luot = 4. Khang dinh "== 2" la di tich cua ban truoc khi co lock.
    #
    # Doi chieu ca BO KHOA chu khong chi con so: chi dem so luot thi mot ban
    # va lam doc nham cung mot khoa bon lan van xanh, trong khi khoa con lai
    # khong he duoc thu.
    assert mock_safe_get.await_count == 4
    cac_khoa_da_thu = {c.args[0] for c in mock_safe_get.await_args_list}
    assert cac_khoa_da_thu == {
        pipeline_service.PIPELINE_STAGES_CACHE_KEY,
        pipeline_service.PIPELINE_STATUSES_CACHE_KEY,
    }, f"Bo khoa da thu: {sorted(cac_khoa_da_thu)}"
    log.info("Cache (safe_redis_get) was called for both keys, twice each.")


@pytest.mark.asyncio
async def test_resilience_redis_jti_blacklist_unreadable_is_503(
    client: AsyncClient,
    regular_user_in_db: dict,
    test_redis_client,
    redis_breaker_closed,
):
    """STEP 2 của `get_current_user` (`blacklist:{access_jti}`) nay đọc NGHIÊM
    (`redis_exists_or_raise`): Redis không trả lời ở đó ⇒ 503
    `AUTH_STATE_UNAVAILABLE`, không còn đi tiếp như "chưa bị blacklist".

    Ca này trước đây (`…_jti_blacklist_read_still_fail_open`) ghi lại NỢ ĐÃ
    BIẾT: patch `deps.safe_redis_exists` ném ConnectionError và khẳng định 200.
    Bản vá STEP 2 đổi nó có chủ ý; tên cũ không còn trong `deps`. Ca đầy đủ
    (logout rồi, breaker OPEN, lỗi khác ⇒ 500, log) ở
    `TestAccessJtiBlacklistUnreadable` trong `test_auth_security_hardening.py`.

    Lỗi tiêm ở CLIENT bằng hàm `async def` thường, không Mock (xem ghi chú
    breaker bên dưới), và CHỈ cho khoá `blacklist:` — STEP 3 và STEP 4 vẫn được
    trả lời, nên 503 là của STEP 2.
    """
    log.info("--- Running: test_resilience_redis_jti_blacklist_unreadable_is_503 ---")
    # Dung HELPER CHUNG thay vi tu doc `login_res.json()["access_token"]`:
    # 46cc9633 chuyen sang httpOnly cookie, login van tra 200 nhung KHONG con
    # dat access_token trong THAN phan hoi -> ban cu chet bang KeyError. Helper
    # `get_auth_headers` la duong ma moi fixture token khac dang di (doc tu
    # `res.cookies`), nen giu mot nguon chuan duy nhat cho viec lay token.
    active_headers = await get_auth_headers(
        client, regular_user_in_db, AuthURLs.LOGIN
    )
    control = await client.get(ProfileURLs.PROFILE, headers=active_headers)
    assert control.status_code == 200, control.text

    calls = []
    original_exists = db_module.redis_client.exists

    async def _exists(*args, **kwargs):
        if args and isinstance(args[0], str) and args[0].startswith("blacklist:"):
            calls.append(args[0])
            raise ConnectionError("Simulated Redis Connection Error during blacklist check")
        return await original_exists(*args, **kwargs)

    log.info("Calling /profile with ACTIVE token while the STEP 2 read is failing...")
    with patch.object(db_module.redis_client, "exists", _exists):
        response = await client.get(ProfileURLs.PROFILE, headers=active_headers)
    assert response.status_code == 503, response.text
    assert response.json().get("error_code") == "AUTH_STATE_UNAVAILABLE", response.text
    # MỘT lượt, và đúng khoá của STEP 2.
    assert len(calls) == 1, calls
    assert calls[0].startswith("blacklist:"), calls


# ===========================================================================
# === Circuit breaker Redis: mở đúng, phục hồi đúng, lockout vẫn fail-closed
# ===========================================================================
#
# Các ca dưới đây dùng CHÍNH `app.database.redis_breaker` (singleton cấp
# module), không dựng breaker mới — thứ đang canh là CẤU HÌNH của nó.
# aiobreaker 1.2.0 khai `timeout_duration: Optional[timedelta]` và giữ nguyên
# giá trị truyền vào nếu truthy. Truyền số nguyên `60` thì `opened_at + 60` là
# datetime + int ⇒ TypeError ở lượt thứ `fail_max` và MỌI lượt sau đó, vĩnh
# viễn: breaker không bao giờ sang HALF_OPEN nên không bao giờ phục hồi.
#
# Lỗi Redis được mô phỏng ở tầng CLIENT (`redis_client.<lệnh>`), không patch
# wrapper, và bằng một hàm `async def` THƯỜNG — KHÔNG dùng AsyncMock/MagicMock.
# `CircuitBreaker.call_async` đọc `getattr(func, "_ignore_on_call", False)`,
# mà Mock tự sinh thuộc tính ấy (truthy) ⇒ lời gọi đi VÒNG breaker, bộ đếm
# đứng ở 0 và breaker không bao giờ mở. Đo trên wheel aiobreaker 1.2.0: 8 lượt
# lỗi qua AsyncMock, state vẫn CLOSED, counter 0.


def _force_redis_breaker_closed(breaker) -> None:
    """Đưa breaker về trạng thái ban đầu: CLOSED, bộ đếm 0, chưa từng mở."""
    breaker.close()
    breaker._state_storage.reset_counter()
    breaker._state_storage.opened_at = None
    assert breaker.current_state is CircuitBreakerState.CLOSED
    assert breaker.fail_counter == 0


@pytest.fixture
def redis_breaker_closed():
    """Breaker singleton sạch TRƯỚC ca và được trả về sạch SAU ca.

    Phần sau `yield` chạy cả khi ca đỏ. Không dọn thì breaker OPEN rò sang ca
    kế tiếp trong cùng tiến trình: mọi `safe_redis_*` ở đó nhận
    CircuitBreakerError suốt 60 giây (hoặc TypeError vĩnh viễn nếu cấu hình
    hỏng) — tức đỏ vì một lý do không liên quan gì tới ca ấy.
    """
    breaker = db_module.redis_breaker
    _force_redis_breaker_closed(breaker)
    try:
        yield breaker
    finally:
        _force_redis_breaker_closed(breaker)


def _failing_redis_command(calls: list):
    """Lệnh Redis giả: luôn ném ConnectionError của redis-py, ghi lại mỗi lượt."""

    async def _command(*args, **kwargs):
        calls.append(args)
        raise ConnectionError("Simulated Redis outage")

    return _command


async def _trip_redis_breaker(breaker, calls: list) -> None:
    """Gây đúng `fail_max` lỗi LIÊN TIẾP qua `safe_redis_exists`.

    Chỉ là TIỀN ĐIỀU KIỆN. Lượt thứ `fail_max` là lượt làm breaker mở, và thứ
    nó ném ra là đối tượng của ca (a), không phải của helper — nên helper nuốt
    exception ở đây và chỉ khẳng định trạng thái cuối.
    """
    key = f"test:breaker_trip:{uuid.uuid4().hex}"
    for _ in range(breaker.fail_max):
        assert breaker.current_state is CircuitBreakerState.CLOSED
        try:
            await db_module.safe_redis_exists(key)
        except Exception:
            pass
    assert breaker.current_state is CircuitBreakerState.OPEN
    assert len(calls) == breaker.fail_max


@pytest.mark.asyncio
async def test_resilience_redis_breaker_open_raises_circuit_breaker_error(
    redis_breaker_closed,
):
    """(a) Breaker OPEN ⇒ lượt kế tiếp ném CircuitBreakerError, không chạm Redis.

    Với `timeout_duration=60` (số nguyên) lượt này ném TypeError.
    """
    breaker = redis_breaker_closed
    calls = []
    with patch.object(db_module.redis_client, "exists", _failing_redis_command(calls)):
        await _trip_redis_breaker(breaker, calls)
        with pytest.raises(CircuitBreakerError) as excinfo:
            await db_module.safe_redis_exists(f"test:breaker_open:{uuid.uuid4().hex}")

    assert excinfo.type is CircuitBreakerError
    assert len(calls) == breaker.fail_max, "Breaker OPEN mà lệnh vẫn tới Redis."


@pytest.mark.asyncio
async def test_resilience_redis_breaker_recovers_after_timeout(redis_breaker_closed):
    """(b) Quá hạn timeout và Redis sống lại ⇒ wrapper trả đúng giá trị thật."""
    breaker = redis_breaker_closed
    key = f"test:breaker_recover:{uuid.uuid4().hex}"
    calls = []
    with patch.object(db_module.redis_client, "exists", _failing_redis_command(calls)):
        await _trip_redis_breaker(breaker, calls)

    # Redis "sống lại": patch đã gỡ, client là FakeRedis dùng chung của bộ test.
    await db_module.redis_client.set(key, "1", ex=60)
    try:
        # Lùi mốc mở 10 phút thay vì ngủ thật. 10 phút ≫ 60 giây nên ca không
        # phụ thuộc giá trị timeout cụ thể, chỉ phụ thuộc việc breaker CÓ hết
        # hạn và CÓ thử lại.
        storage = breaker._state_storage
        storage.opened_at = storage.opened_at - timedelta(minutes=10)

        assert await db_module.safe_redis_exists(key) is True
        assert breaker.current_state is CircuitBreakerState.CLOSED
    finally:
        await db_module.redis_client.delete(key)


@pytest.mark.asyncio
async def test_resilience_redis_breaker_open_keeps_lockout_fail_closed(
    redis_breaker_closed,
):
    """(c) Breaker OPEN ⇒ `check_lockout` vẫn FAIL-CLOSED: ném
    `AccountLockoutStateUnavailable` (router trả 503 AUTH_STATE_UNAVAILABLE).

    Không kiểm được thì KHÔNG được trả lời "không bị khoá" (fail-OPEN đúng lúc
    Redis sự cố), mà cũng KHÔNG được trả lời "đang khoá": bản trước trả
    `(True, 60)` và `/login` báo 429 "tài khoản tạm thời bị khóa do nhập sai
    quá nhiều lần" cho MỌI người dùng — sai sự thật. "Không kiểm được" nay là
    câu trả lời thứ ba, riêng.
    """
    breaker = redis_breaker_closed
    calls = []
    with patch.object(db_module.redis_client, "exists", _failing_redis_command(calls)):
        await _trip_redis_breaker(breaker, calls)
        with pytest.raises(AccountLockoutStateUnavailable):
            await AccountLockoutService.check_lockout(
                f"breaker_lockout_{uuid.uuid4().hex[:12]}"
            )

    assert breaker.current_state is CircuitBreakerState.OPEN
    assert len(calls) == breaker.fail_max, "Breaker OPEN mà lệnh vẫn tới Redis."


def test_resilience_redis_breaker_exceptions_exclude_circuit_breaker_error():
    """(d) Hợp đồng exception của các wrapper `safe_redis_*` không đổi.

    Thêm CircuitBreakerError vào tuple này (đã bị review chặn) làm
    `safe_redis_exists` trả `False` và `safe_redis_get` trả `None` khi breaker
    mở ⇒ lockout fail-OPEN, còn `deps.py` STEP 4 đọc thành "phiên đã bị thu hồi".
    """
    # `ConnectionError`/`TimeoutError` ở tệp này là của redis.exceptions.
    assert db_module.REDIS_BREAKER_EXCEPTIONS == (ConnectionError, TimeoutError)
    assert not any(
        issubclass(CircuitBreakerError, exc_type)
        for exc_type in db_module.REDIS_BREAKER_EXCEPTIONS
    )


# =============================================================================
# E2 (owner 26-11): mất Redis trên đường request ⇒ 503 tiếng Việt KÈM header CORS
# =============================================================================
_NGUON_THU = "http://giao-dien.test"


def _app_thu_loi(loi_cua_route):
    """App FastAPI tối giản: CÙNG ``register_exception_handlers`` + ``CORSMiddleware`` như ``app/main.py``; một route ném lỗi."""
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    from app.middleware import register_exception_handlers

    app = FastAPI()
    register_exception_handlers(app)
    app.add_middleware(
        CORSMiddleware, allow_origins=[_NGUON_THU], allow_credentials=True, allow_methods=["*"], allow_headers=["*"]
    )

    @app.get("/thu")
    async def _thu():
        raise loi_cua_route

    return app


async def _goi_thu(app):
    from httpx import ASGITransport

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as c:
        return await c.get("/thu", headers={"Origin": _NGUON_THU})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "loi",
    [
        ConnectionError("Error 111 connecting to redis:6379"),
        TimeoutError("Timeout reading from redis:6379"),
        db_module.RedisUnavailableError("session: ConnectionError"),
    ],
    ids=["redis_connection_error", "redis_timeout", "redis_unavailable_error"],
)
async def test_e2_mat_redis_tren_duong_request_tra_503_tieng_viet_kem_cors(loi):
    """Lỗi mất Redis lọt khỏi mọi nơi gọi ⇒ 503 ``SERVICE_UNAVAILABLE`` tiếng Việt + ``Retry-After`` + header CORS (trước:
    rơi xuống handler ``Exception`` chạy NGOÀI CORS ⇒ 500 không có header ⇒ trình duyệt báo "CORS MissingAllowOriginHeader").
    Thông điệp gốc (mang địa chỉ máy chủ Redis) KHÔNG đi ra."""
    from app.utils.exceptions import RedisStateUnavailable

    res = await _goi_thu(_app_thu_loi(loi))
    assert res.status_code == 503, res.text
    assert RedisStateUnavailable.detail == "Hệ thống đang tạm gián đoạn. Vui lòng thử lại sau ít phút."  # R2 6 — owner duyệt
    assert res.json() == {"detail": RedisStateUnavailable.detail, "error_code": "SERVICE_UNAVAILABLE"}
    assert res.headers.get("access-control-allow-origin") == _NGUON_THU
    assert res.headers.get("retry-after") == "60"
    assert "redis:6379" not in res.text


@pytest.mark.asyncio
async def test_e2_breaker_mo_tren_duong_request_tra_503_kem_cors():
    """Breaker Redis OPEN (``CircuitBreakerError``) lọt ra ⇒ cùng 503 có CORS."""
    loi = CircuitBreakerError.__new__(CircuitBreakerError)  # chỉ cần ĐÚNG LỚP; handler không đọc thông điệp
    res = await _goi_thu(_app_thu_loi(loi))
    assert (res.status_code, res.json()["error_code"]) == (503, "SERVICE_UNAVAILABLE"), res.text
    assert res.headers.get("access-control-allow-origin") == _NGUON_THU


@pytest.mark.asyncio
async def test_e2_loi_khong_phai_redis_van_500():
    """Đối chứng: lỗi lập trình KHÔNG bị nhận nhầm là mất Redis — vẫn 500 ``INTERNAL_ERROR`` như trước."""
    res = await _goi_thu(_app_thu_loi(RuntimeError("bug")))
    assert res.status_code == 500


@pytest.mark.asyncio
async def test_e2_health_detailed_bao_redis_down_khi_ping_tra_false():
    """``safe_redis_ping`` TRẢ ``False`` khi mất kết nối (chỉ breaker mở mới ném) — trước E2 nhánh này báo ``up`` khi Redis
    chết. Nay ``redis_cache`` = ``down`` và cả trang 503; ``/health`` (liveness) vẫn 200 — xem docstring của nó."""
    from app import main as app_main

    db = AsyncMock()
    with patch.object(app_main, "safe_redis_ping", AsyncMock(return_value=False)), \
            patch.object(app_main, "run_in_threadpool", AsyncMock(return_value={"w": []})):
        res = await app_main.detailed_health_check(db=db)
    import json as _json

    body = _json.loads(res.body)
    assert (res.status_code, body["redis_cache"]["status"], body["database"]["status"]) == (503, "down", "up")
    assert await app_main.health_check() == {"status": "ok", "detail": "Server is healthy and running!"}


# =============================================================================
# Gói D lượt D5 — J1–J4 (R98, R100) + log lộ khoá (B-D5d, B-D5f) + webhook Zalo (B-D5e)
# =============================================================================
# Ngoại lệ dựng bằng CHÍNH bộ đọc lỗi của redis-py (``DefaultParser.parse_error``) từ dòng máy chủ trả về — không tự gõ
# ``ResponseError("MISCONF …")``: redis-py đổi cách đọc (thêm lớp, cắt mã) thì các ca này đỏ trước.
# Đo bằng ``caplog`` (bản ghi ĐÃ qua structlog + bộ che, đúng chuỗi sẽ vào log) — mỗi ca khẳng định trước rằng nó BẮT ĐƯỢC
# dòng log mong đợi (không bắt được gì ⇒ đỏ, không xanh giả).
# ⚠️ Log JSON ở môi trường test dùng ujson: ``/`` thành ``\/`` ⇒ dò ``redis://`` phải dò cả ``redis:\/\/``; ca B-D5f dùng
# thêm một TÊN MÁY canary không có dấu ``/``.

import json  # noqa: E402

from app.services import user_service  # noqa: E402
from app.utils.token_logging import token_fingerprint  # noqa: E402

_D5_OOM = "OOM command not allowed when used memory > 'maxmemory'."
_D5_READONLY = "READONLY You can't write against a read only replica."
_D5_MISCONF = (
    "MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk. "
    "Commands that may modify the data set are disabled, because this instance is configured to report errors "
    "during writes if RDB snapshotting fails (stop-writes-on-bgsave-error option). "
    "Please check the Redis logs for details about the RDB error."
)
_D5_BUSY = "BUSY Redis is busy running a script. You can only call SCRIPT KILL or SHUTDOWN NOSAVE."
#: B-D5a — Redis TỪ CHỐI vì lý do vận hành (BUSY: R98).
_D5_TU_CHOI_VAN_HANH = [
    pytest.param(_D5_OOM, id="oom"),
    pytest.param(_D5_READONLY, id="readonly"),
    pytest.param(_D5_MISCONF, id="misconf"),
    pytest.param(_D5_BUSY, id="busy"),
]
#: B-D5b — lỗi LỆNH thật: mã khác hẳn, mã CHUNG TIỀN TỐ với mã vận hành, mã vận hành chỉ được TRÍCH giữa câu, viết thường.
_D5_LOI_LENH = [
    pytest.param("WRONGTYPE Operation against a key holding the wrong kind of value", id="wrongtype"),
    pytest.param("NOPERM this user has no permissions to run the 'set' command", id="noperm"),
    pytest.param("NOSCRIPT No matching script. Please use EVAL.", id="noscript"),
    pytest.param("BUSYKEY Target key name already exists.", id="busykey"),
    pytest.param("BUSYGROUP Consumer Group name already exists", id="busygroup"),
    pytest.param("ERR Error running script: the word MISCONF is only quoted mid-sentence", id="err_trich_misconf"),
    pytest.param("MISCONFX a different code that merely shares the prefix", id="misconfx"),
    pytest.param("misconf written in lower case", id="misconf_chu_thuong"),
]
_D5_DAU_PIPELINE = "Command # 1 (INCR rate_limit:forgot_pw:d5@example.com) of pipeline caused error: "
_D5_MAY_CHU_CANARY = "MAYCHUCANARYD5"
_D5_BI_MAT_WEBHOOK = "d5-webhook-secret"
_D5_WEBHOOK_URL = "/api/webhooks/zalo-bot"
_D5_WRONGPASS = "WRONGPASS invalid username-password pair or user is disabled."


def _d5_doc_loi_redis(dong_tra_ve: str):
    from redis.connection import DefaultParser

    return DefaultParser.parse_error(dong_tra_ve)


def _d5_lenh_loi(lenh: str, tien_to: str, tao_loi, calls: list):
    """Vá MỘT lệnh của client: khoá (``args[0]``) bắt đầu bằng ``tien_to`` ⇒ ném ``tao_loi()``; khoá khác đi Redis (giả)
    thật. Hàm ``async def`` thường, không Mock (Mock đi vòng breaker — xem chú thích đầu nhóm breaker ở trên)."""
    goc = getattr(db_module.redis_client, lenh)

    async def _lenh(*args, **kwargs):
        if args and isinstance(args[0], str) and args[0].startswith(tien_to):
            calls.append(args[0])
            raise tao_loi()
        return await goc(*args, **kwargs)

    return patch.object(db_module.redis_client, lenh, _lenh)


def _d2_eval_loi(tien_to: str, tao_loi, calls: list):
    """``_d5_lenh_loi`` cho ``eval`` (gói D D2): khoá ĐẦU của script ở ``args[2]`` (``args[0]`` là MÃ script, ``args[1]``
    là số khoá) ⇒ khoá bắt đầu bằng ``tien_to`` ⇒ ném ``tao_loi()``; script khác chạy thật."""
    goc = db_module.redis_client.eval

    async def _eval(*args, **kwargs):
        if len(args) > 2 and isinstance(args[2], str) and args[2].startswith(tien_to):
            calls.append(args[2])
            raise tao_loi()
        return await goc(*args, **kwargs)

    return patch.object(db_module.redis_client, "eval", _eval)


def _d5_su_kien_log(caplog, ten_su_kien: str) -> list:
    """Các bản ghi structlog (JSON) mang ``event == ten_su_kien``, đã giải JSON."""
    ra = []
    for r in caplog.records:
        try:
            d = json.loads(r.getMessage())
        except (TypeError, ValueError):
            continue
        if isinstance(d, dict) and d.get("event") == ten_su_kien:
            ra.append(d)
    return ra


def _d5_toan_bo_log(caplog) -> list:
    return [r.getMessage() for r in caplog.records] + [caplog.text]


def _d5_payload_zalo(text: str, chat_id: str) -> dict:
    return {
        "event_name": "message.text.received",
        "result": {"message": {"chat": {"id": chat_id}, "text": text, "from": {"display_name": "D5"}}},
    }


async def _d5_goi_webhook(client, text: str, chat_id: str):
    cong = AsyncMock()
    cong.send_message = AsyncMock()
    with patch("app.gateways.zalo_bot.zalo_bot_gateway", cong):
        return await client.post(
            _D5_WEBHOOK_URL,
            json=_d5_payload_zalo(text, chat_id),
            headers={"X-Bot-Api-Secret-Token": _D5_BI_MAT_WEBHOOK},
        )


class _D5GhiLog:
    """Đứng thay ``log`` structlog của một mô-đun: ghi (mức, sự kiện, kwargs), không định dạng gì."""

    def __init__(self):
        self.events = []

    def __getattr__(self, muc):
        def _ghi(event, *args, **kwargs):
            self.events.append((muc, event, kwargs))

        return _ghi


async def _d5_health_voi_ping_loi(tao_loi):
    """Chạy ``/health/detailed`` (hàm thật) với ``redis_client.ping`` ném ``tao_loi()``; trả (phản hồi, các sự kiện log
    của ``app.database``)."""
    from app import main as app_main

    ghi = _D5GhiLog()

    async def _ping(*args, **kwargs):
        raise tao_loi()

    with (
        patch.object(db_module.redis_client, "ping", _ping),
        patch.object(db_module, "log", ghi),
        patch.object(app_main, "run_in_threadpool", AsyncMock(return_value={"w": []})),
    ):
        res = await app_main.detailed_health_check(db=AsyncMock())
    return res, [(muc, su_kien) for muc, su_kien, _ in ghi.events]


# --- B-D5a / B-D5b: handler toàn cục theo lớp ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _D5_TU_CHOI_VAN_HANH)
async def test_d5_1_4_tu_choi_van_hanh_tra_503_tieng_viet_kem_cors(dong):
    """D5-1..4 (B-D5a, R98) — Redis TỪ CHỐI vì lý do vận hành (OOM / READONLY / MISCONF / BUSY) lọt khỏi mọi nơi gọi ⇒ CÙNG
    503 của mất Redis: ``SERVICE_UNAVAILABLE`` + câu tiếng Việt + ``Retry-After: 60`` + header CORS (trước D5: 500 không CORS)."""
    from app.utils.exceptions import RedisStateUnavailable

    res = await _goi_thu(_app_thu_loi(_d5_doc_loi_redis(dong)))

    thay = (res.status_code, res.json(), res.headers.get("retry-after"), res.headers.get("access-control-allow-origin"))
    mong = (503, {"detail": RedisStateUnavailable.detail, "error_code": "SERVICE_UNAVAILABLE"}, "60", _NGUON_THU)
    assert thay == mong, res.text


@pytest.mark.asyncio
async def test_d5_5_oom_boc_qua_pipeline_cua_redis_py_van_503():
    """D5-5 (J4) — OOM đi qua ``Pipeline.annotate_exception`` THẬT của redis-py (client của app) ⇒ vẫn 503: lớp
    ``OutOfMemoryError`` còn nguyên dù chữ đã bị viết lại."""
    loi = _d5_doc_loi_redis(_D5_OOM)
    db_module.redis_client.pipeline().annotate_exception(loi, 1, ("INCR", "rate_limit:forgot_pw:d5@example.com"))
    assert loi.args[0].startswith("Command # 1"), f"tiền đề: thư viện chưa bọc chữ lỗi pipeline: {loi.args!r}"

    res = await _goi_thu(_app_thu_loi(loi))

    assert (res.status_code, res.json().get("error_code")) == (503, "SERVICE_UNAVAILABLE"), res.text


@pytest.mark.asyncio
async def test_d5_5b_misconf_dang_chu_pipeline_duoc_boc_tien_to_tra_503():
    """D5-5b (J4) — chữ lỗi pipeline ĐÚNG dạng ``annotate_exception`` định viết ("Command # N (…) of pipeline caused error:
    <chữ máy chủ>", dạng redis-py trước 6.x) với MISCONF ở sau dấu nối ⇒ vị từ bóc tiền tố ⇒ 503."""
    res = await _goi_thu(_app_thu_loi(_d5_doc_loi_redis(_D5_DAU_PIPELINE + _D5_MISCONF)))

    assert (res.status_code, res.json().get("error_code")) == (503, "SERVICE_UNAVAILABLE"), res.text


@pytest.mark.asyncio
async def test_d5_5c_khoa_chua_dau_noi_pipeline_boc_theo_lan_cuoi():
    """D5-5c (J4) — KHOÁ do người dùng đặt chứa đúng chuỗi dấu nối ⇒ phải bóc theo lần xuất hiện CUỐI (phần chữ máy chủ
    luôn đứng cuối) ⇒ MISCONF vẫn được nhận ⇒ 503. Bóc theo lần ĐẦU ⇒ từ đầu là mẩu khoá ⇒ 500."""
    dong = "Command # 1 (INCR a of pipeline caused error: x) of pipeline caused error: " + _D5_MISCONF

    res = await _goi_thu(_app_thu_loi(_d5_doc_loi_redis(dong)))

    assert (res.status_code, res.json().get("error_code")) == (503, "SERVICE_UNAVAILABLE"), res.text


def test_d5_5d_redis_py_6_4_lam_mat_chu_may_chu_khi_boc_pipeline_gioi_han_da_biet():
    """D5-5d (J4 — GIỚI HẠN ĐÃ ĐO, ca ghim): redis-py 6.4.0 ``asyncio.client.Pipeline.annotate_exception`` viết vế sau
    THIẾU tiền tố ``f`` ⇒ chữ máy chủ bị THAY bằng nguyên văn ``{exception.args}`` ⇒ MISCONF / BUSY ra từ pipeline KHÔNG
    nhận ra được (OOM / READONLY vẫn nhận theo LỚP — D5-5). Ca này ĐỎ nghĩa là thư viện đã đổi: kiểm lại J4 rồi thay ca
    này bằng "MISCONF bọc pipeline THẬT ⇒ 503"."""
    loi = _d5_doc_loi_redis(_D5_MISCONF)
    db_module.redis_client.pipeline().annotate_exception(loi, 1, ("INCR", "k:1"))

    assert ("MISCONF" in loi.args[0], db_module.is_redis_operational_refusal(loi)) == (False, False), loi.args


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _D5_LOI_LENH)
async def test_d5_6_12_loi_lenh_that_van_500(dong):
    """D5-6..12 (B-D5b, đối chứng) — lỗi LỆNH (mã khác, mã chung tiền tố, mã chỉ được trích, viết thường) KHÔNG bị nhận nhầm
    là từ chối vận hành ⇒ vẫn 500 ``INTERNAL_ERROR``."""
    res = await _goi_thu(_app_thu_loi(_d5_doc_loi_redis(dong)))

    assert (res.status_code, res.json().get("error_code")) == (500, "INTERNAL_ERROR"), res.text


@pytest.mark.asyncio
async def test_d5_13_loi_lenh_500_nay_co_cors():
    """D5-13 — lỗi lệnh 500 nay đi qua handler THEO LỚP (trong ``ExceptionMiddleware``) ⇒ CÓ ``access-control-allow-origin``
    (trước D5: rơi xuống handler ``Exception`` chạy ngoài CORS ⇒ trình duyệt báo lỗi CORS thay vì 500)."""
    loi = _d5_doc_loi_redis("WRONGTYPE Operation against a key holding the wrong kind of value")

    res = await _goi_thu(_app_thu_loi(loi))

    assert (res.status_code, res.headers.get("access-control-allow-origin")) == (500, _NGUON_THU), dict(res.headers)


@pytest.mark.asyncio
async def test_d5_r100_redis_tu_choi_xac_thuc_tren_duong_request_van_503():
    """R100 — đường request KHÔNG đổi: Redis từ chối XÁC THỰC (``WRONGPASS`` ⇒ ``AuthenticationError``, con của
    ``ConnectionError`` của redis-py) ⇒ vẫn 503 ``SERVICE_UNAVAILABLE`` như mất Redis."""
    import redis.exceptions as redis_exc

    loi = _d5_doc_loi_redis(_D5_WRONGPASS)
    assert isinstance(loi, redis_exc.AuthenticationError), f"tiền đề: {type(loi)!r}"

    res = await _goi_thu(_app_thu_loi(loi))

    assert (res.status_code, res.json().get("error_code")) == (503, "SERVICE_UNAVAILABLE"), res.text


# --- D5-14: wiring trên đường THẬT ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_d5_14_oom_o_han_muc_xac_nhan_nhap_hoc_tra_503_kem_cors(client, clear_redis_keys, redis_breaker_closed):
    """D5-14 (B-D5a, đi đúng đường) — ``INCR cft:*`` (hạn mức theo token của ``POST /api/admissions/confirm/{token}``)
    bị Redis từ chối vì OOM: ``safe_redis_incr`` chỉ nuốt lỗi kết nối nên OOM lọt khỏi route ⇒ app THẬT trả 503
    ``SERVICE_UNAVAILABLE`` CÓ CORS (trước D5: 500 trần ngoài CORS)."""
    from app.main import _cors_origins

    nguon = _cors_origins[0]
    calls = []
    with _d5_lenh_loi("incr", "cft:", lambda: _d5_doc_loi_redis(_D5_OOM), calls):
        res = await client.post(
            f"/api/admissions/confirm/{'d5tok' * 9}",
            json={"last_digits_citizen_id": "1234"},
            headers={"Origin": nguon},
        )

    assert calls, "tiền đề: lệnh INCR cft:* phải tới Redis"
    thay = (res.status_code, res.json().get("error_code"), res.headers.get("access-control-allow-origin"))
    assert thay == (503, "SERVICE_UNAVAILABLE", nguon), res.text


# --- B-D5d / B-D5f: log không mang khoá, không mang chữ lỗi redis-py -----------------------------------------------


@pytest.mark.asyncio
async def test_d5_19_loi_pipeline_han_muc_quen_mat_khau_khong_ghi_email_vao_log(
    setup_test_database, clear_redis_keys, redis_breaker_closed, caplog
):
    """D5-19 (B-D5d) — pipeline ``INCR + EXPIRE rate_limit:forgot_pw:{email}`` bị MISCONF; ngoại lệ được BỌC bằng
    ``annotate_exception`` THẬT của redis-py (chữ lỗi chép cả lệnh — có EMAIL) ⇒ không dòng log nào chứa email."""
    email = "d5-pipeline-victim@example.com"
    lop_pipeline = type(db_module.redis_client.pipeline())
    execute_goc = lop_pipeline.execute
    da_tiem = []

    async def _execute(self, *args, **kwargs):
        lenh = [a for a, _ in self.command_stack]
        if any(len(x) > 1 and str(x[1]).startswith("rate_limit:forgot_pw:") for x in lenh):
            da_tiem.append(lenh[0][0])
            loi = _d5_doc_loi_redis(_D5_MISCONF)
            self.annotate_exception(loi, 1, lenh[0])
            raise loi
        return await execute_goc(self, *args, **kwargs)

    caplog.set_level(logging.DEBUG)
    with (
        patch.object(lop_pipeline, "execute", _execute),
        patch("app.services.user_service.create_password_reset_token") as tao_token,
    ):
        async with AsyncSessionLocal() as s:
            await user_service.handle_forgot_password(s, email_in=email)

    assert da_tiem, "tiền đề: pipeline hạn mức phải được thực thi"
    tao_token.assert_not_called()
    assert _d5_su_kien_log(caplog, "Failed to check/set email rate limit for forgot_password — fail-closed"), (
        "tiền đề: không bắt được dòng log fail-closed"
    )
    lo = [t for t in _d5_toan_bo_log(caplog) if email in t]
    assert not lo, lo


@pytest.mark.asyncio
async def test_d5_22_loi_ket_noi_o_ham_boc_khong_ghi_khoa_va_dia_chi_redis(
    client, clear_redis_keys, redis_breaker_closed, caplog
):
    """D5-22 (B-D5f) — ``GET rate_limit:forgot_pw:{email}`` lỗi kết nối (chữ lỗi mang ``redis://u:p@<máy>``) trên
    ``POST /api/auth/forgot-password`` THẬT ⇒ dòng log của hàm bọc mang ``key_label == "rate_limit"``; không dòng log nào
    chứa email, tên máy Redis hay ``redis://``."""
    email = "victim@example.com"
    calls = []
    caplog.set_level(logging.DEBUG)
    with _d5_lenh_loi(
        "get",
        "rate_limit:forgot_pw:",
        lambda: ConnectionError(f"Error connecting to redis://u:p@{_D5_MAY_CHU_CANARY}:6379"),
        calls,
    ):
        res = await client.post("/api/auth/forgot-password", json={"email": email})

    assert calls and res.status_code == 202, res.text
    su_kien = _d5_su_kien_log(caplog, "Redis GET failed")
    assert [d.get("key_label") for d in su_kien] == ["rate_limit"], su_kien
    lo = [
        t for t in _d5_toan_bo_log(caplog)
        if email in t or _D5_MAY_CHU_CANARY in t or "redis://" in t or "redis:\\/\\/" in t
    ]
    assert not lo, lo


@pytest.mark.asyncio
async def test_d5_23_getdel_ma_lien_ket_zalo_khong_ghi_ma_va_dau_van_tay(
    client, clear_redis_keys, redis_breaker_closed, caplog, monkeypatch
):
    """D5-23 (B-D5f, [3.1]) — webhook ``/lienket ABC123``, ``GETDEL zalo_bot:link:ABC123`` lỗi kết nối ⇒ không dòng log
    nào chứa mã ``ABC123`` hay ``token_fingerprint("zalo_bot:link:ABC123")`` (SHA-256 KHÔNG khoá của mã 36^6 dò ngược được
    trong vài phút, khi mã còn sống vì GETDEL không chạy)."""
    monkeypatch.setattr(settings, "ZALO_BOT_WEBHOOK_SECRET", _D5_BI_MAT_WEBHOOK)
    ma = "ABC123"
    van_tay = token_fingerprint(f"zalo_bot:link:{ma}")
    calls = []
    caplog.set_level(logging.DEBUG)
    with _d5_lenh_loi(
        "getdel", "zalo_bot:link:", lambda: ConnectionError(f"Error connecting to {_D5_MAY_CHU_CANARY}:6379"), calls
    ):
        res = await _d5_goi_webhook(client, f"/lienket {ma}", f"d5chat{uuid.uuid4().hex[:12]}")

    assert calls and res.status_code == 200, res.text
    assert _d5_su_kien_log(caplog, "Redis GETDEL failed"), "tiền đề: không bắt được dòng log của GETDEL"
    lo = [t for t in _d5_toan_bo_log(caplog) if ma in t or van_tay in t]
    assert not lo, lo


@pytest.mark.asyncio
async def test_d5_23b_khong_ghi_dau_van_tay_khoa_mang_email(
    setup_test_database, clear_redis_keys, redis_breaker_closed, caplog
):
    """D5-23b (B-D5f, [3.1], quét cùng khuôn §6) — như D5-22 ở tầng dịch vụ ⇒ không dòng log nào chứa
    ``token_fingerprint("rate_limit:forgot_pw:victim@example.com")`` (email dò ngược được từ danh sách có sẵn)."""
    email = "victim@example.com"
    van_tay = token_fingerprint(f"rate_limit:forgot_pw:{email}")
    calls = []
    caplog.set_level(logging.DEBUG)
    with _d5_lenh_loi("get", "rate_limit:forgot_pw:", lambda: ConnectionError("Error connecting to redis"), calls):
        async with AsyncSessionLocal() as s:
            await user_service.handle_forgot_password(s, email_in=email)

    assert calls, "tiền đề: GET hạn mức phải tới Redis"
    assert _d5_su_kien_log(caplog, "Redis GET failed"), "tiền đề: không bắt được dòng log của GET"
    lo = [t for t in _d5_toan_bo_log(caplog) if van_tay in t]
    assert not lo, lo


# --- B-D5e: webhook Zalo không trả mã ngoài 200 / 400 / 401 khi Redis mất / từ chối --------------------------------


@pytest.mark.asyncio
async def test_d5_20a_webhook_set_han_che_tro_giup_loi_ket_noi_van_200(
    client, clear_redis_keys, redis_breaker_closed, monkeypatch
):
    """D5-20a (B-D5e) — ``SET NX`` khoá hạn chế câu trợ giúp ném ``ConnectionError`` CỦA REDIS-PY (không phải lớp builtin
    mà ``_once_per_window`` từng bắt) ⇒ lùi bộ đếm trong tiến trình ⇒ 200 ``mode=help`` (trước D5: 503 ⇒ Zalo gửi lại)."""
    monkeypatch.setattr(settings, "ZALO_BOT_WEBHOOK_SECRET", _D5_BI_MAT_WEBHOOK)
    calls = []
    with _d5_lenh_loi("set", "zalo_bot:help_throttle:", lambda: ConnectionError("Redis outage"), calls):
        res = await _d5_goi_webhook(client, "xin chao", f"d5chat{uuid.uuid4().hex[:12]}")

    assert calls, "tiền đề: SET khoá hạn chế trợ giúp phải tới Redis"
    assert (res.status_code, res.json().get("mode")) == (200, "help"), res.text


@pytest.mark.asyncio
async def test_d5_20b_webhook_breaker_mo_o_han_muc_chat_van_200(
    client, clear_redis_keys, redis_breaker_closed, monkeypatch
):
    """D5-20b (B-D5e) — breaker MỞ: ``safe_redis_incr`` của hạn mức theo chat ném ``CircuitBreakerError`` (nó chỉ nuốt
    lỗi kết nối) ⇒ lùi bộ đếm trong tiến trình ⇒ ``/trangthai`` vẫn 200 (trước D5: 503)."""
    monkeypatch.setattr(settings, "ZALO_BOT_WEBHOOK_SECRET", _D5_BI_MAT_WEBHOOK)
    redis_breaker_closed.open()

    res = await _d5_goi_webhook(client, "/trangthai", f"d5chat{uuid.uuid4().hex[:12]}")

    assert (res.status_code, res.json().get("mode")) == (200, "status"), res.text


@pytest.mark.asyncio
async def test_d5_20c_webhook_oom_o_han_muc_chat_van_200(client, clear_redis_keys, redis_breaker_closed, monkeypatch):
    """D5-20c (B-D5e) — Redis TỪ CHỐI (OOM) lệnh đếm hạn mức theo chat ⇒ lùi bộ đếm trong tiến trình ⇒ 200, không
    503 (bắt "mất Redis" mà quên "từ chối vận hành" ⇒ đỏ).

    Gói D D2 (sửa có chủ đích, R109): đếm hạn mức nay là MỘT script (``eval``: INCR + hạn cửa sổ cố định) — lỗi tiêm vào
    script (khoá ở ``args[2]``); tiêm vào ``incr`` như trước thì không bao giờ bắn (``calls`` rỗng)."""
    monkeypatch.setattr(settings, "ZALO_BOT_WEBHOOK_SECRET", _D5_BI_MAT_WEBHOOK)
    calls = []
    with _d2_eval_loi("zalo_bot:webhook_rl:", lambda: _d5_doc_loi_redis(_D5_OOM), calls):
        res = await _d5_goi_webhook(client, "/trangthai", f"d5chat{uuid.uuid4().hex[:12]}")

    assert calls, "tiền đề: script đếm hạn mức chat phải tới Redis"
    assert (res.status_code, res.json().get("mode")) == (200, "status"), res.text


# --- J1 (R100): Redis từ chối XÁC THỰC được gọi đúng tên ở health / khởi động -------------------------------------


@pytest.mark.asyncio
async def test_d5_j1_health_detailed_goi_dung_ten_redis_tu_choi_xac_thuc(redis_breaker_closed):
    """J1 (R100) — ``/health/detailed`` gặp ``AuthenticationError`` (``WRONGPASS``) ⇒ log CRITICAL "Redis từ chối xác
    thực" (trước D5: "Redis ping failed" mức error — không phân biệt với mất kết nối)."""
    res, su_kien = await _d5_health_voi_ping_loi(lambda: _d5_doc_loi_redis(_D5_WRONGPASS))

    assert res.status_code == 503, "tiền đề: Redis không dùng được ⇒ trang sức khoẻ 503"
    assert ("critical", "Redis từ chối xác thực") in su_kien, su_kien


@pytest.mark.asyncio
async def test_d5_j1_doi_chung_mat_ket_noi_khong_goi_la_tu_choi_xac_thuc(redis_breaker_closed):
    """J1 đối chứng — mất kết nối THƯỜNG (không phải xác thực) ⇒ KHÔNG gọi là "Redis từ chối xác thực"."""
    _, su_kien = await _d5_health_voi_ping_loi(
        lambda: ConnectionError("Error 111 connecting to redis:6379. Connection refused.")
    )

    assert ("error", "Redis ping failed") in su_kien and ("critical", "Redis từ chối xác thực") not in su_kien, su_kien


def test_d5_j1_khoi_dong_kiem_redis_qua_safe_redis_ping():
    """J1 (R100) — log KHỞI ĐỘNG đi qua cùng ``safe_redis_ping`` (nơi duy nhất gọi tên "Redis từ chối xác thực"): thân
    ``lifespan`` của ``app/main.py`` gọi ``safe_redis_ping`` (khoá AST — lifespan thật dựng cả ứng dụng, không chạy được
    gọn trong một ca)."""
    import ast
    from pathlib import Path

    from app import main as app_main

    cay = ast.parse(Path(app_main.__file__).read_text(encoding="utf-8"))
    goi = {
        n.func.id
        for f in ast.walk(cay)
        if isinstance(f, ast.AsyncFunctionDef) and f.name == "lifespan"
        for n in ast.walk(f)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert "safe_redis_ping" in goi, sorted(goi)
