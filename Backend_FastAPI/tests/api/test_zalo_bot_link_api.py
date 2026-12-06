"""Staff link API tests — Step 19.

Authenticated endpoints under ``/api/zalo-bot``. Tests use the
``officer_token_headers`` fixture to confirm the auth gate, and patch
``zalo_bot_link_service`` + Redis helpers to drive the success and
rate-limit paths without standing up real link state.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.database import DemCuaSo


@pytest.mark.asyncio
class TestAuthRequired:
    async def test_link_code_anonymous_blocked(self, client: AsyncClient):
        resp = await client.post("/api/zalo-bot/link-code")
        assert resp.status_code == 401

    async def test_link_status_anonymous_blocked(self, client: AsyncClient):
        resp = await client.get("/api/zalo-bot/link-status")
        assert resp.status_code == 401

    async def test_unlink_anonymous_blocked(self, client: AsyncClient):
        resp = await client.post("/api/zalo-bot/unlink")
        assert resp.status_code == 401


@pytest.mark.asyncio
class TestLinkCodeEndpoint:
    async def test_returns_code_with_ttl_600(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        # Gói D D2 (R109): hạn mức tạo mã là MỘT script (``redis_fixed_window_incr_or_raise``) — vá chính helper ấy.
        async def fake_window(key, window_seconds, key_label):
            return DemCuaSo(count=1, ttl=window_seconds)

        cb = AsyncMock()
        with patch(
            "app.services.zalo_bot_link_service.generate_link_code",
            new=AsyncMock(return_value=("ABC123", cb)),
        ), patch(
            "app.routers.zalo_bot_link.redis_fixed_window_incr_or_raise",
            new=AsyncMock(side_effect=fake_window),
        ):
            resp = await client.post(
                "/api/zalo-bot/link-code", headers=officer_token_headers
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == "ABC123"
        assert body["expires_in_seconds"] == 600
        assert "ABC123" in body["instructions"]
        cb.assert_awaited_once()

    async def test_sixth_request_in_window_rate_limited(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        counters = {}

        # Gói D D2 (R109): hạn mức tạo mã là MỘT script (``redis_fixed_window_incr_or_raise``) — vá chính helper ấy.
        async def fake_window(key, window_seconds, key_label):
            counters[key] = counters.get(key, 0) + 1
            return DemCuaSo(count=counters[key], ttl=window_seconds)

        cb = AsyncMock()
        gen_mock = AsyncMock(return_value=("CODE12", cb))

        with patch(
            "app.services.zalo_bot_link_service.generate_link_code", new=gen_mock
        ), patch(
            "app.routers.zalo_bot_link.redis_fixed_window_incr_or_raise",
            new=AsyncMock(side_effect=fake_window),
        ):
            for i in range(5):
                resp = await client.post(
                    "/api/zalo-bot/link-code", headers=officer_token_headers
                )
                assert resp.status_code == 200, f"request {i + 1} should pass"

            resp = await client.post(
                "/api/zalo-bot/link-code", headers=officer_token_headers
            )
            assert resp.status_code == 400
            assert "Quá nhiều" in resp.json()["detail"]

        # Generator must NOT have been called for the throttled call.
        assert gen_mock.await_count == 5


@pytest.fixture
def redis_breaker_sach():
    """Cầu dao Redis (singleton, sống qua các ca của cùng tiến trình) về CLOSED trước ca: một cầu dao đang MỞ làm script đếm ném
    ``RedisUnavailableError`` ⇒ route lùi về bộ đếm trong tiến trình và ca dưới đo nhầm đường. Cùng công thức
    ``_reset_redis_breaker`` ở ``tests/services/test_auth_security_hardening.py`` (không nhập tệp ấy)."""
    from app import database as db_module

    def _dong():
        breaker = db_module.redis_breaker
        breaker.close()
        breaker._state_storage.reset_counter()
        breaker._state_storage.opened_at = None

    _dong()
    yield
    _dong()


@pytest.mark.asyncio
class TestLinkCodeRateLimitBoDemThat:
    """Gói P6 (nợ D2-c): nối dây ``POST /link-code`` → ``_check_link_code_rate_limit`` → script đếm THẬT, chạy ở cổng PR.

    Hai ca ở ``TestLinkCodeEndpoint`` vá chính ``redis_fixed_window_incr_or_raise`` ở router nên chỉ chứng minh router GỌI một hàm
    đếm và so ngưỡng; ca này để script THẬT chạy trên FakeRedis dùng chung: ngưỡng, khoá theo người dùng và hạn cửa sổ đều là của
    mã chứ không phải của hàm giả."""

    async def test_lan_thu_sau_bi_chan_boi_bo_dem_that(
        self, clear_redis_keys, client: AsyncClient, officer_token_headers: dict, test_redis_client, redis_breaker_sach
    ):
        # ``clear_redis_keys`` đứng TRƯỚC ``officer_token_headers``: fixture đăng nhập ghi phiên vào Redis, xoá sau nó là mất phiên.
        gen_mock = AsyncMock(return_value=("CODE12", AsyncMock()))
        with patch("app.services.zalo_bot_link_service.generate_link_code", new=gen_mock):
            for i in range(5):
                resp = await client.post("/api/zalo-bot/link-code", headers=officer_token_headers)
                assert resp.status_code == 200, f"lần {i + 1} phải qua: {resp.text}"
            resp = await client.post("/api/zalo-bot/link-code", headers=officer_token_headers)

        assert resp.status_code == 400, resp.text
        assert "Quá nhiều" in resp.json()["detail"]
        assert gen_mock.await_count == 5, "lần bị chặn không được sinh mã"
        khoa = await test_redis_client.keys("zalo_bot:ratelimit:link_code:*")
        assert len(khoa) == 1, khoa
        assert await test_redis_client.get(khoa[0]) == "6", "bộ đếm THẬT phải đếm cả lần bị chặn"
        assert 0 < await test_redis_client.ttl(khoa[0]) <= 600, "script phải đặt hạn cửa sổ 10 phút"


@pytest.mark.asyncio
class TestLinkStatusEndpoint:
    async def test_returns_unlinked_shape_when_no_record(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        with patch(
            "app.services.zalo_bot_link_service.get_link_status",
            new=AsyncMock(return_value=None),
        ):
            resp = await client.get(
                "/api/zalo-bot/link-status", headers=officer_token_headers
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body == {"is_linked": False, "display_name": None, "linked_at": None}

    async def test_returns_linked_payload_from_service(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        payload = {
            "is_linked": True,
            "display_name": "Officer A",
            "linked_at": "2026-04-26T10:00:00+00:00",
        }
        with patch(
            "app.services.zalo_bot_link_service.get_link_status",
            new=AsyncMock(return_value=payload),
        ):
            resp = await client.get(
                "/api/zalo-bot/link-status", headers=officer_token_headers
            )
        assert resp.status_code == 200
        assert resp.json() == payload


@pytest.mark.asyncio
class TestUnlinkEndpoint:
    async def test_unlink_success_calls_service(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        with patch(
            "app.services.zalo_bot_link_service.unlink",
            new=AsyncMock(return_value=(True, "Đã huỷ liên kết.", None)),
        ) as svc:
            resp = await client.post(
                "/api/zalo-bot/unlink", headers=officer_token_headers
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["unlinked"] is True
        assert body["message"] == "Đã huỷ liên kết."
        svc.assert_awaited_once()

    async def test_unlink_when_not_linked_idempotent(
        self, client: AsyncClient, officer_token_headers: dict
    ):
        with patch(
            "app.services.zalo_bot_link_service.unlink",
            new=AsyncMock(return_value=(False, "Tài khoản chưa được liên kết.", None)),
        ):
            resp = await client.post(
                "/api/zalo-bot/unlink", headers=officer_token_headers
            )
        assert resp.status_code == 200
        assert resp.json()["unlinked"] is False
