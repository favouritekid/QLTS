/**
 * DocumentTypesSelector (ô "Thêm hồ sơ bắt buộc") — chọn bằng BÀN PHÍM (gói menu lượt 7, owner chốt 08-12 mục 18; lỗi gốc ở lượt 6:
 * `Command` không có `CommandList`).
 *
 * cmdk 1.1.1 chỉ tìm mục trong vùng do `Command.List` gắn ref (`getValidItems()` `index.tsx:492-494`, `getSelectedItem()` `:488-490`):
 * thiếu `CommandList` thì không mục nào được `aria-selected`, mũi tên / Enter không làm gì (chỉ chuột chọn được). Khoá tĩnh
 * `command-list.static.test.ts` canh hình dạng mã; ca hành vi ở đây canh cái người dùng làm được.
 *
 * Dựng `DocumentTypesSelector` + `Popover` + cmdk THẬT trong jsdom; chỉ giả `useDocumentTypes` (không gọi mạng). Mỗi ca một bất biến:
 *  - A: mở ô ⇒ đúng MỘT mục được chọn sẵn (mục đầu); ↓ ↓ Enter ⇒ `onChange` với hồ sơ THỨ BA, đúng một lần — hai loại hồ sơ cùng tên
 *    "Giấy tờ tùy thân" (mã GT_01, GT_02; `value` của mục = "mã tên" nên không bị cmdk gộp) ⇒ ra đúng mã GT_02, không phải mã GT_01;
 *  - B: mục ĐÃ CHỌN (`disabled` ⇒ `aria-disabled`) bị mũi tên / lựa chọn đầu bỏ qua: mục đầu hợp lệ được chọn sẵn là mục KẾ, Enter ⇒
 *    thêm đúng mục ấy vào cuối danh sách đã có.
 *
 * Biến thể phá dự kiến: gỡ `CommandList` ⇒ A, B ĐỎ (không mục nào `aria-selected`: `expected [] to deeply equal [ 'radix-…' ]`); `value` về
 * chỉ `name` (hai mục cùng tên bị gộp) ⇒ A ĐỎ.
 */
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { DocumentTypesSelector } from "./DocumentTypesSelector"

// Ba loại hồ sơ; hai loại cuối CÙNG TÊN, khác mã (bảng `config_document_type` chỉ ràng buộc duy nhất `code`).
const LOAI_HO_SO = vi.hoisted(() => [
  { id: 1, code: "HOC_BA", name: "Học bạ THPT", description: null, is_active: true },
  { id: 2, code: "GT_01", name: "Giấy tờ tùy thân", description: null, is_active: true },
  { id: 3, code: "GT_02", name: "Giấy tờ tùy thân", description: null, is_active: true },
])

vi.mock("@/hooks/useOrganization", () => ({
  useDocumentTypes: () => ({ data: LOAI_HO_SO, isLoading: false }),
}))

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi đổi mục chọn); Radix Popover dùng hasPointerCapture.
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
  if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false
})

const cacMuc = () => screen.queryAllByRole("option")
/** `id` phần tử của các mục đang `aria-selected` (duy nhất mỗi mục, kể cả khi chữ hiển thị trùng). */
const dangChon = () => cacMuc().filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.id)

/** Mở ô chọn (bấm nút `combobox` TRƯỚC khi mở: sau khi mở, ô tìm cũng có role `combobox`) và trả về `onChange` giả. */
async function moOChon(daChon: Array<{ code: string; label: string }> = []) {
  const onChange = vi.fn()
  render(<DocumentTypesSelector value={daChon} onChange={onChange} />)
  fireEvent.click(screen.getByRole("combobox"))
  const oTim = await screen.findByPlaceholderText("Tìm kiếm loại hồ sơ...")
  await waitFor(() => expect(cacMuc()).toHaveLength(3))
  return { onChange, oTim }
}

describe("DocumentTypesSelector — chọn bằng bàn phím (↓ Enter)", () => {
  it("A ↓ ↓ Enter ⇒ onChange với hồ sơ THỨ BA (mã 'GT_02', cùng tên với mã 'GT_01'), đúng một lần", async () => {
    const { onChange, oTim } = await moOChon()
    const [dau, hai, ba] = cacMuc()
    // Mục đầu được chọn sẵn: nếu không có `CommandList` thì KHÔNG mục nào được chọn ⇒ ĐỎ ngay ở đây (mảng rỗng).
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([ba.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith([{ code: "GT_02", label: "Giấy tờ tùy thân" }])
  })

  it("B mục ĐÃ CHỌN (disabled) bị bỏ qua: mục đầu hợp lệ được chọn sẵn là mục KẾ; Enter ⇒ thêm đúng mục ấy (mã 'GT_01') vào cuối danh sách đã có", async () => {
    const daChon = [{ code: "HOC_BA", label: "Học bạ THPT" }]
    const { onChange, oTim } = await moOChon(daChon)
    const [hocBa, gt01] = cacMuc()
    expect(hocBa).toHaveAttribute("aria-disabled", "true")
    await waitFor(() => expect(dangChon()).toEqual([gt01.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith([
      { code: "HOC_BA", label: "Học bạ THPT" },
      { code: "GT_01", label: "Giấy tờ tùy thân" },
    ])
  })
})
