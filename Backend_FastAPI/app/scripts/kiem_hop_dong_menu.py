"""Kiểm hợp đồng menu đồng bộ quyền của backend NÀY — cổng phát hành G2 / G3 (lượt L1b, kế hoạch bản 3 §2.4).

    python -m app.scripts.kiem_hop_dong_menu --toi-thieu N

Chạy TRONG container backend (``scripts/deploy.sh``: G2 ``exec -T`` trên backend ĐANG chạy trước build; G3 ``run --rm`` trên
ảnh MỚI sau khi thay container). Đạt (mã thoát 0) ⇔ ``NAV_CONTRACT_VERSION`` ≥ N VÀ tập mục một Admin đang hoạt động thấy
qua CHÍNH bộ đánh giá của ``GET /api/me/navigation`` BẰNG ĐÚNG ``NAV_CATALOG`` − ``NAV_ADMIN_HIDDEN_BY_DESIGN`` (mục Admin
không thấy theo thiết kế, kèm lý do — phương án (a), owner 05-12; đính chính tiêu chí "đủ 54" của kế hoạch bản 3 §2.4):
thiếu mục ⇒ ĐỎ (``THIEU=``), thừa mục ⇒ ĐỎ (``THUA=``), hằng chứa khoá không có trong bản kê ⇒ ĐỎ
(``LOI=AdminHiddenNotInCatalog``).

Luật (mỗi dòng là một bất biến có ca kiểm — §4 B23–B26):
  * KHÔNG chạy ``lifespan`` của app, KHÔNG ``create_all``, KHÔNG nạp mẫu quyền khi bảng rỗng — chỉ dựng adapter + enforcer
    (cùng ``auth_model.conf`` như ``app/main.py``) rồi ``load_policy()``. Bảng quyền RỖNG ⇒ ĐỎ.
  * Một phiên CSDL, giao dịch thường (cổng Thư ký khoá ``FOR SHARE``), ``rollback()`` ở ``finally`` — KHÔNG ``commit()``.
  * Chọn MỘT Admin đang hoạt động (mã nhỏ nhất); không có ⇒ ĐỎ. Gọi ``deps.navigation_permissions`` với một ``Request`` dựng
    tại chỗ (app thật, enforcer của công cụ) — không HTTP, không token, không Redis.
  * In ra stdout CHỈ: ``HOP_DONG=``, ``TOI_THIEU=``, ``SO_MUC=k/n`` (n = số mục Admin PHẢI thấy), ``THIEU=`` / ``THUA=``
    (href), ``KET_QUA=DAT|DO``. Không mã người,
    email, tên, username (đầu ra vào log Deploy của kho PUBLIC).
  * Ngoại lệ: bắt ở MỘT chỗ ngoài cùng — stderr chỉ có khung (tệp / dòng / hàm) + ``LOI=<tên lớp>``, không thông điệp
    (thông điệp lỗi CSDL có thể mang dữ liệu); mã thoát 1. Báo ĐỎ bằng ``sys.exit(1)`` SAU ``asyncio.run`` (CLAUDE.md §8).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from pathlib import Path

# Cửa ra CLI an toàn — hai module không side effect, import được kể cả khi app.config không nạp nổi (khuôn
# ``app/scripts/sync_notification_rules.py``; khoá ``tests/unit/test_che_log_pii.py`` ``_S6_CLI``).
from app.core.log_redaction import thoat_cli_an_toan
from app.utils.redact import mo_ta_loi_an_toan

#: Bồn NUỐT chữ in ra stdout lúc NẠP — mở suốt đời tiến trình, KHÔNG đóng: structlog MẶC ĐỊNH giữ tham chiếu tới
#: ``sys.stdout`` của lúc dựng logger (logger dựng lúc nạp mà ghi về sau vào tệp đã đóng ⇒ ``ValueError``).
_IMPORT_STDOUT_SINK = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 — cố ý không đóng (xem trên)

try:
    # stdout là KÊNH KẾT QUẢ (G2 / G3 đọc ``KET_QUA=``; ca B23 khoá chỉ các dòng được phép). Lúc NẠP, ``app.config`` in
    # ``INFO [config.py]: …`` — KÈM GIÁ TRỊ cấu hình (vd ``DEV_GEOIP_TEST_IP``) — và ``app.socket_manager`` (nạp TRƯỚC
    # ``configure_logging`` ở ``app/main.py``) log bằng structlog MẶC ĐỊNH ra stdout (CI run 47481182941, ca B23[do]). Đầu ra
    # của công cụ vào log Deploy của kho PUBLIC ⇒ chữ lúc nạp KHÔNG ra stdout, cũng KHÔNG ra stderr (Codex L1b lượt 1 K2: bản
    # trước chuyển sang stderr ⇒ IP vẫn lọt): nuốt hẳn. Lỗi nạp vẫn báo — ở cửa ra ``thoat_cli_an_toan`` bên dưới (mô tả an toàn).
    with contextlib.redirect_stdout(_IMPORT_STDOUT_SINK):
        import casbin
        from casbin_async_sqlalchemy_adapter import Adapter as AsyncCasbinAdapter
        from sqlalchemy import select
        from starlette.requests import Request

        from app import database, models
        from app.core import deps
        from app.core.constants import UserRole
        from app.core.navigation_catalog import NAV_ADMIN_HIDDEN_BY_DESIGN, NAV_CATALOG
        from app.core.navigation_contract import NAV_CONTRACT_VERSION
        from app.main import fastapi_app
except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: giai đoạn nạp cấu hình
    if __name__ != "__main__":
        raise
    thoat_cli_an_toan(_loi, ten="kiem_hop_dong_menu", bo_mo_ta=mo_ta_loi_an_toan)

#: ``auth_model.conf`` — cùng tệp ``app/main.py`` nạp (``Path(__file__).parent.parent / "auth_model.conf"`` của app/).
AUTH_MODEL_PATH = Path(__file__).resolve().parents[2] / "auth_model.conf"


class CasbinPolicyTableEmpty(RuntimeError):
    """Bảng ``casbin_rule`` rỗng — công cụ KHÔNG nạp mẫu (khác lifespan dev/test), báo đỏ."""


class NoActiveAdmin(RuntimeError):
    """Không có Admin đang hoạt động để kiểm menu."""


class AdminHiddenNotInCatalog(RuntimeError):
    """``NAV_ADMIN_HIDDEN_BY_DESIGN`` có khoá không thuộc ``NAV_CATALOG`` — hằng trôi khỏi bản kê, tiêu chí không tin được."""


def _admin_expected() -> list[str]:
    """Mục Admin PHẢI thấy, theo thứ tự bản kê: ``NAV_CATALOG`` − ``NAV_ADMIN_HIDDEN_BY_DESIGN``. Khoá lạ trong hằng ⇒ ném."""
    if set(NAV_ADMIN_HIDDEN_BY_DESIGN) - set(NAV_CATALOG):
        raise AdminHiddenNotInCatalog()
    return [h for h in NAV_CATALOG if h not in NAV_ADMIN_HIDDEN_BY_DESIGN]


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="kiem_hop_dong_menu", add_help=True)
    p.add_argument("--toi-thieu", dest="toi_thieu", type=int, required=True)
    args = p.parse_args(argv)
    if args.toi_thieu < 0:
        p.error("--toi-thieu phải ≥ 0")
    return args


async def _build_enforcer() -> "casbin.AsyncEnforcer":
    adapter = AsyncCasbinAdapter(database.engine)
    enforcer = casbin.AsyncEnforcer(str(AUTH_MODEL_PATH), adapter)
    # KHOA-MIEN: enforcer RIÊNG vừa dựng ở dòng trên, nạp TRƯỚC khi ``kiem`` gán vào ``fastapi_app.state`` — chưa ai khác
    # giữ nó (cùng lý do miễn ở ``app/main.py`` lifespan). Khoá bằng ``test_cong_cu_hop_dong_menu_chi_nap_enforcer_rieng``.
    await enforcer.load_policy()
    if not enforcer.get_policy():
        raise CasbinPolicyTableEmpty()
    return enforcer


def _request_for(app) -> Request:
    return Request(
        {
            "type": "http",
            "app": app,
            "method": "GET",
            "path": "/api/me/navigation",
            "raw_path": b"/api/me/navigation",
            "root_path": "",
            "scheme": "http",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 80),
        }
    )


async def kiem(args: argparse.Namespace, session=None, enforcer=None) -> bool:
    """Lõi của công cụ — tách khỏi ``main`` để ca B25 gọi CÙNG tiến trình (phiên / enforcer do ca đưa vào). Trả True ⇔ đạt.
    Không ``commit()`` ở bất kỳ đâu; phiên tự mở thì ``rollback()`` + đóng ở ``finally``."""
    expected = _admin_expected()  # trước mọi việc CSDL / Casbin: hằng hỏng thì đỏ ngay
    if enforcer is None:
        enforcer = await _build_enforcer()
    fastapi_app.state.enforcer = enforcer
    own_session = session is None
    if own_session:
        session = database.AsyncSessionLocal()
    try:
        admin = (
            await session.execute(
                select(models.User)
                .where(models.User.role == UserRole.ADMIN, models.User.status == "active")
                .order_by(models.User.id)
                .limit(1)
            )
        ).scalars().first()
        if admin is None:
            raise NoActiveAdmin()
        hrefs = await deps.navigation_permissions(_request_for(fastapi_app), admin, session, NAV_CATALOG)
    finally:
        if own_session:
            await session.rollback()
            await session.close()
    # BẰNG ĐÚNG, không phải "chứa": mục Admin bỗng thấy (vd cổng vai cứng bị gỡ) cũng là lệch hợp đồng như mục biến mất.
    missing = [h for h in expected if h not in hrefs]
    extra = [h for h in hrefs if h not in expected]
    ok = NAV_CONTRACT_VERSION >= args.toi_thieu and not missing and not extra
    print("HOP_DONG=%d" % NAV_CONTRACT_VERSION)
    print("TOI_THIEU=%d" % args.toi_thieu)
    print("SO_MUC=%d/%d" % (len(expected) - len(missing), len(expected)))
    if missing:
        print("THIEU=%s" % ",".join(missing))
    if extra:
        print("THUA=%s" % ",".join(extra))
    print("KET_QUA=%s" % ("DAT" if ok else "DO"))
    return ok


async def main(argv: list[str] | None = None) -> bool:
    args = _parse_args(argv)
    # Log trong lúc chạy: CHỈ mức WARNING trở lên, qua bộ che của dự án (``app.main`` đã gọi ``configure_logging``).
    logging.getLogger().setLevel(logging.WARNING)
    try:
        return await kiem(args)
    finally:
        await database.engine.dispose()


def _chi_ten_lop(exc: BaseException) -> str:
    """Mô tả DUY NHẤT công cụ đưa ra cho ngoại lệ: tên lớp — không thông điệp."""
    return "LOI=%s" % type(exc).__name__


if __name__ == "__main__":
    try:
        dat = asyncio.run(main())
    except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: mọi ngoại lệ
        thoat_cli_an_toan(_loi, ten="kiem_hop_dong_menu", bo_mo_ta=_chi_ten_lop)
    sys.exit(0 if dat else 1)
