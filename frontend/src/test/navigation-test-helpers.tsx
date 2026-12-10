/**
 * Dùng chung cho test menu (R121): máy chủ giả cho API menu (theo bản chụp từng vai — L3b) và ba cờ của trang (MSW — đo ở tầng
 * hook thật), dữ liệu "Trang gần đây" trong localStorage, QueryClient riêng mỗi ca. Dữ liệu giả.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"

import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"
import { useAuthStore } from "@/lib/stores/auth.store"
import type { User } from "@/types/api.types"
import { navigationConfig } from "@/lib/config/navigation"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { hrefChup } from "@/test/menu-chup-may-chu"
import { MENU_API_URL, QUOTA_TABLE_ACCESS_URL } from "@/test/mocks/handlers/navigation"
import { server } from "@/test/mocks/server"

export { MENU_API_URL, QUOTA_TABLE_ACCESS_URL }

/**
 * Mọi `href` của bản kê giao diện — đúng thứ tự khai. Tính ở ĐÂY (tệp chỉ được tệp test nạp), không ở máy chủ giả mặc định:
 * máy chủ giả nạp từ `setup.ts` nên không được import tĩnh module ứng dụng (xem đầu `src/test/mocks/handlers/navigation.ts`).
 */
export const MOI_HREF_BAN_KE: readonly string[] = flattenNavigation(navigationConfig.groups).map((i) => i.href)

export const API = "http://localhost:8000"

export interface CoMenu {
  cross?: boolean
  bulk?: boolean
  council?: boolean
}

/**
 * Ba endpoint cờ (duyệt chéo / lô duyệt giấy / văn bản Hội đồng); trả bộ đếm số lần máy chủ được hỏi. L3b: menu KHÔNG còn hỏi
 * ba cờ này — chỉ trang hỏi; ca menu dùng bộ đếm để chứng minh "0 yêu cầu" (F-L3b-4).
 */
export function mocCoMenu(co: CoMenu = {}): { cross: number; bulk: number; council: number } {
  const dem = { cross: 0, bulk: 0, council: 0 }
  server.use(
    http.get(`${API}/api/admissions/cross-review/eligibility`, () => {
      dem.cross += 1
      return HttpResponse.json({ eligible: co.cross === true, grants: [] })
    }),
    http.get(`${API}/api/admissions/documents/bulk-verify/eligibility`, () => {
      dem.bulk += 1
      return HttpResponse.json({ eligible: co.bulk === true })
    }),
    http.get(`${API}${COUNCIL_DOCUMENTS_PREFIX}/quyen`, () => {
      dem.council += 1
      return HttpResponse.json({ permissions: { ...NO_COUNCIL_PERMISSIONS, xem_danh_sach_bo: co.council === true } })
    }),
  )
  return dem
}

/**
 * Một lượt trả lời của API menu giả (lượt L2):
 *  - `ok`: 200 `{hrefs, contract}` — mặc định MỌI `href` bản kê trừ `bo`, `contract` = số giao diện đòi;
 *  - `ma`: mã HTTP lỗi (`{detail}`);
 *  - `than`: 200 với thân tuỳ ý (ca Zod sai dạng);
 *  - `mang-dut`: lỗi mạng (`HttpResponse.error()`);
 *  - `treo`: KHÔNG trả cho tới khi ca gọi `tha(...)`.
 */
export type PhanHoiMenu =
  | { kieu: "ok"; hrefs?: readonly string[]; bo?: readonly string[]; contract?: number }
  | { kieu: "ma"; ma: number; than?: unknown }
  | { kieu: "than"; than: unknown }
  | { kieu: "mang-dut" }
  | { kieu: "treo" }

export interface MenuMayChuGia {
  /** Số request API menu máy chủ giả ĐÃ NHẬN (kể cả request đang treo). */
  so: () => number
  /** Thả MỌI request đang treo bằng `phanHoi` (mặc định `ok` đủ bản kê). */
  tha: (phanHoi?: PhanHoiMenu) => void
  /** Thay chuỗi lượt trả lời cho các request SAU (không đụng request đang treo); bộ đếm giữ nguyên. */
  doi: (...luot: PhanHoiMenu[]) => void
}

/** Thân 200 đủ bản kê trừ `bo` (dữ liệu giả). */
export function thanMenu(bo: readonly string[] = [], contract: number = REQUIRED_NAV_CONTRACT) {
  return { hrefs: MOI_HREF_BAN_KE.filter((h) => !bo.includes(h)), contract }
}

/**
 * API menu giả CÓ BỘ ĐẾM (kế hoạch L2 bản 4 §3.1). `luot[i]` trả cho request thứ i (0-based); hết danh sách ⇒ dùng lượt cuối.
 * Đo ở tầng hook THẬT: ghi đè handler mặc định (`src/test/mocks/handlers/navigation.ts`) bằng `server.use`.
 */
export function mocMenuMayChu(...luotBanDau: PhanHoiMenu[]): MenuMayChuGia {
  let luot: PhanHoiMenu[] = luotBanDau.length > 0 ? luotBanDau : [{ kieu: "ok" }]
  let so = 0
  let dauDoi = 0
  const dangTreo: Array<(p: PhanHoiMenu) => void> = []

  const traLoi = async (p: PhanHoiMenu): Promise<Response> => {
    switch (p.kieu) {
      case "ok":
        return HttpResponse.json(
          p.hrefs !== undefined
            ? { hrefs: [...p.hrefs], contract: p.contract ?? REQUIRED_NAV_CONTRACT }
            : thanMenu(p.bo ?? [], p.contract ?? REQUIRED_NAV_CONTRACT),
        )
      case "ma":
        return HttpResponse.json(p.than ?? { detail: `lỗi giả ${p.ma}` }, { status: p.ma })
      case "than":
        return HttpResponse.json(p.than as Record<string, unknown>)
      case "mang-dut":
        return HttpResponse.error()
      case "treo": {
        const ket = await new Promise<PhanHoiMenu>((tra) => dangTreo.push(tra))
        return traLoi(ket)
      }
    }
  }

  server.use(
    http.get(MENU_API_URL, () => {
      const i = so - dauDoi
      so += 1
      return traLoi(luot[Math.min(i, luot.length - 1)])
    }),
  )
  return {
    so: () => so,
    tha: (phanHoi = { kieu: "ok" }) => {
      for (const tra of dangTreo.splice(0)) tra(phanHoi)
    },
    doi: (...moi) => {
      luot = moi.length > 0 ? moi : [{ kieu: "ok" }]
      dauDoi = so
    },
  }
}

/**
 * L3b — API menu giả trả ĐÚNG một dòng bản chụp (`src/test/menu-chup-may-chu.ts`): "máy chủ trả gì cho MỘT người chuẩn của
 * vai" (`manager_no_unit` = Quản lý chưa gán đơn vị). `them` = `href` máy chủ trả THÊM (vd. Thư ký Hội đồng: `/quota-tables`).
 * Có bộ đếm như `mocMenuMayChu`. Dòng lạ ⇒ ném lỗi (ca viết sai khoá thì đỏ, không xanh rỗng).
 */
export function mocMenuTheoVai(dong: string, them: readonly string[] = []): MenuMayChuGia {
  return mocMenuMayChu({ kieu: "ok", hrefs: [...hrefChup(dong), ...them] })
}

/** API năm bảng chỉ tiêu giả CÓ BỘ ĐẾM (§2.12): `nam` ⇒ 200 `{academic_year}`; `ma` ⇒ lỗi; `treo` ⇒ chờ `tha(nam)`. */
export function mocNamBangChiTieu(p: { nam: number } | { ma: number } | { treo: true }) {
  let so = 0
  const dangTreo: Array<(nam: number) => void> = []
  server.use(
    http.get(QUOTA_TABLE_ACCESS_URL, async () => {
      so += 1
      if ("nam" in p) return HttpResponse.json({ academic_year: p.nam })
      if ("ma" in p) return HttpResponse.json({ detail: "x" }, { status: p.ma })
      const nam = await new Promise<number>((tra) => dangTreo.push(tra))
      return HttpResponse.json({ academic_year: nam })
    }),
  )
  return {
    so: () => so,
    tha: (nam: number) => {
      for (const tra of dangTreo.splice(0)) tra(nam)
    },
  }
}

/** Người đăng nhập giả (dữ liệu giả). */
export function nguoiThu(id: number, role: string): User {
  return { id, username: `nguoi${id}`, email: `nguoi${id}@vi-du.test`, full_name: `Người thử ${id}`, role, status: "active" }
}

/** Đặt người trong kho phiên — "đổi người qua kho" (KHÔNG `qc.clear()`), như đăng nhập lại trong cùng document. */
export function datNguoiTrongKho(user: User | null): void {
  useAuthStore.setState({ user, isAuthenticated: user !== null })
}

/** Ghi "Trang gần đây" như `useRecentPages` lưu (phiên bản 1) — người dùng trước để lại trên cùng trình duyệt. */
export function ganTrangGanDay(paths: string[]): void {
  const now = Date.now()
  localStorage.setItem(
    "recent-pages",
    JSON.stringify({
      version: 1,
      data: paths.map((path, i) => ({ path, label: `nhãn cũ ${i}`, timestamp: now - i * 1000, visits: 1 })),
    }),
  )
}

export function taoWrapper() {
  return taoWrapperVaQc().wrapper
}

/** Như `taoWrapper`, kèm `qc` để ca kiểm chờ mốc "mọi truy vấn đã xử lý xong" (`choTruyVanXong`). */
export function taoWrapperVaQc() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  }
  return { wrapper, qc }
}

/** Chờ thêm một nhịp sau khi máy chủ giả đã trả lời (để kiểm "KHÔNG hiện" không xanh nhầm vì còn đang tải). */
export const choNhip = (ms = 30) => new Promise((r) => setTimeout(r, ms))

/**
 * Mốc hoàn tất (Codex K7, gói menu): KHÔNG còn truy vấn nào đang tải (`isFetching() === 0`), rồi thêm một nhịp cho lượt vẽ
 * lại. Gọi SAU một mốc dương (vd. trang công khai đã hiện ⇒ hook đã gắn, truy vấn đã khởi chạy). Không xét `status === "pending"`:
 * truy vấn bị tắt (`enabled: false`) ở React Query v5 nằm `pending` mãi ⇒ treo ca. Không đếm request: mã gọi API cờ ⇒ chỉ qua mốc
 * khi truy vấn cờ đã XỬ LÝ XONG; mã KHÔNG gọi API cờ (vd. biến thể chỉ lọc vai) ⇒ qua mốc ngay và ca kiểm đỏ ở chính phép kiểm
 * bất biến, không đỏ oan ở dòng chờ.
 */
export async function choTruyVanXong(qc: QueryClient, waitForFn: (cb: () => void) => Promise<unknown>) {
  await waitForFn(() => {
    if (qc.isFetching() !== 0) throw new Error(`còn ${qc.isFetching()} truy vấn đang tải`)
  })
  await choNhip()
}
