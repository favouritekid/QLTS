# app/main.py
import asyncio  # ✅ V5: Thêm import
import os  # ✅ Import os để check path
import uuid
from contextlib import asynccontextmanager
from pathlib import Path  # ✅ Import Path để tạo absolute path

import casbin
import socketio  # ✅ V5: Thêm import
import structlog
from casbin_async_sqlalchemy_adapter import Adapter as AsyncCasbinAdapter
from casbin_async_sqlalchemy_adapter import Base as CasbinBase
from fastapi import Depends, FastAPI, Request, Response, status  # ✅ V5: Thêm Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles  # ✅ Import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import database
from .celery_utils import celery_app
from .config import settings
from .database import engine as async_db_engine
from .database import redis_client as main_redis_client
from .database import check_security_redis, safe_redis_ping
from .database import AsyncSessionLocal  # For auto-sync templates
from .core.rate_limits import (  # ✅ MIGRATED: Use new centralized rate limits module
    configure_rate_limiting,
)
from .middleware.admission_freeze import AdmissionFreezeMiddleware  # ✅ T0-2 cold cutover freeze
from .middleware.csrf import CSRFMiddleware  # ✅ CSRF Protection
from .utils.redis_lock import init_redis_client, close_redis_client
from .routers import (
    accounting,  # ✅ FINANCE MODULE: Accounting Period Management
    administrative,  # ✅ PHASE 4: Administrative Nodes (Province/District/Ward)
    admission_config,  # ✅ PHASE 3: Admission Config + Scoring API
    admission_paths,  # ✅ PHASE 1: Admission Configuration Console
    council_documents,  # Lần xét tuyển GĐ1: kho mẫu + bộ văn bản Hội đồng
    council_documents_menu,  # Menu một nguồn L3a: API quyền mục "Văn bản Hội đồng"
    admission_review,  # Lần xét tuyển GĐ2: bảng chỉ tiêu năm / nhóm ngành (GĐ2-A)
    admission_review_secretary,  # Lần xét tuyển GĐ2-C C1: quyền "Thư ký Hội đồng" (Admin gán / thu hồi)
    admission_review_selection,  # Lần xét tuyển GĐ2-C C2: lựa chọn của Ban thư ký (xem / ghi)
    admin_v2_casbin,  # ✅ T0-5 cold cutover: admin-only Casbin reload endpoint
    admin_v2_admission_round,  # ✅ #184 Phase 2 v8.2 PR-2A v2: year-level rounds CRUD + bulk-create + extend
    admin_v2_path_subject_group,  # ✅ #184 Phase 2 v8.2 PR-2D: path-level subject group config + clone endpoint
    admission_reports,  # Weekly admission report (lead→admission→finance by ngành/officer)
    admin_priority_config,  # ✅ Q9 #07 PR3: priority KV/UT bonus configs per year + clone + seed TT 05/2021
    admin_vn_locality,  # ✅ Q9 #07 PR4: commune + high school CSV import + dropdown search
    admin_vn_school,  # PR-B: admin CRUD vn_school + KV assignment
    admin_thcs_school_mapping,  # GĐ2 L3: ghép tên trường THCS gõ tay (danh mục, không đóng băng)
    vn_school,  # ✅ Q9 #07 Phase D.0b: public school search (candidate FE)
    admin_v2_system_config,  # ✅ #184 PR-1D / phase1_13: admin runtime config
    admin_backfill,  # ✅ #184 Phase 3 PR-3D-B BE-2: admin backfill exception queue (Q-P3-09)
    admissions,  # ✅ NEW: Admission Profile workflow
    document_bulk_verify,  # GĐ1b: lô duyệt giấy (Quản lý / Admin)
    document_cross_review,  # GĐ1b: duyệt chéo tạm thời
    document_evidence,  # GĐ1b: tải tệp bằng chứng duyệt (K5)
    admissions_magic_link,  # ✅ PR-CO-2-BE / PR-3E: multi-action magic-link consume (4 actions)
    admissions_thcs_school_mapping,  # GĐ2 L3: áp ghép trường THCS vào lịch sử học (dưới /api/v2/admissions — bị đóng băng)
    admissions_v2,  # ✅ #184 Phase 3 PR-3C Sub-3.3: multi-NV choice-engine endpoints (publish-result T6)
    enrollment_letters,  # ✅ Giấy báo nhập học PDF (official issuance)
    auth,
    collaborators,  # ✅ CTV SYSTEM: Collaborator management + CTV self-service
    commissions,  # ✅ CTV PHASE 2: Commission management
    config_data, # ✅ NEW: Dynamic Config Data (Categories, Import)
    document_groups,  # ✅ PHASE A.3: DocumentGroup CRUD
    fees,  # ✅ FINANCE MODULE: Fee Calculation & Management
    finance_dashboard,  # ✅ FINANCE MODULE: Dashboard Statistics
    installment_plans,  # ✅ FINANCE MODULE: Installment Plans
    invoices,  # ✅ FINANCE MODULE: Invoice Lifecycle
    kpi_config,  # ✅ PHASE 5: KPI Configuration Admin
    kpi_planning,  # ✅ PHASE A6: KPI Planning Engine
    kpi_setup,  # ✅ KPI Setup: Coverage Dashboard
    leads,
    reopen_requests,  # ✅ Lead reopen Phase B: officer-request inbox
    meta,  # ✅ Public metadata (KPI catalog)
    navigation,  # Menu đồng bộ quyền L1: GET /api/me/navigation (mục menu người gọi được vào)
    monitoring,
    notification_consents,  # ✅ PHASE B7: Notification Consent management
    notification_delivery_ops,  # ✅ PHASE B8: Delivery ops admin API
    notification_preferences,
    notification_rules,  # ✅ PHASE 2.2: Notification Rules CRUD
    notification_templates,  # ✅ PHASE 3.1: Notification Templates CRUD
    notifications,
    officer,
    organization,
    overpayments,
    payments,  # ✅ FINANCE MODULE: Payment Processing
    pipeline,
    profile,
    public_admissions,  # ✅ Public admissions portal API
    public_leads,  # ✅ Public website lead intake (no auth, X-API-Key)
    refunds,
    security,  # ✅ LOGIN SECURITY: Phase 5 - User response flow
    sessions,
    sms_contacts,  # ✅ SMS MARKETING: contact groups & contacts (routes PR-2)
    sms_campaigns,  # ✅ SMS MARKETING: campaigns + build (routes PR-3)
    sms_export,  # ✅ SMS MARKETING: export Excel per carrier (routes PR-4)
    sms_reports,  # ✅ SMS MARKETING: reports/dashboard (routes PR-5)
    sms_public,  # ✅ SMS MARKETING: public landing + opt-out (routes PR-5)
    sms_shortlink,  # ✅ SMS MARKETING: /r/{code} resolver (routes PR-5)
    sms_consult,  # ✅ SMS MARKETING: consult officer (routes P2-3)
    users,
    zalo_webhooks,  # ✅ PHASE C1: Zalo webhook receiver
    zalo_bot_link,  # ✅ v5 Step 19: staff Zalo Bot link API
    zalo_bot_webhooks,  # ✅ v5 Step 18: Zalo Bot webhook receiver
)

# ✅ PHASE 2 COMPLETE: Import split admin routers
# Includes all 5 specialized routers (70 endpoints total):
# - users.py (16 endpoints)
# - roles.py (23 endpoints)
# - organization.py (12 endpoints) - PHASE 2B
# - config.py (5 endpoints) - PHASE 2B
# - pipeline.py (14 endpoints) - PHASE 2C
from .routers.admin import router as admin_router

# ✅ V5: Import SIO, LUA loader, và Prometheus
from .socket_manager import load_rate_limit_script, sio

# ✅ PHASE 1: Import centralized exception handler registration
from .middleware import register_exception_handlers

# === ✅ H12+M10: Sentry Error Tracking (auto-activates when SENTRY_DSN is set) ===
# MỘT nơi khởi tạo (F223): `app/core/sentry_init.py` — chặn thân request, biến cục bộ,
# breadcrumb, log thành sự kiện, chuỗi truy vấn, chữ của ngoại lệ trước khi gửi ra ngoài.
from app.core.sentry_init import init_sentry  # noqa: E402

init_sentry(
    settings.SENTRY_DSN, settings.APP_ENV, settings.SENTRY_TRACES_SAMPLE_RATE
)

# === Cấu hình log + che dữ liệu cá nhân/token (V6) ===
# MỘT tầng chủ sở hữu: `app/core/log_redaction.py`. Cùng một hàm được celery
# worker/beat gọi qua tín hiệu `setup_logging` (`app/celery_app.py`) — worker
# KHÔNG nạp module này. Nó dựng structlog (bộ che SAU `format_exc_info`), handler
# gốc có `RedactingFilter`, handler `LOG_FILE` (nếu đặt), hạ mức các logger ồn
# ào, trỏ `uvicorn.access`/`uvicorn.error` về handler gốc, và gắn filter cho
# access logger (gunicorn còn gắn lại trong `post_worker_init`).
from app.core.log_redaction import configure_logging  # noqa: E402

configure_logging("web")

# Logger chính của app (giờ là đồng bộ)
log = structlog.get_logger("app.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- LOGIC STARTUP ---
    log.info("--- FastAPI application startup ---", environment=settings.APP_ENV)

    try:
        # (Giữ nguyên logic Casbin)
        async with async_db_engine.begin() as conn:
            await conn.run_sync(CasbinBase.metadata.create_all)
        log.info("Casbin 'casbin_rule' table checked/created.")
        adapter = AsyncCasbinAdapter(async_db_engine)
        log.info(f"Casbin Adapter successfully initialized: Type={type(adapter)}")
        # ✅ FIX: Use absolute path to avoid working directory issues
        auth_model_path = Path(__file__).parent.parent / "auth_model.conf"
        log.info(f"Loading Casbin model from: {auth_model_path}")
        enforcer = casbin.AsyncEnforcer(str(auth_model_path), adapter)

        # B1 cold cutover gate: skip the initial load_policy() call when
        # RUN_CASBIN_LOAD_ON_STARTUP=false. Mirrors the two existing gates
        # in docker-entrypoint.sh (RUN_MIGRATIONS_ON_STARTUP +
        # RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP). Defensive default
        # (only the exact lowercase "false" skips; any other value runs
        # the load) preserves routine-deploy behavior. Use case:
        # cutover deploys the new 4-field auth_model.conf BEFORE the
        # manual backfill that sets `casbin_rule.v3='allow'` on the
        # 210 legacy rows; loading the enforcer against the un-backfilled
        # state would crash with `RuntimeError: invalid policy size`.
        # The cutover restart at T+3:15 unsets the flag and lifespan
        # re-runs load_policy() against the backfilled DB.
        casbin_load_flag = os.getenv("RUN_CASBIN_LOAD_ON_STARTUP", "true")
        if casbin_load_flag == "false":
            log.warning(
                "⏭️  Skipping enforcer.load_policy() — "
                "RUN_CASBIN_LOAD_ON_STARTUP=false (cold cutover). "
                "Casbin in-memory policy table is empty until a later "
                "restart with the flag unset / set to true."
            )
        else:
            # KHOA-MIEN: lượt nạp này chạy TRƯỚC dòng
            # `fastapi_app.state.enforcer = enforcer` ngay bên dưới, nên chưa
            # task nào chạm tới enforcer được — không có gì để loại trừ.
            await enforcer.load_policy()
            log.info("✅ Casbin AsyncEnforcer initialized and policies loaded.")
        fastapi_app.state.enforcer = enforcer

        # =========================================================================
        # POLICY INITIALIZATION (Phase 4 Fix)
        # Reference: AUTHORIZATION_DECISIONS.md Decision 14
        # =========================================================================
        #
        # ❌ DEPRECATED: Hardcoded fallback policies have been REMOVED
        # Policies are now SINGLE SOURCE OF TRUTH from:
        #   1. policy_templates.py (definition)
        #   2. Alembic migrations (seeding)
        #   3. casbin_rule table (runtime)
        #
        # If no policies exist:
        #   - PRODUCTION: Fail-fast (don't start with broken auth)
        #   - DEV/TEST: Add admin wildcard only (minimal bootstrap)
        #
        # B1 cold-cutover safety: when the load was skipped above
        # (RUN_CASBIN_LOAD_ON_STARTUP=false), `enforcer.get_policy()`
        # legitimately returns []. Without this guard, the production
        # fail-fast below would always fire on the cutover deploy at
        # T+1:00 and crash-loop the backend container — instead of
        # ``uvicorn ready`` (RUNBOOK §7.2 line 332-333). The
        # auto-seed / fail-fast block runs only when load was
        # attempted; if the gate skipped, defer empty-policy decisions
        # to the next restart at T+3:15 when the flag is flipped back.
        if casbin_load_flag != "false" and not enforcer.get_policy():
            if settings.APP_ENV == "production":
                log.critical(
                    "🚨 CRITICAL: No Casbin policies found in production! "
                    "This means migrations haven't been run. "
                    "Run: alembic upgrade head"
                )
                raise RuntimeError(
                    "Casbin policies not initialized. Run migrations: alembic upgrade head"
                )
            else:
                # DEV/TEST: Auto-seed from policy_templates.py (Single Source of Truth)
                from app.casbin_config.policy_templates import SYSTEM_ROLES, apply_template
                from app.services.casbin_service import CasbinPolicyService
                
                log.warning(
                    "⚠️ No policies found. Auto-seeding from policy_templates.py..."
                )
                
                # Create CasbinPolicyService for proper tracking column updates
                async with AsyncSessionLocal() as db_session:
                    casbin_service = CasbinPolicyService(db_session, enforcer)
                    
                    total_policies_added = 0
                    for role_config in SYSTEM_ROLES:
                        template_id = role_config.get("template_id")
                        role_name = role_config["name"]
                        
                        if template_id:
                            template_policies = apply_template(template_id, role_name)

                            # Convert to 4-tuples (subject, object, action, eft) for
                            # the batch operation. ``apply_template`` since B1 always
                            # populates ``eft`` (default "allow", explicit "deny" for
                            # accountant admission state-machine guards).
                            policies_tuples = [
                                (p["subject"], p["object"], p["action"], p["eft"])
                                for p in template_policies
                            ]

                            # Use add_policies_batch to properly fill tracking columns
                            batch_result = await casbin_service.add_policies_batch(
                                policies=policies_tuples,
                                validate=False,  # Skip validation for bootstrap
                                template_id=template_id,
                                applied_by=None  # System seed - no user
                            )
                            
                            total_policies_added += batch_result["added"]
                            log.info(
                                f"  ✓ Seeded {role_name} with {batch_result['added']} policies from template '{template_id}'"
                            )
                    
                    log.info(
                        f"✅ Bootstrap complete: Seeded {len(SYSTEM_ROLES)} system roles "
                        f"with {total_policies_added} total policies from policy_templates.py"
                    )

                    # =========================================================================
                    # SEED ROLE INHERITANCE (g-policies) - Tree Hierarchy
                    # =========================================================================
                    # Tree Hierarchy (Separation of Duties):
                    #
                    #                    ┌─────────┐
                    #                    │  Admin  │
                    #                    └────┬────┘
                    #                         │
                    #                    ┌────┴─────┐
                    #                    │ Manager  │
                    #                    └────┬─────┘
                    #                         │
                    #     ┌──────────────┬────┴────┐
                    #     │              │         │
                    # ┌───┴────┐  ┌──────┴────┐ (other officer-derived roles)
                    # │Officer │  │Accountant │
                    # └───┬────┘  └──────┬────┘
                    #     │              │
                    #     └──────┬───────┘
                    #            │
                    #       ┌────┴────┐
                    #       │  User   │
                    #       └─────────┘
                    #
                    # FIX 2026-05-15: removed `g, admin → accountant` diamond edge.
                    # Reason: admin already has wildcard ALLOW `/*.*` so the redundant
                    # inheritance only causes admin to inherit accountant DENY entries
                    # (admin-rollback, claim, request-revision, waitlist-promote) →
                    # admin gets unintended 403s on those endpoints. Tree shape preserves
                    # separation-of-duties (admin ≠ accountant in audit trail) while
                    # eliminating the inherited-DENY bug.
                    #
                    # Benefits:
                    # - Manager: User/Lead management (admission workflow)
                    # - Accountant: Finance operations (payments, invoices)
                    # - Manager does NOT inherit Accountant (separation of duties)
                    # - Admin inherits from Manager only; accountant DENYs no longer leak
                    #
                    # F154 (25-11): cạnh lấy từ MỘT nguồn ``ROLE_INHERITANCE`` (app/core/constants.py) — chính các cạnh
                    # ấy cũng là bảng cấp vai ``role_outranks`` của cổng quản lý người dùng. Thứ tự + giá trị y hệt
                    # danh sách viết tay cũ: officer→user, accountant→officer, manager→officer (KHÔNG accountant),
                    # admin→manager.
                    from app.core.constants import ROLE_INHERITANCE

                    role_inheritance = [
                        ("g", f"role:{child}", f"role:{parent}")
                        for child, parent in ROLE_INHERITANCE
                    ]
                    
                    from sqlalchemy import text
                    
                    # Ensure tracking columns exist (may be missing on clean schema
                    # where casbin_rule was created by the adapter, not Alembic)
                    await db_session.execute(text("""
                        DO $$ BEGIN
                            ALTER TABLE casbin_rule
                            ADD COLUMN IF NOT EXISTS template_id VARCHAR(50),
                            ADD COLUMN IF NOT EXISTS applied_at TIMESTAMP,
                            ADD COLUMN IF NOT EXISTS applied_by INTEGER;
                        EXCEPTION WHEN undefined_table THEN NULL;
                        END $$;
                    """))
                    await db_session.commit()

                    # Insert 'g' policies directly to ensure they exist
                    for ptype, child, parent in role_inheritance:
                        await db_session.execute(text("""
                            INSERT INTO casbin_rule (ptype, v0, v1, template_id, applied_at)
                            SELECT CAST(:ptype AS VARCHAR), CAST(:child AS VARCHAR), CAST(:parent AS VARCHAR), '_system_inheritance', NOW()
                            WHERE NOT EXISTS (
                                SELECT 1 FROM casbin_rule
                                WHERE ptype = CAST(:ptype AS VARCHAR) AND v0 = CAST(:child AS VARCHAR) AND v1 = CAST(:parent AS VARCHAR)
                            )
                        """), {"ptype": ptype, "child": child, "parent": parent})
                        
                    log.info(f"  ✓ Seeded {len(role_inheritance)} role inheritance rules")


                    # Commit tracking column updates to DB
                    # NOTE: Casbin adapter auto-commits policies, but tracking columns
                    # are updated via db_session which needs explicit commit
                    await db_session.commit()
                    log.info("✅ Tracking columns (template_id, applied_at, applied_by) persisted to database")

        # =========================================================================
        # AUTO-SYNC TEMPLATES (Phase 5: Drift Detection & Auto-Sync)
        # Reference: AUTHORIZATION_DECISIONS.md Decision 14
        # =========================================================================
        # After policies are loaded, check for drift from templates
        # DEV mode with AUTO_SYNC_TEMPLATES=True: auto-sync to fix drift
        # Otherwise: just log warnings for manual review
        #
        # Extended 2026-05-26: include APP_ENV=test so CI nightly-regression
        # gets the same drift auto-correction as local dev. Without this, a
        # fresh CI DB only has casbin_rule rows seeded by alembic migrations
        # (which lag policy_templates.py); officer hit 403 on
        # /api/pipeline/all + /api/notifications/preferences even though the
        # template grants them, because the alembic seed predates those
        # entries. Production explicitly stays opt-out per safety branch
        # below (line 458-462). R128 Q5 (03-12-2026): the manual POST
        # /api/admin/roles/sync-all-from-templates?dry_run=false is BLOCKED
        # outside an isolated test DB (casbin_template_resync_guard.py) — prod
        # policy changes go through migrations.
        if settings.AUTO_SYNC_TEMPLATES and settings.APP_ENV in {"development", "test"}:
            from app.services.casbin_service import CasbinPolicyService
            
            # Need a DB session for the service
            async with AsyncSessionLocal() as db_session:
                casbin_service = CasbinPolicyService(db_session, enforcer)
                
                drift_result = await casbin_service.detect_all_drift()
                roles_with_drift = drift_result["summary"]["roles_with_drift"]
                
                if roles_with_drift > 0:
                    log.warning(
                        f"⚠️ Drift detected in {roles_with_drift} roles. "
                        f"AUTO_SYNC_TEMPLATES is enabled, syncing now..."
                    )
                    
                    # Auto-sync in development mode
                    sync_result = await casbin_service.sync_all_roles_from_templates(dry_run=False)
                    
                    # Reload policies after sync — dưới lock chung.
                    # (Lượt `load_policy` ở đoạn khởi tạo phía trên KHÔNG cần
                    # lock: nó chạy TRƯỚC `fastapi_app.state.enforcer = ...`
                    # nên chưa task nào chạm tới enforcer được.)
                    from app.services.casbin_service import khoa_enforcer

                    async with khoa_enforcer(enforcer):
                        await enforcer.load_policy()
                    
                    log.info(
                        f"✅ Auto-sync complete: {sync_result['hint']}"
                    )
                else:
                    log.info("✅ No drift detected - all roles match their templates")
        elif settings.AUTO_SYNC_TEMPLATES and settings.APP_ENV == "production":
            log.warning(
                "⚠️ AUTO_SYNC_TEMPLATES is enabled but ignored in production. "
                "Template re-sync is blocked on production (R128 Q5, "
                "app/services/casbin_template_resync_guard.py) — add/remove "
                "casbin_rule rows by migration instead."
            )
        elif settings.AUTO_SYNC_TEMPLATES:
            # APP_ENV is some non-canonical value (e.g., 'staging', 'qa'). Auto-sync
            # is gated to {"development", "test"} only (see line 437 above) so
            # nothing fires here — log INFO so ops can diagnose why drift remains
            # uncorrected in this env.
            log.info(
                "AUTO_SYNC_TEMPLATES enabled but APP_ENV=%s is outside the "
                "auto-sync allowlist {development, test}; skipping. Use the "
                "manual admin endpoint if drift correction is desired.",
                settings.APP_ENV,
            )

    except Exception as e:
        log.critical(
            "❌ FAILED TO INITIALIZE OR CONFIGURE CASBIN ENFORCER!",
            error=str(e),
            exc_info=True,
        )
        # ✅ FIX: Re-raise to prevent app from starting without authorization
        raise

    # Rate limiter KHÔNG còn cấu hình ở đây — xem `configure_rate_limiting`
    # gọi ở module level bên dưới. Đăng ký exception handler trong lifespan
    # là vô hiệu: middleware stack đã được dựng (và đã copy bảng handler)
    # trước khi thân lifespan chạy.

    # --- Kiểm tra Redis ---
    # E2 (owner 26-11): Redis unreachable at startup is NOT fatal. The worker
    # comes up; every request that needs Redis-backed state answers the 503
    # family; Socket.IO stays refused until the supervisor below re-subscribes.
    # The lock client is lazy (no network) — initialise it unconditionally.
    init_redis_client()
    log.info("✅ Redis lock client initialized for student_code generation")
    try:
        # ``safe_redis_ping`` answers False on a connection error and raises on
        # an OPEN breaker; a blackholed Redis never answers ⇒ bounded wait.
        pong = await asyncio.wait_for(safe_redis_ping(), timeout=5.0)
        if pong:
            log.info("✅ Redis connection successful", response=pong)
            # ✅ CẢI TIẾN: Vấn đề #1 - Tải LUA script khi khởi động
            await load_rate_limit_script()
        else:
            log.error(
                "❌ REDIS UNREACHABLE on startup — starting DEGRADED (503 for"
                " Redis-backed requests, Socket.IO refused, auto-reconnect)"
            )
    except Exception as e:
        log.error(
            "❌ REDIS UNREACHABLE on startup — starting DEGRADED (503 for"
            " Redis-backed requests, Socket.IO refused, auto-reconnect)",
            error_type=type(e).__name__,
        )

    # D4b-1: Redis bảo mật (họ khoá phiên / thu hồi / MFA…). Cùng luật E2: KHÔNG chặn khởi động — đường xác thực tự
    # fail-closed 503 khi nó không trả lời. ``check_security_redis`` tự log (chưa tách ⇒ INFO; chính sách khác
    # ``noeviction`` ⇒ CRITICAL). Điều kiện R132-3 (thiếu biến ⇒ không khởi động) để lượt D4c — xem bàn giao D4b-1.
    try:
        await asyncio.wait_for(check_security_redis(), timeout=5.0)
    except Exception as e:
        log.error("❌ Redis bảo mật không kiểm được lúc khởi động", error_type=type(e).__name__)

    # === Server-side force-disconnect enforcement (per-worker, fail-CLOSED) ===
    # E2: ``start_socket_enforcement`` never raises because Redis is down. It
    # runs the readiness handshake (SUBSCRIBE first, register this worker as
    # live only AFTER it is listening, THEN consume — a command can never be
    # missed by a worker that is "live" but not subscribed), starts the
    # heartbeat thread, and returns the SUPERVISOR task. While the subscriber is
    # down this worker refuses Socket.IO and holds no socket (every local socket
    # cut); it re-subscribes by itself when Redis answers again. HTTP keeps
    # serving the whole time. See app/socket_manager.py (block above
    # ``FORCE_DISCONNECT_CHANNEL``).
    from .socket_manager import (
        password_change_watchdog,
        start_socket_enforcement,
    )

    fastapi_app.state._socket_dc_task = await start_socket_enforcement()

    def _socket_task_died(task: asyncio.Task):
        # The supervisor handles every Redis failure itself and never returns;
        # ending means a programming error ⇒ keep the pre-E2 fail-closed exit.
        if task.cancelled():
            return  # expected during graceful shutdown
        exc = task.exception()
        log.critical(
            "Force-disconnect supervisor died — exiting worker for Gunicorn restart",
            error_type=type(exc).__name__ if exc else "returned unexpectedly",
        )
        os._exit(1)

    fastapi_app.state._socket_dc_task.add_done_callback(_socket_task_died)

    # F134: the per-worker password-change watchdog — same supervision. It
    # raises only once the flags have been unreadable past its bound; exiting
    # the worker then drops every socket it holds (fail-closed).
    def _pwd_watchdog_died(task: asyncio.Task):
        if task.cancelled():
            return  # expected during graceful shutdown
        exc = task.exception()
        log.critical(
            "Password-change watchdog died — exiting worker for Gunicorn restart",
            error_type=type(exc).__name__ if exc else "returned unexpectedly",
        )
        os._exit(1)

    fastapi_app.state._pwd_watchdog_task = asyncio.create_task(
        password_change_watchdog()
    )
    fastapi_app.state._pwd_watchdog_task.add_done_callback(_pwd_watchdog_died)

    # --- Ứng dụng chạy ---
    yield

    # === ✅ CẢI TIẾN: Vấn đề #2 - Graceful Shutdown ===
    log.info("--- FastAPI application shutdown ---")

    try:
        # Thông báo cho tất cả client biết server sắp tắt
        await sio.emit(
            "server_shutdown",
            {"message": "Server is restarting. Please refresh in a moment."},
        )
        # Chờ 1 giây
        await asyncio.sleep(1)

        # ✅ SỬA LỖI: Lặp qua và ngắt kết nối từng client

        all_sids = []
        try:
            # SỬA: Lấy SIDs từ server Engine.IO (EIO)
            # `eio.sockets` là dict chứa các socket đang hoạt động
            all_sids = list(sio.eio.sockets.keys())  # <--- ĐÃ SỬA
        except Exception as e_get_sid:
            log.error("Failed to get SIDs for shutdown", error=str(e_get_sid))
            all_sids = []  # Đặt là list rỗng để bỏ qua bước disconnect

        if all_sids:
            log.info(f"Disconnecting {len(all_sids)} active socket clients...")
            for sid in all_sids:
                try:
                    # Ngắt kết nối từng client
                    await sio.disconnect(sid)
                except Exception as e_client:
                    # Log lỗi nếu không ngắt kết nối được 1 client, nhưng vẫn tiếp tục
                    log.warning(
                        f"Error disconnecting client {sid}", error=str(e_client)
                    )
            log.info("Socket.IO server connections closed gracefully")
        else:
            log.info("No active socket clients to disconnect.")

    except Exception as e:
        # Lỗi này giờ đây chỉ bắt các lỗi chung (ví dụ: lỗi khi emit)
        log.error("Error during Socket.IO shutdown", error=str(e))

    # Only AFTER this worker's sockets are disconnected do we stop enforcement:
    # cancel the consumer (cancelled()=True → no os._exit), stop the heartbeat
    # thread, and deregister. Order matters — deregistering before sockets are
    # closed would drop the worker from the ACK set while it still holds sockets.
    try:
        from .socket_manager import (
            deregister_socket_worker,
            stop_heartbeat_thread,
            stop_socket_enforcement_gate,
        )

        _dc = getattr(fastapi_app.state, "_socket_dc_task", None)
        if _dc is not None:
            _dc.cancel()
        _wd = getattr(fastapi_app.state, "_pwd_watchdog_task", None)
        if _wd is not None:
            _wd.cancel()
        stop_heartbeat_thread()
        # Bounded: Redis may be the reason we are shutting down (E2).
        await asyncio.wait_for(deregister_socket_worker(), timeout=3.0)
    except Exception as e_sock:
        log.error("Socket enforcement shutdown cleanup failed", error=str(e_sock))
    finally:
        try:
            stop_socket_enforcement_gate()
        except Exception:
            pass

    # Close Redis lock client
    try:
        await close_redis_client()
        log.info("✅ Redis lock client connection closed.")
    except Exception as e:
        log.error(
            "Error closing Redis lock client connection during shutdown.", error=str(e)
        )

    # Close main Redis client
    try:
        await main_redis_client.aclose()
        log.info("✅ Main Redis client connection closed.")
    except Exception as e:
        log.error(
            "Error closing main Redis client connection during shutdown.", error=str(e)
        )

    # D4b-1: đóng client Redis bảo mật khi đã tách (chưa tách ⇒ ``None``, không có gì để đóng).
    if database.security_redis_client is not None:
        try:
            await database.security_redis_client.aclose()
            log.info("✅ Security Redis client connection closed.")
        except Exception as e:
            log.error(
                "Error closing security Redis client connection during shutdown.",
                error_type=type(e).__name__,
            )


# === KHỞI TẠO APP ===
# NOTE: This creates the FastAPI app, but it will be wrapped with Socket.IO at the END of this file
# Do NOT use 'app' directly with uvicorn - it will be reassigned to the wrapped version
fastapi_app = FastAPI(
    title="QLTS Project API with FastAPI",
    description="API for managing leads, users, and system configurations.",
    version="1.0.0",
    lifespan=lifespan,
    # ✅ SECURITY: Disable API docs in production to prevent information disclosure
    docs_url="/docs" if settings.APP_ENV != "production" else None,
    redoc_url="/redoc" if settings.APP_ENV != "production" else None,
    openapi_url="/openapi.json" if settings.APP_ENV != "production" else None,
)


# ===============================================================
# === ✅ PHASE 1: EXCEPTION HANDLERS (Centralized) =============
# ===============================================================

# Register all custom exception handlers from middleware
# This replaces manual exception handler definitions with a centralized system
# See: app/middleware/exception_handlers.py for implementation
register_exception_handlers(fastapi_app)
log.info("✅ Custom exception handlers registered")

# Rate limiter: PHẢI ở module level, KHÔNG trong lifespan — Starlette dựng
# middleware stack (copy bảng exception handler) ngay ở scope lifespan, nên
# handler đăng ký trong thân lifespan không bao giờ được dùng. Trước khi sửa,
# 429 thật trả ``{"detail":"20 per 1 hour","error_code":"HTTP_429"}`` thay vì
# body của handler này.
if configure_rate_limiting(fastapi_app):
    log.info("SlowAPI rate limiter INITIALIZED for non-test environment.")
else:
    log.info("APP_ENV is 'test', skipping SlowAPI rate limiter setup.")


# ===============================================================
# === MIDDLEWARES =============================================
# ===============================================================


@fastapi_app.middleware("http")
async def request_id_tracking_middleware(request: Request, call_next):
    # (Giữ nguyên logic)
    structlog.contextvars.clear_contextvars()
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    structlog.contextvars.bind_contextvars(request_id=request_id)
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    structlog.contextvars.clear_contextvars()
    return response


# ===============================================================
# === CORS MIDDLEWARE (✅ SECURITY FIX: Prevent wildcard fallback)
# ===============================================================

# Validate CORS_ORIGINS at startup - fail-fast if misconfigured
_cors_origins = (
    [origin.strip() for origin in settings.CORS_ORIGINS.split(",")]
    if settings.CORS_ORIGINS
    else []
)

# 🔒 SECURITY: Fail-fast in production if wildcard or empty
if settings.APP_ENV == "production":
    if "*" in _cors_origins or not _cors_origins:
        log.critical(
            "🚨 CRITICAL SECURITY ERROR: CORS wildcard or empty origins not allowed in production!",
            cors_origins=settings.CORS_ORIGINS or "NOT SET",
            app_env=settings.APP_ENV,
        )
        raise RuntimeError(
            "CRITICAL SECURITY ERROR: CORS_ORIGINS environment variable must be set in production. "
            "Wildcard (*) origins are not allowed with credentials. "
            f"Current CORS_ORIGINS: {settings.CORS_ORIGINS or 'NOT SET'}. "
            "Set CORS_ORIGINS in your .env file (e.g., CORS_ORIGINS=https://app.example.com)"
        )

    # Additional check: Ensure all origins use HTTPS in production
    for origin in _cors_origins:
        if not origin.startswith("https://"):
            log.critical(
                "🚨 SECURITY ERROR: All CORS origins must use HTTPS in production",
                invalid_origin=origin,
            )
            raise RuntimeError(
                f"SECURITY ERROR: All CORS origins must use HTTPS in production. "
                f"Invalid origin: {origin}"
            )

    log.info("✅ CORS configuration validated for production", origins=_cors_origins)

# In development, default to localhost if not set
if settings.APP_ENV == "development" and not _cors_origins:
    _cors_origins = ["http://localhost:5173", "http://localhost:3000"]
    log.warning(
        "⚠️ CORS_ORIGINS not set in development. Using default localhost origins",
        default_origins=_cors_origins,
    )

# In test environment, allow test origins
if settings.APP_ENV == "test" and not _cors_origins:
    _cors_origins = ["http://testserver", "http://localhost"]
    log.info("Test environment: Using test CORS origins", origins=_cors_origins)

# ===============================================================
# === MIDDLEWARE STACK (Order matters! Last added = outermost = runs first)
# ===
# === Request flow: CORS → HTTPS Redirect → CSRF → App
# === Response flow: App → CSRF → HTTPS Redirect → CORS
# ===
# === CORS must be outermost so error responses from inner middleware
# === (e.g., CSRF 403) always include CORS headers.
# ===============================================================

# --- Layer 3 (innermost): CSRF Protection ---
# Validates X-CSRF-Token header for state-changing requests (POST/PUT/DELETE/PATCH)
# Token is set as a readable cookie on login, frontend sends it in headers
if settings.APP_ENV != "test":  # Disabled in tests by default
    fastapi_app.add_middleware(CSRFMiddleware)
    log.info("✅ CSRF protection middleware enabled")

# --- Layer 2.5: Admission cold-cutover freeze (T0-2) ---
# Sits inside CORS so 503 responses still carry CORS headers; outside CSRF so
# a frozen request short-circuits before CSRF state machine runs. Reads
# settings.ADMISSION_FROZEN per request (Settings itself is module-level).
fastapi_app.add_middleware(AdmissionFreezeMiddleware)
log.info("✅ Admission freeze middleware registered (T0-2 cold cutover)")

# --- Layer 2: HTTPS Redirect ---
# Removed: Nginx handles HTTPS redirect (301) at the edge.
# HTTPSRedirectMiddleware caused 307 loops for internal Docker traffic
# (frontend SSR, healthchecks) which doesn't go through Nginx.

# --- Layer 1 (outermost): CORS - MUST be last added ---
# Ensures ALL responses (including middleware errors) have CORS headers
fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Content-Disposition → let cross-origin JS read the download filename;
    # X-Enrollment-Letter-Id → the issued letter id returned by the PDF POST.
    # Location → the run URL of the review-session E6 202 response (GĐ2-B; the FE
    # cross-checks it against the body id — Codex FE-F3 F3-6).
    # (Without these, the dev FE at localhost:3000 calling the backend at
    # localhost:8000 cross-origin falls back to a generic filename and cannot
    # read the letter id / run location from the response.)
    expose_headers=["Set-Cookie", "Content-Disposition", "X-Enrollment-Letter-Id", "Location"],
)


# ===============================================================
# === SECURITY HEADERS MIDDLEWARE (✅ Enhanced with CSP)
# ===============================================================

@fastapi_app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add comprehensive security headers to all responses."""
    response = await call_next(request)

    # ✅ HSTS - Force HTTPS for 1 year
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains; preload"
    )

    # ✅ Prevent MIME sniffing
    response.headers["X-Content-Type-Options"] = "nosniff"

    # ✅ Prevent clickjacking
    response.headers["X-Frame-Options"] = "DENY"

    # ✅ XSS Protection (legacy browsers)
    response.headers["X-XSS-Protection"] = "1; mode=block"

    # ✅ NEW: Content Security Policy
    # Restrictive CSP for production, permissive for development
    if settings.APP_ENV == "production":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "  # Allow inline styles for admin UI
            "img-src 'self' data: https:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )
    else:
        # Development/test: permissive CSP that still prevents major attacks
        response.headers["Content-Security-Policy"] = (
            "default-src 'self' http://localhost:* http://127.0.0.1:*; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: http://localhost:* http://127.0.0.1:*; "
            "connect-src 'self' http://localhost:* http://127.0.0.1:* ws://localhost:* ws://127.0.0.1:*; "
            "frame-ancestors 'none'"
        )

    # ✅ Referrer Policy — global default. A sensitive route (token/URL in the
    # path: confirm-info, document download) may have already set a STRICTER
    # value (no-referrer); use setdefault so that route-level override wins
    # instead of being clobbered here (PR1 Commit 7).
    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )

    # ✅ Permissions Policy (restrict browser features)
    response.headers["Permissions-Policy"] = (
        "geolocation=(), microphone=(), camera=(), payment=()"
    )

    return response


# ===============================================================
# === ROUTERS ===================================================
# ===============================================================
# NOTE: Tags are defined in each router file, not here (to avoid duplicates in Swagger)

fastapi_app.include_router(auth.router, prefix="/api/auth")
fastapi_app.include_router(profile.router, prefix="/api/profile")
fastapi_app.include_router(users.router, prefix="/api/users")
fastapi_app.include_router(sessions.router, prefix="/api")
fastapi_app.include_router(notifications.router, prefix="/api/notifications")
fastapi_app.include_router(notification_preferences.router, prefix="/api/notifications")
fastapi_app.include_router(notification_rules.router, prefix="/api")  # ✅ PHASE 2.2: Admin-only notification rule management
fastapi_app.include_router(notification_templates.router, prefix="/api")  # ✅ PHASE 3.1: Admin-only template management
fastapi_app.include_router(notification_consents.router, prefix="/api")  # ✅ PHASE B7: Consent management
fastapi_app.include_router(notification_delivery_ops.router, prefix="/api")  # ✅ PHASE B8: Delivery ops
fastapi_app.include_router(zalo_webhooks.router)  # ✅ PHASE C1: Zalo webhooks (no auth, HMAC-verified)
fastapi_app.include_router(zalo_bot_webhooks.router)  # ✅ v5 Step 18: Zalo Bot webhook (shared-secret header)
fastapi_app.include_router(zalo_bot_link.router)  # ✅ v5 Step 19: Staff Zalo Bot link API
fastapi_app.include_router(leads.router, prefix="/api/leads")
fastapi_app.include_router(reopen_requests.router, prefix="/api/reopen-requests")
fastapi_app.include_router(collaborators.admin_router, prefix="/api")  # ✅ CTV: Admin/Manager CTV management
fastapi_app.include_router(collaborators.ctv_router, prefix="/api")  # ✅ CTV: Self-service endpoints
fastapi_app.include_router(collaborators.public_router, prefix="/api")  # ✅ CTV P2: Public self-registration (no auth)
fastapi_app.include_router(commissions.policy_router, prefix="/api")  # ✅ CTV P2: Commission policies (Admin)
fastapi_app.include_router(commissions.record_router, prefix="/api")  # ✅ CTV P2: Commission records (Admin)
fastapi_app.include_router(commissions.ctv_commission_router, prefix="/api")  # ✅ CTV P2: CTV commission view
# GĐ1b — BA router dưới /api/admissions PHẢI đứng TRƯỚC ``admissions.router``: route cũ có tham số đường dẫn (vd.
# ``POST /api/admissions/{profile_id}/reject``) khớp luôn ``/api/admissions/cross-review/reject`` và trả 422 (agent lô đo).
# Khoá bằng ``tests/api/test_gd1b_tich_hop_dang_ky.py`` trên app THẬT (không fixture tự đăng ký).
fastapi_app.include_router(document_bulk_verify.router, prefix="/api")
fastapi_app.include_router(document_cross_review.router, prefix="/api")
fastapi_app.include_router(document_evidence.router, prefix="/api")
fastapi_app.include_router(admissions.router, prefix="/api")  # ✅ Admission Profile workflow
fastapi_app.include_router(enrollment_letters.router, prefix="/api")  # ✅ Giấy báo nhập học PDF (official issuance)
fastapi_app.include_router(admissions_magic_link.router)  # ✅ PR-CO-2-BE / PR-3E: multi-action magic-link (router declares /api/v2/admissions/magic-link prefix)
# GĐ2 L3 — PHẢI đứng TRƯỚC ``admissions_v2.router`` (cùng tiền tố /api/v2/admissions; route có tham số đường dẫn của v2
# không được khớp nhầm /thcs-school-mapping/...).
fastapi_app.include_router(admissions_thcs_school_mapping.router)
fastapi_app.include_router(admissions_v2.router)  # ✅ #184 Phase 3 PR-3C: multi-NV choice-engine v2 (router declares /api/v2 prefix)
fastapi_app.include_router(admin_backfill.router)  # ✅ #184 Phase 3 PR-3D-B BE-2: admin backfill exception queue (router declares /api/v2/admin prefix)
fastapi_app.include_router(admission_config.router, prefix="/api")  # ✅ PHASE 3: Admission Config + Scoring
fastapi_app.include_router(admission_paths.router, prefix="/api")  # ✅ PHASE 1: Admission Configuration Console
fastapi_app.include_router(council_documents.router, prefix="/api")  # Văn bản Hội đồng (dưới /api/admission-config — bị đóng băng)
fastapi_app.include_router(council_documents_menu.router, prefix="/api")  # L3a: GET …/council-documents/menu-access (chỉ GET)
fastapi_app.include_router(admission_review.router, prefix="/api")  # GĐ2: bảng chỉ tiêu năm (dưới /api/admission-config — bị đóng băng)
fastapi_app.include_router(admission_review_secretary.router, prefix="/api")  # GĐ2-C C1: quyền Thư ký Hội đồng (dưới /api/admission-config — bị đóng băng)
fastapi_app.include_router(admission_review_selection.router, prefix="/api")  # GĐ2-C C2: lựa chọn của Ban thư ký (dưới /api/admission-config — bị đóng băng)
fastapi_app.include_router(admin_v2_casbin.router)  # ✅ T0-5: POST /api/v2/admin/casbin/reload (router declares full prefix)
fastapi_app.include_router(admin_v2_system_config.router)  # ✅ #184 PR-1D: GET/PATCH /api/v2/admin/system-config (router declares full prefix)
fastapi_app.include_router(admin_v2_admission_round.router)  # ✅ #184 Phase 2 v8.2 PR-2A v2: year-level rounds (router declares full prefix)
fastapi_app.include_router(admin_v2_path_subject_group.router)  # ✅ #184 Phase 2 v8.2 PR-2D: path-level subject group config + clone
fastapi_app.include_router(admission_reports.router)  # Weekly admission report (admin/manager read-only)
fastapi_app.include_router(admin_priority_config.router)  # ✅ Q9 #07 PR3: priority KV/UT configs (router declares full prefix)
fastapi_app.include_router(admin_vn_locality.admin_router)  # ✅ Q9 #07 PR4: admin commune CSV import
fastapi_app.include_router(admin_vn_school.admin_router)  # PR-B: admin vn_school + KV assignment CRUD
fastapi_app.include_router(admin_thcs_school_mapping.admin_router)  # GĐ2 L3: ghép tên trường THCS gõ tay
fastapi_app.include_router(vn_school.router)  # ✅ Q9 #07 Phase D.0b: public search (candidate FE dropdown)
fastapi_app.include_router(document_groups.router, prefix="/api")  # ✅ PHASE A.3: DocumentGroup CRUD
fastapi_app.include_router(config_data.router, prefix="/api") # ✅ NEW: Config Data
fastapi_app.include_router(administrative.router, prefix="/api")  # ✅ PHASE 4: Administrative address nodes
fastapi_app.include_router(pipeline.router, prefix="/api/pipeline")
fastapi_app.include_router(organization.router, prefix="/api")
fastapi_app.include_router(officer.router, prefix="/api")
fastapi_app.include_router(kpi_config.router)  # ✅ PHASE 5: KPI Configuration Admin
fastapi_app.include_router(kpi_planning.router)  # ✅ PHASE A6: KPI Planning Engine
fastapi_app.include_router(kpi_setup.router)  # ✅ KPI Setup: Coverage Dashboard
fastapi_app.include_router(meta.router)  # ✅ Public metadata (KPI catalog, no auth)
fastapi_app.include_router(navigation.router)  # Menu đồng bộ quyền L1 (router declares /api/me prefix; chỉ cần đăng nhập — R128 Q2)
fastapi_app.include_router(public_admissions.router)  # ✅ Public admissions portal (no auth)
fastapi_app.include_router(public_leads.router)  # ✅ Public website lead intake (no auth, X-API-Key)
# ✅ SMS MARKETING MODULE (Phase 1): router stubs wired in PR-1; routes filled PR-2..5.
# Mỗi router tự mang prefix (/api/sms, /api/public/sms) — shortlink không prefix (/r/{code}).
fastapi_app.include_router(sms_contacts.router)
fastapi_app.include_router(sms_campaigns.router)
fastapi_app.include_router(sms_export.router)
fastapi_app.include_router(sms_reports.router)
fastapi_app.include_router(sms_public.router)
fastapi_app.include_router(sms_shortlink.router)
fastapi_app.include_router(sms_consult.router)
fastapi_app.include_router(security.router, prefix="/api")  # ✅ LOGIN SECURITY: Phase 5
fastapi_app.include_router(monitoring.router, prefix="/api")
# ✅ FINANCE MODULE: Phase 4 - API Layer
fastapi_app.include_router(fees.router, prefix="/api")
fastapi_app.include_router(invoices.router, prefix="/api")
fastapi_app.include_router(payments.router, prefix="/api")
fastapi_app.include_router(refunds.router, prefix="/api")
fastapi_app.include_router(overpayments.router, prefix="/api")
fastapi_app.include_router(accounting.router, prefix="/api")
fastapi_app.include_router(finance_dashboard.router, prefix="/api")
fastapi_app.include_router(installment_plans.router, prefix="/api")

# ===============================================================
# === ADMIN ROUTERS (PHASE 2 COMPLETE) =========================
# ===============================================================

# ✅ SPLIT ADMIN ROUTERS - All 5 specialized routers (70 endpoints)
# Old monolithic admin.py (2,740 lines) has been completely replaced
fastapi_app.include_router(admin_router, prefix="/api")
# This provides:
#   PHASE 2A (39 endpoints):
#   - /api/admin/users/*       (16 endpoints - user management, sync, analytics)
#   - /api/admin/roles/*       (23 endpoints - policy/role management, Casbin)
#
#   PHASE 2B (17 endpoints):
#   - /api/admin/organization-units/* (4 endpoints)
#   - /api/admin/programs/*           (4 endpoints)
#   - /api/admin/offerings/*          (4 endpoints)
#   - /api/admin/assignment-config/*  (2 endpoints)
#   - /api/admin/skill-rules/*        (3 endpoints)
#
#   PHASE 2C (14 endpoints):
#   - /api/admin/pipeline-stages/*      (5 endpoints)
#   - /api/admin/consultation-statuses/* (5 endpoints)
#   - /api/admin/allowed-transitions/*  (3 endpoints)
#   - /api/admin/leads/*/revert-status  (1 endpoint)
# ===============================================================
# === STATIC FILES ==============================================
# ===============================================================

# Mount static files directory to serve avatars and other static content
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    fastapi_app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    log.info(f"✅ Static files mounted at /static from {STATIC_DIR}")
else:
    log.warning(f"⚠️ Static directory not found at {STATIC_DIR}")

# SECURITY (PR1 Commit 1 — A01/A02): the public StaticFiles mount for
# ``/uploads`` was REMOVED. Admission documents contain PII (CCCD, học bạ,
# priority evidence) and must never be served unauthenticated. They are now
# streamed through the authed, IDOR-scoped, audited endpoint
#   GET /api/admissions/{profile_id}/documents/{document_id}/download
# ``/static`` (avatars) stays public by design. The uploads directory itself
# is still created on demand by the upload service (os.makedirs), so no mount
# is needed here.


# === ✅ CẢI TIẾN: Vấn đề #4 - Thêm Metrics Endpoint ===
@fastapi_app.get("/metrics", tags=["Utilities"])
async def metrics():
    """Endpoint cho Prometheus cào (scrape) metrics."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ===============================================================
# === HEALTH CHECKS (Đã xóa `await` khỏi log) ================
# ===============================================================


@fastapi_app.get("/health", tags=["Utilities"])
async def health_check():
    """Kiểm tra API cơ bản — LIVENESS, cố ý KHÔNG hỏi Redis / CSDL (E2, owner 26-11).

    Đây là healthcheck của Docker và cổng ``up --wait`` của deploy. Khi Redis chết, backend vẫn SỐNG và phục vụ
    (yêu cầu cần Redis bị từ chối 503, Socket.IO tạm từ chối) ⇒ ``/health`` vẫn 200 là ĐÚNG: báo "unhealthy" chỉ
    làm deploy đỏ / container bị coi là hỏng trong khi tiến trình đang làm đúng việc fail-closed của nó, và không
    cứu được gì (Redis là service riêng, có healthcheck riêng). Trạng thái từng phụ thuộc xem ở ``/health/detailed``.
    """
    log.debug("Health check endpoint was reached.")  # ✅ SỬA LỖI: Xóa `await`
    return {"status": "ok", "detail": "Server is healthy and running!"}


@fastapi_app.get("/health/detailed", tags=["Utilities"])
async def detailed_health_check(db: AsyncSession = Depends(database.get_db)):
    """
    Kiểm tra sức khỏe chi tiết của API và các dịch vụ phụ thuộc.
    """
    # PR1 Commit 6 (A02 Security Misconfiguration / A09): the RESPONSE is
    # trimmed to a per-dependency up/down boolean — no exception class names,
    # worker counts, or other internal detail that would aid reconnaissance
    # from this public endpoint. Full diagnostics are still logged
    # server-side; the overall 503 on any failure is kept for external uptime
    # monitors. ``/health`` (the Docker/nginx healthcheck target) is unchanged.
    checks = {
        "api": {"status": "up"},
        "database": {"status": "down"},
        "redis_cache": {"status": "down"},
        "celery_broker": {"status": "down"},
    }
    is_healthy = True

    # 1. Database
    try:
        await db.execute(text("SELECT 1"))
        checks["database"]["status"] = "up"
    except Exception as e:
        is_healthy = False
        log.error("Health check failed (Database)", error=str(e))

    # 2. Redis — ``safe_redis_ping`` ANSWERS False on a connection error (it
    # raises only on an OPEN breaker): before E2 this branch reported "up"
    # while Redis was down. A blackholed Redis never answers ⇒ bounded wait.
    try:
        if not await asyncio.wait_for(safe_redis_ping(), timeout=2.0):
            raise RuntimeError("Redis ping did not succeed")
        checks["redis_cache"]["status"] = "up"
    except Exception as e:
        is_healthy = False
        log.error("Health check failed (Redis Cache)", error=str(e))

    # 2b. Redis bảo mật (D4b-1). Thân phản hồi công khai KHÔNG thêm khoá (R102): Redis bảo mật không trả lời ⇒ gộp vào
    # ``redis_cache`` = down + 503. Chính sách khác ``noeviction`` chỉ log CRITICAL (bên trong ``check_security_redis``).
    try:
        if not await asyncio.wait_for(check_security_redis(), timeout=2.0):
            raise RuntimeError("Security Redis check did not succeed")
    except Exception as e:
        is_healthy = False
        checks["redis_cache"]["status"] = "down"
        log.error("Health check failed (Security Redis)", error_type=type(e).__name__)

    # 3. Celery
    try:
        inspect = celery_app.control.inspect(timeout=1.0)
        active_workers = await run_in_threadpool(inspect.active)
        if active_workers:
            checks["celery_broker"]["status"] = "up"
        else:
            is_healthy = False
            log.warning("Health check: no active Celery workers found")
    except Exception as e:
        is_healthy = False
        log.error("Health check failed (Celery)", error=str(e))

    status_code = (
        status.HTTP_200_OK if is_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(status_code=status_code, content=checks)


# ===============================================================
# === ✅ FINAL STEP: WRAP FASTAPI APP WITH SOCKET.IO ===========
# ===============================================================

# IMPORTANT: This MUST be at the END of the file, after all routers and middlewares are registered
# The FastAPI app is wrapped inside Socket.IO ASGI application
# Uvicorn will load 'app', which points to the Socket.IO wrapped application

# Wrap FastAPI inside Socket.IO and export as 'app' for uvicorn
# This ensures 'uvicorn app.main:app' loads the correct ASGI application
app = socketio.ASGIApp(sio, fastapi_app)
