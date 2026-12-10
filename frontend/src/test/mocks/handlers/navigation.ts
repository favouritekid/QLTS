/**
 * MSW — máy chủ giả MẶC ĐỊNH cho hai API quyền lượt L2 (kế hoạch L2 bản 4 §2.2, §2.12). Nằm trong `handlers` gốc ⇒ còn sau
 * `server.resetHandlers()` ở mọi tệp test.
 *
 *  - API menu: trả MỌI `href` của bản kê giao diện + đúng số hợp đồng giao diện đòi ⇒ bước danh sách máy chủ KHÔNG thu hẹp
 *    gì — chỉ còn lớp đường (L3b) lọc. Ca cần "máy chủ trả đúng phần của vai" ghi đè bằng `server.use` (`mocMenuMayChu` /
 *    `mocMenuTheoVai` — `src/test/navigation-test-helpers.tsx`, bản chụp `src/test/menu-chup-may-chu.ts`).
 *  - API năm bảng chỉ tiêu: 404 (như production 06-12 cho Quản lý / Kế toán / Cán bộ) ⇒ trang rơi về năm trình duyệt — hành vi
 *    test cũ. Ca F-L2-22* ghi đè.
 *
 * ⚠️ Tệp này được `src/test/setup.ts` nạp TRƯỚC mọi tệp test. Nó KHÔNG được import tĩnh bất kỳ module nào của ứng dụng: module
 * đã nạp ở setup thì `vi.mock(...)` của tệp test không còn thay được (CI 06-12: nạp `@/lib/api/council-documents` ⇒ kéo theo
 * `@/lib/api/client` ⇒ `client.interceptor.test.ts` đỏ 35/35, `client.realtime-suspended.test.ts` đỏ 1). Mọi thứ cần từ ứng
 * dụng nạp ĐỘNG bên trong handler, tức là lúc một test thật sự gọi API — khi ấy `vi.mock` của chính tệp đó đã có hiệu lực.
 * Đường API viết thẳng; `msw-mac-dinh.test.ts` khoá chúng bằng hằng số của ứng dụng.
 *
 * Dữ liệu giả. Tệp hỗ trợ test dưới `src/test/` — cổng G1 / ca B30 không tính thư mục này là "giao diện gọi API menu"; xem
 * `Backend_FastAPI/tests/unit/test_menu_dong_bo_quyen_catalog.py` `_la_tep_test`.
 */
import { http, HttpResponse } from "msw"

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"

export const MENU_API_URL = `${API_BASE_URL}/api/me/navigation`
export const QUOTA_TABLE_ACCESS_URL = `${API_BASE_URL}/api/admission-config/quota-table-access`
/** = `COUNCIL_DOCUMENTS_PREFIX` của `@/lib/api/council-documents` (khoá ở `msw-mac-dinh.test.ts`). */
export const COUNCIL_DOCUMENTS_PREFIX_GIA = "/api/admission-config/council-documents"

/** Mọi `href` của bản kê giao diện (`navigation.ts`) — đúng thứ tự khai. Nạp động (xem ⚠️ đầu tệp). */
export async function moiHrefBanKe(): Promise<string[]> {
  const [{ navigationConfig }, { flattenNavigation }] = await Promise.all([
    import("@/lib/config/navigation"),
    import("@/lib/navigation/visibility"),
  ])
  return flattenNavigation(navigationConfig.groups).map((i) => i.href)
}

export const navigationHandlers = [
  http.get(MENU_API_URL, async () => {
    const [hrefs, { REQUIRED_NAV_CONTRACT }] = await Promise.all([moiHrefBanKe(), import("@/lib/navigation/nav-contract")])
    return HttpResponse.json({ hrefs, contract: REQUIRED_NAV_CONTRACT })
  }),
  http.get(QUOTA_TABLE_ACCESS_URL, () => HttpResponse.json({ detail: "Not Found" }, { status: 404 })),
  // Ba API cờ — mặc định TẮT (fail-closed). L3b: menu KHÔNG còn hỏi chúng; trang (Duyệt chéo, Văn bản Hội đồng, nút "Duyệt
  // giấy theo bộ lọc") vẫn hỏi ⇒ giữ handler; thiếu ⇒ request rò (tệp có `chanRequestRo` đỏ, tệp không có thì lọt ra mạng).
  // Ca cần cờ bật ghi đè bằng `mocCoMenu` / `server.use`.
  http.get(`${API_BASE_URL}/api/admissions/cross-review/eligibility`, () => HttpResponse.json({ eligible: false, grants: [] })),
  http.get(`${API_BASE_URL}/api/admissions/documents/bulk-verify/eligibility`, () => HttpResponse.json({ eligible: false })),
  http.get(`${API_BASE_URL}${COUNCIL_DOCUMENTS_PREFIX_GIA}/quyen`, async () => {
    const { NO_COUNCIL_PERMISSIONS } = await import("@/hooks/admin/useCouncilDocuments")
    return HttpResponse.json({ permissions: { ...NO_COUNCIL_PERMISSIONS } })
  }),
]
