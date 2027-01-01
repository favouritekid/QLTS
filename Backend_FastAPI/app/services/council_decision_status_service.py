# app/services/council_decision_status_service.py
"""MỘT nguồn cho câu hỏi "hồ sơ có Quyết định đã ký không" (F230 — lượt I; đặc tả mục 5.4, 8.2).

Module NHẸ: chỉ model + SQLAlchemy, KHÔNG import ``admission_service`` (vòng import đã buộc bộ máy
nguyện vọng chép tay tập trạng thái — ``admission_choice_engine_service.py`` khối
``_QUOTA_OCCUPYING_STATUSES`` — chặng 2b gộp về ``quota_occupancy_service``). Gọi được từ chốt chuyển trạng thái (``admission_state_service``), bộ
máy nguyện vọng, ``admission_service``, service văn bản Hội đồng.

Tình trạng của MỘT hồ sơ (đọc dữ liệu, KHÔNG suy từ trạng thái hồ sơ) — loại trừ nhau theo thứ tự:

* ``HAS_EFFECTIVE_DECISION`` — có dòng Quyết định còn hiệu lực (``EFFECTIVE_ROW_CONDITION``);
* ``AWAITING_ADMIN`` — không HAS_EFFECTIVE_DECISION, có mục "chờ Admin quyết" đang mở (owner C7);
* ``RECHECK_ALLOWED`` — không HAS_EFFECTIVE_DECISION / AWAITING_ADMIN, đã được Admin cho xét lại;
* ``NO_DECISION`` — còn lại.

Độc lập: ``dau_appsheet`` (dấu "Đã trúng tuyển theo QĐ số …" — ``SQL_APPSHEET_MARK``),
``named_in_document`` (có tên trong văn bản chưa huỷ ghi nhận — ĐÚNG điều kiện K5a) và ``held_session_id`` (lần xét đã khoá đang giữ
chỗ cho em — ``HELD_SEAT_CONDITION``; luôn trống khi có Quyết định hiệu lực).

Luật (owner): đích ``draft`` / ``rejected`` / ``withdrawal_pending`` / ``withdrawn`` bị CHẶN khi HL
hoặc dấu AppSheet (C4, C5, J1 dòng 12, E1) — trừ cạnh ``withdrawal_pending → withdrawn`` (chốt rút khi
hoàn xong — C3 "trừ khỏi số đã dùng khi rút xong hẳn"). Lần xét mới (dựng bộ, ghi nhận, công bố theo
nguyện vọng) bị CHẶN khi HL / CQ / dấu AppSheet (N10, C7, N11, N13, E1), và khi em đang giữ chỗ ở một lần xét đã khoá.

Em ĐANG GIỮ CHỖ (``held_session_id``): chỉ còn rút được. Luật viết theo kiểu CHO PHÉP (:data:`HELD_SEAT_ALLOWED_TARGETS`) nên trạng
thái thêm sau này tự bị chặn; dữ kiện dùng để tính điểm cũng không đổi được (:func:`check_profile_not_held`). Mọi chốt hỏi KHI ĐANG
GIỮ dòng hồ sơ: bước khoá lần xét cũng giữ dòng ấy, nên bên đến sau luôn thấy việc bên trước vừa làm.

Tầng chủ sở hữu luật trạng thái: :func:`check_status_transition`, gọi TỪ ``transition`` — chỗ ghi
``profile.status`` DUY NHẤT (``admission_state_service.py``; lint ``check_status_assignment``).
"""
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, Optional, Sequence

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SYSTEM_CONSULTATION_METHOD
from app.models.council_document import APPSHEET_MARK_PREFIX, SQL_DECISION_STATE_COLUMNS
from app.services.council_set_gate_service import decision_state_block_reason
from app.services.quota_occupancy_service import HeldSeat, sessions_holding
from app.utils.exceptions import ProfileHeldByReviewSession, ProfileLockedByDecisionError

log = structlog.get_logger(__name__)

HAS_EFFECTIVE_DECISION = "co_qd_hieu_luc"
AWAITING_ADMIN = "cho_admin_quyet"
RECHECK_ALLOWED = "da_cho_xet_lai"
NO_DECISION = "chua_co_qd"

#: Đích chuyển trạng thái bị chặn khi hồ sơ có Quyết định hiệu lực / dấu AppSheet.
LOCKED_TARGETS = frozenset({"draft", "rejected", "withdrawal_pending", "withdrawn"})
#: Cạnh được miễn: chốt rút khi hoàn tiền xong (``payment_service`` → ``_finalize_withdrawn``).
EXEMPT_TRANSITIONS = frozenset({("withdrawal_pending", "withdrawn")})
#: Hai đích DUY NHẤT còn đi được khi hồ sơ đang giữ chỗ ở một lần xét đã khoá.
HELD_SEAT_ALLOWED_TARGETS = frozenset({"withdrawal_pending", "withdrawn"})
#: Thao tác qua được lớp kiểm SỚM khi đang giữ chỗ — đều dẫn tới hai đích trên.
HELD_SEAT_ALLOWED_OPERATIONS = frozenset({"rut_ho_so", "tao_link_rut"})
#: Câu 409 của hồ sơ đang giữ chỗ (``%s`` = các lần xét). Nêu lần xét, không nêu họ tên.
HELD_PROFILE_MESSAGE = (
    "Hồ sơ đang giữ chỗ ở lần xét %s nên chưa làm được thao tác này. Muốn làm thì mở khoá lần xét ấy trước."
)


@dataclass(frozen=True)
class DecisionState:
    # Năm trường ``qd_hieu_luc_id`` / ``qd_chuoi_id`` / ``cho_quyet_id`` / ``dau_appsheet`` / ``held_session_id`` CỐ Ý trùng tên trường
    # của ``council_set_gate_service.CheckData`` (vào HMAC dấu kiểm trước — không đổi tên được): MỘT hàm
    # ``decision_state_block_reason`` đọc cả hai lớp theo tên trường. Đổi tên ở đây ⇒ AttributeError lúc chạy (F339 vòng 1).
    code: str
    qd_hieu_luc_id: Optional[int] = None
    qd_chuoi_id: Optional[int] = None
    cho_quyet_id: Optional[int] = None
    named_in_document: bool = False
    dau_appsheet: bool = False
    held_session_id: Optional[int] = None

    @property
    def locks_status(self) -> bool:
        """Rút / về Nháp / Từ chối bị chặn (C4, C5, J1 dòng 12, E1)."""
        return self.code == HAS_EFFECTIVE_DECISION or self.dau_appsheet

    @property
    def blocks_new_admission(self) -> bool:
        """Không vào bộ văn bản / Quyết định / lần xét mới (N10, C7, N11, N13, E1; em đang giữ chỗ) — ĐÚNG luật của cổng
        dựng bộ (:func:`decision_state_block_reason`, một nguồn — CLAUDE.md §7), không nới chuỗi nào."""
        return bool(decision_state_block_reason(self))

    @property
    def holds_seat(self) -> bool:
        """Đang giữ chỗ ở một lần xét đã khoá: chỉ còn rút được, dữ kiện tính điểm không đổi được."""
        return self.held_session_id is not None

    def payload(self) -> Dict[str, Any]:
        """Phần đi ra client — mã + id văn bản / mục chờ (không dữ liệu cá nhân)."""
        return {
            "tinh_trang_qd": self.code,
            "quyet_dinh_id": self.qd_hieu_luc_id,
            "muc_cho_id": self.cho_quyet_id,
            "dau_appsheet": self.dau_appsheet,
        }


NOT_SET = DecisionState(NO_DECISION)


def from_row(h: Any) -> DecisionState:
    """Dựng tình trạng từ một hàng có ĐỦ các cột của ``SQL_DECISION_STATE_COLUMNS`` (dùng chung cho hàm hỏi
    và cổng dựng bộ — hai nơi đọc cùng chuỗi SQL)."""
    effective_id = h["qd_hieu_luc_id"]
    pending_id = h["cho_quyet_id"]
    if effective_id is not None:
        code = HAS_EFFECTIVE_DECISION
    elif pending_id is not None:
        code = AWAITING_ADMIN
    elif h["da_cho_xet_lai"]:
        code = RECHECK_ALLOWED
    else:
        code = NO_DECISION
    return DecisionState(
        code=code,
        qd_hieu_luc_id=effective_id,
        qd_chuoi_id=h["qd_chuoi_id"],
        cho_quyet_id=pending_id,
        named_in_document=bool(h["co_ten_van_ban"]),
        dau_appsheet=bool(h["dau_appsheet"]),
        held_session_id=h["held_session_id"],
    )


SQL_STATE = text(
    "SELECT p.id AS pid, "
    + SQL_DECISION_STATE_COLUMNS
    + " FROM admission_profile p WHERE p.id = ANY(CAST(:ids AS integer[]))"
)


async def lock_profiles(db: AsyncSession, profile_ids: Iterable[int]) -> None:
    """``FOR UPDATE`` các hồ sơ theo id TĂNG DẦN trong MỘT câu (thứ tự khoá chung — BS §4.6)."""
    ids = sorted({int(x) for x in profile_ids})
    if ids:
        await db.execute(
            text(
                "SELECT id FROM admission_profile WHERE id = ANY(CAST(:ids AS integer[])) "
                "ORDER BY id FOR UPDATE"
            ),
            {"ids": ids},
        )


async def decision_state(
    db: AsyncSession, profile_ids: Iterable[int], *, lock: bool = False
) -> Dict[int, DecisionState]:
    """{id hồ sơ: tình trạng}. ``khoa`` ⇒ khoá hồ sơ TRƯỚC khi đọc (tuần tự hoá với ghi nhận — vốn
    khoá hồ sơ trước khi chèn dòng). Hồ sơ không tồn tại ⇒ không có trong kết quả."""
    ids = sorted({int(x) for x in profile_ids})
    if not ids:
        return {}
    if lock:
        await lock_profiles(db, ids)
    row_no = (await db.execute(SQL_STATE, {"ids": ids})).mappings().all()
    return {h["pid"]: from_row(h) for h in row_no}


async def single_profile(db: AsyncSession, profile_id: int, *, lock: bool = False) -> DecisionState:
    return (await decision_state(db, [profile_id], lock=lock)).get(int(profile_id), NOT_SET)


def _block(state: DecisionState, message: str, operation: str) -> ProfileLockedByDecisionError:
    return ProfileLockedByDecisionError(
        message,
        public_payload={**state.payload(), "thao_tac": operation},
    )


def held_seat_error(seats: Iterable[HeldSeat], message: str) -> ProfileHeldByReviewSession:
    """Lỗi 409 "đang giữ chỗ" — MỘT chỗ dựng cho mọi chốt (hồ sơ, họ tên ở khách). Nêu MỌI lần xét trong ``seats``, mỗi lần một lượt, theo
    năm rồi số; ``message`` có một chỗ ``%s`` cho danh sách ấy."""
    unique = sorted(set(seats), key=lambda s: (s.academic_year, s.seq_no, s.session_id))
    return ProfileHeldByReviewSession(
        message % ", ".join("số %d năm %d" % (s.seq_no, s.academic_year) for s in unique),
        sessions=[
            {"session_id": s.session_id, "seq_no": s.seq_no, "academic_year": s.academic_year} for s in unique
        ],
    )


async def _raise_if_held(db: AsyncSession, profile_id: int, operation: str) -> None:
    """Em đang giữ chỗ ⇒ 409 kèm các lần xét. Nơi gọi PHẢI đang giữ dòng hồ sơ."""
    seats = (await sessions_holding(db, [profile_id])).get(int(profile_id))
    if seats:
        log.info(
            "council_decision_status.held_profile_blocked",
            profile_id=int(profile_id),
            operation=operation,
            session_ids=[s.session_id for s in seats],
        )
        raise held_seat_error(seats, HELD_PROFILE_MESSAGE)


async def check_status_transition(
    db: AsyncSession, profile_id: int, from_status: Optional[str], to_status: str
) -> None:
    """CHỐT chuyển trạng thái (tầng chủ sở hữu — gọi từ ``transition``): hồ sơ đang giữ chỗ mà đích không phải hai đích rút, hoặc đích
    bị khoá + hồ sơ HL / dấu AppSheet ⇒ 409. Khoá hồ sơ ``FOR UPDATE`` trước khi đọc."""
    held_rule_applies = to_status not in HELD_SEAT_ALLOWED_TARGETS
    decision_rule_applies = (
        to_status in LOCKED_TARGETS and (from_status, to_status) not in EXEMPT_TRANSITIONS
    )
    if not (held_rule_applies or decision_rule_applies):
        return
    state = await single_profile(db, profile_id, lock=True)
    if held_rule_applies and state.held_session_id is not None:
        await _raise_if_held(db, profile_id, "chuyen_trang_thai")
    if decision_rule_applies and state.locks_status:
        raise _block(
            state,
            "Hồ sơ đã có tên trong Quyết định đã ký (hoặc mang dấu đã trúng tuyển theo Quyết định "
            "cũ) — không chuyển sang '%s'. Muốn đổi, ghi nhận văn bản điều chỉnh / huỷ trước." % to_status,
            "chuyen_trang_thai",
        )


async def early_check_status_lock(
    db: AsyncSession, profile_id: int, operation: str
) -> None:
    """Lớp kiểm SỚM (trước mọi việc khác của hàm rút / huỷ rút / trả về Nháp / tạo link rút) — cùng
    luật với :func:`check_status_transition`, báo lỗi trước khi tự lập yêu cầu hoàn / từ chối yêu cầu
    hoàn. Tầng chủ sở hữu vẫn là chốt chuyển trạng thái."""
    state = await single_profile(db, profile_id, lock=True)
    if operation not in HELD_SEAT_ALLOWED_OPERATIONS and state.held_session_id is not None:
        await _raise_if_held(db, profile_id, operation)
    if state.locks_status:
        raise _block(
            state,
            "Hồ sơ đã có tên trong Quyết định đã ký (hoặc mang dấu đã trúng tuyển theo Quyết định "
            "cũ) — tạm chặn thao tác này trên phần mềm. Cần hoàn tiền ngay thì kế toán lập yêu cầu "
            "hoàn bằng chức năng đang có.",
            operation,
        )


async def check_new_admission(db: AsyncSession, profile_id: int, operation: str) -> None:
    """Công bố theo nguyện vọng (một lần xét) — chặn em đang giữ chỗ (nêu lần xét), HL / CQ / dấu AppSheet (N11, C7, E1)."""
    state = await single_profile(db, profile_id, lock=True)
    if state.held_session_id is not None:
        await _raise_if_held(db, profile_id, operation)
    # Lý do "đang giữ chỗ" đã xét ở trên; phần còn lại là các lý do của Quyết định.
    if replace(state, held_session_id=None).blocks_new_admission:
        raise _block(
            state,
            "Hồ sơ đã có tên trong Quyết định đã ký, đang chờ Admin quyết sau khi Quyết định bị huỷ, "
            "hoặc mang dấu đã trúng tuyển theo Quyết định cũ — không công bố theo nguyện vọng.",
            operation,
        )


async def check_profile_not_held(db: AsyncSession, profile_id: int, operation: str) -> None:
    """Chốt cho đường ghi DỮ KIỆN dùng để tính điểm (khu vực, diện ưu tiên và minh chứng của nó, thông tư áp dụng): em đang giữ chỗ
    ở một lần xét đã khoá ⇒ 409, không thì điểm trên hồ sơ lệch với điểm mà lần xét đã chốt. Tự khoá hồ sơ rồi mới hỏi. Gọi SAU
    phép kiểm phiên bản và quyền, TRƯỚC mọi thứ được ghi (kể cả tệp)."""
    await lock_profiles(db, [profile_id])
    await _raise_if_held(db, profile_id, operation)


async def attach_decision_state(db: AsyncSession, profiles: Sequence[Any]) -> None:
    """Gán thuộc tính TẠM ``_decision_state`` cho các hồ sơ (một lần đọc gộp) — để hàm tính cờ giao
    diện (đồng bộ) đọc. Cờ là lớp phụ; tầng chủ sở hữu là service. Kèm ``held_by_review_session``: lần xét đang giữ
    chỗ cho em, ``None`` nếu không giữ; chỉ tốn thêm một câu đọc khi có em giữ chỗ."""
    ids = [getattr(p, "id", None) for p in profiles]
    states = await decision_state(db, [i for i in ids if isinstance(i, int)])
    seats = await sessions_holding(db, [pid for pid, state in states.items() if state.holds_seat])
    for p in profiles:
        try:
            p._decision_state = states.get(getattr(p, "id", None), NOT_SET)
            p.held_by_review_session = next(iter(seats.get(getattr(p, "id", None), ())), None)
        except AttributeError:  # đối tượng không gán được thuộc tính (không xảy ra với ORM)
            pass


# ═══════════════ ô "Quyết định trúng tuyển" trên trang hồ sơ (vòng giao diện — đặc tả 3.9) ═══════════════
#: Văn bản GẦN NHẤT (id lớn nhất) có tên hồ sơ — mọi trạng thái (giao diện hiện trạng thái kèm theo).
SQL_LATEST_DOCUMENT = text(
    "SELECT d.id, d.loai, d.so_quyet_dinh, d.ngay_ky, d.trang_thai, d.set_id, d.ly_do_huy_ghi_nhan "
    "FROM council_decision_row r JOIN council_decision d ON d.id = r.decision_id "
    "WHERE r.profile_id = :p ORDER BY d.id DESC LIMIT 1"
)
#: Chữ số NGAY SAU tiền tố dấu AppSheet — CÙNG hai nguồn của ``SQL_APPSHEET_MARK`` (lý do trả về của hồ sơ; ghi chú lần
#: tư vấn ``method = system`` của lead), ưu tiên hồ sơ. Không khớp mẫu ⇒ NULL (không đoán).
assert not any(k in APPSHEET_MARK_PREFIX for k in ".^$*+?()[]{}|\\"), "tiền tố dùng trong biểu thức chính quy"
_RE_APPSHEET_DECISION_NUMBER = "^" + APPSHEET_MARK_PREFIX + "([0-9]+)"
SQL_APPSHEET_DECISION_NUMBER = text(
    "SELECT COALESCE(substring(p.revision_reason FROM :re), "
    "(SELECT substring(c.notes FROM :re) FROM consultation c WHERE c.lead_id = p.lead_id "
    "AND c.method = :m AND substring(c.notes FROM :re) IS NOT NULL ORDER BY c.id LIMIT 1)) "
    "FROM admission_profile p WHERE p.id = :p"
)


async def profile_decision_cell(
    db: AsyncSession, profile_id: int, *, view_cancel_reason: bool
) -> Dict[str, Any]:
    """Ô "Quyết định trúng tuyển" của MỘT hồ sơ (đặc tả 3.9) — tình trạng từ CHÍNH :func:`single_profile` (một nguồn, không
    truy vấn thứ hai cho câu hỏi "có Quyết định không"); văn bản gần nhất có tên em; ``ly_do_huy_ghi_nhan`` CHỈ khi
    ``view_cancel_reason`` (quyền do ``deps.py`` tính); dấu AppSheet tách riêng (``dau_appsheet`` + số Quyết định đọc
    được sau tiền tố). Không ghi gì."""
    state = await single_profile(db, profile_id)
    latest_document = (await db.execute(SQL_LATEST_DOCUMENT, {"p": int(profile_id)})).mappings().first()
    decision_number = None
    if state.dau_appsheet:
        decision_number = (
            await db.execute(
                SQL_APPSHEET_DECISION_NUMBER,
                {"p": int(profile_id), "re": _RE_APPSHEET_DECISION_NUMBER, "m": SYSTEM_CONSULTATION_METHOD},
            )
        ).scalar()
    return {
        "tinh_trang": state.code,
        "van_ban": (
            None
            if latest_document is None
            else {
                "id": latest_document["id"],
                "loai": latest_document["loai"],
                "so_quyet_dinh": latest_document["so_quyet_dinh"],
                "ngay_ky": latest_document["ngay_ky"].isoformat(),
                "trang_thai": latest_document["trang_thai"],
                "set_id": latest_document["set_id"],
            }
        ),
        "ly_do_huy_ghi_nhan": (
            latest_document["ly_do_huy_ghi_nhan"] if (view_cancel_reason and latest_document is not None) else None
        ),
        "dau_appsheet": state.dau_appsheet,
        "dau_appsheet_so_qd": decision_number,
    }


def read_decision_state(profile: Any) -> DecisionState:
    """Đọc thuộc tính tạm; chưa gán ⇒ NOT_SET (như khuôn ``_outstanding_debt_codes``)."""
    state = getattr(profile, "_decision_state", None)
    return state if isinstance(state, DecisionState) else NOT_SET
