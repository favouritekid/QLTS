/**
 * Q7 (owner 26-11) / bug P8 — thẻ KV tự cập nhật: sau khi LƯU hồ sơ (`useUpdateAdmission`) và sau "Ấn định KV thủ công"
 * (`useOverridePriorityKv`), MỌI bản xem trước KV của CHÍNH hồ sơ ấy bị làm mới; hồ sơ khác không đụng.
 * Biến thể phá: bỏ dòng `invalidatePriorityKvPreview` ở `useUpdateAdmission` ⇒ ca "lưu hồ sơ" ĐỎ.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"

import { useUpdateAdmission } from "@/hooks/admissions/useAdmissions"
import type { AdmissionProfileUpdate } from "@/lib/zod/admissions"
import { server } from "@/test/mocks/server"

import { invalidatePriorityKvPreview } from "./use-preview-priority-kv"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/admissions/77",
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

const API = "http://localhost:8000"
const KHOA_77 = ["priority-kv-preview", 77, "graduated_thpt", null, null, "01234", "[]", "[]"] as const
const KHOA_78 = ["priority-kv-preview", 78, "graduated_thpt", null, null, "01234", "[]", "[]"] as const

/** gcTime vô hạn: khoá gieo sẵn không có người theo dõi — không để bộ dọn rác gỡ trước khi đo. */
function createTestQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } })
}

function gieo(qc: QueryClient) {
  qc.setQueryData(KHOA_77, { kv_resolved: null })
  qc.setQueryData(KHOA_78, { kv_resolved: "KV3" })
}
const biLamMoi = (qc: QueryClient, k: readonly unknown[]) => qc.getQueryState(k)?.isInvalidated === true

describe("làm mới bản xem trước KV", () => {
  it("invalidatePriorityKvPreview: chỉ khoá của đúng hồ sơ", async () => {
    const qc = createTestQueryClient()
    gieo(qc)
    await invalidatePriorityKvPreview(qc, 77)
    expect(biLamMoi(qc, KHOA_77)).toBe(true)
    expect(biLamMoi(qc, KHOA_78)).toBe(false)
  })

  it("lưu hồ sơ thành công ⇒ bản xem trước KV của hồ sơ ấy bị làm mới", async () => {
    server.use(http.put(`${API}/api/admissions/77`, () => HttpResponse.json({ id: 77 })))
    const qc = createTestQueryClient()
    gieo(qc)
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useUpdateAdmission(77), { wrapper })
    act(() => {
      result.current.mutate({ phone: "0912345678" } as unknown as AdmissionProfileUpdate)
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    await waitFor(() => expect(biLamMoi(qc, KHOA_77)).toBe(true))
    expect(biLamMoi(qc, KHOA_78)).toBe(false)
  })
})
