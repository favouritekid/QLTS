/**
 * Bảng câu chữ 3.1 / 3.2 (owner duyệt 26-11) — màn Quản trị người dùng: lưu bị máy chủ từ chối vì email ⇒ toast hiện ĐÚNG câu
 * tiếng Việt của máy chủ (`detail`), không thay bằng câu chung. Máy chủ giả MSW; chỉ giả `sonner`.
 * (Màn Hồ sơ cá nhân — `useAuth.ts` `updateProfileMutation.onError` — cũng hiện `detail` chuỗi; tệp ấy do gói khác giữ, không khoá ở đây.)
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { server } from "@/test/mocks/server"

import { useAdminUpdateUser } from "./useAdminUsers"

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

import { toast } from "sonner"

const API = "http://localhost:8000"

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

describe("useAdminUpdateUser — câu lỗi email của máy chủ", () => {
  beforeEach(() => vi.clearAllMocks())

  it.each<[number, string]>([
    [422, 'Email "ai@@vd" không hợp lệ. Kiểm tra lại cách viết.'],
    [409, "Email này đã được dùng cho một tài khoản khác."],
  ])("%s ⇒ toast đúng câu máy chủ", async (status, detail) => {
    server.use(
      http.put(`${API}/api/admin/users/5`, () => HttpResponse.json({ detail, error_code: `HTTP_${status}` }, { status })),
    )
    const { result } = renderHook(() => useAdminUpdateUser(5), { wrapper })
    act(() => {
      result.current.mutate({ email: "ai@@vd" })
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith(detail)
  })
})
