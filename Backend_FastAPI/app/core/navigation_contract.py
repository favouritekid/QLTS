"""Hợp đồng menu đồng bộ quyền (lượt L1b — kế hoạch bản 3 §2.4, owner Q-L1b-5).

Phiên bản hợp đồng của `GET /api/me/navigation` mà máy chủ này đáp ứng — trả trong trường `contract`. Giao diện khai số nó
ĐÒI ở `frontend/nav-contract.json` (`required_nav_contract`); cổng phát hành G2 / G3 (`scripts/deploy.sh`) và G4
(`scripts/rollback-up.sh` + `scripts/nav_contract_gate.py`) so hai số ấy.

Luật tệp (khoá AST ở ca B30 — G1): ĐÚNG MỘT phép gán cấp mô-đun, giá trị số nguyên; KHÔNG `import` — G4 đọc tệp này từ ảnh
backend bằng `ast` (không chạy mã ứng dụng).

Lượt L3a (menu một nguồn, kế hoạch L3 bản 5 / 6 mục G2): 2 → 3 — máy chủ là MỘT nguồn của menu (bốn API quyền mới; luật vai
của "Tham số hệ thống", "Đơn vị và ngành đào tạo", "CTV của tôi" nằm ở máy chủ). Giao diện vẫn đòi 2 tới PR L3b (G4 "máy chủ ≥
giao diện" đạt; luật G1 nhận đúng cặp (đòi 2, hằng 3) chừng nào `navigation.ts` còn dòng `roles:`).
"""

NAV_CONTRACT_VERSION = 3
