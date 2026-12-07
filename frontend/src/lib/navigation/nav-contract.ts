// src/lib/navigation/nav-contract.ts
/**
 * Phiên bản hợp đồng menu mà giao diện ĐÒI máy chủ đáp ứng (API menu trả trường `contract`).
 *
 * MỘT nguồn: số nằm ở `frontend/nav-contract.json` (`required_nav_contract`) — tệp ấy được đóng vào ảnh chạy (dòng `COPY`
 * trong `frontend/Dockerfile`) để cổng phát hành G2 / G4 đọc mà không chạy mã giao diện. Tệp này CHỈ đọc lại số ấy, KHÔNG
 * viết tay số thứ hai (khoá tĩnh ca B30 vế ii — `Backend_FastAPI/tests/unit/test_menu_dong_bo_quyen_catalog.py`).
 */
import contract from "../../../nav-contract.json"

export const REQUIRED_NAV_CONTRACT: number = contract.required_nav_contract
