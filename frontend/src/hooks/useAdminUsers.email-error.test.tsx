/**
 * Bảng câu chữ 3.1 / 3.2 (owner duyệt 26-11) — màn Quản trị người dùng: lưu bị máy chủ từ chối vì email ⇒ toast hiện ĐÚNG câu
 * tiếng Việt của máy chủ (`detail`), không thay bằng câu chung. Máy chủ giả MSW; chỉ giả `sonner`.
 * R25 (owner 27-11, máy chủ c4d9a629): email trùng — cả ĐỔI email lẫn TẠO tài khoản — trả 409 `DUPLICATE_RESOURCE` (trước là
 * `HTTP_409`) với câu 3.2. Hai hook của màn này hiện thẳng `detail` chuỗi; `DUPLICATE_RESOURCE` cũng nằm trong
 * `USER_FACING_CONFLICT_CODES` của `handleApiError` (đường chung) — khoá cả hai.
 * (Màn Hồ sơ cá nhân — `useAuth.ts` `updateProfileMutation.onError` — cũng hiện `detail` chuỗi; tệp ấy do gói khác giữ, không khoá ở đây.)
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import type { AxiosError, InternalAxiosRequestConfig } from "axios"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { handleApiError, type ApiErrorResponse } from "@/lib/error-handler"
import { server } from "@/test/mocks/server"

import { useAdminCreateUser, useAdminUpdateUser } from "./useAdminUsers"

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

import { toast } from "sonner"

const API = "http://localhost:8000"
const CAU_TRUNG = "Email này đã được dùng cho một tài khoản khác."

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

describe("useAdminUpdateUser — câu lỗi email của máy chủ", () => {
  beforeEach(() => vi.clearAllMocks())

  it.each<[number, string, string]>([
    [422, "HTTP_422", 'Email "ai@@vd" không hợp lệ. Kiểm tra lại cách viết.'],
    [409, "DUPLICATE_RESOURCE", "Email này đã được dùng cho một tài khoản khác."],
  ])("%s %s ⇒ toast đúng câu máy chủ", async (status, errorCode, detail) => {
    server.use(http.put(`${API}/api/admin/users/5`, () => HttpResponse.json({ detail, error_code: errorCode }, { status })))
    const { result } = renderHook(() => useAdminUpdateUser(5), { wrapper })
    act(() => {
      result.current.mutate({ email: "ai@@vd" })
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith(detail)
  })
})

describe("R25 — tạo tài khoản trùng email (không phân biệt hoa thường) ⇒ câu 3.2", () => {
  beforeEach(() => vi.clearAllMocks())

  it("useAdminCreateUser: 409 DUPLICATE_RESOURCE ⇒ toast 'Email này đã được dùng cho một tài khoản khác.'", async () => {
    server.use(
      http.post(`${API}/api/admin/users`, () =>
        HttpResponse.json({ detail: CAU_TRUNG, error_code: "DUPLICATE_RESOURCE" }, { status: 409 }),
      ),
    )
    const { result } = renderHook(() => useAdminCreateUser(), { wrapper })
    act(() => {
      result.current.mutate({ username: "moi01", email: "CanBo@Example.invalid", password: "Mat-khau-gia-1" })
    })
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith("Email này đã được dùng cho một tài khoản khác.")
  })

  it("đường chung handleApiError: DUPLICATE_RESOURCE thuộc USER_FACING_CONFLICT_CODES ⇒ hiện nguyên câu máy chủ", () => {
    const config = {} as InternalAxiosRequestConfig
    const error = {
      isAxiosError: true,
      name: "AxiosError",
      message: "Request failed with status code 409",
      config,
      toJSON: () => ({}),
      response: {
        status: 409,
        statusText: "Conflict",
        headers: {},
        config,
        data: { detail: CAU_TRUNG, error_code: "DUPLICATE_RESOURCE" },
      },
    } as unknown as AxiosError<ApiErrorResponse>
    handleApiError(error, { context: "cập nhật người dùng" })
    expect(toast.error).toHaveBeenCalledWith(
      "Không thể cập nhật người dùng",
      expect.objectContaining({ description: "Email này đã được dùng cho một tài khoản khác." }),
    )
  })
})

describe("R60 (gói B lượt 2) — useAdminCreateUser gửi đơn vị của tài khoản mới", () => {
  beforeEach(() => vi.clearAllMocks())

  // Máy chủ là nguồn chuẩn (bắt chọn / tự điền / từ chối ngoài phạm vi): giao diện chỉ được GỬI đúng đơn vị đã chọn, và
  // KHÔNG gửi ô `unit_id` khi để trống (để trống ⇒ máy chủ tự điền cho Quản lý một đơn vị).
  async function guiTao(unitId?: number): Promise<FormDataEntryValue | null | undefined> {
    // `undefined` = máy chủ giả chưa nhận yêu cầu nào (khác `null` = đã nhận, không có ô `unit_id`).
    const nhan: { unitId?: FormDataEntryValue | null } = {}
    server.use(
      http.post(`${API}/api/admin/users`, async ({ request }) => {
        const fd = await request.formData()
        nhan.unitId = fd.get("unit_id")
        return HttpResponse.json({ id: 99, username: "moi02", email: "moi02@example.invalid" }, { status: 201 })
      }),
    )
    const { result } = renderHook(() => useAdminCreateUser(), { wrapper })
    act(() => {
      result.current.mutate({
        username: "moi02",
        email: "moi02@example.invalid",
        password: "Mat-khau-gia-1",
        ...(unitId === undefined ? {} : { unit_id: unitId }),
      })
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    return nhan.unitId
  }

  it("đã chọn đơn vị ⇒ FormData mang đúng unit_id", async () => {
    expect(await guiTao(7)).toBe("7")
  })

  it("để trống đơn vị ⇒ KHÔNG gửi ô unit_id", async () => {
    expect(await guiTao()).toBeNull()
  })
})
