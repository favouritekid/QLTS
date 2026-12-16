"""Unit tests for the server-side force-disconnect ACK subsystem
(``app/socket_manager.py``).

Covers the invariants hardened during review:
- heartbeat watchdog uses FINITE socket timeouts (no infinite hang),
- 3 consecutive heartbeat failures call ``os._exit(1)`` BEFORE the TTL grace,
- ``_required_workers`` prunes ONLY workers whose heartbeat key is gone
  (process exited), never a live-heartbeat worker,
- ``force_disconnect_user_strict`` fails closed: no live workers → raise,
  missing ACK → TimeoutError, and emits ONE batched command for all user ids,
- a handler failure does NOT ACK (publisher fail-closes),
- ``force_disconnect_user`` disconnects every local SID of the user,
- F108: a ``sessions`` command (targeted revoke) notifies then cuts ONLY
  ``session_room(id)``, never a user room, under the same ACK contract.

These are pure unit tests with mocked Redis / Socket.IO — no live app needed.
"""
import ast
import asyncio
import contextlib
import json
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import redis.exceptions as redis_exc
import socketio
from types import SimpleNamespace

from app import socket_manager as sm

pytestmark = [pytest.mark.unit, pytest.mark.security]


@pytest.fixture(autouse=True)
def _cam_ro_worker_id():
    """Bất biến DUY NHẤT: không ca nào trong module NÀY được để lại
    ``socket_manager._worker_id`` khác giá trị lúc ca bắt đầu.

    ``_worker_id`` là biến MODULE toàn cục; pytest chạy đơn tiến trình nên một
    giá trị rò sẽ sống tới hết shard và băng qua mọi tệp chạy sau — trong Tier
    2c là ``test_socket_offboarding.py``.

    Module này toàn unit test mock, không ca nào có lý do chính đáng ghi vào
    biến ấy. Module offboarding thì CÓ (qua ``register_socket_worker``), vì thế
    fixture này ở phạm vi MODULE chứ KHÔNG đặt ở ``tests/security/conftest.py``
    — đặt ở đó sẽ đỏ oan trên các ca register hợp pháp.

    So với giá trị chụp NGAY TRƯỚC ca, không so với ``None`` và không so với
    một hằng: nhờ vậy nó bắt được cả biến thể gán một uuid hex trông hợp lệ, và
    vẫn đúng khi module offboarding đã chạy trước và để lại uuid thật.

    Phần sau ``yield`` chạy cả khi ca FAIL hoặc ném exception (teardown của
    fixture luôn được gọi), nên rò không thể núp sau một ca đỏ.
    """
    truoc = sm._worker_id
    yield
    assert sm._worker_id == truoc, (
        "ca này để lại _worker_id = %r (trước ca: %r) — biến process-global rò "
        "sang phần còn lại của shard" % (sm._worker_id, truoc)
    )


# --------------------------------------------------------------------------- #
# Heartbeat watchdog thread (sync function, runs off the event loop)
# --------------------------------------------------------------------------- #
def test_heartbeat_thread_uses_finite_socket_timeouts():
    """A network blackhole must not be able to hang the heartbeat past the TTL,
    so the sync Redis client MUST be created with finite socket timeouts."""
    captured = {}

    def fake_from_url(url, **kwargs):
        captured.update(kwargs)
        client = MagicMock()
        client.set.return_value = True
        return client

    stop = MagicMock()
    stop.is_set.side_effect = [False, True]  # one iteration then exit
    stop.wait.return_value = None

    with patch.object(sm._redis_sync.Redis, "from_url", side_effect=fake_from_url):
        sm._heartbeat_thread_run("w1", stop)

    assert captured.get("socket_timeout") == 2
    assert captured.get("socket_connect_timeout") == 2
    assert captured.get("retry_on_timeout") is False
    assert captured.get("decode_responses") is True


def test_heartbeat_three_failures_exits_worker():
    """3 consecutive refresh failures must call ``os._exit(1)`` (so the process
    dies and its sockets close BEFORE the 30s TTL lets it be pruned)."""
    client = MagicMock()
    client.set.side_effect = redis_exc.TimeoutError("blackhole")
    stop = MagicMock()
    stop.is_set.return_value = False
    stop.wait.return_value = None

    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as mexit:
        with pytest.raises(SystemExit):
            sm._heartbeat_thread_run("w1", stop)

    mexit.assert_called_once_with(1)
    assert client.set.call_count == sm._HB_MAX_FAILS  # exits exactly at the 3rd


def test_heartbeat_transient_failure_does_not_exit():
    """A single transient failure (then success) must NOT kill the worker."""
    client = MagicMock()
    client.set.side_effect = [redis_exc.ConnectionError("blip"), True]
    stop = MagicMock()
    stop.is_set.side_effect = [False, False, True]
    stop.wait.return_value = None

    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as mexit:
        sm._heartbeat_thread_run("w1", stop)

    mexit.assert_not_called()


# --------------------------------------------------------------------------- #
# _required_workers — prune only the provably-dead
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_required_workers_prunes_only_heartbeat_gone():
    rc = AsyncMock()
    rc.smembers.return_value = {"w_live", "w_dead"}

    async def _exists(key):
        return 1 if key.endswith("w_live") else 0

    rc.exists.side_effect = _exists
    with patch.object(sm, "redis_client", rc):
        required = await sm._required_workers()

    assert required == {"w_live"}
    # The dead worker (heartbeat gone) is handed to the prune; the live one is not. R19: the prune is the atomic
    # script (``eval``) — this case stays agnostic of HOW it removes (the race itself: ``test_r19_*``).
    xoa = [c.args for c in rc.srem.await_args_list] + [c.args for c in rc.eval.await_args_list]
    assert len(xoa) == 1 and "w_dead" in xoa[0] and "w_live" not in xoa[0], xoa


# --------------------------------------------------------------------------- #
# force_disconnect_user_strict — fail-closed + batched
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_strict_no_live_workers_raises():
    with patch.object(sm, "_required_workers", AsyncMock(return_value=set())):
        with pytest.raises(RuntimeError):
            await sm.force_disconnect_user_strict([1])


@pytest.mark.asyncio
async def test_strict_ack_timeout_raises():
    rc = AsyncMock()
    rc.smembers.return_value = set()  # nobody ever ACKs
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1"})), \
            patch.object(sm.asyncio, "sleep", AsyncMock()):
        with pytest.raises(TimeoutError):
            await sm.force_disconnect_user_strict([1], timeout=0.3)
    rc.publish.assert_awaited_once()
    rc.delete.assert_awaited()  # ack key cleaned up in finally


@pytest.mark.asyncio
async def test_strict_success_one_batched_command():
    rc = AsyncMock()
    rc.smembers.return_value = {"w1"}  # immediate ACK
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1"})):
        cmd = await sm.force_disconnect_user_strict([1, 2, 3])

    assert isinstance(cmd, str) and cmd
    rc.publish.assert_awaited_once()
    channel, raw = rc.publish.await_args.args
    assert channel == sm.FORCE_DISCONNECT_CHANNEL
    payload = json.loads(raw)
    assert payload["user_ids"] == [1, 2, 3]  # ONE command for the whole batch


@pytest.mark.asyncio
async def test_strict_waits_for_all_workers_multi():
    """Multi-worker: succeeds only when EVERY required worker ACKs."""
    rc = AsyncMock()
    rc.smembers.return_value = {"w1", "w2"}  # both ACK
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1", "w2"})):
        cmd = await sm.force_disconnect_user_strict([1])
    assert cmd


@pytest.mark.asyncio
async def test_strict_one_worker_missing_ack_fails_multi():
    """Multi-worker: a single non-ACKing worker → TimeoutError (fail-closed)."""
    rc = AsyncMock()
    rc.smembers.return_value = {"w1"}  # w2 never ACKs
    two = AsyncMock(return_value={"w1", "w2"})
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", two), \
            patch.object(sm.asyncio, "sleep", AsyncMock()):
        with pytest.raises(TimeoutError):
            await sm.force_disconnect_user_strict([1], timeout=0.3)


@pytest.mark.asyncio
async def test_strict_empty_list_is_noop():
    with patch.object(sm, "_required_workers", AsyncMock()) as req:
        out = await sm.force_disconnect_user_strict([])
    assert out == ""
    req.assert_not_awaited()  # never even looks up workers


# --------------------------------------------------------------------------- #
# Handler — no ACK on failure
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_handler_failure_does_not_ack():
    rc = AsyncMock()
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "force_disconnect_user",
                         AsyncMock(side_effect=Exception("boom"))):
        with pytest.raises(Exception):
            await sm._handle_force_disconnect(
                json.dumps({"command_id": "c1", "user_ids": [1]})
            )
    rc.sadd.assert_not_awaited()


@pytest.mark.asyncio
async def test_handler_success_acks_once():
    rc = AsyncMock()
    with patch.object(sm, "_worker_id", "w-self"), \
            patch.object(sm, "redis_client", rc), \
            patch.object(sm, "force_disconnect_user", AsyncMock(return_value=0)):
        await sm._handle_force_disconnect(
            json.dumps({"command_id": "c2", "user_ids": [1, 2]})
        )
    rc.sadd.assert_awaited_once()
    ack_key, wid = rc.sadd.await_args.args
    assert ack_key == sm._ACK_PREFIX + "c2"
    assert wid == "w-self"


@pytest.mark.asyncio
async def test_patch_object_khoi_phuc_worker_id_ca_khi_nem_exception():
    """Bất biến DUY NHẤT: ``patch.object`` khôi phục ``_worker_id`` KỂ CẢ khi
    thân khối ``with`` ném exception.

    Đây đúng là thứ một phép gán trần ``sm._worker_id = …`` KHÔNG làm được: nó
    không có ``__exit__``, nên một ca ném giữa chừng để lại giá trị nhiễm vĩnh
    viễn trong process. Khẳng định ở đây là phép chứng minh dương tính cho cơ
    chế mà fixture ``_cam_ro_worker_id`` dựa vào.
    """
    truoc = sm._worker_id
    with pytest.raises(RuntimeError, match="no-giua-chung"):
        with patch.object(sm, "_worker_id", "w-tam"):
            assert sm._worker_id == "w-tam"
            raise RuntimeError("no-giua-chung")
    assert sm._worker_id == truoc


# --------------------------------------------------------------------------- #
# force_disconnect_user — local disconnect of every SID
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_force_disconnect_user_disconnects_all_local_sids():
    fake_sio = MagicMock()
    fake_sio.manager.get_participants.return_value = [("sidA", "e1"), ("sidB", "e2")]
    fake_sio.disconnect = AsyncMock()
    with patch.object(sm, "sio", fake_sio):
        n = await sm.force_disconnect_user([7])
    assert n == 2
    assert fake_sio.disconnect.await_count == 2
    fake_sio.manager.get_participants.assert_called_with("/", "user_room_7")


# --------------------------------------------------------------------------- #
# F108 — targeted session revoke over the SAME channel (by session, not user)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_force_disconnect_sessions_tells_then_cuts_only_that_session():
    """LOCAL: the session's sockets get ``force_logout_batch`` FIRST (local emit,
    same websocket), THEN the DISCONNECT; only ``session_room(id)`` is read."""
    order = []
    fake_sio = MagicMock()
    fake_sio.manager.get_participants.return_value = [("sidA", "e1"), ("sidB", "e2")]
    fake_sio.emit = AsyncMock(side_effect=lambda *a, **k: order.append("emit"))
    fake_sio.disconnect = AsyncMock(side_effect=lambda sid: order.append(sid))
    with patch.object(sm, "sio", fake_sio):
        n = await sm.force_disconnect_sessions([[42, "cur-jti"]])

    assert order == ["emit", "sidA", "sidB"], order
    assert n == 2
    fake_sio.manager.get_participants.assert_called_once_with("/", sm.session_room(42))


@pytest.mark.asyncio
async def test_handler_session_command_cuts_sessions_never_users():
    """A ``sessions`` command runs the SESSION cut only (never the user cut) and
    ACKs once."""
    rc = AsyncMock()
    cut_sessions = AsyncMock(return_value=1)
    cut_users = AsyncMock(return_value=0)
    with patch.object(sm, "_worker_id", "w-self"), \
            patch.object(sm, "redis_client", rc), \
            patch.object(sm, "force_disconnect_sessions", cut_sessions), \
            patch.object(sm, "force_disconnect_user", cut_users):
        await sm._handle_force_disconnect(
            json.dumps({"command_id": "c3", "sessions": [[42, "cur-jti"]]})
        )
    cut_sessions.assert_awaited_once_with([[42, "cur-jti"]])
    cut_users.assert_not_awaited()
    rc.sadd.assert_awaited_once_with(sm._ACK_PREFIX + "c3", "w-self")


@pytest.mark.asyncio
async def test_handler_session_cut_failure_does_not_ack():
    """The session cut raised ⇒ no ACK (the publisher reports unconfirmed)."""
    rc = AsyncMock()
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "force_disconnect_sessions",
                         AsyncMock(side_effect=Exception("boom"))):
        with pytest.raises(Exception):
            await sm._handle_force_disconnect(
                json.dumps({"command_id": "c4", "sessions": [[42, "cur-jti"]]})
            )
    rc.sadd.assert_not_awaited()


@pytest.mark.asyncio
async def test_strict_sessions_publishes_one_session_command_no_users():
    """ONE published command naming the sessions, with NO ``user_ids`` key — so
    no worker can read it as a user-wide cut."""
    rc = AsyncMock()
    rc.smembers.return_value = {"w1"}  # immediate ACK
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1"})):
        cmd = await sm.force_disconnect_sessions_strict([(41, "j1"), (42, "j2")])

    assert cmd
    rc.publish.assert_awaited_once()
    channel, raw = rc.publish.await_args.args
    assert channel == sm.FORCE_DISCONNECT_CHANNEL
    payload = json.loads(raw)
    assert payload["sessions"] == [[41, "j1"], [42, "j2"]]
    assert "user_ids" not in payload, payload


@pytest.mark.asyncio
async def test_force_disconnect_user_notify_tells_then_cuts():
    """Revoke-ALL (``notify=True``): the user's sockets get ``force_logout_batch``
    (``revoked_jtis: []``, local emit) FIRST, then the DISCONNECTs."""
    order = []
    fake_sio = MagicMock()
    fake_sio.manager.get_participants.return_value = [("sidA", "e1"), ("sidB", "e2")]
    fake_sio.emit = AsyncMock(side_effect=lambda *a, **k: order.append("emit"))
    fake_sio.disconnect = AsyncMock(side_effect=lambda sid: order.append(sid))
    with patch.object(sm, "sio", fake_sio):
        n = await sm.force_disconnect_user([7], notify=True)

    assert order == ["emit", "sidA", "sidB"], order
    assert n == 2
    fake_sio.emit.assert_awaited_once_with(
        "force_logout_batch", {"revoked_jtis": []}, room="user_room_7", ignore_queue=True
    )


@pytest.mark.asyncio
async def test_handler_user_command_without_notify_never_notifies():
    """Offboarding's command (``user_ids``, no ``notify``) is unchanged: the user
    cut runs WITHOUT a notice — offboarding cuts before its commit and may roll
    back, so it must not tell anyone they are out."""
    rc = AsyncMock()
    cut_users = AsyncMock(return_value=0)
    with patch.object(sm, "_worker_id", "w-self"), \
            patch.object(sm, "redis_client", rc), \
            patch.object(sm, "force_disconnect_user", cut_users):
        await sm._handle_force_disconnect(
            json.dumps({"command_id": "c5", "user_ids": [7]})
        )
    cut_users.assert_awaited_once_with([7], notify=False)


@pytest.mark.asyncio
async def test_strict_user_default_command_has_no_notify():
    """``force_disconnect_user_strict`` as offboarding calls it publishes the SAME
    command as before (``user_ids`` only, no ``notify``)."""
    rc = AsyncMock()
    rc.smembers.return_value = {"w1"}  # immediate ACK
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1"})):
        await sm.force_disconnect_user_strict(7)

    payload = json.loads(rc.publish.await_args.args[1])
    assert set(payload) == {"command_id", "user_ids"}, payload


@pytest.mark.asyncio
async def test_strict_sessions_one_worker_missing_ack_raises():
    """Multi-worker: one required worker never ACKs ⇒ TimeoutError (never "done")."""
    rc = AsyncMock()
    rc.smembers.return_value = {"w1"}  # w2 never ACKs
    with patch.object(sm, "redis_client", rc), \
            patch.object(sm, "_required_workers", AsyncMock(return_value={"w1", "w2"})), \
            patch.object(sm.asyncio, "sleep", AsyncMock()):
        with pytest.raises(TimeoutError):
            await sm.force_disconnect_sessions_strict([(42, "j")], timeout=0.3)



# --------------------------------------------------------------------------- #
# E2 (owner 26-11): Redis chết ⇒ worker HẠ CẤP Socket.IO (fail-closed), KHÔNG thoát tiến trình
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _cong_ve_mac_dinh():
    """Cổng cưỡng chế là biến MODULE: mỗi ca bắt đầu và kết thúc ở trạng thái mặc định (không vòng lặp, chưa sẵn sàng,
    heartbeat KHÔNG tạm dừng) — để ca heartbeat cũ (không có vòng lặp ⇒ thoát) không phụ thuộc ca chạy trước."""
    sm._socket_gate.reset()
    yield
    sm._socket_gate.reset()


class _RedisGia:
    """Redis giả cho E2: ``song`` = Redis có trả lời không; pubsub chặn ở ``listen`` tới khi ``mat_ket_noi`` được đặt."""

    def __init__(self, song=True):
        self.song = song
        self.mat_ket_noi = asyncio.Event()
        self.thu_tu = []

    def _kiem(self, buoc):
        self.thu_tu.append(buoc)
        if not self.song:
            raise redis_exc.ConnectionError("Redis giả: không kết nối được")

    def pubsub(self):
        return _PubsubGia(self)

    async def set(self, *a, **k):
        self._kiem("set")
        return True

    async def sadd(self, *a):
        self._kiem("sadd")
        return 1


class _PubsubGia:
    def __init__(self, r):
        self.r = r

    async def subscribe(self, kenh):
        self.r._kiem("subscribe")

    async def listen(self):
        await self.r.mat_ket_noi.wait()
        raise redis_exc.ConnectionError("Redis giả: mất kết nối")
        yield  # pragma: no cover — biến hàm thành async generator

    async def unsubscribe(self, kenh):
        return None

    async def aclose(self):
        return None


async def _cho(dieu_kien, han=3.0):
    vong = asyncio.get_running_loop()
    het = vong.time() + han
    while not dieu_kien():
        assert vong.time() < het, "hết giờ chờ điều kiện"
        await asyncio.sleep(0.01)


def _sio_gia(sids=("sA", "sB")):
    fake = MagicMock()
    fake.manager.get_participants.return_value = [(sid, "e-" + sid) for sid in sids]
    fake.disconnect = AsyncMock()
    fake.emit = AsyncMock()  # R10: lượt cắt hạ cấp báo lý do (``realtime_suspended``) trước khi cắt
    return fake


async def _huy(task):
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_e2_khoi_dong_khi_redis_chet_khong_nem_va_tu_noi_lai(monkeypatch):
    """Redis không kết nối được lúc khởi động ⇒ ``start_socket_enforcement`` KHÔNG ném (trước: lifespan đổ ⇒ Gunicorn dừng
    ⇒ 502 mọi trang); cổng đóng, heartbeat tạm dừng; Redis sống lại ⇒ tự đăng ký lại và mở cổng."""
    monkeypatch.setattr(sm, "_RESUBSCRIBE_MIN_S", 0.01)
    monkeypatch.setattr(sm, "_RESUBSCRIBE_MAX_S", 0.02)
    r = _RedisGia(song=False)
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None), \
            patch.object(sm, "start_heartbeat_thread", MagicMock()) as luong_hb, \
            patch.object(sm, "load_rate_limit_script", AsyncMock()):
        task = await sm.start_socket_enforcement()
        try:
            assert not sm.socket_enforcement_ready()
            assert sm._socket_gate.heartbeat_state()[0] is True, "heartbeat phải tạm dừng khi chưa bắt tay xong"
            luong_hb.assert_called_once()
            await asyncio.sleep(0.05)
            assert not task.done() and not sm.socket_enforcement_ready()
            r.song = True
            await _cho(sm.socket_enforcement_ready)
            assert sm._socket_gate.heartbeat_state()[0] is False
        finally:
            await _huy(task)


@pytest.mark.asyncio
async def test_e2_bat_tay_subscribe_truoc_roi_moi_dang_ky_worker():
    """Bất biến cũ giữ nguyên: SUBSCRIBE xong mới ghi heartbeat + vào tập worker, rồi mới mở cổng."""
    r = _RedisGia(song=True)
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None), \
            patch.object(sm, "load_rate_limit_script", AsyncMock()):
        pubsub = await sm._handshake(first=True)
    assert pubsub is not None and sm.socket_enforcement_ready()
    assert r.thu_tu == ["subscribe", "set", "sadd"], r.thu_tu


@pytest.mark.asyncio
async def test_e2_subscriber_chet_thi_cat_moi_socket_khong_thoat_va_tu_noi_lai(monkeypatch):
    """Subscriber chết (trước: ``os._exit``) ⇒ cổng đóng, MỌI socket cục bộ bị cắt, tiến trình KHÔNG thoát; Redis sống lại
    ⇒ subscribe lại và mở cổng."""
    monkeypatch.setattr(sm, "_RESUBSCRIBE_MIN_S", 0.01)
    monkeypatch.setattr(sm, "_RESUBSCRIBE_MAX_S", 0.02)
    r = _RedisGia(song=True)
    sio_gia = _sio_gia()
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None), \
            patch.object(sm, "start_heartbeat_thread", MagicMock()), \
            patch.object(sm, "load_rate_limit_script", AsyncMock()), \
            patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        task = await sm.start_socket_enforcement()
        try:
            assert sm.socket_enforcement_ready()
            r.song = False
            r.mat_ket_noi.set()
            await _cho(sm._socket_gate.degraded_confirmed)
            assert sio_gia.disconnect.await_count == 2
            assert sm._socket_gate.heartbeat_state()[0] is True
            thoat.assert_not_called()
            r.mat_ket_noi = asyncio.Event()
            r.song = True
            await _cho(sm.socket_enforcement_ready)
            assert r.thu_tu.count("subscribe") >= 2
            thoat.assert_not_called()
        finally:
            await _huy(task)


@pytest.mark.asyncio
async def test_e2_cong_dong_thi_connect_bi_tu_choi_truoc_moi_buoc_xac_thuc():
    """Cổng đóng (subscriber không nghe) ⇒ ``connect`` từ chối NGAY, không xác thực, không đụng Redis."""
    xac_thuc = AsyncMock()
    gioi_han = AsyncMock(return_value=True)
    with patch.object(sm, "_get_user_from_token", xac_thuc), patch.object(sm, "check_rate_limit", gioi_han):
        with pytest.raises(socketio.exceptions.ConnectionRefusedError) as loi:
            await sm.connect("sid1", {"REMOTE_ADDR": "unit-test"}, {"token": "tok"})
    assert sm.SOCKET_DEGRADED_REFUSAL in repr(getattr(loi.value, "error_args", loi.value.args))
    xac_thuc.assert_not_awaited()
    gioi_han.assert_not_awaited()


@pytest.mark.asyncio
async def test_e2_cong_dong_giua_luc_connect_thi_van_tu_choi():
    """Cổng đóng TRONG lúc ``connect`` đang xác thực (lượt cắt có thể đã chạy trước khi socket vào phòng) ⇒ từ chối."""
    cong = sm.SocketEnforcementGate()
    cong.open(0.0)
    user = MagicMock(id=5, username="u", role="officer", unit_id=None)

    async def _xac_thuc(token):
        cong.close()
        return sm.SocketAuth(user=user, session_id=7)

    sio_gia = MagicMock()
    sio_gia.save_session = AsyncMock()
    sio_gia.enter_room = AsyncMock()
    with patch.object(sm, "_socket_gate", cong), patch.object(sm, "sio", sio_gia), \
            patch.object(sm, "check_rate_limit", AsyncMock(return_value=True)), \
            patch.object(sm, "_get_user_from_token", _xac_thuc):
        with pytest.raises(socketio.exceptions.ConnectionRefusedError) as loi:
            await sm.connect("sid1", {"REMOTE_ADDR": "unit-test"}, {"token": "tok"})
    assert sm.SOCKET_DEGRADED_REFUSAL in repr(getattr(loi.value, "error_args", loi.value.args))


@pytest.mark.asyncio
async def test_e2_heartbeat_mat_redis_thi_vong_lap_ha_cap_va_khong_thoat(monkeypatch):
    """Luồng heartbeat không làm mới được ⇒ xin vòng lặp hạ cấp và CHỜ xác nhận "đã cắt hết socket" ⇒ không thoát; sau đó
    tạm dừng (không gọi SET nữa) — khoá heartbeat tự hết hạn khi worker không còn socket nào."""
    monkeypatch.setattr(sm, "_WORKER_HB_REFRESH", 0.01)
    sm._socket_gate.attach(asyncio.get_running_loop())
    sm._socket_gate.open(time.monotonic())
    client = MagicMock()
    client.set.side_effect = redis_exc.TimeoutError("blackhole")
    sio_gia = _sio_gia()
    dung = threading.Event()
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        luong = asyncio.ensure_future(asyncio.to_thread(sm._heartbeat_thread_run, "w1", dung))
        try:
            await _cho(sm._socket_gate.degraded_confirmed)
            await asyncio.sleep(0.05)
        finally:
            dung.set()
            await luong
    thoat.assert_not_called()
    assert sio_gia.disconnect.await_count == 2
    assert client.set.call_count == sm._HB_MAX_FAILS, "hạ cấp xong mà heartbeat vẫn thử SET"
    assert not sm.socket_enforcement_ready()


def test_e2_heartbeat_vong_lap_khong_xac_nhan_kip_thi_van_thoat(monkeypatch):
    """Vòng lặp kẹt (không chạy yêu cầu hạ cấp) ⇒ hết hạn ``last_ok + TTL - biên`` ⇒ ``os._exit(1)`` như trước E2: không
    chứng minh được socket đã cắt thì không giữ tiến trình."""
    monkeypatch.setattr(sm, "_WORKER_HB_TTL", 1.0)
    monkeypatch.setattr(sm, "_HB_DEGRADE_MARGIN", 0.7)
    vong_ket = asyncio.new_event_loop()  # KHÔNG chạy ⇒ yêu cầu hạ cấp không bao giờ được xử lý
    try:
        sm._socket_gate.attach(vong_ket)
        sm._socket_gate.open(time.monotonic())
        client = MagicMock()
        client.set.side_effect = redis_exc.TimeoutError("blackhole")
        dung = MagicMock()
        dung.is_set.return_value = False
        dung.wait.return_value = None
        with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
                patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
            with pytest.raises(SystemExit):
                sm._heartbeat_thread_run("w1", dung)
        thoat.assert_called_once_with(1)
    finally:
        vong_ket.close()


@pytest.mark.asyncio
async def test_e2_cat_socket_qua_han_thi_thoat_tien_trinh(monkeypatch):
    """Lượt cắt mọi socket quá ``_DEGRADE_CUT_BUDGET`` ⇒ ``os._exit(1)``; cổng vẫn đóng và KHÔNG được xác nhận."""
    monkeypatch.setattr(sm, "_DEGRADE_CUT_BUDGET", 0.05)

    async def _treo(sid, **_kw):  # S-SD: lượt cắt truyền ignore_queue=True — treo vì THỜI GIAN, không vì TypeError
        await asyncio.sleep(10)

    sio_gia = _sio_gia(("sA",))
    sio_gia.disconnect = AsyncMock(side_effect=_treo)
    with patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        await sm.enter_degraded_mode("thu")
    thoat.assert_called_once_with(1)
    assert not sm.socket_enforcement_ready()
    assert not sm._socket_gate.degraded_confirmed()


def test_e2_lifespan_noi_vao_start_socket_enforcement():
    """Dây nối (CLAUDE.md §10): ``lifespan`` gọi ``start_socket_enforcement`` và KHÔNG còn tự SUBSCRIBE / đăng ký / tiêu thụ
    (đường cũ ném khi Redis chết ⇒ "Application startup failed")."""
    cay = ast.parse((Path(sm.__file__).parent / "main.py").read_text(encoding="utf-8"))
    ham = [n for n in ast.walk(cay) if isinstance(n, ast.AsyncFunctionDef) and n.name == "lifespan"]
    assert ham, "main.py phải có hàm lifespan"
    goi = {
        (n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", None))
        for n in ast.walk(ham[0])
        if isinstance(n, ast.Call)
    }
    assert "start_socket_enforcement" in goi
    assert not goi & {"subscribe_force_disconnect", "register_socket_worker", "consume_force_disconnect"}, goi


# --------------------------------------------------------------------------- #
# R10 (owner 26-11): lượt cắt HẠ CẤP (Redis mất) báo ``realtime_suspended`` trước khi cắt; lượt cắt THU HỒI thì không
# --------------------------------------------------------------------------- #
#: Hợp đồng CỐ ĐỊNH với giao diện (gói C) — gõ TAY.
SU_KIEN_TAM_NGUNG = "realtime_suspended"
THAN_TAM_NGUNG = {"reason": "redis_unavailable"}


def _sio_ghi_thu_tu(sids=("sA", "sB", "sC")):
    """``sio`` giả ghi THỨ TỰ mọi lời gọi emit / disconnect vào ``nhat_ky``."""
    nhat_ky = []
    fake = MagicMock()
    fake.manager.get_participants.return_value = [(sid, "e-" + sid) for sid in sids]

    async def _emit(event, data=None, **kw):
        nhat_ky.append(("emit", kw.get("to") or kw.get("room"), event, data, kw.get("ignore_queue")))

    async def _disconnect(sid, *a, **kw):
        nhat_ky.append(("disconnect", sid))

    fake.emit = AsyncMock(side_effect=_emit)
    fake.disconnect = AsyncMock(side_effect=_disconnect)
    return fake, nhat_ky


@pytest.mark.asyncio
async def test_r10_ha_cap_bao_realtime_suspended_cho_moi_socket_truoc_khi_cat():
    """Đường hạ cấp: MỖI socket cục bộ nhận ``realtime_suspended`` ``{"reason": "redis_unavailable"}`` (phát CỤC BỘ, không qua
    Redis) TRƯỚC lệnh cắt của chính nó; mọi socket vẫn bị cắt; cổng được xác nhận."""
    sio_gia, nhat_ky = _sio_ghi_thu_tu()
    with patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        await sm.enter_degraded_mode("thu_r10")
    thoat.assert_not_called()
    assert sm._socket_gate.degraded_confirmed()
    for sid in ("sA", "sB", "sC"):
        bao = ("emit", sid, SU_KIEN_TAM_NGUNG, THAN_TAM_NGUNG, True)
        assert bao in nhat_ky, nhat_ky
        assert nhat_ky.index(bao) < nhat_ky.index(("disconnect", sid)), nhat_ky
    assert [x for x in nhat_ky if x[0] == "disconnect"] == [("disconnect", s) for s in ("sA", "sB", "sC")]


@pytest.mark.asyncio
async def test_r10_cac_luot_cat_thu_hoi_khong_bao_realtime_suspended():
    """Cắt vì THU HỒI (thu hồi phiên, cho nghỉ việc / thu hồi tất cả, buộc đổi mật khẩu, watchdog đổi mật khẩu) KHÔNG gửi
    ``realtime_suspended`` — trình duyệt bị thu hồi không được hiểu nhầm là gián đoạn tạm."""
    sio_gia, nhat_ky = _sio_ghi_thu_tu(("sA",))
    with patch.object(sm, "sio", sio_gia):
        await sm.force_disconnect_user([7])
        await sm.force_disconnect_user([7], notify=True)
        await sm.force_disconnect_sessions([(42, "jti-x")])
        await sm.cut_password_change_sockets([7])
        await sm._cut_every_local_socket()  # watchdog đổi mật khẩu (fail-closed, không lý do)
    assert [x for x in nhat_ky if x[0] == "disconnect"], "phép đo rỗng: không lượt cắt nào chạy"
    assert not [x for x in nhat_ky if x[0] == "emit" and x[2] == SU_KIEN_TAM_NGUNG], nhat_ky


@pytest.mark.asyncio
@pytest.mark.parametrize("kieu", ["nem_loi", "treo"])
async def test_r10_bao_hong_hoac_treo_van_cat_moi_socket_trong_ngan_sach(monkeypatch, kieu):
    """Lời báo ném lỗi hoặc TREO ⇒ vẫn cắt MỌI socket, trong ngân sách: không ``os._exit``, cổng được xác nhận."""
    monkeypatch.setattr(sm, "_SUSPEND_NOTICE_BUDGET", 0.05)
    monkeypatch.setattr(sm, "_DEGRADE_CUT_BUDGET", 1.0)
    sio_gia, nhat_ky = _sio_ghi_thu_tu(("sA", "sB"))

    async def _bao_hong(event, data=None, **kw):
        if kw.get("to") == "sA":
            if kieu == "nem_loi":
                raise RuntimeError("client chết")
            await asyncio.sleep(30)
        nhat_ky.append(("emit", kw.get("to"), event, data, kw.get("ignore_queue")))

    sio_gia.emit = AsyncMock(side_effect=_bao_hong)
    with patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        await asyncio.wait_for(sm.enter_degraded_mode("thu_r10_hong"), timeout=2.0)
    thoat.assert_not_called()
    assert sm._socket_gate.degraded_confirmed()
    assert [x for x in nhat_ky if x[0] == "disconnect"] == [("disconnect", "sA"), ("disconnect", "sB")], nhat_ky
    assert nhat_ky.index(("emit", "sB", SU_KIEN_TAM_NGUNG, THAN_TAM_NGUNG, True)) < nhat_ky.index(("disconnect", "sB"))


# --------------------------------------------------------------------------- #
# Round 6 — ba ca bịt lỗ do kiểm ngược 27-11 chỉ ra (be-g1 / be-g2 / be-g5 dự đoán XANH)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_g1_cong_dong_roi_mo_lai_giua_handshake_van_tu_choi():
    """Cổng ĐÓNG rồi MỞ LẠI (thế hệ mới) trong lúc ``connect`` đang xác thực ⇒ vẫn từ chối: lượt hạ cấp + nối lại xảy ra giữa
    chừng nên lệnh thu hồi phát trong khoảng ấy có thể đã lỡ socket này. Cuối ``connect`` phải so THẾ HỆ, không chỉ "đang mở"."""
    cong = sm.SocketEnforcementGate()
    cong.open(0.0)
    user = MagicMock(id=5, username="u", role="officer", unit_id=None)

    async def _xac_thuc(token):
        cong.close()
        cong.open(1.0)  # đã nối lại: cổng MỞ nhưng thế hệ khác lúc bắt đầu handshake
        return sm.SocketAuth(user=user, session_id=7)

    sio_gia = MagicMock()
    sio_gia.save_session = AsyncMock()
    sio_gia.enter_room = AsyncMock()
    with patch.object(sm, "_socket_gate", cong), patch.object(sm, "sio", sio_gia), \
            patch.object(sm, "check_rate_limit", AsyncMock(return_value=True)), \
            patch.object(sm, "_get_user_from_token", _xac_thuc):
        with pytest.raises(socketio.exceptions.ConnectionRefusedError) as loi:
            await sm.connect("sid1", {"REMOTE_ADDR": "unit-test"}, {"token": "tok"})
    assert sm.SOCKET_DEGRADED_REFUSAL in repr(getattr(loi.value, "error_args", loi.value.args))


@pytest.mark.asyncio
async def test_g2_cong_da_dong_trong_luc_cat_socket_ha_cap():
    """Trong lúc lượt hạ cấp CẮT từng socket (bên trong ``sio.disconnect``), cổng ĐÃ đóng — connect mới bị từ chối ngay từ đầu
    lượt cắt, không phải sau khi cắt xong (đóng sau ⇒ một socket nối vào giữa lượt cắt sống sót)."""
    sm._socket_gate.open(time.monotonic())
    trang_thai_luc_cat = []
    sio_gia = _sio_gia(("sA", "sB"))

    async def _cat(sid, *a, **kw):
        trang_thai_luc_cat.append(sm.socket_enforcement_ready())

    sio_gia.disconnect = AsyncMock(side_effect=_cat)
    with patch.object(sm, "sio", sio_gia), patch.object(sm.os, "_exit") as thoat:
        await sm.enter_degraded_mode("thu_g2")
    thoat.assert_not_called()
    assert trang_thai_luc_cat == [False, False], trang_thai_luc_cat


def test_g5_heartbeat_khong_quyet_tren_last_ok_cua_epoch_cu():
    """Một lần SET hỏng KÉO DÀI đúng lúc vòng lặp hạ cấp rồi nối lại (epoch mới, ``resume_at`` mới) — tính theo ``last_ok`` cũ thì
    đã quá ``_HB_DEGRADE_AFTER``. Không được ra quyết định nào trên ``last_ok`` cũ: không xin hạ cấp, không ``os._exit``; vòng sau
    đọc epoch mới và làm mới bình thường."""
    dong_ho = [1000.0]
    sm._socket_gate.open(dong_ho[0])
    client = MagicMock()

    def _set(*a, **k):
        if client.set.call_count == 1:
            # Trong lúc lệnh SET đầu đang treo: lượt hạ cấp + nối lại chạy xong (epoch mới), thời gian trôi 20 s.
            sm._socket_gate.close()
            dong_ho[0] += 20.0
            sm._socket_gate.open(dong_ho[0])
            raise redis_exc.TimeoutError("blackhole")
        return True

    client.set.side_effect = _set
    dung = MagicMock()
    dung.is_set.side_effect = [False, False, True]
    dung.wait.return_value = None
    with patch.object(sm, "time", SimpleNamespace(monotonic=lambda: dong_ho[0])), \
            patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm, "_request_degrade_from_thread", MagicMock(return_value=True)) as xin_ha_cap, \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", dung)
    xin_ha_cap.assert_not_called()
    thoat.assert_not_called()
    assert client.set.call_count == 2  # vòng sau làm mới theo epoch mới


# --------------------------------------------------------------------------- #
# R19 (Codex T1) — prune nguyên tử + heartbeat tự ghi lại tên vào tập ACK
# --------------------------------------------------------------------------- #
def _redis_that_gia():
    """FakeRedis RIÊNG (máy chủ riêng, có Lua qua ``lupa``) — chạy ĐÚNG lệnh ``EVAL`` của prune."""
    import fakeredis
    import fakeredis.aioredis

    return fakeredis.aioredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.mark.asyncio
async def test_r19_prune_khong_xoa_worker_vua_dang_ky_lai_sau_lan_doc():
    """Xen kẽ ĐÚNG ca Codex T1: publisher đọc heartbeat của W VẮNG → W đăng ký lại (SET heartbeat → SADD) → publisher prune ⇒
    W VẪN trong tập ACK (prune kiểm lại heartbeat nguyên tử lúc xoá). W không bắt buộc ACK cho lệnh NÀY (vắng ở ảnh chụp)."""
    r = _redis_that_gia()
    w = "w_song_lai"
    await r.sadd(sm._WORKERS_SET, w)  # trong tập, heartbeat đã hết hạn
    goc = r.exists

    async def _exists_roi_w_dang_ky_lai(key):
        kq = await goc(key)
        if key == sm._WORKER_HB_PREFIX + w and not kq:
            await r.set(sm._WORKER_HB_PREFIX + w, "1", ex=sm._WORKER_HB_TTL)
            await r.sadd(sm._WORKERS_SET, w)
        return kq

    r.exists = _exists_roi_w_dang_ky_lai
    with patch.object(sm, "redis_client", r):
        required = await sm._required_workers()
    assert w not in required
    assert await r.sismember(sm._WORKERS_SET, w), "worker vừa đăng ký lại bị prune theo lần đọc cũ"


@pytest.mark.asyncio
async def test_r19_prune_van_xoa_worker_that_su_vang_heartbeat():
    """Đối chứng: worker heartbeat VẮNG cả lúc đọc lẫn lúc xoá ⇒ bị xoá; worker heartbeat còn ⇒ giữ, bắt buộc ACK."""
    r = _redis_that_gia()
    await r.sadd(sm._WORKERS_SET, "w_chet", "w_song")
    await r.set(sm._WORKER_HB_PREFIX + "w_song", "1", ex=sm._WORKER_HB_TTL)
    with patch.object(sm, "redis_client", r):
        required = await sm._required_workers()
    assert required == {"w_song"}
    assert await r.smembers(sm._WORKERS_SET) == {"w_song"}


def test_r19_heartbeat_moi_lan_lam_moi_ghi_lai_ten_vao_tap_ack():
    """Lớp tự lành: MỖI lần làm mới heartbeat ghi heartbeat TRƯỚC rồi SADD tên worker vào tập ACK."""
    client = MagicMock()
    client.set.return_value = True
    dung = MagicMock()
    dung.is_set.side_effect = [False, True]
    dung.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client):
        sm._heartbeat_thread_run("w1", dung)
    goi = [c for c in client.method_calls if c[0] in ("set", "sadd")]
    assert [c[0] for c in goi] == ["set", "sadd"], client.method_calls
    assert goi[1].args == (sm._WORKERS_SET, "w1")


# --------------------------------------------------------------------------- #
# R22 (Codex T2) — lỗi lập trình KHÔNG bị coi là "mất Redis"
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_t2_bat_tay_loi_lap_trinh_thi_no_ra_khong_tra_none():
    """``_handshake``: SUBSCRIBE ném ``TypeError`` (lỗi mã, không phải mất Redis) ⇒ nổi lên (supervisor chết ⇒ thoát tiến trình),
    KHÔNG trả ``None`` để vòng nối lại lặp quanh lỗi."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock(side_effect=TypeError("lỗi lập trình giả"))
    r.pubsub.return_value = pubsub
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None):
        with pytest.raises(TypeError):
            await sm._handshake(first=False)
    assert not sm.socket_enforcement_ready()


@pytest.mark.asyncio
async def test_t2_bat_tay_mat_redis_van_tra_none_de_noi_lai():
    """Đối chứng: SUBSCRIBE ném ``ConnectionError`` của Redis ⇒ ``None`` (ở chế độ hạ cấp, thử lại sau)."""
    r = _RedisGia(song=False)
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None):
        assert await sm._handshake(first=False) is None


@pytest.mark.asyncio
async def test_t2_consumer_loi_lap_trinh_thi_no_ra_khong_ha_cap():
    """``_consume_until_lost``: consumer chết vì ``AttributeError`` ⇒ nổi lên (không đổi thành lý do hạ cấp / nối lại)."""

    async def _consumer_hong(pubsub):
        raise AttributeError("lỗi lập trình giả")

    with patch.object(sm, "consume_force_disconnect", _consumer_hong):
        with pytest.raises(AttributeError):
            await sm._consume_until_lost(MagicMock())


# --------------------------------------------------------------------------- #
# R32 / W1 (Codex 27-11) — chốt lại cổng NGAY TRƯỚC SADD
# --------------------------------------------------------------------------- #
def _dung_sau(n):
    dung = MagicMock()
    dung.is_set.side_effect = [False] * n + [True]
    dung.wait.return_value = None
    return dung


def test_w1_cong_dong_trong_luc_set_thi_khong_ghi_lai_ten_vao_tap_ack():
    """Luồng đọc "chưa tạm dừng" ở đầu vòng; trong lúc lệnh SET đang chạy, vòng lặp hạ cấp ĐÓNG cổng (worker không còn socket). Lệnh
    SADD sau đó KHÔNG được chạy — chạy thì worker đang hạ cấp lại thành "bắt buộc ACK" thêm một TTL."""
    client = MagicMock()

    def _set(*a, **k):
        sm._socket_gate.close()  # hạ cấp chen giữa lần đọc trạng thái và SADD
        return True

    client.set.side_effect = _set
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", _dung_sau(1))
    thoat.assert_not_called()
    assert client.set.call_count == 1, "phép đo rỗng: lệnh SET phải đã chạy"
    client.sadd.assert_not_called()


def test_w1_epoch_moi_trong_luc_set_thi_bo_sadd_luot_ay_roi_lam_moi_binh_thuong():
    """Đối chứng nửa "epoch": cổng đóng rồi MỞ LẠI (nối lại xong) trong lúc SET ⇒ lượt ấy bỏ SADD (đầu vòng đồng bộ epoch mới
    trước); lượt sau SET → SADD như thường (lớp tự lành R19 không mất)."""
    client = MagicMock()

    def _set(*a, **k):
        if client.set.call_count == 1:
            sm._socket_gate.close()
            sm._socket_gate.open(time.monotonic())
        return True

    client.set.side_effect = _set
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client):
        sm._heartbeat_thread_run("w1", _dung_sau(2))
    assert client.set.call_count == 2
    assert client.sadd.call_count == 1 and client.sadd.call_args.args == (sm._WORKERS_SET, "w1")


# --------------------------------------------------------------------------- #
# R32 / W2 (Codex 27-11) — chỉ lỗi Redis là "mất Redis"; lỗi khác ⇒ tiến trình thoát (fail-closed)
# --------------------------------------------------------------------------- #
def test_w2_heartbeat_loi_lap_trinh_thi_thoat_tien_trinh_ngay():
    """Lệnh SET ném ``TypeError`` (lỗi mã, không phải Redis) ⇒ ``os._exit(1)`` NGAY ở lần đầu — không đếm như một lần làm mới hỏng
    (đếm thì luồng chết lặng / bị coi là mất nhịp, khoá heartbeat hết hạn trong khi socket còn sống)."""
    client = MagicMock()
    client.set.side_effect = TypeError("lỗi lập trình giả")
    dung = MagicMock()
    dung.is_set.return_value = False
    dung.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        with pytest.raises(SystemExit):
            sm._heartbeat_thread_run("w1", dung)
    thoat.assert_called_once_with(1)
    assert client.set.call_count == 1, client.set.call_count


def test_w2_heartbeat_connectionerror_builtin_khong_phai_loi_redis():
    """``ConnectionResetError`` THUẦN (builtin, không phải ``redis.exceptions``) không chứng minh nguồn là Redis ⇒ thoát ngay."""
    client = MagicMock()
    client.set.side_effect = ConnectionResetError("không phải redis-py")
    dung = MagicMock()
    dung.is_set.return_value = False
    dung.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        with pytest.raises(SystemExit):
            sm._heartbeat_thread_run("w1", dung)
    thoat.assert_called_once_with(1)
    assert client.set.call_count == 1


class _PubsubMotLenh:
    """Pubsub giả: ``listen`` trả các thông điệp cho sẵn rồi kết thúc."""

    def __init__(self, *du_lieu):
        self.du_lieu = du_lieu
        self.unsubscribe = AsyncMock()
        self.aclose = AsyncMock()

    async def listen(self):
        yield {"type": "subscribe", "data": 1}
        for d in self.du_lieu:
            yield {"type": "message", "data": d}


@pytest.mark.asyncio
async def test_w2_lenh_ngat_loi_khong_phai_redis_thi_consumer_no_ra():
    """Handler từng lệnh ném lỗi KHÔNG phải Redis (``TypeError``) ⇒ consumer kết thúc bằng CHÍNH lỗi ấy (``_consume_until_lost``
    đẩy lên, supervisor chết, lifespan thoát worker) — không nuốt rồi bỏ ACK như lỗi Redis; lệnh sau KHÔNG được xử lý."""
    xu_ly = AsyncMock(side_effect=[TypeError("lỗi lập trình giả"), None])
    with patch.object(sm, "_handle_force_disconnect", xu_ly):
        with pytest.raises(TypeError):
            await sm.consume_force_disconnect(_PubsubMotLenh("lenh-1", "lenh-2"))
    assert xu_ly.await_count == 1


@pytest.mark.asyncio
async def test_w2_lenh_ngat_mat_redis_thi_bo_ack_va_tiep_tuc():
    """Đối chứng: handler mất Redis (``redis.exceptions.ConnectionError``) ⇒ không ACK lệnh ấy, consumer xử lý tiếp lệnh sau."""
    xu_ly = AsyncMock(side_effect=[redis_exc.ConnectionError("Redis giả: mất kết nối"), None])
    with patch.object(sm, "_handle_force_disconnect", xu_ly):
        await sm.consume_force_disconnect(_PubsubMotLenh("lenh-1", "lenh-2"))
    assert xu_ly.await_count == 2


@pytest.mark.asyncio
async def test_w2_bat_tay_connectionerror_builtin_thi_no_ra():
    """``_handshake``: SUBSCRIBE ném ``ConnectionResetError`` builtin ⇒ nổi lên (không còn được coi là mất Redis)."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock(side_effect=ConnectionResetError("không phải redis-py"))
    r.pubsub.return_value = pubsub
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None):
        with pytest.raises(ConnectionResetError):
            await sm._handshake(first=False)
    assert not sm.socket_enforcement_ready()


@pytest.mark.asyncio
async def test_w2_bat_tay_redis_khong_tra_loi_kip_thi_tra_none(monkeypatch):
    """Đối chứng: SUBSCRIBE treo quá ``_RESUBSCRIBE_TIMEOUT`` ⇒ ``_within`` ném ``RedisCallTimeout`` (thuộc tập mất Redis) ⇒ ``None``
    (ở chế độ hạ cấp, thử lại sau)."""
    monkeypatch.setattr(sm, "_RESUBSCRIBE_TIMEOUT", 0.05)

    async def _treo(*a, **k):
        await asyncio.sleep(10)

    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = _treo
    r.pubsub.return_value = pubsub
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None):
        assert await sm._handshake(first=False) is None
    assert not sm.socket_enforcement_ready()
    assert issubclass(sm.RedisCallTimeout, TimeoutError)
    assert TimeoutError not in sm._REDIS_LOSS_EXCEPTIONS and ConnectionError not in sm._REDIS_LOSS_EXCEPTIONS



# --------------------------------------------------------------------------- #
# R40 / Y2 (owner 28-11, Codex rà lại lần 2) — Redis HẾT BỘ NHỚ / CHỈ ĐỌC là "mất Redis", không phải lỗi lập trình
# --------------------------------------------------------------------------- #
#: Hai lớp con của ``ResponseError`` (redis-py 6.4.0) mà Redis trả khi TỪ CHỐI ghi vì vận hành (``-OOM`` / ``-READONLY``).
_REDIS_TU_CHOI_GHI = [
    pytest.param(redis_exc.OutOfMemoryError, id="oom"),
    pytest.param(redis_exc.ReadOnlyError, id="readonly"),
]


@pytest.mark.parametrize("loi", _REDIS_TU_CHOI_GHI)
def test_y2_heartbeat_redis_tu_choi_ghi_la_mot_lan_lam_moi_hong_khong_thoat(loi):
    """SET nhịp tim bị Redis từ chối (hết bộ nhớ / chỉ đọc) một lần rồi được ⇒ đếm như một lần làm mới hỏng, KHÔNG thoát tiến
    trình (trước: rơi vào nhánh "lỗi lập trình" ⇒ ``os._exit(1)`` ngay; Redis đầy ⇒ Gunicorn khởi động lại vòng quanh)."""
    client = MagicMock()
    client.set.side_effect = [loi("Redis giả từ chối ghi"), True]
    stop = MagicMock()
    stop.is_set.side_effect = [False, False, True]
    stop.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", stop)
    thoat.assert_not_called()
    assert client.set.call_count == 2


@pytest.mark.parametrize("loi", _REDIS_TU_CHOI_GHI)
def test_y2_heartbeat_redis_tu_choi_ghi_lien_tiep_thi_di_duong_mat_redis(loi):
    """Từ chối LIÊN TIẾP ``_HB_MAX_FAILS`` lần ⇒ đi ĐÚNG đường mất Redis (``_heartbeat_degrade_or_exit`` — hạ cấp, cắt socket) ở
    lần thứ ``_HB_MAX_FAILS``, không thoát ở lần đầu."""
    client = MagicMock()
    client.set.side_effect = loi("Redis giả từ chối ghi")
    stop = MagicMock()
    stop.is_set.side_effect = [False] * sm._HB_MAX_FAILS + [True]
    stop.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm, "_heartbeat_degrade_or_exit") as ha_cap, \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", stop)
    thoat.assert_not_called()
    ha_cap.assert_called_once()
    assert ha_cap.call_args.args[2] == "heartbeat_unrecoverable"
    assert client.set.call_count == sm._HB_MAX_FAILS


def test_y2_heartbeat_responseerror_khac_van_la_loi_lap_trinh():
    """Đối chứng: KHÔNG nới cả họ ``ResponseError`` — lệnh sai (``ResponseError`` thường) / ``NoScriptError`` vẫn ⇒ thoát ngay."""
    for loi in (redis_exc.ResponseError("ERR lệnh sai giả"), redis_exc.NoScriptError("NOSCRIPT giả")):
        client = MagicMock()
        client.set.side_effect = loi
        dung = MagicMock()
        dung.is_set.return_value = False
        dung.wait.return_value = None
        with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
                patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
            with pytest.raises(SystemExit):
                sm._heartbeat_thread_run("w1", dung)
        thoat.assert_called_once_with(1)
        assert client.set.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("loi", _REDIS_TU_CHOI_GHI)
async def test_y2_lenh_ngat_redis_tu_choi_ghi_thi_bo_ack_va_tiep_tuc(loi):
    """Handler từng lệnh: ghi ACK bị Redis từ chối (hết bộ nhớ / chỉ đọc) ⇒ như mất Redis — không ACK lệnh ấy (người phát hết giờ ⇒
    fail-closed), consumer xử lý tiếp lệnh sau (trước: nổi lên ⇒ supervisor chết ⇒ worker thoát)."""
    xu_ly = AsyncMock(side_effect=[loi("Redis giả từ chối ghi"), None])
    with patch.object(sm, "_handle_force_disconnect", xu_ly):
        await sm.consume_force_disconnect(_PubsubMotLenh("lenh-1", "lenh-2"))
    assert xu_ly.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("loi", _REDIS_TU_CHOI_GHI)
async def test_y2_bat_tay_redis_tu_choi_ghi_thi_tra_none(loi):
    """``_handshake``: đăng ký worker / SUBSCRIBE bị Redis từ chối ⇒ ``None`` (ở chế độ hạ cấp, thử lại sau) — không nổi lên."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock(side_effect=loi("Redis giả từ chối ghi"))
    r.pubsub.return_value = pubsub
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", None):
        assert await sm._handshake(first=False) is None
    assert not sm.socket_enforcement_ready()


@pytest.mark.asyncio
@pytest.mark.parametrize("loi", _REDIS_TU_CHOI_GHI)
async def test_y2_consumer_ket_thuc_vi_redis_tu_choi_ghi_thi_ha_cap_khong_no_ra(loi):
    """``_consume_until_lost``: consumer kết thúc bằng lỗi Redis từ chối ghi ⇒ trả lý do (supervisor hạ cấp rồi nối lại), KHÔNG
    ném lại như lỗi lập trình."""

    async def _consumer_tu_choi(_pubsub):
        raise loi("Redis giả từ chối ghi")

    with patch.object(sm, "consume_force_disconnect", _consumer_tu_choi):
        ly_do = await sm._consume_until_lost(MagicMock())
    assert ly_do == "subscriber_ended:" + loi.__name__


def test_y2_tap_mat_redis_dung_hai_lop_tu_choi_ghi_khong_ca_ho():
    """Tập "mất Redis" có ĐÚNG hai lớp con này, KHÔNG có ``ResponseError`` gốc (nới cả họ = lệnh sai cũng bị coi là mất Redis)."""
    assert redis_exc.OutOfMemoryError in sm._REDIS_LOSS_EXCEPTIONS
    assert redis_exc.ReadOnlyError in sm._REDIS_LOSS_EXCEPTIONS
    assert redis_exc.ResponseError not in sm._REDIS_LOSS_EXCEPTIONS
    assert not any(issubclass(redis_exc.ResponseError, c) for c in sm._REDIS_LOSS_EXCEPTIONS)


# --------------------------------------------------------------------------- #
# R51 (Codex lần 3 mục Y2', owner 29-11) — Redis MISCONF (lưu đĩa lỗi ⇒ từ chối ghi) là "mất Redis", đúng như OOM / READONLY
# --------------------------------------------------------------------------- #
#: Hai dòng lỗi MISCONF THẬT của Redis (RDB: ``stop-writes-on-bgsave-error yes``; AOF: ghi tệp lỗi). redis-py 6.4.0 KHÔNG có lớp
#: riêng cho mã này.
_MISCONF_RDB = (
    "MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk. "
    "Commands that may modify the data set are disabled, because this instance is configured to report errors "
    "during writes if RDB snapshotting fails (stop-writes-on-bgsave-error option). "
    "Please check the Redis logs for details about the RDB error."
)
_MISCONF_AOF = "MISCONF Errors writing to the AOF file: No space left on device"
_DONG_MISCONF = [
    pytest.param(_MISCONF_RDB, id="rdb"),
    pytest.param(_MISCONF_AOF, id="aof"),
]
#: Các ``ResponseError`` KHÔNG phải mã MISCONF ở đầu dòng: chữ MISCONF chỉ được trích ở GIỮA câu; một mã KHÁC chung tiền tố
#: (``MISCONFX``); viết thường; và một mã khác hẳn (``WRONGTYPE``). Cả bốn là lỗi lập trình / lệnh sai ⇒ phải nổi lên.
_DONG_KHONG_PHAI_MISCONF = [
    pytest.param("ERR unexpected reply: the word MISCONF is only quoted mid-sentence", id="giua_cau"),
    pytest.param("MISCONFX a different code that merely shares the prefix", id="ma_khac_chung_tien_to"),
    pytest.param("misconf written in lower case", id="chu_thuong"),
    pytest.param("WRONGTYPE Operation against a key holding the wrong kind of value", id="wrongtype"),
]


def _doc_loi_redis(dong_tra_ve: str):
    """Dựng ngoại lệ bằng CHÍNH bộ đọc lỗi của redis-py (``parse_error`` của parser mặc định) từ dòng máy chủ trả về — KHÔNG tự
    ``ResponseError("MISCONF …")``: redis-py đổi cách đọc (thêm lớp riêng, bỏ mã ở đầu thông điệp…) thì các ca R51 đỏ."""
    from redis.connection import DefaultParser

    return DefaultParser.parse_error(dong_tra_ve)


@pytest.mark.parametrize("dong", _DONG_MISCONF)
def test_r51_tien_de_redis_py_doc_misconf_thanh_responseerror_tron_giu_nguyen_ma_o_dau(dong):
    """Tiền đề của luật R51: redis-py 6.4.0 đọc dòng MISCONF thành ``ResponseError`` TRƠN (không lớp con) và GIỮ NGUYÊN dòng — mã
    ``MISCONF`` còn ở đầu thông điệp (khác OOM / READONLY: lớp riêng, mã bị cắt). Đổi ⇒ đỏ ở đây trước, rồi mới tới các ca sau."""
    loi = _doc_loi_redis(dong)
    assert type(loi) is redis_exc.ResponseError
    assert loi.args == (dong,)


@pytest.mark.parametrize("dong", _DONG_MISCONF)
def test_r51_heartbeat_misconf_mot_lan_lam_moi_hong_khong_thoat(dong):
    """SET nhịp tim bị Redis từ chối vì lưu đĩa lỗi (MISCONF) một lần rồi được ⇒ đếm như MỘT lần làm mới hỏng, KHÔNG thoát tiến
    trình (trước R51: ``ResponseError`` trơn ⇒ nhánh "lỗi lập trình" ⇒ ``os._exit(1)`` ngay ⇒ Gunicorn khởi động lại vòng quanh)."""
    client = MagicMock()
    client.set.side_effect = [_doc_loi_redis(dong), True]
    stop = MagicMock()
    stop.is_set.side_effect = [False, False, True]
    stop.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", stop)
    thoat.assert_not_called()
    assert client.set.call_count == 2


def test_r51_heartbeat_misconf_lien_tiep_thi_ha_cap_khong_thoat():
    """MISCONF LIÊN TIẾP ``_HB_MAX_FAILS`` lần ⇒ đi ĐÚNG đường mất Redis (``_heartbeat_degrade_or_exit`` — hạ cấp, cắt socket cục
    bộ) ở lần thứ ``_HB_MAX_FAILS``; tiến trình KHÔNG thoát ở lần nào."""
    client = MagicMock()
    client.set.side_effect = _doc_loi_redis(_MISCONF_RDB)
    stop = MagicMock()
    stop.is_set.side_effect = [False] * sm._HB_MAX_FAILS + [True]
    stop.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm, "_heartbeat_degrade_or_exit") as ha_cap, \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        sm._heartbeat_thread_run("w1", stop)
    thoat.assert_not_called()
    ha_cap.assert_called_once()
    assert ha_cap.call_args.args[2] == "heartbeat_unrecoverable"
    assert client.set.call_count == sm._HB_MAX_FAILS


@pytest.mark.parametrize("dong", _DONG_KHONG_PHAI_MISCONF)
def test_r51_heartbeat_responseerror_khong_phai_ma_misconf_o_dau_van_la_loi_lap_trinh(dong):
    """Đối chứng (không nới quá): ``ResponseError`` mà mã MISCONF KHÔNG đứng đầu dòng (chữ ấy chỉ được trích ở giữa câu / một mã
    khác chung tiền tố / viết thường / mã khác hẳn) vẫn ⇒ nhịp tim thoát ngay (``os._exit(1)``), không đếm như lần làm mới hỏng."""
    client = MagicMock()
    client.set.side_effect = _doc_loi_redis(dong)
    dung = MagicMock()
    dung.is_set.return_value = False
    dung.wait.return_value = None
    with patch.object(sm._redis_sync.Redis, "from_url", return_value=client), \
            patch.object(sm.os, "_exit", side_effect=SystemExit) as thoat:
        with pytest.raises(SystemExit):
            sm._heartbeat_thread_run("w1", dung)
    thoat.assert_called_once_with(1)
    assert client.set.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_MISCONF)
async def test_r51_lenh_ngat_ghi_ack_bi_misconf_thi_khong_ack_va_tiep_tuc(dong):
    """Handler THẬT từng lệnh: ghi ACK của lệnh 1 bị Redis từ chối vì MISCONF ⇒ lệnh 1 KHÔNG được ACK (``expire`` không chạy ⇒ người
    phát hết giờ ⇒ fail-closed), vòng tiêu thụ SỐNG: lệnh 2 vẫn được xử lý và ACK (trước R51: ``ResponseError`` nổi lên ⇒ consumer
    chết ⇒ supervisor chết ⇒ worker thoát)."""
    r = MagicMock()
    r.sadd = AsyncMock(side_effect=[_doc_loi_redis(dong), 1])
    r.expire = AsyncMock()
    cat = AsyncMock()

    def _lenh(ma):
        return json.dumps({"command_id": ma, "user_ids": [7]})

    with patch.object(sm, "redis_client", r), patch.object(sm, "force_disconnect_user", cat):
        await sm.consume_force_disconnect(_PubsubMotLenh(_lenh("c1"), _lenh("c2")))
    assert cat.await_count == 2
    assert r.sadd.await_count == 2
    assert r.expire.await_count == 1
    assert r.expire.await_args.args[0] == sm._ACK_PREFIX + "c2"


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_KHONG_PHAI_MISCONF)
async def test_r51_lenh_ngat_responseerror_khong_phai_ma_misconf_o_dau_thi_consumer_no_ra(dong):
    """Đối chứng ở handler từng lệnh: ``ResponseError`` không phải mã MISCONF ở đầu dòng ⇒ consumer kết thúc bằng CHÍNH lỗi ấy (như
    ``TypeError``); lệnh sau KHÔNG được xử lý."""
    xu_ly = AsyncMock(side_effect=[_doc_loi_redis(dong), None])
    with patch.object(sm, "_handle_force_disconnect", xu_ly):
        with pytest.raises(redis_exc.ResponseError):
            await sm.consume_force_disconnect(_PubsubMotLenh("lenh-1", "lenh-2"))
    assert xu_ly.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_MISCONF)
async def test_r51_bat_tay_dang_ky_bi_misconf_thi_tu_choi_va_khong_mo_cong(dong):
    """``_handshake`` (đăng ký lại cùng worker): SET nhịp tim bị Redis từ chối vì MISCONF ⇒ trả ``None`` (Socket.IO vẫn bị từ chối,
    supervisor thử lại sau), cổng KHÔNG mở, đường nghe vừa mở được đóng — không nổi lên."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    r.pubsub.return_value = pubsub
    r.set = AsyncMock(side_effect=_doc_loi_redis(dong))
    r.sadd = AsyncMock()
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", "w-r51"):
        assert await sm._handshake(first=False) is None
    assert not sm.socket_enforcement_ready()
    assert pubsub.aclose.await_count == 1
    r.sadd.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_KHONG_PHAI_MISCONF)
async def test_r51_bat_tay_responseerror_khong_phai_ma_misconf_o_dau_thi_no_ra(dong):
    """Đối chứng ở bắt tay: ``ResponseError`` không phải mã MISCONF ở đầu dòng ⇒ nổi lên (không bị coi là mất Redis), cổng không mở."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    r.pubsub.return_value = pubsub
    r.set = AsyncMock(side_effect=_doc_loi_redis(dong))
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", "w-r51"):
        with pytest.raises(redis_exc.ResponseError):
            await sm._handshake(first=False)
    assert not sm.socket_enforcement_ready()


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_MISCONF)
async def test_r51_consumer_ket_thuc_vi_misconf_thi_ha_cap_khong_no_ra(dong):
    """``_consume_until_lost``: consumer kết thúc bằng lỗi MISCONF ⇒ trả lý do (supervisor hạ cấp rồi nối lại), KHÔNG ném lại như lỗi
    lập trình."""

    async def _consumer_misconf(_pubsub):
        raise _doc_loi_redis(dong)

    with patch.object(sm, "consume_force_disconnect", _consumer_misconf):
        ly_do = await sm._consume_until_lost(MagicMock())
    assert ly_do == "subscriber_ended:ResponseError"


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_KHONG_PHAI_MISCONF)
async def test_r51_consumer_ket_thuc_vi_responseerror_khong_phai_ma_misconf_o_dau_thi_nem_lai(dong):
    """Đối chứng ở ``_consume_until_lost``: consumer kết thúc bằng ``ResponseError`` không phải mã MISCONF ở đầu dòng ⇒ ném lại
    (supervisor chết, worker thoát) — như lỗi lập trình."""

    async def _consumer_loi(_pubsub):
        raise _doc_loi_redis(dong)

    with patch.object(sm, "consume_force_disconnect", _consumer_loi):
        with pytest.raises(redis_exc.ResponseError):
            await sm._consume_until_lost(MagicMock())


def test_r51_mot_nguon_phan_loai_khong_cho_nao_hoi_thang_tap_lop_ngoai_vi_tu():
    """MỘT nguồn (§7): ngoài thân ``_is_redis_loss``, KHÔNG ``except`` nào / ``isinstance`` / ``issubclass`` nào trong
    ``socket_manager.py`` hỏi thẳng ``_REDIS_LOSS_EXCEPTIONS`` (chỗ mới thêm sau này mà hỏi thẳng tập lớp sẽ bỏ sót MISCONF); và bốn nơi
    quyết định (nhịp tim / handler từng lệnh / bắt tay / ``_consume_until_lost``) ĐỀU gọi ``_is_redis_loss``."""
    cay = ast.parse(Path(sm.__file__).read_text(encoding="utf-8"))

    def _nhac_toi_tap(nut) -> bool:
        return any(isinstance(x, ast.Name) and x.id == "_REDIS_LOSS_EXCEPTIONS" for x in ast.walk(nut))

    trong_vi_tu = {
        id(n)
        for f in ast.walk(cay)
        if isinstance(f, ast.FunctionDef) and f.name == "_is_redis_loss"
        for n in ast.walk(f)
    }
    assert trong_vi_tu, "không thấy hàm _is_redis_loss"
    pham = []
    for n in ast.walk(cay):
        if id(n) in trong_vi_tu:
            continue
        if isinstance(n, ast.ExceptHandler) and n.type is not None and _nhac_toi_tap(n.type):
            pham.append(f"dòng {n.lineno}: except hỏi thẳng _REDIS_LOSS_EXCEPTIONS")
        elif (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("isinstance", "issubclass")
            and any(_nhac_toi_tap(a) for a in n.args[1:])
        ):
            pham.append(f"dòng {n.lineno}: {n.func.id} hỏi thẳng _REDIS_LOSS_EXCEPTIONS")
    assert not pham, "; ".join(pham)

    can_goi = {"_heartbeat_thread_run", "consume_force_disconnect", "_handshake", "_consume_until_lost"}
    da_goi = {
        f.name
        for f in ast.walk(cay)
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
        for n in ast.walk(f)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_is_redis_loss"
    }
    assert can_goi <= da_goi, f"thiếu lời gọi _is_redis_loss ở: {sorted(can_goi - da_goi)}"


# --------------------------------------------------------------------------- #
# Gói D lượt D5 — R98 (owner 02-12): Redis ``-BUSY`` (script Lua chạy quá lâu) là MẤT REDIS ở kênh thời gian thực (hạ cấp,
# không thoát worker), như MISCONF; ``BUSYKEY`` / ``BUSYGROUP`` vẫn là lỗi lệnh. Và vị từ "từ chối vận hành" là MỘT nguồn với
# đường HTTP (``app.database.is_redis_operational_refusal``) — cập nhật có chủ đích khoá R51 (bỏ ``_is_redis_misconf``
# riêng của socket).
# --------------------------------------------------------------------------- #
_DONG_BUSY = "BUSY Redis is busy running a script. You can only call SCRIPT KILL or SHUTDOWN NOSAVE."
_DONG_KHONG_PHAI_BUSY = [
    pytest.param("BUSYKEY Target key name already exists.", id="busykey"),
    pytest.param("BUSYGROUP Consumer Group name already exists", id="busygroup"),
]


@pytest.mark.asyncio
async def test_r98_bat_tay_dang_ky_bi_busy_thi_tu_choi_va_khong_mo_cong():
    """R98 — ``_handshake``: SET nhịp tim bị Redis trả ``-BUSY`` ⇒ coi là mất Redis: trả ``None`` (Socket.IO vẫn bị từ chối,
    supervisor thử lại), cổng KHÔNG mở, đường nghe vừa mở được đóng — không nổi lên (trước D5: ``ResponseError`` trơn ⇒
    nhánh lỗi lập trình ⇒ worker thoát)."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    r.pubsub.return_value = pubsub
    r.set = AsyncMock(side_effect=_doc_loi_redis(_DONG_BUSY))
    r.sadd = AsyncMock()
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", "w-r98"):
        assert await sm._handshake(first=False) is None
    assert not sm.socket_enforcement_ready()
    assert pubsub.aclose.await_count == 1
    r.sadd.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("dong", _DONG_KHONG_PHAI_BUSY)
async def test_r98_bat_tay_busykey_busygroup_van_no_ra(dong):
    """R98 đối chứng — ``BUSYKEY`` / ``BUSYGROUP`` (mã CHUNG TIỀN TỐ với ``BUSY``, là lỗi lệnh) ⇒ nổi lên như lỗi lập trình,
    cổng không mở (so NGUYÊN TỪ, không ``startswith``)."""
    r = MagicMock()
    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    r.pubsub.return_value = pubsub
    r.set = AsyncMock(side_effect=_doc_loi_redis(dong))
    with patch.object(sm, "redis_client", r), patch.object(sm, "_worker_id", "w-r98"):
        with pytest.raises(redis_exc.ResponseError):
            await sm._handshake(first=False)
    assert not sm.socket_enforcement_ready()


def test_d5_vi_tu_tu_choi_van_hanh_mot_nguon_voi_duong_http():
    """MỘT nguồn (§7, D5): thân ``_is_redis_loss`` hỏi ``is_redis_operational_refusal`` — CÙNG đối tượng hàm với
    ``app.database`` (đường HTTP / helper nghiêm) — và ``socket_manager.py`` không còn hàm phân loại theo mã riêng (bản sao
    luật MISCONF cũ sẽ trôi khỏi luật chung, ví dụ thiếu BUSY)."""
    from app import database as db_module

    cay = ast.parse(Path(sm.__file__).read_text(encoding="utf-8"))
    than = [f for f in ast.walk(cay) if isinstance(f, ast.FunctionDef) and f.name == "_is_redis_loss"]
    assert len(than) == 1, "không thấy đúng một hàm _is_redis_loss"
    goi = {n.func.id for n in ast.walk(than[0]) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    ham_rieng = sorted(
        f.name for f in ast.walk(cay)
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and "misconf" in f.name.lower()
    )
    thay = ("is_redis_operational_refusal" in goi, sm.is_redis_operational_refusal is db_module.is_redis_operational_refusal, ham_rieng)
    assert thay == (True, True, []), thay
