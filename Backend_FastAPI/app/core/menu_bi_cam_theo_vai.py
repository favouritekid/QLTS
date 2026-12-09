"""Bảng "mục menu BỊ CẤM theo vai" — bản MÁY CHỦ (menu một nguồn L3a, kế hoạch L3 bản 4 / 5 mục C10). VIẾT TAY (R126, owner
03-12-2026), KHÔNG dẫn xuất từ bản kê hay từ mã giao diện.

Vai trò của bảng (kế hoạch bản 5 G3 điểm 10): "mục nào TUYỆT ĐỐI không được hiện cho vai nào, vì sao" — lớp NGHĨA đứng cạnh bản
chụp ``app/core/menu_chup_tung_vai.py`` ("menu đúng của từng vai là gì"). Hai ca khoá:
  * K-L3a-6c — với mọi vai, bản chụp ∩ bảng cấm = ∅; mọi ``href`` của bảng có trong bản kê;
  * K-L3a-6d — bảng này BẰNG ĐÚNG bảng TS ``frontend/src/test/muc-bi-cam-theo-vai.ts`` (từng ô, cùng thứ tự) chừng nào bản
    TS còn; thiếu tệp TS ⇒ ĐỎ. PR L3b xoá bản TS thì gỡ ca 6d trong CÙNG PR.

Nguồn (chép nguyên bản TS): phiếu đọc bảng phân quyền production 03-12-2026 (tầng Casbin) — biên bản
``ra-soat-no/phieu-do-quyen/KET-QUA-PHIEU-DOC-QUYEN-MENU-2026-12-03.md``. Vai KHÔNG có trong bảng: admin, officer.

Đặt dưới ``app/`` (không ``tests/``): ảnh backend loại ``tests/`` (``.dockerignore``) — giữ cạnh bản chụp để cả hai đi theo ảnh.
Cấp / thu quyền thật: đổi bảng này CÙNG LÚC với bản TS (hai nơi, không nơi nào sinh ra nơi kia — cố ý).
"""

from typing import Dict, Tuple

#: vai → các mục bị cấm, mỗi mục ``(nhãn hiển thị, href)`` — ĐÚNG thứ tự của bản TS.
MENU_FORBIDDEN_BY_ROLE: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # Quản lý — 7 mục: máy chủ KHÔNG có allow nào (kể cả kế thừa) cho GET đường API chính.
    "manager": (
        ("Giai đoạn lead", "/admin/pipeline"),
        ("Vai trò và quyền", "/admin/policies"),
        ("Đơn vị và ngành đào tạo", "/admin/organization"),
        ("Học phí và ưu đãi", "/admin/tuition-discount"),
        ("Quy tắc thông báo", "/admin/notification-rules"),
        ("Mẫu thông báo", "/admin/notification-templates"),
        ("Luật phân bổ lead", "/admin/distribution"),
    ),
    # Cộng tác viên — 4 mục: chỉ có ``/api/ctv/*`` + ``/api/profile``.
    "collaborator": (
        ("Danh sách lead", "/leads"),
        ("Bảng tiến trình lead", "/leads/pipeline"),
        ("Hồ sơ tuyển sinh", "/admissions"),
        ("Thông báo của tôi", "/notifications"),
    ),
    # Vai "user" — 3 mục; "Thông báo của tôi" máy chủ CHO ⇒ không nằm trong bảng.
    "user": (
        ("Danh sách lead", "/leads"),
        ("Bảng tiến trình lead", "/leads/pipeline"),
        ("Hồ sơ tuyển sinh", "/admissions"),
    ),
    # Kế toán — 2 mục: deny tường minh trong mẫu quyền ``ACCOUNTANT_TEMPLATE``.
    "accountant": (
        ("Danh sách lead", "/leads"),
        ("Hồ sơ tuyển sinh", "/admissions"),
    ),
}
