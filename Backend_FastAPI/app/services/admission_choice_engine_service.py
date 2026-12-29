# app/services/admission_choice_engine_service.py
"""
Phase 3 PR-3C Sub-2 — Choice-engine cascade orchestration (T6 publish).

Orchestrates the multi-NV admit cascade: loops `profile.choices` by
`display_order`, applies gates (eligibility, graduation_year — min_gpa REMOVED 26-11), scores per
choice via `AdmissionScoringService.calculate_score()`, and writes the
admit/reject decision PLUS the `bonus_rule_snapshot` (Q-P3-11 — snapshot
tại T6, NOT T1 submit).

ARCHITECTURE
============
This module is **NEW** (PR-3C Sub-2) — split from
`admission_scoring_service.py` because that file is constrained to pure
stateless rules (no DB writes, no side effects). Cascade orchestration
needs to:
  * write to `AdmissionProfileChoice` rows (decision + scores +
    bonus_rule_snapshot + eligibility_check_result)
  * transition `AdmissionProfile.status` via
    `admission_state_service.transition()`
  * dispatch ADMISSION_* events with `strict=True` per memory
    ``dispatch-bundle-strict-required``

Returns the V3.0 architecture tuple `(result, post_commit_callback)`
— caller commits DB then awaits callback for outbox flush.

CASCADE RULES (plan v0.7 Phần 3.1)
==================================
For each `choice` in `profile.choices.order_by(display_order)`:
  1. Resolve `effective_bonus_rule` = path.bonus_rule_override
                                       ?? method.default_bonus_rule
  2. Snapshot to `choice.bonus_rule_snapshot` (Q-P3-11)
  3. Apply gates (Sub-1 helpers):
     - (min GPA gate REMOVED — owner 26-11: judge by admission score + floor only)
     - `_check_graduation_year_range(...)` (NO-OP cho mùa 2026)
  4. If any gate fails → `choice.decision = 'rejected'` + capture reason
     into `eligibility_check_result`. Continue to next choice.
  5. Call `calculate_score(criteria, scores, allowed_subjects, weights)`
  6. Decision logic:
     - `score.passed=True`        → `choice.decision='admitted'`,
                                     mark remaining choices `'skip'`,
                                     BREAK loop
     - `score.passed=False`       → `choice.decision='rejected'`,
                                     continue next
     - `score.status=INVALID`     → `choice.decision='rejected'`
  7. After cascade: transition `profile.status`:
     - At least 1 admitted → `result_published` then `admitted`
     - All rejected         → `result_published` then `rejected`
     - Auto-waitlist DEFERRED Q-P3-05 (mùa đầu manual only)

ATOMICITY
=========
Caller wraps `evaluate_cascade()` trong `async with db.begin_nested()`
per memory ``dispatch-bundle-strict-required`` — partial fail per
profile rollback without nuking the batch. `strict=True` on dispatch
propagates persistence errors so the savepoint catches them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING

from decimal import Decimal, InvalidOperation

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from ..core.events import SystemEvents
from ..utils.exceptions import (
    BadRequest,
    BusinessRuleViolation,
    ChoiceTargetLevelNotConfigured,
    PriorityKvUnresolved,
    PriorityRateNotConfigured,
    PrioritySnapshotFreezeFailed,
    PriorityYearMismatch,
    T6ChainNotLoaded,
    TargetLevelConfigGap,
)
from . import quota_occupancy_service as _qos
from .admission_scoring_service import (
    AdmissionScoringService,
    AdmissionScoreResult,
    DisqualificationReason,
    ProfileStatus,
)

if TYPE_CHECKING:
    from ..models import (
        AdmissionProfile,
        AdmissionProfileChoice,
        AdmissionPath,
    )

log = structlog.get_logger(__name__)


#: Lỗi làm T6 DỪNG MỘT hồ sơ, không ghi quyết định nào (owner Q10-kèm, Q17(a), Q19(d)(ii), Q20(a)).
#:
#: Hôm nay T6 chỉ có MỘT lối gọi — ``POST /api/v2/admissions/{id}/publish-result`` → ``publish_result`` →
#: ``evaluate_cascade``, mỗi hồ sơ một request, một giao dịch: lỗi nổi lên ⇒ router không ``commit`` ⇒ rollback.
#: Hợp đồng cho lối gọi HÀNG LOẠT trong tương lai: bọc MỖI hồ sơ trong ``async with db.begin_nested()``; bắt ĐÚNG
#: bộ này ⇒ ``ROLLBACK TO SAVEPOINT`` ⇒ ghi ``{profile_id, error_code, public_payload}`` vào kết quả lô ⇒ sang hồ
#: sơ kế; mọi lỗi khác ⇒ dừng cả lô; callback sau commit chỉ chạy cho hồ sơ thành công. Test khoá "một lối gọi"
#: (``test_t6_dung_co_nhan.py``) đỏ khi ai thêm lối gọi thứ hai — sửa test có chủ ý sau khi đọc hợp đồng này.
#: FE khoá tập ``error_code`` ở ``frontend/src/lib/api/error-codes.ts`` (test khoá bằng nhau).
T6_PER_PROFILE_STOP_ERRORS = (
    PriorityRateNotConfigured,
    PriorityYearMismatch,
    PriorityKvUnresolved,
    PrioritySnapshotFreezeFailed,
    ChoiceTargetLevelNotConfigured,
)


def t6_profile_load_paths() -> tuple:
    """Chuỗi quan hệ mà T6 cần, dạng DỮ LIỆU (mỗi phần tử là một đường thuộc tính từ ``AdmissionProfile``) — MỘT nguồn cho
    :func:`t6_profile_load_options` (``selectinload`` của T6) và cho bộ nạp theo lô của máy xét GĐ2-B
    (``admission_review_load_repository.load_relationship_paths`` — đọc bằng tham số mảng, không chia khúc 500 của
    ``selectinload``; owner Q3 22-11). Thêm / bớt một tầng ở đây là đổi cho CẢ HAI nơi.

    Thiếu chuỗi trình độ/loại hình thì ``derive_target_level_and_type`` ném và T6 DỪNG
    (``ChoiceTargetLevelNotConfigured``, owner Q20(a)); thiếu ``admission_round`` thì không so được năm đợt.
    """
    profile, choice, path = models.AdmissionProfile, models.AdmissionProfileChoice, models.AdmissionPath
    return (
        # P2 fix 2026-05-22 — eager-load `.lead` cho cascade gọi
        # sync_lead_from_admission() sau khi profile.status flip
        # (reviewing → result_published → admitted/rejected). Trước
        # đây không eager-load → sync silent fail "Lead not loaded".
        (profile.lead,),
        (profile.choices, choice.admission_path, path.admission_method),
        # admission_round: T6 so năm của đợt với năm tuyển sinh của hồ sơ (lệch ⇒ PriorityYearMismatch). Mức điểm
        # tra theo năm của HỒ SƠ (owner Q10(a)), không theo đợt.
        (profile.choices, choice.admission_path, path.admission_round),
        (profile.choices, choice.admission_path, path.criteria),
        # Q9 #07 Phase E.4 — choice-engine gate 0 (eligibility) needs
        # derive_target_level_and_type(path), which reads:
        #   path.academic_info.offering.program.degree_level_ref.code
        #   path.academic_info.offering.offering_type_config.code
        # Without this chain, gate 0 raises CONFIG_GAP_TARGET_LEVEL and
        # every choice rejects silently. Mirrors the bonus_rule chain.
        (
            profile.choices,
            choice.admission_path,
            path.academic_info,
            models.OfferingAcademicInfo.offering,
            models.ProgramOffering.program,
            models.MajorProgram.degree_level_ref,
        ),
        (
            profile.choices,
            choice.admission_path,
            path.academic_info,
            models.OfferingAcademicInfo.offering,
            models.ProgramOffering.offering_type_config,
        ),
        # SubjectGroup uses subject_mappings (M2M) → SubjectGroupSubject.subject
        # NOT direct `subjects` relation (em earlier drift, fixed).
        (
            profile.choices,
            choice.path_subject_group_config,
            models.PathSubjectGroupConfig.subject_group,
            models.SubjectGroup.subject_mappings,
            models.SubjectGroupSubject.subject,
        ),
        (profile.choices, choice.scores, models.ProfileChoiceScore.subject),
    )


def t6_profile_load_options() -> list:
    """Chuỗi eager-load mà T6 cần — MỘT nguồn cho router ``publish-result`` và test: mỗi đường của
    :func:`t6_profile_load_paths` thành một chuỗi ``selectinload`` (cùng thứ tự, cùng tầng như bản viết tay trước đây)."""
    from sqlalchemy.orm import selectinload

    options = []
    for attrs in t6_profile_load_paths():
        option = selectinload(attrs[0])
        for attr in attrs[1:]:
            option = option.selectinload(attr)
        options.append(option)
    return options


# ============================================================================
# PR-1 (2026-05-28) — Capacity check helper for T6 cascade + T10 promote
# ============================================================================
#
# Engine pre-PR-1: marked decision='admitted' purely from eligibility +
# score, with NO check against admit_quota (per-path admit cap) or
# annual_admission_quota (per-academic_info cap). Legacy single-NV approve
# path enforced these via `_assert_quota_or_bypass` (admission_service.py)
# but multi-NV cascade silently bypassed → over-admit risk if quota tight.
#
# This helper is the engine-internal counterpart. Differences vs the
# legacy bypass-aware service helper:
#   * No admin bypass contract — engine is a system trigger, not a human
#     decision; falling back to waitlist is the right answer when capacity
#     is exhausted (manager then makes a separate explicit override call).
#   * Returns CapacityCheck instead of raising — caller threads the
#     reason_code into `eligibility_check_result` so FE renders the
#     waitlist explanation per choice.
#   * Lock order: OfferingAcademicInfo FIRST (matches
#     `admission_quota_service.py` Tier 1 pattern + admin update flow),
#     AdmissionPath SECOND. Mismatched order vs the admin config flow
#     would deadlock under concurrent edit + cascade.

# Statuses that occupy a quota seat. F230 chặng 2b: ĐỊNH NGHĨA MỘT LẦN ở
# ``quota_occupancy_service`` (module nhẹ, không import admission_service ⇒ hết lý do
# chép tay vì vòng import); tên cũ trỏ vào CÙNG đối tượng. Hai mức đếm của
# ``check_choice_admit_capacity`` cũng đi qua helper ấy (Phần A + Phần B + Phần C).
_QUOTA_OCCUPYING_STATUSES: tuple[str, ...] = _qos.OCCUPYING_STATUSES


def _quota_rows_to_lock(path: Any) -> Tuple[Optional[int], Optional[int]]:
    """MỘT nguồn (F259): (id học vụ, id đường xét) mà :func:`check_choice_admit_capacity` sẽ ``FOR UPDATE``
    cho đường xét ``path`` — học vụ chỉ khi đặt chỉ tiêu năm; đường xét khi có chỉ tiêu năm hoặc chỉ tiêu
    đường xét; không chỉ tiêu nào ⇒ (None, None) (hàm ấy trả "cho phép" không khoá). Công bố khoá TRƯỚC đúng
    các dòng này cho MỌI nguyện vọng theo thứ tự chuẩn (``_qos.lock_quota_cells``)."""
    academic_info = getattr(path, "academic_info", None)
    annual_cap_hint = (
        getattr(academic_info, "annual_admission_quota", None)
        if academic_info is not None
        else None
    )
    admit_quota_hint = getattr(path, "admit_quota", None)
    if annual_cap_hint is None and admit_quota_hint is None:
        return None, None
    oai_id = academic_info.id if academic_info is not None and annual_cap_hint is not None else None
    return oai_id, path.id


@dataclass(frozen=True)
class CapacityCheck:
    """Result of `check_choice_admit_capacity()` — capacity probe outcome.

    Frozen so callers cannot mutate the verdict between check and act.

    Fields:
        allowed: True ⇒ admit safe; False ⇒ must waitlist/reject.
        reason_code: Identifier matched by FE label map. One of
            ``PATH_QUOTA_EXHAUSTED``, ``OFFERING_ANNUAL_QUOTA_EXHAUSTED``,
            or ``None`` when allowed.
        detail: Observability payload (path_id, current_count, cap) —
            written to ``eligibility_check_result.capacity_detail`` so
            FE/audit can show "X/Y seats taken". ``None`` when allowed.
    """

    allowed: bool
    reason_code: Optional[str] = None
    detail: Optional[Dict[str, Any]] = None


async def check_choice_admit_capacity(
    db: AsyncSession,
    *,
    path: "AdmissionPath",
    admission_profile_id: int,
) -> CapacityCheck:
    """Probe whether ``admission_profile_id`` can still admit on ``path``.

    Two-tier check (both must pass for ``allowed=True``):

    **Tier 1 — Annual academic_info cap** (when configured):
        Count profiles in ``_QUOTA_OCCUPYING_STATUSES`` for the same
        (offering, academic_year) as ``path.academic_info``. Excludes
        ``admission_profile_id`` itself so re-publishing the same profile
        does not double-count.

    **Tier 2 — Per-path admit cap** (when configured):
        Count seats consumed on the path from TWO sources:
          (a) Multi-NV via ``AdmissionProfileChoice.decision='admitted'``
              with the same ``admission_path_id``, joined to profile
              status in ``_QUOTA_OCCUPYING_STATUSES``.
          (b) Legacy single-NV via ``AdmissionProfile.applied_rules
              ->>'admission_path_id'`` filter, restricted to
              ``uses_choice_engine = FALSE`` to avoid double-counting
              with the choice rows above.

    NULL ``admit_quota`` / ``annual_admission_quota`` → unbounded, skip
    that tier (callers configure cap explicitly to opt-in to enforcement).

    **Lock order (deadlock prevention)**:
        1. ``SELECT ... FOR UPDATE`` on ``OfferingAcademicInfo`` first
           (when annual cap configured). Matches the order
           `admission_quota_service.validate_tier1_chain_on_path_quota_change`
           uses for admin quota config edits — concurrent cascade +
           admin update will not deadlock.
        2. ``SELECT ... FOR UPDATE`` on ``AdmissionPath`` second. Path
           row is the per-choice serialization point.

    Args:
        db: Active session. Caller wraps in ``begin_nested()`` per memory
            `dispatch-bundle-strict-required` so per-profile rollback
            does not nuke the batch.
        path: Eager-loaded ``AdmissionPath`` (with ``academic_info`` for
            Tier 1 lookup). Caller obtains via cascade choice eager-load
            chain. Pass the in-memory row; helper re-fetches WITH lock
            so the input ref is just a key carrier.
        admission_profile_id: Profile being evaluated. Excluded from
            counts so re-publishing the same profile is idempotent.

    Returns:
        CapacityCheck. On ``allowed=False`` the ``detail`` dict shape is:
          - Tier 1: ``{"academic_info_id": int, "current_count": int,
                       "cap": int}``
          - Tier 2: ``{"path_id": int, "current_count": int, "cap": int}``

    Raises:
        Nothing under normal flow — capacity exhaustion is a valid
        business outcome (→ waitlist), not an exception. SQLAlchemy DB
        errors propagate (caller-savepoint catches).
    """
    # Tier 1 — annual academic_info cap (lock FIRST).
    #
    # Count attribution post-PR-1 review (BLOCKER #1 fix 2026-05-28):
    # Multi-NV permits cross-offering choices (no constraint enforces
    # same offering across NV). Lead.offering_id reflects ONLY the
    # candidate's initial intent — they may admit via NV-N into a
    # completely different academic_info. Counting via Lead.offering_id
    # under-counts when admit target differs from intent → over-admit.
    #
    # Fix: count seats by what each profile is ACTUALLY admitted to:
    #   (a) Multi-NV: AdmissionProfileChoice WHERE decision='admitted'
    #       JOIN AdmissionPath WHERE academic_info_id = X
    #   (b) Legacy single-NV: AdmissionProfile WHERE applied_rules
    #       ->>admission_path_id ∈ {paths under academic_info X},
    #       restricted to uses_choice_engine=FALSE to avoid double-counting
    #       with (a).
    offering_lock_id, path_lock_id = _quota_rows_to_lock(path)
    if path_lock_id is None:
        return CapacityCheck(allowed=True)

    if offering_lock_id is not None:
        ai_locked = (
            await db.execute(
                select(models.OfferingAcademicInfo)
                .where(models.OfferingAcademicInfo.id == offering_lock_id)
                .with_for_update()
            )
        ).scalar_one()
        annual_cap = ai_locked.annual_admission_quota

        # (a) Multi-NV seats (choice ``admitted`` on a path under this
        # academic_info) + (b) legacy single-NV seats (``applied_rules`` path
        # under it, ``uses_choice_engine=FALSE``) — Phần A, chỉ hồ sơ KHÔNG có dòng
        # Quyết định hiệu lực — + Phần B (dòng Quyết định hiệu lực theo
        # ``academic_info_id`` CHỤP ở dòng bộ) + Phần C (em đang giữ chỗ theo ngành cuối
        # CHỤP ở dòng khoá). MỘT nguồn: quota_occupancy_service.
        annual_count = await _qos.count_by_academic_info(
            db,
            academic_info_id=ai_locked.id,
            exclude_profile_id=admission_profile_id,
        )
        if annual_count + 1 > annual_cap:
            return CapacityCheck(
                allowed=False,
                reason_code="OFFERING_ANNUAL_QUOTA_EXHAUSTED",
                detail={
                    "academic_info_id": ai_locked.id,
                    "current_count": annual_count,
                    "cap": annual_cap,
                },
            )

    # Tier 2 — per-path admit cap (lock SECOND).
    path_locked = (
        await db.execute(
            select(models.AdmissionPath)
            .where(models.AdmissionPath.id == path.id)
            .with_for_update()
        )
    ).scalar_one()
    admit_quota = path_locked.admit_quota
    if admit_quota is None:
        return CapacityCheck(allowed=True)

    # (a) Multi-NV count via choice rows + (b) legacy single-NV via
    # applied_rules snapshot (``uses_choice_engine=False``) — Phần A, chỉ hồ sơ
    # KHÔNG có dòng Quyết định hiệu lực — + Phần B (dòng Quyết định hiệu lực theo
    # ``admission_path_id`` CHỤP ở dòng bộ) + Phần C (em đang giữ chỗ theo đường xét cuối
    # CHỤP ở dòng khoá). MỘT nguồn: quota_occupancy_service.
    current_count = await _qos.count_by_path(
        db,
        admission_path_id=path_locked.id,
        exclude_profile_id=admission_profile_id,
    )
    if current_count + 1 > admit_quota:
        return CapacityCheck(
            allowed=False,
            reason_code="PATH_QUOTA_EXHAUSTED",
            detail={
                "path_id": path_locked.id,
                "current_count": current_count,
                "cap": admit_quota,
            },
        )

    return CapacityCheck(allowed=True)


# ============================================================================
# Result dataclass
# ============================================================================


@dataclass
class CascadeResult:
    """Outcome of `evaluate_cascade()` per profile.

    Records per-choice decisions + final profile status transition so
    caller (router) can build response payload + audit log.
    """
    profile_id: int
    final_status: str  # 'admitted' | 'rejected' | 'waitlisted'
    admitted_choice_id: Optional[int] = None
    admitted_display_order: Optional[int] = None
    per_choice_decisions: List[Dict[str, Any]] = field(default_factory=list)
    # Per-choice entry: {choice_id, display_order, decision, reasons, score}


# ============================================================================
# Bonus rule resolution (Q-P3-11 snapshot source)
# ============================================================================


def ghi_dau_vet_thong_tu(choice: "AdmissionProfileChoice", profile: "AdmissionProfile") -> None:
    """V3 — chép thông tư ÁP DỤNG của hồ sơ + trạng thái danh mục KV của thông tư ấy vào
    ``choice.priority_config_snapshot``: dấu vết lúc chấm (owner Q6 + Q11).

    Đọc CỘT ``applicable_circular``. Không bao giờ thay bằng thông tư "dự kiến theo hôm nay": hồ sơ nộp trước
    03-11 chấm sau 03-11 vẫn là TT 05.

    Cột NULL trên hồ sơ đã nộp không xảy ra ở production (CHECK ``ck_admission_profile_post_submit_stamped`` +
    ``ck_admission_profile_submitted_has_circular``); chỉ gặp ở fixture tạo hồ sơ thẳng ở ``submitted``. Khi ấy
    ghi ``None`` + log cảnh báo, KHÔNG chặn chấm: thông tư không đổi điểm (mức và danh mục KV dùng chung).
    """
    from ..constants.admission_circular import KV_CATALOG_STATUS

    thong_tu = getattr(profile, "applicable_circular", None)
    if thong_tu is None:
        log.warning("engine_t6_applicable_circular_missing", profile_id=getattr(profile, "id", None))
    choice.priority_config_snapshot = {
        **(choice.priority_config_snapshot or {}),
        "circular": thong_tu,
        "kv_catalog_status": KV_CATALOG_STATUS[thong_tu] if thong_tu is not None else None,
    }


def resolve_effective_bonus_rule(path: "AdmissionPath") -> Optional[Dict[str, Any]]:
    """Resolve BonusRule per chain: path.bonus_rule_override
    ?? method.default_bonus_rule. Returns dict (JSONB-shaped) or None.

    Caller MUST eager-load path.admission_method to avoid lazy-load
    in async context.

    Q-P3-11 contract: snapshot value captured tại T6 publish time
    (NOT T1 submit). Subsequent changes to method/path bonus rule
    config do NOT mutate the snapshot — historical audit preserved.
    """
    override = getattr(path, "bonus_rule_override", None)
    if override is not None:
        return dict(override) if isinstance(override, dict) else override
    method = getattr(path, "admission_method", None)
    if method is None:
        return None
    default = getattr(method, "default_bonus_rule", None)
    if default is None:
        return None
    return dict(default) if isinstance(default, dict) else default


# ============================================================================
# Per-choice evaluation (gates + score + decision)
# ============================================================================


def _target_context_or_stop(
    profile: "AdmissionProfile",
    choice: "AdmissionProfileChoice",
) -> Tuple[str, str]:
    """``(target_level, admission_type)`` của nguyện vọng; thiếu cấu hình ⇒ DỪNG T6 (owner Q20(a)).

    ``derive_target_level_and_type`` ném ``BusinessRuleViolation("CONFIG_GAP_TARGET_LEVEL…")`` khi ngành/hệ chưa gán
    trình độ hoặc loại hình (hoặc chuỗi quan hệ chưa nạp). Đó là lỗi cấu hình của TRƯỜNG ⇒ không ghi ``rejected``
    cho thí sinh; ném ``ChoiceTargetLevelNotConfigured`` để giao dịch của request rollback. Một hàm cho cả hai nơi
    hỏi câu này (đầu vòng NV của ``evaluate_cascade`` và cổng 0 của ``_evaluate_single_choice``).
    """
    from app.services.priority_service import derive_major_code, derive_target_level_and_type

    path = choice.admission_path
    ngu_canh = {
        "profile_id": getattr(profile, "id", None),
        "choice_id": getattr(choice, "id", None),
        "path_id": getattr(path, "id", None),
    }
    try:
        return derive_target_level_and_type(path)
    except TargetLevelConfigGap as gap_exc:
        log.warning(
            "choice_target_level_not_configured",
            gap_kind=gap_exc.gap_kind,
            error=str(gap_exc)[:200],
            **ngu_canh,
        )
        if gap_exc.gap_kind == "relation_not_loaded":
            # Lỗi mã của nơi gọi (thiếu chuỗi eager-load), không phải cấu hình ⇒ 500, NGOÀI bộ lỗi dừng.
            raise T6ChainNotLoaded(context=ngu_canh) from gap_exc
        raise ChoiceTargetLevelNotConfigured(
            display_order=getattr(choice, "display_order", None),
            gap_kind=gap_exc.gap_kind,
            level_code=gap_exc.level_code,
            major_code=derive_major_code(path),
            context=ngu_canh,
        ) from gap_exc


@dataclass(frozen=True)
class ChoiceGateOutcome:
    """Kết quả các CỔNG điều kiện của MỘT nguyện vọng — MỘT nguồn cho T6 (:func:`_evaluate_single_choice`) và máy xét mới
    GĐ2-B (``admission_review_rules.choice_gate_facts``; đặc tả GĐ2-B bản 4 §6.5 bước 7).

    * ``reason_codes`` khác rỗng ⇒ trượt TRƯỚC bước tính điểm (``ELIGIBILITY_FAIL:<lý do>``,
      ``GRADUATION_YEAR_OUT_OF_RANGE``); khi ấy ``score_result`` là ``None``. (``BELOW_MIN_GPA`` / ``MISSING_GPA_OVERALL``
      không còn sinh ra — cổng điểm TB đã bỏ, owner 26-11.)
    * ``score_result``: kết quả ``calculate_score`` (CHƯA cộng ưu tiên) — chỉ có khi có tiêu chí, có điểm môn và tổ hợp có môn.
      Mã ``BELOW_MIN_SCORE`` (điểm chuẩn) nằm trong ``disqualification_codes`` của nó — T6 dùng, lần xét KHÔNG dùng (Q4).
    * ``has_subject_scores`` / ``has_scoring_config``: để nơi gọi phân biệt "không có điểm" (``NO_VALID_SCORES``) với "thiếu tiêu
      chí / tổ hợp không có môn" (cấu hình).
    """

    reason_codes: Tuple[str, ...]
    score_result: Optional[AdmissionScoreResult]
    has_subject_scores: bool
    has_scoring_config: bool


def choice_scoring_config_complete(choice: "AdmissionProfileChoice") -> bool:
    """Nguyện vọng có đủ cấu hình để tính điểm: đường xét có tiêu chí và tổ hợp đã chọn có môn — ĐÚNG hai điều kiện
    cấu hình mà :func:`evaluate_choice_gates` đòi trước ``calculate_score``. MỘT nguồn cho ``has_scoring_config`` và cho máy
    xét mới (đặc tả GĐ2-B bản 4 §6.5 bước 6 — kiểm TRƯỚC các cổng điều kiện của bước 7)."""
    path = getattr(choice, "admission_path", None)
    return getattr(path, "criteria", None) is not None and bool(_resolve_allowed_subjects(choice))


def evaluate_choice_gates(
    profile: "AdmissionProfile",
    choice: "AdmissionProfileChoice",
) -> ChoiceGateOutcome:
    """Cổng 0 (trình độ / loại hình + đủ điều kiện văn hoá), cổng 2 (năm tốt nghiệp — NO-OP mùa 2026) rồi ``calculate_score`` — đúng thứ tự và đúng hàm mà :func:`_evaluate_single_choice` vẫn dùng (tách ra để máy xét mới
    GĐ2-B dùng CHUNG, không chép luật). KHÔNG cộng ưu tiên, KHÔNG quyết đạt / trượt theo điểm chuẩn — phần ấy là của nơi gọi.

    Thiếu cấu hình trình độ / loại hình ⇒ ``ChoiceTargetLevelNotConfigured`` (owner Q20(a)); thiếu chuỗi eager-load ⇒
    ``T6ChainNotLoaded`` — như trước. Không đọc CSDL (đối tượng phải đã nạp sẵn).

    Cổng 1 cũ (điểm TB tối thiểu ``criteria.min_gpa`` so ``profile.gpa_overall``) ĐÃ BỎ cho MỌI nơi gọi — T6
    (``_evaluate_single_choice`` → ``evaluate_cascade`` → ``publish_result``) lẫn máy xét GĐ2-B (``choice_gate_facts``).
    Owner chốt 26-11: "bỏ ngưỡng điểm TB khỏi máy xét" rồi "bỏ luôn ở đường cũ" — hai đường cùng chỉ xét điểm xét + điểm
    sàn; cột ``gpa_overall`` không được điền. Cột / cấu hình ``min_gpa`` GIỮ NGUYÊN (không đọc ở đây nữa)."""
    path = choice.admission_path

    # Q9 #07 Phase E.4 — Gate 0: eligibility per target_level/admission_type
    # TRƯỚC GPA gate (per priority_service pipeline). Fail-safe T6: nếu
    # submit-time validate đã chạy thì pass-through; legacy magic-link
    # paths chưa qua submit gate sẽ catch ở đây.
    #
    # Lazy import (cùng pattern với calculate_priority_bonus): priority_service
    # imports app.models → circular dep nếu top-level import.
    from app.services.priority_service import derive_major_code, validate_eligibility

    # Thiếu cấu hình trình độ/loại hình ⇒ DỪNG (Q20(a)), không ghi "rejected". Engine KHÔNG fallback SC
    # (yêu cầu nghiệp vụ #5).
    target_level, admission_type = _target_context_or_stop(profile, choice)
    passed_elig, elig_reason = validate_eligibility(
        profile, target_level, admission_type, derive_major_code(path)
    )
    if not passed_elig:
        return ChoiceGateOutcome((f"ELIGIBILITY_FAIL:{elig_reason}",), None, False, False)

    # Gate 1 (điểm TB tối thiểu) — ĐÃ BỎ cho mọi nơi gọi (owner 26-11, xem docstring). KHÔNG thêm lại ở đây: test
    # ``test_gd2b_luat_thuan.py::test_r1_*`` khoá cả T6 lẫn lần xét.
    # AdmissionPath has FK to AdmissionCriteria via criteria_id. Eager-loaded.
    criteria = getattr(path, "criteria", None)
    if criteria is not None:
        # Gate 2: graduation year range (Sub-1 helper; NO-OP cho mùa 2026)
        # Phase 4 will activate by passing criteria.min/max_graduation_year
        passed_year, reason = AdmissionScoringService._check_graduation_year_range(
            profile_graduation_year=getattr(profile, "graduation_year", None),
            # Phase 1 #04 deferred → pass None until Phase 4
            criteria_min_graduation_year=None,
            criteria_max_graduation_year=None,
        )
        if not passed_year:
            return ChoiceGateOutcome((reason,), None, False, False)

    # Gate 3..6 + scoring via existing calculate_score (Phase 2 rules)
    # Caller MUST have provided subject_scores on profile (eager loaded)
    subject_scores = _collect_subject_scores(choice)
    allowed_subjects = _resolve_allowed_subjects(choice)
    has_scoring_config = choice_scoring_config_complete(choice)

    score_result: Optional[AdmissionScoreResult] = None
    if criteria is not None and subject_scores and allowed_subjects:
        score_result = AdmissionScoringService.calculate_score(
            criteria=criteria,
            subject_scores=subject_scores,
            allowed_subjects=allowed_subjects,
            subject_weights=None,  # Phase 4: read from path snapshot
        )
    return ChoiceGateOutcome((), score_result, bool(subject_scores), has_scoring_config)


def _evaluate_single_choice(
    profile: "AdmissionProfile",
    choice: "AdmissionProfileChoice",
    priority_bonus: Decimal = Decimal("0"),
) -> Tuple[str, Optional[AdmissionScoreResult], List[str]]:
    """Evaluate ONE choice in isolation — gates first, then scoring.

    Q9 #07 CR-P0 fix: ``priority_bonus`` is added to ``final_score``
    after the raw score is calculated, and the ``passed`` flag is
    re-checked against ``min_score``. Without this addition the snapshot
    columns are decorative — quy chế Bộ GDĐT bị vi phạm vì candidate
    ưu tiên KHÔNG được hưởng quyền lợi cộng điểm.

    Returns:
        (decision, score_result_or_none, reason_codes)
        decision ∈ {'admitted', 'rejected'} — waitlist deferred Q-P3-05

    Side effects: mutates ``score_result.final_score`` / ``score_result.passed`` /
    ``score_result.failure_reasons`` / ``score_result.disqualification_codes``
    when priority bonus flips the pass/fail outcome.

    GĐ2-B: cổng 0–2 + ``calculate_score`` nằm ở :func:`evaluate_choice_gates` (MỘT nguồn với máy xét
    mới); phần dưới (cộng ưu tiên, điểm chuẩn, quyết định) GIỮ NGUYÊN. Tên + chữ ký hàm này giữ nguyên
    — nhiều tệp test ``monkeypatch`` nó.
    """
    gates = evaluate_choice_gates(profile, choice)
    reason_codes: List[str] = list(gates.reason_codes)
    if reason_codes:
        return "rejected", None, reason_codes

    score_result: Optional[AdmissionScoreResult] = gates.score_result
    if score_result is not None:

        # Q9 #07 CR-P0: apply priority bonus to final_score + re-check
        # passed flag against min_score threshold. This is the load-
        # bearing line — without it the snapshot columns get written
        # but the decision is computed from raw score only, silently
        # rejecting candidates who qualify for the bonus.
        if (
            score_result.status == ProfileStatus.VALID
            and score_result.final_score is not None
            and priority_bonus > Decimal("0")
        ):
            boosted = score_result.final_score + priority_bonus
            min_threshold = score_result.min_score_threshold
            score_result.final_score = boosted
            if min_threshold is None or boosted >= min_threshold:
                # Bonus flipped fail → pass. Clean up the "below min"
                # disqualification artifacts so audit shows what really
                # happened (raw fail + bonus rescue).
                was_failing_on_min = (
                    DisqualificationReason.BELOW_MIN_SCORE.value
                    in score_result.disqualification_codes
                )
                if was_failing_on_min:
                    score_result.disqualification_codes = [
                        c for c in score_result.disqualification_codes
                        if c != DisqualificationReason.BELOW_MIN_SCORE.value
                    ]
                    score_result.failure_reasons = [
                        r for r in score_result.failure_reasons
                        if "điểm chuẩn" not in r.lower()
                    ]
                score_result.passed = True

        reason_codes.extend(score_result.disqualification_codes)
        if score_result.status == ProfileStatus.INVALID:
            return "rejected", score_result, reason_codes
        if not score_result.passed:
            return "rejected", score_result, reason_codes
        return "admitted", score_result, reason_codes

    # Missing data → reject with explicit code
    if not gates.has_subject_scores:
        reason_codes.append("NO_VALID_SCORES")
    return "rejected", score_result, reason_codes


def _collect_subject_scores(choice: "AdmissionProfileChoice") -> Dict[str, Any]:
    """Build subject_scores dict from choice.scores eager-loaded rows.

    Returns {subject_code: Decimal score}.
    """
    out: Dict[str, Any] = {}
    scores = getattr(choice, "scores", None) or []
    for score_row in scores:
        subject = getattr(score_row, "subject", None)
        code = getattr(subject, "code", None) if subject else None
        if code:
            out[code] = getattr(score_row, "score", None)
    return out


def _resolve_allowed_subjects(choice: "AdmissionProfileChoice") -> List[str]:
    """Extract allowed subjects from choice.path_subject_group_config.

    Returns list of subject codes in deterministic order.

    Schema: SubjectGroup has `subject_mappings` (M2M to SubjectGroupSubject)
    NOT direct `subjects` relation. Navigate via mapping → subject chain.
    """
    config = getattr(choice, "path_subject_group_config", None)
    if config is None:
        return []
    group = getattr(config, "subject_group", None)
    if group is None:
        return []
    # SubjectGroup.subject_mappings → SubjectGroupSubject.subject → Subject
    mappings = getattr(group, "subject_mappings", None) or []
    codes: List[str] = []
    for sgs in mappings:
        subj = getattr(sgs, "subject", None)
        code = getattr(subj, "code", None) if subj else None
        if code:
            codes.append(code)
    return codes


def _collect_subject_score_rows(
    choice: "AdmissionProfileChoice",
) -> List[Any]:
    """Return the raw ``ProfileChoiceScore`` rows eager-loaded on ``choice``.

    Sibling of ``_collect_subject_scores`` — that one flattens to a
    ``{code: Decimal}`` map (for set membership / count checks); this one
    keeps the rows so range validation can read ``score`` +
    ``max_score_snapshot`` per row. Pure / sync — relies on
    ``choice.scores`` being eager-loaded (admission_repository
    ``_choices_eager_load_options`` + choice repo chains).
    """
    return list(getattr(choice, "scores", None) or [])


def _resolve_choice_rule(
    choice: "AdmissionProfileChoice",
    applied_rules: Dict[str, Any],
) -> Tuple[Optional[int], str]:
    """Resolve ``(required_subject_count, subject_selection_mode)`` PER CHOICE.

    Multi-NV is per-choice: each ``choice.admission_path.criteria`` may
    differ (e.g. NV1 fixed-3, NV2 best_n-2). Display
    (``AdmissionProfileChoiceResponse._compute_display_fields``) and the T6
    publish cascade (``_evaluate_single_choice``) both score against
    ``choice.admission_path.criteria`` — the submit gate MUST read the same
    per-choice rule or it could let a choice submit short (its criteria
    needs MORE than the snapshot) or block a valid one (its criteria is
    best_n with a smaller required). Fall back to the profile-level
    ``applied_rules`` snapshot ONLY when the choice has no live criteria
    (legacy profile / config-gap).

    Sync — relies on ``choice.admission_path.criteria`` being eager-loaded
    (``admission_repository._choices_eager_load_options`` + choice repo
    chains add the ``admission_path → criteria`` leg).
    """
    criteria = None
    path = getattr(choice, "admission_path", None)
    if path is not None:
        criteria = getattr(path, "criteria", None)
    required = (
        getattr(criteria, "required_subject_count", None)
        if criteria is not None
        else None
    )
    mode = (
        getattr(criteria, "subject_selection_mode", None)
        if criteria is not None
        else None
    )
    # Fall back to the immutable profile snapshot only when the choice's
    # path has no criteria configured.
    if required is None:
        required = applied_rules.get("required_subject_count")
    if not mode:
        mode = applied_rules.get("subject_selection_mode")
    return required, (mode or "fixed")


def validate_choice_scores_complete(
    choices: List["AdmissionProfileChoice"],
    applied_rules: Dict[str, Any],
) -> List[str]:
    """P0 hotfix multi-NV — per-NV *data-completeness* gate for SUBMIT.

    Phase 3 moved scores to ``ProfileChoiceScore`` (per choice) but the
    legacy submit/eligibility/completion path still read profile-level
    ``ProfileSubjectScore`` → every multi-NV profile read ``0`` scores and
    could never submit. This helper is the choice-aware replacement.

    Contract (LOCKED — see plan "P0 Hotfix Multi-NV"):
      * Gate = for EVERY choice: ``|submitted ∩ allowed_subjects| ≥
        required_subject_count`` AND every counted score is valid
        numeric/range. "Nộp" ≠ "trúng tuyển".
      * **NO** ``min_score`` / ``min_gpa`` / sàn / quota / ranking check —
        that is the T6 publish per-NV cascade (``evaluate_cascade``).
      * Returns ``[]`` when every choice is data-complete.

    The required-subject rule is resolved **PER CHOICE** from
    ``choice.admission_path.criteria`` (matching display + T6), falling back
    to the profile snapshot only when a choice has no criteria — see
    ``_resolve_choice_rule``.

    Pure + sync. Caller passes ``choices`` EXPLICIT (already async-fetched
    / eager-loaded); this function only touches ``choice.scores`` +
    ``choice.path_subject_group_config.subject_group.subject_mappings`` +
    ``choice.admission_path.criteria`` (all eager). ``choices == []`` returns
    ``[]`` (the ≥1-choice gate is enforced separately so callers can phrase
    that error in their own voice — submit gate raises ``BadRequest`` at
    ``submit_and_evaluate``; ``_validate_scores`` adds a "≥1 nguyện vọng"
    validation error).

    Args:
        choices: AdmissionProfileChoice rows (any order — sorted here).
        applied_rules: profile snapshot — FALLBACK for
            ``required_subject_count`` + ``subject_selection_mode`` only when
            a choice's path criteria is absent.

    Returns:
        list[str] — one Vietnamese message per problem, prefixed ``NV{n}``.
    """
    errors: List[str] = []

    ordered = sorted(
        choices, key=lambda c: getattr(c, "display_order", 0) or 0
    )
    for choice in ordered:
        order = getattr(choice, "display_order", "?")
        allowed = _resolve_allowed_subjects(choice)

        # Config-gap → fail-closed. allowed==[] would make the count check
        # vacuously pass (required falls back to 0); refuse instead so a
        # mis-configured combo can never silently let a profile submit.
        if not allowed:
            errors.append(f"NV{order}: tổ hợp chưa cấu hình môn")
            continue

        allowed_set = set(allowed)
        submitted = _collect_subject_scores(choice)  # {code: Decimal}
        rows = _collect_subject_score_rows(choice)

        # PER-CHOICE rule from choice.admission_path.criteria (matches
        # display + T6); applied_rules is fallback only. See blocker fix
        # 2026-06-04 — NV2 may carry different criteria than NV1.
        req_raw, mode = _resolve_choice_rule(choice, applied_rules)
        # required: configured count if present, else "need all allowed".
        # A falsy 0 OR an unset (None) count BOTH fall back to len(allowed):
        # a 0/unset required_subject_count means "every combo subject"
        # (fail-CLOSED on misconfig), never "zero subjects required" — a
        # submit gate must not let a stray 0 wave through an empty profile.
        # Pinned by test_required_zero_falls_back_to_all_subjects.
        required = int(req_raw) if req_raw else len(allowed)

        valid_submitted = [c for c in submitted if c in allowed_set]
        if len(valid_submitted) < required:
            msg = (
                f"NV{order}: thiếu điểm (cần {required} môn tổ hợp, "
                f"có {len(valid_submitted)})"
            )
            # List the still-missing combo subjects only when every allowed
            # subject is needed (fixed). For best_n the candidate may pick
            # any subset so naming specific subjects would mislead.
            if mode == "fixed" or required >= len(allowed):
                missing = [c for c in allowed if c not in submitted]
                if missing:
                    msg += f" — chưa nhập: {', '.join(missing)}"
            errors.append(msg)

        # Range check — only on rows that count toward the combo.
        for row in rows:
            subj = getattr(row, "subject", None)
            code = getattr(subj, "code", None) if subj else None
            if code is None or code not in allowed_set:
                continue
            raw = getattr(row, "score", None)
            if raw is None:
                errors.append(f"NV{order}: điểm môn {code} không hợp lệ")
                continue
            try:
                val = Decimal(str(raw))
            except (InvalidOperation, ValueError, TypeError):
                errors.append(f"NV{order}: điểm môn {code} không hợp lệ")
                continue
            max_snap = getattr(row, "max_score_snapshot", None)
            if val < 0 or (
                max_snap is not None and val > Decimal(str(max_snap))
            ):
                errors.append(f"NV{order}: điểm môn {code} không hợp lệ")

    return errors


# ============================================================================
# Main orchestration — evaluate_cascade
# ============================================================================


async def evaluate_cascade(
    db: AsyncSession,
    profile: "AdmissionProfile",
    *,
    actor: Optional[Any] = None,
) -> Tuple[CascadeResult, Optional[Callable[[], Awaitable[None]]]]:
    """T6 publish: sequential admit cascade per profile.choices.

    PRE-CONDITIONS:
        * `profile.uses_choice_engine == True` (caller verifies)
        * `profile.status == 'reviewing'` (caller verifies)
        * `profile.choices` eager-loaded with path + criteria +
          path_subject_group_config + subject_group + scores chain
        * Caller wrapped trong `async with db.begin_nested()` for atomic
          per-profile rollback semantic

    SIDE EFFECTS:
        * Writes `choice.decision` + `choice.bonus_rule_snapshot` +
          `choice.eligibility_check_result` per choice
        * Marks remaining choices `'skip'` after first admit
        * Transitions `profile.status` via state_service.transition()
        * Dispatches ADMISSION_RESULT_PUBLISHED + per-choice decision event

    Args:
        db: Caller async session.
        profile: AdmissionProfile để publish.
        actor: User triggering publish (manager/admin) — P2 fix 2026-05-22.
               Trước đây không pass xuống `transition()` cho 2 edge
               reviewing→result_published→admitted/rejected → status history
               + dispatched event ghi `actor_id=None` (audit trail bị mất).

    Returns:
        `(CascadeResult, post_commit_callback)` — V3.0 contract.
        Caller commits db then awaits callback for notification outbox flush.

    Raises:
        BusinessRuleViolation: if state machine rejects transition edge
        (propagated from state_service.transition())
    """
    from . import admission_state_service as state_service
    from .notification_dispatcher import dispatch_event

    # Sort choices by display_order (eager-loaded relation already ordered
    # per AdmissionProfile.choices relationship but defensive sort here).
    sorted_choices = sorted(
        profile.choices,
        key=lambda c: c.display_order,
    )

    result = CascadeResult(
        profile_id=profile.id,
        final_status="rejected",  # Default — overridden if any admit
    )

    # F259 (Codex lần 15): khoá TRƯỚC mọi dòng chỉ tiêu mà các nguyện vọng có thể dùng theo THỨ TỰ CHUẨN
    # (học vụ id tăng dần rồi đường xét id tăng dần — ``_qos.lock_quota_cells``), KHÔNG theo thứ tự nguyện
    # vọng. Trước đây ``check_choice_admit_capacity`` khoá học vụ → đường xét của NV1 rồi NV2… (vòng Q lớn → Q
    # nhỏ khi NV1 ở ô id lớn hơn) ngược với ghi nhận khoá tăng dần ⇒ vòng chờ. Thứ tự XÉT nguyện vọng giữ
    # nguyên; khoá trong ``check_choice_admit_capacity`` chỉ còn là khoá lại dòng đã giữ.
    to_lock = [
        _quota_rows_to_lock(c.admission_path)
        for c in sorted_choices
        if getattr(c, "admission_path", None) is not None
    ]
    # F230 (Codex 22-11 A-P4; owner Q2, Q3): hồ sơ ĐÃ khoá ở ``deps.py`` ⇒ khoá năm chia sẻ bản KHÔNG CHỜ (cấu hình cùng năm đang
    # chạy ⇒ 409 "thử lại"); rồi MỘT lần khoá ô — ô của MỌI nguyện vọng (học vụ + đường xét, kể cả ô chưa đặt chỉ tiêu: gợi ý
    # "có chỉ tiêu" ở trên đọc từ quan hệ đã nạp TRƯỚC khoá năm) ∪ mọi ô Phần A của em (ngành theo lead + năm — cách đếm Phê duyệt
    # cũ). Chỉ khoá: luật xét chỗ của ``check_choice_admit_capacity`` không đổi.
    quota_years = await _qos.try_lock_years_of_profiles(db, [profile.id])
    every_path = [c.admission_path for c in sorted_choices if getattr(c, "admission_path", None) is not None]
    await _qos.lock_quota_for_profiles(
        db,
        locked_years=quota_years,
        profile_ids=[profile.id],
        extra_ai_ids=[k[0] for k in to_lock] + [getattr(p, "academic_info_id", None) for p in every_path],
        extra_path_ids=[k[1] for k in to_lock] + [p.id for p in every_path],
    )

    admitted_found = False
    for choice in sorted_choices:
        if admitted_found:
            # First admit found → mark remaining choices as 'skip'
            choice.decision = "skip"
            result.per_choice_decisions.append({
                "choice_id": choice.id,
                "display_order": choice.display_order,
                "decision": "skip",
                "reasons": [],
                "score": None,
            })
            continue

        # Q-P3-11: snapshot bonus_rule at T6 publish time
        path = choice.admission_path
        choice.bonus_rule_snapshot = resolve_effective_bonus_rule(path)

        # Q9 #07 PR2b: snapshot priority bonus (KV + UT) at T6 publish
        # time alongside bonus_rule_snapshot. Same freeze semantic — later
        # admin edits to priority_*_config tables do NOT mutate the
        # snapshot. Luật cộng điểm NULL hoặc cờ ``apply_*`` tắt ⇒ 0 điểm có chủ đích; thiếu dữ liệu/cấu hình thì
        # DỪNG có nhãn (``T6_PER_PROFILE_STOP_ERRORS``), không 0 điểm lặng lẽ.
        # Lazy import: priority_service imports app.models which would
        # create a circular dep at module load time of this engine file.
        from app.services.priority_service import (
            calculate_priority_bonus,
            derive_major_code,
            freeze_priority_snapshot,
            priority_academic_year,
            validate_eligibility,
        )

        # Q20(a): nguyện vọng thiếu cấu hình trình độ/loại hình ⇒ DỪNG TRƯỚC khi đóng băng — nếu để đóng băng chạy
        # với ngữ cảnh rỗng thì lỗi nổi ra sẽ là "KV chưa phân giải", sai nhãn.
        t6_target_level, t6_admission_type = _target_context_or_stop(profile, choice)

        # Q9 #07 Phase C — Re-freeze priority_resolution_snapshot at T6 engine.
        # T1 submit already froze with submit-time data; T6 re-freezes in
        # case academic_history / cultural fields were edited during
        # revision_requested cycle. Mirrors Q-P3-11 bonus_rule_snapshot
        # double-freeze pattern.
        #
        # Phase E.4 commit 5: T6 freeze bơm context từ choice hiện tại (eager-
        # loaded path đầy đủ qua chain academic_info/offering/program). Cheaper
        # than derive_profile_target_context() vì path đã ở memory.
        ok, reason = validate_eligibility(
            profile, t6_target_level, t6_admission_type, derive_major_code(path)
        )
        t6_bonus_rule: Optional[dict] = (
            dict(choice.bonus_rule_snapshot) if choice.bonus_rule_snapshot else None
        )
        try:
            await freeze_priority_snapshot(
                profile=profile,
                db=db,
                frozen_at_status="engine_T6",
                resolved_by="system",
                target_level=t6_target_level,
                admission_type=t6_admission_type,
                eligibility={"passed": ok, "reason": reason},
                path_bonus_rule=t6_bonus_rule,
            )
        except (BadRequest, BusinessRuleViolation):
            # Lỗi miền giữ nguyên nhãn — ĐÚNG tập mà cổng nộp T1 bắt (``admission_service`` quanh freeze ở T1).
            raise
        except Exception as kv_freeze_exc:  # noqa: BLE001
            # Q17(a): KHÔNG chấm tiếp trên snapshot cũ. Handler chung chỉ log detail + context ⇒ giữ traceback ở đây.
            log.error(
                "priority_snapshot_freeze_failed_at_engine",
                profile_id=getattr(profile, "id", None),
                choice_id=getattr(choice, "id", None),
                error_type=type(kv_freeze_exc).__name__,
                exc_info=True,
            )
            raise PrioritySnapshotFreezeFailed(
                context={
                    "profile_id": getattr(profile, "id", None),
                    "choice_id": getattr(choice, "id", None),
                    "error_type": type(kv_freeze_exc).__name__,
                }
            ) from kv_freeze_exc

        # Owner Q10(a): mức theo NĂM TUYỂN SINH của hồ sơ. Đợt của nguyện vọng (nếu đã nạp — đọc qua __dict__ để
        # không lazy-load trong async) phải cùng năm, lệch ⇒ dừng. Trước đây năm lấy từ đợt và đợt chưa nạp thì
        # BỎ chấm (0 điểm lặng lẽ).
        academic_year = priority_academic_year(profile)
        round_obj = path.__dict__.get("admission_round")
        round_year = round_obj.__dict__.get("academic_year") if round_obj is not None else None
        if round_year is not None and int(round_year) != academic_year:
            raise PriorityYearMismatch(
                profile_year=academic_year,
                round_year=int(round_year),
                context={
                    "profile_id": getattr(profile, "id", None),
                    "choice_id": getattr(choice, "id", None),
                    "path_id": getattr(path, "id", None),
                },
            )
        (
            choice.priority_area_bonus_snapshot,
            choice.priority_object_bonus_snapshot,
            choice.priority_config_snapshot,
        ) = await calculate_priority_bonus(
            db=db,
            profile=profile,
            rule=choice.bonus_rule_snapshot,
            academic_year=academic_year,
        )
        ghi_dau_vet_thong_tu(choice, profile)

        # Q9 #07 CR-P0: feed the priority bonus total into the decision
        # so the snapshot columns actually affect admit/reject. Without
        # this, ưu tiên candidates get the snapshot written but still
        # bounced for raw-score < min_score (quy chế Bộ vi phạm).
        # getattr-with-default keeps existing Phase 3 SimpleNamespace
        # stubs working when academic_year is missing → snapshot fields
        # never set → read would AttributeError on the stub.
        priority_bonus_total = (
            (getattr(choice, "priority_area_bonus_snapshot", None) or Decimal("0"))
            + (getattr(choice, "priority_object_bonus_snapshot", None) or Decimal("0"))
        )

        # Per-choice decision (gates + scoring + priority bonus)
        decision, score_result, reason_codes = _evaluate_single_choice(
            profile, choice, priority_bonus=priority_bonus_total,
        )

        # PR-1 (2026-05-28) — Capacity gate per choice. Engine pre-PR-1
        # never checked admit_quota / annual_admission_quota → silently
        # over-admit on tight quotas. Now: if eligibility+score pass,
        # re-check capacity. Capacity exhausted ⇒ degrade to 'waitlisted'
        # + append reason_code to audit; fallthrough so the loop tries
        # the next NV (lower priority). This matches plan v4 locked
        # semantic: lower NV gets seat when higher NV's quota is full.
        capacity_detail: Optional[Dict[str, Any]] = None
        if decision == "admitted":
            capacity = await check_choice_admit_capacity(
                db,
                path=choice.admission_path,
                admission_profile_id=profile.id,
            )
            if not capacity.allowed:
                decision = "waitlisted"
                if capacity.reason_code:
                    reason_codes.append(capacity.reason_code)
                capacity_detail = capacity.detail

        choice.decision = decision

        # Record eligibility check result for audit trail. capacity_detail
        # is additive (None when no capacity probe ran or capacity OK) so
        # FE consumers ignoring the field stay forward-compat.
        choice.eligibility_check_result = {
            "decision": decision,
            "reason_codes": reason_codes,
            "capacity_detail": capacity_detail,
            "score": (
                {
                    "final_score": (
                        float(score_result.final_score)
                        if score_result and score_result.final_score is not None
                        else None
                    ),
                    "passed": score_result.passed if score_result else False,
                    "selected_subjects": (
                        score_result.selected_subjects if score_result else []
                    ),
                }
                if score_result
                else None
            ),
        }

        result.per_choice_decisions.append({
            "choice_id": choice.id,
            "display_order": choice.display_order,
            "decision": decision,
            "reasons": reason_codes,
            "score": (
                float(score_result.final_score)
                if score_result and score_result.final_score is not None
                else None
            ),
        })

        if decision == "admitted":
            admitted_found = True
            result.admitted_choice_id = choice.id
            result.admitted_display_order = choice.display_order

    # Final profile status (PR-1 ship — 3-way decision):
    #   any admit  → admitted (highest priority — first admit wins)
    #   no admit but ≥1 waitlist (quota-induced) → waitlisted
    #   all rejected (eligibility/score fail) → rejected
    has_waitlist = any(c.decision == "waitlisted" for c in sorted_choices)
    if admitted_found:
        final_status = "admitted"
    elif has_waitlist:
        final_status = "waitlisted"
    else:
        final_status = "rejected"
    result.final_status = final_status

    await db.flush()

    # Transition profile status: reviewing → result_published → final
    # (state machine forbids reviewing → admitted directly per PR-3B map).
    # P2 fix 2026-05-22: forward actor để 2 transition event_metadata +
    # status_history ghi đúng người trigger publish (trước đây actor_id=None).
    _, cb1 = await state_service.transition(
        db, profile, "result_published",
        actor=actor,
        source="choice_engine",
        event_metadata={"cascade_run": True, "admitted_count": 1 if admitted_found else 0},
    )
    _, cb2 = await state_service.transition(
        db, profile, final_status,
        actor=actor,
        source="choice_engine",
        event_metadata={
            "cascade_run": True,
            "admitted_choice_id": result.admitted_choice_id,
        },
    )

    log.info(
        "admission_choice_engine.evaluate_cascade",
        profile_id=profile.id,
        final_status=final_status,
        admitted_choice_id=result.admitted_choice_id,
        per_choice_count=len(result.per_choice_decisions),
    )

    # P2 fix 2026-05-22 — sync Lead.consultation_status_id +
    # pipeline_stage_id + funnel/KPI sau khi profile.status flip thật
    # (admitted/rejected). Trước đây V2 engine NỀN không gọi sync nên
    # lead remain stale ở sts06/sts07 (waitlisted floor / submitted) dù
    # admission_profile đã admitted. Legacy admission_service.py có sync
    # cho mọi state-flipping action (approve/reject/enroll/...); V2
    # parity với legacy contract qua lead_admission_sync mapping
    # (admitted → sts09, rejected → sts16 per ADMISSION_TO_LEAD_STATUS_MAP).
    # Same transaction (flush only) — caller commit cùng cascade atomically.
    # NOTE: result_published là intermediate state (no-op trong sync map),
    # nên chỉ cần gọi 1 lần sau cb2 transition tới final_status.
    from .lead_admission_sync import sync_lead_from_admission
    await sync_lead_from_admission(
        db=db,
        profile=profile,
        changed_by_user_id=actor.id if actor else None,
        reason="Choice engine cascade — publish_result",
    )

    # Admitted choice vừa chốt → re-snapshot Fee.resolved_* để row/filter/drawer
    # "Thu học phí" phản ánh ĐÚNG ngành trúng tuyển (gồm application fee tạo
    # pre-decision với snapshot NULL). Same transaction (flush only). Fail-soft.
    from .fee_calculation_service import (
        resnapshot_fee_academic_info_for_profile,
    )
    await resnapshot_fee_academic_info_for_profile(db, profile.id, profile=profile)

    # Chain callbacks: caller commits + awaits both dispatches
    async def chained_callback() -> None:
        if cb1 is not None:
            await cb1()
        if cb2 is not None:
            await cb2()

    return result, chained_callback


# ============================================================================
# Sub-3.2 — Router-facing service helper
# ============================================================================


async def publish_result(
    db: AsyncSession,
    profile: "AdmissionProfile",
    *,
    actor: Optional[Any] = None,
) -> Tuple[CascadeResult, Optional[Callable[[], Awaitable[None]]]]:
    """T6 publish-result service entry point (router-facing).

    Thin wrapper trên `evaluate_cascade()` adding pre-condition guards.
    Used by `POST /api/v2/admissions/{id}/publish-result` router (Sub-3.3).

    SIMPLIFIED FLOW 2026-05-15: bỏ T2 start-review explicit step (YAGNI
    cho solo-manager system). Endpoint giờ accept cả `submitted` lẫn
    `reviewing` state; nếu `submitted` → internal transition
    submitted→reviewing trước khi engine evaluate (atomic). State machine
    giữ nguyên — `reviewing` vẫn là intermediate state cho engine cascade
    audit trail (state_history ghi cả 2 transitions).

    PRE-CHECKS (raises BusinessRuleViolation):
        1. `profile.uses_choice_engine == True` — only multi-NV profiles
           publish via choice engine; legacy single-NV profiles flow qua
           existing `admission_service.review_*` paths.
        2. `profile.status` IN ("submitted", "reviewing") — manager click
           "Công bố kết quả" trực tiếp từ submitted (1-click) HOẶC từ
           reviewing (legacy 2-step still supported nếu admin set state
           manual qua state machine).

    NO `begin_nested()` wrap here — single-profile publish ships within
    the router's outer transaction. Batch-publish (future Phase 4 ship)
    would wrap per-profile in begin_nested with `dispatch_event(strict=True)`
    propagation per memory `dispatch-bundle-strict-required`. For single-
    profile case, FastAPI dependency rollback on exception suffices.

    Args:
        db: Caller async session.
        profile: AdmissionProfile to publish.
        actor: User triggering publish (manager/admin) — passed to
               state_service.transition() cho audit trail. Optional cho
               backward-compat (Phase 3 caller chưa pass).

    Returns:
        `(CascadeResult, post_commit_callback)` per V3.0 contract.
        Caller (router) commits db then awaits callback for
        notification outbox flush.

    Raises:
        BusinessRuleViolation: pre-check failure (engine flag / wrong state)
                                or downstream state machine edge rejection.
    """
    from . import admission_state_service as state_service

    if not getattr(profile, "uses_choice_engine", False):
        raise BusinessRuleViolation(
            "Hồ sơ không bật multi-NV choice engine — không thể publish qua engine"
        )
    if profile.status not in ("submitted", "reviewing"):
        raise BusinessRuleViolation(
            f"Hồ sơ phải ở trạng thái 'submitted' hoặc 'reviewing' để publish; "
            f"trạng thái hiện tại: '{profile.status}'"
        )
    # Lượt I (F230 — N11 suy owner đồng ý, C7, E1): công bố theo nguyện vọng là một lần xét ⇒ bỏ qua em có
    # Quyết định đã ký / đang chờ Admin quyết / mang dấu AppSheet (đơn lẻ ⇒ từ chối kèm lý do).
    from .council_decision_status_service import check_new_admission

    await check_new_admission(db, profile.id, "cong_bo_theo_nguyen_vong")

    # Đổi ngành: CHẶN công bố kết quả khi đang chu kỳ đổi ngành (học phí chưa
    # chốt / chờ kế toán) — không quyết định trúng tuyển với nghĩa vụ tiền chưa
    # xác nhận. Flag OFF → no-op. Đặt TRƯỚC auto-transition + cascade.
    from .fee_calculation_service import assert_major_change_cycle_closed
    await assert_major_change_cycle_closed(  # F13
        db,
        profile,
        message="Không thể công bố kết quả khi hồ sơ đang đổi ngành — chờ kế "
        "toán xác nhận học phí trước.",
    )

    # Fast-track nợ giấy tờ (C1.5) — DECISION GATE. A multi-NV profile can be
    # submitted WITH a document debt (acknowledge + reason), so it may sit at
    # ``submitted`` with owed docs still unverified. ``publish_result`` is the
    # multi-NV decision site (it runs the admit/reject cascade), so it must obey
    # the same "no decision while docs are owed" rule the legacy ``approve``
    # gate enforces — otherwise a manager could publish/admit a profile that has
    # not had its documents verified, side-stepping C1.5. Computed from the
    # persisted ``document_debt`` snapshot ∩ docs-not-yet-verified via the same
    # helper the FE-facing ``_compute_frontend_fields`` + the approve gate use
    # (one definition everywhere). A profile without a debt snapshot has no
    # outstanding codes → this is a no-op (no regression). Placed BEFORE the
    # auto-transition + any cascade so a blocked publish never mutates state.
    #
    # Local import: ``admission_service`` imports ``admission_choice_engine_
    # service`` (lazily, at call time) for the submit cascade, so a module-level
    # import here would risk a circular import. Importing the helper inside the
    # function defers resolution to call time, when both modules are fully
    # loaded — guaranteed cycle-free.
    from .admission_service import _outstanding_debt_for_approval

    outstanding = await _outstanding_debt_for_approval(db, profile)
    if outstanding:
        log.warning(
            "admission_choice_engine.publish_result_blocked_document_debt",
            profile_id=profile.id,
            actor_id=getattr(actor, "id", None),
            outstanding_debt_codes=outstanding,
        )
        raise BusinessRuleViolation(
            "Hồ sơ còn nợ giấy tờ chưa bổ sung/xác minh đủ, không thể công bố "
            "kết quả. Cần verify đủ giấy tờ trước khi công bố."
        )

    # Auto-transition submitted → reviewing trước engine cascade. Engine
    # vẫn cần reviewing state làm intermediate (per state_machine T6 edge:
    # reviewing → result_published only). transition() handle audit log
    # + dispatch event ADMISSION_REVIEW_STARTED nếu rule cấu hình.
    if profile.status == "submitted":
        await state_service.transition(
            db,
            profile,
            "reviewing",
            actor=actor,
            reason="Auto-transition trước engine cascade (publish_result)",
            source="api",
        )

    # P2 fix 2026-05-22: forward actor xuống cascade để 2 transition
    # reviewing→result_published→final ghi đúng actor_id vào audit trail.
    # F259: công bố bị PostgreSQL chọn huỷ vì vòng chờ khoá ⇒ 409 "thử lại" (router không commit, callback
    # không chạy), không 500. Lỗi có thể nổi thẳng, HOẶC bị một lớp "fail-soft" bên dưới bắt (vd
    # ``resnapshot_fee_academic_info_for_profile`` bọc ``db.execute`` — autoflush hỏng đã LÙI cả giao dịch) ⇒ kiểm
    # giao dịch còn sống trước khi trả cho router commit.
    from sqlalchemy.exc import DBAPIError

    from ..repositories.council_decision_repository import db_error_codes
    from ..utils.exceptions import ConflictError

    # SQLSTATE đọc bằng ``db_error_codes`` (thuộc tính, không đọc chữ ngoại lệ — guard che log §6).
    try:
        result = await evaluate_cascade(db, profile, actor=actor)
    except DBAPIError as e:
        if db_error_codes(e)[0] == _qos.SQLSTATE_DEADLOCK:
            raise ConflictError(_qos.CONFLICT_MESSAGE) from None
        raise
    transaction = db.sync_session.get_transaction()
    if transaction is not None and not transaction.is_active:
        root_error = _qos.transaction_root_error(transaction)  # D.2: một chỗ đọc thuộc tính riêng của SQLAlchemy
        if db_error_codes(root_error)[0] == _qos.SQLSTATE_DEADLOCK:
            raise ConflictError(_qos.CONFLICT_MESSAGE)
        if root_error is not None:
            raise root_error
    return result


# ============================================================================
# Sub-3.2 — Waitlist promote helper (T10)
# ============================================================================


async def promote_waitlisted_choice(
    db: AsyncSession,
    choice: "AdmissionProfileChoice",
    profile: "AdmissionProfile",
    actor: Any,
    reason: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """T10 manual promote: waitlisted → admitted (admin action).

    Used by `POST /api/v2/admissions/{profile_id}/waitlist-promote`
    (Sub-3.4 router, profile-scoped per Casbin policy LIVE prod — see
    DRIFT-01 sync from Plan v0.7 line 437 stale choice-scoped path).
    Uses PR-3B Sub-2 `TRANSITION_PAIR_TO_EVENT` source-aware mapping:
    `(waitlisted, admitted)` fires `ADMISSION_WAITLIST_PROMOTED` (NOT
    generic `ADMISSION_DECISION_ADMITTED` from target alone).

    PRE-CHECKS:
        1. `choice.decision == "waitlisted"` — only waitlisted choices
           can be promoted
        2. `profile.status == "waitlisted"` — must match (engine sets
           both together per cascade)

    Returns:
        `(result_dict, post_commit_callback)` per V3.0 contract.
    """
    from . import admission_state_service as state_service

    if choice.decision != "waitlisted":
        raise BusinessRuleViolation(
            f"Nguyện vọng phải ở quyết định 'waitlisted'; current: '{choice.decision}'"
        )
    if profile.status != "waitlisted":
        raise BusinessRuleViolation(
            f"Hồ sơ phải ở trạng thái 'waitlisted'; current: '{profile.status}'"
        )
    # Lượt I (F230): đưa em danh sách chờ lên trúng tuyển = một lần xét ⇒ như ``publish_result``.
    from .council_decision_status_service import check_new_admission

    await check_new_admission(db, profile.id, "cong_bo_theo_nguyen_vong")

    # PR-1 (2026-05-28) — Re-check capacity AT promote-time. Cascade
    # capacity gate only fires at T6; between T6 and T10 (admin click)
    # other profiles may have admitted into the same path/academic_info
    # and exhausted the quota. Without this gate, T10 silently
    # over-admits beyond admit_quota / annual_admission_quota.
    # Raise BusinessRuleViolation (NOT waitlist again) — admin must
    # see the error, evaluate seat-freeing options (reject another
    # admit, or wait for cancellation), then retry explicitly.
    # F230 (Codex 22-11 A-P4; owner Q2, Q3): hồ sơ ĐÃ khoá ở ``deps.py`` ⇒ khoá năm chia sẻ bản KHÔNG CHỜ; rồi MỘT lần khoá ô — ô
    # của nguyện vọng được chuyển ∪ mọi ô Phần A của em (ngành theo lead + năm). Chỉ khoá: phép xét chỗ dưới đây không đổi.
    quota_years = await _qos.try_lock_years_of_profiles(db, [profile.id])
    await _qos.lock_quota_for_profiles(
        db,
        locked_years=quota_years,
        profile_ids=[profile.id],
        extra_ai_ids=[getattr(choice.admission_path, "academic_info_id", None)],
        extra_path_ids=[choice.admission_path.id],
    )
    capacity = await check_choice_admit_capacity(
        db,
        path=choice.admission_path,
        admission_profile_id=profile.id,
    )
    if not capacity.allowed:
        raise BusinessRuleViolation(
            f"Không thể promote — chỉ tiêu đã hết "
            f"(reason={capacity.reason_code}, detail={capacity.detail}). "
            f"Cần giải phóng ghế trước khi promote (reject hồ sơ khác "
            f"hoặc đợi candidate cancel)."
        )

    # Update choice decision FIRST so audit trail captures the source
    choice.decision = "admitted"
    await db.flush()

    # State transition fires ADMISSION_WAITLIST_PROMOTED via PAIR map
    _, callback = await state_service.transition(
        db, profile, "admitted",
        actor=actor,
        reason=reason,  # Optional audit context (Sub-3.4 router passes payload.reason)
        source="waitlist_promote",
        event_metadata={
            "promoted_from_waitlist": True,
            "choice_id": choice.id,
            "display_order": choice.display_order,
        },
    )

    # P2 fix 2026-05-22 — sync Lead/Pipeline sau khi profile.status flip
    # waitlisted → admitted. Trước đây V2 promote không sync nên Lead vẫn
    # ở sts07 dù admission đã admitted. Mapping admitted → sts09 per
    # ADMISSION_TO_LEAD_STATUS_MAP. `profile.lead` đã eager-load ở IDOR
    # gate `get_admission_for_manager` (deps.py:2209).
    from .lead_admission_sync import sync_lead_from_admission
    await sync_lead_from_admission(
        db=db,
        profile=profile,
        changed_by_user_id=actor.id if actor else None,
        reason=reason or "Waitlist promote — manual admin",
    )

    # Waitlist promote ĐỔI ngành trúng tuyển → re-snapshot Fee.resolved_* để các
    # fee đã tồn tại (application/tuition) không stale ngành cũ. Fail-soft, same
    # transaction (flush only).
    from .fee_calculation_service import (
        resnapshot_fee_academic_info_for_profile,
    )
    await resnapshot_fee_academic_info_for_profile(db, profile.id, profile=profile)

    return (
        {
            "choice_id": choice.id,
            "decision": "admitted",
            "profile_id": profile.id,
            "profile_status": "admitted",
        },
        callback,
    )


# ============================================================================
# Wave 5 — Waitlist reject helper (T11) — ship 2026-05-16
# ============================================================================


async def reject_waitlisted_choice(
    db: AsyncSession,
    choice: "AdmissionProfileChoice",
    profile: "AdmissionProfile",
    actor: Any,
    reason: str,
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """T11 manual reject: waitlisted → rejected (admin/manager action).

    Used by `POST /api/v2/admissions/{profile_id}/waitlist-reject`
    (Wave 5 ship 2026-05-16). Mirror semantic của
    `promote_waitlisted_choice` (T10) — manager/admin manually finalize
    candidate dự bị → trượt khi đợt closes + slot không mở.

    Uses PR-3B Sub-2 `TRANSITION_PAIR_TO_EVENT` source-aware mapping:
    `(waitlisted, rejected)` fires `ADMISSION_WAITLIST_REJECTED` (NOT
    generic `ADMISSION_DECISION_REJECTED` từ T9 engine cascade).
    Notification consumers cần distinguish first-pass reject (T9) vs
    second-pass admin finalize (T11) cho audit + candidate UX.

    PRE-CHECKS:
        1. `choice.decision == "waitlisted"` — only waitlisted choices
           can be rejected via T11 path (T9 cascade reject covers other)
        2. `profile.status == "waitlisted"` — must match (engine sets
           both together per cascade)

    Difference vs promote:
        - `reason` REQUIRED min 10 chars (admin justify negative
          decision per memory phase3-pr-3d-b-backlog "DELETE audit +
          reason"). Promote reason optional vì positive outcome.

    Returns:
        `(result_dict, post_commit_callback)` per V3.0 contract.
    """
    from . import admission_state_service as state_service

    if choice.decision != "waitlisted":
        raise BusinessRuleViolation(
            f"Nguyện vọng phải ở quyết định 'waitlisted'; current: '{choice.decision}'"
        )
    if profile.status != "waitlisted":
        raise BusinessRuleViolation(
            f"Hồ sơ phải ở trạng thái 'waitlisted'; current: '{profile.status}'"
        )

    # Update choice decision FIRST so audit trail captures the source
    choice.decision = "rejected"
    await db.flush()

    # State transition fires ADMISSION_WAITLIST_REJECTED via PAIR map
    _, callback = await state_service.transition(
        db, profile, "rejected",
        actor=actor,
        reason=reason,  # Required audit context
        source="waitlist_reject",
        event_metadata={
            "rejected_from_waitlist": True,
            "choice_id": choice.id,
            "display_order": choice.display_order,
            "reason": reason,
        },
    )

    # P2 fix 2026-05-22 — sync Lead/Pipeline sau khi profile.status flip
    # waitlisted → rejected. Trước đây V2 reject không sync. Mapping
    # rejected → sts16 per ADMISSION_TO_LEAD_STATUS_MAP.
    from .lead_admission_sync import sync_lead_from_admission
    await sync_lead_from_admission(
        db=db,
        profile=profile,
        changed_by_user_id=actor.id if actor else None,
        reason=reason,
    )

    return (
        {
            "choice_id": choice.id,
            "decision": "rejected",
            "profile_id": profile.id,
            "profile_status": "rejected",
        },
        callback,
    )


# ============================================================================
# Sub-3.2 — Admin rollback helper (T17)
# ============================================================================


async def admin_rollback_profile(
    db: AsyncSession,
    profile: "AdmissionProfile",
    reason: str,
    actor: Any,
    allow_major_change: bool = False,
) -> Tuple[Dict[str, Any], Optional[Callable[[], Awaitable[None]]]]:
    """T17 admin-rollback: any non-final state → draft (admin-only).

    Used by `POST /api/v2/admissions/{id}/admin-rollback`. Uses PR-3C
    Sub-3.5 `TRANSITION_PAIR_TO_EVENT` extension (11 pair entries) —
    `(<any_source>, "draft")` fires `ADMISSION_ROLLED_BACK` source-aware.

    PRE-CHECKS:
        1. `profile.status NOT IN ("enrolled", "withdrawn")` — terminal
           states cannot be rolled back per state machine (no `→ DRAFT`
           edges from those sources).
        2. `reason` mandatory, min 10 chars (caller already validated via
           schema; defensive re-check here).

    Returns:
        `(result_dict, post_commit_callback)` with `rolled_back_from`
        capture for audit response.
    """
    from . import admission_state_service as state_service

    rolled_back_from = profile.status

    if rolled_back_from in ("enrolled", "withdrawn"):
        raise BusinessRuleViolation(
            f"Hồ sơ ở trạng thái cuối ('{rolled_back_from}') không thể rollback"
        )
    if not reason or len(reason.strip()) < 10:
        raise BusinessRuleViolation(
            "Lý do rollback bắt buộc, tối thiểu 10 ký tự"
        )
    # Lượt I (F230, owner C5 + E1): không trả về Nháp em có Quyết định đã ký / dấu AppSheet — TRƯỚC nhánh
    # "đã ở Nháp" (vẫn mở chu kỳ đổi ngành), từ chối yêu cầu hoàn, mở chu kỳ đổi ngành. Chốt cuối:
    # ``transition``.
    from .council_decision_status_service import early_check_status_lock

    await early_check_status_lock(db, profile.id, "tra_ve_nhap")

    # W9-J.7.idem fix 2026-05-16: idempotent no-op khi đã ở 'draft'.
    # Trước: state machine raise "Invalid transition: draft → draft"
    # → 400 confusing UX ("not allowed"). Sau: 200 với
    # `already_at_target=true` cho FE phân biệt no-op vs actual rollback.
    if rolled_back_from == "draft":
        # Đổi ngành: PHẢI xử cờ TRƯỚC khi return sớm. Chu kỳ đổi ngành mở qua
        # admin-rollback đặt hồ sơ ở 'draft', nên nếu bỏ qua nhánh này thì:
        #   * ``allow=False`` (huỷ chu kỳ) không bao giờ clear được cờ — mà ở
        #     'draft' cũng không còn đường nào khác (request_revision bất khả từ
        #     draft) ⇒ hồ sơ KẸT VĨNH VIỄN sau mọi gate, chỉ sửa được bằng SQL;
        #   * ``allow=True`` im lặng trả 200 với major_change_requested=false —
        #     đúng kiểu "im lặng bỏ qua" mà bản vá fail-closed đã diệt; giờ
        #     ``maybe_open_major_change_cycle`` raise 400 (status draft =
        #     post_decision) nên admin biết chu kỳ KHÔNG mở.
        from .fee_calculation_service import maybe_open_major_change_cycle
        _mc_opened_at_target = await maybe_open_major_change_cycle(
            db, profile, allow_major_change=allow_major_change
        )
        return (
            {
                "profile_id": profile.id,
                "status": "draft",
                "rolled_back_from": "draft",
                "already_at_target": True,
                "major_change_requested": _mc_opened_at_target,
            },
            None,
        )

    # F1: if rolling back FROM withdrawal_pending, reject any pending refund the
    # withdraw orchestrator auto-filed — else it could later be processed and
    # return money on the re-activated profile (parity with cancel_withdrawal).
    # Raises 400 if a refund is already approved + awaiting processing.
    if rolled_back_from == "withdrawal_pending":
        from .payment_service import RefundService
        from .admission_service import _get_system_application_fee_user

        _rej_id = getattr(actor, "id", None) or (
            await _get_system_application_fee_user(db)
        ).id
        await RefundService(db).reject_open_refunds_for_profile(
            profile.id,
            reason=f"Hủy quy trình rút (admin rollback) hồ sơ #{profile.id}",
            rejector_id=_rej_id,
        )

    # F230 (Codex 22-11 A-P4; owner Q3, Q4): trả về Nháp em đang chiếm chỗ TRẢ chỗ ⇒ khoá ô của em (chỉ khoá, không cảnh báo; trả chỗ
    # thì không khoá dòng nhóm ngành, lý do ở ``_qos.lock_quota_cells``).
    # Hồ sơ ĐÃ khoá ở ``deps.py`` ⇒ khoá năm chia sẻ bản KHÔNG CHỜ (cấu hình cùng năm đang chạy ⇒ 409 "thử lại").
    quota_years = await _qos.try_lock_years_of_profiles(db, [profile.id])
    await _qos.lock_quota_for_profiles(db, locked_years=quota_years, profile_ids=[profile.id], lock_groups=False)

    # Đổi ngành: mở chu kỳ TRƯỚC transition (đọc status GỐC = rolled_back_from để
    # kiểm pre-decision). Set major_change_requested nếu đủ điều kiện; raise nếu
    # còn chu kỳ chờ kế toán. Flag OFF / post-decision → no-op.
    from .fee_calculation_service import maybe_open_major_change_cycle
    major_change_opened = await maybe_open_major_change_cycle(
        db, profile, allow_major_change=allow_major_change
    )

    _, callback = await state_service.transition(
        db, profile, "draft",
        actor=actor,
        reason=reason,
        source="admin_rollback",
        event_metadata={
            "rolled_back_from": rolled_back_from,
            "actor_id": getattr(actor, "id", None),
            "major_change_requested": major_change_opened,
        },
    )

    return (
        {
            "profile_id": profile.id,
            "status": "draft",
            "rolled_back_from": rolled_back_from,
            "major_change_requested": major_change_opened,
        },
        callback,
    )
