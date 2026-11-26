/**
 * Bảng câu chữ 5.4 / 5.5 — chỗ nối: ba hook lô (`useBulkApproveAdmissions` / `useBulkRejectAdmissions` / `useBulkAssignAdmissions`)
 * đọc `failed_items` của máy chủ giả (MSW) qua schema rồi hiện danh sách hồ sơ lỗi kèm lý do. Chỉ giả `sonner`.
 * Biến thể phá: hook còn dùng câu cũ "{n} hồ sơ thất bại" ⇒ ĐỎ; lô phân công dùng động từ "giao" ⇒ ca phân công ĐỎ.
 */
import type { ReactNode } from "react"
import { QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { server } from "@/test/mocks/server"
import { createTestQueryClient } from "@/test/utils/test-utils"

import { useBulkApproveAdmissions, useBulkAssignAdmissions, useBulkRejectAdmissions } from "./useAdmissions"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/admissions",
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

import { toast } from "sonner"

const API = "http://localhost:8000"
const LY_DO = "Ngành đã đóng tuyển (chỉ tiêu 0) — chặn Phê duyệt"

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
}

function than(success: number, message: string) {
  return {
    success_count: success,
    failed_count: 1,
    failed_ids: [12],
    errors: { "12": LY_DO },
    message,
    failed_items: [{ profile_id: 12, reason: LY_DO }],
  }
}

describe("ba hook lô — liệt kê hồ sơ lỗi kèm lý do (5.4 / 5.5)", () => {
  beforeEach(() => vi.clearAllMocks())

  it("Phê duyệt một phần ⇒ toast thành công + '1 hồ sơ chưa phê duyệt được:' + 'Hồ sơ #12: {lý do}'", async () => {
    server.use(http.post(`${API}/api/admissions/bulk/approve`, () => HttpResponse.json(than(1, "Đã phê duyệt 1/2 hồ sơ"))))
    const { result } = renderHook(() => useBulkApproveAdmissions(), { wrapper })
    act(() => {
      result.current.mutate({ items: [{ profile_id: 11, version: 1 }, { profile_id: 12, version: 1 }] })
    })
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(toast.success).toHaveBeenCalledWith("Đã phê duyệt 1 hồ sơ", {
      description: `1 hồ sơ chưa phê duyệt được:\nHồ sơ #12: ${LY_DO}`,
    })
  })

  it("Từ chối không hồ sơ nào ⇒ 'Không thể từ chối hồ sơ nào' + danh sách (không câu tóm tắt)", async () => {
    server.use(http.post(`${API}/api/admissions/bulk/reject`, () => HttpResponse.json(than(0, "Đã từ chối 0/1 hồ sơ"))))
    const { result } = renderHook(() => useBulkRejectAdmissions(), { wrapper })
    act(() => {
      result.current.mutate({ items: [{ profile_id: 12, version: 1 }], reason: "lý do đủ mười ký tự" })
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith("Không thể từ chối hồ sơ nào", {
      description: `1 hồ sơ chưa từ chối được:\nHồ sơ #12: ${LY_DO}`,
    })
  })

  it("Phân công không hồ sơ nào (R13) ⇒ 'Không thể phân công hồ sơ nào' + '1 hồ sơ chưa phân công được:'", async () => {
    server.use(
      http.post(`${API}/api/admissions/bulk/assign`, () => HttpResponse.json(than(0, "Đã phân công 0/1 hồ sơ cho cán bộ"))),
    )
    const { result } = renderHook(() => useBulkAssignAdmissions(), { wrapper })
    act(() => {
      result.current.mutate({ profile_ids: [12], officer_id: 5 })
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith("Không thể phân công hồ sơ nào", {
      description: `1 hồ sơ chưa phân công được:\nHồ sơ #12: ${LY_DO}`,
    })
  })
})
