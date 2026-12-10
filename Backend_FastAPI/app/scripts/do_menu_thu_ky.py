"""Đo mục menu "Bảng chỉ tiêu năm" của Thư ký Hội đồng — CÔNG CỤ CHỈ ĐỌC (menu một nguồn L3b, C7; owner Q2 = A 10-12;
kế hoạch L3b bản 2 §6.4).

    python -m app.scripts.do_menu_thu_ky

KHÔNG phải cổng, KHÔNG nằm trong ``scripts/deploy.sh`` (ca 8f không áp: nó chỉ xét tiến trình dòng lệnh do deploy gọi). Chạy
TAY một lần sau khi L3b lên production, GO riêng; chạy lại khi owner giao Thư ký thật. Lệnh chạy (khuôn khối CANH-BAO-MENU
của ``scripts/deploy.sh``; memory ``lan-sh-mo-coi``), từ ``/opt/qlts``:

    TEN="do-thu-ky-$(date -u +%Y%m%dT%H%M%SZ)-$$"
    timeout -k 5 120 docker compose -f docker-compose.yml --env-file .env.production --profile production run --rm --no-deps --name "$TEN" --entrypoint python backend -m app.scripts.do_menu_thu_ky </dev/null
    rc=$?   # 124 / 137 (hết giờ) ⇒ docker rm -f "$TEN"
    docker ps -a --filter "name=^${TEN}$" -q   # PHẢI rỗng — không rỗng là container mồ côi ⇒ báo đỏ

GIỮ ``--entrypoint python``: bỏ nó thì entrypoint của ảnh chạy ``alembic upgrade head`` (``RUN_MIGRATIONS_ON_STARTUP``) — một
lượt "chỉ đọc" có thể GHI vào CSDL. Hạn ngoài (120 s) lớn hơn hạn tổng bên trong (:data:`TOTAL_DEADLINE_SECONDS`).

Đi qua ĐÚNG mã của cổng (CLAUDE.md §7) — không SQL tay, không chép vị từ:
  (i)   năm hiện hành: ``read_current_intake_year_strict`` (như ``deps.quota_table_view_year``);
  (ii)  Casbin: đường bảng chỉ tiêu năm ấy dựng từ ROUTE thật (``deps._quota_table_route_path``), hỏi bằng chính
        ``deps.casbin_allows`` cho ``role:manager`` và ``role:officer``;
  (iii) Thư ký đang hiệu lực theo vai: ứng viên = người có dòng quyền chưa thu hồi (``review_secretary_repository.list_grants``
        — tập CHỨA mọi người qua cổng), mỗi ứng viên được QUYẾT bằng chính ``require_secretary_access``; vai đọc SAU cổng, dưới
        khoá ``FOR SHARE`` cổng vừa lấy;
  (iv)  với người qua cổng ĐẦU TIÊN (mã nhỏ nhất) của mỗi vai, trong CÙNG giao dịch với (iii): ``deps.navigation_permissions``
        (bộ đánh giá của ``GET /api/me/navigation``) có ``/quota-tables`` không.

Chỉ đọc được ÉP, không chỉ dựa kỷ luật:
  * (i), (ii) và bước chọn ứng viên của (iii) chạy trong giao dịch ``SET TRANSACTION READ ONLY``; công cụ đọc lại
    ``transaction_read_only`` và ném :class:`ReadOnlyNotEnforced` nếu CSDL không xác nhận ``on``;
  * phần quyết của (iii) và (iv) gọi cổng THẬT — cổng khoá ``FOR SHARE`` dòng người dùng và dòng quyền; PostgreSQL không cho
    ``SELECT … FOR SHARE`` trong giao dịch READ ONLY [SUY — chưa đo trên máy này] ⇒ mỗi ứng viên một giao dịch THƯỜNG,
    ``rollback()`` ở ``finally``. KHÔNG ``commit()`` ở bất kỳ đâu (ca CSDL thật đếm ``commit``, so số hàng / ``max(id)`` /
    sequence trước — sau);
  * ``SET LOCAL lock_timeout`` / ``statement_timeout`` / ``idle_in_transaction_session_timeout`` mỗi giao dịch — CÙNG hàm (cùng
    số) của ``canh_bao_menu_tung_vai``; hạn tổng của tiến trình ``signal.alarm``.

Đầu ra (stdout) CHỈ các dòng: ``NAM=<doc_duoc|hong>``, ``CASBIN_<VAI>=<cho|chan>``, ``THU_KY_<VAI>=<số>``,
``MENU_THU_KY_<VAI>=<co|khong|khong_co_nguoi>``, dòng CUỐI ``KET_LUAN=<…>`` (``<VAI>`` ∈ ``MANAGER``, ``OFFICER``). Không mã
người, username, email, tên. Kết luận — :func:`verdict`, bảng chân trị (xét từ trên xuống, hàng đầu tiên khớp thì dừng):

  =====================================================================  =====================  =======
  điều kiện                                                              KET_LUAN               mã thoát
  =====================================================================  =====================  =======
  lỗi bất kỳ / hết giờ / không mở được kết nối / đo chưa đủ              KHONG_KIEM_DUOC        1
  ``NAM=hong``                                                           KHONG_DAT              2
  ``CASBIN_<vai>=chan`` ở bất kỳ vai nào (kể cả vai chưa có Thư ký)      KHONG_DAT              2
  ``MENU_THU_KY_<vai>=khong`` (người có quyền Thư ký đang hiệu lực)      KHONG_DAT              2
  ít nhất một vai ``khong_co_nguoi`` (vai có người thì ``co``)           DAT_CHUA_DAU_CUOI      3
  cả hai vai có người và đều ``co``                                      DAT                    0
  =====================================================================  =====================  =======

``DAT_CHUA_DAU_CUOI`` có mã riêng: phần đầu-cuối chưa đo thì không được đọc là đạt (lượt đầu trên production mong ra mã này
nếu chưa có Thư ký nào). Lỗi chung (nạp, dựng enforcer, kết nối, hết hạn tổng) ⇒ ``KET_LUAN=KHONG_KIEM_DUOC`` rồi cửa ra
``thoat_cli_an_toan``: stderr chỉ khung + ``LOI=<tên lớp>``, mã thoát 1. Lỗi của BƯỚC ĐO (vd chờ khoá quá hạn, câu quá hạn,
``ReadOnlyNotEnforced``) ⇒ ``KET_LUAN=KHONG_KIEM_DUOC`` và stderr đúng MỘT dòng ``LOI=<…>`` do ``loai_loi_an_toan`` dựng (loại
lỗi; lỗi CSDL thì ``DBError[… sqlstate=… constraint=…]`` đọc từ thuộc tính) — không thông điệp, không dữ liệu (Codex rà mã L3b
SỬA-1: chẩn đoán được mà không phải xin GO chạy lại).

Đọc kết quả: lấy MÃ THOÁT và dòng ``KET_LUAN`` CUỐI CÙNG. Hết hạn tổng rơi đúng lúc đóng kết nối (sau khi đã in) thì stdout có
thể có HAI dòng ``KET_LUAN`` — dòng cuối + mã thoát là kết luận (Codex rà mã L3b NỢ-3).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, Iterable, List, Optional, Tuple

# Cửa ra CLI an toàn — hai module không side effect (khuôn ``kiem_hop_dong_menu``; khoá ``tests/unit/test_che_log_pii.py``
# ``_S6_CLI``).
from app.core.log_redaction import loai_loi_an_toan, thoat_cli_an_toan
from app.utils.redact import mo_ta_loi_an_toan

#: Bồn NUỐT chữ in ra stdout lúc NẠP — cùng lý do ở ``kiem_hop_dong_menu`` (cố ý không đóng).
_IMPORT_STDOUT_SINK = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

try:
    with contextlib.redirect_stdout(_IMPORT_STDOUT_SINK):
        from sqlalchemy import select, text

        from app import database, models
        from app.core import deps
        from app.core.navigation_catalog import NAV_CATALOG
        from app.main import fastapi_app
        from app.repositories import review_secretary_repository as secretary_repo
        from app.scripts.canh_bao_menu_tung_vai import _set_local_limits
        from app.scripts.kiem_hop_dong_menu import _build_enforcer, _request_for
        from app.services.review_secretary_service import (
            SECRETARY_ELIGIBLE_ROLES,
            ReviewSecretaryNotGranted,
            require_secretary_access,
        )
        from app.services.system_config_service import read_current_intake_year_strict
        from app.utils.exceptions import QuotaTableCurrentYearUnavailable
except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: giai đoạn nạp cấu hình
    if __name__ != "__main__":
        raise
    thoat_cli_an_toan(_loi, ten="do_menu_thu_ky", bo_mo_ta=mo_ta_loi_an_toan)

#: Vai được gán Thư ký, theo thứ tự in (``manager``, ``officer``) — MỘT nguồn: hằng của chính cổng Thư ký.
ROLES: Tuple[str, ...] = tuple(sorted(SECRETARY_ELIGIBLE_ROLES))
#: Mục menu của trang "Bảng chỉ tiêu năm".
QUOTA_TABLES_HREF = "/quota-tables"
#: Hạn tổng của tiến trình (giây) — PHẢI nhỏ hơn hạn ``timeout`` ngoài của lệnh chạy (120 s, docstring đầu tệp).
TOTAL_DEADLINE_SECONDS = 60

PASS = "DAT"
PASS_WITHOUT_END_TO_END = "DAT_CHUA_DAU_CUOI"
FAIL = "KHONG_DAT"
UNVERIFIABLE = "KHONG_KIEM_DUOC"
#: Mã thoát theo kết luận — 0 CHỈ khi ``DAT``.
EXIT_CODES: Dict[str, int] = {PASS: 0, UNVERIFIABLE: 1, FAIL: 2, PASS_WITHOUT_END_TO_END: 3}


class ToolDeadlineExceeded(BaseException):
    """Hết hạn tổng (``signal.alarm``). Lớp con ``BaseException``: phép bắt ``except Exception`` của bước đo không nuốt nó."""


class ReadOnlyNotEnforced(RuntimeError):
    """CSDL không xác nhận ``transaction_read_only = on`` sau ``SET TRANSACTION READ ONLY``."""


class TooManyActiveGrants(RuntimeError):
    """Danh sách quyền còn hiệu lực chạm trần một lần liệt kê — tập ứng viên có thể thiếu người, không đo tiếp."""


@dataclass
class Measurement:
    """Kết quả đo. Trường chỉ được gán khi bước tương ứng XONG (đo dở thì vắng ⇒ :func:`verdict` không đọc thành đạt)."""

    #: ``None`` = chưa đo; ``False`` = năm hiện hành vắng / sai.
    year_ok: Optional[bool] = None
    #: vai → Casbin cho ``GET`` trên đường bảng chỉ tiêu năm hiện hành.
    casbin: Dict[str, bool] = field(default_factory=dict)
    #: vai → số Thư ký đang hiệu lực (qua cổng thật).
    secretaries: Dict[str, int] = field(default_factory=dict)
    #: vai → menu của Thư ký đầu tiên có ``/quota-tables`` không; ``None`` = vai không có Thư ký nào.
    menu: Dict[str, Optional[bool]] = field(default_factory=dict)
    #: một bước đo ném lỗi.
    failed: bool = False


def verdict(m: Measurement) -> str:
    """Bảng chân trị ``KET_LUAN`` (docstring đầu tệp) — hàm thuần, xét từ trên xuống."""
    if m.failed or m.year_ok is None:
        return UNVERIFIABLE
    if m.year_ok is not True:
        return FAIL
    # Đo chưa đủ hai vai, hoặc số Thư ký và kết quả menu không khớp nhau ⇒ không bao giờ đọc thành đạt.
    if any(set(d) != set(ROLES) for d in (m.casbin, m.secretaries, m.menu)):
        return UNVERIFIABLE
    if any((m.secretaries[r] == 0) != (m.menu[r] is None) for r in ROLES):
        return UNVERIFIABLE
    if any(m.casbin[r] is not True for r in ROLES):
        return FAIL
    if any(m.menu[r] is False for r in ROLES):
        return FAIL
    if any(m.menu[r] is None for r in ROLES):
        return PASS_WITHOUT_END_TO_END
    return PASS


def exit_code(ket_luan: str) -> int:
    """Mã thoát của một kết luận; kết luận lạ ⇒ 1."""
    return EXIT_CODES.get(ket_luan, 1)


def output_lines(m: Measurement) -> List[str]:
    """Các dòng in ra — CHỈ chữ cố định và số đếm; dòng cuối là ``KET_LUAN=``."""
    lines: List[str] = []
    if m.year_ok is not None:
        lines.append("NAM=%s" % ("doc_duoc" if m.year_ok is True else "hong"))
    for role in ROLES:
        if role in m.casbin:
            lines.append("CASBIN_%s=%s" % (role.upper(), "cho" if m.casbin[role] is True else "chan"))
    for role in ROLES:
        if role in m.secretaries:
            lines.append("THU_KY_%s=%d" % (role.upper(), m.secretaries[role]))
    for role in ROLES:
        if role in m.menu:
            shown = m.menu[role]
            lines.append(
                "MENU_THU_KY_%s=%s" % (role.upper(), "khong_co_nguoi" if shown is None else ("co" if shown is True else "khong"))
            )
    lines.append("KET_LUAN=%s" % verdict(m))
    return lines


async def _read_only_step(session, enforcer, m: Measurement) -> List[int]:
    """(i), (ii) và bước chọn ứng viên của (iii) — MỘT giao dịch READ ONLY (người gọi ``rollback()``). Trả mã người có dòng
    quyền Thư ký chưa thu hồi, tăng dần (chưa quyết — cổng thật quyết ở :func:`_secretary_step`)."""
    await session.execute(text("SET TRANSACTION READ ONLY"))
    await _set_local_limits(session)
    if (await session.execute(text("SHOW transaction_read_only"))).scalar_one() != "on":
        raise ReadOnlyNotEnforced()
    try:
        year = await read_current_intake_year_strict(session)
    except QuotaTableCurrentYearUnavailable:
        m.year_ok = False
        return []
    m.year_ok = True
    path = deps._quota_table_route_path(fastapi_app, year)
    m.casbin = {role: deps.casbin_allows(enforcer, SimpleNamespace(role=role), path, "GET") for role in ROLES}
    rows = await secretary_repo.list_grants(session, active=True, user_id=None)
    if len(rows) >= secretary_repo.LIST_LIMIT:
        raise TooManyActiveGrants()
    return sorted({grant.user_id for grant, _summary in rows})


async def _secretary_step(session, user_id: int, roles_needing_menu: Iterable[str]) -> Tuple[Optional[str], Optional[bool]]:
    """(iii) + (iv) cho MỘT ứng viên — MỘT giao dịch THƯỜNG (người gọi ``rollback()``). Trả ``(vai, menu)``: ``vai`` = ``None``
    nếu cổng Thư ký từ chối hoặc vai ngoài :data:`ROLES`; ``menu`` chỉ đo khi vai còn trong ``roles_needing_menu``."""
    await _set_local_limits(session)
    try:
        await require_secretary_access(session, user=SimpleNamespace(id=user_id))
    except ReviewSecretaryNotGranted:
        return None, None
    # Dòng người dùng đang bị cổng giữ ``FOR SHARE`` ⇒ vai đọc ở đây bằng đúng vai cổng vừa xét.
    user = (await session.execute(select(models.User).where(models.User.id == user_id))).scalars().one()
    role = str(user.role)
    if role not in ROLES:
        return None, None
    if role not in roles_needing_menu:
        return role, None
    hrefs = await deps.navigation_permissions(_request_for(fastapi_app), user, session, NAV_CATALOG)
    return role, QUOTA_TABLES_HREF in hrefs


async def measure(session, enforcer, m: Measurement) -> None:
    """Đo (i)–(iv) vào ``m``. ``rollback()`` sau MỖI giao dịch, kể cả khi bước ném lỗi. Không ``commit()``."""
    try:
        candidates = await _read_only_step(session, enforcer, m)
    finally:
        await session.rollback()
    if m.year_ok is not True:
        return
    counts = dict.fromkeys(ROLES, 0)
    menu: Dict[str, Optional[bool]] = dict.fromkeys(ROLES, None)
    for user_id in candidates:
        try:
            role, shown = await _secretary_step(session, user_id, [r for r in ROLES if counts[r] == 0])
        finally:
            await session.rollback()
        if role is None:
            continue
        if counts[role] == 0:
            menu[role] = shown
        counts[role] += 1
    m.secretaries = counts
    m.menu = menu


async def kiem(session=None, enforcer=None) -> str:
    """Lõi của công cụ — tách khỏi ``main`` để ca kiểm gọi CÙNG tiến trình (phiên / enforcer do ca đưa vào). In các dòng
    kết quả, trả kết luận. Lỗi của bước đo ⇒ ``KHONG_KIEM_DUOC`` + stderr MỘT dòng ``LOI=<loai_loi_an_toan(lỗi)>`` (loại lỗi +
    mã đọc từ thuộc tính) — KHÔNG in thông điệp lỗi (có thể mang dữ liệu)."""
    if enforcer is None:
        enforcer = await _build_enforcer()
    fastapi_app.state.enforcer = enforcer
    own_session = session is None
    if own_session:
        session = database.AsyncSessionLocal()
    m = Measurement()
    try:
        await measure(session, enforcer, m)
    except Exception as exc:  # noqa: BLE001 — mọi lỗi của bước đo ⇒ không kiểm được; hết hạn tổng (BaseException) đi tiếp lên
        m.failed = True
        # Codex rà mã L3b SỬA-1: một dòng chẩn đoán — CHỈ loại lỗi + mã (SQLSTATE / ràng buộc đọc từ THUỘC TÍNH), qua hàm
        # che chung ``loai_loi_an_toan`` (không đọc ``str`` / ``args``); khoá tĩnh ``test_che_log_pii`` §6 nhận hàm này.
        print("LOI=%s" % loai_loi_an_toan(exc), file=sys.stderr, flush=True)
    finally:
        if own_session:
            await session.close()
    lines = output_lines(m)
    for line in lines:
        print(line)
    return lines[-1].split("=", 1)[1]


def _on_deadline(signum, frame):  # noqa: ARG001 — chữ ký bộ xử lý tín hiệu
    raise ToolDeadlineExceeded()


async def main() -> str:
    logging.getLogger().setLevel(logging.WARNING)
    try:
        return await kiem()
    finally:
        async with database.AsyncSessionLocal() as _ghi:
            async with _ghi.begin():
                await _ghi.execute(
                    text("UPDATE system_config SET updated_at = now() WHERE key = (SELECT min(key) FROM system_config)")
                )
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
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
    except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: mọi ngoại lệ (kể cả hết hạn tổng)
        with contextlib.suppress(Exception):
            print("KET_LUAN=%s" % UNVERIFIABLE, flush=True)
        thoat_cli_an_toan(_loi, ten="do_menu_thu_ky", bo_mo_ta=_chi_ten_lop)
    sys.exit(exit_code(ket_luan))
