# app/models/admission_review_session_cap.py
"""S2 — số em của từng ngành trên Quyết định cũ, nhập cho một lần xét ``scope_kind = 'list'`` ("số tối đa").

Mỗi dòng là MỘT ngành trên giấy, ở ĐÚNG một trong hai dạng (CHECK :data:`CHECK_CAP_MAJOR`):

* theo học vụ (``offering_academic_info_id``) — dùng để xếp hạng và để cộng tổng;
* theo tên (``major_label``) khi ngành trên giấy không còn học vụ hợp lệ của năm — chỉ để cộng tổng.

Bất biến và tầng giữ:

* Mỗi ngành MỘT dòng trong một lần xét, ở cả hai dạng: hai UNIQUE. PostgreSQL coi NULL là khác nhau nên dòng dạng này không đụng UNIQUE của
  dạng kia.
* Khoá ngoại tới học vụ chỉ theo ``id``, KHÔNG ghép năm như bảng điểm sàn: huỷ lần xét thì các dòng này ở lại làm vết, ghép năm sẽ cản mãi
  việc dời năm của học vụ. "Đúng năm của lần xét" do cổng ghi kiểm.
* Ghi chỉ khi lần xét đang nháp VÀ là ``list`` — trigger ở ``admission_review_lock_ddl.py``.
* Cột người dùng ``updated_by_user_id``: khoá ngoại ``user.id`` RESTRICT + ``BLOCK_ACTOR`` ở ``app/services/user_deletion_policy.py``.

Bản cho ``create_all()`` (CSDL test không chạy Alembic). Bản thật: migration ``s2lock20261229`` chép NGUYÊN câu ``CREATE``;
``tests/unit/test_s2_khoa_ddl_lockin.py`` so tên + chữ, ``tests/integration/test_s2_khoa_migration.py`` so lược đồ thật. Chữ CHECK KHÔNG
dùng ``%`` và ``::``.
"""
import unicodedata

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)

from .base import Base

#: Độ dài tối đa của tên ngành gõ tay.
CAP_LABEL_MAX = 255


def normalized_cap_label(label: str) -> str:
    """Dạng lưu của tên ngành trên giấy: gộp khoảng trắng, một dạng chữ có dấu ⇒ hai cách gõ của cùng một tên không thành hai dòng."""
    return " ".join(unicodedata.normalize("NFC", label).split())


# ── Chữ CHECK — MỘT bản; migration chép nguyên (test lock-in so theo tên) ──────────────────────────────────────────────
#: Đúng một trong hai dạng; tên không trắng.
CHECK_CAP_MAJOR = (
    "(offering_academic_info_id IS NOT NULL AND major_label IS NULL) "
    "OR (offering_academic_info_id IS NULL AND major_label IS NOT NULL AND btrim(major_label) <> '')"
)
CHECK_CAP_MAX = "max_admissions >= 0"


class AdmissionReviewSessionCap(Base):
    __tablename__ = "admission_review_session_cap"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, nullable=False)
    offering_academic_info_id = Column(Integer, nullable=True)
    major_label = Column(String(CAP_LABEL_MAX), nullable=True)
    max_admissions = Column(Integer, nullable=False)
    updated_by_user_id = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint(
            "session_id", "offering_academic_info_id", name="uq_admission_review_session_cap_academic_info"
        ),
        UniqueConstraint("session_id", "major_label", name="uq_admission_review_session_cap_label"),
        CheckConstraint(CHECK_CAP_MAJOR, name="ck_admission_review_session_cap_major"),
        CheckConstraint(CHECK_CAP_MAX, name="ck_admission_review_session_cap_max"),
        ForeignKeyConstraint(
            ["session_id"],
            ["admission_review_session.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_cap_session",
        ),
        ForeignKeyConstraint(
            ["offering_academic_info_id"],
            ["offering_academic_info.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_cap_academic_info",
        ),
        ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["user.id"],
            ondelete="RESTRICT",
            name="fk_admission_review_session_cap_updated_by",
        ),
        # Kiểm khoá ngoại khi xoá học vụ / người dùng.
        Index("ix_admission_review_session_cap_academic_info", "offering_academic_info_id"),
        Index("ix_admission_review_session_cap_updated_by_user_id", "updated_by_user_id"),
    )

    def __repr__(self):
        return (
            f"<AdmissionReviewSessionCap id={self.id} session={self.session_id} "
            f"academic_info={self.offering_academic_info_id} max={self.max_admissions}>"
        )
