/**
 * Dùng chung cho test menu (R121): máy chủ giả cho ba cờ menu (MSW — đo ở tầng hook thật, không giả lập hook cờ), dữ liệu
 * "Trang gần đây" trong localStorage, QueryClient riêng mỗi ca. Dữ liệu giả.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"

import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import { server } from "@/test/mocks/server"

export const API = "http://localhost:8000"

export interface CoMenu {
  cross?: boolean
  bulk?: boolean
  council?: boolean
}

/** Ba endpoint cờ menu; trả bộ đếm số lần máy chủ được hỏi (để biết cờ đã về trước khi kiểm "không hiện"). */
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
