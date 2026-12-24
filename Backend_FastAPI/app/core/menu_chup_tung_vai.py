"""BẢN CHỤP menu máy chủ của TỪNG VAI — menu một nguồn L3a (kế hoạch L3 bản 3 QĐ 7; bản 4 mục C10; bản 5 G3 điểm 10).

"Menu ĐÚNG của từng vai là gì": với MỘT người chuẩn của vai (điều kiện ở dưới), ``GET /api/me/navigation`` phải trả ĐÚNG tập
``href`` của dòng vai ấy — thừa lẫn thiếu đều là lệch. Hai nơi dùng:
  * CI (ca K-L3a-6a / 6b, ``tests/api/test_menu_dong_bo_quyen_api.py``): khớp ĐÚNG, đỏ in ``THUA=`` / ``THIEU=``;
  * cảnh báo sau deploy (``app/scripts/canh_bao_menu_tung_vai.py``, ``scripts/deploy.sh``): so MỘT CHIỀU — chỉ mục THỪA.

LUẬT (Codex NỢ 1, kế hoạch bản 4 B4-9): thêm / bớt một mục trong bản chụp của một vai là QUYẾT ĐỊNH CỦA OWNER — PR phải nêu
dòng đổi, gói Codex phải hiện phần đổi bản chụp. VIẾT TAY, không dẫn xuất từ mã đang kiểm (R126 — tránh "test so mã với chính
nó").

NỘI DUNG BAN ĐẦU (Codex NỢ 3): số đo nghiệm thu L2 trên production 07-12-2026 (``ra-bao-mat/goi-d/nghiem-thu/
NGHIEM-THU-PHIEN-*-L2-2026-12-07.md`` + bảng B5 của kế hoạch bản 5) TRỪ bốn thay đổi của L3a:
  * "CTV của tôi" (``/dashboard/officer/collaborators``) — bỏ khỏi Admin, Quản lý, Kế toán (chỉ Cán bộ);
  * "Đơn vị và ngành đào tạo" (``/admin/organization``) — bỏ khỏi Quản lý, Cán bộ, Kế toán (chỉ Admin);
  * "Tham số hệ thống" (``/admin/system-config``) — bỏ khỏi mọi vai trừ Admin;
  * "Văn bản Hội đồng" — hành vi không đổi.
Số mục: Admin 52→51 · Quản lý 25→22 · Cán bộ 10→8 · Kế toán 13→10 · CTV 2→1 · user 2→1.
Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-1 = A, Q-NK-2 duyệt 10-12-2026): ba route ``/api/admin/audit-logs*`` về
``require_admin`` ⇒ bỏ "Nhật ký thao tác" (``/admin/audit-logs``) khỏi HAI dòng Quản lý: Quản lý 22→21 · Quản lý chưa gán đơn vị
20→19 (Quản lý là Thư ký 23→22). Admin giữ 51; vai khác không đổi. Mục cũng vào bảng cấm của Quản lý (``menu_bi_cam_theo_vai``).
Mức tin của từng dòng (ghi đủ ở bàn giao L3a): CTV, user, Cán bộ — danh sách ``href`` đo ĐỦ ở nghiệm thu (``hrefs`` / nhãn
thanh bên + mục ẩn đã biết). Kế toán, Quản lý — đo SỐ mục + mục ẩn + nhãn thanh bên; nhãn đổi ra ``href`` theo ``navigation.ts``.
Admin — đo SỐ (52) + mục ẩn; danh sách = bản kê trừ mục Admin không thấy theo thiết kế. "Quản lý chưa gán đơn vị" — KHÔNG có
số đo production (không tài khoản nào ở trạng thái ấy được đo) ⇒ [SUY từ mã, CHỜ OWNER XÁC NHẬN].

NGƯỜI CHUẨN của mỗi vai (ca 6a khẳng định tiền đề ở MỨC DỮ LIỆU trước khi so — kế hoạch bản 6 T5): đang hoạt động; Quản lý /
Cán bộ / Kế toán có gán đơn vị; KHÔNG có dòng quyền Thư ký còn hiệu lực (Admin qua cổng Thư ký nhờ VAI — không cần dòng);
KHÔNG có quyền duyệt chéo; CTV có hồ sơ CTV; năm hiện hành hợp lệ trong tham số hệ thống. Menu phụ thuộc NGƯỜI nằm NGOÀI bản
chụp (ca 6b): Quản lý / Cán bộ là Thư ký ⇒ thêm ``/quota-tables`` và ``/review-sessions`` (S1: Ban thư ký xem lần xét theo danh
sách — các dòng của bản chụp không đổi); Cán bộ có quyền duyệt chéo ⇒ thêm ``/cross-review``; CTV
không có hồ sơ ⇒ thiếu ``/ctv``; Quản lý chưa gán đơn vị ⇒ dòng ``manager_no_unit``.

Đặt dưới ``app/`` (không ``tests/``): công cụ cảnh báo chạy trong ảnh backend, mà ảnh loại ``tests/`` (``.dockerignore``).
Thứ tự trong mỗi dòng = thứ tự bản kê (không mang nghĩa — phép so là phép so TẬP).
"""

from typing import Dict

#: Khoá bản chụp của Quản lý chưa gán đơn vị (R128 câu 9 — chấp nhận) — không phải một vai Casbin.
MANAGER_NO_UNIT_KEY = "manager_no_unit"

#: vai (hoặc ``MANAGER_NO_UNIT_KEY``) → {href: lý do ngắn}.
MENU_SNAPSHOT_BY_ROLE: Dict[str, Dict[str, str]] = {
    "admin": {
        "/dashboard": "bảng điều khiển quản trị",
        "/dashboard/officer": "hiệu suất tuyển sinh",
        "/notifications": "thông báo của tôi",
        "/leads": "danh sách lead",
        "/leads/pipeline": "bảng tiến trình lead",
        "/admin/pipeline": "giai đoạn lead",
        "/admin/distribution": "luật phân bổ lead",
        "/admissions": "hồ sơ tuyển sinh",
        "/document-batches": "lô duyệt giấy (Admin)",
        "/reopen-requests": "yêu cầu mở lại",
        "/admin/cross-review-grants": "quyền duyệt chéo (chỉ Admin)",
        "/quota-tables": "Admin luôn là Thư ký (theo vai)",
        "/review-sessions": "lần xét tuyển (Admin; người khác chỉ khi là Thư ký — S1)",
        "/admin/council-documents": "văn bản Hội đồng (Admin)",
        "/admin/review-secretaries": "gán Thư ký (chỉ Admin)",
        "/finance": "tổng quan tài chính",
        "/finance/invoices": "thu học phí",
        "/finance/payments/import": "nhập tệp thu học phí",
        "/finance/debt-report": "báo cáo công nợ",
        "/finance/refunds": "hoàn phí",
        "/finance/overpayments": "tiền nộp thừa",
        "/admin/tuition-discount": "học phí và ưu đãi",
        "/admin/installment-plans": "kế hoạch trả góp",
        "/admin/collaborators": "CTV (quản trị)",
        "/admin/commissions": "hoa hồng",
        "/admin/commission-policies": "chính sách hoa hồng",
        "/reports/admission-overview": "báo cáo tuyển sinh",
        "/admin/kpi-hub": "chỉ số KPI",
        "/admin/notification-rules": "quy tắc thông báo",
        "/admin/notification-templates": "mẫu thông báo",
        "/admin/notification-deliveries": "giám sát gửi thông báo",
        "/admin/notification-consents": "đồng ý nhận thông báo",
        "/admin/sms/contacts": "SMS — danh bạ",
        "/admin/sms/campaigns": "SMS — chiến dịch",
        "/admin/sms/reports": "SMS — báo cáo",
        "/admin/sms/opt-out": "SMS — từ chối nhận",
        "/admin/organization": "đơn vị và ngành đào tạo (chỉ Admin — R126)",
        "/admin/organization-tree": "cây tổ chức",
        "/admin/admission-config": "cấu hình tuyển sinh",
        "/admin/priority-config": "cấu hình ưu tiên (chỉ Admin)",
        "/admin/commune-kv": "xã — khu vực",
        "/admin/vn-schools": "trường học",
        "/admin/thcs-school-mapping": "ghép trường THCS",
        "/admin/config": "danh mục",
        "/admin/users": "người dùng",
        "/admin/policies": "vai trò và quyền",
        "/admin/system-config": "tham số hệ thống (chỉ Admin — Q-L3-1)",
        "/admin/monitoring": "giám sát hệ thống",
        "/admin/admission-backfill-queue": "hàng đợi bổ sung hồ sơ",
        "/admin/deleted-items": "mục đã xoá",
        "/admin/audit-logs": "nhật ký kiểm toán",
    },
    "manager": {
        "/dashboard/officer": "hiệu suất tuyển sinh (phạm vi đơn vị)",
        "/notifications": "thông báo của tôi",
        "/leads": "danh sách lead",
        "/leads/pipeline": "bảng tiến trình lead",
        "/admissions": "hồ sơ tuyển sinh",
        "/document-batches": "lô duyệt giấy (Quản lý CÓ đơn vị)",
        "/reopen-requests": "duyệt yêu cầu mở lại",
        "/admin/council-documents": "văn bản Hội đồng (Quản lý CÓ đơn vị)",
        "/finance": "tổng quan tài chính",
        "/finance/invoices": "thu học phí",
        "/finance/payments/import": "nhập tệp thu học phí",
        "/finance/debt-report": "báo cáo công nợ",
        "/finance/refunds": "hoàn phí",
        "/finance/overpayments": "tiền nộp thừa",
        "/admin/collaborators": "CTV (quản trị, phạm vi đơn vị)",
        "/admin/commissions": "hoa hồng",
        "/reports/admission-overview": "báo cáo tuyển sinh",
        "/admin/kpi-hub": "chỉ số KPI",
        "/admin/organization-tree": "cây tổ chức",
        "/admin/users": "người dùng (phạm vi đơn vị)",
        "/admin/deleted-items": "mục đã xoá",
    },
    # [SUY từ mã, CHỜ OWNER XÁC NHẬN] — dòng "manager" TRỪ hai mục có cổng đòi đơn vị: lô duyệt giấy
    # (``require_bulk_verify_reviewer``) và văn bản Hội đồng (``get_council_document_scope``). Cổng phạm vi bảng điều khiển trả
    # 400 (lỗi dữ liệu ⇒ coi là qua) nên "/dashboard/officer" vẫn còn.
    MANAGER_NO_UNIT_KEY: {
        "/dashboard/officer": "hiệu suất tuyển sinh (trang tự báo lỗi phạm vi — R128 câu 9)",
        "/notifications": "thông báo của tôi",
        "/leads": "danh sách lead",
        "/leads/pipeline": "bảng tiến trình lead",
        "/admissions": "hồ sơ tuyển sinh",
        "/reopen-requests": "duyệt yêu cầu mở lại",
        "/finance": "tổng quan tài chính",
        "/finance/invoices": "thu học phí",
        "/finance/payments/import": "nhập tệp thu học phí",
        "/finance/debt-report": "báo cáo công nợ",
        "/finance/refunds": "hoàn phí",
        "/finance/overpayments": "tiền nộp thừa",
        "/admin/collaborators": "CTV (quản trị)",
        "/admin/commissions": "hoa hồng",
        "/reports/admission-overview": "báo cáo tuyển sinh",
        "/admin/kpi-hub": "chỉ số KPI",
        "/admin/organization-tree": "cây tổ chức",
        "/admin/users": "người dùng",
        "/admin/deleted-items": "mục đã xoá",
    },
    "officer": {
        "/dashboard/officer": "hiệu suất tuyển sinh (cá nhân)",
        "/notifications": "thông báo của tôi",
        "/leads": "danh sách lead",
        "/leads/pipeline": "bảng tiến trình lead",
        "/admissions": "hồ sơ tuyển sinh",
        "/dashboard/officer/collaborators": "CTV của tôi (chỉ Cán bộ — Q-L3-2)",
        "/admin/collaborators": "CTV (quản trị) — máy chủ cho; giao diện chặn đường /admin (R128 câu 8)",
        "/admin/users": "người dùng — máy chủ cho; giao diện chặn đường /admin (R128 câu 8)",
    },
    "accountant": {
        "/notifications": "thông báo của tôi",
        "/leads/pipeline": "bảng tiến trình lead",
        "/finance": "tổng quan tài chính",
        "/finance/invoices": "thu học phí",
        "/finance/payments/import": "nhập tệp thu học phí",
        "/finance/debt-report": "báo cáo công nợ",
        "/finance/refunds": "hoàn phí",
        "/finance/overpayments": "tiền nộp thừa",
        "/admin/collaborators": "CTV (quản trị) — máy chủ cho; giao diện chặn đường /admin (R128 câu 8)",
        "/admin/users": "người dùng — máy chủ cho; giao diện chặn đường /admin (R128 câu 8)",
    },
    "collaborator": {
        "/ctv": "trang CTV (cần hồ sơ CTV)",
    },
    "user": {
        "/notifications": "thông báo của tôi",
    },
}
