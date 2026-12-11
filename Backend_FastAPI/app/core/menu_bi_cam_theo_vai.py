"""Bảng "mục menu BỊ CẤM theo vai" — bản MÁY CHỦ (menu một nguồn L3a, kế hoạch L3 bản 4 / 5 mục C10). VIẾT TAY (R126, owner
03-12-2026), KHÔNG dẫn xuất từ bản kê hay từ mã giao diện.

Vai trò của bảng (kế hoạch bản 5 G3 điểm 10): "mục nào TUYỆT ĐỐI không được hiện cho vai nào, vì sao" — lớp NGHĨA đứng cạnh bản
chụp ``app/core/menu_chup_tung_vai.py`` ("menu đúng của từng vai là gì"). Ca khoá:
  * K-L3a-6c — với mọi vai, bản chụp ∩ bảng cấm = ∅ (neo: đủ 17 ô); mọi ``href`` của bảng có trong bản kê.
  * K-NK-4 — ô "Nhật ký thao tác" của Quản lý có mặt (neo đếm không đủ: đổi một mục khác vào vẫn 17 ô).
L3b (kế hoạch bản 2 §7.3): giao diện hết luật vai ⇒ bản TS ``frontend/src/test/muc-bi-cam-theo-vai.ts`` và ca 6d (khoá hai bảng
bằng nhau) đã XOÁ cùng PR. Bảng này là bản DUY NHẤT. Test giao diện dùng bản chụp TS ``frontend/src/test/menu-chup-may-chu.ts``,
khoá BẰNG bản chụp Python ở ca K-L3b-6e (``tests/unit/test_menu_dong_bo_quyen_catalog.py``).

Nguồn (trước L3b chép nguyên bản TS): phiếu đọc bảng phân quyền production 03-12-2026 (tầng Casbin) — biên bản
``ra-soat-no/phieu-do-quyen/KET-QUA-PHIEU-DOC-QUYEN-MENU-2026-12-03.md``. Vai KHÔNG có trong bảng: admin, officer.

Đặt dưới ``app/`` (không ``tests/``): ảnh backend loại ``tests/`` (``.dockerignore``) — giữ cạnh bản chụp để cả hai đi theo ảnh.
Cấp / thu quyền thật: đổi bảng này (và bản chụp nếu menu đổi theo) — 6c bắt bản chụp chứa mục bị cấm.
"""

from typing import Dict, Tuple

#: vai → các mục bị cấm, mỗi mục ``(nhãn hiển thị, href)`` (thứ tự giữ như bản TS cũ trước L3b).
MENU_FORBIDDEN_BY_ROLE: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # Quản lý — 8 mục: 7 do Casbin (máy chủ KHÔNG có allow nào, kể cả kế thừa, cho GET đường API chính) + 1 do cổng vai cứng
    # ``require_admin`` (gói "Nhật ký thao tác chỉ Quản trị viên", owner Q-NK-1 = A, 10-12-2026).
    "manager": (
        ("Giai đoạn lead", "/admin/pipeline"),
        ("Vai trò và quyền", "/admin/policies"),
        ("Đơn vị và ngành đào tạo", "/admin/organization"),
        ("Học phí và ưu đãi", "/admin/tuition-discount"),
        ("Quy tắc thông báo", "/admin/notification-rules"),
        ("Mẫu thông báo", "/admin/notification-templates"),
        ("Luật phân bổ lead", "/admin/distribution"),
        ("Kế hoạch trả góp", "/admin/installment-plans"),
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
