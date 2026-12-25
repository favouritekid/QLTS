# app/services/collaborator_service.py
"""
Collaborator (CTV) Service - Phase 1: Business Logic

Pure Python service — NO FastAPI imports.
Returns (result, post_commit_callback) tuples.
Raises domain exceptions, never HTTPException.
"""
import secrets
import string
from datetime import datetime, timezone
from typing import Optional, Tuple

import casbin
import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.constants import COLLABORATOR_LINKABLE_ROLES, UserRole
from app.repositories.collaborator_repository import CollaboratorRepository
from app.repositories.lead_claim_repository import LeadClaimRepository
from app.repositories.lead_repository import LeadRepository
from app.schemas.collaborator import (
    CollaboratorCreate,
    CollaboratorUpdate,
    CTVSelfRegistration,
    LeadClaimCreate,
    LeadClaimData,
    LeadClaimReview,
    LeadValidityUpdate,
)
from app.security import get_password_hash
from app.utils.exceptions import (
    BusinessRuleViolation,
    DuplicateResourceError,
    ResourceNotFoundError,
)
from .status_helper import AssignmentStatus, StatusHelper

log = structlog.get_logger(__name__)

# Lead statuses considered "unprocessed" for CTV claim
CLAIMABLE_STATUSES = {"new"}

# Prep for Phase 2 zombie lock window
CONFIG_ATTRIBUTION_EXPIRE_DAYS = 90


def _generate_temp_password(length: int = 14) -> str:
    """Generate temporary password meeting OWASP requirements (12+ chars, mixed)."""
    password = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("@$!%*?&"),
    ]
    alphabet = string.ascii_letters + string.digits + "@$!%*?&"
    password += [secrets.choice(alphabet) for _ in range(length - 4)]
    secrets.SystemRandom().shuffle(password)
    return "".join(password)


def mask_phone(phone: str) -> str:
    """Mask phone number for CTV view: 0912***456."""
    if not phone or len(phone) < 7:
        return "***"
    return f"{phone[:4]}***{phone[-3:]}"


# ============================================================================
# COLLABORATOR CRUD
# ============================================================================


def collaborator_link_target_allowed(target, caller) -> bool:
    """MỘT vị từ "được gắn tài khoản ``target`` vào hồ sơ CTV do ``caller`` tạo": tài khoản còn, vai thuộc
    ``COLLABORATOR_LINKABLE_ROLES`` (không phải nhân sự — áp cho MỌI vai kể cả Admin), và người không phải Admin chỉ gắn
    tài khoản CÙNG đơn vị mình. Dùng ở cổng ``deps.validate_collaborator_create`` (đọc không khoá) và ở
    :func:`create_collaborator` trên dòng VỪA KHOÁ ngay trước khi ghi vai."""
    if target is None or target.role not in COLLABORATOR_LINKABLE_ROLES:
        return False
    if caller.role == UserRole.ADMIN:
        return True
    return caller.unit_id is not None and target.unit_id == caller.unit_id


#: Lý do vị từ người quản lý CTV từ chối (giá trị trả về của :func:`collaborator_manager_rejection`).
MANAGER_REJECT_NOT_FOUND = "not_found"
MANAGER_REJECT_INACTIVE = "inactive"
MANAGER_REJECT_ROLE = "role"


def collaborator_manager_rejection(row, collaborator_unit_id) -> Optional[str]:
    """MỘT vị từ "``row`` được làm người quản lý (``managed_by_officer_id``) của CTV thuộc ``collaborator_unit_id``" — gói B
    lượt 2, B2 (owner 26-11 Q-B2): cán bộ ĐANG hoạt động, vai ``COLLABORATOR_MANAGER_ROLES`` (officer / manager / admin), CÙNG
    đơn vị (``User.unit_id``) với CTV. Trả ``None`` = được; ngược lại là lý do.

    ``row`` là bất cứ thứ gì có ``status`` / ``role`` / ``unit_id`` — thực thể ``User`` (cổng sớm, đọc không khoá) hoặc hàng
    ``document_bulk_repository.lock_user_role_share`` (đọc DƯỚI khoá ``FOR SHARE``); ``None`` = không còn dòng. Vế đơn vị xét
    TRƯỚC: không tồn tại và thuộc đơn vị khác cùng ra :data:`MANAGER_REJECT_NOT_FOUND` (không lộ tài khoản đơn vị khác qua
    câu "không hoạt động" / "không phải cán bộ").

    Nơi gọi (mọi đường ĐẶT người quản lý): :func:`create_collaborator` (dưới khoá), :func:`update_collaborator` (cổng sớm +
    dưới khoá). Gói B lượt 3 — R66, mọi đường GÁN lead theo người quản lý: :func:`_claim_routing_officer_id` (CTV gửi lead,
    dưới khoá) và ``lead_service.create_lead`` (gán thẳng lead giới thiệu — lượt 6: cổng sớm rồi khoá + đọc lại). Đường GHI chốt
    theo vị từ này đọc dòng người dưới khoá qua :func:`lock_qualified_collaborator_manager`. Không đường nào được chép lại các vế
    này."""
    from app.core.constants import COLLABORATOR_MANAGER_ROLES

    if row is None or row.unit_id is None or row.unit_id != collaborator_unit_id:
        return MANAGER_REJECT_NOT_FOUND
    if row.status != "active":
        return MANAGER_REJECT_INACTIVE
    if row.role not in COLLABORATOR_MANAGER_ROLES:
        return MANAGER_REJECT_ROLE
    return None


def ensure_collaborator_manager_allowed(row, collaborator_unit_id) -> None:
    """Ném lỗi miền theo :func:`collaborator_manager_rejection` — câu 400 của hai vế "không hoạt động" / "không phải cán bộ"
    giữ NGUYÊN câu cũ; vế đơn vị / không tồn tại ⇒ 404 ``COLLABORATOR_MANAGER_NOT_FOUND_DETAIL``."""
    from app.core.constants import COLLABORATOR_MANAGER_NOT_FOUND_DETAIL

    reason = collaborator_manager_rejection(row, collaborator_unit_id)
    if reason is None:
        return
    if reason == MANAGER_REJECT_INACTIVE:
        raise BusinessRuleViolation("Officer không hoạt động")
    if reason == MANAGER_REJECT_ROLE:
        raise BusinessRuleViolation("User được chỉ định không phải là officer")
    raise ResourceNotFoundError(COLLABORATOR_MANAGER_NOT_FOUND_DETAIL)


def collaborator_manager_sql_condition(user, collaborator_unit_id):
    """Bản SQL TƯƠNG ĐƯƠNG của ``collaborator_manager_rejection(row, collaborator_unit_id) is None`` (gói B lượt 4 — R70) — dùng
    khi phải LỌC danh sách bằng SQL. ``user`` là lớp / bí danh ``models.User``; ``collaborator_unit_id`` là cột / giá trị.

    CLAUDE.md §7: hai bản của MỘT vị từ ⇒ bị khoá bằng nhau bởi
    ``tests/security/test_az_phan_quyen.py::TestAZ17QuyenXemTheoNguoiQuanLyCTV::test_vi_tu_b2_ban_sql_bang_ban_python``
    (ma trận trạng thái × vai × đơn vị). Sửa vế nào ở bản Python thì sửa đúng vế ấy ở đây."""
    from sqlalchemy import and_

    from app.core.constants import COLLABORATOR_MANAGER_ROLES

    return and_(
        user.unit_id.isnot(None),
        user.unit_id == collaborator_unit_id,
        user.status == "active",
        user.role.in_(sorted(str(r) for r in COLLABORATOR_MANAGER_ROLES)),
    )


def collaborator_managed_by(collaborator, user) -> bool:
    """TẦNG CHỦ SỞ HỮU của câu hỏi "``user`` có quyền theo tư cách NGƯỜI QUẢN LÝ của ``collaborator`` không" — gói B lượt 4,
    R70 (owner 30-11): xem CTV, dùng CTV làm người giới thiệu khi tự tạo / sửa lead, thấy thông báo nguồn CTV. Đúng khi
    ``managed_by_officer_id`` là chính ``user`` VÀ ``user`` còn qua vị từ B2 (:func:`collaborator_manager_rejection`: đang hoạt
    động, đúng vai, CÙNG đơn vị CTV) — cán bộ đã rời đơn vị CTV / đổi vai / bị khoá mất quyền theo quan hệ này. Bản SQL:
    :func:`collaborator_managed_by_sql`."""
    if collaborator is None or user is None or collaborator.managed_by_officer_id is None:
        return False
    if collaborator.managed_by_officer_id != user.id:
        return False
    return collaborator_manager_rejection(user, collaborator.unit_id) is None


def collaborator_managed_by_sql(officer_id):
    """Bản SQL của :func:`collaborator_managed_by` cho câu lọc trên ``models.Collaborator`` (danh sách CTV của Cán bộ, phạm vi
    thông báo nguồn CTV). ``officer_id`` là giá trị hoặc cột. Vị từ B2 xét trên DÒNG ``user`` của người quản lý (bí danh riêng,
    tương quan với ``collaborator`` của câu bao) qua :func:`collaborator_manager_sql_condition` — cùng dữ liệu bản Python đọc."""
    from sqlalchemy import and_, exists
    from sqlalchemy.orm import aliased

    manager = aliased(models.User)
    return and_(
        models.Collaborator.managed_by_officer_id == officer_id,
        exists(
            select(manager.id).where(
                manager.id == models.Collaborator.managed_by_officer_id,
                collaborator_manager_sql_condition(manager, models.Collaborator.unit_id),
            )
        ),
    )


# ============================================================================
# H1 (gói "Cán bộ và CTV", 10-12-2026) — NGƯỜI DUYỆT ĐƯỢC MỘT CTV
# ============================================================================
#
# TẦNG CHỦ SỞ HỮU của câu hỏi "ai duyệt được CTV X" cho việc BÁO TIN ``ctv_proposed``. Định nghĩa đọc từ cổng duyệt thật
# ``POST /api/collaborators/{id}/approve`` (``deps.get_collaborator_for_user`` + ``require_admin_or_manager``, giữ NGUYÊN):
# tài khoản đang hoạt động VÀ (vai ``admin`` HOẶC (vai ``manager`` VÀ ``User.unit_id == collaborator.unit_id``)). KHÔNG dùng
# ``UserUnitAssignment`` / ``unit_managers`` — cổng duyệt không đọc bảng ấy. Hai bản (Python / SQL) bị khoá bằng nhau VÀ bằng
# request duyệt thật bởi ``tests/security/test_az_phan_quyen.py`` mục (21). Sửa vế nào ở bản này thì sửa đúng vế ấy ở bản kia.
#
# Bất đối xứng CÓ CHỦ Ý (S1 bản 3): người duyệt đang bị buộc đổi mật khẩu / chưa bật MFA bắt buộc VẪN là người nhận (họ sẽ đọc
# tin sau khi xử lý xong), dù lúc ấy request duyệt của họ ra 403. Vì thế hai vị từ dưới KHÔNG xét hai cờ đó.


def can_approve_collaborator(user, collaborator) -> bool:
    """Bản Python: ``user`` duyệt được ``collaborator`` (xem khối chú thích trên)."""
    from app.services.user_service import is_account_active  # MỘT nguồn với cổng ``deps._require_active_status``

    if user is None or collaborator is None:
        return False
    if not is_account_active(user):
        return False
    if user.role == UserRole.ADMIN:
        return True
    return (
        user.role == UserRole.MANAGER
        and user.unit_id is not None
        and user.unit_id == collaborator.unit_id
    )


def collaborator_approver_sql_condition(user, collaborator_unit_id):
    """Bản SQL của :func:`can_approve_collaborator`. ``user`` là lớp / bí danh ``models.User``; ``collaborator_unit_id`` là
    cột hoặc giá trị. Vế ``unit_id IS NOT NULL`` viết TƯỜNG MINH: truyền giá trị Python ``None`` thì SQLAlchemy dịch
    ``user.unit_id == None`` thành ``IS NULL`` (Quản lý chưa gán đơn vị sẽ lọt) — cùng nghĩa với vế ``is not None`` của bản
    Python. Vế ``status == 'active'`` là bản SQL của ``user_service.is_account_active`` (danh sách TRẮNG một giá trị)."""
    from sqlalchemy import and_, or_

    return and_(
        user.status == "active",
        or_(
            user.role == str(UserRole.ADMIN),
            and_(
                user.role == str(UserRole.MANAGER),
                user.unit_id.isnot(None),
                user.unit_id == collaborator_unit_id,
            ),
        ),
    )


async def collaborator_approver_ids(db: AsyncSession, collaborator_unit_id) -> list:
    """Id những người duyệt được một CTV thuộc ``collaborator_unit_id`` — nguồn của resolver ``collaborator_approvers`` và
    của lớp giao người nhận trong dispatcher (``DeliveryLock.recipient_guard``). Lỗi CSDL ⇒ NÉM: người gọi quyết (cả hai
    người gọi đều fail-closed về tập rỗng + log ERROR)."""
    result = await db.execute(
        select(models.User.id)
        .where(collaborator_approver_sql_condition(models.User, collaborator_unit_id))
        .order_by(models.User.id)
    )
    return [row[0] for row in result.all()]


def _queue_ctv_proposed(db: AsyncSession, collaborator: models.Collaborator, proposer: Optional[models.User] = None):
    """Điểm tạo tin ``ctv_proposed`` DUY NHẤT (H1 §1.2 bản 2 + S4 bản 3): trả callback SAU COMMIT, gửi bằng ``safe_dispatch``.

    - Payload dựng NGAY (trước commit, thuộc tính còn nạp) bằng ``EventPayload.for_ctv_proposed`` — tập khoá đóng.
    - Việc tạo CTV đã commit trước khi callback chạy ⇒ tin hỏng không làm hỏng việc tạo; tạo hỏng (409…) thì router không
      bao giờ tới callback ⇒ 0 tin.
    - KHÔNG truyền ``rooms``: sự kiện không phát domain event (``domain_emit=False``); tin tới từng người nhận qua phòng
      riêng ``user_room_<id>`` của kênh hộp thư. Không bao giờ phòng ``unit_*`` (I-H1-5). Hợp đồng tĩnh
      ``tests/integration/test_socket_scoping_contract.py`` miễn ``rooms=`` theo CHÍNH cờ catalog ấy (lượt 2) — bật lại
      ``domain_emit`` thì hợp đồng đỏ ở dòng gọi bên dưới.
    """
    from app.core.events import SystemEvents
    from app.services.notification_payloads import EventPayload

    payload = EventPayload.for_ctv_proposed(collaborator, proposer)
    dedupe_key = f"ctv_proposed:{collaborator.id}"

    async def _notify_approvers():
        from app.services.notification_dispatcher import safe_dispatch

        # S4 bản 3 — tín hiệu khi tin hỏng. Lượt 3 (Codex H-7) sửa câu cũ "mọi đường hỏng = mất tin": KHÔNG phải mọi lỗi đều
        # thành mất tin, và có đường dẫn tới TRÙNG tin.
        # - Ngoại lệ lọt khỏi ``dispatch`` / ``commit`` / callback sau commit ⇒ ``safe_dispatch`` ghi MỘT dòng ERROR không chữ
        #   lỗi (``loss_log_level="error"``). Thường là mất tin; ngoại lệ đến từ callback SAU commit thì tin đã nằm trong CSDL.
        # - Đọc người duyệt hỏng ⇒ resolver / lớp giao tự log ERROR, tập rỗng (fail-closed) ⇒ 0 tin.
        # - Bước dò trùng (``notification_dispatcher._apply_deduplication``, đường CŨ — giữ nguyên) nuốt lỗi của chính nó: chỉ
        #   WARNING rồi trả NGUYÊN danh sách người nhận ⇒ nếu phiên còn dùng được, bước ghi đi tiếp KHÔNG dò trùng (trùng tin
        #   nếu đã có tin cùng khoá). NỢ ghi ở bàn giao H1 lượt 3.
        await safe_dispatch(
            db=db,
            event=SystemEvents.CTV_PROPOSED,
            payload=payload,
            dedupe_key=dedupe_key,
            loss_log_level="error",
        )

    return _notify_approvers


async def create_collaborator(
    db: AsyncSession,
    data: CollaboratorCreate,
    created_by: models.User,
) -> Tuple[models.Collaborator, Optional[callable]]:
    """
    Create a new collaborator.

    - Auto-generates code via sequence
    - Checks phone uniqueness
    - If user_id provided: validates user exists and not already linked
    - If managed_by_officer_id provided: validates officer exists & active
    - Officer: force unit_id + managed_by_officer_id (server-side invariant)
    - Auto-approve if created by admin
    """
    repo = CollaboratorRepository(db)

    # Server-side invariant: officer always creates in own unit, managed by self
    if created_by.role == UserRole.OFFICER:
        data.unit_id = created_by.unit_id
        data.managed_by_officer_id = created_by.id

    # Validate unit_id is set (required for all roles after officer auto-fill)
    if not data.unit_id:
        raise BusinessRuleViolation("unit_id là bắt buộc khi tạo cộng tác viên")

    # Check phone uniqueness
    is_unique = await repo.check_phone_unique(data.phone)
    if not is_unique:
        raise DuplicateResourceError("Số điện thoại CTV đã tồn tại trong hệ thống")

    # PR-B lượt 5 (Codex 22-11 P2, rà cùng khuôn): dòng CTV + bản ghi phân công tham chiếu người tạo (``approved_by_id``,
    # ``assigned_by_user_id``) và cán bộ quản lý (``managed_by_officer_id``) bằng khoá ngoại ⇒ khoá họ ``FOR KEY SHARE``
    # cùng tài khoản được gắn (``FOR NO KEY UPDATE``) theo id TĂNG, TRƯỚC mọi câu ghi — cùng chiều K4.
    # Gói B lượt 2 — B2: người quản lý khoá ``FOR SHARE`` (không chỉ ``FOR KEY SHARE`` của khoá ngoại) trong CÙNG vòng id tăng
    # ⇒ đổi vai / đổi đơn vị / khoá tài khoản của họ (``FOR NO KEY UPDATE``) phải CHỜ tới commit; vị từ bên dưới đọc DƯỚI khoá.
    from app.repositories import document_bulk_repository as bulk_repo
    from app.services.user_deletion_policy import lock_users_in_id_order

    await lock_users_in_id_order(
        db,
        target_ids=[data.user_id] if data.user_id else [],
        referenced_ids=[created_by.id, data.managed_by_officer_id],
        share_ids=[data.managed_by_officer_id],
    )

    # Validate user_id if provided
    if data.user_id:
        # PR-B lượt 2 (Codex điểm chặn 4): KHOÁ dòng người được gắn (``FOR NO KEY UPDATE`` — đúng khoá của lệnh ghi vai bên
        # dưới) và ĐỌC LẠI vai / đơn vị NGAY trước khi liên kết, bằng CÙNG vị từ với cổng ``deps``. Giữa cổng và lúc ghi, tài
        # khoản có thể vừa thành Cán bộ và được cấp quyền duyệt chéo ⇒ ghi vai CTV sẽ bỏ qua tự thu hồi (Q4). Đã thành vai
        # không được gắn ⇒ từ chối bằng ĐÚNG lỗi hiện có của luật liên kết (404 "User … not found").
        user = (
            await db.execute(
                select(models.User)
                .where(models.User.id == data.user_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if not collaborator_link_target_allowed(user, created_by):
            raise ResourceNotFoundError(f"User {data.user_id} not found")
        existing_collab = await repo.get_by_user_id(data.user_id)
        if existing_collab:
            raise DuplicateResourceError(
                f"User {data.user_id} đã được liên kết với CTV {existing_collab.code}"
            )

    # Gói B lượt 2 — B2 (Q-B2): người quản lý = cán bộ đang hoạt động, CÙNG đơn vị CTV. Đọc DƯỚI khoá ``FOR SHARE`` vừa lấy
    # ở vòng id tăng (khoá lại là no-op), bằng MỘT vị từ chung — trước mọi câu ghi.
    if data.managed_by_officer_id:
        manager_row = await bulk_repo.lock_user_role_share(db, data.managed_by_officer_id)
        ensure_collaborator_manager_allowed(manager_row, data.unit_id)

    # Generate code with retry for collision
    year = datetime.now(timezone.utc).year
    max_retries = 3
    collaborator = None

    doi_vai_ctv: list = []  # F154: tài khoản vừa bị đổi vai sang CTV (savepoint của lượt thành công)
    for attempt in range(max_retries):
        doi_vai_ctv = []
        try:
            async with db.begin_nested():
                code = await repo.generate_next_code(year)

                collaborator = models.Collaborator(
                    code=code,
                    full_name=data.full_name,
                    phone=data.phone,
                    email=data.email,
                    unit_id=data.unit_id,
                    user_id=data.user_id,
                    managed_by_officer_id=data.managed_by_officer_id,
                    id_card_number=data.id_card_number,
                    bank_account=data.bank_account,
                    bank_name=data.bank_name,
                    address=data.address,
                    notes=data.notes,
                )

                # Auto-approve if created by admin
                if created_by.role == UserRole.ADMIN:
                    collaborator.status = "active"
                    collaborator.approved_at = datetime.now(timezone.utc)
                    collaborator.approved_by_id = created_by.id
                else:
                    collaborator.status = "pending"

                db.add(collaborator)
                await db.flush()

                # If user_id provided, set user role to collaborator
                if data.user_id:
                    user = await db.get(models.User, data.user_id)
                    if user and user.role != UserRole.COLLABORATOR:
                        # PR-B lượt 5 (Codex 22-11 B-P1, rà cùng khuôn): đổi vai CSDL qua ĐÚNG hàm PUT dùng — bản ghi phân
                        # công đang hiệu lực (vai ``user``) đóng lại, bản ghi mới mang vai CTV; dòng người đã khoá + đọc lại
                        # ở bước kiểm liên kết phía trên (vai / đơn vị dưới khoá). ``enforcer=None``: đường này xưa nay không
                        # ghi Casbin (giữ nguyên hành vi đó).
                        from app.services.user_service import _create_or_update_user_assignment

                        await _create_or_update_user_assignment(
                            db=db,
                            user=user,
                            new_role=UserRole.COLLABORATOR,
                            new_unit_id=user.unit_id,
                            assigned_by_user_id=created_by.id,
                            enforcer=None,
                        )
                        await db.flush()
                        doi_vai_ctv.append(user)

            break
        except IntegrityError:
            if attempt == max_retries - 1:
                raise DuplicateResourceError("Không thể tạo mã CTV, vui lòng thử lại")
            continue

    # F154 (owner 25-11, đường anh em ý 1): gắn tài khoản làm CTV = ĐỔI VAI (user → collaborator) ⇒ thu hồi mọi phiên +
    # cắt socket của tài khoản ấy qua cơ chế chung, trước commit. Tài khoản vốn đã là CTV (vai không đổi) không bị đụng.
    # Lỗi ⇒ 503, router không commit (hồ sơ CTV + đổi vai cùng rollback).
    from app.services.user_service import revoke_all_access_before_commit

    await revoke_all_access_before_commit(db, doi_vai_ctv, reason="Role changed: account linked as collaborator")

    log.info(
        "Collaborator created",
        collaborator_id=collaborator.id,
        code=collaborator.code,
        created_by=created_by.id,
    )

    # H1 — owner câu 3 = B: CHỈ Cán bộ đề xuất (kết quả luôn ``pending``) mới báo người duyệt. Quản lý tạo cũng ra ``pending``
    # nhưng KHÔNG báo; Admin tạo ⇒ ``active`` ⇒ không có gì để duyệt.
    if created_by.role == UserRole.OFFICER and collaborator.status == "pending":
        return collaborator, _queue_ctv_proposed(db, collaborator, created_by)
    return collaborator, None


async def update_collaborator(
    db: AsyncSession,
    collaborator: models.Collaborator,
    data: CollaboratorUpdate,
) -> Tuple[models.Collaborator, Optional[callable]]:
    """
    Update collaborator. Handles officer re-assignment (EC-1).
    """
    repo = CollaboratorRepository(db)

    # Check phone uniqueness if changed
    if data.phone and data.phone != collaborator.phone:
        is_unique = await repo.check_phone_unique(data.phone, exclude_id=collaborator.id)
        if not is_unique:
            raise DuplicateResourceError("Số điện thoại CTV đã tồn tại trong hệ thống")

    old_officer_id = collaborator.managed_by_officer_id
    post_callback = None

    # Apply updates with field whitelist (prevent mass-assignment)
    ALLOWED_UPDATE_FIELDS = {
        "full_name", "phone", "email", "managed_by_officer_id",
        "id_card_number", "bank_account", "bank_name", "address", "notes",
    }
    update_data = data.model_dump(exclude_unset=True)

    # Gói B lượt 2 — B2 (owner 26-11 Q-B2): ĐỔI người quản lý ⇒ người mới phải qua MỘT vị từ chung
    # (:func:`collaborator_manager_rejection`). Gửi lại đúng người đang quản lý (biểu mẫu sửa gửi đủ ô) hoặc gỡ (``null``) thì
    # không kiểm. Cổng sớm (đọc không khoá) đứng TRƯỚC câu ghi: lỗi đẹp, và người không tồn tại không thành 500 khoá ngoại.
    new_manager_id = update_data.get("managed_by_officer_id")
    manager_changed = new_manager_id is not None and new_manager_id != old_officer_id
    if manager_changed:
        ensure_collaborator_manager_allowed(await db.get(models.User, new_manager_id), collaborator.unit_id)

    for field, value in update_data.items():
        if field not in ALLOWED_UPDATE_FIELDS:
            continue
        setattr(collaborator, field, value)

    collaborator.updated_at = datetime.now(timezone.utc)
    await db.flush()

    # EC-1: đổi người quản lý ⇒ lead CHƯA xử lý của CTV chuyển sang người mới. Q-B2: KHÔNG kéo lead sang đơn vị khác — chỉ
    # lead thuộc ĐƠN VỊ CỦA CTV (= đơn vị người mới, nhờ vị từ), và không đổi ``unit_id`` của lead nào.
    if manager_changed and old_officer_id is not None:
        lead_repo = LeadRepository(db)
        count = await lead_repo.reassign_unprocessed_leads(
            referrer_id=collaborator.id,
            from_officer_id=old_officer_id,
            to_officer_id=new_manager_id,
            only_unit_id=collaborator.unit_id,
            only_statuses=CLAIMABLE_STATUSES,
        )
        if count > 0:
            log.info(
                "EC-1: Reassigned unprocessed leads after CTV officer change",
                collaborator_id=collaborator.id,
                from_officer=old_officer_id,
                to_officer=new_manager_id,
                count=count,
            )

    # B2: KHOÁ rồi ĐỌC LẠI bằng CÙNG vị từ — đổi vai / đổi đơn vị / khoá tài khoản người mới commit GIỮA cổng sớm và đây thì
    # lần đọc dưới khoá ``FOR SHARE`` thấy, và từ chối (router không commit ⇒ cả hồ sơ CTV lẫn lead lùi). Khoá SAU các câu ghi
    # lead: cùng chiều lead → người với lô hồ sơ (``admission_service._bulk_actor_scope_under_lock``) và giao lead.
    if manager_changed:
        from app.repositories import document_bulk_repository as bulk_repo

        manager_row = await bulk_repo.lock_user_role_share(db, new_manager_id)
        ensure_collaborator_manager_allowed(manager_row, collaborator.unit_id)

    return collaborator, post_callback


def _phone_taken_as_username_detail(phone: str) -> str:
    """Câu 409 khi SĐT của CTV đã là tên đăng nhập của tài khoản khác — MỘT chỗ cho cổng kiểm trùng VÀ đường đua của duyệt CTV (R46)."""
    return f"Số điện thoại {phone} đã được sử dụng làm tên đăng nhập của tài khoản khác"


async def approve_collaborator(
    db: AsyncSession,
    collaborator: models.Collaborator,
    approved_by: models.User,
    enforcer: Optional[casbin.AsyncEnforcer] = None,
) -> Tuple[models.Collaborator, Optional[str]]:
    """
    Approve a pending collaborator.

    If collaborator has no user_id (self-registered), auto-creates a User account
    with a temporary password that the admin can share with the CTV.

    Returns:
        (collaborator, temp_password) — temp_password is None if user already exists.
    """
    if collaborator.status == "active":
        raise BusinessRuleViolation("CTV đã được duyệt")
    if collaborator.status == "suspended":
        raise BusinessRuleViolation("CTV đang bị đình chỉ, không thể duyệt. Sử dụng chức năng kích hoạt lại")
    if collaborator.status == "inactive":
        raise BusinessRuleViolation("CTV không còn hoạt động, không thể duyệt")

    collaborator.status = "active"
    collaborator.approved_at = datetime.now(timezone.utc)
    collaborator.approved_by_id = approved_by.id
    collaborator.updated_at = datetime.now(timezone.utc)

    temp_password = None

    # Auto-create User account if CTV has no linked user (self-registered)
    if not collaborator.user_id:
        from app.services.user_service import get_user_by_username, _create_or_update_user_assignment

        # Check username (phone) uniqueness before creating
        existing_user = await get_user_by_username(db, collaborator.phone)
        if existing_user:
            raise DuplicateResourceError(_phone_taken_as_username_detail(collaborator.phone))

        temp_password = _generate_temp_password()
        hashed_password = get_password_hash(temp_password)

        # Email fallback for CTV without email
        email = collaborator.email or f"ctv.{collaborator.code.lower()}@noemail.tnpc.edu.vn"
        # R25 (anh em T8): tài khoản MỚI ⇒ cùng cổng kiểm trùng email không phân biệt hoa thường + câu 3.2 (409, không ghi gì).
        from app.services.user_service import assert_email_free

        await assert_email_free(db, email, exclude_user_id=None)

        new_user = models.User(
            username=collaborator.phone,
            email=email,
            full_name=collaborator.full_name,
            password_hash=hashed_password,
            role=UserRole.COLLABORATOR,
            status="active",
            unit_id=collaborator.unit_id,
            password_reset_required=True,
        )
        db.add(new_user)
        # R39 + R46 (owner 28-11): trùng email (câu 3.2) hoặc tên đăng nhập = SĐT (CÙNG câu với cổng kiểm trùng ở trên) ở chỉ mục duy
        # nhất (đường đua lọt cổng kiểm trùng) ⇒ 409, không 500.
        from app.services.user_service import account_conflict_as_duplicate

        with account_conflict_as_duplicate(username_detail=_phone_taken_as_username_detail(collaborator.phone)):
            await db.flush()

        # Link user to collaborator
        collaborator.user_id = new_user.id

        # Create UserUnitAssignment + sync Casbin roles
        await _create_or_update_user_assignment(
            db=db,
            user=new_user,
            new_role=UserRole.COLLABORATOR,
            new_unit_id=collaborator.unit_id,
            assigned_by_user_id=approved_by.id,
            enforcer=enforcer,
        )

        log.info(
            "Auto-created User account for CTV",
            collaborator_id=collaborator.id,
            user_id=new_user.id,
            username=collaborator.phone,
        )

    await db.flush()

    log.info(
        "Collaborator approved",
        collaborator_id=collaborator.id,
        approved_by=approved_by.id,
        account_created=temp_password is not None,
    )
    return collaborator, temp_password


async def suspend_collaborator(
    db: AsyncSession,
    collaborator: models.Collaborator,
) -> Tuple[models.Collaborator, None]:
    """Suspend an active collaborator."""
    if collaborator.status == "suspended":
        raise BusinessRuleViolation("CTV đã bị đình chỉ")

    collaborator.status = "suspended"
    collaborator.updated_at = datetime.now(timezone.utc)
    await db.flush()

    log.info("Collaborator suspended", collaborator_id=collaborator.id)
    return collaborator, None


async def reactivate_collaborator(
    db: AsyncSession,
    collaborator: models.Collaborator,
    reactivated_by: models.User,
) -> Tuple[models.Collaborator, None]:
    """Reactivate a suspended collaborator."""
    if collaborator.status != "suspended":
        raise BusinessRuleViolation("Chỉ CTV đang bị đình chỉ mới có thể kích hoạt lại")

    collaborator.status = "active"
    collaborator.updated_at = datetime.now(timezone.utc)
    await db.flush()

    log.info(
        "Collaborator reactivated",
        collaborator_id=collaborator.id,
        reactivated_by=reactivated_by.id,
    )
    return collaborator, None


async def get_collaborator_stats(
    db: AsyncSession,
    collaborator_id: int,
) -> dict:
    """Get stats for a collaborator."""
    lead_repo = LeadRepository(db)
    stats = await lead_repo.count_leads_by_referrer_and_validity(collaborator_id)

    # Count pending claims
    claim_repo = LeadClaimRepository(db)
    pending_count_result = await claim_repo.get_filtered(
        limit=0, collaborator_id=collaborator_id, status="pending"
    )
    stats["pending_claims"] = pending_count_result[0]

    # Commission summary
    from app.repositories.commission_repository import CommissionRecordRepository
    commission_repo = CommissionRecordRepository(db)
    commission_stats = await commission_repo.get_stats_by_collaborator(collaborator_id)
    stats["total_commission_earned"] = int(commission_stats["total_earned"])
    stats["total_commission_pending"] = int(commission_stats["total_pending"])
    stats["total_commission_paid"] = int(commission_stats["total_paid"])

    return stats


# ============================================================================
# LEAD CLAIM WORKFLOW
# ============================================================================


async def lock_qualified_collaborator_manager(db: AsyncSession, collaborator: models.Collaborator):
    """TẦNG CHỦ SỞ HỮU của "khoá rồi đọc lại vị từ B2" cho mọi đường CHỐT GÁN / GẮN theo người quản lý CTV — gói B lượt 6 (Codex
    rà lại lần 2, K1). Khoá ``FOR SHARE`` dòng người quản lý (``lock_user_role_share`` — như tạo / sửa CTV) rồi xét CHÍNH
    :func:`collaborator_manager_rejection` (đang hoạt động, đúng vai, CÙNG đơn vị CTV) trên hàng đọc DƯỚI khoá.

    Trả hàng ``(id, status, role, unit_id)`` đọc dưới khoá khi người ấy còn hợp lệ; ``None`` khi CTV độc lập, dòng không còn, hoặc
    trượt vị từ. Khoá giữ tới hết giao dịch của người gọi: đổi đơn vị / vai / khoá tài khoản người ấy (``FOR NO KEY UPDATE``) phải
    CHỜ tới commit ⇒ quyết định dựa trên hàng này còn đúng lúc commit. Người gọi KHÔNG được quyết bằng bản đọc không khoá trước đó.

    Thứ tự khoá: gọi SAU mọi khoá dòng lead của cùng giao dịch (chiều lead → người, như lô hồ sơ / giao lead). Nơi gọi:
    :func:`_claim_routing_officer_id` (CTV gửi lead), :func:`collaborator_managed_by_under_lock` (Cán bộ tạo / sửa lead gắn CTV —
    R70), ``lead_service.create_lead`` (Quản trị / Quản lý tạo lead giới thiệu, gán thẳng cho người quản lý CTV)."""
    manager_id = collaborator.managed_by_officer_id
    if manager_id is None:
        return None
    from app.repositories import document_bulk_repository as bulk_repo

    manager_row = await bulk_repo.lock_user_role_share(db, manager_id)
    reason = collaborator_manager_rejection(manager_row, collaborator.unit_id)
    if reason is not None:
        log.warning(
            "CTV manager no longer qualifies under lock (Q-B2), not routing by manager",
            collaborator_id=collaborator.id,
            officer_id=manager_id,
            reason=reason,
        )
        return None
    return manager_row


async def collaborator_managed_by_under_lock(db: AsyncSession, collaborator, user) -> bool:
    """:func:`collaborator_managed_by` cho đường GHI (gói B lượt 6, rà §6 của K1): Cán bộ dùng CTV mình quản lý làm người giới
    thiệu khi tạo / sửa lead (R70). Thực thể ``user`` nạp từ đầu yêu cầu không được dùng để quyết: chỉ khi ``managed_by_officer_id``
    là chính ``user`` mới khoá dòng ấy và đọc lại vị từ B2 qua :func:`lock_qualified_collaborator_manager` (MỘT nguồn). Khoá giữ
    tới commit. Không phải người quản lý ⇒ ``False``, không khoá dòng của ai."""
    if collaborator is None or user is None or collaborator.managed_by_officer_id is None:
        return False
    if collaborator.managed_by_officer_id != user.id:
        return False
    return await lock_qualified_collaborator_manager(db, collaborator) is not None


async def _claim_routing_officer_id(db: AsyncSession, collaborator: models.Collaborator) -> Optional[int]:
    """Người nhận lead mới do CTV gửi — gói B lượt 3, R66 (owner 30-11): ``managed_by_officer_id`` CHỈ khi người ấy còn qua
    :func:`collaborator_manager_rejection` (Q-B2: đang hoạt động, vai cán bộ, CÙNG đơn vị CTV); ngược lại ``None`` (lead chưa
    gán; R69 — ``submit_lead_claim`` đưa lead ấy vào chia tự động sau commit). Không cản việc chuyển / khoá / đổi vai cán bộ —
    chỉ không định tuyến theo người không còn hợp lệ.

    Đọc dòng người DƯỚI khoá ``FOR SHARE`` qua :func:`lock_qualified_collaborator_manager` (lượt 6: thân cũ của hàm này chuyển vào
    đó để đường tạo lead giới thiệu dùng chung, không chép). Gọi SAU khoá first-touch của lead (chiều lead → người)."""
    manager_row = await lock_qualified_collaborator_manager(db, collaborator)
    return manager_row.id if manager_row is not None else None


async def submit_lead_claim(
    db: AsyncSession,
    collaborator: models.Collaborator,
    claim_create: LeadClaimCreate,
) -> Tuple[Tuple[models.Lead, models.LeadClaim], Optional[callable]]:
    """
    CTV submits a lead through claim workflow.

    3-layer first-touch lock:
    1. Lead already has referrer → BLOCK
    2. Officer actively working lead (non-claimable status) → BLOCK
    3. Lead new/unprocessed → ALLOW (attach referrer)

    If no existing lead → create new one.
    """
    claim_data = claim_create.lead_data
    lead_repo = LeadRepository(db)
    claim_repo = LeadClaimRepository(db)

    # Pre-check: collaborator must be active
    if collaborator.status != "active":
        raise BusinessRuleViolation("Tài khoản CTV chưa được kích hoạt")

    # Block self-claim: CTV phone/email cannot match lead phone/email (M2 + B-4)
    if collaborator.phone == claim_data.phone:
        raise BusinessRuleViolation("Không thể giới thiệu lead có cùng số điện thoại với CTV")
    if claim_data.email and collaborator.email and claim_data.email.lower() == collaborator.email.lower():
        raise BusinessRuleViolation("Không thể giới thiệu lead có cùng email với CTV")

    # Gói B lượt 4 — R69 / lượt 5 — R72: lead MỚI không gán thẳng được cho người quản lý (CTV độc lập, hoặc người quản lý
    # không còn hợp lệ — R66) ⇒ chia tự động sau commit. Lead có sẵn (Layer 3) không đổi người được gán.
    needs_auto_assignment = False

    # First-touch lock with FOR UPDATE
    # A1: LeadClaim created INSIDE savepoint for atomicity
    async with db.begin_nested():
        existing = await lead_repo.check_first_touch_for_update(claim_data.phone)

        if existing:
            # Layer 1: Already has referrer → BLOCK
            if existing.referrer_id:
                raise BusinessRuleViolation("Lead đã được CTV khác giới thiệu")

            # Layer 2: Officer already working OR lead progressed → BLOCK
            if (
                existing.assigned_officer_id
                and existing.status not in CLAIMABLE_STATUSES
            ):
                raise BusinessRuleViolation(
                    "Lead đang được tư vấn, không thể claim"
                )

            # Layer 3: Lead new/unprocessed → ALLOW
            existing.referrer_id = collaborator.id
            existing.source = "referral"
            lead = existing
        else:
            # A2: Set initial consultation status (same pattern as create_lead)
            #
            # Giải quyết TRƯỚC ``db.add(lead)``: thứ tự cũ (add rồi mới query)
            # để autoflush INSERT lead vào transaction ngay tại câu SELECT này,
            # nên lối lỗi phải trông cậy vào savepoint dọn hộ. Query trước thì
            # không có gì để dọn.
            #
            # Thiếu cấu hình ⇒ 503 từ helper. Nhánh cũ ``lead.status = "new"``
            # ghi CTV-lead với ``consultation_status_id=NULL`` +
            # ``pipeline_stage_id=NULL`` rồi vẫn trả 201 — lead của cộng tác
            # viên biến mất khỏi phễu trong khi CTV tưởng đã gửi thành công.
            initial_status = await StatusHelper.get_initial_status(db)

            # Gói B lượt 3 — R66 (owner 30-11, Codex rà lại K5 chặn 2): người quản lý được kiểm LẠI khi lead vào, bằng CHÍNH vị
            # từ B2. Lead luôn ở ĐƠN VỊ CỦA CTV; người quản lý còn hợp lệ ⇒ gán thẳng (cùng đơn vị nhờ vị từ), không ⇒ CHƯA gán
            # (``pending`` — đúng nhánh "độc lập" sẵn có, như lead thường chờ chia). Bản cũ chỉ kiểm ``active`` rồi đặt lead vào
            # ``officer.unit_id`` ⇒ cán bộ đã chuyển sang đơn vị B kéo lead của CTV đơn vị A sang B.
            routed_officer_id = await _claim_routing_officer_id(db, collaborator)
            # Gói B lượt 4 — R69 (owner 30-11): CTV CÓ người quản lý nhưng người ấy không còn qua vị từ B2 ⇒ lead (ở đơn vị CTV,
            # ``pending``) đi qua CHÍNH cơ chế chia tự động của lead tạo thường (``process_automatic_lead_assignment_task``, gọi
            # SAU commit — xem ``_post_commit`` dưới).
            # Gói B lượt 5 — R72 (owner 30-11): CTV ĐỘC LẬP (không có người quản lý) đi CÙNG đường ấy. Một điều kiện duy nhất:
            # lead MỚI không gán thẳng được cho ai (``routed_officer_id is None`` — độc lập, hoặc người quản lý trượt vị từ B2)
            # ⇒ chia tự động trong đơn vị CTV (``lead.unit_id``) sau commit.
            needs_auto_assignment = routed_officer_id is None

            # Create new lead
            lead = models.Lead(
                full_name=claim_data.full_name,
                phone=claim_data.phone,
                email=claim_data.email,
                source="referral",
                referrer_id=collaborator.id,
                validity_status="raw",
                created_via="claim",
                unit_id=collaborator.unit_id,
                assigned_officer_id=routed_officer_id,
                assigned_at=(
                    datetime.now(timezone.utc) if routed_officer_id is not None else None
                ),
                assignment_status=(
                    AssignmentStatus.ASSIGNED if routed_officer_id is not None else AssignmentStatus.PENDING
                ),
            )
            db.add(lead)

            await StatusHelper.sync_lead_status(lead, initial_status)

            await db.flush()

            # Grant implied Zalo consent — CTV-submitted lead also cung cấp
            # phone voluntarily (qua collaborator claim form). Same rationale
            # as lead_service.create_lead. Non-blocking.
            #
            # actor_id: granted_by là FK tới user.id. Collaborator.id không
            # cùng namespace (PK riêng của bảng collaborator), dùng trực tiếp
            # sẽ violate FK. Collaborator.user_id là link nullable tới user,
            # None cũng OK vì granted_by nullable.
            try:
                from app.services import notification_consent_service
                await notification_consent_service.grant_implied_zalo_consent(
                    db, lead, actor_id=collaborator.user_id,
                )
            except Exception as e:
                log.warning(
                    "Implied consent grant failed (CTV claim path)",
                    lead_id=lead.id, error=str(e),
                )

        # Create LeadClaim record (inside savepoint for atomicity)
        claim_data_dict = claim_data.model_dump()
        try:
            claim = models.LeadClaim(
                collaborator_id=collaborator.id,
                lead_id=lead.id,
                status="pending",
                claim_data=claim_data_dict,
            )
            db.add(claim)
            await db.flush()
        except IntegrityError:
            raise DuplicateResourceError(
                "CTV đã claim lead này trước đó. Mỗi CTV chỉ được claim 1 lead 1 lần."
            )

    log.info(
        "Lead claim submitted",
        collaborator_id=collaborator.id,
        lead_id=lead.id,
        claim_id=claim.id,
    )

    if not needs_auto_assignment:
        return (lead, claim), None

    lead_id_for_callback = lead.id

    async def _post_commit():
        """Router gọi SAU ``db.commit()`` (cùng khuôn ``lead_service.create_lead``): đưa lead vào tác vụ chia tự động. Gửi tác vụ
        hỏng ⇒ chỉ ghi log, lead nằm lại ``pending`` ở đơn vị CTV (như đường thường). Tác vụ chạy mà không có cán bộ sẵn sàng /
        mọi người đầy tải ⇒ tác vụ tự đặt ``failed`` + báo "chia lead thất bại" (đầy tải thì thử lại) — y như lead tạo thường."""
        try:
            from app.celery_utils import process_automatic_lead_assignment_task

            process_automatic_lead_assignment_task.delay(lead_id_for_callback)
            log.info("Auto-assignment task dispatched for CTV lead (no qualifying manager)", lead_id=lead_id_for_callback)
        except Exception as e:
            log.error(
                "Failed to dispatch Celery auto-assignment task for CTV lead",
                lead_id=lead_id_for_callback,
                error=str(e),
                exc_info=True,
            )

    return (lead, claim), _post_commit


async def review_lead_claim(
    db: AsyncSession,
    claim: models.LeadClaim,
    review_data: LeadClaimReview,
    reviewer: models.User,
) -> Tuple[models.LeadClaim, Optional[callable]]:
    """
    Review a lead claim (approve or reject).

    Approve: lead.validity_status = "valid"
    Reject: lead.referrer_id = NULL, validity_status stays "raw"
    """
    claim_repo = LeadClaimRepository(db)

    # Lock claim for update
    locked_claim = await claim_repo.get_by_id_for_update(claim.id)
    if not locked_claim:
        raise ResourceNotFoundError("Claim not found")

    if locked_claim.status != "pending":
        raise BusinessRuleViolation(
            f"Claim đã được xử lý (trạng thái: {locked_claim.status})"
        )

    # Get the lead
    lead = await db.get(models.Lead, locked_claim.lead_id)
    if not lead:
        raise ResourceNotFoundError("Lead not found")

    locked_claim.reviewed_by_id = reviewer.id
    locked_claim.reviewed_at = datetime.now(timezone.utc)

    if review_data.status == "approved":
        locked_claim.status = "approved"
        lead.validity_status = "valid"
        log.info(
            "Claim approved",
            claim_id=locked_claim.id,
            lead_id=lead.id,
            reviewer_id=reviewer.id,
        )
    else:
        locked_claim.status = "rejected"
        locked_claim.rejection_reason = review_data.rejection_reason

        # Remove CTV attribution
        lead.referrer_id = None
        # Keep validity_status as "raw" — admin sets "invalid" separately if needed

        # If lead was created via claim, change source to "other"
        if lead.created_via == "claim":
            lead.source = "other"

        log.info(
            "Claim rejected",
            claim_id=locked_claim.id,
            lead_id=lead.id,
            reviewer_id=reviewer.id,
            reason=review_data.rejection_reason,
        )

    await db.flush()
    return locked_claim, None


# ============================================================================
# LEAD VALIDITY
# ============================================================================


async def update_lead_validity(
    db: AsyncSession,
    lead: models.Lead,
    data: LeadValidityUpdate,
) -> Tuple[models.Lead, None]:
    """Update lead validity status (admin/manager only)."""
    lead.validity_status = data.validity_status
    lead.updated_at = datetime.now(timezone.utc)
    await db.flush()

    log.info(
        "Lead validity updated",
        lead_id=lead.id,
        validity_status=data.validity_status,
    )
    return lead, None


# ============================================================================
# CTV SELF-REGISTRATION (Phase 2)
# ============================================================================


async def register_ctv(
    db: AsyncSession,
    data: CTVSelfRegistration,
) -> Tuple[models.Collaborator, Optional[callable]]:
    """
    Public CTV self-registration.

    Creates a new collaborator with status='pending'.
    EC-8: Phone + email uniqueness check (soft-delete aware).
    H1: returns the post-commit callback that tells the approvers (``ctv_proposed``, source ``self_registration``) —
    the router MUST run it after ``db.commit()``.
    """
    repo = CollaboratorRepository(db)

    # Phone uniqueness (soft-delete aware — repo already filters deleted_at IS NULL)
    is_phone_unique = await repo.check_phone_unique(data.phone)
    if not is_phone_unique:
        raise DuplicateResourceError(
            "Số điện thoại đã được đăng ký. Vui lòng kiểm tra lại hoặc liên hệ hỗ trợ."
        )

    # Email uniqueness if provided
    if data.email:
        existing_by_email = await repo.get_by_email(data.email)
        if existing_by_email:
            raise DuplicateResourceError(
                "Email đã được đăng ký. Vui lòng sử dụng email khác."
            )

    # Validate unit_id exists
    from app.models.organization import OrganizationUnit
    unit = await db.get(OrganizationUnit, data.unit_id)
    if not unit:
        raise ResourceNotFoundError("Đơn vị không tồn tại")

    # Generate code with retry
    year = datetime.now(timezone.utc).year
    max_retries = 3
    collaborator = None

    for attempt in range(max_retries):
        try:
            async with db.begin_nested():
                code = await repo.generate_next_code(year)

                collaborator = models.Collaborator(
                    code=code,
                    full_name=data.full_name,
                    phone=data.phone,
                    email=data.email,
                    unit_id=data.unit_id,
                    id_card_number=data.id_card_number,
                    address=data.address,
                    notes=data.notes,
                    status="pending",
                )
                db.add(collaborator)
                await db.flush()
            break
        except IntegrityError:
            if attempt == max_retries - 1:
                raise DuplicateResourceError("Không thể tạo mã CTV, vui lòng thử lại")
            continue

    log.info(
        "CTV self-registered",
        collaborator_id=collaborator.id,
        code=collaborator.code,
        phone_masked=data.phone[:4] + "***" + data.phone[-3:] if len(data.phone) >= 7 else "***",
    )

    return collaborator, _queue_ctv_proposed(db, collaborator, None)


async def get_ctv_registration_status(
    db: AsyncSession,
    phone: str,
) -> dict:
    """
    Check CTV registration status by phone.
    P6: Only returns status + message (no registered_at).
    """
    repo = CollaboratorRepository(db)
    collab = await repo.get_by_phone(phone)

    if not collab:
        return {
            "status": "not_found",
            "message": "Không tìm thấy đăng ký với số điện thoại này.",
        }

    status_messages = {
        "pending": "Đăng ký đang chờ xét duyệt.",
        "active": "Tài khoản CTV đã được kích hoạt.",
        "suspended": "Tài khoản CTV đã bị đình chỉ. Vui lòng liên hệ hỗ trợ.",
        "inactive": "Tài khoản CTV không còn hoạt động.",
    }

    return {
        "status": collab.status,
        "message": status_messages.get(collab.status, "Trạng thái không xác định."),
    }


# ============================================================================
# PHONE CHECK
# ============================================================================


async def check_phone_available(
    db: AsyncSession,
    phone: str,
) -> dict:
    """
    Check if a phone number is available for CTV to claim.

    Returns:
        {"available": bool, "message": str | None}
    """
    lead_repo = LeadRepository(db)

    existing = await lead_repo.get_by_phone(phone)
    if not existing:
        return {"available": True, "message": None}

    # Lead exists — check if claimable
    if existing.referrer_id:
        return {"available": False, "message": "Số điện thoại đã được CTV khác giới thiệu"}

    if existing.assigned_officer_id and existing.status not in CLAIMABLE_STATUSES:
        return {"available": False, "message": "Lead đang được tư vấn"}

    # Lead exists but is claimable
    return {"available": True, "message": "Lead đã tồn tại, sẽ được gán CTV khi claim"}
