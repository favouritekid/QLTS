/**
 * Bảng câu chữ 2.2 (owner duyệt 26-11) — chỗ nối: lưu hồ sơ tuyển sinh (`useUpdateAdmission`) bị máy chủ trả 422 kiểm dạng ⇒ thông báo
 * nêu ĐÚNG nhãn ô trên biểu mẫu (lỗi diễn tập P5: số điện thoại sai mẫu). Đi qua máy chủ giả MSW + `handleApiError` THẬT (chỉ giả
 * `sonner`), để biến thể "quên truyền `fieldLabels`" ĐỎ.
 */
import type { ReactNode } from "react"
import { QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { ADMISSION_PROFILE_FIELD_LABELS } from "@/lib/admission/profile-field-labels"
import type { AdmissionProfileUpdate } from "@/lib/zod/admissions"
import { server } from "@/test/mocks/server"
import { createTestQueryClient } from "@/test/utils/test-utils"

import { useUpdateAdmission } from "./useAdmissions"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/admissions/77",
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

import { toast } from "sonner"

const API = "http://localhost:8000"

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
}

describe("useUpdateAdmission — 422 kiểm dạng nêu tên ô theo nhãn biểu mẫu (2.2)", () => {
  beforeEach(() => vi.clearAllMocks())

  it("số điện thoại sai mẫu ⇒ 'Chưa lưu được — có ô chưa đúng' / 'Kiểm tra lại: Số điện thoại'", async () => {
    server.use(
      http.put(`${API}/api/admissions/77`, () =>
        HttpResponse.json(
          {
            detail: "Dữ liệu gửi lên chưa hợp lệ.",
            error_code: "VALIDATION_ERROR",
            errors: [{ type: "string_pattern_mismatch", loc: ["body", "phone"], msg: "String should match pattern", input: "0123" }],
          },
          { status: 422 },
        ),
      ),
    )
    const { result } = renderHook(() => useUpdateAdmission(77), { wrapper })
    act(() => {
      result.current.mutate({ phone: "0123" } as unknown as AdmissionProfileUpdate)
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith("Chưa lưu được — có ô chưa đúng", { description: "Kiểm tra lại: Số điện thoại" })
    expect(JSON.stringify(vi.mocked(toast.error).mock.calls)).not.toContain("String should match pattern")
  })

  it("nhãn ô dùng trong thông báo là CHÍNH nhãn hiện trên biểu mẫu (một nguồn)", () => {
    expect(ADMISSION_PROFILE_FIELD_LABELS.phone).toBe("Số điện thoại")
    expect(ADMISSION_PROFILE_FIELD_LABELS.email).toBe("Email")
    expect(ADMISSION_PROFILE_FIELD_LABELS.citizen_id).toBe("CCCD/CMND")
  })
})
