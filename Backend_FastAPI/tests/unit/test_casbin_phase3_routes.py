"""Phase 3 PR-3B Sub-3 — Casbin policy lock for multi-NV transition routes.

Tests the NEW allow rules on OFFICER + MANAGER templates that ship with
Sub-3, anchored against memory `pattern-change-impact-audit` to be
non-tautological: load the actual templates + in-memory Casbin enforcer +
assert enforce() decisions per (role, route, action) cell.

Routes under test (5 total):
- ``/api/v2/admissions/*/publish-result``   POST  — T6 manager allow
- ``/api/v2/admissions/*/waitlist-promote`` POST  — T10 manager allow
- ``/api/v2/admissions/*/waitlist-reject``  POST  — T11 manager allow
- ``/api/v2/admissions/*/choices``          GET   — officer + manager allow (read)
- ``/api/v2/admissions/*/publish-result``   GET   — officer + manager allow (read)

T17 ``/api/v2/admissions/*/admin-rollback`` POST is admin-only via
``require_admin`` dependency (FastAPI layer, NOT Casbin) — admin would be
denied here at Casbin level via diamond inheritance of accountant deny
(documented in ``test_casbin_b1_4x14_matrix.py:108-117``).

Accountant DENY rules from Phase 1 B1 (lines 319-324 in policy_templates)
still apply: accountant explicitly denied on these v2 routes.
"""
from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile

import casbin
import pytest

from app.casbin_config.policy_templates import (
    ACCOUNTANT_TEMPLATE,
    MANAGER_TEMPLATE,
    OFFICER_TEMPLATE,
    SYSTEM_ROLES,
    apply_template,
)
from app.core.constants import ROLE_INHERITANCE


REPO_BACKEND_ROOT = Path(__file__).resolve().parents[2]
AUTH_MODEL_PATH = REPO_BACKEND_ROOT / "auth_model.conf"


# Routes (object, action) parametrized for matrix
ROUTE_PUBLISH_POST = ("/api/v2/admissions/123/publish-result", "POST")
ROUTE_PROMOTE_POST = ("/api/v2/admissions/123/waitlist-promote", "POST")
ROUTE_REJECT_POST = ("/api/v2/admissions/123/waitlist-reject", "POST")
ROUTE_CHOICES_GET = ("/api/v2/admissions/123/choices", "GET")
ROUTE_PUBLISH_GET = ("/api/v2/admissions/123/publish-result", "GET")
# Phase 3 PR-3C Sub-3.5b — T17 admin-rollback route
ROUTE_ADMIN_ROLLBACK_POST = ("/api/v2/admissions/123/admin-rollback", "POST")


# ----------------------------------------------------------------------
# Template-level locks (cheap — no Casbin runtime)
# ----------------------------------------------------------------------


def test_manager_template_has_phase3_write_rules():
    """MANAGER_TEMPLATE must contain 3 NEW Phase 3 POST allow rules.

    Drift guard: if any rule renamed/removed without updating this
    test, fail loud — runtime enforce() would silently degrade.
    """
    rules = apply_template("manager", "role:manager")
    objects = {(r["object"], r["action"]) for r in rules}
    assert ("/api/v2/admissions/*/publish-result", "POST") in objects
    assert ("/api/v2/admissions/*/waitlist-promote", "POST") in objects
    assert ("/api/v2/admissions/*/waitlist-reject", "POST") in objects


def test_officer_template_has_phase3_read_rules():
    """OFFICER_TEMPLATE must contain 2 NEW Phase 3 GET allow rules
    (read-only view of choices + publish-result).
    """
    rules = apply_template("officer", "role:officer")
    objects = {(r["object"], r["action"]) for r in rules}
    assert ("/api/v2/admissions/*/choices", "GET") in objects
    assert ("/api/v2/admissions/*/publish-result", "GET") in objects


def test_accountant_phase3_deny_rules_still_present():
    """Phase 1 B1 accountant DENY rules MUST stay intact — Sub-3 only
    ADDS allow rules, never removes the deny side.
    """
    rules = apply_template("accountant", "role:accountant")
    deny_objects = {
        (r["object"], r["action"]) for r in rules if r.get("eft") == "deny"
    }
    assert ("/api/v2/admissions/*/publish-result", "POST") in deny_objects
    assert ("/api/v2/admissions/*/waitlist-promote", "POST") in deny_objects
    assert ("/api/v2/admissions/*/waitlist-reject", "POST") in deny_objects
    assert ("/api/v2/admissions/*/admin-rollback", "POST") in deny_objects


def test_phase3_routes_not_in_admin_template():
    """ADMIN_TEMPLATE uses wildcard `/* .*` — must NOT have explicit
    Phase 3 route entries (would be redundant). Admin routes are
    handled via `require_admin` FastAPI dependency, NOT Casbin allow.
    """
    rules = apply_template("admin", "role:admin")
    # Admin wildcard rule is the canonical entry
    admin_rules = [(r["object"], r["action"]) for r in rules]
    assert ("/*", ".*") in admin_rules
    # No explicit Phase 3 v2 route allow rule (would be redundant noise)
    phase3_explicit = [
        (obj, act) for obj, act in admin_rules
        if obj.startswith("/api/v2/admissions/") and act in ("POST", "GET")
    ]
    assert phase3_explicit == [], (
        f"Admin template should rely on wildcard `/*` for Phase 3 routes; "
        f"found explicit entries: {phase3_explicit}"
    )


def test_manager_template_has_payment_queue_read():
    """PR2 "Thu học phí": manager is a maker-checker CHECKER (verify/reject) →
    must be able to READ the verification queue (GET /api/payments → "Chờ duyệt"
    tab). Without this the workspace shows the tab but it 403s on click. Drift
    guard — pairs with the verify/reject grants.
    """
    rules = apply_template("manager", "role:manager")
    objects = {(r["object"], r["action"]) for r in rules}
    assert ("/api/payments", "GET") in objects               # queue list
    assert ("/api/payments/{id}/verify", "PUT") in objects    # checker action
    assert ("/api/payments/{id}/reject", "PUT") in objects


# ----------------------------------------------------------------------
# Enforce() runtime check via in-memory Casbin (manager + officer)
# ----------------------------------------------------------------------


def _build_enforcer_from_templates(roles_to_seed):
    """Build a Casbin Enforcer with policy + g rules loaded inline.

    Uses file model + StringAdapter via temp .csv to seed both p (policy)
    rules + g (grouping) rules so diamond inheritance applies.
    """
    # Build policy file content (CSV format: p, sub, obj, act, eft)
    lines = []
    for template_name, template_dict in roles_to_seed.items():
        role_subject = f"role:{template_name}"
        rules = apply_template(template_name, role_subject)
        for r in rules:
            eft = r.get("eft", "allow")
            lines.append(f"p, {r['subject']}, {r['object']}, {r['action']}, {eft}")

    # Diamond inheritance per Phase 1 B1 (admin → manager → officer; admin →
    # accountant → officer). Add only edges relevant to roles seeded.
    # For this test seed manager + officer + accountant — manager inherits
    # officer per the diamond.
    if "manager" in roles_to_seed and "officer" in roles_to_seed:
        lines.append("g, role:manager, role:officer")
    if "accountant" in roles_to_seed and "officer" in roles_to_seed:
        lines.append("g, role:accountant, role:officer")

    policy_text = "\n".join(lines) + "\n"
    tmp_policy = NamedTemporaryFile(
        mode="w", suffix=".csv", delete=False, encoding="utf-8"
    )
    tmp_policy.write(policy_text)
    tmp_policy.close()

    enforcer = casbin.Enforcer(str(AUTH_MODEL_PATH), tmp_policy.name)
    return enforcer


@pytest.fixture(scope="module")
def enforcer():
    """Enforcer loaded with manager + officer + accountant templates.

    Module-scoped because tests are read-only (.enforce() calls only, no
    add_policy/remove_policy mutations — confirmed by grep). Building the
    enforcer parses the model file + writes a tempfile policy + reloads —
    not free at 49 matrix cells × per-function rebuilds. B3 M4 fixture
    scope hardening (Tier B).
    """
    roles = {
        "manager": MANAGER_TEMPLATE,
        "officer": OFFICER_TEMPLATE,
        "accountant": ACCOUNTANT_TEMPLATE,
    }
    return _build_enforcer_from_templates(roles)


@pytest.mark.parametrize(
    "role,route,expected",
    [
        # Manager allow on 3 POST routes (T6/T10/T11)
        ("role:manager", ROUTE_PUBLISH_POST, True),
        ("role:manager", ROUTE_PROMOTE_POST, True),
        ("role:manager", ROUTE_REJECT_POST, True),
        # Manager inherits officer GET reads
        ("role:manager", ROUTE_CHOICES_GET, True),
        ("role:manager", ROUTE_PUBLISH_GET, True),
        # ⭐ Manager DENY admin-rollback (T17 admin-only, no manager allow + no inheritance reach)
        ("role:manager", ROUTE_ADMIN_ROLLBACK_POST, False),
        # Officer denied on POST (no allow rule, no inheritance reach)
        ("role:officer", ROUTE_PUBLISH_POST, False),
        ("role:officer", ROUTE_PROMOTE_POST, False),
        ("role:officer", ROUTE_REJECT_POST, False),
        # Officer allow on GET reads (NEW)
        ("role:officer", ROUTE_CHOICES_GET, True),
        ("role:officer", ROUTE_PUBLISH_GET, True),
        # ⭐ Officer DENY admin-rollback (no allow)
        ("role:officer", ROUTE_ADMIN_ROLLBACK_POST, False),
        # Accountant explicit DENY on 3 POST routes (Phase 1 B1)
        ("role:accountant", ROUTE_PUBLISH_POST, False),
        ("role:accountant", ROUTE_PROMOTE_POST, False),
        ("role:accountant", ROUTE_REJECT_POST, False),
        # Accountant inherits officer GET reads (per diamond)
        ("role:accountant", ROUTE_CHOICES_GET, True),
        ("role:accountant", ROUTE_PUBLISH_GET, True),
        # ⭐ Accountant explicit DENY admin-rollback (Phase 1 B1 line 324)
        ("role:accountant", ROUTE_ADMIN_ROLLBACK_POST, False),
    ],
)
def test_phase3_route_enforce_matrix(enforcer, role, route, expected):
    """Anchor matrix: 3 roles × 6 routes = 18 cells covering
    Phase 3 multi-NV transitions + reads + T17 admin-rollback.

    Manager: 3 POST allow + 2 GET inherit allow + admin-rollback DENY = 5 True / 1 False
    Officer: 3 POST deny (no allow) + 2 GET allow + admin-rollback DENY = 2 True / 4 False
    Accountant: 3 POST explicit deny + 2 GET inherit allow + admin-rollback explicit DENY = 2 True / 4 False

    Why admin-rollback DENIED for ALL non-admin roles: T17 admin-only via
    `require_admin` FastAPI dependency (NOT CasbinAuth). Casbin policy has
    accountant explicit DENY (Phase 1 B1) + zero allow rules for any role
    → all Casbin enforce checks return False. Admin uses `require_admin`
    BYPASSING Casbin entirely per memory `lead-active-user-casbin-pr4`.
    """
    obj, action = route
    result = enforcer.enforce(role, obj, action)
    assert result is expected, (
        f"Casbin enforce drift: ({role}, {obj}, {action}) expected "
        f"{expected}, got {result}"
    )


def test_payment_queue_read_enforce(enforcer):
    """PR2: runtime enforce — manager + accountant may READ the verification
    queue (GET /api/payments); officer (holds only the per-id read
    /api/payments/{id}, NOT the list) must STAY denied — proves the new manager
    grant does not leak to officer via keyMatch4 / inheritance.
    """
    assert enforcer.enforce("role:manager", "/api/payments", "GET") is True
    assert enforcer.enforce("role:accountant", "/api/payments", "GET") is True
    assert enforcer.enforce("role:officer", "/api/payments", "GET") is False
    # The per-payment detail read manager just gained also resolves at runtime.
    assert enforcer.enforce("role:manager", "/api/payments/42", "GET") is True


def test_appointments_accountant_deny_officer_manager_allow(enforcer):
    """/code-review finding — GET /api/leads/my/appointments returns lead
    name/phone + assigned-officer name. Officer (intended user) and manager
    (inherits officer, unit-scoped at service layer) may read; accountant —
    despite inheriting officer via `g, role:accountant, role:officer` — is
    BOUNCED by the explicit ACCOUNTANT_TEMPLATE deny (mirror the /api/leads
    accountant denies). Locks separation-of-duties for finance staff
    (migration apptacctdeny20260713).
    """
    route = "/api/leads/my/appointments"
    assert enforcer.enforce("role:officer", route, "GET") is True
    assert enforcer.enforce("role:manager", route, "GET") is True
    assert enforcer.enforce("role:accountant", route, "GET") is False


# ----------------------------------------------------------------------
# T17 admin-rollback — Casbin DENY for ALL roles via diamond inheritance
# ----------------------------------------------------------------------


def test_admin_rollback_casbin_denies_admin_via_diamond_inheritance():
    """⭐ Critical anchor: admin would ALSO be DENIED Casbin enforce on
    admin-rollback (via `g, role:admin, role:accountant` diamond → admin
    inherits accountant explicit deny). This PROVES T17 admin-rollback
    MUST use `require_admin` FastAPI dep, NOT CasbinAuth.

    Per memory `lead-active-user-casbin-pr4`: admin role uses require_admin
    direct gate which bypasses Casbin. If em ever swap admin-rollback gate
    from `require_admin` → `CasbinAuth`, admin would get 403 — this test
    would still pass (proving Casbin behavior) but the route would break
    for actual admins. Cross-ref `test_admin_rollback_uses_require_admin`
    trong test_phase3_pr3c_sub3_router_registration.py — that test locks
    the FastAPI dep wiring, this test locks Casbin enforce contract.

    Build enforcer với admin template + diamond edge (admin → accountant).
    """
    # Include admin template + accountant diamond inheritance
    from app.casbin_config.policy_templates import ADMIN_TEMPLATE
    roles = {
        "admin": ADMIN_TEMPLATE,
        "manager": MANAGER_TEMPLATE,
        "officer": OFFICER_TEMPLATE,
        "accountant": ACCOUNTANT_TEMPLATE,
    }
    # _build_enforcer_from_templates only adds manager→officer and
    # accountant→officer edges. For admin diamond, build manually.
    from tempfile import NamedTemporaryFile
    import casbin

    lines = []
    for template_name in roles:
        role_subject = f"role:{template_name}"
        rules = apply_template(template_name, role_subject)
        for r in rules:
            eft = r.get("eft", "allow")
            lines.append(f"p, {r['subject']}, {r['object']}, {r['action']}, {eft}")

    # Diamond inheritance (per Phase 1 B1 docstring lines 42-47)
    lines.append("g, role:manager, role:officer")
    lines.append("g, role:accountant, role:officer")
    lines.append("g, role:admin, role:manager")
    lines.append("g, role:admin, role:accountant")  # ← admin inherits accountant deny

    policy_text = "\n".join(lines) + "\n"
    tmp = NamedTemporaryFile(
        mode="w", suffix=".csv", delete=False, encoding="utf-8"
    )
    tmp.write(policy_text)
    tmp.close()

    enforcer = casbin.Enforcer(str(AUTH_MODEL_PATH), tmp.name)

    # Admin Casbin enforce → DENIED via diamond inheritance
    result = enforcer.enforce(
        "role:admin",
        "/api/v2/admissions/123/admin-rollback",
        "POST",
    )
    assert result is False, (
        "Admin Casbin enforce on admin-rollback should be DENIED (diamond "
        "inherits accountant explicit deny). If True, em conflated layers — "
        "admin allow rule may have been accidentally added. T17 admin-rollback "
        "MUST use require_admin FastAPI dep, NOT CasbinAuth."
    )


# ============================================================================
# PR-CO-4 (FU #115) — Choice CRUD route Casbin matrix anchor
# ============================================================================
#
# 4 PR-3D-B BE-1 routes × 4 roles = 16 cells. Locks the current Phase 3
# state-after-Sub-3 contract:
#
#   - OFFICER  ALLOW via direct rules (policy_templates.py:176, 185-188)
#   - MANAGER  ALLOW via diamond inheritance manager→officer
#   - ACCOUNTANT  DENY via explicit deny rules (policy_templates.py:346-349)
#   - ADMIN  DENY via diamond admin→accountant (Phase 4 cleanup tracked
#     as FU #113 in memory `phase3-pr3d-b-backlog`). The router still works
#     for admin because the choice CRUD endpoints use ``CasbinAuth`` —
#     admin uses admin-rollback or operator override flows, not direct
#     choice mutation. If FU #113 ever drops the diamond edge, this test
#     must flip to ``True`` for admin or be deleted.
#
# Non-tautological per memory ``pattern-change-impact-audit``: each cell
# asserts the EXACT enforce decision with the documented reason.

ROUTE_CHOICES_POST = ("/api/v2/admissions/123/choices", "POST")
ROUTE_CHOICE_DELETE = ("/api/v2/admissions/123/choices/456", "DELETE")
ROUTE_CHOICE_PATCH = ("/api/v2/admissions/123/choices/456", "PATCH")
ROUTE_CHOICE_SCORES_PATCH = (
    "/api/v2/admissions/123/choices/456/scores",
    "PATCH",
)


@pytest.fixture(scope="module")
def enforcer_with_admin_diamond():
    """Enforcer including ADMIN_TEMPLATE + full diamond inheritance.

    Distinct from the module-level ``enforcer`` fixture (manager+officer+
    accountant only) — choice CRUD matrix needs the admin diamond to
    verify FU #113 ``admin → accountant`` deny inheritance for all 4
    choice routes. Module-scoped (read-only enforcer) per B3 M4.
    """
    from app.casbin_config.policy_templates import ADMIN_TEMPLATE

    lines = []
    roles = {
        "admin": ADMIN_TEMPLATE,
        "manager": MANAGER_TEMPLATE,
        "officer": OFFICER_TEMPLATE,
        "accountant": ACCOUNTANT_TEMPLATE,
    }
    for template_name in roles:
        role_subject = f"role:{template_name}"
        rules = apply_template(template_name, role_subject)
        for r in rules:
            eft = r.get("eft", "allow")
            lines.append(f"p, {r['subject']}, {r['object']}, {r['action']}, {eft}")

    # Diamond inheritance per Phase 1 B1 docstring lines 42-47
    lines.append("g, role:manager, role:officer")
    lines.append("g, role:accountant, role:officer")
    lines.append("g, role:admin, role:manager")
    lines.append("g, role:admin, role:accountant")

    policy_text = "\n".join(lines) + "\n"
    tmp_policy = NamedTemporaryFile(
        mode="w", suffix=".csv", delete=False, encoding="utf-8"
    )
    tmp_policy.write(policy_text)
    tmp_policy.close()

    return casbin.Enforcer(str(AUTH_MODEL_PATH), tmp_policy.name)


@pytest.mark.parametrize(
    "role,route,expected,reason",
    [
        # ---- OFFICER: 4 ALLOW via direct rules ----
        ("role:officer", ROUTE_CHOICES_POST, True,
         "Officer direct allow (policy_templates.py:185)"),
        ("role:officer", ROUTE_CHOICE_DELETE, True,
         "Officer direct allow (policy_templates.py:186)"),
        ("role:officer", ROUTE_CHOICE_PATCH, True,
         "Officer direct allow (policy_templates.py:187)"),
        ("role:officer", ROUTE_CHOICE_SCORES_PATCH, True,
         "Officer direct allow (policy_templates.py:188)"),
        # ---- MANAGER: 4 ALLOW via diamond inheritance manager→officer ----
        ("role:manager", ROUTE_CHOICES_POST, True,
         "Manager inherits officer allow via diamond"),
        ("role:manager", ROUTE_CHOICE_DELETE, True,
         "Manager inherits officer allow via diamond"),
        ("role:manager", ROUTE_CHOICE_PATCH, True,
         "Manager inherits officer allow via diamond"),
        ("role:manager", ROUTE_CHOICE_SCORES_PATCH, True,
         "Manager inherits officer allow via diamond"),
        # ---- ACCOUNTANT: 4 explicit DENY override inherited allow ----
        ("role:accountant", ROUTE_CHOICES_POST, False,
         "Accountant explicit deny (policy_templates.py:346)"),
        ("role:accountant", ROUTE_CHOICE_DELETE, False,
         "Accountant explicit deny (policy_templates.py:347)"),
        ("role:accountant", ROUTE_CHOICE_PATCH, False,
         "Accountant explicit deny (policy_templates.py:348)"),
        ("role:accountant", ROUTE_CHOICE_SCORES_PATCH, False,
         "Accountant explicit deny (policy_templates.py:349)"),
        # ---- ADMIN: 4 DENY via diamond admin→accountant (FU #113 Phase 4) ----
        # Memory `lead-active-user-casbin-pr4`: admin diamond inherits
        # accountant explicit deny. Phase 4 cleanup will drop the
        # ``g, role:admin, role:accountant`` edge — when that lands this
        # row must flip to True. Until then, Casbin enforces the deny;
        # admin operators use admin-rollback flow + operator override
        # rather than direct choice mutation, so the broken-by-design
        # Casbin gate is acceptable production behaviour.
        ("role:admin", ROUTE_CHOICES_POST, False,
         "Admin DENY via diamond admin→accountant (FU #113 Phase 4)"),
        ("role:admin", ROUTE_CHOICE_DELETE, False,
         "Admin DENY via diamond admin→accountant (FU #113 Phase 4)"),
        ("role:admin", ROUTE_CHOICE_PATCH, False,
         "Admin DENY via diamond admin→accountant (FU #113 Phase 4)"),
        ("role:admin", ROUTE_CHOICE_SCORES_PATCH, False,
         "Admin DENY via diamond admin→accountant (FU #113 Phase 4)"),
    ],
)
def test_choice_crud_route_enforce_matrix(
    enforcer_with_admin_diamond, role, route, expected, reason
):
    """16-cell Casbin enforce anchor for PR-3D-B BE-1 choice CRUD routes.

    4 routes × 4 roles = 16 cells, each with documented expected reason.
    Drift any rule in ``policy_templates.py`` and this lock fires loud:

      - Drop accountant explicit deny → cell flips True → wrong (finance
        staff would gain choice mutation)
      - Drop diamond edge admin→accountant (FU #113) → admin cells flip
        True → correct, but this test must update
      - Move choice CRUD rule into manager-only template → officer cells
        flip False → wrong (PR-3D-B contract broken)
    """
    obj, action = route
    result = enforcer_with_admin_diamond.enforce(role, obj, action)
    assert result is expected, (
        f"Casbin enforce drift on choice CRUD: ({role}, {obj}, {action}) "
        f"expected {expected}, got {result}. Reason: {reason}"
    )


# ============================================================================
# Gói 403 chuông + lịch hẹn (quyết định owner 08-12) — khoá "mượn cờ"
# ============================================================================
#
# Giao diện ẩn ô lịch hẹn theo quyền menu "Danh sách lead" (``/leads``) và ẩn
# chuông + tuỳ chọn thông báo theo quyền menu "Thông báo của tôi"
# (``/notifications``) — nghĩa là giao diện MƯỢN hai cờ để suy ra hai quyền khác:
#
#   * GET /api/leads            <=>  GET /api/leads/my/appointments
#   * GET /api/notifications    <=>  GET /api/notifications/preferences
#
# Cái "mượn" chỉ đúng khi cặp quyền máy chủ đi CÙNG NHAU với MỌI vai hệ thống.
# Một vai được vế trái mà không được vế phải => giao diện hiện widget rồi nhận
# 403 (đúng lỗi gói này sinh ra để sửa); ngược lại => giao diện giấu nhầm một
# tính năng người đó được dùng. Cấp quyền máy chủ là việc của policy templates
# (tầng chủ sở hữu); các ca ở đây chỉ KHOÁ sự đi cùng nhau, không đổi quyền nào.
#
# Enforcer dựng từ ĐÚNG những gì khởi động nạp (``app/main.py``): mọi mẫu của
# ``SYSTEM_ROLES`` + các cạnh ``ROLE_INHERITANCE`` thật — không phải bản viết
# tay có thể trôi khỏi cái chạy thật (các fixture cũ ở đầu tệp chỉ nạp vài vai,
# và còn cạnh kim cương admin -> accountant đã bỏ).

ROUTE_LEADS_LIST = ("/api/leads", "GET")
ROUTE_MY_APPOINTMENTS = ("/api/leads/my/appointments", "GET")
ROUTE_NOTIFICATIONS_LIST = ("/api/notifications", "GET")
ROUTE_NOTIFICATION_PREFERENCES = ("/api/notifications/preferences", "GET")

# Bảng quyết định VIẾT TAY — neo độc lập với phép "đi cùng nhau": cả hai vế
# cùng lật thì phép đi-cùng-nhau vẫn xanh, còn bảng này đỏ.
# Cột: (leads, lịch hẹn, thông báo, tuỳ chọn thông báo).
#   admin / manager / officer: đủ cả bốn (owner 08-12: giữ lịch hẹn cho ba vai)
#   accountant : bị CHẶN leads + lịch hẹn (tách nhiệm vụ, deny tường minh);
#                thông báo + tuỳ chọn được
#   user       : chỉ thông báo + tuỳ chọn (BASIC_USER_TEMPLATE)
#   collaborator: không gì cả (chỉ /api/ctv/* + /api/profile)
MA_TRAN_LEADS_LICH_HEN_THONG_BAO = {
    "role:admin": (True, True, True, True),
    "role:manager": (True, True, True, True),
    "role:officer": (True, True, True, True),
    "role:accountant": (False, False, True, True),
    "role:user": (False, False, True, True),
    "role:collaborator": (False, False, False, False),
}


@pytest.fixture(scope="module")
def enforcer_he_thong(tmp_path_factory):
    """Enforcer dựng từ mọi mẫu của ``SYSTEM_ROLES`` + ``ROLE_INHERITANCE`` thật.

    Chỉ đọc (``enforce``) nên dùng phạm vi module. Tệp chính sách nằm trong
    thư mục tạm của pytest (tự dọn), khác các fixture cũ ở đầu tệp để lại
    ``NamedTemporaryFile(delete=False)``.
    """
    dong = []
    for vai in SYSTEM_ROLES:
        for rule in apply_template(vai["template_id"], vai["name"]):
            dong.append(
                f"p, {rule['subject']}, {rule['object']}, "
                f"{rule['action']}, {rule['eft']}"
            )
    # Cùng khuôn với ``app/main.py``: ("g", f"role:{con}", f"role:{cha}").
    for con, cha in ROLE_INHERITANCE:
        dong.append(f"g, role:{con}, role:{cha}")

    tep_chinh_sach = tmp_path_factory.mktemp("casbin_he_thong") / "chinh_sach.csv"
    tep_chinh_sach.write_text("\n".join(dong) + "\n", encoding="utf-8")
    return casbin.Enforcer(str(AUTH_MODEL_PATH), str(tep_chinh_sach))


SYSTEM_ROLE_NAMES = [vai["name"] for vai in SYSTEM_ROLES]


def test_ma_tran_viet_tay_phu_dung_sau_vai_he_thong():
    """Neo: bảng viết tay phải có ĐÚNG các vai của ``SYSTEM_ROLES``.

    Thêm / bỏ một vai hệ thống mà không quyết định bốn quyền của nó ở đây thì
    đỏ — thay vì lặng lẽ không ai canh.
    """
    assert sorted(MA_TRAN_LEADS_LICH_HEN_THONG_BAO) == sorted(SYSTEM_ROLE_NAMES)


@pytest.mark.parametrize("vai", SYSTEM_ROLE_NAMES)
def test_leads_va_lich_hen_di_cung_nhau(enforcer_he_thong, vai):
    """Giao diện ẩn ô lịch hẹn theo quyền menu ``/leads`` => máy chủ phải cho
    ``GET /api/leads/my/appointments`` đúng những vai được ``GET /api/leads``.
    """
    duoc_leads = enforcer_he_thong.enforce(vai, *ROUTE_LEADS_LIST)
    duoc_lich_hen = enforcer_he_thong.enforce(vai, *ROUTE_MY_APPOINTMENTS)
    assert duoc_leads is duoc_lich_hen, (
        f"{vai}: GET /api/leads={duoc_leads} nhưng "
        f"GET /api/leads/my/appointments={duoc_lich_hen} — cờ giao diện mượn "
        f"quyền leads để ẩn ô lịch hẹn nên hai quyền này phải đi cùng nhau"
    )


@pytest.mark.parametrize("vai", SYSTEM_ROLE_NAMES)
def test_thong_bao_va_tuy_chon_di_cung_nhau(enforcer_he_thong, vai):
    """Giao diện ẩn chuông + tuỳ chọn thông báo theo quyền menu
    ``/notifications`` => máy chủ phải cho ``GET /api/notifications/preferences``
    đúng những vai được ``GET /api/notifications``.
    """
    duoc_thong_bao = enforcer_he_thong.enforce(vai, *ROUTE_NOTIFICATIONS_LIST)
    duoc_tuy_chon = enforcer_he_thong.enforce(vai, *ROUTE_NOTIFICATION_PREFERENCES)
    assert duoc_thong_bao is duoc_tuy_chon, (
        f"{vai}: GET /api/notifications={duoc_thong_bao} nhưng "
        f"GET /api/notifications/preferences={duoc_tuy_chon} — cờ giao diện "
        f"mượn quyền thông báo để ẩn cả chuông lẫn tuỳ chọn nên hai quyền này "
        f"phải đi cùng nhau"
    )


@pytest.mark.parametrize("vai", SYSTEM_ROLE_NAMES)
def test_ma_tran_leads_lich_hen_thong_bao_viet_tay(enforcer_he_thong, vai):
    """Bảng quyết định viết tay (``MA_TRAN_LEADS_LICH_HEN_THONG_BAO``) khớp
    enforce thật của từng vai hệ thống — neo độc lập với phép đi-cùng-nhau.
    """
    mong_doi = MA_TRAN_LEADS_LICH_HEN_THONG_BAO[vai]
    thuc_te = (
        enforcer_he_thong.enforce(vai, *ROUTE_LEADS_LIST),
        enforcer_he_thong.enforce(vai, *ROUTE_MY_APPOINTMENTS),
        enforcer_he_thong.enforce(vai, *ROUTE_NOTIFICATIONS_LIST),
        enforcer_he_thong.enforce(vai, *ROUTE_NOTIFICATION_PREFERENCES),
    )
    assert thuc_te == mong_doi, (
        f"{vai}: (leads, lịch hẹn, thông báo, tuỳ chọn) "
        f"mong đợi {mong_doi}, thực tế {thuc_te}"
    )
