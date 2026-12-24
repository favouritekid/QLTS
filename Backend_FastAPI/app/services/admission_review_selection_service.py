# app/services/admission_review_selection_service.py
"""GĐ2-C C2 — lựa chọn của Ban thư ký cho từng hồ sơ trong một lần xét NHÁP + phép kiểm cờ "đang ngừng" (để C4 gọi).

Nguồn: QĐB:12, QĐB:18; ĐT3 §3, §4 bước 3a, §11, T9, T16; thiết kế GĐ2-C 22-11 §2.2, §3.1, §4, §6 hàng C2; owner C2 22-11 (Ban
thư ký xem TOÀN TRƯỜNG — không lọc đơn vị), C5 22-11 (cờ "đang ngừng": ĐÚNG hai lựa chọn "Vẫn giữ" / "Loại khỏi lần này"), C6
22-11 ("Loại khỏi lần này" và "Chờ bổ sung" BẮT BUỘC lý do).

Luật (dịch vụ là lớp kiểm trước, trả lỗi rõ; bất biến CSDL ở trigger + CHECK):

* **Ghi** (:func:`record_selection`) — một giao dịch, thứ tự khoá (thiết kế §3.1 "ghi lựa chọn"): [cổng
  ``deps.require_review_secretary`` đã giữ dòng ``user`` của người bấm ``FOR SHARE`` + quyền gán ``FOR SHARE``] → [S1, chỉ lần xét
  theo danh sách: khoá năm CHIA SẺ] → dòng lần xét ``FOR UPDATE`` → hồ sơ ``FOR UPDATE`` → đọc lượt ``evaluate`` mới nhất + dòng của
  hồ sơ + lựa chọn hiệu lực → chèn (:func:`_lock_session_for_selection`). Khoá ngoại ``decided_by_user_id`` lấy ``FOR KEY SHARE`` trên dòng người bấm — cổng đã giữ ``FOR SHARE`` (mạnh hơn) ngay
  từ đầu, trước mọi khoá khác ⇒ không khoá thêm dòng ``user`` nào (cùng chiều K4 "người → các dòng khác"; không cần
  ``lock_users_in_id_order``). KHÔNG đọc / khoá dòng tiền nào.
* So ``based_on_row_hash`` với ``row_hash`` của dòng (lượt ``evaluate`` ĐÃ XONG mới nhất, hồ sơ) dưới khoá dòng lần xét — lượt
  chạy ghi kết quả cũng khoá dòng ấy ⇒ hai việc nối tiếp. Lệch ⇒ 409 ``SELECTION_STALE`` (ĐT3 T9), không ghi gì.
* S1 — lần xét THEO DANH SÁCH: ``based_on_run_id`` (lượt người bấm đang xem) BẮT BUỘC (400 ``based_on_run_id_required``); khác lượt mới
  nhất ⇒ 409 ``SELECTION_STALE``; danh sách / điểm sàn / bảng chỉ tiêu hiện tại khác đầu vào của lượt mới nhất ⇒ 409
  ``RUN_INPUT_OUTDATED``. Danh sách và điểm sàn đứng yên nhờ khoá dòng lần xét, bảng chỉ tiêu đứng yên nhờ khoá năm ⇒ điều vừa kiểm còn
  đúng tới lúc commit. Cả ba đứng TRƯỚC phép so mã băm: bỏ em A, thêm em B, hay giảm chỉ tiêu ngành, thì dòng của em X giữ nguyên
  mã băm nhưng thứ hạng và số chỗ đã khác — hai thứ ấy không nằm trong mã băm. Lựa chọn đã ghi cũng thành cũ (``input_outdated``) khi
  lượt nó DỰA VÀO khác danh sách / điểm sàn / bảng chỉ tiêu hiện tại, kể cả sau khi đã chạy lại. Lần xét toàn năm:
  ``based_on_run_id`` tuỳ chọn, không có lý do cũ này.
* ``supersedes_id`` gửi lên = lựa chọn hiệu lực người bấm đã thấy (``null`` = chưa có). Khác lựa chọn hiệu lực hiện tại ⇒ 409
  ``SELECTION_CHANGED`` — hai Thư ký bấm cùng hồ sơ thì người sau không đè im lặng lên người trước. [ĐX — thêm ngoài thiết kế.]
* Lý do bắt buộc với ``exclude_this_session`` / ``defer_supplement`` (owner C6) ⇒ 400 ``selection_reason_required``.
* Loại áp được cho dòng (:func:`kind_applicability_error` — MỘT vị từ cho cổng ghi VÀ danh sách giao diện), sai ⇒ 400
  ``selection_kind_not_applicable``:

  - bốn loại TRÙNG bốn mã gợi ý của GĐ2-B (:data:`KINDS_FROM_DECISION_HINTS`) áp được KHI VÀ CHỈ KHI máy xét đã gợi ý đúng mã ấy ở
    ``decision_hints`` của CHÍNH dòng (CLAUDE.md §7, rà hợp nhất 23-11 H5.2 — C2 ĐỌC dữ liệu GĐ2-B, không tự suy lại "khi nào trúng
    vượt / xét NV kế / chờ bổ sung / không cộng dân tộc" từ tab hay NV). Ba loại nói về NV ĐƯỢC XẾP còn cần dòng có NV được xếp —
    ràng buộc định nghĩa (``choice_id`` của lựa chọn = NV ấy); với dòng do máy xét dựng thì vế này luôn đúng khi có gợi ý (gợi ý chỉ
    ở ``needs_decision``, mà ``needs_decision`` luôn có NV được xếp — CHECK của ``admission_review_row``);
  - ``keep_despite_inactive`` (owner C5) cần dòng có NV được xếp VÀ mang cờ "đang ngừng" (cờ của GĐ2-B);
  - ``exclude_this_session`` áp cho mọi dòng.

  Owner đồng ý thu hẹp (O1 23-11, ``gd2\\gd2c\\c2\\QUYET-DINH-OWNER-C2-O1-O2-CAU-404-2026-11-23.md``) — trước đây bốn loại áp cho mọi
  dòng có NV được xếp, "Chờ bổ sung" cho mọi dòng.
* Lần xét không có ⇒ 404 ``review_session_not_found``; không ``draft`` ⇒ 409 ``REVIEW_SESSION_NOT_DRAFT`` (cùng mã GĐ2-B, câu
  riêng cho lựa chọn); hồ sơ không có trong lượt ``evaluate`` xong mới nhất (hoặc chưa có lượt xong, hoặc hồ sơ không còn) ⇒ 404
  ``selection_row_not_found``.

* **Cờ "đang ngừng"** (:func:`inactive_flag_blockers`, :func:`assert_inactive_flags_resolved` — C4 gọi lúc "Đề xuất khoá"): dòng
  của lượt ``evaluate`` mới nhất mang ``offering_inactive`` / ``major_inactive`` phải có lựa chọn hiệu lực thuộc
  :data:`~app.models.admission_review_selection.SELECTION_KINDS_RESOLVING_INACTIVE` VÀ còn khớp ``row_hash`` của dòng; thiếu /
  loại khác / lệch ⇒ chặn (409 ``INACTIVE_FLAG_UNRESOLVED`` kèm id hồ sơ).

Dịch vụ thuần: không import FastAPI, ném lỗi miền, chỉ ``flush`` (router commit). Log chỉ id + loại — không họ tên, không lý do.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.models.admission_review import REVIEW_SCOPE_LIST, REVIEW_SESSION_DRAFT
from app.models.admission_review_selection import (
    SELECTION_ADMIT_OVER_MAJOR_QUOTA,
    SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS,
    SELECTION_CONSIDER_NEXT_CHOICE,
    SELECTION_KEEP_DESPITE_INACTIVE,
    SELECTION_KINDS,
    SELECTION_KINDS_REASON_REQUIRED,
    SELECTION_KINDS_RESOLVING_INACTIVE,
)
from app.repositories import admission_review_repository as review_repo
from app.repositories import admission_review_selection_repository as repo
from app.services import admission_review_errors as review_errors
from app.services.admission_review_rules import SessionInputs, current_rule_version
from app.services.admission_review_rules import input_outdated as rules_input_outdated
from app.services.admission_review_rules import rule_outdated as rules_rule_outdated
from app.services.admission_review_rules import (
    FLAG_MAJOR_INACTIVE,
    FLAG_OFFERING_INACTIVE,
    HINT_ADMIT_OVER_MAJOR_QUOTA,
    HINT_ADMIT_WITHOUT_ETHNIC_BONUS,
    HINT_CONSIDER_NEXT_CHOICE,
    HINT_DEFER_SUPPLEMENT,
)
from app.services.admission_review_service import _locked_session, session_inputs_of
from app.utils.exceptions import ConflictError, ResourceNotFoundError, ValidationError

log = structlog.get_logger(__name__)

#: Cờ "ngành / loại hình đang ngừng" của GĐ2-B (QĐB:18) — MỘT nguồn (hằng của luật GĐ2-B).
INACTIVE_FLAGS: Tuple[str, ...] = (FLAG_OFFERING_INACTIVE, FLAG_MAJOR_INACTIVE)
#: Bốn loại lựa chọn mà GĐ2-B đã GỢI Ý theo từng dòng (``decision_hints`` — hợp đồng API GĐ2-B bản 4 §4.9; đặc tả bản 4 §6.6 bước 5:
#: trúng vượt khi vượt / bằng điểm và nhóm còn chỗ sau phần ``auto``; NV kế khi còn NV sau xét được — không bao giờ học vụ chỉ tiêu
#: 0; chờ bổ sung + không cộng dân tộc khi ưu tiên dân tộc ``undetermined``). Mã lựa chọn = mã gợi ý (test khoá). Loại thuộc tập này
#: áp được cho dòng KHI VÀ CHỈ KHI dòng mang đúng gợi ý ấy — MỘT nguồn là máy xét GĐ2-B (CLAUDE.md §7).
KINDS_FROM_DECISION_HINTS = frozenset(
    {HINT_ADMIT_OVER_MAJOR_QUOTA, HINT_CONSIDER_NEXT_CHOICE, HINT_DEFER_SUPPLEMENT, HINT_ADMIT_WITHOUT_ETHNIC_BONUS}
)
#: Loại lựa chọn nói về NV ĐƯỢC XẾP của dòng (trúng vượt chỉ tiêu ngành của NV ấy / bỏ NV ấy xét NV kế / điểm của NV ấy không
#: cộng dân tộc / giữ NV ấy dù đang ngừng) ⇒ dòng phải có NV được xếp. Ràng buộc ĐỊNH NGHĨA (``choice_id`` của lựa chọn = NV ấy),
#: không phải luật "khi nào áp được" — luật ấy là gợi ý của GĐ2-B (:data:`KINDS_FROM_DECISION_HINTS`) và cờ "đang ngừng".
KINDS_NEEDING_PLACED_CHOICE = frozenset(
    {
        SELECTION_ADMIT_OVER_MAJOR_QUOTA,
        SELECTION_CONSIDER_NEXT_CHOICE,
        SELECTION_ADMIT_WITHOUT_ETHNIC_BONUS,
        SELECTION_KEEP_DESPITE_INACTIVE,
    }
)

# ── Mã lý do (``reason_code``) — khuôn hợp đồng API GĐ2-B §1.3 ───────────────────────────────────────────────────────────
REASON_REQUIRED = "selection_reason_required"
KIND_NOT_APPLICABLE = "selection_kind_not_applicable"
ROW_NOT_FOUND = "selection_row_not_found"
SELECTION_STALE = "selection_stale"
SELECTION_CHANGED = "selection_changed"
#: R20 (owner 26-11, Codex S1): lượt ``evaluate`` mới nhất tính theo bộ luật KHÁC bộ luật hiện hành ⇒ không ghi lựa chọn.
RUN_RULE_OUTDATED = "selection_run_rule_outdated"
INACTIVE_FLAG_UNRESOLVED = "inactive_flag_unresolved"

#: Câu báo (tiếng Việt, không dữ liệu cá nhân). Câu MỚI — chờ owner duyệt (bàn giao C2 §câu chữ).
MESSAGES: Dict[str, str] = {
    REASON_REQUIRED: "Lựa chọn \"Loại khỏi lần này\" và \"Chờ bổ sung\" phải ghi lý do.",
    KIND_NOT_APPLICABLE: "Lựa chọn này không áp dụng cho hồ sơ ở kết quả hiện tại — tải lại kết quả rồi chọn lại.",
    ROW_NOT_FOUND: "Hồ sơ không có trong lượt kiểm hồ sơ mới nhất của lần xét này — tải lại kết quả.",
    SELECTION_STALE: "Kết quả của hồ sơ này đã đổi sau khi bạn mở (có lượt kiểm hồ sơ mới) — tải lại rồi chọn lại.",
    SELECTION_CHANGED: "Lựa chọn của hồ sơ này vừa được người khác đổi — tải lại rồi chọn lại.",
    # R20 — owner duyệt nguyên văn 27-11 (R24).
    RUN_RULE_OUTDATED: "Kết quả của lần xét này được tính theo luật xét cũ — chạy kiểm hồ sơ lại rồi mới chọn.",
    INACTIVE_FLAG_UNRESOLVED: (
        "Còn hồ sơ có ngành / loại hình đang ngừng mà Ban thư ký chưa chọn \"Vẫn giữ\" hoặc \"Loại khỏi lần này\" "
        "(hoặc lựa chọn đã cũ so với kết quả mới nhất)."
    ),
}
#: Câu 409 lần xét không còn nháp — CÙNG mã GĐ2-B (``REVIEW_SESSION_NOT_DRAFT``), câu riêng cho lựa chọn.
MESSAGE_SESSION_NOT_DRAFT = "Lần xét không còn ở trạng thái nháp — không ghi lựa chọn được nữa."


class SelectionValidationError(ValidationError):
    """400 — ``error_code = "VALIDATION_ERROR"`` + ``reason_code``."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(detail=MESSAGES[reason_code], public_payload={"reason_code": reason_code, **(payload or {})})
        self.reason_code = reason_code


class SelectionNotFound(ResourceNotFoundError):
    """404 — ``error_code = "RESOURCE_NOT_FOUND"`` + ``reason_code``."""

    def __init__(self, reason_code: str = ROW_NOT_FOUND):
        super().__init__(detail=MESSAGES[reason_code], public_payload={"reason_code": reason_code})
        self.reason_code = reason_code


class SelectionConflict(ConflictError):
    """409 — ``error_code = reason_code`` viết hoa; payload chỉ id / mã băm / mã."""

    def __init__(self, reason_code: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(detail=MESSAGES[reason_code], public_payload={"reason_code": reason_code, **(payload or {})})
        self.reason_code = reason_code
        self.error_code = reason_code.upper()


def normalize_note(note: Optional[str]) -> Optional[str]:
    """Lý do: bỏ khoảng trắng hai đầu; trắng ⇒ ``None`` (CHECK CSDL cấm lý do trắng)."""
    note = (note or "").strip()
    return note or None


def kind_applicability_error(
    kind: str,
    *,
    considered_choice_id: Optional[int],
    flags: Sequence[str],
    decision_hints: Sequence[str],
) -> Optional[str]:
    """``None`` = loại ``kind`` áp được cho dòng; ngược lại mã lý do 400. Hàm THUẦN (test bảng chân trị + test khoá với dòng THẬT
    của máy xét GĐ2-B). ``flags`` / ``decision_hints`` = đúng hai cột của ``admission_review_row`` (dữ liệu GĐ2-B)."""
    if kind not in SELECTION_KINDS:
        return KIND_NOT_APPLICABLE
    if kind in KINDS_NEEDING_PLACED_CHOICE and considered_choice_id is None:
        return KIND_NOT_APPLICABLE
    if kind in KINDS_FROM_DECISION_HINTS and kind not in set(decision_hints or ()):
        return KIND_NOT_APPLICABLE
    if kind == SELECTION_KEEP_DESPITE_INACTIVE and not set(flags or ()) & set(INACTIVE_FLAGS):
        return KIND_NOT_APPLICABLE
    return None


def applicable_selection_kinds(
    *, considered_choice_id: Optional[int], flags: Sequence[str], decision_hints: Sequence[str]
) -> List[str]:
    """Các loại Ban thư ký chọn được cho một dòng (đúng thứ tự hiển thị) — CÙNG vị từ với cổng ghi
    (:func:`kind_applicability_error`). Route dòng kết quả (L4 — khi mở cho Ban thư ký) đưa danh sách này vào bản xem dòng để giao
    diện hiện đúng nút theo máy chủ (thin client)."""
    return [
        k
        for k in SELECTION_KINDS
        if kind_applicability_error(
            k, considered_choice_id=considered_choice_id, flags=flags, decision_hints=decision_hints
        )
        is None
    ]


def selection_rule_outdated(
    latest_run_rule_version: Optional[str], based_on_run_rule_version: Optional[str], scope_kind: str
) -> bool:
    """R32 / W3 (Codex 27-11) — MỘT vị từ cho bản đọc lựa chọn và phép kiểm cờ "đang ngừng" của C4: lựa chọn CŨ theo luật khi lượt
    ``evaluate`` xong mới nhất HOẶC lượt mà lựa chọn dựa vào tính theo bộ luật khác bộ luật hiện hành của PHẠM VI lần xét
    (``admission_review_rules.rule_outdated`` — cùng vị từ với cổng ghi R20 và cờ ``rule_outdated`` của lượt). Mã băm dòng khớp
    KHÔNG cứu được: dữ liệu vào giống nhau nhưng kết quả theo luật cũ."""
    return rules_rule_outdated(latest_run_rule_version, scope_kind) or rules_rule_outdated(
        based_on_run_rule_version, scope_kind
    )


@dataclass(frozen=True)
class SessionStaleness:
    """S1 — căn cứ "đầu vào đã đổi" của MỘT lần xét, đọc một lần cho cả danh sách lựa chọn: danh sách + điểm sàn + bảng chỉ tiêu HIỆN
    TẠI và ``inputs`` của các lượt mà lựa chọn dựa vào. Cả bốn đường đọc (phản hồi sau ghi, danh sách, lịch sử, phép kiểm cờ "đang ngừng") hỏi qua đây."""

    current: SessionInputs
    run_inputs: Mapping[int, Mapping[str, Any]]

    @property
    def scope_kind(self) -> str:
        return self.current.scope_kind

    def input_outdated(self, based_on_run_id: Optional[int]) -> bool:
        """Lượt ``based_on_run_id`` có tính trên danh sách / điểm sàn / bảng chỉ tiêu khác bây giờ không. Toàn năm ⇒ luôn ``False``;
        theo danh sách mà không đọc được ``inputs`` của lượt ⇒ ``True`` (fail-closed)."""
        inputs = self.run_inputs.get(int(based_on_run_id)) if based_on_run_id is not None else None
        return rules_input_outdated(inputs or {}, self.current)

    def input_reason(self, based_on_run_id: Optional[int]) -> Optional[str]:
        """Lý do cũ theo đầu vào của MỘT lựa chọn; ``None`` = không cũ. Lần xét đã huỷ ⇒ nói đúng điều ấy: sàn đã giải phóng nên không còn
        biết đầu vào có đổi hay không — báo "đã đổi" là sai khi chẳng gì đổi, báo "còn đúng" là sai khi nó đã cũ từ trước lúc huỷ."""
        if not self.input_outdated(based_on_run_id):
            return None
        return STALE_REASON_SESSION_CANCELLED if self.current.floors is None else STALE_REASON_INPUT_OUTDATED


async def _staleness(db: AsyncSession, session: Any, run_ids: Iterable[Optional[int]]) -> SessionStaleness:
    """Toàn năm: không đọc gì thêm. Theo danh sách: số câu cố định, không theo số lựa chọn."""
    current = await session_inputs_of(db, session)
    if current.scope_kind != REVIEW_SCOPE_LIST:
        return SessionStaleness(current, {})
    return SessionStaleness(current, await repo.run_inputs(db, [r for r in run_ids if r is not None]))


#: R40 / Y4 (owner 28-11, Codex rà lại lần 2): lý do một lựa chọn "đã cũ" — máy chủ nói RÕ nguyên nhân để giao diện hiện câu
#: riêng (trước: một cờ ``is_stale`` gộp cả hai ⇒ giao diện báo "kết quả hồ sơ đã đổi" cả khi chỉ luật đã đổi).
#: ``row_changed``: dòng hiện tại (lượt ``evaluate`` xong mới nhất) không còn hồ sơ này, hoặc mã băm dòng lệch mã băm lựa chọn dựa vào.
#: ``rule_outdated``: lượt mới nhất / lượt dựa vào tính theo bộ luật khác luật hiện hành (:func:`selection_rule_outdated`).
#: ``input_outdated`` (S1, chỉ lần xét theo danh sách): danh sách / điểm sàn / bảng chỉ tiêu hiện tại khác lượt mà lựa chọn dựa vào
#: (:meth:`SessionStaleness.input_outdated`). ``session_cancelled`` (S1, chỉ lần xét theo danh sách): lần xét đã huỷ — thay cho
#: ``input_outdated`` (:meth:`SessionStaleness.input_reason`).
STALE_REASON_ROW_CHANGED = "row_changed"
STALE_REASON_RULE_OUTDATED = "rule_outdated"
STALE_REASON_INPUT_OUTDATED = "input_outdated"
STALE_REASON_SESSION_CANCELLED = "session_cancelled"


def selection_stale_reasons(
    current_row_hash: Optional[str], based_on_row_hash: Optional[str], *, rule_outdated: bool, input_reason: Optional[str]
) -> List[str]:
    """MỘT nguồn "lựa chọn đã cũ và vì sao" cho bản đọc (``stale_reasons`` / ``is_stale``) và phép kiểm cờ "đang ngừng" của C4
    (:func:`classify_inactive_row`). Thứ tự cố định: ``row_changed``, ``rule_outdated``, rồi lý do theo đầu vào (``input_reason`` —
    :meth:`SessionStaleness.input_reason`); nhiều lý do ⇒ đủ cả; rỗng = không cũ. Hai tham số sau bắt buộc truyền, không mặc định."""
    reasons: List[str] = []
    if current_row_hash is None or current_row_hash != based_on_row_hash:
        reasons.append(STALE_REASON_ROW_CHANGED)
    if rule_outdated:
        reasons.append(STALE_REASON_RULE_OUTDATED)
    if input_reason is not None:
        reasons.append(input_reason)
    return reasons


def _view(
    sel: models.AdmissionReviewSelection,
    current_row_hash: Optional[str],
    username: Any,
    full_name: Any,
    *,
    rule_outdated: bool,
    input_reason: Optional[str],
) -> Dict[str, Any]:
    reasons = selection_stale_reasons(
        current_row_hash, sel.based_on_row_hash, rule_outdated=rule_outdated, input_reason=input_reason
    )
    return {
        "id": sel.id,
        "session_id": sel.session_id,
        "profile_id": sel.profile_id,
        "kind": sel.kind,
        "choice_id": sel.choice_id,
        "based_on_run_id": sel.based_on_run_id,
        "based_on_row_hash": sel.based_on_row_hash,
        "decided_by_user_id": sel.decided_by_user_id,
        "decided_by_username": username,
        "decided_by_full_name": full_name,
        "decided_at": sel.decided_at,
        "note": sel.note,
        "supersedes_id": sel.supersedes_id,
        # Dòng hiện tại không có (hồ sơ rời lượt mới nhất) hoặc mã băm lệch ⇒ lựa chọn đã CŨ. R32 / W3: cả khi lượt mới nhất /
        # lượt dựa vào tính theo bộ luật cũ (``selection_rule_outdated``) — ý nghĩa trường ``is_stale`` MỞ RỘNG, tên giữ nguyên.
        # R40 / Y4: ``stale_reasons`` nói nguyên nhân; ``is_stale`` = có ít nhất một lý do (giữ cho người gọi cũ).
        "is_stale": bool(reasons),
        "stale_reasons": reasons,
    }


# ---------------------------------------------------------------------------------------------------------------------
# Ghi
# ---------------------------------------------------------------------------------------------------------------------
async def _lock_session_for_selection(db: AsyncSession, session_id: int) -> models.AdmissionReviewSession:
    """Khoá dòng lần xét ``FOR UPDATE``. Theo danh sách thì lấy khoá năm CHIA SẺ trước (``_locked_session`` — MỘT chỗ khoá với E4 / E5,
    M5–M7): mọi lệnh đổi bảng chỉ tiêu lấy khoá ấy ĐỘC QUYỀN, nên không commit được giữa lúc kiểm lượt còn đúng và lúc chèn. Toàn năm: chỉ
    dòng lần xét, như trước. Đọc phạm vi không khoá được vì trigger ``admission_review_session_scope_guard`` cấm đổi.

    Câu đọc ấy chưa thấy lần xét ⇒ 404 NGAY, không thử khoá: lần xét vừa được tạo xen giữa hai câu thì phạm vi của nó chưa ai đọc, khoá
    dòng lúc ấy có thể trúng một lần xét theo danh sách mà thiếu khoá năm."""
    seen = await review_repo.get_session(db, session_id)
    if seen is None:
        raise review_errors.review_session_not_found()
    if seen.scope_kind == REVIEW_SCOPE_LIST:
        return (await _locked_session(db, session_id))[1]
    session = await review_repo.lock_session(db, session_id)
    if session is None:
        raise review_errors.review_session_not_found()
    return session


async def record_selection(
    db: AsyncSession,
    *,
    session_id: int,
    profile_id: int,
    kind: str,
    based_on_row_hash: str,
    supersedes_id: Optional[int],
    note: Optional[str],
    actor_id: int,
    based_on_run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Ghi MỘT lựa chọn mới cho (lần xét, hồ sơ). Trả bản xem của dòng vừa chèn. Không ghi gì khi lỗi. ``based_on_run_id``: xem mục S1
    ở đầu tệp (theo danh sách thì bắt buộc; toàn năm không gửi thì như trước)."""
    note = normalize_note(note)
    if kind in SELECTION_KINDS_REASON_REQUIRED and note is None:
        raise SelectionValidationError(REASON_REQUIRED, {"kind": kind})

    # Khoá: [năm, chỉ theo danh sách] → lần xét FOR UPDATE → hồ sơ FOR UPDATE.
    session = await _lock_session_for_selection(db, session_id)
    if session.status != REVIEW_SESSION_DRAFT:
        raise review_errors.ReviewConflict(
            review_errors.REVIEW_SESSION_NOT_DRAFT, {"status": str(session.status)}, detail=MESSAGE_SESSION_NOT_DRAFT
        )
    is_list = session.scope_kind == REVIEW_SCOPE_LIST
    if is_list and based_on_run_id is None:
        raise review_errors.based_on_run_id_required()
    if not await repo.lock_profile(db, profile_id):
        raise SelectionNotFound()

    run_id = await repo.latest_done_evaluate_run_id(db, session_id)
    if run_id is not None:
        # R20 (Codex S1): kết quả theo bộ luật cũ không dùng được — TRƯỚC mọi so mã băm (mã băm khớp dòng cũ vẫn là kết quả cũ).
        run_rule = await repo.run_rule_version(db, run_id)
        if rules_rule_outdated(run_rule, session.scope_kind):
            raise SelectionConflict(
                RUN_RULE_OUTDATED,
                {
                    "latest_run_id": int(run_id),
                    "run_rule_version": run_rule,
                    "current_rule_version": current_rule_version(session.scope_kind),
                },
            )
        # S1 — lượt người bấm đang xem không còn là lượt mới nhất ⇒ thứ hạng / số chỗ có thể đã khác dù mã băm dòng trùng.
        if based_on_run_id is not None and int(based_on_run_id) != int(run_id):
            raise SelectionConflict(SELECTION_STALE, {"latest_run_id": int(run_id)})
    staleness = await _staleness(db, session, [run_id])
    if is_list and run_id is not None and staleness.input_outdated(run_id):
        raise review_errors.run_input_outdated()
    row = await repo.get_row(db, run_id, profile_id) if run_id is not None else None
    if row is None:
        raise SelectionNotFound()
    if based_on_row_hash != row.row_hash:
        raise SelectionConflict(SELECTION_STALE, {"latest_run_id": int(run_id), "current_row_hash": row.row_hash})
    current = await repo.effective_selection(db, session_id, profile_id)
    current_id = current.id if current is not None else None
    if supersedes_id != current_id:
        raise SelectionConflict(SELECTION_CHANGED, {"current_selection_id": current_id})
    problem = kind_applicability_error(
        kind, considered_choice_id=row.considered_choice_id, flags=row.flags, decision_hints=row.decision_hints
    )
    if problem is not None:
        raise SelectionValidationError(problem, {"kind": kind})

    sel = await repo.insert_selection(
        db,
        {
            "session_id": session_id,
            "academic_year": session.academic_year,
            "profile_id": profile_id,
            "kind": kind,
            "choice_id": row.considered_choice_id,
            "based_on_run_id": run_id,
            "based_on_row_hash": row.row_hash,
            "decided_by_user_id": actor_id,
            "decided_at": await repo.db_clock(db),
            "note": note,
            "supersedes_id": current_id,
        },
    )
    log.info(
        "review_selection_recorded",
        selection_id=sel.id,
        session_id=session_id,
        profile_id=profile_id,
        kind=kind,
        supersedes_id=current_id,
    )
    person = await repo.user_summary(db, actor_id)
    # Vừa ghi: lượt mới nhất = lượt dựa vào = ``run_id``, đã qua cổng R20 và cổng đầu vào ở trên ⇒ không cũ theo luật / đầu vào.
    return _view(
        sel,
        row.row_hash,
        person[0] if person else None,
        person[1] if person else None,
        rule_outdated=selection_rule_outdated(run_rule, run_rule, session.scope_kind),
        input_reason=staleness.input_reason(run_id),
    )


# ---------------------------------------------------------------------------------------------------------------------
# Đọc
# ---------------------------------------------------------------------------------------------------------------------
async def _require_session(db: AsyncSession, session_id: int) -> models.AdmissionReviewSession:
    session = await review_repo.get_session(db, session_id)
    if session is None:
        raise review_errors.review_session_not_found()
    return session


async def _views(db: AsyncSession, session: models.AdmissionReviewSession, rows: Sequence[Any]) -> List[Dict[str, Any]]:
    """Bản xem của các hàng ``repo.list_effective_selections`` / ``repo.selection_history`` (cùng hình) — MỘT chỗ cho hai đường đọc."""
    staleness = await _staleness(db, session, [r[0].based_on_run_id for r in rows])
    return [
        _view(
            s,
            h,
            un,
            fn,
            rule_outdated=selection_rule_outdated(lr, br, staleness.scope_kind),
            input_reason=staleness.input_reason(s.based_on_run_id),
        )
        for s, h, un, fn, lr, br in rows
    ]


async def list_selections(db: AsyncSession, *, session_id: int) -> Dict[str, Any]:
    """Lựa chọn HIỆU LỰC của mọi hồ sơ trong lần xét (Ban thư ký xem toàn trường — không lọc đơn vị) + lượt mới nhất."""
    session = await _require_session(db, session_id)
    latest = await repo.latest_done_evaluate_run_id(db, session_id)
    items = await _views(db, session, await repo.list_effective_selections(db, session_id))
    return {"session_id": session_id, "latest_run_id": latest, "items": items}


async def selection_history(db: AsyncSession, *, session_id: int, profile_id: int) -> Dict[str, Any]:
    """Mọi lựa chọn của một hồ sơ trong lần xét (mới trước) + id lựa chọn hiệu lực (``None`` = chưa có)."""
    session = await _require_session(db, session_id)
    items = await _views(db, session, await repo.selection_history(db, session_id, profile_id))
    replaced = {i["supersedes_id"] for i in items if i["supersedes_id"] is not None}
    effective = next((i["id"] for i in items if i["id"] not in replaced), None)
    return {"session_id": session_id, "profile_id": profile_id, "effective_selection_id": effective, "items": items}


# ---------------------------------------------------------------------------------------------------------------------
# Cờ "đang ngừng" — phép kiểm để C4 ("Đề xuất khoá") gọi
# ---------------------------------------------------------------------------------------------------------------------
PROBLEM_MISSING = "missing"  # chưa có lựa chọn
PROBLEM_NOT_RESOLVING = "not_resolving"  # có lựa chọn nhưng không phải "Vẫn giữ" / "Loại khỏi lần này"
PROBLEM_STALE = "stale"  # lựa chọn dựa trên dòng cũ (mã băm lệch) HOẶC luật cũ (R32 / W3) HOẶC danh sách / điểm sàn / bảng chỉ tiêu cũ (S1)


@dataclass(frozen=True)
class InactiveFlagBlocker:
    profile_id: int
    flags: Tuple[str, ...]
    problem: str
    selection_id: Optional[int]


def classify_inactive_row(
    *,
    row_hash: str,
    selection_kind: Optional[str],
    selection_row_hash: Optional[str],
    rule_outdated: bool,
    input_outdated: bool,
) -> Optional[str]:
    """Một dòng MANG cờ "đang ngừng": ``None`` = đã xử lý; ngược lại một trong ``PROBLEM_*``. Hàm THUẦN (test bảng chân trị).
    Owner C5: chỉ ``keep_despite_inactive`` / ``exclude_this_session`` xử lý được cờ; lựa chọn phải còn khớp dòng hiện tại VÀ
    (R32 / W3) không cũ theo luật (``rule_outdated`` = :func:`selection_rule_outdated`) VÀ (S1) không cũ theo đầu vào
    (``input_outdated``) — cả hai bắt buộc truyền, không mặc định."""
    if selection_kind is None:
        return PROBLEM_MISSING
    if selection_kind not in SELECTION_KINDS_RESOLVING_INACTIVE:
        return PROBLEM_NOT_RESOLVING
    input_reason = STALE_REASON_INPUT_OUTDATED if input_outdated else None
    if selection_stale_reasons(row_hash, selection_row_hash, rule_outdated=rule_outdated, input_reason=input_reason):
        return PROBLEM_STALE
    return None


async def inactive_flag_blockers(db: AsyncSession, session_id: int) -> List[InactiveFlagBlocker]:
    """Dòng của lượt ``evaluate`` mới nhất mang cờ "đang ngừng" mà CHƯA được xử lý (số câu đọc cố định). Chưa có lượt xong ⇒ rỗng (C4
    chặn đề xuất vì lý do khác); lần xét không có ⇒ 404. Người gọi (C4) phải giữ khoá năm rồi dòng lần xét ``FOR UPDATE`` để kết quả còn
    đúng tới lúc ghi (theo danh sách: kết quả phụ thuộc cả bảng chỉ tiêu)."""
    session = await _require_session(db, session_id)
    rows = await repo.rows_with_flags_and_effective_selection(db, session_id, INACTIVE_FLAGS)
    staleness = await _staleness(db, session, [r.selection_run_id for r in rows])
    out: List[InactiveFlagBlocker] = []
    for r in rows:
        problem = classify_inactive_row(
            row_hash=r.row_hash,
            selection_kind=r.selection_kind,
            selection_row_hash=r.selection_row_hash,
            rule_outdated=selection_rule_outdated(
                r.latest_run_rule_version, r.based_on_run_rule_version, session.scope_kind
            ),
            input_outdated=staleness.input_outdated(r.selection_run_id),
        )
        if problem is not None:
            out.append(
                InactiveFlagBlocker(
                    profile_id=int(r.profile_id),
                    flags=tuple(sorted(set(r.flags or ()) & set(INACTIVE_FLAGS))),
                    problem=problem,
                    selection_id=r.selection_id,
                )
            )
    return out


async def assert_inactive_flags_resolved(db: AsyncSession, session_id: int) -> None:
    """Chặn "Đề xuất khoá" khi còn dòng cờ "đang ngừng" chưa xử lý ⇒ 409 ``INACTIVE_FLAG_UNRESOLVED`` (id hồ sơ tăng dần).

    S1: lượt mới nhất tính trên danh sách / điểm sàn / bảng chỉ tiêu khác bây giờ ⇒ 409 ``RUN_INPUT_OUTDATED`` TRƯỚC — em mới vào danh
    sách chưa có dòng nào, nên "không còn cờ nào" không nói gì về em ấy. Toàn năm: không đổi."""
    session = await _require_session(db, session_id)
    run_id = await repo.latest_done_evaluate_run_id(db, session_id)
    if run_id is not None and (await _staleness(db, session, [run_id])).input_outdated(run_id):
        raise review_errors.run_input_outdated()
    blockers = await inactive_flag_blockers(db, session_id)
    if blockers:
        raise SelectionConflict(INACTIVE_FLAG_UNRESOLVED, {"profile_ids": sorted(b.profile_id for b in blockers)})
