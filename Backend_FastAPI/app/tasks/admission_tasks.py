# app/tasks/admission_tasks.py
"""Admission Celery tasks — post-approval survey scheduler (Phase E).

Daily beat task that finds profiles approved ≥30 days ago and fires
APPLICATION_SURVEY_DUE so the Zalo channel (ZNS 426903) can deliver
the "Khảo sát dịch vụ tư vấn" template to the applicant's phone.

Dedupe is DB-side: ``admission_profile.survey_sent_at IS NULL`` is the
primary filter, updated in the same transaction as the dispatch so a
re-run within the same batch cycle cannot double-fire. ``tracking_id``
is persisted on the profile so the ``user_feedback`` webhook (E.5)
can correlate Zalo's echo back to the originating row.

Baseline cutoff (``settings.ADMISSION_SURVEY_BASELINE_DATE``) is there
to prevent a first-run flood on the entire back-catalogue of past
approvals. Set the env to the deploy date before enabling the beat
schedule in production.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import selectinload

from ..celery_app import celery_app
from .utils import run_async_task, task_db_session

# Trạng thái ĐÓNG BĂNG read-model (completion/readiness KHÔNG còn đổi) — sweep
# tính 1 lần (khi cached_derived_at NULL) rồi thôi. Mọi trạng thái KHÁC coi là
# "đang biến động" và refresh mỗi chu kỳ (an toàn: thà refresh thừa còn hơn để
# badge lệch — completion KHÔNG per-profile-pure nên không suy được từ 1 cột).
# CHỈ gồm state THỰC-SỰ-XONG + KHÔNG editable: 'enrolled' (đã nhập học; ghế
# thôi-học is_dropped VẪN status 'enrolled' nên đã phủ) + 'withdrawn'. KHÔNG
# đóng băng 'rejected'/'revision_requested' vì chúng CÒN editable (edit gate
# admission_service.py) → completion đổi tại chỗ, phải re-sweep. ('dropped' KHÔNG
# phải giá trị status hợp lệ — đã bỏ khỏi tuple: entry chết.)
_DERIVED_FROZEN_STATUSES = ("enrolled", "withdrawn")
# Trần mỗi lần chạy — sweep round-robin theo cached_derived_at cũ nhất (NULLS
# FIRST = backfill trước). ⚠️ Độ tươi THỰC của read-model = ceil(N_non_frozen /
# batch) × 5' — KHÔNG phải "≤ 1 chu kỳ" (mỗi cycle chỉ chạm tối đa `batch` hàng).
# Prod hiện ~478 non-frozen → 1000 phủ hết trong 1 cycle. Khi N_non_frozen vượt
# batch (mùa cao điểm) độ trễ tăng tuyến tính → cân nhắc tăng batch hoặc rút chu kỳ.
_DERIVED_SWEEP_BATCH = 1000


@celery_app.task(
    name="check_admission_surveys_due_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=180,
)
def check_admission_surveys_due_task(self):
    """Daily Celery Beat task: dispatch APPLICATION_SURVEY_DUE for
    profiles approved ≥30 days ago and not yet surveyed.

    Per-profile savepoint so one payload-resolution failure does not
    block the batch. Returns a summary dict that callers can log.
    """
    task_name = "check_admission_surveys_due_task"
    task_log = logging.getLogger(task_name)

    # Canonical heartbeat log so ops can grep
    # ``event=admission_survey_heartbeat`` (alongside ``phase=start|end|
    # skipped_disabled``) to confirm the task fired today and audit the
    # rollout flag without parsing free-form text. Missing a "start"
    # entry in any 25h window means beat or worker stopped firing.
    from ..config import settings as _settings_for_log
    task_log.info(
        "admission_survey_due heartbeat: start",
        extra={
            "event": "admission_survey_heartbeat",
            "phase": "start",
            "enabled": _settings_for_log.ADMISSION_SURVEY_ENABLED,
            "baseline_date": _settings_for_log.ADMISSION_SURVEY_BASELINE_DATE or None,
            "batch_size": _settings_for_log.ADMISSION_SURVEY_BATCH_SIZE,
        },
    )

    async def _run() -> dict:
        from ..config import settings
        from ..core.events import SystemEvents
        from ..models import AdmissionProfile
        from ..models.lead import Lead
        from ..models.program_offering import ProgramOffering
        from ..services import notification_dispatcher
        from ..services.notification_payloads import EventPayload
        from ..utils.admission_status import ADMITTED_LIKE_STATUSES

        result = {"checked": 0, "sent": 0, "failed": 0, "skipped_no_phone": 0}

        # Rollout gate — beat schedule stays registered (so /the next deploy
        # can't silently drop it) but the task is an early-return until ops
        # flips ENABLED=true. Two-step rollout: set BASELINE_DATE first, then
        # flip this flag, so a stale env or misconfigured baseline can't
        # flood the past catalogue on first run.
        if not settings.ADMISSION_SURVEY_ENABLED:
            task_log.info(
                "admission_survey_due heartbeat: skipped_disabled",
                extra={
                    "event": "admission_survey_heartbeat",
                    "phase": "skipped_disabled",
                },
            )
            return result

        post_commit_callbacks = []

        cutoff_now = datetime.now(timezone.utc)
        due_before = cutoff_now - timedelta(days=30)

        baseline: Optional[datetime] = None
        if settings.ADMISSION_SURVEY_BASELINE_DATE:
            try:
                baseline = datetime.fromisoformat(
                    settings.ADMISSION_SURVEY_BASELINE_DATE
                ).replace(tzinfo=timezone.utc)
            except ValueError:
                task_log.warning(
                    "ADMISSION_SURVEY_BASELINE_DATE is not ISO-8601, ignoring",
                    extra={"value": settings.ADMISSION_SURVEY_BASELINE_DATE},
                )

        async with task_db_session() as session:
            # ``ADMITTED_LIKE_STATUSES`` covers legacy ``approved`` /
            # ``overridden`` and choice-engine ``admitted``. ``in_`` accepts
            # the helper's frozenset directly. ``approved_at`` stays the
            # eligibility timestamp regardless of which path landed the
            # status; the choice-engine T7 transition reuses this column
            # per PLAN.
            conditions = [
                AdmissionProfile.status.in_(ADMITTED_LIKE_STATUSES),
                AdmissionProfile.approved_at.isnot(None),
                AdmissionProfile.approved_at <= due_before,
                AdmissionProfile.survey_sent_at.is_(None),
            ]
            if baseline is not None:
                conditions.append(AdmissionProfile.approved_at >= baseline)

            query = (
                select(AdmissionProfile)
                .options(
                    # Eager-load the lead → offering → program chain so the
                    # payload builder stays pure (never touches relationships).
                    selectinload(AdmissionProfile.lead)
                    .selectinload(Lead.offering)
                    .selectinload(ProgramOffering.program),
                )
                .where(and_(*conditions))
                .order_by(AdmissionProfile.approved_at.asc())
                .limit(settings.ADMISSION_SURVEY_BATCH_SIZE)
            )

            profiles = (await session.execute(query)).scalars().all()
            result["checked"] = len(profiles)

            for profile in profiles:
                # Real savepoint per profile — if dispatch or flush throws a
                # DB error, the nested transaction rolls back and the outer
                # transaction stays clean so the batch continues. Without
                # this, a single failed row poisons the session and the
                # final commit() would take the whole batch down with it.
                try:
                    async with session.begin_nested():
                        lead = profile.lead
                        if not lead or not getattr(lead, "phone", None):
                            # No phone = Zalo delivery impossible. Mark as
                            # sent_at=now to drop out of future scans — a
                            # daily re-scan never fixes a missing phone, and
                            # tracking_id stays NULL so the webhook never
                            # tries to map a nonexistent delivery.
                            profile.survey_sent_at = cutoff_now
                            result["skipped_no_phone"] += 1
                            continue

                        # Resolve program name upstream so the builder receives
                        # primitives only.
                        program_name = None
                        offering = getattr(lead, "offering", None)
                        if offering is not None:
                            program = getattr(offering, "program", None)
                            if program is not None:
                                program_name = getattr(program, "name", None)

                        tracking_id = f"survey_{uuid.uuid4().hex[:16]}"

                        # NOTE (2026-04-20): admission_profile lacks a
                        # dedicated submitted_at column — transition
                        # draft→submitted is only captured in
                        # entity_audit_log. Using created_at as proxy here
                        # is close enough for the Zalo display slot (gap
                        # between draft creation and submit is typically
                        # <1 day) and avoids a second hot-path query per
                        # scheduler row.
                        submitted_ref = getattr(profile, "created_at", None)

                        _, notif_cb = await notification_dispatcher.dispatch(
                            db=session,
                            event=SystemEvents.APPLICATION_SURVEY_DUE,
                            payload=EventPayload.for_application_survey_due(
                                profile,
                                lead_id=lead.id,
                                full_name=getattr(lead, "full_name", None)
                                or getattr(profile, "full_name", None),
                                program_name=program_name,
                                submitted_at=submitted_ref,
                                tracking_id=tracking_id,
                            ),
                            rooms=notification_dispatcher.rooms_for_admission(profile),
                        )
                        if notif_cb:
                            post_commit_callbacks.append(notif_cb)

                        profile.survey_sent_at = cutoff_now
                        profile.survey_tracking_id = tracking_id
                        result["sent"] += 1

                except Exception:
                    task_log.exception(
                        "Failed to dispatch survey for profile %s", profile.id
                    )
                    result["failed"] += 1

            await session.commit()
            for cb in post_commit_callbacks:
                try:
                    await cb()
                except Exception:
                    task_log.exception("post_commit callback failed")

        return result

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["checked", "sent", "failed", "skipped_no_phone"],
    )

    # ``outcome`` is the queryable bit, derived from ``sent`` (not
    # ``checked``), so a run that scanned profiles but couldn't actually
    # dispatch any (all missing phone, or dispatch errored) does NOT
    # masquerade as a successful send day.
    #   - "dispatched": at least one row reached the dispatcher
    #   - "idle":       eligibility window was empty (expected during the
    #                   first ~30 days after baseline)
    #   - "no_send":    rows scanned but every one was either skipped for
    #                   missing phone or threw during dispatch — drill in
    #                   via ``failed`` / ``skipped_no_phone`` in the same
    #                   line. Distinct from "idle" so ops alerting can
    #                   page on a Phase-E warm-up regression without
    #                   confusing it with the normal pre-30d quiet days.
    if result["sent"] > 0:
        outcome = "dispatched"
    elif result["checked"] == 0:
        outcome = "idle"
    else:
        outcome = "no_send"
    task_log.info(
        "admission_survey_due heartbeat: end (%s)",
        outcome,
        extra={
            "event": "admission_survey_heartbeat",
            "phase": "end",
            "outcome": outcome,
            "checked": result["checked"],
            "sent": result["sent"],
            "failed": result["failed"],
            "skipped_no_phone": result["skipped_no_phone"],
        },
    )
    return result


# =============================================================================
# ADM-028 (2026-04-29): magic-link confirmation reminder beat
# =============================================================================
#
# Two reminder windows: ~24h and ~6h before token expiry. Per-token
# dedupe via ``reminder_24h_sent_at`` / ``reminder_6h_sent_at`` columns.
# Beat fires every 30 min so the worst-case lag between "applicant
# crosses the 24h boundary" and "applicant gets the reminder" is 30
# minutes — acceptable for a 7-day token.
#
# Eligibility filter (both windows):
#   * confirmed_at IS NULL  → token still pending
#   * locked_at IS NULL     → not hard-locked (no reminder for locked)
#   * expires_at > now()    → not expired (no reminder for stale)
# Plus per-window:
#   * expires_at - now() <= window_seconds
#   * reminder_<window>_sent_at IS NULL
#
# Failure isolation: per-token ``begin_nested`` savepoint so a single
# missing email/phone does not poison the batch.


@celery_app.task(
    name="check_admission_confirmation_reminders_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=180,
)
def check_admission_confirmation_reminders_task(self):
    """Scan unconfirmed magic-link tokens approaching expiry; fire
    24h / 6h reminder events with idempotent dedupe markers.
    """
    task_name = "check_admission_confirmation_reminders_task"
    task_log = logging.getLogger(task_name)

    task_log.info(
        "magic_link_reminder heartbeat: start",
        extra={"event": "magic_link_reminder_heartbeat", "phase": "start"},
    )

    async def _run() -> dict:
        from ..config import settings
        from ..core.events import SystemEvents
        from ..models import (
            AdmissionConfirmationToken,
            NotificationAction,
            NotificationRule,
        )
        from ..models.lead import Lead
        from ..models.admission import AdmissionProfile as _ProfileModel
        from ..services import notification_dispatcher
        from ..services.notification_dispatcher import rooms_for_admission

        result = {
            "checked": 0,
            "sent_24h": 0,
            "sent_6h": 0,
            "failed": 0,
            "skipped_no_email_phone": 0,
            "skipped_unconfigured": 0,
        }

        post_commit_callbacks = []
        now = datetime.now(timezone.utc)
        window_24h = now + timedelta(hours=24)
        window_6h = now + timedelta(hours=6)

        async def _delivery_configured(
            session, event_value: str
        ) -> bool:
            """ADM-028 review (P2): a rule is only useful for these
            applicant-only reminders if it has at least one enabled
            action with ``config.external_resolver = 'lead_contact'``.
            Without that, ``dispatch()`` resolves to zero internal
            recipients and zero external deliveries — but the task
            previously stamped ``reminder_*_sent_at`` anyway, locking
            the token out of future retries even after ops finally
            wired the rule.

            Pre-flight check at task start so the gate is one query
            per scan, not per token.
            """
            rule = (
                await session.execute(
                    select(NotificationRule).where(
                        NotificationRule.event == event_value,
                        NotificationRule.enabled.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if rule is None:
                return False
            actions = (
                await session.execute(
                    select(NotificationAction).where(
                        NotificationAction.rule_id == rule.id
                    )
                )
            ).scalars().all()
            for action in actions:
                config = action.config or {}
                if config.get("external_resolver") == "lead_contact":
                    return True
            return False

        async with task_db_session() as session:
            # P2 review: gate the whole scan on rule configuration.
            # Without ``lead_contact`` action, the dispatch is a no-op
            # and stamping reminder_*_sent_at would silently consume
            # the only retry window the token has.
            cfg_24h = await _delivery_configured(
                session, SystemEvents.ADMISSION_CONFIRMATION_REMINDER_24H.value
            )
            cfg_6h = await _delivery_configured(
                session, SystemEvents.ADMISSION_CONFIRMATION_REMINDER_6H.value
            )
            if not cfg_24h and not cfg_6h:
                task_log.warning(
                    "magic_link_reminder: no rule with lead_contact "
                    "external resolver configured — skipping scan",
                    extra={
                        "event": "magic_link_reminder_heartbeat",
                        "phase": "skipped_unconfigured",
                    },
                )
                # Don't even fetch tokens; nothing to do.
                return result
            # One scan covers both windows — partial index
            # ``ix_admission_confirmation_token_reminder_scan`` keeps it
            # cheap. Per-token branch picks 6h vs 24h vs both.
            base_conditions = [
                AdmissionConfirmationToken.confirmed_at.is_(None),
                AdmissionConfirmationToken.locked_at.is_(None),
                AdmissionConfirmationToken.expires_at > now,
                AdmissionConfirmationToken.expires_at <= window_24h,
            ]
            query = (
                select(AdmissionConfirmationToken)
                .options(
                    selectinload(AdmissionConfirmationToken.profile)
                    .selectinload(_ProfileModel.lead)
                )
                .where(and_(*base_conditions))
                .order_by(AdmissionConfirmationToken.expires_at.asc())
                .limit(500)
            )
            tokens = (await session.execute(query)).scalars().all()
            result["checked"] = len(tokens)

            for token in tokens:
                try:
                    async with session.begin_nested():
                        profile = token.profile
                        if profile is None or profile.lead is None:
                            result["skipped_no_email_phone"] += 1
                            continue
                        lead = profile.lead
                        if not (lead.email or getattr(lead, "phone", None)):
                            # Without contact channels there's no way to
                            # deliver the reminder. Mark BOTH windows
                            # consumed so the token drops out of future
                            # scans — operator has the dashboard if they
                            # want to chase manually.
                            token.reminder_24h_sent_at = now
                            token.reminder_6h_sent_at = now
                            result["skipped_no_email_phone"] += 1
                            continue

                        # Decide which window(s) to fire. Both can fire
                        # in one tick when the token was issued <6h
                        # before expiry — just dispatch them as two
                        # discrete events, each with its own dedupe.
                        in_6h_window = token.expires_at <= window_6h
                        confirm_url = (
                            f"{settings.FRONTEND_URL.rstrip('/')}"
                            f"/confirm/{token.token}"
                        )
                        rooms = rooms_for_admission(profile)

                        if (
                            not in_6h_window
                            and token.reminder_24h_sent_at is None
                        ):
                            if not cfg_24h:
                                # P2 review: rule has no lead_contact
                                # action — dispatch is a no-op. Don't
                                # mark sent_at so the next scan can
                                # retry once ops wires the rule.
                                result["skipped_unconfigured"] += 1
                            else:
                                hours_remaining = max(
                                    0,
                                    int(
                                        (token.expires_at - now).total_seconds()
                                        // 3600
                                    ),
                                )
                                _, cb = await notification_dispatcher.dispatch(
                                    db=session,
                                    event=SystemEvents.ADMISSION_CONFIRMATION_REMINDER_24H,
                                    payload={
                                        "application_id": profile.id,
                                        "lead_id": lead.id,
                                        "lead_name": lead.full_name or "Học viên",
                                        "expires_at_iso": token.expires_at.isoformat(),
                                        "hours_remaining": hours_remaining,
                                        "confirm_url": confirm_url,
                                    },
                                    rooms=rooms,
                                )
                                if cb:
                                    post_commit_callbacks.append(cb)
                                token.reminder_24h_sent_at = now
                                result["sent_24h"] += 1

                        if (
                            in_6h_window
                            and token.reminder_6h_sent_at is None
                        ):
                            if not cfg_6h:
                                result["skipped_unconfigured"] += 1
                            else:
                                hours_remaining = max(
                                    0,
                                    int(
                                        (token.expires_at - now).total_seconds()
                                        // 3600
                                    ),
                                )
                                _, cb = await notification_dispatcher.dispatch(
                                    db=session,
                                    event=SystemEvents.ADMISSION_CONFIRMATION_REMINDER_6H,
                                    payload={
                                        "application_id": profile.id,
                                        "lead_id": lead.id,
                                        "lead_name": lead.full_name or "Học viên",
                                        "expires_at_iso": token.expires_at.isoformat(),
                                        "hours_remaining": hours_remaining,
                                        "confirm_url": confirm_url,
                                    },
                                    rooms=rooms,
                                )
                                if cb:
                                    post_commit_callbacks.append(cb)
                                token.reminder_6h_sent_at = now
                                # If the 24h reminder hadn't fired yet (e.g.
                                # token issued <6h before expiry) we mark it
                                # consumed too — sending both within minutes
                                # of each other would just be noise. Only
                                # do this when 24h ALSO has a configured
                                # delivery; otherwise the marker would
                                # short-circuit a future retry once ops
                                # wires the 24h rule.
                                if (
                                    token.reminder_24h_sent_at is None
                                    and cfg_24h
                                ):
                                    token.reminder_24h_sent_at = now
                                result["sent_6h"] += 1

                except Exception:
                    task_log.exception(
                        "magic_link_reminder per-token failure",
                        extra={"token_id": getattr(token, "id", None)},
                    )
                    result["failed"] += 1

            await session.commit()
            for cb in post_commit_callbacks:
                try:
                    await cb()
                except Exception:
                    task_log.exception("post_commit callback failed")

        return result

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=[
            "checked",
            "sent_24h",
            "sent_6h",
            "failed",
            "skipped_no_email_phone",
            "skipped_unconfigured",
        ],
    )

    if result["sent_24h"] + result["sent_6h"] > 0:
        outcome = "dispatched"
    elif result["checked"] == 0:
        outcome = "idle"
    else:
        outcome = "no_send"
    task_log.info(
        "magic_link_reminder heartbeat: end (%s)",
        outcome,
        extra={
            "event": "magic_link_reminder_heartbeat",
            "phase": "end",
            "outcome": outcome,
            **result,
        },
    )
    return result


@celery_app.task(
    name="refresh_admission_derived_task",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=2,
    default_retry_delay=120,
)
def refresh_admission_derived_task(self):
    """Beat (~5'): làm tươi read-model `cached_completion`/`cached_readiness`/
    `cached_derived_at` cho hồ sơ CHƯA tính (backfill lazy) hoặc đang biến động.

    Backbone của eventual-consistency (perf/admissions-list): list + stats đọc
    cột thay vì tính-lại-mỗi-request. Sweep phủ MỌI nguyên nhân đổi completion
    (kể cả sửa live-config multi-NV + doc-verify/choice-score không bump
    updated_at) nên KHÔNG cần rải recompute vào từng mutation-site.

    - Chọn: `cached_derived_at IS NULL` (chưa tính) HOẶC status NOT IN frozen.
    - Order: cached_derived_at ASC NULLS FIRST → backfill trước, rồi cũ-nhất
      trước (round-robin), LIMIT batch → bounded mỗi lần.
    - Eager: choices graph (multi-NV đọc live criteria/subject-group) + documents
      + subject_scores → refresh_derived_fields chạy thuần, không MissingGreenlet.
    """
    task_name = "refresh_admission_derived_task"
    task_log = logging.getLogger(task_name)

    async def _run() -> dict:
        from sqlalchemy.orm import joinedload, raiseload
        from ..models import ProfileDocument, ProfileSubjectScore
        from ..models.admission import AdmissionProfile
        from ..repositories.admission_repository import _choices_eager_load_options
        from ..services.admission_service import refresh_derived_fields, mark_derived_failed

        result = {"scanned": 0, "refreshed": 0, "failed": 0, "skipped": 0}

        async with task_db_session() as session:
            # Eager PHẢI phủ mọi quan hệ refresh_derived_fields chạm (sync, không
            # được lazy-load): lead (gpa_only) + subject_scores→subject +
            # documents→document_type (validator đọc doc.document_type.code) +
            # choices graph (multi-NV criteria/subject-group live).
            # raiseload student + fees (fees→invoices→payments→transactions là cây
            # SÂU) — 2 quan hệ lazy="selectin" ở mapper NẶNG nhất mà refresh KHÔNG
            # đọc → khỏi nạp cho tối đa _DERIVED_SWEEP_BATCH hồ sơ mỗi 5'. (7 quan hệ
            # audit User còn eager theo mapper — nhẹ hơn; nâng lên raiseload("*") sau
            # khi chạy sweep xác nhận refresh không chạm quan hệ nào ngoài 4 cái dưới.)
            stmt = (
                select(AdmissionProfile)
                .options(
                    raiseload(AdmissionProfile.student),
                    raiseload(AdmissionProfile.fees),
                    *_choices_eager_load_options(),
                    selectinload(AdmissionProfile.lead),
                    selectinload(AdmissionProfile.documents).joinedload(
                        ProfileDocument.document_type
                    ),
                    selectinload(AdmissionProfile.subject_scores).selectinload(
                        ProfileSubjectScore.subject
                    ),
                )
                .where(
                    or_(
                        AdmissionProfile.cached_derived_at.is_(None),
                        # Chưa tính XONG (chưa từng tính HOẶC sweep-fail → mark_derived_
                        # failed set NULL + stamp cached_derived_at) → retry. KHÔNG có
                        # vế này, hồ sơ ĐÃ FROZEN mà fail đúng 1 lần sẽ kẹt 0%/'pending'
                        # vĩnh viễn (cached_derived_at>updated_at + status frozen → rớt).
                        AdmissionProfile.cached_completion.is_(None),
                        AdmissionProfile.status.notin_(_DERIVED_FROZEN_STATUSES),
                        # Hồ sơ ĐÃ đóng băng NHƯNG có sửa nghiệp vụ (updated_at) SAU
                        # lần cache gần nhất → tính LẠI 1 lần. `status` là INPUT của
                        # completion/eligibility (approved→enrolled: _eligibility_from
                        # _errors trả 'eligible' + step-8 lock→success +12đ), nên hồ
                        # sơ cache lúc còn 'approved' rồi mới enroll sẽ HIỆN SAI nếu
                        # không tính lại. Nhờ sweep GIỮ updated_at (flag_modified),
                        # sau lần bắt kịp cached_derived_at > updated_at → tự đóng băng
                        # lại (không lặp vô hạn).
                        # ⚠️ HỞ CÒN LẠI (đã thu hẹp, chấp nhận được): thay đổi KHÔNG
                        # bump updated_at trên hồ sơ ĐÃ frozen — doc-verify (policy CHO
                        # withdrawn) hoặc admin sửa admission_path.criteria (live-config
                        # multi-NV) — sẽ KHÔNG kích vế này ⇒ cached lệch tới khi có
                        # transition/edit khác. Hiếm (enrolled/withdrawn ít bị đụng);
                        # nếu cần kín tuyệt đối phải bỏ freeze hoặc thêm cột cached_status.
                        AdmissionProfile.cached_derived_at < AdmissionProfile.updated_at,
                    )
                )
                .order_by(AdmissionProfile.cached_derived_at.asc().nulls_first())
                .limit(_DERIVED_SWEEP_BATCH)
            )
            profiles = (await session.execute(stmt)).scalars().unique().all()
            result["scanned"] = len(profiles)

            failed_ids = set()
            for profile in profiles:
                try:
                    # `refresh_derived_fields` thuần Python (không SQL trong block)
                    # → try/except đã đủ cô lập 1 hồ sơ lỗi khỏi cả batch; KHÔNG
                    # cần SAVEPOINT (bỏ ~2×N round-trip begin_nested/release mỗi
                    # chu kỳ). Ghi cached_* chỉ pending trong session tới commit.
                    refresh_derived_fields(profile, profile.documents)
                except Exception:
                    failed_ids.add(profile.id)
                    # Sentinel: đẩy hồ sơ lỗi khỏi đầu NULLS-FIRST (chống poison
                    # head-of-line) + INVALIDATE cached về NULL (0%/'pending' trung
                    # thực, ngoài AVG) + GIỮ updated_at. Xem docstring helper.
                    mark_derived_failed(profile)
                    task_log.exception(
                        "refresh_derived failed", extra={"profile_id": profile.id}
                    )

            # Có người lưu hồ sơ giữa lúc đọc và lúc ghi ⇒ số vừa tính là của dữ liệu cũ, ghi vào còn kéo
            # `updated_at` lùi về mốc cũ. Khoá rồi so mốc ngay trước khi ghi (phiên này không autoflush); hồ sơ đã
            # đổi hoặc đang bị giữ thì bỏ, lượt sau tính lại.
            rows = await session.execute(
                select(AdmissionProfile.id, AdmissionProfile.updated_at)
                .where(AdmissionProfile.id.in_([profile.id for profile in profiles]))
                .order_by(AdmissionProfile.id)
                .with_for_update(key_share=True, skip_locked=True)
            )
            unchanged = dict(rows.all())
            for profile in profiles:
                if unchanged.get(profile.id) != profile.updated_at:
                    session.expunge(profile)
                    result["skipped"] += 1
                else:
                    result["failed" if profile.id in failed_ids else "refreshed"] += 1

            await session.commit()

        return result

    result = run_async_task(
        async_func=_run,
        task_name=task_name,
        task_log=task_log,
        validate_keys=["scanned", "refreshed", "failed"],
    )
    task_log.info(
        "refresh_admission_derived heartbeat: end",
        extra={"event": "refresh_admission_derived_heartbeat", "phase": "end", **result},
    )
    return result
