# app/models/__init__.py
# flake8: noqa: F401

# Import Base (quan trọng cho Alembic/SQLAlchemy)
from .base import Base

# Config models
from .config import (
    ConfigDegreeLevel,
    ConfigDocumentType,
    ConfigOfferingType,
    # ConfigSubjectGroup removed — table dropped, model removed from Base metadata
    ConfigSystemCategory,
    HolidayCalendar,  # A1: KPI Planning
    KpiConfig,
    KpiMonthlySnapshot,
    KpiPlan,  # A1: KPI Planning
    KpiPlanMonth,  # A1: KPI Planning
    KpiTarget,
    LeadScoringConfig,
    OfficerAssignmentConfig,
    SkillRequirementRule,
)

# Collaborator (CTV) models
from .collaborator import Collaborator, LeadClaim

# Commission models
from .commission import CommissionPolicy, CommissionRecord

# Lead management models
from .lead import AssignmentDecisionLog, AssignmentLog, Consultation, CRMInteraction, Lead
from .lead_history import LeadStatusHistory
from .lead_phone import LeadPhoneIdentity
from .lead_reopen_request import LeadReopenRequest

# Admission models (NEW: Replacement for Application)
from .admission import AdmissionProfile, AdmissionConfirmationToken
# phase1_10 (#184 Wave 2 PR-2A) — status transition audit trail.
from .admission_profile_status_history import AdmissionProfileStatusHistory
# phase3_01 (#184 Wave 3 PR-3A) — multi-NV choice + per-choice score.
from .admission_profile_choice import (
    AdmissionProfileChoice,
    ProfileChoiceScore,
    CHOICE_DECISIONS,
)
# phase1_07b table promoted to ORM model in Phase 3 PR-3D-B BE-2 for admin queue.
from .admission_backfill_exception import AdmissionBackfillException
from .admission_survey_feedback import AdmissionSurveyFeedback
from .student import Student, StudentDocument
# Official "Giấy báo nhập học" issuance record (phát từ `submitted` trở đi).
from .enrollment_letter import EnrollmentLetter
# Kho mẫu + bộ văn bản Hội đồng tuyển sinh (giai đoạn 1 "Lần xét tuyển").
from .council_document import (
    CouncilDecision,
    CouncilDecisionHold,
    CouncilDecisionRow,
    CouncilDecisionScan,
    CouncilDecisionSubmission,
    CouncilDocumentDownloadLog,
    CouncilDocumentEvent,
    CouncilDocumentSet,
    CouncilDocumentSetDeletion,
    CouncilDocumentSetFile,
    CouncilDocumentSetRow,
    CouncilDocumentTemplate,
)
# K-2 (owner 11-11): trigger khoá cấu hình đã được Quyết định dùng — bản cho create_all() (bản thật: migration
# hdts20261111). Import để listener after_create được gắn.
from . import council_config_lock_ddl  # noqa: E402,F401
# GĐ2-A: bảng chỉ tiêu năm / nhóm ngành + trigger chặn sửa khi bảng đã khoá (bản cho create_all(); bản thật: migration
# gd2a20261118).
from .admission_quota_table import (  # noqa: E402
    AdmissionQuotaGroup,
    AdmissionQuotaGroupMember,
    AdmissionQuotaTable,
)
from . import admission_quota_ddl  # noqa: E402,F401
# GĐ2-B: lần xét nháp, điểm sàn, lượt chạy kiểm hồ sơ, dòng kết quả + trigger bất biến (bản cho create_all(); bản thật:
# migration gd2b20261121).
from .admission_review import (  # noqa: E402
    AdmissionReviewFloor,
    AdmissionReviewRow,
    AdmissionReviewRun,
    AdmissionReviewSession,
)
from . import admission_review_ddl  # noqa: E402,F401
# GĐ2-C C1: quyền "Thư ký Hội đồng" gán theo từng người + trigger "chỉ thu hồi, không xoá" (bản cho create_all(); bản thật:
# migration gd2c20261122).
from .admission_review_secretary import AdmissionReviewSecretaryGrant  # noqa: E402
from . import admission_review_secretary_ddl  # noqa: E402,F401
# GĐ2-C C2: lựa chọn của Ban thư ký (chỉ thêm, chỉ khi lần xét nháp) + trigger (bản cho create_all(); bản thật: migration
# gd2cs20261122). Đăng ký SAU admission_review_ddl: hàm trigger gọi admission_review_assert_session_draft của GĐ2-B.
from .admission_review_selection import AdmissionReviewSelection  # noqa: E402
from . import admission_review_selection_ddl  # noqa: E402,F401
# S1 "lần xét theo danh sách": danh sách hồ sơ của lần xét + trigger (bản cho create_all(); bản thật: migration s1list20261223).
# Đăng ký SAU admission_review_ddl: hàm trigger gọi admission_review_assert_session_draft của GĐ2-B.
from .admission_review_member import AdmissionReviewSessionMember  # noqa: E402
from . import admission_review_member_ddl  # noqa: E402,F401
# S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá": số trên giấy + trigger khoá / mở khoá (bản cho create_all(); bản thật: migration
# s2lock20261229). Đăng ký SAU bốn tệp DDL trên (bảng chỉ tiêu, lần xét, lựa chọn, danh sách): nó THAY chữ hai hàm của lựa chọn và
# danh sách, và gọi admission_review_assert_session_draft của GĐ2-B.
from .admission_review_session_cap import AdmissionReviewSessionCap  # noqa: E402
from . import admission_review_lock_ddl  # noqa: E402,F401
# KPI: sổ "lúc ấy ai phụ trách em" do trigger trên lead ghi, hàng điều khiển và các khoảng ngừng ghi (bản cho create_all(); bản
# thật: migration kpihist20261227).
from .kpi_history import KpiHistoryControl, KpiHistoryGap, LeadOfficerHistory  # noqa: E402
from . import kpi_history_ddl  # noqa: E402,F401

# Admission Config Domain (Phase 1: Relational admission system)
from .admission_config import (
    Subject,
    SubjectGroup,
    SubjectGroupSubject,
    AdmissionMethod,
    AdmissionCriteria,
    CriteriaSubjectGroup,
    OfferingAdmissionConfig,
    DocumentGroup,
    DocumentGroupItem,
    ProfileSubjectScore,
    ProfileDocument,
    DocumentAuditLog,  # Audit trail for document operations
    DocumentBulkBatch,  # GĐ1b
    DocumentBulkBatchItem,  # GĐ1b
    DocumentCrossReviewGrant,  # GĐ1b
    DocumentDownloadLog,  # GĐ1b
    DocumentEvidenceFile,  # GĐ1b
    AdmissionPath,  # Phase 1: Admission Configuration Console
    PathSubjectGroupConfig,  # Phase 2 v8.2 PR-2D
    PathSubjectGroupItem,  # Phase 2 v8.2 PR-2D
)

# Notification models
from .notification import Notification, NotificationAction, NotificationRule, NotificationTemplate
from .notification_preference import NotificationPreference
from .notification_delivery import NotificationDelivery
from .notification_consent import NotificationConsent
from .notification_consent_history import NotificationConsentHistory
from .notification_outbox import NotificationOutbox
from .notification_quota import NotificationQuota

# phase1_13 (#184 Wave 1 PR-1D) — runtime config key/value store.
# Closes B4 P0 blocker. Admin-only mutation via SystemConfigService.
from .system_config import SystemConfig
from .zalo_token_store import ZaloTokenStore
from .staff_zalo_bot_link import StaffZaloBotLink

# Organization models (includes temporal models)
# OLD: from .organization import Major  # REMOVED after 3-tier migration
from .organization import OfferingDistributionConfig, OrganizationUnit

# Organization (NEW 3-tier)
from .major_program import MajorProgram  # Level 1
from .program_offering import ProgramOffering  # Level 2
from .offering_academic_info import OfferingAcademicInfo  # Level 3
from .offering_admission_round import OfferingAdmissionRound  # Phase 2 v8.2 PR-2A v2 — year-level
from .offering_semester_tuition import OfferingSemesterTuition  # PR 1 (ADR-002)

# Tuition Discount Policy
from .tuition_discount_policy import TuitionDiscountPolicy, DiscountTypeEnum

# OLD: Legacy models (REMOVED after migration k6l7m8n9o0p1)
# from .major_academic_info import MajorAcademicInfo  # Table dropped, references Major model

# Pipeline models
from .pipeline import AllowedTransition, ConsultationStatus, OutcomeTypeEnum, PipelineStage

# User models (includes temporal models)
from .user import User
from .user_unit_assignment import UserUnitAssignment  # NEW: Assignment history
from .user_activity import UserActivityLog
from .user_session import UserSession
from .login_history import LoginHistory  # Security: Login audit trail
from .trusted_device import TrustedDevice  # Security: Trusted devices for login
from .entity_audit_log import EntityAuditLog  # Generic audit trail for any entity

# Administrative Geography (Temporal Versioning)
from .administrative_node import AdministrativeNode, AdministrativeLevel

# Q9 #07 PR1 — Priority bonus configs + VN locality dictionaries (phase1_08b)
from .priority_config import PriorityAreaConfig, PriorityObjectConfig
from .vn_locality import VnCommuneAreaMap
# Q9 #07 PR5 v1.3 (phase1_09) — VN school 3-table family + SCD
# Replaces VnHighSchool (PR1 single-table placeholder, dropped phase1_09)
from .vn_school import VnSchool, VnSchoolNameHistory, VnSchoolKvAssignment
# GĐ2 L3 (owner 22-11) — bảng ghép tên trường THCS gõ tay → trường trong danh mục.
from .thcs_school_name_mapping import ThcsSchoolNameMapping
# Q9 #07 Phase E Foundation (q9_07_e0a) — priority bonus intervention audit log.
from .priority_audit import PriorityAuditLog

# Finance Module (Phase 0+1: Foundation)
from .finance import (
    # Enums
    FeeTypeEnum,
    FeeStatusEnum,
    InvoiceStatusEnum,
    PaymentIntentStatusEnum,
    GatewayStatusEnum,
    PaymentStatusEnum,
    TransactionTypeEnum,
    RefundStatusEnum,
    RefundSourceEnum,
    OverpaymentStatusEnum,
    ResolutionTypeEnum,
    # Models
    InstallmentPlan,
    PaymentMethod,
    AccountingPeriod,
    Fee,
    FeeAppliedDiscount,
    Invoice,
    PaymentIntent,
    Payment,
    PaymentTransaction,
    RefundRequest,
    OverpaymentRecord,
)

# SMS Marketing Module (Phase 1: schema) — 12 model. SMS_MARKETING_MODULE_DESIGN.md §4.
from .sms import (
    SmsContactGroup,
    SmsContact,
    SmsContactGroupMember,
    SmsContactImportBatch,
    SmsPrefixCarrierRule,
    SmsCampaign,
    SmsCampaignGroup,
    SmsCampaignRecipient,
    SmsCampaignExportBatch,
    SmsClickEvent,
    SmsOptOut,
    SmsMarketingConsentEvent,
    # Phase 2 (§16) — deep engagement / đo quan tâm ngành
    SmsLandingSession,
    SmsProgramView,
    SmsContactProgramInterest,
    SmsConsultLink,
)

# Import tất cả các model để chúng được đăng ký với Base
# và để chúng có thể được truy cập qua package 'models' (vd: models.User)

__all__ = [
    "Base",
    # Config
    "ConfigDegreeLevel",
    "ConfigDocumentType",
    "ConfigOfferingType",
    # "ConfigSubjectGroup",  # REMOVED — table dropped, see config.py
    "ConfigSystemCategory",
    "HolidayCalendar",  # A1: KPI Planning
    "KpiConfig",
    "KpiMonthlySnapshot",
    "KpiPlan",  # A1: KPI Planning
    "KpiPlanMonth",  # A1: KPI Planning
    "KpiTarget",
    "LeadScoringConfig",
    "OfficerAssignmentConfig",
    "SkillRequirementRule",
    # Collaborator (CTV)
    "Collaborator",
    "LeadClaim",
    # Commission
    "CommissionPolicy",
    "CommissionRecord",
    # Lead
    "AssignmentDecisionLog",  # A1: KPI Planning instrumentation
    "AssignmentLog",
    "Consultation",
    "CRMInteraction",
    "Lead",
    "LeadPhoneIdentity",
    "LeadReopenRequest",
    "LeadStatusHistory",
    # Admission (NEW)
    "AdmissionProfile",
    "AdmissionConfirmationToken",
    "AdmissionSurveyFeedback",
    "Student",
    "StudentDocument",
    "EnrollmentLetter",
    "CouncilDocumentTemplate",
    "CouncilDocumentSet",
    "CouncilDocumentSetFile",
    "CouncilDocumentSetDeletion",
    "CouncilDocumentDownloadLog",
    "CouncilDocumentSetRow",
    "CouncilDecision",
    "CouncilDecisionRow",
    "CouncilDecisionScan",
    "CouncilDecisionSubmission",
    "CouncilDecisionHold",
    "CouncilDocumentEvent",
    "AdmissionQuotaTable",
    "AdmissionQuotaGroup",
    "AdmissionQuotaGroupMember",
    "AdmissionReviewSession",
    "AdmissionReviewFloor",
    "AdmissionReviewRun",
    "AdmissionReviewRow",
    "AdmissionReviewSecretaryGrant",  # GĐ2-C C1
    "AdmissionReviewSelection",  # GĐ2-C C2
    "AdmissionReviewSessionMember",  # S1 — danh sách của lần xét
    "AdmissionReviewSessionCap",  # S2 — số trên giấy của lần xét
    # KPI: sổ người phụ trách
    "KpiHistoryControl",
    "KpiHistoryGap",
    "LeadOfficerHistory",
    "ProfileSubjectScore",
    "ProfileDocument",
    "DocumentAuditLog",  # Audit trail for document operations
    "DocumentBulkBatch",
    "DocumentBulkBatchItem",
    "DocumentCrossReviewGrant",
    "DocumentDownloadLog",
    "DocumentEvidenceFile",
    "AdmissionPath",  # Phase 1: Admission Configuration Console
    # Notification
    "Notification",
    "NotificationAction",
    "NotificationRule",
    "NotificationTemplate",
    "NotificationPreference",
    "NotificationDelivery",
    "NotificationConsent",
    "NotificationConsentHistory",
    "NotificationOutbox",
    "NotificationQuota",
    "ZaloTokenStore",
    "StaffZaloBotLink",
    # Organization (Legacy)
    # "Major",  # REMOVED after 3-tier migration k6l7m8n9o0p1
    # "MajorAcademicInfo",  # REMOVED after 3-tier migration k6l7m8n9o0p1
    "OrganizationUnit",
    "OfferingDistributionConfig",
    # Organization (NEW 3-tier)
    "MajorProgram",
    "ProgramOffering",
    "OfferingAcademicInfo",
    "OfferingAdmissionRound",
    "OfferingSemesterTuition",
    # Tuition Discount Policy
    "TuitionDiscountPolicy",
    "DiscountTypeEnum",
    # Pipeline
    "AllowedTransition",
    "ConsultationStatus",
    "OutcomeTypeEnum",
    "PipelineStage",
    # User
    "User",
    "UserUnitAssignment",
    "UserActivityLog",
    "UserSession",
    "LoginHistory",
    "TrustedDevice",
    "EntityAuditLog",
    # Administrative Geography
    "AdministrativeNode",
    "AdministrativeLevel",
    # Q9 #07 PR1 — Priority bonus configs + VN locality dictionaries
    "PriorityAreaConfig",
    "PriorityObjectConfig",
    "VnCommuneAreaMap",
    # VnHighSchool removed in phase1_09 — see VnSchool family below
    "VnSchool",
    "VnSchoolNameHistory",
    "VnSchoolKvAssignment",
    "ThcsSchoolNameMapping",
    # Q9 #07 Phase E Foundation
    "PriorityAuditLog",
    # Finance Module (Phase 0+1: Foundation)
    # Enums
    "FeeTypeEnum",
    "FeeStatusEnum",
    "InvoiceStatusEnum",
    "PaymentIntentStatusEnum",
    "GatewayStatusEnum",
    "PaymentStatusEnum",
    "TransactionTypeEnum",
    "RefundStatusEnum",
    "RefundSourceEnum",
    "OverpaymentStatusEnum",
    "ResolutionTypeEnum",
    # Models
    "InstallmentPlan",
    "PaymentMethod",
    "AccountingPeriod",
    "Fee",
    "FeeAppliedDiscount",
    "Invoice",
    "PaymentIntent",
    "Payment",
    "PaymentTransaction",
    "RefundRequest",
    "OverpaymentRecord",
    # SMS Marketing Module (Phase 1: schema)
    "SmsContactGroup",
    "SmsContact",
    "SmsContactGroupMember",
    "SmsContactImportBatch",
    "SmsPrefixCarrierRule",
    "SmsCampaign",
    "SmsCampaignGroup",
    "SmsCampaignRecipient",
    "SmsCampaignExportBatch",
    "SmsClickEvent",
    "SmsOptOut",
    "SmsMarketingConsentEvent",
    # SMS Marketing Module (Phase 2 §16: deep engagement)
    "SmsLandingSession",
    "SmsProgramView",
    "SmsContactProgramInterest",
    "SmsConsultLink",
]
