"""Unit tests for ``zalo_bot_link_service``.

Redis interactions are mocked at the helper boundary — ``safe_redis_getdel``
for consumption, ``redis_swap_link_code_or_raise`` for generation (gói D,
D1.5: one atomic script). The service is covered here; the script itself
runs against Redis in ``tests/services/test_auth_security_hardening.py``
(``TestZaloLinkCodeSwap``, Z1–Z6).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.database import RedisUnavailableError
from app.services import zalo_bot_link_service as svc
from app.utils.exceptions import BusinessRuleViolation


@pytest.mark.unit
class TestLinkCodeTTL:
    def test_ttl_is_ten_minutes(self):
        """v5/E8: TTL must be 600 seconds — staff need real-world headroom."""
        assert svc.LINK_CODE_TTL == 600


@pytest.mark.unit
@pytest.mark.asyncio
class TestGenerateLinkCode:
    """Gói D (D1.5): bốn ca cũ ghim ``safe_redis_get / delete / set`` và thứ tự đọc-rồi-xoá — chính thứ D1.5 bỏ (đổi
    mã nguyên tử bằng MỘT script). Viết lại trên ranh giới ``redis_swap_link_code_or_raise``; ý "xoá mã cũ" chuyển
    sang Z1 (chạy script thật trên Redis, ``test_auth_security_hardening.py``)."""

    async def test_happy_path_returns_code_from_swap(self):
        """Script trả ``1`` ⇒ trả mã 6 ký tự + post_commit; đúng MỘT lần gọi script, mang đúng khoá / hạn / tiền tố."""
        m_swap = AsyncMock(return_value=1)
        with patch("app.database.redis_swap_link_code_or_raise", new=m_swap):
            code, cb = await svc.generate_link_code(db=None, user_id=42)

        assert isinstance(code, str)
        assert len(code) == 6
        assert code.isalnum() and code.upper() == code
        m_swap.assert_awaited_once()
        args = m_swap.await_args.args
        assert args[:6] == (
            f"{svc.LINK_CODE_PREFIX}user:42",
            f"{svc.LINK_CODE_PREFIX}{code}",
            code,
            "42",
            600,
            svc.LINK_CODE_PREFIX,
        ), args
        assert callable(cb)
        await cb()

    async def test_retries_on_collision(self):
        """Script trả ``0`` (mã trùng) hai lần, lần ba ``1`` ⇒ service thử tiếp và trả mã của lần thắng."""
        m_swap = AsyncMock(side_effect=[0, 0, 1])
        with patch("app.database.redis_swap_link_code_or_raise", new=m_swap):
            code, _ = await svc.generate_link_code(db=None, user_id=7)

        assert m_swap.await_count == 3
        assert code == m_swap.await_args_list[2].args[2], "phải trả mã của lần gọi THẮNG"

    async def test_exhausts_retries_raises(self):
        """5 lần trùng ⇒ ``BusinessRuleViolation`` (câu cũ), không trả mã dở."""
        m_swap = AsyncMock(return_value=0)
        with patch("app.database.redis_swap_link_code_or_raise", new=m_swap):
            with pytest.raises(BusinessRuleViolation) as loi:
                await svc.generate_link_code(db=None, user_id=99)

        assert m_swap.await_count == 5
        assert loi.value.detail == "Không tạo được mã liên kết. Vui lòng thử lại."

    async def test_malformed_pointer_refused(self):
        """Script trả ``-1`` (con trỏ không đúng dạng mã) ⇒ ``RedisUnavailableError`` (503), không thử lại, không trả mã."""
        m_swap = AsyncMock(return_value=-1)
        with patch("app.database.redis_swap_link_code_or_raise", new=m_swap):
            with pytest.raises(RedisUnavailableError):
                await svc.generate_link_code(db=None, user_id=42)

        m_swap.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.asyncio
class TestVerifyAndLink:
    async def test_consume_is_atomic_second_use_fails(self):
        """First verify succeeds, second on the same code returns failure."""
        # Simulate: first GETDEL returns user_id, second returns None.
        getdel_mock = AsyncMock(side_effect=["42", None])
        # Repo writes are stubbed via patching — we don't need a real DB
        # for this contract-level test; the goal is to prove the service
        # hands off to GETDEL exactly once per attempt and treats the
        # absence of a value as a failure.
        repo_mock = AsyncMock()
        repo_mock.get_active_by_chat_id = AsyncMock(return_value=None)
        repo_mock.create_or_reactivate = AsyncMock()

        # Patch audit_service so unit tests don't need a real DB. The
        # full audit semantics are covered in
        # tests/integration/test_zalo_bot_audit_trail.py against a real
        # session — this test only verifies the GETDEL contract.
        with patch("app.database.safe_redis_getdel", new=getdel_mock), \
             patch.object(svc, "StaffZaloBotLinkRepository", return_value=repo_mock), \
             patch.object(svc, "_sync_preference", new=AsyncMock()), \
             patch("app.services.audit_service.log_created", new=AsyncMock()), \
             patch("app.services.audit_service.log_audit", new=AsyncMock()):
            db_mock = AsyncMock()
            ok1, _, _ = await svc.verify_and_link(db_mock, "ABC123", "chat_xyz")
            ok2, msg2, _ = await svc.verify_and_link(db_mock, "ABC123", "chat_xyz")

        assert ok1 is True, "first consume must succeed when GETDEL returns the user_id"
        assert ok2 is False, "second consume on the same code must fail"
        assert "không hợp lệ" in msg2.lower() or "hết hạn" in msg2.lower()
        assert getdel_mock.await_count == 2

    async def test_invalid_code_returns_failure_no_db_writes(self):
        """GETDEL miss → no repository touch."""
        getdel_mock = AsyncMock(return_value=None)
        repo_mock = AsyncMock()

        with patch("app.database.safe_redis_getdel", new=getdel_mock), \
             patch.object(svc, "StaffZaloBotLinkRepository", return_value=repo_mock):
            ok, _, _ = await svc.verify_and_link(AsyncMock(), "BADCOD", "chat_x")

        assert ok is False
        repo_mock.create_or_reactivate.assert_not_awaited()

    async def test_code_is_uppercased_before_lookup(self):
        """User typing ``/lienkiet abc123`` (lowercase) must still hit the key."""
        getdel_mock = AsyncMock(return_value="42")
        repo_mock = AsyncMock()
        repo_mock.get_active_by_chat_id = AsyncMock(return_value=None)
        repo_mock.create_or_reactivate = AsyncMock()

        with patch("app.database.safe_redis_getdel", new=getdel_mock), \
             patch.object(svc, "StaffZaloBotLinkRepository", return_value=repo_mock), \
             patch.object(svc, "_sync_preference", new=AsyncMock()), \
             patch("app.services.audit_service.log_created", new=AsyncMock()), \
             patch("app.services.audit_service.log_audit", new=AsyncMock()):
            await svc.verify_and_link(AsyncMock(), "abc123", "chat_x")

        looked_up_key = getdel_mock.await_args.args[0]
        assert looked_up_key == f"{svc.LINK_CODE_PREFIX}ABC123"
