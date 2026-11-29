# app/models/user.py
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import TSVECTOR

from app.utils.email_case import sql_fold_email_case

from .base import Base


class User(Base):
    __tablename__ = "user"

    # DB backstop for the officer lead-assignment weight range (1–100).
    # FastAPI/Pydantic validate at the request layer; this constraint is
    # the last line of defense against an out-of-range write.
    __table_args__ = (
        CheckConstraint(
            "assignment_weight BETWEEN 1 AND 100",
            name="ck_user_assignment_weight_range",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), index=True, unique=True, nullable=False)
    email = Column(String(120), index=True, unique=True, nullable=False)
    password_hash = Column(String(256), nullable=False)
    full_name = Column(String(120), nullable=True)
    avatar_url = Column(String(256), nullable=True)
    phone_number = Column(String(20), nullable=True)
    address = Column(String(256), nullable=True)
    company = Column(String(120), nullable=True)

    # ===== CACHE FIELDS (for performance) =====
    # These are denormalized from UserUnitAssignment for fast access
    role = Column(String(50), nullable=False, default="user")
    unit_id = Column(Integer, ForeignKey("organization_unit.id"), nullable=True, index=True)  # ✅ FIX: Added index

    # NEW: Pointer to current assignment (source of truth)
    # ✅ FIX: use_alter=True to resolve circular dependency with user_unit_assignment
    # This defers FK creation to ALTER TABLE (after both tables exist)
    # ✅ TEST FIX: Explicit constraint name required for proper DROP in tests
    current_assignment_id = Column(
        Integer,
        ForeignKey(
            "user_unit_assignment.id",
            name="fk_user_current_assignment",  # ✅ Explicit name for test compatibility
            ondelete="SET NULL",
            use_alter=True  # ✅ Defer constraint creation to break circular dependency
        ),
        nullable=True,
        index=True,
        comment="FK to current active UserUnitAssignment (cache sync point)"
    )

    status = Column(String(50), nullable=False, server_default="active")
    active_jti = Column(String(36), nullable=True, index=True)
    
    # ===== SECURITY FIX (C2) =====
    # When True, user must change password before accessing the system
    # Set to True when user clicks "Not Me" on suspicious login
    password_reset_required = Column(
        Boolean,
        nullable=False,
        server_default="false",
        default=False,
        comment="Forces password change on next login when True"
    )

    # ===== MFA (Multi-Factor Authentication) =====
    mfa_enabled = Column(
        Boolean,
        nullable=False,
        server_default="false",
        default=False,
        comment="Whether TOTP MFA is enabled for this user"
    )
    totp_secret_encrypted = Column(
        String(256),
        nullable=True,
        comment="Fernet-encrypted TOTP secret (base32)"
    )
    backup_codes_hashed = Column(
        Text,
        nullable=True,
        comment="JSON array of bcrypt-hashed backup codes"
    )

    # Lead assignment fields
    skills = Column(JSON, nullable=True)
    max_capacity = Column(Integer, default=100)
    # Member-weighted auto-assignment (opt-in via ENABLE_MEMBER_WEIGHTED_ASSIGNMENT).
    # eff_util = workload / (capacity * assignment_weight): a higher weight makes an
    # officer look "emptier" so they receive proportionally more leads. The safety
    # gate (real_util >= SAFETY_THRESHOLD) is never bent by weight. Range 1–100,
    # default 1 (weight 1 ⇒ eff_util == real_util ⇒ no behavior change).
    assignment_weight = Column(
        Integer,
        nullable=False,
        server_default="1",
        default=1,
        comment="Officer lead-assignment weight (1-100). Higher = more leads.",
    )
    availability_status = Column(String(50), default="available")
    total_lead_score = Column(Integer, default=0, nullable=False)
    last_assigned_at = Column(DateTime(timezone=True), nullable=True)

    # ===== SEARCH OPTIMIZATION (Security Fix: Search DoS) =====
    # Full-text search vector for fast searching without leading wildcard
    # This column is populated by database trigger (see migration p1q2r3s4t5u6)
    # Performance: 2ms (index scan) vs 500ms (full table scan with ILIKE '%term%')
    search_vector = Column(
        TSVECTOR,
        nullable=True,
        comment="Full-text search vector for username, email, full_name"
    )

    # ===== RELATIONSHIPS =====

    # Organization
    unit = relationship("OrganizationUnit", back_populates="users")

    # NEW: Assignment history (source of truth)
    unit_assignments = relationship(
        "UserUnitAssignment",
        back_populates="user",
        foreign_keys="UserUnitAssignment.user_id",
        cascade="all, delete-orphan"
    )

    # NEW: Current assignment (convenience)
    current_assignment = relationship(
        "UserUnitAssignment",
        foreign_keys=[current_assignment_id],
        post_update=True  # Prevent circular FK issues
    )

    # Lead management
    leads_assigned = relationship(
        "Lead",
        back_populates="assigned_officer",
        foreign_keys="Lead.assigned_officer_id",
    )
    consultations_handled = relationship(
        "Consultation", back_populates="officer", foreign_keys="Consultation.officer_id"
    )
    assignment_logs_involved = relationship(
        "AssignmentLog",
        back_populates="officer",
        foreign_keys="AssignmentLog.officer_id",
    )

    # Session management
    sessions = relationship(
        "UserSession", back_populates="user", cascade="all, delete-orphan"
    )

    # ✅ TASK 6.1: Added back_populates relationships (explicit bidirectional)
    # These were previously auto-created by backref in child models

    # Notifications
    notifications = relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan"
    )

    # Notification preferences (one-to-one)
    notification_preference = relationship(
        "NotificationPreference",
        back_populates="user",
        uselist=False,  # One-to-one relationship
        cascade="all, delete-orphan"  # ✅ FIX: Delete preference when user is deleted
    )

    # Activity logs (as actor)
    activities_performed = relationship(
        "UserActivityLog",
        back_populates="actor",
        foreign_keys="UserActivityLog.actor_id"
    )

    # Activity logs (as target)
    activities_received = relationship(
        "UserActivityLog",
        back_populates="target_user",
        foreign_keys="UserActivityLog.target_user_id"
    )

    # Academic info audit trails
    created_academic_infos = relationship(
        "OfferingAcademicInfo",
        back_populates="created_by",
        foreign_keys="OfferingAcademicInfo.created_by_user_id"
    )
    updated_academic_infos = relationship(
        "OfferingAcademicInfo",
        back_populates="updated_by",
        foreign_keys="OfferingAcademicInfo.updated_by_user_id"
    )

    # Login history for security audit
    login_history = relationship(
        "LoginHistory",
        back_populates="user",
        cascade="all, delete-orphan",
        order_by="desc(LoginHistory.login_at)"
    )

    # Trusted devices for login security
    trusted_devices = relationship(
        "TrustedDevice",
        back_populates="user",
        cascade="all, delete-orphan",
        order_by="desc(TrustedDevice.last_used_at)"
    )

    def __repr__(self) -> str:
        return f"<User {self.username}>"

    # LƯU Ý QUAN TRỌNG:
    # Các phương thức set_password, check_password, get_reset_password_token
    # đã được gỡ bỏ khỏi model.
    # Logic này sẽ được chuyển đến lớp Services (ví dụ: user_service)
    # để tuân thủ nguyên tắc Single Responsibility: Model chỉ định nghĩa dữ liệu.


#: R39 (owner 28-11, Codex rà lại lần 2 Y1): chỉ mục DUY NHẤT trên email đã gập hoa thường ASCII — ``translate(email, 'A…Z',
#: 'a…z')``, CÙNG biểu thức với câu kiểm trùng (``app.utils.email_case.sql_fold_email_case``). Khoá tư vấn R31 chỉ tuần tự hoá các
#: đường ĐI QUA cổng kiểm trùng; chỉ mục này là chốt CSDL cho mọi đường còn lại (script, SQL tay, đường chưa biết). ``email`` là
#: ``NOT NULL`` ⇒ không cần vế ``WHERE email IS NOT NULL``. Migration ``emailfold20261128`` chép NGUYÊN câu tạo; vi phạm ⇒ người ghi
#: đổi thành 409 ``DUPLICATE_RESOURCE`` (``user_service.account_conflict_as_duplicate``).
USER_EMAIL_FOLD_UNIQUE_INDEX = "uq_user_email_ascii_fold"
#: Chỉ mục duy nhất trên giá trị THÔ (``index=True, unique=True`` của cột ``email`` — tên SQLAlchemy tự đặt).
USER_EMAIL_RAW_UNIQUE_INDEX = "ix_user_email"
#: R46 (owner 28-11): chỉ mục duy nhất trên ``username`` (``index=True, unique=True`` của cột ``username`` — tên SQLAlchemy tự đặt,
#: migration đầu ``ec2713f8825b`` tạo cùng tên). Đua tên đăng nhập lọt cổng kiểm trùng ⇒ ``23505`` trên chỉ mục này ⇒ người ghi đổi thành
#: 409 ``DUPLICATE_RESOURCE`` (``user_service.account_conflict_as_duplicate``). Test khoá tên bằng chỉ mục THẬT của model.
USER_USERNAME_UNIQUE_INDEX = "ix_user_username"

Index(USER_EMAIL_FOLD_UNIQUE_INDEX, sql_fold_email_case(User.__table__.c.email), unique=True)
