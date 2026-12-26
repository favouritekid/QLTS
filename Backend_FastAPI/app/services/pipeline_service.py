# app/services/pipeline_service.py
"""
Pipeline Configuration Service - Manages pipeline stages and consultation statuses.
"""
import json
from typing import Callable, List, Optional, Tuple

import structlog
from sqlalchemy import func, select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .. import models, schemas
from ..config import settings
# ✅ Import Redis utilities including distributed lock
from ..database import (
    safe_redis_delete,
    safe_redis_get,
    safe_redis_set,
    redis_distributed_lock,  # ✅ TASK 5.4: Replace asyncio.Lock with Redis distributed lock
)
from ..utils.exceptions import BadRequest, DuplicateResourceError, ResourceNotFoundError

log = structlog.get_logger(__name__)

# ===============================================================
# LOSS REASON TAXONOMY (Single Source of Truth)
# ===============================================================

LOSS_REASONS = [
    {"code": "PRICE_HIGH", "label": "Học phí", "icon": "💰", "category": "price", "is_recoverable": True, "action_hint": "Xem xét chính sách học bổng/ưu đãi"},
    {"code": "LOCATION_FAR", "label": "Xa nhà", "icon": "📍", "category": "logistics", "is_recoverable": True, "action_hint": "Hỗ trợ thông tin ký túc xá/di chuyển"},
    {"code": "CHOSE_COMPETITOR", "label": "Trường khác", "icon": "🎓", "category": "competitor", "is_recoverable": False, "action_hint": "Phân tích USP và cải thiện pitch"},
    {"code": "NO_CONTACT", "label": "K.liên lạc", "icon": "📞", "category": "contact", "is_recoverable": True, "action_hint": "Cải thiện quy trình follow-up"},
    {"code": "TIMING_BAD", "label": "Chưa sẵn sàng", "icon": "⏰", "category": "timing", "is_recoverable": True, "action_hint": "Nurture leads chưa ready"},
    {"code": "OTHER", "label": "Khác", "icon": "❓", "category": "other", "is_recoverable": True, "action_hint": "Phân tích và có chiến lược xử lý"},
]


def get_loss_reasons() -> list[dict]:
    """Return the canonical loss reason taxonomy (read-only, no DB needed)."""
    return LOSS_REASONS


def ensure_loss_reason(
    status: models.ConsultationStatus, loss_reason_code: Optional[str]
) -> None:
    """Kết quả từ chối, kể cả chưa phải trạng thái cuối, phải kèm một lý do trong ``LOSS_REASONS``."""
    if status.outcome_type != "negative":
        return
    if loss_reason_code not in {reason["code"] for reason in LOSS_REASONS}:
        raise BadRequest(detail="Vui lòng chọn lý do từ chối trước khi lưu.")


# --- ✅ Cache Key and TTL Configuration ---
PIPELINE_STAGES_CACHE_KEY = "pipeline:all_stages"
PIPELINE_STATUSES_CACHE_KEY = "pipeline:all_statuses"
CACHE_TTL = settings.CONFIG_CACHE_TTL_SECONDS  # e.g., 3600s

# ✅ TASK 5.4: Removed asyncio.Lock - Now using Redis distributed locks
# This enables proper cache synchronization across multiple workers/pods
# Old: _pipeline_cache_lock = asyncio.Lock()
# Old: _status_cache_lock = asyncio.Lock()
# ----------------------------------------------


# ===============================================================
# CHỨC NĂNG CACHE
# ===============================================================


async def get_all_pipeline_stages(db: AsyncSession) -> List[dict]:
    """Lấy tất cả Pipeline Stages (Hỗ trợ Cache + Chống Cache Stampede)."""
    log.debug("Fetching all pipeline stages", cache_key=PIPELINE_STAGES_CACHE_KEY)

    # 1. Thử cache trước
    try:
        cached_data = await safe_redis_get(PIPELINE_STAGES_CACHE_KEY)
        if cached_data:
            log.debug("Cache hit for pipeline stages")
            return json.loads(cached_data)
    except Exception as e_redis_get:
        log.error(
            "Failed to get pipeline stages from cache",
            cache_key=PIPELINE_STAGES_CACHE_KEY,
            error=str(e_redis_get),
        )

    log.debug("Cache miss for pipeline stages, acquiring distributed lock...")

    # 2. Cache Miss -> Acquire Redis Distributed Lock
    # ✅ TASK 5.4: Using Redis distributed lock (works across workers/pods)
    async with redis_distributed_lock("pipeline_stages_cache", timeout=10):
        # 2a. Double-check cache (another worker may have refreshed it)
        try:
            cached_data_after_lock = await safe_redis_get(PIPELINE_STAGES_CACHE_KEY)
            if cached_data_after_lock:
                log.debug("Cache hit (after acquiring distributed lock) for pipeline stages")
                return json.loads(cached_data_after_lock)
        except Exception:
            pass  # Ignore, we'll query DB

        log.debug("Cache miss (after acquiring distributed lock), querying DB")

        # ✅ SPRINT 4 REFACTORED: Use PipelineRepository for data access
        from app.repositories import PipelineRepository
        
        repo = PipelineRepository(db)
        stages_models = await repo.get_all_stages_ordered()

        # 4. Chuyển đổi models sang list[dict] (include CRM fields)
        stages_data = [
            {
                "id": s.id,
                "name": s.name,
                "order": s.order,
                "is_final_stage": s.is_final_stage,
                # `color_code` la COT THAT tren bang `pipeline_stage`
                # (nullable=False, default "#6B7280"). Truoc day projection
                # nay bo sot no, nen `response_model=schemas.PipelineStage`
                # bom DEFAULT cua schema vao va ca hai endpoint an ham nay -
                # GET /api/pipeline/all va GET /api/pipeline/stages - luon tra
                # "#6B7280" cho MOI stage, bat ke gia tri trong DB. Frontend
                # doc `stage.color_code` (PipelineColumn, LeadsTable,
                # BulkStageDialog) nen moi stage hien mau xam nhu nhau, va
                # nhanh fallback `STAGE_COLORS[stage.id]` khong bao gio chay
                # vi chuoi default van truthy. Projection cua
                # `get_all_consultation_statuses` VAN LUON lay `color_code` -
                # stage la nhanh duy nhat bi sot.
                "color_code": s.color_code,
            }
            for s in stages_models
        ]

        # 5. Lưu vào cache
        try:
            await safe_redis_set(
                PIPELINE_STAGES_CACHE_KEY, json.dumps(stages_data), ex=CACHE_TTL
            )
            log.debug("Stored pipeline stages in cache", ttl=CACHE_TTL)
        except Exception as e_redis_set:
            log.error(
                "Failed to set pipeline stages in cache",
                cache_key=PIPELINE_STAGES_CACHE_KEY,
                error=str(e_redis_set),
            )

        # 6. Trả về (lock được tự động giải phóng)
        return stages_data


async def get_all_consultation_statuses(
    db: AsyncSession,
) -> List[dict]:
    """Lấy tất cả Consultation Statuses (Hỗ trợ Cache + Chống Cache Stampede)."""
    log.debug(
        "Fetching all consultation statuses", cache_key=PIPELINE_STATUSES_CACHE_KEY
    )

    # 1. Thử cache
    try:
        cached_data = await safe_redis_get(PIPELINE_STATUSES_CACHE_KEY)
        if cached_data:
            log.debug("Cache hit for consultation statuses")
            return json.loads(cached_data)
    except Exception as e_redis_get:
        log.error(
            "Failed to get consultation statuses from cache",
            cache_key=PIPELINE_STATUSES_CACHE_KEY,
            error=str(e_redis_get),
        )

    log.debug("Cache miss for consultation statuses, acquiring distributed lock...")

    # 2. Cache Miss -> Acquire Redis Distributed Lock
    # ✅ TASK 5.4: Using Redis distributed lock (works across workers/pods)
    async with redis_distributed_lock("pipeline_statuses_cache", timeout=10):
        # 2a. Double-check cache (another worker may have refreshed it)
        try:
            cached_data_after_lock = await safe_redis_get(PIPELINE_STATUSES_CACHE_KEY)
            if cached_data_after_lock:
                log.debug("Cache hit (after acquiring distributed lock) for statuses")
                return json.loads(cached_data_after_lock)
        except Exception:
            pass  # Ignore, we'll query DB

        log.debug("Cache miss (after acquiring distributed lock), querying DB")

        # ✅ SPRINT 4 REFACTORED: Use PipelineRepository for data access
        from app.repositories import PipelineRepository
        
        repo = PipelineRepository(db)
        statuses_models = await repo.get_all_statuses()

        # 4. Chuyển đổi models sang list[dict] (include CRM fields)
        statuses_data = [
            {
                "id": s.id,
                "name": s.name,
                "color_code": s.color_code,
                "stage_id": s.stage_id,
                "outcome_type": s.outcome_type.value,
                "is_universal": s.is_universal,
                "updates_pipeline": s.updates_pipeline,
                # FSM v3.0 fields (previously missing)
                "code": s.code,
                "is_final": s.is_final,
                "status_type": s.status_type.value,
                "selectable_mode": s.selectable_mode.value,
                "counts_for_funnel": s.counts_for_funnel,
                "phase": s.phase,
                "description": s.description,
                "display_order": s.display_order,
                "legacy_status": s.legacy_status,
            }
            for s in statuses_models
        ]

        # 5. Lưu vào cache
        try:
            await safe_redis_set(
                PIPELINE_STATUSES_CACHE_KEY, json.dumps(statuses_data), ex=CACHE_TTL
            )
            log.debug("Stored consultation statuses in cache", ttl=CACHE_TTL)
        except Exception as e_redis_set:
            log.error(
                "Failed to set consultation statuses in cache",
                cache_key=PIPELINE_STATUSES_CACHE_KEY,
                error=str(e_redis_set),
            )

        # 6. Trả về (lock được tự động giải phóng)
        return statuses_data


async def invalidate_pipeline_cache():
    """Xóa cache của pipeline (stages và statuses)."""
    try:
        await safe_redis_delete(PIPELINE_STAGES_CACHE_KEY)
        await safe_redis_delete(PIPELINE_STATUSES_CACHE_KEY)
        log.info(
            "Pipeline cache invalidated successfully.",
            keys=[PIPELINE_STAGES_CACHE_KEY, PIPELINE_STATUSES_CACHE_KEY],
        )
    except Exception as e:
        log.error("Failed to invalidate pipeline cache", error=str(e))


# ===============================================================
# HELPER (NỘI BỘ)
# ===============================================================


async def _get_stage_by_id(db: AsyncSession, stage_id: str) -> models.PipelineStage:
    stage = await db.get(models.PipelineStage, stage_id)
    if not stage:
        raise ResourceNotFoundError(detail=f"Pipeline Stage '{stage_id}' not found.")
    return stage


async def _get_status_by_id(
    db: AsyncSession, status_id: str
) -> models.ConsultationStatus:
    status = await db.get(models.ConsultationStatus, status_id)
    if not status:
        raise ResourceNotFoundError(
            detail=f"Consultation Status '{status_id}' not found."
        )
    return status


async def _nap_stage_de_tra_ve(
    db: AsyncSession, status: models.ConsultationStatus
) -> models.ConsultationStatus:
    """Nạp sẵn quan hệ ``stage`` trước khi trả object ra tầng HTTP.

    ``schemas.ConsultationStatus`` LUÔN chứa ``stage: Optional[PipelineStage]``,
    còn quan hệ trên model là ``relationship(...)`` mặc định lazy. Khi FastAPI
    serialise object chưa nạp ``stage``, SQLAlchemy thử phát IO ngoài greenlet và
    ném ``MissingGreenlet`` -> ``ResponseValidationError`` -> **500**.

    Ba endpoint dùng ``response_model=schemas.ConsultationStatus`` (tạo, xem chi
    tiết, cập nhật) đều dính. Các endpoint TRẢ DANH SÁCH thì không, vì
    ``pipeline_repository.get_statuses_for_stage``/``get_universal_statuses`` đã
    có ``selectinload(ConsultationStatus.stage)`` — hàng rào đã tồn tại, chỉ
    chưa phủ đường trả MỘT bản ghi.

    ⚠️ KHÔNG đặt ``lazy="selectin"`` trên quan hệ: ``models.ConsultationStatus``
    được truy vấn ở hàng trăm chỗ (officer/lead/kpi repository, fsm_engine…),
    phần lớn không cần ``stage``; bật toàn cục là thêm một SELECT vào nhiều
    đường nóng để chữa ba endpoint quản trị.

    ⚠️ Và KHÔNG nạp bên trong ``_get_status_by_id``: hàm ấy còn phục vụ các
    đường thuần logic (kiểm chuyển trạng thái) vốn không serialise gì.
    """
    await db.refresh(status, ["stage"])
    return status


# ===============================================================
# CRUD CHO PIPELINE STAGE
# ===============================================================


async def create_pipeline_stage(
    db: AsyncSession,
    stage_in: schemas.PipelineStageCreate,
    current_user: Optional[models.User] = None
) -> Tuple[models.PipelineStage, Callable]:
    """
    Create a new pipeline stage.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (pipeline_stage, post_commit_callback)
    """
    try:
        # 1. Kiểm tra ID đã tồn tại
        existing_id = await db.get(models.PipelineStage, stage_in.id)
        if existing_id:
            raise DuplicateResourceError(
                f"Pipeline Stage ID '{stage_in.id}' already exists."
            )

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 2. Kiểm tra 'name' đã tồn tại
        if await repo.check_stage_name_exists(stage_in.name):
            raise DuplicateResourceError(
                f"Pipeline Stage name '{stage_in.name}' already exists."
            )

        # 3. Kiểm tra 'order' đã tồn tại
        if await repo.check_stage_order_exists(stage_in.order):
            raise DuplicateResourceError(
                f"Pipeline Stage order '{stage_in.order}' already exists."
            )

        # 4. Tạo
        db_stage = models.PipelineStage(**stage_in.model_dump())
        db.add(db_stage)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()
        await db.refresh(db_stage)

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info("Created new pipeline stage, cache invalidated", stage_id=db_stage.id)

        return db_stage, _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error("Failed to create pipeline stage", error=str(e), exc_info=True)
        raise e


async def get_pipeline_stage(db: AsyncSession, stage_id: str) -> models.PipelineStage:
    """Lấy chi tiết 1 stage (không cache, vì chỉ dùng cho admin)."""
    return await _get_stage_by_id(db, stage_id)


async def update_pipeline_stage(
    db: AsyncSession,
    stage_id: str,
    stage_in: schemas.PipelineStageUpdate,
    current_user: Optional[models.User] = None
) -> Tuple[models.PipelineStage, Callable]:
    """
    Update a pipeline stage.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (pipeline_stage, post_commit_callback)
    """
    try:
        db_stage = await _get_stage_by_id(db, stage_id)
        update_data = stage_in.model_dump(exclude_unset=True)

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 1. Kiểm tra 'name' (nếu thay đổi)
        if "name" in update_data and update_data["name"] != db_stage.name:
            if await repo.check_stage_name_exists(update_data["name"], exclude_id=stage_id):
                raise DuplicateResourceError(
                    f"Pipeline Stage name '{update_data['name']}' already in use."
                )

        # 2. Kiểm tra 'order' (nếu thay đổi)
        if "order" in update_data and update_data["order"] != db_stage.order:
            if await repo.check_stage_order_exists(update_data["order"], exclude_id=stage_id):
                raise DuplicateResourceError(
                    f"Pipeline Stage order '{update_data['order']}' already in use."
                )

        # 3. Cập nhật
        for key, value in update_data.items():
            setattr(db_stage, key, value)

        db.add(db_stage)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()
        await db.refresh(db_stage)

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info("Updated pipeline stage, cache invalidated", stage_id=db_stage.id)

        return db_stage, _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error(
            "Failed to update pipeline stage",
            stage_id=stage_id,
            error=str(e),
            exc_info=True,
        )
        raise e


async def delete_pipeline_stage(
    db: AsyncSession,
    stage_id: str,
    current_user: Optional[models.User] = None
) -> Tuple[None, Callable]:
    """
    Delete a pipeline stage.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (None, post_commit_callback)
    """
    try:
        db_stage = await _get_stage_by_id(db, stage_id)

        # Store data before deletion for socket event
        stage_data = {
            "id": db_stage.id,
            "name": db_stage.name,
            "order": db_stage.order,
        }

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 1. KIỂM TRA RÀNG BUỘC (QUAN TRỌNG)
        child_status_count = await repo.count_statuses_by_stage(stage_id)
        if child_status_count > 0:
            raise DuplicateResourceError(
                f"Cannot delete stage '{stage_id}'. It has {child_status_count} consultation statuses linked to it."
            )

        # 2. Xóa
        await db.delete(db_stage)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info("Deleted pipeline stage, cache invalidated", stage_id=stage_id)

        return None, _post_commit

    except Exception as e:
        log.error(
            "Failed to delete pipeline stage",
            stage_id=stage_id,
            error=str(e),
            exc_info=True,
        )
        raise e


# ===============================================================
# CRUD CHO CONSULTATION STATUS
# ===============================================================


async def create_consultation_status(
    db: AsyncSession,
    status_in: schemas.ConsultationStatusCreate,
    current_user: Optional[models.User] = None
) -> Tuple[models.ConsultationStatus, Callable]:
    """
    Create a new consultation status.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (consultation_status, post_commit_callback)
    """
    try:
        # 1. Kiểm tra ID
        existing_id = await db.get(models.ConsultationStatus, status_in.id)
        if existing_id:
            raise DuplicateResourceError(
                f"Consultation Status ID '{status_in.id}' already exists."
            )

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 2. Kiểm tra 'name' đã tồn tại
        if await repo.check_status_name_exists(status_in.name):
            raise DuplicateResourceError(
                f"Consultation Status name '{status_in.name}' already exists."
            )

        # 3. Kiểm tra Stage cha
        await _get_stage_by_id(
            db, status_in.stage_id
        )  # Sẽ ném 404 nếu stage_id không tồn tại

        # ✅ NEW: Validate universal status constraints
        if status_in.is_universal and status_in.legacy_status:
            log.warning(
                "Creating universal status with legacy_status override",
                status_id=status_in.id,
                status_name=status_in.name,
                legacy_status=status_in.legacy_status,
                recommendation="Universal statuses should not have legacy_status. "
                              "The legacy status derivation is bypassed when updates_pipeline=false.",
            )
            # Note: Không raise error, chỉ warning vì có thể có use case hợp lệ

        # ✅ CRITICAL FIX: Convert Pydantic model to dict with proper enum handling
        create_data = status_in.model_dump(mode='python')

        # ✅ FORCE outcome_type to lowercase (handle ALL possible formats)
        if "outcome_type" in create_data:
            val = create_data["outcome_type"]

            # Log for debugging
            log.debug(
                "Converting outcome_type",
                original_value=val,
                original_type=type(val).__name__
            )

            # Force to lowercase string regardless of input type
            if isinstance(val, models.OutcomeTypeEnum):
                # Enum object -> get .value
                create_data["outcome_type"] = val.value.lower()
            elif isinstance(val, str):
                # String -> force lowercase
                create_data["outcome_type"] = val.lower()
            elif hasattr(val, 'value'):
                # Any object with .value attribute
                create_data["outcome_type"] = str(val.value).lower()
            else:
                # Last resort: stringify and lowercase
                create_data["outcome_type"] = str(val).lower()

            log.debug(
                "Converted outcome_type",
                converted_value=create_data["outcome_type"]
            )

        # 4. Tạo model với dữ liệu đã làm sạch
        db_status = models.ConsultationStatus(**create_data)

        db.add(db_status)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()
        await db.refresh(db_status)

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info(
                "Created new consultation status, cache invalidated", status_id=db_status.id
            )

        return await _nap_stage_de_tra_ve(db, db_status), _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error("Failed to create consultation status", error=str(e), exc_info=True)
        raise e


async def get_consultation_status(
    db: AsyncSession, status_id: str
) -> models.ConsultationStatus:
    """Lấy chi tiết 1 status (không cache, vì chỉ dùng cho admin)."""
    return await _nap_stage_de_tra_ve(db, await _get_status_by_id(db, status_id))


async def update_consultation_status(
    db: AsyncSession,
    status_id: str,
    status_in: schemas.ConsultationStatusUpdate,
    current_user: Optional[models.User] = None
) -> Tuple[models.ConsultationStatus, Callable]:
    """
    Update a consultation status.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (consultation_status, post_commit_callback)
    """
    try:
        db_status = await _get_status_by_id(db, status_id)
        update_data = status_in.model_dump(exclude_unset=True, mode='python')

        # ✅ FORCE outcome_type to lowercase if present
        if "outcome_type" in update_data:
            val = update_data["outcome_type"]

            log.debug(
                "Converting outcome_type for update",
                original_value=val,
                original_type=type(val).__name__
            )

            # Force to lowercase string regardless of input type
            if isinstance(val, models.OutcomeTypeEnum):
                update_data["outcome_type"] = val.value.lower()
            elif isinstance(val, str):
                update_data["outcome_type"] = val.lower()
            elif hasattr(val, 'value'):
                update_data["outcome_type"] = str(val.value).lower()
            else:
                update_data["outcome_type"] = str(val).lower()

            log.debug(
                "Converted outcome_type for update",
                converted_value=update_data["outcome_type"]
            )

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 1. Kiểm tra 'name' (nếu thay đổi)
        if "name" in update_data and update_data["name"] != db_status.name:
            if await repo.check_status_name_exists(update_data["name"], exclude_id=status_id):
                raise DuplicateResourceError(
                    f"Consultation Status name '{update_data['name']}' already in use."
                )

        # 2. Kiểm tra Stage cha (nếu thay đổi)
        if "stage_id" in update_data and update_data["stage_id"] != db_status.stage_id:
            await _get_stage_by_id(
                db, update_data["stage_id"]
            )  # Ném 404 nếu không tìm thấy

        # ✅ NEW: Validate universal status constraints
        # Check nếu status đang được update thành universal + có legacy_status
        will_be_universal = update_data.get("is_universal", db_status.is_universal)
        will_have_legacy = update_data.get("legacy_status", db_status.legacy_status)

        if will_be_universal and will_have_legacy:
            log.warning(
                "Updating status to universal with legacy_status override",
                status_id=status_id,
                status_name=db_status.name,
                legacy_status=will_have_legacy,
                recommendation="Universal statuses should not have legacy_status. "
                              "The legacy status derivation is bypassed when updates_pipeline=false.",
            )
            # Note: Không raise error, chỉ warning vì có thể có use case hợp lệ

        # 3. Cập nhật
        for key, value in update_data.items():
            setattr(db_status, key, value)

        db.add(db_status)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()
        await db.refresh(db_status)

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info(
                "Updated consultation status, cache invalidated", status_id=db_status.id
            )

        return await _nap_stage_de_tra_ve(db, db_status), _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error(
            "Failed to update consultation status",
            status_id=status_id,
            error=str(e),
            exc_info=True,
        )
        raise e


async def delete_consultation_status(
    db: AsyncSession,
    status_id: str,
    current_user: Optional[models.User] = None
) -> Tuple[None, Callable]:
    """
    Delete a consultation status.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (None, post_commit_callback)
    """
    try:
        db_status = await _get_status_by_id(db, status_id)

        # Store data before deletion for socket event
        status_data = {
            "id": db_status.id,
            "name": db_status.name,
            "color_code": db_status.color_code,
            "stage_id": db_status.stage_id,
        }

        # ✅ SPRINT 5: Use Repository for validation
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 1. KIỂM TRA RÀNG BUỘC (QUAN TRỌNG)
        lead_count = await repo.count_leads_by_status(status_id)
        if lead_count > 0:
            raise DuplicateResourceError(
                f"Cannot delete status '{status_id}'. It is currently used by {lead_count} leads."
            )

        # (Tùy chọn) Kiểm tra xem có consultation nào đang dùng ID này không
        consultation_count = await repo.count_consultations_by_status(status_id)
        if consultation_count > 0:
            raise DuplicateResourceError(
                f"Cannot delete status '{status_id}'. It is linked to {consultation_count} consultation history records."
            )

        # 2. Xóa
        await db.delete(db_status)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            await invalidate_pipeline_cache()
            log.info("Deleted consultation status, cache invalidated", status_id=status_id)

        return None, _post_commit

    except Exception as e:
        log.error(
            "Failed to delete consultation status",
            status_id=status_id,
            error=str(e),
            exc_info=True,
        )
        raise e


# ===============================================================
# ALLOWED TRANSITIONS CRUD
# ===============================================================


async def get_all_allowed_transitions(db: AsyncSession) -> List[models.AllowedTransition]:
    """
    Lấy tất cả các allowed transitions với thông tin statuses.
    
    ✅ SPRINT 4 REFACTORED: Now uses PipelineRepository for data access.
    """
    from app.repositories import PipelineRepository
    
    repo = PipelineRepository(db)
    return await repo.get_all_transitions_with_statuses()


async def create_allowed_transition(
    db: AsyncSession,
    transition_in: schemas.AllowedTransitionCreate,
    current_user: Optional[models.User] = None
) -> Tuple[models.AllowedTransition, Callable]:
    """
    Create a new allowed transition.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (allowed_transition, post_commit_callback)
    """
    try:
        # 1. Kiểm tra from_status và to_status có tồn tại
        from_status = await _get_status_by_id(db, transition_in.from_status_id)
        to_status = await _get_status_by_id(db, transition_in.to_status_id)

        # 2. Kiểm tra không cho phép chuyển từ status sang chính nó
        if transition_in.from_status_id == transition_in.to_status_id:
            raise DuplicateResourceError(
                "Cannot create transition from a status to itself."
            )

        # ✅ SPRINT 5: Use Repository for validation (already imported above)
        from app.repositories import PipelineRepository
        repo = PipelineRepository(db)

        # 3. Kiểm tra transition đã tồn tại chưa
        if await repo.check_transition_exists(transition_in.from_status_id, transition_in.to_status_id):
            raise DuplicateResourceError(
                f"Transition from '{transition_in.from_status_id}' to '{transition_in.to_status_id}' already exists."
            )

        # 4. Tạo transition
        db_transition = models.AllowedTransition(**transition_in.model_dump())
        db.add(db_transition)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()

        # ✅ SPRINT 4 REFACTORED: Use Repository for reload with relationships
        from app.repositories import PipelineRepository
        
        repo = PipelineRepository(db)
        db_transition = await repo.get_transition_by_id_with_statuses(db_transition.id)

        # Store names for callback
        from_name = db_transition.from_status.name if db_transition.from_status else "N/A"
        to_name = db_transition.to_status.name if db_transition.to_status else "N/A"

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            log.info(
                "Created allowed transition",
                from_status=transition_in.from_status_id,
                to_status=transition_in.to_status_id,
            )

        return db_transition, _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error("Failed to create allowed transition", error=str(e), exc_info=True)
        raise e


async def delete_allowed_transition(
    db: AsyncSession,
    transition_id: int,
    current_user: Optional[models.User] = None
) -> Tuple[None, Callable]:
    """
    Delete an allowed transition.

    IMPORTANT: This function does NOT commit the transaction.
    Router must call db.commit() and then execute the returned callback.

    Returns:
        Tuple of (None, post_commit_callback)
    """
    try:
        # ✅ SPRINT 4 REFACTORED: Use Repository for loading with relationships
        from app.repositories import PipelineRepository
        
        repo = PipelineRepository(db)
        db_transition = await repo.get_transition_by_id_with_statuses(transition_id)

        if not db_transition:
            raise ResourceNotFoundError(
                f"Allowed transition with ID {transition_id} not found."
            )

        # Store data before deletion for socket event
        transition_data = {
            "id": db_transition.id,
            "from_status_id": db_transition.from_status_id,
            "to_status_id": db_transition.to_status_id,
            "from_status_name": db_transition.from_status.name if db_transition.from_status else "N/A",
            "to_status_name": db_transition.to_status.name if db_transition.to_status else "N/A",
        }

        await db.delete(db_transition)

        # ✅ TRANSACTION FIX: Flush instead of commit
        await db.flush()

        # ✅ Create post-commit callback
        async def _post_commit():
            """Execute after router commits the transaction."""
            log.info("Deleted allowed transition", transition_id=transition_id)

        return None, _post_commit

    except Exception as e:
        # ✅ Router will handle rollback
        log.error(
            "Failed to delete allowed transition",
            transition_id=transition_id,
            error=str(e),
            exc_info=True,
        )
        raise e

async def validate_status_transition(
    db: AsyncSession,
    from_status_id: str,
    to_status_id: str
) -> bool:
    """
    Kiểm tra xem việc chuyển từ trạng thái A sang B có hợp lệ không.

    Logic:
    1. Nếu from == to: Luôn đúng (cập nhật thông tin khác của lead).
    2. Nếu from là None (Lead mới): Luôn đúng (hoặc check rule init tùy logic).
    3. ✅ NEW: Nếu to_status là universal: Luôn đúng (có thể dùng ở mọi stage).
    4. Query bảng allowed_transitions.
    """
    if from_status_id == to_status_id:
        return True

    if not from_status_id:
        # Trường hợp Lead chưa có status (hiếm), cho phép gán status đầu tiên
        return True

    # ✅ FIX: Kiểm tra universal status trước khi query transitions
    # Universal statuses có thể dùng ở mọi pipeline stage mà không cần explicit rule
    try:
        to_status = await db.get(models.ConsultationStatus, to_status_id)
        if to_status and to_status.is_universal:
            log.debug(
                "Universal status transition - always allowed",
                from_status=from_status_id,
                to_status=to_status_id,
                status_name=to_status.name,
            )
            return True
    except Exception as e:
        log.warning(
            "Failed to check universal status",
            to_status_id=to_status_id,
            error=str(e)
        )
        # Continue to check allowed_transitions as fallback

    # ✅ SPRINT 4 REFACTORED: Use Repository for transition check
    from app.repositories import PipelineRepository
    
    repo = PipelineRepository(db)
    return await repo.check_transition_exists(from_status_id, to_status_id)


async def get_allowed_next_statuses(
    db: AsyncSession,
    current_status_id: Optional[str]
) -> List[models.ConsultationStatus]:
    """
    Lấy danh sách các trạng thái được phép chuyển đến từ trạng thái hiện tại.

    Logic mới (User Request):
    1.  **Current Status**: Luôn bao gồm trạng thái hiện tại.
    2.  **Siblings**: Tự động bao gồm TẤT CẢ trạng thái trong cùng Stage hiện tại.
    3.  **Allowed Transitions**: Các trạng thái Next Stage được cấu hình rõ ràng.
    4.  **Universal**: Các trạng thái toàn cục (luôn có sẵn).

    Args:
        db: AsyncSession
        current_status_id: ID của trạng thái hiện tại (có thể None)

    Returns:
        Danh sách ConsultationStatus hợp lệ
    """
    # ✅ SPRINT 4 REFACTORED: Use Repository for all status queries
    from app.repositories import PipelineRepository

    repo = PipelineRepository(db)

    # Nếu chưa có status (lead mới), trả về tất cả statuses
    if not current_status_id:
        return await repo.get_all_statuses_with_stage()

    # 1. Lấy thông tin Current Status để biết Stage hiện tại
    current_status = await _get_status_by_id(db, current_status_id)
    current_stage_id = current_status.stage_id if current_status else None

    # 2. Lấy danh sách Allowed Transitions (Cấu hình)
    allowed_transition_statuses = await repo.get_allowed_next_statuses_from(current_status_id)

    # 3. Lấy danh sách Universal
    universal_statuses = await repo.get_universal_statuses_with_stage()

    # 4. ✅ NEW: Lấy danh sách Siblings (Cùng Stage)
    sibling_statuses = []
    if current_stage_id:
        sibling_statuses = await repo.get_statuses_for_stage(current_stage_id)

    # 5. Merge và Deduplicate
    # Sử dụng dict để loại bỏ trùng lặp (key = id)
    final_statuses_map = {}

    # a. Thêm Current Status trước (để đảm bảo có mặt)
    if current_status:
        final_statuses_map[current_status.id] = current_status

    # b. Thêm Siblings (Ưu tiên hiển thị cùng nhóm hiện tại)
    for s in sibling_statuses:
        # Nếu sibling là universal, nó sẽ được xử lý ở bước d (để gom nhóm Universal riêng nếu cần)
        # Nhưng ở đây ta cứ thêm vào, frontend sẽ lọc display.
        # Lưu ý: Sibling đè Current nếu trùng (không sao, cùng object)
        final_statuses_map[s.id] = s

    # c. Thêm Allowed Transitions (Next Stage)
    for s in allowed_transition_statuses:
        final_statuses_map[s.id] = s

    # d. Thêm Universal
    for s in universal_statuses:
        final_statuses_map[s.id] = s

    # 6. Convert về List và Sắp xếp
    final_list = list(final_statuses_map.values())

    # Helper để sort:
    # Order:
    # 1. Current Stage (Siblings) include Current Status
    # 2. Next Stages (Allowed Transitions)
    # 3. Others (Universal outside of above logic?) - Universal thường display riêng dòng 1 Frontend.

    # Tuy nhiên, hàm này trả về 1 list phẳng. Frontend sẽ group.
    # Ta sort sơ bộ để debug dễ hơn: Stage Order -> Status Name
    def sort_key(s):
        stage_order = s.stage.order if s.stage else 999
        return (stage_order, s.name)

    # Cần load relationship stage cho các status (dùng repo đã load hoặc lazy load)
    # Các hàm repo get_statuses_for_stage chưa chắc đã load stage?
    # Kiểm tra lại repo: get_statuses_for_stage dùng select đơn giản.
    # Để an toàn cho sort, ta nên tin tưởng frontend sort hoặc đảm bảo stage loaded.
    # Ở đây ta trả về list, Frontend sẽ dùng field stage_id hoặc stage object để group.

    return final_list


# ===============================================================
# PIPELINE BOARD (với filter + stats)
# ===============================================================


async def get_pipeline_board(
    db: AsyncSession,
    unit_id: Optional[int] = None,
    officer_id: Optional[int] = None,
    unit_ids: Optional[List[int]] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    include_leads: bool = True,
    include_stats: bool = True,
) -> dict:
    """
    Lấy pipeline board data: stages + leads grouped by stage + stats.

    Filters are applied to leads, stages are always returned in full.
    """
    from datetime import datetime as dt, timezone as _tz

    # 1. Get all stages (cached)
    stages_data = await get_all_pipeline_stages(db)
    statuses_data = await get_all_consultation_statuses(db)

    # 2. Query leads with filters (soft-delete uses deleted_at, not is_deleted)
    lead_query = select(models.Lead).where(models.Lead.deleted_at.is_(None))

    # unit_ids (cây đơn vị từ deps) ưu tiên như lead_repository.
    # ``is not None``: danh sách rỗng = không đơn vị nào ⇒ không lead nào.
    if unit_ids is not None:
        lead_query = lead_query.where(models.Lead.unit_id.in_(list(unit_ids)))
    elif unit_id:
        lead_query = lead_query.where(models.Lead.unit_id == unit_id)
    if officer_id:
        lead_query = lead_query.where(models.Lead.assigned_officer_id == officer_id)
    if date_from:
        try:
            df = dt.fromisoformat(date_from.replace("Z", "+00:00"))
            lead_query = lead_query.where(models.Lead.created_at >= df)
        except (ValueError, AttributeError):
            pass
    if date_to:
        try:
            dto = dt.fromisoformat(date_to.replace("Z", "+00:00"))
            lead_query = lead_query.where(models.Lead.created_at <= dto)
        except (ValueError, AttributeError):
            pass

    # 3. Group leads by stage
    result = await db.execute(
        lead_query.options(
            selectinload(models.Lead.assigned_officer),
            selectinload(models.Lead.pipeline_stage),
            selectinload(models.Lead.consultation_status),
        )
    )
    all_leads = result.scalars().all()

    # Build stage_id -> leads mapping
    leads_by_stage: dict[str, list] = {}
    for lead in all_leads:
        stage_id = lead.pipeline_stage_id or "unassigned"
        leads_by_stage.setdefault(stage_id, []).append(lead)

    # 4. Build response stages with stats
    board_stages = []
    total_leads = len(all_leads)

    now = dt.now(tz=_tz.utc)  # aware UTC — matches DB DateTime(timezone=True)

    for stage in stages_data:
        stage_leads = leads_by_stage.get(stage["id"], [])
        # Stage distribution: % of total leads sitting in this stage
        stage_pct = (len(stage_leads) / total_leads * 100) if total_leads else 0
        # Avg days leads have been in this stage (approximated via updated_at)
        stage_days_list = [
            (now - l.updated_at).days
            for l in stage_leads
            if l.updated_at
        ]
        avg_stage_days = (
            sum(stage_days_list) / len(stage_days_list) if stage_days_list else 0
        )

        board_stage = {
            **stage,
            "lead_count": len(stage_leads),
            "statuses": [s for s in statuses_data if s.get("stage_id") == stage["id"]],
            "stage_distribution_pct": round(stage_pct, 1),
            "avg_time_in_stage_days": round(avg_stage_days, 1),
        }
        if include_leads:
            board_stage["leads"] = [
                {
                    "id": l.id,
                    "full_name": l.full_name,
                    "phone": l.phone,
                    "email": l.email,
                    "status": l.status,
                    "lead_score": l.lead_score,
                    "source": l.source,
                    "pipeline_stage_id": l.pipeline_stage_id,
                    "consultation_status_id": l.consultation_status_id,
                    "assigned_officer_id": l.assigned_officer_id,
                    "created_at": l.created_at.isoformat() if l.created_at else None,
                    "updated_at": l.updated_at.isoformat() if l.updated_at else None,
                    "is_hot_lead": l.is_hot_lead,
                    "is_overdue": l.is_overdue,
                    "assigned_officer": {
                        "id": l.assigned_officer.id,
                        "full_name": l.assigned_officer.full_name,
                    } if l.assigned_officer else None,
                    "pipeline_stage": {
                        "id": l.pipeline_stage.id,
                        "name": l.pipeline_stage.name,
                    } if l.pipeline_stage else None,
                }
                for l in stage_leads
            ]
        board_stages.append(board_stage)

    # 5. Calculate overall stats
    conversion_rate = 0.0
    avg_time = 0.0
    if include_stats and total_leads > 0:
        final_stage_ids = [s["id"] for s in stages_data if s.get("is_final_stage")]
        final_count = sum(1 for l in all_leads if l.pipeline_stage_id in final_stage_ids)
        conversion_rate = (final_count / total_leads) * 100 if total_leads else 0

        # Avg total pipeline time = avg(now - created_at) across all leads
        pipeline_days = [
            (now - l.created_at).days
            for l in all_leads
            if l.created_at
        ]
        avg_time = sum(pipeline_days) / len(pipeline_days) if pipeline_days else 0

    return {
        "stages": board_stages,
        "total_leads": total_leads,
        "conversion_rate": round(conversion_rate, 1),
        "avg_time_in_pipeline_days": round(avg_time, 1),
    }