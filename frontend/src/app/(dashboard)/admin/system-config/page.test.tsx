/**
 * Vitest anchor tests for the system-config admin page (Phase 3
 * close-out 2026-05-14). Verifies the table renders existing rows + the
 * edit dialog round-trips a value mutation through the mocked hook.
 *
 * Non-tautological per memory ``pattern-change-impact-audit``: the
 * mutation assertion checks the EXACT payload shape (``value`` parsed
 * back from the JSON-aware textarea), not just "mutate was called".
 *
 * Gói "Tham số hệ thống chỉ Admin đọc" (kế hoạch 10-12 §7.2 + bản 2 V4): F-SC-1 (403 ⇒ câu "chỉ dành cho Quản trị viên",
 * không câu "chưa có tham số"), F-SC-2 (5xx ⇒ "Không tải được…", không câu 403), F-SC-3 (đã có dữ liệu + hộp Sửa đang mở,
 * lần tải lại bị 403 ⇒ câu 403, KHÔNG bảng, KHÔNG hộp Sửa). Hook được giả bằng ``vi.fn`` trả TRẠNG THÁI React Query theo
 * từng ca (``data`` / ``isLoading`` / ``isError`` / ``error``) — đúng hình React Query v5 giữ ``data`` cũ khi lần tải lại lỗi.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { AxiosError, AxiosHeaders } from "axios"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import SystemConfigPage from "./page"

const mockMutateAsync = vi.fn()
const mockUseSystemConfigList = vi.fn()

vi.mock("@/hooks/admin/useSystemConfig", () => ({
  useSystemConfigList: () => mockUseSystemConfigList(),
  useUpdateSystemConfig: () => ({
    mutateAsync: mockMutateAsync,
    isPending: false,
  }),
}))

const DU_LIEU = {
  total: 2,
  items: [
    {
      key: "max_choices_per_profile",
      value: 5,
      description: "Số nguyện vọng tối đa mỗi hồ sơ (Phase 3 Q-P3-01)",
      updated_at: "2026-05-12T00:00:00Z",
      updated_by_user_id: 1,
    },
    {
      key: "current_intake_year",
      value: 2026,
      description: "Năm tuyển sinh hiện hành (storefront default)",
      updated_at: "2026-05-09T00:00:00Z",
      updated_by_user_id: 1,
    },
  ],
}

const TRANG_THAI_OK = { data: DU_LIEU, isLoading: false, isError: false, error: null }

const CAU_403 = "Trang này chỉ dành cho Quản trị viên."
const CAU_KHONG_TAI_DUOC = "Không tải được tham số hệ thống. Vui lòng thử lại."
const CAU_CHUA_CO = "Chưa có tham số nào được khởi tạo."

/** Lỗi Axios mang phản hồi máy chủ ``status`` + thân ``data`` (cùng khuôn ``CouncilGate.test.tsx``). */
function loiAxios(status: number, data: unknown): AxiosError {
  return new AxiosError("x", "ERR_BAD_RESPONSE", undefined, undefined, {
    status,
    statusText: "",
    headers: {},
    config: { headers: new AxiosHeaders() },
    data,
  })
}

/** Thân 403 THẬT của ``require_admin`` (``deps.py`` → ``PermissionDeniedError``). */
const LOI_403_CHI_ADMIN = () =>
  loiAxios(403, { detail: "Admin access required for this operation.", error_code: "PERMISSION_DENIED" })

beforeEach(() => {
  mockUseSystemConfigList.mockReset()
  mockUseSystemConfigList.mockReturnValue(TRANG_THAI_OK)
})

vi.mock("sonner", () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

function wrap(ui: ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
}

describe("/admin/system-config page", () => {
  it("renders heading + the table of config rows", () => {
    render(wrap(<SystemConfigPage />))
    expect(screen.getByText("Cấu hình hệ thống")).toBeTruthy()
    expect(screen.getByText("max_choices_per_profile")).toBeTruthy()
    expect(screen.getByText("current_intake_year")).toBeTruthy()
  })

  it("ANCHOR (Phase 3 close-out): edit dialog seeds value + sends parsed JSON on save", async () => {
    mockMutateAsync.mockReset()
    render(wrap(<SystemConfigPage />))

    // Open edit dialog for max_choices_per_profile.
    const editBtn = screen.getByTestId("system-config-edit-max_choices_per_profile")
    fireEvent.click(editBtn)

    // Value textarea is seeded with the current value rendered as JSON
    // (number ``5`` → ``"5"`` so JSON.parse will round-trip back to int).
    const valueInput = screen.getByTestId(
      "system-config-value-input"
    ) as HTMLTextAreaElement
    expect(valueInput.value).toBe("5")

    // Admin edits to ``10``.
    fireEvent.change(valueInput, { target: { value: "10" } })

    // Submit and verify the mutation receives the parsed-int payload —
    // NOT the literal string "10". This is the contract that keeps the
    // BE engine reading an int via SystemConfigService.get_int.
    fireEvent.click(screen.getByTestId("system-config-submit"))

    await waitFor(() => {
      expect(mockMutateAsync).toHaveBeenCalledTimes(1)
    })
    expect(mockMutateAsync).toHaveBeenCalledWith({
      key: "max_choices_per_profile",
      data: {
        value: 10,
        description: "Số nguyện vọng tối đa mỗi hồ sơ (Phase 3 Q-P3-01)",
      },
    })
  })

  // F-SC-1 (I5) — máy chủ trả 403 ``PERMISSION_DENIED`` ở lần tải ĐẦU (Quản lý gõ thẳng địa chỉ) ⇒ câu 403, không câu
  // "chưa có tham số" (trước gói: ``rows = []`` rơi xuống câu sai ấy).
  it("F-SC-1: 403 PERMISSION_DENIED ⇒ 'Trang này chỉ dành cho Quản trị viên.', không 'Chưa có tham số nào'", () => {
    mockUseSystemConfigList.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: LOI_403_CHI_ADMIN(),
    })
    render(wrap(<SystemConfigPage />))
    expect(screen.getByText(CAU_403)).toBeTruthy()
    expect(screen.queryByText(CAU_CHUA_CO)).toBeNull()
    expect(screen.queryByText(CAU_KHONG_TAI_DUOC)).toBeNull()
  })

  // F-SC-2 (I6) — lỗi máy chủ 5xx (sau khi React Query thử lại xong) ⇒ "Không tải được…"; KHÔNG coi 5xx là 403.
  it("F-SC-2: lỗi 500 ⇒ 'Không tải được…', không câu 403, không 'Chưa có tham số nào'", () => {
    mockUseSystemConfigList.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: loiAxios(500, { detail: "Internal Server Error", error_code: "INTERNAL_ERROR" }),
    })
    render(wrap(<SystemConfigPage />))
    expect(screen.getByText(CAU_KHONG_TAI_DUOC)).toBeTruthy()
    expect(screen.queryByText(CAU_403)).toBeNull()
    expect(screen.queryByText(CAU_CHUA_CO)).toBeNull()
  })

  // F-SC-3 (V4 bản 2) — lần đầu 200 (bảng hiện, mở hộp Sửa, gõ bản nháp) ⇒ lần tải lại bị 403: React Query vẫn giữ ``data``
  // cũ và trang vẫn giữ ``editTarget`` / bản nháp. Nhánh 403 phải thắng cả hai: thấy câu 403, KHÔNG bảng, KHÔNG hộp Sửa.
  // Cùng MỘT QueryClient + cùng cây phần tử cho hai lần vẽ ⇒ trang KHÔNG gắn lại (trạng thái hộp Sửa còn nguyên).
  it("F-SC-3: đã có dữ liệu + hộp Sửa đang mở, tải lại bị 403 ⇒ câu 403, không bảng, không hộp Sửa", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const ui = () => (
      <QueryClientProvider client={qc}>
        <SystemConfigPage />
      </QueryClientProvider>
    )
    const { rerender } = render(ui())

    // Tiền đề (lần đầu 200): bảng hiện, hộp Sửa mở được và giữ bản nháp.
    expect(screen.getByTestId("system-config-row-max_choices_per_profile")).toBeTruthy()
    fireEvent.click(screen.getByTestId("system-config-edit-max_choices_per_profile"))
    const o = screen.getByTestId("system-config-value-input") as HTMLTextAreaElement
    fireEvent.change(o, { target: { value: "7" } })
    expect((screen.getByTestId("system-config-value-input") as HTMLTextAreaElement).value).toBe("7")

    // Lần tải lại: 403, ``data`` cũ VẪN còn (hình trạng thái thật của React Query v5 khi refetch lỗi).
    mockUseSystemConfigList.mockReturnValue({
      data: DU_LIEU,
      isLoading: false,
      isError: true,
      error: LOI_403_CHI_ADMIN(),
    })
    rerender(ui())

    expect(screen.getByText(CAU_403)).toBeTruthy()
    expect(screen.queryByTestId("system-config-row-max_choices_per_profile")).toBeNull()
    expect(screen.queryByTestId("system-config-row-current_intake_year")).toBeNull()
    expect(screen.queryByTestId("system-config-value-input")).toBeNull()
    expect(screen.queryByTestId("system-config-submit")).toBeNull()
  })
})
