"""Cảnh báo menu THỪA theo từng vai sau deploy — menu một nguồn L3a (kế hoạch L3 bản 5 mục E2; bản 6 T1 / T2 / T3).

    python -m app.scripts.canh_bao_menu_tung_vai

Chạy TRONG ảnh backend MỚI (``scripts/deploy.sh``, khối ``CANH-BAO-MENU``: one-off ``run --rm --no-deps --entrypoint python``
SAU ``_dcg_pha xong`` — không ``exec`` sau migration, luật R1). KHÔNG phải cổng: khối deploy chỉ ``warn``, không dừng lượt.

Với MỖI vai (thứ tự ``admin, manager, officer, accountant, collaborator, user``), chọn MỘT người đang hoạt động có mã NHỎ NHẤT
của vai, hỏi CHÍNH bộ đánh giá của ``GET /api/me/navigation`` (``deps.navigation_permissions``) rồi so MỘT CHIỀU với bản chụp
``app/core/menu_chup_tung_vai.py``: chỉ mục THỪA (menu có, bản chụp không) mới là cảnh báo — mục THIẾU không (người cụ thể có thể
thiếu điều kiện: CTV chưa có hồ sơ…). Ba ngoại lệ theo NGƯỜI (không phải lệch quyền):
  * ``/quota-tables`` — người ấy là Thư ký còn hiệu lực (``review_secretary_service.require_secretary_access``);
  * ``/review-sessions`` — cùng phép kiểm Thư ký (S1: Ban thư ký xem được lần xét theo danh sách);
  * ``/cross-review`` — người ấy có quyền duyệt chéo còn hiệu lực (``deps._cross_reviewer_gate``).
Quản lý chưa gán đơn vị ⇒ so với dòng ``manager_no_unit``.

Đầu ra (stdout) CHỈ các dòng:
  * ``VAI=<vai> THUA=<href,…>`` — vai có mục thừa;
  * ``VAI=<vai> BO_QUA=khong_co_nguoi`` — vai không có người đang hoạt động;
  * dòng CUỐI ``CANH_BAO_MENU=CO|KHONG|KHONG_KIEM_DUOC``.
Không mã người, username, email, tên (đầu ra vào log Deploy của kho PUBLIC).

Luật (mỗi dòng có ca kiểm — K-L3a-8a / 8g):
  * KHÔNG ``commit()`` ở bất kỳ đâu: mỗi vai một giao dịch, ``rollback()`` sau vai (kể cả khi vai lỗi) — nhả khoá ``FOR SHARE``
    của cổng Thư ký trước vai kế tiếp;
  * Enforcer dựng bằng CHÍNH ``kiem_hop_dong_menu._build_enforcer`` (không tự nạp quyền — ``test_casbin_lock_coverage``);
  * Hạn bên trong NGẮN hơn hạn ``timeout`` ngoài của khối deploy (bản 6 T2): ``SET LOCAL lock_timeout`` /
    ``statement_timeout`` / ``idle_in_transaction_session_timeout`` mỗi giao dịch + hạn tổng của tiến trình (``signal.alarm``)
    — gặp khoá thì CSDL tự cắt, tiến trình tự thoát, container ``--rm`` tự dọn;
  * Một vai lỗi ⇒ các vai khác vẫn được hỏi, kết quả chung ``KHONG_KIEM_DUOC`` (mã thoát 1). Lỗi chung (nạp, enforcer, hết hạn
    tổng) ⇒ cửa ra ``thoat_cli_an_toan``: stderr chỉ khung + ``LOI=<tên lớp>``, mã thoát 1.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys

# Cửa ra CLI an toàn — hai module không side effect (khuôn ``kiem_hop_dong_menu``; khoá ``tests/unit/test_che_log_pii.py``
# ``_S6_CLI``).
from app.core.log_redaction import thoat_cli_an_toan
from app.utils.redact import mo_ta_loi_an_toan

#: Bồn NUỐT chữ in ra stdout lúc NẠP — cùng lý do ở ``kiem_hop_dong_menu`` (cố ý không đóng).
_IMPORT_STDOUT_SINK = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

try:
    with contextlib.redirect_stdout(_IMPORT_STDOUT_SINK):
        from sqlalchemy import select, text

        from app import database, models
        from app.core import deps
        from app.core.menu_chup_tung_vai import MANAGER_NO_UNIT_KEY, MENU_SNAPSHOT_BY_ROLE
        from app.core.navigation_catalog import NAV_CATALOG
        from app.main import fastapi_app
        from app.scripts.kiem_hop_dong_menu import _build_enforcer, _request_for
        from app.services.review_secretary_service import require_secretary_access
        from app.utils.exceptions import PermissionDeniedError, ResourceNotFoundError
except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: giai đoạn nạp cấu hình
    if __name__ != "__main__":
        raise
    thoat_cli_an_toan(_loi, ten="canh_bao_menu_tung_vai", bo_mo_ta=mo_ta_loi_an_toan)

#: Thứ tự hỏi các vai (khớp khoá bản chụp, trừ ``manager_no_unit``).
ROLES = ("admin", "manager", "officer", "accountant", "collaborator", "user")
#: Hạn CSDL mỗi giao dịch (mili giây).
LOCK_TIMEOUT_MS = 3000
STATEMENT_TIMEOUT_MS = 10000
IDLE_IN_TRANSACTION_TIMEOUT_MS = 15000
#: Hạn tổng của tiến trình (giây) — PHẢI nhỏ hơn ``_CBM_HAN_CONG_CU`` của ``scripts/deploy.sh`` (ca K-L3a-8b khoá).
TOTAL_DEADLINE_SECONDS = 60

#: Ngoại lệ theo NGƯỜI: href → tên phép kiểm ``_PERSON_EXCEPTIONS``.
QUOTA_TABLES_HREF = "/quota-tables"
REVIEW_SESSIONS_HREF = "/review-sessions"
CROSS_REVIEW_HREF = "/cross-review"


class ToolDeadlineExceeded(BaseException):
    """Hết hạn tổng của tiến trình (``signal.alarm``). Lớp con ``BaseException`` (không phải ``Exception``): phép bắt lỗi
    TỪNG VAI (``except Exception``) không được nuốt nó — hết hạn tổng phải dừng cả tiến trình."""


def snapshot_key(role: str, user) -> str:
    """Khoá bản chụp của một người: Quản lý chưa gán đơn vị ⇒ ``manager_no_unit``."""
    if role == "manager" and getattr(user, "unit_id", None) is None:
        return MANAGER_NO_UNIT_KEY
    return role


async def _is_active_secretary(session, user) -> bool:
    try:
        await require_secretary_access(session, user=user)
    except ResourceNotFoundError:
        return False
    return True


async def _has_cross_review_grant(session, user) -> bool:
    try:
        await deps._cross_reviewer_gate(user, session, None)
    except (PermissionDeniedError, ResourceNotFoundError):
        return False
    return True


#: href → phép kiểm "mục thừa này do NGƯỜI có quyền riêng" (đúng ⇒ không phải cảnh báo).
_PERSON_EXCEPTIONS = {
    QUOTA_TABLES_HREF: _is_active_secretary,
    REVIEW_SESSIONS_HREF: _is_active_secretary,
    CROSS_REVIEW_HREF: _has_cross_review_grant,
}


async def _set_local_limits(session) -> None:
    await session.execute(text("SET LOCAL lock_timeout = %d" % LOCK_TIMEOUT_MS))
    await session.execute(text("SET LOCAL statement_timeout = %d" % STATEMENT_TIMEOUT_MS))
    await session.execute(text("SET LOCAL idle_in_transaction_session_timeout = %d" % IDLE_IN_TRANSACTION_TIMEOUT_MS))


async def _first_active_user(session, role: str):
    return (
        await session.execute(
            select(models.User)
            .where(models.User.role == role, models.User.status == "active")
            .order_by(models.User.id)
            .limit(1)
        )
    ).scalars().first()


async def extra_items_for_role(session, role: str):
    """``None`` nếu vai không có người đang hoạt động; ngược lại danh sách mục THỪA (thứ tự bản kê) sau khi trừ ngoại lệ
    theo người. Chạy trong giao dịch hiện hành của ``session`` — người gọi lo ``rollback()``."""
    await _set_local_limits(session)
    user = await _first_active_user(session, role)
    if user is None:
        return None
    expected = MENU_SNAPSHOT_BY_ROLE[snapshot_key(role, user)]
    hrefs = await deps.navigation_permissions(_request_for(fastapi_app), user, session, NAV_CATALOG)
    extra = []
    for href in hrefs:
        if href in expected:
            continue
        person_check = _PERSON_EXCEPTIONS.get(href)
        if person_check is not None and await person_check(session, user):
            continue
        extra.append(href)
    return extra


async def kiem(session=None, enforcer=None) -> str:
    """Lõi của công cụ — tách khỏi ``main`` để ca K-L3a-8a gọi CÙNG tiến trình (phiên / enforcer do ca đưa vào). In các
    dòng kết quả, trả kết luận ``CO`` / ``KHONG`` / ``KHONG_KIEM_DUOC``. Không ``commit()``; ``rollback()`` sau MỖI vai."""
    if enforcer is None:
        enforcer = await _build_enforcer()
    fastapi_app.state.enforcer = enforcer
    own_session = session is None
    if own_session:
        session = database.AsyncSessionLocal()
    found_extra = False
    failed = False
    try:
        for role in ROLES:
            try:
                extra = await extra_items_for_role(session, role)
            except Exception:  # noqa: BLE001 — một vai lỗi không chặn các vai khác; KHÔNG in chữ lỗi (có thể mang dữ liệu)
                failed = True
                extra = []
            finally:
                await session.rollback()
            if extra is None:
                print("VAI=%s BO_QUA=khong_co_nguoi" % role)
            elif extra:
                found_extra = True
                print("VAI=%s THUA=%s" % (role, ",".join(extra)))
    finally:
        if own_session:
            await session.close()
    verdict = "KHONG_KIEM_DUOC" if failed else ("CO" if found_extra else "KHONG")
    print("CANH_BAO_MENU=%s" % verdict)
    return verdict


def _on_deadline(signum, frame):  # noqa: ARG001 — chữ ký bộ xử lý tín hiệu
    raise ToolDeadlineExceeded()


async def main() -> str:
    logging.getLogger().setLevel(logging.WARNING)
    try:
        return await kiem()
    finally:
        await database.engine.dispose()


def _chi_ten_lop(exc: BaseException) -> str:
    """Mô tả DUY NHẤT công cụ đưa ra cho ngoại lệ: tên lớp — không thông điệp."""
    return "LOI=%s" % type(exc).__name__


if __name__ == "__main__":
    try:
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, _on_deadline)
            signal.alarm(TOTAL_DEADLINE_SECONDS)
        ket_luan = asyncio.run(main())
    except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: mọi ngoại lệ (kể cả hết hạn tổng)
        thoat_cli_an_toan(_loi, ten="canh_bao_menu_tung_vai", bo_mo_ta=_chi_ten_lop)
    sys.exit(0 if ket_luan in ("CO", "KHONG") else 1)
