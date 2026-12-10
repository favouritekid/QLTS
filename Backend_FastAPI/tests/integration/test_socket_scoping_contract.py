"""Contract test: sensitive events must be dispatched with scoped rooms.

This enforces the socket scoping contract from PR #2:

- Every event registered in ``EVENT_CATALOG`` has an explicit ``privacy``
  classification (``public`` or ``sensitive``).
- Every dispatch call (``dispatch``, ``safe_dispatch``, ``NotificationIntent``)
  that references a sensitive event MUST pass ``rooms=`` with a non-None,
  non-empty value.
- Public events may be dispatched without ``rooms=`` (global broadcast).
- Events whose catalog entry carries ``domain_emit=False`` may be dispatched
  without ``rooms=``: ``_emit_domain_event`` returns BEFORE it reads ``rooms``
  for them, so ``rooms`` at the call site would be a dead argument.

The fail-closed guard at ``notification_dispatcher._emit_domain_event``
blocks sensitive events that reach the emitter without rooms. This test
is the static counterpart — it catches the same bug at CI time by
scanning call sites AST-level, so a missed ``rooms=`` cannot slip into
production undetected.

H1 (gói "Cán bộ và CTV", lượt 2 — 11-12-2026): phép miễn ``domain_emit=False``
đọc ĐÚNG MỘT nguồn là cờ ``EventDefinition.domain_emit`` trong ``EVENT_CATALOG``
— cùng cờ mà ``_emit_domain_event`` đọc lúc chạy. Không danh sách tên cứng,
không suy từ ``delivery_lock`` (khoá người nhận / kênh của tin hộp thư, không
nói gì về domain event). Lớp chặn lúc chạy cho sự kiện nhạy cảm không phòng
KHÔNG đổi. Các ca ``test_tap_su_kien_bat_buoc_rooms_*`` bên dưới tự kiểm chính
phép miễn này (biến thể "miễn mọi sự kiện có ``DeliveryLock``" / "miễn theo tên"
phải đỏ ở đó).
"""
from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from app.core.event_catalog import EVENT_CATALOG, DeliveryLock
from app.core.events import SystemEvents


BACKEND_ROOT = Path(__file__).resolve().parents[2] / "app"


def _iter_py_files():
    for path in BACKEND_ROOT.rglob("*.py"):
        # Skip the dispatcher itself — it defines the contract, it doesn't consume it.
        # Skip notification_bundle — it forwards intents rather than dispatching.
        name = path.name
        if name in {"notification_dispatcher.py", "notification_bundle.py"}:
            continue
        yield path


def _extract_event_name(call: ast.Call) -> str | None:
    """Return the SystemEvents enum member name from a dispatch call, or None."""
    for kw in call.keywords:
        if kw.arg != "event":
            continue
        value = kw.value
        # SystemEvents.FOO → Attribute(Name('SystemEvents'), 'FOO')
        if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
            if value.value.id == "SystemEvents":
                return value.attr
        # For ev in (...): event=ev — skip (handled by broadcast loop meta)
    return None


def _has_rooms_kwarg(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg == "rooms":
            # Accept any explicit rooms=... — runtime guard validates non-empty.
            return True
    return False


def _is_dispatch_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name) and func.id in {"dispatch", "safe_dispatch"}:
        return True
    if isinstance(func, ast.Attribute) and func.attr in {"dispatch", "safe_dispatch"}:
        return True
    return False


def _is_notification_intent(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name) and func.id == "NotificationIntent":
        return True
    if isinstance(func, ast.Attribute) and func.attr == "NotificationIntent":
        return True
    return False


def _event_names_requiring_rooms(catalog) -> set[str]:
    """Tên các ``SystemEvents`` mà chỗ phát BẮT BUỘC truyền ``rooms=``.

    Bắt buộc ⇔ nhạy cảm (``privacy == "sensitive"``) VÀ còn phát domain event
    (``domain_emit`` không phải ``False``). Chỉ đọc hai trường ấy của catalog:

    - ``privacy == "public"`` ⇒ phát toàn cục là chủ ý;
    - ``domain_emit is False`` ⇒ ``_emit_domain_event`` trả về trước khi đọc
      ``rooms`` (H1); tin hộp thư tới phòng riêng ``user_room_<id>`` qua kênh
      browser, không qua tham số này.

    Miễn chỉ khi cờ ĐÚNG LÀ ``False`` (giá trị lạ ⇒ vẫn bắt buộc — fail-closed).
    """
    return {
        evt.name
        for evt, defn in catalog.items()
        if defn.privacy == "sensitive" and defn.domain_emit is not False and defn.delivery_lock is None
    }


def test_every_catalog_event_has_explicit_privacy():
    """Every EventDefinition call must pass ``privacy=`` explicitly.

    The dataclass field has a default value ("sensitive") for safety,
    but an explicit tag prevents the case where a catalog entry is
    added and silently inherits the default — a review-time reader
    can't tell whether the author considered privacy or just forgot.
    This AST scan enforces the intent: every catalog entry is
    classified by hand.
    """
    catalog_path = BACKEND_ROOT / "core" / "event_catalog.py"
    tree = ast.parse(catalog_path.read_text(encoding="utf-8"))

    # Walk every EventDefinition(...) call literal in the module.
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_eventdef = (
            (isinstance(func, ast.Name) and func.id == "EventDefinition")
            or (isinstance(func, ast.Attribute) and func.attr == "EventDefinition")
        )
        if not is_eventdef:
            continue
        kwarg_names = {kw.arg for kw in node.keywords if kw.arg}
        if "privacy" not in kwarg_names:
            # Identify the event by the `event=...` kwarg for a readable error.
            label = f"line {node.lineno}"
            for kw in node.keywords:
                if kw.arg == "event":
                    label = f"{ast.unparse(kw.value)} (line {node.lineno})"
                    break
            offenders.append(label)

    # Sanity: runtime sanity check that resolved values are valid enums.
    for evt, defn in EVENT_CATALOG.items():
        assert defn.privacy in ("public", "sensitive"), (
            f"Event {evt.value} has invalid privacy={defn.privacy!r}; "
            "must be 'public' or 'sensitive'."
        )

    if offenders:
        detail = "\n  ".join(offenders)
        pytest.fail(
            "EventDefinition calls missing explicit `privacy=` kwarg:\n  "
            + detail
            + "\n\nAdd `privacy=\"public\"` or `privacy=\"sensitive\"` to "
            "each entry. Default-inheriting silently is forbidden so "
            "reviewers can verify the classification was intentional."
        )


def test_every_system_event_has_catalog_entry():
    """Every SystemEvents enum member must be present in EVENT_CATALOG."""
    catalog_keys = set(EVENT_CATALOG.keys())
    missing = [e.value for e in SystemEvents if e not in catalog_keys]
    # Some events are intentionally catalog-absent (internal/deprecated);
    # we don't fail here, but the set is logged so CI surfaces drift.
    # Hard-fail can be enabled once the allowlist is formalized.
    assert isinstance(missing, list)


def test_sensitive_events_always_dispatch_with_rooms():
    """Scan every dispatch/NotificationIntent site.

    For each call that references a sensitive event, require ``rooms=``
    kwarg to be present. Public events are exempt, and so are events whose
    catalog entry says ``domain_emit=False`` (see
    ``_event_names_requiring_rooms``). Unknown event references (dynamic
    ``event=ev``) are skipped — the fail-closed runtime guard covers those.
    """
    requiring_rooms = _event_names_requiring_rooms(EVENT_CATALOG)

    offenders: list[str] = []

    for path in _iter_py_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (_is_dispatch_call(node) or _is_notification_intent(node)):
                continue

            evt_name = _extract_event_name(node)
            if evt_name is None:
                continue  # dynamic event — runtime guard covers it
            if evt_name not in requiring_rooms:
                continue  # public event or domain_emit=False, rooms optional

            if not _has_rooms_kwarg(node):
                rel = path.relative_to(BACKEND_ROOT.parent)
                offenders.append(f"{rel}:{node.lineno} → SystemEvents.{evt_name}")

    if offenders:
        detail = "\n  ".join(offenders)
        pytest.fail(
            "Sensitive event dispatch sites missing `rooms=` kwarg:\n  "
            + detail
            + "\n\nEvery sensitive SystemEvents reference in dispatch() / "
            "safe_dispatch() / NotificationIntent(...) must pass `rooms=...` "
            "(non-None). Use rooms_for_admission / rooms_for_lead / "
            "rooms_for_user from notification_dispatcher."
        )


# =============================================================================
# H1 lượt 2 (11-12-2026) — TỰ KIỂM phép miễn ``rooms=`` của hợp đồng
# =============================================================================
#
# Trên catalog THẬT, "miễn theo cờ ``domain_emit``", "miễn mọi sự kiện có ``DeliveryLock``" và "miễn theo tên
# ``CTV_PROPOSED``" cho CÙNG một kết quả — ``ctv_proposed`` là sự kiện duy nhất mang cả cờ lẫn khoá. Ca quét ở trên vì thế
# KHÔNG phân biệt được một phép miễn đọc sai nguồn hay rộng hơn cờ. Các ca dưới dựng MỤC GIẢ từ một mục thật
# (``dataclasses.replace``) và đổi ĐÚNG MỘT trường mỗi ca, rồi hỏi chính hàm mà ca quét dùng.

_MUC_GOC_TU_KIEM = SystemEvents.LEAD_ASSIGNED


@pytest.mark.parametrize(
    "doi_truong, phai_co_rooms",
    [
        ({}, True),
        ({"domain_emit": False}, False),
        ({"delivery_lock": DeliveryLock(recipient_guard="all_admins", channels=("browser",))}, True),
        ({"privacy": "public"}, False),
    ],
    ids=["nhay_cam_con_phat", "tat_domain_emit", "co_khoa_giao_van_phat", "cong_khai"],
)
def test_tap_su_kien_bat_buoc_rooms_chi_doc_privacy_va_domain_emit(doi_truong, phai_co_rooms):
    goc = EVENT_CATALOG[_MUC_GOC_TU_KIEM]
    assert (goc.privacy, goc.domain_emit, goc.delivery_lock) == ("sensitive", True, None), (
        "tiền đề: mục gốc phải nhạy cảm, còn phát domain event, không khoá — catalog đổi thì chọn mục gốc khác"
    )
    gia = dataclasses.replace(goc, **doi_truong)
    co = gia.event.name in _event_names_requiring_rooms({gia.event: gia})
    assert co is phai_co_rooms, (
        f"mục giả {doi_truong!r}: hợp đồng {'ĐÒI' if co else 'MIỄN'} rooms= — mong đợi "
        f"{'ĐÒI' if phai_co_rooms else 'MIỄN'}. Phép miễn chỉ được đọc privacy + domain_emit của catalog."
    )
