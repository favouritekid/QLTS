"""GĐ1b — duyệt chéo tạm thời (đặc tả bản 3.6 §6 + C9 / C11; hợp đồng API GĐ1b bản 4 §2.2).

- Admin cấp / thu hồi quyền theo TỪNG cán bộ nêu tên (C3); trần ``CROSS_REVIEW_MAX_DAYS = 14`` (6a); lý do bắt buộc; chỉ thu
  hồi, không xoá; mỗi lần cấp / thu hồi ghi sự kiện vào ``entity_audit_log`` (C9).
- ``eligibility``: CHỈ quyền còn hiệu lực của CHÍNH người gọi (Codex 68).
- Hàng đợi: phản hồi HẸP; với TỪNG thao tác chọn quyền còn hiệu lực phủ đơn vị lead VÀ cho phép ĐÚNG thao tác ấy —
  ``expires_at`` muộn nhất rồi ``id`` lớn nhất (Codex 69: quyền chỉ-từ-chối không được che quyền duyệt). Mỗi dòng mang thêm
  họ tên + ngày sinh học sinh, người tư vấn, người nhận giấy, tên loại giấy; có ô lọc theo người tư vấn. Phạm vi dòng KHÔNG
  đổi (chỉ thêm thông tin cho dòng người xem vốn đã thấy). Chia trang theo GIẤY (mặc định) hoặc theo HỒ SƠ (``page_by``).
- Duyệt / từ chối lẻ: ``transition_document(via="cross", grant_id=…)`` — lõi kiểm lại dưới khoá (``clock_timestamp()``). Máy
  chủ KHÔNG tự đổi sang quyền khác: quyền sai / hết hạn / thu hồi / không cho đúng thao tác ⇒ 409 ``actor_not_authorized``
  khi người gọi còn quyền hợp lệ khác; không còn quyền nào cho đúng thao tác + đơn vị ⇒ 404 cùng thân (owner Q1, PR-B).
- Q4 (owner 20-11, PR-B): đổi vai khỏi Cán bộ / khoá tài khoản ⇒ TỰ THU HỒI mọi quyền chưa hết hạn của người ấy ở mọi đơn
  vị, CÙNG giao dịch — :func:`revoke_grants_on_account_change` (tầng chủ sở hữu; mọi đường đổi vai / trạng thái gọi nó).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.constants import UserRole
from app.models.admission_config.document_review import CROSS_REVIEW_MAX_DAYS
from app.repositories import document_bulk_repository as repo
from app.services import document_review_rules as rules
from app.services import document_transition
from app.services.document_bulk_verify_service import (
    BulkBatchConflict,
    BulkVerifyUnprocessable,
    CrossReviewNotFound,
    grant_allows,
)
from app.services.document_transition import ACTOR_NOT_AUTHORIZED, DocumentTransitionConflict, RequestMeta
from app.services.user_display_name import resolve_display_names
from app.utils.exceptions import CombinedKeyChangeAndRevokeError, PermissionDeniedError, ResourceNotFoundError

log = structlog.get_logger(__name__)

GRANT_ENTITY_TYPE = "document_cross_review_grant"

#: Hàng đợi chéo: tên của mục "chưa có người tư vấn" trong ô lọc, và tiền tố tên khi cán bộ không có tên an toàn để hiện.
UNASSIGNED_COUNSELOR_NAME = "Chưa phân công"
ACCOUNT_NAME_FALLBACK_PREFIX = "Tài khoản #"

#: Hàng đợi chéo: đơn vị chia trang. ``document`` = ``page_size`` GIẤY một trang (mặc định, như trước); ``profile`` =
#: ``page_size`` HỒ SƠ một trang — mọi giấy của một hồ sơ nằm CÙNG trang.
PAGE_BY_DOCUMENT = "document"
PAGE_BY_PROFILE = "profile"
QUEUE_PAGE_BY = (PAGE_BY_DOCUMENT, PAGE_BY_PROFILE)

#: Q4 — nhãn vai tiếng Việt cho câu lý do tự thu hồi (vai lạ ⇒ in nguyên mã).
ROLE_LABELS_VI: Dict[str, str] = {
    UserRole.OFFICER: "Cán bộ",
    UserRole.MANAGER: "Quản lý",
    UserRole.ADMIN: "Admin",
    UserRole.ACCOUNTANT: "Kế toán",
    UserRole.COLLABORATOR: "Cộng tác viên",
    UserRole.USER: "Người dùng",
}
AUTO_REVOKE_PREFIX = "Tự thu hồi: "
AUTO_REVOKE_LOCKED = "tài khoản bị khoá"


def _grant_view(
    grant: models.DocumentCrossReviewGrant,
    is_active: bool,
    *,
    unit_name: Optional[str] = None,
    names: Optional[Mapping[int, Optional[str]]] = None,
) -> Dict[str, Any]:
    """Một quyền cho phản hồi. R14 (owner 26-11): họ tên người được cấp / người cấp / người thu hồi + tên đơn vị, theo ĐÚNG
    cách đoàn S3/S7 — họ tên qua ``admission_review_repository.read_user_full_names`` (bảng tên đọc MỘT lần cho cả phản hồi,
    ``admission_review_service.actor_name``), tên đơn vị đọc CÙNG câu với dòng quyền (``repo._grant_rows_select``). Thiếu tên
    ⇒ ``None`` (giao diện hiện "Người dùng #id"); đơn vị ngừng hoạt động vẫn trả tên. Chỉ tên — không tên đăng nhập / email."""
    from app.services.admission_review_service import actor_name

    names = names or {}
    return {
        "id": grant.id,
        "grantee_user_id": grant.grantee_user_id,
        "unit_id": grant.unit_id,
        "allow_verify": grant.allow_verify,
        "allow_reject": grant.allow_reject,
        "granted_by_user_id": grant.granted_by_user_id,
        "granted_at": grant.granted_at,
        "expires_at": grant.expires_at,
        "reason": grant.reason,
        "revoked_at": grant.revoked_at,
        "revoked_by_user_id": grant.revoked_by_user_id,
        # E6 (owner 26-11): cùng tên trường với quyền Thư ký (``review_secretary_service._grant_view``).
        "revoke_reason": grant.revoke_reason,
        "is_active": is_active,
        "grantee_full_name": actor_name(names, grant.grantee_user_id),
        "granted_by_full_name": actor_name(names, grant.granted_by_user_id),
        "revoked_by_full_name": actor_name(names, grant.revoked_by_user_id),
        "unit_name": unit_name,
    }


async def _grant_views(
    db: AsyncSession, rows: Sequence[Any], *, is_active_override: Optional[bool] = None
) -> List[Dict[str, Any]]:
    """Phản hồi cho các dòng ``(quyền, còn hiệu lực, tên đơn vị)`` — họ tên đọc MỘT câu cho mọi id của mọi dòng (không N+1)."""
    from app.repositories import admission_review_repository as review_repo

    ids = [i for g, _a, _u in rows for i in (g.grantee_user_id, g.granted_by_user_id, g.revoked_by_user_id)]
    names = await review_repo.read_user_full_names(db, ids)
    return [
        _grant_view(g, a if is_active_override is None else is_active_override, unit_name=u, names=names)
        for g, a, u in rows
    ]


async def _one_grant_view(db: AsyncSession, grant: models.DocumentCrossReviewGrant, is_active: bool) -> Dict[str, Any]:
    """Phản hồi cấp / thu hồi: CÙNG khuôn đọc với danh sách (tên đơn vị cùng câu với dòng quyền)."""
    row = await repo.grant_row(db, grant.id)
    unit_name = row[2] if row is not None else None
    return (await _grant_views(db, [(grant, is_active, unit_name)]))[0]


#: MỘT nguồn "quyền cho phép đúng thao tác" — ``document_bulk_verify_service.grant_allows`` (bản cũ ở đây là bản chép).
_allows = grant_allows


def pick_grant_for_action(
    grants: Sequence[models.DocumentCrossReviewGrant], unit_id: int, action: str
) -> Optional[int]:
    """MỘT nguồn cho ``grant_id_by_action``: trong các quyền còn hiệu lực PHỦ đơn vị lead VÀ CHO PHÉP ĐÚNG thao tác — chọn
    ``expires_at`` muộn nhất, rồi ``id`` lớn nhất. Không có ⇒ ``None``."""
    cands = [g for g in grants if g.unit_id == unit_id and _allows(g, action)]
    if not cands:
        return None
    return max(cands, key=lambda g: (g.expires_at, g.id)).id


# ---------------------------------------------------------------------------------------------------------------------
# Admin cấp / thu hồi / liệt kê
# ---------------------------------------------------------------------------------------------------------------------
async def create_grant(
    db: AsyncSession, *, admin_id: int, body: Any, request_meta: Optional[RequestMeta] = None
) -> Dict[str, Any]:
    from app.services.audit_service import log_audit

    meta = request_meta or RequestMeta()
    reason = body.reason.strip()
    if not reason:
        raise BulkVerifyUnprocessable("REASON_REQUIRED", "Cấp quyền duyệt chéo phải ghi lý do")
    # PR-B (Q4, vá nhánh): người được cấp đọc DƯỚI khoá ``FOR SHARE`` (thứ tự người → quyền) — xung đột với đổi vai / khoá
    # tài khoản (``FOR NO KEY UPDATE``). Đọc không khoá (bản cũ) thì một lần cấp chen vào lúc tài khoản đang bị khoá / đổi
    # vai sẽ tạo quyền còn hiệu lực SAU khi lệnh tự thu hồi đã chạy ⇒ mở lại tài khoản là dùng được quyền ấy (trái Q4).
    grantee = await repo.lock_user_role_share(db, body.grantee_user_id)
    if grantee is None or grantee.role != UserRole.OFFICER or grantee.status != "active":
        raise BulkVerifyUnprocessable(
            "GRANTEE_NOT_ELIGIBLE", "Người được cấp phải là Cán bộ đang hoạt động"
        )
    unit = (
        await db.execute(select(models.OrganizationUnit.id).where(models.OrganizationUnit.id == body.unit_id))
    ).scalar_one_or_none()
    if unit is None:
        raise BulkVerifyUnprocessable("UNIT_NOT_FOUND", "Không tìm thấy đơn vị")
    now = await repo.db_clock(db)
    if body.expires_at <= now:
        raise BulkVerifyUnprocessable("EXPIRES_AT_INVALID", "Hạn quyền phải ở tương lai")
    if body.expires_at - now > timedelta(days=CROSS_REVIEW_MAX_DAYS):
        raise BulkVerifyUnprocessable(
            "GRANT_TOO_LONG",
            f"Một lần cấp tối đa {CROSS_REVIEW_MAX_DAYS} ngày — hết hạn thì cấp lại có lý do",
            {"max_days": CROSS_REVIEW_MAX_DAYS},
        )
    grant = models.DocumentCrossReviewGrant(
        grantee_user_id=body.grantee_user_id,
        unit_id=body.unit_id,
        allow_verify=bool(body.allow_verify),
        allow_reject=bool(body.allow_reject),
        granted_by_user_id=admin_id,
        granted_at=now,
        expires_at=body.expires_at,
        reason=reason,
    )
    db.add(grant)
    await db.flush()
    await log_audit(
        db,
        GRANT_ENTITY_TYPE,
        grant.id,
        "granted",
        actor_user_id=admin_id,
        new_value={
            "grantee_user_id": grant.grantee_user_id,
            "unit_id": grant.unit_id,
            "allow_verify": grant.allow_verify,
            "allow_reject": grant.allow_reject,
            "expires_at": grant.expires_at,
        },
        reason=reason,
        source="api",
        ip_address=meta.ip_address,
        user_agent=meta.user_agent or None,  # cột tự cắt theo độ dài (TruncatedString, PR-D F12)
    )
    log.info("cross_review_granted", grant_id=grant.id, grantee_user_id=grant.grantee_user_id, unit_id=grant.unit_id)
    return await _one_grant_view(db, grant, True)


async def _write_revocations(
    db: AsyncSession,
    grants: Sequence[models.DocumentCrossReviewGrant],
    *,
    admin_id: int,
    reason: str,
    meta: RequestMeta,
) -> None:
    """MỘT khuôn ghi thu hồi (Admin thu hồi tay + Q4 tự thu hồi): ``revoked_at`` = đồng hồ CSDL, ``revoked_by_user_id`` =
    Admin thao tác, ``revoke_reason`` (E6, owner 26-11 — như quyền Thư ký), mỗi quyền MỘT dòng ``entity_audit_log``
    ``revoked`` kèm ``reason`` — cùng giao dịch người gọi, không commit. Dòng quyền phải ĐÃ khoá ``FOR UPDATE``. Lỗi ghi
    nhật ký ném ra ⇒ người gọi không commit ⇒ rollback cả thu hồi. MỌI đường thu hồi đi qua đây (thu hồi tay
    :func:`revoke_grant`; tự thu hồi :func:`revoke_grants_on_account_change`) ⇒ không đường nào thu hồi mà thiếu lý do."""
    from app.services.audit_service import log_audit

    reason = (reason or "").strip()
    if not reason:
        # Fail-closed: không có lý do thì không thu hồi "câm" (cột ``revoke_reason`` + nhật ký phải cùng một câu).
        raise RuntimeError("document_cross_review_service._write_revocations: thiếu lý do thu hồi")
    now = await repo.db_clock(db)
    for grant in grants:
        grant.revoked_at = now
        grant.revoked_by_user_id = admin_id
        grant.revoke_reason = reason
    await db.flush()
    for grant in grants:
        await log_audit(
            db,
            GRANT_ENTITY_TYPE,
            grant.id,
            "revoked",
            actor_user_id=admin_id,
            old_value={"revoked_at": None},
            new_value={"revoked_at": now},
            reason=reason,
            source="api",
            ip_address=meta.ip_address,
            user_agent=meta.user_agent or None,  # cột tự cắt theo độ dài (TruncatedString, PR-D F12)
        )


async def revoke_grant(
    db: AsyncSession, *, admin_id: int, grant_id: int, reason: str, request_meta: Optional[RequestMeta] = None
) -> Dict[str, Any]:
    meta = request_meta or RequestMeta()
    reason = (reason or "").strip()
    if not reason:
        raise BulkVerifyUnprocessable("REASON_REQUIRED", "Thu hồi quyền duyệt chéo phải ghi lý do")
    grant = await repo.lock_grant_for_update(db, grant_id)
    if grant is None:
        raise ResourceNotFoundError(detail="Không tìm thấy quyền duyệt chéo")
    if grant.revoked_at is not None:
        raise BulkBatchConflict("GRANT_ALREADY_REVOKED", "Quyền này đã bị thu hồi")
    await _write_revocations(db, [grant], admin_id=admin_id, reason=reason, meta=meta)
    log.info("cross_review_revoked", grant_id=grant.id)
    return await _one_grant_view(db, grant, False)


# ---------------------------------------------------------------------------------------------------------------------
# Q4 (owner 20-11) — đổi vai / khoá tài khoản ⇒ tự thu hồi
# ---------------------------------------------------------------------------------------------------------------------
def _role_label(role: Any) -> str:
    code = str(getattr(role, "value", role))
    return ROLE_LABELS_VI.get(code, code)


def auto_revoke_reason(
    *,
    old_role: Any,
    old_status: Optional[str],
    new_role: Any = None,
    new_status: Optional[str] = None,
) -> Optional[str]:
    """MỘT vị từ Q4 "thay đổi tài khoản này có kéo theo tự thu hồi quyền duyệt chéo không" + câu lý do (``None`` = không).
    Owner chốt 21-11 (câu 1, 2):

    - trạng thái từ ``active`` sang BẤT KỲ trạng thái khác (kể cả chờ duyệt) ⇒ "Tự thu hồi: tài khoản bị khoá";
    - vai từ Cán bộ sang vai khác ⇒ "Tự thu hồi: tài khoản đổi vai từ Cán bộ sang <vai mới thực tế>";
    - một thao tác vừa khoá vừa đổi vai ⇒ ghi CẢ HAI câu (nối bằng "; ").

    ``new_role`` / ``new_status`` = ``None`` ⇒ không đổi. Giá trị cũ phải đọc DƯỚI khoá (``revoke_grants_on_account_change``).
    KHÔNG thu hồi (owner câu 3, 4, 5): khoá đăng nhập tạm (Redis, không đổi trạng thái), đổi đơn vị của Cán bộ, xoá tài
    khoản (K4 409)."""
    parts: List[str] = []
    if new_status is not None and old_status == "active" and new_status != "active":
        parts.append(AUTO_REVOKE_PREFIX + AUTO_REVOKE_LOCKED)
    if new_role is not None and str(old_role) == UserRole.OFFICER and str(new_role) != UserRole.OFFICER:
        parts.append(AUTO_REVOKE_PREFIX + f"tài khoản đổi vai từ {_role_label(old_role)} sang {_role_label(new_role)}")
    return "; ".join(parts) if parts else None


async def revoke_grants_on_account_change(
    db: AsyncSession,
    *,
    user_id: int,
    new_role: Any = None,
    new_status: Optional[str] = None,
    actor_id: Optional[int],
    request_meta: Optional[RequestMeta] = None,
    target_locked_for_update: bool = False,
) -> List[int]:
    """Q4 — TẦNG CHỦ SỞ HỮU của "đổi vai / khoá tài khoản ⇒ tự thu hồi". Mọi đường đổi vai / trạng thái tài khoản (PUT lẻ,
    hàng loạt, đồng bộ vai từ Casbin, gỡ vai) gọi hàm này TRONG giao dịch của chính việc đổi, TRƯỚC khi ghi vai / trạng
    thái, truyền giá trị MỚI sắp ghi (``None`` = không đổi).

    Thứ tự khoá (toàn cục, đầu ``document_bulk_verify_service``): dòng ``user`` ``FOR NO KEY UPDATE`` (= khoá của lệnh
    ``UPDATE "user"`` sắp chạy) → MỌI quyền chưa thu hồi, chưa hết hạn của người ấy ``FOR UPDATE`` (id tăng) → ghi thu hồi
    + nhật ký (:func:`_write_revocations`). Vai / trạng thái CŨ đọc DƯỚI khoá dòng ``user`` (PR-B lượt 2 — cùng khuôn điểm
    chặn 4 của Codex: không quyết bằng bản đọc từ đầu yêu cầu, vì giữa đó tài khoản có thể vừa được trả vai / mở khoá và
    cấp quyền mới). Không commit; mọi lỗi ném ra ⇒ người gọi KHÔNG commit ⇒ rollback CẢ việc đổi vai / khoá LẪN việc thu
    hồi. Quyền đã thu hồi không bao giờ được khôi phục (mở khoá / trả vai ⇒ Admin cấp mới). Trả id các quyền DUYỆT CHÉO vừa
    thu hồi.

    GĐ2-C C1 (owner C1 22-11 "quyền hết khi tài khoản bị khoá / xoá theo luật thu hồi đã có ở GĐ1b"): CÙNG hàm này thu hồi
    luôn quyền "Thư ký Hội đồng" (``review_secretary_service``) — vị từ riêng (vai được giữ quyền là Quản lý / Cán bộ), cùng
    câu lý do, cùng giao dịch, cùng người thao tác. Thứ tự khoá: người → quyền duyệt chéo → quyền Thư ký (mọi người gọi đi
    qua đây nên thứ tự giữa hai bảng quyền chỉ nằm ở MỘT chỗ).

    ``target_locked_for_update`` (PR-B lượt 8, owner 23-11 "chặn gộp, làm 2 bước"): người gọi đang giữ dòng người ``FOR
    UPDATE`` (lần lưu ĐỔI cột khoá — email / tên đăng nhập, ``user_deletion_policy.USER_KEY_COLUMNS``). Khi ấy thay đổi mà
    kéo theo thu hồi (lý do tính DƯỚI khoá bằng :func:`auto_revoke_reason` HOẶC — GĐ2-C C1 — vị từ Thư ký
    ``review_secretary_service.auto_revoke_reason``) ⇒ ``CombinedKeyChangeAndRevokeError`` (409) TRƯỚC khi khoá BẤT KỲ dòng
    quyền nào (duyệt chéo lẫn Thư ký) — luật "không giữ dòng người ``FOR UPDATE`` rồi đi chờ dòng quyền" (lô chéo §5.4 giữ
    dòng quyền ``FOR SHARE`` rồi xin người bấm ``FOR KEY SHARE`` ⇒ vòng chờ;
    ``repositories/document_bulk_repository.lock_user_key_share``). Không ghi gì: người gọi không commit."""
    from app.services import review_secretary_service as secretary

    if new_role is None and new_status is None:
        return []
    with db.no_autoflush:  # đọc dòng TRONG CSDL (giá trị cũ), không xả trước thay đổi đang chờ của chính người ấy
        locked = await repo.lock_user_no_key_update(db, user_id)
    if locked is None:
        return []
    reason = auto_revoke_reason(old_role=locked.role, old_status=locked.status, new_role=new_role, new_status=new_status)
    secretary_reason = secretary.auto_revoke_reason(
        old_role=locked.role, old_status=locked.status, new_role=new_role, new_status=new_status
    )
    if reason is None and secretary_reason is None:
        return []
    if target_locked_for_update:
        raise CombinedKeyChangeAndRevokeError()
    if actor_id is None:
        # Không có người thao tác thì không ghi được ``revoked_by_user_id`` đúng khuôn — fail-closed.
        raise RuntimeError("revoke_grants_on_account_change: thiếu người thao tác")
    grants: List[models.DocumentCrossReviewGrant] = []
    if reason is not None:
        grants = await repo.lock_active_grants_of_user_for_update(db, user_id)
        if grants:
            await _write_revocations(db, grants, admin_id=actor_id, reason=reason, meta=request_meta or RequestMeta())
            log.info("cross_review_auto_revoked", user_id=user_id, grant_ids=[g.id for g in grants])
    if secretary_reason is not None:
        await secretary.revoke_on_account_change(
            db, user_id=user_id, actor_id=actor_id, reason=secretary_reason, request_meta=request_meta
        )
    return [g.id for g in grants]


async def list_grants(
    db: AsyncSession, *, active: Optional[bool], grantee_user_id: Optional[int], unit_id: Optional[int]
) -> List[Dict[str, Any]]:
    return await _grant_views(
        db, await repo.list_grants(db, active=active, grantee_user_id=grantee_user_id, unit_id=unit_id)
    )


# ---------------------------------------------------------------------------------------------------------------------
# Người gọi: eligibility + hàng đợi
# ---------------------------------------------------------------------------------------------------------------------
async def eligibility(db: AsyncSession, *, user_id: int, role: str) -> Dict[str, Any]:
    if role != UserRole.OFFICER:
        return {"eligible": False, "grants": []}
    grants = await repo.active_grants_for_user(db, user_id)
    return {
        "eligible": bool(grants),
        "grants": [
            {
                "grant_id": g.id,
                "unit_id": g.unit_id,
                "allow_verify": g.allow_verify,
                "allow_reject": g.allow_reject,
                "expires_at": g.expires_at,
            }
            for g in grants
        ],
    }


async def require_grant_for_action(
    db: AsyncSession, *, actor: Any, grant_id: Optional[int], action: str
) -> models.DocumentCrossReviewGrant:
    """Quyền ĐÚNG ``grant_id`` của người gọi, còn hiệu lực, cho phép ĐÚNG thao tác (kiểm sớm cho xem trước lô chéo; dưới khoá
    kiểm lại bằng ``_recheck_preview_grant``). Không đạt ⇒ owner câu 9 (Codex lượt 2 PR-B, điểm chặn 4a), xét ở ĐƠN VỊ ghi
    trên chính quyền được gửi (quyền của người gọi, mọi trạng thái): còn quyền KHÁC hợp lệ cho đúng thao tác ở đúng đơn vị ấy
    ⇒ 409 ``actor_not_authorized`` (làm mới, máy chủ không tự chọn quyền thay thế); không còn — kể cả khi chỉ còn quyền ở đơn
    vị khác — hay mã quyền không phải của người gọi ⇒ 404 cùng thân (``cross_denial``, MỘT vị từ)."""
    from app.services.document_bulk_verify_service import cross_denial, unit_scope

    unit_id = None
    if grant_id is not None:
        for g in await repo.active_grants_for_user(db, actor.id):
            if g.id == grant_id and _allows(g, action):
                return g
        unit_id = await repo.own_grant_unit_id(db, grant_id, actor.id)
    if unit_id is None:
        raise CrossReviewNotFound()
    raise await cross_denial(db, actor, action, unit_scope(unit_id))


@dataclass(frozen=True)
class CrossQueueFilter:
    """Bộ lọc người tư vấn của hàng đợi chéo — MỘT đối tượng cho cả hai việc: vòng lọc dùng :meth:`matches`, phản hồi nhắc
    lại bằng :meth:`as_applied` (``applied_filter``) ⇒ phản hồi không thể nhắc một bộ lọc mà vòng lọc không áp. Hai lựa chọn
    loại trừ nhau (route trả 422 trước khi tới đây; dựng cả hai ở đây là lỗi lập trình)."""

    counselor_id: Optional[int] = None
    unassigned: bool = False

    def __post_init__(self) -> None:
        if self.unassigned and self.counselor_id is not None:
            raise ValueError("CrossQueueFilter: counselor_id và unassigned loại trừ nhau")

    def matches(self, counselor_id: Optional[int]) -> bool:
        if self.unassigned:
            return counselor_id is None
        if self.counselor_id is not None:
            return counselor_id == self.counselor_id
        return True

    def as_applied(self) -> Dict[str, Any]:
        return {"counselor_id": self.counselor_id, "unassigned": self.unassigned}


def _student_name(profile: models.AdmissionProfile, lead: models.Lead) -> Optional[str]:
    """Họ tên học sinh: ``admission_profile.full_name`` (gọn khoảng trắng — cùng cách với danh sách Hội đồng), rỗng thì
    ``lead.full_name``; cả hai rỗng ⇒ ``None``."""
    return (profile.full_name or "").strip() or (lead.full_name or "").strip() or None


async def queue(
    db: AsyncSession,
    *,
    actor: models.User,
    page: int,
    page_size: int,
    counselor_id: Optional[int] = None,
    unassigned: bool = False,
    page_by: str = PAGE_BY_DOCUMENT,
) -> Dict[str, Any]:
    """Hàng đợi chéo của người gọi: tập dòng = ĐÚNG tập sau ``rules.decide`` như trước (không mở rộng phạm vi), mỗi dòng
    mang thêm họ tên + ngày sinh học sinh, người tư vấn, người nhận giấy, tên loại giấy. Thứ tự: ``decide`` → tính ô chọn
    ``counselors`` (TRƯỚC lọc) → lọc theo người tư vấn → ``total_count`` / ``total_profiles`` → chia trang → đọc tên cán bộ
    MỘT câu.

    Chia trang: ``page_by="document"`` cắt danh sách GIẤY (như trước); ``page_by="profile"`` gom giấy sau lọc theo hồ sơ (thứ
    tự xuất hiện) rồi cắt danh sách HỒ SƠ — ``items`` là các nhóm nối nhau, một hồ sơ không bao giờ bị tách qua hai trang.
    ``total_count`` = số giấy sau lọc, ``total_profiles`` = số hồ sơ khác nhau sau lọc (cả hai chế độ); trang vượt cuối ⇒
    ``items`` rỗng, hai tổng giữ nguyên."""
    from app.services.admission_document_policy import DocumentActionPolicy
    from app.services.document_bulk_verify_service import _doc_rule_facts

    if page_by not in QUEUE_PAGE_BY:
        raise ValueError(f"page_by lạ: {page_by!r}")  # route đã chặn bằng Literal (422) — tới đây là lỗi lập trình
    queue_filter = CrossQueueFilter(counselor_id=counselor_id, unassigned=unassigned)
    actor_id = actor.id
    grants = await repo.active_grants_for_user(db, actor_id)
    rows = await repo.cross_queue_candidates(
        db, unit_ids=sorted({g.unit_id for g in grants}), actor_id=actor_id, statuses=rules.PENDING_PROFILE_STATUSES
    )
    entries: List[Dict[str, Any]] = []
    for doc, profile, lead in rows:
        if doc.document_type is None:
            continue
        code, is_extra, _is_mandatory, facts = _doc_rule_facts(profile, doc)
        policy = DocumentActionPolicy.for_(profile, actor)
        by_action: Dict[str, Optional[int]] = {}
        for action in (rules.ACTION_VERIFY, rules.ACTION_REJECT):
            gid = pick_grant_for_action(grants, lead.unit_id, action)
            if gid is not None:
                decision = rules.decide(
                    action, rules.VIA_CROSS, policy=policy, actor_id=actor_id, profile_status=profile.status,
                    doc=facts, grant_actions=frozenset({action}),
                )
                if not decision.allowed:
                    gid = None
            by_action[action] = gid
        if by_action[rules.ACTION_VERIFY] is None and by_action[rules.ACTION_REJECT] is None:
            continue
        entries.append(
            {
                "profile_id": profile.id,
                "document_row_id": doc.id,
                "document_type_code": code,
                "row_version": doc.row_version,
                "actual_submission_format": doc.actual_submission_format,
                "profile_status": profile.status,
                "grant_id_by_action": by_action,
                "student_name": _student_name(profile, lead),
                "student_dob": profile.dob,
                "counselor_id": lead.assigned_officer_id,
                # Người nhận do ``_doc_rule_facts`` (``DocFacts.from_row``) quyết — không viết lại luật ở đây.
                "receiver_id": None if facts.receiver_unknown else facts.receiver_id,
                "document_type_name": (doc.document_type.name or "").strip() or None,
            }
        )
    # Ô chọn người tư vấn: đếm trên tập SAU ``decide``, TRƯỚC lọc ⇒ chọn một người không làm các mục khác biến mất.
    per_counselor: Dict[Optional[int], int] = {}
    for entry in entries:
        per_counselor[entry["counselor_id"]] = per_counselor.get(entry["counselor_id"], 0) + 1
    filtered = [entry for entry in entries if queue_filter.matches(entry["counselor_id"])]
    start = (page - 1) * page_size
    # Gom theo hồ sơ bằng dict có thứ tự (khoá = ``profile_id``, thứ tự = lần xuất hiện đầu) — không dựa vào việc các dòng của
    # một hồ sơ nằm liền nhau. ``total_profiles`` đếm trên tập ĐÃ LỌC, trước khi cắt trang.
    by_profile: Dict[int, List[Dict[str, Any]]] = {}
    for entry in filtered:
        by_profile.setdefault(entry["profile_id"], []).append(entry)
    if page_by == PAGE_BY_PROFILE:
        items = [entry for group in list(by_profile.values())[start : start + page_size] for entry in group]
    else:
        items = filtered[start : start + page_size]
    # Tên cán bộ: MỘT câu cho (mọi người tư vấn trong ô chọn) ∪ (người nhận của các dòng trên trang).
    names = await resolve_display_names(db, [*per_counselor, *(item["receiver_id"] for item in items)])

    def _name_of(user_id: Optional[int]) -> Optional[str]:
        if user_id is None:
            return None
        return names.get(user_id) or f"{ACCOUNT_NAME_FALLBACK_PREFIX}{user_id}"

    for item in items:
        item["counselor_name"] = _name_of(item["counselor_id"])
        item["receiver_name"] = _name_of(item["receiver_id"])
    counselors: List[Dict[str, Any]] = sorted(
        (
            {"id": cid, "name": _name_of(cid), "document_count": count}
            for cid, count in per_counselor.items()
            if cid is not None
        ),
        key=lambda option: (option["name"].casefold(), option["id"]),
    )
    if None in per_counselor:
        counselors.append({"id": None, "name": UNASSIGNED_COUNSELOR_NAME, "document_count": per_counselor[None]})
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total_count": len(filtered),
        "total_profiles": len(by_profile),
        "page_by": page_by,
        "counselors": counselors,
        "applied_filter": queue_filter.as_applied(),
    }


# ---------------------------------------------------------------------------------------------------------------------
# Duyệt / từ chối lẻ
# ---------------------------------------------------------------------------------------------------------------------
async def cross_action(
    db: AsyncSession,
    *,
    actor_id: int,
    action: str,
    grant_id: int,
    profile_id: int,
    document_row_id: int,
    expected_row_version: int,
    reason: Optional[str],
    request_meta: Optional[RequestMeta] = None,
):
    """Trả ``(kết quả, finalize)`` — router commit rồi gọi ``finalize(True)``."""
    if action not in (rules.ACTION_VERIFY, rules.ACTION_REJECT):
        raise ValueError(action)
    reason = (reason or "").strip() or None
    if action == rules.ACTION_REJECT and not reason:
        raise BulkVerifyUnprocessable("REASON_REQUIRED", "Từ chối giấy phải ghi lý do")
    try:
        res = await document_transition.transition_document(
            db,
            profile_id=profile_id,
            document_row_id=document_row_id,
            action=action,
            actor_id=actor_id,
            via=rules.VIA_CROSS,
            expected_row_version=expected_row_version,
            grant_id=grant_id,
            reason=reason,
            request_meta=request_meta,
        )
    except PermissionDeniedError:
        # Đường chéo: ``decide`` chỉ trả ``not_permitted`` khi quyền KHÔNG cho đúng thao tác ⇒ 409 actor_not_authorized
        # (hợp đồng §2.2 — giao diện làm mới hàng đợi, máy chủ không tự đổi quyền).
        raise DocumentTransitionConflict(ACTOR_NOT_AUTHORIZED)
    except CrossReviewNotFound:
        raise
    except ResourceNotFoundError:
        # Owner Q1: hồ sơ / lead / dòng giấy không còn (phát hiện dưới khoá) ⇒ CÙNG thân 404 với cổng vào.
        raise CrossReviewNotFound()
    return (
        {
            "profile_id": res.profile_id,
            "document_row_id": res.document_row_id,
            "action": res.action,
            "new_status": res.new_status,
            "row_version": res.row_version,
        },
        res.finalize,
    )
