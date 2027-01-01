# app/models/admission_review_member.py
"""S1 "lần xét theo danh sách" — danh sách hồ sơ của một lần xét ``scope_kind = 'list'``.

* Một dòng = MỘT lần đưa một hồ sơ vào danh sách. ``removed_at IS NULL`` ⇔ em đang có trong danh sách. **Không xoá dòng**: "bỏ em
  ra" = điền ba cột bỏ (người, lúc, lý do) — một chiều, một lần; đưa lại là dòng MỚI. Vì vậy lịch sử "đã bỏ ai, vì sao" còn nguyên.
* Mỗi (lần xét, hồ sơ) có tối đa MỘT dòng đang có — UNIQUE một phần (tầng chủ sở hữu; dịch vụ chỉ kiểm trước để báo đúng dòng).
* ``academic_year`` = năm của lần xét (khoá ngoại ghép). Năm của HỒ SƠ thì khoá ngoại không ràng được (năm hồ sơ đổi được) ⇒ dịch
  vụ kiểm dưới khoá lúc thêm, bộ nạp kiểm lại lúc chạy (409 ``REVIEW_MEMBER_YEAR_CHANGED``).
* ``profile_id`` CÓ khoá ngoại **RESTRICT** (khác ``admission_review_row``): hồ sơ có tên trong danh sách thì không xoá cứng được —
  mất hồ sơ là mất một em mà không ai hay. Đường xoá hồ sơ nháp báo trước bằng 409
  (``admission_service.delete_profile``).
* Ghi chỉ khi lần xét đang nháp VÀ là ``list`` — trigger ở ``admission_review_member_ddl.py``; chữ đang chạy của hàm ấy ở
  ``admission_review_lock_ddl.py``.
* ``removed_as_mistake`` (S2): dòng đã bỏ vì ĐƯA NHẦM (em không có tên trên Quyết định cũ) ⇒ không tính vào tổng số em. Ghi lúc bỏ, và
  đính chính được cả hai chiều khi lần xét còn nháp: cột DUY NHẤT còn đổi được của dòng đã bỏ.
* Hai cột người dùng: khoá ngoại ``user.id`` RESTRICT + ``BLOCK_ACTOR`` ở ``app/services/user_deletion_policy.py``.

Bản cho ``create_all()`` (CSDL test không chạy Alembic). Bản thật: migration ``s1list20261223`` chép NGUYÊN câu ``CREATE``, phần S2 ở
migration ``s2lock20261229``; ``tests/unit/test_s1_ddl_lockin.py`` + ``test_s2_khoa_ddl_lockin.py`` so tên + chữ,
``tests/integration/test_s1_migration.py`` + ``test_s2_khoa_migration.py`` so lược đồ thật. Chữ CHECK KHÔNG dùng ``%`` và ``::``.
"""
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    text,
)

from .base import Base

#: Số em tối đa còn hiệu lực trong một danh sách — dịch vụ đếm dưới khoá dòng lần xét.
REVIEW_MEMBER_LIMIT = 1000
#: Độ dài tối đa lý do bỏ em (sau khi cắt khoảng trắng).
REMOVE_REASON_MAX = 500

# ── Chữ CHECK — MỘT bản; migration chép nguyên (test lock-in so theo tên) ─────────────────────────────────────────────────
#: Ba cột bỏ cùng có hoặc cùng trống; lý do không trắng.
CHECK_MEMBER_REMOVED = (
    "(removed_at IS NULL AND removed_by_user_id IS NULL AND remove_reason IS NULL) "
    "OR (removed_at IS NOT NULL AND removed_by_user_id IS NOT NULL AND remove_reason IS NOT NULL "
    "AND btrim(remove_reason) <> '')"
)
#: Dấu "đưa nhầm" chỉ có ở dòng đã bỏ.
CHECK_MEMBER_MISTAKE = "removed_as_mistake = false OR removed_at IS NOT NULL"
#: "Đang có trong danh sách" — vế ``WHERE`` của UNIQUE một phần.
ACTIVE_MEMBER_WHERE = "removed_at IS NULL"


class AdmissionReviewSessionMember(Base):
    __tablename__ = "admission_review_session_member"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, nullable=False)
    academic_year = Column(Integer, nullable=False)  # = năm của lần xét (khoá ngoại ghép)
    profile_id = Column(Integer, nullable=False)
    added_by_user_id = Column(Integer, nullable=False)
    added_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    removed_by_user_id = Column(Integer, nullable=True)
    removed_at = Column(DateTime(timezone=True), nullable=True)
    remove_reason = Column(Text, nullable=True)
    # S2 — đứng CUỐI bảng (migration thêm bằng ALTER TABLE).
    removed_as_mistake = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    __table_args__ = (
        CheckConstraint(CHECK_MEMBER_REMOVED, name="ck_admission_review_session_member_removed"),
        CheckConstraint(CHECK_MEMBER_MISTAKE, name="ck_admission_review_session_member_mistake"),
        ForeignKeyConstraint(
            ["session_id", "academic_year"],
            ["admission_review_session.id", "admission_review_session.academic_year"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_member_session",
        ),
        ForeignKeyConstraint(
            ["profile_id"],
            ["admission_profile.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_member_profile",
        ),
        ForeignKeyConstraint(
            ["added_by_user_id"],
            ["user.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_member_added_by",
        ),
        ForeignKeyConstraint(
            ["removed_by_user_id"],
            ["user.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_member_removed_by",
        ),
        Index(
            "uq_admission_review_session_member_active",
            "session_id",
            "profile_id",
            unique=True,
            postgresql_where=text(ACTIVE_MEMBER_WHERE),
        ),
        Index("ix_admission_review_session_member_session", "session_id", "id"),
        # "Em này đang ở danh sách nào" (xem trước, đường xoá hồ sơ nháp) + kiểm khoá ngoại khi xoá hồ sơ.
        Index("ix_admission_review_session_member_profile", "profile_id"),
        Index("ix_admission_review_session_member_added_by_user_id", "added_by_user_id"),
        Index("ix_admission_review_session_member_removed_by_user_id", "removed_by_user_id"),
    )

    def __repr__(self):
        return (
            f"<AdmissionReviewSessionMember id={self.id} session={self.session_id} profile={self.profile_id} "
            f"removed={self.removed_at is not None}>"
        )
