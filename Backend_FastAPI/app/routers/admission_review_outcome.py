# app/routers/admission_review_outcome.py
"""API S2 — bảng tổng của lần xét theo danh sách (kết quả cuối, chỗ còn lại, điều còn vướng) và số em từng ngành trên Quyết định cũ. Router
MỎNG: quyền ở ``deps``, luật ở ``admission_review_outcome_service`` / ``admission_review_caps_service``, router commit.

Dưới tiền tố ``/api/admission-config`` — tiền tố ĐÃ nằm trong ``FROZEN_PREFIXES`` (``app/middleware/admission_freeze.py``) và khối đóng băng
của nginx ⇒ cần gạt đóng băng tuyển sinh chặn route GHI ở đây (503). Module khai trong ``ADMISSION_ROUTER_MODULES``, route ghi trong
``ADMISSION_WRITE_ROUTES``.

Quyền: bảng tổng mở cho Ban thư ký — Casbin cán bộ allow (``policy_templates.GD2C_S2_SECRETARY_OBJECTS``) + ``deps.require_review_viewer``
(không đạt, hoặc lần xét người gọi không thấy được ⇒ 404). Hai route số trên giấy CHỈ Admin: Casbin không có dòng cho vai khác (admin
wildcard) + ``deps.require_review_admin`` ⇒ 403. Mọi route đọc lấy dữ liệu từ MỘT ảnh chụp (``deps.get_review_snapshot``) mở sau cổng quyền.
"""
from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import database, models
from ..core import deps
from ..core.rate_limits import RateLimits, limiter
from ..schemas.admission_review_outcome import CapsOut, CapsPutIn, OutcomeOut
from ..schemas.admission_review_selection import INT4_MAX
from ..services import admission_review_caps_service as caps_service
from ..services import admission_review_outcome_service as outcome_service
from .admission_review import NO_STORE, response_checked_before_commit

#: Tiền tố (dưới ``/api``) — dùng chung tiền tố đã đóng băng của cấu hình tuyển sinh.
ROUTER_PREFIX = "/admission-config"
SESSION_PATH = "/review-sessions/{session_id}"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["Lần xét tuyển S2 — kết quả cuối và số em theo Quyết định cũ"])


@router.get(
    SESSION_PATH + "/outcome",
    response_model=OutcomeOut,
    summary="Bảng tổng của lần xét: trúng / loại / chưa có kết quả, chỗ còn lại, điều còn vướng",
)
@limiter.limit(RateLimits.DATA_READ)
async def get_review_outcome(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    viewer: deps.ReviewViewScope = Depends(deps.require_review_viewer),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await outcome_service.get_outcome(
        db, session_id, scope_kinds=viewer.scope_kinds, can_manage=viewer.can_manage
    )
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.get(
    SESSION_PATH + "/caps",
    response_model=CapsOut,
    summary="Số em từng ngành trên Quyết định cũ, đặt cạnh số em trong danh sách và các em đã bỏ",
)
@limiter.limit(RateLimits.DATA_READ)
async def get_review_caps(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await caps_service.get_caps(db, session_id)
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.put(
    SESSION_PATH + "/caps",
    response_model=CapsOut,
    summary="Thay toàn bộ số em từng ngành trên Quyết định cũ (version + 1)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def put_review_caps(
    request: Request,
    response: Response,
    payload: CapsPutIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out, after_commit = await caps_service.replace_caps(
        db,
        session_id,
        version=payload.version,
        caps=[(c.offering_academic_info_id, c.max_admissions) for c in payload.caps],
        paper_only=[
            caps_service.PaperLine(p.major_label, p.max_admissions, p.offering_academic_info_id) for p in payload.paper_only
        ],
        actor_user_id=current_user.id,
    )
    out = response_checked_before_commit(CapsOut, out)
    await db.commit()
    if after_commit is not None:
        await after_commit()
    response.headers["Cache-Control"] = NO_STORE
    return out
