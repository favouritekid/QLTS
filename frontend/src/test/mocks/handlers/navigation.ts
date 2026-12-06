/**
 * MSW — máy chủ giả MẶC ĐỊNH cho hai API quyền lượt L2 (kế hoạch L2 bản 4 §2.2, §2.12). Nằm trong `handlers` gốc ⇒ còn sau
 * `server.resetHandlers()` ở mọi tệp test.
 *
 *  - API menu: trả MỌI `href` của bản kê giao diện + đúng số hợp đồng giao diện đòi ⇒ bước lọc 3 (quyền máy chủ) KHÔNG thu hẹp
 *    gì — test CŨ của thanh bên / lối tắt giữ đúng ý nghĩa (chỉ thêm một nhịp tải). Ca kiểm L2 ghi đè bằng `server.use`
 *    (`mocMenuMayChu` — `src/test/navigation-test-helpers.tsx`).
 *  - API năm bảng chỉ tiêu: 404 (như production 06-12 cho Quản lý / Kế toán / Cán bộ) ⇒ trang rơi về năm trình duyệt — hành vi
 *    test cũ. Ca F-L2-22* ghi đè.
 *
 * Dữ liệu giả. Đường API viết thẳng ở đây (tệp hỗ trợ test dưới `src/test/` — cổng G1 / ca B30 không tính thư mục này là "giao
 * diện gọi API menu"; xem `Backend_FastAPI/tests/unit/test_menu_dong_bo_quyen_catalog.py` `_la_tep_test`).
 */
import { http, HttpResponse } from "msw"

import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import { navigationConfig } from "@/lib/config/navigation"
import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"
import { flattenNavigation } from "@/lib/navigation/visibility"

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"

export const MENU_API_URL = `${API_BASE_URL}/api/me/navigation`
export const QUOTA_TABLE_ACCESS_URL = `${API_BASE_URL}/api/admission-config/quota-table-access`

/** Mọi `href` của bản kê giao diện (`navigation.ts`) — đúng thứ tự khai. */
export const MOI_HREF_BAN_KE: readonly string[] = flattenNavigation(navigationConfig.groups).map((i) => i.href)

export const navigationHandlers = [
  http.get(MENU_API_URL, () => HttpResponse.json({ hrefs: [...MOI_HREF_BAN_KE], contract: REQUIRED_NAV_CONTRACT })),
  http.get(QUOTA_TABLE_ACCESS_URL, () => HttpResponse.json({ detail: "Not Found" }, { status: 404 })),
  // Ba API cờ menu — mặc định TẮT (fail-closed): thành phần nào vẽ chuỗi lọc thật đều hỏi chúng; thiếu handler ⇒ request rò
  // (tệp có `chanRequestRo` đỏ, tệp không có thì lọt ra mạng). Ca cần cờ bật ghi đè bằng `mocCoMenu` / `server.use`.
  http.get(`${API_BASE_URL}/api/admissions/cross-review/eligibility`, () => HttpResponse.json({ eligible: false, grants: [] })),
  http.get(`${API_BASE_URL}/api/admissions/documents/bulk-verify/eligibility`, () => HttpResponse.json({ eligible: false })),
  http.get(`${API_BASE_URL}${COUNCIL_DOCUMENTS_PREFIX}/quyen`, () => HttpResponse.json({ permissions: { ...NO_COUNCIL_PERMISSIONS } })),
]
