# app/routers/admission_review_member.py
"""API S1 "lần xét theo danh sách" — M1–M7 (hợp đồng API S1 §4) và route tìm (bổ sung 3 §2): bảng kiểm, tìm trong bảng kiểm, chi tiết
một em, tải XLSX, xem trước danh sách dán, thêm, bỏ, sửa Quyết định cũ. S2 thêm route sửa dấu "đưa nhầm" của em đã bỏ. Router MỎNG:
quyền ở ``deps``, luật ở ``admission_review_member_service`` (dấu "đưa nhầm": ``admission_review_caps_service``), router commit.

Dưới tiền tố ``/api/admission-config`` — tiền tố ĐÃ nằm trong ``FROZEN_PREFIXES`` (``app/middleware/admission_freeze.py``) và khối đóng
băng của nginx ⇒ cần gạt đóng băng tuyển sinh chặn M4–M7, route tìm và route sửa dấu (503; bảng kiểm không tìm vẫn đọc được). Module khai
trong ``ADMISSION_ROUTER_MODULES``, sáu route POST / PUT trong ``ADMISSION_WRITE_ROUTES``.

Quyền: ba route GET và route tìm mở cho Ban thư ký — Casbin cán bộ allow (``policy_templates.S1_REVIEW_VIEWER_OBJECTS``) +
``deps.require_review_viewer`` (chỉ thấy lần xét theo danh sách; không đạt ⇒ 404). Năm route còn lại CHỈ Admin: Casbin không có dòng
cho vai khác (admin wildcard) + ``deps.require_review_admin``.

Số CCCD chỉ đi trong thân M4: không lên URL, không vào log / vết / câu lỗi. Chữ của ô tìm có thể là số CCCD dán nhầm ⇒ đi trong thân
của route tìm, không có ở M1 / M3. Lỗi 422 của mọi route lần xét không lặp lại giá trị gửi lên (``exception_handlers.NO_ECHO_422_PREFIXES``).

Thứ tự khai: ``/members/export`` TRƯỚC ``/members/{member_id}`` (FastAPI khớp route khai trước).
"""
from typing import Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import database, models
from ..constants.export_formats import XLSX_MEDIA_TYPE
from ..core import deps
from ..core.rate_limits import RateLimits, limiter
from ..schemas.admission_review import SessionOut
from ..schemas.admission_review_member import (
    MEMBER_PAGE_SIZE_DEFAULT,
    MEMBER_PAGE_SIZE_MAX,
    MemberDetailOut,
    MemberPageOut,
    MemberPreviewIn,
    MemberPreviewOut,
    MemberRemovalMarkIn,
    MemberRemoveIn,
    MemberResultFilter,
    MembersAddIn,
    MemberSearchIn,
    OldDecisionPutIn,
    OwnerGroup,
)
from ..schemas.admission_review_selection import INT4_MAX
from ..services import admission_review_caps_service as caps_service
from ..services import admission_review_member_service as member_service
from .admission_review import NO_STORE, response_checked_before_commit

#: Tiền tố (dưới ``/api``) — dùng chung tiền tố đã đóng băng của cấu hình tuyển sinh.
ROUTER_PREFIX = "/admission-config"
SESSION_PATH = "/review-sessions/{session_id}"
MEMBERS_PATH = SESSION_PATH + "/members"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["Lần xét tuyển S1 — xét theo danh sách"])


@router.get(
    MEMBERS_PATH,
    response_model=MemberPageOut,
    summary="M1 — bảng kiểm theo danh sách: kết quả từng em, còn thiếu gì, ai xử lý (lọc, phân trang)",
)
@limiter.limit(RateLimits.DATA_READ)
async def list_review_members(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    result: Optional[MemberResultFilter] = Query(None, description="Một kết quả, hoặc nhóm gộp 'cần xử lý'"),
    owner_group: Optional[OwnerGroup] = Query(None, description="Em có mục của nhóm xử lý này"),
    page: int = Query(1, ge=1, le=INT4_MAX),
    page_size: int = Query(MEMBER_PAGE_SIZE_DEFAULT, ge=1, le=MEMBER_PAGE_SIZE_MAX),
    current_user: models.User = deps.CasbinAuth,
    viewer: deps.ReviewViewScope = Depends(deps.require_review_viewer),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await member_service.list_members(
        db,
        session_id,
        scope_kinds=viewer.scope_kinds,
        can_manage=viewer.can_manage,
        result=result,
        owner_group=owner_group,
        q=None,
        page=page,
        page_size=page_size,
    )
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.post(
    MEMBERS_PATH + "/search",
    response_model=MemberPageOut,
    summary="Tìm trong bảng kiểm theo họ tên hoặc mã hồ sơ (CHỈ ĐỌC; chữ tìm đi trong thân, cùng phản hồi với M1)",
)
@limiter.limit(RateLimits.DATA_READ)
async def search_review_members(
    request: Request,
    response: Response,
    payload: MemberSearchIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    viewer: deps.ReviewViewScope = Depends(deps.require_review_viewer),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await member_service.list_members(
        db,
        session_id,
        scope_kinds=viewer.scope_kinds,
        can_manage=viewer.can_manage,
        result=payload.result,
        owner_group=payload.owner_group,
        q=payload.q,
        page=payload.page,
        page_size=payload.page_size,
    )
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.get(
    MEMBERS_PATH + "/export",
    response_class=Response,
    responses={200: {"content": {XLSX_MEDIA_TYPE: {}}, "description": "Tệp XLSX"}},
    summary="M3 — tải bảng kiểm (XLSX) theo kết quả và nhóm xử lý; ghi vết người tải",
)
@limiter.limit(RateLimits.DATA_EXPORT)
async def export_review_members(
    request: Request,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    result: Optional[MemberResultFilter] = Query(None),
    owner_group: Optional[OwnerGroup] = Query(None),
    current_user: models.User = deps.CasbinAuth,
    viewer: deps.ReviewViewScope = Depends(deps.require_review_viewer),
    db: AsyncSession = Depends(database.get_db),
):
    content, filename = await member_service.export_members(
        db,
        database.engine,
        session_id,
        scope_kinds=viewer.scope_kinds,
        can_manage=viewer.can_manage,
        result=result,
        owner_group=owner_group,
        actor_user_id=current_user.id,
    )
    await db.commit()  # vết "ai tải" phải bền TRƯỚC khi tệp rời máy chủ
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="%s"' % filename, "Cache-Control": NO_STORE},
    )


@router.get(
    MEMBERS_PATH + "/{member_id}",
    response_model=MemberDetailOut,
    summary="M2 — chi tiết một em trong danh sách: mục còn thiếu + dòng kết quả đầy đủ",
)
@limiter.limit(RateLimits.DATA_READ)
async def get_review_member(
    request: Request,
    response: Response,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    member_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    viewer: deps.ReviewViewScope = Depends(deps.require_review_viewer),
    db: AsyncSession = Depends(deps.get_review_snapshot),
):
    out = await member_service.get_member_detail(
        db, session_id, member_id, scope_kinds=viewer.scope_kinds, can_manage=viewer.can_manage
    )
    out["can_open_profile"] = await deps.can_open_profile_page(request, viewer.user, db, out["item"]["profile_id"])
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.post(
    MEMBERS_PATH + "/preview",
    response_model=MemberPreviewOut,
    summary="M4 — xem trước danh sách số CCCD đã dán (KHÔNG ghi; phản hồi chỉ nêu số dòng)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def preview_review_members(
    request: Request,
    response: Response,
    payload: MemberPreviewIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out = await member_service.preview_members(db, database.engine, session_id, codes=payload.codes)
    response.headers["Cache-Control"] = NO_STORE
    return out


@router.post(
    MEMBERS_PATH,
    response_model=SessionOut,
    summary="M5 — thêm em vào danh sách theo id đã xem trước (cả lượt hoặc không em nào; version + 1)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def add_review_members(
    request: Request,
    payload: MembersAddIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out, after_commit = await member_service.add_members(
        db,
        session_id,
        profile_ids=payload.profile_ids,
        version=payload.version,
        actor_user_id=current_user.id,
    )
    out = response_checked_before_commit(SessionOut, out)
    await db.commit()
    if after_commit is not None:
        await after_commit()
    return out


@router.post(
    MEMBERS_PATH + "/{member_id}/remove",
    response_model=SessionOut,
    summary="M6 — bỏ một em khỏi danh sách (lý do bắt buộc; version + 1)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def remove_review_member(
    request: Request,
    payload: MemberRemoveIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    member_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out, after_commit = await member_service.remove_member(
        db,
        session_id,
        member_id,
        reason=payload.reason,
        as_mistake=payload.as_mistake,
        version=payload.version,
        actor_user_id=current_user.id,
    )
    out = response_checked_before_commit(SessionOut, out)
    await db.commit()
    if after_commit is not None:
        await after_commit()
    return out


@router.post(
    MEMBERS_PATH + "/{member_id}/removal-mark",
    response_model=SessionOut,
    summary='S2 — sửa dấu "đưa nhầm" ở lần bỏ gần nhất của một em (lý do bắt buộc; version + 1)',
)
@limiter.limit(RateLimits.DATA_WRITE)
async def correct_review_removal_mark(
    request: Request,
    payload: MemberRemovalMarkIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    member_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out, after_commit = await caps_service.correct_removal_mark(
        db,
        session_id,
        member_id,
        as_mistake=payload.as_mistake,
        reason=payload.reason,
        version=payload.version,
        actor_user_id=current_user.id,
    )
    out = response_checked_before_commit(SessionOut, out)
    await db.commit()
    if after_commit is not None:
        await after_commit()
    return out


@router.put(
    SESSION_PATH + "/old-decision",
    response_model=SessionOut,
    summary="M7 — sửa số và ngày Quyết định cũ của lần xét theo danh sách (không đổi version)",
)
@limiter.limit(RateLimits.DATA_WRITE)
async def put_review_old_decision(
    request: Request,
    payload: OldDecisionPutIn,
    session_id: int = Path(..., ge=1, le=INT4_MAX),
    current_user: models.User = deps.CasbinAuth,
    _admin: models.User = Depends(deps.require_review_admin),
    db: AsyncSession = Depends(database.get_db),
):
    out, after_commit = await member_service.set_old_decision(
        db,
        session_id,
        number=payload.number,
        signed_on=payload.signed_on,
        expected_number=payload.expected_number,
        expected_signed_on=payload.expected_signed_on,
        actor_user_id=current_user.id,
    )
    out = response_checked_before_commit(SessionOut, out)
    await db.commit()
    if after_commit is not None:
        await after_commit()
    return out
