# app/services/quota_occupancy_service.py
"""MỘT nguồn cho câu hỏi "đã dùng bao nhiêu chỗ chỉ tiêu" (F230 chặng 2b — đặc tả
``ma-gd1/DAC-TA-TRIEN-KHAI-F230-2026-11-07.md`` mục 5.4; thiết kế bổ sung §4.7 câu hỏi 2; owner J1 dòng 5).

Module NHẸ: chỉ model + SQLAlchemy, KHÔNG import ``admission_service`` (vòng import là lý do bộ máy nguyện
vọng từng chép tay tập trạng thái chiếm chỗ). ``admission_service``, ``admission_choice_engine_service``,
``quota_matrix_service`` đều đếm qua đây; tập trạng thái chiếm chỗ ĐỊNH NGHĨA MỘT LẦN ở đây
(:data:`OCCUPYING_STATUSES`; nơi khác trỏ vào CÙNG đối tượng — kiểm kê AST trong
``tests/integration/test_quota_occupancy_db.py``).

Số chỗ đã dùng ở MỘT nơi đếm = **Phần A** + **Phần B** + **Phần C**:

* **Phần A** — hồ sơ ở trạng thái chiếm chỗ, đếm ĐÚNG cách hiện có của nơi gọi, CHỈ hồ sơ KHÔNG có dòng
  Quyết định còn hiệu lực (:func:`no_effective_row`) và KHÔNG đang giữ chỗ (:func:`no_seat_hold`); ba điều kiện ấy
  viết MỘT chỗ (:func:`_in_part_a`).
* **Phần B** — dòng Quyết định còn hiệu lực (``EFFECTIVE_ROW_CONDITION`` — một chuỗi với U3) nối DÒNG BỘ
  nguồn (``set_row_id``), đếm theo KHOÁ ĐẾM CHỤP ở dòng bộ (đường xét / thông tin học vụ / ngành + năm học
  của nguyện vọng in lúc dựng bộ) — KHÔNG theo giá trị hiện tại của hồ sơ (ảnh chụp thắng — J1 dòng 6). Hồ
  sơ đã ``withdrawn`` (rút hẳn) trả chỗ (C3); ``withdrawal_pending`` VẪN đếm (J1 dòng 5: chờ hoàn vẫn giữ
  chỗ). Trạng thái hồ sơ ở Phần B không cần thuộc tập chiếm chỗ (em có Quyết định ở "Đã nộp" vẫn giữ chỗ).
* **Phần C** — em ĐANG GIỮ CHỖ (:func:`_part_c`): trúng ở lượt khoá của một lần xét đang khoá, chưa có dòng Quyết định
  hiệu lực, chưa rút hẳn (``HELD_SEAT_CONDITION`` — một chuỗi với chốt đổi trạng thái). Đếm theo ô CUỐI chụp ở dòng
  khoá (``final_*``) và năm của lần xét, KHÔNG theo giá trị hiện tại của hồ sơ. Như Phần B: trạng thái hồ sơ không cần
  thuộc tập chiếm chỗ, và ``withdrawal_pending`` vẫn đếm.

Mỗi hồ sơ đếm ĐÚNG MỘT lần: có dòng hiệu lực ⇒ chỉ ở B; không thì đang giữ chỗ ⇒ chỉ ở C; không thì ⇒ ở A (U3: ≤ 1 dòng
hiệu lực / hồ sơ; Phần B, Phần C vẫn ``count(DISTINCT profile_id)``). ``exclude_profile_id`` loại ở CẢ BA phần; lọc năm:
Phần A theo ``admission_profile.academic_year`` (như hôm nay), Phần B theo ``council_document_set_row.academic_year`` —
năm học của bộ, CHÍNH là năm học của hồ sơ lúc dựng (bộ chỉ nhận hồ sơ của năm học đã chọn —
``council_candidate_repository.SQL_RESOLVE_CODES``), Phần C theo ``admission_review_session.academic_year``.

MỘT ẢNH CHỤP (F260 — Codex lần 15): mỗi hàm đếm tính cả ba phần trong MỘT câu SQL (:func:`_sum`, hợp
``UNION ALL`` ở ma trận). READ COMMITTED chụp ảnh theo TỪNG CÂU ⇒ mỗi phần một câu thì một thao tác chuyển hồ sơ giữa hai
phần (huỷ hiệu lực / huỷ ghi nhận / điều chỉnh bỏ dòng; ghi nhận ở ma trận không khoá; khoá hay mở khoá lần xét) commit chen
giữa ⇒ đếm 0 hoặc 2 cho cùng một em. Một câu ⇒ em đếm đúng một lần.

"ĐÃ DÙNG" (``used``) của một học vụ hay một nhóm = số EM KHÁC NHAU trên hợp của mọi cách đếm (:func:`_distinct_profiles`), KHÔNG
phải số lớn hơn của hai cách đếm: nhóm có một em chỉ cách công bố thấy và một em khác chỉ cách Phê duyệt cũ thấy thì đã dùng HAI chỗ.
Hợp ấy có BẢY nhánh (:func:`_seat_branches`): năm nhánh của hai cách đếm, em nhiều nguyện vọng duyệt bằng nút Phê duyệt cũ, tính ở
nguyện vọng thứ nhất khi học vụ của nó CÙNG NĂM với hồ sơ (:func:`_part_a_first_choice`), và em đang giữ chỗ, tính ở ngành cuối đã
chụp. Em có các khoá trỏ hai ngành khác nhau thì tính ở CẢ HAI ngành: báo thừa thì có người xem lại, báo thiếu
thì vượt chỉ tiêu mà không ai hay. Vì vậy đừng dựa vào ``used`` ≥ hai số kia (em có hai nguyện vọng cùng ``admitted`` thì cách công bố
đếm 2), ``used`` ≤ tổng hai số kia, hay ``used`` của nhóm = tổng ``used`` các học vụ của nhóm. Cổng chỉ tiêu ngành của Phê duyệt cũ /
công bố và cảnh báo lúc ghi nhận Quyết định (:func:`_cell_warnings`) KHÔNG đọc ``used``: vẫn theo từng cách đếm.

B → A (C2 — owner 21-11): em mất dòng hiệu lực mà vẫn chiếm chỗ được đếm lại theo ô HIỆN TẠI (Phần A,
:func:`part_a_cells_of_profiles`) — ô ấy có thể KHÁC ô chụp và có thể thành vượt ⇒ điều chỉnh / huỷ hiệu lực / huỷ ghi nhận
khoá ô hiện tại cùng ô chụp (:func:`lock_quota_for_change`) và cảnh báo đúng ô tăng (:func:`quota_warnings_after_change`).
Ô MẤT chỗ (ô chụp của dòng tắt / bị bỏ; ô Phần A của em được thêm dòng — A → B) cũng vào tập khoá (C2-1, Codex PR-1 lượt 2):
không thì một văn bản khác chuỗi đang so "trước / sau" ở ô ấy đọc số trước khi ta trả chỗ và mất cảnh báo.

Dòng bộ THIẾU khoá đếm / lệch chuỗi cấu hình: owner chốt 10-11 (Q-J1) — CHẶN tại ba thao tác sinh / khôi phục
dòng B (ghi nhận, dòng thêm khi điều chỉnh, dòng bật lại khi huỷ ghi nhận) bằng MỘT hàm
(:func:`check_lock_and_count_set_rows`, 409 nêu số dòng). Bộ đếm vẫn giữ lớp phụ: dòng như vậy (chỉ có khi sửa tay
CSDL) không khớp nơi cần khoá ấy và mỗi lần đếm gặp thì ghi cảnh báo log (:func:`_report_missing_lock`).

Khoá — THỨ TỰ CHUẨN cho cả giao dịch (F259): mọi hồ sơ (id tăng dần) TRƯỚC, rồi mọi dòng chỉ tiêu qua
:func:`lock_quota_cells` (``offering_academic_info`` id tăng dần MỘT câu, RỒI ``admission_path`` id tăng dần
MỘT câu, RỒI nhóm ngành của năm có bảng chỉ tiêu đã khoá, id tăng dần MỘT câu; đường chỉ TRẢ chỗ bỏ bước nhóm). Các hàm đếm KHÔNG
khoá. Bốn thao tác Quyết định
(ghi nhận / bổ sung, điều chỉnh, huỷ hiệu lực, huỷ ghi nhận) khoá HỢP mọi ô đổi số — ô chụp của dòng thêm / bật lại, ô hiện tại của
em quay về Phần A, ô mất chỗ — bằng MỘT lần :func:`lock_quota_cells` (:func:`lock_quota_for_change`); Phê duyệt hàng loạt và công bố
nhiều nguyện vọng khoá TRƯỚC mọi dòng chỉ tiêu sẽ dùng (cùng hàm) rồi mới xét — giữ nguyên thứ tự xét nguyện vọng nghiệp vụ.

Dò ô theo CẶP (loại hình, năm) — ô ngành của Phê duyệt cũ — đọc tập học vụ của năm; lệnh tạo / dời năm học vụ đổi tập ấy (P2 —
Codex PR-1 lượt 2). Bốn thao tác Quyết định lấy KHOÁ NĂM CHIA SẺ của mọi năm có thể chạm Ở ĐẦU thao tác
(:func:`lock_years_of_change`, trước mọi khoá dòng — bất biến + thứ tự ở ``app.core.review_year_lock``) ⇒ tập học vụ đúng tới
lúc ghi; :func:`lock_quota_for_change` kiểm lại năm thật (dưới khoá hồ sơ) nằm trong tập đã khoá, không thì 409 "thử lại".

F230 (Codex 22-11 A-P4): mọi đường đổi số chỗ NGOÀI văn bản Hội đồng (Phê duyệt đơn / lô, công bố, chuyển chờ, rút, trả về Nháp,
chốt rút sau hoàn tiền) khoá CÙNG thứ tự — khoá năm chia sẻ (:func:`lock_years_of_profiles` / :func:`try_lock_years_of_profiles`)
→ dòng hồ sơ → MỘT lần khoá mọi ô em có thể chiếm (:func:`lock_quota_for_profiles`); chốt fail-closed ở
``admission_state_service.transition`` (:func:`check_quota_locked_for_transition`). Chỉ khoá — luật chặn / cảnh báo giữ nguyên.

TRẦN NHÓM NGÀNH của năm có bảng chỉ tiêu đã khoá chặn ở CÙNG chỗ ấy (:func:`check_group_ceiling_for_transition`), cho mọi đường đưa em vào
trạng thái chiếm chỗ (Phê duyệt đơn / lô, công bố, chuyển chờ): cổng chỉ tiêu của từng nút chỉ so chỉ tiêu ngành. Ghi nhận Quyết định đã ký
và hoàn tất nhập học không qua chốt này: sổ phải đúng với giấy, còn em nhập học đã chiếm chỗ từ trước.
"""
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

import structlog
from sqlalchemy import BigInteger, String, and_, case, cast, distinct, false, func, or_, select, text, true, tuple_, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy.orm import Session, aliased

from app import models
from app.core.review_year_lock import lock_review_years_shared, try_lock_review_years_shared
from app.models.admission_quota_table import QUOTA_TABLE_LOCKED
from app.models.council_document import (
    EFFECTIVE_ROW_CONDITION,
    HELD_SEAT_CONDITION,
    CouncilDecision,
    CouncilDecisionRow,
    CouncilDocumentSetRow,
)
from app.utils.exceptions import ConflictError, GroupCeilingExceeded, ServiceError

log = structlog.get_logger(__name__)

#: Trạng thái hồ sơ CHIẾM một chỗ chỉ tiêu (Phần A) — ĐỊNH NGHĨA DUY NHẤT. ``withdrawn`` và các trạng thái
#: trước duyệt không chiếm chỗ. ``enrolled`` có ``is_dropped`` VẪN chiếm (chỗ đã dùng của năm học không cấp
#: lại). ``admitted``: bộ máy nguyện vọng (#15/#16).
OCCUPYING_STATUSES: tuple = (
    "approved",
    "overridden",
    "admitted",
    "confirmed",
    "enrolled",
)
#: Phần B: hồ sơ ở trạng thái này TRẢ chỗ (rút hẳn — C3). ``withdrawal_pending`` KHÔNG trả (J1 dòng 5).
RELEASED_STATUSES = "withdrawn"

#: F259: PostgreSQL huỷ ĐÚNG MỘT giao dịch của vòng chờ khoá (``deadlock_detected``). Nơi bị chọn huỷ trả câu
#: cố định dưới đây (409 / lỗi của mục hàng loạt) — MỘT chuỗi cho ghi nhận, Phê duyệt hàng loạt, công bố.
SQLSTATE_DEADLOCK = "40P01"
CONFLICT_MESSAGE = "Xung đột với thao tác khác cùng lúc — thử lại."


def transaction_root_error(transaction: Any) -> Optional[BaseException]:
    """D.2 (Codex lần 16): chỗ DUY NHẤT đọc thuộc tính RIÊNG ``_rollback_exception`` của SQLAlchemy (ghim 2.0.44) —
    lỗi đã làm giao dịch / savepoint ``gd`` lùi (SQLAlchemy ghi lỗi flush hỏng vào giao dịch cha của lần flush).
    ``gd``: ``SessionTransaction`` đồng bộ, hoặc ``AsyncSessionTransaction`` (lấy ``sync_transaction``). ``None`` khi
    ``gd`` là None, giao dịch còn sống, hoặc thư viện không ghi lỗi. Dùng khi một lớp dưới NUỐT lỗi flush rồi lỗi lộ
    ra ở lệnh sau dưới dạng khác (đọc SQLSTATE gốc ⇒ 40P01 ⇒ câu "thử lại" thay vì 500).

    Nâng SQLAlchemy ⇒ chạy lại ``tests/integration/test_loi_goc_giao_dich_db.py`` (ca canh thư viện: lỗi flush THẬT
    trong savepoint và trong giao dịch ngoài) TRƯỚC khi dùng."""
    if transaction is None:
        return None
    transaction = getattr(transaction, "sync_transaction", transaction)
    if transaction is None or transaction.is_active:
        return None
    return getattr(transaction, "_rollback_exception", None)


# ═══════════════════════════════ ba phần ═══════════════════════════════════════════════════
def no_effective_row(profile_id_column):
    """Điều kiện Phần A: hồ sơ (cột id ở câu ngoài) KHÔNG có dòng Quyết định còn hiệu lực. Câu con
    ``FROM council_decision_row`` ⇒ tên cột của ``EFFECTIVE_ROW_CONDITION`` (không bí danh) thuộc bảng ấy."""
    return ~(
        select(CouncilDecisionRow.id)
        .where(
            CouncilDecisionRow.profile_id == profile_id_column,
            text(EFFECTIVE_ROW_CONDITION),
        )
        .exists()
    )


@dataclass(frozen=True)
class HeldSeat:
    """Một lần xét đang giữ chỗ cho em."""

    session_id: int
    seq_no: int
    academic_year: int


def _held_rows(*columns):
    """Dòng đang giữ chỗ nối lần xét của nó (:data:`HELD_SEAT_CONDITION`, một nguồn)."""
    r, s = models.AdmissionReviewRow, models.AdmissionReviewSession
    return select(*columns).select_from(r).join(s, s.lock_run_id == r.run_id).where(text(HELD_SEAT_CONDITION))


def seat_held(profile_id_column):
    """Điều kiện "em (cột id ở câu ngoài) đang giữ chỗ ở một lần xét đã khoá"."""
    r = models.AdmissionReviewRow
    return _held_rows(r.id).where(r.profile_id == profile_id_column).exists()


def no_seat_hold(profile_id_column):
    """Điều kiện Phần A thứ hai, cùng :func:`no_effective_row`: em đang giữ chỗ thì đếm ở phần C, không đếm ở A."""
    return ~seat_held(profile_id_column)


async def sessions_holding(db: AsyncSession, profile_ids: Iterable[int]) -> Dict[int, Tuple[HeldSeat, ...]]:
    """Những lần xét đang giữ chỗ cho từng em, xếp theo năm rồi số lần xét; em không giữ chỗ thì vắng khoá. KHÔNG khoá gì: nơi gọi để CHẶN
    phải giữ dòng hồ sơ trước rồi mới hỏi, không thì bước khoá lần xét chen vào giữa lúc hỏi và lúc ghi."""
    ids = sorted({int(i) for i in profile_ids})
    if not ids:
        return {}
    r, s = models.AdmissionReviewRow, models.AdmissionReviewSession
    rows = await db.execute(
        _held_rows(r.profile_id, s.id, s.seq_no, s.academic_year)
        .where(r.profile_id.in_(ids))
        .order_by(r.profile_id, s.academic_year, s.seq_no, s.id)
    )
    found: Dict[int, List[HeldSeat]] = {}
    for profile_id, session_id, seq_no, academic_year in rows:
        found.setdefault(profile_id, []).append(HeldSeat(session_id, seq_no, academic_year))
    return {profile_id: tuple(seats) for profile_id, seats in found.items()}


def _in_part_a(ap) -> Tuple[Any, ...]:
    """Ba điều kiện "hồ sơ đếm ở Phần A", MỘT chỗ cho mọi câu đếm: đang ở trạng thái chiếm chỗ, không có dòng Quyết định hiệu lực (em ấy
    ở Phần B), không đang giữ chỗ (em ấy ở Phần C)."""
    return ap.status.in_(OCCUPYING_STATUSES), no_effective_row(ap.id), no_seat_hold(ap.id)


def _effective_row():
    """Dòng Quyết định còn hiệu lực — câu con riêng (biểu thức một nguồn, cột không bí danh)."""
    return (
        select(CouncilDecisionRow.profile_id, CouncilDecisionRow.set_row_id)
        .where(text(EFFECTIVE_ROW_CONDITION))
        .subquery("dong_hl")
    )


def _part_b(group_column, *conditions, exclude_profile_id: Optional[int] = None):
    """Phần B: ``count(DISTINCT hồ sơ)`` của dòng hiệu lực nối dòng bộ nguồn (khoá CHỤP), hồ sơ chưa trả
    chỗ. ``group_column`` (cột của dòng bộ) ⇒ đếm theo nhóm; ``None`` ⇒ một số."""
    d = _effective_row()
    b = CouncilDocumentSetRow
    p = models.AdmissionProfile
    counts = func.count(distinct(d.c.profile_id))
    q = (
        select(counts) if group_column is None else select(group_column, counts)
    ).select_from(d).join(b, b.id == d.c.set_row_id).join(p, p.id == d.c.profile_id).where(
        p.status != RELEASED_STATUSES, *conditions
    )
    if exclude_profile_id is not None:
        q = q.where(d.c.profile_id != exclude_profile_id)
    if group_column is not None:
        q = q.group_by(group_column)
    return q


def _part_c(group_column, *conditions, exclude_profile_id: Optional[int] = None):
    """Phần C, cùng khuôn :func:`_part_b`: ``count(DISTINCT hồ sơ)`` của dòng đang giữ chỗ (:func:`_held_rows`), khoá đếm là ô CUỐI chụp
    ở dòng khoá (``final_*``) và năm của lần xét. ``group_column`` (cột của dòng khoá) ⇒ đếm theo nhóm; ``None`` ⇒ một số."""
    r, p = models.AdmissionReviewRow, models.AdmissionProfile
    counts = func.count(distinct(p.id))
    q = (
        (_held_rows(counts) if group_column is None else _held_rows(group_column, counts))
        .join(p, p.id == r.profile_id)
        .where(*conditions)
    )
    if exclude_profile_id is not None:
        q = q.where(p.id != exclude_profile_id)
    if group_column is not None:
        q = q.group_by(group_column)
    return q


async def _scalar(db: AsyncSession, stmt) -> int:
    return int((await db.execute(stmt)).scalar_one() or 0)


async def _sum(db: AsyncSession, *part) -> int:
    """F260: cộng các phần đếm (mỗi phần một ``select count``) trong MỘT câu SQL ⇒ MỘT ảnh chụp READ
    COMMITTED cho cả A, B và C (câu con vô hướng dùng chung ảnh chụp của câu ngoài)."""
    total = None
    for c in part:
        s = func.coalesce(c.scalar_subquery(), 0)
        total = s if total is None else total + s
    return int((await db.execute(select(total))).scalar_one() or 0)


async def count_effective_rows_missing_lock(db: AsyncSession, column) -> int:
    """Số dòng Quyết định còn hiệu lực (hồ sơ chưa trả chỗ) mà dòng bộ THIẾU khoá ``cot`` (NULL) — để báo,
    không suy (đặc tả 1.1; câu hỏi owner lượt J)."""
    return await _scalar(db, _part_b(None, column.is_(None)))


async def _report_missing_lock(db: AsyncSession, column, where: str) -> None:
    n = await count_effective_rows_missing_lock(db, column)
    if n:
        log.warning("quota_phan_b_dong_thieu_khoa_dem", where=where, lock_column=column.key, row_count=n)


# ═══════════════════════════════ bốn nơi đếm ═══════════════════════════════════════════════
async def count_by_offering_year(
    db: AsyncSession,
    *,
    offering_id: int,
    academic_year: int,
    exclude_profile_id: Optional[int] = None,
) -> int:
    """Phê duyệt cũ (ADM-026 — ``admission_service._assert_quota_or_bypass``): Phần A = hồ sơ chiếm chỗ theo
    ``lead.offering_id`` + ``admission_profile.academic_year`` (đúng truy vấn cũ); Phần B = dòng bộ
    ``offering_id`` + ``academic_year`` CHỤP; Phần C = loại hình cuối chụp ở dòng khoá + năm của lần xét."""
    a = _part_a_by_lead(
        models.Lead.offering_id == offering_id,
        models.AdmissionProfile.academic_year == academic_year,
        exclude_profile_id=exclude_profile_id,
    )
    b = _part_b(
        None,
        CouncilDocumentSetRow.offering_id == offering_id,
        CouncilDocumentSetRow.academic_year == academic_year,
        exclude_profile_id=exclude_profile_id,
    )
    c = _part_c(
        None,
        models.AdmissionReviewRow.final_offering_id == offering_id,
        models.AdmissionReviewSession.academic_year == academic_year,
        exclude_profile_id=exclude_profile_id,
    )
    n = await _sum(db, a, b, c)
    await _report_missing_lock(db, CouncilDocumentSetRow.offering_id, "nganh_nam")
    return n


def _part_a_by_lead(*conditions, exclude_profile_id: Optional[int] = None):
    """Phần A theo cách đếm của Phê duyệt cũ: hồ sơ chiếm chỗ nối khách của nó, vì ngành ghi ở ``lead.offering_id``."""
    ap = models.AdmissionProfile
    q = (
        select(func.count(ap.id))
        .join(models.Lead, ap.lead_id == models.Lead.id)
        .where(*conditions, *_in_part_a(ap))
    )
    if exclude_profile_id is not None:
        q = q.where(ap.id != exclude_profile_id)
    return q


def _part_a_multi_choice(*conditions, exclude_profile_id: Optional[int]):
    """Phần A — nguyện vọng ``admitted`` của hồ sơ chiếm chỗ (bộ máy nguyện vọng), đếm dòng nguyện vọng như
    ``check_choice_admit_capacity`` hôm nay."""
    ap = models.AdmissionProfile
    c = models.AdmissionProfileChoice
    q = (
        select(func.count(c.id))
        .join(ap, ap.id == c.admission_profile_id)
        .where(c.decision == "admitted", *_in_part_a(ap), *conditions)
    )
    if exclude_profile_id is not None:
        q = q.where(ap.id != exclude_profile_id)
    return q


#: Chữ mà PostgreSQL ép ra số nguyên KHÔNG âm được. Viết rõ sáu ký tự trắng mà phép ép kiểu bỏ qua, không dùng ``\s``: tuỳ locale của CSDL,
#: ``\s`` khớp cả khoảng trắng Unicode, mà gặp loại ấy thì phép ép kiểu báo lỗi, đổ cả câu đếm.
_LEGACY_RULE_ID_PATTERN = r"^[ \t\n\v\f\r]*[+]?[0-9]{1,18}[ \t\n\v\f\r]*$"


def _legacy_rule_id(ap, key: str):
    """Một khoá số ở ``applied_rules`` của hồ sơ kiểu cũ. Chữ không phải số (kể cả chuỗi rỗng) ⇒ NULL: khoá ấy không đọc được, mà một hồ sơ
    hỏng thì không được làm hỏng câu đếm của cả trường. Dấu cộng và khoảng trắng hai đầu thì vẫn là số (:data:`_LEGACY_RULE_ID_PATTERN`): bỏ
    qua chúng là em đang chiếm chỗ biến mất khỏi số đã dùng. Ép sang ``bigint`` nên mã nào của cột ``integer`` cũng đọc được; số lớn hơn thế
    chỉ là không khớp dòng nào."""
    raw = ap.applied_rules[key].astext
    return case((raw.regexp_match(_LEGACY_RULE_ID_PATTERN), raw.cast(BigInteger)))


def _legacy_path_id(ap):
    """Đường xét của hồ sơ kiểu cũ: biểu thức Phần A kiểu cũ, MỘT nguồn cho :func:`_part_a_legacy` (đếm) và
    :func:`part_a_cells_of_profiles` (ô)."""
    return _legacy_rule_id(ap, "admission_path_id")


def _legacy_major_id(ap):
    """Học vụ ghi ở hồ sơ kiểu cũ. Không câu đếm nào dùng, chỉ phép đối soát đọc nó như một lời khai nữa về ngành của em."""
    return _legacy_rule_id(ap, "academic_info_id")


def _part_a_legacy(path_condition, exclude_profile_id: Optional[int]):
    """Phần A — hồ sơ một nguyện vọng kiểu cũ (``uses_choice_engine`` = FALSE) theo
    ``applied_rules->>'admission_path_id'`` (:func:`_legacy_path_id`)."""
    ap = models.AdmissionProfile
    q = select(func.count(ap.id)).where(
        ap.uses_choice_engine.is_(False),
        *_in_part_a(ap),
        path_condition(_legacy_path_id(ap)),
    )
    if exclude_profile_id is not None:
        q = q.where(ap.id != exclude_profile_id)
    return q


def _first_choice_none_admitted() -> Tuple[Any, ...]:
    """Trên câu đã nối hồ sơ với nguyện vọng: hồ sơ nhiều nguyện vọng, chưa nguyện vọng nào ``admitted``, và nguyện vọng này đứng THỨ NHẤT
    (``display_order`` nhỏ nhất, bất kể ``decision`` — Quyết định in nguyện vọng ấy). MỘT nguồn cho phép đếm (:func:`_part_a_first_choice`)
    và ô phải khoá (:func:`_first_choice_cells`)."""
    ap, c = models.AdmissionProfile, models.AdmissionProfileChoice
    other = aliased(c)
    has_admitted = select(other.id).where(other.admission_profile_id == ap.id, other.decision == "admitted").exists()
    first_order = select(func.min(other.display_order)).where(other.admission_profile_id == ap.id).scalar_subquery()
    return ap.uses_choice_engine.is_(True), c.display_order == first_order, ~has_admitted


def _part_a_first_choice(cell_condition):
    """Phần A — hồ sơ nhiều nguyện vọng ĐANG chiếm chỗ mà chưa nguyện vọng nào ``admitted``, tính ở nguyện vọng THỨ NHẤT
    (:func:`_first_choice_none_admitted`). ``cell_condition(học vụ của nguyện vọng thứ nhất, năm của HỒ SƠ)``: điều kiện "em ở ô nào".

    Phải so cả NĂM, như cách đếm Phê duyệt cũ: học vụ của nguyện vọng có thể ở năm khác hồ sơ (dời năm của học vụ và thêm nguyện vọng đều
    không hỏi), mà em xét ở năm này thì không chiếm chỗ của năm kia.

    Nút Phê duyệt cũ mở cho cả hồ sơ nhiều nguyện vọng và không ghi nguyện vọng nào thành trúng ⇒ không có phần này thì em chỉ được tính
    ở ngành ghi trên khách, vốn có thể trống hoặc lệch nguyện vọng. Em ĐÃ có nguyện vọng trúng thì không vào đây: trúng nguyện vọng hai
    là không chiếm chỗ ở nguyện vọng một. CHỈ dùng cho ``used``; hai cách đếm công bố / Phê duyệt cũ không có phần này."""
    ap, path, c = models.AdmissionProfile, models.AdmissionPath, models.AdmissionProfileChoice
    return (
        select(func.count(ap.id))
        .join(c, c.admission_profile_id == ap.id)
        .join(path, path.id == c.admission_path_id)
        .where(
            *_first_choice_none_admitted(), *_in_part_a(ap), cell_condition(path.academic_info_id, ap.academic_year)
        )
    )


def _profile_ids(count_query):
    """Câu đếm ⇒ câu trả MÃ HỒ SƠ của chính những em ấy: giữ NGUYÊN bảng, phép nối và điều kiện, chỉ đổi cột ⇒ "đếm em nào" có MỘT nguồn."""
    return count_query.with_only_columns(models.AdmissionProfile.id, maintain_column_froms=True)


def _distinct_profiles(*count_queries, correlate_to=None):
    """``used``: số EM KHÁC NHAU mà ít nhất một trong các câu đếm ``count_queries`` đếm tới: hợp ``UNION ALL`` của :func:`_profile_ids` từng
    câu rồi ``count(DISTINCT)``.

    ``correlate_to``: bảng của câu NGOÀI mà các câu ấy hỏi tới. Phải khai ở TỪNG nhánh, vì SQLAlchemy không tự tương quan câu con đứng
    trong FROM: quên một nhánh thì nhánh ấy nối chéo với cả bảng ngoài (tích Descartes) và đếm cả trường."""
    branches = [_profile_ids(q) for q in count_queries]
    if correlate_to is not None:
        branches = [q.correlate(correlate_to) for q in branches]
    occupants = union_all(*branches).subquery("occupants")
    return select(func.count(distinct(occupants.c.id)))


class _SeatBranches(NamedTuple):
    """Bảy nhánh của "đã dùng", mỗi nhánh một câu ``SELECT count`` hỏi "em nào chiếm chỗ ở tập học vụ này"."""

    published: Any  #: công bố, nhiều nguyện vọng: đường xét của nguyện vọng trúng
    published_legacy: Any  #: công bố, kiểu cũ: đường xét ghi ở ``applied_rules``
    decided_by_major: Any  #: có Quyết định hiệu lực: học vụ chụp ở dòng bộ
    approved: Any  #: Phê duyệt cũ: ngành ở khách + năm của hồ sơ
    decided_by_offering: Any  #: có Quyết định hiệu lực: loại hình + năm chụp ở dòng bộ
    first_choice: Any  #: nhiều nguyện vọng, chiếm chỗ mà chưa nguyện vọng nào trúng: nguyện vọng thứ nhất
    held: Any  #: đang giữ chỗ: ngành cuối chụp ở dòng khoá


def _seat_branches(major: Callable, offering_year: Callable, major_same_year: Callable) -> _SeatBranches:
    """ĐỊNH NGHĨA DUY NHẤT của "em chiếm chỗ ở tập học vụ này": câu đếm một nhóm, câu đếm mọi học vụ và phép đối soát
    (:func:`unclear_major_occupants`) đều dựng từ đây nên không thể hiểu khác nhau.

    Nơi gọi nêu tập học vụ bằng ba phép thử, vì mỗi nhánh giữ một loại khoá: ``major(học vụ)``; ``offering_year(loại hình, năm)``;
    ``major_same_year(học vụ, năm của hồ sơ)`` cho nguyện vọng thứ nhất, vốn chỉ tính khi học vụ cùng năm hồ sơ.

    Đường xét kiểu cũ nối NGAY trong câu đếm (``path.id`` là khoá chính nên mỗi hồ sơ khớp tối đa một đường xét ⇒ ``count`` bằng bản
    ``IN`` của :func:`count_by_academic_info`), không lồng thêm một cấp: lồng thì phép thử tương quan theo học vụ ở câu ngoài mất tác
    dụng (xem :func:`academic_infos_count_statement`)."""
    path, b = models.AdmissionPath, CouncilDocumentSetRow
    return _SeatBranches(
        published=_part_a_multi_choice(major(path.academic_info_id), exclude_profile_id=None).join(
            path, path.id == models.AdmissionProfileChoice.admission_path_id
        ),
        published_legacy=_part_a_legacy(lambda column: path.id == column, None).where(major(path.academic_info_id)),
        decided_by_major=_part_b(None, major(b.academic_info_id)),
        approved=_part_a_by_lead(offering_year(models.Lead.offering_id, models.AdmissionProfile.academic_year)),
        decided_by_offering=_part_b(None, offering_year(b.offering_id, b.academic_year)),
        first_choice=_part_a_first_choice(major_same_year),
        held=_part_c(None, major(models.AdmissionReviewRow.final_offering_academic_info_id)),
    )


async def part_a_cells_of_profiles(
    db: AsyncSession,
    profile_ids: Iterable[Optional[int]],
    *,
    counted_now: bool = False,
    assume_occupying: bool = False,
) -> Tuple[Set[int], Set[int]]:
    """C2 (owner 21-11): (id ``offering_academic_info``, id ``admission_path``) mà các hồ sơ ``profile_ids`` sẽ được đếm ở
    **Phần A** nếu KHÔNG còn dòng Quyết định hiệu lực — "ô HIỆN TẠI" của em bị bỏ tên / văn bản bị huỷ / bị huỷ ghi nhận.

    ĐÚNG điều kiện Phần A của các hàm đếm (một nguồn — cùng hằng, cùng biểu thức), BỎ riêng ``no_effective_row`` (câu hỏi là
    "mất dòng thì đếm ở đâu"); chỉ hồ sơ ở trạng thái chiếm chỗ (:data:`OCCUPYING_STATUSES` — trạng thái khác không vào Phần A):

    * Phê duyệt cũ (:func:`count_by_offering_year`): học vụ theo ``lead.offering_id`` + ``admission_profile.academic_year``;
    * công bố (:func:`count_by_academic_info` / :func:`count_by_path` — :func:`_part_a_multi_choice`): đường xét của nguyện vọng
      ``admitted`` + học vụ của đường xét ấy;
    * kiểu cũ (:func:`_part_a_legacy`): đường xét ``applied_rules->>'admission_path_id'`` + học vụ của nó.

    ``counted_now`` = True (C2-1 — ô MẤT chỗ khi em được THÊM dòng hiệu lực, A → B): chỉ em ĐANG được đếm ở Phần A (thêm đúng
    ``no_effective_row``, ``no_seat_hold`` của các hàm đếm) — em đã có dòng hiệu lực, hay đang giữ chỗ, thì không chiếm ô Phần A nào
    để mất.

    ``assume_occupying`` = True (F230 — :func:`profile_quota_cells`): BỎ điều kiện trạng thái — ô em SẼ / ĐÃ chiếm khi ở trạng
    thái chiếm chỗ, dùng cho đường làm em VÀO hoặc RA khỏi trạng thái chiếm chỗ (Phê duyệt, công bố, rút, trả về Nháp…).

    Gọi SAU khi đã khoá hồ sơ (trạng thái / nguyện vọng / dòng hiệu lực không đổi dưới tay) và SAU khoá năm của các hồ sơ
    (:func:`lock_years_of_change` — câu dò học vụ theo ngành + năm dưới đây đọc tập học vụ của năm, P2). Nhóm ngành không nằm trong kết
    quả: nơi cần thì suy từ học vụ (:func:`_groups_of_locked_tables`)."""
    ids = sorted({int(p) for p in profile_ids if p is not None})
    if not ids:
        return set(), set()
    ap, lead = models.AdmissionProfile, models.Lead
    oai, path, c = models.OfferingAcademicInfo, models.AdmissionPath, models.AdmissionProfileChoice
    occupying = (
        (ap.id.in_(ids),)
        + (() if assume_occupying else (ap.status.in_(OCCUPYING_STATUSES),))
        + ((no_effective_row(ap.id), no_seat_hold(ap.id)) if counted_now else ())
    )
    ai_ids = set(
        (
            await db.execute(
                select(oai.id)
                .select_from(ap)
                .join(lead, ap.lead_id == lead.id)
                .join(oai, (oai.offering_id == lead.offering_id) & (oai.academic_year == ap.academic_year))
                .where(*occupying)
            )
        ).scalars()
    )
    path_rows = list(
        (
            await db.execute(
                select(path.id, path.academic_info_id)
                .select_from(c)
                .join(ap, ap.id == c.admission_profile_id)
                .join(path, path.id == c.admission_path_id)
                .where(*occupying, c.decision == "admitted")
            )
        ).all()
    ) + list(
        (
            await db.execute(
                select(path.id, path.academic_info_id)
                .select_from(ap)
                .join(path, path.id == _legacy_path_id(ap))
                .where(*occupying, ap.uses_choice_engine.is_(False))
            )
        ).all()
    )
    ai_ids |= {r.academic_info_id for r in path_rows if r.academic_info_id is not None}
    return ai_ids, {r.id for r in path_rows}


async def count_by_academic_info(
    db: AsyncSession, *, academic_info_id: int, exclude_profile_id: Optional[int] = None
) -> int:
    """Công bố — mức năm (``check_choice_admit_capacity`` Tier 1): Phần A = nguyện vọng trúng trên đường xét
    thuộc ``academic_info_id`` + hồ sơ kiểu cũ có đường xét thuộc nó; Phần B = dòng bộ ``academic_info_id``
    CHỤP; Phần C = ngành cuối chụp ở dòng khoá."""
    path = models.AdmissionPath
    a1 = _part_a_multi_choice(
        path.academic_info_id == academic_info_id, exclude_profile_id=exclude_profile_id
    ).join(path, path.id == models.AdmissionProfileChoice.admission_path_id)
    a2 = _part_a_legacy(
        lambda column: column.in_(select(path.id).where(path.academic_info_id == academic_info_id)),
        exclude_profile_id,
    )
    b = _part_b(
        None,
        CouncilDocumentSetRow.academic_info_id == academic_info_id,
        exclude_profile_id=exclude_profile_id,
    )
    c = _part_c(
        None,
        models.AdmissionReviewRow.final_offering_academic_info_id == academic_info_id,
        exclude_profile_id=exclude_profile_id,
    )
    n = await _sum(db, a1, a2, b, c)
    await _report_missing_lock(db, CouncilDocumentSetRow.academic_info_id, "thong_tin_hoc_vu")
    return n


async def count_by_path(
    db: AsyncSession, *, admission_path_id: int, exclude_profile_id: Optional[int] = None
) -> int:
    """Công bố — mức đường xét (``check_choice_admit_capacity`` Tier 2): Phần A = nguyện vọng trúng trên
    đường xét + hồ sơ kiểu cũ trỏ đường xét; Phần B = dòng bộ ``admission_path_id`` CHỤP; Phần C = đường xét cuối chụp ở
    dòng khoá."""
    a1 = _part_a_multi_choice(
        models.AdmissionProfileChoice.admission_path_id == admission_path_id,
        exclude_profile_id=exclude_profile_id,
    )
    a2 = _part_a_legacy(lambda column: column == admission_path_id, exclude_profile_id)
    b = _part_b(
        None,
        CouncilDocumentSetRow.admission_path_id == admission_path_id,
        exclude_profile_id=exclude_profile_id,
    )
    c = _part_c(
        None,
        models.AdmissionReviewRow.final_admission_path_id == admission_path_id,
        exclude_profile_id=exclude_profile_id,
    )
    n = await _sum(db, a1, a2, b, c)
    await _report_missing_lock(db, CouncilDocumentSetRow.admission_path_id, "duong_xet")
    return n


async def count_admitted_by_path(
    db: AsyncSession, path_ids: Sequence[int]
) -> Dict[int, int]:
    """Cột "approved" của ma trận chỉ tiêu (``quota_matrix_service._compute_funnel_counts``) — {đường xét:
    số}. Phần A = hai nhánh hôm nay của ma trận (M1 nguyện vọng trúng: ``count(DISTINCT hồ sơ)``; M2 kiểu cũ:
    so ``applied_rules->>'admission_path_id'`` DẠNG CHỮ, không ép kiểu); Phần B = dòng bộ
    ``admission_path_id`` CHỤP; Phần C = đường xét cuối chụp ở dòng khoá. Các cột phễu khác KHÔNG đếm ở đây (giữ nguyên ở
    ma trận)."""
    out: Dict[int, int] = {int(p): 0 for p in path_ids}
    if not out:
        return out
    ap = models.AdmissionProfile
    c = models.AdmissionProfileChoice
    rows = list(out)
    # Khoá nhóm của bốn nhánh ở DẠNG CHỮ (M2 so ``applied_rules`` dạng chữ, không ép kiểu — như cũ) để hợp
    # được trong MỘT câu ``UNION ALL`` (F260: một ảnh chụp cho A, B và C).
    m1 = (
        select(
            cast(c.admission_path_id, String),
            func.count(distinct(c.admission_profile_id)),
        )
        .join(ap, ap.id == c.admission_profile_id)
        .where(c.admission_path_id.in_(rows), c.decision == "admitted", *_in_part_a(ap))
        .group_by(c.admission_path_id)
    )
    fill_text = ap.applied_rules["admission_path_id"].astext
    m2 = (
        select(fill_text, func.count(ap.id))
        .where(
            ap.uses_choice_engine.is_(False),
            fill_text.in_([str(p) for p in rows]),
            *_in_part_a(ap),
        )
        .group_by(fill_text)
    )
    b = _part_b(
        cast(CouncilDocumentSetRow.admission_path_id, String),
        CouncilDocumentSetRow.admission_path_id.in_(rows),
    )
    final_path = models.AdmissionReviewRow.final_admission_path_id
    held = _part_c(cast(final_path, String), final_path.in_(rows))
    for owner_id, n in (await db.execute(union_all(m1, m2, b, held))).all():
        try:
            pid = int(owner_id)
        except (TypeError, ValueError):
            continue
        if pid in out:
            out[pid] += int(n or 0)
    await _report_missing_lock(db, CouncilDocumentSetRow.admission_path_id, "ma_tran")
    return out


# ═══════════════════════════════ GĐ2-A — nhóm ngành ════════════════════════════════════════
def _sum_of_groups(grouped) -> Any:
    """Tổng cột đếm của một câu ``SELECT khoá, count … GROUP BY khoá`` (Σ theo từng ngành thành viên)."""
    s = grouped.subquery()
    return select(func.coalesce(func.sum(list(s.c)[-1]), 0))


def _usage(row) -> Dict[str, int]:
    """Bốn số của một dòng kết quả đếm, đọc cột THEO TÊN và không tính lại — câu SQL thêm cột hay đổi thứ tự cột thì số không lệch."""
    return {
        "publish_count": int(row.publish_count),
        "approved_count": int(row.approved_count),
        "used": int(row.used),
        "held": int(row.held),
    }


async def count_by_group(db: AsyncSession, *, group_id: int) -> Dict[str, int]:
    """GĐ2-A (đặc tả GĐ2 bản 3 §6; ca biên B21): số chỗ đã dùng của MỘT nhóm ngành — ``{"publish_count", "approved_count",
    "used", "held"}``, bốn số nguyên không âm. Nhóm không có, hoặc không thành viên ⇒ bốn số 0.

    * ``publish_count`` / ``approved_count`` (để đối chiếu): Σ cách đếm công bố / Σ cách đếm Phê duyệt cũ trên các học vụ thành viên —
      mỗi phần là ĐÚNG phép đếm của :func:`count_by_academic_info` / :func:`count_by_offering_year` cho từng thành viên, cộng lại.
    * ``used``: số EM KHÁC NHAU chiếm chỗ ở nhóm (:func:`_distinct_profiles`) — em tính ở hai ngành cùng nhóm thì nhóm tính MỘT.
    * ``held``: trong số ấy, bao nhiêu em mới chỉ đang giữ chỗ ở lần xét đã khoá (Phần C). Đã nằm trong ba số kia, đừng cộng thêm.

    MỘT câu SQL (F260): mọi phần của bốn số là câu con vô hướng của một câu ngoài ⇒ một ảnh chụp READ COMMITTED; không có ca một em
    chuyển giữa ba phần A, B, C xen vào hai câu đếm. Không khoá: nơi gọi khoá nếu cần (chốt trần nhóm khoá dòng nhóm trước khi đếm)."""
    m = models.AdmissionQuotaGroupMember
    oai = models.OfferingAcademicInfo
    member_ai = select(m.offering_academic_info_id).where(m.group_id == group_id)
    member_pairs = (
        select(oai.offering_id, oai.academic_year)
        .join(m, m.offering_academic_info_id == oai.id)
        .where(m.group_id == group_id)
    )
    branches = _seat_branches(
        lambda ai_id: ai_id.in_(member_ai),
        lambda offering_id, year: tuple_(offering_id, year).in_(member_pairs),
        lambda ai_id, year: tuple_(ai_id, year).in_(
            select(m.offering_academic_info_id, m.academic_year).where(m.group_id == group_id)
        ),
    )
    # Hai số đối chiếu cộng theo TỪNG thành viên. Phần A: mỗi nguyện vọng / hồ sơ kiểu cũ thuộc ĐÚNG một học vụ, mỗi hồ sơ đúng một cặp
    # (ngành ở khách, năm) ⇒ Σ theo thành viên = đếm trên tập thành viên. Phần B, Phần C: ``count(DISTINCT)`` mỗi ô rồi cộng; mọi thành viên
    # cùng MỘT năm (khoá ngoại ghép năm) ⇒ nhóm theo loại hình = nhóm theo cặp (loại hình, năm).
    b, r, s = CouncilDocumentSetRow, models.AdmissionReviewRow, models.AdmissionReviewSession
    decided_major = _sum_of_groups(_part_b(b.academic_info_id, b.academic_info_id.in_(member_ai)))
    decided_offering = _sum_of_groups(_part_b(b.offering_id, tuple_(b.offering_id, b.academic_year).in_(member_pairs)))
    held_major = _sum_of_groups(
        _part_c(r.final_offering_academic_info_id, r.final_offering_academic_info_id.in_(member_ai))
    )
    held_offering = _sum_of_groups(
        _part_c(r.final_offering_id, tuple_(r.final_offering_id, s.academic_year).in_(member_pairs))
    )

    def _sc(q):
        return func.coalesce(q.scalar_subquery(), 0)

    return _usage(
        (
            await db.execute(
                select(
                    (
                        _sc(branches.published) + _sc(branches.published_legacy) + _sc(decided_major) + _sc(held_major)
                    ).label("publish_count"),
                    (_sc(branches.approved) + _sc(decided_offering) + _sc(held_offering)).label("approved_count"),
                    _sc(_distinct_profiles(*branches)).label("used"),
                    _sc(branches.held).label("held"),
                )
            )
        ).one()
    )


def group_over_ceiling(used: int, incoming: int, ceiling: int) -> bool:
    """CÔNG THỨC DUY NHẤT của trần nhóm ngành: nhóm đang dùng ``used`` chỗ, thêm ``incoming`` em nữa thì có vượt ``ceiling`` không. Lấp vừa đầy
    trần thì được. Hàm thuần, dùng chung cho chốt đổi trạng thái (:func:`check_group_ceiling_for_transition`) và kết quả của lần xét.

    ``incoming`` KHÔNG gồm em đã nằm trong ``used`` (:func:`count_by_group`), không thì một em bị cộng hai lần."""
    return used + incoming > ceiling


# ═══════════════════════════════ GĐ2-B — mọi học vụ trong MỘT câu ══════════════════════════════
async def count_by_academic_infos(
    db: AsyncSession, *, academic_info_ids: Sequence[int]
) -> Dict[int, Dict[str, int]]:
    """GĐ2-B (đặc tả GĐ2-B bản 4 §7.1, F260): số chỗ đã dùng của TỪNG học vụ trong ``academic_info_ids`` bằng MỘT câu SQL (một
    ảnh chụp) — ``{id học vụ: {"publish_count", "approved_count", "used", "held"}}``, bốn số nguyên không âm.

    ``publish_count`` / ``approved_count`` của mỗi học vụ là ĐÚNG phép đếm của :func:`count_by_academic_info` (công bố) và
    :func:`count_by_offering_year` (Phê duyệt cũ, theo ngành + năm CỦA học vụ) — cùng các phần ``_part_a_*`` / ``_part_b`` /
    ``_part_c``, ghép như :func:`count_by_group` (câu con vô hướng TƯƠNG QUAN theo dòng ``offering_academic_info``). ``used``: số EM
    KHÁC NHAU chiếm chỗ ở học vụ (:func:`_distinct_profiles`); ``held``: trong số ấy, bao nhiêu em đang giữ chỗ. Test khoá bằng nhau
    với hai hàm ấy và với ``count_by_group`` (nhóm một thành viên).

    Danh sách rỗng ⇒ ``{}``, không chạy câu nào. Học vụ không có trong CSDL ⇒ vắng khoá. Không khoá; không lọc học vụ đã xoá (nơi gọi
    quyết). Câu báo dòng bộ thiếu khoá đếm chạy như hai hàm gốc (lớp phụ, chỉ ghi log)."""
    ids = sorted({int(i) for i in academic_info_ids})
    if not ids:
        return {}
    rows = (await db.execute(academic_infos_count_statement(ids))).all()
    out = {int(r.academic_info_id): _usage(r) for r in rows}
    await _report_missing_lock(db, CouncilDocumentSetRow.academic_info_id, "thong_tin_hoc_vu")
    await _report_missing_lock(db, CouncilDocumentSetRow.offering_id, "nganh_nam")
    return out


def academic_infos_count_statement(academic_info_ids: Sequence[int]):
    """Câu SQL DUY NHẤT của :func:`count_by_academic_infos` (tách để test biên dịch được, không cần CSDL): mỗi học vụ một dòng, xếp
    theo id, năm cột có nhãn ``academic_info_id``, ``publish_count``, ``approved_count``, ``used``, ``held``. Mỗi câu con vô hướng TƯƠNG
    QUAN ở ĐÚNG cấp của nó với dòng ``offering_academic_info`` ngoài cùng (``correlate(oai)``); ``used`` là hợp của nhiều nhánh nên
    TỪNG nhánh tự khai (:func:`_distinct_profiles`).

    Codex 22-11 lượt 2 B-P5: bản trước đặt điều kiện học vụ của phần hồ sơ kiểu cũ trong câu con ``IN (SELECT path.id …)`` lồng
    THÊM một cấp ⇒ câu ấy không tương quan, ``FROM admission_path, offering_academic_info`` (tích Descartes) ⇒ một hồ sơ kiểu cũ ở
    X làm tăng cả Y. Nay đường xét nằm NGAY trong câu đếm (``path.id = applied_rules->>'admission_path_id'`` — cùng vị từ
    ``_part_a_legacy``) và so ``path.academic_info_id = oai.id`` ở CÙNG cấp, như mọi nhánh khác (:func:`_seat_branches`)."""
    ids = sorted({int(i) for i in academic_info_ids})
    oai = models.OfferingAcademicInfo
    branches = _seat_branches(
        lambda ai_id: ai_id == oai.id,
        lambda offering_id, year: and_(offering_id == oai.offering_id, year == oai.academic_year),
        lambda ai_id, year: and_(ai_id == oai.id, year == oai.academic_year),
    )
    r, s = models.AdmissionReviewRow, models.AdmissionReviewSession
    held_offering = _part_c(None, r.final_offering_id == oai.offering_id, s.academic_year == oai.academic_year)

    def _sc(q):
        return func.coalesce(q.scalar_subquery().correlate(oai), 0)

    return (
        select(
            oai.id.label("academic_info_id"),
            (
                _sc(branches.published) + _sc(branches.published_legacy) + _sc(branches.decided_by_major) + _sc(branches.held)
            ).label("publish_count"),
            (_sc(branches.approved) + _sc(branches.decided_by_offering) + _sc(held_offering)).label("approved_count"),
            _sc(_distinct_profiles(*branches, correlate_to=oai)).label("used"),
            _sc(branches.held).label("held"),
        )
        .where(oai.id.in_(ids))
        .order_by(oai.id)
    )


# ═══════════════════════════════ S2 — đối soát em chưa rõ ngành ═════════════════════════════
#: Em chiếm chỗ của năm mà không ngành nào của năm ấy đếm.
CAUSE_NOT_COUNTED = "not_counted"
#: Các khoá còn đọc được của em dẫn về hai ngành, hoặc hai năm.
CAUSE_KEYS_CONFLICT = "keys_conflict"


class UnclearOccupant(NamedTuple):
    """Một em chiếm chỗ mà không biết chắc ở ngành nào; ``cause`` là một trong hai mã ``CAUSE_*``."""

    profile_id: int
    cause: str


async def unclear_major_occupants(db: AsyncSession, *, academic_year: int) -> List[UnclearOccupant]:
    """Những em chiếm chỗ mà không biết chắc ở ngành nào của năm ``academic_year``, xếp theo mã hồ sơ. Còn một em như vậy thì không biết
    nhóm nào đang thiếu một chỗ ⇒ đề xuất và khoá lần xét phải dừng. Hai phần, hỏi trong MỘT câu SQL (một ảnh chụp); dính cả hai thì ghi
    ``keys_conflict``:

    * ``not_counted``: em chiếm chỗ của năm (Phần A theo năm hồ sơ, Phần B theo năm dòng bộ, Phần C theo năm lần xét) TRỪ mọi em được ít
      nhất một học vụ của năm đếm. "Được đếm" hỏi bằng CHÍNH bảy nhánh của "đã dùng" (:func:`_seat_branches`);
    * ``keys_conflict``: em có thể đã được đếm, nhưng các khoá còn đọc được nói hai ngành hoặc hai năm (:func:`_conflicting_key_queries`).

    Đủ hai phần thì giữ được: em được đếm HỢP em bị nêu = em chiếm chỗ; và ngành nào có một khoá của em dẫn tới thì hoặc ngành ấy đếm em,
    hoặc em bị nêu ở năm của ngành ấy.

    KHÔNG khoá gì: nơi gọi giữ khoá năm trước khi hỏi. Phê duyệt cũ và công bố không hỏi hàm này nên không dừng vì những em ấy."""
    ap, oai = models.AdmissionProfile, models.OfferingAcademicInfo

    def major_of_year(*conditions):
        # Tra học vụ theo khoá của nó cho từng em (EXISTS). Viết ``học vụ IN (câu con)`` thì mỗi em quét lại cả bảng học vụ.
        return select(oai.id).where(oai.academic_year == academic_year, *conditions).correlate_except(oai).exists()

    occupants = union_all(
        _profile_ids(select(func.count(ap.id)).where(ap.academic_year == academic_year, *_in_part_a(ap))),
        _profile_ids(_part_b(None, CouncilDocumentSetRow.academic_year == academic_year)),
        _profile_ids(_part_c(None, models.AdmissionReviewSession.academic_year == academic_year)),
    ).subquery("occupants")
    branches = _seat_branches(
        lambda ai_id: major_of_year(oai.id == ai_id),
        lambda offering_id, year: major_of_year(oai.offering_id == offering_id, oai.academic_year == year),
        lambda ai_id, year: major_of_year(oai.id == ai_id, oai.academic_year == year),
    )
    counted = union_all(*[_profile_ids(q) for q in branches]).subquery("counted")
    not_counted = select(occupants.c.id).except_(select(counted.c.id)).subquery("not_counted")
    conflicts = union_all(*[_profile_ids(q) for q in _conflicting_key_queries(academic_year)]).subquery("conflicts")
    found = union_all(
        select(not_counted.c.id, false().label("keys_conflict")),
        select(conflicts.c.id, true()),
    ).subquery("found")
    rows = await db.execute(select(found.c.id, func.bool_or(found.c.keys_conflict)).group_by(found.c.id).order_by(found.c.id))
    return [
        UnclearOccupant(int(profile_id), CAUSE_KEYS_CONFLICT if keys_conflict else CAUSE_NOT_COUNTED)
        for profile_id, keys_conflict in rows
    ]


def _conflicting_key_queries(academic_year: int) -> List[Any]:
    """Các câu đếm nhận em mà những khoá còn đọc được dẫn về hai ngành, hoặc hai năm. Nêu ở MỌI năm mà một khoá dẫn tới, vì chưa biết năm
    nào đúng. Khoá trống, hoặc trỏ thứ đã xoá, thì không nói gì: so với NULL ra NULL nên không thành mâu thuẫn.

    * Em có Quyết định hiệu lực: ba khoá ở dòng bộ là học vụ, đường xét, loại hình kèm năm. Hỏi cả đường xét dù không nhánh nào của "đã
      dùng" đếm theo nó: nó vẫn là một lời khai về ngành của em. So loại hình và năm cũng là so học vụ, vì mỗi cặp chỉ có một học vụ, kể
      cả học vụ đã xoá mềm.
    * Em chưa có Quyết định: học vụ mà nhánh công bố hay nhánh nguyện vọng thứ nhất dùng để đếm lại ở năm khác năm hồ sơ (gọi lại CHÍNH ba
      nhánh ấy, không viết định nghĩa thứ hai).
    * Hồ sơ kiểu cũ còn ``applied_rules.academic_info_id``: không nhánh nào đếm theo nó, nên nó phải trỏ đúng học vụ của đường xét, và cùng
      năm hồ sơ. Đường xét mất rồi thì em chỉ còn được đếm ở ngành ghi trên khách, nên nó phải cùng loại hình với ngành ấy.

    Ngành ở khách lệch nguyện vọng thì KHÔNG nêu: em đã được tính ở cả hai ngành. Em đang giữ chỗ không có ca nào ở đây: ô cuối chụp từ đúng
    một nguyện vọng, và đang khoá thì không dời được năm của học vụ."""
    ap, lead, b = models.AdmissionProfile, models.Lead, CouncilDocumentSetRow
    oai, path = models.OfferingAcademicInfo, models.AdmissionPath

    major, row_path, path_major = aliased(oai), aliased(path), aliased(oai)
    decided = (
        _part_b(
            None,
            or_(
                b.academic_year == academic_year,
                major.academic_year == academic_year,
                path_major.academic_year == academic_year,
            ),
            or_(
                major.academic_year != b.academic_year,
                path_major.academic_year != b.academic_year,
                major.offering_id != b.offering_id,
                path_major.offering_id != b.offering_id,
                path_major.offering_id != major.offering_id,
            ),
        )
        .outerjoin(major, major.id == b.academic_info_id)
        .outerjoin(row_path, row_path.id == b.admission_path_id)
        .outerjoin(path_major, path_major.id == row_path.academic_info_id)
    )

    def in_another_year(ai_id, _profile_year=None):
        return (
            select(oai.id)
            .where(
                oai.id == ai_id,
                oai.academic_year != ap.academic_year,
                or_(oai.academic_year == academic_year, ap.academic_year == academic_year),
            )
            .correlate_except(oai)
            .exists()
        )

    crossed = _seat_branches(in_another_year, lambda _offering_id, _year: false(), in_another_year)

    rule_major, rule_path, rule_path_major = aliased(oai), aliased(path), aliased(oai)
    legacy = (
        _part_a_legacy(lambda _path_id: true(), None)
        .join(rule_major, rule_major.id == _legacy_major_id(ap))
        .outerjoin(rule_path, rule_path.id == _legacy_path_id(ap))
        .outerjoin(rule_path_major, rule_path_major.id == rule_path.academic_info_id)
        .outerjoin(lead, lead.id == ap.lead_id)
        .where(
            or_(
                ap.academic_year == academic_year,
                rule_major.academic_year == academic_year,
                rule_path_major.academic_year == academic_year,
            ),
            or_(
                rule_major.academic_year != ap.academic_year,
                rule_path_major.id != rule_major.id,
                and_(rule_path_major.id.is_(None), lead.offering_id != rule_major.offering_id),
            ),
        )
    )
    return [decided, crossed.published, crossed.published_legacy, crossed.first_choice, legacy]


async def major_claims(db: AsyncSession, profile_ids: Iterable[int]) -> Dict[int, Tuple[int, ...]]:
    """{mã hồ sơ: các học vụ mà một khoá còn đọc được của em trỏ tới, xếp theo id}; em không còn khoá nào thì vắng. Đúng những khoá mà phép
    đối soát so với nhau (:func:`_conflicting_key_queries`), thêm ngành ghi ở khách của em chưa có Quyết định.

    CHỈ để câu báo nói em có thể ở ngành nào. Đừng đếm hay chặn theo nó: nó nêu mọi nơi có thể, không nói nơi nào đúng."""
    ids = sorted({int(i) for i in profile_ids})
    if not ids:
        return {}
    ap, lead, c = models.AdmissionProfile, models.Lead, models.AdmissionProfileChoice
    oai, path, b, d = models.OfferingAcademicInfo, models.AdmissionPath, CouncilDocumentSetRow, _effective_row()

    def decided(key):
        return select(d.c.profile_id.label("profile_id"), key.label("ai_id")).select_from(d).join(b, b.id == d.c.set_row_id)

    def undecided(key):
        return select(ap.id, key).select_from(ap).where(no_effective_row(ap.id))

    claims = union_all(
        decided(b.academic_info_id),
        decided(path.academic_info_id).join(path, path.id == b.admission_path_id),
        decided(oai.id).join(oai, and_(oai.offering_id == b.offering_id, oai.academic_year == b.academic_year)),
        undecided(path.academic_info_id)
        .join(c, c.admission_profile_id == ap.id)
        .join(path, path.id == c.admission_path_id)
        .where(or_(c.decision == "admitted", and_(*_first_choice_none_admitted()))),
        undecided(path.academic_info_id).join(path, path.id == _legacy_path_id(ap)).where(ap.uses_choice_engine.is_(False)),
        undecided(_legacy_major_id(ap)).where(ap.uses_choice_engine.is_(False)),
        undecided(oai.id)
        .join(lead, lead.id == ap.lead_id)
        .join(oai, and_(oai.offering_id == lead.offering_id, oai.academic_year == ap.academic_year)),
    ).subquery("claims")
    rows = await db.execute(
        select(claims.c.profile_id, oai.id)
        .join(oai, oai.id == claims.c.ai_id)
        .where(claims.c.profile_id.in_(ids))
        .distinct()
        .order_by(claims.c.profile_id, oai.id)
    )
    found: Dict[int, List[int]] = {}
    for profile_id, ai_id in rows:
        found.setdefault(int(profile_id), []).append(int(ai_id))
    return {profile_id: tuple(ai_ids) for profile_id, ai_ids in found.items()}


# ═══════════════════════════════ "đã chiếm chỗ chưa" ═══════════════════════════════════════
async def has_effective_row(db: AsyncSession, profile_id: int) -> bool:
    return bool(
        (
            await db.execute(
                select(
                    select(CouncilDecisionRow.id)
                    .where(
                        CouncilDecisionRow.profile_id == profile_id,
                        text(EFFECTIVE_ROW_CONDITION),
                    )
                    .exists()
                )
            )
        ).scalar()
    )


async def is_occupying(db: AsyncSession, profile) -> bool:
    """``is_already_occupying`` của Phê duyệt cũ: trạng thái chiếm chỗ HOẶC có dòng Quyết định hiệu lực (em
    đã được đếm ở Phần B — duyệt kiểu cũ cho em ấy không cộng thêm chỗ — đặc tả 5.4)."""
    if profile.status in OCCUPYING_STATUSES:
        return True
    return await has_effective_row(db, profile.id)


# ═══════════════════════════════ N4 — ngành ĐÓNG tuyển (chỉ tiêu 0) ═══════════════════════════════
def is_offering_closed(quota: Optional[int]) -> bool:
    """N4 (owner 20-11, ``gd2/QUYET-DINH-OWNER-H1-VA-N4-2026-11-20.md``; luật 19–20-11 "trống ≠ 0, 0 đóng tuyệt đối") —
    MỘT nguồn cho câu hỏi "ngành đã ĐÓNG tuyển vì chỉ tiêu năm 0". Hàm thuần: ``quota`` là giá trị đã đọc DƯỚI khoá dòng
    học vụ của nơi gọi.

    * ``None`` (chỉ tiêu TRỐNG) KHÔNG phải đóng — nút Phê duyệt cũ hiểu là không giới hạn (owner giữ nguyên).
    * Âm (chỉ có qua SQL tay — cột không có CHECK ≥ 0, lược đồ ``ge=0``) cũng coi là ĐÓNG: chặn chặt hơn, không mở cửa nào."""
    return quota is not None and quota <= 0


# ═══════════════════════════════ F230 — sổ khoá của giao dịch (chốt ở transition()) ═════════════
#: Khoá ``Session.info``: những gì giao dịch HIỆN TẠI đã khoá qua module này — id học vụ (``ai``), id đường xét (``path``), id nhóm ngành
#: (``group``), năm (``years`` — khoá năm chia sẻ). Gắn với giao dịch GỐC (``Session.get_transaction()``): giao dịch mới ⇒ sổ mới. Chỉ để chốt ở
#: :func:`check_quota_locked_for_transition` đọc — KHÔNG phải nguồn của khoá (khoá thật là khoá của PostgreSQL). Giới hạn đã biết:
#: khoá lấy trong một SAVEPOINT đã lùi thì PostgreSQL đã nhả mà sổ vẫn ghi — các đường F230 khoá NGOÀI savepoint của từng mục.
_LOCK_BOOK_KEY = "qos_so_khoa_giao_dich"


def _lock_book(db: AsyncSession) -> Optional[Dict[str, Any]]:
    """Sổ khoá của giao dịch gốc hiện tại; ``None`` khi phiên không phải ``Session`` thật (test giả lập)."""
    s = getattr(db, "sync_session", None)
    if not isinstance(s, Session):
        return None
    tx = s.get_transaction()
    book = s.info.get(_LOCK_BOOK_KEY)
    if book is None or book["tx"] is not tx:
        book = {"tx": tx, "ai": set(), "path": set(), "group": set(), "years": set()}
        s.info[_LOCK_BOOK_KEY] = book
    return book


def _record_locks(
    db: AsyncSession,
    *,
    ai: Iterable[int] = (),
    path: Iterable[int] = (),
    group: Iterable[int] = (),
    years: Iterable[int] = (),
) -> None:
    book = _lock_book(db)
    if book is not None:
        book["ai"].update(int(x) for x in ai)
        book["path"].update(int(x) for x in path)
        book["group"].update(int(x) for x in group)
        book["years"].update(int(x) for x in years)


# ═══════════════════════════════ THỨ TỰ KHOÁ CHUẨN của dòng chỉ tiêu (F259) ═════════════════
def _groups_of_locked_tables(ai_ids: Iterable[int], *columns):
    """Nhóm ngành có thành viên trong ``ai_ids``, xếp theo id, CHỈ của năm có bảng chỉ tiêu ĐÃ KHOÁ: bảng còn nháp thì trần chưa có hiệu lực,
    không khoá và không chặn. MỘT nguồn cho dòng phải khoá, sổ khoá và nhóm phải hỏi trần."""
    g, m, t = models.AdmissionQuotaGroup, models.AdmissionQuotaGroupMember, models.AdmissionQuotaTable
    return (
        select(*columns)
        .where(
            g.id.in_(select(m.group_id).where(m.offering_academic_info_id.in_(sorted(ai_ids)))),
            g.academic_year.in_(select(t.academic_year).where(t.status == QUOTA_TABLE_LOCKED)),
        )
        .order_by(g.id)
    )


async def lock_quota_cells(
    db: AsyncSession, oai_ids: Iterable[Optional[int]], path_ids: Iterable[Optional[int]], *, lock_groups: bool = True
) -> None:
    """THỨ TỰ KHOÁ CHUẨN cho MỌI dòng chỉ tiêu một giao dịch sẽ dùng (F259 — Codex lần 15):
    ``offering_academic_info`` id TĂNG DẦN trong MỘT câu, RỒI ``admission_path`` id TĂNG DẦN trong MỘT câu.
    Nơi gọi khoá mọi hồ sơ (id tăng dần) TRƯỚC. Mọi lần khoá dòng chỉ tiêu SAU đó trong cùng giao dịch
    (``_resolve_quota_context``, ``check_choice_admit_capacity``) chỉ khoá LẠI dòng đã giữ ⇒ không chờ ⇒
    không vòng chờ với giao dịch khác cùng thứ tự (ghi nhận, Phê duyệt cũ, công bố, Phê duyệt hàng loạt).

    CUỐI CÙNG là dòng ``admission_quota_group`` của các học vụ ấy (id TĂNG DẦN, MỘT câu): hai em ở hai ngành KHÁC nhau cùng nhóm không chạm
    chung học vụ hay đường xét nào ⇒ không có khoá này thì cả hai cùng lấy được chỗ cuối của nhóm. Người sửa bảng chỉ tiêu giữ khoá năm ĐỘC
    QUYỀN, còn nơi gọi hàm này giữ khoá năm chia sẻ ⇒ hai bên không gặp nhau ở dòng nhóm.

    ``lock_groups=False`` CHỈ cho đường TRẢ chỗ (rút, chốt rút sau hoàn tiền, trả về Nháp): số của nhóm chỉ giảm, nên người đang đếm để đưa
    em khác vào có không thấy cũng chỉ chặn sớm, không bao giờ vượt trần. Không xin dòng nhóm vì đường hoàn tiền tới bước chốt rút khi ĐÃ
    giữ dòng khách, trong khi đường VÀO giữ dòng nhóm rồi mới xin dòng khách: hai ngành khác nhau cùng nhóm là đủ để hai bên chờ vòng.
    Đường VÀO không bao giờ được giữ dòng khách trước khi gọi hàm này."""
    oai = sorted({int(x) for x in oai_ids if x is not None})
    if oai:
        t = models.OfferingAcademicInfo
        await db.execute(select(t.id).where(t.id.in_(oai)).order_by(t.id).with_for_update())
    paths = sorted({int(x) for x in path_ids if x is not None})
    if paths:
        t = models.AdmissionPath
        await db.execute(select(t.id).where(t.id.in_(paths)).order_by(t.id).with_for_update())
    groups: List[int] = []
    if oai and lock_groups:
        groups = list(
            (await db.execute(_groups_of_locked_tables(oai, models.AdmissionQuotaGroup.id).with_for_update())).scalars()
        )
    _record_locks(db, ai=oai, path=paths, group=groups)  # F230: sổ khoá cho chốt ở transition()


async def quota_cells_of_set_rows(
    db: AsyncSession, set_row_ids: Iterable[Optional[int]]
) -> Tuple[Set[int], Set[int]]:
    """(id ``offering_academic_info``, id ``admission_path``) mà các dòng bộ chiếm ở Phần B — học vụ theo
    ``academic_info_id`` CHỤP và theo cặp ``offering_id`` + năm CHỤP (phủ cả hai cách Phê duyệt cũ chọn dòng),
    đường xét theo ``admission_path_id`` CHỤP. MỘT nguồn cho ô chụp của dòng sắp chiếm chỗ và ô mất chỗ của dòng sắp tắt
    (:func:`lock_quota_for_change` — khoá + cảnh báo). Câu dò theo cặp đọc tập học vụ của năm CHỤP ⇒ gọi SAU khoá năm (P2)."""
    ids = sorted({int(x) for x in set_row_ids if x is not None})
    if not ids:
        return set(), set()
    b = CouncilDocumentSetRow
    lock = (
        await db.execute(
            select(b.academic_info_id, b.offering_id, b.academic_year, b.admission_path_id)
            .where(b.id.in_(ids))
            .distinct()
        )
    ).all()
    oai = models.OfferingAcademicInfo
    ai_ids = {k.academic_info_id for k in lock if k.academic_info_id is not None}
    cap = sorted(
        {(k.offering_id, k.academic_year) for k in lock if k.offering_id is not None}
    )
    if cap:
        ai_ids |= set(
            (
                await db.execute(
                    select(oai.id).where(tuple_(oai.offering_id, oai.academic_year).in_(cap))
                )
            ).scalars()
        )
    return ai_ids, {k.admission_path_id for k in lock if k.admission_path_id is not None}


def _ids(values: Iterable[Optional[int]]) -> List[int]:
    return sorted({int(x) for x in values if x is not None})


async def _years_of(db: AsyncSession, set_row_ids: Sequence[int], profile_ids: Sequence[int]) -> Set[int]:
    """Năm mà bước dò ô theo cặp (loại hình, năm) đọc: năm CHỤP của dòng bộ (:func:`quota_cells_of_set_rows`) + năm hồ sơ
    (:func:`part_a_cells_of_profiles` — ``lead.offering_id`` + ``admission_profile.academic_year``)."""
    years: Set[int] = set()
    if set_row_ids:
        b = CouncilDocumentSetRow
        years |= set((await db.execute(select(b.academic_year).where(b.id.in_(set_row_ids)).distinct())).scalars())
    if profile_ids:
        ap = models.AdmissionProfile
        years |= set((await db.execute(select(ap.academic_year).where(ap.id.in_(profile_ids)).distinct())).scalars())
    return {int(y) for y in years if y is not None}


async def lock_years_of_change(
    db: AsyncSession,
    *,
    set_ids: Iterable[Optional[int]] = (),
    decision_ids: Iterable[Optional[int]] = (),
    row_ids: Iterable[Optional[int]] = (),
) -> FrozenSet[int]:
    """P2 (Codex PR-1 GĐ1 lượt 2, 21-11): KHOÁ NĂM CHIA SẺ (``app.core.review_year_lock.lock_review_years_shared`` — MỘT định
    nghĩa) của mọi năm mà một thao tác Quyết định CÓ THỂ chạm, gọi Ở ĐẦU thao tác — TRƯỚC mọi khoá dòng (lượt gửi, gốc chuỗi, …,
    hồ sơ, ô chỉ tiêu). Lệnh tạo / dời năm / xoá / khôi phục học vụ (khoá năm ĐỘC QUYỀN) không chen được giữa bước dò ô theo cặp
    (loại hình, năm) và lúc commit ⇒ không có học vụ "vừa xuất hiện" vắng khỏi tập khoá + cảnh báo.

    Phạm vi đọc TRƯỚC khoá (tập rộng, chưa khoá gì): dòng bộ của ``set_ids`` (ghi nhận; dòng THÊM của điều chỉnh); dòng
    Quyết định ``row_ids`` (dòng BỎ của điều chỉnh); mọi dòng của văn bản ``decision_ids`` + dòng nó đã bỏ + dòng của văn bản đích
    nếu nó là văn bản huỷ (huỷ hiệu lực / huỷ ghi nhận) — năm chụp của dòng bộ nguồn và năm của hồ sơ. Trả tập năm đã khoá cho
    :func:`lock_quota_for_change` kiểm lại dưới khoá hồ sơ."""
    r, b, cd = CouncilDecisionRow, CouncilDocumentSetRow, CouncilDecision
    sets, decisions, rows = _ids(set_ids), _ids(decision_ids), _ids(row_ids)
    pairs: List[Any] = []
    conditions = []
    if decisions:
        targets = select(cd.huy_qd_id).where(cd.id.in_(decisions), cd.huy_qd_id.is_not(None))
        conditions += [r.decision_id.in_(decisions), r.decision_id.in_(targets), r.bi_bo_boi_id.in_(decisions)]
    if rows:
        conditions.append(r.id.in_(rows))
    if conditions:
        pairs += (await db.execute(select(r.set_row_id, r.profile_id).where(or_(*conditions)))).all()
    if sets:
        pairs += (await db.execute(select(b.id, b.profile_id).where(b.set_id.in_(sets)))).all()
    years = await _years_of(db, _ids(p[0] for p in pairs), _ids(p[1] for p in pairs))
    await lock_review_years_shared(db, years)
    _record_locks(db, years=years)
    return frozenset(years)


class QuotaChange:
    """Các ô chỉ tiêu mà MỘT thao tác ghi văn bản (ghi nhận / bổ sung, điều chỉnh, huỷ hiệu lực, huỷ ghi nhận) làm TĂNG số đếm —
    MỘT nguồn cho khoá (:func:`lock_quota_for_change`) và cảnh báo (:func:`quota_warnings_after_change`).

    * ``snapshot_*``: ô CHỤP của dòng sắp chiếm chỗ (Phần B — dòng ghi nhận / thêm / bật lại) ⇒ cảnh báo khi VƯỢT sau ghi (N9 /
      K-1);
    * ``current_*``: ô HIỆN TẠI (Phần A) của em sắp mất dòng hiệu lực mà vẫn chiếm chỗ — KỂ CẢ ô cũng là ô chụp (ô HAI VAI —
      C2-2) ⇒ cảnh báo khi số chính TĂNG so với ``before`` VÀ vượt (ô hai vai: vượt là báo, như ô chụp), bản ghi mang số trước;
    * ``before``: {(``"nganh"`` | ``"duong_xet"``, id): số chính} TRƯỚC khi ghi, đếm DƯỚI khoá — mọi ô ``current_*`` có chỉ tiêu.

    Ô MẤT chỗ (C2-1) chỉ được KHOÁ (không cảnh báo — số đếm ở đó không tăng vì chúng) nên không nằm ở đây."""

    __slots__ = ("snapshot_ai_ids", "snapshot_path_ids", "current_ai_ids", "current_path_ids", "before")

    def __init__(self, snapshot_ai_ids, snapshot_path_ids, current_ai_ids, current_path_ids, before):
        self.snapshot_ai_ids = frozenset(snapshot_ai_ids)
        self.snapshot_path_ids = frozenset(snapshot_path_ids)
        self.current_ai_ids = frozenset(current_ai_ids)
        self.current_path_ids = frozenset(current_path_ids)
        self.before: Dict[Tuple[str, int], int] = dict(before)


async def lock_quota_for_change(
    db: AsyncSession,
    *,
    locked_years: Iterable[int],
    set_row_ids: Iterable[Optional[int]],
    returning_profile_ids: Iterable[Optional[int]],
    released_set_row_ids: Iterable[Optional[int]] = (),
    entering_profile_ids: Iterable[Optional[int]] = (),
) -> QuotaChange:
    """C2 (owner 21-11 — CHẶN F230): khoá MỌI ô chỉ tiêu mà thao tác làm đổi số đếm bằng MỘT lần :func:`lock_quota_cells`
    (gọi nhiều lần là phá thứ tự tăng dần F259 ⇒ vòng chờ với Phê duyệt hàng loạt / công bố đang khoá [thấp, cao]); rồi đếm số
    "trước" DƯỚI khoá. Nơi gọi: SAU khi khoá hồ sơ, TRƯỚC mọi câu ghi.

    Ô TĂNG (cảnh báo — :class:`QuotaChange`):

    * ô CHỤP của dòng ``set_row_ids`` sắp chiếm chỗ (ghi nhận / thêm / bật lại);
    * ô HIỆN TẠI (:func:`part_a_cells_of_profiles`) của em ``returning_profile_ids`` sắp mất dòng hiệu lực (B → A). Vì sao khoá:
      Phê duyệt cũ / công bố đồng thời ở ô ấy phải CHỜ thao tác này commit rồi mới đếm (thấy em đã về Phần A).

    Ô MẤT chỗ (C2-1 — Codex PR-1 lượt 2; chỉ khoá): ô CHỤP của dòng ``released_set_row_ids`` sắp tắt / bị bỏ, và ô Phần A mà em
    ``entering_profile_ids`` ĐANG được đếm (sắp được thêm dòng hiệu lực, A → B — ``counted_now``). Vì sao khoá: một văn bản KHÁC
    chuỗi đang so "trước / sau" ở cùng ô (đã đọc 31 / 30 dưới khoá) phải thấy chỗ ta trả TRƯỚC hoặc SAU cả lần so — không thì nó
    trả 1 chỗ giữa chừng, văn bản kia đưa em về (31) rồi so 31 với 31 và mất cảnh báo.

    P2: ``locked_years`` = tập năm :func:`lock_years_of_change` đã khoá ở đầu thao tác (bắt buộc — không thể quên khoá năm). Năm
    THẬT của dòng bộ + hồ sơ (đọc lại dưới khoá hồ sơ) ngoài tập ấy (hồ sơ vừa đổi năm ở nơi khác) ⇒ 409 "thử lại": khoá thêm năm
    sau khi đã giữ khoá dòng là phá thứ tự."""
    gain, lost = _ids(set_row_ids), _ids(released_set_row_ids)
    returning, entering = _ids(returning_profile_ids), _ids(entering_profile_ids)
    missing = await _years_of(db, gain + lost, returning + entering) - set(locked_years)
    if missing:
        log.warning("quota_nam_ngoai_khoa_nam", years=sorted(missing))
        raise ConflictError(CONFLICT_MESSAGE)
    snapshot_ai, snapshot_path = await quota_cells_of_set_rows(db, gain)
    current_ai, current_path = await part_a_cells_of_profiles(db, returning)
    lost_ai, lost_path = await quota_cells_of_set_rows(db, lost)
    leaving_ai, leaving_path = await part_a_cells_of_profiles(db, entering, counted_now=True)
    await lock_quota_cells(
        db,
        snapshot_ai | current_ai | lost_ai | leaving_ai,
        snapshot_path | current_path | lost_path | leaving_path,
    )
    # C2-2 (Codex PR-1 lượt 2): đếm trước MỌI ô hiện tại — KỂ CẢ ô hai vai (cũng là ô chụp); bỏ ô ấy khỏi tập TRƯỚC khi đếm thì
    # cảnh báo của nó thiếu số trước + câu owner.
    return QuotaChange(
        snapshot_ai,
        snapshot_path,
        current_ai,
        current_path,
        await _main_used(db, current_ai, current_path),
    )


# ═══════════════════════════════ F230 — đường đổi số chỗ NGOÀI văn bản Hội đồng ═══════════════════════
# Codex 22-11 A-P4; thiết kế ``phat-hanh-gd1/pr-f230/THIET-KE-PHA1-2026-11-22.md``; owner Q1–Q5 (``QUYET-DINH-OWNER-F230-…``).
# Phê duyệt đơn / lô, công bố, chuyển chờ (TĂNG); rút, trả về Nháp, chốt rút sau hoàn tiền (GIẢM) đổi số của ô mà một văn bản
# Hội đồng đang so "trước / sau" (C2) ⇒ khoá ĐỦ ô theo CÙNG thứ tự của PR-1: khoá năm chia sẻ → dòng (hồ sơ …) → MỘT lần
# :func:`lock_quota_cells`. CHỈ khoá — luật chặn / cảnh báo của từng đường GIỮ NGUYÊN (owner Q1, Q2, Q4).
OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE = (
    "Lỗi hệ thống: chuyển trạng thái làm đổi số chỗ chỉ tiêu mà chưa khoá ô chỉ tiêu — đã ghi log, không chuyển."
)


async def _effective_set_rows_of_profiles(db: AsyncSession, profile_ids: Sequence[int]) -> List[int]:
    """Id dòng bộ nguồn của các dòng Quyết định HIỆU LỰC của các hồ sơ (Phần B — ô chụp)."""
    if not profile_ids:
        return []
    r = CouncilDecisionRow
    return _ids(
        (
            await db.execute(
                select(r.set_row_id).where(r.profile_id.in_(list(profile_ids)), text(EFFECTIVE_ROW_CONDITION))
            )
        ).scalars()
    )


class _SnapshotSeats(NamedTuple):
    """Chỗ đếm theo khoá đã CHỤP, không theo giá trị hiện tại của hồ sơ. Đọc MỘT lần rồi dùng cho cả phép kiểm năm lẫn tập ô, để năm và ô
    không lệch nhau. Rỗng cả hai ⇒ em không có chỗ nào ngoài Phần A."""

    set_row_ids: List[int]  #: Phần B: dòng bộ nguồn của các dòng Quyết định hiệu lực
    held: Sequence[Any]  #: Phần C: mỗi chỗ đang giữ một dòng (năm của lần xét, học vụ cuối, đường xét cuối)


async def _snapshot_seats_of_profiles(db: AsyncSession, profile_ids: Sequence[int]) -> _SnapshotSeats:
    if not profile_ids:
        return _SnapshotSeats([], [])
    r, s = models.AdmissionReviewRow, models.AdmissionReviewSession
    held = await db.execute(
        _held_rows(s.academic_year, r.final_offering_academic_info_id, r.final_admission_path_id).where(
            r.profile_id.in_(list(profile_ids))
        )
    )
    return _SnapshotSeats(await _effective_set_rows_of_profiles(db, profile_ids), held.all())


async def _years_of_profiles(
    db: AsyncSession, profile_ids: Sequence[int], *, seats: Optional[_SnapshotSeats] = None
) -> Set[int]:
    """Năm mà bước dò ô của :func:`profile_quota_cells` đọc: năm hồ sơ + năm chụp của dòng bộ của dòng hiệu lực + năm của lần xét đang giữ
    chỗ cho em. ``seats``: như ở hàm ấy."""
    if seats is None:
        seats = await _snapshot_seats_of_profiles(db, profile_ids)
    return await _years_of(db, seats.set_row_ids, profile_ids) | {int(h.academic_year) for h in seats.held}


async def _first_choice_cells(db: AsyncSession, profile_ids: Sequence[int]) -> Tuple[Set[int], Set[int]]:
    """(id học vụ, id đường xét) của nguyện vọng THỨ NHẤT, với hồ sơ chưa nguyện vọng nào trúng: nơi "đã dùng" sẽ tính em khi em được duyệt
    bằng nút Phê duyệt cũ. CÙNG điều kiện với :func:`_part_a_first_choice`, kể cả "học vụ cùng năm với hồ sơ"."""
    if not profile_ids:
        return set(), set()
    ap, path, c = models.AdmissionProfile, models.AdmissionPath, models.AdmissionProfileChoice
    oai = models.OfferingAcademicInfo
    rows = (
        await db.execute(
            select(oai.id, path.id)
            .select_from(ap)
            .join(c, c.admission_profile_id == ap.id)
            .join(path, path.id == c.admission_path_id)
            .join(oai, oai.id == path.academic_info_id)
            .where(ap.id.in_(list(profile_ids)), *_first_choice_none_admitted(), oai.academic_year == ap.academic_year)
        )
    ).all()
    return {ai_id for ai_id, _ in rows}, {path_id for _, path_id in rows}


async def profile_quota_cells(
    db: AsyncSession,
    profile_ids: Iterable[Optional[int]],
    *,
    seats: Optional[_SnapshotSeats] = None,
) -> Tuple[Set[int], Set[int]]:
    """MỘT nguồn (F230): (id học vụ, id đường xét) mà các hồ sơ CÓ THỂ chiếm, BẤT KỂ trạng thái hiện tại:

    * mọi ô Phần A (:func:`part_a_cells_of_profiles` ``assume_occupying``: ngành theo lead + năm, nguyện vọng trúng, đường xét kiểu cũ);
    * ô của nguyện vọng thứ nhất khi em chưa có nguyện vọng trúng (:func:`_first_choice_cells`);
    * ô chụp của dòng Quyết định hiệu lực (Phần B, :func:`quota_cells_of_set_rows`) và ô cuối của chỗ đang giữ (Phần C).

    Một tập cho cả đường VÀO lẫn RA khỏi trạng thái chiếm chỗ (rộng hơn cần — chủ ý: không phân nhánh theo cạnh). Gọi SAU khoá năm +
    khoá hồ sơ. ``seats``: các chỗ theo khoá chụp ĐÃ đọc (nơi gọi đọc một lần cho cả năm lẫn ô); ``None`` ⇒ tự đọc."""
    ids = _ids(profile_ids)
    if seats is None:
        seats = await _snapshot_seats_of_profiles(db, ids)
    a_ai, a_path = await part_a_cells_of_profiles(db, ids, assume_occupying=True)
    first_ai, first_path = await _first_choice_cells(db, ids)
    b_ai, b_path = await quota_cells_of_set_rows(db, seats.set_row_ids)
    c_ai = {h.final_offering_academic_info_id for h in seats.held}
    c_path = {h.final_admission_path_id for h in seats.held}
    return a_ai | first_ai | b_ai | c_ai, a_path | first_path | b_path | c_path


async def lock_years_of_profiles(db: AsyncSession, profile_ids: Iterable[Optional[int]]) -> FrozenSet[int]:
    """F230: khoá năm CHIA SẺ, CÓ CHỜ, của các hồ sơ (:func:`_years_of_profiles`) — gọi TRƯỚC khi khoá dòng hồ sơ
    (đọc phạm vi khi CHƯA khoá; :func:`lock_quota_for_profiles` kiểm lại dưới khoá hồ sơ). Thứ tự + lý do không vòng chờ:
    ``app.core.review_year_lock`` (đoạn F230)."""
    years = await _years_of_profiles(db, _ids(profile_ids))
    await lock_review_years_shared(db, years)
    _record_locks(db, years=years)
    return frozenset(years)


async def try_lock_years_of_profiles(
    db: AsyncSession, profile_ids: Iterable[Optional[int]], *, busy_message: str = CONFLICT_MESSAGE
) -> FrozenSet[int]:
    """F230: bản KHÔNG CHỜ (hồ sơ ĐÃ bị khoá ở ``deps.py`` — Công bố, Chuyển chờ, Trả về Nháp; đường dẫn thư). Một giao dịch đang
    giữ / chờ khoá năm ĐỘC QUYỀN (cấu hình cùng năm) ⇒ 409 (owner Q3) — không chờ khi đang giữ dòng hồ sơ ⇒ không khép vòng.
    ``busy_message``: câu của 409 — mặc định câu "thử lại" chung; đường ứng viên tự rút qua thư dùng câu owner riêng
    (``magic_link_service.WITHDRAW_CONFIG_BUSY_MESSAGE``)."""
    years = await _years_of_profiles(db, _ids(profile_ids))
    if not await try_lock_review_years_shared(db, years):
        log.info("quota_khoa_nam_ban_thu_khong_lay_duoc", years=sorted(years))
        raise ConflictError(busy_message)
    _record_locks(db, years=years)
    return frozenset(years)


async def lock_quota_for_profiles(
    db: AsyncSession,
    *,
    locked_years: Iterable[int],
    profile_ids: Iterable[Optional[int]],
    extra_ai_ids: Iterable[Optional[int]] = (),
    extra_path_ids: Iterable[Optional[int]] = (),
    lock_groups: bool = True,
) -> Tuple[Set[int], Set[int]]:
    """F230: khoá MỘT lần (:func:`lock_quota_cells`, F259) mọi ô các hồ sơ có thể chiếm (:func:`profile_quota_cells`) ∪ ô thêm
    của nơi gọi (học vụ cổng chỉ tiêu của Phê duyệt cũ, ô nguyện vọng của công bố…) — THAY lần khoá ô sẵn có của đường ấy (các câu
    ``FOR UPDATE`` theo id về sau chỉ khoá lại dòng đã giữ). Gọi SAU khi khoá hồ sơ, TRƯỚC mọi câu ghi / cổng chỉ tiêu.

    ``locked_years`` bắt buộc (= kết quả :func:`lock_years_of_profiles` / :func:`try_lock_years_of_profiles`): năm THẬT dưới khoá
    hồ sơ ngoài tập đã khoá (hồ sơ vừa đổi năm ở nơi khác) ⇒ 409 "thử lại" — khoá thêm năm sau khi giữ dòng là phá thứ tự.

    ``lock_groups=False``: chỉ cho đường TRẢ chỗ, lý do ở :func:`lock_quota_cells`."""
    ids = _ids(profile_ids)
    # Dòng hiệu lực và chỗ đang giữ đọc MỘT lần (dưới khoá hồ sơ) cho cả phép kiểm năm lẫn tập ô.
    seats = await _snapshot_seats_of_profiles(db, ids)
    missing = await _years_of_profiles(db, ids, seats=seats) - set(locked_years)
    if missing:
        log.warning("quota_nam_ngoai_khoa_nam", years=sorted(missing), where="lock_quota_for_profiles")
        raise ConflictError(CONFLICT_MESSAGE)
    ai, path = await profile_quota_cells(db, ids, seats=seats)
    ai |= {int(x) for x in extra_ai_ids if x is not None}
    path |= {int(x) for x in extra_path_ids if x is not None}
    await lock_quota_cells(db, ai, path, lock_groups=lock_groups)
    return ai, path


def _enters_occupying(old_status: Optional[str], new_status: str) -> bool:
    """Em từ NGOÀI vào trạng thái chiếm chỗ: chuyển DUY NHẤT làm số của nhóm tăng. MỘT nguồn cho "có đòi khoá dòng nhóm" và "có hỏi trần"."""
    return old_status not in OCCUPYING_STATUSES and new_status in OCCUPYING_STATUSES


async def check_quota_locked_for_transition(db: AsyncSession, profile: Any, old_status: Optional[str], new_status: str) -> None:
    """F230 — CHỐT ở tầng chủ sở hữu trạng thái (``admission_state_service.transition``; owner Q5): chuyển trạng thái làm đổi số
    chỗ — VÀO / RA khỏi :data:`OCCUPYING_STATUSES`, hoặc sang :data:`RELEASED_STATUSES` khi em còn dòng Quyết định hiệu lực (Phần
    B) hay đang giữ chỗ (Phần C) — mà giao dịch CHƯA khoá năm + ĐỦ ô (:func:`profile_quota_cells`) qua module này ⇒ ``ServiceError``
    (500) + log lỗi. Em VÀO trạng thái chiếm chỗ thì đòi thêm nhóm ngành của các ô ấy; em RA thì không (lý do ở :func:`lock_quota_cells`).
    Đường mới quên khoá bị chặn ngay ở test thay vì lặng lẽ làm mất cảnh báo của văn bản Hội đồng hay để hai em cùng lấy chỗ cuối của
    nhóm."""
    book = _lock_book(db)
    if book is None:
        # Phiên không phải ``Session`` thật (test đơn vị giả lập ``AsyncSession`` bằng MagicMock — không có CSDL để đọc ô) ⇒ không
        # kiểm được. Mọi phiên của ứng dụng là ``AsyncSession`` thật nên đường chạy thật luôn qua chốt.
        return
    enters = _enters_occupying(old_status, new_status)
    crosses = enters or (old_status in OCCUPYING_STATUSES and new_status not in OCCUPYING_STATUSES)
    may_release_snapshot = new_status == RELEASED_STATUSES and old_status != RELEASED_STATUSES
    if not (crosses or may_release_snapshot):
        return
    # Phiên ``autoflush=False`` (``app.database``) ⇒ đẩy thay đổi đang chờ (vd ``decision`` nguyện vọng vừa đặt) xuống TRƯỚC MỌI
    # câu đọc của chốt (kể cả câu hỏi dòng hiệu lực ngay dưới) — đường mới quên flush không làm chốt mù (Codex F230 P5 mục 6).
    await db.flush()
    # Dòng hiệu lực và chỗ đang giữ đọc MỘT lần cho cả phép hỏi dưới đây, năm lẫn ô.
    ids = [profile.id]
    seats = await _snapshot_seats_of_profiles(db, ids)
    # Sang "đã rút" mà KHÔNG vượt ranh giới chiếm chỗ (vd ``withdrawal_pending``): chỉ đổi số khi em còn dòng hiệu lực (trả chỗ
    # Phần B) hoặc đang giữ chỗ (trả chỗ Phần C).
    if not crosses and not seats.set_row_ids and not seats.held:
        return
    years = await _years_of_profiles(db, ids, seats=seats)
    ai, path = await profile_quota_cells(db, ids, seats=seats)
    groups: Set[int] = set()
    if enters:
        groups = set((await db.execute(_groups_of_locked_tables(ai, models.AdmissionQuotaGroup.id))).scalars())
    missing = {
        "years": sorted(years - book["years"]),
        "ai": sorted(ai - book["ai"]),
        "path": sorted(path - book["path"]),
        "group": sorted(groups - book["group"]),
    }
    if any(missing.values()):
        log.error(
            "quota_chuyen_trang_thai_chua_khoa_o",
            profile_id=profile.id,
            from_status=old_status,
            to_status=new_status,
            missing=missing,
        )
        raise ServiceError(OCCUPANCY_TRANSITION_UNLOCKED_MESSAGE)


async def check_group_ceiling_for_transition(db: AsyncSession, profile: Any, old_status: Optional[str], new_status: str) -> None:
    """S2 — CHỐT trần nhóm ngành ở ``admission_state_service.transition``: đưa một em từ NGOÀI vào trạng thái chiếm chỗ mà một nhóm của em
    đã hết chỗ ⇒ :class:`GroupCeilingExceeded` (400). Không có đường xin vượt, kể cả Admin.

    * Hỏi mọi nhóm của các học vụ ở :func:`profile_quota_cells`, chỉ nhóm của năm có bảng chỉ tiêu đã khoá. Ngành ở khách thuộc nhóm khác thì
      nhóm ấy có thể chặn sớm một chỗ, vì "đã dùng" cũng tính em ở cả hai ngành: lệch về phía không vượt trần.
    * Em sắp vào CHƯA nằm trong "đã dùng" (các nhánh theo trạng thái đòi hồ sơ đã ở trạng thái chiếm chỗ, mà trạng thái mới chưa ghi) ⇒ cộng
      một. Em có Quyết định hiệu lực thì đã được tính ở Phần B ⇒ bỏ qua.

    Gọi NGAY SAU :func:`check_quota_locked_for_transition`: chốt ấy đã đẩy thay đổi đang chờ xuống CSDL và chứng minh giao dịch đang giữ dòng
    nhóm, nên không em nào khác vào được nhóm giữa lúc đếm và lúc ghi trạng thái."""
    if not _enters_occupying(old_status, new_status):
        return
    if _lock_book(db) is None or await has_effective_row(db, profile.id):  # phiên giả lập: như chốt khoá ô
        return
    ai, _ = await profile_quota_cells(db, [profile.id])
    g = models.AdmissionQuotaGroup
    for group_id, name, ceiling in (await db.execute(_groups_of_locked_tables(ai, g.id, g.name, g.ceiling))).all():
        counts = await count_by_group(db, group_id=group_id)
        if group_over_ceiling(counts["used"], 1, ceiling):
            raise GroupCeilingExceeded(
                group_id=group_id, group_name=name, used=counts["used"], held=counts["held"], ceiling=ceiling
            )


# ═══════════════════════════════ Q-J1 — khoá đếm của dòng bộ (owner 10-11) ════════════════════
#: Khoá đếm có thể NULL ở dòng bộ mà các hàm đếm thực dùng (``academic_year`` NOT NULL ở CSDL;
#: ``major_id`` không hàm đếm nào dùng ⇒ không kiểm).
LOCKS_COUNT_MAY_BE_MISSING = ("admission_path_id", "academic_info_id", "offering_id")


async def check_lock_and_count_set_rows(
    db: AsyncSession, row: Sequence[Tuple[int, Optional[int]]]
) -> None:
    """Q-J1 (owner chốt 10-11): MỘT hàm kiểm cho ba thao tác sinh / khôi phục dòng Phần B — ghi nhận, dòng
    THÊM khi điều chỉnh, dòng BẬT LẠI khi huỷ ghi nhận. Gọi DƯỚI khoá (sau :func:`lock_quota_for_change`),
    TRƯỚC khi ghi. ``dong`` = [(số dòng, id dòng bộ nguồn)].

    Chặn (409, nêu SỐ DÒNG — không tên, không CCCD) khi một dòng:

    * không có dòng bộ nguồn (``thieu_dong_nguon``);
    * thiếu khoá đếm mà hàm đếm thực dùng (``thieu_khoa``: đường xét / học vụ / ngành);
    * khoá không khớp chuỗi cấu hình (``lech_chuoi_cau_hinh``): đường xét không còn / không thuộc học vụ chụp;
      học vụ không còn / không thuộc ngành + năm chụp — khi ấy các hàm đếm đặt em vào các ô KHÁC nhau.

    Owner KHÔNG chọn: 503 toàn hệ, đếm dòng ấy vào mọi ô, chỉ log. Cảnh báo log ở bộ đếm
    (:func:`_report_missing_lock`) giữ làm lớp phụ."""
    b = CouncilDocumentSetRow
    ids = sorted({int(sid) for _, sid in row if sid is not None})
    source = {}
    if ids:
        source = {
            r.id: r
            for r in (
                await db.execute(
                    select(
                        b.id, b.admission_path_id, b.academic_info_id, b.offering_id, b.academic_year
                    ).where(b.id.in_(ids))
                )
            ).all()
        }
    t_oai, t_path = models.OfferingAcademicInfo, models.AdmissionPath
    ai_ids = sorted({r.academic_info_id for r in source.values() if r.academic_info_id is not None})
    path_ids = sorted({r.admission_path_id for r in source.values() if r.admission_path_id is not None})
    academic_infos = {}
    if ai_ids:
        academic_infos = {
            r.id: (r.offering_id, r.academic_year)
            for r in (
                await db.execute(
                    select(t_oai.id, t_oai.offering_id, t_oai.academic_year).where(t_oai.id.in_(ai_ids))
                )
            ).all()
        }
    paths = {}
    if path_ids:
        paths = {
            r.id: r.academic_info_id
            for r in (
                await db.execute(
                    select(t_path.id, t_path.academic_info_id).where(t_path.id.in_(path_ids))
                )
            ).all()
        }
    error: List[Dict[str, Any]] = []
    for seq, sid in sorted(row, key=lambda x: (x[0], x[1] or 0)):
        r = source.get(sid) if sid is not None else None
        if r is None:
            error.append({"dong": seq, "ly_do": "thieu_dong_nguon"})
            continue
        missing = [k for k in LOCKS_COUNT_MAY_BE_MISSING if getattr(r, k) is None]
        if missing:
            error.append({"dong": seq, "ly_do": "thieu_khoa", "khoa": missing})
            continue
        if (
            paths.get(r.admission_path_id) != r.academic_info_id
            or academic_infos.get(r.academic_info_id) != (r.offering_id, r.academic_year)
        ):
            error.append({"dong": seq, "ly_do": "lech_chuoi_cau_hinh"})
    if error:
        raise ConflictError(
            "Dòng %s: dòng bộ thiếu khoá đếm chỉ tiêu hoặc lệch chuỗi cấu hình (đường xét → học vụ → "
            "ngành + năm) — không ghi được; dựng lại bộ cho đúng." % ", ".join(str(x["dong"]) for x in error),
            public_payload={"dong_thieu_khoa_dem": error},
        )


# ═══════════════════════════════ N9 — cảnh báo vượt chỉ tiêu (không chặn) ═══════════════════
async def quota_warnings_after_change(db: AsyncSession, change: QuotaChange) -> List[Dict[str, Any]]:
    """Cảnh báo vượt chỉ tiêu SAU khi ghi (cùng giao dịch, dưới khoá của :func:`lock_quota_for_change`) — KHÔNG chặn (K-1).
    MỘT hàm cho cả bốn thao tác Quyết định (ghi nhận / bổ sung dùng nó từ PR-1 GĐ1 lượt 2 — trước đó ``over_quota_warnings``):

    * N9 (đặc tả 5.3) — ô CHỤP của dòng ghi nhận / thêm / bật lại: VƯỢT sau ghi ⇒ báo. "Vượt" = số đã dùng > chỉ tiêu — ĐÚNG nghĩa
      sẵn có của phần mềm (Phê duyệt cũ / công bố chặn khi ``đã dùng + 1 > chỉ tiêu`` ⇒ bằng chỉ tiêu là ĐẦY, chưa vượt). Chỉ
      tiêu NULL = không giới hạn ⇒ không xét. Số đã dùng đếm qua ĐÚNG các hàm đếm của module (một nguồn): ô ngành (học vụ, chỉ
      tiêu năm) có HAI cách đếm đang dùng — công bố (:func:`count_by_academic_info`) và Phê duyệt cũ
      (:func:`count_by_offering_year`) — trả cả hai, vượt ở cách nào cũng báo; ô đường xét theo :func:`count_by_path`;
    * C2 (owner 21-11) — ô HIỆN TẠI của em quay về Phần A: chỉ báo ô mà số chính TĂNG (so ``change.before``) VÀ vượt — "chỉ
      đúng ô tăng số chỗ đã dùng"; 29 / 30 → 30 / 30 là đầy, KHÔNG báo. Bản ghi mang thêm ``o_hien_tai``, ``da_dung_truoc``
      và câu owner ``cau`` (ô ngành :data:`CURRENT_CELL_OVER_QUOTA_MESSAGE`, ô đường xét :data:`CURRENT_PATH_OVER_QUOTA_MESSAGE`);
    * C2-2 (Codex PR-1 lượt 2) — ô HAI VAI (vừa ô chụp vừa ô hiện tại, vd văn bản vừa bỏ một em về Y vừa thêm một em vào Y): MỘT
      bản ghi — vượt là báo (luật ô chụp), mang đủ ``o_hien_tai`` / ``da_dung_truoc`` / ``cau`` (vd 30 → 32)."""
    return await _cell_warnings(
        db,
        change.snapshot_ai_ids,
        change.snapshot_path_ids,
        change.current_ai_ids,
        change.current_path_ids,
        change.before,
    )


#: C2 (owner 21-11) — câu cảnh báo ô NGÀNH hiện tại: NGUYÊN VĂN mẫu owner ("Ngành Y, đường xét hiện tại: 30 → 31 chỗ đã dùng,
#: chỉ tiêu 30, vượt 1."), chỉ điền tên ngành (``major_program.name``; thiếu ⇒ "học vụ #id") + số chính trước / sau (ô ngành:
#: mức lớn nhất trong hai cách đếm — K-4) + chỉ tiêu + số vượt.
CURRENT_CELL_OVER_QUOTA_MESSAGE = "Ngành %s, đường xét hiện tại: %d → %d chỗ đã dùng, chỉ tiêu %d, vượt %d."
#: C2 (owner 21-11, câu ô ĐƯỜNG XÉT) — NGUYÊN VĂN "Đường xét Z (ngành Y): 30 → 31 chỗ đã dùng, chỉ tiêu 30, vượt 1.": tên đường xét
#: TRƯỚC (``display_name``; thiếu ⇒ "#id"), rồi tên ngành của học vụ của đường xét (thiếu ⇒ "học vụ #id"); số trước / sau / chỉ
#: tiêu lấy từ CHÍNH ô đường xét (:func:`count_by_path`, ``admit_quota``).
CURRENT_PATH_OVER_QUOTA_MESSAGE = "Đường xét %s (ngành %s): %d → %d chỗ đã dùng, chỉ tiêu %d, vượt %d."


async def _nganh_cells(db: AsyncSession, ai_ids: Iterable[int]):
    # Vòng giao diện (đặc tả 3.8): ``ten`` = tên ngành của học vụ (``major_program.name`` qua ``program_offering``) — chỉ
    # để hiển thị; thiếu ⇒ None (giao diện hiện mã + id).
    t_oai = models.OfferingAcademicInfo
    return (
        await db.execute(
            select(
                t_oai.id,
                t_oai.offering_id,
                t_oai.academic_year,
                t_oai.annual_admission_quota,
                models.MajorProgram.name.label("ten"),
            )
            .select_from(t_oai)
            .outerjoin(models.ProgramOffering, models.ProgramOffering.id == t_oai.offering_id)
            .outerjoin(models.MajorProgram, models.MajorProgram.id == models.ProgramOffering.program_id)
            .where(t_oai.id.in_(sorted(ai_ids)))
            .order_by(t_oai.id)
        )
    ).all()


async def _path_cells(db: AsyncSession, path_ids: Iterable[int]):
    # ``ten_nganh`` = tên ngành của học vụ của đường xét — chỉ cho câu cảnh báo ô đường xét (C2); thiếu ⇒ None.
    t_path, t_oai = models.AdmissionPath, models.OfferingAcademicInfo
    return (
        await db.execute(
            select(
                t_path.id,
                t_path.admit_quota,
                t_path.display_name,
                t_path.academic_info_id,
                models.MajorProgram.name.label("ten_nganh"),
            )
            .select_from(t_path)
            .outerjoin(t_oai, t_oai.id == t_path.academic_info_id)
            .outerjoin(models.ProgramOffering, models.ProgramOffering.id == t_oai.offering_id)
            .outerjoin(models.MajorProgram, models.MajorProgram.id == models.ProgramOffering.program_id)
            .where(t_path.id.in_(sorted(path_ids)))
            .order_by(t_path.id)
        )
    ).all()


async def _nganh_used(db: AsyncSession, cell) -> Tuple[int, int]:
    """(công bố, Phê duyệt cũ) — HAI cách đếm ô ngành đang dùng (F264); số chính = mức lớn nhất (K-4)."""
    return (
        await count_by_academic_info(db, academic_info_id=cell.id),
        await count_by_offering_year(db, offering_id=cell.offering_id, academic_year=cell.academic_year),
    )


async def _main_used(db: AsyncSession, ai_ids: Set[int], path_ids: Set[int]) -> Dict[Tuple[str, int], int]:
    """Số chính đã dùng của các ô CÓ chỉ tiêu (ô ngành: mức lớn nhất trong hai cách đếm; ô đường xét: :func:`count_by_path`)."""
    out: Dict[Tuple[str, int], int] = {}
    if ai_ids:
        for cell in await _nganh_cells(db, ai_ids):
            if cell.annual_admission_quota is not None:
                out[("nganh", cell.id)] = max(await _nganh_used(db, cell))
    if path_ids:
        for p in await _path_cells(db, path_ids):
            if p.admit_quota is not None:
                out[("duong_xet", p.id)] = await count_by_path(db, admission_path_id=p.id)
    return out


async def _cell_warnings(
    db: AsyncSession,
    snapshot_ai_ids: Iterable[int],
    snapshot_path_ids: Iterable[int],
    current_ai_ids: Iterable[int],
    current_path_ids: Iterable[int],
    before: Dict[Tuple[str, int], int],
) -> List[Dict[str, Any]]:
    """MỘT chỗ dựng cảnh báo vượt cho :func:`quota_warnings_after_change` (ô ngành trước, rồi ô đường xét; id tăng dần). Ô
    CHỈ là ô hiện tại có số "trước" ⇒ chỉ báo khi số chính TĂNG; ô hai vai (cũng là ô chụp) vượt là báo; mọi ô có số "trước"
    (``before`` — chỉ ô hiện tại) mang ``o_hien_tai`` / ``da_dung_truoc`` / ``cau``."""
    snapshot_ai, snapshot_path = set(snapshot_ai_ids), set(snapshot_path_ids)
    ai_ids = snapshot_ai | set(current_ai_ids)
    path_ids = snapshot_path | set(current_path_ids)
    out: List[Dict[str, Any]] = []
    if ai_ids:
        for cell in await _nganh_cells(db, ai_ids):
            quota = cell.annual_admission_quota
            if quota is None:
                continue
            publish_count, approved_count = await _nganh_used(db, cell)
            used = max(publish_count, approved_count)
            if used <= quota:
                continue
            entry: Dict[str, Any] = {
                "loai": "nganh",
                "academic_info_id": cell.id,
                "chi_tieu": quota,
                "da_dung_cong_bo": publish_count,
                "da_dung_phe_duyet_cu": approved_count,
                "nhan": cell.ten,
            }
            prior = before.get(("nganh", cell.id))
            if prior is not None:
                if used <= prior and cell.id not in snapshot_ai:
                    continue  # C2: ô CHỈ là ô hiện tại, không TĂNG ⇒ không phải ô thao tác này làm vượt
                entry.update(
                    o_hien_tai=True,
                    da_dung_truoc=prior,
                    cau=CURRENT_CELL_OVER_QUOTA_MESSAGE
                    % (cell.ten or "học vụ #%d" % cell.id, prior, used, quota, used - quota),
                )
            out.append(entry)
    if path_ids:
        for p in await _path_cells(db, path_ids):
            if p.admit_quota is None:
                continue
            n = await count_by_path(db, admission_path_id=p.id)
            if n <= p.admit_quota:
                continue
            entry = {
                "loai": "duong_xet",
                "admission_path_id": p.id,
                "chi_tieu": p.admit_quota,
                "da_dung": n,
                "nhan": p.display_name,
            }
            prior = before.get(("duong_xet", p.id))
            if prior is not None:
                if n <= prior and p.id not in snapshot_path:
                    continue  # C2: ô CHỈ là ô hiện tại, không TĂNG
                entry.update(
                    o_hien_tai=True,
                    da_dung_truoc=prior,
                    cau=CURRENT_PATH_OVER_QUOTA_MESSAGE
                    % (
                        p.display_name or "#%d" % p.id,
                        p.ten_nganh or "học vụ #%s" % p.academic_info_id,
                        prior,
                        n,
                        p.admit_quota,
                        n - p.admit_quota,
                    ),
                )
            out.append(entry)
    if out:
        log.warning(
            "council_decision_vuot_chi_tieu",
            cell_count=len(out),
            o=[(x["loai"], x.get("academic_info_id") or x.get("admission_path_id")) for x in out],
        )
    return out
