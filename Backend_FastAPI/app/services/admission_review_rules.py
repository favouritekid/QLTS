# app/services/admission_review_rules.py
"""GĐ2-B — luật THUẦN của máy xét mới (lần xét nháp → "Kiểm hồ sơ"): điều kiện hồ sơ E1–E7, ưu tiên dân tộc v2, xét nguyện
vọng theo ``display_order``, đề xuất theo Q1, bốn tab + mã, ``row_hash``, ``quota_view``, cảnh báo / cờ.

Nguồn (thắng theo thứ tự): biên bản owner K1–K4 21-11 (+ phụ lục 5 điểm) và biên bản A13 21-11 > QĐB 20-11, QĐO1, QĐH1 > đặc tả
GĐ2-B bản 4 (§6.1–§6.7, §9.4) + hợp đồng API bản 4 (§3.5, §4). Mọi hàm ở đây KHÔNG đọc CSDL, KHÔNG ghi gì, KHÔNG import FastAPI:
lượt đọc ảnh chụp (``admission_review_run_service`` — L3b) nạp dữ kiện theo lô vào các dataclass dưới rồi gọi :func:`evaluate_run`.

**Một nguồn (CLAUDE.md §7)** — mỗi câu hỏi đi qua ĐÚNG hàm đang trả lời nó ở GĐ1 / cổng nhập học / T6:

* E2 học phí HK1 — ``fee_gate_rules.evaluate_selected_fee`` (chung với cổng nhập học, K2);
* E4 cấu hình giấy — ``document_review_rules.required_document_codes``;
* E5 + E6 — ``council_set_gate_service.row_block_reason(…, mode=GATE_MODE_REVIEW)`` (mã ``thieu_ma_ho_so`` của E5 cũng do hàm này
  sinh — một nguồn với bản in GĐ1);
* E7 — ``council_set_gate_service.decision_state_block_reason`` (trừ dấu AppSheet ⇒ cờ);
* cổng nguyện vọng — ``admission_choice_engine_service.evaluate_choice_gates`` (chung với T6; KHÔNG áp điểm chuẩn — Q4);
* điểm so sàn = điểm in — ``council_document_render_service.compute_printed_scores`` (trần 2,75 ``PRIORITY_CAP_V1`` — QĐB:22);
  điểm KV / đối tượng in theo luật đường xét — ``printed_area_score`` / ``printed_priority_score`` của cổng GĐ1;
* "dân tộc Kinh hoặc trống" — ``council_candidate_repository.is_kinh_or_blank`` (cùng hằng với chữ SQL bản in);
* mức đối tượng cao nhất — ``priority_service.best_code_by_rate``;
* tập trạng thái "chiếm chỗ" (E1 nhóm Phê duyệt cũ + cờ A13) — ``quota_occupancy_service.OCCUPYING_STATUSES`` (owner chốt 21-11:
  A13 dùng CHUNG 5 trạng thái của bộ đếm; trỏ thẳng, không giữ bản riêng).

Không gọi, không chép đường vượt chỉ tiêu của nút Phê duyệt cũ (``_assert_quota_or_bypass``) — BT42; không gọi ``evaluate_cascade``,
``publish_result``, ``freeze_priority_snapshot``, ``transition`` — BT25 (test AST khoá).

Quy ước dòng (giữ đúng CHECK của L1 ``app/models/admission_review.py``): ``per_choice = []`` KHI VÀ CHỈ KHI hồ sơ trượt điều kiện hồ
sơ E1–E7 (kể cả ngoài tập xét) — khi ấy ``ethnic_priority_state`` và ``review_total`` là ``None``; tab ``auto`` / ``needs_decision``
⇔ có NV được xếp.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from app.models.admission_review import (  # MỘT nguồn danh mục tab / ưu tiên (model L1)
    ETHNIC_FULL_EVIDENCE,
    ETHNIC_NOT_APPLICABLE,
    ETHNIC_PRIORITY_STATES,
    ETHNIC_PROVISIONAL_BY_COMMUNE,
    ETHNIC_UNDETERMINED,
    REVIEW_SCOPE_LIST,
    REVIEW_SCOPE_YEAR,
    REVIEW_TAB_AUTO,
    REVIEW_TAB_INELIGIBLE,
    REVIEW_TAB_NEEDS_DECISION,
    REVIEW_TAB_NOT_PASSED,
    REVIEW_TABS,
)
from app.models.finance.fee import FeeStatusEnum
from app.repositories.council_candidate_repository import is_kinh_or_blank
from app.services import council_set_gate_service as set_gate
from app.services import fee_gate_rules
from app.services import quota_occupancy_service as _qos
from app.services.admission_choice_engine_service import (
    choice_scoring_config_complete,
    evaluate_choice_gates,
)
from app.services.admission_scoring_service import DisqualificationReason, ProfileStatus
from app.services.council_document_render_service import compute_printed_scores
from app.services.document_review_rules import (
    DOCUMENT_CONFIG_INVALID,
    DOCUMENT_CONFIG_MISSING,
    required_document_codes,
)
from app.services.priority_service import RATE_TABLE_OBJECT, best_code_by_rate
from app.utils.exceptions import ChoiceTargetLevelNotConfigured, PriorityRateNotConfigured

#: Nhãn bộ luật ghi vào ``admission_review_run.rule_version`` (hợp đồng §3.3 — chuỗi mờ). Đổi khi đổi LUẬT xét.
#: gd2b-2 (26-11): bỏ cổng điểm TB tối thiểu khỏi máy xét (owner chốt sau diễn tập). ``ROW_HASH_VERSION`` KHÔNG đổi: cách dựng
#: vật liệu băm giữ nguyên; dòng nào đổi kết quả cổng thì băm tự đổi (vật liệu có ``gate`` + ``result``) ⇒ lựa chọn dựa trên
#: dòng cũ thành "cũ" (``is_stale``) và Hội đồng phải bấm Kiểm tra lại; dòng không đổi kết quả thì giữ băm.
#: gd2b-3: chỗ còn lại của học vụ và của nhóm trừ đi số EM KHÁC NHAU đang chiếm chỗ (``used`` của ``quota_occupancy_service``), thay cho
#: số lớn hơn của hai cách đếm ⇒ cùng hồ sơ, cùng sàn, cùng chỉ tiêu vẫn có thể ra kết quả khác. ``ROW_HASH_VERSION`` không đổi.
#: gd2b-4: chỗ đang giữ ở lần xét đã khoá tính vào "đã dùng" và chặn em ấy ở lần xét khác; dòng ghi thêm nhóm bằng điểm ở chỗ cuối
#: (``seat_ties``) và năm khoá của từng nguyện vọng ⇒ ``ROW_HASH_VERSION`` đổi theo.
RULE_VERSION = "gd2b-4"
#: S1: nhãn bộ luật của lần xét THEO DANH SÁCH (``scope_kind = 'list'``). Tách khỏi :data:`RULE_VERSION` để lần xét toàn năm giữ
#: nguyên nhãn, và để đổi luật của danh sách không làm lượt toàn năm thành "luật cũ" (và ngược lại). gd2c-list-2: cùng lý do gd2b-3.
#: gd2c-list-3: cùng lý do gd2b-4, thêm số tối đa của từng ngành theo Quyết định cũ.
RULE_VERSION_LIST = "gd2c-list-3"


def current_rule_version(scope_kind: str) -> str:
    """Nhãn bộ luật HIỆN HÀNH của một phạm vi — MỘT nguồn cho nhãn ghi vào lượt chạy, vết ``entity_audit_log`` và câu báo "luật cũ".
    KHÔNG có giá trị mặc định: quên truyền phạm vi phải lỗi ngay. Phạm vi lạ ⇒ :class:`ReviewInputError`."""
    if scope_kind == REVIEW_SCOPE_YEAR:
        return RULE_VERSION
    if scope_kind == REVIEW_SCOPE_LIST:
        return RULE_VERSION_LIST
    raise ReviewInputError("Phạm vi lần xét lạ: %r" % (scope_kind,))


def rule_outdated(run_rule_version: object, scope_kind: str) -> bool:
    """R20 (owner 26-11, Codex S1): kết quả một lượt chạy tính theo bộ luật KHÁC bộ luật hiện hành của PHẠM VI lần xét ấy ⇒ KHÔNG
    dùng được (không ghi lựa chọn trên nó; giao diện báo "chạy kiểm lại"). MỘT vị từ cho cổng ghi lựa chọn và cho cờ
    ``rule_outdated`` của bản xem lượt chạy. ``scope_kind`` lấy từ lần xét (bất biến) và KHÔNG có giá trị mặc định."""
    return run_rule_version != current_rule_version(scope_kind)


#: Tiền tố của vật liệu băm ``row_hash`` — đổi khi đổi cách dựng vật liệu.
#: v2 (đợt 1 sau Codex B3): mã giấy bắt buộc đã sắp + trạng thái cấu hình; kv_muc chuẩn hoá số. v3: năm khoá mới của ``per_choice``, số
#: chỗ của nhóm bằng điểm (``seat_ties``), lần xét đang giữ chỗ của em.
ROW_HASH_VERSION = "gd2b-row-v3"

# ═══════════════════════════════════════════ danh mục giá trị (hợp đồng §4) ═══════════════════════════════════════════
# Tab + trạng thái ưu tiên dân tộc: MỘT nguồn ở model L1 (``app.models.admission_review`` — cũng là nguồn của CHECK CSDL); ở
# đây chỉ là TÊN GỌI KHÁC của CHÍNH đối tượng ấy (đợt 1 sau Codex, phụ lục kỹ thuật §3 điểm 7 — test đồng nhất ``is``).
TAB_AUTO = REVIEW_TAB_AUTO
TAB_NEEDS_DECISION = REVIEW_TAB_NEEDS_DECISION
TAB_NOT_PASSED = REVIEW_TAB_NOT_PASSED
TAB_INELIGIBLE = REVIEW_TAB_INELIGIBLE

CHOICE_PASSED_FLOOR = "passed_floor"
CHOICE_BELOW_FLOOR = "below_floor"
CHOICE_FAILED_GATE = "failed_gate"
CHOICE_CONFIG_MISSING = "config_missing"
CHOICE_QUOTA_CLOSED = "quota_closed"
CHOICE_NOT_CONSIDERED = "not_considered"
CHOICE_NOT_REACHED = "not_reached"
CHOICE_STATUSES: Tuple[str, ...] = (
    CHOICE_PASSED_FLOOR,
    CHOICE_BELOW_FLOOR,
    CHOICE_FAILED_GATE,
    CHOICE_CONFIG_MISSING,
    CHOICE_QUOTA_CLOSED,
    CHOICE_NOT_CONSIDERED,
    CHOICE_NOT_REACHED,
)

# ── mã lý do (hợp đồng §4.7) ─────────────────────────────────────────────────────────────────────────────────────────
STATUS_NOT_IN_POOL = "status_not_in_pool"
LEGACY_APPROVED_WITHOUT_DECISION = "legacy_approved_without_decision"
LEGACY_ENGINE_STATE = "legacy_engine_state"
TUITION_NOT_CLEARED = "tuition_not_cleared"
APPLICATION_FEE_NOT_CLEARED = "application_fee_not_cleared"
MANDATORY_DOCUMENT_MISSING = "mandatory_document_missing"
MANDATORY_DOCUMENT_NOT_VERIFIED = "mandatory_document_not_verified"
ACADEMIC_INFO_DELETED = "academic_info_deleted"
#: Owner Q5 22-11: NV trỏ tới học vụ thuộc NĂM KHÁC năm của lần xét ⇒ DỪNG (mã dừng như ``academic_info_deleted``): không xếp, không
#: sang NV sau — để cán bộ sửa dữ liệu.
CHOICE_ACADEMIC_YEAR_MISMATCH = "choice_academic_year_mismatch"
QUOTA_NOT_CONFIGURED = "quota_not_configured"
GROUP_MISSING = "group_missing"
FLOOR_MISSING = "floor_missing"
CHOICE_CONFIG_INCOMPLETE = "choice_config_incomplete"
TARGET_LEVEL_NOT_CONFIGURED = "target_level_not_configured"
ALL_CHOICES_FAILED = "all_choices_failed"
QUOTA_CLOSED = "quota_closed"
# ── S1, chỉ lần xét theo danh sách: em nào trong danh sách cũng có dòng (thiết kế bản 4 §4, §5.5) ──
PROFILE_DRAFT = "profile_draft"
PROFILE_REJECTED = "profile_rejected"
PROFILE_WITHDRAWN = "profile_withdrawn"
#: Đang chờ rút mà khoản học phí HK1 không còn đủ (``fee_gate_rules.withdrawal_pending_fee_condition``): có phiếu hoàn ĐÃ CHI của khoản
#: ấy / không có. Hai mã chỉ khác câu báo, cùng kết luận "chưa đủ điều kiện".
WITHDRAWAL_FEE_PARTLY_REFUNDED = "withdrawal_fee_partly_refunded"
WITHDRAWAL_FEE_SHORT = "withdrawal_fee_short"
OVER_MAJOR_QUOTA = "over_major_quota"
TIE_AT_LAST_SEAT = "tie_at_last_seat"
#: Chỉ lần xét theo danh sách: ngành ấy có số tối đa (số em trên Quyết định cũ) và em xếp ngoài số ấy / bằng điểm ở chỗ cuối của số ấy.
OVER_SESSION_CAP = "over_session_cap"
TIE_AT_SESSION_CAP = "tie_at_session_cap"
TUITION_MAJOR_MISMATCH = "tuition_major_mismatch"
ETHNIC_PRIORITY_UNDETERMINED = "ethnic_priority_undetermined"
#: Mã của ``per_choice[].reason_codes`` khi tổng điểm dưới sàn.
BELOW_FLOOR = "below_floor"
#: Em đang giữ chỗ ở một lần xét khác đã khoá. Sinh ở cổng dùng chung với bộ văn bản (``set_gate.decision_state_block_reason``), không ở
#: tệp này; ca kiểm khoá hai nơi cùng một mã.
RESERVED_IN_OTHER_SESSION = "reserved_in_other_session"

# ── cờ (hợp đồng §4.8) ──────────────────────────────────────────────────────────────────────────────────────────────
FLAG_RESIDENCE_PROOF_MISSING = "residence_proof_missing"
FLAG_APPSHEET_MARK = "dau_trung_tuyen_appsheet"
FLAG_QUOTA_CLOSED = "quota_closed"
FLAG_OFFERING_INACTIVE = "offering_inactive"
FLAG_MAJOR_INACTIVE = "major_inactive"
FLAG_SAME_CITIZEN_PREVIOUS_YEAR = "same_citizen_admitted_previous_year"
FLAG_SELECTED_IN_OTHER_DRAFT_SESSION = "selected_in_other_draft_session"
FLAG_ETHNIC_PRIORITY_UNDETERMINED = "ethnic_priority_undetermined"
#: S1, chỉ lần xét theo danh sách: em đang chờ rút mà học phí HK1 còn đủ (chưa hoàn, hoặc chỉ hoàn phần đóng thừa).
FLAG_WITHDRAWAL_PENDING_UNREFUNDED = "withdrawal_pending_unrefunded"

# ── gợi ý (hợp đồng §4.9) ───────────────────────────────────────────────────────────────────────────────────────────
HINT_ADMIT_OVER_MAJOR_QUOTA = "admit_over_major_quota"
HINT_CONSIDER_NEXT_CHOICE = "consider_next_choice"
HINT_DEFER_SUPPLEMENT = "defer_supplement"
HINT_ADMIT_WITHOUT_ETHNIC_BONUS = "admit_without_ethnic_bonus"

# ── giới hạn chỗ khi xếp hạng: MỖI giới hạn xếp một lần, một cặp mã riêng (vượt, bằng điểm ở chỗ cuối) ──
SEAT_LIMIT_MAJOR_QUOTA = "major_quota"
SEAT_LIMIT_SESSION_CAP = "session_cap"
SEAT_LIMIT_CODES: Mapping[str, Tuple[str, str]] = {
    SEAT_LIMIT_MAJOR_QUOTA: (OVER_MAJOR_QUOTA, TIE_AT_LAST_SEAT),
    SEAT_LIMIT_SESSION_CAP: (OVER_SESSION_CAP, TIE_AT_SESSION_CAP),
}
#: Mọi mã về chỗ — câu hỏi "chỗ" của Ban thư ký có khi và chỉ khi dòng mang ít nhất một mã trong tập này.
SEAT_REASON_CODES: FrozenSet[str] = frozenset(code for pair in SEAT_LIMIT_CODES.values() for code in pair)

# ── trạng thái học vụ ở ``quota_view`` (hợp đồng §4.10) + cảnh báo (§4.11) ─────────────────────────────────────────────
QUOTA_STATE_OK = "ok"
QUOTA_STATE_CLOSED = "quota_closed"
QUOTA_STATE_NOT_CONFIGURED = "quota_not_configured"
QUOTA_STATE_FLOOR_MISSING = "floor_missing"
QUOTA_STATE_GROUP_MISSING = "group_missing"
QUOTA_STATE_DELETED = "deleted"
#: Mọi giá trị :func:`quota_state` trả (hợp đồng §4.10) — khoá của ``state_counts`` ở E10 (phụ lục HĐ4 E10).
QUOTA_STATES: Tuple[str, ...] = (
    QUOTA_STATE_OK,
    QUOTA_STATE_CLOSED,
    QUOTA_STATE_NOT_CONFIGURED,
    QUOTA_STATE_FLOOR_MISSING,
    QUOTA_STATE_GROUP_MISSING,
    QUOTA_STATE_DELETED,
)

WARNING_QUOTA_TABLE_NOT_LOCKED = "quota_table_not_locked"
WARNING_GROUP_CEILING_WOULD_EXCEED = "group_ceiling_would_exceed"
WARNING_QUOTA_CLOSED_PRESENT = "quota_closed_present"

#: Câu hiển thị gợi ý (đặc tả §6.7; QĐB:17; QĐO1:10; [ĐX] cho ba mã P1) — giao diện có thể dùng làm câu mặc định.
REASON_MESSAGES: Dict[str, str] = {
    QUOTA_NOT_CONFIGURED: "Ngành chưa có chỉ tiêu",
    QUOTA_CLOSED: "Ngành đã đóng tuyển (chỉ tiêu 0)",
    DOCUMENT_CONFIG_MISSING: "Hồ sơ thiếu cấu hình giấy tờ bắt buộc",
    DOCUMENT_CONFIG_INVALID: "Cấu hình giấy tờ bắt buộc của hồ sơ không hợp lệ",
    MANDATORY_DOCUMENT_MISSING: "Chưa có giấy bắt buộc",
    CHOICE_ACADEMIC_YEAR_MISMATCH: "Nguyện vọng thuộc năm tuyển sinh khác năm của lần xét",
}
#: Câu hiển thị cờ A13 (owner K4 21-11), kèm năm + căn cứ ở ``prior_year_findings`` (:class:`PriorYearFinding`; phụ lục kỹ thuật
#: đợt 1 §1).
SAME_CITIZEN_PREVIOUS_YEAR_MESSAGE = "Có hồ sơ chiếm chỗ hoặc có Quyết định trúng tuyển ở năm trước"

# ═══════════════════════════════════════════ tập trạng thái hồ sơ (§6.1) ═══════════════════════════════════════════
#: Tập xét — được xét E2–E7 rồi xét nguyện vọng.
POOL_STATUSES: Tuple[str, ...] = ("submitted", "resubmitted", "reviewing")
#: "Yêu cầu bổ sung" — có dòng, ``ineligible`` ``status_not_in_pool``.
REVISION_REQUESTED_STATUS = "revision_requested"
#: Đã "Phê duyệt" kiểu cũ — CHÍNH tập chiếm chỗ của bộ đếm (đặc tả §6.1 trỏ ``OCCUPYING_STATUSES``). Cùng đối tượng, không chép.
LEGACY_APPROVED_STATUSES = _qos.OCCUPYING_STATUSES
#: Luồng nguyện vọng cũ — ``legacy_engine_state`` (QĐB:24, liệt kê riêng).
LEGACY_ENGINE_STATUSES: Tuple[str, ...] = ("result_published", "waitlisted")
#: Không có dòng trong run (nháp, đã từ chối, đang rút, đã rút).
NO_ROW_STATUSES: Tuple[str, ...] = ("draft", "rejected", "withdrawal_pending", "withdrawn")
#: Đang chờ rút (chờ hoàn phí): ở lần xét THEO DANH SÁCH thì thuộc tập xét, học phí xét bằng
#: ``fee_gate_rules.withdrawal_pending_fee_condition``.
WITHDRAWAL_PENDING_STATUS = "withdrawal_pending"
#: S1, chỉ lần xét theo danh sách: trạng thái ngoài tập xét mà vẫn có dòng, và mã trượt E1 của nó.
LIST_STATUS_CODES: Mapping[str, str] = {
    "draft": PROFILE_DRAFT,
    "rejected": PROFILE_REJECTED,
    "withdrawn": PROFILE_WITHDRAWN,
}
#: Cờ A13: trạng thái "chiếm chỗ" của hồ sơ năm trước = CHÍNH tập của bộ đếm (owner 21-11 — một nguồn; đổi bộ đếm thì A13 đổi theo).
PRIOR_YEAR_OCCUPYING_STATUSES = _qos.OCCUPYING_STATUSES

#: Mã E6 MỨC NGUYỆN VỌNG — áp cho NV đang xét ⇒ DỪNG ở NV ấy (§6.2 E6, §6.5 bước 6). Mọi mã E6 khác là MỨC HỒ SƠ.
E6_CHOICE_LEVEL_CODES: FrozenSet[str] = frozenset(
    {"khong_xac_dinh_luat_cong_diem_kv", "khong_xac_dinh_luat_cong_diem_ut", "diem_hai_nguon_khac"}
)
#: Mã E7 chặn (``decision_state_block_reason`` trừ dấu AppSheet — dấu chỉ là cờ ở lần xét; LXM:38).
E7_APPSHEET_CODE = "dau_trung_tuyen_appsheet"

#: Giấy khai sinh — bước 1 của ưu tiên dân tộc v2 (cùng mã bản in ``council_candidate_repository`` CTE ``giay``).
BIRTH_CERTIFICATE_DOC_CODE = "giay_khai_sinh"
#: Giấy xác nhận thông tin về cư trú — mã có trong mã nguồn (``admission_service`` chú thích; migration ``optdocmat01``). Lượt đọc
#: phải kiểm loại giấy này CÓ trong ``config_document_type`` (thiếu ⇒ 503 ``residence_proof_doc_type_missing``) rồi mới gọi.
RESIDENCE_PROOF_DOC_CODE = "giay_xac_nhan_cu_tru"
#: Mã đối tượng ưu tiên của em dân tộc thiểu số theo hộ khẩu (xã thường trú KV1 hay không) — cùng chữ cột ``ut_ma`` của bản in.
ETHNIC_OBJECT_CODE_KV1 = "01"
ETHNIC_OBJECT_CODE_OTHER = "06"
ETHNIC_OBJECT_CODES: FrozenSet[str] = frozenset({ETHNIC_OBJECT_CODE_KV1, ETHNIC_OBJECT_CODE_OTHER})
KV1_AREA_CODE = "KV1"

DOCUMENT_STATUS_VERIFIED = "verified"
DOCUMENT_STATUS_REJECTED = "rejected"
DOCUMENT_STATUS_MISSING = "missing"
#: Dòng giấy còn đó nhưng người duyệt KHÔNG duyệt được nữa, em phải nộp lại: bị từ chối, hoặc đã "Đặt lại" (tệp đã gỡ).
DOCUMENT_STATUSES_TO_RESUBMIT: FrozenSet[str] = frozenset({DOCUMENT_STATUS_REJECTED, DOCUMENT_STATUS_MISSING})

#: Trạng thái cổng nguyện vọng (kết quả :func:`choice_gate_facts`).
GATE_PASSED = "passed"
GATE_FAILED = "failed"
GATE_CONFIG_INCOMPLETE = "config_incomplete"
GATE_TARGET_LEVEL_NOT_CONFIGURED = "target_level_not_configured"
GATE_STATUSES: Tuple[str, ...] = (GATE_PASSED, GATE_FAILED, GATE_CONFIG_INCOMPLETE, GATE_TARGET_LEVEL_NOT_CONFIGURED)

#: Căn cứ của cờ A13.
#: Căn cứ của cờ A13 (phụ lục kỹ thuật đợt 1 §1 — giá trị ``basis`` của ``prior_year_findings``).
A13_BASIS_OCCUPYING = "occupying_status"
A13_BASIS_ADMISSION_DECISION = "admission_decision"
A13_BASES: Tuple[str, ...] = (A13_BASIS_ADMISSION_DECISION, A13_BASIS_OCCUPYING)

_CENT = Decimal("0.01")


class ReviewInputError(ValueError):
    """Dữ kiện đầu vào tự mâu thuẫn (lỗi của lượt đọc, không phải của hồ sơ) — dừng cả run, KHÔNG đoán. Thông điệp chỉ id / mã."""


# ═══════════════════════════════════════════ dữ kiện đầu vào ═══════════════════════════════════════════
@dataclass(frozen=True)
class DocumentRowFacts:
    """Một dòng giấy thường (``profile_document`` ``category = 'path'``; tối đa một dòng / loại — ``uq_profile_document_path``)."""

    document_id: int
    status: str
    row_version: Optional[int] = None
    verified_format: Optional[str] = None


@dataclass(frozen=True)
class FeeFacts:
    """Một khoản phí đã chọn (học phí HK1) hoặc một khoản lệ phí (``application``, không huỷ)."""

    fee_id: Optional[int]
    status: str
    paid_amount: Optional[Decimal] = None


@dataclass(frozen=True)
class ChoiceGateFacts:
    """Kết quả cổng của MỘT nguyện vọng ở chế độ lần xét (:func:`choice_gate_facts`)."""

    status: str
    reason_codes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ChoiceFacts:
    """Một nguyện vọng của hồ sơ.

    ``check``: dữ kiện E6 MỨC NV (dựng bằng :func:`choice_check` từ dữ kiện hồ sơ — ``nv_in_*`` = NV này, ``luat_kv`` / ``luat_ut``
    của đường xét NV). ``subject_total``: tổng điểm các môn của tổ hợp đã chọn của CHÍNH NV ấy (``profile_choice_score`` — một hàm
    đọc chung với bản in; KHÔNG phải ``final_score`` của engine — BT12). ``application_fee_free``: đường xét có ô
    ``application_fee`` trống HOẶC 0 (QĐO1:11); NV không có đường xét ⇒ ``False`` (không chứng minh được "không thu")."""

    choice_id: int
    display_order: int
    admission_path_id: Optional[int]
    offering_academic_info_id: Optional[int]
    major_id: Optional[int]
    gate: ChoiceGateFacts
    check: set_gate.CheckData
    subject_total: Optional[Decimal]
    application_fee_free: bool


@dataclass(frozen=True)
class AcademicInfoFacts:
    """Một học vụ (ngành × loại hình × năm) — ``annual_quota``: ``None`` = chưa cấu hình, ``0`` = đóng tuyệt đối. ``used_*``: bộ
    đếm Phần A + B (một câu SQL — §7.1); ``used`` = số EM KHÁC NHAU bộ đếm trả, có thể lớn hơn cả hai số kia — máy không tự tính lại.
    Nhãn chỉ để hiển thị (không băm)."""

    offering_academic_info_id: int
    academic_year: int
    offering_id: Optional[int]
    annual_quota: Optional[int]
    group_id: Optional[int]
    is_deleted: bool = False
    offering_inactive: bool = False
    major_inactive: bool = False
    used_publish: int = 0
    used_approved: int = 0
    used: int = 0
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    offering_type: Optional[str] = None


@dataclass(frozen=True)
class GroupFacts:
    """Một nhóm ngành của bảng chỉ tiêu năm (trần ``ceiling`` NOT NULL — GĐ2-A); ``used_*`` theo ``count_by_group``."""

    group_id: int
    code: str
    name: str
    ceiling: int
    used_publish: int = 0
    used_approved: int = 0
    used: int = 0


@dataclass(frozen=True)
class PriorYearProfileFacts:
    """Một hồ sơ CÙNG CCCD ở năm tuyển sinh NHỎ HƠN năm của lần xét (cờ A13 — K4). ``has_effective_decision``: có dòng Quyết định
    trúng tuyển còn hiệu lực ĐÃ GHI TRONG PHẦN MỀM (Quyết định chỉ có trên giấy KHÔNG tính)."""

    academic_year: int
    status: str
    has_effective_decision: bool


@dataclass(frozen=True)
class ProfileFacts:
    """Dữ kiện của MỘT hồ sơ năm Y, đọc trong CÙNG ảnh chụp của run.

    * ``check``: dữ kiện E6 MỨC HỒ SƠ + E7 (đúng ``CheckData`` của GĐ1; ``so_nv`` = số dòng nguyện vọng; ``hp_co`` /
      ``hp_nganh_id`` = khoản học phí HK1 ĐÃ CHỌN theo K2 — cùng khoản với ``tuition_fee``).
    * ``tuition_fee``: khoản HK1 đã chọn (chưa huỷ, ``id`` lớn nhất — mệnh đề của bản in); ``None`` = không có khoản.
    * ``application_fees``: các khoản lệ phí (``application``) KHÔNG huỷ.
    * ``applied_rules``: ảnh chụp ``admission_profile.applied_rules`` NGUYÊN (không tự điền khoá thiếu).
    * ``path_documents``: {mã loại giấy: dòng giấy thường}.
    * ``ethnicity_name``: đã ``COALESCE`` như ``council_candidate_repository.SQL_ETHNICITY_NAME``.
    * ``commune_area_code``: KV của xã thường trú tra theo NĂM CỦA LẦN XÉT (``_lookup_commune_kv`` — bản theo lô); ``None`` = không
      tra ra.
    * ``verified_object_codes``: mã diện ưu tiên có minh chứng ĐÃ DUYỆT theo luật GĐ2-0 (CB3 C6).
    """

    profile_id: int
    status: str
    check: set_gate.CheckData
    tuition_fee: Optional[FeeFacts]
    application_fees: Tuple[FeeFacts, ...]
    applied_rules: Any
    path_documents: Mapping[str, DocumentRowFacts]
    ethnicity_name: Optional[str]
    permanent_commune_code: Optional[str]
    commune_area_code: Optional[str]
    verified_object_codes: Tuple[str, ...]
    choices: Tuple[ChoiceFacts, ...]
    prior_year_profiles: Tuple[PriorYearProfileFacts, ...] = ()
    #: S1, chỉ lần xét theo danh sách: khoản ``tuition_fee`` có phiếu hoàn ĐÃ CHI (``refund_request.status = 'refunded'``). Chỉ chọn câu
    #: báo cho em đang chờ rút; KHÔNG đổi kết luận.
    tuition_refund_paid: bool = False


@dataclass(frozen=True)
class RunFacts:
    """Dữ kiện chung của run. ``floors``: mức sàn của lần xét {học vụ: điểm} — GIÁ TRỊ chụp lúc chạy (P4). ``object_rates``: mọi mức
    đối tượng ĐANG MỞ của năm {mã: điểm} (thiếu mã cần dùng ⇒ ``PriorityRateNotConfigured`` — chỉ khi THẬT SỰ cần, phụ lục điểm 3).
    ``other_draft_auto_profile_ids``: hồ sơ ở tab ``auto`` của run ``done`` MỚI NHẤT của mỗi lần xét nháp KHÁC cùng năm (phụ lục
    điểm 1 — cờ A19). ``session_caps``: số tối đa của lần xét theo danh sách {học vụ: số em trên Quyết định cũ}; học vụ vắng mặt = không
    có giới hạn ấy (KHÔNG phải 0). ``session_caps_unmatched``: số của ngành trên giấy không còn học vụ, (tên, số) — không xếp hạng ai theo
    nó, chỉ chụp vào ``inputs``."""

    academic_year: int
    fee_gate_mode: str
    floors: Mapping[int, Decimal]
    academic_infos: Mapping[int, AcademicInfoFacts]
    groups: Tuple[GroupFacts, ...]
    quota_table_status: str
    object_rates: Mapping[str, Decimal]
    residence_proof_doc_code: str = RESIDENCE_PROOF_DOC_CODE
    other_draft_auto_profile_ids: FrozenSet[int] = frozenset()
    scope_kind: str = REVIEW_SCOPE_YEAR
    session_caps: Mapping[int, int] = dataclasses.field(default_factory=dict)
    session_caps_unmatched: Tuple[Tuple[str, int], ...] = ()


# ═══════════════════════════════════════════ kết quả ═══════════════════════════════════════════
@dataclass(frozen=True)
class ScoreParts:
    """Điểm của MỘT nguyện vọng — mọi phần đã làm tròn hai chữ số qua chuỗi ``"%.2f"`` (§6.3). ``area`` / ``object`` CHƯA trần;
    ``priority_total`` đã trần 2,75; ``review_total`` = điểm in."""

    subject_total: Decimal
    area: Decimal
    object: Decimal
    priority_total: Decimal
    review_total: Decimal

    def as_json(self) -> Dict[str, str]:
        return {
            "subject_total": format_score(self.subject_total),
            "area": format_score(self.area),
            "object": format_score(self.object),
            "priority_total": format_score(self.priority_total),
        }


@dataclass(frozen=True)
class ChoiceOutcome:
    """Một phần tử ``per_choice`` (hợp đồng ``PerChoiceOut``).

    Năm trường cuối ghi cho MỌI nguyện vọng, kể cả nguyện vọng máy không xét tới: bước khoá chụp ngành cuối từ chính phần tử này, và Admin có
    thể cho em vào ở nguyện vọng dưới sàn. ``tuition_major_matches``: ngành của khoản học phí HK1 trùng ngành của nguyện vọng.
    ``offering_inactive`` / ``major_inactive``: loại hình / ngành của CHÍNH nguyện vọng ấy đang ngừng; nguyện vọng không có học vụ ⇒ cả
    hai và ``offering_id`` là ``None``."""

    choice_id: int
    display_order: int
    offering_academic_info_id: Optional[int]
    status: str
    reason_codes: Tuple[str, ...] = ()
    review_total: Optional[Decimal] = None
    floor_score: Optional[Decimal] = None
    offering_id: Optional[int] = None
    admission_path_id: Optional[int] = None
    tuition_major_matches: Optional[bool] = None
    offering_inactive: Optional[bool] = None
    major_inactive: Optional[bool] = None

    def as_json(self) -> Dict[str, Any]:
        return {
            "choice_id": self.choice_id,
            "display_order": self.display_order,
            "offering_academic_info_id": self.offering_academic_info_id,
            "status": self.status,
            "reason_codes": sorted(self.reason_codes),
            "review_total": format_score(self.review_total),
            "floor_score": format_score(self.floor_score),
            "offering_id": self.offering_id,
            "admission_path_id": self.admission_path_id,
            "tuition_major_matches": self.tuition_major_matches,
            "offering_inactive": self.offering_inactive,
            "major_inactive": self.major_inactive,
        }


@dataclass(frozen=True)
class ConsideredChoice:
    """NV được xếp (hợp đồng ``considered_choice``) — luôn thuộc học vụ chỉ tiêu > 0. Nhãn là nhãn LÚC CHẠY."""

    choice_id: int
    display_order: int
    offering_academic_info_id: int
    offering_id: int
    admission_path_id: int
    major_id: int
    major_code: Optional[str]
    major_name: Optional[str]
    offering_type: Optional[str]


@dataclass(frozen=True)
class EthnicDecision:
    """Kết quả bảng quyết định ưu tiên dân tộc v2 (§6.4) — đúng MỘT trạng thái. ``object_code`` = ``01`` / ``06`` khi được cộng."""

    state: str
    object_code: Optional[str] = None
    residence_proof_missing: bool = False


@dataclass(frozen=True)
class PriorYearFinding:
    """Một phần tử ``prior_year_findings`` (phụ lục kỹ thuật đợt 1 §1): năm + căn cứ + trạng thái hồ sơ cũ (``status`` CHỈ khi căn
    cứ là ``occupying_status``; ``None`` khi căn cứ là Quyết định hiệu lực ghi trong phần mềm). KHÔNG có mã hồ sơ cũ, họ tên, CCCD."""

    year: int
    basis: str
    status: Optional[str] = None

    def as_json(self) -> Dict[str, Any]:
        return {"year": self.year, "basis": self.basis, "status": self.status}


@dataclass(frozen=True)
class DocumentCondition:
    """E4: mã trượt (đã sắp) + ``document_gaps`` (``None`` khi E4 đạt HOẶC cấu hình mất / hỏng)."""

    reason_codes: Tuple[str, ...]
    document_gaps: Optional[Dict[str, List[str]]]
    required_codes: Tuple[str, ...]
    #: Phần ảnh chụp cấu hình giấy ĐÃ DÙNG (``RequiredDocuments.material``) — vật liệu ``row_hash``.
    config_material: Any = None


@dataclass(frozen=True)
class ProfileEvaluation:
    """Kết quả của MỘT hồ sơ TRƯỚC bước xếp (§6.6). ``profile_codes`` khác rỗng ⇔ trượt điều kiện hồ sơ E1–E7."""

    facts: ProfileFacts
    profile_codes: Tuple[str, ...]
    document: DocumentCondition
    ethnic: Optional[EthnicDecision]
    per_choice: Tuple[ChoiceOutcome, ...]
    stop_codes: Tuple[str, ...]
    placed: Optional[ConsideredChoice]
    placed_scores: Optional[ScoreParts]
    placed_floor: Optional[Decimal]
    quota_closed_hit: bool


@dataclass(frozen=True)
class SeatTie:
    """Nhóm em cùng điểm bị cắt ngang ở chỗ cuối của MỘT giới hạn. ``seats``: số chỗ còn cho nhóm (chỗ của giới hạn trừ số em điểm cao
    hơn); ``tied``: số em của nhóm. ``seats`` vào mã băm dòng, ``tied`` thì không: nhóm bớt em mà số chỗ như cũ thì câu trả lời của các em
    còn lại vẫn đúng."""

    seats: int
    tied: int


@dataclass(frozen=True)
class SeatOutcome:
    """Vị trí của một em trong học vụ được xếp (§6.6 bước 2–3). ``seat_reasons``: mã về chỗ, đã sắp; rỗng = trong số chỗ của MỌI giới hạn.
    ``ties``: {giới hạn (``SEAT_LIMIT_*``): nhóm bằng điểm ở chỗ cuối mà em thuộc về}."""

    rank_in_major: int
    within_seats: bool
    seat_reasons: Tuple[str, ...] = ()
    ties: Mapping[str, SeatTie] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True)
class ReviewRow:
    """Một dòng kết quả (một em trong một run) — :meth:`column_values` = cột của ``admission_review_row`` (trừ ``id`` / ``run_id``)."""

    profile_id: int
    profile_status: str
    tab: str
    reason_codes: Tuple[str, ...]
    flags: Tuple[str, ...]
    decision_hints: Tuple[str, ...]
    document_gaps: Optional[Dict[str, List[str]]]
    considered: Optional[ConsideredChoice]
    scores: Optional[ScoreParts]
    floor_score: Optional[Decimal]
    rank_in_major: Optional[int]
    within_seats: Optional[bool]
    ethnic_priority_state: Optional[str]
    per_choice: Tuple[ChoiceOutcome, ...]
    prior_year_findings: Tuple[PriorYearFinding, ...]
    seat_ties: Mapping[str, SeatTie]
    row_hash: str

    def column_values(self) -> Dict[str, Any]:
        c, s = self.considered, self.scores
        return {
            "profile_id": self.profile_id,
            "profile_status": self.profile_status,
            "tab": self.tab,
            "reason_codes": list(self.reason_codes),
            "flags": list(self.flags),
            "decision_hints": list(self.decision_hints),
            "document_gaps": self.document_gaps,
            "prior_year_findings": [f.as_json() for f in self.prior_year_findings],
            "considered_choice_id": c.choice_id if c else None,
            "considered_display_order": c.display_order if c else None,
            "considered_offering_academic_info_id": c.offering_academic_info_id if c else None,
            "considered_offering_id": c.offering_id if c else None,
            "considered_admission_path_id": c.admission_path_id if c else None,
            "considered_major_code": c.major_code if c else None,
            "considered_major_name": c.major_name if c else None,
            "considered_offering_type": c.offering_type if c else None,
            "subject_total": s.subject_total if s else None,
            "area_score": s.area if s else None,
            "object_score": s.object if s else None,
            "priority_total": s.priority_total if s else None,
            "review_total": s.review_total if s else None,
            "floor_score": self.floor_score,
            "rank_in_major": self.rank_in_major,
            "within_seats": self.within_seats,
            "seat_ties": {limit: {"seats": t.seats, "tied": t.tied} for limit, t in sorted(self.seat_ties.items())},
            "ethnic_priority_state": self.ethnic_priority_state,
            "per_choice": [o.as_json() for o in self.per_choice],
            "row_hash": self.row_hash,
        }


@dataclass(frozen=True)
class RunEvaluation:
    rows: Tuple[ReviewRow, ...]
    quota_view: Dict[str, Any]
    summary: Dict[str, Any]


# ═══════════════════════════════════════════ tiện ích ═══════════════════════════════════════════
def format_score(value: Optional[Decimal]) -> Optional[str]:
    """Chuỗi điểm đúng hai chữ số (hợp đồng §1.4 — ``^\\d{1,3}\\.\\d{2}$``); ``None`` giữ ``None``."""
    if value is None:
        return None
    return format(Decimal(value).quantize(_CENT), "f")


def _d2(value: float) -> Decimal:
    """Làm tròn hai chữ số DẠNG CHUỖI ``"%.2f"`` rồi đổi sang ``Decimal`` — đúng cách bản in in điểm (§6.3)."""
    return Decimal("%.2f" % value)


def _sorted_unique(codes: Iterable[str]) -> Tuple[str, ...]:
    return tuple(sorted(set(codes)))


# ═══════════════════════════════════════════ E1 — tập xét (§6.1) ═══════════════════════════════════════════
def pool_statuses(scope_kind: str) -> Tuple[str, ...]:
    """Tập xét theo PHẠM VI lần xét — MỘT nguồn cho E1 (:func:`pool_status_codes`), phép kiểm cuối E1–E7
    (:func:`profile_condition_codes`) và ``pool_total`` (:func:`build_summary`). ``year`` = đúng :data:`POOL_STATUSES`; ``list`` thêm em
    đang chờ rút. Phạm vi lạ ⇒ :class:`ReviewInputError`."""
    if scope_kind == REVIEW_SCOPE_YEAR:
        return POOL_STATUSES
    if scope_kind == REVIEW_SCOPE_LIST:
        return (*POOL_STATUSES, WITHDRAWAL_PENDING_STATUS)
    raise ReviewInputError("Phạm vi lần xét lạ: %r" % (scope_kind,))


def has_row(status: str, scope_kind: str = REVIEW_SCOPE_YEAR) -> bool:
    """Hồ sơ có dòng trong run không. ``year``: nháp / đã từ chối / đang rút / đã rút ⇒ không. ``list``: em nào trong danh sách cũng
    có dòng, kể cả bốn trạng thái ấy. Trạng thái lạ ⇒ :class:`ReviewInputError` ở cả hai phạm vi."""
    if status in NO_ROW_STATUSES:
        return status in pool_statuses(scope_kind) or (scope_kind == REVIEW_SCOPE_LIST and status in LIST_STATUS_CODES)
    if (
        status in POOL_STATUSES
        or status == REVISION_REQUESTED_STATUS
        or status in LEGACY_APPROVED_STATUSES
        or status in LEGACY_ENGINE_STATUSES
    ):
        return True
    raise ReviewInputError("Trạng thái hồ sơ không thuộc tập nào của lần xét: %r" % (status,))


def pool_status_codes(
    status: str, *, has_effective_decision: bool, scope_kind: str = REVIEW_SCOPE_YEAR
) -> Tuple[str, ...]:
    """E1 — mã trượt "trạng thái thuộc tập xét" (§6.1). Hồ sơ chiếm chỗ CÓ Quyết định hiệu lực ⇒ mã do E7 sinh
    (``da_co_quyet_dinh``), ở đây trả rỗng. ``list``: nháp / bị từ chối / đã rút ⇒ mã riêng (:data:`LIST_STATUS_CODES`)."""
    if status in pool_statuses(scope_kind):
        return ()
    if scope_kind == REVIEW_SCOPE_LIST and status in LIST_STATUS_CODES:
        return (LIST_STATUS_CODES[status],)
    if status == REVISION_REQUESTED_STATUS:
        return (STATUS_NOT_IN_POOL,)
    if status in LEGACY_APPROVED_STATUSES:
        return () if has_effective_decision else (LEGACY_APPROVED_WITHOUT_DECISION,)
    if status in LEGACY_ENGINE_STATUSES:
        return (LEGACY_ENGINE_STATE,)
    raise ReviewInputError("Trạng thái hồ sơ không có dòng trong lần xét: %r" % (status,))


# ═══════════════════════════════════════════ E3 — lệ phí theo hồ sơ ═══════════════════════════════════════════
def application_fee_cleared(application_fees: Sequence[FeeFacts], choices_fee_free: Sequence[bool]) -> bool:
    """E3 (QĐB:20; QĐO1:11) — theo HỒ SƠ, không theo từng NV:

    1. hơn một khoản lệ phí (không huỷ) ⇒ chưa đạt (dữ liệu lỗi — fail-closed như ``_load_application_fee``);
    2. một khoản ``paid`` / ``waived`` ⇒ đạt; ``partial`` ⇒ chưa đạt;
    3. MỌI NV thuộc đường xét có ô lệ phí trống hoặc 0 ⇒ đạt (không có NV nào ⇒ KHÔNG chứng minh được ⇒ chưa đạt);
    4. còn lại ⇒ chưa đạt."""
    if len(application_fees) > 1:
        return False
    if application_fees:
        status = application_fees[0].status
        if status in (FeeStatusEnum.paid.value, FeeStatusEnum.waived.value):
            return True
        if status == FeeStatusEnum.partial.value:
            return False
    return bool(choices_fee_free) and all(choices_fee_free)


# ═══════════════════════════════════════════ E4 — giấy bắt buộc ═══════════════════════════════════════════
def document_condition(
    applied_rules: Any, path_documents: Mapping[str, DocumentRowFacts], *, scope_kind: str = REVIEW_SCOPE_YEAR
) -> DocumentCondition:
    """E4 hai bước (§6.2): (1) cấu hình giấy hợp lệ — ``required_document_codes`` (MỘT nguồn); mất / hỏng ⇒ mã cấu hình,
    ``document_gaps = None``, KHÔNG sang bước 2; (2) đối chiếu TỪNG mã bắt buộc với dòng giấy thường: không có dòng ⇒
    ``mandatory_document_missing``; có dòng mà trạng thái ≠ ``verified`` (kể cả ``paper_submitted``) ⇒
    ``mandatory_document_not_verified``. Giấy không bắt buộc / ngoài cấu hình không chặn.

    ``list`` (hợp đồng bổ sung 2 §1): giấy :data:`DOCUMENT_STATUSES_TO_RESUBMIT` tính là THIẾU — bảng kiểm giao việc theo mã, mà việc kế
    tiếp là em nộp lại chứ không phải người duyệt bấm duyệt. ``year`` giữ nguyên (đổi thì mã băm dòng của lượt đang có đổi theo)."""
    required = required_document_codes(applied_rules)
    if required.error is not None:
        return DocumentCondition((required.error,), None, (), required.material)
    codes = required.codes or ()
    to_resubmit = DOCUMENT_STATUSES_TO_RESUBMIT if scope_kind == REVIEW_SCOPE_LIST else frozenset()
    missing = sorted(c for c in codes if c not in path_documents or path_documents[c].status in to_resubmit)
    not_verified = sorted(
        c for c in codes if c not in missing and path_documents[c].status != DOCUMENT_STATUS_VERIFIED
    )
    reasons: List[str] = []
    if missing:
        reasons.append(MANDATORY_DOCUMENT_MISSING)
    if not_verified:
        reasons.append(MANDATORY_DOCUMENT_NOT_VERIFIED)
    gaps = {"missing": missing, "not_verified": not_verified} if reasons else None
    return DocumentCondition(tuple(sorted(reasons)), gaps, tuple(codes), required.material)


# ═══════════════════════════════════════════ E5 + E6 + E7 ═══════════════════════════════════════════
def e6_profile_codes(check: set_gate.CheckData) -> Tuple[str, ...]:
    """E5 + E6 mức HỒ SƠ — ``row_block_reason`` chế độ lần xét, bỏ mã mức NV (xét ở :func:`e6_choice_codes`)."""
    codes = set_gate.row_block_reason(check, mode=set_gate.GATE_MODE_REVIEW)
    return _sorted_unique(c for c in codes if c not in E6_CHOICE_LEVEL_CODES)


def e6_choice_codes(check: set_gate.CheckData) -> Tuple[str, ...]:
    """E6 mức NGUYỆN VỌNG — ``row_block_reason`` chế độ lần xét trên dữ kiện của NV, chỉ giữ mã mức NV."""
    codes = set_gate.row_block_reason(check, mode=set_gate.GATE_MODE_REVIEW)
    return _sorted_unique(c for c in codes if c in E6_CHOICE_LEVEL_CODES)


def e7_codes(check: set_gate.CheckData) -> Tuple[str, ...]:
    """E7 — Quyết định GHI TRONG PHẦN MỀM còn hiệu lực / chờ Admin quyết chặn; dấu AppSheet KHÔNG chặn (cờ)."""
    return _sorted_unique(c for c in set_gate.decision_state_block_reason(check) if c != E7_APPSHEET_CODE)


def choice_check(
    profile_check: set_gate.CheckData,
    *,
    choice_id: int,
    major_id: Optional[int],
    admission_path_id: Optional[int],
    subject_group_id: Optional[int],
    offering_academic_info_id: Optional[int],
    offering_id: Optional[int],
    area_rule: Optional[str],
    object_rule: Optional[str],
    score_both_differ: int = 0,
    score_only_choice: int = 0,
    score_only_profile: int = 0,
) -> set_gate.CheckData:
    """Dữ kiện E6 MỨC NV = dữ kiện hồ sơ với phần "nguyện vọng in" thay bằng NV đang xét (§6.2 E6: "gọi cho từng NV đang
    xét"). ``area_rule`` / ``object_rule``: luật cộng điểm của đường xét NV (``cong`` / ``tat`` / ``khong_co_luat`` / ``None``).
    ``score_*``: số môn của tổ hợp NV lệch giữa hai bảng điểm (khuôn ``SQL_CHECK_SOURCE`` CTE ``diem``)."""
    return dataclasses.replace(
        profile_check,
        nv_in_id=choice_id,
        nv_in_nganh_id=major_id,
        nv_in_path_id=admission_path_id,
        nv_in_sg_id=subject_group_id,
        nv_in_ai_id=offering_academic_info_id,
        nv_in_offering_id=offering_id,
        luat_kv=area_rule,
        luat_ut=object_rule,
        diem_ca_hai_khac=score_both_differ,
        diem_chi_nv=score_only_choice,
        diem_chi_hs=score_only_profile,
    )


# ═══════════════════════════════════════════ cổng nguyện vọng (§6.5 bước 6–7) ═══════════════════════════════════════════
def choice_gate_facts(profile: Any, choice: Any) -> ChoiceGateFacts:
    """Cổng điều kiện của MỘT nguyện vọng ở chế độ lần xét — dùng CHUNG ``evaluate_choice_gates`` với T6 (không chép luật). Đối
    tượng ``profile`` / ``choice`` phải đã nạp sẵn chuỗi quan hệ (không đọc CSDL ở đây; thiếu chuỗi ⇒ ``T6ChainNotLoaded`` nổi lên).

    * thiếu đường xét / tiêu chí / tổ hợp không có môn ⇒ :data:`GATE_CONFIG_INCOMPLETE` (bước 6 — kiểm TRƯỚC cổng điều kiện);
    * thiếu cấu hình trình độ / loại hình ⇒ :data:`GATE_TARGET_LEVEL_NOT_CONFIGURED` (bước 6);
    * trượt cổng (trình độ văn hoá, đủ môn, điểm liệt, tổ hợp sai, không điểm) ⇒ :data:`GATE_FAILED` với ĐÚNG mã của engine;
    * cổng điểm TB tối thiểu (``min_gpa`` — QĐB:21 cũ) KHÔNG áp ở lần xét: owner chốt 26-11 "máy xét không dùng ngưỡng điểm
      trung bình tối thiểu nữa, chỉ xét theo điểm xét và điểm sàn; không điền cột gpa_overall", rồi "bỏ luôn ở đường cũ" ⇒
      cổng ấy đã bỏ hẳn trong ``evaluate_choice_gates`` (T6 và lần xét CÙNG luật). Cột / cấu hình ``min_gpa`` giữ nguyên;
    * còn lại ⇒ :data:`GATE_PASSED`. Điểm chuẩn (``BELOW_MIN_SCORE``) KHÔNG áp (Q4): không đọc cờ ``passed`` của
      ``calculate_score`` — chỉ đọc ``status`` hợp lệ / không hợp lệ."""
    if getattr(choice, "admission_path", None) is None or not choice_scoring_config_complete(choice):
        return ChoiceGateFacts(GATE_CONFIG_INCOMPLETE, (CHOICE_CONFIG_INCOMPLETE,))
    try:
        outcome = evaluate_choice_gates(profile, choice)
    except ChoiceTargetLevelNotConfigured:
        return ChoiceGateFacts(GATE_TARGET_LEVEL_NOT_CONFIGURED, (TARGET_LEVEL_NOT_CONFIGURED,))
    if outcome.reason_codes:
        return ChoiceGateFacts(GATE_FAILED, tuple(outcome.reason_codes))
    result = outcome.score_result
    if result is None:
        if not outcome.has_subject_scores:
            return ChoiceGateFacts(GATE_FAILED, (DisqualificationReason.NO_VALID_SCORES.value,))
        return ChoiceGateFacts(GATE_CONFIG_INCOMPLETE, (CHOICE_CONFIG_INCOMPLETE,))
    if result.status == ProfileStatus.INVALID:
        codes = tuple(c for c in result.disqualification_codes if c != DisqualificationReason.BELOW_MIN_SCORE.value)
        return ChoiceGateFacts(GATE_FAILED, codes or (DisqualificationReason.NO_VALID_SCORES.value,))
    return ChoiceGateFacts(GATE_PASSED, ())


# ═══════════════════════════════════════════ ưu tiên dân tộc v2 (§6.4) ═══════════════════════════════════════════
def ethnic_priority(
    *,
    ethnicity_name: Optional[str],
    birth_certificate: Optional[DocumentRowFacts],
    permanent_commune_code: Optional[str],
    commune_area_code: Optional[str],
    residence_proof: Optional[DocumentRowFacts],
) -> EthnicDecision:
    """Bảng quyết định LOẠI TRỪ NHAU (P2) — đi từ trên xuống, dừng ở dòng đầu tiên khớp; CHỈ gọi cho hồ sơ đã qua E1–E7.

    0. Kinh hoặc trống (vị từ một nguồn với bản in) ⇒ ``not_applicable``;
    1. khai sinh chưa ``verified`` / không có dòng ⇒ ``undetermined`` (H1 = A — QĐH1);
    2. mã xã trống hoặc không tra ra KV theo năm của lần xét ⇒ ``undetermined``;
    3. giấy cư trú ``rejected`` ⇒ ``undetermined``;
    4. giấy cư trú ``verified`` ⇒ ``full_evidence`` (``01`` nếu xã KV1, không thì ``06``);
    5. giấy cư trú chưa có dòng / đang chờ ⇒ ``provisional_by_commune`` (tạm cộng như 4) + cờ ``residence_proof_missing``."""
    if is_kinh_or_blank(ethnicity_name):
        return EthnicDecision(ETHNIC_NOT_APPLICABLE)
    if birth_certificate is None or birth_certificate.status != DOCUMENT_STATUS_VERIFIED:
        return EthnicDecision(ETHNIC_UNDETERMINED)
    if not (permanent_commune_code or "").strip() or commune_area_code is None:
        return EthnicDecision(ETHNIC_UNDETERMINED)
    residence_status = residence_proof.status if residence_proof is not None else None
    if residence_status == DOCUMENT_STATUS_REJECTED:
        return EthnicDecision(ETHNIC_UNDETERMINED)
    code = ETHNIC_OBJECT_CODE_KV1 if commune_area_code == KV1_AREA_CODE else ETHNIC_OBJECT_CODE_OTHER
    if residence_status == DOCUMENT_STATUS_VERIFIED:
        return EthnicDecision(ETHNIC_FULL_EVIDENCE, code)
    return EthnicDecision(ETHNIC_PROVISIONAL_BY_COMMUNE, code, residence_proof_missing=True)


def object_score_text(
    ethnic: EthnicDecision,
    verified_object_codes: Sequence[str],
    rates: Mapping[str, Decimal],
    *,
    academic_year: int,
) -> str:
    """Điểm đối tượng (CHƯA trần) khi luật đường xét BẬT cộng đối tượng: mức cao nhất (``best_code_by_rate`` — TT: một diện cao
    nhất) giữa phần dân tộc v2 (``01`` / ``06`` khi được cộng) và các diện khác ĐÃ DUYỆT. Mã ``01`` / ``06`` khai trong diện khác
    KHÔNG tính lần hai [ĐX]. Không diện nào ⇒ ``"0"``. Thiếu mức đang mở của mã cần dùng ⇒ ``PriorityRateNotConfigured`` (cả run 503)."""
    codes: List[str] = []
    if ethnic.object_code is not None:
        codes.append(ethnic.object_code)
    for c in verified_object_codes:
        if c not in ETHNIC_OBJECT_CODES and c not in codes:
            codes.append(c)
    if not codes:
        return set_gate.PRIORITY_SCORE_NOT_ADDED
    missing = [c for c in codes if c not in rates]
    if missing:
        raise PriorityRateNotConfigured(table=RATE_TABLE_OBJECT, academic_year=academic_year, missing_codes=missing)
    picked = {c: Decimal(rates[c]) for c in codes}
    return str(picked[best_code_by_rate(picked, codes)])


# ═══════════════════════════════════════════ điểm — một hàm với bản in (§6.3) ═══════════════════════════════════════════
def review_score(subject_total: Decimal, area_text: str, object_text: str) -> ScoreParts:
    """``review_total`` = ``compute_printed_scores(...).admission_total`` (điểm IN — trần 2,75), làm tròn qua ``"%.2f"``."""
    printed = compute_printed_scores(str(subject_total), area_text, object_text)
    return ScoreParts(
        subject_total=_d2(printed.subject_total),
        area=_d2(printed.area),
        object=_d2(printed.priority),
        priority_total=_d2(printed.priority_total),
        review_total=_d2(printed.admission_total),
    )


def meets_floor(review_total: Decimal, floor_score: Decimal) -> bool:
    """Bằng sàn là ĐẠT (QĐB:15) — so trên ``Decimal`` hai chữ số."""
    return Decimal(review_total) >= Decimal(floor_score)


def choice_score(
    choice: ChoiceFacts, profile: ProfileFacts, ethnic: EthnicDecision, run: RunFacts
) -> ScoreParts:
    """Điểm của MỘT NV: tổng môn của tổ hợp NV + điểm KV theo luật đường xét (``printed_area_score``) + điểm đối tượng theo công tắc
    (``printed_priority_score``; mức chỉ tra khi công tắc BẬT — phụ lục điểm 3)."""
    if choice.subject_total is None:
        raise ReviewInputError("NV %s qua cổng mà không có tổng điểm môn." % choice.choice_id)
    area_text = set_gate.printed_area_score(choice.check)
    if area_text is None:
        raise ReviewInputError("NV %s không xác định được điểm KV mà không có mã E6." % choice.choice_id)
    if choice.check.luat_ut == set_gate.AREA_RULE_ADD:
        raw_object = object_score_text(
            ethnic, profile.verified_object_codes, run.object_rates, academic_year=run.academic_year
        )
    else:
        raw_object = set_gate.PRIORITY_SCORE_NOT_ADDED
    object_text = set_gate.printed_priority_score(choice.check.luat_ut, raw_object)
    if object_text is None:
        raise ReviewInputError("NV %s không xác định được điểm đối tượng mà không có mã E6." % choice.choice_id)
    return review_score(choice.subject_total, area_text, object_text)


# ═══════════════════════════════════════════ hồ sơ — E1–E7 rồi nguyện vọng ═══════════════════════════════════════════
def _ordered_choices(choices: Iterable[ChoiceFacts]) -> List[ChoiceFacts]:
    return sorted(choices, key=lambda c: (c.display_order, c.choice_id))


def withdrawal_fee_codes(profile: ProfileFacts) -> Tuple[str, ...]:
    """S1 — E2 của em ĐANG CHỜ RÚT ở lần xét theo danh sách, trên khoản HK1 đã chọn: đủ ⇒ rỗng; không đủ ⇒ MỘT mã, tách hai ca
    chỉ để báo đúng câu (đã hoàn một phần / chưa đóng đủ). Không có khoản nào ⇒ rỗng (E6 đã sinh ``thieu_hoc_phi_hk1``)."""
    if profile.tuition_fee is None or fee_gate_rules.withdrawal_pending_fee_condition(profile.tuition_fee.status):
        return ()
    return (WITHDRAWAL_FEE_PARTLY_REFUNDED if profile.tuition_refund_paid else WITHDRAWAL_FEE_SHORT,)


def _withdrawal_pending_in_pool(profile: ProfileFacts, run: RunFacts) -> bool:
    return profile.status == WITHDRAWAL_PENDING_STATUS and profile.status in pool_statuses(run.scope_kind)


def profile_condition_codes(profile: ProfileFacts, run: RunFacts) -> Tuple[Tuple[str, ...], DocumentCondition]:
    """Mọi mã trượt E1–E7 của hồ sơ (ghi ĐỦ, không dừng ở mã đầu — J1 dòng 3; CB3 A5) + kết quả E4."""
    check = profile.check
    if (profile.tuition_fee is not None) != bool(check.hp_co):
        raise ReviewInputError("Hồ sơ %s: khoản học phí HK1 lệch dữ kiện E6." % profile.profile_id)
    if check.so_nv != len(profile.choices):
        raise ReviewInputError("Hồ sơ %s: số nguyện vọng lệch dữ kiện E6." % profile.profile_id)
    codes: Set[str] = set(
        pool_status_codes(
            profile.status, has_effective_decision=check.qd_hieu_luc_id is not None, scope_kind=run.scope_kind
        )
    )
    # E2 — chế độ đã kiểm ở đầu run; không có khoản ⇒ mã ``thieu_hoc_phi_hk1`` của E6. Em đang chờ rút (chỉ lần xét theo danh sách)
    # đi điều kiện riêng, không phụ thuộc chế độ.
    if _withdrawal_pending_in_pool(profile, run):
        codes.update(withdrawal_fee_codes(profile))
    elif profile.tuition_fee is not None:
        verdict = fee_gate_rules.evaluate_selected_fee(
            run.fee_gate_mode, status=profile.tuition_fee.status, paid_amount=profile.tuition_fee.paid_amount
        )
        if not verdict.cleared:
            codes.add(TUITION_NOT_CLEARED)
    # E3
    if not application_fee_cleared(profile.application_fees, [c.application_fee_free for c in profile.choices]):
        codes.add(APPLICATION_FEE_NOT_CLEARED)
    # E4
    document = document_condition(profile.applied_rules, profile.path_documents, scope_kind=run.scope_kind)
    codes.update(document.reason_codes)
    # E5 + E6 mức hồ sơ
    codes.update(e6_profile_codes(check))
    # E7
    codes.update(e7_codes(check))
    if profile.status not in pool_statuses(run.scope_kind) and not codes:
        raise ReviewInputError("Hồ sơ %s ngoài tập xét mà không có mã E1–E7." % profile.profile_id)
    return tuple(sorted(codes)), document


def tuition_major_matches(check: set_gate.CheckData, major_id: Optional[int]) -> bool:
    """Khoản học phí HK1 ghi đúng ngành này không (owner Q5) — MỘT phép so cho mã ``tuition_major_mismatch`` của dòng và cho từng phần tử
    ``per_choice``. Thiếu một trong hai vế ⇒ ``False``."""
    return major_id is not None and check.hp_nganh_id == major_id


def _choice_outcome(
    choice: ChoiceFacts,
    profile: ProfileFacts,
    run: RunFacts,
    status: str,
    reason_codes: Tuple[str, ...] = (),
    review_total: Optional[Decimal] = None,
    floor: Optional[Decimal] = None,
) -> ChoiceOutcome:
    """Phần tử ``per_choice`` của một nguyện vọng — MỘT chỗ dựng, nên năm trường về ngành có mặt ở mọi trạng thái."""
    ai = run.academic_infos.get(choice.offering_academic_info_id) if choice.offering_academic_info_id is not None else None
    return ChoiceOutcome(
        choice.choice_id,
        choice.display_order,
        choice.offering_academic_info_id,
        status,
        reason_codes,
        review_total,
        floor,
        offering_id=ai.offering_id if ai is not None else None,
        admission_path_id=choice.admission_path_id,
        tuition_major_matches=tuition_major_matches(profile.check, choice.major_id),
        offering_inactive=ai.offering_inactive if ai is not None else None,
        major_inactive=ai.major_inactive if ai is not None else None,
    )


def evaluate_profile(profile: ProfileFacts, run: RunFacts) -> Optional[ProfileEvaluation]:
    """Một hồ sơ TRƯỚC bước xếp. ``None`` ⇔ hồ sơ không có dòng (§6.1).

    Trượt BẤT KỲ điều kiện E1–E7 ⇒ dừng: không ưu tiên, không điểm, ``per_choice`` rỗng (P2). Qua hết ⇒ ưu tiên v2 rồi xét từng NV
    theo ``display_order`` (rồi ``id``) đúng thứ tự §6.5."""
    if not has_row(profile.status, run.scope_kind):
        return None
    profile_codes, document = profile_condition_codes(profile, run)
    if profile_codes:
        return ProfileEvaluation(profile, profile_codes, document, None, (), (), None, None, None, False)
    if not profile.choices:
        # Không tới được khi dữ kiện nhất quán (E6 sinh ``nhieu_nv_khong_co_nv`` / ``mot_nv_khong_co_dong_nguyen_vong``). Đặc tả
        # CHƯA nói ca này ⇒ KHÔNG tự đặt luật (bàn giao L2) — dừng cả run.
        raise ReviewInputError("Hồ sơ %s qua E1–E7 mà không có nguyện vọng." % profile.profile_id)
    ethnic = ethnic_priority(
        ethnicity_name=profile.ethnicity_name,
        birth_certificate=profile.path_documents.get(BIRTH_CERTIFICATE_DOC_CODE),
        permanent_commune_code=profile.permanent_commune_code,
        commune_area_code=profile.commune_area_code,
        residence_proof=profile.path_documents.get(run.residence_proof_doc_code),
    )
    outcomes: List[ChoiceOutcome] = []
    stop_codes: Tuple[str, ...] = ()
    placed: Optional[ConsideredChoice] = None
    placed_scores: Optional[ScoreParts] = None
    placed_floor: Optional[Decimal] = None
    quota_closed_hit = False
    for choice in _ordered_choices(profile.choices):
        if placed is not None:
            outcomes.append(_choice_outcome(choice, profile, run, CHOICE_NOT_CONSIDERED))
            continue
        if stop_codes:
            outcomes.append(_choice_outcome(choice, profile, run, CHOICE_NOT_REACHED))
            continue
        outcome, scores, ai = _evaluate_choice(choice, profile, ethnic, run)
        outcomes.append(outcome)
        if outcome.status == CHOICE_CONFIG_MISSING:
            stop_codes = outcome.reason_codes
        elif outcome.status == CHOICE_QUOTA_CLOSED:
            quota_closed_hit = True
        elif outcome.status == CHOICE_PASSED_FLOOR:
            placed = ConsideredChoice(
                choice_id=choice.choice_id,
                display_order=choice.display_order,
                offering_academic_info_id=ai.offering_academic_info_id,
                offering_id=ai.offering_id,
                admission_path_id=choice.admission_path_id,
                major_id=choice.major_id,
                major_code=ai.major_code,
                major_name=ai.major_name,
                offering_type=ai.offering_type,
            )
            placed_scores, placed_floor = scores, outcome.floor_score
    return ProfileEvaluation(
        profile, (), document, ethnic, tuple(outcomes), stop_codes, placed, placed_scores, placed_floor, quota_closed_hit
    )


#: Phán quyết bước 0–6 của MỘT NV (§6.5) — :func:`choice_config_verdict`.
CHOICE_STEP_STOP = "stop"  # máy xét DỪNG ở NV này, không sang NV kế (bước 0, 1, 2, 4, 5, 6)
CHOICE_STEP_NEXT = "next"  # bước 3 — chỉ tiêu 0 (ngành đã đóng) ⇒ sang NV kế
CHOICE_STEP_CONSIDER = "consider"  # qua đủ bước 0–6 ⇒ xét tiếp bước 7–9 (cổng, điểm, sàn)


@dataclass(frozen=True)
class ChoiceConfigVerdict:
    """Kết quả :func:`choice_config_verdict`: ``kind`` ∈ {stop, next, consider}; ``codes`` = mã dừng (stop) / ``quota_closed``
    (next); ``academic_info`` / ``floor`` có khi đã đọc tới (floor chỉ có từ bước 6)."""

    kind: str
    codes: Tuple[str, ...] = ()
    academic_info: Optional[AcademicInfoFacts] = None
    floor: Optional[Decimal] = None


def choice_config_verdict(choice: ChoiceFacts, run: RunFacts) -> ChoiceConfigVerdict:
    """§6.5 bước 0–6 cho MỘT NV — MỘT vị từ "NV này DỪNG ở đâu / sang NV kế / xét được" cho CẢ máy xét (:func:`_evaluate_choice`)
    lẫn gợi ý ``consider_next_choice`` (:func:`_later_open_choice`) — owner 22-11
    (``logs-P5/cong-bo-ket-qua/gd2/gd2b/dot2/QUYET-DINH-OWNER-GD2B-DOT2-MOI-MA-DUNG-2026-11-22.md``, CLAUDE.md §7). Thứ tự bước và mã
    giữ nguyên như máy xét trước khi tách. Phụ lục điểm 2: đứt chuỗi TRƯỚC học vụ (thiếu đường xét / học vụ) ⇒
    ``choice_config_incomplete`` ngay. Chỉ đọc ``choice`` + ``run`` (sàn ở ``run.floors``). Dữ kiện lạ ⇒ :class:`ReviewInputError`."""
    cid, ai_id = choice.choice_id, choice.offering_academic_info_id
    if choice.gate.status not in GATE_STATUSES:
        raise ReviewInputError("NV %s: trạng thái cổng lạ %r." % (cid, choice.gate.status))
    if choice.admission_path_id is None or ai_id is None:
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (CHOICE_CONFIG_INCOMPLETE,))
    ai = run.academic_infos.get(ai_id)
    if ai is None:
        raise ReviewInputError("Thiếu dữ kiện học vụ %s của NV %s." % (ai_id, cid))
    if int(ai.academic_year) != int(run.academic_year):  # bước 0 — owner Q5 22-11: học vụ năm khác ⇒ DỪNG
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (CHOICE_ACADEMIC_YEAR_MISMATCH,), ai)
    if ai.is_deleted:  # bước 1
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (ACADEMIC_INFO_DELETED,), ai)
    if ai.annual_quota is None:  # bước 2 — chưa cấu hình ⇒ DỪNG (QĐB:17)
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (QUOTA_NOT_CONFIGURED,), ai)
    if ai.annual_quota < 0:
        raise ReviewInputError("Học vụ %s có chỉ tiêu âm." % ai_id)
    if ai.annual_quota == 0:  # bước 3 — đóng tuyệt đối, xét tiếp NV kế (QĐB:16, QĐO1:9)
        return ChoiceConfigVerdict(CHOICE_STEP_NEXT, (QUOTA_CLOSED,), ai)
    if ai.group_id is None:  # bước 4
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (GROUP_MISSING,), ai)
    floor = run.floors.get(ai_id)
    if floor is None:  # bước 5
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, (FLOOR_MISSING,), ai)
    floor = Decimal(floor)
    step6: List[str] = []  # bước 6
    if ai.offering_id is None or choice.major_id is None or choice.gate.status == GATE_CONFIG_INCOMPLETE:
        step6.append(CHOICE_CONFIG_INCOMPLETE)
    if choice.gate.status == GATE_TARGET_LEVEL_NOT_CONFIGURED:
        step6.append(TARGET_LEVEL_NOT_CONFIGURED)
    step6.extend(e6_choice_codes(choice.check))
    if step6:
        return ChoiceConfigVerdict(CHOICE_STEP_STOP, _sorted_unique(step6), ai, floor)
    return ChoiceConfigVerdict(CHOICE_STEP_CONSIDER, (), ai, floor)


def _evaluate_choice(
    choice: ChoiceFacts, profile: ProfileFacts, ethnic: EthnicDecision, run: RunFacts
) -> Tuple[ChoiceOutcome, Optional[ScoreParts], Optional[AcademicInfoFacts]]:
    """§6.5 bước 0–9 cho MỘT NV (gặp ô nào thì dừng xét NV ấy): bước 0–6 qua vị từ chung :func:`choice_config_verdict`, rồi bước
    7–9 (cổng, điểm, sàn)."""
    verdict = choice_config_verdict(choice, run)
    if verdict.kind == CHOICE_STEP_STOP:
        codes = _sorted_unique(verdict.codes)
        return _choice_outcome(choice, profile, run, CHOICE_CONFIG_MISSING, codes, None, verdict.floor), None, None
    if verdict.kind == CHOICE_STEP_NEXT:
        return _choice_outcome(choice, profile, run, CHOICE_QUOTA_CLOSED, (QUOTA_CLOSED,)), None, None
    ai, floor = verdict.academic_info, verdict.floor
    if choice.gate.status == GATE_FAILED:  # bước 7 — sang NV kế
        codes = _sorted_unique(choice.gate.reason_codes)
        return _choice_outcome(choice, profile, run, CHOICE_FAILED_GATE, codes, None, floor), None, None
    scores = choice_score(choice, profile, ethnic, run)  # bước 8–9
    if not meets_floor(scores.review_total, floor):
        return _choice_outcome(choice, profile, run, CHOICE_BELOW_FLOOR, (BELOW_FLOOR,), scores.review_total, floor), None, None
    return _choice_outcome(choice, profile, run, CHOICE_PASSED_FLOOR, (), scores.review_total, floor), scores, ai


# ═══════════════════════════════════════════ xếp theo Q1 (§6.6) ═══════════════════════════════════════════
def seats_left(ai: AcademicInfoFacts) -> int:
    """Chỗ còn S(X) = chỉ tiêu năm − đã dùng (Phần A + B), nhỏ nhất 0. Chỉ gọi cho học vụ chỉ tiêu > 0."""
    if ai.annual_quota is None:
        raise ReviewInputError("Học vụ %s chưa cấu hình chỉ tiêu." % ai.offering_academic_info_id)
    return max(int(ai.annual_quota) - int(ai.used), 0)


def _cut_at(ordered: Sequence[Decimal], seats: int) -> Tuple[Optional[Decimal], Optional[SeatTie]]:
    """Cắt một dãy điểm GIẢM DẦN ở ``seats`` chỗ: ``(điểm nhỏ nhất còn trong số chỗ, nhóm bằng điểm ở chỗ cuối)``. Đủ chỗ cho mọi em ⇒
    ``(None, None)``. Có nhóm bằng điểm bị cắt ngang ⇒ vế đầu là điểm của CHÍNH nhóm ấy, và không em nào của nhóm trong số chỗ. Chỉ gọi
    khi ``seats`` > 0."""
    if len(ordered) <= seats:
        return None, None
    cutoff = ordered[seats - 1]
    if ordered[seats] != cutoff:
        return cutoff, None
    above = sum(1 for v in ordered if v > cutoff)
    return cutoff, SeatTie(seats=seats - above, tied=sum(1 for v in ordered if v == cutoff))


def rank_major(
    scores: Mapping[int, Decimal], seats: int, session_cap: Optional[int] = None
) -> Dict[int, SeatOutcome]:
    """Xếp các em của MỘT học vụ (§6.6 bước 2–3): tổng điểm GIẢM DẦN; NV1 / NV2 bình đẳng; KHÔNG dùng id hồ sơ, giờ nộp, thứ tự NV
    hay thứ tự nào khác để phân hạng. ``rank_in_major`` = hạng xếp liền (bằng điểm cùng hạng) [ĐX: hạng dày 1, 1, 2].

    Xếp MỘT lần cho MỖI giới hạn: chỗ còn của ngành (``seats``), rồi số tối đa của lần xét khi ngành ấy có (``session_cap``; ``None`` = không
    có, ``0`` = không em nào). Với giới hạn S: |L| ≤ S ⇒ mọi em trong số chỗ. S = 0 ⇒ mọi em vượt. |L| > S ≥ 1: t = điểm em thứ S; em
    thứ S + 1 cũng có t ⇒ MỌI em điểm t bằng điểm ở chỗ cuối, em điểm > t trong số chỗ; không thì S em đầu trong số chỗ; còn lại vượt.
    Em trong số chỗ khi qua MỌI giới hạn; mã của từng giới hạn ở :data:`SEAT_LIMIT_CODES`. KHÔNG gộp thành "lấy số nhỏ hơn rồi xếp một
    lần": làm vậy không còn biết em vượt giới hạn nào."""
    limits = {SEAT_LIMIT_MAJOR_QUOTA: seats}
    if session_cap is not None:
        limits[SEAT_LIMIT_SESSION_CAP] = session_cap
    if any(n < 0 for n in limits.values()):
        raise ValueError("Số chỗ còn âm.")
    values = {pid: Decimal(v) for pid, v in scores.items()}
    ordered = sorted(values.values(), reverse=True)
    rank_of = {v: i + 1 for i, v in enumerate(sorted(set(ordered), reverse=True))}
    reasons: Dict[int, List[str]] = {pid: [] for pid in values}
    ties: Dict[int, Dict[str, SeatTie]] = {pid: {} for pid in values}
    for limit, n in limits.items():
        over, tied_at_last_seat = SEAT_LIMIT_CODES[limit]
        cutoff, tie = _cut_at(ordered, n) if n else (None, None)
        for pid, v in values.items():
            if n and (cutoff is None or v > cutoff or (v == cutoff and tie is None)):
                continue
            if tie is not None and v == cutoff:
                reasons[pid].append(tied_at_last_seat)
                ties[pid][limit] = tie
            else:
                reasons[pid].append(over)
    return {
        pid: SeatOutcome(rank_of[v], not reasons[pid], tuple(sorted(reasons[pid])), ties[pid]) for pid, v in values.items()
    }


def rank_placements(evaluations: Sequence[ProfileEvaluation], run: RunFacts) -> Dict[int, SeatOutcome]:
    """Xếp TỪNG học vụ độc lập (mỗi em chỉ ở một học vụ) — {id hồ sơ: vị trí}."""
    by_ai: Dict[int, Dict[int, Decimal]] = {}
    for e in evaluations:
        if e.placed is not None:
            by_ai.setdefault(e.placed.offering_academic_info_id, {})[e.facts.profile_id] = e.placed_scores.review_total
    out: Dict[int, SeatOutcome] = {}
    for ai_id, scores in by_ai.items():
        ai = run.academic_infos[ai_id]
        if not ai.annual_quota or ai.annual_quota <= 0:
            raise ReviewInputError("NV được xếp vào học vụ %s có chỉ tiêu không dương." % ai_id)
        out.update(rank_major(scores, seats_left(ai), run.session_caps.get(ai_id)))
    return out


# ═══════════════════════════════════════════ cờ A13 / A19 ═══════════════════════════════════════════
def same_citizen_previous_year(
    review_year: int, prior_profiles: Iterable[PriorYearProfileFacts]
) -> Tuple[PriorYearFinding, ...]:
    """Cờ A13 (K4 + biên bản A13 21-11): hồ sơ CÙNG CCCD ở MỌI năm tuyển sinh NHỎ HƠN năm Y của lần xét, thoả ít nhất một —
    (a) đang ở trạng thái chiếm chỗ theo ĐÚNG định nghĩa của bộ đếm (``quota_occupancy_service.OCCUPYING_STATUSES``) ⇒ phần tử
    ``occupying_status`` kèm trạng thái ấy; (b) có Quyết định trúng tuyển còn hiệu lực ĐÃ GHI TRONG PHẦN MỀM ⇒ phần tử
    ``admission_decision``, ``status = None``. Thứ tự: năm GIẢM dần, rồi căn cứ (phụ lục kỹ thuật đợt 1 §1); phần tử trùng gộp một.
    Chỉ để Ban thư ký đối chiếu: KHÔNG đổi tab, KHÔNG đổi chỉ tiêu. Hồ sơ năm ≥ Y ⇒ :class:`ReviewInputError` (lượt đọc phải lọc)."""
    found: Set[PriorYearFinding] = set()
    for p in prior_profiles:
        if p.academic_year >= review_year:
            raise ReviewInputError("Hồ sơ năm %s không phải năm trước năm %s." % (p.academic_year, review_year))
        if p.status in _qos.OCCUPYING_STATUSES:
            found.add(PriorYearFinding(int(p.academic_year), A13_BASIS_OCCUPYING, p.status))
        if p.has_effective_decision:
            found.add(PriorYearFinding(int(p.academic_year), A13_BASIS_ADMISSION_DECISION, None))
    return tuple(sorted(found, key=lambda f: (-f.year, f.basis, f.status or "")))


#: Cờ A13 (owner Q7 22-11): so CCCD sau khi xoá MỌI ký tự khoảng trắng (định nghĩa ``str.isspace`` của Python — mọi ký tự ấy
#: đều ≤ U+3000, test kiểm trên toàn bảng mã) ở CẢ HAI phía; rỗng sau khi xoá ⇒ không so. MỘT định nghĩa cho phía Python
#: (:func:`citizen_id_match_key`) và câu SQL của bộ nạp (:data:`CITIZEN_ID_WHITESPACE_PATTERN`, truyền làm tham số
#: ``regexp_replace``). Mã chưa có hàm chuẩn hoá CCCD nào khác (rà 22-11).
CITIZEN_ID_WHITESPACE: str = "".join(c for c in map(chr, range(0x3001)) if c.isspace())
CITIZEN_ID_WHITESPACE_PATTERN: str = "[" + "".join("\\u%04x" % ord(c) for c in CITIZEN_ID_WHITESPACE) + "]"
_CITIZEN_ID_DROP = {ord(c): None for c in CITIZEN_ID_WHITESPACE}


def citizen_id_match_key(value: Any) -> Optional[str]:
    """Khoá so CCCD của cờ A13: bỏ mọi khoảng trắng; ``None`` khi trống / rỗng sau khi bỏ (không ghép với ai)."""
    if value is None:
        return None
    key = str(value).translate(_CITIZEN_ID_DROP)
    return key or None


def selected_in_other_draft_session(profile_id: int, other_draft_auto_profile_ids: FrozenSet[int]) -> bool:
    """Cờ A19 (phụ lục điểm 1): hồ sơ đang ở tab ``auto`` của run ``done`` mới nhất của một lần xét nháp KHÁC cùng năm. Không chặn,
    không đổi tab."""
    return profile_id in other_draft_auto_profile_ids


# ═══════════════════════════════════════════ dựng dòng ═══════════════════════════════════════════
def _later_open_choice(evaluation: ProfileEvaluation, run: RunFacts) -> bool:
    """Gợi ý ``consider_next_choice``: duyệt các NV SAU NV được xếp theo ĐÚNG thứ tự máy xét (:func:`_ordered_choices`), phán từng NV
    bằng CHÍNH vị từ của máy xét (:func:`choice_config_verdict`) — owner 22-11 "mọi mã dừng của máy xét"
    (``…/QUYET-DINH-OWNER-GD2B-DOT2-MOI-MA-DUNG-2026-11-22.md``; trước đó ``…MA-DUNG-GOI-Y…``, Codex GĐ2-B lượt 2 P3):

    * NV mà máy xét DỪNG (bước 0, 1, 2, 4, 5, 6 — và mọi mã dừng thêm sau này) ⇒ ``False``: máy xét không sang NV sau, gợi ý dừng
      CÙNG chỗ;
    * CHỈ đi tiếp qua NV chỉ tiêu 0 (bước 3 — máy xét sang NV kế);
    * NV qua đủ bước 0–6 ⇒ ``True``. Gợi ý không bao giờ trỏ vào học vụ chỉ tiêu 0 / trống [ĐX]."""
    placed = evaluation.placed
    for c in _ordered_choices(evaluation.facts.choices):
        if (c.display_order, c.choice_id) <= (placed.display_order, placed.choice_id):
            continue
        verdict = choice_config_verdict(c, run)
        if verdict.kind == CHOICE_STEP_NEXT:
            continue
        return verdict.kind == CHOICE_STEP_CONSIDER
    return False


def _base_flags(evaluation: ProfileEvaluation, run: RunFacts, findings: Tuple[PriorYearFinding, ...]) -> Set[str]:
    flags: Set[str] = set()
    if evaluation.facts.check.dau_appsheet:
        flags.add(FLAG_APPSHEET_MARK)
    if findings:
        flags.add(FLAG_SAME_CITIZEN_PREVIOUS_YEAR)
    if selected_in_other_draft_session(evaluation.facts.profile_id, run.other_draft_auto_profile_ids):
        flags.add(FLAG_SELECTED_IN_OTHER_DRAFT_SESSION)
    if evaluation.quota_closed_hit:
        flags.add(FLAG_QUOTA_CLOSED)
    if evaluation.ethnic is not None and evaluation.ethnic.residence_proof_missing:
        flags.add(FLAG_RESIDENCE_PROOF_MISSING)
    if (
        _withdrawal_pending_in_pool(evaluation.facts, run)
        and evaluation.facts.tuition_fee is not None
        and not withdrawal_fee_codes(evaluation.facts)
    ):
        flags.add(FLAG_WITHDRAWAL_PENDING_UNREFUNDED)
    return flags


def classify(
    evaluation: ProfileEvaluation, seat: Optional[SeatOutcome]
) -> Tuple[str, Tuple[str, ...]]:
    """Tab + mã lý do (§6.7) — chưa có gợi ý / cờ. ``auto`` chỉ khi trong số chỗ và không có ca chuyển "Cần Ban thư ký quyết"
    (Q5 lệch ngành học phí; ưu tiên dân tộc ``undetermined``) — hai ca ấy VẪN giữ chỗ tạm (QĐB:23)."""
    if evaluation.profile_codes:
        return TAB_INELIGIBLE, evaluation.profile_codes
    if evaluation.stop_codes:
        return TAB_INELIGIBLE, evaluation.stop_codes
    if evaluation.placed is None:
        codes = [ALL_CHOICES_FAILED] + ([QUOTA_CLOSED] if evaluation.quota_closed_hit else [])
        return TAB_NOT_PASSED, _sorted_unique(codes)
    if seat is None:
        raise ReviewInputError("Hồ sơ %s có NV được xếp mà chưa xếp hạng." % evaluation.facts.profile_id)
    codes: List[str] = list(seat.seat_reasons)
    if not tuition_major_matches(evaluation.facts.check, evaluation.placed.major_id):
        codes.append(TUITION_MAJOR_MISMATCH)
    if evaluation.ethnic is not None and evaluation.ethnic.state == ETHNIC_UNDETERMINED:
        codes.append(ETHNIC_PRIORITY_UNDETERMINED)
    if not codes:
        return TAB_AUTO, ()
    return TAB_NEEDS_DECISION, _sorted_unique(codes)


def group_room_after_auto(rows_auto_ai_ids: Iterable[int], run: RunFacts) -> Dict[int, int]:
    """{nhóm: trần − đã dùng − số em ``auto`` của run vào các học vụ thành viên} (có thể âm — chỉ cảnh báo, QĐB:25)."""
    auto_by_group: Counter = Counter()
    for ai_id in rows_auto_ai_ids:
        gid = run.academic_infos[ai_id].group_id
        if gid is not None:
            auto_by_group[gid] += 1
    return {g.group_id: int(g.ceiling) - int(g.used) - auto_by_group[g.group_id] for g in run.groups}


def evaluate_run(profiles: Sequence[ProfileFacts], run: RunFacts) -> RunEvaluation:
    """Toàn bộ luật của MỘT run "Kiểm hồ sơ" trên dữ kiện đã đọc trong MỘT ảnh chụp. Chế độ cổng học phí kiểm TRƯỚC mọi hồ sơ
    (chế độ lạ ⇒ ``fee_gate_rules.FeeGateModeInvalid`` — nơi gọi đổi ra 503, không ghi gì)."""
    fee_gate_rules.require_fee_gate_mode(run.fee_gate_mode)
    seen: Set[int] = set()
    evaluations: List[ProfileEvaluation] = []
    for p in profiles:
        if p.profile_id in seen:
            raise ReviewInputError("Hồ sơ %s xuất hiện hai lần." % p.profile_id)
        seen.add(p.profile_id)
        e = evaluate_profile(p, run)
        if e is not None:
            evaluations.append(e)
    seats = rank_placements(evaluations, run)
    staged = []
    for e in evaluations:
        seat = seats.get(e.facts.profile_id)
        tab, reasons = classify(e, seat)
        staged.append((e, seat, tab, reasons))
    room = group_room_after_auto(
        (e.placed.offering_academic_info_id for e, _, tab, _ in staged if tab == TAB_AUTO), run
    )
    rows: List[ReviewRow] = []
    for e, seat, tab, reasons in staged:
        rows.append(_build_row(e, seat, tab, reasons, room, run))
    rows.sort(key=lambda r: r.profile_id)
    return RunEvaluation(tuple(rows), build_quota_view(rows, run), build_summary(rows, run))


def _build_row(
    e: ProfileEvaluation,
    seat: Optional[SeatOutcome],
    tab: str,
    reasons: Tuple[str, ...],
    room: Mapping[int, int],
    run: RunFacts,
) -> ReviewRow:
    findings = same_citizen_previous_year(run.academic_year, e.facts.prior_year_profiles)
    flags = _base_flags(e, run, findings)
    hints: Set[str] = set()
    if tab == TAB_NOT_PASSED and e.ethnic is not None and e.ethnic.state == ETHNIC_UNDETERMINED:
        flags.add(FLAG_ETHNIC_PRIORITY_UNDETERMINED)
    if e.placed is not None:
        ai = run.academic_infos[e.placed.offering_academic_info_id]
        if ai.offering_inactive:
            flags.add(FLAG_OFFERING_INACTIVE)
        if ai.major_inactive:
            flags.add(FLAG_MAJOR_INACTIVE)
    if tab == TAB_NEEDS_DECISION:
        ai = run.academic_infos[e.placed.offering_academic_info_id]
        if seat.seat_reasons and room.get(ai.group_id, 0) > 0:
            hints.add(HINT_ADMIT_OVER_MAJOR_QUOTA)
        if _later_open_choice(e, run):
            hints.add(HINT_CONSIDER_NEXT_CHOICE)
        if e.ethnic is not None and e.ethnic.state == ETHNIC_UNDETERMINED:
            hints.update((HINT_DEFER_SUPPLEMENT, HINT_ADMIT_WITHOUT_ETHNIC_BONUS))
    row_fields = dict(
        profile_id=e.facts.profile_id,
        profile_status=e.facts.status,
        tab=tab,
        reason_codes=tuple(sorted(reasons)),
        flags=tuple(sorted(flags)),
        decision_hints=tuple(sorted(hints)),
        document_gaps=e.document.document_gaps,
        considered=e.placed,
        scores=e.placed_scores,
        floor_score=e.placed_floor,
        rank_in_major=seat.rank_in_major if seat is not None else None,
        within_seats=seat.within_seats if seat is not None else None,
        ethnic_priority_state=e.ethnic.state if e.ethnic is not None else None,
        per_choice=e.per_choice,
        prior_year_findings=findings,
        seat_ties=dict(seat.ties) if seat is not None else {},
    )
    return ReviewRow(row_hash=compute_row_hash(e, row_fields, run), **row_fields)


# ═══════════════════════════════════════════ row_hash (F209; hợp đồng §7) ═══════════════════════════════════════════
def _json_value(value: Any) -> Any:
    """JSON thuần, CHUẨN theo giá trị: ``Decimal`` ⇒ chuỗi dạng rút gọn (``15.00`` và ``15`` cùng một chữ)."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value


def _doc_material(doc: Optional[DocumentRowFacts]) -> Any:
    if doc is None:
        return None
    return {"id": doc.document_id, "status": doc.status, "row_version": doc.row_version, "verified_format": doc.verified_format}


#: Trường SỐ lưu dạng CHUỖI trong ``CheckData`` — chuẩn hoá theo giá trị trước khi băm (đợt 1 sau Codex B3: ``kv_muc`` ``"0.5"`` và
#: ``"0.50"`` là CÙNG điểm khu vực ⇒ cùng băm).
_CHECK_NUMERIC_TEXT_FIELDS: Tuple[str, ...] = ("kv_muc",)


def _numeric_text(value: Any) -> Any:
    """Chuỗi số ⇒ ``Decimal`` (``_json_value`` viết lại dạng rút gọn); chuỗi KHÔNG phải số giữ nguyên chữ (khác băm với mọi số)."""
    if isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except (InvalidOperation, ValueError):
            return value
        if number.is_finite():
            return number
    return value


def _check_material(check: set_gate.CheckData) -> Dict[str, Any]:
    data = dataclasses.asdict(check)
    data.pop("stt", None)  # số thứ tự dòng — không phải dữ liệu
    for field in _CHECK_NUMERIC_TEXT_FIELDS:
        data[field] = _numeric_text(data.get(field))
    return data


def _fee_material(fee: Optional[FeeFacts]) -> Any:
    if fee is None:
        return None
    return {"id": fee.fee_id, "status": fee.status, "paid_amount": fee.paid_amount}


def _fee_sort_key(fee: FeeFacts) -> Tuple[Any, ...]:
    """Khoá sắp ổn định của một khoản phí trong vật liệu băm (khoản không có id xếp cuối)."""
    return (fee.fee_id is None, fee.fee_id or 0, str(fee.status), str(fee.paid_amount))


def row_hash_material(e: ProfileEvaluation, row_fields: Mapping[str, Any], run: RunFacts) -> Dict[str, Any]:
    """Dữ liệu CHUẨN HOÁ thực dùng của một dòng (F209; hợp đồng §7): trạng thái hồ sơ; ảnh chụp cấu hình giấy; giấy bắt buộc + hai
    giấy ưu tiên dân tộc (id / trạng thái / ``row_version`` / ``verified_format``); phí (E2 + chế độ, E3); dữ kiện E6 / E7 (khoá
    đếm, KV, luật cộng điểm); ưu tiên; từng NV (cổng, điểm môn, chỉ tiêu, nhóm, sàn); kết quả (tab, mã, NV được xếp, ``per_choice``,
    điểm, sàn, ``document_gaps``, ``prior_year_findings`` — phụ lục kỹ thuật đợt 1 §1; số chỗ của nhóm bằng điểm). KHÔNG có họ tên, nhãn
    ngành / loại hình, hạng, cờ, gợi ý, số em của nhóm bằng điểm — đổi chúng không đổi băm.

    Vì sao có số chỗ của nhóm bằng điểm: ba em bằng điểm, còn 2 chỗ, Ban thư ký cho trúng 2; chỗ giảm còn 1 thì cả ba vẫn mang đúng mã cũ,
    nên thiếu con số ấy thì không dòng nào đổi và không ai phải quyết lại. Ngành ngừng / mở lại đổi băm qua hai cờ của ``per_choice``."""
    p = e.facts
    docs_used = set(e.document.required_codes) | {BIRTH_CERTIFICATE_DOC_CODE, run.residence_proof_doc_code}
    choices = []
    for c in _ordered_choices(p.choices):
        ai = run.academic_infos.get(c.offering_academic_info_id) if c.offering_academic_info_id is not None else None
        choices.append(
            {
                "choice_id": c.choice_id,
                "display_order": c.display_order,
                "admission_path_id": c.admission_path_id,
                "offering_academic_info_id": c.offering_academic_info_id,
                "major_id": c.major_id,
                "gate": {"status": c.gate.status, "reason_codes": sorted(c.gate.reason_codes)},
                "check": _check_material(c.check),
                "subject_total": c.subject_total,
                "application_fee_free": c.application_fee_free,
                "academic_info": None
                if ai is None
                else {
                    "offering_id": ai.offering_id,
                    "annual_quota": ai.annual_quota,
                    "group_id": ai.group_id,
                    "is_deleted": ai.is_deleted,
                },
                "floor_score": run.floors.get(c.offering_academic_info_id) if c.offering_academic_info_id else None,
            }
        )
    considered = row_fields["considered"]
    scores = row_fields["scores"]
    return {
        "v": ROW_HASH_VERSION,
        "profile_id": p.profile_id,
        "profile_status": p.status,
        "doc_config": e.document.config_material,
        "documents": {code: _doc_material(p.path_documents.get(code)) for code in sorted(docs_used)},
        "fee_gate_mode": run.fee_gate_mode,
        "tuition_fee": _fee_material(p.tuition_fee),
        # Sắp theo ``fee_id`` (rồi trạng thái, số đã đóng) — băm KHÔNG phụ thuộc thứ tự đọc của lượt chạy.
        "application_fees": [_fee_material(f) for f in sorted(p.application_fees, key=_fee_sort_key)],
        "check": _check_material(p.check),
        "ethnic_inputs": {
            "kinh_or_blank": is_kinh_or_blank(p.ethnicity_name),
            "permanent_commune_code": p.permanent_commune_code,
            "commune_area_code": p.commune_area_code,
            "verified_object_codes": sorted(p.verified_object_codes),
        },
        "choices": choices,
        "result": {
            "tab": row_fields["tab"],
            "reason_codes": list(row_fields["reason_codes"]),
            "considered_choice_id": considered.choice_id if considered else None,
            "scores": scores.as_json() if scores else None,
            "review_total": scores.review_total if scores else None,
            "floor_score": row_fields["floor_score"],
            "ethnic_priority_state": row_fields["ethnic_priority_state"],
            "document_gaps": row_fields["document_gaps"],
            "seat_ties": {limit: tie.seats for limit, tie in row_fields["seat_ties"].items()},
            "per_choice": [o.as_json() for o in row_fields["per_choice"]],
            "prior_year_findings": [f.as_json() for f in row_fields["prior_year_findings"]],
        },
    }


def compute_row_hash(e: ProfileEvaluation, row_fields: Mapping[str, Any], run: RunFacts) -> str:
    """sha256 hex (64 ký tự — CHECK ``row_hash ~ '^[0-9a-f]{64}$'``) của JSON CHUẨN (khoá sắp, không khoảng trắng) của
    :func:`row_hash_material`."""
    material = _json_value(row_hash_material(e, row_fields, run))
    payload = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ═══════════════════════════════════════════ quota_view + summary ═══════════════════════════════════════════
def quota_state(ai: AcademicInfoFacts, has_floor: bool) -> str:
    """Trạng thái học vụ ở ``quota_view`` — cùng thứ tự với §6.5 (xoá → trống → 0 → nhóm → sàn)."""
    if ai.is_deleted:
        return QUOTA_STATE_DELETED
    if ai.annual_quota is None:
        return QUOTA_STATE_NOT_CONFIGURED
    if ai.annual_quota == 0:
        return QUOTA_STATE_CLOSED
    if ai.group_id is None:
        return QUOTA_STATE_GROUP_MISSING
    if not has_floor:
        return QUOTA_STATE_FLOOR_MISSING
    return QUOTA_STATE_OK


def floor_applicable(ai: AcademicInfoFacts) -> bool:
    """Điểm sàn CÓ tác dụng ở học vụ ⇔ :func:`quota_state` đi tới bước sàn (xoá, trống, 0, nhóm đều qua) — tức học vụ ở
    ``ok`` / ``floor_missing``. Suy THẲNG từ :func:`quota_state` (gọi với ``has_floor=True``) ⇒ đổi thứ tự / thêm bước ở đó là đổi
    luôn cờ này; không viết lại điều kiện (CLAUDE.md §7). Cờ ``floor_applicable`` của E10 (phụ lục HĐ4 E10) — giao diện xếp nhóm
    "Cần nhập sàn" theo cờ này, không tự suy luật."""
    return quota_state(ai, True) == QUOTA_STATE_OK


def quota_view_academic_info_ids(academic_infos: Mapping[int, AcademicInfoFacts], academic_year: int) -> List[int]:
    """Id học vụ của ``quota_view``: ĐÚNG năm lần xét (kể cả đã xoá mềm — ``quota_state`` = ``deleted``), sắp tăng. Bộ nạp đọc thêm
    học vụ NĂM KHÁC mà nguyện vọng trỏ tới — chúng KHÔNG vào ``quota_view``. MỘT nguồn tập học vụ cho :func:`build_quota_view` và E10
    (``admission_review_floor_candidate_service``)."""
    return [i for i in sorted(academic_infos) if academic_infos[i].academic_year == academic_year]


def build_quota_view(rows: Sequence[ReviewRow], run: RunFacts) -> Dict[str, Any]:
    """Bảng chỉ tiêu THAM KHẢO của run (hợp đồng §3.3 ``QuotaView``) — JSON thuần. Chỉ học vụ của ĐÚNG năm lần xét
    (:func:`quota_view_academic_info_ids`). ``floor_score`` là GIÁ TRỊ lúc chạy (P4). Nhóm: ``remaining_after_auto`` có thể âm,
    ``would_exceed`` chỉ là cảnh báo (QĐB:25)."""
    placed: Dict[int, Counter] = {}
    for r in rows:
        if r.considered is not None:
            placed.setdefault(r.considered.offering_academic_info_id, Counter())[r.tab] += 1
    groups_by_id = {g.group_id: g for g in run.groups}
    majors = []
    for ai_id in quota_view_academic_info_ids(run.academic_infos, run.academic_year):
        ai = run.academic_infos[ai_id]
        counts = placed.get(ai_id, Counter())
        floor = run.floors.get(ai_id)
        group = groups_by_id.get(ai.group_id) if ai.group_id is not None else None
        majors.append(
            {
                "offering_academic_info_id": ai_id,
                "offering_id": ai.offering_id,
                "major_code": ai.major_code,
                "major_name": ai.major_name,
                "offering_type": ai.offering_type,
                "group_id": ai.group_id,
                "group_code": group.code if group is not None else None,
                "annual_admission_quota": ai.annual_quota,
                "floor_score": format_score(floor),
                "used_publish": ai.used_publish,
                "used_approved": ai.used_approved,
                "used": ai.used,
                "remaining": None if ai.annual_quota is None else max(int(ai.annual_quota) - int(ai.used), 0),
                "state": quota_state(ai, floor is not None),
                "candidates": counts[TAB_AUTO] + counts[TAB_NEEDS_DECISION],
                "auto": counts[TAB_AUTO],
                "needs_decision": counts[TAB_NEEDS_DECISION],
                "offering_inactive": ai.offering_inactive,
                "major_inactive": ai.major_inactive,
            }
        )
    room = group_room_after_auto((r.considered.offering_academic_info_id for r in rows if r.tab == TAB_AUTO), run)
    groups = []
    for g in sorted(run.groups, key=lambda x: x.group_id):
        remaining = room[g.group_id]
        groups.append(
            {
                "group_id": g.group_id,
                "code": g.code,
                "name": g.name,
                "ceiling": g.ceiling,
                "used_publish": g.used_publish,
                "used_approved": g.used_approved,
                "used": g.used,
                "auto_in_run": int(g.ceiling) - int(g.used) - remaining,
                "remaining_after_auto": remaining,
                "would_exceed": remaining < 0,
            }
        )
    return {"majors": majors, "groups": groups}


def run_warnings(rows: Sequence[ReviewRow], run: RunFacts) -> Tuple[str, ...]:
    """``summary.warnings`` (§9.4): bảng chỉ tiêu chưa khoá; nhóm sẽ vượt trần sau phần ``auto``; có học vụ (chưa xoá, đúng năm)
    chỉ tiêu 0 (``quota_closed_present`` — nhắc cổng vận hành N4, §7.4)."""
    out: Set[str] = set()
    if run.quota_table_status != "locked":
        out.add(WARNING_QUOTA_TABLE_NOT_LOCKED)
    room = group_room_after_auto((r.considered.offering_academic_info_id for r in rows if r.tab == TAB_AUTO), run)
    if any(v < 0 for v in room.values()):
        out.add(WARNING_GROUP_CEILING_WOULD_EXCEED)
    if any(
        ai.academic_year == run.academic_year and not ai.is_deleted and ai.annual_quota == 0
        for ai in run.academic_infos.values()
    ):
        out.add(WARNING_QUOTA_CLOSED_PRESENT)
    return tuple(sorted(out))


def build_summary(rows: Sequence[ReviewRow], run: RunFacts) -> Dict[str, Any]:
    """``RunSummary`` (hợp đồng §3.3) — JSON thuần, chỉ số đếm + mã (không dữ liệu cá nhân)."""
    tab_counts = {t: 0 for t in REVIEW_TABS}
    reasons: Counter = Counter()
    flags: Counter = Counter()
    for r in rows:
        tab_counts[r.tab] += 1
        reasons.update(r.reason_codes)
        flags.update(r.flags)
    return {
        "rows_total": len(rows),
        "pool_total": sum(1 for r in rows if r.profile_status in pool_statuses(run.scope_kind)),
        "tab_counts": tab_counts,
        "reason_counts": dict(sorted(reasons.items())),
        "flag_counts": dict(sorted(flags.items())),
        "warnings": list(run_warnings(rows, run)),
    }


def floors_snapshot(floors: Mapping[int, Decimal]) -> List[Dict[str, Any]]:
    """``inputs.floors`` của run — ẢNH CHỤP GIÁ TRỊ (P4), sắp theo học vụ."""
    return [
        {"offering_academic_info_id": int(ai_id), "floor_score": format_score(Decimal(v))}
        for ai_id, v in sorted(floors.items())
    ]


def session_caps_snapshot(caps: Mapping[int, int]) -> List[Dict[str, Any]]:
    """``inputs.session_caps`` của lượt theo danh sách: số tối đa theo học vụ, sắp theo id. Trigger của lần xét dựng lại CHÍNH mảng này từ
    bảng số rồi so nguyên giá trị lúc khoá (``admission_review_lock_ddl.py``) ⇒ đổi tên khoá, kiểu hay thứ tự ở đây là không khoá được."""
    return [{"offering_academic_info_id": int(ai_id), "max_admissions": int(n)} for ai_id, n in sorted(caps.items())]


def session_caps_unmatched_snapshot(caps: Iterable[Tuple[str, int]]) -> List[Dict[str, Any]]:
    """``inputs.session_caps_unmatched``: số của ngành trên giấy không còn học vụ, sắp theo mã ký tự của tên (``COLLATE "C"`` ở trigger)."""
    return [{"major_label": label, "max_admissions": int(n)} for label, n in sorted(caps)]


# ═══════════════════════════════════════════ đầu vào của lượt theo danh sách (S1) ═══════════════════════════════════════════
def member_set_sha256(profile_ids: Iterable[int]) -> str:
    """Dấu của TẬP em trong danh sách: sha256 của các id hồ sơ đã bỏ trùng và sắp tăng, nối bằng dấu phẩy. Không phụ thuộc thứ tự
    dán, không phụ thuộc id dòng danh sách (bỏ rồi đưa lại đúng em ấy ⇒ cùng dấu)."""
    return hashlib.sha256(",".join(str(i) for i in sorted({int(i) for i in profile_ids})).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SessionInputs:
    """Đầu vào HIỆN TẠI của một lần xét mà người dùng sửa được (danh sách + điểm sàn + số tối đa + bảng chỉ tiêu năm) — để so với đầu vào
    đã chụp của một lượt. ``floors`` cùng dạng ``inputs.floors`` (:func:`floors_snapshot`), ``None`` = sàn đã giải phóng khi huỷ lần xét,
    không còn gì để so; ``session_caps`` cùng dạng ``inputs.session_caps`` (:func:`session_caps_snapshot`); ``quota_table`` cùng dạng
    ``inputs.quota_table`` (``{status, version, quota_fingerprint}``), ``None`` = nơi gọi không đọc (lần xét chưa có lượt nào để so). Lần
    xét toàn năm: chỉ ``scope_kind`` có nghĩa."""

    scope_kind: str
    member_ids: Tuple[int, ...] = ()
    floors: Optional[Tuple[Mapping[str, Any], ...]] = ()
    quota_table: Optional[Mapping[str, Any]] = None
    session_caps: Tuple[Mapping[str, Any], ...] = ()


def quota_table_changed(run_inputs: Mapping[str, Any], quota_table: Optional[Mapping[str, Any]]) -> bool:
    """Bảng chỉ tiêu HIỆN TẠI có khác bảng mà lượt đã dùng không — MỘT phép so cho cờ ``config_changed_since_run`` (mọi phạm vi) và
    :func:`input_outdated` (theo danh sách). So cả ``version`` vì trần nhóm và thành viên nhóm không nằm trong dấu chỉ tiêu. Thiếu một
    trong hai vế ⇒ coi là đã đổi (fail-closed)."""
    if quota_table is None:
        return True
    captured = run_inputs.get("quota_table") or {}
    return any(captured.get(k) != quota_table[k] for k in ("status", "version", "quota_fingerprint"))


def input_outdated(run_inputs: Mapping[str, Any], current: SessionInputs) -> bool:
    """Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu HIỆN TẠI có khác thứ mà lượt chạy đã dùng không — MỘT vị từ cho cờ
    ``input_outdated`` của lượt, cổng tải bảng kiểm, cổng ghi lựa chọn (409 ``RUN_INPUT_OUTDATED``) và lý do cũ của từng lựa chọn. Lần xét
    toàn năm: luôn ``False`` (giữ nguyên như trước).

    Danh sách, điểm sàn và số tối đa so NỘI DUNG (dấu tập em, mức sàn, số theo học vụ), không so số ``version`` của lần xét: mỗi lần thêm /
    bỏ em đều tăng ``version``, nên so số thì "thêm một em rồi bỏ chính em ấy" cũng thành cũ dù máy xét nhận đúng đầu vào ấy (hợp đồng bổ
    sung 1 §2). Mọi thay đổi có thật của ba thứ ấy đều đổi nội dung ⇒ không lọt ca nào mà phép so số bắt được. Số của ngành trên giấy không
    còn học vụ KHÔNG so: nó không xếp hạng ai, sửa nó mà bắt Ban thư ký chọn lại là thừa. Bảng chỉ tiêu so bằng :func:`quota_table_changed`
    (bổ sung 3 §1: giảm chỉ tiêu làm đổi ai còn chỗ dù danh sách và giấy tờ y nguyên). Lượt thiếu khoá (dữ liệu dựng tay, hoặc lượt chạy
    trước khi có số tối đa) ⇒ coi là cũ. Lần xét đã huỷ (``floors`` là ``None``) ⇒ LUÔN cũ: nếu so với bảng sàn đã bị xoá trống thì lượt
    chạy lúc chưa có sàn, vốn đã cũ trước khi huỷ, lại thành còn đúng."""
    if current.scope_kind == REVIEW_SCOPE_YEAR:
        return False
    if current.scope_kind != REVIEW_SCOPE_LIST:
        raise ReviewInputError("Phạm vi lần xét lạ: %r" % (current.scope_kind,))
    return (
        run_inputs.get("member_set_sha256") != member_set_sha256(current.member_ids)
        or current.floors is None
        or run_inputs.get("floors") != [dict(f) for f in current.floors]
        or run_inputs.get("session_caps") != [dict(c) for c in current.session_caps]
        or quota_table_changed(run_inputs, current.quota_table)
    )
