"""Gói P3a (R124) — đọc lại DƯỚI KHOÁ trước khi hành động + MỘT vị từ "còn hoạt động".

Kế hoạch: ``KE-HOACH-GOI-P3-2026-12-03.md`` §1.1–1.3, §1.7 (nhánh anh em), §2 (thứ tự khoá), §3 (ca A1–A15).

Bất biến (mỗi ca MỘT bất biến):

* A1–A3  mật khẩu đổi (tự đổi / đặt lại qua thư / Quản trị đặt) GIỮA lúc ``/login`` kiểm mật khẩu và lúc cấp phiên ⇒
         KHÔNG cấp phiên (401 ngay ở ``/login``).
* A4     cổng cấp phiên (Tầng A) thật sự CHỜ khoá dòng ``user`` của giao dịch đang đổi mật khẩu.
* A5/A6  ``/verify-mfa``: mật khẩu đổi sau khi phát ``mfa_token`` ⇒ 401; token thiếu claim ``pwf`` ⇒ 401.
* A7/A8  đối chứng: đường hợp lệ (thường, MFA, hai đăng nhập đồng thời) vẫn cấp phiên.
* A9–A11 đặt lại qua thư: Quản trị khoá tài khoản / đặt mật khẩu xen giữa ⇒ câu R82, không ghi đè; bước 7b thật sự chờ
         khoá (``FOR NO KEY UPDATE``).
* A12    tự đổi mật khẩu: hai lượt chồng nhau ⇒ lượt sau 409 câu R124-6, mật khẩu lượt trước giữ nguyên.
* A13/A14 một nguồn vị từ "còn hoạt động": deps gọi CHÍNH ``user_service.is_account_active``; hai cổng đồng nghĩa.
* A15    khói khoá (KHÔNG phải guard): đăng nhập + tự đổi + đăng xuất + làm mới đồng thời ⇒ 0 phản hồi 5xx.

Cách đo (CLAUDE.md §10 — đo ở tầng guard sống): HTTP thật qua ASGI + PostgreSQL thật; điểm chặn bằng ``asyncio.Event``
trong hàm BỌC hàm thật (không giả lập khoá); trạng thái "đang chờ khoá" hỏi Postgres từ phiên THỨ BA
(``pg_blocking_pids``), hash / phiên / trạng thái đọc bằng phiên ``AsyncSessionLocal`` riêng.

Băm mật khẩu trong tệp này dùng bcrypt 4 vòng (``_BCRYPT_RE``) thay 15 vòng: các bất biến so VÂN TAY hash và thứ tự
khoá, không phụ thuộc chi phí băm; 15 vòng × hàng chục lượt băm làm lát CI chậm vô ích. HIBP được tắt (mạng ngoài).
"""
from __future__ import annotations

import asyncio
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from passlib.context import CryptContext
from sqlalchemy import func, select, text

from app import celery_utils, models, security, socket_manager
from app.config import settings
from app.core import deps
from app.database import AsyncSessionLocal
from app.main import fastapi_app
from app.security import create_password_reset_token
from app.services import mfa_service, user_service
from tests.fixtures.users import get_auth_headers

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.security]

LOGIN_URL = "/api/auth/login"
VERIFY_MFA_URL = "/api/auth/verify-mfa"
RESET_URL = "/api/auth/reset-password"
CHANGE_URL = "/api/auth/change-password"
LOGOUT_URL = "/api/auth/logout"
REFRESH_URL = "/api/auth/refresh"
ME_URL = "/api/users/me"

MK_CU = "MatKhauCu!2026a"
MK_MOI = "MatKhauMoi!2026b"
MK_KHAC = "MatKhauKhac!2026c"
MK_QUAN_TRI = "QuanTriDat!2026d"

#: Câu R82 (link đặt lại hết hiệu lực) và câu R124-6 (409 tự đổi mật khẩu) — lấy từ CHÍNH hằng số của service.
CAU_R82 = user_service.PASSWORD_RESET_LINK_INVALID_DETAIL
CAU_409 = user_service.PASSWORD_CHANGED_ELSEWHERE_DETAIL

#: Hạn chờ một điểm chặn / một request (giây) — hỏng thì ca đỏ, không treo cả lát CI.
CHO = 15.0
#: Hạn dò "đang bị chặn bởi PID Quản trị" (giây).
CHO_KHOA = 8.0
#: A10: hạn chờ lượt Quản trị đặt mật khẩu xong NGAY sau bước 7 của trang đặt lại.
CHO_QUAN_TRI = 5.0

_BCRYPT_RE = CryptContext(schemes=["bcrypt"], bcrypt__rounds=4)

UA_A = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
UA_B = "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0"


# --------------------------------------------------------------------------- #
# Hạ tầng chung
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _bam_re_tat_hibp_va_thu(monkeypatch):
    """bcrypt rẻ cho MỌI đường băm của service (tự đổi, đặt lại, Quản trị đặt); tắt HIBP; không đẩy thư xác nhận."""
    monkeypatch.setattr(user_service, "get_password_hash", _BCRYPT_RE.hash)

    async def _khong_lo(_mat_khau):
        return False, 0

    monkeypatch.setattr(user_service, "check_password_breached", _khong_lo)
    monkeypatch.setattr(
        celery_utils.send_password_reset_confirmation_email_task, "delay", lambda *a, **kw: None
    )


@pytest.fixture
def khoa_mfa(monkeypatch):
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest_asyncio.fixture
async def worker_socket_song(client, clear_redis_keys, test_redis_client) -> str:
    """Đăng ký LẠI worker socket THẬT của lifespan sau ``flushdb`` — trả lại đúng trạng thái lúc khởi động, không vá gì.

    Lifespan (fixture ``client``) đăng ký worker trong tiến trình: ``socket:worker_hb:{id}`` + thành viên
    ``socket:workers`` (``register_socket_worker``), bộ nghe ``socket:force_disconnect`` đã SUBSCRIBE và tự ACK.
    ``clear_redis_keys`` ``flushdb`` xoá cả hai khoá ⇒ ``_required_workers()`` rỗng ⇒ ``force_disconnect_user_strict``
    ném "No live socket workers" ⇒ ``revoke_all_access_before_commit`` 503 (đúng thiết kế fail-closed) ⇒ Quản trị đặt
    mật khẩu / khoá tài khoản không bao giờ tới được bất biến của ca (CI 03-12 lần 2, 11 nhánh biến thể: A3 / A4 / A9 /
    A10 / A11). Luồng tim (mỗi ``_WORKER_HB_REFRESH`` giây) tự ghi lại — nhưng ca chạy nhanh hơn thế.

    Ghi lại ĐÚNG hai khoá theo thứ tự của ``register_socket_worker`` (nhịp tim TRƯỚC, tập SAU — khuôn
    ``tests/security/test_session_revocation.py::_worker_thu_hai``), với CHÍNH id worker của lifespan ⇒ lệnh cắt socket
    chặt, bộ nghe và ACK chạy THẬT; không thay ``force_disconnect_user_strict`` bằng bản ghi nhận. ``client`` và
    ``clear_redis_keys`` là THAM SỐ ⇒ cả hai dựng xong trước thân hàm, bất kể thứ tự liệt kê ở ca."""
    wid = socket_manager._worker_id
    assert wid and socket_manager.socket_enforcement_ready(), (
        "tiền đề: lifespan chưa đăng ký / chưa mở cổng worker socket — lệnh cắt socket chặt không ai ACK"
    )
    await test_redis_client.set(socket_manager._WORKER_HB_PREFIX + wid, "1", ex=socket_manager._WORKER_HB_TTL)
    await test_redis_client.sadd(socket_manager._WORKERS_SET, wid)
    return wid


@pytest_asyncio.fixture
async def quan_tri_headers(client, worker_socket_song, admin_user_in_db) -> dict:
    """Header Quản trị lấy bằng một lượt đăng nhập SAU khi Redis đã bị xoá và worker socket đã đăng ký lại
    (``worker_socket_song`` — phụ thuộc ``clear_redis_keys``).

    Phiên Quản trị sống một phần trong Redis (``session:{jti}`` — ``deps`` STEP 4 từ chối khi khoá ấy vắng). Fixture
    ``admin_token_headers`` đứng TRƯỚC ``clear_redis_keys`` trong chữ ký thì đăng nhập trước, rồi ``flushdb`` xoá phiên
    ⇒ mọi request Quản trị 401 INVALID_TOKEN (CI 03-12, run 47067960811: A3 / A4 / A9 / A10 / A11). Ở đây
    ``clear_redis_keys`` (qua ``worker_socket_song``) là phụ thuộc của fixture ⇒ pytest bảo đảm nó dựng xong trước thân
    hàm — không dựa vào thứ tự liệt kê. Năm ca dùng fixture này là ĐÚNG năm ca có thao tác Quản trị đi qua
    ``revoke_all_access_before_commit`` (cắt socket CHẶT, cần worker sống). Đăng nhập dùng CHÍNH helper của ``admin_token_headers`` (``tests.fixtures.users.get_auth_headers``)."""
    return await get_auth_headers(client, admin_user_in_db, LOGIN_URL)


async def _tao_nguoi(tien_to: str, *, mfa: bool = False) -> dict:
    """Người dùng ACTIVE, mật khẩu ``MK_CU``, đã COMMIT (phiên của app thấy được)."""
    ten = f"{tien_to}_{uuid.uuid4().hex[:8]}"
    bi_mat = pyotp.random_base32() if mfa else None
    async with AsyncSessionLocal() as s:
        u = models.User(
            username=ten,
            email=f"{ten}@test.local",
            password_hash=_BCRYPT_RE.hash(MK_CU),
            role="user",
            status="active",
            mfa_enabled=mfa,
            totp_secret_encrypted=mfa_service.encrypt_secret(bi_mat) if mfa else None,
        )
        s.add(u)
        await s.commit()
        await s.refresh(u)
        return {"id": u.id, "username": ten, "email": u.email, "secret": bi_mat}


def _may_khach(ua: str | None = None) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=fastapi_app),
        base_url="http://test",
        headers={"User-Agent": ua} if ua else None,
    )


async def _dang_nhap(c: AsyncClient, ten: str, mat_khau: str = MK_CU):
    return await c.post(LOGIN_URL, data={"username": ten, "password": mat_khau})


async def _doc_tai_khoan(uid: int) -> dict:
    async with AsyncSessionLocal() as s:
        u = (await s.execute(select(models.User).where(models.User.id == uid))).scalar_one()
        return {"hash": u.password_hash, "status": u.status, "reset_required": u.password_reset_required, "role": u.role}


async def _so_phien_song(uid: int) -> int:
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(
                select(func.count())
                .select_from(models.UserSession)
                .where(models.UserSession.user_id == uid, models.UserSession.revoked_at.is_(None))
            )
        ).scalar_one()


async def _link_dat_lai(redis, nguoi: dict) -> str:
    """Link đặt lại THẬT: thế hệ 22 ký tự trong ``reset_gen:{uid}`` + token mang đúng thế hệ ấy."""
    the_he = secrets.token_urlsafe(16)
    await redis.set(f"reset_gen:{nguoi['id']}", the_he, ex=1800)
    return create_password_reset_token(nguoi["email"], generation=the_he)


class _DiemChan:
    """Điểm chặn trong một request: request báo ``toi`` rồi đứng chờ ``di``."""

    def __init__(self) -> None:
        self.toi = asyncio.Event()
        self.di = asyncio.Event()

    async def dung(self) -> None:
        self.toi.set()
        await asyncio.wait_for(self.di.wait(), CHO)

    async def cho_toi(self) -> None:
        await asyncio.wait_for(self.toi.wait(), CHO)


def _chan_sau_kiem_mat_khau(monkeypatch, ten: str) -> _DiemChan:
    """Bọc ``authenticate_user`` THẬT: kiểm mật khẩu xong (hash cũ) thì đứng chờ — chỉ với ``ten``."""
    diem = _DiemChan()
    goc = user_service.authenticate_user

    async def _boc(db, username, password):
        user = await goc(db, username=username, password=password)
        if username == ten:
            await diem.dung()
        return user

    monkeypatch.setattr(user_service, "authenticate_user", _boc)
    return diem


class _GiuKhoa:
    def __init__(self) -> None:
        self.pid: int | None = None
        self.dang_giu = asyncio.Event()
        self.tha = asyncio.Event()


def _quan_tri_giu_khoa_truoc_commit(monkeypatch) -> _GiuKhoa:
    """Bọc ``revoke_all_access_before_commit`` THẬT (đường chung của Quản trị đặt mật khẩu / khoá tài khoản): sau flush
    (dòng ``user`` đã bị khoá) + thu hồi, TRƯỚC commit ⇒ ghi PID giao dịch Quản trị rồi đứng chờ ``tha``."""
    giu = _GiuKhoa()
    goc = user_service.revoke_all_access_before_commit

    async def _boc(db, users, *, reason):
        await goc(db, users, reason=reason)
        giu.pid = (await db.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        giu.dang_giu.set()
        await asyncio.wait_for(giu.tha.wait(), CHO)

    monkeypatch.setattr(user_service, "revoke_all_access_before_commit", _boc)
    return giu


async def _cau_lenh_bi_chan_boi(pid_giu: int) -> list[str]:
    """Hỏi Postgres từ phiên THỨ BA: câu lệnh nào đang bị ``pid_giu`` chặn. Mỗi lần dò một phiên mới (dữ liệu
    ``pg_stat_activity`` bị chụp cố định trong một giao dịch). Rỗng sau ``CHO_KHOA`` giây ⇒ ``[]``."""
    loop = asyncio.get_running_loop()
    het_han = loop.time() + CHO_KHOA
    while loop.time() < het_han:
        async with AsyncSessionLocal() as s:
            cau = (
                await s.execute(
                    text("SELECT query FROM pg_stat_activity WHERE :p = ANY(pg_blocking_pids(pid))"),
                    {"p": pid_giu},
                )
            ).scalars().all()
        if cau:
            return list(cau)
        await asyncio.sleep(0.05)
    return []


async def _cho_su_kien(su_kien: asyncio.Event) -> bool:
    """Chờ ``su_kien`` tối đa ``CHO`` giây; KHÔNG ném — trả ``False`` khi hết hạn (để ca còn dọn task rồi mới khẳng định)."""
    try:
        await asyncio.wait_for(su_kien.wait(), CHO)
        return True
    except asyncio.TimeoutError:
        return False


async def _cho_quan_tri_giu_khoa(giu: _GiuKhoa, t_qt: asyncio.Task) -> bool:
    """Như ``_cho_su_kien(giu.dang_giu)`` nhưng DỪNG SỚM khi request Quản trị ``t_qt`` đã kết thúc mà chưa tới điểm giữ
    khoá (vd. 401 / 4xx / 5xx): khi ấy chờ thêm vô ích, và request đang đứng ở điểm chặn ``_DiemChan`` sẽ hết hạn trước
    ⇒ ca đỏ bằng ``TimeoutError`` thay vì câu tiền đề (CI 03-12: A4 / A11). Không ném; trả ``giu.dang_giu.is_set()``."""
    cho = asyncio.ensure_future(giu.dang_giu.wait())
    try:
        await asyncio.wait({cho, t_qt}, timeout=CHO, return_when=asyncio.FIRST_COMPLETED)
    finally:
        cho.cancel()
    return giu.dang_giu.is_set()


def _mo_ta_ket_qua(task: asyncio.Task | None) -> str:
    """Mô tả kết quả một task request cho câu khẳng định — không ném."""
    if task is None:
        return "chưa tạo"
    if not task.done():
        return "chưa xong"
    if task.cancelled():
        return "bị huỷ"
    loi = task.exception()
    if loi is not None:
        return f"ngoại lệ {type(loi).__name__}: {loi}"
    res = task.result()
    return f"{res.status_code} {res.text[:300]}"


async def _don_task(*tasks) -> None:
    """Chờ các task request còn bay (tối đa ``CHO`` giây, không ném) — không để giao dịch nào treo sang ca sau."""
    con = [t for t in tasks if t is not None]
    if con:
        await asyncio.wait(con, timeout=CHO)


def _la_cau_chon_khoa(cau: str, che_do: str) -> bool:
    """``cau`` là SELECT dòng ``user`` với ĐÚNG chế độ khoá ``che_do`` (``"FOR UPDATE"`` / ``"FOR NO KEY UPDATE"``)."""
    chuan = " ".join(cau.split())
    if not chuan.upper().startswith("SELECT") or 'FROM "user"' not in chuan:
        return False
    if che_do == "FOR UPDATE":
        return chuan.rstrip().endswith("FOR UPDATE") and "FOR NO KEY UPDATE" not in chuan
    return chuan.rstrip().endswith(che_do)


# --------------------------------------------------------------------------- #
# A1–A4 — cấp phiên khi mật khẩu đổi giữa chừng (mục 25)
# --------------------------------------------------------------------------- #
async def test_a1_tu_doi_mat_khau_giua_kiem_va_cap_phien_khong_cap_phien(client, clear_redis_keys, monkeypatch):
    """A1 — L kiểm đúng mật khẩu CŨ; chủ tài khoản V tự đổi mật khẩu (HTTP thật, commit) TRƯỚC khi L tới cổng cấp phiên
    ⇒ L 401, không cookie, không hàng phiên sống nào của tài khoản."""
    u = await _tao_nguoi("p3a1")
    async with _may_khach() as v, _may_khach() as l:
        assert (await _dang_nhap(v, u["username"])).status_code == 200, "tiền đề: V đăng nhập"
        diem = _chan_sau_kiem_mat_khau(monkeypatch, u["username"])
        t_l = asyncio.create_task(_dang_nhap(l, u["username"]))
        try:
            await diem.cho_toi()
            doi = await v.post(CHANGE_URL, json={"old_password": MK_CU, "new_password": MK_MOI})
        finally:
            diem.di.set()
        res_l = await asyncio.wait_for(t_l, CHO)

    assert doi.status_code == 204, f"tiền đề: V tự đổi mật khẩu — {doi.status_code} {doi.text}"
    assert res_l.status_code == 401, f"L vẫn được cấp phiên sau khi mật khẩu đã đổi: {res_l.status_code} {res_l.text}"
    assert "access_token" not in res_l.cookies
    assert await _so_phien_song(u["id"]) == 0, "còn hàng phiên sống — phiên của L đã được tạo"


async def test_a2_dat_lai_qua_thu_giua_kiem_va_cap_phien_khong_cap_phien(
    client, clear_redis_keys, test_redis_client, monkeypatch
):
    """A2 — như A1, chủ tài khoản đặt lại mật khẩu qua LINK THẬT ⇒ L 401, không phiên."""
    u = await _tao_nguoi("p3a2")
    token = await _link_dat_lai(test_redis_client, u)
    diem = _chan_sau_kiem_mat_khau(monkeypatch, u["username"])
    async with _may_khach() as v, _may_khach() as l:
        t_l = asyncio.create_task(_dang_nhap(l, u["username"]))
        try:
            await diem.cho_toi()
            dat_lai = await v.post(RESET_URL, json={"token": token, "new_password": MK_MOI})
        finally:
            diem.di.set()
        res_l = await asyncio.wait_for(t_l, CHO)

    assert dat_lai.status_code == 200, f"tiền đề: đặt lại qua thư — {dat_lai.status_code} {dat_lai.text}"
    assert res_l.status_code == 401, f"L vẫn được cấp phiên sau khi đặt lại mật khẩu: {res_l.status_code} {res_l.text}"
    assert "access_token" not in res_l.cookies
    assert await _so_phien_song(u["id"]) == 0


async def test_a3_quan_tri_dat_mat_khau_giua_chung_401_ngay_o_login(client, quan_tri_headers, monkeypatch):
    """A3 — Quản trị đặt mật khẩu giữa chừng ⇒ 401 NGAY ở ``/login`` (không phải phiên lọt ra rồi bị cổng F128 chặn 403
    về sau — khẳng định ở chính ``/login`` nên lớp F128 không che phép đo)."""
    u = await _tao_nguoi("p3a3")
    diem = _chan_sau_kiem_mat_khau(monkeypatch, u["username"])
    async with _may_khach() as l:
        t_l = asyncio.create_task(_dang_nhap(l, u["username"]))
        try:
            await diem.cho_toi()
            qt = await client.post(
                f"/api/admin/users/{u['id']}/password", json={"new_password": MK_QUAN_TRI}, headers=quan_tri_headers
            )
        finally:
            diem.di.set()
        res_l = await asyncio.wait_for(t_l, CHO)

    assert qt.status_code == 200, f"tiền đề: Quản trị đặt mật khẩu — {qt.status_code} {qt.text}"
    assert res_l.status_code == 401, f"/login cấp phiên dù Quản trị vừa đặt mật khẩu: {res_l.status_code} {res_l.text}"
    assert "access_token" not in res_l.cookies
    assert await _so_phien_song(u["id"]) == 0


async def test_a4_cong_cap_phien_that_su_cho_khoa_dong_user(client, quan_tri_headers, monkeypatch):
    """A4 — Quản trị đặt mật khẩu dừng SAU flush + thu hồi, TRƯỚC commit (đang giữ dòng ``user``); L tới cổng cấp phiên
    ⇒ phiên thứ ba thấy câu ``SELECT … FROM "user" … FOR UPDATE`` của L bị PID Quản trị chặn; thả ⇒ L 401."""
    u = await _tao_nguoi("p3a4")
    diem = _chan_sau_kiem_mat_khau(monkeypatch, u["username"])
    giu = _quan_tri_giu_khoa_truoc_commit(monkeypatch)
    t_l = t_qt = None
    giu_duoc = False
    bi_chan: list[str] = []
    async with _may_khach() as l:
        try:
            t_l = asyncio.create_task(_dang_nhap(l, u["username"]))
            await diem.cho_toi()
            t_qt = asyncio.create_task(
                client.post(
                    f"/api/admin/users/{u['id']}/password",
                    json={"new_password": MK_QUAN_TRI},
                    headers=quan_tri_headers,
                )
            )
            giu_duoc = await _cho_quan_tri_giu_khoa(giu, t_qt)
            diem.di.set()
            if giu_duoc:
                bi_chan = await _cau_lenh_bi_chan_boi(giu.pid)
        finally:
            diem.di.set()
            giu.tha.set()
            await _don_task(t_l, t_qt)

    # Tiền đề TRƯỚC ``.result()``: request đã hỏng (ngoại lệ) thì ca vẫn báo đúng câu tiền đề, không báo ngoại lệ lạc đề.
    assert giu_duoc, f"tiền đề: giao dịch Quản trị không tới được điểm giữ khoá — Quản trị: {_mo_ta_ket_qua(t_qt)}"
    res_l = t_l.result()
    qt = t_qt.result()
    assert any(_la_cau_chon_khoa(c, "FOR UPDATE") for c in bi_chan), (
        f"cổng cấp phiên KHÔNG chờ khoá dòng user của giao dịch Quản trị — câu bị chặn: {bi_chan!r}"
    )
    assert qt.status_code == 200, f"tiền đề: Quản trị đặt mật khẩu — {qt.text}"
    assert res_l.status_code == 401, res_l.text


# --------------------------------------------------------------------------- #
# A5–A6 — /verify-mfa (claim ``pwf``)
# --------------------------------------------------------------------------- #
async def test_a5_verify_mfa_sau_khi_doi_mat_khau_401(
    client, clear_redis_keys, test_redis_client, khoa_mfa, monkeypatch
):
    """A5 — ``/login`` phát ``mfa_token``; mật khẩu đổi (đặt lại qua thư); ``/verify-mfa`` với mã đúng ⇒ 401, không phiên."""
    u = await _tao_nguoi("p3a5", mfa=True)
    async with _may_khach() as l:
        dn = await _dang_nhap(l, u["username"])
        assert dn.status_code == 200 and dn.json().get("mfa_required") is True, f"tiền đề: {dn.text}"
        mfa_token = dn.json()["mfa_token"]

        token = await _link_dat_lai(test_redis_client, u)
        async with _may_khach() as v:
            dat_lai = await v.post(RESET_URL, json={"token": token, "new_password": MK_MOI})
        assert dat_lai.status_code == 200, f"tiền đề: đặt lại qua thư — {dat_lai.text}"

        async def _ma_dung(db, user, code):
            return True

        monkeypatch.setattr(mfa_service, "verify_mfa_code", _ma_dung)
        res = await l.post(VERIFY_MFA_URL, json={"mfa_token": mfa_token, "code": "123456"})

    assert res.status_code == 401, f"/verify-mfa cấp phiên dù mật khẩu đã đổi sau /login: {res.status_code} {res.text}"
    assert "access_token" not in res.cookies
    assert await _so_phien_song(u["id"]) == 0


async def test_a6_mfa_token_thieu_pwf_401(client, clear_redis_keys, khoa_mfa, monkeypatch):
    """A6 — ``mfa_token`` ký đúng khoá, đủ ``jti``, nhưng THIẾU claim ``pwf`` ⇒ 401 "Invalid MFA token", không phiên."""
    u = await _tao_nguoi("p3a6", mfa=True)
    payload = {
        "sub": u["username"],
        "user_id": u["id"],
        "type": "mfa",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        "jti": secrets.token_urlsafe(16),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    async def _ma_dung(db, user, code):
        return True

    monkeypatch.setattr(mfa_service, "verify_mfa_code", _ma_dung)
    async with _may_khach() as c:
        res = await c.post(VERIFY_MFA_URL, json={"mfa_token": token, "code": "123456"})

    assert (res.status_code, res.json().get("detail")) == (401, "Invalid MFA token"), res.text
    assert "access_token" not in res.cookies
    assert await _so_phien_song(u["id"]) == 0


# --------------------------------------------------------------------------- #
# A7–A8 — đối chứng: đường hợp lệ vẫn cấp phiên
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("duong", ["thuong", "mfa"])
async def test_a7_doi_chung_dang_nhap_hop_le_van_cap_phien(client, clear_redis_keys, khoa_mfa, duong):
    """A7 — đăng nhập thường / đăng nhập + mã hai lớp THẬT (không vá) ⇒ 200, một hàng phiên sống, claim ``role`` của
    access token = vai đang lưu trong CSDL."""
    u = await _tao_nguoi(f"p3a7{duong}", mfa=(duong == "mfa"))
    async with _may_khach() as c:
        res = await _dang_nhap(c, u["username"])
        if duong == "mfa":
            assert res.status_code == 200 and res.json().get("mfa_required") is True, f"tiền đề: {res.text}"
            res = await c.post(
                VERIFY_MFA_URL,
                json={"mfa_token": res.json()["mfa_token"], "code": pyotp.TOTP(u["secret"]).now()},
            )
        access = res.cookies.get("access_token")

    assert res.status_code == 200, f"đăng nhập hợp lệ bị từ chối: {res.status_code} {res.text}"
    assert access, "đăng nhập hợp lệ không có cookie access_token"
    assert await _so_phien_song(u["id"]) == 1
    assert security.decode_token(access).get("role") == (await _doc_tai_khoan(u["id"]))["role"]


async def test_a8_doi_chung_hai_dang_nhap_dong_thoi_deu_200(client, clear_redis_keys):
    """A8 — hai ``/login`` ĐÚNG mật khẩu cùng lúc, cùng tài khoản ⇒ cả hai 200 (khoá tuần tự hoá, không từ chối nhầm)."""
    u = await _tao_nguoi("p3a8")
    async with _may_khach(UA_A) as c1, _may_khach(UA_B) as c2:
        r1, r2 = await asyncio.wait_for(
            asyncio.gather(_dang_nhap(c1, u["username"]), _dang_nhap(c2, u["username"])), CHO
        )

    assert (r1.status_code, r2.status_code) == (200, 200), f"{r1.text} | {r2.text}"
    assert r1.cookies.get("access_token") and r2.cookies.get("access_token")


# --------------------------------------------------------------------------- #
# A9–A11 — đặt lại mật khẩu qua thư (no-65 a)
# --------------------------------------------------------------------------- #
async def test_a9_dat_lai_quan_tri_khoa_tai_khoan_giua_chung_r82_hash_giu(
    client, quan_tri_headers, test_redis_client, monkeypatch
):
    """A9 — người cầm link qua bước 3b (tài khoản còn hoạt động); trong lúc kiểm "mật khẩu đã lộ" (bước 5) Quản trị
    KHOÁ tài khoản (HTTP thật, commit) ⇒ câu R82, mật khẩu KHÔNG đổi."""
    u = await _tao_nguoi("p3a9")
    token = await _link_dat_lai(test_redis_client, u)
    trang_thai_qt: list[int] = []

    async def _hibp_roi_quan_tri_khoa(_mat_khau):
        qt = await client.put(f"/api/admin/users/{u['id']}", data={"status": "inactive"}, headers=quan_tri_headers)
        trang_thai_qt.append(qt.status_code)
        return False, 0

    monkeypatch.setattr(user_service, "check_password_breached", _hibp_roi_quan_tri_khoa)
    async with _may_khach() as r:
        res = await asyncio.wait_for(r.post(RESET_URL, json={"token": token, "new_password": MK_MOI}), CHO)

    tk = await _doc_tai_khoan(u["id"])
    assert trang_thai_qt == [200] and tk["status"] == "inactive", f"tiền đề: Quản trị khoá — {trang_thai_qt} {tk}"
    assert (res.status_code, res.json().get("detail")) == (401, CAU_R82), (
        f"đặt lại mật khẩu trên tài khoản VỪA bị khoá: {res.status_code} {res.text}"
    )
    assert _BCRYPT_RE.verify(MK_CU, tk["hash"]), "mật khẩu đã bị đổi trên tài khoản vừa bị khoá"


async def test_a10_dat_lai_quan_tri_dat_mat_khau_sau_buoc_7_r82_giu_mat_khau_quan_tri(
    client, quan_tri_headers, test_redis_client, monkeypatch
):
    """A10 — nhánh anh em: Quản trị ĐẶT MẬT KHẨU ngay SAU bước 7 (link đã tiêu) của trang đặt lại ⇒ câu R82; hash là
    của Quản trị; cờ buộc đổi mật khẩu Quản trị bật vẫn còn ``True`` (không bị lượt đặt lại xoá)."""
    u = await _tao_nguoi("p3a10")
    token = await _link_dat_lai(test_redis_client, u)
    goc = user_service.redis_compare_and_set_or_raise
    ghi: dict = {}

    async def _cas_roi_quan_tri_dat(*a, **kw):
        kq = await goc(*a, **kw)
        # Task RIÊNG, không huỷ: nếu nó bị chặn (khoá giữ quá sớm) thì trang đặt lại vẫn đi tiếp sau CHO_QUAN_TRI giây.
        ghi["task"] = asyncio.create_task(
            client.post(
                f"/api/admin/users/{u['id']}/password", json={"new_password": MK_QUAN_TRI}, headers=quan_tri_headers
            )
        )
        xong, _ = await asyncio.wait({ghi["task"]}, timeout=CHO_QUAN_TRI)
        ghi["xong_truoc_7b"] = bool(xong)
        return kq

    monkeypatch.setattr(user_service, "redis_compare_and_set_or_raise", _cas_roi_quan_tri_dat)
    async with _may_khach() as r:
        res = await asyncio.wait_for(r.post(RESET_URL, json={"token": token, "new_password": MK_MOI}), CHO * 2)
    qt = await asyncio.wait_for(ghi["task"], CHO) if "task" in ghi else None

    tk = await _doc_tai_khoan(u["id"])
    # Tiền đề TRƯỚC bất biến: Quản trị không đặt được (vd. 401) thì lượt đặt lại 200 là ĐÚNG, không phải "ghi đè".
    assert qt is not None and qt.status_code == 200, (
        f"tiền đề: Quản trị đặt mật khẩu — {qt and qt.status_code} {qt and qt.text}"
    )
    assert (res.status_code, res.json().get("detail")) == (401, CAU_R82), (
        f"lượt đặt lại ghi đè mật khẩu Quản trị vừa đặt: {res.status_code} {res.text} "
        f"(Quản trị: {qt.status_code}, xong trước 7b: {ghi.get('xong_truoc_7b')})"
    )
    assert _BCRYPT_RE.verify(MK_QUAN_TRI, tk["hash"]) and tk["reset_required"] is True, tk


async def test_a11_dat_lai_buoc_7b_that_su_cho_khoa(
    client, quan_tri_headers, test_redis_client, monkeypatch
):
    """A11 — Quản trị khoá tài khoản, dừng TRƯỚC commit (đang giữ dòng ``user``); trang đặt lại đã tiêu link (bước 7) đi
    tới 7b ⇒ phiên thứ ba thấy câu ``SELECT … FROM "user" … FOR NO KEY UPDATE`` bị PID Quản trị chặn; thả ⇒ R82."""
    u = await _tao_nguoi("p3a11")
    token = await _link_dat_lai(test_redis_client, u)
    diem = _DiemChan()
    goc_cas = user_service.redis_compare_and_set_or_raise

    async def _cas_roi_dung(*a, **kw):
        kq = await goc_cas(*a, **kw)
        await diem.dung()
        return kq

    monkeypatch.setattr(user_service, "redis_compare_and_set_or_raise", _cas_roi_dung)
    giu = _quan_tri_giu_khoa_truoc_commit(monkeypatch)
    t_r = t_qt = None
    giu_duoc = False
    bi_chan: list[str] = []
    async with _may_khach() as r:
        try:
            t_r = asyncio.create_task(r.post(RESET_URL, json={"token": token, "new_password": MK_MOI}))
            await diem.cho_toi()
            t_qt = asyncio.create_task(
                client.put(f"/api/admin/users/{u['id']}", data={"status": "inactive"}, headers=quan_tri_headers)
            )
            giu_duoc = await _cho_quan_tri_giu_khoa(giu, t_qt)
            diem.di.set()
            if giu_duoc:
                bi_chan = await _cau_lenh_bi_chan_boi(giu.pid)
        finally:
            diem.di.set()
            giu.tha.set()
            await _don_task(t_r, t_qt)

    # Tiền đề TRƯỚC ``.result()`` (xem A4).
    assert giu_duoc, (
        "tiền đề: giao dịch Quản trị không tới được điểm giữ khoá (khoá dòng user bị giữ trước bước 7?) — "
        f"Quản trị: {_mo_ta_ket_qua(t_qt)}"
    )
    res = t_r.result()
    qt = t_qt.result()
    assert any(_la_cau_chon_khoa(c, "FOR NO KEY UPDATE") for c in bi_chan), (
        f"bước 7b KHÔNG chờ khoá dòng user (FOR NO KEY UPDATE) — câu bị chặn: {bi_chan!r}"
    )
    assert qt.status_code == 200, f"tiền đề: Quản trị khoá — {qt.text}"
    assert (res.status_code, res.json().get("detail")) == (401, CAU_R82), res.text
    assert _BCRYPT_RE.verify(MK_CU, (await _doc_tai_khoan(u["id"]))["hash"])


# --------------------------------------------------------------------------- #
# A12 — tự đổi mật khẩu: hai lượt chồng nhau (nhánh anh em mới)
# --------------------------------------------------------------------------- #
async def test_a12_tu_doi_hai_luot_chong_nhau_luot_sau_409(client, clear_redis_keys, monkeypatch):
    """A12 — hai ``/change-password`` cùng mật khẩu cũ; lượt 1 dừng sau bước kiểm "đã lộ", lượt 2 chạy trọn (204) ⇒
    lượt 1 nhận 409 câu R124-6; mật khẩu là của lượt 2."""
    u = await _tao_nguoi("p3a12")
    diem = _DiemChan()
    so_lan = {"n": 0}

    async def _hibp_dung_luot_dau(_mat_khau):
        so_lan["n"] += 1
        if so_lan["n"] == 1:
            await diem.dung()
        return False, 0

    async with _may_khach() as v:
        assert (await _dang_nhap(v, u["username"])).status_code == 200, "tiền đề: đăng nhập"
        monkeypatch.setattr(user_service, "check_password_breached", _hibp_dung_luot_dau)
        t1 = asyncio.create_task(v.post(CHANGE_URL, json={"old_password": MK_CU, "new_password": MK_MOI}))
        try:
            await diem.cho_toi()
            r2 = await v.post(CHANGE_URL, json={"old_password": MK_CU, "new_password": MK_KHAC})
        finally:
            diem.di.set()
        r1 = await asyncio.wait_for(t1, CHO)

    assert r2.status_code == 204, f"tiền đề: lượt 2 — {r2.status_code} {r2.text}"
    assert (r1.status_code, r1.json().get("detail") if r1.content else None) == (409, CAU_409), (
        f"lượt đổi đến sau ghi đè mật khẩu vừa đổi: {r1.status_code} {r1.text}"
    )
    assert _BCRYPT_RE.verify(MK_KHAC, (await _doc_tai_khoan(u["id"]))["hash"])


async def test_a16_tu_doi_buoc_doc_lai_that_su_cho_khoa(client, clear_redis_keys, monkeypatch):
    """A16 — (bổ sung ngoài bảng §3, cùng khuôn A4 / A11) lượt đổi 1 đọc lại xong (ĐANG giữ ``FOR NO KEY UPDATE``) thì
    dừng; lượt 2 tới bước đọc lại ⇒ phiên thứ ba thấy câu ``SELECT … FROM "user" … FOR NO KEY UPDATE`` của lượt 2 bị
    PID lượt 1 chặn; thả ⇒ lượt 1 204, lượt 2 409. Không khoá thì hai lượt cùng đọc hash cũ, cùng qua, lượt sau ghi
    đè — A12 không thấy (ở A12 lượt 2 đã commit trước khi lượt 1 đọc lại)."""
    u = await _tao_nguoi("p3a16")
    goc = user_service.recheck_account_locked
    giu = _GiuKhoa()
    so_lan = {"n": 0}

    async def _doc_lai_roi_giu(db, user, **kw):
        kq = await goc(db, user, **kw)
        so_lan["n"] += 1
        if so_lan["n"] == 1:
            giu.pid = (await db.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            giu.dang_giu.set()
            await asyncio.wait_for(giu.tha.wait(), CHO)
        return kq

    t1 = t2 = None
    giu_duoc = False
    bi_chan: list[str] = []
    async with _may_khach() as v:
        assert (await _dang_nhap(v, u["username"])).status_code == 200, "tiền đề: đăng nhập"
        monkeypatch.setattr(user_service, "recheck_account_locked", _doc_lai_roi_giu)
        try:
            t1 = asyncio.create_task(v.post(CHANGE_URL, json={"old_password": MK_CU, "new_password": MK_MOI}))
            giu_duoc = await _cho_su_kien(giu.dang_giu)
            if giu_duoc:
                t2 = asyncio.create_task(v.post(CHANGE_URL, json={"old_password": MK_CU, "new_password": MK_KHAC}))
                bi_chan = await _cau_lenh_bi_chan_boi(giu.pid)
        finally:
            giu.tha.set()
            await _don_task(t1, t2)
    r1 = t1.result()
    r2 = t2.result() if t2 is not None else None

    assert giu_duoc, "tiền đề: lượt 1 không tới bước đọc lại"
    assert any(_la_cau_chon_khoa(c, "FOR NO KEY UPDATE") for c in bi_chan), (
        f"bước đọc lại của tự đổi mật khẩu KHÔNG chờ khoá dòng user — câu bị chặn: {bi_chan!r}"
    )
    assert r1.status_code == 204, f"tiền đề: lượt 1 — {r1.status_code} {r1.text}"
    assert r2 is not None and (r2.status_code, r2.json().get("detail") if r2.content else None) == (409, CAU_409), (
        f"lượt 2 ghi đè mật khẩu lượt 1: {r2 and r2.status_code} {r2 and r2.text}"
    )
    assert _BCRYPT_RE.verify(MK_MOI, (await _doc_tai_khoan(u["id"]))["hash"])


# --------------------------------------------------------------------------- #
# A13–A14 — MỘT vị từ "còn hoạt động" (no-65 b)
# --------------------------------------------------------------------------- #
async def test_a13_cong_deps_goi_chinh_vi_tu_cua_service(client, clear_redis_keys, monkeypatch):
    """A13 — vá ``user_service.is_account_active`` ⇒ ``False``: route qua cổng deps (``GET /api/users/me``) với phiên
    hợp lệ ⇒ 400 "Inactive user". Bản chép ``status != "active"`` trong deps không đọc bản vá ⇒ 200 ⇒ ĐỎ."""
    u = await _tao_nguoi("p3a13")
    async with _may_khach() as c:
        assert (await _dang_nhap(c, u["username"])).status_code == 200, "tiền đề: đăng nhập"
        monkeypatch.setattr(user_service, "is_account_active", lambda _user: False)
        res = await c.get(ME_URL)

    assert (res.status_code, res.json().get("detail")) == (400, "Inactive user"), res.text


@pytest.mark.parametrize(
    "gia_tri",
    ["active", "inactive", "pending", "banned", "suspended", "locked", "Active", " active", ""],
)
async def test_a14_hai_cong_dong_nghia_tren_moi_gia_tri(gia_tri):
    """A14 — ``deps._require_active_status`` từ chối (400 "Inactive user") ⇔ ``not user_service.is_account_active``."""
    nguoi = models.User(status=gia_tri)
    try:
        deps._require_active_status(nguoi)
        cong_tu_choi = False
    except HTTPException as loi:
        assert (loi.status_code, loi.detail) == (400, "Inactive user")
        cong_tu_choi = True

    assert cong_tu_choi == (not user_service.is_account_active(nguoi)), gia_tri


# --------------------------------------------------------------------------- #
# A15 — khói khoá (KHÔNG phải guard)
# --------------------------------------------------------------------------- #
SO_VONG_KHOI = 20


async def test_a15_khoi_khoa_dang_nhap_doi_mat_khau_dang_xuat_lam_moi(client, clear_redis_keys, test_redis_client):
    """A15 — 20 vòng ``gather(login, change-password, logout, refresh)`` cùng một tài khoản ⇒ 0 phản hồi 5xx / 0 ngoại
    lệ. Khoá chết (40P01) làm Postgres huỷ một giao dịch ⇒ lỗi CSDL ⇒ 5xx ở đường ấy. Ca KHÓI: xanh không chứng minh
    không có khoá chết ở mọi lịch chạy."""
    u = await _tao_nguoi("p3a15")
    mat_khau = MK_CU
    hong: list[str] = []
    for vong in range(SO_VONG_KHOI):
        await test_redis_client.delete(
            f"login_attempts:{u['username']}", f"account_lockout:{u['username']}", f"refresh_fail:{u['username']}"
        )
        moi = f"VongMoi!{vong:02d}Aa"
        async with _may_khach(UA_A) as pc, _may_khach(UA_B) as pl:
            dau = await _dang_nhap(pc, u["username"], mat_khau)
            assert dau.status_code == 200, f"vòng {vong}: tiền đề đăng nhập — {dau.status_code} {dau.text}"
            kq = await asyncio.wait_for(
                asyncio.gather(
                    _dang_nhap(pl, u["username"], mat_khau),
                    pc.post(CHANGE_URL, json={"old_password": mat_khau, "new_password": moi}),
                    pc.post(LOGOUT_URL),
                    pc.post(REFRESH_URL),
                    return_exceptions=True,
                ),
                CHO * 2,
            )
        for ten_buoc, x in zip(("login", "change-password", "logout", "refresh"), kq):
            if isinstance(x, BaseException):
                hong.append(f"vòng {vong} {ten_buoc}: {type(x).__name__}: {x}")
            elif x.status_code >= 500:
                hong.append(f"vòng {vong} {ten_buoc}: {x.status_code} {x.text[:200]}")
        doi = kq[1]
        if not isinstance(doi, BaseException) and doi.status_code == 204:
            mat_khau = moi

    assert not hong, "phản hồi 5xx / ngoại lệ khi chạy đồng thời:\n" + "\n".join(hong)
