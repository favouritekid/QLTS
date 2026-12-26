/**
 * Tab "Học tập" chạy QUA React Compiler như bản dựng production (project `react-compiler` ở vitest.config.ts).
 *
 * Lỗi đã gặp: chọn trường xong ô vẫn trống, tên trường nhảy sang ô nhập tay; gõ đè vào đó thì lưu tên một
 * đằng, mã trường một nẻo ⇒ khu vực tính theo trường khác. `AcademicHistoryTab.test.tsx` chạy mã chưa biên
 * dịch nên không thấy.
 */
import { beforeAll, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { FormProvider, useForm, type UseFormReturn } from "react-hook-form"
import { zodResolver } from "@hookform/resolvers/zod"
import * as React from "react"

import type { VnSchoolSearchItem } from "@/lib/api/vn-school"
import {
  admissionProfileUpdateSchema,
  type AcademicRecord,
  type AdmissionProfileUpdateInput,
} from "@/lib/zod/admissions"
import { AcademicHistoryTab } from "./AcademicHistoryTab"

// Ô chọn trường là mã THẬT; chỉ thay phần gọi mạng, và bọc ngoài để ghi giá trị nó nhận ở TỪNG lượt vẽ.
vi.mock("@/lib/hooks/use-vn-school-search", () => ({
  useVnSchoolSearch: ({ q }: { q: string }) => (q.length >= 2 ? FOUND : NOTHING),
}))
const pickerValues = vi.hoisted(() => [] as Array<[number | null, string]>)
vi.mock("@/components/admissions/VnSchoolPicker", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/components/admissions/VnSchoolPicker")>()
  return {
    ...real,
    VnSchoolPicker: (props: React.ComponentProps<typeof real.VnSchoolPicker>) => {
      pickerValues.push([props.value.school_id, props.value.school_name])
      return <real.VnSchoolPicker {...props} />
    },
  }
})

const school = (id: number, name: string, province: string): VnSchoolSearchItem => ({
  id,
  name,
  province,
  moet_school_code: String(id),
  moet_province_code: "040",
  address: null,
  district: null,
  level: "THPT",
  is_dtnt: false,
  current_kv: "KV2",
})
const FOUND = {
  data: { items: [school(1057, "Trường THPT Hồng Đức", "Đắk Lắk"), school(11101, "THPT Hồng Đức", "Quảng Ninh")], total: 2 },
  isLoading: false,
}
const NOTHING = { data: undefined, isLoading: false }

const PLACEHOLDER = "Tìm trường (gõ tối thiểu 2 ký tự)..."
const row = (over: Partial<AcademicRecord> = {}): AcademicRecord => ({
  school_id: null,
  school_name: "",
  level: null,
  year_from: 2017,
  year_to: 2018,
  grade_to: 12,
  gpa: null,
  ...over,
})

let form: UseFormReturn<AdmissionProfileUpdateInput>

// Trang cha giữ form như AdmissionDetailClient. Trang thật KHÔNG được biên dịch (nó có dòng tắt quy tắc
// eslint của react-hooks), nên ở đây cũng tắt: chỉ đo phần của tab.
function ProfilePage({ history }: { history: AcademicRecord[] }) {
  "use no memo"
  const hostForm = useForm<AdmissionProfileUpdateInput>({
    resolver: zodResolver(admissionProfileUpdateSchema),
    mode: "onBlur",
    defaultValues: { academic_history: history } as AdmissionProfileUpdateInput,
  })
  React.useEffect(() => {
    form = hostForm
  }, [hostForm])
  return (
    <FormProvider {...hostForm}>
      <AcademicHistoryTab form={hostForm} isEditable />
    </FormProvider>
  )
}

const pickers = () => screen.getAllByRole("combobox", { name: /Chọn trường từ danh mục/ })
const manualInputs = () => screen.queryAllByPlaceholderText("VD: THPT Nguyễn Huệ")

async function pick(rowIndex: number, province: string) {
  fireEvent.click(pickers()[rowIndex])
  fireEvent.change(await screen.findByPlaceholderText(/Gõ tên trường/), { target: { value: "Hồng Đức" } })
  fireEvent.click(await screen.findByRole("option", { name: new RegExp(province) }))
}

beforeAll(() => {
  // jsdom thiếu hai hàm mà cmdk và Radix cần.
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.hasPointerCapture = () => false
})

// Neo: project này mà không biên dịch thì mọi ca dưới đây xanh rỗng.
function Reader({ source }: { source: { read: () => string } }) {
  return <output data-testid="reader">{source.read()}</output>
}

describe("project react-compiler", () => {
  it("mã được biên dịch thật: kết quả gọi hàm trên đối tượng không đổi danh tính bị giữ lại", () => {
    let value = "cũ"
    const source = { read: () => value }
    const { rerender } = render(<Reader source={source} />)
    value = "mới"
    rerender(<Reader source={source} />)
    expect(screen.getByTestId("reader")).toHaveTextContent("cũ")
  })
})

describe("AcademicHistoryTab sau khi biên dịch", () => {
  it("chọn trường ⇒ ô chọn hiện đúng tên; ô nhập tay và câu nhắc chọn trường biến mất", async () => {
    render(<ProfilePage history={[row()]} />)
    expect(pickers()[0]).toHaveTextContent(PLACEHOLDER)
    expect(screen.getByTestId("academic-kv-hint")).toBeInTheDocument()

    await pick(0, "Đắk Lắk")

    expect(pickers()[0]).toHaveTextContent("Trường THPT Hồng Đức")
    expect(manualInputs()).toHaveLength(0)
    expect(screen.queryByTestId("academic-kv-hint")).not.toBeInTheDocument()
  })

  it("chọn nhầm rồi chọn lại, rồi bỏ chọn ⇒ ô chọn đổi theo từng lần", async () => {
    render(<ProfilePage history={[row()]} />)
    await pick(0, "Quảng Ninh")
    await pick(0, "Đắk Lắk")
    expect(pickers()[0]).toHaveTextContent("Trường THPT Hồng Đức")
    expect(form.getValues("academic_history.0.school_id")).toBe(1057)

    fireEvent.click(screen.getByRole("button", { name: "Bỏ chọn trường" }))
    expect(pickers()[0]).toHaveTextContent(PLACEHOLDER)
    expect(manualInputs()).toHaveLength(1)
  })

  it("xoá dòng đầu, thêm dòng mới ⇒ ô của dòng còn lại giữ đúng tên và mã trường ở mọi lượt vẽ", async () => {
    render(
      <ProfilePage
        history={[
          row({ school_id: 11, school_name: "Trường A", level: "THPT" }),
          row({ school_id: 22, school_name: "Trường B", level: "THPT", year_from: 2018, year_to: 2019 }),
        ]}
      />,
    )
    pickerValues.length = 0
    fireEvent.click(screen.getAllByRole("button", { name: "Xóa lịch sử học tập" })[0])
    expect(pickers()).toHaveLength(1)
    expect(pickers()[0]).toHaveTextContent("Trường B")
    expect(pickerValues).toContainEqual([22, "Trường B"])
    expect(pickerValues).not.toContainEqual([11, "Trường A"])

    fireEvent.click(screen.getByRole("button", { name: /Thêm trường/ }))
    await pick(1, "Đắk Lắk")
    expect(pickers()[0]).toHaveTextContent("Trường B")
    expect(pickers()[1]).toHaveTextContent("Trường THPT Hồng Đức")
    expect(form.getValues("academic_history")?.map((r) => [r.school_id, r.school_name])).toEqual([
      [22, "Trường B"],
      [1057, "Trường THPT Hồng Đức"],
    ])
  })

  it.each([
    ["xoá dòng đầu và thêm dòng mới trong cùng một nhịp", [22, null], () => {
      fireEvent.click(screen.getAllByRole("button", { name: "Xóa lịch sử học tập" })[0])
      fireEvent.click(screen.getByRole("button", { name: /Thêm trường/ }))
    }],
    ["nạp lại danh sách khác cùng số dòng", [33, 44], () => {
      form.reset({
        academic_history: [row({ school_id: 33, school_name: "Trường C" }), row({ school_id: 44, school_name: "Trường D" })],
      } as AdmissionProfileUpdateInput)
    }],
  ])("%s ⇒ không lượt vẽ nào còn trường đã bỏ", (_case, ids, change) => {
    render(
      <ProfilePage
        history={[
          row({ school_id: 11, school_name: "Trường A", level: "THPT" }),
          row({ school_id: 22, school_name: "Trường B", level: "THPT", year_from: 2018, year_to: 2019 }),
        ]}
      />,
    )
    pickerValues.length = 0
    act(change)
    expect(pickerValues.slice(-2).map(([id]) => id)).toEqual(ids)
    expect(pickerValues).not.toContainEqual([11, "Trường A"])
  })

  it("nhập tay ⇒ hiện cảnh báo trường ngoài danh mục; sửa năm ⇒ xem trước năm học đổi theo", () => {
    render(<ProfilePage history={[row()]} />)
    fireEvent.change(manualInputs()[0], { target: { value: "Trường ngoài danh mục" } })
    expect(screen.getByTestId("academic-freetext-warning-0")).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText("Đến năm"), { target: { value: "2019" } })
    expect(screen.getByTestId("academic-row-years-0")).toHaveTextContent("Dòng này: năm học 2017–2018, 2018–2019.")
  })

  it("nạp lại dữ liệu đã lưu ⇒ hiện đúng trường và cảnh báo hồ sơ đang ấn định khu vực thủ công", () => {
    render(<ProfilePage history={[]} />)
    act(() => {
      form.reset({
        academic_history: [row({ school_id: 1057, school_name: "Trường THPT Hồng Đức", level: "THPT" })],
        area_resolution_basis: "manual_override",
      } as AdmissionProfileUpdateInput)
    })
    expect(pickers()[0]).toHaveTextContent("Trường THPT Hồng Đức")
    expect(screen.getByTestId("academic-kv-override-warning")).toBeInTheDocument()
  })

  it("dòng có mã trường mà thiếu tên ⇒ kiểm tra thì hiện câu báo lỗi dưới ô chọn", async () => {
    render(<ProfilePage history={[row({ school_id: 1057, school_name: "", level: "THPT" })]} />)
    expect(manualInputs()).toHaveLength(0)
    await act(async () => {
      await form.trigger("academic_history.0.school_name")
    })
    expect(screen.getAllByText("Tên trường không được để trống")).toHaveLength(1)
  })

  it("hai dòng cùng báo thiếu tên trường, chọn trường cho dòng đầu ⇒ chỉ còn câu báo lỗi của dòng sau", async () => {
    // Hai dòng, không phải một: chọn xong dòng đầu thì `errors.academic_history` vẫn còn (lỗi dòng sau) và bị
    // sửa tại chỗ, đúng lúc câu báo lỗi cũ dễ treo lại nhất.
    render(<ProfilePage history={[row(), row({ year_from: 2018, year_to: 2019 })]} />)
    await act(async () => {
      await form.trigger(["academic_history.0.school_name", "academic_history.1.school_name"])
    })
    expect(screen.getAllByText("Tên trường không được để trống")).toHaveLength(2)

    await pick(0, "Đắk Lắk")
    await waitFor(() => {
      expect(form.getFieldState("academic_history.0.school_name").error).toBeUndefined()
    })
    expect(screen.getAllByText("Tên trường không được để trống")).toHaveLength(1)
    expect(manualInputs()).toHaveLength(1)
  })
})
