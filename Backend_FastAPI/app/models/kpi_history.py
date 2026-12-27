# app/models/kpi_history.py
"""Sổ "lúc ấy ai phụ trách em, em thuộc đơn vị nào" và hai bảng canh sổ ấy.

* :class:`LeadOfficerHistory` là tầng chủ sở hữu DUY NHẤT của câu hỏi trên. Dòng do trigger CSDL ghi (``kpi_history_ddl.py``) nên bắt
  mọi đường ghi, kể cả câu cập nhật hàng loạt và SQL tay; mã ứng dụng không tự chèn dòng ``trigger``.
* :class:`KpiHistoryControl` có đúng MỘT hàng: mốc bắt đầu ghi sổ, lần cuối kiểm sổ đạt, dấu hiệu của bộ ghi. Hàng ấy cũng là khoá
  chung của mọi đường ghi vào ba bảng này (``kpi_history_repository.lock_history_control``).
* :class:`KpiHistoryGap` là các khoảng sổ không đáng tin. Khoảng đã đóng thì giữ mãi, không sửa, không xoá.

Bản cho ``create_all()``. Bản thật: migration ``kpihist20261227`` chép nguyên câu ``CREATE``; ``tests/unit/test_kpi_history_ddl_lockin.py``
so chữ, ``tests/integration/test_kpi_history_migration.py`` so lược đồ thật. Chữ CHECK không dùng ``%`` và ``::``.
"""
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY

from .base import Base

#: Dòng do trigger ghi lúc người hoặc đơn vị đổi.
SOURCE_TRIGGER = "trigger"
#: Dòng chụp mọi em: một lượt lúc bắt đầu ghi sổ, thêm một lượt ở mỗi lần đối soát.
SOURCE_SNAPSHOT = "snapshot"
#: Ba nguồn của script nạp lịch sử trước mốc bắt đầu ghi sổ.
SOURCE_BACKFILL = "backfill"
SOURCE_APPSHEET_IMPORT = "appsheet_import"
SOURCE_BACKFILL_UNKNOWN = "backfill_unknown"
HISTORY_SOURCES = (
    SOURCE_TRIGGER,
    SOURCE_SNAPSHOT,
    SOURCE_BACKFILL,
    SOURCE_APPSHEET_IMPORT,
    SOURCE_BACKFILL_UNKNOWN,
)

# Chữ CHECK và WHERE: MỘT bản; migration chép nguyên.
CHECK_HISTORY_SOURCE = (
    "source IN ('trigger', 'snapshot', 'backfill', 'appsheet_import', 'backfill_unknown')"
)
#: Đóng khoảng là ghi đủ cả mốc kết thúc lẫn người đóng.
CHECK_GAP_CLOSED = "(to_at IS NULL) = (closed_by IS NULL)"
CHECK_GAP_ORDER = "to_at IS NULL OR to_at > from_at"
OPEN_GAP_WHERE = "to_at IS NULL"


class LeadOfficerHistory(Base):
    """Một dòng: từ ``effective_at`` trở đi em ``lead_id`` do ``officer_id`` phụ trách, thuộc ``unit_id``."""

    __tablename__ = "lead_officer_history"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # CASCADE: chặn thì em trước đây xoá cứng được nay không xoá được.
    lead_id = Column(
        Integer, ForeignKey("lead.id", name="fk_lead_officer_history_lead", ondelete="CASCADE"), nullable=False
    )
    # Không khoá ngoại tới "user" và đơn vị: dòng của lead vốn đã giữ hai khoá ấy lúc ghi.
    officer_id = Column(Integer, nullable=True)
    unit_id = Column(Integer, nullable=False)
    prev_officer_id = Column(Integer, nullable=True)
    prev_unit_id = Column(Integer, nullable=True)
    effective_at = Column(DateTime(timezone=True), nullable=False)
    # Nhiều dòng cùng (lead_id, txid) là một lần đổi: người đọc lấy dòng cuối. Dòng nạp để trống.
    txid = Column(BigInteger, nullable=True)
    source = Column(String(32), nullable=False)
    is_trusted = Column(Boolean, nullable=False, server_default=text("true"))
    # Khoá của dòng gốc trong sổ cũ, để nạp lại bao nhiêu lần cũng không trùng. Dòng trigger và dòng chụp để trống.
    source_row_key = Column(String(100), nullable=True)

    __table_args__ = (
        CheckConstraint(CHECK_HISTORY_SOURCE, name="ck_lead_officer_history_source"),
        UniqueConstraint("source_row_key", name="uq_lead_officer_history_source_row_key"),
        Index("ix_lead_officer_history_lead_effective", "lead_id", text("effective_at DESC"), text("id DESC")),
    )


class KpiHistoryControl(Base):
    """Đúng một hàng, do migration ghi. Không có khoá chính ở CSDL: chỉ mục duy nhất trên hằng số chặn hàng thứ hai."""

    __tablename__ = "kpi_history_control"

    # Mốc bắt đầu ghi sổ: trước mốc này chỉ có dòng nạp, từ mốc này chỉ tin trigger.
    t0 = Column(DateTime(timezone=True), nullable=False)
    history_loaded_at = Column(DateTime(timezone=True), nullable=True)
    last_ok_at = Column(DateTime(timezone=True), nullable=False)
    trigger_mark = Column(Text, nullable=False)
    # Bốn cột do migration chốt ở mốc bắt đầu, không ai sửa về sau; script nạp lịch sử chỉ đọc.
    referrer_edit_until = Column(DateTime(timezone=True), nullable=True)
    referrer_suspect_lead_ids = Column(ARRAY(Integer), nullable=False)
    # Mọi em lúc ấy: em có tên ở đây mà không có dòng chụp ở mốc là em đã bị xoá cứng rồi nạp lại. Giữ cả danh sách chứ không giữ mã
    # lớn nhất: em từng được chèn thẳng một mã cao hơn dãy số thì các em tạo sau mang mã thấp hơn nó.
    t0_lead_ids = Column(ARRAY(Integer), nullable=False)
    # Em mang dấu lô AppSheet lúc ấy.
    appsheet_lot_lead_ids = Column(ARRAY(Integer), nullable=False)

    __table_args__ = (Index("uq_kpi_history_control_one_row", text("(true)"), unique=True),)
    # SQLAlchemy đòi một khoá để ánh xạ; bảng chỉ có một hàng nên cột nào cũng đủ.
    __mapper_args__ = {"primary_key": [t0]}


class KpiHistoryGap(Base):
    """Khoảng ngừng ghi. ``to_at`` trống là chưa đối soát; nhiều nhất một khoảng còn mở."""

    __tablename__ = "kpi_history_gap"

    id = Column(Integer, primary_key=True)
    from_at = Column(DateTime(timezone=True), nullable=False)
    to_at = Column(DateTime(timezone=True), nullable=True)
    detected_at = Column(DateTime(timezone=True), nullable=False)
    reason = Column(String(50), nullable=False)
    # Tên người chạy script đối soát, gõ tay lúc chạy.
    closed_by = Column(String(100), nullable=True)

    __table_args__ = (
        CheckConstraint(CHECK_GAP_CLOSED, name="ck_kpi_history_gap_closed"),
        CheckConstraint(CHECK_GAP_ORDER, name="ck_kpi_history_gap_order"),
        Index("uq_kpi_history_gap_open", text("(true)"), unique=True, postgresql_where=text(OPEN_GAP_WHERE)),
    )
