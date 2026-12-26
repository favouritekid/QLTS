/**
 * Hộp thêm / sửa phương án trả góp, chạy QUA React Compiler như bản dựng production (project `react-compiler` ở
 * vitest.config.ts). Lỗi đã gặp: bấm "Thêm phương án" hay "Chỉnh sửa" là cả trang sập, do hai chỗ:
 *  - tiêu đề bảng lịch dùng `FormLabel` ở ngoài `FormField`;
 *  - máy chủ trả phần trăm dạng CHUỖI, cộng dồn ra chuỗi rồi gọi `.toFixed`.
 */
import { beforeEach, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"

import type { InstallmentPlan } from "@/types/finance.types"
import { InstallmentPlanClient } from "./InstallmentPlanClient"

// Đúng hình dạng máy chủ trả về: `percent` và `penalty_rate` khai Decimal nên là chuỗi trong JSON.
const TWO_TERM: InstallmentPlan = {
  id: 11,
  code: "TWO_TERM",
  name: "Hai đợt",
  description: null,
  installment_count: 2,
  schedule: [
    { installment_no: 1, percent: "33.5", due_days_offset: 0 },
    { installment_no: 2, percent: "66.5", due_days_offset: 90 },
  ],
  penalty_type: "percentage",
  penalty_rate: "0.50",
  grace_period_days: 7,
  is_active: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
}
/** Lịch lẻ hơn hai chữ số: máy chủ không nhận lịch MỚI như vậy, nhưng phương án đã có thì còn đó. */
const OLD_THIRDS: InstallmentPlan = {
  ...TWO_TERM,
  id: 12,
  code: "OLD_THIRDS",
  name: "Ba đợt cũ",
  installment_count: 3,
  schedule: ["33.333", "33.333", "33.334"].map((percent, i) => ({ installment_no: i + 1, percent, due_days_offset: i * 30 })),
}

const created: unknown[] = []
const updated: unknown[] = []
vi.mock("@/hooks/finance/useInstallmentPlans", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/hooks/finance/useInstallmentPlans")>()
  const mutation = (calls: () => unknown[]) => () => ({
    isPending: false,
    mutateAsync: async (body: unknown) => {
      calls().push(body)
    },
  })
  return {
    ...real,
    useAdminInstallmentPlans: () => ({ data: [TWO_TERM, OLD_THIRDS], isLoading: false }),
    useCreateInstallmentPlan: mutation(() => created),
    useUpdateInstallmentPlan: mutation(() => updated),
    useDeleteInstallmentPlan: mutation(() => []),
  }
})

const dialog = () => within(screen.getByRole("dialog"))
const openCreate = () => fireEvent.click(screen.getByRole("button", { name: "Thêm phương án" }))
const openEdit = (name = "Hai đợt") => fireEvent.click(screen.getByRole("button", { name: `Chỉnh sửa ${name}` }))
/** Hai ô của từng đợt trong bảng lịch: [tỷ lệ, số ngày]. */
const schedule = () =>
  dialog()
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("spinbutton").map((input) => (input as HTMLInputElement).value))
const percentInput = (row: number) =>
  within(dialog().getAllByRole("row")[row]).getAllByRole("spinbutton")[0]

beforeEach(() => {
  created.length = 0
  updated.length = 0
})

describe("hộp phương án trả góp trên bản đã qua React Compiler", () => {
  it("bấm Thêm phương án ⇒ hộp mở ra với một đợt 100%", () => {
    render(<InstallmentPlanClient />)
    openCreate()
    expect(dialog().getByText("Lịch trả góp")).toBeInTheDocument()
    expect(schedule()).toEqual([["100", "0"]])
    expect(dialog().getByText("Tổng: 100%")).toBeInTheDocument()
  })

  it("bấm Chỉnh sửa một phương án máy chủ trả về ⇒ hộp mở ra, cộng đúng 100%", () => {
    render(<InstallmentPlanClient />)
    openEdit()
    expect(schedule()).toEqual([["33.5", "0"], ["66.5", "90"]])
    expect(dialog().getByText("Tổng: 100%")).toBeInTheDocument()
  })

  it("sửa tên rồi lưu ⇒ gửi phần trăm dạng số, không gửi mã", async () => {
    render(<InstallmentPlanClient />)
    openEdit()
    fireEvent.change(dialog().getByLabelText("Tên phương án"), { target: { value: "Hai kỳ" } })
    fireEvent.click(dialog().getByRole("button", { name: "Cập nhật" }))

    await waitFor(() => expect(updated).toHaveLength(1))
    expect(updated[0]).toEqual({
      id: 11,
      data: {
        name: "Hai kỳ",
        description: null,
        installment_count: 2,
        schedule: [
          { installment_no: 1, percent: 33.5, due_days_offset: 0 },
          { installment_no: 2, percent: 66.5, due_days_offset: 90 },
        ],
        penalty_type: "percentage",
        penalty_rate: "0.5",
        grace_period_days: 7,
        is_active: true,
      },
    })
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  })

  it("phương án cũ có tỷ lệ ba chữ số lẻ ⇒ vẫn đổi được tên, lịch gửi lại y nguyên", async () => {
    render(<InstallmentPlanClient />)
    openEdit("Ba đợt cũ")
    expect(dialog().getByText("Tổng: 100%")).toBeInTheDocument()
    fireEvent.change(dialog().getByLabelText("Tên phương án"), { target: { value: "Ba kỳ" } })
    fireEvent.click(dialog().getByRole("button", { name: "Cập nhật" }))

    await waitFor(() => expect(updated).toHaveLength(1))
    expect(updated[0]).toMatchObject({
      id: 12,
      data: { name: "Ba kỳ", schedule: [{ percent: 33.333 }, { percent: 33.333 }, { percent: 33.334 }] },
    })
  })

  it("đổi tỷ lệ một đợt ⇒ tổng và câu nhắc 100% đổi theo ngay", () => {
    render(<InstallmentPlanClient />)
    openEdit()
    fireEvent.change(percentInput(1), { target: { value: "23.5" } })
    expect(dialog().getByText("Tổng: 90%")).toBeInTheDocument()
    expect(dialog().getByText("Tổng phần trăm phải bằng 100% (hiện tại: 90%)")).toBeInTheDocument()

    fireEvent.change(percentInput(2), { target: { value: "76.5" } })
    expect(dialog().getByText("Tổng: 100%")).toBeInTheDocument()
    expect(dialog().queryByText(/Tổng phần trăm phải bằng/)).toBeNull()
  })

  // Cộng số lẻ thì hai tổng này ra 99,99000…1 và 100,00999…: gần 100 hơn một phần vạn.
  it.each([
    ["33.49", "99.99"],
    ["33.51", "100.01"],
  ])("đợt một %s%% ⇒ nói đúng tổng %s%% và không gửi", async (first, total) => {
    render(<InstallmentPlanClient />)
    openEdit()
    fireEvent.change(percentInput(1), { target: { value: first } })
    expect(dialog().getByText(`Tổng phần trăm phải bằng 100% (hiện tại: ${total}%)`)).toBeInTheDocument()
    await act(async () => {
      fireEvent.click(dialog().getByRole("button", { name: "Cập nhật" }))
    })
    expect(updated).toEqual([])
  })

  it("tăng số đợt ⇒ bảng lịch thêm dòng và chia lại đủ 100%", async () => {
    render(<InstallmentPlanClient />)
    openCreate()
    fireEvent.change(dialog().getByLabelText("Số đợt thanh toán"), { target: { value: "3" } })
    await waitFor(() => expect(schedule().map(([percent]) => percent)).toEqual(["33", "33", "34"]))
    expect(dialog().getByText("Tổng: 100%")).toBeInTheDocument()
  })

  it("bỏ trống mã và tên rồi bấm Tạo mới ⇒ hiện hai câu báo lỗi, không gửi", async () => {
    render(<InstallmentPlanClient />)
    openCreate()
    fireEvent.click(dialog().getByRole("button", { name: "Tạo mới" }))
    expect(await dialog().findByText("Tên phương án là bắt buộc")).toBeInTheDocument()
    expect(dialog().getAllByRole("alert")).toHaveLength(2)
    expect(created).toEqual([])
  })
})
