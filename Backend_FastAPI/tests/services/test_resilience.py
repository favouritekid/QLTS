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
