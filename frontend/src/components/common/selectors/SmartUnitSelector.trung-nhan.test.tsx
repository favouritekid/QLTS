/**
 * SmartUnitSelector (kiểu `combobox`) — hai đơn vị CÙNG TÊN, CÙNG LOẠI, khác mã (gói menu lượt 5, owner chọn 08-12; cùng loại lỗi với
 * `Combobox` lượt 4 và Ctrl+K lượt 3).
 *
 * Trước sửa: `<CommandItem value={`${tên} ${loại}`}>`. `organization_unit` chỉ khoá `id` (tên + loại KHÔNG duy nhất) nên hai đơn vị
 * cùng tên + loại (vd. hai "Bộ môn Mạng" ở hai nơi, hoặc nhập trùng) cho cùng `value` ⇒ cmdk coi là MỘT (cùng `aria-selected`; mũi tên
 * kẹt ở mục đầu; Enter chọn mục ĐẦU) ⇒ bàn phím luôn ra đơn vị thứ nhất. Nay `value = String(unit.id)`, chữ khớp tìm (tên + loại) đi qua
 * `keywords`, bộ lọc chung chỉ chấm trên `keywords[0]`. Lượt 7 (owner chốt 08-12, mục 16): gõ tìm chỉ LỌC, giữ thứ tự CÂY — bộ lọc là
 * `filterByKeywordKeepOrder` (điểm 0/1), không phải `filterByKeyword` (chấm điểm ⇒ cmdk xếp lại theo điểm khớp).
 *
 * Dựng `SmartUnitSelector` + `Popover` + cmdk THẬT trong jsdom; chỉ giả `useOrganizationUnits` (không gọi mạng) — `flattenOrganizationTree`
 * và `getAllDescendantIds` là bản THẬT. Mỗi ca một bất biến:
 *  - A: `data-value` của mọi lựa chọn KHÁC nhau (hai đơn vị cùng tên không bị gộp) và bằng id đơn vị;
 *  - B: ↓ Enter ⇒ `onChange` với id của đơn vị THỨ HAI (cùng tên), đúng một lần — không phải đơn vị thứ nhất;
 *  - D: gõ tìm vẫn lọc theo CHỮ (tên / loại): "Mạng" còn đúng hai đơn vị cùng tên, "faculty" (loại) còn hai khoa; chữ không có ⇒ hiện câu
 *    "không tìm thấy";
 *  - E: gõ tìm rồi ↓ Enter ⇒ chọn đúng đơn vị thứ hai TRONG DANH SÁCH ĐÃ LỌC;
 *  - F: id nội bộ KHÔNG chấm điểm: gõ đúng id của một đơn vị không làm nó hiện;
 *  - G: mục "không có" (`value="none"`) vẫn tìm được theo NHÃN của nó và chọn ra `onChange(undefined)`;
 *  - H: gõ tìm chỉ LỌC, giữ thứ tự CÂY: "t" khớp cả bốn đơn vị với điểm KHÁC nhau, khoa Kinh tế (khớp mạnh nhất, đứng SAU CÙNG trong cây)
 *    vẫn đứng sau cùng (đối chứng ngay trong ca: điểm của nó cao hơn các mục còn lại);
 *  - I: gõ rồi xoá chữ tìm ⇒ danh sách ĐÚNG thứ tự cây (cmdk không tự trả DOM về thứ tự cũ khi chữ tìm rỗng).
 *
 * Biến thể phá dự kiến: `value` về chữ ⇒ A, B, E ĐỎ; bỏ `keywords` của đơn vị ⇒ D, E ĐỎ; bỏ bộ lọc chung (bộ lọc mặc định chấm cả id) ⇒
 * F ĐỎ; bộ lọc chấm trên `value` ⇒ D, E, F, G ĐỎ; `keywords` chỉ có tên (mất tìm theo loại) ⇒ chỉ D ĐỎ; bỏ `keywords` của mục "không có"
 * ⇒ chỉ G ĐỎ; về `filterByKeyword` (chấm điểm, xếp theo điểm) ⇒ H, I ĐỎ.
 */
import type { ComponentProps } from "react"
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { filterByKeyword } from "@/components/ui/command-filter"
import { SmartUnitSelector } from "./SmartUnitSelector"

// Hai "Bộ môn Mạng" (id 21, 22) cùng tên + cùng loại dưới một khoa; chữ gõ trong ca được chọn để KHÔNG là dãy con của tên khác
// (cmdk khớp mờ theo dãy con: "Mạng" cần chữ "ạ" — chỉ có ở hai bộ môn).
const DON_VI = vi.hoisted(() => [
  {
    id: 11,
    name: "Khoa Công nghệ",
    type: "faculty",
    parent_id: null,
    is_active: true,
    major_programs: [],
    children: [
      { id: 21, name: "Bộ môn Mạng", type: "department", parent_id: 11, is_active: true, major_programs: [], children: [] },
      { id: 22, name: "Bộ môn Mạng", type: "department", parent_id: 11, is_active: true, major_programs: [], children: [] },
    ],
  },
  { id: 12, name: "Khoa Kinh tế", type: "faculty", parent_id: null, is_active: true, major_programs: [], children: [] },
])

vi.mock("@/hooks/useOrganization", async (importOriginal) => {
  const goc = await importOriginal<typeof import("@/hooks/useOrganization")>()
  return { ...goc, useOrganizationUnits: () => ({ data: DON_VI, isLoading: false }) }
})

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
async function moOChon(props: Partial<ComponentProps<typeof SmartUnitSelector>> = {}) {
  const onChange = vi.fn()
  render(<SmartUnitSelector variant="combobox" onChange={onChange} {...props} />)
  fireEvent.click(screen.getByRole("combobox"))
  const oTim = await screen.findByPlaceholderText("Tim kiem don vi...")
  await waitFor(() => expect(cacMuc().length).toBeGreaterThan(0))
  return { onChange, oTim }
}

describe("SmartUnitSelector — hai 'Bộ môn Mạng' cùng tên, cùng loại (id 21, 22)", () => {
  it("A mọi lựa chọn có `data-value` KHÁC nhau và bằng id đơn vị — hai đơn vị cùng tên không bị cmdk gộp", async () => {
    await moOChon()
    expect(giaTri()).toEqual(["11", "21", "22", "12"])
    expect(new Set(giaTri()).size).toBe(4)
    // Đối chứng (ca không xanh rỗng): hai lựa chọn 21, 22 thật sự cùng chữ hiển thị, là HAI phần tử khác nhau.
    const haiBoMon = screen.getAllByText(/Bộ môn Mạng/).map((s) => s.closest('[role="option"]'))
    expect(haiBoMon.every((o) => o !== null)).toBe(true)
    expect(new Set(haiBoMon.map((o) => o?.id)).size).toBe(2)
  })

  it("B ↓ Enter ⇒ onChange với id của đơn vị THỨ HAI cùng tên ('22') — không phải đơn vị thứ nhất, đúng một lần", async () => {
    const { onChange, oTim } = await moOChon()
    const [khoa, dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([khoa.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("22")
  })

  it("D gõ tìm vẫn lọc theo CHỮ (tên và loại): 'Mạng' còn hai bộ môn cùng tên; 'faculty' (loại) còn hai khoa; 'Kinh' còn một khoa; chữ không có ⇒ câu 'không tìm thấy'", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "Mạng" } })
    await waitFor(() => expect(giaTri()).toEqual(["21", "22"]))
    // Trước sửa `value` = "tên loại" nên gõ LOẠI cũng ra kết quả; nay chữ ấy nằm ở `keywords[0]` (tên + loại) — mất loại ⇒ ĐỎ ở đây.
    fireEvent.change(oTim, { target: { value: "faculty" } })
    await waitFor(() => expect(giaTri()).toEqual(["11", "12"])) // thứ tự CÂY (hai khoa cùng điểm; ca H khoá thứ tự khi điểm KHÁC nhau)
    fireEvent.change(oTim, { target: { value: "Kinh" } })
    await waitFor(() => expect(giaTri()).toEqual(["12"]))
    fireEvent.change(oTim, { target: { value: "zzz" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Khong tim thay don vi nao.")).toBeInTheDocument()
  })

  it("E gõ tìm rồi ↓ Enter ⇒ chọn đúng đơn vị thứ hai TRONG DANH SÁCH ĐÃ LỌC ('22')", async () => {
    const { onChange, oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "Mạng" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(2))
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("22")
  })

  it("F id nội bộ KHÔNG chấm điểm: gõ đúng id '22' không làm bộ môn nào hiện (tìm theo chữ như trước khi `value` đổi thành id)", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "22" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Khong tim thay don vi nao.")).toBeInTheDocument()
  })

  it("G mục 'không có' (value 'none') tìm được theo NHÃN của nó; chọn ⇒ onChange(undefined)", async () => {
    const { onChange, oTim } = await moOChon({ allowNone: true, noneLabel: "Gốc cây" })
    expect(giaTri()).toEqual(["none", "11", "21", "22", "12"])
    fireEvent.change(oTim, { target: { value: "Gốc" } })
    await waitFor(() => expect(giaTri()).toEqual(["none"]))
    const [muc] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([muc.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith(undefined)
  })

  it("H gõ tìm chỉ LỌC, giữ thứ tự CÂY: 't' khớp cả bốn đơn vị với điểm KHÁC nhau — khoa Kinh tế (khớp mạnh nhất, đứng SAU CÙNG trong cây) vẫn đứng sau cùng", async () => {
    // Đối chứng (ca không xanh rỗng): phép chấm điểm `filterByKeyword` (bộ lọc TRƯỚC lượt 7) chấm khoa Kinh tế CAO hơn khoa Công nghệ và
    // hai bộ môn; nếu cmdk còn xếp theo điểm thì khoa Kinh tế (id 12) nhảy lên ĐẦU danh sách. Điểm đổi ⇒ ca này đỏ ở đây, không xanh rỗng.
    const diem = (chu: string) => filterByKeyword("id", "t", [chu])
    expect(diem("Khoa Kinh tế faculty")).toBeGreaterThan(diem("Khoa Công nghệ faculty"))
    expect(diem("Khoa Kinh tế faculty")).toBeGreaterThan(diem("Bộ môn Mạng department"))
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "t" } })
    await waitFor(() => expect(oTim).toHaveValue("t"))
    await waitFor(() => expect(giaTri()).toEqual(["11", "21", "22", "12"]))
  })

  it("I gõ rồi xoá chữ tìm ⇒ danh sách ĐÚNG thứ tự cây (cmdk không tự trả DOM về thứ tự cũ khi chữ tìm rỗng)", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "t" } })
    await waitFor(() => expect(oTim).toHaveValue("t"))
    fireEvent.change(oTim, { target: { value: "" } })
    await waitFor(() => expect(oTim).toHaveValue(""))
    await waitFor(() => expect(giaTri()).toEqual(["11", "21", "22", "12"]))
  })
})
