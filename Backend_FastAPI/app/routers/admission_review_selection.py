# app/routers/admission_review_selection.py
"""API GĐ2-C C2 — lựa chọn của Ban thư ký (ĐT3 §11: ``PUT /review-sessions/{id}/selections/{profile_id}`` — Ban thư ký) + hai
route đọc (câu trả lời đang có của mọi hồ sơ trong lần xét; lịch sử lựa chọn của một hồ sơ). S2 thêm: Ban thư ký bỏ một câu trả lời, Admin
điều chỉnh và bỏ điều chỉnh — cùng một chuỗi dòng, cùng cổng ghi. Router MỎNG: quyền ở ``deps``, luật ở
``admission_review_selection_service``, router commit.

Dưới tiền tố ``/api/admission-config`` — tiền tố ĐÃ nằm trong ``FROZEN_PREFIXES`` (``app/middleware/admission_freeze.py``) và
khối đóng băng của nginx ⇒ cần gạt đóng băng tuyển sinh chặn route GHI ở đây (503). Module khai trong
``ADMISSION_ROUTER_MODULES``, route ghi trong ``ADMISSION_WRITE_ROUTES``.

Quyền (thiết kế GĐ2-C §4 + bổ sung C1): ``CasbinAuth`` (cán bộ allow — Quản lý / Kế toán kế thừa, Admin wildcard;
``policy_templates.GD2C_REVIEW_SECRETARY_OBJECTS``) + ``deps.require_review_secretary`` — Admin đang hoạt động, hoặc Quản lý /
Cán bộ đang hoạt động có quyền gán còn hiệu lực; dòng người + dòng quyền khoá ``FOR SHARE`` tới hết giao dịch của CHÍNH yêu cầu
(route ghi khai ``Depends(database.get_db)`` ⇒ cùng phiên). Không đạt ⇒ 404 cùng thân (không lộ lần xét có tồn tại). Toàn trường —
không lọc đơn vị (owner C2 22-11). Hai route đọc lấy dữ liệu từ MỘT ảnh chụp (``deps.get_review_snapshot``) mở sau cổng quyền. Hai route
điều chỉnh CHỈ Admin: Casbin không có dòng cho vai khác ⇒ 403, thêm ``deps.require_review_admin``.

Module RIÊNG (không vào ``admission_review.py`` — tệp ấy thuộc lát L4 của GĐ2-B) để hai nhánh gộp không chồng tệp.
"""
from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import database, models
from ..core import deps
from ..core.rate_limits import RateLimits, limiter
from ..schemas.admission_review_selection import (
    INT4_MAX,
    AdjustmentClearIn,
    AdjustmentPut,
    SelectionClearIn,
    SelectionHistoryOut,
    SelectionListOut,
    SelectionPut,
    SelectionView,
)
from ..services import admission_review_selection_service as selection_service
from .admission_review import NO_STORE, response_checked_before_commit

#: Tiền tố (dưới ``/api``) — dùng chung tiền tố đã đóng băng của cấu hình tuyển sinh.
ROUTER_PREFIX = "/admission-config"

SELECTION_PATH = "/review-sessions/{session_id}/selections/{profile_id}"
ADJUSTMENT_PATH = "/review-sessions/{session_id}/adjustments/{profile_id}"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["Lần xét tuyển GĐ2-C — lựa chọn của Ban thư ký"])


@router.get(
    "/review-sessions/{session_id}/selections",
    response_model=SelectionListOut,
    summary="Câu trả lời đang có của từng câu hỏi, cho mọi hồ sơ của lần xét (kèm lý do 'đã cũ')",
)
@limiter.limit(RateLimits.DATA_READ)
async def list_review_selections(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _secretary: models.User = Depends(deps.require_review_secretary),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await selection_service.list_selections(db, session_id=session_id)
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.get(
    SELECTION_PATH,
    response_model=SelectionHistoryOut,
    summary="Lịch sử lựa chọn cho MỘT hồ sơ trong lần xét (mới trước) + câu trả lời đang có của từng câu hỏi",
)
@limiter.limit(RateLimits.DATA_READ)
async def get_review_selection_history(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    profile_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _secretary: models.User = Depends(deps.require_review_secretary),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await selection_service.selection_history(db, session_id=session_id, profile_id=profile_id)
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.put(
    SELECTION_PATH,
    response_model=SelectionView,
    summary="Ban thư ký ghi lựa chọn cho một hồ sơ (chỉ thêm; dựa đúng dòng của lượt kiểm mới nhất; chỉ khi lần xét nháp)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def put_review_selection(
    request: Request,
    response: Response,
    payload: SelectionPut,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    profile_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _secretary: models.User = Depends(deps.require_review_secretary),
    db: AsyncSession = Depends(database.get_db),
):
    out = await selection_service.record_selection(
        db,
        session_id=session_id,
        profile_id=profile_id,
        kind=payload.kind,
        based_on_row_hash=payload.based_on_row_hash,
        supersedes_id=payload.supersedes_id,
        note=payload.note,
        actor_id=current_user.id,
        based_on_run_id=payload.based_on_run_id,
    )
    response_checked_before_commit(SelectionView, out)  # lệch schema ⇒ nổ khi chưa commit, không ghi gì
    await db.commit()
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.post(
    SELECTION_PATH + "/clear",
    response_model=SelectionView,
    summary="S2 — Ban thư ký bỏ câu trả lời của một câu hỏi (chỉ thêm; câu ấy trở về chưa trả lời)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def clear_review_selection(
    request: Request,
    response: Response,
    payload: SelectionClearIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    profile_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _secretary: models.User = Depends(deps.require_review_secretary),
    db: AsyncSession = Depends(database.get_db),
):
    out = await selection_service.clear_selection(
        db,
        session_id=session_id,
        profile_id=profile_id,
        question=payload.question,
        supersedes_id=payload.supersedes_id,
        actor_id=current_user.id,
    )
    response_checked_before_commit(SelectionView, out)  # lệch schema ⇒ nổ khi chưa commit, không ghi gì
    await db.commit()
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.put(
    ADJUSTMENT_PATH,
    response_model=SelectionView,
    summary="S2 — Admin cho một em vào, hoặc loại một em ra, kèm lý do (chỉ lần xét theo danh sách)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def put_review_adjustment(
    request: Request,
    response: Response,
    payload: AdjustmentPut,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    profile_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out = await selection_service.record_adjustment(
        db,
        session_id=session_id,
        profile_id=profile_id,
        kind=payload.kind,
        choice_id=payload.choice_id,
        note=payload.note,
        based_on_run_id=payload.based_on_run_id,
        based_on_row_hash=payload.based_on_row_hash,
        supersedes_id=payload.supersedes_id,
        actor_id=current_user.id,
    )
    response_checked_before_commit(SelectionView, out)  # lệch schema ⇒ nổ khi chưa commit, không ghi gì
    await db.commit()
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.post(
    ADJUSTMENT_PATH + "/clear",
    response_model=SelectionView,
    summary="S2 — Admin bỏ điều chỉnh của mình cho một em (chỉ lần xét theo danh sách)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def clear_review_adjustment(
    request: Request,
    response: Response,
    payload: AdjustmentClearIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    profile_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out = await selection_service.clear_adjustment(
        db,
        session_id=session_id,
        profile_id=profile_id,
        supersedes_id=payload.supersedes_id,
        actor_id=current_user.id,
    )
    response_checked_before_commit(SelectionView, out)  # lệch schema ⇒ nổ khi chưa commit, không ghi gì
    await db.commit()
    response.headers["Cache-Control"] = NO_STORE
    return out
