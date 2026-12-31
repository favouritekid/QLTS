# -*- coding: utf-8 -*-
"""Giao diện = máy chủ: các danh sách mã đóng của lần xét mà giao diện chép lại (``frontend/src/lib/zod/review-*.ts``), và hai tập mã lỗi mà
giao diện coi là "câu của máy chủ viết cho người dùng" (``frontend/src/lib/review-sessions/messages.ts``).

Giao diện đọc loại lựa chọn và câu hỏi bằng danh sách đóng: máy chủ thêm một mã mà giao diện quên thì cả khung chi tiết của em báo lỗi. Mã lỗi
mà giao diện không nhận ra thì người bấm chỉ thấy "Có lỗi (mã: …)", mất câu nói rõ phải làm gì. Câu dặn của máy chủ gọi tên nút thì nút ấy phải
có trên màn. Ngoài trang lần xét: mã "em đang giữ chỗ" ở trang hồ sơ, và lý do một dòng không ghi nhận được vào Quyết định. Đọc chữ trong tệp,
không cần CSDL."""
import ast
import re
from pathlib import Path
from typing import get_args

import pytest

from app.models import admission_review as mo_hinh
from app.models import admission_review_selection as mo_hinh_chon
from app.models.admission_review_session_cap import CAP_LABEL_MAX
from app.schemas import admission_review_decision as khuon_quyet
from app.schemas import admission_review_outcome as khuon_tong
from app.schemas import admission_review_selection as khuon_chon
from app.schemas.admission_review import SeatTieOut
from app.services import admission_review_errors as loi
from app.services import admission_review_outcome as luat
from app.services import admission_review_outcome_text as chu
from app.services import admission_review_reason_catalog as bang_ly_do
from app.services import admission_review_selection_service as dich_vu
from app.services import council_set_gate_service as cong
from app.utils.exceptions import ProfileHeldByReviewSession

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]  # Backend_FastAPI/
SRC = GOC.parent / "frontend" / "src"
CHON, QUYET, TONG = ("lib/zod/review-%s.ts" % t for t in ("selections", "decision", "outcome"))
CAU = "lib/review-sessions/messages.ts"


def _doc(tep):
    """Mã của tệp, đã bỏ chú thích: mã nêu trong chú thích không tính là đã khai."""
    chu = (SRC / tep).read_text(encoding="utf-8")
    return re.sub(r"(?m)(^|[^:])//.*$", r"\1", re.sub(r"/\*.*?\*/", "", chu, flags=re.S))


def _danh_sach(tep, ten):
    """``export const <ten> … = [...]`` (mở ra cả ``...TÊN_KHÁC`` cùng tệp), giữ thứ tự."""
    khoi = re.search(r"export const %s\b[^=]*=\s*\[(.*?)\]" % ten, _doc(tep), re.S)
    assert khoi is not None, "không thấy %s trong %s" % (ten, tep)
    ra = []
    for chuoi, trai in re.findall(r'"([^"]+)"|\.\.\.(\w+)', khoi.group(1)):
        ra += [chuoi] if chuoi else _danh_sach(tep, trai)
    return ra


def _so(tep, ten):
    khoi = re.search(r"export const %s\s*=\s*(\d+)" % ten, _doc(tep))
    assert khoi is not None, "không thấy %s trong %s" % (ten, tep)
    return int(khoi.group(1))


# ═══════════════════════════════════════════ danh sách mã đóng ════════════════════════════════
def test_ma_cua_lua_chon_va_cau_hoi_nhu_may_chu():
    assert _danh_sach(CHON, "SELECTION_QUESTIONS") == list(get_args(khuon_chon.SelectionQuestion))
    assert _danh_sach(CHON, "SECRETARY_QUESTIONS") == list(get_args(khuon_chon.SecretaryQuestion))
    assert _danh_sach(CHON, "SELECTION_KINDS") == list(get_args(khuon_chon.SelectionKind))
    assert _danh_sach(CHON, "ADJUSTMENT_KINDS") == list(get_args(khuon_chon.AdjustmentKind))
    assert _danh_sach(CHON, "SELECTION_KINDS_READ") == list(get_args(khuon_chon.SelectionKindRead))
    assert _danh_sach(CHON, "STALE_REASONS") == list(get_args(khuon_chon.StaleReason))


def test_loai_phai_ghi_ly_do_nhu_may_chu():
    assert set(_danh_sach(CHON, "SELECTION_KINDS_REASON_REQUIRED")) == set(mo_hinh_chon.SELECTION_KINDS_REASON_REQUIRED) - set(
        get_args(khuon_chon.AdjustmentKind)
    )


def test_ma_cua_ket_qua_cuoi_nhu_may_chu():
    assert set(_danh_sach(QUYET, "SEAT_LIMITS")) == set(get_args(SeatTieOut.model_fields["limit"].annotation))
    assert _danh_sach(QUYET, "OUTCOMES") == list(get_args(khuon_quyet.Outcome)) == list(mo_hinh.REVIEW_OUTCOMES)
    assert _danh_sach(QUYET, "DECISION_SOURCES") == list(get_args(khuon_quyet.DecisionSource)) == list(mo_hinh.DECISION_SOURCES)


def test_gioi_han_o_nhap_nhu_may_chu():
    assert _so(CHON, "NOTE_MAX_LENGTH") == khuon_chon.NOTE_MAX_LENGTH
    assert _so(TONG, "CAPS_MAX_ITEMS") == khuon_tong.CAPS_MAX_ITEMS
    assert _so(TONG, "CAP_MAX") == khuon_tong.CAP_MAX
    assert _so(TONG, "CAP_LABEL_MAX_LENGTH") == CAP_LABEL_MAX


# ═══════════════════════════════════════════ mã lỗi có câu cho người dùng ═════════════════════
#: Lớp lỗi của lần xét ⇒ mã HTTP. Mỗi mã HTTP giao diện nhận theo một cách.
LOP_LOI = {
    "ReviewValidationError": 400,
    "SelectionValidationError": 400,
    "ReviewNotFound": 404,
    "SelectionNotFound": 404,
    "ReviewConflict": 409,
    "SelectionConflict": 409,
    "ReviewConfigUnavailable": 503,
}


def _gia_tri(nut, khong_gian):
    """Mã lý do truyền vào lớp lỗi: tên hằng, ``mô_đun.TÊN``, hoặc ``None`` khi là biểu thức lúc chạy."""
    if isinstance(nut, ast.Name):
        return getattr(khong_gian, nut.id, None)
    if isinstance(nut, ast.Attribute) and isinstance(nut.value, ast.Name):
        return getattr(getattr(khong_gian, nut.value.id, None), nut.attr, None)
    return None


def _ma_theo_http():
    """{mã HTTP: tập mã lý do} đọc từ MỌI chỗ dựng lỗi ở hai mô-đun; chỗ nào lấy mã lúc chạy thì trả riêng số chỗ."""
    ra, luc_chay = {}, 0
    for mo_dun in (loi, dich_vu):
        for nut in ast.walk(ast.parse(Path(mo_dun.__file__).read_text(encoding="utf-8"))):
            if not isinstance(nut, ast.Call):
                continue
            ten = nut.func.attr if isinstance(nut.func, ast.Attribute) else getattr(nut.func, "id", None)
            if ten not in LOP_LOI:
                continue
            ma = _gia_tri(nut.args[0], mo_dun) if nut.args else dich_vu.ROW_NOT_FOUND
            if ma is None:
                luc_chay += 1
            else:
                ra.setdefault(LOP_LOI[ten], set()).add(ma)
    ra[400] |= {getattr(luat, t) for t in dir(luat) if t.startswith("REFUSE_")}
    return ra, luc_chay


def _tap(ten):
    khoi = re.search(r"%s\b[^=]*=\s*new Set\(\[(.*?)\]\)" % ten, _doc(CAU), re.S)
    assert khoi is not None, ten
    return set(re.findall(r'"(\w+)"', khoi.group(1)))


def test_phep_do_thay_du_ma_may_chu():
    # Mã lấy lúc chạy chỉ được là bốn mã từ chối theo luật (đã cộng ở trên); thêm chỗ khác thì phải xem lại cách đếm.
    ma, luc_chay = _ma_theo_http()
    assert luc_chay == 2, "chỗ dựng lỗi lấy mã lúc chạy: %d" % luc_chay
    chua_thay = (set(loi.MESSAGES) | set(dich_vu.MESSAGES)) - set().union(*ma.values())
    assert not chua_thay, "mã có câu mà phép đo không thấy chỗ dựng: %s" % sorted(chua_thay)


def test_giao_dien_nhan_moi_ma_400():
    thieu = _ma_theo_http()[0][400] - _tap("REVIEW_KNOWN_REASON_CODES")
    assert not thieu, "người bấm chỉ thấy 'Có lỗi (mã: VALIDATION_ERROR)': %s" % sorted(thieu)


def test_giao_dien_nhan_moi_ma_409():
    biet = _tap("REVIEW_KNOWN_ERROR_CODES")
    thieu = {m.upper() for m in _ma_theo_http()[0][409]} - biet
    assert not {m for m in thieu if not m.startswith("REVIEW_")}, "người bấm chỉ thấy 'Có lỗi (mã: …)': %s" % sorted(thieu)


def test_giao_dien_co_cau_rieng_cho_moi_ma_404():
    khoi = re.search(r"NOT_FOUND_MESSAGE_BY_REASON\b[^=]*=\s*\{(.*?)\}", _doc(CAU), re.S)
    assert khoi is not None
    co_cau = set(re.findall(r"^\s*(\w+):", khoi.group(1), re.M))
    # Không thấy lần xét ⇒ câu chung về lần xét, cũng là câu khi cổng quyền trả 404.
    assert co_cau == _ma_theo_http()[0][404] - {loi.REVIEW_SESSION_NOT_FOUND}


def test_moi_ma_503_cua_lan_xet_mot_ma_may():
    assert loi.ERROR_CODE_REVIEW_CONFIG_UNAVAILABLE.startswith("REVIEW_") and len(_ma_theo_http()[0][503]) == 2


# ═══════════════════════════════════════════ tên nút trong câu của máy chủ ════════════════════
LAN_XET, HO_SO = "app/(dashboard)/review-sessions/_components/", "app/(dashboard)/admissions/[id]/_components/"
CHU_THE = "lib/review-sessions/outcome-messages.ts"
#: Tên trong ngoặc kép ở câu của máy chủ ⇒ chỗ giao diện viết tên ấy.
TEN_TREN_MAN = {
    "Kiểm lại": (LAN_XET + "ReviewSessionDetailClient.tsx", r'latest_run !== null \? "Kiểm lại"'),
    "Yêu cầu sửa": (HO_SO + "tabs/finalize/DecisionActionsPanel.tsx", r"\n\s*Yêu cầu sửa\s*</Button>"),
    "Cho phép đổi ngành": ("components/admissions/AuditReasonDialog/AuditReasonDialog.tsx", r">Cho phép đổi ngành</span>"),
    "Số em theo Quyết định": (CHU_THE, r'hasOldDecision \? "Số em theo Quyết định"'),
    "Đưa nhầm": (CHU_THE, r'MISTAKE_LABEL = "Đưa nhầm"'),
    "Còn phải xử lý": (CHU_THE, r'BLOCKERS_TITLE = "Còn phải xử lý"'),
}


def _ten_duoc_goi():
    """Mọi tên trong ngoặc kép ở câu của bảng lý do và hai mô-đun kết quả xét, trừ chú thích và nhãn nút trả lời (máy chủ gửi chính nhãn ấy lên màn)."""
    ra = set()
    for mo_dun in (bang_ly_do, luat, chu):
        cay = ast.parse(Path(mo_dun.__file__).read_text(encoding="utf-8"))
        chu_thich = {id(n.value) for n in ast.walk(cay) if isinstance(n, ast.Expr)}
        for nut in ast.walk(cay):
            if isinstance(nut, ast.Constant) and isinstance(nut.value, str) and id(nut) not in chu_thich:
                ra |= set(re.findall(r'"([^"]+)"', nut.value))
    return ra - set(chu.OPTION_LABELS.values())


def test_cau_cua_may_chu_chi_goi_ten_nut_dang_co_tren_man():
    """Dặn bấm một nút không có trên màn thì người đọc không biết bấm vào đâu."""
    assert _ten_duoc_goi() == set(TEN_TREN_MAN)
    assert [ten for ten, (tep, mau) in TEN_TREN_MAN.items() if re.search(mau, _doc(tep)) is None] == []


# ═══════════════════════════════════════════ ngoài trang lần xét ══════════════════════════════
def test_trang_ho_so_hien_cau_cua_may_chu_khi_em_dang_giu_cho():
    ma = re.search(r'PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE\s*=\s*"(\w+)"', _doc("lib/api/error-codes.ts"))
    assert ma is not None and ma.group(1) == ProfileHeldByReviewSession.error_code
    khoi = re.search(r"USER_FACING_CONFLICT_CODES\b[^=]*=\s*new Set<string>\(\[(.*?)\]\)", _doc("lib/error-handler.ts"), re.S)
    assert khoi is not None and "PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE" in khoi.group(1)


def test_moi_ly_do_chan_dong_cua_quyet_dinh_co_chu():
    khoi = re.search(
        r"BLOCKED_ROW_REASON_LABELS\b[^=]*=\s*\{(.*?)\}",
        _doc("app/(dashboard)/admin/council-documents/_components/display.ts"),
        re.S,
    )
    assert khoi is not None
    dat_thang = set(re.findall(r'"ly_do": "(\w+)"', (GOC / "app/services/council_decision_service.py").read_text(encoding="utf-8")))
    assert dat_thang, "phép đo không thấy mã nào đặt thẳng trong service"
    assert set(re.findall(r"^\s*(\w+):", khoi.group(1), re.M)) == set(cong.DECISION_STATE_CODES) | dat_thang
