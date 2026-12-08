/**
 * SmartOfferingSelector (kiểu `combobox`) — hai chương trình CÙNG NGÀNH, CÙNG LOẠI HÌNH, CÙNG BẬC, khác mã (gói menu lượt 5, owner chọn
 * 08-12; cùng loại lỗi với `Combobox` lượt 4 và Ctrl+K lượt 3).
 *
 * Trước sửa: `<CommandItem value={offering.searchText}>` với `searchText` = tên ngành + loại hình + bậc + bậc rút gọn (chữ thường).
 * `program_offering` chỉ ràng buộc (`program_id`, `offering_type`) và tên ngành (`major_program.name`) KHÔNG duy nhất — hai ngành cùng
 * tên, cùng bậc ở hai đơn vị cho cùng `searchText` ⇒ cmdk coi là MỘT (cùng `aria-selected`; mũi tên kẹt; Enter chọn mục ĐẦU) ⇒ bàn phím
 * luôn ra chương trình thứ nhất. Nay `value = String(offering.id)`. Bộ chọn này TỰ lọc (`<Command shouldFilter={false}>` + `searchText`
 * của chính nó) nên KHÔNG cần `keywords` / bộ lọc chung: `value` chỉ còn là định danh.
 *
 * Dựng `SmartOfferingSelector` + `Popover` + cmdk THẬT trong jsdom; chỉ giả `useAllProgramOfferings` (không gọi mạng). Mỗi ca một bất biến:
 *  - A: `data-value` của mọi lựa chọn KHÁC nhau (hai chương trình cùng tên không bị gộp) và bằng id chương trình;
 *  - B: ↓ Enter ⇒ `onChange` với id của chương trình THỨ HAI cùng tên, đúng một lần — không phải chương trình thứ nhất;
 *  - D: gõ tìm vẫn lọc theo CHỮ: "công nghệ" còn đúng hai chương trình cùng tên; "kế toán" còn một; chữ không có ⇒ "không tìm thấy";
 *  - E: gõ tìm rồi ↓ Enter ⇒ chọn đúng chương trình thứ hai TRONG DANH SÁCH ĐÃ LỌC;
 *  - G: mục "tất cả" (`value="all"`) vẫn chọn được bằng bàn phím và ra `onChange(undefined)`.
 *
 * Biến thể phá dự kiến: `value` về `searchText` ⇒ A, B, E ĐỎ; bỏ `shouldFilter={false}` (cmdk tự lọc theo `value` = id) ⇒ D, E ĐỎ.
 */
import type { ComponentProps } from "react"
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { SmartOfferingSelector } from "./SmartOfferingSelector"

// Hai "Công nghệ thông tin / Chính quy / Đại học" (id 101, 102; ngành mã khác nhau) + một "Kế toán / Chính quy / Cao đẳng" (id 103).
const CHUONG_TRINH = vi.hoisted(() => {
  const nganh = (id: number, program_id: number, name: string, degree_level: string, code: string) => ({
    id,
    program_id,
    offering_type: "Chính quy",
    is_active: true,
    program: { id: program_id, name, degree_level, code, is_active: true },
  })
  return [
    nganh(101, 1, "Công nghệ thông tin", "Đại học", "CNTT-A"),
    nganh(102, 2, "Công nghệ thông tin", "Đại học", "CNTT-B"),
    nganh(103, 3, "Kế toán", "Cao đẳng", "KT"),
  ]
})

vi.mock("@/hooks/useOrganization", () => ({
  useAllProgramOfferings: () => ({ data: CHUONG_TRINH, isLoading: false }),
}))

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi đổi mục chọn); Radix Popover dùng hasPointerCapture.
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
  if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false
})

const cacMuc = () => screen.queryAllByRole("option")
const giaTri = () => cacMuc().map((o) => o.getAttribute("data-value"))
/** `id` phần tử của các mục đang `aria-selected` (duy nhất mỗi mục, kể cả khi `data-value` trùng). */
const dangChon = () => cacMuc().filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.id)

/** Mở ô chọn (bấm nút `combobox` TRƯỚC khi mở: sau khi mở, ô tìm cũng có role `combobox`) và trả về `onChange` giả. */
async function moOChon(props: Partial<ComponentProps<typeof SmartOfferingSelector>> = {}) {
  const onChange = vi.fn()
  render(<SmartOfferingSelector variant="combobox" onChange={onChange} {...props} />)
  fireEvent.click(screen.getByRole("combobox"))
  const oTim = await screen.findByPlaceholderText("Tìm kiếm ngành, loại hình...")
  await waitFor(() => expect(cacMuc().length).toBeGreaterThan(0))
  return { onChange, oTim }
}

describe("SmartOfferingSelector — hai 'Công nghệ thông tin - Chính quy' (id 101, 102)", () => {
  it("A mọi lựa chọn có `data-value` KHÁC nhau và bằng id chương trình — hai chương trình cùng tên không bị cmdk gộp", async () => {
    await moOChon()
    expect(giaTri()).toEqual(["101", "102", "103"])
    expect(new Set(giaTri()).size).toBe(3)
    // Đối chứng (ca không xanh rỗng): hai lựa chọn đầu thật sự cùng chữ hiển thị, là HAI phần tử khác nhau.
    const haiChuongTrinh = screen.getAllByText("Công nghệ thông tin - Chính quy").map((s) => s.closest('[role="option"]'))
    expect(haiChuongTrinh.every((o) => o !== null)).toBe(true)
    expect(new Set(haiChuongTrinh.map((o) => o?.id)).size).toBe(2)
  })

  it("B ↓ Enter ⇒ onChange với id của chương trình THỨ HAI cùng tên ('102') — không phải chương trình thứ nhất, đúng một lần", async () => {
    const { onChange, oTim } = await moOChon()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("102")
  })

  it("D gõ tìm vẫn lọc theo CHỮ: 'công nghệ' còn đúng hai chương trình cùng tên; 'kế toán' còn một; chữ không có ⇒ 'không tìm thấy'", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "công nghệ" } })
    await waitFor(() => expect(giaTri()).toEqual(["101", "102"]))
    fireEvent.change(oTim, { target: { value: "kế toán" } })
    await waitFor(() => expect(giaTri()).toEqual(["103"]))
    fireEvent.change(oTim, { target: { value: "zzz" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Không tìm thấy chương trình nào.")).toBeInTheDocument()
  })

  it("E gõ tìm rồi ↓ Enter ⇒ chọn đúng chương trình thứ hai TRONG DANH SÁCH ĐÃ LỌC ('102')", async () => {
    const { onChange, oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "công nghệ" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(2))
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("102")
  })

  it("G mục 'tất cả' (value 'all') là mục chọn đầu và chọn được bằng bàn phím: Enter ⇒ onChange(undefined)", async () => {
    const { onChange, oTim } = await moOChon({ allowAll: true, allLabel: "Mọi chương trình" })
    expect(giaTri()).toEqual(["all", "101", "102", "103"])
    const [tatCa] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([tatCa.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith(undefined)
  })
})
